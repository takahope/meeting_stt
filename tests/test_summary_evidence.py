"""原句核對與責任、期限保護。"""
import json
from unittest.mock import Mock

import pytest

from pipeline.llm.base import ProviderError
from pipeline.summary_evidence import extract, compose

SOURCE = """**[00:00:01] 甲**　請你們追蹤文件。
**[00:00:02] 乙**　好，謝謝。
**[00:00:03] 甲**　如果需要，我們可以再安排。
**[00:00:04] 乙**　我會寄出資料。
**[00:00:05] 甲**　請在週五前提供資料。
**[00:00:06] 甲**　決定採用方案甲。"""


def row(turn, kind, quote):
    return dict(turn=turn, kind=kind, quote=quote)


def get(rows):
    return extract(SOURCE, Mock(return_value=json.dumps({"evidence":rows})))


def test_quotes_require_source_and_explicit_intent():
    evidence = get([row(1,"要求","請你們追蹤文件"), row(2,"承諾","好，謝謝"),
                    row(3,"決議","我們可以再安排"), row(4,"承諾","我會寄出資料"),
                    row(5,"要求","請在週五前提供資料"), row(6,"決議","決定採用方案甲"),
                    row(1,"決議","決定採用方案甲")])
    assert [e["kind"] for e in evidence] == ["要求","討論","討論","承諾","要求","決議"]
    assert evidence[3]["speaker"] == "乙"
    assert evidence[4]["time"] == "00:00:05"


@pytest.mark.parametrize("bad", ["{}", "null", "不是資料", '{"evidence":[]}',
                                '{"evidence":[{"turn":true,"kind":"要求","quote":"請你們追蹤文件"}]}'])
def test_no_evidence_fails_closed(bad):
    with pytest.raises(ProviderError):
        extract(SOURCE, Mock(return_value=bad))


def test_composition_uses_bound_ids_and_conservative_defaults():
    e = get([row(1,"要求","請你們追蹤文件"), row(2,"承諾","好，謝謝"),
             row(3,"決議","我們可以再安排"), row(4,"承諾","我會寄出資料"),
             row(5,"要求","請在週五前提供資料"), row(6,"決議","決定採用方案甲")])
    plan = dict(highlights=[dict(text="資料準備", ids=[4])], discussion=[],
                decisions=[3,6], tasks=[dict(id=1, task="追件", deadline="明天"),
                                        dict(id=4, task="寄出資料", deadline="週五前"),
                                        dict(id=5, task="提供資料", deadline="週五前")])
    result = compose(e,Mock(return_value=json.dumps(plan)))
    assert "決定採用方案甲" in result and "我們可以再安排" not in result
    assert "| 待確認（TBD） | 追件 | 待確認（TBD）" in result
    assert "| 乙 | 寄出資料 | 待確認（TBD）" in result
    assert "要求期限：週五前" in result
    assert "明天" not in result


def test_ability_is_not_a_promise_and_context_keeps_speaker():
    source = "**[00:00:01] 甲**　我們可以提供資料。\n**[00:00:03] 乙**　好啊。"
    raw = json.dumps({"evidence":[row(1,"承諾","我們可以提供資料")]})
    e = extract(source,Mock(return_value=raw))
    assert e[0]["kind"] == "討論"
    assert "乙" in e[0]["context"]


def test_integration_protects_sections_and_traces_evidence(tmp_path):
    from pipeline.summarizer import run_meeting_summary
    from pipeline.llm.registry import parse_provider
    from pipeline.config import ProviderProfile
    src = tmp_path / "x_transcript.md"
    dst = tmp_path / "x_summary.md"
    src.write_text(SOURCE)
    p = parse_provider("qwen4-evidence", profiles={"qwen4":ProviderProfile(kind="llama-server", model_path="m.gguf")})
    plan = dict(highlights=[dict(text="資料準備", ids=[1])], discussion=[],
                decisions=[], tasks=[dict(id=1, task="追件", deadline="")])
    grade = dict(violations=[], ratings=[dict(score=4,note="尚可",instruction="修正")]*8)
    patch = dict(edits=[dict(line=17,replacement="| 乙 | 追件 | 明天 | 00:00:01 |")])
    p.complete = Mock(side_effect=[json.dumps(x) for x in [
        {"evidence":[row(1,"要求","請你們追蹤文件")]},plan,grade,patch]])
    assert run_meeting_summary(src,dst,provider=p).ok
    assert "待確認（TBD）" in dst.read_text() and "明天" not in dst.read_text()
    audit = json.loads(next(tmp_path.glob("*eval*.json")).read_text())
    assert audit["evidence"][0]["quote"] == "請你們追蹤文件"
    assert audit["evidence"][0]["id"] == 1


def test_nonverbal_marker_is_kept_in_the_recorded_quote():
    source = "**[00:00:01] 甲**　請週五前提供。[多人交談] 你們要追件。"
    raw = json.dumps({"evidence":[row(1,"要求","請週五前提供。你們要追件。")]})
    e = extract(source,Mock(return_value=raw))
    assert e[0]["quote"] == "請週五前提供。[多人交談] 你們要追件。"


def test_negation_and_hypothetical_commitment_do_not_support_assignment():
    source = "**[00:00:01] 甲**　我不會寄出資料。\n**[00:00:02] 甲**　假如經費足夠，我會寄出資料。"
    raw = json.dumps({"evidence":[row(1,"承諾","我不會寄出資料"),row(2,"承諾","我會寄出資料")]})
    assert [e["kind"] for e in extract(source,Mock(return_value=raw))] == ["討論","討論"]


def test_unknown_id_never_publishes():
    e = get([row(1,"要求","請你們追蹤文件")])
    plan = dict(highlights=[dict(text="追件", ids=[0])],discussion=[],decisions=[],tasks=[])
    with pytest.raises(ProviderError):
        compose(e,Mock(return_value=json.dumps(plan)))


def test_unmentioned_product_cannot_be_added_to_task():
    e = get([row(4,"承諾","我會寄出資料")])
    plan = dict(highlights=[dict(text="後續安排", ids=[1])], discussion=[],
                decisions=[], tasks=[dict(id=1,task="寄出 XYZ 授權資料",deadline="")])
    result = compose(e,Mock(return_value=json.dumps(plan)))
    assert "XYZ" not in result and "我會寄出資料" in result


def test_reject_nonlocal_evidence_provider(tmp_path):
    from pipeline.summarizer import run_meeting_summary
    src = tmp_path / "sample_transcript.md"
    src.write_text(SOURCE)
    p = Mock(max_prompt_bytes=None, locality="cloud")
    p.name = "qwen4-evidence"
    assert not run_meeting_summary(src,tmp_path/"sample_summary.md",provider=p).ok
    p.complete.assert_not_called()


def test_time_ranges_and_repeated_seconds_use_turn_not_time():
    source = "**[00:00:01,020 - 00:00:01,410] [甲]**\n請追件。\n\n**[00:00:01,420 - 00:00:03,400] [乙]**\n我會追件。"
    raw = json.dumps({"evidence":[row(1,"承諾","我會追件"),row(2,"承諾","我會追件")]})
    e = extract(source,Mock(return_value=raw))
    assert len(e) == 1 and e[0]["speaker"] == "乙" and e[0]["turn"] == 2


def test_cli_summary_has_no_cloud_fallback_on_empty_evidence(tmp_path,monkeypatch):
    from pipeline.cli import main
    config = tmp_path / "local.toml"
    config.write_text('[providers.qwen4]\nkind="llama-server"\nmodel_path="m.gguf"\n')
    src = tmp_path / "sample_transcript.md"
    src.write_text(SOURCE)
    provider = Mock(return_value='{"evidence":[]}')
    monkeypatch.setattr("pipeline.llm.providers.local.LocalProvider.complete",provider)
    assert main(["summarize",str(src),"--config",str(config),"--local-only",
                 "--summary-llm","qwen4-evidence"]) == 1
    provider.assert_called_once()
    assert provider.call_args.kwargs["json_schema"]["name"] == "extract"
    assert not list(tmp_path.glob("*summary*"))


@pytest.mark.parametrize("words", ["尚未通過提案", "並未決定通過", "並非一致同意", "不同意通過", "提案未通過"])
def test_negative_resolution_cannot_be_accepted(words):
    raw = json.dumps({"evidence":[row(1,"決議",words)]})
    e = extract(f"**[00:00:01] 甲**　{words}",Mock(return_value=raw))
    assert e[0]["kind"] == "討論"


def test_warning_does_not_publish_critic_guesses_as_instructions():
    from pipeline.summary_review import review_summary
    e = get([row(1,"要求","請你們追蹤文件")])
    grade = dict(violations=[dict(code="RL-05",transcript_evidence="請你們追蹤",
                 draft_flaw="實際負責人為小黃", mandatory_fix="負責人改為小黃")],
                 ratings=[dict(score=5,note="符合",instruction="保留")]*8)
    result = review_summary(SOURCE, "## 摘要\n- 工作", Mock(side_effect=[
        json.dumps(grade),'{"edits":[]}']), evidence=e)
    assert "小黃" not in result.text
    assert "RL-05" in result.text
    assert "小黃" in result.rounds[0]["red_lines"]["violations"][0]["mandatory_fix"]


def test_layout_edits_are_ignored_without_losing_valid_text():
    from pipeline.summary_review import review_summary
    grade = dict(violations=[], ratings=[dict(score=4,note="尚可",instruction="修正")]*8)
    patch = dict(edits=[dict(line=2,replacement="錯置"),dict(line=3,replacement="- 摘要已修正")])
    passed = dict(violations=[],ratings=[dict(score=5,note="正確",instruction="保留")]*8)
    call = Mock(side_effect=[json.dumps(o) for o in [grade,patch,passed]])
    result = review_summary(SOURCE,"## 摘要\n\n- 原文",call,evidence=get([row(1,"要求","請你們追蹤文件")]))
    assert result.text == "## 摘要\n\n- 摘要已修正"


def linked_plan(links, main=4):
    return Mock(return_value=json.dumps(dict(
        highlights=[dict(text="寄出資料", ids=[4])], discussion=[], decisions=[],
        tasks=[dict(id=main, task="寄出資料", deadline="", links=links)])))


def test_linked_request_and_commitment_keep_provenance():
    e = get([row(1,"要求","請你們追蹤文件"),row(2,"討論","好，謝謝"),
             row(3,"討論","如果需要"),row(4,"承諾","我會寄出資料"),
             row(5,"要求","請在週五前提供資料")])
    links = [dict(id=5,term="資料",deadline="週五前"),dict(id=1,term="資料",deadline="明天")]
    result = compose(e,linked_plan(links))
    assert "| 乙 | 寄出資料 | 要求期限：週五前" in result
    assert "承諾期限" not in result and "明天" not in result
    assert "00:00:04，證據 4" in result and "00:00:05，證據 5" in result
    assert "證據 1" not in next(line for line in result.splitlines() if "| 寄出資料 |" in line)
    assert "追蹤要求" in result


def test_linked_conflicting_owners_stay_unknown():
    source = "**[00:00:01] 甲**　我會寄出報告。\n**[00:00:03] 乙**　我會寄出報告。"
    raw = json.dumps({"evidence":[row(1,"承諾","我會寄出報告"),row(2,"承諾","我會寄出報告")]})
    e = extract(source,Mock(return_value=raw))
    plan = dict(highlights=[dict(text="寄報告",ids=[1])],discussion=[],decisions=[],
                tasks=[dict(id=1,task="寄出報告",deadline="",links=[dict(id=2,term="報告",deadline="")])])
    assert "| 待確認（TBD） | 寄出報告" in compose(e,Mock(return_value=json.dumps(plan)))


def test_tbd_alone_does_not_trigger_guessed_assignment():
    from pipeline.summary_review import review_summary
    grade = dict(violations=[dict(code="RL-05",transcript_evidence="好，謝謝",
                 draft_flaw="第2行負責人待確認",mandatory_fix="改為乙",line=2,field="負責人")],
                 ratings=[dict(score=5,note="正確",instruction="保留")]*8)
    draft = "## 待辦事項清單\n| 待確認（TBD） | 追件 | 待確認（TBD） | 00:00:01，證據 1 |"
    result = review_summary(SOURCE,draft,Mock(return_value=json.dumps(grade)),
                            evidence=get([row(1,"要求","請你們追蹤文件")]))
    assert result.rounds[0]["pass_to_final"]
    assert result.rounds[0]["excluded_tbd_flags"][0]["field"] == "負責人"


@pytest.mark.parametrize("request_text", ["請在週五前追蹤報告。", "請在週五前提供乙版報告。"])
def test_same_noun_does_not_transfer_dates_between_versions_or_followup(request_text):
    source = f"**[00:00:01] 甲**　我會寄出甲版報告。\n**[00:00:03] 乙**　{request_text}"
    raw = json.dumps({"evidence":[row(1,"承諾","我會寄出甲版報告"),row(2,"要求",request_text)]})
    evidence = extract(source, Mock(return_value=raw))
    plan = dict(highlights=[dict(text="寄報告",ids=[1])],discussion=[],decisions=[],
                tasks=[dict(id=1,task="寄出甲版報告",deadline="",
                            links=[dict(id=2,term="報告",deadline="週五前")])])
    result = compose(evidence, Mock(return_value=json.dumps(plan)))
    assert "週五前" not in next(line for line in result.splitlines() if "| 寄出甲版報告 |" in line)
    if "追蹤" in request_text:
        assert "追蹤報告" in result and "要求期限：週五前" in result


def test_requested_and_promised_dates_do_not_override_each_other():
    source = "**[00:00:01] 甲**　我會週二寄出報告。\n**[00:00:03] 乙**　請在週三前提供報告。"
    raw = json.dumps({"evidence":[row(1,"承諾","我會週二寄出報告"),row(2,"要求","請在週三前提供報告")]})
    e = extract(source, Mock(return_value=raw))
    plan = dict(highlights=[dict(text="寄報告",ids=[1])],discussion=[],decisions=[],
                tasks=[dict(id=1,task="寄出報告",deadline="週二",
                            links=[dict(id=2,term="報告",deadline="週三前")])])
    assert "要求期限：週三前；承諾期限：週二" in compose(e, Mock(return_value=json.dumps(plan)))


def test_actual_guessed_owner_is_still_flagged_when_deadline_is_tbd():
    from pipeline.summary_review import review_summary
    grade = dict(violations=[dict(code="RL-05",transcript_evidence="請你們追蹤文件",
                 draft_flaw="第2行臆測負責人",mandatory_fix="期限保留",line=2,field="負責人")],
                 ratings=[dict(score=5,note="正確",instruction="保留")]*8)
    draft = "## 待辦事項清單\n| 丙 | 追件 | 待確認（TBD） | 00:00:01，證據 1 |"
    result = review_summary(SOURCE,draft,Mock(side_effect=[json.dumps(grade),'{"edits":[]}']),
                            evidence=get([row(1,"要求","請你們追蹤文件")]))
    assert not result.rounds[0]["pass_to_final"]
    assert result.rounds[0]["red_lines"]["triggered_codes"] == ["RL-05"]


def test_critic_receives_cited_evidence_for_linked_rows_only():
    from pipeline.summary_review import review_summary
    e = get([row(1,"要求","請你們追蹤文件"),row(2,"討論","好，謝謝"),
             row(4,"承諾","我會寄出資料")])
    grade = dict(violations=[],ratings=[dict(score=5,note="符合",instruction="保留")]*8)
    call = Mock(return_value=json.dumps(grade))
    draft = "## 待辦事項清單\n| 乙 | 寄出資料 | TBD | 00:00:01，證據 1、00:00:04，證據 3 |"
    review_summary(SOURCE,draft,call,evidence=e)
    prompt = call.call_args.args[0]
    assert "證據 3｜00:00:04｜乙｜承諾｜我會寄出資料" in prompt
    assert "證據 2｜" not in prompt
