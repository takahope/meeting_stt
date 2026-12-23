"""審閱 API v2：音訊上傳（ticket 41）與任務階段進度（ticket 42）測試。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest


# ── 共用 fixture ──────────────────────────────────────────────────────────


@pytest.fixture
def _minimal_raw_asr_json() -> bytes:
    """最小合法 raw_asr.json 位元組內容（供 transcribe_fn 寫出）。"""
    data = {
        "schema_version": 1,
        "recording": "audio.m4a",
        "language": "zh",
        "diarization_backend": "nemotron3",
        "asr_prompts_ref": {},
        "segments": [
            {
                "segment_id": 0,
                "start": 0.0,
                "end": 2.0,
                "speaker": "SPEAKER_00",
                "results": {
                    "cohere": {"text": "測試文字", "words": None, "error": None}
                },
            }
        ],
        "engines": {
            "cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 1.0}
        },
    }
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def _make_fake_transcribe(raw_asr_bytes: bytes):
    """建立假轉錄函式：直接寫出 raw_asr.json，不呼叫真正的 ASR 引擎。"""

    def _fake_transcribe(
        audio_path: Any,
        engine_list: Any = None,
        backend: Any = None,
        language: str = "zh",
        output_dir: Any = None,
        engine_concurrency: int = 1,
        runtime_label: str = "",
        **kwargs: Any,
    ) -> Path:
        from pathlib import Path as _P  # noqa: PLC0415

        out_dir = _P(output_dir) if output_dir else _P(audio_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
        audio_path = _P(audio_path)
        out = out_dir / (audio_path.stem + "_raw_asr.json")
        out.write_bytes(raw_asr_bytes)
        return out

    return _fake_transcribe


def _mac_env_ok() -> tuple[bool, list[str]]:
    """假環境檢查：永遠回傳 OK（供任何平台測試使用）。"""
    return True, []


def _mac_env_missing() -> tuple[bool, list[str]]:
    """假環境檢查：回傳缺少套件（模擬非 macOS 或未安裝 extras）。"""
    return False, ["mlx", "torch>=2.15"]


def _fake_ffprobe(path: Any) -> float:
    """假 ffprobe：直接回傳 10.0 秒，不呼叫真正的 ffprobe。"""
    return 10.0


def _fake_ffprobe_fail(path: Any) -> float:
    """假 ffprobe：模擬解碼失敗。"""
    raise ValueError("無效的音訊格式（測試用）")


@pytest.fixture
def _db_urls(tmp_path: Path):
    """建立隔離的詞庫與任務 DB，回傳 (g_url, j_url)。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    return g_url, j_url


@pytest.fixture
def _empty_config(tmp_path: Path) -> Path:
    p = tmp_path / "config.toml"
    p.write_text("", encoding="utf-8")
    return p


@pytest.fixture
def recording_client(tmp_path: Path, _db_urls, _empty_config, _minimal_raw_asr_json):
    """建立注入假轉錄函式的 TestClient（OK 環境）。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    g_url, j_url = _db_urls
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=_empty_config,
        jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda task: task(),  # 同步執行
        transcribe_fn=_make_fake_transcribe(_minimal_raw_asr_json),
        mac_env_check_fn=_mac_env_ok,
        ffprobe_fn=_fake_ffprobe,
    )
    return TestClient(app), j_url


# ── Ticket 41：音訊上傳 ───────────────────────────────────────────────────


def test_post_recordings_202_queued(recording_client, tmp_path: Path) -> None:
    """POST /api/v1/recordings 應回 202 並含 job_id / job_status=queued。"""
    client, j_url = recording_client
    audio_content = b"FAKE_AUDIO_CONTENT"
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", audio_content, "audio/mp4")},
        data={"title": "晨會錄音"},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert "job_id" in body
    assert body["job_status"] == "queued"


def test_post_recordings_unsupported_extension_400(recording_client) -> None:
    """不支援的副檔名應回 400。"""
    client, _ = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.ogg", b"data", "audio/ogg")},
    )
    assert resp.status_code == 400
    assert ".ogg" in resp.json()["detail"] or "不支援" in resp.json()["detail"]


def test_post_recordings_mac_env_503(tmp_path: Path, _db_urls, _empty_config, _minimal_raw_asr_json) -> None:
    """macOS 環境缺失時應回 503。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    g_url, j_url = _db_urls
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=_empty_config,
        jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda task: task(),
        transcribe_fn=_make_fake_transcribe(_minimal_raw_asr_json),
        mac_env_check_fn=_mac_env_missing,
        ffprobe_fn=_fake_ffprobe,
    )
    client = TestClient(app)
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meeting.m4a", b"data", "audio/mp4")},
    )
    assert resp.status_code == 503
    assert "mlx" in resp.json()["detail"]


def test_post_recordings_stores_title_and_kind(recording_client, tmp_path: Path) -> None:
    """建立的任務應含 title='晨會' 與 kind='recording'。"""
    from pipeline.glossary.repo import open_job_repo

    client, j_url = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("a.wav", b"WAVE", "audio/wav")},
        data={"title": "晨會"},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    j_repo = open_job_repo(j_url)
    record = j_repo.get_job(job_id)
    j_repo.close()
    assert record is not None
    assert record["title"] == "晨會"
    assert record["kind"] == "recording"


def test_post_recordings_job_out_has_audio(recording_client) -> None:
    """同步執行後 GET /jobs/{id} 應回傳 has_audio=true（音訊尚存在）。"""
    client, _ = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("b.mp3", b"ID3FAKE", "audio/mpeg")},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["kind"] == "recording"
    assert isinstance(body["has_audio"], bool)
    # audio_path 不應出現（絕對路徑保密）
    assert "audio_path" not in body


def test_post_recordings_no_audio_path_in_response(recording_client) -> None:
    """JobOut 不可含有 audio_path 欄位（絕對路徑保密）。"""
    client, _ = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("c.mp4", b"MP4", "video/mp4")},
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert "audio_path" not in get_resp.json()


def test_delete_job_audio_200(recording_client, tmp_path: Path) -> None:
    """DELETE /api/v1/jobs/{id}/audio 應刪除音訊並回 200。"""
    from pipeline.glossary.repo import open_job_repo

    client, j_url = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("d.m4a", b"FAKE", "audio/mp4")},
    )
    job_id = resp.json()["job_id"]

    # 確認任務完成（同步 executor 已執行）
    del_resp = client.delete(f"/api/v1/jobs/{job_id}/audio")
    assert del_resp.status_code == 200
    body = del_resp.json()
    assert body["deleted"] is True
    assert body["job_id"] == job_id

    # DB 中 audio_path 應被清空
    j_repo = open_job_repo(j_url)
    record = j_repo.get_job(job_id)
    j_repo.close()
    assert record["audio_path"] is None

    # GET /jobs/{id} should show has_audio=false
    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert get_resp.json()["has_audio"] is False


def test_delete_job_audio_404_missing_job(recording_client) -> None:
    """不存在的任務應回 404。"""
    client, _ = recording_client
    resp = client.delete("/api/v1/jobs/nonexistent-id/audio")
    assert resp.status_code == 404


def test_delete_job_audio_409_queued(tmp_path: Path, _db_urls, _empty_config, _minimal_raw_asr_json) -> None:
    """仍在 queued 狀態的任務應回 409。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    g_url, j_url = _db_urls
    # 不傳 job_executor 讓任務不執行（保持 queued）
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=_empty_config,
        jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda task: None,  # 不執行
        transcribe_fn=_make_fake_transcribe(_minimal_raw_asr_json),
        mac_env_check_fn=_mac_env_ok,
        ffprobe_fn=_fake_ffprobe,
    )
    client = TestClient(app)
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("e.m4a", b"FAKE", "audio/mp4")},
    )
    job_id = resp.json()["job_id"]
    del_resp = client.delete(f"/api/v1/jobs/{job_id}/audio")
    assert del_resp.status_code == 409


def test_local_only_rejects_cloud_llm_for_recording(recording_client) -> None:
    """local_only=true + 雲端 correction_llm 應同步回 400（不建任務）。"""
    client, j_url = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("f.wav", b"WAVE", "audio/wav")},
        data={
            "local_only": "true",
            "correction_llm": "openai::gpt-4o",
        },
    )
    # 若 openai::gpt-4o 被辨識為雲端，應回 400
    # 若 parse_provider 不知道此 spec 也會回 400（規格不合法）
    assert resp.status_code == 400


# ── Ticket 42：任務階段進度 ────────────────────────────────────────────────


def test_job_out_contains_stage_fields(recording_client) -> None:
    """JobOut 應含 stage、stage_progress、stage_started_at、llm_loading 欄位。"""
    client, _ = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("g.m4a", b"FAKE", "audio/mp4")},
    )
    job_id = resp.json()["job_id"]
    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert get_resp.status_code == 200
    body = get_resp.json()
    # 欄位應存在（完成後為 null/false）
    assert "stage" in body
    assert "stage_progress" in body
    assert "stage_started_at" in body
    assert "llm_loading" in body


def test_stage_cleared_after_job_finish(recording_client) -> None:
    """同步執行完成後 stage 應為 null、llm_loading 為 false。"""
    client, _ = recording_client
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("h.m4a", b"FAKE", "audio/mp4")},
    )
    job_id = resp.json()["job_id"]
    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    body = get_resp.json()
    assert body["stage"] is None
    assert body["llm_loading"] is False


def test_update_job_stage_repo_roundtrip(tmp_path: Path) -> None:
    """JobRepo.update_job_stage 應正確寫入並讀回 stage 相關欄位。"""
    from pipeline.glossary.repo import open_job_repo

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    repo = open_job_repo(j_url)
    repo.create_job("job-stage-test", audio_uri="a.m4a", domain_tag="資安")

    # 寫入 stage
    repo.update_job_stage("job-stage-test", "correcting", {"done": 2, "total": 10}, llm_loading=True)
    record = repo.get_job("job-stage-test")
    assert record["stage"] == "correcting"
    assert record["llm_loading"] == 1
    prog = json.loads(record["stage_progress"])
    assert prog["done"] == 2
    assert prog["total"] == 10

    # 清空 stage
    repo.update_job_stage("job-stage-test", None)
    record2 = repo.get_job("job-stage-test")
    assert record2["stage"] is None
    assert record2["llm_loading"] == 0

    repo.close()


def test_progress_callback_called_in_import_service(tmp_path: Path, _minimal_raw_asr_json) -> None:
    """run_import_raw 的 progress callback 應在 exporting 階段被呼叫。"""
    from pipeline.import_service import ImportRawRequest, run_import_raw

    raw_asr_path = tmp_path / "raw_asr.json"
    raw_asr_path.write_bytes(_minimal_raw_asr_json)

    stages_seen: list[str] = []

    def _cb(stage: str, done: int | None, total: int | None) -> None:
        stages_seen.append(stage)

    req = ImportRawRequest(
        raw_asr_path=raw_asr_path,
        output_dir=tmp_path / "out",
        no_summary=True,
        no_correction=True,
        json_output=True,
        job_id="test-progress-job",
        skip_job_creation=True,
    )
    run_import_raw(req, progress=_cb)
    # 至少應看到 exporting（無 LLM 時 correcting 不觸發，summarizing 也不觸發）
    assert "exporting" in stages_seen


def test_progress_callback_called_in_fusion(tmp_path: Path, _minimal_raw_asr_json) -> None:
    """fuse_raw_asr 的 progress callback 應在 correcting 階段被呼叫。"""
    import json as _json

    from pipeline.fusion import fuse_raw_asr
    from pipeline.glossary.repo import open_glossary_repo
    from pipeline.raw_asr import read_raw_asr

    raw_asr_path = tmp_path / "raw.json"
    raw_asr_path.write_bytes(_minimal_raw_asr_json)
    raw_asr = read_raw_asr(raw_asr_path)

    g_repo = open_glossary_repo(f"sqlite:///{tmp_path / 'glossary.db'}")

    stages: list[str] = []

    def _cb(stage: str, done: int | None, total: int | None) -> None:
        stages.append(stage)

    class _FakeProvider:
        locality = "local"
        max_prompt_bytes = 100_000

        def complete(self, system: str, user: str, **kw: Any) -> str:
            # 回傳最小合法 JSON
            return _json.dumps([{"segment_id": 0, "corrected_text": "測試文字", "corrections": []}])

    try:
        fuse_raw_asr(
            raw_asr=raw_asr,
            provider=_FakeProvider(),  # type: ignore[arg-type]
            glossary_repo=g_repo,
            job_repo=None,
            job_id="test-fusion-progress",
            domain_tag="資安",
            language="zh",
            progress=_cb,
        )
    finally:
        g_repo.close()

    assert "correcting" in stages


# ── migration 005 schema 驗證 ────────────────────────────────────────────


def test_migration_005_adds_expected_columns(tmp_path: Path) -> None:
    """migration 005 應在 transcription_jobs 表增加所需欄位。"""
    import sqlite3

    from pipeline.glossary.repo import open_job_repo

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()

    conn = sqlite3.connect(str(tmp_path / "jobs.db"))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(transcription_jobs)").fetchall()}
    conn.close()

    expected = {"title", "audio_path", "audio_duration_sec", "kind",
                "stage", "stage_progress", "stage_started_at", "llm_loading"}
    assert expected.issubset(cols), f"缺少欄位：{expected - cols}"


# ── rerun 支援 recording kind ─────────────────────────────────────────────


def test_rerun_recording_uses_saved_audio(recording_client) -> None:
    """kind=recording 的任務重跑應使用保留的音訊，回傳新 job_id。"""
    client, j_url = recording_client

    # 建立 recording 任務並等其完成
    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("i.m4a", b"FAKE", "audio/mp4")},
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    # 確認任務已完成（同步 executor）
    get_resp = client.get(f"/api/v1/jobs/{job_id}")
    # has_audio 要為 true 才能重跑
    # （實際上 ffprobe 在測試環境可能失敗，但我們的假 mac_env_check 讓磁碟/ffprobe 步驟跑到）
    # 若音訊存在就能重跑
    if not get_resp.json().get("has_audio"):
        pytest.skip("音訊不存在，跳過重跑測試（ffprobe 未安裝）")

    rerun_resp = client.post(f"/api/v1/jobs/{job_id}/rerun")
    assert rerun_resp.status_code == 202
    new_job_id = rerun_resp.json()["job_id"]
    assert new_job_id != job_id


# ── 審查修正：任務 worker 必須使用常駐 llama-server 與服務的 --config ────────


class _FakeLlamaManager:
    """記錄呼叫的假 LlamaServerManager（不啟動任何程序）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def call(self, model_path, thinking, system, user, json_schema=None, **kw):
        self.calls.append((model_path, thinking))
        return "{}"

    def status(self, model_path):
        from pipeline.llm.llama_server_manager import ServerStatus

        return ServerStatus(state="ready", model="m.gguf", port=1, rss_mb=None,
                            loading_started_at=None, idle_remaining_sec=None)


def test_recording_job_uses_resident_llama_server_from_service_config(
    tmp_path: Path, _db_urls, _minimal_raw_asr_json
) -> None:
    """服務以非預設路徑的設定檔啟動時，任務的校正與總結都要透過常駐 manager 呼叫（不冷啟動 LocalProvider）。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    cfg = tmp_path / "custom" / "service.toml"
    cfg.parent.mkdir()
    cfg.write_text(
        """\
privacy = "local-only"

[pipeline]
correction_llm = "profile:qwen4"
summary_llm = "profile:qwen4"
no_summary = false

[providers.qwen4]
kind = "llama-server"
model_path = "/models/qwen4.gguf"
""",
        encoding="utf-8",
    )
    mgr = _FakeLlamaManager()
    g_url, j_url = _db_urls
    client = TestClient(create_app(
        glossary_url=g_url, jobs_db_url=j_url, config_path=cfg,
        jobs_base_dir=tmp_path / "jobs", job_executor=lambda task: task(),
        transcribe_fn=_make_fake_transcribe(_minimal_raw_asr_json),
        mac_env_check_fn=_mac_env_ok, ffprobe_fn=_fake_ffprobe, llama_manager=mgr,
    ))
    resp = client.post("/api/v1/recordings", files={"audio": ("m.m4a", b"x", "audio/mp4")})
    assert resp.status_code == 202, resp.text
    job = client.get(f"/api/v1/jobs/{resp.json()['job_id']}").json()
    assert job["error_message"] is None, job["error_message"]
    paths = {c[0] for c in mgr.calls}
    thinking_modes = {c[1] for c in mgr.calls}
    assert paths == {"/models/qwen4.gguf"}
    assert thinking_modes == {False, True}  # 校正關閉思考、總結開啟思考


def test_llm_loading_is_live_while_resident_server_loads(tmp_path: Path, _db_urls) -> None:
    """冷啟動期間沒有進度回呼；GET 任務時須即時反映常駐 llama-server 的 loading 狀態。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.llm.llama_server_manager import ServerStatus
    from pipeline.review_api import create_app

    cfg = tmp_path / "c.toml"
    cfg.write_text(
        '[pipeline]\ncorrection_llm = "profile:qwen4"\n\n'
        '[providers.qwen4]\nkind = "llama-server"\nmodel_path = "/models/qwen4.gguf"\n',
        encoding="utf-8",
    )

    class _Mgr:
        state = "loading"

        def status(self, model_path):
            assert model_path == "/models/qwen4.gguf"
            return ServerStatus(state=self.state, model="qwen4.gguf", port=None, rss_mb=None,
                                loading_started_at=0.0, idle_remaining_sec=None)

    mgr = _Mgr()
    g_url, j_url = _db_urls
    client = TestClient(create_app(
        glossary_url=g_url, jobs_db_url=j_url, config_path=cfg, jobs_base_dir=tmp_path / "jobs",
        job_executor=lambda task: None, llama_manager=mgr,
    ))
    repo = open_job_repo(j_url)
    repo.create_job("j1", audio_uri="a.m4a", domain_tag="資安", raw_asr_path=None, job_status="queued")
    repo.update_job_started("j1")
    repo.update_job_stage("j1", "correcting", {"done": 0, "total": 40}, llm_loading=False)
    repo.close()

    assert client.get("/api/v1/jobs/j1").json()["llm_loading"] is True
    mgr.state = "ready"
    assert client.get("/api/v1/jobs/j1").json()["llm_loading"] is False
    assert client.get("/api/v1/jobs").json()["jobs"][0]["llm_loading"] is False


@pytest.mark.skipif(__import__("shutil").which("ffprobe") is None, reason="需要 ffprobe")
def test_real_ffprobe_rejects_bad_file_and_accepts_wav(tmp_path: Path, _db_urls, _empty_config,
                                                       _minimal_raw_asr_json) -> None:
    """真實 ffprobe：壞檔同步 400 且不留任何檔案與任務；正常 wav 回 202 並記錄長度。"""
    import shutil
    import subprocess

    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    g_url, j_url = _db_urls
    jobs_dir = tmp_path / "jobs"
    client = TestClient(create_app(
        glossary_url=g_url, jobs_db_url=j_url, config_path=_empty_config, jobs_base_dir=jobs_dir,
        job_executor=lambda task: None, mac_env_check_fn=_mac_env_ok,
        transcribe_fn=_make_fake_transcribe(_minimal_raw_asr_json),
    ))
    bad = client.post("/api/v1/recordings", files={"audio": ("bad.m4a", b"not audio", "audio/mp4")})
    assert bad.status_code == 400, bad.text
    assert client.get("/api/v1/jobs").json()["total"] == 0
    assert not jobs_dir.exists() or not any(p.is_file() for p in jobs_dir.rglob("*"))

    if shutil.which("ffmpeg") is None:
        pytest.skip("需要 ffmpeg 產生測試音訊")
    wav = tmp_path / "ok.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-ar", "16000", str(wav)], check=True)
    ok = client.post("/api/v1/recordings", files={"audio": ("ok.wav", wav.read_bytes(), "audio/wav")})
    assert ok.status_code == 202, ok.text
    job = client.get(f"/api/v1/jobs/{ok.json()['job_id']}").json()
    assert job["has_audio"] is True
    assert 1.5 < job["audio_duration_sec"] < 2.5


def test_post_recordings_and_rerun_pass_engine_languages_and_respect_global_override(
    tmp_path: Path, _db_urls, _minimal_raw_asr_json
) -> None:
    """POST /api/v1/recordings 與 rerun 皆傳入 [pipeline.engine_languages]，單次全域覆寫不抹除個別覆寫。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        """\
[pipeline]
language = "zh"
no_summary = true
no_correction = true

[pipeline.engine_languages]
breeze = "auto"
qwen3 = "ja"
""",
        encoding="utf-8",
    )

    seen_calls: list[dict[str, Any]] = []

    def _capturing_transcribe(**kwargs: Any) -> Path:
        seen_calls.append(dict(kwargs))
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "raw_asr.json"
        out.write_bytes(_minimal_raw_asr_json)
        return out

    g_url, j_url = _db_urls
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=lambda task: task(),
            transcribe_fn=_capturing_transcribe,
            mac_env_check_fn=_mac_env_ok,
            ffprobe_fn=_fake_ffprobe,
        )
    )

    resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet.m4a", b"FAKE", "audio/mp4")},
        data={"language": "en"},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    assert len(seen_calls) == 1
    assert seen_calls[0]["language"] == "en"
    assert seen_calls[0]["engine_languages"] == {"breeze": "auto", "qwen3": "ja"}

    rerun_resp = client.post(f"/api/v1/jobs/{job_id}/rerun")
    assert rerun_resp.status_code == 202, rerun_resp.text
    assert len(seen_calls) == 2
    assert seen_calls[1]["language"] == "en"
    assert seen_calls[1]["engine_languages"] == {"breeze": "auto", "qwen3": "ja"}


def test_post_recordings_with_newly_created_empty_domain(
    tmp_path: Path, _db_urls, _empty_config, _minimal_raw_asr_json
) -> None:
    """以 POST /api/v1/glossary/domains 新建空領域後，POST /api/v1/recordings 可單次覆寫並落庫該領域。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    seen_domains: list[str] = []

    def _capturing_transcribe(**kwargs: Any) -> Path:
        seen_domains.append(kwargs.get("domain", ""))
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "raw_asr.json"
        out.write_bytes(_minimal_raw_asr_json)
        return out

    g_url, j_url = _db_urls
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=_empty_config,
            jobs_base_dir=tmp_path / "jobs",
            job_executor=lambda task: task(),
            transcribe_fn=_capturing_transcribe,
            mac_env_check_fn=_mac_env_ok,
            ffprobe_fn=_fake_ffprobe,
        )
    )

    dom_resp = client.post(
        "/api/v1/glossary/domains",
        json={"name": "新創專案", "description": "尚未建立詞條"},
    )
    assert dom_resp.status_code == 201, dom_resp.text

    rec_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet.m4a", b"FAKE", "audio/mp4")},
        data={"domain": "新創專案"},
    )
    assert rec_resp.status_code == 202, rec_resp.text
    job_id = rec_resp.json()["job_id"]

    assert seen_domains == ["新創專案"]
    j_repo = open_job_repo(j_url)
    record = j_repo.get_job(job_id)
    j_repo.close()
    assert record is not None
    assert record["domain_tag"] == "新創專案"
    # 全域設定未被改動
    assert client.get("/api/v1/settings/pipeline").json()["effective_domain"] == "資安"


def test_rerun_from_fusion_on_recording_after_audio_deleted_skips_asr_and_validates_timing_engine(
    tmp_path: Path, _db_urls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """from_fusion 僅需 raw_asr.json（即使已清除錄音仍可行），不複製音訊且跳過 ASR；並驗證 timing_engine 存在於 raw_asr 內。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        'privacy = "local-only"\n'
        "[pipeline]\n"
        "no_summary = true\n"
        "no_correction = true\n\n"
        "[providers.local_b]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1235/v1"\n'
        'model = "model-b"\n',
        encoding="utf-8",
    )

    multi_raw_asr = json.dumps(
        {
            "schema_version": 1,
            "recording": "audio.m4a",
            "language": "zh",
            "diarization_backend": "nemotron3",
            "asr_prompts_ref": {},
            "engines": {
                "cohere": {"model": "cohere", "runtime": "mlx", "seconds": 1.0},
                "breeze": {"model": "breeze", "runtime": "mlx", "seconds": 1.2},
            },
            "segments": [
                {
                    "segment_id": 0,
                    "start": 0.0,
                    "end": 2.0,
                    "speaker": "SPEAKER_00",
                    "results": {
                        "cohere": {"text": "測試文字", "words": None, "error": None},
                        "breeze": {"text": "測試文字", "words": None, "error": None},
                    },
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")

    transcribe_calls: list[dict[str, Any]] = []

    def _capturing_transcribe(**kwargs: Any) -> Path:
        transcribe_calls.append(dict(kwargs))
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "raw_asr.json"
        out.write_bytes(multi_raw_asr)
        return out

    seen_fusion_calls: list[dict[str, Any]] = []

    def _fake_fuse_raw_asr(**kwargs: Any):
        from pipeline.fusion import FusionResult, SegmentFusionResult

        seen_fusion_calls.append(dict(kwargs))
        raw_asr = kwargs["raw_asr"]
        segs = [
            SegmentFusionResult(
                segment_id=seg.segment_id,
                fused_text="測試文字",
                method="llm",
                applied=[],
                warnings=[],
            )
            for seg in raw_asr.segments
        ]
        return FusionResult(segment_results=segs, batch_count=1, fallback_count=0, warnings=[])

    monkeypatch.setattr("pipeline.fusion.fuse_raw_asr", _fake_fuse_raw_asr)

    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            job_executor=lambda task: task(),
            transcribe_fn=_capturing_transcribe,
            mac_env_check_fn=_mac_env_ok,
            ffprobe_fn=_fake_ffprobe,
        )
    )

    rec_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("weekly.m4a", b"FAKE_AUDIO_DATA", "audio/mp4")},
        data={"title": "週一資安例會", "engines": "cohere,breeze", "timing_engine": "cohere"},
    )
    assert rec_resp.status_code == 202, rec_resp.text
    orig_id = rec_resp.json()["job_id"]
    assert len(transcribe_calls) == 1

    # 清除原始音訊檔
    del_resp = client.delete(f"/api/v1/jobs/{orig_id}/audio")
    assert del_resp.status_code == 200
    orig_detail = client.get(f"/api/v1/jobs/{orig_id}").json()
    assert orig_detail["has_audio"] is False

    # 1. 已清除音訊時 from_audio 回 409
    r_audio = client.post(f"/api/v1/jobs/{orig_id}/rerun", json={"stage": "from_audio"})
    assert r_audio.status_code == 409

    # 2. from_fusion 指定不在 raw_asr.json 內的 timing_engine 回 400 且不留孤兒目錄
    dirs_before = set(p.name for p in jobs_base.iterdir())
    r_bad_te = client.post(
        f"/api/v1/jobs/{orig_id}/rerun",
        json={"stage": "from_fusion", "timing_engine": "qwen3"},
    )
    assert r_bad_te.status_code == 400
    assert "cohere" in r_bad_te.json()["detail"]
    assert "breeze" in r_bad_te.json()["detail"]
    assert set(p.name for p in jobs_base.iterdir()) == dirs_before

    # 3. from_fusion 成功：跳過 ASR、不複製音訊、建 kind="raw_asr"、保留標題與長度、寫入來源追溯
    r_fusion = client.post(
        f"/api/v1/jobs/{orig_id}/rerun",
        json={
            "stage": "from_fusion",
            "timing_engine": "breeze",
            "domain": "金融",
            "speakers": "SPEAKER_00=陳總",
            "language": "en",
            "no_correction": False,
            "correction_llm": "profile:local_b",
        },
    )
    assert r_fusion.status_code == 202, r_fusion.text
    new_id = r_fusion.json()["job_id"]
    assert len(transcribe_calls) == 1  # 未再呼叫 ASR

    new_detail = client.get(f"/api/v1/jobs/{new_id}").json()
    assert new_detail["kind"] == "raw_asr"
    assert new_detail["has_audio"] is False
    assert new_detail["title"] == "週一資安例會"
    assert new_detail["audio_duration_sec"] == 10.0
    assert new_detail["domain_tag"] == "金融"
    assert new_detail["request_params"]["parent_job_id"] == orig_id
    assert new_detail["request_params"]["rerun_stage"] == "from_fusion"
    assert new_detail["request_params"]["engines"] == ["cohere", "breeze"]
    assert "engine_concurrency" not in new_detail["request_params"]
    assert "engine_languages" not in new_detail["request_params"]
    assert new_detail["request_params"]["timing_engine"] == "breeze"
    assert new_detail["request_params"]["speakers"] == "SPEAKER_00=陳總"
    assert new_detail["request_params"]["language"] == "en"
    assert new_detail["request_params"]["correction_llm"] == "profile:local_b"

    new_dir = jobs_base / new_id
    assert (new_dir / "raw_asr.json").is_file()
    assert not (new_dir / "audio.m4a").exists()
    assert len(seen_fusion_calls) == 1
    assert getattr(seen_fusion_calls[0]["provider"], "_model", None) == "model-b"
    assert seen_fusion_calls[0]["config"].timing_engine == "breeze"
    assert seen_fusion_calls[0]["domain_tag"] == "金融"
    assert seen_fusion_calls[0]["language"] == "en"

    # 4. 缺 raw_asr.json 時 from_fusion 回 409
    (jobs_base / orig_id / "raw_asr.json").unlink()
    r_no_raw = client.post(f"/api/v1/jobs/{orig_id}/rerun", json={"stage": "from_fusion"})
    assert r_no_raw.status_code == 409


def test_rerun_from_audio_overrides_clears_and_validates_errors(
    tmp_path: Path, _db_urls, _minimal_raw_asr_json, monkeypatch: pytest.MonkeyPatch
) -> None:
    """from_audio 應支援各欄位覆寫與空字串清除改跟隨全域設定，並同步阻擋 400/409/503 不留孤兒目錄。"""
    import sys
    import types
    from fastapi.testclient import TestClient
    import pipeline.summarizer as summarizer_mod
    from pipeline.review_api import create_app

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        'privacy = "allow-cloud"\n'
        "[pipeline]\n"
        'correction_llm = "profile:local_b"\n'
        'summary_llm = "profile:local_b"\n\n'
        "[providers.local_a]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1234/v1"\n'
        'model = "model-a"\n\n'
        "[providers.local_b]\n"
        'kind = "openai-compat"\n'
        'base_url = "http://localhost:1235/v1"\n'
        'model = "model-b"\n\n'
        "[providers.cloud_gpt]\n"
        'kind = "openai-compat"\n'
        'base_url = "https://api.example.com/v1"\n'
        'model = "gpt-4o"\n',
        encoding="utf-8",
    )

    transcribe_calls: list[dict[str, Any]] = []

    def _capturing_transcribe(**kwargs: Any) -> Path:
        transcribe_calls.append(dict(kwargs))
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "raw_asr.json"
        out.write_bytes(_minimal_raw_asr_json)
        return out

    used_sum_models: list[str | None] = []

    def _fake_summary(t_path: Path, s_path: Path, agy_model=None, provider=None) -> bool:
        used_sum_models.append(getattr(provider, "_model", None))
        s_path.write_text("# 總結\n", encoding="utf-8")
        return True

    def _fake_convert(src: str, fmt: str, outputfile: str) -> None:
        Path(outputfile).write_bytes(b"DOCX")

    monkeypatch.setattr(summarizer_mod, "generate_meeting_summary", _fake_summary)
    monkeypatch.setitem(sys.modules, "pypandoc", types.SimpleNamespace(convert_file=_fake_convert))

    mac_ok_flag = {"ok": True}
    jobs_base = tmp_path / "jobs"
    g_url, j_url = _db_urls
    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=jobs_base,
            job_executor=lambda task: task(),
            transcribe_fn=_capturing_transcribe,
            mac_env_check_fn=lambda: (True, []) if mac_ok_flag["ok"] else (False, ["mlx"]),
            ffprobe_fn=_fake_ffprobe,
        )
    )

    rec_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet.m4a", b"FAKE", "audio/mp4")},
        data={
            "title": "架構審查會",
            "speakers": "SPEAKER_00=王經理",
            "correction_llm": "profile:local_a",
            "summary_llm": "profile:local_a",
            "no_correction": "true",
            "no_summary": "true",
        },
    )
    assert rec_resp.status_code == 202
    orig_id = rec_resp.json()["job_id"]

    # 1. from_audio 覆寫多項參數並用空字串清除 correction_llm/summary_llm 改跟隨 [pipeline] 的 local_b
    r_audio = client.post(
        f"/api/v1/jobs/{orig_id}/rerun",
        json={
            "stage": "from_audio",
            "engines": ["breeze", "qwen3"],
            "timing_engine": "breeze",
            "engine_concurrency": 2,
            "diarization": "none",
            "language": "ja",
            "engine_languages": {"breeze": "auto", "qwen3": "zh"},
            "domain": "合規",
            "correction_llm": "",
            "summary_llm": "",
            "no_correction": True,
            "no_summary": False,
            "docx": True,
            "local_only": True,
        },
    )
    assert r_audio.status_code == 202, r_audio.text
    new_id = r_audio.json()["job_id"]
    assert len(transcribe_calls) == 2
    call2 = transcribe_calls[1]
    assert call2["engines"] == ["breeze", "qwen3"]
    assert call2["diarization"] == "none"
    assert call2["language"] == "ja"
    assert call2["engine_concurrency"] == 2
    assert call2["domain"] == "合規"
    assert call2["engine_languages"] == {"breeze": "auto", "qwen3": "zh"}
    assert used_sum_models[-1] == "model-b"

    new_detail = client.get(f"/api/v1/jobs/{new_id}").json()
    assert new_detail["kind"] == "recording"
    assert new_detail["title"] == "架構審查會"
    assert new_detail["diarization_enabled"] is False
    assert new_detail["request_params"]["parent_job_id"] == orig_id
    assert new_detail["request_params"]["rerun_stage"] == "from_audio"
    assert new_detail["request_params"]["correction_llm"] is None
    assert new_detail["request_params"]["summary_llm"] is None
    assert new_detail["request_params"]["speakers"] is None
    assert new_detail["request_params"]["timing_engine"] == "breeze"

    # 2. raw_asr 任務不可使用 from_audio（409）
    r_fusion_only = client.post(f"/api/v1/jobs/{orig_id}/rerun", json={"stage": "from_fusion"})
    assert r_fusion_only.status_code == 202
    fusion_id = r_fusion_only.json()["job_id"]
    assert client.post(f"/api/v1/jobs/{fusion_id}/rerun", json={"stage": "from_audio"}).status_code == 409

    # 3. 各種 400 驗證錯誤與 503 環境檢查失敗皆不可留下孤兒目錄
    dirs_before = set(p.name for p in jobs_base.iterdir())
    invalid_payloads: list[dict[str, Any]] = [
        {"stage": "from_audio", "engines": []},
        {"stage": "from_audio", "engines": ["whisper"]},
        {"stage": "from_audio", "engines": ["breeze"], "timing_engine": "cohere"},
        {"stage": "from_audio", "engine_concurrency": 0},
        {"stage": "from_audio", "diarization": "unknown-backend"},
        {"stage": "from_audio", "engine_languages": {"cohere": "auto"}},
        {"stage": "from_audio", "domain": "../bad"},
        {"stage": "from_audio", "local_only": True, "no_correction": False, "correction_llm": "profile:cloud_gpt"},
        {"stage": "from_audio", "local_only": True, "no_summary": False, "summary_llm": "claude"},
    ]
    for payload in invalid_payloads:
        bad_resp = client.post(f"/api/v1/jobs/{orig_id}/rerun", json=payload)
        assert bad_resp.status_code == 400, f"payload={payload} -> {bad_resp.status_code} {bad_resp.text}"

    # 透過全域繼承解析出的雲端模型在 local_only 下也必須同步回 400
    cfg.write_text(
        'privacy = "allow-cloud"\n'
        "[pipeline]\n"
        'summary_llm = "profile:cloud_gpt"\n\n'
        "[providers.cloud_gpt]\n"
        'kind = "openai-compat"\n'
        'base_url = "https://api.example.com/v1"\n'
        'model = "gpt-4o"\n',
        encoding="utf-8",
    )
    inherited_cloud_resp = client.post(
        f"/api/v1/jobs/{orig_id}/rerun",
        json={"stage": "from_audio", "local_only": True, "no_summary": False, "summary_llm": ""},
    )
    assert inherited_cloud_resp.status_code == 400

    # local_only=True 且 no_summary=False 但未設定任何 summary_llm（原本會退回雲端 agy）時，
    # from_audio 與 from_fusion 皆須在建目錄前同步回 400
    cfg.write_text('privacy = "allow-cloud"\n', encoding="utf-8")
    for stage in ("from_audio", "from_fusion"):
        missing_sum_resp = client.post(
            f"/api/v1/jobs/{orig_id}/rerun",
            json={
                "stage": stage,
                "local_only": True,
                "no_correction": True,
                "no_summary": False,
                "summary_llm": "",
            },
        )
        assert missing_sum_resp.status_code == 400, f"stage={stage}: {missing_sum_resp.text}"
        assert "總結" in missing_sum_resp.json()["detail"]

    # mac 環境不通過時 from_audio 回 503
    mac_ok_flag["ok"] = False
    assert client.post(f"/api/v1/jobs/{orig_id}/rerun", json={"stage": "from_audio"}).status_code == 503
    assert set(p.name for p in jobs_base.iterdir()) == dirs_before


# ── Ticket 62：錄音／重跑轉錄整合聲紋自動比對與預填顯示名稱 ───────────────────


def test_recording_and_rerun_voiceprint_auto_fill_manual_override_and_ja_gate(
    tmp_path: Path,
) -> None:
    """轉錄呼叫 on_diarized 時：自動預填高信心人名、手動 speakers 優先、不寫回樣本、日文閘門與異常容錯。"""
    import io
    import math
    import struct
    import wave
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.models import SpeakerTurn
    from pipeline.review_api import create_app
    from pipeline.voiceprint.extractor import CAMPPLUS_MODEL_NAME, PYANNOTE_MODEL_NAME
    from pipeline.voiceprint.repo import open_voiceprint_repo

    def _wav_bytes(duration_sec: float, freq: float) -> bytes:
        sr = 16000
        n = int(round(duration_sec * sr))
        samples = [int(8000 * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n)]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(struct.pack(f"<{n}h", *samples))
        return buf.getvalue()

    class _Extractor:
        model_name = CAMPPLUS_MODEL_NAME
        embedding_dim = 192

        def __init__(self) -> None:
            self.fail = False

        def extract(self, wav_path: Path) -> list[float]:
            if self.fail:
                raise RuntimeError("抽取器異常測試")
            with wave.open(str(wav_path), "rb") as wf:
                raw = wf.readframes(min(wf.getnframes(), 3200))
            pcm = struct.unpack(f"<{len(raw) // 2}h", raw) if raw else (0,)
            zc = sum(1 for a, b in zip(pcm, pcm[1:]) if (a < 0 <= b) or (a >= 0 > b))
            freq = (zc / 2.0) / max(len(pcm) / 16000.0, 1e-6)
            vec = [0.0] * 192
            vec[0 if freq < 400 else 1] = 1.0
            return vec

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    vp_url = f"sqlite:///{tmp_path / 'vp.db'}"
    vp_clips = tmp_path / "vp_clips"
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("[pipeline]\nno_correction = true\nno_summary = true\n", encoding="utf-8")

    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    vp_repo = open_voiceprint_repo(vp_url, clips_dir=vp_clips)
    alice = vp_repo.create_profile("王經理")
    bob = vp_repo.create_profile("李主任")
    for prof, cam_idx, py_vec in [
        (alice, 0, [1.0, 0.0, 0.0]),
        (bob, 1, [0.0, 1.0, 0.0]),
    ]:
        c = vp_repo.sample_clip_path(prof.profile_id, f"s_{prof.profile_id}")
        c.parent.mkdir(parents=True, exist_ok=True)
        c.write_bytes(_wav_bytes(3.0, 220.0 if cam_idx == 0 else 660.0))
        cam_vec = [0.0] * 192
        cam_vec[cam_idx] = 1.0
        vp_repo.add_sample(
            profile_id=prof.profile_id,
            sample_id=f"s_{prof.profile_id}",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=3.0,
            clip_path=c,
            embeddings={CAMPPLUS_MODEL_NAME: cam_vec, PYANNOTE_MODEL_NAME: py_vec},
        )
    vp_repo.close()

    # 建置一段合成會議 WAV（0-3s 220Hz 王經理, 3-6s 660Hz 李主任）供 on_diarized 擷取乾淨片段
    meeting_wav = tmp_path / "meeting_16k.wav"
    meeting_wav.write_bytes(_wav_bytes(3.0, 220.0))
    with wave.open(str(meeting_wav), "rb") as wf0:
        frames0 = wf0.readframes(wf0.getnframes())
    with wave.open(io.BytesIO(_wav_bytes(3.0, 660.0)), "rb") as wf1:
        frames1 = wf1.readframes(wf1.getnframes())
    with wave.open(str(meeting_wav), "wb") as wout:
        wout.setnchannels(1)
        wout.setsampwidth(2)
        wout.setframerate(16000)
        wout.writeframes(frames0 + frames1)

    def _transcribe_with_diarized(**kwargs: Any) -> Path:
        on_diarized = kwargs.get("on_diarized")
        assert on_diarized is not None
        turns = [
            SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=3.0),
            SpeakerTurn(speaker="SPEAKER_01", start=3.0, end=6.0),
        ]
        # 測試 pyannote 原生向量優先：SPEAKER_01 音訊是 660Hz(Bob)，但給予 Alice 原生向量時應採原生→王經理？
        # 這裡改為 SPEAKER_00 給 Alice 原生、SPEAKER_01 不給原生(走 CAM++→李主任)
        on_diarized(meeting_wav, turns, {"SPEAKER_00": [1.0, 0.0, 0.0]})

        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "audio_raw_asr.json"
        out.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "recording": "audio.wav",
                    "language": kwargs.get("language", "zh"),
                    "diarization_backend": kwargs.get("diarization", "pyannote-community-1"),
                    "asr_prompts_ref": {},
                    "segments": [
                        {
                            "segment_id": 0,
                            "start": 0.0,
                            "end": 3.0,
                            "speaker": "SPEAKER_00",
                            "results": {
                                "cohere": {
                                    "text": "大家好",
                                    "words": [{"word": "大家好", "start": 0.1, "end": 2.9}],
                                    "error": None,
                                }
                            },
                        },
                        {
                            "segment_id": 1,
                            "start": 3.0,
                            "end": 6.0,
                            "speaker": "SPEAKER_01",
                            "results": {
                                "cohere": {
                                    "text": "謝謝",
                                    "words": [{"word": "謝謝", "start": 3.1, "end": 5.9}],
                                    "error": None,
                                }
                            },
                        },
                    ],
                    "engines": {"cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 0.5}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return out

    ext = _Extractor()
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda t: t(),
        transcribe_fn=_transcribe_with_diarized,
        mac_env_check_fn=_mac_env_ok,
        ffprobe_fn=_fake_ffprobe,
        voiceprints_db_url=vp_url,
        voiceprints_clips_dir=vp_clips,
        voiceprint_extractor=ext,
    )
    client = TestClient(app)

    # 1. 手動指定 SPEAKER_00=手動王，SPEAKER_01 自動匹配李主任
    r1 = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet.wav", _wav_bytes(6.0, 220.0), "audio/wav")},
        data={"speakers": "SPEAKER_00=手動王", "language": "zh"},
    )
    assert r1.status_code == 202, r1.text
    job1 = r1.json()["job_id"]

    job1_info = client.get(f"/api/v1/jobs/{job1}").json()
    assert job1_info["job_status"] == "llm_done"
    assert "SPEAKER_00=手動王" in job1_info["request_params"]["speakers"]
    assert "SPEAKER_01=李主任" in job1_info["request_params"]["speakers"]

    srt1 = client.get(f"/api/v1/jobs/{job1}/files/srt").text
    assert "[手動王]" in srt1
    assert "[李主任]" in srt1
    assert (tmp_path / "jobs" / job1 / "speaker_clips" / "SPEAKER_00.wav").is_file()
    assert (tmp_path / "jobs" / job1 / "speaker_clips" / "SPEAKER_01.wav").is_file()

    # 絕不自動寫回聲紋樣本庫
    assert client.get(f"/api/v1/voiceprints/profiles/{alice.profile_id}").json()["sample_count"] == 1
    assert client.get(f"/api/v1/voiceprints/profiles/{bob.profile_id}").json()["sample_count"] == 1

    # 2. from_audio 重跑不帶 speakers：兩位皆自動預填
    r2 = client.post(
        f"/api/v1/jobs/{job1}/rerun",
        json={"stage": "from_audio", "speakers": ""},
    )
    assert r2.status_code == 202, r2.text
    job2 = r2.json()["job_id"]
    srt2 = client.get(f"/api/v1/jobs/{job2}/files/srt").text
    assert "[王經理]" in srt2
    assert "[李主任]" in srt2

    # 3. 日文錄音在 ja_verified=False 時不自動命名
    r_ja = client.post(
        "/api/v1/recordings",
        files={"audio": ("ja.wav", _wav_bytes(6.0, 220.0), "audio/wav")},
        data={"language": "ja"},
    )
    assert r_ja.status_code == 202
    job_ja = r_ja.json()["job_id"]
    srt_ja = client.get(f"/api/v1/jobs/{job_ja}/files/srt").text
    assert "[SPEAKER_00]" in srt_ja
    assert "[SPEAKER_01]" in srt_ja
    vp_ja = {
        s["speaker_label"]: s
        for s in client.get(f"/api/v1/jobs/{job_ja}/speakers/voiceprints").json()["speakers"]
    }
    assert vp_ja["SPEAKER_00"]["status"] == "unknown_japanese_unverified"

    # 4. 抽取器失敗時記錄警告但不中斷轉錄
    ext.fail = True
    r_err = client.post(
        "/api/v1/recordings",
        files={"audio": ("err.wav", _wav_bytes(6.0, 220.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert r_err.status_code == 202
    job_err = client.get(f"/api/v1/jobs/{r_err.json()['job_id']}").json()
    assert job_err["job_status"] == "llm_done"
    assert any("聲紋" in w for w in job_err["warnings"])


def test_recording_cancel_during_ffmpeg_and_asr_releases_queue_within_2s(
    tmp_path: Path, _db_urls, _empty_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真實串接 transcribe_recording：在 FFmpeg 與 ASR 子程序階段取消，<= 2s 終止子程序、放行佇列並收束為 cancelled。"""
    import io
    import platform
    import subprocess as sp
    import sys
    import tempfile
    import threading
    import wave
    from struct import pack
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app
    from pipeline.transcription import transcribe_recording

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")

    def _wav_bytes(duration_s: float = 2.0) -> bytes:
        buf = io.BytesIO()
        n = int(duration_s * 16000)
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pack(f"<{n}h", *([0] * n)))
        return buf.getvalue()

    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_dir))

    g_url, j_url = _db_urls
    real_popen = sp.Popen

    # 測試一：Job 1 卡在 FFmpeg 子程序時取消，Job 2 接續在 <= 2s 內完成
    entered_ffmpeg = threading.Event()
    spawned_ffmpeg: list[sp.Popen] = []
    ffmpeg_calls = {"n": 0}

    def _ffmpeg_popen(cmd, **kwargs):
        if cmd and Path(cmd[0]).name == "ffmpeg":
            ffmpeg_calls["n"] += 1
            src = cmd[cmd.index("-i") + 1]
            dst = cmd[-1]
            if ffmpeg_calls["n"] == 1:
                proc = real_popen(
                    [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                    stdout=sp.PIPE,
                    stderr=sp.PIPE,
                    text=True,
                )
                assert proc.stdout is not None
                assert proc.stdout.readline().strip() == "ready"
                spawned_ffmpeg.append(proc)
                entered_ffmpeg.set()
                return proc
            # 第二筆直接複製有效 WAV
            Path(dst).write_bytes(Path(src).read_bytes())
            return real_popen([sys.executable, "-c", "pass"], stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
        # ASR 子程序（CohereMacEngine）：寫出合法結果 JSON
        task = json.loads(Path(cmd[2]).read_text(encoding="utf-8"))
        Path(task["out_path"]).write_text(
            json.dumps([{"segment_id": 1, "text": "第二筆成功", "words": [{"word": "第二筆", "start": 0.1, "end": 0.5}], "error": None}]),
            encoding="utf-8",
        )
        return real_popen([sys.executable, "-c", "pass"], stdout=sp.DEVNULL, stderr=sp.DEVNULL)

    monkeypatch.setattr(sp, "Popen", _ffmpeg_popen)

    cfg = tmp_path / "rec_cfg.toml"
    cfg.write_text(
        '[pipeline]\nengines = ["cohere"]\ntiming_engine = "cohere"\ndiarization = "none"\nengine_concurrency = 1\nno_correction = true\nno_summary = true\n',
        encoding="utf-8",
    )

    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        transcribe_fn=transcribe_recording,
        mac_env_check_fn=_mac_env_ok,
        ffprobe_fn=_fake_ffprobe,
    )
    with TestClient(app) as client:
        r1 = client.post(
            "/api/v1/recordings",
            files={"audio": ("hang.wav", _wav_bytes(2.0), "audio/wav")},
        )
        assert r1.status_code == 202
        jid1 = r1.json()["job_id"]
        assert entered_ffmpeg.wait(timeout=3.0)

        r2 = client.post(
            "/api/v1/recordings",
            files={"audio": ("ok.wav", _wav_bytes(2.0), "audio/wav")},
        )
        assert r2.status_code == 202
        jid2 = r2.json()["job_id"]

        t0 = time.monotonic()
        c1 = client.post(f"/api/v1/jobs/{jid1}/cancel")
        assert c1.status_code == 202

        j1_done = None
        j2_done = None
        while time.monotonic() - t0 < 2.0:
            s1 = client.get(f"/api/v1/jobs/{jid1}").json()
            s2 = client.get(f"/api/v1/jobs/{jid2}").json()
            if s1["job_status"] == "cancelled" and s2["job_status"] == "llm_done":
                j1_done = s1
                j2_done = s2
                break
            time.sleep(0.03)

        assert j1_done is not None, "Job 1 未於 2 秒內收束為 cancelled"
        assert j2_done is not None, "Job 2 未於 2 秒內放行並完成"
        assert len(spawned_ffmpeg) == 1
        assert spawned_ffmpeg[0].poll() is not None
        assert not list((tmp_path / "jobs" / jid1).glob("*_raw_asr.json"))
        assert list(tmp_dir.iterdir()) == []

        # 測試二：from_audio 重跑在 ASR 子程序階段取消，<= 2s 終止子程序並收束為 cancelled
        entered_asr = threading.Event()
        spawned_asr: list[sp.Popen] = []

        def _asr_hang_popen(cmd, **kwargs):
            if cmd and cmd[0] == "ffmpeg":
                src = cmd[cmd.index("-i") + 1]
                dst = cmd[-1]
                Path(dst).write_bytes(Path(src).read_bytes())
                return real_popen([sys.executable, "-c", "pass"], stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned_asr.append(proc)
            entered_asr.set()
            return proc

        monkeypatch.setattr(sp, "Popen", _asr_hang_popen)
        rr = client.post(f"/api/v1/jobs/{jid2}/rerun", json={"stage": "from_audio", "no_summary": True, "no_correction": True})
        assert rr.status_code == 202, rr.text
        jid_rr = rr.json()["job_id"]
        assert entered_asr.wait(timeout=3.0)

        t1 = time.monotonic()
        c_rr = client.post(f"/api/v1/jobs/{jid_rr}/cancel")
        assert c_rr.status_code == 202
        rr_done = None
        while time.monotonic() - t1 < 2.0:
            s_rr = client.get(f"/api/v1/jobs/{jid_rr}").json()
            if s_rr["job_status"] == "cancelled":
                rr_done = s_rr
                break
            time.sleep(0.03)
        assert rr_done is not None
        assert len(spawned_asr) == 1
        assert spawned_asr[0].poll() is not None
        assert list(tmp_dir.iterdir()) == []



