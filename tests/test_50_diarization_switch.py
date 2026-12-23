"""Ticket 50：說話者辨識開關後端、無說話者匯出、CLI 相容與審閱 API 整合測試。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from pipeline.exporters import export_srt, export_transcript_md
from pipeline.glossary.learn import parse_transcript_paragraphs, run_learn
from pipeline.glossary.repo import open_glossary_repo, open_job_repo
from pipeline.models import SubtitleCue


# ── Slice 1：無說話者匯出與軌道 B 詞庫學習相容 ────────────────────────────


def test_export_srt_without_speakers_omits_speaker_prefix(tmp_path: Path) -> None:
    cues = [
        SubtitleCue(index=1, start=0.0, end=2.0, speaker="SPEAKER_00", tokens=["今天", "討論", "零信任"]),
        SubtitleCue(index=2, start=2.5, end=4.5, speaker="SPEAKER_01", tokens=["好的", "沒問題"]),
    ]
    srt_path = tmp_path / "lecture.srt"

    export_srt(cues, srt_path, display_names={"SPEAKER_00": "講者"}, include_speakers=False)

    content = srt_path.read_text(encoding="utf-8")
    assert "[SPEAKER_" not in content
    assert "[講者]" not in content
    assert "00:00:00,000 --> 00:00:02,000\n今天討論零信任\n" in content
    assert "00:00:02,500 --> 00:00:04,500\n好的沒問題\n" in content


def test_export_transcript_md_without_speakers_merges_within_window_and_omits_header_label(
    tmp_path: Path,
) -> None:
    cues = [
        SubtitleCue(index=1, start=0.0, end=10.0, speaker="SPEAKER_00", tokens=["第一段"]),
        SubtitleCue(index=2, start=10.5, end=20.0, speaker="SPEAKER_01", tokens=["同一窗"]),
        SubtitleCue(index=3, start=65.0, end=70.0, speaker="SPEAKER_01", tokens=["超時分段"]),
    ]
    md_path = tmp_path / "lecture_transcript.md"

    export_transcript_md(
        cues,
        md_path,
        display_names={"SPEAKER_00": "王經理"},
        max_paragraph_sec=60.0,
        job_id="11111111-1111-1111-1111-111111111111",
        include_speakers=False,
    )

    content = md_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert lines[0] == "<!-- meeting-job: 11111111-1111-1111-1111-111111111111 -->"
    assert "[SPEAKER_" not in content
    assert "[王經理]" not in content
    assert "**[00:00:00,000 - 00:00:20,000]**" in content
    assert "第一段同一窗" in content
    assert "**[00:01:05,000 - 00:01:10,000]**" in content
    assert "超時分段" in content


def test_learn_parses_and_writes_back_alias_from_speakerless_transcript(tmp_path: Path) -> None:
    job_id = str(uuid.uuid4())
    transcript_path = tmp_path / "solo_transcript.md"
    transcript_text = (
        f"<!-- meeting-job: {job_id} -->\n"
        "**[00:00:00,000 - 00:00:05,000]**\n"
        "我們今天檢視資安署的新規範。\n"
    )
    transcript_path.write_text(transcript_text, encoding="utf-8")

    # 確認純段落解析同時相容無說話者與有說話者標題
    assert parse_transcript_paragraphs(transcript_text) == ["我們今天檢視資安署的新規範。"]
    with_speaker = "**[00:00:00,000 - 00:00:05,000] [王經理]**\n測試文字\n"
    assert parse_transcript_paragraphs(with_speaker) == ["測試文字"]

    g_repo = open_glossary_repo(f"sqlite:///{tmp_path / 'glossary.db'}")
    j_repo = open_job_repo(f"sqlite:///{tmp_path / 'jobs.db'}")
    try:
        term_id = g_repo.add_term("資安署", "資安", "zh", phonetic_pinyin="zi an shu")
        j_repo.create_job(job_id, audio_uri="solo.m4a", domain_tag="資安")
        j_repo.update_llm_corrected_text(job_id, {"0": "我們今天檢視治安署的新規範。"})

        report = run_learn(
            transcript_path,
            g_repo,
            j_repo,
            domain="資安",
            language="zh",
            created_by="tester",
        )
        assert report.exit_code == 0
        assert any(
            a.alias_text == "治安署" and a.canonical_term == "資安署"
            for a in report.added_aliases
        )
        alias = g_repo.get_alias(term_id, "治安署")
        assert alias is not None
        assert alias.is_verified == 1
    finally:
        g_repo.close()
        j_repo.close()


# ── Slice 2：轉錄進度略過 diarizing、import_service 與 CLI 無說話者匯出 ────


def _write_test_wav(path: Path, duration_sec: float = 1.5, sample_rate: int = 16000) -> Path:
    import math
    import struct
    import wave

    n_frames = int(duration_sec * sample_rate)
    samples = [
        int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
        for i in range(n_frames)
    ]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{n_frames}h", *samples))
    return path


class _StubAsrEngine:
    name = "cohere"
    supports_biasing = False
    supports_word_timestamps = True
    _model_id = "stub-cohere"

    def load(self) -> None:
        pass

    def transcribe(self, segments, prompt, language):
        from pipeline.engines.base import EngineResult
        from pipeline.models import WordToken

        out = []
        for seg in segments:
            mid = (seg.start + seg.end) / 2.0
            out.append(
                EngineResult(
                    segment_id=seg.segment_id,
                    text="我們檢視治安署規範",
                    words=[
                        WordToken(word="我們", start=seg.start, end=mid),
                        WordToken(word="檢視治安署規範", start=mid, end=seg.end),
                    ],
                    error=None,
                )
            )
        return out

    def release(self) -> None:
        pass


def test_run_transcription_with_none_backend_skips_diarizing_progress_and_exports_speakerless(
    tmp_path: Path,
) -> None:
    from pipeline.diarization_backends import get_backend
    from pipeline.import_service import ImportRawRequest, run_import_raw
    from pipeline.raw_asr import read_raw_asr
    from pipeline.transcription import run_transcription

    wav_path = _write_test_wav(tmp_path / "solo.wav")
    stages: list[str] = []

    raw_asr_path = run_transcription(
        audio_path=wav_path,
        engine_list=[_StubAsrEngine()],
        backend=get_backend("none"),
        language="zh",
        output_dir=tmp_path / "transcribe_out",
        engine_concurrency=1,
        progress=lambda stage, done, total: stages.append(stage),
    )

    assert "diarizing" not in stages
    assert "transcribing" in stages
    raw_asr = read_raw_asr(raw_asr_path)
    assert raw_asr.diarization_backend == "none"

    res = run_import_raw(
        ImportRawRequest(
            raw_asr_path=raw_asr_path,
            output_dir=tmp_path / "import_out",
            timing_engine="cohere",
            no_summary=True,
            no_correction=True,
            jobs_db_url=f"sqlite:///{tmp_path / 'jobs.db'}",
            json_output=True,
        )
    )
    assert res.exit_code == 0
    srt_text = Path(res.outputs["srt"]).read_text(encoding="utf-8")
    md_text = Path(res.outputs["transcript"]).read_text(encoding="utf-8")
    assert "[SPEAKER_" not in srt_text
    assert "[SPEAKER_" not in md_text
    assert "**[00:00:" in md_text


def test_cli_import_raw_with_none_diarization_exports_speakerless_and_supports_learn(
    tmp_path: Path,
) -> None:
    from pipeline.cli import main as cli_main
    from pipeline.raw_asr import RawAsr, RawEngineInfo, RawEngineResult, RawSegment, RawWordResult, write_raw_asr

    raw_asr_path = tmp_path / "solo_raw_asr.json"
    write_raw_asr(
        raw_asr_path,
        RawAsr(
            recording="solo.m4a",
            language="zh",
            diarization_backend="none",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=0,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="今天介紹治安署新規範",
                            words=[
                                RawWordResult(word="今天介紹", start=0.0, end=1.0),
                                RawWordResult(word="治安署", start=1.0, end=2.0),
                                RawWordResult(word="新規範", start=2.0, end=3.0),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere-stub", runtime="test", seconds=0.1)},
        ),
    )

    jobs_db = tmp_path / "jobs.db"
    glossary_db = tmp_path / "glossary.db"
    g_repo = open_glossary_repo(f"sqlite:///{glossary_db}")
    term_id = g_repo.add_term("資安署", "資安", "zh", phonetic_pinyin="zi an shu")
    g_repo.close()

    out_dir = tmp_path / "cli_out"
    rc = cli_main(
        [
            "import-raw",
            str(raw_asr_path),
            "--output-dir",
            str(out_dir),
            "--timing-engine",
            "cohere",
            "--no-summary",
            "--no-correction",
            "--jobs-db",
            f"sqlite:///{jobs_db}",
            "--domain",
            "資安",
            "--json",
        ]
    )
    assert rc == 0

    srt_text = (out_dir / "solo.srt").read_text(encoding="utf-8")
    md_path = out_dir / "solo_transcript.md"
    md_text = md_path.read_text(encoding="utf-8")
    assert "[SPEAKER_" not in srt_text
    assert "[SPEAKER_" not in md_text
    assert "**[00:00:00,000 - 00:00:03,000]**" in md_text

    # 人工修改無說話者逐字稿並透過 CLI meeting learn 回寫詞庫
    md_path.write_text(md_text.replace("治安署", "資安署"), encoding="utf-8")
    rc_learn = cli_main(
        [
            "learn",
            str(md_path),
            "--glossary-url",
            f"sqlite:///{glossary_db}",
            "--jobs-db",
            f"sqlite:///{jobs_db}",
            "--domain",
            "資安",
            "--json",
        ]
    )
    assert rc_learn == 0

    g_repo2 = open_glossary_repo(f"sqlite:///{glossary_db}")
    try:
        alias = g_repo2.get_alias(term_id, "治安署")
        assert alias is not None
        assert alias.is_verified == 1
    finally:
        g_repo2.close()


# ── Slice 3：流程設定 diarization 驗證與系統狀態檢查 ──────────────────────


def _make_api_app(
    tmp_path: Path,
    *,
    config_toml: str = "",
    transcribe_fn=None,
    mac_env_check_fn=None,
    ffprobe_fn=None,
    sync_exec: bool = True,
):
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_toml, encoding="utf-8")

    return create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        transcribe_fn=transcribe_fn,
        mac_env_check_fn=mac_env_check_fn or (lambda: (True, [])),
        ffprobe_fn=ffprobe_fn or (lambda _p: 3.0),
        job_executor=(lambda fn: fn()) if sync_exec else None,
    )


def test_put_settings_pipeline_validates_diarization_backend(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    client = TestClient(_make_api_app(tmp_path))

    bad = client.put("/api/v1/settings/pipeline", json={"diarization": "pyannote-3.1"})
    assert bad.status_code == 400

    for blank_val in ("", "   "):
        blank = client.put("/api/v1/settings/pipeline", json={"diarization": blank_val})
        assert blank.status_code == 400, f"diarization={blank_val!r} 應回傳 400"

    padded = client.put("/api/v1/settings/pipeline", json={"diarization": " nemotron3 "})
    assert padded.status_code == 200, padded.text
    assert padded.json()["diarization"] == "nemotron3"
    assert padded.json()["effective_diarization"] == "nemotron3"
    assert 'diarization = "nemotron3"' in (tmp_path / "config.toml").read_text(encoding="utf-8")

    for valid_name in ("none", "nemotron3", "pyannote-community-1"):
        ok = client.put("/api/v1/settings/pipeline", json={"diarization": valid_name})
        assert ok.status_code == 200, ok.text
        assert ok.json()["diarization"] == valid_name
        assert ok.json()["effective_diarization"] == valid_name


def test_system_status_none_diarization_is_not_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util
    import platform
    import sys
    from fastapi.testclient import TestClient

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    # 讓所有引擎皆可匯入，僅測試 diarization="none" 不應觸發紅燈
    orig_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a, **kw: object() if name in {"mlx_audio", "mlx_whisper", "qwen3_asr_mlx"} else orig_find_spec(name, *a, **kw),
    )

    app = _make_api_app(tmp_path, config_toml='[pipeline]\ndiarization = "none"\n')
    client = TestClient(app)

    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["diarization"] == {"name": "none", "importable": True, "model_cached": True}
    assert body["ready"] == "green"
    assert not any("說話者辨識" in r for r in body["reasons"])


def test_system_status_pyannote_community_1_checks_importable_and_model_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util
    import platform
    import sys
    from fastapi.testclient import TestClient

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    seen_specs: list[str] = []

    def fake_find_spec(name: str, *a, **kw):
        seen_specs.append(name)
        if name in {"mlx_audio", "mlx_whisper", "qwen3_asr_mlx", "pyannote.audio"}:
            return object()
        return None

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)

    # 在隔離 HOME 建好 HF cache 目錄驗證 model_cached
    cache_repo_dir = (
        tmp_path
        / "fake_home"
        / ".cache"
        / "huggingface"
        / "hub"
        / "models--pyannote--speaker-diarization-community-1"
    )
    cache_repo_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "fake_home"))
    # 若環境有安裝 huggingface_hub，改用假的 scan_cache_dir 以免讀到真實快取
    import sys
    import types

    fake_hf = types.ModuleType("huggingface_hub")
    fake_repo = types.SimpleNamespace(repo_id="pyannote/speaker-diarization-community-1")
    fake_hf.scan_cache_dir = lambda: types.SimpleNamespace(repos=[fake_repo])  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    app = _make_api_app(
        tmp_path,
        config_toml='[pipeline]\ndiarization = "pyannote-community-1"\n',
    )
    client = TestClient(app)
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "pyannote.audio" in seen_specs
    assert body["diarization"] == {
        "name": "pyannote-community-1",
        "importable": True,
        "model_cached": True,
    }
    assert body["ready"] == "green"


# ── Slice 4：POST /recordings、POST /jobs、/segments、/final、/speakers、/rerun ──


def _build_raw_asr_dict(*, diarization_backend: str = "none", text: str = "我們檢視治安署規範") -> dict:
    return {
        "schema_version": 1,
        "recording": "lecture.m4a",
        "language": "zh",
        "diarization_backend": diarization_backend,
        "asr_prompts_ref": {},
        "engines": {
            "breeze": {"model": "breeze-stub", "runtime": "mlx (mac)", "seconds": 0.1},
            "qwen3": {"model": "qwen3-stub", "runtime": "mlx (mac)", "seconds": 0.1},
            "cohere": {"model": "cohere-stub", "runtime": "mlx (mac)", "seconds": 0.1},
        },
        "segments": [
            {
                "segment_id": 0,
                "start": 0.0,
                "end": 3.0,
                "speaker": "SPEAKER_00",
                "results": {
                    "breeze": {
                        "text": text,
                        "words": [
                            {"word": "我們檢視", "start": 0.0, "end": 1.0},
                            {"word": "治安署", "start": 1.0, "end": 2.0},
                            {"word": "規範", "start": 2.0, "end": 3.0},
                        ],
                        "error": None,
                    },
                    "cohere": {
                        "text": text,
                        "words": [
                            {"word": "我們檢視", "start": 0.0, "end": 1.0},
                            {"word": "治安署", "start": 1.0, "end": 2.0},
                            {"word": "規範", "start": 2.0, "end": 3.0},
                        ],
                        "error": None,
                    },
                },
            }
        ],
    }


def test_post_recordings_validates_and_overrides_pipeline_params(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    captured: list[dict] = []

    def fake_transcribe(**kwargs) -> Path:
        captured.append(kwargs)
        out_path = Path(kwargs["output_dir"]) / "raw_asr.json"
        out_path.write_text(
            json.dumps(_build_raw_asr_dict(diarization_backend=kwargs["diarization"]), ensure_ascii=False),
            encoding="utf-8",
        )
        return out_path

    app = _make_api_app(tmp_path, transcribe_fn=fake_transcribe)
    client = TestClient(app)

    def _upload(data: dict):
        return client.post(
            "/api/v1/recordings",
            files={"audio": ("demo.m4a", b"fake-audio-bytes", "audio/mp4")},
            data=data,
        )

    # 非法參數 → 400
    assert _upload({"diarization": "unknown-backend"}).status_code == 400
    assert _upload({"engines": " , "}).status_code == 400
    assert _upload({"engines": "cohere,whisperx"}).status_code == 400
    assert _upload({"engines": "breeze,qwen3", "timing_engine": "cohere"}).status_code == 400
    assert _upload({"engine_concurrency": "0"}).status_code == 400

    # 合法覆寫：去空白去重保序、預設 timing_engine (cohere) 不在 engines 中時自動退回第一個 (breeze)
    resp = _upload(
        {
            "diarization": "none",
            "engines": " breeze , qwen3 , breeze ",
            "engine_concurrency": "2",
            "speakers": "SPEAKER_00=王經理",
            "no_summary": "true",
            "no_correction": "true",
        }
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    assert len(captured) == 1
    assert captured[0]["diarization"] == "none"
    assert captured[0]["engines"] == ["breeze", "qwen3"]
    assert captured[0]["engine_concurrency"] == 2

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["diarization_enabled"] is False
    assert job["request_params"]["diarization"] == "none"
    assert job["request_params"]["engines"] == ["breeze", "qwen3"]
    assert job["request_params"]["timing_engine"] == "breeze"
    assert job["request_params"]["engine_concurrency"] == 2
    assert job["request_params"]["speakers"] is None


def test_post_recordings_diarization_none_end_to_end_final_speakers_and_rerun(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    g_repo = open_glossary_repo(g_url)
    g_repo.add_term("資安署", "資安", "zh", phonetic_pinyin="zi an shu")
    g_repo.close()

    captured: list[dict] = []

    def fake_transcribe(**kwargs) -> Path:
        captured.append(kwargs)
        out_path = Path(kwargs["output_dir"]) / "raw_asr.json"
        out_path.write_text(
            json.dumps(_build_raw_asr_dict(diarization_backend=kwargs["diarization"]), ensure_ascii=False),
            encoding="utf-8",
        )
        return out_path

    app = _make_api_app(tmp_path, transcribe_fn=fake_transcribe)
    client = TestClient(app)

    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("solo.m4a", b"fake-audio", "audio/mp4")},
        data={
            "diarization": "none",
            "speakers": "SPEAKER_00=講者",
            "no_summary": "true",
            "no_correction": "true",
        },
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    # 初次匯出的 SRT 與逐字稿不含說話者標籤
    srt_before = client.get(f"/api/v1/jobs/{job_id}/files/srt").text
    md_before = client.get(f"/api/v1/jobs/{job_id}/files/transcript").text
    assert "[SPEAKER_" not in srt_before
    assert "[講者]" not in srt_before
    assert "[SPEAKER_" not in md_before
    assert "**[00:00:00,000 - 00:00:03,000]**" in md_before

    # GET /segments 回傳 diarization_backend = "none"
    seg_resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert seg_resp.status_code == 200
    assert seg_resp.json()["diarization_backend"] == "none"

    # PUT /speakers → 409 Conflict
    spk_resp = client.put(f"/api/v1/jobs/{job_id}/speakers", json={"SPEAKER_00": "講者"})
    assert spk_resp.status_code == 409
    assert "停用說話者辨識" in spk_resp.json()["detail"]

    # PUT /final 定稿重匯出仍維持無說話者標籤
    final_resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"0": "我們檢視資安署規範"}},
    )
    assert final_resp.status_code == 200, final_resp.text
    assert "transcript" in final_resp.json()["re_exported_kinds"]
    assert "srt" in final_resp.json()["re_exported_kinds"]

    srt_after = client.get(f"/api/v1/jobs/{job_id}/files/srt").text
    md_after = client.get(f"/api/v1/jobs/{job_id}/files/transcript").text
    assert "[SPEAKER_" not in srt_after
    assert "資安署" in srt_after
    assert "[SPEAKER_" not in md_after
    assert "**[00:00:00,000 - 00:00:03,000]**" in md_after
    assert "資安署" in md_after

    # POST /rerun 保留 diarization="none"
    rerun_resp = client.post(f"/api/v1/jobs/{job_id}/rerun")
    assert rerun_resp.status_code == 202, rerun_resp.text
    new_job_id = rerun_resp.json()["job_id"]
    assert captured[-1]["diarization"] == "none"
    new_job = client.get(f"/api/v1/jobs/{new_job_id}").json()
    assert new_job["diarization_enabled"] is False


def test_post_jobs_raw_asr_diarization_none_sets_metadata_and_blocks_speakers(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    app = _make_api_app(tmp_path)
    client = TestClient(app)

    raw_bytes = json.dumps(_build_raw_asr_dict(diarization_backend="none"), ensure_ascii=False).encode("utf-8")
    resp = client.post(
        "/api/v1/jobs",
        files={"raw_asr": ("solo_raw_asr.json", raw_bytes, "application/json")},
        data={
            "speakers": "SPEAKER_00=講者",
            "no_summary": "true",
            "no_correction": "true",
        },
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["diarization_enabled"] is False
    assert job["request_params"]["diarization"] == "none"
    assert job["request_params"]["speakers"] is None

    seg_resp = client.get(f"/api/v1/jobs/{job_id}/segments")
    assert seg_resp.status_code == 200
    assert seg_resp.json()["diarization_backend"] == "none"

    spk_resp = client.put(f"/api/v1/jobs/{job_id}/speakers", json={"SPEAKER_00": "講者"})
    assert spk_resp.status_code == 409

    # 重跑 raw_asr 任務也保留 diarization="none"
    rerun_resp = client.post(f"/api/v1/jobs/{job_id}/rerun")
    assert rerun_resp.status_code == 202, rerun_resp.text
    rerun_job = client.get(f"/api/v1/jobs/{rerun_resp.json()['job_id']}").json()
    assert rerun_job["diarization_enabled"] is False
    assert rerun_job["request_params"]["diarization"] == "none"
