"""離線標準答案比對，不依賴模型分數。"""
import json

import pytest

from pipeline.summary_benchmark import compare, main
from pipeline.summary_evidence import _render_summary


def task(**kw):
    return dict({"id":"寄件", "times":["00:00:01"], "terms":[["寄出","寄送"],["報表"]],
                 "owners":["甲"], "deadlines":["要求期限：週五前"]}, **kw)


def draft(*rows, decisions=()):
    return _render_summary([], [], decisions, rows)


ROW = "| 甲 | 寄出報表 | 要求期限：週五前 | 00:00:01，證據 1 |"
GOLD = dict(decisions=[], tasks=[task()])


def test_same_time_alone_or_words_alone_are_not_a_match():
    report = compare(GOLD, draft(ROW.replace("報表","合約"),ROW.replace("00:00:01","00:00:02")))
    assert report["tasks"]["tp"] == 0
    assert report["tasks"]["missing"] == ["寄件"]
    assert report["tasks"]["fp"] == 2


def test_duplicates_do_not_inflate_recall_or_field_scores():
    report = compare(GOLD, draft(ROW,ROW))
    for key in ("tasks","owners","deadlines"):
        assert report[key]["precision"] == 0.5
        assert report[key]["recall"] == 1
    assert report["tasks"]["duplicates"] == [2]


def test_wrong_owner_and_deadline_type_each_count_as_missed_and_extra():
    report = compare(GOLD, draft(ROW.replace("甲","乙").replace("要求","承諾")))
    assert report["tasks"]["f1"] == 1
    for key in ("owners","deadlines"):
        assert report[key]["fp"] == report[key]["fn"] == 1


def test_unknowns_are_not_free_points():
    gold = dict(decisions=[],tasks=[task(owners=[],deadlines=[])])
    report = compare(gold,draft(ROW.replace("甲","待確認（TBD）").replace("要求期限：週五前","待確認（TBD）")))
    assert report["owners"]["precision"] is None
    assert report["deadlines"]["f1"] is None
    assert compare(gold,draft(ROW))["owners"]["fp"] == 1


def test_matching_is_one_to_one_even_if_first_match_is_ambiguous():
    gold = dict(decisions=[],tasks=[task(),task(id="報表",terms=[["寄出"]])])
    assert compare(gold,draft(ROW,ROW.replace("寄出","寄送")))["tasks"]["tp"] == 2


def test_decisions_not_credited_from_discussion_or_task_table():
    gold = dict(decisions=[dict(id="採購",times=["00:00:01"],terms=[["報表"]])],tasks=[])
    assert compare(gold,draft(ROW))["decisions"]["fn"] == 1
    assert compare(gold,draft(decisions=["- 決議購買報表（00:00:01，證據 1）"]))["decisions"]["tp"] == 1


def test_invalid_gold_and_unrecognised_draft_fail_closed():
    with pytest.raises(ValueError):
        compare(dict(decisions=[],tasks=[task(),task()]),draft())
    with pytest.raises(ValueError):
        compare(GOLD,"不含待辦章節")


def test_offline_cli_never_overwrites(tmp_path):
    g, d, out = [tmp_path/name for name in ("g.json","d.md","result.json")]
    g.write_text(json.dumps(GOLD))
    d.write_text(draft(ROW))
    args = [str(g),str(d),"--output",str(out)]
    assert main(args) == 0
    assert json.loads(out.read_text())["tasks"]["tp"] == 1
    with pytest.raises(SystemExit):
        main(args)


def test_duplicates_do_not_depend_on_row_order_for_field_credit():
    unknown=ROW.replace("甲","待確認（TBD）")
    for rows in [(unknown,ROW),(ROW,unknown)]:
        report = compare(GOLD,draft(*rows))
        assert report["tasks"]["fp"] == 1
        assert report["owners"]["tp"] == 1


def test_negated_task_does_not_match():
    assert compare(GOLD, draft(ROW.replace("寄出","無需寄出")))["tasks"]["tp"] == 0


def test_calibrated_resident_limits_sampling_change_to_assessment():
    from unittest.mock import Mock
    from pipeline.config import ProviderProfile
    from pipeline.llm.registry import parse_provider
    manager = Mock()
    profile = ProviderProfile(kind="llama-server", model_path="test.gguf")
    provider = parse_provider("qwen4-calibrated", profiles={"qwen4":profile},
                              purpose="summary", llama_manager=manager)
    for stage in ("segment", "assess", "summary_critic"):
        provider.complete("", "測試",json_schema={"name":stage})
        params = manager.call.call_args.kwargs
        actual = tuple(params[k] for k in ("temperature","top_p","top_k","min_p"))
        assert actual == ((0.1,0.8,10,0.03) if stage == "assess" else (0.3,0.85,15,0.02))
    with pytest.raises(ValueError):
        parse_provider("qwen4-calibrated",profiles={"qwen4":profile},purpose="correction")
    with pytest.raises(ValueError):
        parse_provider("qwen4-calibrated",profiles={"qwen4":ProviderProfile(kind="openai-compat")})
