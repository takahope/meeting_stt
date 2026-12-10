"""
拼音工具模組。

提供將中文文字轉換為無調號連續拼音的函式，供詞庫音韻檢索使用。
英文字母與數字保留原樣（小寫）。

未來擴充接縫（Ticket 09）：
  - 英文字母發音映射（A→ei, B→bi, C→xi … V→wei, W→dabulyu）
  - 英文縮寫整體音譯（CoWoS→kouwosi）
  目前先佔位，僅做 ASCII 直通。
"""

from __future__ import annotations

import re


def to_pinyin(text: str) -> str:
    """將文字轉換為無調號連續小寫拼音字串。

    中文字元以 pypinyin 轉換，ASCII 字母與數字直接小寫保留，
    其餘字元（標點、空白）略去。

    Args:
        text: 輸入字串（可混合中英文）

    Returns:
        無調號連續拼音，例如 "資安署" → "zianshv"，
        "GCB" → "gcb"，"資安 GCB" → "ziangcb"。
    """
    try:
        from pypinyin import lazy_pinyin, Style
    except ImportError as exc:
        raise ImportError("pypinyin 未安裝，請執行 pip install pypinyin") from exc

    result_parts: list[str] = []
    for char in text:
        if char.isascii():
            if char.isalnum():
                # ASCII 英數直接小寫保留（Ticket 09 將在此加英文音譯映射）
                result_parts.append(char.lower())
            # 標點與空白略去
        else:
            # 非 ASCII 字元以 pypinyin 轉換；若無拼音（標點等）則略去
            py = lazy_pinyin(char, style=Style.NORMAL)
            if py and py[0] != char:
                # pypinyin 回傳非原字元，表示成功轉換（中文字）
                result_parts.append(py[0])
            # 否則略去（全形標點、符號等）

    return "".join(result_parts)


# ── Ticket 09 佔位接縫 ────────────────────────────────────────────────────
# 英文字母發音映射表（待 Ticket 09 實作，目前為 None 表示未啟用）
_LETTER_PINYIN_MAP: dict[str, str] | None = None


def _apply_letter_map(letter: str) -> str:
    """將單一英文字母轉為中文近似拼音（Ticket 09 實作後啟用）。"""
    if _LETTER_PINYIN_MAP and letter.upper() in _LETTER_PINYIN_MAP:
        return _LETTER_PINYIN_MAP[letter.upper()]
    return letter.lower()
