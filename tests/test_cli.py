import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from meeting_pipeline import main, parse_args
from pipeline.models import SpeakerTurn, WordToken


@pytest.fixture(autouse=True)
def _mock_darwin_for_legacy_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """舊版相容入口 meeting_pipeline.py 僅支援 macOS，於跨平台 CI 固定模擬 darwin。"""
    monkeypatch.setattr(sys, "platform", "darwin")

FAKE_WORDS = [
    WordToken(word="我們", start=1.24, end=1.80),
    WordToken(word="確認", start=1.85, end=2.50),
]
FAKE_TURNS = [SpeakerTurn(start=1.0, end=3.0, speaker="SPEAKER_00")]


@pytest.mark.parametrize(
    "argv",
    [
        ["demo.m4a", "--num-speakers", "2", "--min-speakers", "1"],
        ["demo.m4a", "--min-speakers", "4", "--max-speakers", "2"],
        ["demo.m4a", "--num-speakers", "0"],
        [],
        ["demo.m4a", "--summarize-only", "demo_transcript.md"],
        ["--summarize-only", "demo_transcript.md", "--no-summary"],
        ["--summarize-only", "demo_transcript.md", "--language", "en"],
        ["demo.m4a", "--speakers", "SPEAKER_00:王經理"],
        ["demo.txt"],
    ],
    ids=["num-with-min", "min-gt-max", "zero", "no-input", "both-inputs", "summarize-with-no-summary", "summarize-with-language", "bad-speakers", "bad-ext"],
)
def test_parse_args_rejects_invalid_combinations(argv, tmp_path: Path, monkeypatch):
    (tmp_path / "demo.m4a").write_bytes(b"fake")  # 存在的錄音：確保被拒絕的原因是參數本身
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        parse_args(argv)
    assert exc.value.code == 2


def test_main_rejects_missing_recording_before_creating_anything(tmp_path: Path, capsys):
    out_dir = tmp_path / "output"
    with patch("meeting_pipeline.normalized_audio_wav") as mock_norm:
        with pytest.raises(SystemExit) as exc:
            main([str(tmp_path / "missing.m4a"), "--output-dir", str(out_dir)])
    assert exc.value.code == 2
    mock_norm.assert_not_called()
    assert not out_dir.exists()
    assert "找不到錄音" in capsys.readouterr().err


def _run_main(argv: list[str], tmp_path: Path, summary_ok: bool = True):
    with (
        patch("meeting_pipeline.normalized_audio_wav") as mock_norm,
        patch("meeting_pipeline.transcribe_words", return_value=FAKE_WORDS),
        patch("meeting_pipeline.diarize_speakers", return_value=FAKE_TURNS),
        patch("meeting_pipeline.generate_meeting_summary", return_value=summary_ok) as mock_sum,
    ):
        mock_norm.return_value.__enter__.return_value = tmp_path / "temp_16k.wav"
        exit_code = main(argv)
    return exit_code, mock_sum


def test_main_runs_full_pipeline_and_creates_outputs(tmp_path: Path):
    audio = tmp_path / "weekly_sync.m4a"
    audio.write_bytes(b"fake")
    out_dir = tmp_path / "output"
    exit_code, mock_sum = _run_main(
        [str(audio), "--num-speakers", "2", "--speakers", "SPEAKER_00=王經理",
         "--agy-model", "Gemini 3.7 Pro", "--output-dir", str(out_dir)],
        tmp_path,
    )
    assert exit_code == 0
    assert "[王經理] 我們確認" in (out_dir / "weekly_sync.srt").read_text(encoding="utf-8")
    assert (out_dir / "weekly_sync_transcript.md").exists()
    mock_sum.assert_called_once_with(
        out_dir / "weekly_sync_transcript.md",
        out_dir / "weekly_sync_summary.md",
        agy_model="Gemini 3.7 Pro",
    )


def test_main_suffixes_outputs_skips_summary_and_warns_unknown_label(tmp_path: Path, capsys):
    audio = tmp_path / "weekly_sync.m4a"
    audio.write_bytes(b"fake")
    (tmp_path / "weekly_sync.srt").write_text("old", encoding="utf-8")
    exit_code, mock_sum = _run_main(
        [str(audio), "--no-summary", "--speakers", "SPEAKER_03=陳主任"], tmp_path
    )
    assert exit_code == 0
    assert (tmp_path / "weekly_sync.srt").read_text(encoding="utf-8") == "old"
    assert (tmp_path / "weekly_sync_1.srt").exists()
    assert (tmp_path / "weekly_sync_1_transcript.md").exists()
    mock_sum.assert_not_called()
    assert "SPEAKER_03" in capsys.readouterr().err


def test_main_returns_1_when_summary_fails(tmp_path: Path):
    audio = tmp_path / "weekly_sync.m4a"
    audio.write_bytes(b"fake")
    exit_code, _ = _run_main([str(audio)], tmp_path, summary_ok=False)
    assert exit_code == 1
    assert (tmp_path / "weekly_sync.srt").exists()


def test_main_summarize_only_uses_suffixed_summary_path(tmp_path: Path):
    transcript = tmp_path / "weekly_sync_transcript.md"
    transcript.write_text("逐字稿", encoding="utf-8")
    (tmp_path / "weekly_sync_summary.md").write_text("old", encoding="utf-8")
    with patch("meeting_pipeline.generate_meeting_summary", return_value=True) as mock_sum:
        assert main(["--summarize-only", str(transcript)]) == 0
    mock_sum.assert_called_once_with(transcript, tmp_path / "weekly_sync_summary_1.md", agy_model=None)


def test_main_passes_language_to_transcriber(tmp_path: Path):
    audio = tmp_path / "weekly_sync.m4a"
    audio.write_bytes(b"fake")
    with (
        patch("meeting_pipeline.normalized_audio_wav") as mock_norm,
        patch("meeting_pipeline.transcribe_words", return_value=FAKE_WORDS) as mock_transcribe,
        patch("meeting_pipeline.diarize_speakers", return_value=FAKE_TURNS),
    ):
        mock_norm.return_value.__enter__.return_value = tmp_path / "temp_16k.wav"
        exit_code = main([str(audio), "--language", "en", "--no-summary", "--output-dir", str(tmp_path)])
    assert exit_code == 0
    mock_transcribe.assert_called_once_with(tmp_path / "temp_16k.wav", language="en")


def test_compat_cli_subprocess_sigint_exits_130_and_keeps_files(tmp_path: Path):
    """相容入口 meeting_pipeline.py --summarize-only 收到 SIGINT 時應以 130 離開並保留既有輸出。"""
    import http.server
    import json
    import signal
    import subprocess
    import sys
    import threading
    import time

    entered = threading.Event()
    release = threading.Event()

    class HangingHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            entered.set()
            release.wait(timeout=10.0)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HangingHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        cfg = tmp_path / "meeting_stt.toml"
        cfg.write_text(
            f'[providers.cloud_test]\n'
            f'kind = "openai-compat"\n'
            f'base_url = "http://127.0.0.1:{port}/v1"\n'
            f'model = "test-model"\n'
            f'locality = "cloud"\n',
            encoding="utf-8",
        )
        transcript = tmp_path / "weekly_sync_transcript.md"
        transcript.write_text("逐字稿內容", encoding="utf-8")
        import os
        repo_root = str(Path(__file__).resolve().parents[1])
        # 僅覆寫 meeting_pipeline.sys.platform，避免更動全域 sys.platform 導致 Linux 上
        # stdlib urllib.request 嘗試匯入 macOS 專用的 _scproxy 而提早崩潰
        bootstrap = (
            "import sys, types, meeting_pipeline as mp; "
            "mp.sys = types.SimpleNamespace("
            "platform='darwin', stderr=sys.stderr, stdout=sys.stdout, "
            "executable=sys.executable, exit=sys.exit); "
            "sys.exit(mp.main(sys.argv[1:]))"
        )
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                bootstrap,
                "--summarize-only",
                str(transcript),
                "--config",
                str(cfg),
                "--summary-llm",
                "profile:cloud_test",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "PYTHONPATH": repo_root},
        )
        deadline = time.monotonic() + 10.0
        while not entered.wait(timeout=0.05):
            if proc.poll() is not None:
                out, err = proc.communicate(timeout=2.0)
                pytest.fail(
                    f"子程序於送出 POST 前提前退出（returncode={proc.returncode}）\n"
                    f"stdout:\n{out}\nstderr:\n{err}"
                )
            if time.monotonic() >= deadline:
                proc.terminate()
                out, err = proc.communicate(timeout=2.0)
                pytest.fail(
                    f"等待模擬伺服器收到 POST 逾時（10.0s）\n"
                    f"stdout:\n{out}\nstderr:\n{err}"
                )
        time.sleep(0.05)
        t0 = time.monotonic()
        proc.send_signal(signal.SIGINT)
        _stdout, _stderr = proc.communicate(timeout=3.0)
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()

    assert proc.returncode == 130
    assert elapsed < 2.0
    assert transcript.exists()
    assert not (tmp_path / "weekly_sync_summary.md").exists()
    assert list(tmp_path.glob("*.tmp")) == []
