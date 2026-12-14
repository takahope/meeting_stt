"""Ticket 61：本機聲紋資料庫（VoiceprintRepo）單元與持久化測試。"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path

import pytest


def _make_wav_file(path: Path, content: bytes = b"RIFFfakewav") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_migration_creates_all_five_tables_and_defaults_under_tmp_home(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import (
        default_voiceprints_clips_dir,
        default_voiceprints_db_path,
        open_voiceprint_repo,
    )

    # conftest.py 的 _isolated_home 已將 HOME 導向 tmp_path
    assert default_voiceprints_db_path().name == "voiceprints.db"
    assert default_voiceprints_clips_dir().parts[-2:] == ("voiceprints", "clips")

    db_path = tmp_path / "voiceprints.db"
    clips_dir = tmp_path / "clips"
    repo = open_voiceprint_repo(f"sqlite:///{db_path}", clips_dir=clips_dir)
    try:
        conn = sqlite3.connect(db_path)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        conn.close()
        assert {
            "schema_migrations",
            "voiceprint_profiles",
            "voiceprint_samples",
            "voiceprint_embeddings",
            "voiceprint_prototypes",
            "job_speaker_voiceprints",
        }.issubset(tables)
    finally:
        repo.close()


def test_profile_crud_and_validation(tmp_path: Path) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    repo = open_voiceprint_repo(
        f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=tmp_path / "clips"
    )
    try:
        with pytest.raises(ValueError, match="顯示名稱"):
            repo.create_profile("   ")

        p1 = repo.create_profile(" 王經理 ", notes="資安主管")
        assert p1.display_name == "王經理"
        assert p1.notes == "資安主管"
        assert p1.sample_count == 0
        assert p1.prototype_models == []

        fetched = repo.get_profile(p1.profile_id)
        assert fetched is not None
        assert fetched.display_name == "王經理"

        p2 = repo.create_profile("林工程師")
        listed = repo.list_profiles()
        assert {p.profile_id for p in listed} == {p1.profile_id, p2.profile_id}

        updated = repo.update_profile(p1.profile_id, display_name="王副理", notes="已調任")
        assert updated is not None
        assert updated.display_name == "王副理"
        assert updated.notes == "已調任"

        assert repo.update_profile("nonexistent", display_name="X") is None
        with pytest.raises(ValueError, match="顯示名稱"):
            repo.update_profile(p1.profile_id, display_name="")
    finally:
        repo.close()


def test_add_samples_aggregates_l2_normalized_prototypes_per_model(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    clips_dir = tmp_path / "clips"
    repo = open_voiceprint_repo(f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=clips_dir)
    try:
        prof = repo.create_profile("陳組長")
        clip1 = repo.sample_clip_path(prof.profile_id, "s1")
        _make_wav_file(clip1)
        s1 = repo.add_sample(
            profile_id=prof.profile_id,
            sample_id="s1",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=5.2,
            clip_path=clip1,
            embeddings={
                "campplus_zh_en_advanced": [3.0, 4.0, 0.0],
                "pyannote_community_1": [1.0, 0.0],
            },
        )
        assert s1.clip_path == f"{prof.profile_id}/s1.wav"
        assert set(s1.embedding_models) == {"campplus_zh_en_advanced", "pyannote_community_1"}

        clip2 = repo.sample_clip_path(prof.profile_id, "s2")
        _make_wav_file(clip2)
        repo.add_sample(
            profile_id=prof.profile_id,
            sample_id="s2",
            source_type="job_confirmed",
            source_job_id="job-123",
            source_speaker_label="SPEAKER_01",
            language="en",
            duration_sec=4.0,
            clip_path=clip2,
            embeddings={
                # s1 正規化為 [0.6, 0.8, 0.0]，s2 正規化為 [0.0, 1.0, 0.0]
                # 平均方向為 [0.6, 1.8, 0.0] → L2 正規化為 [1/sqrt(10), 3/sqrt(10), 0]
                "campplus_zh_en_advanced": [0.0, 2.0, 0.0],
            },
        )

        proto_cam = repo.get_prototype(prof.profile_id, "campplus_zh_en_advanced")
        assert proto_cam is not None
        assert proto_cam.sample_count == 2
        assert proto_cam.embedding_dim == 3
        norm = math.sqrt(sum(v * v for v in proto_cam.vector))
        assert norm == pytest.approx(1.0, abs=1e-6)
        assert proto_cam.vector[0] == pytest.approx(1.0 / math.sqrt(10.0), abs=1e-6)
        assert proto_cam.vector[1] == pytest.approx(3.0 / math.sqrt(10.0), abs=1e-6)
        assert proto_cam.vector[2] == pytest.approx(0.0, abs=1e-6)

        proto_py = repo.get_prototype(prof.profile_id, "pyannote_community_1")
        assert proto_py is not None
        assert proto_py.sample_count == 1
        assert list(proto_py.vector) == pytest.approx([1.0, 0.0], abs=1e-6)

        refreshed = repo.get_profile(prof.profile_id)
        assert refreshed is not None
        assert refreshed.sample_count == 2
        assert set(refreshed.prototype_models) == {"campplus_zh_en_advanced", "pyannote_community_1"}
    finally:
        repo.close()


def test_delete_single_sample_deletes_wav_and_recomputes_or_removes_prototypes(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    clips_dir = tmp_path / "clips"
    repo = open_voiceprint_repo(f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=clips_dir)
    try:
        prof = repo.create_profile("張專員")
        c1 = repo.sample_clip_path(prof.profile_id, "s1")
        c2 = repo.sample_clip_path(prof.profile_id, "s2")
        _make_wav_file(c1)
        _make_wav_file(c2)

        repo.add_sample(
            profile_id=prof.profile_id,
            sample_id="s1",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=3.5,
            clip_path=c1,
            embeddings={
                "campplus_zh_en_advanced": [1.0, 0.0],
                "pyannote_community_1": [0.0, 1.0],
            },
        )
        repo.add_sample(
            profile_id=prof.profile_id,
            sample_id="s2",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=4.5,
            clip_path=c2,
            embeddings={
                "campplus_zh_en_advanced": [0.0, 1.0],
            },
        )

        assert repo.delete_sample("s1") is True
        assert repo.delete_sample("s1") is False
        assert not c1.exists()
        assert c2.exists()

        # pyannote 已無任何樣本 → 原型應被移除；campplus 剩 s2 → 重算為 [0, 1]
        assert repo.get_prototype(prof.profile_id, "pyannote_community_1") is None
        proto_cam = repo.get_prototype(prof.profile_id, "campplus_zh_en_advanced")
        assert proto_cam is not None
        assert proto_cam.sample_count == 1
        assert list(proto_cam.vector) == pytest.approx([0.0, 1.0], abs=1e-6)
    finally:
        repo.close()


def test_delete_profile_wipes_db_records_job_mappings_and_disk_clips_dir(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    db_path = tmp_path / "vp.db"
    clips_dir = tmp_path / "clips"
    # 模擬既有會議文字產物（刪除人物時絕不能被觸動）
    transcript_file = tmp_path / "jobs" / "job-1" / "meeting_transcript.md"
    transcript_file.parent.mkdir(parents=True, exist_ok=True)
    transcript_file.write_text("既有逐字稿", encoding="utf-8")

    repo = open_voiceprint_repo(f"sqlite:///{db_path}", clips_dir=clips_dir)
    try:
        alice = repo.create_profile("愛麗絲")
        bob = repo.create_profile("鮑伯")

        c_a = repo.sample_clip_path(alice.profile_id, "sa")
        c_b = repo.sample_clip_path(bob.profile_id, "sb")
        _make_wav_file(c_a)
        _make_wav_file(c_b)

        repo.add_sample(
            profile_id=alice.profile_id,
            sample_id="sa",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=5.0,
            clip_path=c_a,
            embeddings={"campplus_zh_en_advanced": [1.0, 0.0]},
        )
        repo.add_sample(
            profile_id=bob.profile_id,
            sample_id="sb",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=5.0,
            clip_path=c_b,
            embeddings={"campplus_zh_en_advanced": [0.0, 1.0]},
        )

        repo.upsert_job_speaker_voiceprint(
            job_id="job-1",
            speaker_label="SPEAKER_00",
            status="auto_matched",
            matched_profile_id=alice.profile_id,
            score=0.88,
            margin=0.22,
            embedding_model="campplus_zh_en_advanced",
            candidates=[
                {"profile_id": alice.profile_id, "display_name": "愛麗絲", "score": 0.88},
                {"profile_id": bob.profile_id, "display_name": "鮑伯", "score": 0.66},
            ],
            preview_clip_path=str(tmp_path / "jobs" / "job-1" / "speakers" / "SPEAKER_00.wav"),
            confirmed_to_voiceprint=True,
        )

        assert (clips_dir / alice.profile_id).is_dir()
        assert repo.delete_profile(alice.profile_id) is True
        assert repo.delete_profile(alice.profile_id) is False

        # DB 中愛麗絲的 profile / sample / embedding / prototype 全清除
        assert repo.get_profile(alice.profile_id) is None
        assert repo.list_samples(alice.profile_id) == []
        assert repo.list_prototypes(profile_id=alice.profile_id) == []

        # 磁碟 clips/{alice.profile_id}/ 徹底銷毀，鮑伯不受影響，既有逐字稿也不受影響
        assert not (clips_dir / alice.profile_id).exists()
        assert c_b.exists()
        assert transcript_file.read_text(encoding="utf-8") == "既有逐字稿"

        # job_speaker_voiceprints 中對愛麗絲的映射與候選參照被清理重置
        jsv = repo.get_job_speaker_voiceprint("job-1", "SPEAKER_00")
        assert jsv is not None
        assert jsv.matched_profile_id is None
        assert jsv.confirmed_to_voiceprint is False
        assert all(c["profile_id"] != alice.profile_id for c in jsv.candidates)

        # 直接檢查 SQLite embeddings 表無殘留
        conn = sqlite3.connect(db_path)
        emb_count = conn.execute(
            "SELECT COUNT(*) FROM voiceprint_embeddings WHERE sample_id='sa'"
        ).fetchone()[0]
        conn.close()
        assert emb_count == 0
    finally:
        repo.close()


def test_resolve_sample_clip_path_rejects_traversal(tmp_path: Path) -> None:
    from pipeline.voiceprint.repo import VoiceprintSample, open_voiceprint_repo

    repo = open_voiceprint_repo(
        f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=tmp_path / "clips"
    )
    try:
        evil = VoiceprintSample(
            sample_id="x",
            profile_id="p1",
            source_type="enrollment_upload",
            source_job_id=None,
            source_speaker_label=None,
            language="zh",
            duration_sec=3.0,
            clip_path="../../etc/passwd",
            created_at="",
        )
        with pytest.raises(ValueError, match="路徑"):
            repo.resolve_sample_clip_path(evil)
    finally:
        repo.close()


def test_list_all_samples_and_delete_job_speaker_voiceprints(tmp_path: Path) -> None:
    from pipeline.voiceprint.repo import open_voiceprint_repo

    clips_dir = tmp_path / "clips"
    repo = open_voiceprint_repo(f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=clips_dir)
    try:
        alice = repo.create_profile("愛麗絲")
        bob = repo.create_profile("鮑伯")
        c1 = repo.sample_clip_path(alice.profile_id, "s1")
        c2 = repo.sample_clip_path(bob.profile_id, "s2")
        _make_wav_file(c1)
        _make_wav_file(c2)
        repo.add_sample(
            profile_id=alice.profile_id,
            sample_id="s1",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=3.5,
            clip_path=c1,
            embeddings={"campplus_zh_en_advanced": [1.0, 0.0]},
        )
        repo.add_sample(
            profile_id=bob.profile_id,
            sample_id="s2",
            source_type="job_confirmed",
            source_job_id="job-1",
            source_speaker_label="SPEAKER_00",
            language="en",
            duration_sec=4.0,
            clip_path=c2,
            embeddings={"campplus_zh_en_advanced": [0.0, 1.0]},
        )

        all_samples = repo.list_all_samples()
        assert {s.sample_id for s in all_samples} == {"s1", "s2"}

        repo.upsert_job_speaker_voiceprint(
            job_id="job-1",
            speaker_label="SPEAKER_00",
            status="human_confirmed",
            matched_profile_id=bob.profile_id,
            confirmed_to_voiceprint=True,
        )
        repo.upsert_job_speaker_voiceprint(
            job_id="job-2",
            speaker_label="SPEAKER_00",
            status="auto_matched",
            matched_profile_id=alice.profile_id,
        )

        deleted_count = repo.delete_job_speaker_voiceprints("job-1")
        assert deleted_count == 1
        assert repo.list_job_speaker_voiceprints("job-1") == []
        assert len(repo.list_job_speaker_voiceprints("job-2")) == 1
        # 刪除任務映射不可動到已確認入庫的樣本與人物
        assert repo.get_sample("s2") is not None
        assert repo.get_profile(bob.profile_id) is not None
    finally:
        repo.close()


def test_migration_001_to_002_upgrades_legacy_db_and_preserves_native_embeddings(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.repo import _MIGRATIONS_DIR, open_voiceprint_repo

    db_path = tmp_path / "legacy_vp.db"
    clips_dir = tmp_path / "clips"

    # 先手動建立僅套用 001 的舊版資料庫，並寫入一筆既有任務說話者紀錄
    conn = sqlite3.connect(db_path)
    sql_001 = (_MIGRATIONS_DIR / "001_voiceprints.sql").read_text(encoding="utf-8")
    for stmt in [s.strip() for s in sql_001.split(";") if s.strip()]:
        conn.execute(stmt)
    conn.execute(
        "INSERT INTO schema_migrations (version) VALUES ('001_voiceprints.sql')"
    )
    conn.execute(
        """
        INSERT INTO job_speaker_voiceprints
            (job_id, speaker_label, status, confirmed_to_voiceprint)
        VALUES ('legacy-job', 'SPEAKER_00', 'unknown_no_profiles', 0)
        """
    )
    conn.commit()
    conn.close()

    # 開啟 Repository 應自動套用 002_native_embedding.sql
    repo = open_voiceprint_repo(f"sqlite:///{db_path}", clips_dir=clips_dir)
    try:
        conn = sqlite3.connect(db_path)
        applied = {
            row[0]
            for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(job_speaker_voiceprints)").fetchall()
        }
        conn.close()
        assert {"001_voiceprints.sql", "002_native_embedding.sql"}.issubset(applied)
        assert {"native_model", "native_dim", "native_vector"}.issubset(cols)

        legacy_row = repo.get_job_speaker_voiceprint("legacy-job", "SPEAKER_00")
        assert legacy_row is not None
        assert legacy_row.native_model is None
        assert legacy_row.native_vector is None

        # 寫入包含 native_model 與 native_vector 的新紀錄（自動 L2 正規化與 float32 打包）
        saved = repo.upsert_job_speaker_voiceprint(
            job_id="job-py",
            speaker_label="SPEAKER_01",
            status="unknown_no_profiles",
            native_model="pyannote_community_1",
            native_vector=[3.0, 4.0, 0.0],
        )
        assert saved.native_model == "pyannote_community_1"
        assert saved.native_vector is not None
        assert list(saved.native_vector) == pytest.approx([0.6, 0.8, 0.0], abs=1e-6)

        listed = repo.list_job_speaker_voiceprints("job-py")
        assert len(listed) == 1
        assert listed[0].native_model == "pyannote_community_1"
        assert list(listed[0].native_vector or ()) == pytest.approx([0.6, 0.8, 0.0], abs=1e-6)

        # 後續更新狀態時未傳入 native_vector，應保留原有原生向量不遺失
        prof = repo.create_profile("王經理")
        updated = repo.upsert_job_speaker_voiceprint(
            job_id="job-py",
            speaker_label="SPEAKER_01",
            status="human_confirmed",
            matched_profile_id=prof.profile_id,
            confirmed_to_voiceprint=True,
        )
        assert updated.native_model == "pyannote_community_1"
        assert list(updated.native_vector or ()) == pytest.approx([0.6, 0.8, 0.0], abs=1e-6)
    finally:
        repo.close()
