"""Ticket 22：待審別名審查檔附前後 10 秒上下文，並可用 apply-review 套用勾選。

全部使用合成文字，不含真實會議內容。
"""
from __future__ import annotations

import contextlib
import io
import re
import json
import os
import unittest.mock as mock
from pathlib import Path

from pipeline.raw_asr import RawAsr, RawEngineResult, RawSegment, RawWordResult


def _seg(sid, start, end, texts, words=None):
    words = words or {}
    return RawSegment(
        segment_id=sid,
        start=start,
        end=end,
        speaker="SPEAKER_00",
        results={
            e: RawEngineResult(text=t, words=words.get(e), error=None)
            for e, t in texts.items()
        },
    )


def _raw(segments):
    return RawAsr(
        recording="x.m4a",
        language="zh",
        diarization_backend="test",
        asr_prompts_ref={},
        segments=segments,
        engines={},
    )


# ── find_occurrences ─────────────────────────────────────────────────────


def test_occurrence_time_uses_word_timestamps():
    from pipeline.glossary.review import find_occurrences

    words = [
        RawWordResult("今天", 0.0, 1.0),
        RawWordResult("自通", 4.0, 4.5),
        RawWordResult("安全", 4.5, 5.0),
    ]
    raw = _raw([_seg(1, 100.0, 110.0, {"cohere": "今天自通安全"}, {"cohere": words})])
    occ = find_occurrences(raw, "自通安全")
    assert len(occ) == 1
    assert occ[0].engine == "cohere"
    assert abs(occ[0].time - 104.0) < 0.01


def test_occurrence_time_proportional_without_words():
    from pipeline.glossary.review import find_occurrences

    raw = _raw([_seg(1, 100.0, 110.0, {"breeze": "一二三四五自通安全八九十"})])
    occ = find_occurrences(raw, "自通安全")
    # 第 5 個字開始（共 12 字）→ 約 100 + 10*5/12
    assert abs(occ[0].time - (100.0 + 10.0 * 5 / 12)) < 0.01


def test_occurrence_ignores_punctuation_and_caps_count():
    from pipeline.glossary.review import find_occurrences

    segs = [_seg(i, i * 10.0, i * 10.0 + 9, {"cohere": "看，自通。安全好"}) for i in range(5)]
    occ = find_occurrences(_raw(segs), "自通安全", max_per_alias=3)
    assert len(occ) == 3


# ── engine_context ───────────────────────────────────────────────────────


def test_engine_context_spans_segments_and_window():
    from pipeline.glossary.review import engine_context

    raw = _raw([
        _seg(1, 0.0, 10.0, {"cohere": "很早以前的話"}),
        _seg(2, 20.0, 30.0, {"cohere": "前面的句子"}),
        _seg(3, 30.0, 40.0, {"cohere": "自通安全很重要"}),
        _seg(4, 60.0, 70.0, {"cohere": "很久以後的話"}),
    ])
    ctx = engine_context(raw, "cohere", 30.5, "自通安全", window=10.0)
    assert "前面的句子" in ctx
    assert "**自通安全**" in ctx
    assert "很早以前" not in ctx
    assert "很久以後" not in ctx


# ── gold_context ─────────────────────────────────────────────────────────

_SRT = """1
00:00:20,000 --> 00:00:25,000
前面的句子

2
00:00:30,000 --> 00:00:35,000
資通安全很重要

3
00:01:00,000 --> 00:01:05,000
很久以後的話
"""


def test_gold_context_from_srt():
    from pipeline.glossary.review import gold_context

    ctx = gold_context(_SRT, 30.5, window=10.0)
    assert "前面的句子" in ctx and "資通安全很重要" in ctx
    assert "很久以後" not in ctx


def test_gold_context_none_for_plain_text():
    from pipeline.glossary.review import gold_context

    assert gold_context("資通安全很重要", 30.0) is None


# ── parse_review ─────────────────────────────────────────────────────────


def test_parse_review_accepts_varied_checkmarks_and_edits():
    from pipeline.glossary.review import parse_review

    text = "\n".join([
        "- [ X] 1. 自通安全 → 資通安全",
        "- [X ] 蘇發部 → 數發部　（not_enough_observations；cohere）",
        "- [Ｘ ] 6. 諮詢安全 → 資訊安全",
        "- [x] 書法部 → 數發部",
        "- [ ] 子安 → 資安",
        "  - 00:01:02 cohere：不該被讀到 → 也不是",
    ])
    assert parse_review(text) == [
        ("自通安全", "資通安全"),
        ("蘇發部", "數發部"),
        ("諮詢安全", "資訊安全"),
        ("書法部", "數發部"),
    ]


# ── render_review ────────────────────────────────────────────────────────


def test_render_review_includes_context_and_round_trips():
    from pipeline.glossary.learn import PendingAlias
    from pipeline.glossary.review import parse_review, render_review

    raw = _raw([_seg(1, 30.0, 40.0, {"cohere": "自通安全很重要"})])
    md = render_review(
        [PendingAlias("自通安全", "資通安全", "not_enough_observations"),
         PendingAlias("子安", "資安", "too_short")],
        raw,
        _SRT,
    )
    assert "**自通安全**" in md
    assert "資通安全很重要" in md  # 正確稿上下文
    assert "00:00:30" in md
    assert parse_review(md) == []  # 預設都未勾選
    assert md.index("自通安全") < md.index("子安")


# ── apply-review CLI ─────────────────────────────────────────────────────


def _glossary(tmp_path):
    from pipeline.glossary.repo import open_glossary_repo

    url = f"sqlite:///{tmp_path / 'g.db'}"
    g = open_glossary_repo(url)
    t = g.add_term("資通安全", "資安", "zh", status="active")
    g.upsert_alias(t, "自通安全", "reference_diff", is_verified=0, created_by="t")
    g.add_term("數發部", "資安", "zh", status="active")
    g.close()
    return url


def _apply(url, path):
    from pipeline.glossary.cli import main

    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        rc = main(["--url", url, "--domain", "資安", "apply-review", str(path)])
    return rc, err.getvalue()


def test_apply_review_verifies_checked_and_handles_edits(tmp_path):
    from pipeline.glossary.repo import open_glossary_repo

    url = _glossary(tmp_path)
    f = tmp_path / "r.md"
    f.write_text(
        "- [x] 自通安全 → 資通安全\n"
        "- [x] 蘇發部 → 數發部\n"
        "- [x] 諮詢安全 → 資訊安全\n"
        "- [ ] 子安 → 資安\n",
        encoding="utf-8",
    )
    rc, err = _apply(url, f)
    g = open_glossary_repo(url)
    t1 = g.get_term_by_canonical("資通安全", "資安", "zh")
    t2 = g.get_term_by_canonical("數發部", "資安", "zh")
    a1 = g.get_alias(t1.id, "自通安全")
    a2 = g.get_alias(t2.id, "蘇發部")
    g.close()
    assert a1.is_verified == 1
    assert a2 is not None and a2.is_verified == 1 and a2.source == "manual"
    assert rc == 1  # 資訊安全不是詞條 → 略過
    assert "資訊安全" in err


def test_apply_review_missing_file_exit_2(tmp_path):
    url = _glossary(tmp_path)
    rc, _ = _apply(url, tmp_path / "nope.md")
    assert rc == 2


# ── learn --reference 產生審查檔 ─────────────────────────────────────────


def _learn_env(tmp_path):
    from pipeline.glossary.repo import open_glossary_repo

    data = {
        "schema_version": 1, "recording": "m.m4a", "language": "zh",
        "diarization_backend": "t", "asr_prompts_ref": {},
        "segments": [{
            "segment_id": 1, "start": 30.0, "end": 40.0, "speaker": "SPEAKER_00",
            "results": {"cohere": {"text": "自通安全很重要", "words": None, "error": None}},
        }],
        "engines": {"cohere": {"model": "m", "runtime": "r", "seconds": 1.0}},
    }
    raw = tmp_path / "m_raw_asr.json"
    raw.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    gold = tmp_path / "gold.srt"
    gold.write_text("1\n00:00:30,000 --> 00:00:35,000\n資通安全很重要\n", encoding="utf-8")
    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    g = open_glossary_repo(g_url)
    g.add_term("資通安全", "資安", "zh", status="active")
    g.close()
    dicts = tmp_path / "dicts"
    dicts.mkdir()
    return raw, gold, g_url, f"sqlite:///{tmp_path / 'j.db'}", dicts


def _learn(raw, gold, g_url, j_url, dicts, *extra):
    from pipeline.cli import main

    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"MEETING_DICT_DIR": str(dicts)}), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(["learn", str(raw), "--reference", str(gold), "--glossary-url", g_url,
                   "--jobs-db", j_url, "--domain", "資安", *extra])
    return rc, out.getvalue(), err.getvalue()


def test_learn_reference_writes_review_file_without_overwrite(tmp_path, monkeypatch):
    from datetime import datetime

    monkeypatch.setattr("pipeline.outputs._now", lambda: datetime(2026, 12, 11, 14, 30, 52))
    raw, gold, g_url, j_url, dicts = _learn_env(tmp_path)
    rc, _, err = _learn(raw, gold, g_url, j_url, dicts)
    review = tmp_path / "m_alias_review_20261211-143052.md"
    assert rc == 0 and review.exists()
    assert "**自通安全**" in review.read_text(encoding="utf-8")
    assert str(review) in err
    _learn(raw, gold, g_url, j_url, dicts)  # 同一秒重跑 → 加 _2
    assert (tmp_path / "m_alias_review_20261211-143052_2.md").exists()


def test_learn_reference_json_has_path_but_no_context(tmp_path):
    raw, gold, g_url, j_url, dicts = _learn_env(tmp_path)
    rc, out, _ = _learn(raw, gold, g_url, j_url, dicts, "--json")
    obj = json.loads(out)
    assert re.search(r"m_alias_review_\d{8}-\d{6}\.md$", obj["review_path"])
    assert "很重要" not in out


def test_occurrence_found_across_segment_boundary():
    from pipeline.glossary.review import find_occurrences

    raw = _raw([
        _seg(1, 0.0, 10.0, {"cohere": "我們要做審查"}),
        _seg(2, 10.0, 20.0, {"cohere": "安全的工作"}),
    ])
    occ = find_occurrences(raw, "審查安全")
    assert len(occ) == 1 and occ[0].time < 10.0


def test_gold_context_follows_text_when_srt_time_drifts():
    from pipeline.glossary.review import gold_context

    srt = (
        "1\n00:00:50,000 --> 00:00:55,000\n完全無關的開場白\n\n"
        "2\n00:01:30,000 --> 00:01:35,000\n今天說明資通安全管理辦法\n\n"
        "3\n00:02:30,000 --> 00:02:35,000\n另一段無關內容\n"
    )
    # 引擎時間 60 秒，但正確稿對應內容在 90 秒（時間軸偏移）
    ctx = gold_context(srt, 60.0, hint="今天說明自通安全管理辦法")
    assert "資通安全管理辦法" in ctx
    assert "開場白" not in ctx


def test_apply_review_reattach_removes_stale_unverified_alias(tmp_path):
    """把右側詞條改寫成另一個詞條 → 舊詞條下同字的未驗證別名要移除。"""
    from pipeline.glossary.repo import open_glossary_repo

    url = _glossary(tmp_path)
    f = tmp_path / "r.md"
    f.write_text("- [x] 自通安全 → 數發部\n", encoding="utf-8")
    rc, _ = _apply(url, f)
    g = open_glossary_repo(url)
    old = g.get_term_by_canonical("資通安全", "資安", "zh")
    new = g.get_term_by_canonical("數發部", "資安", "zh")
    stale, moved = g.get_alias(old.id, "自通安全"), g.get_alias(new.id, "自通安全")
    g.close()
    assert rc == 0
    assert stale is None
    assert moved is not None and moved.is_verified == 1
