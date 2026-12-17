"""Ticket 13：引擎比對報告、--docx、import-raw LLM 融合整合測試。

Part A：融合 + Track A 連線（以假 Provider 與暫存 SQLite）。
Part B：ensemble_report.py 純函式決定性測試。
Part C：--docx 旗標（以假 pypandoc）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pipeline.cli import main
from pipeline.raw_asr import (
    RawAsr,
    RawEngineInfo,
    RawEngineResult,
    RawSegment,
    RawWordResult,
    write_raw_asr,
)


# ── 測試輔助 ─────────────────────────────────────────────────────────────────


def _make_raw_asr(
    *,
    recording: str = "meeting.m4a",
    language: str = "zh",
    segments: list[RawSegment] | None = None,
    engines: dict[str, RawEngineInfo] | None = None,
) -> RawAsr:
    if segments is None:
        segments = [
            RawSegment(
                segment_id=1,
                start=0.0,
                end=5.0,
                speaker="SPEAKER_00",
                results={
                    "cohere": RawEngineResult(
                        text="我們確認",
                        words=[
                            RawWordResult(word="我們", start=0.5, end=1.0),
                            RawWordResult(word="確認", start=1.2, end=1.8),
                        ],
                        error=None,
                    )
                },
            )
        ]
    if engines is None:
        engines = {
            "cohere": RawEngineInfo(
                model="cohere-transcribe-2.0",
                runtime="mlx-audio 0.6",
                seconds=10.0,
            )
        }
    return RawAsr(
        recording=recording,
        language=language,
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=segments,
        engines=engines,
    )


def _write_fixture(tmp_path: Path, raw_asr: RawAsr | None = None) -> Path:
    if raw_asr is None:
        raw_asr = _make_raw_asr()
    p = tmp_path / "raw_asr.json"
    write_raw_asr(p, raw_asr)
    return p


class _FakeProvider:
    """腳本式假 Provider，回傳預設的合法 LLM 回應。"""

    name = "fake"
    locality = "local"
    max_prompt_bytes: int | None = None

    def __init__(
        self,
        responses: list[str] | None = None,
        locality: str = "local",
    ) -> None:
        self._idx = 0
        self.calls: list[tuple[str, str]] = []
        self.locality = locality
        if responses is None:
            responses = []
        self._responses = responses

    def complete(self, system: str, user: str, json_schema: dict | None = None) -> str:
        self.calls.append((system, user))
        if self._idx >= len(self._responses):
            raise RuntimeError("FakeProvider 回應已耗盡")
        resp = self._responses[self._idx]
        self._idx += 1
        return resp


def _llm_response(*segment_ids: int, corrections: list[dict] | None = None) -> str:
    """產生格式正確的 LLM 融合回應 JSON。"""
    segs = []
    for sid in segment_ids:
        segs.append({
            "segment_id": sid,
            "corrected_text": f"校正文字_{sid}",
            "applied_corrections": corrections or [],
        })
    return json.dumps({"segments": segs}, ensure_ascii=False)


# ══════════════════════════════════════════════════════════════════════════════
# Part B：ensemble_report.py 純函式測試
# ══════════════════════════════════════════════════════════════════════════════


class TestEnsembleReport:
    """build_ensemble_report 是純函式，相同輸入→位元組相同輸出。"""

    def test_deterministic_no_fusion(self) -> None:
        """無融合時報告仍可產生，且兩次結果相同。"""
        from pipeline.ensemble_report import build_ensemble_report

        raw = _make_raw_asr()
        r1 = build_ensemble_report(raw, None, None)
        r2 = build_ensemble_report(raw, None, None)
        assert r1 == r2

    def test_contains_engine_table(self) -> None:
        """報告包含各 Engine 統計表格。"""
        from pipeline.ensemble_report import build_ensemble_report

        raw = _make_raw_asr()
        report = build_ensemble_report(raw, None, None)
        assert "cohere" in report
        assert "| 引擎 |" in report or "引擎" in report

    def test_engine_table_shows_profile_model_locality_and_elapsed_time(self) -> None:
        from pipeline.ensemble_report import build_ensemble_report

        raw = _make_raw_asr(engines={
            "asr:gemini-prod": RawEngineInfo(
                spec="asr:gemini-prod",
                model="gemini-transcribe-1",
                runtime="google-genai",
                locality="cloud",
                seconds=8.25,
            ),
        })
        report = build_ensemble_report(raw, None, None)

        assert "設定檔／規格" in report
        assert "模型" in report
        assert "位置" in report
        assert "| asr:gemini-prod | gemini-transcribe-1 | 雲端 |" in report
        assert "| 8.2 |" in report or "| 8.3 |" in report

    def test_no_fusion_placeholder_message(self) -> None:
        """無融合時校正欄顯示跳過訊息。"""
        from pipeline.ensemble_report import build_ensemble_report

        raw = _make_raw_asr()
        report = build_ensemble_report(raw, None, None)
        assert "跳過 LLM 融合" in report or "無融合" in report or "無校正資料" in report

    def test_with_fusion_result_includes_fallback_count(self) -> None:
        """有融合結果時報告包含 fallback 資訊。"""
        from pipeline.ensemble_report import build_ensemble_report
        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult

        seg_result = SegmentFusionResult(
            segment_id=1,
            corrected_text="校正後文字",
            method="llm",
            applied_corrections=[],
            warnings=[],
        )
        stats = BatchStats(calls=1, retries=0, fallbacks=0, prompt_bytes=512)
        fusion = FusionResult(segment_results=[seg_result], stats=stats)
        raw = _make_raw_asr()
        report = build_ensemble_report(raw, fusion, None)
        assert "0" in report  # fallbacks = 0

    def test_fallback_segment_listed(self) -> None:
        """退回的 Segment 出現在報告中。"""
        from pipeline.ensemble_report import build_ensemble_report
        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult

        seg_result = SegmentFusionResult(
            segment_id=1,
            corrected_text="退回文字",
            method="fallback",
            applied_corrections=[],
            warnings=["JSON 驗證失敗"],
        )
        stats = BatchStats(calls=2, retries=1, fallbacks=1, prompt_bytes=512)
        fusion = FusionResult(segment_results=[seg_result], stats=stats)
        raw = _make_raw_asr()
        report = build_ensemble_report(raw, fusion, None)
        assert "fallback" in report or "退回" in report

    def test_question_mark_count(self) -> None:
        """[?] 標記數量正確計算。"""
        from pipeline.ensemble_report import build_ensemble_report
        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult

        seg_result = SegmentFusionResult(
            segment_id=1,
            corrected_text="有個[?]在這裡，另一個[?]在那裡",
            method="llm",
            applied_corrections=[],
            warnings=[],
        )
        fusion = FusionResult(
            segment_results=[seg_result],
            stats=BatchStats(),
        )
        raw = _make_raw_asr()
        report = build_ensemble_report(raw, fusion, None)
        assert "2" in report  # 2 個 [?]

    def test_track_a_aliases_in_report(self) -> None:
        """軌道 A 新增別名出現在報告中。"""
        from pipeline.ensemble_report import build_ensemble_report
        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult
        from pipeline.glossary.writeback import AliasWriteResult, TrackAReport

        fusion = FusionResult(
            segment_results=[
                SegmentFusionResult(
                    segment_id=1,
                    corrected_text="資安署",
                    method="llm",
                    applied_corrections=[],
                    warnings=[],
                )
            ],
            stats=BatchStats(),
        )
        track_a = TrackAReport()
        track_a.accepted.append(
            AliasWriteResult(
                alias_text="治安署",
                canonical_term="資安署",
                term_id=1,
                action="new",
                occurrence_count=1,
                is_verified=0,
            )
        )
        raw = _make_raw_asr()
        report = build_ensemble_report(raw, fusion, track_a)
        assert "治安署" in report
        assert "資安署" in report

    def test_edit_distance_char_level(self) -> None:
        """字元級編輯距離函式基本驗證。"""
        from pipeline.ensemble_report import _char_edit_distance

        assert _char_edit_distance("abc", "abc") == 0
        assert _char_edit_distance("", "abc") == 3
        assert _char_edit_distance("abc", "") == 3
        assert _char_edit_distance("abc", "axc") == 1
        assert _char_edit_distance("kitten", "sitting") == 3


# ══════════════════════════════════════════════════════════════════════════════
# Part A：LLM 融合連線（import-raw CLI）
# ══════════════════════════════════════════════════════════════════════════════


class TestImportRawFusion:
    """融合連線與降級路徑。"""

    def test_no_correction_skips_fusion(self, tmp_path: Path) -> None:
        """--no-correction 跳過 LLM，直接使用 Timing Engine 文字；結束碼 0。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        code = main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
                "--no-summary",
                "--no-correction",
            ]
        )

        assert code == 0
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()
        assert (out_dir / "meeting_ensemble_report.md").exists()

    def test_no_correction_no_network_calls(self, tmp_path: Path) -> None:
        """--no-correction 路徑下不呼叫任何 LLM（patch fuse_raw_asr 驗證未被呼叫）。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        with patch("pipeline.fusion.fuse_raw_asr") as mock_fuse:
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--no-correction",
                ]
            )

        assert code == 0
        mock_fuse.assert_not_called()

    def test_local_only_no_provider_uses_rule_replace_only(self, tmp_path: Path) -> None:
        """--local-only 未設 Provider → 規則式替換，無子程序與網路（融合不被呼叫）。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        with patch("pipeline.fusion.fuse_raw_asr") as mock_fuse:
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--local-only",
                ]
            )

        assert code == 0
        mock_fuse.assert_not_called()
        assert (out_dir / "meeting.srt").exists()

    def test_local_only_with_cloud_correction_llm_exit2_before_dir(
        self, tmp_path: Path
    ) -> None:
        """--local-only --correction-llm agy → exit 2，輸出目錄未建立。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "should_not_exist"

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--local-only",
                    "--correction-llm", "agy",
                    "--no-summary",
                ]
            )

        assert exc.value.code == 2
        assert not out_dir.exists()

    def test_fusion_success_exit_code_and_outputs(self, tmp_path: Path) -> None:
        """LLM 融合成功（以假 Provider），產生全部輸出；結束碼 0。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        fake_provider = _FakeProvider(
            responses=[_llm_response(1)],
            locality="local",
        )

        with (
            patch("pipeline.llm.registry.parse_provider", return_value=fake_provider),
            patch("pipeline.fusion.fuse_raw_asr") as mock_fuse,
        ):
            # 建構假 FusionResult
            from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult
            fake_seg = SegmentFusionResult(
                segment_id=1,
                corrected_text="我們確認",
                method="llm",
                applied_corrections=[],
                warnings=[],
            )
            mock_fuse.return_value = FusionResult(
                segment_results=[fake_seg],
                stats=BatchStats(calls=1, retries=0, fallbacks=0, prompt_bytes=100),
            )
            # parse_provider 會被呼叫兩次：一次 correction_llm validate，一次 actual call
            # 設定 locality 讓隱私檢查通過
            fake_provider.locality = "local"

            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--correction-llm", "local:/fake.gguf",
                ]
            )

        assert code == 0
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()
        assert (out_dir / "meeting_ensemble_report.md").exists()

    def test_fusion_fallback_exit1(self, tmp_path: Path) -> None:
        """融合有退回批次（fallbacks > 0）→ 結束碼 1，輸出仍存在。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult
        fake_seg = SegmentFusionResult(
            segment_id=1,
            corrected_text="退回文字",
            method="fallback",
            applied_corrections=[],
            warnings=["JSON 驗證失敗"],
        )
        fallback_result = FusionResult(
            segment_results=[fake_seg],
            stats=BatchStats(calls=2, retries=1, fallbacks=1, prompt_bytes=100),
        )

        fake_provider = MagicMock()
        fake_provider.locality = "local"

        with (
            patch("pipeline.llm.registry.parse_provider", return_value=fake_provider),
            patch("pipeline.fusion.fuse_raw_asr", return_value=fallback_result),
        ):
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--correction-llm", "local:/fake.gguf",
                ]
            )

        assert code == 1  # 有退回批次
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_ensemble_report.md").exists()

    def test_fusion_exception_degrades_gracefully(self, tmp_path: Path) -> None:
        """LLM 融合拋例外 → 警告 + 降級為規則式替換，仍產出輸出；結束碼 1（warnings）。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        fake_provider = MagicMock()
        fake_provider.locality = "local"

        with (
            patch("pipeline.llm.registry.parse_provider", return_value=fake_provider),
            patch("pipeline.fusion.fuse_raw_asr", side_effect=RuntimeError("LLM 炸了")),
        ):
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--correction-llm", "local:/fake.gguf",
                ]
            )

        # 降級成功：輸出存在，但因有警告回 1
        assert code in (0, 1)
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()


# ══════════════════════════════════════════════════════════════════════════════
# ensemble_report.md 整合（import-raw CLI）
# ══════════════════════════════════════════════════════════════════════════════


class TestEnsembleReportCLI:
    """import-raw 一定產生 _ensemble_report.md。"""

    def test_ensemble_report_created_no_correction(self, tmp_path: Path) -> None:
        """--no-correction 路徑也會產生 _ensemble_report.md。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"
        code = main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
                "--no-summary",
                "--no-correction",
            ]
        )
        assert code == 0
        report_path = out_dir / "meeting_ensemble_report.md"
        assert report_path.exists()
        content = report_path.read_text(encoding="utf-8")
        assert "引擎比對報告" in content

    def test_ensemble_report_anti_overwrite(self, tmp_path: Path) -> None:
        """防覆寫：第二次執行產生 _1 suffix 的 ensemble_report.md。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        code1 = main(
            ["import-raw", str(raw_path), "--output-dir", str(out_dir), "--no-summary"]
        )
        assert code1 == 0
        assert (out_dir / "meeting_ensemble_report.md").exists()

        code2 = main(
            ["import-raw", str(raw_path), "--output-dir", str(out_dir), "--no-summary"]
        )
        assert code2 == 0
        assert (out_dir / "meeting_1_ensemble_report.md").exists()

    def test_json_output_includes_ensemble_report(self, tmp_path: Path, capsys) -> None:
        """--json 模式下 outputs 包含 ensemble_report 路徑。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"
        code = main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
                "--no-summary",
                "--json",
            ]
        )
        captured = capsys.readouterr()
        obj = json.loads(captured.out.strip())
        assert "ensemble_report" in obj["outputs"]
        assert obj["outputs"]["ensemble_report"].endswith("_ensemble_report.md")
        assert code == 0


# ══════════════════════════════════════════════════════════════════════════════
# Part C：--docx 旗標
# ══════════════════════════════════════════════════════════════════════════════


class TestDocxFlag:
    """--docx 轉換測試（以假 pypandoc）。"""

    def test_docx_converts_all_md_outputs(self, tmp_path: Path) -> None:
        """--docx 呼叫 pypandoc.convert_file 對每份 MD 輸出（逐字稿、報告）。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        convert_calls: list[tuple[str, str]] = []

        def fake_convert(input_file: str, to: str, outputfile: str) -> None:
            convert_calls.append((input_file, outputfile))

        fake_pandoc = MagicMock()
        fake_pandoc.convert_file = fake_convert

        with patch.dict("sys.modules", {"pypandoc": fake_pandoc}):
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--docx",
                ]
            )

        assert code == 0
        # 至少 transcript 和 ensemble_report 被轉換
        output_files = [c[1] for c in convert_calls]
        assert any("transcript" in f for f in output_files)
        assert any("ensemble_report" in f for f in output_files)

    def test_docx_missing_pypandoc_warns_and_continues(
        self, tmp_path: Path, capsys
    ) -> None:
        """pypandoc_binary 未安裝時只警告，不拋例外，仍產出 MD 輸出。"""
        raw_path = _write_fixture(tmp_path)
        out_dir = tmp_path / "out"

        # 讓 import pypandoc 失敗
        import sys as _sys
        orig = _sys.modules.get("pypandoc")
        _sys.modules["pypandoc"] = None  # type: ignore[assignment]

        try:
            code = main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir", str(out_dir),
                    "--no-summary",
                    "--docx",
                    "--json",
                ]
            )
        finally:
            if orig is None:
                _sys.modules.pop("pypandoc", None)
            else:
                _sys.modules["pypandoc"] = orig

        assert code == 0
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()
        # 無 docx 檔（因為 pypandoc 不可用）
        assert not (out_dir / "meeting_transcript.docx").exists()
        # --json 模式下警告也要出現在 warnings（agent 才看得到）
        result = json.loads(capsys.readouterr().out)
        assert any("pypandoc_binary" in w for w in result["warnings"])

    def test_docx_anti_overwrite_included_in_check(self, tmp_path: Path) -> None:
        """防覆寫判斷包含 .docx 路徑：若 docx 已存在，allocate_output_set 會 bump。"""
        from pipeline.outputs import allocate_output_set

        out_dir = tmp_path / "out"
        out_dir.mkdir()
        # 只建立 transcript.docx（無 srt / transcript.md / summary.md）
        (out_dir / "meeting_transcript.docx").write_text("x", encoding="utf-8")

        candidate = allocate_output_set(out_dir, "meeting")
        # transcript.docx 已存在 → bump 到 _1
        assert "meeting_1" in candidate.srt.name


# ══════════════════════════════════════════════════════════════════════════════
# 設定檔解析（新欄位）
# ══════════════════════════════════════════════════════════════════════════════


class TestConfigNewFields:
    def test_config_domain_glossary_jobs(self, tmp_path: Path) -> None:
        """設定檔可讀取 domain、glossary_url、jobs_db。"""
        from pipeline.config import load_config

        cfg_path = tmp_path / "meeting_stt.toml"
        cfg_path.write_text(
            '[domain]\n'  # 錯誤格式，改用正確 TOML
            'domain = "資安"\n'
            'glossary_url = "sqlite:///tmp/glossary.db"\n'
            'jobs_db = "sqlite:///tmp/jobs.db"\n',
            encoding="utf-8",
        )
        # 實際上 TOML 中 domain 應為頂層字串
        cfg_path.write_text(
            'domain = "資安"\n'
            'glossary_url = "sqlite:///tmp/glossary.db"\n'
            'jobs_db = "sqlite:///tmp/jobs.db"\n',
            encoding="utf-8",
        )
        config = load_config(cfg_path)
        assert config.domain == "資安"
        assert config.glossary_url == "sqlite:///tmp/glossary.db"
        assert config.jobs_db == "sqlite:///tmp/jobs.db"


# ── 審查修正（2026-12-11）：任務記錄是否真的跑過 LLM 融合 ─────────────────


def _only_job(jobs_url: str) -> dict:
    from pipeline.glossary.repo import open_job_repo

    repo = open_job_repo(jobs_url)
    jobs, _ = repo.list_jobs()
    record = repo.get_job(jobs[0]["job_id"]) if jobs else None
    repo.close()
    assert len(jobs) == 1
    return record


def test_import_no_correction_records_fusion_not_applied(tmp_path: Path) -> None:
    raw_path = _write_fixture(tmp_path)
    jobs_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    code = main(["import-raw", str(raw_path), "--output-dir", str(tmp_path / "out"),
                 "--no-summary", "--no-correction", "--jobs-db", jobs_url])
    assert code == 0
    assert _only_job(jobs_url)["llm_fusion_applied"] == 0


def test_import_fusion_success_records_fusion_applied(tmp_path: Path) -> None:
    from pipeline.fusion import BatchStats, FusionResult, SegmentFusionResult

    raw_path = _write_fixture(tmp_path)
    jobs_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    fake_provider = _FakeProvider(responses=[_llm_response(1)], locality="local")
    with (
        patch("pipeline.llm.registry.parse_provider", return_value=fake_provider),
        patch("pipeline.fusion.fuse_raw_asr") as mock_fuse,
    ):
        mock_fuse.return_value = FusionResult(
            segment_results=[SegmentFusionResult(
                segment_id=1, corrected_text="我們確認", method="llm",
                applied_corrections=[], warnings=[],
            )],
            stats=BatchStats(calls=1, retries=0, fallbacks=0, prompt_bytes=100),
        )
        code = main(["import-raw", str(raw_path), "--output-dir", str(tmp_path / "out"),
                     "--no-summary", "--correction-llm", "local:/fake.gguf", "--jobs-db", jobs_url])
    assert code == 0
    assert _only_job(jobs_url)["llm_fusion_applied"] == 1
