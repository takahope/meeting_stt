"""審閱 API v2 工單 05：任務正確稿唯讀評測與參考稿學習測試套件。

涵蓋範圍：
  - POST /api/v1/jobs/{job_id}/eval（各階段 CER、term_hit_rate、missed_terms、rule_overcorrections、llm 階段）
  - 評測純唯讀保證（不寫入輸出目錄檔案、不修改詞庫與任務資料庫）
  - POST /api/v1/jobs/{job_id}/learn-reference（寫入別名與 alias_observations、自動升級、terms_only、X-Meeting-User）
  - 12 字片段隱私上限、404/400/422 錯誤處理、Bearer 認證與 OpenAPI 強型別 Schema
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest


# ── Fixtures & 輔助函式 ───────────────────────────────────────────────────


@pytest.fixture
def glossary_db(tmp_path: Path):
    """以暫存 SQLite 建立共用詞庫資料庫，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "glossary.db"
    url = f"sqlite:///{db}"
    repo = open_glossary_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def jobs_db(tmp_path: Path):
    """以暫存 SQLite 建立本機任務資料庫，回傳 (repo, url)。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "jobs.db"
    url = f"sqlite:///{db}"
    repo = open_job_repo(url)
    yield repo, url
    repo.close()


@pytest.fixture
def empty_config(tmp_path: Path) -> Path:
    """建立空的隔離設定檔，避免讀取外部或個人設定。"""
    cfg_file = tmp_path / "empty_config.toml"
    cfg_file.write_text("", encoding="utf-8")
    return cfg_file


@pytest.fixture
def api_client(tmp_path: Path, glossary_db, jobs_db, empty_config: Path):
    """建立注入暫存資料庫與隔離設定檔的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    _, g_url = glossary_db
    _, j_url = jobs_db
    app = create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_config,
        domain="資安",
        jobs_base_dir=tmp_path / "jobs",
    )
    return TestClient(app)


def _write_raw_asr_file(
    dest_dir: Path,
    segments_engines: list[dict[str, str]],
    *,
    filename: str = "raw_asr.json",
    language: str = "zh",
) -> Path:
    """建立多段／多引擎合成 raw_asr.json 並回傳檔案路徑。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    all_engines: set[str] = set()
    segments = []
    for idx, eng_map in enumerate(segments_engines, start=1):
        all_engines.update(eng_map.keys())
        segments.append(
            {
                "segment_id": idx,
                "start": float((idx - 1) * 5),
                "end": float(idx * 5),
                "speaker": "SPEAKER_00",
                "results": {
                    eng: {"text": txt, "words": None, "error": None}
                    for eng, txt in eng_map.items()
                },
            }
        )
    data = {
        "schema_version": 1,
        "recording": "synthetic_meeting.m4a",
        "language": language,
        "diarization_backend": "test",
        "asr_prompts_ref": {},
        "segments": segments,
        "engines": {
            eng: {"model": "test-model", "runtime": "test", "seconds": 1.0}
            for eng in sorted(all_engines)
        },
    }
    p = dest_dir / filename
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _snapshot_sqlite(db_path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """擷取 SQLite 資料庫所有資料表內容快照（供唯讀斷言比對）。"""
    conn = sqlite3.connect(db_path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        snap: dict[str, list[tuple[Any, ...]]] = {}
        for tbl in tables:
            snap[tbl] = conn.execute(f"SELECT * FROM {tbl}").fetchall()
        return snap
    finally:
        conn.close()


# ── Slice 1：POST /api/v1/jobs/{job_id}/eval 基本評測與純唯讀保證 ────────


class TestJobEvalBasics:
    def test_eval_returns_stages_metrics_overcorrections_and_is_readonly(
        self, tmp_path: Path, api_client, glossary_db, jobs_db
    ):
        """評測應回傳 raw/rule 各階段 CER、命中率、漏詞與規則誤改，且全程純唯讀並嚴守 12 字片段上限。"""
        g_repo, g_url = glossary_db
        j_repo, j_url = jobs_db

        # 準備詞庫：資安署（別名 治安署）、資安（別名 治安，刻意造成誤改）、零信任（無別名，造成漏詞）
        tid_agency = g_repo.add_term("資安署", "資安", "zh", status="active")
        g_repo.upsert_alias(tid_agency, "治安署", "manual_seed", is_verified=1)

        tid_sec = g_repo.add_term("資安", "資安", "zh", status="active")
        g_repo.upsert_alias(tid_sec, "治安", "manual_seed", is_verified=1)

        g_repo.add_term("零信任", "資安", "zh", status="active")

        job_id = "eval-job-001"
        job_dir = tmp_path / "jobs" / job_id
        raw_path = _write_raw_asr_file(
            job_dir,
            [{"cohere": "治安署宣布淋新任新政策與治安問題"}],
        )
        j_repo.create_job(
            job_id,
            "synthetic_meeting.m4a",
            domain_tag="資安",
            raw_asr_path=str(raw_path),
        )

        # 記錄執行前磁碟檔案與 DB 快照
        files_before = sorted(p.name for p in job_dir.iterdir())
        g_db_path = Path(g_url.removeprefix("sqlite:///"))
        j_db_path = Path(j_url.removeprefix("sqlite:///"))
        g_snap_before = _snapshot_sqlite(g_db_path)
        j_snap_before = _snapshot_sqlite(j_db_path)

        gold_text = "資安署宣布零信任新政策與治安問題"
        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/eval",
            json={"reference_text": gold_text},
        )
        assert resp.status_code == 200, resp.text
        report = resp.json()

        assert report["raw_asr_path"] == str(raw_path)
        assert report["gold_chars"] > 0

        stages = {s["stage"]: s for s in report["stages"]}
        assert "raw:cohere" in stages
        assert "rule:cohere" in stages

        raw_stage = stages["raw:cohere"]
        rule_stage = stages["rule:cohere"]

        # raw 階段漏掉「資安署」與「零信任」
        assert raw_stage["cer"] > 0.0
        assert raw_stage["term_total"] == 3  # 資安署、資安(內含於資安署)、零信任
        raw_missed = {m["term"] for m in raw_stage["missed_terms"]}
        assert "資安署" in raw_missed
        assert "零信任" in raw_missed

        # rule 階段修正「治安署」→「資安署」，命中率提升，但「治安」→「資安」構成規則誤改
        assert rule_stage["term_hit_rate"] > raw_stage["term_hit_rate"]
        rule_missed = {m["term"] for m in rule_stage["missed_terms"]}
        assert "資安署" not in rule_missed
        assert "零信任" in rule_missed
        assert any(
            oc["alias"] == "治安" and oc["canonical"] == "資安"
            for oc in rule_stage["rule_overcorrections"]
        )

        # 隱私檢查：所有片段長度不超過 12 字
        for stage in report["stages"]:
            for m in stage["missed_terms"]:
                assert len(m["term"]) <= 12
                for frag in m["misheard"]:
                    assert len(frag) <= 12
            for oc in stage["rule_overcorrections"]:
                assert len(oc["alias"]) <= 12
                assert len(oc["canonical"]) <= 12
                assert len(oc["context"]) <= 12

        # 純唯讀檢查：未寫入磁碟檔，詞庫與任務 DB 完全無變動
        files_after = sorted(p.name for p in job_dir.iterdir())
        assert files_after == files_before
        assert _snapshot_sqlite(g_db_path) == g_snap_before
        assert _snapshot_sqlite(j_db_path) == j_snap_before


# ── Slice 2：POST /api/v1/jobs/{job_id}/eval 進階與錯誤處理 ─────────────


class TestJobEvalLlmDegradedAndErrors:
    def test_eval_includes_llm_stage_ordered_numerically_and_s2tw_raw(
        self, tmp_path: Path, api_client, glossary_db, jobs_db
    ):
        """有 llm_corrected_text 時應依 segment_id 數值升序傳入並涵蓋 llm 階段；簡體 raw_asr 自動轉繁體。"""
        g_repo, _ = glossary_db
        j_repo, _ = jobs_db

        g_repo.add_term("資安署", "資安", "zh", status="active")

        job_id = "eval-llm-order"
        job_dir = tmp_path / "jobs" / job_id
        # 故意放 10 段（簡體輸出「资安署」應在讀入時自動 s2tw 轉為「資安署」）
        seg_list = [{"cohere": f"第{i}段"} for i in range(1, 10)]
        seg_list.append({"cohere": "第十段资安署"})
        raw_path = _write_raw_asr_file(job_dir, seg_list, language="zh")

        j_repo.create_job(
            job_id,
            "synthetic_meeting.m4a",
            domain_tag="資安",
            raw_asr_path=str(raw_path),
        )
        # 刻意打亂 JSON 鍵順序並包含 "2" 與 "10"：若以字串排序會把 "10" 排在 "2" 前而造成較高 CER
        j_repo.update_llm_corrected_text(
            job_id,
            {
                "10": "第十段資安署",
                "2": "第二段開始",
                "1": "第一段報告",
            },
            fusion_applied=True,
        )

        gold_text = "第一段報告 第二段開始 第十段資安署"
        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/eval",
            json={"reference_text": gold_text},
        )
        assert resp.status_code == 200, resp.text
        stages = {s["stage"]: s for s in resp.json()["stages"]}

        assert "raw:cohere" in stages
        assert "rule:cohere" in stages
        assert "llm" in stages
        # 數值升序拼接成「第一段報告 第二段開始 第十段資安署」，與 gold 完全吻合 → CER == 0.0
        assert stages["llm"]["cer"] == pytest.approx(0.0)
        assert stages["llm"]["term_hit_rate"] == pytest.approx(1.0)
        # 簡體「资安署」讀入時已轉繁體，故 raw 階段也能命中「資安署」
        assert stages["raw:cohere"]["term_hit_rate"] == pytest.approx(1.0)

    def test_eval_degrades_gracefully_without_glossary(
        self, tmp_path: Path, jobs_db, empty_config: Path
    ):
        """未設定 glossary_url（或詞庫無法開啟）時仍可降級執行純唯讀評測。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        j_repo, j_url = jobs_db
        job_id = "eval-no-glossary"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "我們討論資安政策"}],
        )
        j_repo.create_job(job_id, "m.m4a", raw_asr_path=str(raw_path))

        client = TestClient(
            create_app(
                glossary_url=None,
                jobs_db_url=j_url,
                config_path=empty_config,
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        resp = client.post(
            f"/api/v1/jobs/{job_id}/eval",
            json={"reference_text": "我們討論資安政策"},
        )
        assert resp.status_code == 200
        stages = [s["stage"] for s in resp.json()["stages"]]
        assert stages == ["raw:cohere"]
        assert resp.json()["stages"][0]["cer"] == pytest.approx(0.0)

    def test_eval_respects_domain_override(
        self, tmp_path: Path, api_client, glossary_db, jobs_db
    ):
        """請求指定 domain 時，應以該領域的標準詞計算命中率。"""
        g_repo, _ = glossary_db
        j_repo, _ = jobs_db

        g_repo.add_term("健保署", "醫療", "zh", status="active")

        job_id = "eval-domain-med"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "今天拜訪建保署"}],
        )
        j_repo.create_job(job_id, "m.m4a", raw_asr_path=str(raw_path))

        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/eval",
            json={"reference_text": "今天拜訪健保署", "domain": "醫療"},
        )
        assert resp.status_code == 200
        stages = {s["stage"]: s for s in resp.json()["stages"]}
        assert stages["raw:cohere"]["term_total"] == 1
        assert stages["raw:cohere"]["term_hits"] == 0
        assert stages["raw:cohere"]["missed_terms"][0]["term"] == "健保署"

    def test_eval_error_responses(self, tmp_path: Path, api_client, jobs_db):
        """測試 404（任務不存在）、400（無效或缺失 raw_asr_path）、422（空白正確稿）。"""
        j_repo, _ = jobs_db

        # 1. 422：空白或純空白 reference_text
        assert (
            api_client.post("/api/v1/jobs/any/eval", json={"reference_text": ""}).status_code
            == 422
        )
        assert (
            api_client.post("/api/v1/jobs/any/eval", json={"reference_text": "   \n"}).status_code
            == 422
        )

        # 2. 404：任務不存在
        assert (
            api_client.post(
                "/api/v1/jobs/not-exist/eval", json={"reference_text": "正確文字"}
            ).status_code
            == 404
        )

        # 3. 400：無 raw_asr_path
        j_repo.create_job("no-raw", "m.m4a", raw_asr_path=None)
        assert (
            api_client.post(
                "/api/v1/jobs/no-raw/eval", json={"reference_text": "正確文字"}
            ).status_code
            == 400
        )

        # 4. 400：raw_asr_path 檔案不存在
        j_repo.create_job("missing-file", "m.m4a", raw_asr_path=str(tmp_path / "absent.json"))
        assert (
            api_client.post(
                "/api/v1/jobs/missing-file/eval", json={"reference_text": "正確文字"}
            ).status_code
            == 400
        )

        # 5. 400：raw_asr_path 內容無效
        bad_raw = tmp_path / "bad_raw.json"
        bad_raw.write_text("{not-valid", encoding="utf-8")
        j_repo.create_job("bad-raw", "m.m4a", raw_asr_path=str(bad_raw))
        assert (
            api_client.post(
                "/api/v1/jobs/bad-raw/eval", json={"reference_text": "正確文字"}
            ).status_code
            == 400
        )


# ── Slice 3：POST /api/v1/jobs/{job_id}/learn-reference 核心學習 ──────────


class TestJobLearnReference:
    def test_learn_reference_writes_aliases_observations_and_promotes(
        self, tmp_path: Path, api_client, glossary_db, jobs_db, monkeypatch
    ):
        """多引擎誤聽既有標準詞應寫入別名與 alias_observations，並回傳新增、升級、待確認與跳過明細。"""
        # 注入離線常見詞集合（避免連網）
        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())

        g_repo, _ = glossary_db
        j_repo, _ = jobs_db

        # 準備既有標準詞：
        # 1. 資安署（兩引擎都誤聽成「治安署」→ 應寫入並自動升級）
        # 2. 資通安全（兩引擎誤聽成「資訊安全」，但正確稿中「資訊安全」正常出現 → pending(in_reference)）
        # 3. 165（引擎寫「一六五」→ 數字寫法差異跳過）
        t_agency = g_repo.add_term("資安署", "資安", "zh", status="active")
        t_sec = g_repo.add_term("資通安全", "資安", "zh", status="active")
        g_repo.add_term("165", "資安", "zh", status="active")

        job_id = "learn-job-001"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [
                {
                    "cohere": "資訊安全很重要今天治安署請撥一六五宣布資訊安全法",
                    "breeze": "資訊安全很重要今天治安署請撥一六五推動資訊安全法",
                }
            ],
        )
        j_repo.create_job(job_id, "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))

        gold_text = "資訊安全很重要今天資安署請撥165推動資通安全法"
        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/learn-reference",
            json={"reference_text": gold_text},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

        assert body["raw_asr_path"] == str(raw_path)
        assert body["gold_path"] == "<http-request>"
        assert body["exit_code"] == 0

        # 「治安署」應新增且自動升級
        assert any(
            a["alias_text"] == "治安署" and a["canonical_term"] == "資安署"
            for a in body["added_aliases"]
        )
        assert any(
            p["alias_text"] == "治安署" and p["canonical_term"] == "資安署"
            for p in body["promoted"]
        )
        # 「資訊安全」在正確稿中出現 → 列為 pending(in_reference)，不升級
        assert any(
            p["alias_text"] == "資訊安全"
            and p["canonical_term"] == "資通安全"
            and p["reason"] == "in_reference"
            for p in body["pending"]
        )
        # 「一六五」→「165」應被跳過（數字寫法差異）
        assert any(
            s["wrong_span"] == "一六五" and s["corrected_span"] == "165"
            for s in body["skipped"]
        )

        # 詞庫持久化驗證：資安署的「治安署」已驗證；資通安全的「資訊安全」未驗證
        alias_agency = g_repo.get_alias(t_agency, "治安署")
        assert alias_agency is not None
        assert alias_agency.is_verified == 1
        assert alias_agency.source == "reference_diff"

        alias_sec = g_repo.get_alias(t_sec, "資訊安全")
        assert alias_sec is not None
        assert alias_sec.is_verified == 0

        # alias_observations 應有 2 個引擎的觀察紀錄
        engines_cnt, recordings_cnt = j_repo.count_alias_observations(
            "治安署", "資安署", "資安"
        )
        assert engines_cnt == 2
        assert recordings_cnt == 1

        # 隱私檢查：所有回傳片段 ≤ 12 字
        for a in body["added_aliases"]:
            assert len(a["alias_text"]) <= 12
            assert len(a["canonical_term"]) <= 12
        for s in body["skipped"]:
            assert len(s["wrong_span"]) <= 12
            assert len(s["corrected_span"]) <= 12


    def test_learn_reference_zh_variant_language_uses_zh_terms(
        self, tmp_path: Path, api_client, glossary_db, jobs_db, monkeypatch
    ):
        """raw_asr 語言為 zh-TW 時，仍要查 zh 詞庫（與 CLI 一致），否則什麼都學不到。"""
        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())
        g_repo, _ = glossary_db
        j_repo, _ = jobs_db
        g_repo.add_term("資安署", "資安", "zh", status="active")

        job_id = "learn-job-zhtw"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "今天治安署宣布", "breeze": "今天治安署宣布"}],
            language="zh-TW",
        )
        j_repo.create_job(job_id, "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))

        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/learn-reference",
            json={"reference_text": "今天資安署宣布"},
        )
        assert resp.status_code == 200, resp.text
        assert any(
            a["alias_text"] == "治安署" and a["canonical_term"] == "資安署"
            for a in resp.json()["added_aliases"]
        )


# ── Slice 4：learn-reference 的 terms_only、操作者歸屬與錯誤處理 ─────────


class TestJobLearnReferenceOptionsAndErrors:
    def test_terms_only_filters_non_homophone_and_keeps_homophone(
        self, tmp_path: Path, api_client, glossary_db, jobs_db, monkeypatch
    ):
        """terms_only=true 應跳過音韻不相似之改寫，但保留音韻相近的誤聽別名。"""
        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())

        g_repo, _ = glossary_db
        j_repo, _ = jobs_db

        t_agency = g_repo.add_term("資安署", "資安", "zh", status="active")
        t_zero = g_repo.add_term("零信任", "資安", "zh", status="active")

        job_id = "learn-terms-only"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [
                {
                    # 「國防部」→「資安署」音韻不相似；「林信任」→「零信任」音韻相近
                    "cohere": "今天國防部推動林信任架構",
                }
            ],
        )
        j_repo.create_job(job_id, "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))

        resp = api_client.post(
            f"/api/v1/jobs/{job_id}/learn-reference",
            json={
                "reference_text": "今天資安署推動零信任架構",
                "terms_only": True,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

        added_pairs = {(a["alias_text"], a["canonical_term"]) for a in body["added_aliases"]}
        assert ("林信任", "零信任") in added_pairs
        assert ("國防部", "資安署") not in added_pairs
        assert any(
            s["wrong_span"] == "國防部"
            and s["corrected_span"] == "資安署"
            and "音韻" in s["reason"]
            for s in body["skipped"]
        )
        assert g_repo.get_alias(t_agency, "國防部") is None
        assert g_repo.get_alias(t_zero, "林信任") is not None

    def test_actor_attribution_via_header_config_and_default(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config: Path, monkeypatch
    ):
        """X-Meeting-User 應正確寫入 created_by，並依標頭 → 設定檔 → system 回退。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())

        g_repo, g_url = glossary_db
        j_repo, j_url = jobs_db
        t_agency = g_repo.add_term("資安署", "資安", "zh", status="active")
        t_zero = g_repo.add_term("零信任", "資安", "zh", status="active")

        job_id = "learn-actor"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "治安署推動林信任"}],
        )
        j_repo.create_job(job_id, "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))

        # 1. 有 X-Meeting-User 標頭（含空白與控制字元應淨化）
        client_default = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=empty_config,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        r1 = client_default.post(
            f"/api/v1/jobs/{job_id}/learn-reference",
            json={"reference_text": "資安署推動零信任"},
            headers={"X-Meeting-User": " alice\x00 "},
        )
        assert r1.status_code == 200
        a1 = g_repo.get_alias(t_agency, "治安署")
        assert a1 is not None and a1.created_by == "alice"

        # 2. 無標頭且設定檔未指定 user → 回退 "system"（換新誤聽測建立者）
        t_soc = g_repo.add_term("資安院", "資安", "zh", status="active")
        job_id_sys = "learn-actor-sys"
        raw_sys = _write_raw_asr_file(
            tmp_path / "jobs" / job_id_sys,
            [{"cohere": "治安院公告"}],
        )
        j_repo.create_job(job_id_sys, "m2.m4a", raw_asr_path=str(raw_sys))
        r2 = client_default.post(
            f"/api/v1/jobs/{job_id_sys}/learn-reference",
            json={"reference_text": "資安院公告"},
        )
        assert r2.status_code == 200
        a2 = g_repo.get_alias(t_soc, "治安院")
        assert a2 is not None and a2.created_by == "system"

        # 3. 設定檔指定 user = "bob" 且無標頭 → 回退 "bob"
        cfg_bob = tmp_path / "bob.toml"
        cfg_bob.write_text('user = "bob"\n', encoding="utf-8")
        client_bob = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=cfg_bob,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        t_cert = g_repo.add_term("憑證中心", "資安", "zh", status="active")
        job_id_bob = "learn-actor-bob"
        raw_bob = _write_raw_asr_file(
            tmp_path / "jobs" / job_id_bob,
            [{"cohere": "平正中心通知"}],
        )
        j_repo.create_job(job_id_bob, "m3.m4a", raw_asr_path=str(raw_bob))
        r3 = client_bob.post(
            f"/api/v1/jobs/{job_id_bob}/learn-reference",
            json={"reference_text": "憑證中心通知"},
        )
        assert r3.status_code == 200
        a3 = g_repo.get_alias(t_cert, "平正中心")
        assert a3 is not None and a3.created_by == "bob"
        assert g_repo.get_alias(t_zero, "林信任") is not None

    def test_learn_reference_error_responses(
        self, tmp_path: Path, api_client, jobs_db, empty_config: Path
    ):
        """測試 422（空白正確稿）、404（任務不存在）、400（未設定/無法開啟詞庫或無效 raw_asr）。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        j_repo, j_url = jobs_db

        # 1. 422：空白正確稿
        assert (
            api_client.post(
                "/api/v1/jobs/any/learn-reference", json={"reference_text": "   "}
            ).status_code
            == 422
        )

        # 2. 404：任務不存在
        assert (
            api_client.post(
                "/api/v1/jobs/no-such-job/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 404
        )

        # 3. 400：未設定 glossary_url（存在之任務應回 400；不存在之任務仍回 404）
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / "j-no-glossary", [{"cohere": "治安署公告"}]
        )
        j_repo.create_job("j-no-glossary", "m.m4a", raw_asr_path=str(raw_path))
        no_glossary_client = TestClient(
            create_app(
                glossary_url=None,
                jobs_db_url=j_url,
                config_path=empty_config,
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        assert (
            no_glossary_client.post(
                "/api/v1/jobs/absent/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 404
        )
        assert (
            no_glossary_client.post(
                "/api/v1/jobs/j-no-glossary/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 400
        )

        # 4. 400：詞庫 URL 無法開啟
        bad_glossary_client = TestClient(
            create_app(
                glossary_url="invalid://not-a-repo",
                jobs_db_url=j_url,
                config_path=empty_config,
                jobs_base_dir=tmp_path / "jobs",
            )
        )
        assert (
            bad_glossary_client.post(
                "/api/v1/jobs/j-no-glossary/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 400
        )

        # 5. 400：任務缺少 raw_asr_path 或檔案不存在／無效
        j_repo.create_job("learn-no-raw", "m.m4a", raw_asr_path=None)
        assert (
            api_client.post(
                "/api/v1/jobs/learn-no-raw/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 400
        )
        j_repo.create_job(
            "learn-missing-raw", "m.m4a", raw_asr_path=str(tmp_path / "missing.json")
        )
        assert (
            api_client.post(
                "/api/v1/jobs/learn-missing-raw/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 400
        )


# ── Slice 5：Bearer 認證、OpenAPI 強型別 Schema 與靜態託管路由順序 ──────


class TestAuthOpenApiAndStaticOrder:
    def test_bearer_auth_enforced_on_eval_and_learn_reference(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config: Path, monkeypatch
    ):
        """設定 SERVICE_API_KEY 後，兩個端點未帶有效 Bearer token 應回傳 401。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        monkeypatch.setenv("SERVICE_API_KEY", "v2-eval-secret")
        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())

        g_repo, g_url = glossary_db
        j_repo, j_url = jobs_db
        g_repo.add_term("資安署", "資安", "zh", status="active")

        job_id = "auth-job"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "治安署公告"}],
        )
        j_repo.create_job(job_id, "m.m4a", raw_asr_path=str(raw_path))

        client = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=empty_config,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
            )
        )

        # 無憑證與錯誤憑證皆回傳 401
        for bad_headers in ({}, {"Authorization": "Bearer wrong-token"}):
            assert (
                client.post(
                    f"/api/v1/jobs/{job_id}/eval",
                    json={"reference_text": "資安署公告"},
                    headers=bad_headers,
                ).status_code
                == 401
            )
            assert (
                client.post(
                    f"/api/v1/jobs/{job_id}/learn-reference",
                    json={"reference_text": "資安署公告"},
                    headers=bad_headers,
                ).status_code
                == 401
            )

        # 正確 Bearer token 應通過
        ok_headers = {"Authorization": "Bearer v2-eval-secret"}
        assert (
            client.post(
                f"/api/v1/jobs/{job_id}/eval",
                json={"reference_text": "資安署公告"},
                headers=ok_headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/jobs/{job_id}/learn-reference",
                json={"reference_text": "資安署公告"},
                headers=ok_headers,
            ).status_code
            == 200
        )

    def test_openapi_schema_includes_typed_models(self, api_client):
        """OpenAPI 契約應包含 eval 與 learn-reference 端點及其強型別請求／回應模型。"""
        schema = api_client.get("/openapi.json").json()
        paths = schema["paths"]
        assert "/api/v1/jobs/{job_id}/eval" in paths
        assert "/api/v1/jobs/{job_id}/learn-reference" in paths

        schemas = schema["components"]["schemas"]
        for model_name in (
            "JobEvalRequest",
            "JobEvalResponse",
            "EvalStageOut",
            "MissedTermOut",
            "RuleOvercorrectionOut",
            "JobLearnReferenceRequest",
            "JobLearnReferenceResponse",
            "LearnAliasResultOut",
            "LearnSkippedChangeOut",
            "LearnPromotedAliasOut",
            "LearnPendingAliasOut",
        ):
            assert model_name in schemas, f"OpenAPI schemas 缺少 {model_name}"

        assert "reference_text" in schemas["JobEvalRequest"]["properties"]
        assert "domain" in schemas["JobEvalRequest"]["properties"]
        assert "stages" in schemas["JobEvalResponse"]["properties"]
        assert "reference_text" in schemas["JobLearnReferenceRequest"]["properties"]
        assert "terms_only" in schemas["JobLearnReferenceRequest"]["properties"]
        assert "added_aliases" in schemas["JobLearnReferenceResponse"]["properties"]
        assert "promoted" in schemas["JobLearnReferenceResponse"]["properties"]
        assert "pending" in schemas["JobLearnReferenceResponse"]["properties"]
        assert "skipped" in schemas["JobLearnReferenceResponse"]["properties"]

    def test_routes_registered_before_spa_fallback(
        self, tmp_path: Path, glossary_db, jobs_db, empty_config: Path, monkeypatch
    ):
        """啟用 static_dir 時，eval 與 learn-reference 端點不得被 SPA 回退攔截。"""
        from fastapi.testclient import TestClient
        from pipeline.review_api import create_app

        monkeypatch.setattr("pipeline.glossary.common_words._common_words_cache", set())

        static_dir = tmp_path / "dist"
        static_dir.mkdir()
        (static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

        g_repo, g_url = glossary_db
        j_repo, j_url = jobs_db
        g_repo.add_term("資安署", "資安", "zh", status="active")

        job_id = "spa-order-job"
        raw_path = _write_raw_asr_file(
            tmp_path / "jobs" / job_id,
            [{"cohere": "治安署公告"}],
        )
        j_repo.create_job(job_id, "m.m4a", raw_asr_path=str(raw_path))

        client = TestClient(
            create_app(
                glossary_url=g_url,
                jobs_db_url=j_url,
                config_path=empty_config,
                domain="資安",
                jobs_base_dir=tmp_path / "jobs",
                static_dir=static_dir,
            )
        )
        assert (
            client.post(
                f"/api/v1/jobs/{job_id}/eval",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/jobs/{job_id}/learn-reference",
                json={"reference_text": "資安署公告"},
            ).status_code
            == 200
        )


# ── 審查修正（2026-12-11）：重複詞條／別名回 409、eval 詞庫錯誤要回報 ─────


def test_create_existing_term_returns_409(api_client, glossary_db):
    g_repo, _ = glossary_db
    g_repo.add_term("零信任", "資安", "zh", status="deprecated")
    resp = api_client.post(
        "/api/v1/glossary/terms",
        json={"canonical_term": "零信任", "status": "active", "aliases": ["零性任"]},
    )
    assert resp.status_code == 409, resp.text
    t = g_repo.get_term_by_canonical("零信任", "資安", "zh")
    assert g_repo.get_alias(t.id, "零性任") is None


def test_create_existing_alias_returns_409(api_client, glossary_db):
    g_repo, _ = glossary_db
    tid = g_repo.add_term("零信任", "資安", "zh", status="active")
    g_repo.upsert_alias(tid, "零性任", "llm_auto", is_verified=1, created_by="t")
    resp = api_client.post(
        f"/api/v1/glossary/terms/{tid}/aliases",
        json={"alias_text": "零性任", "source": "manual_seed", "is_verified": False},
    )
    assert resp.status_code == 409, resp.text
    a = g_repo.get_alias(tid, "零性任")
    assert a.source == "llm_auto" and a.occurrence_count == 1


def test_eval_reports_broken_glossary(tmp_path: Path, jobs_db, empty_config: Path):
    """詞庫 URL 有設定但開不起來 → 503，而不是默默回 200。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    j_repo, j_url = jobs_db
    raw_path = _write_raw_asr_file(tmp_path / "jobs" / "e1", [{"cohere": "資安演練"}])
    j_repo.create_job("e1", "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))
    bad_url = f"sqlite:///{tmp_path / 'no_such_dir' / 'g.db'}"
    client = TestClient(create_app(
        glossary_url=bad_url, jobs_db_url=j_url, config_path=empty_config,
        domain="資安", jobs_base_dir=tmp_path / "jobs",
    ))
    resp = client.post("/api/v1/jobs/e1/eval", json={"reference_text": "資安演練"})
    assert resp.status_code == 503, resp.text


@pytest.mark.parametrize("fusion_applied", [False, None])
def test_eval_omits_llm_stage_without_fusion(tmp_path: Path, api_client, jobs_db, fusion_applied):
    """未跑 LLM 融合（False）或舊任務狀態未知（None）→ 不產出 llm 階段。"""
    j_repo, _ = jobs_db
    raw_path = _write_raw_asr_file(tmp_path / "jobs" / "nf", [{"cohere": "資安演練"}])
    j_repo.create_job("nf", "m.m4a", domain_tag="資安", raw_asr_path=str(raw_path))
    j_repo.update_llm_corrected_text("nf", {"1": "資安演練"}, fusion_applied=fusion_applied)
    resp = api_client.post("/api/v1/jobs/nf/eval", json={"reference_text": "資安演練"})
    assert resp.status_code == 200, resp.text
    assert "llm" not in [st["stage"] for st in resp.json()["stages"]]


def test_migration_003_adds_fusion_flag_to_existing_db(tmp_path: Path):
    """既有只跑過 001/002 的 jobs DB，開啟時會補上 llm_fusion_applied 欄位（舊任務為 NULL）。"""
    import sqlite3

    from pipeline.glossary.repo import _MIGRATIONS_DIR, _split_sql, open_job_repo

    db = tmp_path / "old_jobs.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMP)")
    for name in ("001_jobs.sql", "002_alias_observations.sql"):
        for stmt in _split_sql((_MIGRATIONS_DIR / "local" / name).read_text(encoding="utf-8")):
            conn.execute(stmt)
        conn.execute("INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)", (name,))
    conn.execute("INSERT INTO transcription_jobs (job_id, audio_uri) VALUES ('old', 'm.m4a')")
    conn.commit(); conn.close()

    repo = open_job_repo(f"sqlite:///{db}")
    record = repo.get_job("old")
    repo.update_llm_corrected_text("old", {"1": "x"}, fusion_applied=True)
    updated = repo.get_job("old")
    repo.close()
    assert "llm_fusion_applied" in record and record["llm_fusion_applied"] is None
    assert updated["llm_fusion_applied"] == 1
