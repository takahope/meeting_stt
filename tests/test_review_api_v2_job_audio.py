"""審閱 API v2（Ticket 65）：逐段審閱錄音串流、來源任務回溯與短效音訊存取票券測試。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest


@pytest.fixture
def isolated_env(tmp_path: Path):
    """建立隔離的資料庫與工作根目錄，回傳建構 TestClient 的工廠函式。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    cfg_path = tmp_path / "empty_config.toml"
    cfg_path.write_text("", encoding="utf-8")
    jobs_base = tmp_path / "jobs"
    jobs_base.mkdir(parents=True, exist_ok=True)

    def _make_client(**extra_kwargs):
        app = create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=cfg_path,
            jobs_base_dir=jobs_base,
            secrets_path=tmp_path / "secrets.toml",
            voiceprints_db_url=f"sqlite:///{tmp_path / 'voiceprints.db'}",
            voiceprints_clips_dir=tmp_path / "voiceprints" / "clips",
            **extra_kwargs,
        )
        return TestClient(app)

    return _make_client, j_url, jobs_base, tmp_path


def _seed_job(
    j_url: str,
    job_id: str,
    *,
    kind: str = "recording",
    audio_path: str | None = None,
    parent_job_id: str | None = None,
    job_status: str = "llm_done",
) -> None:
    """在 jobs.db 建立指定任務記錄。"""
    from pipeline.glossary.repo import open_job_repo

    req_params = {"parent_job_id": parent_job_id} if parent_job_id is not None else {}
    repo = open_job_repo(j_url)
    try:
        repo.create_job(
            job_id,
            audio_uri="meeting.m4a",
            domain_tag="資安",
            job_status=job_status,
            request_params=json.dumps(req_params, ensure_ascii=False),
            audio_path=audio_path,
            kind=kind,
        )
    finally:
        repo.close()


def test_has_playable_audio_own_and_from_fusion_parent_chain(isolated_env) -> None:
    """自有合法錄音與 from_fusion 子任務（沿 parent_job_id 回溯）應回傳正確 has_audio / has_playable_audio。"""
    make_client, j_url, jobs_base, _ = isolated_env

    parent_dir = jobs_base / "job-parent"
    parent_dir.mkdir(parents=True, exist_ok=True)
    parent_audio = parent_dir / "audio.m4a"
    parent_audio.write_bytes(b"0123456789ABCDEF")

    _seed_job(j_url, "job-parent", kind="recording", audio_path=str(parent_audio))
    _seed_job(j_url, "job-fusion-1", kind="raw_asr", audio_path=None, parent_job_id="job-parent")
    _seed_job(j_url, "job-fusion-2", kind="raw_asr", audio_path=None, parent_job_id="job-fusion-1")
    _seed_job(j_url, "job-no-audio", kind="raw_asr", audio_path=None)

    client = make_client()

    # 1. 父任務：自有與可播放皆為 True
    p_resp = client.get("/api/v1/jobs/job-parent")
    assert p_resp.status_code == 200
    assert p_resp.json()["has_audio"] is True
    assert p_resp.json()["has_playable_audio"] is True

    # 2. from_fusion 子任務與孫任務：has_audio 維持 False，has_playable_audio 為 True
    for child_id in ("job-fusion-1", "job-fusion-2"):
        c_resp = client.get(f"/api/v1/jobs/{child_id}")
        assert c_resp.status_code == 200
        c_body = c_resp.json()
        assert c_body["has_audio"] is False
        assert c_body["has_playable_audio"] is True

    # 3. 列表查詢亦須包含 has_playable_audio
    list_resp = client.get("/api/v1/jobs")
    assert list_resp.status_code == 200
    by_id = {j["job_id"]: j for j in list_resp.json()["jobs"]}
    assert by_id["job-fusion-1"]["has_audio"] is False
    assert by_id["job-fusion-1"]["has_playable_audio"] is True
    assert by_id["job-no-audio"]["has_playable_audio"] is False

    # 4. 刪除祖先錄音檔後，子任務 has_playable_audio 應變為 False
    parent_audio.unlink()
    c_after = client.get("/api/v1/jobs/job-fusion-2")
    assert c_after.status_code == 200
    assert c_after.json()["has_playable_audio"] is False


def test_has_playable_audio_stops_on_cycle_and_depth_limit(isolated_env) -> None:
    """循環 parent_job_id（A→B→A）與超過 8 層深度鏈條應安全終止且 has_playable_audio 為 False。"""
    make_client, j_url, jobs_base, _ = isolated_env

    # 循環 A -> B -> A
    _seed_job(j_url, "cycle-a", kind="raw_asr", audio_path=None, parent_job_id="cycle-b")
    _seed_job(j_url, "cycle-b", kind="raw_asr", audio_path=None, parent_job_id="cycle-a")

    # 9 層鏈條：leaf -> n1 -> n2 -> ... -> n8 -> root_9（共 9 步才到 root_9，超出上限 8 層）
    root_dir = jobs_base / "root-9"
    root_dir.mkdir(parents=True, exist_ok=True)
    root_audio = root_dir / "audio.wav"
    root_audio.write_bytes(b"RIFF0000WAVE")
    _seed_job(j_url, "root-9", kind="recording", audio_path=str(root_audio))
    prev = "root-9"
    for idx in range(8, 0, -1):
        jid = f"hop-{idx}"
        _seed_job(j_url, jid, kind="raw_asr", audio_path=None, parent_job_id=prev)
        prev = jid
    _seed_job(j_url, "leaf-too-deep", kind="raw_asr", audio_path=None, parent_job_id="hop-1")

    client = make_client()

    # 循環不應無限迴圈，回傳 False
    assert client.get("/api/v1/jobs/cycle-a").json()["has_playable_audio"] is False
    # 剛好 8 層內的 hop-1（hop-1 -> hop-2 -> ... -> hop-8 -> root-9 共 8 步）可達
    assert client.get("/api/v1/jobs/hop-1").json()["has_playable_audio"] is True
    # 第 9 層 leaf-too-deep 超出深度上限 8 層，回傳 False
    assert client.get("/api/v1/jobs/leaf-too-deep").json()["has_playable_audio"] is False


def test_has_playable_audio_rejects_unsafe_paths_symlinks_and_extensions(isolated_env) -> None:
    """越界路徑、越界 symlink 與非支援副檔名應被拒絕（has_playable_audio 為 False）。"""
    make_client, j_url, jobs_base, tmp_path = isolated_env

    outside_audio = tmp_path / "outside.m4a"
    outside_audio.write_bytes(b"OUTSIDE")

    # 1. 直接指向 jobs_base 外部的檔案
    _seed_job(j_url, "job-outside", kind="recording", audio_path=str(outside_audio))

    # 2. 越界 symlink（位於 jobs_base 內但指向 jobs_base 外）
    sym_dir = jobs_base / "job-symlink"
    sym_dir.mkdir(parents=True, exist_ok=True)
    sym_path = sym_dir / "audio.m4a"
    sym_path.symlink_to(outside_audio)
    _seed_job(j_url, "job-symlink", kind="recording", audio_path=str(sym_path))

    # 3. 路徑穿越字串
    traversal_dir = jobs_base / "job-traversal"
    traversal_dir.mkdir(parents=True, exist_ok=True)
    _seed_job(
        j_url,
        "job-traversal",
        kind="recording",
        audio_path=str(traversal_dir / ".." / ".." / "outside.m4a"),
    )

    # 4. 非支援副檔名（例如 .txt）
    txt_dir = jobs_base / "job-bad-ext"
    txt_dir.mkdir(parents=True, exist_ok=True)
    txt_file = txt_dir / "secret.txt"
    txt_file.write_text("secret", encoding="utf-8")
    _seed_job(j_url, "job-bad-ext", kind="recording", audio_path=str(txt_file))

    client = make_client()
    for jid in ("job-outside", "job-symlink", "job-traversal", "job-bad-ext"):
        resp = client.get(f"/api/v1/jobs/{jid}")
        assert resp.status_code == 200
        assert resp.json()["has_playable_audio"] is False, f"{jid} 不應允許播放"


def test_get_job_audio_streams_full_and_range_206_with_media_types(isolated_env) -> None:
    """GET /api/v1/jobs/{job_id}/audio 應支援完整串流、Range 206 與四種媒體類型。"""
    make_client, j_url, jobs_base, _ = isolated_env

    payload = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    ext_expected = [
        (".m4a", "audio/mp4"),
        (".mp4", "audio/mp4"),
        (".mp3", "audio/mpeg"),
        (".wav", "audio/wav"),
    ]
    for idx, (ext, _) in enumerate(ext_expected):
        jdir = jobs_base / f"job-media-{idx}"
        jdir.mkdir(parents=True, exist_ok=True)
        fpath = jdir / f"recording{ext}"
        fpath.write_bytes(payload)
        _seed_job(j_url, f"job-media-{idx}", kind="recording", audio_path=str(fpath))

    client = make_client()

    for idx, (ext, expected_mime) in enumerate(ext_expected):
        full_resp = client.get(f"/api/v1/jobs/job-media-{idx}/audio")
        assert full_resp.status_code == 200, f"{ext} full status={full_resp.status_code}"
        assert full_resp.headers.get("accept-ranges") == "bytes"
        assert full_resp.headers.get("content-type", "").startswith(expected_mime)
        assert full_resp.content == payload

        range_resp = client.get(
            f"/api/v1/jobs/job-media-{idx}/audio",
            headers={"Range": "bytes=0-3"},
        )
        assert range_resp.status_code == 206
        assert range_resp.headers.get("content-range") == f"bytes 0-3/{len(payload)}"
        assert range_resp.content == b"0123"


def test_get_job_audio_parent_fallback_and_error_cases(isolated_env) -> None:
    """GET /audio 應支援 from_fusion 回溯父任務，並對不存在、無音訊、循環、超深與越界路徑回 404。"""
    make_client, j_url, jobs_base, tmp_path = isolated_env

    # 合法父任務 + from_fusion 子任務
    pdir = jobs_base / "stream-parent"
    pdir.mkdir(parents=True, exist_ok=True)
    paudio = pdir / "audio.m4a"
    paudio.write_bytes(b"PARENT_AUDIO_BYTES")
    _seed_job(j_url, "stream-parent", kind="recording", audio_path=str(paudio))
    _seed_job(j_url, "stream-child", kind="raw_asr", audio_path=None, parent_job_id="stream-parent")

    # 循環 / 超深 / 越界 / 越界 symlink / 非音訊副檔名
    _seed_job(j_url, "stream-cycle-a", kind="raw_asr", audio_path=None, parent_job_id="stream-cycle-b")
    _seed_job(j_url, "stream-cycle-b", kind="raw_asr", audio_path=None, parent_job_id="stream-cycle-a")

    outside = tmp_path / "outside_stream.m4a"
    outside.write_bytes(b"SECRET")
    _seed_job(j_url, "stream-outside", kind="recording", audio_path=str(outside))

    sym_dir = jobs_base / "stream-sym"
    sym_dir.mkdir(parents=True, exist_ok=True)
    sym_file = sym_dir / "audio.m4a"
    sym_file.symlink_to(outside)
    _seed_job(j_url, "stream-sym", kind="recording", audio_path=str(sym_file))

    txt_dir = jobs_base / "stream-txt"
    txt_dir.mkdir(parents=True, exist_ok=True)
    txt_file = txt_dir / "bad.txt"
    txt_file.write_text("bad", encoding="utf-8")
    _seed_job(j_url, "stream-txt", kind="recording", audio_path=str(txt_file))

    # 9 層超深鏈條
    deep_root = jobs_base / "deep-root"
    deep_root.mkdir(parents=True, exist_ok=True)
    deep_audio = deep_root / "audio.mp3"
    deep_audio.write_bytes(b"DEEP")
    _seed_job(j_url, "deep-root", kind="recording", audio_path=str(deep_audio))
    prev = "deep-root"
    for i in range(8, 0, -1):
        jid = f"deep-{i}"
        _seed_job(j_url, jid, kind="raw_asr", audio_path=None, parent_job_id=prev)
        prev = jid
    _seed_job(j_url, "deep-leaf-9", kind="raw_asr", audio_path=None, parent_job_id="deep-1")

    client = make_client()

    # 子任務串流成功（含 Range）
    r_child = client.get("/api/v1/jobs/stream-child/audio", headers={"Range": "bytes=7-11"})
    assert r_child.status_code == 206
    assert r_child.content == b"AUDIO"

    # 刪除祖先錄音後改回 404
    paudio.unlink()
    assert client.get("/api/v1/jobs/stream-child/audio").status_code == 404

    # 各種異常與無權存取路徑均回 404
    for bad_id in (
        "nonexistent-job",
        "stream-cycle-a",
        "stream-outside",
        "stream-sym",
        "stream-txt",
        "deep-leaf-9",
    ):
        assert client.get(f"/api/v1/jobs/{bad_id}/audio").status_code == 404


def test_audio_token_auth_scoping_expiry_and_error_codes(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """啟用 SERVICE_API_KEY 時：POST /audio-token 簽發、?token 串流含 Range、跨任務/過期/主金鑰當 token 均回 401，無音訊回 409。"""
    make_client, j_url, jobs_base, _ = isolated_env

    # 準備兩筆含音訊任務、一筆 from_fusion 子任務與一筆無音訊任務
    dir_a = jobs_base / "job-a"
    dir_a.mkdir(parents=True, exist_ok=True)
    audio_a = dir_a / "a.m4a"
    audio_a.write_bytes(b"AUDIO_A_PAYLOAD_0123")
    _seed_job(j_url, "job-a", kind="recording", audio_path=str(audio_a))
    _seed_job(j_url, "job-a-fusion", kind="raw_asr", audio_path=None, parent_job_id="job-a")

    dir_b = jobs_base / "job-b"
    dir_b.mkdir(parents=True, exist_ok=True)
    audio_b = dir_b / "b.wav"
    audio_b.write_bytes(b"AUDIO_B_PAYLOAD")
    _seed_job(j_url, "job-b", kind="recording", audio_path=str(audio_b))

    _seed_job(j_url, "job-empty", kind="raw_asr", audio_path=None)

    api_key = "ticket-65-super-secret-key"
    monkeypatch.setenv("SERVICE_API_KEY", api_key)

    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    client = make_client()
    auth_headers = {"Authorization": f"Bearer {api_key}"}

    # 1. 未認證 GET /audio → 401
    r_unauth = client.get("/api/v1/jobs/job-a/audio")
    assert r_unauth.status_code == 401
    assert r_unauth.headers.get("www-authenticate") == "Bearer"

    # 2. Bearer SERVICE_API_KEY 直接 GET /audio → 200
    r_bearer = client.get("/api/v1/jobs/job-a/audio", headers=auth_headers)
    assert r_bearer.status_code == 200
    assert r_bearer.content == b"AUDIO_A_PAYLOAD_0123"

    # 3. 嘗試將 SERVICE_API_KEY 當成 ?token 送入 → 401
    r_master_as_query = client.get(f"/api/v1/jobs/job-a/audio?token={api_key}")
    assert r_master_as_query.status_code == 401

    # 4. POST /audio-token：不存在回 404、無可播放音訊回 409、未授權回 401
    assert client.post("/api/v1/jobs/job-a/audio-token").status_code == 401
    assert client.post("/api/v1/jobs/missing-job/audio-token", headers=auth_headers).status_code == 404
    assert client.post("/api/v1/jobs/job-empty/audio-token", headers=auth_headers).status_code == 409

    # 5. 簽發短效票券並以 ?token= 進行完整與 Range 206 串流
    tok_resp = client.post("/api/v1/jobs/job-a/audio-token", headers=auth_headers)
    assert tok_resp.status_code == 200
    tok_body = tok_resp.json()
    token_a = tok_body["token"]
    assert isinstance(token_a, str) and len(token_a) >= 20
    assert token_a != api_key
    assert tok_body["expires_in_sec"] == 600

    r_tok_full = client.get(f"/api/v1/jobs/job-a/audio?token={token_a}")
    assert r_tok_full.status_code == 200
    assert r_tok_full.content == b"AUDIO_A_PAYLOAD_0123"

    r_tok_range = client.get(
        f"/api/v1/jobs/job-a/audio?token={token_a}",
        headers={"Range": "bytes=6-14"},
    )
    assert r_tok_range.status_code == 206
    assert r_tok_range.headers.get("content-range") == "bytes 6-14/20"
    assert r_tok_range.content == b"A_PAYLOAD"

    # from_fusion 子任務亦可換發並串流父任務錄音
    child_tok_resp = client.post("/api/v1/jobs/job-a-fusion/audio-token", headers=auth_headers)
    assert child_tok_resp.status_code == 200
    r_child_tok = client.get(f"/api/v1/jobs/job-a-fusion/audio?token={child_tok_resp.json()['token']}")
    assert r_child_tok.status_code == 200
    assert r_child_tok.content == b"AUDIO_A_PAYLOAD_0123"

    # 6. 跨任務使用他任務票券 → 401
    r_cross = client.get(f"/api/v1/jobs/job-b/audio?token={token_a}")
    assert r_cross.status_code == 401

    # 7. 超過 600 秒後票券過期 → 401
    now[0] += 600.0
    r_expired = client.get(f"/api/v1/jobs/job-a/audio?token={token_a}")
    assert r_expired.status_code == 401


def test_from_fusion_rerun_via_api_streams_parent_recording(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """透過 POST /recordings 建單再以 from_fusion 重跑後，子任務應保持 has_audio=False、has_playable_audio=True 且可串流父任務錄音。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, j_url, jobs_base, tmp_path = isolated_env
    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    cfg_path = tmp_path / "empty_config.toml"

    raw_bytes = json.dumps(
        {
            "schema_version": 1,
            "recording": "meeting.m4a",
            "language": "zh",
            "diarization_backend": "nemotron3",
            "asr_prompts_ref": {},
            "segments": [
                {
                    "segment_id": 0,
                    "start": 0.0,
                    "end": 1.5,
                    "speaker": "SPEAKER_00",
                    "results": {"cohere": {"text": "測試內容", "words": None, "error": None}},
                }
            ],
            "engines": {"cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 0.5}},
        },
        ensure_ascii=False,
    ).encode("utf-8")

    def _fake_transcribe(audio_path, output_dir=None, **kwargs):
        out_dir = Path(output_dir) if output_dir else Path(audio_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{Path(audio_path).stem}_raw_asr.json"
        out.write_bytes(raw_bytes)
        return out

    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=jobs_base,
        secrets_path=tmp_path / "secrets.toml",
        voiceprints_db_url=f"sqlite:///{tmp_path / 'voiceprints.db'}",
        voiceprints_clips_dir=tmp_path / "voiceprints" / "clips",
        job_executor=lambda task: task(),
        transcribe_fn=_fake_transcribe,
        mac_env_check_fn=lambda: (True, []),
        ffprobe_fn=lambda _p: 5.0,
    )
    client = TestClient(app)

    orig_bytes = b"REAL_UPLOADED_M4A_CONTENT_123456"
    up_resp = client.post(
        "/api/v1/recordings",
        files={"audio": ("weekly.m4a", orig_bytes, "audio/mp4")},
        data={"engines": "cohere", "timing_engine": "cohere", "no_correction": "true", "no_summary": "true"},
    )
    assert up_resp.status_code == 202, up_resp.text
    parent_id = up_resp.json()["job_id"]

    # 驗證轉錄完成後 DB raw_asr_path 已回寫為實際的 audio_raw_asr.json，且段落時間戳與產物清單皆完整
    from pipeline.glossary.repo import open_job_repo

    repo_check = open_job_repo(j_url)
    try:
        parent_rec = repo_check.get_job(parent_id)
    finally:
        repo_check.close()
    assert parent_rec is not None
    expected_raw_asr = (jobs_base / parent_id / "audio_raw_asr.json").resolve()
    assert Path(parent_rec["raw_asr_path"]).resolve() == expected_raw_asr
    assert expected_raw_asr.is_file()

    segs_resp = client.get(f"/api/v1/jobs/{parent_id}/segments")
    assert segs_resp.status_code == 200, segs_resp.text
    segs = segs_resp.json()["segments"]
    assert len(segs) == 1
    assert segs[0]["start"] == 0.0
    assert segs[0]["end"] == 1.5

    job_detail = client.get(f"/api/v1/jobs/{parent_id}").json()
    assert "raw_asr" in job_detail["available_files"]
    raw_file_resp = client.get(f"/api/v1/jobs/{parent_id}/files/raw_asr")
    assert raw_file_resp.status_code == 200

    rerun_resp = client.post(
        f"/api/v1/jobs/{parent_id}/rerun",
        json={"stage": "from_fusion", "no_correction": True, "no_summary": True},
    )
    assert rerun_resp.status_code == 202, rerun_resp.text
    child_id = rerun_resp.json()["job_id"]

    detail = client.get(f"/api/v1/jobs/{child_id}").json()
    assert detail["kind"] == "raw_asr"
    assert detail["has_audio"] is False
    assert detail["has_playable_audio"] is True

    # 未設定 SERVICE_API_KEY 時直接串流成功，且 POST /audio-token 亦可簽發
    stream_resp = client.get(f"/api/v1/jobs/{child_id}/audio", headers={"Range": "bytes=0-3"})
    assert stream_resp.status_code == 206
    assert stream_resp.content == b"REAL"

    tok_resp = client.post(f"/api/v1/jobs/{child_id}/audio-token")
    assert tok_resp.status_code == 200
    assert tok_resp.json()["expires_in_sec"] == 600

    # from_audio 重跑亦應正確回寫新任務的 raw_asr_path 與有效段落時間戳
    rerun_audio_resp = client.post(
        f"/api/v1/jobs/{parent_id}/rerun",
        json={"stage": "from_audio", "no_correction": True, "no_summary": True},
    )
    assert rerun_audio_resp.status_code == 202, rerun_audio_resp.text
    child_audio_id = rerun_audio_resp.json()["job_id"]
    repo_check2 = open_job_repo(j_url)
    try:
        child_audio_rec = repo_check2.get_job(child_audio_id)
    finally:
        repo_check2.close()
    assert child_audio_rec is not None
    expected_child_raw = (jobs_base / child_audio_id / "audio_raw_asr.json").resolve()
    assert Path(child_audio_rec["raw_asr_path"]).resolve() == expected_child_raw
    assert expected_child_raw.is_file()
    child_segs = client.get(f"/api/v1/jobs/{child_audio_id}/segments").json()["segments"]
    assert child_segs[0]["start"] == 0.0 and child_segs[0]["end"] == 1.5


def test_legacy_raw_asr_path_fallback_for_recording_and_relative_cli_jobs(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """舊任務若 DB raw_asr_path 錯指向 raw_asr.json（實際為 audio_raw_asr.json）或為相對路徑，讀取端點應安全回退解析。"""
    from pipeline.glossary.repo import open_job_repo

    make_client, j_url, jobs_base, tmp_path = isolated_env
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    raw_payload = json.dumps(
        {
            "schema_version": 1,
            "recording": "meeting.m4a",
            "language": "zh",
            "diarization_backend": "nemotron3",
            "asr_prompts_ref": {},
            "segments": [
                {
                    "segment_id": 1,
                    "start": 2.5,
                    "end": 6.0,
                    "speaker": "SPEAKER_00",
                    "results": {"cohere": {"text": "回退測試", "words": None, "error": None}},
                }
            ],
            "engines": {"cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 0.4}},
        },
        ensure_ascii=False,
    )

    # 案例 A：舊錄音任務 raw_asr_path 指向不存在的 raw_asr.json，實際檔案是 audio_raw_asr.json
    rec_dir = jobs_base / "legacy-rec"
    rec_dir.mkdir(parents=True, exist_ok=True)
    rec_audio = rec_dir / "audio.m4a"
    rec_audio.write_bytes(b"LEGACY_M4A")
    (rec_dir / "audio_raw_asr.json").write_text(raw_payload, encoding="utf-8")

    # 案例 B：舊 CLI 任務 raw_asr_path 為相對於 transcript_path.parent 的路徑（../run2/cli_raw_asr.json）
    run2_dir = tmp_path / "eval_runs" / "run2"
    run5_dir = tmp_path / "eval_runs" / "run5"
    run2_dir.mkdir(parents=True, exist_ok=True)
    run5_dir.mkdir(parents=True, exist_ok=True)
    (run2_dir / "cli_raw_asr.json").write_text(raw_payload, encoding="utf-8")
    transcript_file = run5_dir / "cli_transcript.md"
    transcript_file.write_text("# 逐字稿\n", encoding="utf-8")

    repo = open_job_repo(j_url)
    try:
        repo.create_job(
            "legacy-rec",
            audio_uri="audio.m4a",
            domain_tag="資安",
            raw_asr_path=str(rec_dir / "raw_asr.json"),
            job_status="llm_done",
            audio_path=str(rec_audio),
            kind="recording",
        )
        repo.create_job(
            "legacy-cli",
            audio_uri="cli.m4a",
            domain_tag="資安",
            raw_asr_path="../run2/cli_raw_asr.json",
            transcript_path=str(transcript_file),
            job_status="done",
            kind="raw_asr",
        )
    finally:
        repo.close()

    client = make_client()

    for jid in ("legacy-rec", "legacy-cli"):
        segs_resp = client.get(f"/api/v1/jobs/{jid}/segments")
        assert segs_resp.status_code == 200, segs_resp.text
        segs = segs_resp.json()["segments"]
        assert len(segs) == 1
        assert segs[0]["start"] == 2.5
        assert segs[0]["end"] == 6.0

        detail_resp = client.get(f"/api/v1/jobs/{jid}")
        assert detail_resp.status_code == 200
        assert "raw_asr" in detail_resp.json()["available_files"]
        raw_dl = client.get(f"/api/v1/jobs/{jid}/files/raw_asr")
        assert raw_dl.status_code == 200

    rerun_resp = client.post(
        "/api/v1/jobs/legacy-rec/rerun",
        json={"stage": "from_fusion", "no_correction": True, "no_summary": True},
    )
    assert rerun_resp.status_code == 202, rerun_resp.text


def test_run_import_raw_persists_resolved_raw_asr_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """run_import_raw 以相對路徑執行時，應寫入已 resolve 的絕對 raw_asr_path。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.import_service import ImportRawRequest, run_import_raw

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    run2_dir = tmp_path / "run2"
    run5_dir = tmp_path / "run5"
    run2_dir.mkdir()
    run5_dir.mkdir()
    raw_file = run2_dir / "rel_raw_asr.json"
    raw_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "recording": "rel.m4a",
                "language": "zh",
                "diarization_backend": "none",
                "asr_prompts_ref": {},
                "segments": [
                    {
                        "segment_id": 0,
                        "start": 0.0,
                        "end": 1.0,
                        "speaker": "SPEAKER_00",
                        "results": {"cohere": {"text": "相對路徑測試", "words": None, "error": None}},
                    }
                ],
                "engines": {"cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 0.2}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(run5_dir)
    res = run_import_raw(
        ImportRawRequest(
            raw_asr_path=Path("../run2/rel_raw_asr.json"),
            output_dir=run5_dir,
            timing_engine="cohere",
            no_summary=True,
            no_correction=True,
            glossary_url=g_url,
            jobs_db_url=j_url,
            job_id="rel-import-job",
        )
    )
    assert res.exit_code == 0

    repo = open_job_repo(j_url)
    try:
        rec = repo.get_job("rel-import-job")
    finally:
        repo.close()
    assert rec is not None
    stored = Path(rec["raw_asr_path"])
    assert stored.is_absolute()
    assert stored == raw_file.resolve()



