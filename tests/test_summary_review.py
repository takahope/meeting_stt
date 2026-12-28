"""三輪上限、局部修補、評分與失敗時的檔案保護。"""
import json
from unittest.mock import Mock

import pytest

from pipeline.cancellation import CancelToken
from pipeline.config import ProviderProfile
from pipeline.llm.base import ProviderError
from pipeline.llm.registry import parse_provider
from pipeline.summarizer import run_meeting_summary
from pipeline.summary_review import review_summary

SOURCE = "**[00:00:01] 甲**　如果需要再開會。"
DRAFT = "## 摘要\n- 議題甲\n## 決議\n- 決議開會（00:00:01）"
PATCH = '{"edits":[{"line":4,"replacement":"- 無明確決議"}]}'


def critic(scores=(5,) * 8, code=None):
    violations = [] if not code else [
        dict(code=code, transcript_evidence="00:00:01 如果需要", draft_flaw="無人拍板", mandatory_fix="移出決議")
    ]
    return json.dumps(dict(violations=violations, ratings=[
        dict(score=s, note="依據", instruction="修補" if s < 5 else "保留") for s in scores
    ]))


def test_review_corrects_only_cited_line_and_rescores():
    call = Mock(side_effect=[critic(code="RL-02"), PATCH, critic()])
    result = review_summary(SOURCE, DRAFT, call)
    assert result.text == DRAFT.replace("- 決議開會（00:00:01）", "- 無明確決議")
    assert [r["weighted_total_score"] for r in result.rounds] == [88, 100]
    assert result.rounds[0]["red_lines"]["triggered_codes"] == ["RL-02"]
    assert result.rounds[1]["pass_to_final"]
    assert result.selected == 2
    assert all(SOURCE in c.args[0] for c in call.call_args_list)
    assert "移出決議" in call.call_args_list[1].args[0]
    assert "無明確決議" in call.call_args_list[2].args[0]


def test_best_of_three_retains_its_own_warning():
    call = Mock(side_effect=[critic((3,)*8), PATCH, critic(code="RL-05"),
                             '{"edits":[{"line":4,"replacement":"- 修壞了"}]}', critic((2,)*8)])
    result = review_summary(SOURCE, DRAFT, call)
    assert result.selected == 2 and call.call_count == 5
    assert "AI 審核警示註記" in result.text and "RL-05" in result.text
    assert "無明確決議" in result.text and "修壞了" not in result.text


@pytest.mark.parametrize("bad", ["{}", "null", "[]", "非 JSON", critic((5,)*7), critic((True,)*8),
                                 critic(code="RL-99"), critic((6,)*8)])
def test_invalid_critic_never_passes(bad):
    with pytest.raises(ProviderError):
        review_summary(SOURCE, DRAFT, Mock(return_value=bad))


@pytest.mark.parametrize("bad", [0, 5, True, 1])
def test_refiner_cannot_change_titles_or_unknown_lines(bad):
    call = Mock(side_effect=[critic((3,)*8), json.dumps({"edits":[dict(line=bad,replacement="改寫")]})])
    with pytest.raises(ProviderError):
        review_summary(SOURCE, DRAFT, call)


def test_unsupported_timestamp_blocks_pass():
    result = review_summary(SOURCE, DRAFT.replace("00:00:01","00:00:03"),
                            Mock(side_effect=[critic(), PATCH, critic()]))
    assert not result.rounds[0]["pass_to_final"]
    assert result.selected == 2


def test_cli_and_resident_are_local_only():
    for kwargs in [dict(purpose="correction"),dict(profiles={"qwen4":ProviderProfile(kind="openai-compat")})]:
        with pytest.raises(ValueError):
            parse_provider("qwen4-review", **kwargs)
    manager = Mock()
    p = parse_provider("qwen4-review", llama_manager=manager, profiles={
        "qwen4":ProviderProfile(kind="llama-server", model_path="model.gguf")})
    assert p.locality == "local"
    p.complete("", "草稿")
    p.complete("", "評分", json_schema={"name":"critic"})
    assert [c.args[1] for c in manager.call.call_args_list] == [True,False]


def test_review_integration_and_cancellation(tmp_path):
    src, dst = tmp_path/"x_transcript.md", tmp_path/"x_summary.md"
    src.write_text(SOURCE)
    provider = Mock(name="測試", max_prompt_bytes=None, locality="local")
    provider.name = "qwen4-review"
    provider.complete.side_effect = [DRAFT, critic(code="RL-02"), PATCH, critic()]
    assert run_meeting_summary(src,dst,provider=provider).ok
    assert "無明確決議" in dst.read_text()
    assert provider.complete.call_count == 4
    assert "json_schema" in provider.complete.call_args.kwargs
    token = CancelToken()
    def cancel(**kwargs):
        token.cancel()
        return DRAFT
    provider.complete.side_effect = cancel
    dst = tmp_path/"cancelled.md"
    assert run_meeting_summary(src,dst,provider=provider,cancel_token=token).cancelled
    assert not dst.exists() and provider.complete.call_count == 5
    provider.complete.side_effect = [DRAFT, "{}"]
    assert not run_meeting_summary(src,dst,provider=provider).ok
    assert not dst.exists() and not list(tmp_path.glob("*.tmp"))


def test_citation_range_can_end_at_recorded_end():
    source = "**[00:00:01,200 - 00:00:03,150]**\n某人說話"
    assert review_summary(source, "摘要（00:00:01–00:00:03）", Mock(return_value=critic())).selected == 1


def test_cli_writes_audit_only_after_success(tmp_path, monkeypatch):
    from pipeline.cli import main
    from pipeline.llm.providers.local import LocalProvider

    config = tmp_path/"local.toml"
    config.write_text('[providers.qwen4]\nkind="llama-server"\nmodel_path="test.gguf"\n')
    source = tmp_path/"a_transcript.md"
    source.write_text(SOURCE)
    existing = tmp_path/"a_summary_eval.json"
    existing.write_text("前次評分")
    calls = Mock(side_effect=[DRAFT, critic((4,)*8), '{"edits":[]}'])
    monkeypatch.setattr(LocalProvider, "complete", calls)
    args = ["summarize", str(source), "--config", str(config), "--local-only",
            "--summary-llm", "qwen4-review"]
    assert main(args) == 0
    assert "AI 審核警示註記" in (tmp_path/"a_summary.md").read_text()
    assert existing.read_text() == "前次評分"
    audit, = tmp_path.glob("a_summary_eval_*.json")
    report = json.loads(audit.read_text())
    assert report["selected"] == 1
    assert report["rounds"][0]["weighted_total_score"] == 80
    assert not report["rounds"][0]["pass_to_final"]
    calls.side_effect = [DRAFT, "{}"]
    assert main(args) == 1
    assert not list(tmp_path.glob("a_summary_1*"))


@pytest.mark.parametrize("ack", ["好，謝謝。","可以啊。", "沒問題。"])
def test_ambiguous_owner_or_misattributed_speaker_blocks_high_self_score(ack):
    source = f"**[00:01:00] 甲**　你們追一下。\n**[00:01:04] 乙**　{ack}"
    draft = "## 交辦\n- 進度（甲 00:01:00、00:01:04）\n| 乙 | 追件 | TBD | 00:01:00、00:01:04 |"
    result = review_summary(source, draft, Mock(side_effect=[critic(), '{"edits":[]}']))
    assert not result.rounds[0]["pass_to_final"]
    assert set(result.rounds[0]["red_lines"]["triggered_codes"]) == {"RL-01","RL-05"}


@pytest.mark.parametrize("words", ["請乙接手。", "由乙回答。"])
def test_explicit_assignment_takes_precedence_over_acknowledgment(words):
    source = f"**[00:01:00,300 - 00:01:03,111] [甲]**\n{words}\n**[00:01:04,002 - 00:01:06,800] [乙]**\n好。"
    draft = "## 待辦\n| 乙 | 回覆 | TBD | 00:01:00、00:01:04 |"
    result = review_summary(source, draft, Mock(return_value=critic()))
    assert result.rounds[0]["pass_to_final"]


@pytest.mark.parametrize("reply,expected", [("歡迎。", False), ("同意，按提議執行。", True)])
def test_tentative_offers_need_evidence_of_acceptance(reply, expected):
    source = f"**[00:00:01] 甲**　有需要可以再安排。\n**[00:00:05] 乙**　{reply}"
    draft = "## 關鍵決議事項\n- 附條件決議，安排面談（00:00:01、00:00:05）"
    result = review_summary(source, draft, Mock(side_effect=[critic(), '{"edits":[]}']))
    assert result.rounds[0]["pass_to_final"] is expected


def test_blank_body_after_local_edits_is_not_a_summary():
    draft = "## 摘要\n- 完成測試\n## 待辦\n| 人 | 工作 | 時間 | 來源 |\n| --- | --- | --- | --- |"
    with pytest.raises(ProviderError):
        review_summary(SOURCE, draft, Mock(side_effect=[critic((2,)*8),
                       '{"edits":[{"line":2,"replacement":""}]}']))


def test_comment_about_benefits_does_not_approve_an_offer():
    source = "**[00:00:01] 甲**　如果需要可以再安排。\n**[00:00:05] 乙**　這樣可以節省時間。"
    draft = "## 關鍵決議事項\n- 附條件決議，若有需要就安排面談（00:00:01、00:00:05）"
    result = review_summary(source, draft, Mock(side_effect=[critic(), '{"edits":[]}']))
    assert not result.rounds[0]["pass_to_final"]


def test_no_unreviewed_round_is_committed_when_cancelled(tmp_path):
    path = tmp_path / "input_transcript.md"
    path.write_text(SOURCE)
    provider = Mock(max_prompt_bytes=None, locality="local")
    provider.name = "qwen4-review"
    provider.complete.side_effect = [DRAFT, critic()]
    target = tmp_path / "input_summary.md"
    result = run_meeting_summary(path, target, provider=provider, before_commit=lambda: False)
    assert result.cancelled
    assert list(tmp_path.iterdir()) == [path]


def test_repeated_version_stops_and_selects_best_without_infinite_loop():
    restore = json.dumps({"edits": [{"line": 4, "replacement": DRAFT.splitlines()[3]}]})
    call = Mock(side_effect=[critic((4,)*8), PATCH, critic((3,)*8), restore])
    result = review_summary(SOURCE, DRAFT, call)
    assert result.text.startswith(DRAFT)
    assert result.selected == 1 and len(result.rounds) == 2
    assert "AI 審核警示註記" in result.text


@pytest.mark.parametrize("claim,code", [
    ("乙口頭表示「明天送件」（00:00:01）", "RL-01"),
    ("甲表示會親自處理（00:00:05）", "RL-01"),
    ("附條件決議（單方要求）送件，此為要求期限，非對方承諾期限。", "RL-02"),
])
def test_false_pass_after_refinement_is_blocked(claim, code):
    source = "**[00:00:01] 甲**　明天送件。\n**[00:00:05] 甲**　嗯。\n**[00:00:06] 乙**　謝謝。"
    draft = "## 關鍵決議事項\n- " + claim
    result = review_summary(source, draft, Mock(side_effect=[critic(), '{"edits":[]}']))
    assert code in result.rounds[0]["red_lines"]["triggered_codes"]


def test_quotation_cannot_be_attributed_to_another_speaker():
    source = "**[00:00:01] 甲**　先改。\n**[00:00:02] 乙**　好。"
    draft = "## 摘要\n- 乙 口頭表示「先改」（00:00:01）"
    result = review_summary(source, draft, Mock(side_effect=[critic(), '{"edits":[]}']))
    assert result.rounds[0]["red_lines"]["triggered_codes"] == ["RL-01"]
