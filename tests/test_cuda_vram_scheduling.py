"""Ticket 02：CUDA 單卡顯存排程、動態 runtime_label 與多引擎序列保護測試。"""
from __future__ import annotations

import importlib.util
import json
import wave
from pathlib import Path
from struct import pack
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pipeline import platform_info
from pipeline.engines.base import EngineResult
from pipeline.glossary.repo import open_job_repo
from pipeline.platform_info import PlatformSnapshot
from pipeline.raw_asr import read_raw_asr
from pipeline.review_api import create_app


def _make_wav(path: Path, duration_s: float = 0.5) -> None:
    n = int(duration_s * 16000)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pack(f"<{n}h", *([0] * n)))


class _StubEngine:
    supports_biasing = False
    supports_word_timestamps = False

    def __init__(self, name: str) -> None:
        self.name = name
        self._model_id = f"model/{name}"

    def load(self) -> None:
        pass

    def transcribe(self, segments, prompt, language):
        return [EngineResult(s.segment_id, "ok", None, None) for s in segments]

    def release(self) -> None:
        pass


class _NoDiar:
    name = "none"

    def diarize(self, wav_path, num_speakers=None):
        return []


@pytest.mark.parametrize(
    ("os_platform", "accelerator", "expected_label"),
    [
        ("darwin", "mac", "mlx (mac)"),
        ("win32", "cuda", "cuda (win32)"),
        ("linux", "cuda", "cuda (linux)"),
    ],
)
def test_transcribe_recording_sets_dynamic_runtime_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_platform: str,
    accelerator: str,
    expected_label: str,
) -> None:
    """transcribe_recording 依平台快照動態傳入 runtime_label，不再寫死 mlx (mac)。"""
    import pipeline.diarization_backends as db
    import pipeline.engines as eng_mod
    import pipeline.transcription as tr

    snap = PlatformSnapshot(os_platform=os_platform, accelerator=accelerator)  # type: ignore[arg-type]
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(eng_mod, "get_engine", lambda name: _StubEngine(name))
    monkeypatch.setattr(db, "get_backend", lambda name: _NoDiar())

    captured: dict[str, Any] = {}
    monkeypatch.setattr(tr, "run_transcription", lambda **kw: captured.update(kw) or tmp_path / "out.json")

    audio = tmp_path / "a.wav"
    _make_wav(audio)
    tr.transcribe_recording(
        audio,
        output_dir=tmp_path,
        engines=["cohere"],
        diarization="none",
        engine_concurrency=2,
    )
    assert captured["runtime_label"] == expected_label


def test_run_transcription_uses_dynamic_runtime_label_when_omitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_transcription 未顯式傳入 runtime_label 時，依平台快照動態寫入 raw_asr.json。"""
    import pipeline.transcription as tr

    snap = PlatformSnapshot(os_platform="win32", accelerator="cuda")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)

    audio = tmp_path / "a.wav"
    _make_wav(audio)
    out = tr.run_transcription(
        audio,
        engine_list=[_StubEngine("cohere")],
        backend=_NoDiar(),
        output_dir=tmp_path,
    )
    raw = read_raw_asr(out)
    assert raw.engines["cohere"].runtime == "cuda (win32)"


@pytest.mark.parametrize(
    ("os_platform", "accelerator", "engines", "requested", "expected", "expect_log"),
    [
        ("win32", "cuda", ["cohere", "breeze"], 3, 1, True),
        ("linux", "cuda", ["cohere", "breeze", "qwen3"], 3, 1, True),
        ("win32", "cuda", ["cohere", "breeze", "asr:gemini"], 3, 1, True),
        ("win32", "cuda", ["asr:gemini", "asr:openai"], 3, 3, False),
        ("win32", "cuda", ["cohere", "asr:gemini"], 3, 3, False),
        ("darwin", "mac", ["cohere", "breeze"], 3, 3, False),
    ],
)
def test_transcribe_recording_cuda_concurrency_convergence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_platform: str,
    accelerator: str,
    engines: list[str],
    requested: int,
    expected: int,
    expect_log: bool,
) -> None:
    """CUDA 且含 >=2 個本機引擎時收斂併發度為 1 並記日誌；全雲端、單本機或 macOS 保留原值。"""
    import pipeline.diarization_backends as db
    import pipeline.engines as eng_mod
    import pipeline.transcription as tr

    snap = PlatformSnapshot(os_platform=os_platform, accelerator=accelerator)  # type: ignore[arg-type]
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(eng_mod, "get_engine", lambda name: _StubEngine(name))
    monkeypatch.setattr(db, "get_backend", lambda name: _NoDiar())

    captured: dict[str, Any] = {}
    logs: list[str] = []
    monkeypatch.setattr(tr, "run_transcription", lambda **kw: captured.update(kw) or tmp_path / "out.json")

    audio = tmp_path / "a.wav"
    _make_wav(audio)
    tr.transcribe_recording(
        audio,
        output_dir=tmp_path,
        engines=engines,
        diarization="none",
        engine_concurrency=requested,
        log=logs.append,
    )
    assert captured["engine_concurrency"] == expected
    if expect_log:
        assert any("CUDA" in msg and "1" in msg for msg in logs), logs
    else:
        assert logs == []


def test_run_transcription_converges_cuda_multi_local_and_logs_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """直接呼叫 run_transcription 時，CUDA 多本機引擎亦收斂 engine_concurrency=1 並輸出 stderr 日誌。"""
    import pipeline.ensemble as ens
    import pipeline.transcription as tr

    snap = PlatformSnapshot(os_platform="win32", accelerator="cuda")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)

    seen_concurrency: list[int] = []

    def _fake_ensemble(segs, engines, prompts, lang, **kw):
        seen_concurrency.append(kw["engine_concurrency"])
        return {eng.name: [EngineResult(s.segment_id, "ok", None, None) for s in segs] for eng in engines}

    monkeypatch.setattr(ens, "run_ensemble", _fake_ensemble)

    audio = tmp_path / "a.wav"
    _make_wav(audio)
    tr.run_transcription(
        audio,
        engine_list=[_StubEngine("cohere"), _StubEngine("breeze")],
        backend=_NoDiar(),
        output_dir=tmp_path,
        engine_concurrency=3,
    )
    assert seen_concurrency == [1]
    err = capsys.readouterr().err
    assert "CUDA" in err and "1" in err


_API_CONFIG = """\
privacy = "allow-cloud"

[pipeline]
engines = ["asr:remote"]
timing_engine = "asr:remote"
diarization = "none"
no_summary = true
no_correction = true

[asr_providers.remote]
kind = "openai-audio-compat"
base_url = "https://api.example.test/v1"
model = "whisper-1"
supports_word_timestamps = false
"""


def _make_api_client(
    tmp_path: Path,
    *,
    events: list[str],
    llama_manager: Any | None = None,
) -> TestClient:
    cfg = tmp_path / "config.toml"
    cfg.write_text(_API_CONFIG, encoding="utf-8")
    db = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(db).close()

    def _transcribe(**kwargs: Any) -> Path:
        events.append("transcribe")
        output = Path(kwargs["output_dir"])
        output.mkdir(parents=True, exist_ok=True)
        engines = kwargs["engines"]
        result = output / "audio_raw_asr.json"
        result.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "recording": "audio.m4a",
                    "language": kwargs["language"],
                    "diarization_backend": kwargs["diarization"],
                    "asr_prompts_ref": {},
                    "engines": {name: {"model": name, "runtime": "mock", "seconds": 0.1} for name in engines},
                    "segments": [
                        {
                            "segment_id": 0,
                            "start": 0.0,
                            "end": 2.0,
                            "speaker": "SPEAKER_00",
                            "results": {name: {"text": "測試", "words": None, "error": None} for name in engines},
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return result

    app = create_app(
        jobs_db_url=db,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
        transcribe_fn=_transcribe,
        ffprobe_fn=lambda path: 10.0,
        llama_manager=llama_manager,
    )
    return TestClient(app)


class _FakeLlamaManager:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def shutdown_all(self) -> None:
        self._events.append("shutdown_all")


@pytest.mark.parametrize(
    ("os_platform", "accelerator", "engines", "diarization", "expect_shutdown"),
    [
        ("win32", "cuda", "cohere", "none", True),
        ("linux", "cuda", "asr:remote", "nemotron3", True),
        ("win32", "cuda", "asr:remote", "none", False),
        ("darwin", "mac", "cohere", "nemotron3", False),
    ],
)
def test_recording_and_rerun_llama_shutdown_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_platform: str,
    accelerator: str,
    engines: str,
    diarization: str,
    expect_shutdown: bool,
) -> None:
    """CUDA 執行本機引擎或本機說話者辨識前呼叫 shutdown_all()；純雲端與 macOS 不呼叫。"""
    snap = PlatformSnapshot(os_platform=os_platform, accelerator=accelerator)  # type: ignore[arg-type]
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())

    events: list[str] = []
    client = _make_api_client(tmp_path, events=events, llama_manager=_FakeLlamaManager(events))

    expected_events = ["shutdown_all", "transcribe"] if expect_shutdown else ["transcribe"]

    created = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
        data={"engines": engines, "timing_engine": engines, "diarization": diarization},
    )
    assert created.status_code == 202, created.text
    assert events == expected_events

    events.clear()
    rerun = client.post(
        f"/api/v1/jobs/{created.json()['job_id']}/rerun",
        json={
            "stage": "from_audio",
            "engines": [engines],
            "timing_engine": engines,
            "diarization": diarization,
        },
    )
    assert rerun.status_code == 202, rerun.text
    assert events == expected_events


def test_recording_on_cuda_with_no_llama_manager_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """llama_manager 為 None 時，CUDA 本機轉錄仍正常執行不報錯。"""
    snap = PlatformSnapshot(os_platform="win32", accelerator="cuda")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())

    events: list[str] = []
    client = _make_api_client(tmp_path, events=events, llama_manager=None)
    created = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
        data={"engines": "cohere", "timing_engine": "cohere", "diarization": "none"},
    )
    assert created.status_code == 202, created.text
    assert events == ["transcribe"]
