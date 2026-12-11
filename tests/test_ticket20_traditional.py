"""Ticket 20：引擎輸出讀入時統一以 s2tw 轉繁體。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def _write_raw(tmp_path: Path, text: str, *, language: str = "zh", words=None) -> Path:
    data = {
        "schema_version": 1,
        "recording": "demo.m4a",
        "language": language,
        "diarization_backend": "test",
        "asr_prompts_ref": {},
        "segments": [
            {
                "segment_id": 0,
                "start": 0.0,
                "end": 5.0,
                "speaker": "SPEAKER_00",
                "results": {"qwen3": {"text": text, "words": words, "error": None}},
            }
        ],
        "engines": {"qwen3": {"model": "m", "runtime": "t", "seconds": 1.0}},
    }
    p = tmp_path / "demo_raw_asr.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_read_raw_asr_converts_zh_text_keeps_words_and_file(tmp_path):
    from pipeline.raw_asr import read_raw_asr

    words = [{"word": "速", "start": 0.0, "end": 0.1}, {"word": "发", "start": 0.1, "end": 0.2}]
    p = _write_raw(tmp_path, "速发部回复自通系统的问题", words=words)
    before = p.read_text(encoding="utf-8")
    raw = read_raw_asr(p)
    r = raw.segments[0].results["qwen3"]
    assert r.text == "速發部回覆自通系統的問題"
    assert [w.word for w in r.words] == ["速", "发"]
    assert p.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("lang", ["en", "ja"])
def test_read_raw_asr_non_zh_untouched(tmp_path, lang):
    from pipeline.raw_asr import read_raw_asr

    raw = read_raw_asr(_write_raw(tmp_path, "会议发表", language=lang))
    assert raw.segments[0].results["qwen3"].text == "会议发表"


def test_s2tw_does_not_rewrite_vocabulary(tmp_path):
    from pipeline.raw_asr import read_raw_asr

    raw = read_raw_asr(_write_raw(tmp_path, "数据中心的信息安全"))
    assert raw.segments[0].results["qwen3"].text == "數據中心的信息安全"


def test_normalize_does_not_rewrite_vocabulary():
    from pipeline.glossary.normalize import normalize_for_compare

    assert normalize_for_compare("信息安全，数据中心") == "信息安全數據中心"


def test_rule_replacement_hits_simplified_engine_output(tmp_path):
    """Qwen3 輸出「速发部」，讀入後應被已驗證別名 速發部→數發部 替換。"""
    from pipeline.eval import run_eval
    from pipeline.glossary.repo import open_glossary_repo
    from pipeline.raw_asr import read_raw_asr

    repo = open_glossary_repo(f"sqlite:///{tmp_path / 'g.db'}")
    tid = repo.add_term("數發部", "資安", "zh", status="active")
    repo.upsert_alias(tid, "速發部", "manual_seed", is_verified=1, created_by="test")
    raw = read_raw_asr(_write_raw(tmp_path, "请速发部回复"))
    report = run_eval(raw, "請數發部回覆", glossary_repo=repo, domain="資安")
    repo.close()
    rule = next(s for s in report.stages if s.stage == "rule:qwen3")
    assert rule.term_hits == 1 and rule.term_total == 1
