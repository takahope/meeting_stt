"""計時投影（Timing Projection）：把融合文字對齊回 Timing Engine 的單字時間戳記。

spec §6：
- 兩側先 OpenCC 正規化、去標點，以 `difflib.SequenceMatcher` 做字元級對齊。
- 相同或替換的字元繼承對應 Word 的時間；插入的字元線性內插。
- Timing Engine 失敗或無單字時間時，退回依 Text Unit 數在 Segment 起訖之間比例分配。

## 標點附加規則

標點符號（非 CJK、非英數的字元）附加到其前一個 Word；若位於文字開頭則附加到後一個 Word。
這與 `aligner.py` 和 `exporters.py` 的現有期望一致：每個 WordToken 可含尾端標點，
`join_word_tokens` 和 `split_two_lines` 透過 `compute_text_units`（標點不計）正確處理。

## 零長度 Word

當插入字元位於 Segment 起訖邊界或兩個相鄰時間點相同時，可能產生 start == end 的 Word。
這種情況不可避免（例如 Timing Engine 精度僅 80 ms 時多字可能同時間），故允許，但應盡量避免。

## 對齊比率門檻

預設 `ALIGNMENT_RATIO_THRESHOLD = 0.3`。
低於此值時整段退回比例分配，原因：
- Timing Engine（尤其 Cohere）使用簡體中文，OpenCC 轉換後若術語差異太大，
  SequenceMatcher 比率可能極低，強行對齊的時間戳記反而不可信。
- 0.3 對應「至少三成的字元可信賴地對齊」，是保守但合理的下限。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

from opencc import OpenCC

from pipeline.models import AlignedWord, WordToken
from pipeline.raw_asr import RawAsr, RawWordResult
from pipeline.text import _CJK_RE, compute_text_units

# ── 常數 ──────────────────────────────────────────────────────────────────────

#: 對齊比率低於此值時退回比例分配（見模組 docstring）。
ALIGNMENT_RATIO_THRESHOLD: float = 0.3

#: OpenCC 轉換器（簡體 → 繁體台灣用字）。
_TO_TRADITIONAL = OpenCC("s2tw")  # 只轉字形，與 raw_asr 讀入一致（ticket 20）

#: 標點符號判斷（非 CJK、非英數、非空白）。
_PUNCT_RE = re.compile(r"[^\w\s一-鿿㐀-䶿豈-﫿぀-ゟ゠-ヿㇰ-ㇿ]")

#: 英文單字邊界（用於確認英文整詞）。
_ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


# ── 回傳型別 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class TimingProjection:
    """計時投影結果。

    Attributes:
        words:  已對齊的 WordToken 清單，可直接交給 `aligner.chunk_subtitles`。
        method: ``"aligned"`` 表示用 SequenceMatcher 對齊成功；
                ``"proportional"`` 表示退回比例分配。
        ratio:  SequenceMatcher 對齊比率（退回時為 0.0）。
    """

    words: list[WordToken]
    method: str  # "aligned" | "proportional"
    ratio: float


# ── 內部工具 ──────────────────────────────────────────────────────────────────


def _normalise_for_align(text: str) -> str:
    """正規化文字以供對齊：OpenCC 轉繁、去標點與空白、casefold。

    Returns:
        去標點、去空白、casefold 後的字元序列（字串）。
    """
    converted = _TO_TRADITIONAL.convert(text)
    # 去除標點與空白，僅保留 CJK、英數
    result = []
    for ch in converted:
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        # 保留字母（L*）、數字（N*）、及 CJK
        if cat.startswith(("L", "N")) or _CJK_RE.match(ch):
            result.append(ch.casefold())
    return "".join(result)


def _expand_words_to_chars(
    words: list[RawWordResult],
) -> list[tuple[str, float, float]]:
    """將多字元 Word 展開為逐字元 ``(char, start, end)`` 清單。

    多字元 Word 的時間跨度平均分配給每個字元。
    英文字母（ASCII 英數）也逐字元展開，以便與融合文字字元級對齊。

    Returns:
        ``(char, start, end)`` tuple 清單。
    """
    result: list[tuple[str, float, float]] = []
    for w in words:
        chars = list(w.word)
        if not chars:
            continue
        n = len(chars)
        span = w.end - w.start
        for i, ch in enumerate(chars):
            ch_start = w.start + span * i / n
            ch_end = w.start + span * (i + 1) / n
            result.append((ch, ch_start, ch_end))
    return result


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


# ── 主要函式 ──────────────────────────────────────────────────────────────────


def project_timing(
    fused_text: str,
    timing_words: list[WordToken] | None,
    segment_start: float,
    segment_end: float,
    language: str | None = None,
) -> TimingProjection:
    """把融合文字對齊回 Timing Engine 的單字時間，產出 WordToken 清單。

    輸出的 Word 遵循 repo 慣例：
    - 一個 CJK 字元一個 Word。
    - 一個完整英文單字一個 Word（連續 ASCII 英數視為一個詞）。
    - 標點符號附加到前一個 Word（若在文字開頭則附加到後一個 Word）。

    對齊流程：
    1. 把 `timing_words` 展開為逐字元 ``(char, start, end)``，並以
       `_normalise_for_align` 建立正規化序列。
    2. 把 `fused_text` 以 `_normalise_for_align` 建立正規化序列。
    3. `difflib.SequenceMatcher` 比對兩個正規化序列（字元串）。
    4. equal/replace 操作：融合文字字元繼承 Timing Engine 字元的時間。
       insert 操作：在前後已知時間點之間線性內插。
       delete 操作：Timing Engine 字元被丟棄。
    5. 若對齊比率低於 `ALIGNMENT_RATIO_THRESHOLD`，退回比例分配。

    保證（由測試驗證）：
    - 每個 Word 的 start ≤ end。
    - starts 非遞減。
    - 所有時間在 [segment_start, segment_end] 內。

    Args:
        fused_text:     融合後的 Segment 文字。
        timing_words:   Timing Engine 的 WordToken 清單（None 或空清單時退回）。
        segment_start:  Segment 起始時間（秒）。
        segment_end:    Segment 結束時間（秒）。
        language:       語言代碼（供未來擴充；目前不影響邏輯）。

    Returns:
        `TimingProjection`，含 words、method、ratio。
    """
    seg_dur = max(0.0, segment_end - segment_start)

    # ── 退回條件判斷 ──────────────────────────────────────────────────────────
    if not fused_text.strip():
        return TimingProjection(words=[], method="proportional", ratio=0.0)

    if not timing_words:
        return _proportional_projection(fused_text, segment_start, segment_end)

    # ── 展開 Timing Engine Words → 逐字元 ────────────────────────────────────
    # 先把 WordToken 轉成 RawWordResult 以便統一處理
    raw_words = [RawWordResult(word=w.word, start=w.start, end=w.end) for w in timing_words]
    timing_chars = _expand_words_to_chars(raw_words)  # [(char, start, end), ...]

    # 建立正規化序列（用於 SequenceMatcher）
    norm_timing = _normalise_for_align("".join(c for c, _, _ in timing_chars))
    norm_fused = _normalise_for_align(fused_text)

    if not norm_timing or not norm_fused:
        return _proportional_projection(fused_text, segment_start, segment_end)

    # ── SequenceMatcher 對齊 ──────────────────────────────────────────────────
    matcher = difflib.SequenceMatcher(None, norm_timing, norm_fused, autojunk=False)
    ratio = matcher.ratio()

    if ratio < ALIGNMENT_RATIO_THRESHOLD:
        proj = _proportional_projection(fused_text, segment_start, segment_end)
        return TimingProjection(words=proj.words, method="proportional", ratio=ratio)

    # ── 為融合文字每個正規化字元建立時間 ────────────────────────────────────
    # fused_norm_char_times[i] = (start, end) 或 None（待內插）
    fused_norm_len = len(norm_fused)
    char_times: list[tuple[float, float] | None] = [None] * fused_norm_len

    # timing_chars 以正規化對齊——但 timing_chars 長度不一定等於 norm_timing 長度
    # 因為 _normalise_for_align 有去標點/空白，要建立 norm_timing 位置 → timing_chars 位置的映射
    timing_norm_to_raw: list[int] = []
    _norm_map_tmp = ""
    for i, (ch, _s, _e) in enumerate(timing_chars):
        norm_ch = _normalise_for_align(ch)
        if norm_ch:
            timing_norm_to_raw.append(i)
            _norm_map_tmp += norm_ch  # 應等於 norm_timing

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("equal", "replace"):
            # i1..i2 of norm_timing → j1..j2 of norm_fused
            # 把時間跨度從 timing 側均分到 fused 側
            t_indices = timing_norm_to_raw[i1:i2]
            if t_indices:
                block_start = timing_chars[t_indices[0]][1]
                block_end = timing_chars[t_indices[-1]][2]
            else:
                block_start = block_end = segment_start
            n_fused = j2 - j1
            for k, fj in enumerate(range(j1, j2)):
                frac_s = k / n_fused
                frac_e = (k + 1) / n_fused
                char_times[fj] = (
                    block_start + (block_end - block_start) * frac_s,
                    block_start + (block_end - block_start) * frac_e,
                )
        # insert (tag == "insert"): j1..j2 chars in fused have no timing → 後面內插
        # delete (tag == "delete"): timing chars dropped, nothing to do

    # ── 線性內插 None 位置 ────────────────────────────────────────────────────
    # 找出所有已知時間點的位置，對中間的 None 做線性內插
    known: list[tuple[int, float, float]] = [
        (i, t[0], t[1]) for i, t in enumerate(char_times) if t is not None
    ]

    for i in range(fused_norm_len):
        if char_times[i] is not None:
            continue
        # 找左右鄰居
        left = None
        right = None
        for ki, ks, ke in known:
            if ki < i:
                left = (ki, ks, ke)
            elif ki > i and right is None:
                right = (ki, ks, ke)
                break
        if left is None and right is None:
            char_times[i] = (segment_start, segment_end)
        elif left is None:
            # 位於起始邊界之前
            ri, rs, re_ = right  # type: ignore[misc]
            char_times[i] = (segment_start, segment_start)
        elif right is None:
            # 位於結束邊界之後
            li, ls, le = left  # type: ignore[misc]
            char_times[i] = (segment_end, segment_end)
        else:
            li, ls, le = left  # type: ignore[misc]
            ri, rs, re_ = right  # type: ignore[misc]
            # 在 [le, rs] 之間線性內插（以索引位置插值）
            span_i = ri - li
            if span_i <= 0:
                char_times[i] = (le, le)
            else:
                frac = (i - li) / span_i
                t_pt = le + (rs - le) * frac
                char_times[i] = (t_pt, t_pt)

    # 保證時間 clamped 在 segment 範圍內
    clamped: list[tuple[float, float]] = [
        (
            _clamp(t[0], segment_start, segment_end),  # type: ignore[index]
            _clamp(t[1], segment_start, segment_end),  # type: ignore[index]
        )
        for t in char_times
    ]

    # ── 重建：fused_text 中的字元 → WordToken ────────────────────────────────
    # norm_fused 和 fused_text 長度不同（後者含標點/空白）
    # 建立 fused_text 字元 → norm_fused 位置的映射
    fused_to_norm: list[int | None] = []
    norm_idx = 0
    for ch in fused_text:
        norm_ch = _normalise_for_align(ch)
        if norm_ch and norm_idx < fused_norm_len:
            fused_to_norm.append(norm_idx)
            norm_idx += 1
        else:
            fused_to_norm.append(None)  # 標點或空白

    words = _build_word_tokens(fused_text, fused_to_norm, clamped, segment_start, segment_end)
    words = _enforce_monotonic(words, segment_start, segment_end)

    return TimingProjection(words=words, method="aligned", ratio=ratio)


def _proportional_projection(
    fused_text: str,
    segment_start: float,
    segment_end: float,
) -> TimingProjection:
    """依 Text Unit 數在 Segment 起訖之間比例分配時間。

    Args:
        fused_text:    融合後的文字。
        segment_start: Segment 起始時間（秒）。
        segment_end:   Segment 結束時間（秒）。

    Returns:
        `TimingProjection`，method 為 ``"proportional"``，ratio 為 0.0。
    """
    raw_tokens = _split_into_raw_tokens(fused_text)
    if not raw_tokens:
        return TimingProjection(words=[], method="proportional", ratio=0.0)

    units_list = [compute_text_units(tok) for tok in raw_tokens]
    total_units = sum(units_list) or 1.0
    duration = max(0.0, segment_end - segment_start)

    words: list[WordToken] = []
    elapsed = 0.0
    for tok, units in zip(raw_tokens, units_list):
        frac = units / total_units
        t_start = segment_start + elapsed * duration / total_units
        elapsed += units
        t_end = segment_start + elapsed * duration / total_units
        words.append(WordToken(word=tok, start=t_start, end=t_end))

    return TimingProjection(words=words, method="proportional", ratio=0.0)


def _split_into_raw_tokens(text: str) -> list[str]:
    """把文字拆成 WordToken 慣用的最小單位：一個 CJK 字元或一個英文單字，標點附加到前一個。

    這與 `asr.extract_words` 的輸出格式一致：
    - CJK 字元各自一個 token（含字面標點附後）。
    - 英文連續英數視為一個完整單字。
    - 非 CJK 非英數的標點附加到前一個 token。

    Returns:
        token 字串清單。
    """
    tokens: list[str] = []
    pending_prefix = ""  # 文字開頭、尚無前一個 token 可附加的標點
    i = 0
    text_stripped = text.strip()
    n = len(text_stripped)

    while i < n:
        ch = text_stripped[i]
        if _CJK_RE.match(ch):
            # CJK 字元：自成一個 token，收集緊接的標點
            tok = ch
            i += 1
            while i < n and _PUNCT_RE.match(text_stripped[i]) and not text_stripped[i].isspace():
                tok += text_stripped[i]
                i += 1
            tokens.append(tok)
        elif _ASCII_ALNUM_RE.match(ch):
            # 英文單字
            tok = ""
            while i < n and (text_stripped[i].isascii() and (text_stripped[i].isalnum() or text_stripped[i] in "'-")):
                tok += text_stripped[i]
                i += 1
            # 收集緊接的標點
            while i < n and _PUNCT_RE.match(text_stripped[i]) and not text_stripped[i].isspace():
                tok += text_stripped[i]
                i += 1
            tokens.append(tok)
        elif ch.isspace():
            i += 1
        else:
            # 非 CJK、非英文的標點：附加到前一個 token；在開頭時暫存，附加到下一個 token
            if tokens:
                tokens[-1] += ch
            else:
                pending_prefix += ch
            i += 1
        if pending_prefix and tokens:
            tokens[0] = pending_prefix + tokens[0]
            pending_prefix = ""

    if pending_prefix:  # 全為標點（例如單獨的 "[?]"）
        tokens.append(pending_prefix)
    return tokens


def _build_word_tokens(
    fused_text: str,
    fused_to_norm: list[int | None],
    clamped: list[tuple[float, float]],
    segment_start: float,
    segment_end: float,
) -> list[WordToken]:
    """從 fused_text 與逐字元時間建立 WordToken 清單。

    邏輯：依照 `_split_into_raw_tokens` 的分詞規則，把每個 token 的時間
    取其覆蓋字元範圍的 start..end。
    """
    # 先建立 fused_text 每個位置的時間
    char_time_map: list[tuple[float, float]] = []
    for i, ch in enumerate(fused_text):
        norm_i = fused_to_norm[i]
        if norm_i is not None and norm_i < len(clamped):
            char_time_map.append(clamped[norm_i])
        else:
            # 標點：用前一個字元的結束時間
            if char_time_map:
                prev_end = char_time_map[-1][1]
                char_time_map.append((prev_end, prev_end))
            else:
                char_time_map.append((segment_start, segment_start))

    # 使用 _split_into_raw_tokens 決定 token 邊界，並對應字元位置取時間
    tokens = _split_into_raw_tokens(fused_text)
    if not tokens:
        return []

    # 為每個 token 在原始 fused_text 中找對應的起訖字元位置
    words: list[WordToken] = []
    text_stripped = fused_text.strip()
    pos = 0  # fused_text 中的當前位置（去空白後）
    # 重新對齊 char_time_map 到 text_stripped
    # 由於 fused_text.strip() 可能縮短，重新建立 stripped 的 char_time_map
    stripped_offset = len(fused_text) - len(fused_text.lstrip())
    stripped_char_times = char_time_map[stripped_offset: stripped_offset + len(text_stripped)]
    if len(stripped_char_times) < len(text_stripped):
        # padding 不足時補最後一個時間
        last = stripped_char_times[-1] if stripped_char_times else (segment_start, segment_end)
        while len(stripped_char_times) < len(text_stripped):
            stripped_char_times.append(last)

    for tok in tokens:
        # 在 text_stripped[pos:] 中找到此 token 的起始位置
        idx = text_stripped.find(tok, pos)
        if idx == -1:
            # fallback：用目前 pos
            idx = pos

        # token 覆蓋 text_stripped[idx:idx+len(tok)]
        tok_len = len(tok)
        relevant = stripped_char_times[idx: idx + tok_len]
        if relevant:
            tok_start = relevant[0][0]
            tok_end = relevant[-1][1]
        else:
            tok_start = tok_end = (stripped_char_times[idx - 1][1] if idx > 0 else segment_start)

        words.append(WordToken(word=tok, start=tok_start, end=max(tok_start, tok_end)))
        pos = idx + tok_len

    return words


def _enforce_monotonic(
    words: list[WordToken],
    segment_start: float,
    segment_end: float,
) -> list[WordToken]:
    """確保 WordToken 清單時間單調不減且 start ≤ end、在 Segment 範圍內。

    修正方式：若 word.start < prev_end，將 word.start 拉高到 prev_end；
    若 word.end < word.start，將 word.end 拉高到 word.start。
    """
    result: list[WordToken] = []
    prev_end = segment_start
    for w in words:
        new_start = _clamp(max(w.start, prev_end), segment_start, segment_end)
        new_end = _clamp(max(w.end, new_start), segment_start, segment_end)
        result.append(WordToken(word=w.word, start=new_start, end=new_end))
        prev_end = new_end
    return result


# ── 從 RawAsr 建立 AlignedWord 清單 ──────────────────────────────────────────


def project_raw_asr(
    raw_asr: RawAsr,
    timing_engine: str,
    fused_texts: dict[int, str],
) -> list[AlignedWord]:
    """同 `project_raw_asr_with_report`，只回傳 AlignedWord 清單。"""
    words, _ = project_raw_asr_with_report(raw_asr, timing_engine, fused_texts)
    return words


@dataclass(frozen=True, slots=True)
class SegmentTimingReport:
    """單一 Segment 的計時投影方式，供引擎比對報告標記退回情形。"""

    segment_id: int
    method: str  # "aligned" | "proportional"
    ratio: float


def project_raw_asr_with_report(
    raw_asr: RawAsr,
    timing_engine: str,
    fused_texts: dict[int, str],
) -> tuple[list[AlignedWord], list[SegmentTimingReport]]:
    """從 RawAsr 與融合文字字典建立全部 AlignedWord，直接交給 `aligner.chunk_subtitles`。

    對每個 Segment 呼叫 `project_timing`，把結果的 WordToken 加上 Segment 的 Speaker Label。

    Args:
        raw_asr:       完整的 raw_asr.json 資料。
        timing_engine: Timing Engine 的名稱（應存在於每個 Segment 的 results 中）。
        fused_texts:   ``{segment_id: fused_text}`` 字典；缺少的 Segment 跳過。

    Returns:
        按時間排序的 AlignedWord 清單。
    """
    aligned: list[AlignedWord] = []
    reports: list[SegmentTimingReport] = []

    for seg in raw_asr.segments:
        fused_text = fused_texts.get(seg.segment_id)
        if not fused_text:
            continue

        # 取得 Timing Engine 的 Word 清單
        timing_words: list[WordToken] | None = None
        engine_result = seg.results.get(timing_engine)
        if engine_result and engine_result.words:
            timing_words = [
                WordToken(word=w.word, start=w.start, end=w.end)
                for w in engine_result.words
            ]

        projection = project_timing(
            fused_text=fused_text,
            timing_words=timing_words,
            segment_start=seg.start,
            segment_end=seg.end,
            language=raw_asr.language,
        )
        reports.append(
            SegmentTimingReport(seg.segment_id, projection.method, projection.ratio)
        )

        for w in projection.words:
            aligned.append(
                AlignedWord(
                    word=w.word,
                    start=w.start,
                    end=w.end,
                    speaker=seg.speaker,
                )
            )

    # 按時間排序（通常已有序，但防禦性排序）
    aligned.sort(key=lambda w: (w.start, w.end))
    return aligned, reports
