"""
文字正規化模組（Ticket 17）。

``normalize_for_compare`` 供量測（``pipeline.eval``）與 Ticket 18 diff 共用：
去除說話者標籤、時間戳記、SRT 控制行；OpenCC 繁化；全形英數轉半形；
最後去掉所有標點與空白，使純字元串可用於 CER 計算。
"""
from __future__ import annotations

import re
import unicodedata

from pipeline.glossary.learn import _PARAGRAPH_HEADER_RE

# ── SRT 控制行 ────────────────────────────────────────────────────────────

# SRT 序號行（獨立一行純數字）
_SRT_INDEX_RE = re.compile(r"^\d+$")

# SRT 時間行：00:00:00,000 --> 00:00:01,234
_SRT_TIME_RE = re.compile(
    r"^\d{2}:\d{2}:\d{2}[,\.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,\.]\d{3}"
)

# 行首說話者標籤，例如：[SPEAKER_00] 或 王經理：或 王經理:
_INLINE_SPEAKER_RE = re.compile(
    r"^\[SPEAKER_\w+\]\s*|^[一-鿿A-Za-z0-9_]{1,6}[：:]\s*"
)

# HTML 注釋（<!-- ... -->，可跨行；此處僅處理單行版本）
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def normalize_for_compare(text: str) -> str:
    """正規化文字以供 CER 與命中率量測。

    處理順序：
    1. 去除 HTML 注釋（``<!-- ... -->``）。
    2. 逐行去除：
       - 逐字稿段落標題（``**[HH:MM:SS,mmm - HH:MM:SS,mmm] [名稱]**``）。
       - SRT 序號行（獨立數字行）。
       - SRT 時間行（``00:00:00,000 --> 00:00:01,234``）。
       - 行首說話者標籤（``[SPEAKER_00]`` / ``王經理：``）。
    3. OpenCC s2tw 繁化，只轉字形不換詞（lazy import，套件不存在時跳過）。
    4. 全形英數 → 半形（NFKC 僅套用在 Cc/Nd/Letter ASCII 範圍字元），
       英文轉小寫。
    5. 去除所有 Unicode 標點（P*）、符號（S*）與空白字元。

    此函式對 ~30 k 字元的 gold 文字亦適用；正規化後純字元串的長度即為
    CER 分母的 ``len(gold)``。

    注意：CER 採用 ``difflib.SequenceMatcher`` 近似值（非嚴格 Levenshtein），
    詳見 ``pipeline.eval.compute_cer_approx`` 的 docstring。

    Args:
        text: 任意逐字稿、SRT 或純文字。

    Returns:
        去除標點與空白後的純字元串（供 CER 計算）。
    """
    # 步驟 1：去除 HTML 注釋
    text = _HTML_COMMENT_RE.sub("", text)

    # 步驟 2：逐行過濾控制行，去除說話者標籤
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        # 段落標題
        if _PARAGRAPH_HEADER_RE.match(stripped):
            continue
        # SRT 序號行
        if _SRT_INDEX_RE.match(stripped):
            continue
        # SRT 時間行
        if _SRT_TIME_RE.match(stripped):
            continue
        # 移除行首說話者標籤
        stripped = _INLINE_SPEAKER_RE.sub("", stripped)
        if stripped:
            lines.append(stripped)

    joined = " ".join(lines)

    # 步驟 3：OpenCC 繁化（s2tw）
    try:
        import opencc  # type: ignore[import]  # noqa: PLC0415
        joined = opencc.OpenCC("s2tw").convert(joined)  # 只轉字形不換詞（ticket 20）
    except Exception:
        pass  # 套件不存在時跳過

    # 步驟 4：全形英數 → 半形（NFKC），英文轉小寫
    # 策略：NFKC 正規化整串，再逐字恢復「非 ASCII 英數」以外字元的原始形式
    # 實作：直接對每個字元判斷 ASCII 英數後做 NFKC 再小寫
    result_chars: list[str] = []
    for ch in joined:
        cp = ord(ch)
        # 全形英數範圍（Ａ–Ｚ, ａ–ｚ, ０–９）
        if 0xFF01 <= cp <= 0xFF5E:
            half = chr(cp - 0xFEE0)
            result_chars.append(half.lower() if half.isalpha() else half)
        elif ch.isascii() and ch.isalpha():
            result_chars.append(ch.lower())
        else:
            result_chars.append(ch)
    joined = "".join(result_chars)

    # 步驟 5：去除所有標點（P*）、符號（S*）與空白
    out_chars: list[str] = []
    for ch in joined:
        cat = unicodedata.category(ch)
        if cat[0] in ("P", "S") or ch.isspace():
            continue
        out_chars.append(ch)

    return "".join(out_chars)
