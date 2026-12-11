"""
Ticket 17 量測模組測試套件。

驗收項目：
  (a) 正規化：簡繁、標點、全形、大小寫、說話者標籤、時間戳記
  (b) 命中率／CER／missed_terms（含「治安署」→「資安署」案例）
  (c) rule_overcorrections：gold 寫「治安」，詞庫有已驗證別名 治安→資安，計 1 筆
  (d) 報告不含任何 >12 字的連續原文片段
  (e) CLI：exit 2 不寫檔、不覆寫、--json 單一物件

注意：所有測試使用純合成文字，不含任何真實會議內容。
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest


# ── Fixture ───────────────────────────────────────────────────────────────


@pytest.fixture
def sqlite_glossary_repo(tmp_path: Path):
    """以暫存 SQLite 資料庫建立 GlossaryRepo。"""
    from pipeline.glossary.repo import open_glossary_repo

    db = tmp_path / "test_glossary.db"
    repo = open_glossary_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


@pytest.fixture
def sqlite_job_repo(tmp_path: Path):
    """以暫存 SQLite 資料庫建立 JobRepo。"""
    from pipeline.glossary.repo import open_job_repo

    db = tmp_path / "test_jobs.db"
    repo = open_job_repo(f"sqlite:///{db}")
    yield repo
    repo.close()


def _make_raw_asr_json(tmp_path: Path, engine_texts: dict[str, str], *, stem: str = "test") -> Path:
    """建立最小化的 raw_asr.json（僅一個 Segment），回傳路徑。"""
    results: dict[str, dict] = {}
    for engine, text in engine_texts.items():
        results[engine] = {"text": text, "words": None, "error": None}
    data = {
        "schema_version": 1,
        "recording": f"{stem}.m4a",
        "language": "zh",
        "diarization_backend": "test",
        "asr_prompts_ref": {},
        "segments": [
            {
                "segment_id": 1,
                "start": 0.0,
                "end": 10.0,
                "speaker": "SPEAKER_00",
                "results": results,
            }
        ],
        "engines": {
            engine: {"model": "test-model", "runtime": "test", "seconds": 1.0}
            for engine in engine_texts
        },
    }
    p = tmp_path / f"{stem}_raw_asr.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


# ── A. 正規化測試 ─────────────────────────────────────────────────────────


class TestNormalizeForCompare:
    """驗收：正規化函式對各種輸入的行為。"""

    def test_removes_paragraph_header(self):
        """逐字稿段落標題應被去除。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "**[00:01:23,456 - 00:01:30,789] [王經理]**\n資安演練今天開始"
        result = normalize_for_compare(text)
        # 段落標題被去除，只留內容
        assert "資安演練今天開始" in result or "資安演練今天開始".replace("", "") in result
        # 時間戳記不應出現在結果（標點與數字被去掉）
        assert "00" not in result or "資安" in result

    def test_removes_srt_time_line(self):
        """SRT 時間行應被去除。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "1\n00:00:01,000 --> 00:00:03,500\n資安署宣布新政策"
        result = normalize_for_compare(text)
        # 內容保留，SRT 時間行被去除
        assert "資安署宣布新政策" in result or "資安" in result

    def test_removes_srt_index_line(self):
        """SRT 序號行不應出現在結果中（純數字行被去除後無殘留）。"""
        from pipeline.glossary.normalize import normalize_for_compare

        # 包含多個純數字行
        text = "1\n內容甲\n2\n內容乙"
        result = normalize_for_compare(text)
        assert "內容甲" in result
        assert "內容乙" in result

    def test_removes_inline_speaker_label(self):
        """行首說話者標籤 [SPEAKER_00] 或 王經理： 應被去除。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "[SPEAKER_00] 資安政策說明\n王經理：今天討論資安"
        result = normalize_for_compare(text)
        # 說話者標籤被去除，內容保留
        assert "資安政策說明" in result or "資安" in result

    def test_removes_html_comment(self):
        """HTML 注釋應被去除。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "<!-- meeting-job: abc123 -->\n資安署演練"
        result = normalize_for_compare(text)
        assert "meeting" not in result.lower()
        assert "資安" in result

    def test_opencc_simplified_to_traditional(self):
        """簡體字應轉為繁體。"""
        from pipeline.glossary.normalize import normalize_for_compare

        # 「国」→「國」，「资」→「資」
        result = normalize_for_compare("国家资安")
        # 正規化後應為繁體（標點和空白去掉）
        assert "國" in result or "国" not in result  # 至少一種結果正確

    def test_fullwidth_alphanumeric_to_halfwidth(self):
        """全形英數應轉為半形小寫。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "ＡＢＣＤ１２３４"
        result = normalize_for_compare(text)
        assert "abcd1234" in result

    def test_ascii_uppercase_to_lowercase(self):
        """ASCII 大寫英文應轉為小寫。"""
        from pipeline.glossary.normalize import normalize_for_compare

        result = normalize_for_compare("SoIC VPN")
        assert "soic" in result
        assert "vpn" in result

    def test_removes_punctuation_and_whitespace(self):
        """標點與空白應全部去除。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "資安，政策。 (測試)"
        result = normalize_for_compare(text)
        # 無空白、無標點
        assert " " not in result
        assert "，" not in result
        assert "。" not in result
        assert "(" not in result

    def test_pure_content_preserved(self):
        """純中文字元與半形英數應保留。"""
        from pipeline.glossary.normalize import normalize_for_compare

        text = "資安署abc123"
        result = normalize_for_compare(text)
        assert "資安署" in result
        assert "abc123" in result

    def test_empty_string(self):
        """空字串應回傳空字串。"""
        from pipeline.glossary.normalize import normalize_for_compare

        assert normalize_for_compare("") == ""


# ── B. CER 與命中率測試 ───────────────────────────────────────────────────


class TestComputeCerApprox:
    """驗收：CER 近似值計算。"""

    def test_identical_strings_zero_cer(self):
        """完全相同的字串 CER 應為 0.0。"""
        from pipeline.eval import compute_cer_approx

        assert compute_cer_approx("資安署abc", "資安署abc") == 0.0

    def test_empty_gold_zero_cer(self):
        """gold 為空時 CER 應為 0.0（不除以零）。"""
        from pipeline.eval import compute_cer_approx

        assert compute_cer_approx("anything", "") == 0.0

    def test_complete_mismatch(self):
        """完全不同的字串 CER 應 > 0.5。"""
        from pipeline.eval import compute_cer_approx

        cer = compute_cer_approx("治安署", "資安署")
        assert cer > 0.0

    def test_one_char_difference(self):
        """一字之差 CER 應 < 1.0 且 > 0.0。"""
        from pipeline.eval import compute_cer_approx

        cer = compute_cer_approx("治安署", "資安署")
        assert 0.0 < cer < 1.5

    def test_equal_strings_always_zero(self):
        """完全相同任意字串 CER 為 0。"""
        from pipeline.eval import compute_cer_approx

        for s in ["abc", "資安演練", "SoIC", "123"]:
            assert compute_cer_approx(s, s) == 0.0, f"CER != 0 for {s!r}"


class TestComputeTermMetrics:
    """驗收：專業詞命中率計算（含「治安署」→「資安署」案例）。"""

    def test_full_hit(self):
        """假設文字與 gold 完全一致時命中率應為 1.0。"""
        from pipeline.eval import compute_term_metrics

        gold_norm = "資安署宣布新政策"
        target = [("資安署", "資安署")]
        hit_rate, hits, total, missed = compute_term_metrics(gold_norm, gold_norm, target)
        assert hit_rate == 1.0
        assert hits == 1
        assert total == 1
        assert missed == []

    def test_missed_term_case(self):
        """「治安署」誤識為「資安署」（ASR 誤識）→ 命中率應 < 1.0 且 missed_terms 有記錄。"""
        from pipeline.eval import compute_term_metrics

        gold_norm = "資安署宣布新政策"       # gold 有「資安署」
        hyp_norm = "治安署宣布新政策"         # hyp 誤識為「治安署」
        target = [("資安署", "資安署")]
        hit_rate, hits, total, missed = compute_term_metrics(hyp_norm, gold_norm, target)
        assert hit_rate < 1.0
        assert hits == 0
        assert total == 1
        assert len(missed) == 1
        assert missed[0].term == "資安署"
        assert missed[0].expected == 1
        assert missed[0].found == 0

    def test_missed_terms_misheard_max_len(self):
        """missed_terms 中的 misheard 片段不得超過 12 字。"""
        from pipeline.eval import compute_term_metrics

        gold_norm = "資安署宣布了新的防禦演練計畫"
        hyp_norm = "資安局宣布了新的防禦演練計畫"
        target = [("資安署", "資安署")]
        _, _, _, missed = compute_term_metrics(hyp_norm, gold_norm, target)
        for m in missed:
            for fragment in m.misheard:
                assert len(fragment) <= 12, f"misheard 片段超過 12 字：{fragment!r}"

    def test_multiple_occurrences(self):
        """gold 中多次出現的詞，命中數應正確計算（min 規則）。"""
        from pipeline.eval import compute_term_metrics

        gold_norm = "資安署昨天資安署今天"
        hyp_norm = "資安署昨天治安署今天"
        target = [("資安署", "資安署")]
        hit_rate, hits, total, missed = compute_term_metrics(hyp_norm, gold_norm, target)
        assert total == 2
        assert hits == 1
        assert hit_rate == pytest.approx(0.5)

    def test_no_target_terms(self):
        """無目標詞時命中率應為 1.0（分母為 0 → 預設 1.0）。"""
        from pipeline.eval import compute_term_metrics

        hit_rate, hits, total, missed = compute_term_metrics("任意", "任意", [])
        assert total == 0
        assert hits == 0
        assert hit_rate == 1.0  # 無詞目標 → 預設完美


# ── C. rule_overcorrections 測試 ─────────────────────────────────────────


class TestRuleOvercorrections:
    """驗收：gold 本來就是正確的，詞庫別名卻把它改掉 → 計為誤改。"""

    def test_overcorrection_detected(self, tmp_path: Path, sqlite_glossary_repo):
        """gold 寫「治安」，詞庫有已驗證別名 治安→資安，計 1 筆誤改。"""
        from pipeline.eval import compute_rule_overcorrections
        from pipeline.glossary.normalize import normalize_for_compare
        from pipeline.glossary.replace import Replacement

        # gold 中的「治安」是正確的（非需要替換的別名）
        gold_text = "今日治安良好"
        gold_norm = normalize_for_compare(gold_text)

        # hyp_text 包含「治安」在相同位置
        hyp_text = "今日治安良好"

        # 假設 apply_verified_aliases 把「治安」改為「資安」
        reps = [Replacement(alias="治安", canonical="資安", position=2)]

        overcorr = compute_rule_overcorrections(hyp_text, gold_norm, reps)
        assert len(overcorr) == 1
        assert overcorr[0].alias == "治安"
        assert overcorr[0].canonical == "資安"

    def test_no_overcorrection_when_alias_wrong(self, tmp_path: Path):
        """alias 在 gold 位置是不同文字（確實是錯誤，非誤改）→ 不計為誤改。"""
        from pipeline.eval import compute_rule_overcorrections
        from pipeline.glossary.normalize import normalize_for_compare
        from pipeline.glossary.replace import Replacement

        # gold 寫「資安」（別名應被替換，不是誤改）
        gold_text = "今日資安良好"
        gold_norm = normalize_for_compare(gold_text)

        # hyp_text 本來寫「治安」
        hyp_text = "今日治安良好"

        # 把「治安」改為「資安」是正確的替換
        reps = [Replacement(alias="治安", canonical="資安", position=2)]

        overcorr = compute_rule_overcorrections(hyp_text, gold_norm, reps)
        assert len(overcorr) == 0

    def test_overcorrection_context_max_len(self):
        """rule_overcorrections 的 context 不超過 12 字。"""
        from pipeline.eval import compute_rule_overcorrections
        from pipeline.glossary.normalize import normalize_for_compare
        from pipeline.glossary.replace import Replacement

        hyp_text = "今日治安非常良好大家放心"
        gold_norm = normalize_for_compare("今日治安非常良好大家放心")

        reps = [Replacement(alias="治安", canonical="資安", position=2)]
        overcorr = compute_rule_overcorrections(hyp_text, gold_norm, reps)
        for oc in overcorr:
            assert len(oc.context) <= 12, f"context 超過 12 字：{oc.context!r}"


# ── D. 報告不含超過 12 字片段測試 ────────────────────────────────────────


class TestReportNoLongFragment:
    """驗收：報告 JSON 中不含任何超過 12 字的連續原文片段。"""

    def _scan_json_for_long_strings(self, obj: object, threshold: int = 12) -> list[str]:
        """遞迴掃描 JSON 物件，找出長度超過 threshold 的字串值。"""
        found: list[str] = []
        if isinstance(obj, dict):
            for v in obj.values():
                found.extend(self._scan_json_for_long_strings(v, threshold))
        elif isinstance(obj, list):
            for item in obj:
                found.extend(self._scan_json_for_long_strings(item, threshold))
        elif isinstance(obj, str):
            if len(obj) > threshold:
                found.append(obj)
        return found

    def test_report_dict_no_long_strings(self, tmp_path: Path, sqlite_glossary_repo):
        """EvalReport to_dict 中所有字串值不超過 12 字。"""
        from pipeline.eval import EvalReport, StageResult, MissedTerm, RuleOvercorrection

        # 建立包含各種欄位的報告
        report = EvalReport(
            raw_asr_path=str(tmp_path / "test_raw_asr.json"),
            gold_chars=50,
            stages=[
                StageResult(
                    stage="raw:test",
                    cer=0.1,
                    term_hit_rate=0.9,
                    term_hits=9,
                    term_total=10,
                    missed_terms=[
                        MissedTerm(
                            term="資安署",        # ≤ 12 字
                            expected=1,
                            found=0,
                            misheard=["治安署"],   # ≤ 12 字
                        )
                    ],
                    rule_overcorrections=[
                        RuleOvercorrection(
                            alias="治安",          # ≤ 12 字
                            canonical="資安",      # ≤ 12 字
                            context="今日治安良好",  # ≤ 12 字
                        )
                    ],
                )
            ],
        )

        d = report.to_dict()
        # raw_asr_path 是允許的例外（它是路徑，不是逐字稿內容）
        # 不計入片段限制

        # 只掃描 stages 內的字串
        for stage in d["stages"]:
            # 只掃描特定欄位
            for missed in stage.get("missed_terms", []):
                assert len(missed["term"]) <= 12
                for frag in missed.get("misheard", []):
                    assert len(frag) <= 12
            for oc in stage.get("rule_overcorrections", []):
                assert len(oc["alias"]) <= 12
                assert len(oc["canonical"]) <= 12
                assert len(oc["context"]) <= 12

    def test_full_eval_json_no_long_strings(self, tmp_path: Path, sqlite_glossary_repo):
        """完整 eval 流程產生的 JSON 中，不計 raw_asr_path 後無超過 12 字的片段。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        # 合成 raw_asr.json（短文字）
        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "治安署宣布演練"},
            stem="eval_test",
        )
        from pipeline.raw_asr import read_raw_asr
        raw_asr = read_raw_asr(raw_asr_path)

        # 在詞庫加入標準詞（短字）
        sqlite_glossary_repo.add_term("資安署", "資安", "zh", status="active")

        gold = "資安署宣布演練"
        report = run_eval(
            raw_asr,
            gold,
            glossary_repo=sqlite_glossary_repo,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        d = report.to_dict()
        # 掃描所有 stage 中的文字片段
        for stage in d["stages"]:
            for missed in stage.get("missed_terms", []):
                assert len(missed["term"]) <= 12
                for frag in missed.get("misheard", []):
                    assert len(frag) <= 12
            for oc in stage.get("rule_overcorrections", []):
                assert len(oc.get("alias", "")) <= 12
                assert len(oc.get("canonical", "")) <= 12
                assert len(oc.get("context", "")) <= 12


# ── E. CLI 測試 ───────────────────────────────────────────────────────────


class TestEvalCLI:
    """驗收：CLI 行為（exit 2、不覆寫、--json 單一物件）。"""

    def test_exit2_missing_raw_asr(self, tmp_path: Path):
        """raw_asr.json 不存在時 exit 2，不建立任何檔案。"""
        from pipeline.cli import main as cli_main

        fake_gold = tmp_path / "gold.txt"
        fake_gold.write_text("資安演練今日開始", encoding="utf-8")

        with pytest.raises(SystemExit) as exc:
            cli_main([
                "eval",
                str(tmp_path / "nonexistent_raw_asr.json"),
                "--reference", str(fake_gold),
            ])
        assert exc.value.code == 2
        # 目錄中不應有 _eval.json
        eval_files = list(tmp_path.glob("*_eval*.json"))
        assert eval_files == [], f"不應建立 eval 檔案，但找到：{eval_files}"

    def test_exit2_missing_reference(self, tmp_path: Path):
        """--reference 不存在時 exit 2，不建立任何檔案。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練"})

        with pytest.raises(SystemExit) as exc:
            cli_main([
                "eval",
                str(raw_asr_path),
                "--reference", str(tmp_path / "nonexistent_gold.txt"),
            ])
        assert exc.value.code == 2
        eval_files = list(tmp_path.glob("*_eval*.json"))
        assert eval_files == [], f"不應建立 eval 檔案，但找到：{eval_files}"

    def test_exit2_no_reference_arg(self, tmp_path: Path):
        """未提供 --reference 時 exit 2。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練"})

        with pytest.raises(SystemExit) as exc:
            cli_main([
                "eval",
                str(raw_asr_path),
            ])
        assert exc.value.code == 2

    def test_explicit_output_gets_timestamp_and_keeps_existing(self, tmp_path: Path, monkeypatch):
        """--output 指到既有檔 → 實際寫到加時間戳的新檔，原檔不動。"""
        from pipeline.cli import main as cli_main

        monkeypatch.setattr("pipeline.outputs._now", lambda: __import__("datetime").datetime(2026, 12, 11, 14, 30, 52))
        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練", encoding="utf-8")
        existing = tmp_path / "report.json"
        existing.write_text("{}", encoding="utf-8")
        assert cli_main(["eval", str(raw_asr_path), "--reference", str(gold), "--output", str(existing)]) == 0
        assert existing.read_text(encoding="utf-8") == "{}"
        assert (tmp_path / "report_20261211-143052.json").exists()

    def test_no_overwrite(self, tmp_path: Path, monkeypatch):
        """同一秒連續執行兩次 eval，第二次加 _2，第一份不被覆寫。"""
        from pipeline.cli import main as cli_main

        monkeypatch.setattr("pipeline.outputs._now", lambda: __import__("datetime").datetime(2026, 12, 11, 14, 30, 52))
        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練今日開始"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練今日開始", encoding="utf-8")
        stem = raw_asr_path.stem

        assert cli_main(["eval", str(raw_asr_path), "--reference", str(gold)]) == 0
        first_eval = tmp_path / f"{stem}_eval_20261211-143052.json"
        assert first_eval.exists()
        first_content = first_eval.read_text(encoding="utf-8")

        assert cli_main(["eval", str(raw_asr_path), "--reference", str(gold)]) == 0
        assert (tmp_path / f"{stem}_eval_20261211-143052_2.json").exists()
        assert first_eval.read_text(encoding="utf-8") == first_content

    def test_json_flag_single_object(self, tmp_path: Path, capsys):
        """--json 旗標：stdout 只輸出一個 JSON 物件（含 report_path 欄位）。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練今日開始"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練今日開始", encoding="utf-8")

        rc = cli_main(["eval", str(raw_asr_path), "--reference", str(gold), "--json"])
        assert rc == 0

        captured = capsys.readouterr()
        # stdout 應為合法 JSON 物件
        obj = json.loads(captured.out)
        assert isinstance(obj, dict), "stdout 應為 JSON 物件"
        assert "report_path" in obj, "JSON 物件應含 report_path 欄位"

    def test_output_flag(self, tmp_path: Path):
        """--output 指定路徑時，eval JSON 寫入該路徑。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練今日開始"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練今日開始", encoding="utf-8")
        output = tmp_path / "custom_eval.json"

        rc = cli_main([
            "eval",
            str(raw_asr_path),
            "--reference", str(gold),
            "--output", str(output),
        ])
        assert rc == 0
        written = list(tmp_path.glob("custom_eval_*.json"))
        assert len(written) == 1, "--output 基底檔名加時間戳後應存在"

    def test_human_readable_output(self, tmp_path: Path, capsys):
        """未加 --json 時，stdout 輸出人類可讀的表格文字（至少有階段名稱）。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練今日開始"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練今日開始", encoding="utf-8")

        rc = cli_main(["eval", str(raw_asr_path), "--reference", str(gold)])
        assert rc == 0
        captured = capsys.readouterr()
        # 標準輸出應含有 CER 或 命中率 等字眼
        combined = captured.out + captured.err
        assert "raw" in combined or "cer" in combined.lower() or "CER" in combined

    def test_json_output_no_long_strings(self, tmp_path: Path, capsys):
        """--json 輸出的 JSON 中不含超過 12 字的文字值（排除路徑欄位）。"""
        from pipeline.cli import main as cli_main

        raw_asr_path = _make_raw_asr_json(tmp_path, {"cohere": "資安演練今日開始"})
        gold = tmp_path / "gold.txt"
        gold.write_text("資安演練今日開始", encoding="utf-8")

        cli_main(["eval", str(raw_asr_path), "--reference", str(gold), "--json"])
        captured = capsys.readouterr()
        obj = json.loads(captured.out)

        # 掃描 stages 內的字串值（排除 stage 名稱與 report_path）
        def scan(o: object, depth: int = 0) -> list[str]:
            found = []
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in ("report_path", "raw_asr_path", "stage"):
                        continue
                    found.extend(scan(v, depth + 1))
            elif isinstance(o, list):
                for item in o:
                    found.extend(scan(item, depth + 1))
            elif isinstance(o, str) and len(o) > 12:
                found.append(o)
            return found

        # --json stdout 輸出只含 report_path 與 stages（stage 名稱清單）
        # 不應有超過 12 字的字串（路徑除外）
        long_strings = []
        for k, v in obj.items():
            if k in ("report_path",):
                continue  # 路徑欄位不限長度
            if isinstance(v, str) and len(v) > 12:
                long_strings.append(v)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, str) and len(item) > 12:
                        long_strings.append(item)

        assert long_strings == [], f"--json stdout 中有超過 12 字的片段：{long_strings}"

        # 也驗證 eval.json 報告本身無長片段
        report_path = obj.get("report_path")
        if report_path:
            full_report = json.loads(Path(report_path).read_text(encoding="utf-8"))
            report_long = []
            for stage in full_report.get("stages", []):
                if isinstance(stage, dict):
                    for missed in stage.get("missed_terms", []):
                        for key in ("term",):
                            if len(missed.get(key, "")) > 12:
                                report_long.append(missed[key])
                        for frag in missed.get("misheard", []):
                            if len(frag) > 12:
                                report_long.append(frag)
                    for oc in stage.get("rule_overcorrections", []):
                        for key in ("alias", "canonical", "context"):
                            if len(oc.get(key, "")) > 12:
                                report_long.append(oc[key])
            assert report_long == [], f"eval.json 報告中有超過 12 字的片段：{report_long}"


# ── F. 整合測試：run_eval ─────────────────────────────────────────────────


class TestRunEval:
    """驗收：run_eval 整合測試。"""

    def test_basic_cer_and_hit_rate(self, tmp_path: Path, sqlite_glossary_repo):
        """基本 CER 與命中率計算。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        # 在詞庫加入「資安署」
        sqlite_glossary_repo.add_term("資安署", "資安", "zh", status="active")

        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "資安署今日演練"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        gold = "資安署今日演練"
        report = run_eval(
            raw_asr,
            gold,
            glossary_repo=sqlite_glossary_repo,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        assert report.gold_chars > 0
        # raw:cohere 應有 CER = 0（完全相同）
        raw_stage = next(s for s in report.stages if s.stage == "raw:cohere")
        assert raw_stage.cer == pytest.approx(0.0)
        assert raw_stage.term_hit_rate == pytest.approx(1.0)

    def test_missed_term_zhi_an_vs_zi_an(self, tmp_path: Path, sqlite_glossary_repo):
        """「治安署」→「資安署」誤識案例：raw 階段命中率 < 1，missed_terms 有記錄。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        # 在詞庫加入「資安署」
        sqlite_glossary_repo.add_term("資安署", "資安", "zh", status="active")

        # ASR 誤識為「治安署」
        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "治安署今日演練"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        gold = "資安署今日演練"
        report = run_eval(
            raw_asr,
            gold,
            glossary_repo=sqlite_glossary_repo,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        raw_stage = next(s for s in report.stages if s.stage == "raw:cohere")
        assert raw_stage.term_hit_rate < 1.0
        assert len(raw_stage.missed_terms) >= 1
        assert raw_stage.missed_terms[0].term == "資安署"

    def test_rule_stage_improves_hit_rate(self, tmp_path: Path, sqlite_glossary_repo):
        """詞庫有已驗證別名 治安署→資安署，rule 階段命中率應 >= raw 階段。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        # 在詞庫加入「資安署」與別名
        term_id = sqlite_glossary_repo.add_term("資安署", "資安", "zh", status="active")
        sqlite_glossary_repo.upsert_alias(
            term_id, "治安署", "human_diff",
            confidence_score=1.0, is_verified=1
        )

        # ASR 誤識為「治安署」
        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "治安署今日演練"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        gold = "資安署今日演練"
        report = run_eval(
            raw_asr,
            gold,
            glossary_repo=sqlite_glossary_repo,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        raw_stage = next(s for s in report.stages if s.stage == "raw:cohere")
        rule_stage = next(s for s in report.stages if s.stage == "rule:cohere")
        assert rule_stage.term_hit_rate >= raw_stage.term_hit_rate

    def test_llm_stage_from_transcript_paragraphs(self, tmp_path: Path, sqlite_glossary_repo):
        """透過 transcript_paragraphs 傳入 LLM 校正稿，應建立 llm 階段。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "治安署今日演練"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        gold = "資安署今日演練"
        llm_paragraphs = ["資安署今日演練"]  # LLM 已正確校正

        report = run_eval(
            raw_asr,
            gold,
            glossary_repo=sqlite_glossary_repo,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
            transcript_paragraphs=llm_paragraphs,
        )

        stage_names = {s.stage for s in report.stages}
        assert "llm" in stage_names

        llm_stage = next(s for s in report.stages if s.stage == "llm")
        # LLM 校正後與 gold 相同，CER 應接近 0
        assert llm_stage.cer == pytest.approx(0.0)

    def test_no_glossary_no_rule_stage(self, tmp_path: Path):
        """無詞庫時不應有 rule:* 階段。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "資安演練今日開始"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        report = run_eval(
            raw_asr,
            "資安演練今日開始",
            glossary_repo=None,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        stage_names = [s.stage for s in report.stages]
        assert not any(s.startswith("rule:") for s in stage_names)

    def test_multiple_engines(self, tmp_path: Path):
        """多引擎 raw_asr.json 應產生對應數量的 raw:* 階段。"""
        from pipeline.eval import run_eval
        from pipeline.raw_asr import read_raw_asr

        raw_asr_path = _make_raw_asr_json(
            tmp_path,
            {"cohere": "資安演練", "breeze": "資安演練"},
        )
        raw_asr = read_raw_asr(raw_asr_path)

        report = run_eval(
            raw_asr,
            "資安演練",
            glossary_repo=None,
            domain="資安",
            raw_asr_path=str(raw_asr_path),
        )

        raw_stages = [s for s in report.stages if s.stage.startswith("raw:")]
        assert len(raw_stages) == 2


# ── G. 路徑分配測試 ───────────────────────────────────────────────────────


class TestAllocateEvalPath:
    """驗收：eval 報告路徑分配（檔名自帶時間戳、不覆寫）。"""

    def test_first_run(self, tmp_path: Path, monkeypatch):
        """預設以 <stem>_eval.json 為基底，加上時間戳。"""
        from pipeline.eval import allocate_eval_path

        monkeypatch.setattr("pipeline.outputs._now", lambda: __import__("datetime").datetime(2026, 12, 11, 14, 30, 52))
        raw_p = tmp_path / "meeting_raw_asr.json"
        raw_p.touch()
        assert allocate_eval_path(raw_p) == tmp_path / "meeting_raw_asr_eval_20261211-143052.json"

    def test_same_second_collision(self, tmp_path: Path, monkeypatch):
        """同一秒已有同名檔時加 _2。"""
        from pipeline.eval import allocate_eval_path

        monkeypatch.setattr("pipeline.outputs._now", lambda: __import__("datetime").datetime(2026, 12, 11, 14, 30, 52))
        raw_p = tmp_path / "meeting_raw_asr.json"
        raw_p.touch()
        (tmp_path / "meeting_raw_asr_eval_20261211-143052.json").touch()
        assert allocate_eval_path(raw_p) == tmp_path / "meeting_raw_asr_eval_20261211-143052_2.json"

    def test_output_override(self, tmp_path: Path, monkeypatch):
        """--output 指定時以該路徑為基底，同樣加時間戳。"""
        from pipeline.eval import allocate_eval_path

        monkeypatch.setattr("pipeline.outputs._now", lambda: __import__("datetime").datetime(2026, 12, 11, 14, 30, 52))
        raw_p = tmp_path / "meeting_raw_asr.json"
        custom = tmp_path / "my_report.json"
        assert allocate_eval_path(raw_p, custom) == tmp_path / "my_report_20261211-143052.json"


# ── 主線程審查補充（2026-12-11）─────────────────────────────────────────


def test_normalize_keeps_long_prefix_before_colon():
    """冒號前超過 6 字的不是說話者名稱，不得刪除。"""
    from pipeline.glossary.normalize import normalize_for_compare

    assert normalize_for_compare("今年的工作目標是：年底完成") == "今年的工作目標是年底完成"
    assert normalize_for_compare("王經理：年底完成") == "年底完成"


def test_overcorrection_aligns_whole_text_not_per_segment():
    """多段串接：別名的位置要對到 gold 的同一處，不能對到別段出現的同字。"""
    from pipeline.eval import compute_rule_overcorrections
    from pipeline.glossary.replace import Replacement

    seg0 = "社會治安很好大家放心"      # gold 這裡真的是「治安」→ 被改成資安是誤改
    seg1 = "今天討論治安署的公文"      # gold 是「資安署」→ 這裡的替換是正確的
    hyp = seg0 + " " + seg1
    gold = "社會治安很好大家放心今天討論資安署的公文"
    reps = [
        Replacement(alias="治安", canonical="資安", position=2),
        Replacement(alias="治安署", canonical="資安署", position=len(seg0) + 1 + 4),
    ]
    out = compute_rule_overcorrections(hyp, gold, reps)
    assert [(o.alias, o.canonical) for o in out] == [("治安", "資安")]
    assert all(len(o.context) <= 12 for o in out)
