"""Ticket 01：跨平台能力偵測、系統狀態契約與純雲端無 GPU 轉錄放行 API 整合測試。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pipeline import platform_info
from pipeline.glossary.repo import open_job_repo
from pipeline.platform_info import PlatformSnapshot
from pipeline.review_api import create_app


CLOUD_CONFIG = """\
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


def _make_client(tmp_path: Path, config: str = CLOUD_CONFIG) -> tuple[TestClient, list[dict[str, Any]]]:
    cfg = tmp_path / "config.toml"
    cfg.write_text(config, encoding="utf-8")
    db = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(db).close()
    calls: list[dict[str, Any]] = []

    def _transcribe(**kwargs: Any) -> Path:
        calls.append(dict(kwargs))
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
    )
    return TestClient(app), calls


@pytest.mark.parametrize(
    ("os_platform", "accelerator", "expected_is_macos"),
    [
        ("darwin", "mac", True),
        ("win32", "cuda", False),
        ("linux", "cuda", False),
    ],
)
def test_system_status_exposes_cross_platform_fields_and_legacy_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_platform: str,
    accelerator: str,
    expected_is_macos: bool,
) -> None:
    """系統狀態保留舊欄位並新增 os_platform、accelerator、local_asr_ready。"""
    snap = PlatformSnapshot(os_platform=os_platform, accelerator=accelerator)  # type: ignore[arg-type]
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())

    local_cfg = """\
[pipeline]
engines = ["cohere", "breeze", "qwen3"]
diarization = "nemotron3"
"""
    client, _ = _make_client(tmp_path, config=local_cfg)
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200, resp.text
    platform = resp.json()["platform"]
    assert platform["is_macos"] is expected_is_macos
    assert platform["mac_extras_ok"] is True
    assert platform["local_asr_ready"] is True
    assert platform["os_platform"] == os_platform
    assert platform["accelerator"] == accelerator
    assert platform["missing"] == []


def test_system_status_and_recording_allow_pure_cloud_on_windows_cpu(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """無 GPU 的 Windows 在純雲端組合下系統狀態為 green，且可上傳錄音與從錄音重跑。"""
    snap = PlatformSnapshot(os_platform="win32", accelerator="cpu")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)

    client, calls = _make_client(tmp_path, config=CLOUD_CONFIG)

    status = client.get("/api/v1/system/status").json()
    assert status["ready"] == "green"
    assert status["platform"] == {
        "is_macos": False,
        "mac_extras_ok": True,
        "missing": [],
        "os_platform": "win32",
        "accelerator": "cpu",
        "local_asr_ready": True,
    }

    created = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
    )
    assert created.status_code == 202, created.text
    assert len(calls) == 1

    rerun = client.post(
        f"/api/v1/jobs/{created.json()['job_id']}/rerun",
        json={"stage": "from_audio"},
    )
    assert rerun.status_code == 202, rerun.text
    assert len(calls) == 2


def test_recording_and_rerun_return_platform_neutral_503_on_cpu_for_local_engine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """無 GPU 的 Windows 選用本機引擎時，錄音與重跑回 503 且訊息平台中性並指引雲端 ASR。"""
    snap = PlatformSnapshot(os_platform="win32", accelerator="cpu")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)

    client, calls = _make_client(tmp_path, config=CLOUD_CONFIG)

    blocked = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
        data={"engines": "cohere", "timing_engine": "cohere", "diarization": "none"},
    )
    assert blocked.status_code == 503
    detail = blocked.json()["detail"]
    assert "僅支援 macOS Apple Silicon" not in detail
    assert "雲端" in detail
    assert calls == []

    # 先用純雲端建立錄音，再嘗試從錄音重跑改用本機引擎 → 同樣 503
    created = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
    )
    assert created.status_code == 202
    rerun = client.post(
        f"/api/v1/jobs/{created.json()['job_id']}/rerun",
        json={"stage": "from_audio", "engines": ["cohere"], "timing_engine": "cohere", "diarization": "none"},
    )
    assert rerun.status_code == 503
    assert "僅支援 macOS Apple Silicon" not in rerun.json()["detail"]


def test_recording_on_windows_cuda_checks_cuda_packages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows CUDA 具備套件時放行本機引擎，缺 accelerate 時回 503 並列明缺少套件。"""
    snap = PlatformSnapshot(os_platform="win32", accelerator="cuda")
    monkeypatch.setattr(platform_info, "get_platform_snapshot", lambda: snap)

    cfg = """\
[pipeline]
engines = ["cohere", "breeze"]
timing_engine = "cohere"
diarization = "nemotron3"
no_summary = true
no_correction = true
"""
    client, calls = _make_client(tmp_path, config=cfg)

    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: None if name == "accelerate" else object(),
    )
    missing_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
    )
    assert missing_resp.status_code == 503
    assert "accelerate" in missing_resp.json()["detail"]
    assert "僅支援 macOS Apple Silicon" not in missing_resp.json()["detail"]
    assert calls == []

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    ok_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"audio", "audio/mp4")},
    )
    assert ok_resp.status_code == 202, ok_resp.text
    assert len(calls) == 1


def test_asr_settings_builtins_reflect_accelerator_word_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/v1/settings/asr 的 builtins 依實際加速器回報 supports_word_timestamps。"""
    client, _ = _make_client(tmp_path, config=CLOUD_CONFIG)

    monkeypatch.setattr(
        platform_info,
        "get_platform_snapshot",
        lambda: PlatformSnapshot(os_platform="darwin", accelerator="mac"),
    )
    mac_builtins = {item["name"]: item for item in client.get("/api/v1/settings/asr").json()["builtins"]}
    assert mac_builtins["cohere"]["supports_word_timestamps"] is True
    assert mac_builtins["breeze"]["supports_word_timestamps"] is True
    assert mac_builtins["qwen3"]["supports_word_timestamps"] is False

    monkeypatch.setattr(
        platform_info,
        "get_platform_snapshot",
        lambda: PlatformSnapshot(os_platform="win32", accelerator="cuda"),
    )
    cuda_builtins = {item["name"]: item for item in client.get("/api/v1/settings/asr").json()["builtins"]}
    assert cuda_builtins["cohere"]["supports_word_timestamps"] is False
    assert cuda_builtins["breeze"]["supports_word_timestamps"] is False
    assert cuda_builtins["qwen3"]["supports_word_timestamps"] is False

    monkeypatch.setattr(
        platform_info,
        "get_platform_snapshot",
        lambda: PlatformSnapshot(os_platform="win32", accelerator="cpu"),
    )
    cpu_builtins = {item["name"]: item for item in client.get("/api/v1/settings/asr").json()["builtins"]}
    assert set(cpu_builtins) == {"cohere", "breeze", "qwen3"}
    assert cpu_builtins["cohere"]["supports_word_timestamps"] is False
    assert cpu_builtins["breeze"]["supports_word_timestamps"] is False
    assert cpu_builtins["qwen3"]["supports_word_timestamps"] is False
