"""第六階段的分段與語意查核。"""
import json
from unittest.mock import Mock

from pipeline.summary_topics import _segments, _balance_tail


def test_balance_short_tail_preserves_order_and_overlap():
    turns = [("", "甲", "文" * 10) for _ in range(10)]
    groups = list(_segments(turns, 80))
    result = _balance_tail(groups, 80)
    assert len(result[-1]) >= 3
    assert result[-1][0] == result[-2][-1]
    assert list(dict.fromkeys(i for group in result for i, _ in group)) == list(range(1, 11))
    assert all(len("\n".join(line for _, line in group)) <= 80 for group in result)


def test_semantic_pass_uses_numbered_source():
    from pipeline.summary_checked import assess
    call = Mock(return_value='{"items":[]}')
    assert assess("**[00:00:00] 甲**　今天只是討論。", call) == []
    assert "1│甲│今天只是討論。" in call.call_args.args[0]


def item(turn, quote, kind="要求", work="寄送報表", **kwargs):
    row = dict(turn=turn, quote=quote, kind=kind, work=work, deadline="", support_turn=0,
               support_quote="", request_deadline="")
    row.update(kwargs)
    return row


def make(source, items):
    from pipeline.summary_checked import adjudicate
    from pipeline.summary_topics import extract_segments
    raw = json.dumps({"evidence":[dict(turn=1, quote=source.split("　")[1].splitlines()[0],
                                       kind="討論", topic="進度")]})
    evidence = extract_segments(source, Mock(return_value=raw), balance=True)
    evidence[0]["group"] = "進度"
    return adjudicate(source, evidence, items), evidence


def test_separate_requested_date_and_promised_date():
    src = "**[00:00:01] 甲**　請週五前寄送報表。\n**[00:00:02] 乙**　我會週四寄送報表。"
    (_, tasks), _ = make(src, [item(2, "我會週四寄送報表", "承諾", deadline="週四",
                                    support_turn=1, support_quote="請週五前寄送報表",
                                    request_deadline="週五前")])
    assert "| 乙 |" in tasks[0]
    assert "要求期限：週五前；承諾期限：週四" in tasks[0]


def test_no_task_from_duration_question_conditional_or_invented_quote():
    src = "**[00:00:01] 甲**　至少要六個月。\n**[00:00:02] 乙**　如果有需要我會寄送報表。"
    (_, tasks), e = make(src, [item(1,"至少要六個月"), item(2,"我會寄送報表","承諾"),
                               item(2,"明天寄送報表")])
    assert not tasks and e[0]["semantic_issues"]


def test_reject_unrelated_scope_and_invented_owner():
    src = "**[00:00:01] 甲**　請週五前寄送合約。\n**[00:00:02] 乙**　我會寄送報表。"
    (_, tasks), _ = make(src, [item(2, "我會寄送報表", "承諾", deadline="週五前",
                                    support_turn=1, support_quote="請週五前寄送合約",
                                    request_deadline="週五前")])
    assert "週五" not in tasks[0]


def test_decision_requires_resolution_or_substantive_agreement():
    src = "**[00:00:01] 甲**　建議先採甲案。\n**[00:00:02] 乙**　好。\n**[00:00:03] 乙**　決議採乙案。"
    (decisions, _), _ = make(src, [item(1,"建議先採甲案","決議","採甲案",support_turn=2,support_quote="好"),
                                   item(3,"決議採乙案","決議","採乙案")])
    assert len(decisions)==1 and "乙案" in decisions[0]


def test_assessment_preserves_global_turns_without_speaker_names():
    from pipeline.summary_checked import assess
    call = Mock(return_value='{"items":[]}')
    assess("**[00:00:00]**　甲甲甲甲甲甲甲。\n**[00:00:01]**　乙乙乙乙乙乙乙。", call, limit=16)
    assert call.call_count == 2
    assert "2│" in call.call_args.args[0]


def test_checked_cli_replaces_unsupported_planned_actions(tmp_path, monkeypatch):
    from pipeline.cli import main
    config = tmp_path / "local.toml"
    config.write_text('[providers.qwen4]\nkind="llama-server"\nmodel_path="test.gguf"\n')
    source = tmp_path/"a_transcript.md"
    source.write_text("**[00:00:01] 甲**　至少要六個月。")
    grade = dict(violations=[], ratings=[dict(score=5,note="符合",instruction="保留")]*8)
    responses = dict(segment=dict(evidence=[dict(turn=1,topic="留存",kind="要求",quote="至少要六個月。")]),
                     topics=dict(groups=[]), assess=dict(items=[]),
                     compose=dict(highlights=[dict(text="留存",ids=[1])],discussion=[],decisions=[],
                                  tasks=[dict(id=1,task="調整日誌",deadline="",links=[])]),
                     summary_critic=grade, summary_refiner=dict(edits=[]))
    def call(**kwargs):
        return json.dumps(responses[kwargs["json_schema"]["name"]])
    monkeypatch.setattr("pipeline.llm.providers.local.LocalProvider.complete", Mock(side_effect=call))
    assert main(["summarize",str(source),"--config",str(config),"--local-only",
                 "--summary-llm","qwen4-checked"]) == 0
    assert "調整日誌" not in (tmp_path/"a_summary.md").read_text()
    audit=json.loads(next(tmp_path.glob("*eval*.json")).read_text())
    assert "semantic_issues" in audit["rounds"][0]["independent_checks"]


def test_invitation_and_date_analogy_are_not_assignment_or_deadline():
    src = "**[00:00:01] 甲**　可以安排類似今天的討論，我也會邀請大家。"
    (_, tasks), _ = make(src, [item(1,"可以安排類似今天的討論，我也會邀請大家。","承諾")])
    assert tasks == []


def test_preserve_spaced_and_spoken_dates_and_conditional_scope():
    src = "**[00:00:01] 甲**　請在 17 年的 12 月 31 號前寄送報表。\n**[00:00:02] 乙**　九月二十五之前記得追這件事。\n**[00:00:03] 甲**　如果還沒有完成的單位再麻煩在今年底完成。"
    (_, tasks), _ = make(src, [item(1,"請在 17 年的 12 月 31 號前寄送報表"),
                               item(2,"九月二十五之前記得追這件事",work="追這件事"),
                               item(3,"如果還沒有完成的單位再麻煩在今年底完成",work="完成")])
    assert "要求期限：17 年的 12 月 31 號前" in tasks[0]
    assert "要求期限：九月二十五之前" in tasks[1]
    assert "如果還沒有完成" in tasks[2] and "要求期限：今年底" in tasks[2]


def test_assessment_cannot_borrow_another_segment():
    from pipeline.summary_checked import assess
    source = "**[00:00:01] 甲**　這邊開會討論。\n**[00:00:02] 乙**　請寄送報表。"
    rows = [dict(items=[item(2,"請寄送報表")]), dict(items=[])]
    assert not assess(source, Mock(side_effect=list(map(json.dumps,rows))), limit=14)


def test_request_before_possible_consequence_is_still_actionable():
    src = "**[00:00:01] 甲**　請在今年年底內完成查核，否則可能下架。"
    (_, tasks), _ = make(src, [item(1,"請在今年年底內完成查核",work="完成查核")])
    assert "要求期限：今年年底內" in tasks[0]


def test_deadline_excludes_reporting_period_and_incidental_today():
    from pipeline.summary_checked import _deadline
    assert not _deadline("今天提到的問題請日後處理。","")
    assert not _deadline("請提供三月一日到三月五日的新進人員名單。","三月五日")


def test_explicit_full_confirmation_by_two_people():
    src = "**[00:00:01] 甲**　採用新版流程。\n**[00:00:02] 乙**　同意採用新版流程。"
    (decisions,_), _ = make(src, [item(1,"採用新版流程","決議","採用新版流程",
                                       support_turn=2,support_quote="同意採用新版流程")])
    assert len(decisions)==1 and "00:00:02" in decisions[0]


def test_no_negative_or_conditional_resolution():
    src = "**[00:00:01] 甲**　如果通過就採乙案。\n**[00:00:02] 乙**　決議不通過乙案。"
    (decisions,_), _ = make(src, [item(1,"通過就採乙案","決議","採乙案"),
                                   item(2,"通過乙案","決議","採乙案")])
    assert not decisions


def test_two_speakers_cannot_confirm_for_other_attendees():
    src = ("**[00:00:01] 甲**　採用新版流程。\n**[00:00:02] 乙**　同意採用新版流程。"
           "\n**[00:00:03] 丙**　我仍然反對新版流程。")
    (decisions,_), e = make(src, [item(1,"採用新版流程","決議","採用新版流程",
                                       support_turn=2,support_quote="同意採用新版流程")])
    assert not decisions and e[0]["semantic_issues"]


def test_technical_pass_is_not_formal_resolution():
    src = "**[00:00:01] 甲**　系統已經通過測試。"
    (decisions,_), _ = make(src, [item(1,"系統已經通過測試","決議","系統通過測試")])
    assert not decisions


def test_skip_disallowed_owner_and_unsupported_deadline_without_losing_warning():
    src = "**[00:00:01] 甲**　請寄送報表。"
    (_, tasks), e = make(src, [item(1,"請寄送報表", deadline="週五前")])
    assert "週五" not in tasks[0] and e[0]["semantic_issues"]


def test_quoted_request_and_separate_commitment_do_not_conflict():
    src = "**[00:00:01] 甲**　請週五前寄送報表。\n**[00:00:02] 乙**　我會週四寄送報表。"
    (_, tasks), _ = make(src, [item(1,"請週五前寄送報表",deadline="週五前"),
                               item(2,"我會週四寄送報表","承諾",deadline="週四",
                                    support_turn=1,support_quote="請週五前寄送報表",
                                    request_deadline="週五前")])
    assert len(tasks) == 1 and "要求期限：週五前；承諾期限：週四" in tasks[0]


def test_question_excluded_from_actions_is_logged_separately():
    from pipeline.summary_topics import verify
    src = "**[00:00:01] 甲**　是否要寄報表？"
    (_, tasks), e = make(src, [item(1,"是否要寄報表？")])
    result = verify(src, "討論（00:00:01）", e)
    assert not tasks and result["excluded_candidates"]
    assert result["semantic_issues"] == []
    assert result["passed"]


def test_question_at_same_turn_as_published_action_still_requires_review():
    from pipeline.summary_topics import verify
    src = "**[00:00:01] 甲**　是否要寄報表？請寄送合約。"
    (_, tasks), e = make(src, [item(1,"是否要寄報表？"),item(1,"請寄送合約","要求","寄送合約")])
    result = verify(src, "\n".join(tasks), e)
    assert tasks and result["semantic_issues"]
    assert not result["excluded_candidates"] and not result["passed"]


def test_follow_up_cannot_be_rewritten_as_delivery():
    src = "**[00:00:01] 甲**　請週五前追蹤報表進度。"
    (_, tasks), _ = make(src, [item(1,"請週五前追蹤報表進度","要求","寄送報表")])
    assert "追蹤報表" in tasks[0] and "寄送報表" not in tasks[0]


def test_short_follow_up_keeps_longer_verified_deadline():
    src = "**[00:00:01] 甲**　週五前記得追這件事。"
    from pipeline.summary_checked import adjudicate
    from pipeline.summary_topics import extract_segments
    raw = json.dumps({"evidence":[dict(turn=1,quote="週五前記得追這件事。",kind="要求",topic="進度")]})
    e = extract_segments(src,Mock(return_value=raw))
    _, tasks = adjudicate(src,e,[item(1,"記得追這件事","要求","追蹤")])
    assert len(tasks)==1 and "要求期限：週五前" in tasks[0]


def test_do_not_inherit_a_different_task_deadline():
    from pipeline.summary_checked import adjudicate
    from pipeline.summary_topics import extract_segments
    src = "**[00:00:01] 甲**　請週五前完成採購。記得追這件事。"
    raw = json.dumps({"evidence":[dict(turn=1,quote="請週五前完成採購。記得追這件事。",kind="要求",topic="進度")]})
    e = extract_segments(src,Mock(return_value=raw))
    _, tasks = adjudicate(src,e,[item(1,"記得追這件事","要求","追蹤")])
    assert "要求期限：週五前" not in tasks[0]
