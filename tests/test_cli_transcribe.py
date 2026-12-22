"""meeting transcribe 的參數驗證順序與詞庫提示詞自動帶入（以替身取代真實轉錄）。"""

from __future__ import annotations

import json
import wave
from pathlib import Path
from struct import pack

import pytest


def _wav(path: Path) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pack("<16000h", *([0] * 16000)))
    return path


def test_local_only_with_cloud_correction_llm_rejected_before_transcription(tmp_path, monkeypatch):
    """--local-only + 雲端 --correction-llm：exit 2，不轉錄、不建立輸出目錄。"""
    import pipeline.transcription as tr
    from pipeline.cli import main

    called = []
    monkeypatch.setattr(tr, "run_transcription", lambda **kw: called.append(kw))
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(out),
              "--local-only", "--correction-llm", "agy", "--no-summary"])
    assert exc.value.code == 2
    assert called == []
    assert not out.exists()


def test_unknown_engine_rejected_before_output_dir(tmp_path):
    from pipeline.cli import main

    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(out),
              "--engines", "nope", "--no-summary"])
    assert exc.value.code == 2
    assert not out.exists()


def test_glossary_prompts_built_automatically(tmp_path, monkeypatch):
    """有 --glossary-url 但沒給 --asr-prompts 時，由詞庫編譯提示詞交給轉錄，用完刪除暫存檔。"""
    import pipeline.transcription as tr
    from pipeline.cli import main
    from pipeline.glossary.repo import open_glossary_repo

    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    repo = open_glossary_repo(g_url)
    repo.add_term("資安署", "資安", "zh")
    repo.close()

    seen = {}

    def _fake(**kw):
        p = Path(kw["asr_prompts_path"])
        seen["path"] = p
        seen["prompts"] = json.loads(p.read_text(encoding="utf-8"))["prompts"]
        raise RuntimeError("停在這裡，不跑後段")

    monkeypatch.setattr(tr, "run_transcription", _fake)
    with pytest.raises(RuntimeError):
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(tmp_path / "out"),
              "--glossary-url", g_url, "--no-correction", "--no-summary"])
    assert "資安署" in seen["prompts"]["breeze"]
    assert "資安署" in seen["prompts"]["qwen3"]
    assert not seen["path"].exists()


def test_cli_transcribe_passes_engine_languages_from_config_and_allows_global_override(tmp_path, monkeypatch):
    """meeting transcribe 將 [pipeline.engine_languages] 傳入 run_transcription，且 -l 只覆寫全域預設。"""
    import pipeline.transcription as tr
    from pipeline.cli import main

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[pipeline]\nlanguage = "zh"\n\n[pipeline.engine_languages]\nbreeze = "auto"\nqwen3 = "ja"\n',
        encoding="utf-8",
    )

    seen = {}

    def _fake(**kw):
        seen.update(kw)
        raise RuntimeError("停在這裡")

    monkeypatch.setattr(tr, "run_transcription", _fake)
    with pytest.raises(RuntimeError):
        main([
            "transcribe",
            str(_wav(tmp_path / "a.wav")),
            "--config", str(cfg),
            "--output-dir", str(tmp_path / "out"),
            "-l", "en",
            "--no-correction",
            "--no-summary",
        ])

    assert seen["language"] == "en"
    assert seen["engine_languages"] == {"breeze": "auto", "qwen3": "ja"}


def test_cli_transcribe_does_not_hardcode_mac_runtime_label_on_cuda(tmp_path, monkeypatch):
    """CUDA 狀態下 meeting transcribe 呼叫 run_transcription 時不可硬傳 'mlx (mac)'。"""
    from pipeline import platform_info
    import pipeline.transcription as tr
    from pipeline.cli import main
    from pipeline.platform_info import PlatformSnapshot

    monkeypatch.setattr(
        platform_info,
        "get_platform_snapshot",
        lambda: PlatformSnapshot(os_platform="win32", accelerator="cuda"),
    )

    seen = {}

    def _fake(**kw):
        seen.update(kw)
        raise RuntimeError("停在這裡")

    monkeypatch.setattr(tr, "run_transcription", _fake)
    with pytest.raises(RuntimeError):
        main([
            "transcribe",
            str(_wav(tmp_path / "a.wav")),
            "--output-dir", str(tmp_path / "out"),
            "--engines", "cohere",
            "--diarization", "none",
            "--no-correction",
            "--no-summary",
        ])

    assert seen.get("runtime_label") is None


def test_transcribe_recording_forwards_engine_languages(tmp_path, monkeypatch):
    """transcribe_recording 支援並轉傳 engine_languages 給 run_transcription。"""
    import pipeline.transcription as tr

    seen = {}

    def _fake(**kw):
        seen.update(kw)
        return tmp_path / "out" / "a_raw_asr.json"

    monkeypatch.setattr(tr, "run_transcription", _fake)
    tr.transcribe_recording(
        _wav(tmp_path / "a.wav"),
        output_dir=tmp_path / "out",
        engines=["cohere", "breeze"],
        diarization="none",
        language="en",
        engine_languages={"breeze": "auto"},
    )
    assert seen["language"] == "en"
    assert seen["engine_languages"] == {"breeze": "auto"}


def test_cli_transcribe_passes_cancel_token_and_exits_130_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """meeting transcribe 傳入 CancelToken 至 run_transcription，取消時清理暫存提示詞並以 130 離開。"""
    import pipeline.transcription as tr
    from pipeline.cancellation import CancelledError, CancelToken
    from pipeline.cli import main

    prompt_tmp = tmp_path / "auto_prompts.json"
    prompt_tmp.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tr, "compile_glossary_asr_prompts", lambda *a, **kw: prompt_tmp)

    seen: dict = {}

    def _fake(**kw):
        seen.update(kw)
        raise CancelledError("使用者已手動停止處理")

    monkeypatch.setattr(tr, "run_transcription", _fake)
    out_dir = tmp_path / "out"
    code = main([
        "transcribe",
        str(_wav(tmp_path / "a.wav")),
        "--output-dir",
        str(out_dir),
        "--no-correction",
        "--no-summary",
    ])
    assert code == 130
    assert isinstance(seen.get("cancel_token"), CancelToken)
    assert seen["cancel_token"].is_cancelled is True
    assert not prompt_tmp.exists()


def test_cli_transcribe_real_subprocess_sigint_terminates_worker_and_exits_130(
    tmp_path: Path,
) -> None:
    """真實子程序執行 meeting transcribe 並收到 SIGINT，應終止底層子程序、清理暫存並以 130 離開。"""
    import os
    import signal
    import subprocess
    import sys
    import time

    audio = _wav(tmp_path / "meeting.wav")
    out_dir = tmp_path / "out"
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir()
    pid_file = tmp_path / "child.pid"
    ready_file = tmp_path / "ready.flag"

    driver = tmp_path / "run_cli_driver.py"
    driver.write_text(
        f"""\
import subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch

tempfile.tempdir = {str(tmp_dir)!r}
real_popen = subprocess.Popen

def _fake_ffmpeg_popen(cmd, **kwargs):
    proc = real_popen(
        [sys.executable, "-c", "import os, time; Path = __import__('pathlib').Path; Path({str(pid_file)!r}).write_text(str(os.getpid())); Path({str(ready_file)!r}).write_text('1'); time.sleep(30)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return proc

from pipeline.cli import main
with patch("pipeline.audio.subprocess.Popen", side_effect=_fake_ffmpeg_popen):
    rc = main([
        "transcribe",
        {str(audio)!r},
        "--output-dir", {str(out_dir)!r},
        "--engines", "cohere",
        "--diarization", "none",
        "--no-correction",
        "--no-summary",
    ])
sys.exit(rc)
""",
        encoding="utf-8",
    )

    repo_root = str(Path(__file__).resolve().parent.parent)
    env = os.environ.copy()
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")

    proc = subprocess.Popen(
        [sys.executable, str(driver)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        deadline = time.monotonic() + 5.0
        while not ready_file.exists():
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise AssertionError(f"CLI 子程序提早結束 rc={proc.returncode} err={err}")
            assert time.monotonic() < deadline, "等待測試子程序啟動逾時"
            time.sleep(0.02)

        child_pid = int(pid_file.read_text(encoding="utf-8"))
        t0 = time.monotonic()
        proc.send_signal(signal.SIGINT)
        rc = proc.wait(timeout=3.0)
        elapsed = time.monotonic() - t0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    assert rc == 130
    assert elapsed < 2.0
    # 確認底層子程序已被終止（os.kill(pid, 0) 應拋 ProcessLookupError）
    time.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)
    assert list(tmp_dir.iterdir()) == []
    assert not (out_dir / "meeting_raw_asr.json").exists()

