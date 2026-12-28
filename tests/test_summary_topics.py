"""分段引文、跨段議題與獨立檢查。"""
import json
from unittest.mock import Mock

import pytest

from pipeline.llm.base import ProviderError
from pipeline.summary_topics import extract_segments, aggregate, verify

SOURCE = "\n".join(f"**[00:00:0{i}] 甲**　請於下次盤點時登錄清冊{i}。" for i in range(1,5))


def test_segments_preserve_global_numbers_and_remove_overlap():
    def call(prompt, schema):
        return json.dumps({"evidence":[dict(turn=i,kind="要求",quote=f"下次盤點時登錄清冊{i}",topic="盤點")
                                      for i in range(1,5) if f"{i}│甲│" in prompt]})
    mock = Mock(side_effect=call)
    evidence = extract_segments(SOURCE,mock,limit=48)
    assert mock.call_count > 1
    assert [e["turn"] for e in evidence] == [1,2,3,4]
    assert [e["id"] for e in evidence] == [1,2,3,4]
    assert all(e["topic"] == "盤點" for e in evidence)


def test_invalid_segment_fails_closed():
    with pytest.raises(ProviderError):
        extract_segments(SOURCE,Mock(return_value='{"evidence":[]}'))


def evidence():
    return [dict(id=i,turn=i,topic="清冊" if i==1 else "盤點",segment=i,
                 time=f"00:00:0{i}",kind="要求",speaker="甲",quote=f"請於下次盤點時登錄清冊{i}。")
            for i in (1,2)]


def test_topics_cannot_drop_or_invent_evidence():
    items = evidence()
    result = aggregate(items,Mock(return_value=json.dumps({"groups":[dict(title="清冊登錄",ids=[1,1])]})))
    assert [e["group"] for e in result] == ["清冊登錄","盤點"]
    assert [e["id"] for e in result] == [1,2]
    with pytest.raises(ProviderError):
        aggregate(items,Mock(return_value=json.dumps({"groups":[dict(title="清冊登錄",ids=[9])]})))


def test_gate_catches_time_mismatch_missing_segment_and_lost_deadline():
    draft = "| 待確認（TBD） | 登錄清冊 | 待確認（TBD） | 00:00:03，證據 1 |"
    check = verify(SOURCE, draft, evidence())
    assert not check["passed"] and check["missing_segments"] == [1,2]
    assert check["issues"]


def test_relative_time_stays_attached_to_its_own_row():
    from pipeline.summary_evidence import compose
    e = evidence()
    for item in e:
        item.update(group="盤點",context=item["quote"])
    plan = dict(highlights=[dict(text="盤點",ids=[1,2])],discussion=[],decisions=[],
                tasks=[dict(id=1,task="登錄清冊",deadline="",links=[])])
    draft = compose(e,Mock(return_value=json.dumps(plan)))
    assert "要求期限：下次盤點時" in draft
    assert verify(SOURCE,draft,e)["passed"]


def test_omitted_relative_deadline_blocks_even_a_perfect_self_grade():
    from pipeline.summary_review import review_summary
    e = evidence()
    for item in e:
        item["group"] = "盤點"
    draft = "## 待辦事項清單\n| 甲 | 登錄清冊 | TBD | 00:00:01，證據 1、00:00:02，證據 2 |"
    grade = dict(violations=[],ratings=[dict(score=5,note="完整",instruction="保留")]*8)
    result = review_summary(SOURCE,draft,Mock(side_effect=[json.dumps(grade),'{"edits":[]}']),evidence=e)
    assert not result.rounds[0]["pass_to_final"]
    assert "下次盤點時" in result.text


def test_long_turn_cannot_borrow_a_quote_from_another_chunk():
    src = "**[00:00:01] 甲**　" + "前言"*90 + "最後結論。"
    bad = json.dumps(dict(evidence=[dict(turn=1,topic="結論",kind="討論",quote="最後結論")]))
    with pytest.raises(ProviderError):
        extract_segments(src,Mock(return_value=bad),limit=60)


def test_missing_source_deadline_is_detected_without_model_evidence():
    src = SOURCE + "\n**[00:00:05] 甲**　請在下次會議前提供稽核結果。"
    check = verify(src, "摘要（00:00:01、00:00:02）",evidence())
    assert not check["passed"]
    assert any("下次會議前" in i for i in check["issues"])


def test_relative_request_not_lost_if_planner_omits_it():
    from pipeline.summary_evidence import compose
    e = evidence()[:1]
    e[0].update(group="清冊",context=e[0]["quote"])
    plan = dict(highlights=[dict(text="登錄清冊",ids=[1])],discussion=[],decisions=[],tasks=[])
    draft = compose(e,Mock(return_value=json.dumps(plan)))
    assert "要求期限：下次盤點時" in draft and "證據 1" in draft


def test_cli_local_mode_writes_independent_verification(tmp_path, monkeypatch):
    from pipeline.cli import main
    config = tmp_path / "local.toml"
    config.write_text('[providers.qwen4]\nkind="llama-server"\nmodel_path="test.gguf"\n')
    source = tmp_path/"a_transcript.md"
    source.write_text(SOURCE)
    grade = dict(violations=[],ratings=[dict(score=5,note="符合",instruction="保留")]*8)
    responses = [dict(evidence=[dict(turn=1,topic="清冊",kind="要求",quote="請於下次盤點時登錄清冊1。")]),
                 dict(groups=[dict(title="清冊",ids=[1])]),
                 dict(highlights=[dict(text="盤點",ids=[1])],discussion=[],decisions=[],
                      tasks=[dict(id=1,task="登錄清冊",deadline="",links=[])]), grade]
    call = Mock(side_effect=list(map(json.dumps,responses)))
    monkeypatch.setattr("pipeline.llm.providers.local.LocalProvider.complete",call)
    assert main(["summarize",str(source),"--config",str(config),"--local-only",
                 "--summary-llm","qwen4-topics"]) == 0
    audit=json.loads(next(tmp_path.glob("*eval*.json")).read_text())
    assert audit["rounds"][0]["independent_checks"]["passed"]
    assert audit["evidence"][0]["group"] == "清冊"


def test_substantive_empty_segment_cannot_disappear_from_report():
    source = "**[00:00:01] 甲**　" + "介紹"*50 + "\n**[00:00:05] 乙**　請寄件。"
    def call(prompt,schema):
        rows = [dict(turn=2,kind="要求",topic="寄件",quote="請寄件")] if "2│乙│" in prompt else []
        return json.dumps(dict(evidence=rows))
    e = extract_segments(source,call,limit=110)
    check = verify(source,"摘要（00:00:05）",e)
    assert not check["passed"]
    assert check["empty_segments"] == [1]


def test_same_second_does_not_credit_another_topic_without_a_reference():
    e = evidence()
    e[1].update(time="00:00:01",topic="備份",group="備份")
    source = SOURCE.replace("00:00:02","00:00:01")
    check = verify(source,"摘要（00:00:01）",e)
    assert "備份" in check["uncited_topics"]


def test_missing_evidence_number_in_action_is_not_accepted():
    check = verify(SOURCE, "摘要（00:00:01、00:00:02）\n| 甲 | 登錄 | TBD | 00:00:01 |", evidence())
    assert "待辦缺少有效引文" in check["issues"]


def test_overlap_alone_does_not_count_as_fresh_evidence():
    def call(prompt, schema):
        return json.dumps(dict(evidence=[dict(turn=2, kind="要求", topic="盤點",
                                              quote="請於下次盤點時登錄清冊2。")]))
    items = extract_segments("\n".join(SOURCE.splitlines()[:3]), call, limit=48)
    assert verify(SOURCE, "下次盤點時（00:00:02）", items)["empty_segments"] == [2]


def test_missing_task_reference_cannot_be_hidden_in_work_text():
    draft = "| 甲 | 登錄（00:00:01，證據 1） | 下次盤點時 | 00:00:01 |"
    check = verify(SOURCE, draft, evidence()[:1])
    assert "待辦缺少有效引文" in check["issues"]


def test_polite_deadline_request_is_checked_in_source():
    source = SOURCE + "\n**[00:00:05] 乙**　再麻煩在今年底完成。"
    result = verify(source, "下次盤點時（00:00:01、00:00:02）", evidence())
    assert any("今年底" in issue for issue in result["issues"])


def test_multiple_quotes_at_one_time_can_identify_segment_but_not_topic():
    items = evidence()
    items[1].update(time="00:00:01", segment=1)
    source = SOURCE.replace("00:00:02", "00:00:01")
    check = verify(source, "下次盤點時（00:00:01）", items)
    assert check["passed"] and not check["cited_ids"]
    assert len(check["uncited_topics"]) == 2
