"""Ticket 61：雙向量聲紋比對決策與日文驗證閘門測試。"""

from __future__ import annotations

from pathlib import Path

import pytest


def _seed_two_people(tmp_path: Path):
    from pipeline.voiceprint.extractor import CAMPPLUS_MODEL_NAME, PYANNOTE_MODEL_NAME
    from pipeline.voiceprint.repo import open_voiceprint_repo

    repo = open_voiceprint_repo(
        f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=tmp_path / "clips"
    )
    alice = repo.create_profile("王經理")
    bob = repo.create_profile("陳工程師")

    for prof, cam_vec, py_vec in [
        (alice, [1.0, 0.0, 0.0], [1.0, 0.0, 0.0]),
        (bob, [0.0, 1.0, 0.0], [0.0, 1.0, 0.0]),
    ]:
        clip = repo.sample_clip_path(prof.profile_id, f"s_{prof.profile_id}")
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"RIFF")
        embs = {CAMPPLUS_MODEL_NAME: cam_vec}
        if py_vec is not None:
            embs[PYANNOTE_MODEL_NAME] = py_vec
        repo.add_sample(
            profile_id=prof.profile_id,
            sample_id=f"s_{prof.profile_id}",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=5.0,
            clip_path=clip,
            embeddings=embs,
        )
    return repo, alice, bob


def test_matcher_prefers_pyannote_native_and_ignores_campplus_conflict(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.extractor import PYANNOTE_MODEL_NAME
    from pipeline.voiceprint.matcher import match_speaker_voiceprint

    repo, alice, bob = _seed_two_people(tmp_path)
    try:
        # pyannote 原生向量高信心指向 王經理 (score ~0.98 > 0.65, margin > 0.08)
        # 即使 CAM++ 強烈指向 陳工程師 (score=1.0)，仍必須採用 pyannote 原生結果且忽略衝突
        res = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.0, 1.0, 0.0],
            pyannote_vector=[0.98, 0.199, 0.0],
            language="zh",
            ja_verified=False,
        )
        assert res.status == "auto_matched"
        assert res.matched_profile_id == alice.profile_id
        assert res.matched_display_name == "王經理"
        assert res.embedding_model == PYANNOTE_MODEL_NAME
        assert res.score == pytest.approx(0.98, abs=0.01)
        assert res.matched_profile_id != bob.profile_id
    finally:
        repo.close()


def test_matcher_falls_back_to_campplus_when_pyannote_missing_or_below_threshold(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.extractor import CAMPPLUS_MODEL_NAME
    from pipeline.voiceprint.matcher import match_speaker_voiceprint

    repo, alice, bob = _seed_two_people(tmp_path)
    try:
        # pyannote 分數不足（向量在 z 軸正交，score=0.0），退回 CAM++ 指向陳工程師
        res = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.05, 0.998, 0.0],
            pyannote_vector=[0.0, 0.0, 1.0],
            language="zh",
        )
        assert res.status == "auto_matched"
        assert res.matched_profile_id == bob.profile_id
        assert res.matched_display_name == "陳工程師"
        assert res.embedding_model == CAMPPLUS_MODEL_NAME

        # 無 pyannote 向量（如 Nemotron 後端），直接用 CAM++
        res_cam_only = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.99, 0.14, 0.0],
            pyannote_vector=None,
            language="en",
        )
        assert res_cam_only.status == "auto_matched"
        assert res_cam_only.matched_profile_id == alice.profile_id
    finally:
        repo.close()


def test_matcher_rejects_low_confidence_and_ambiguous_margin_and_never_writes_back(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.matcher import match_speaker_voiceprint

    repo, alice, bob = _seed_two_people(tmp_path)
    try:
        before_alice = len(repo.list_samples(alice.profile_id))
        before_bob = len(repo.list_samples(bob.profile_id))

        # 1) 低於門檻（campplus_threshold=0.65，向量 [0.4, 0.4, 0.82] 對兩者皆 ~0.4）
        low = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.4, 0.4, 0.8246],
            language="zh",
        )
        assert low.status == "unknown_low_confidence"
        assert low.matched_profile_id is None
        assert len(low.candidates) == 2

        # 2) 超過門檻但與第二名差距 < margin (0.08)
        # [0.72, 0.694, 0] → 對 alice=0.72 (>=0.65), 對 bob=0.694, margin=0.026 (<0.08)
        amb = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.72, 0.69397, 0.0],
            language="zh",
        )
        assert amb.status == "unknown_ambiguous_margin"
        assert amb.matched_profile_id is None
        assert amb.score == pytest.approx(0.72, abs=0.01)
        assert amb.margin is not None and amb.margin < 0.08

        # 絕不自動寫回聲紋庫
        assert len(repo.list_samples(alice.profile_id)) == before_alice
        assert len(repo.list_samples(bob.profile_id)) == before_bob
    finally:
        repo.close()


def test_matcher_allows_single_profile_without_margin_and_empty_roster_returns_no_profiles(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.extractor import CAMPPLUS_MODEL_NAME
    from pipeline.voiceprint.matcher import match_speaker_voiceprint
    from pipeline.voiceprint.repo import open_voiceprint_repo

    repo = open_voiceprint_repo(
        f"sqlite:///{tmp_path / 'vp.db'}", clips_dir=tmp_path / "clips"
    )
    try:
        empty = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[1.0, 0.0],
            language="zh",
        )
        assert empty.status == "unknown_no_profiles"
        assert empty.matched_profile_id is None

        solo = repo.create_profile("林主任")
        clip = repo.sample_clip_path(solo.profile_id, "s1")
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"RIFF")
        repo.add_sample(
            profile_id=solo.profile_id,
            sample_id="s1",
            source_type="enrollment_upload",
            language="zh",
            duration_sec=4.0,
            clip_path=clip,
            embeddings={CAMPPLUS_MODEL_NAME: [1.0, 0.0]},
        )

        # 名冊僅 1 人時，只需通過門檻即可自動匹配（margin 為 None）
        matched = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.95, 0.312],
            language="zh",
        )
        assert matched.status == "auto_matched"
        assert matched.matched_profile_id == solo.profile_id
        assert matched.margin is None
    finally:
        repo.close()


def test_matcher_japanese_gate_blocks_until_ja_verified(tmp_path: Path) -> None:
    from pipeline.voiceprint.matcher import match_speaker_voiceprint

    repo, alice, _ = _seed_two_people(tmp_path)
    try:
        # 即使完全命中 1.0，ja 且 ja_verified=False 仍強制未知
        blocked = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[1.0, 0.0, 0.0],
            pyannote_vector=[1.0, 0.0, 0.0],
            language="ja",
            ja_verified=False,
        )
        assert blocked.status == "unknown_japanese_unverified"
        assert blocked.matched_profile_id is None
        assert "日文" in blocked.reason
        assert blocked.candidates  # 仍附帶候選分數供診斷測試檢視

        # 解鎖後正常匹配
        unlocked = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[1.0, 0.0, 0.0],
            pyannote_vector=[1.0, 0.0, 0.0],
            language="ja",
            ja_verified=True,
        )
        assert unlocked.status == "auto_matched"
        assert unlocked.matched_profile_id == alice.profile_id
    finally:
        repo.close()


def test_matcher_allows_multiple_speaker_labels_to_match_same_person(
    tmp_path: Path,
) -> None:
    from pipeline.voiceprint.matcher import match_speaker_voiceprint

    repo, alice, _ = _seed_two_people(tmp_path)
    try:
        # 同場錄音 SPEAKER_00 與 SPEAKER_02 獨立比對，皆高信心對應同一真人
        res_00 = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.99, 0.14, 0.0],
            language="zh",
        )
        res_02 = match_speaker_voiceprint(
            repo=repo,
            campplus_vector=[0.98, 0.19, 0.0],
            language="zh",
        )
        assert res_00.status == "auto_matched"
        assert res_02.status == "auto_matched"
        assert res_00.matched_profile_id == alice.profile_id
        assert res_02.matched_profile_id == alice.profile_id
    finally:
        repo.close()
