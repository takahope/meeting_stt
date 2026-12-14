"""Ticket 62：聲紋管理、設定同步、比對測試、重算與任務說話者確認 HTTP API 測試。"""

from __future__ import annotations

import io
import math
import struct
import tomllib
import wave
from pathlib import Path
from typing import Any

import pytest

from pipeline.voiceprint.extractor import CAMPPLUS_MODEL_NAME


def _make_wav_bytes(duration_sec: float = 3.0, freq: float = 440.0, amp: int = 8000) -> bytes:
    sr = 16000
    n = int(round(duration_sec * sr))
    samples = [int(amp * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return buf.getvalue()


def _write_wav_file(path: Path, duration_sec: float = 3.0, freq: float = 440.0, amp: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_make_wav_bytes(duration_sec=duration_sec, freq=freq, amp=amp))
    return path


class _FakeVoiceprintExtractor:
    """可注入之確定性假聲紋抽取器，依音訊主頻率或檔名決定 192 維單元向量。"""

    model_name: str = CAMPPLUS_MODEL_NAME
    embedding_dim: int = 192

    def __init__(self) -> None:
        self.calls: list[Path] = []
        self.fail_on_call: bool = False

    def extract(self, wav_path: Path) -> list[float]:
        self.calls.append(Path(wav_path))
        if self.fail_on_call:
            raise RuntimeError("模擬聲紋抽取失敗")
        with wave.open(str(wav_path), "rb") as wf:
            raw = wf.readframes(min(wf.getnframes(), 3200))
        pcm = struct.unpack(f"<{len(raw) // 2}h", raw) if raw else (0,)
        # 透過零交越率估算頻率區分不同說話者（~220Hz -> dim 0, ~660Hz -> dim 1, 其他 -> dim 2）
        zc = sum(
            1 for a, b in zip(pcm, pcm[1:]) if (a < 0 <= b) or (a >= 0 > b)
        )
        freq_est = (zc / 2.0) / max(len(pcm) / 16000.0, 1e-6)
        vec = [0.0] * self.embedding_dim
        if freq_est < 350:
            vec[0] = 1.0
        elif freq_est < 550:
            vec[1] = 1.0
        else:
            vec[2] = 1.0
        return vec


def _make_vp_app(
    tmp_path: Path,
    *,
    config_toml: str = "",
    extractor: Any | None = None,
    transcribe_fn: Any | None = None,
):
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app
    from pipeline.voiceprint.repo import open_voiceprint_repo

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    vp_url = f"sqlite:///{tmp_path / 'voiceprints.db'}"
    vp_clips = tmp_path / "voiceprints" / "clips"
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_toml, encoding="utf-8")

    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    open_voiceprint_repo(vp_url, clips_dir=vp_clips).close()

    ext = extractor or _FakeVoiceprintExtractor()
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=cfg_path,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda task: task(),
        transcribe_fn=transcribe_fn,
        mac_env_check_fn=lambda: (True, []),
        ffprobe_fn=lambda _p: 10.0,
        voiceprints_db_url=vp_url,
        voiceprints_clips_dir=vp_clips,
        voiceprint_extractor=ext,
    )
    return TestClient(app), {
        "g_url": g_url,
        "j_url": j_url,
        "vp_url": vp_url,
        "vp_clips": vp_clips,
        "cfg_path": cfg_path,
        "extractor": ext,
        "jobs_dir": tmp_path / "jobs",
    }


# ── Slice 3: GET/PUT /api/v1/voiceprints/settings ────────────────────────────


def test_get_and_put_voiceprints_settings_persists_toml_and_validates(tmp_path: Path) -> None:
    client, ctx = _make_vp_app(
        tmp_path,
        config_toml='domain = "資安"\n[pipeline]\nlanguage = "zh"\n',
    )

    resp = client.get("/api/v1/voiceprints/settings")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "enabled": True,
        "campplus_threshold": 0.65,
        "campplus_margin": 0.08,
        "pyannote_threshold": 0.65,
        "pyannote_margin": 0.08,
        "ja_verified": False,
    }

    put_resp = client.put(
        "/api/v1/voiceprints/settings",
        json={
            "enabled": False,
            "campplus_threshold": 0.72,
            "campplus_margin": 0.1,
            "pyannote_threshold": 0.68,
            "pyannote_margin": 0.05,
            "ja_verified": True,
        },
    )
    assert put_resp.status_code == 200, put_resp.text
    assert put_resp.json()["enabled"] is False
    assert put_resp.json()["campplus_threshold"] == 0.72
    assert put_resp.json()["ja_verified"] is True

    # 原子持久化到 [voiceprint]，且不破壞其他區段
    saved = tomllib.loads(ctx["cfg_path"].read_text(encoding="utf-8"))
    assert saved["domain"] == "資安"
    assert saved["pipeline"] == {"language": "zh"}
    assert saved["voiceprint"] == {
        "enabled": False,
        "campplus_threshold": 0.72,
        "campplus_margin": 0.1,
        "pyannote_threshold": 0.68,
        "pyannote_margin": 0.05,
        "ja_verified": True,
    }


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"campplus_threshold": True},
        {"campplus_threshold": 0.0},
        {"campplus_threshold": 1.01},
        {"pyannote_threshold": False},
        {"pyannote_threshold": -0.2},
        {"campplus_margin": True},
        {"campplus_margin": -0.01},
        {"pyannote_margin": 1.2},
    ],
)
def test_put_voiceprints_settings_rejects_invalid_values(
    tmp_path: Path, bad_payload: dict[str, Any]
) -> None:
    client, _ = _make_vp_app(tmp_path)
    resp = client.put("/api/v1/voiceprints/settings", json=bad_payload)
    assert resp.status_code in (400, 422), resp.text


# ── Slice 4: 名冊 CRUD、樣本上傳、音訊串流與永久刪除 ─────────────────────────


def test_voiceprint_profiles_crud_and_permanent_destruction(tmp_path: Path) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    client, ctx = _make_vp_app(tmp_path)

    # 空白名稱 → 400/422
    bad = client.post("/api/v1/voiceprints/profiles", json={"display_name": "   "})
    assert bad.status_code in (400, 422)

    # 建立人物 (201)
    c_resp = client.post(
        "/api/v1/voiceprints/profiles",
        json={"display_name": "王經理", "notes": "資安長"},
    )
    assert c_resp.status_code == 201, c_resp.text
    prof = c_resp.json()
    pid = prof["profile_id"]
    assert prof["display_name"] == "王經理"
    assert prof["notes"] == "資安長"
    assert prof["sample_count"] == 0
    assert prof["prototype_models"] == []

    # 列表查詢
    l_resp = client.get("/api/v1/voiceprints/profiles")
    assert l_resp.status_code == 200
    assert l_resp.json()["total"] == 1
    assert l_resp.json()["profiles"][0]["profile_id"] == pid

    # 修改名稱與備註
    p_resp = client.patch(
        f"/api/v1/voiceprints/profiles/{pid}",
        json={"display_name": "王副總", "notes": "兼任資安長"},
    )
    assert p_resp.status_code == 200
    assert p_resp.json()["display_name"] == "王副總"
    assert p_resp.json()["notes"] == "兼任資安長"

    # 上傳乾淨語音樣本（3 秒 220Hz）
    up_resp = client.post(
        f"/api/v1/voiceprints/profiles/{pid}/samples",
        files={"audio": ("wang.wav", _make_wav_bytes(3.2, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert up_resp.status_code == 201, up_resp.text
    up_body = up_resp.json()
    sample_id = up_body["sample"]["sample_id"]
    assert up_body["duration_sec"] >= 2.0
    assert up_body["embedding_model"] == CAMPPLUS_MODEL_NAME
    assert CAMPPLUS_MODEL_NAME in up_body["prototype_models"]

    # 取得詳情（含樣本與模型原型摘要）
    d_resp = client.get(f"/api/v1/voiceprints/profiles/{pid}")
    assert d_resp.status_code == 200
    detail = d_resp.json()
    assert detail["sample_count"] == 1
    assert len(detail["samples"]) == 1
    assert detail["samples"][0]["sample_id"] == sample_id
    assert len(detail["prototypes"]) == 1
    assert detail["prototypes"][0]["embedding_model"] == CAMPPLUS_MODEL_NAME
    assert detail["prototypes"][0]["sample_count"] == 1

    # 預先寫入既有任務文字產物與任務聲紋映射，驗證刪除人物不會動到逐字稿且清理映射與磁碟音訊
    transcript_file = ctx["jobs_dir"] / "legacy-job" / "meet_transcript.md"
    transcript_file.parent.mkdir(parents=True, exist_ok=True)
    transcript_file.write_text("既有逐字稿內容", encoding="utf-8")
    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo.upsert_job_speaker_voiceprint(
        job_id="legacy-job",
        speaker_label="SPEAKER_00",
        status="auto_matched",
        matched_profile_id=pid,
        score=0.9,
        confirmed_to_voiceprint=True,
    )
    vp_repo.close()

    assert (ctx["vp_clips"] / pid / f"{sample_id}.wav").is_file()

    # 永久刪除人物
    del_resp = client.delete(f"/api/v1/voiceprints/profiles/{pid}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "profile_id": pid}
    assert not (ctx["vp_clips"] / pid).exists()
    assert transcript_file.read_text(encoding="utf-8") == "既有逐字稿內容"
    assert client.get(f"/api/v1/voiceprints/profiles/{pid}").status_code == 404

    vp_repo2 = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    jsv = vp_repo2.get_job_speaker_voiceprint("legacy-job", "SPEAKER_00")
    vp_repo2.close()
    assert jsv is not None
    assert jsv.matched_profile_id is None
    assert jsv.confirmed_to_voiceprint is False


def test_sample_upload_rejects_short_or_silent_audio_and_supports_stream_and_delete(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    client, ctx = _make_vp_app(tmp_path)
    pid = client.post(
        "/api/v1/voiceprints/profiles", json={"display_name": "陳工程師"}
    ).json()["profile_id"]

    # 1. 短於 2 秒 → 400
    short_resp = client.post(
        f"/api/v1/voiceprints/profiles/{pid}/samples",
        files={"audio": ("short.wav", _make_wav_bytes(1.2, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert short_resp.status_code == 400
    assert "2 秒" in short_resp.json()["detail"] or "過短" in short_resp.json()["detail"]

    # 2. 純靜音 → 400
    silent_resp = client.post(
        f"/api/v1/voiceprints/profiles/{pid}/samples",
        files={"audio": ("silent.wav", _make_wav_bytes(3.0, amp=0), "audio/wav")},
        data={"language": "zh"},
    )
    assert silent_resp.status_code == 400

    # 3. 合法上傳
    up_resp = client.post(
        f"/api/v1/voiceprints/profiles/{pid}/samples",
        files={"audio": ("chen.wav", _make_wav_bytes(3.0, freq=660.0), "audio/wav")},
        data={"language": "en"},
    )
    assert up_resp.status_code == 201, up_resp.text
    sid = up_resp.json()["sample"]["sample_id"]

    # 4. 音訊串流正常讀取
    audio_resp = client.get(f"/api/v1/voiceprints/samples/{sid}/audio")
    assert audio_resp.status_code == 200
    assert audio_resp.headers["content-type"].startswith("audio/wav")
    assert audio_resp.content[:4] == b"RIFF"

    # 5. 路徑穿越防護：即使資料庫遭到竄改指向 clips_dir 之外也回 403
    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    outside = tmp_path / "secret.wav"
    outside.write_bytes(b"RIFFsecret")
    vp_repo._conn.execute(
        "UPDATE voiceprint_samples SET clip_path=? WHERE sample_id=?",
        (str(outside), sid),
    )
    vp_repo._conn.commit()
    vp_repo.close()
    assert client.get(f"/api/v1/voiceprints/samples/{sid}/audio").status_code == 403

    # 復原路徑後刪除單筆樣本，確認刪檔與移除原型
    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo._conn.execute(
        "UPDATE voiceprint_samples SET clip_path=? WHERE sample_id=?",
        (f"{pid}/{sid}.wav", sid),
    )
    vp_repo._conn.commit()
    vp_repo.close()

    del_s = client.delete(f"/api/v1/voiceprints/samples/{sid}")
    assert del_s.status_code == 200
    assert del_s.json()["deleted"] is True
    assert del_s.json()["prototype_models"] == []
    assert not (ctx["vp_clips"] / pid / f"{sid}.wav").exists()
    assert client.get(f"/api/v1/voiceprints/samples/{sid}/audio").status_code == 404


# ── Slice 5: test-match、recompute 與 from-job 匯入 ──────────────────────────


def test_voiceprints_test_match_respects_ja_gate_and_does_not_write_db(
    tmp_path: Path,
) -> None:
    client, ctx = _make_vp_app(tmp_path)

    p1 = client.post("/api/v1/voiceprints/profiles", json={"display_name": "王經理"}).json()["profile_id"]
    p2 = client.post("/api/v1/voiceprints/profiles", json={"display_name": "李主任"}).json()["profile_id"]
    client.post(
        f"/api/v1/voiceprints/profiles/{p1}/samples",
        files={"audio": ("w.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    )
    client.post(
        f"/api/v1/voiceprints/profiles/{p2}/samples",
        files={"audio": ("l.wav", _make_wav_bytes(3.0, freq=660.0), "audio/wav")},
        data={"language": "zh"},
    )

    # 1. 中文匹配成功（不寫入樣本庫）
    res_zh = client.post(
        "/api/v1/voiceprints/test-match",
        files={"audio": ("probe.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert res_zh.status_code == 200, res_zh.text
    b_zh = res_zh.json()
    assert b_zh["status"] == "auto_matched"
    assert b_zh["matched_profile_id"] == p1
    assert b_zh["matched_display_name"] == "王經理"
    assert b_zh["score"] == pytest.approx(1.0, abs=1e-4)
    assert len(b_zh["candidates"]) == 2
    assert b_zh["duration_sec"] >= 2.0

    # 2. 日文在 ja_verified=False 時被閘門攔截，仍回傳候選分數
    res_ja = client.post(
        "/api/v1/voiceprints/test-match",
        files={"audio": ("probe_ja.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "ja"},
    )
    assert res_ja.status_code == 200
    b_ja = res_ja.json()
    assert b_ja["status"] == "unknown_japanese_unverified"
    assert b_ja["matched_profile_id"] is None
    assert "日文" in b_ja["reason"]
    assert len(b_ja["candidates"]) == 2

    # 3. 啟用 ja_verified=True 後日文可成功匹配
    client.put("/api/v1/voiceprints/settings", json={"ja_verified": True})
    res_ja_ok = client.post(
        "/api/v1/voiceprints/test-match",
        files={"audio": ("probe_ja2.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "ja"},
    )
    assert res_ja_ok.status_code == 200
    assert res_ja_ok.json()["status"] == "auto_matched"
    assert res_ja_ok.json()["matched_profile_id"] == p1

    # 4. 確認測試比對未新增任何樣本
    assert client.get(f"/api/v1/voiceprints/profiles/{p1}").json()["sample_count"] == 1
    assert client.get(f"/api/v1/voiceprints/profiles/{p2}").json()["sample_count"] == 1


def test_voiceprints_recompute_updates_embeddings_and_reports_errors(tmp_path: Path) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    client, ctx = _make_vp_app(tmp_path)
    p1 = client.post("/api/v1/voiceprints/profiles", json={"display_name": "王經理"}).json()["profile_id"]
    p2 = client.post("/api/v1/voiceprints/profiles", json={"display_name": "林工程師"}).json()["profile_id"]

    s1 = client.post(
        f"/api/v1/voiceprints/profiles/{p1}/samples",
        files={"audio": ("w.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    ).json()["sample"]["sample_id"]
    s2 = client.post(
        f"/api/v1/voiceprints/profiles/{p2}/samples",
        files={"audio": ("lin.wav", _make_wav_bytes(3.0, freq=660.0), "audio/wav")},
        data={"language": "zh"},
    ).json()["sample"]["sample_id"]

    # 模擬 s2 磁碟檔遺失、s1 向量被舊模型寫歪，驗證重算統計與錯誤明細
    (ctx["vp_clips"] / p2 / f"{s2}.wav").unlink()
    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo.upsert_sample_embedding(s1, CAMPPLUS_MODEL_NAME, [0.0, 1.0] + [0.0] * 190)
    vp_repo.close()

    resp = client.post("/api/v1/voiceprints/recompute")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_samples"] == 2
    assert body["recomputed_samples"] == 1
    assert body["failed_samples"] == 1
    assert body["total_prototypes"] == 2
    assert body["embedding_model"] == CAMPPLUS_MODEL_NAME
    assert len(body["errors"]) == 1

    # s1 原型應已重算回 freq=220Hz 對應的 dim 0 = 1.0
    vp_repo2 = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    proto = vp_repo2.get_prototype(p1, CAMPPLUS_MODEL_NAME)
    vp_repo2.close()
    assert proto is not None
    assert proto.vector[0] == pytest.approx(1.0, abs=1e-5)


def test_import_sample_from_completed_job(tmp_path: Path) -> None:
    import json
    import uuid
    from pipeline.glossary.repo import open_job_repo
    from pipeline.voiceprint.repo import open_voiceprint_repo

    client, ctx = _make_vp_app(tmp_path)
    p1 = client.post("/api/v1/voiceprints/profiles", json={"display_name": "張總監"}).json()["profile_id"]

    job_id = str(uuid.uuid4())
    job_dir = ctx["jobs_dir"] / job_id
    clip_path = job_dir / "speaker_clips" / "SPEAKER_01.wav"
    _write_wav_file(clip_path, duration_sec=4.0, freq=220.0)
    raw_asr_path = job_dir / "raw_asr.json"
    raw_asr_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "recording": "meet.wav",
                "language": "zh",
                "diarization_backend": "nemotron3",
                "segments": [
                    {
                        "segment_id": 0,
                        "start": 0.0,
                        "end": 4.0,
                        "speaker": "SPEAKER_01",
                        "results": {"cohere": {"text": "大家好", "error": None}},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    j_repo = open_job_repo(ctx["j_url"])
    j_repo.create_job(
        job_id,
        audio_uri="meet.wav",
        domain_tag="資安",
        raw_asr_path=str(raw_asr_path),
        job_status="llm_done",
        request_params=json.dumps({"language": "zh"}),
    )
    j_repo.close()

    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo.upsert_job_speaker_voiceprint(
        job_id=job_id,
        speaker_label="SPEAKER_01",
        status="unknown_no_profiles",
        preview_clip_path=str(clip_path),
    )
    vp_repo.close()

    imp_resp = client.post(
        f"/api/v1/voiceprints/profiles/{p1}/samples/from-job",
        json={"job_id": job_id, "speaker_label": "SPEAKER_01"},
    )
    assert imp_resp.status_code == 201, imp_resp.text
    imp_body = imp_resp.json()
    assert imp_body["sample"]["source_type"] == "job_confirmed"
    assert imp_body["sample"]["source_job_id"] == job_id
    assert imp_body["sample"]["source_speaker_label"] == "SPEAKER_01"
    assert imp_body["sample"]["language"] == "zh"
    assert imp_body["duration_sec"] == pytest.approx(4.0, abs=0.05)
    assert CAMPPLUS_MODEL_NAME in imp_body["prototype_models"]

    # 不存在 clean clip 的說話者 → 400
    bad_lbl = client.post(
        f"/api/v1/voiceprints/profiles/{p1}/samples/from-job",
        json={"job_id": job_id, "speaker_label": "SPEAKER_99"},
    )
    assert bad_lbl.status_code == 400


# ── Slice 6: 任務說話者聲紋查詢、試聽、確認入庫重匯出與任務刪除清理 ──────────


def test_job_speakers_voiceprints_audio_confirm_reexport_and_job_delete_cleanup(
    tmp_path: Path,
) -> None:
    import json
    import uuid
    from pipeline.glossary.repo import open_job_repo
    from pipeline.voiceprint.repo import open_voiceprint_repo

    client, ctx = _make_vp_app(tmp_path)
    p_alice = client.post(
        "/api/v1/voiceprints/profiles", json={"display_name": "王經理"}
    ).json()["profile_id"]

    job_id = str(uuid.uuid4())
    job_dir = ctx["jobs_dir"] / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    clip0 = job_dir / "speaker_clips" / "SPEAKER_00.wav"
    clip1 = job_dir / "speaker_clips" / "SPEAKER_01.wav"
    _write_wav_file(clip0, duration_sec=3.5, freq=220.0)
    _write_wav_file(clip1, duration_sec=3.5, freq=660.0)

    raw_asr_path = job_dir / "raw_asr.json"
    raw_asr_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "recording": "weekly.wav",
                "language": "zh",
                "diarization_backend": "nemotron3",
                "segments": [
                    {
                        "segment_id": 0,
                        "start": 0.0,
                        "end": 3.5,
                        "speaker": "SPEAKER_00",
                        "results": {"cohere": {"text": "大家好", "error": None}},
                    },
                    {
                        "segment_id": 1,
                        "start": 3.5,
                        "end": 7.0,
                        "speaker": "SPEAKER_01",
                        "results": {"cohere": {"text": "收到", "error": None}},
                    },
                    {
                        "segment_id": 2,
                        "start": 7.0,
                        "end": 9.0,
                        "speaker": "SPEAKER_02",
                        "results": {"cohere": {"text": "補充一點", "error": None}},
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    transcript_path = job_dir / "weekly_transcript.md"
    transcript_path.write_text(
        f"<!-- meeting-job: {job_id} -->\n"
        "**[00:00:00,000 - 00:00:03,500] [SPEAKER_00]**\n大家好\n\n"
        "**[00:00:03,500 - 00:00:07,000] [SPEAKER_01]**\n收到\n\n"
        "**[00:00:07,000 - 00:00:09,000] [SPEAKER_02]**\n補充一點\n",
        encoding="utf-8",
    )
    srt_path = job_dir / "weekly.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:03,500\n[SPEAKER_00] 大家好\n\n"
        "2\n00:00:03,500 --> 00:00:07,000\n[SPEAKER_01] 收到\n\n"
        "3\n00:00:07,000 --> 00:00:09,000\n[SPEAKER_02] 補充一點\n",
        encoding="utf-8",
    )

    j_repo = open_job_repo(ctx["j_url"])
    j_repo.create_job(
        job_id,
        audio_uri="weekly.wav",
        domain_tag="資安",
        raw_asr_path=str(raw_asr_path),
        job_status="llm_done",
        request_params=json.dumps({"language": "zh", "timing_engine": "cohere"}),
    )
    j_repo.update_transcript_path(job_id, str(transcript_path))
    j_repo.update_llm_corrected_text(job_id, {"0": "大家好", "1": "收到", "2": "補充一點"})
    j_repo.close()

    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo.upsert_job_speaker_voiceprint(
        job_id=job_id,
        speaker_label="SPEAKER_00",
        status="unknown_low_confidence",
        score=0.58,
        margin=0.05,
        embedding_model=CAMPPLUS_MODEL_NAME,
        candidates=[{"profile_id": p_alice, "display_name": "王經理", "score": 0.58, "embedding_model": CAMPPLUS_MODEL_NAME}],
        preview_clip_path=str(clip0),
    )
    vp_repo.upsert_job_speaker_voiceprint(
        job_id=job_id,
        speaker_label="SPEAKER_01",
        status="unknown_no_profiles",
        preview_clip_path=str(clip1),
    )
    vp_repo.close()

    # 1. 查詢任務說話者聲紋狀態
    list_resp = client.get(f"/api/v1/jobs/{job_id}/speakers/voiceprints")
    assert list_resp.status_code == 200, list_resp.text
    list_body = list_resp.json()
    assert list_body["diarization_enabled"] is True
    by_lbl = {s["speaker_label"]: s for s in list_body["speakers"]}
    assert by_lbl["SPEAKER_00"]["has_preview_clip"] is True
    assert by_lbl["SPEAKER_01"]["has_preview_clip"] is True
    assert by_lbl["SPEAKER_02"]["has_preview_clip"] is False

    # 2. 預覽乾淨片段音訊串流 + 路徑穿越防護
    aud_resp = client.get(f"/api/v1/jobs/{job_id}/speakers/SPEAKER_00/audio")
    assert aud_resp.status_code == 200
    assert aud_resp.headers["content-type"].startswith("audio/wav")
    assert aud_resp.content[:4] == b"RIFF"
    assert client.get(f"/api/v1/jobs/{job_id}/speakers/SPEAKER_02/audio").status_code == 404

    # 竄改 preview_clip_path 指向任務目錄外 → 403
    outside_wav = tmp_path / "outside.wav"
    _write_wav_file(outside_wav, duration_sec=2.5)
    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    vp_repo.upsert_job_speaker_voiceprint(
        job_id=job_id,
        speaker_label="SPEAKER_02",
        status="unknown_no_profiles",
        preview_clip_path=str(outside_wav),
    )
    vp_repo.close()
    assert client.get(f"/api/v1/jobs/{job_id}/speakers/SPEAKER_02/audio").status_code == 403

    # 3. confirm 確認：
    #    - SPEAKER_00 綁定既有 p_alice 且勾選入庫
    #    - SPEAKER_01 就地新建「林顧問」且勾選入庫
    #    - SPEAKER_02 僅指定單次顯示名稱「來賓」且不入庫
    conf_resp = client.post(
        f"/api/v1/jobs/{job_id}/speakers/confirm",
        json={
            "speakers": [
                {
                    "speaker_label": "SPEAKER_00",
                    "profile_id": p_alice,
                    "add_to_voiceprint": True,
                },
                {
                    "speaker_label": "SPEAKER_01",
                    "new_profile_name": "林顧問",
                    "new_profile_notes": "外部顧問",
                    "add_to_voiceprint": True,
                },
                {
                    "speaker_label": "SPEAKER_02",
                    "display_name": "來賓",
                    "add_to_voiceprint": False,
                },
            ]
        },
    )
    assert conf_resp.status_code == 200, conf_resp.text
    c_body = conf_resp.json()
    assert c_body["speakers"] == {
        "SPEAKER_00": "王經理",
        "SPEAKER_01": "林顧問",
        "SPEAKER_02": "來賓",
    }
    assert "transcript" in c_body["re_exported_kinds"]
    assert "srt" in c_body["re_exported_kinds"]
    assert len(c_body["enrolled_sample_ids"]) == 2
    assert len(c_body["created_profiles"]) == 1
    p_lin = c_body["created_profiles"][0]["profile_id"]

    # 驗證逐字稿與 SRT 已原子重匯出且保留 .prev
    assert "[王經理]**" in transcript_path.read_text(encoding="utf-8")
    assert "[林顧問]**" in transcript_path.read_text(encoding="utf-8")
    assert "[來賓]**" in transcript_path.read_text(encoding="utf-8")
    assert "[王經理] 大家好" in srt_path.read_text(encoding="utf-8")
    assert (job_dir / "weekly_transcript.md.prev").is_file()

    # 驗證兩人皆已入庫並建立原型，來賓未建檔
    assert client.get(f"/api/v1/voiceprints/profiles/{p_alice}").json()["sample_count"] == 1
    assert client.get(f"/api/v1/voiceprints/profiles/{p_lin}").json()["sample_count"] == 1
    assert client.get("/api/v1/voiceprints/profiles").json()["total"] == 2

    # 驗證 job_speaker_voiceprints 更新為 human_confirmed
    after_list = {
        s["speaker_label"]: s
        for s in client.get(f"/api/v1/jobs/{job_id}/speakers/voiceprints").json()["speakers"]
    }
    assert after_list["SPEAKER_00"]["status"] == "human_confirmed"
    assert after_list["SPEAKER_00"]["confirmed_to_voiceprint"] is True
    assert after_list["SPEAKER_01"]["status"] == "human_confirmed"
    assert after_list["SPEAKER_01"]["confirmed_to_voiceprint"] is True
    assert after_list["SPEAKER_02"]["status"] == "human_confirmed"
    assert after_list["SPEAKER_02"]["confirmed_to_voiceprint"] is False

    # 4. 若對無乾淨片段的 SPEAKER_02 勾選 add_to_voiceprint=True → 400
    bad_conf = client.post(
        f"/api/v1/jobs/{job_id}/speakers/confirm",
        json={
            "speakers": [
                {
                    "speaker_label": "SPEAKER_02",
                    "profile_id": p_alice,
                    "add_to_voiceprint": True,
                }
            ]
        },
    )
    assert bad_conf.status_code == 400

    # 5. DELETE /api/v1/jobs/{job_id} 清理 job_speaker_voiceprints，但保留既已確認入庫的人物與樣本
    del_job = client.delete(f"/api/v1/jobs/{job_id}")
    assert del_job.status_code == 200
    vp_repo2 = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    assert vp_repo2.list_job_speaker_voiceprints(job_id) == []
    vp_repo2.close()
    assert client.get(f"/api/v1/voiceprints/profiles/{p_alice}").json()["sample_count"] == 1
    assert client.get(f"/api/v1/voiceprints/profiles/{p_lin}").json()["sample_count"] == 1


def test_dual_vector_e2e_pyannote_native_enrollment_priority_and_recompute_preserves_native(
    tmp_path: Path,
) -> None:
    """第一場 pyannote 錄音產出 native_embeddings → confirm 入庫雙模型 → 第二場自動比對優先採用 pyannote_community_1；重算 CAM++ 時保留原生向量與原型。"""
    import json
    import sqlite3
    from pipeline.models import SpeakerTurn
    from pipeline.voiceprint.extractor import PYANNOTE_MODEL_NAME
    from pipeline.voiceprint.repo import open_voiceprint_repo

    recording_state: dict[str, Any] = {
        "native_embeddings": {"SPEAKER_00": [1.0, 0.0, 0.0]},
        "freq": 220.0,  # CAM++ 會產生 dim 0 = 1.0
    }

    def _transcribe_pyannote(**kwargs: Any) -> Path:
        on_diarized = kwargs.get("on_diarized")
        assert on_diarized is not None
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        meeting_wav = out_dir / "source_16k.wav"
        _write_wav_file(meeting_wav, duration_sec=3.0, freq=float(recording_state["freq"]))
        turns = [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=3.0)]
        on_diarized(meeting_wav, turns, recording_state["native_embeddings"])

        out = out_dir / "audio_raw_asr.json"
        out.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "recording": "audio.wav",
                    "language": kwargs.get("language", "zh"),
                    "diarization_backend": "pyannote-community-1",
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
                        }
                    ],
                    "engines": {"cohere": {"model": "cohere", "runtime": "mlx (mac)", "seconds": 0.5}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return out

    client, ctx = _make_vp_app(
        tmp_path,
        config_toml='[pipeline]\ndiarization = "pyannote-community-1"\nno_correction = true\nno_summary = true\n',
        transcribe_fn=_transcribe_pyannote,
    )

    # 1. 第一場錄音（尚無任何人物名冊）：產出 native_embeddings 并保存於 job_speaker_voiceprints
    r1 = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet1.wav", _make_wav_bytes(3.0, freq=220.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert r1.status_code == 202, r1.text
    job1_id = r1.json()["job_id"]

    vp_repo = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    jsv1 = vp_repo.get_job_speaker_voiceprint(job1_id, "SPEAKER_00")
    vp_repo.close()
    assert jsv1 is not None
    assert jsv1.status == "unknown_no_profiles"
    assert jsv1.native_model == PYANNOTE_MODEL_NAME
    assert list(jsv1.native_vector or ()) == pytest.approx([1.0, 0.0, 0.0], abs=1e-6)

    # 2. confirm 就地新建「王經理」並勾選入庫 → 應同時寫入雙模型樣本向量與雙模型原型
    conf_resp = client.post(
        f"/api/v1/jobs/{job1_id}/speakers/confirm",
        json={
            "speakers": [
                {
                    "speaker_label": "SPEAKER_00",
                    "new_profile_name": "王經理",
                    "add_to_voiceprint": True,
                }
            ]
        },
    )
    assert conf_resp.status_code == 200, conf_resp.text
    p_wang = conf_resp.json()["created_profiles"][0]["profile_id"]
    sample_id = conf_resp.json()["enrolled_sample_ids"][0]

    db_path = Path(ctx["vp_url"][len("sqlite:///") :])
    conn = sqlite3.connect(db_path)
    emb_models = {
        row[0]
        for row in conn.execute(
            "SELECT embedding_model FROM voiceprint_embeddings WHERE sample_id=?",
            (sample_id,),
        ).fetchall()
    }
    proto_models = {
        row[0]
        for row in conn.execute(
            "SELECT embedding_model FROM voiceprint_prototypes WHERE profile_id=?",
            (p_wang,),
        ).fetchall()
    }
    conn.close()
    assert emb_models == {CAMPPLUS_MODEL_NAME, PYANNOTE_MODEL_NAME}
    assert proto_models == {CAMPPLUS_MODEL_NAME, PYANNOTE_MODEL_NAME}

    # 3. 第二場錄音：故意讓音訊頻率為 660Hz（CAM++ 會得 dim 2，不匹配王經理），
    #    但給予相符的 pyannote 原生向量 [1, 0, 0]，驗證原生優先且忽略 CAM++ 衝突
    recording_state["freq"] = 660.0
    recording_state["native_embeddings"] = {"SPEAKER_00": [1.0, 0.0, 0.0]}
    r2 = client.post(
        "/api/v1/recordings",
        files={"audio": ("meet2.wav", _make_wav_bytes(3.0, freq=660.0), "audio/wav")},
        data={"language": "zh"},
    )
    assert r2.status_code == 202, r2.text
    job2_id = r2.json()["job_id"]

    vp2 = client.get(f"/api/v1/jobs/{job2_id}/speakers/voiceprints").json()["speakers"]
    assert len(vp2) == 1
    assert vp2[0]["status"] == "auto_matched"
    assert vp2[0]["matched_profile_id"] == p_wang
    assert vp2[0]["matched_display_name"] == "王經理"
    assert vp2[0]["embedding_model"] == PYANNOTE_MODEL_NAME
    assert "[王經理]" in client.get(f"/api/v1/jobs/{job2_id}/files/srt").text

    # 4. 執行 recompute_voiceprints 重算 CAM++ 向量後，pyannote_community_1 樣本向量與原型仍保留
    recomp = client.post("/api/v1/voiceprints/recompute")
    assert recomp.status_code == 200, recomp.text
    assert recomp.json()["total_prototypes"] == 2
    vp_repo2 = open_voiceprint_repo(ctx["vp_url"], clips_dir=ctx["vp_clips"])
    assert vp_repo2.get_prototype(p_wang, CAMPPLUS_MODEL_NAME) is not None
    assert vp_repo2.get_prototype(p_wang, PYANNOTE_MODEL_NAME) is not None
    sample_after = vp_repo2.get_sample(sample_id)
    vp_repo2.close()
    assert sample_after is not None
    assert set(sample_after.embedding_models) == {CAMPPLUS_MODEL_NAME, PYANNOTE_MODEL_NAME}


def test_confirm_merge_duplicate_names_then_rename_single_label_precisely(
    tmp_path: Path,
) -> None:
    """多標籤合併為同一名稱後，後續單獨改名其中一個標籤不得誤替換另一個標籤。"""
    import json
    import uuid
    from pipeline.glossary.repo import open_job_repo

    client, ctx = _make_vp_app(tmp_path)
    job_id = str(uuid.uuid4())
    job_dir = ctx["jobs_dir"] / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    raw_asr_path = job_dir / "raw_asr.json"
    raw_asr_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "recording": "merge_meet.wav",
                "language": "zh",
                "diarization_backend": "pyannote-community-1",
                "segments": [
                    {
                        "segment_id": 0,
                        "start": 0.0,
                        "end": 3.0,
                        "speaker": "SPEAKER_00",
                        "results": {
                            "cohere": {
                                "text": "第一段是王經理發言",
                                "words": [{"word": "第一段是王經理發言", "start": 0.1, "end": 2.9}],
                                "error": None,
                            }
                        },
                    },
                    {
                        "segment_id": 1,
                        "start": 3.5,
                        "end": 6.5,
                        "speaker": "SPEAKER_02",
                        "results": {
                            "cohere": {
                                "text": "第二段其實是林副理發言",
                                "words": [{"word": "第二段其實是林副理發言", "start": 3.6, "end": 6.4}],
                                "error": None,
                            }
                        },
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    transcript_path = job_dir / "merge_meet_transcript.md"
    transcript_path.write_text(
        f"<!-- meeting-job: {job_id} -->\n"
        "**[00:00:00,100 - 00:00:02,900] [SPEAKER_00]**\n第一段是王經理發言\n\n"
        "**[00:00:03,600 - 00:00:06,400] [SPEAKER_02]**\n第二段其實是林副理發言\n",
        encoding="utf-8",
    )
    srt_path = job_dir / "merge_meet.srt"
    srt_path.write_text(
        "1\n00:00:00,100 --> 00:00:02,900\n[SPEAKER_00] 第一段是王經理發言\n\n"
        "2\n00:00:03,600 --> 00:00:06,400\n[SPEAKER_02] 第二段其實是林副理發言\n",
        encoding="utf-8",
    )

    j_repo = open_job_repo(ctx["j_url"])
    j_repo.create_job(
        job_id,
        audio_uri="merge_meet.wav",
        domain_tag="資安",
        raw_asr_path=str(raw_asr_path),
        job_status="llm_done",
        request_params=json.dumps({"language": "zh", "timing_engine": "cohere"}),
    )
    j_repo.update_transcript_path(job_id, str(transcript_path))
    j_repo.update_llm_corrected_text(
        job_id,
        {"0": "第一段是王經理發言", "1": "第二段其實是林副理發言"},
    )
    j_repo.close()

    # 1. 先將 SPEAKER_00 與 SPEAKER_02 共同確認命名為「王經理」
    first_confirm = client.post(
        f"/api/v1/jobs/{job_id}/speakers/confirm",
        json={
            "speakers": [
                {"speaker_label": "SPEAKER_00", "display_name": "王經理", "add_to_voiceprint": False},
                {"speaker_label": "SPEAKER_02", "display_name": "王經理", "add_to_voiceprint": False},
            ]
        },
    )
    assert first_confirm.status_code == 200, first_confirm.text
    assert transcript_path.read_text(encoding="utf-8").count("[王經理]**") == 2
    assert srt_path.read_text(encoding="utf-8").count("[王經理]") == 2

    # 2. 後續單獨將 SPEAKER_02 改名為「林副理」
    second_confirm = client.post(
        f"/api/v1/jobs/{job_id}/speakers/confirm",
        json={
            "speakers": [
                {"speaker_label": "SPEAKER_02", "display_name": "林副理", "add_to_voiceprint": False},
            ]
        },
    )
    assert second_confirm.status_code == 200, second_confirm.text
    assert second_confirm.json()["speakers"] == {
        "SPEAKER_00": "王經理",
        "SPEAKER_02": "林副理",
    }

    md_text = transcript_path.read_text(encoding="utf-8")
    srt_text = srt_path.read_text(encoding="utf-8")
    assert "[王經理]**\n第一段是王經理發言" in md_text
    assert "[林副理]**\n第二段其實是林副理發言" in md_text
    assert "[王經理] 第一段是王經理發言" in srt_text
    assert "[林副理] 第二段其實是林副理發言" in srt_text



