"""pipeline.prompts 套件測試。

確認：
- summary.md 渲染結果與移動前的逐字字節相同（鎖住回歸）
- 所有範本檔案可被 load_prompt 讀取
- render() 對多餘或缺少的佔位符嚴格報錯
- render() 不會誤判 JSON 大括號為佔位符
"""
import pytest

from pipeline.prompts import load_prompt, render


# ── summary.md 字節鎖定測試 ────────────────────────────────────────────────

# 移動前的 build_agy_prompt 實作（逐字複製，作為基準字串）
_LEGACY_SUMMARY_PREFIX = (
    "你是專業的會議記錄助理。以下是一份會議逐字稿，"
    "每段以 **[開始 - 結束] [說話者]** 標示時間與說話者。"
    "請只根據逐字稿內容，不要使用任何工具，以繁體中文 Markdown 輸出以下三個章節，不要輸出其他前言或結語：\n\n"
    "## 會議核心摘要\n3 至 5 點濃縮重點。\n\n"
    "## 關鍵決議事項 (Decisions)\n會議中拍板定案的結論；若無，寫「無」。\n\n"
    "## 待辦事項清單 (Action Items)\n"
    "以 Markdown 表格呈現，欄位依序為："
    "| 負責人 (Owner) | 待辦任務內容 (Task) | 預計完成期限 (Deadline) | 來源時間戳記 (Timestamp) |。\n"
    "負責人請寫逐字稿中的說話者，並依上下文在括號內推論其姓名或角色；"
    "期限未提及時寫「未指定」；來源時間戳記必須是逐字稿中對應段落的開始時間。\n\n"
    "=== 逐字稿開始 ===\n"
)


def _legacy_build_agy_prompt(transcript_text: str) -> str:
    """移動前的 build_agy_prompt 原始實作，作為基準。"""
    return (
        _LEGACY_SUMMARY_PREFIX
        + f"{transcript_text}\n"
        + "=== 逐字稿結束 ==="
    )


@pytest.mark.parametrize("transcript_text", [
    "單行內容",
    "**[00:00:01,000 - 00:00:02,000] [SPEAKER_00]**\n內容",
    "含有 JSON 大括號的文字 {\"key\": \"value\"}",
    "",
])
def test_summary_md_render_is_byte_identical_to_legacy(transcript_text: str):
    """summary.md 渲染結果必須與移動前的 build_agy_prompt 字節完全相同。"""
    legacy = _legacy_build_agy_prompt(transcript_text)
    rendered = render("summary.md", transcript_text=transcript_text)
    assert rendered == legacy, (
        f"字節不一致：前 100 字原版={legacy[:100]!r}，渲染={rendered[:100]!r}"
    )


# ── 所有範本檔案可被讀取 ──────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "summary.md",
    "correction_system.md",
    "correction_user.md",
    "asr_breeze.txt",
    "asr_qwen3.txt",
])
def test_load_prompt_reads_file(name: str):
    text = load_prompt(name)
    assert isinstance(text, str)
    assert len(text) > 0


def test_asr_breeze_has_vocabulary_placeholder():
    text = load_prompt("asr_breeze.txt")
    assert "{vocabulary}" in text
    # 前文延續格式：不包含祈使句動詞（請、將等）作為開頭
    assert not text.startswith("請") and not text.startswith("將")


def test_asr_qwen3_has_vocabulary_placeholder():
    text = load_prompt("asr_qwen3.txt")
    assert "{vocabulary}" in text


def test_correction_system_has_anti_hallucination_rule():
    text = load_prompt("correction_system.md")
    assert "幻覺" in text or "hallucination" in text.lower() or "嚴格防範" in text


def test_correction_user_has_required_placeholders():
    text = load_prompt("correction_user.md")
    assert "{candidate_glossary}" in text
    assert "{engine_drafts}" in text


# ── render() 嚴格報錯 ─────────────────────────────────────────────────────

def test_render_raises_on_missing_placeholder():
    with pytest.raises(KeyError, match="缺少必要替換值"):
        render("summary.md")  # 缺少 transcript_text


def test_render_raises_on_extra_placeholder():
    with pytest.raises(KeyError, match="未定義的替換值"):
        render("summary.md", transcript_text="x", extra_key="y")


def test_render_asr_breeze():
    result = render("asr_breeze.txt", vocabulary="資安署、數發部、GCB")
    assert "資安署、數發部、GCB" in result
    assert "{vocabulary}" not in result


def test_render_asr_qwen3():
    result = render("asr_qwen3.txt", vocabulary="CoWoS、矽光子")
    assert "CoWoS、矽光子" in result
    assert "{vocabulary}" not in result


def test_render_does_not_treat_json_braces_as_placeholders():
    """correction_system.md 內的 JSON 大括號不應被 render 誤判為佔位符。"""
    # correction_system.md 沒有 {placeholder}，呼叫 render() 不傳任何值應成功
    text = render("correction_system.md")
    assert len(text) > 0


def test_render_value_containing_braces_is_inserted_literally():
    """替換值本身含有大括號時，結果應逐字插入，不再做二次替換。"""
    value_with_braces = '{"key": "val"}'
    result = render("summary.md", transcript_text=value_with_braces)
    assert value_with_braces in result
