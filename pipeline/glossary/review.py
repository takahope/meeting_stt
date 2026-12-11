"""待審別名審查檔（ticket 22）。

``meeting learn --reference`` 學完後，把待審別名寫成一份可勾選的 Markdown，
每筆附上誤聽在原始轉錄中前後 10 秒的內容，以及正確稿（SRT）同一時段的內容，
讓審查者依上下文判斷；勾選後以 ``meeting glossary apply-review`` 套用。

審查檔含會議內容，只寫在本機（``*_alias_review.md`` 已列入 .gitignore），
絕不寫入共用詞庫或 JSON 報告。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pipeline.models import format_srt_timestamp

if TYPE_CHECKING:
    from pipeline.raw_asr import RawAsr, RawSegment

_REASON_ORDER = [
    "not_enough_observations",
    "in_reference",
    "common_word",
    "too_short",
    "dict_unavailable",
]
_REASON_LABEL = {
    "not_enough_observations": "只有一個引擎聽錯（多半是真的誤聽，請依上下文確認）",
    "in_reference": "這個寫法在正確稿裡也被正常使用（替換可能誤改）",
    "common_word": "這個寫法是常見詞（替換可能誤改）",
    "too_short": "兩個字以下（容易誤改其他詞）",
    "dict_unavailable": "常見詞詞典無法使用，未自動判斷",
}
_CHECK_MARKS = {"x", "X", "Ｘ", "ｘ", "✓", "✔", "v", "V"}
_LINE_RE = re.compile(r"^- \[([^\]]*)\]\s*(?:\d+\.\s*)?(\S+?)\s*→\s*([^\s（(]+)")
_SRT_TIME_RE = re.compile(
    r"(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})"
)


@dataclass(frozen=True)
class Occurrence:
    """別名在某引擎原始轉錄中的一處出現。"""

    engine: str
    time: float  # 錄音絕對秒數


def _keep(ch: str) -> bool:
    return ch.isalnum()


def _norm(text: str) -> str:
    return "".join(c for c in text.lower() if _keep(c))


def _char_times(seg: "RawSegment", engine: str) -> tuple[str, list[float]]:
    """回傳（正規化字元序列, 每字絕對時間）。有 words 用 word 起點，否則按比例。"""
    r = seg.results[engine]
    text = _norm(r.text or "")
    if r.words:
        # words 保留引擎原始字形（ticket 20 只轉 text）→ 比對前同樣轉繁
        from pipeline.text import to_traditional_chars  # noqa: PLC0415

        times: list[float] = []
        for w in r.words:
            times.extend([seg.start + w.start] * len(_norm(to_traditional_chars(w.word))))
        if len(times) == len(text):
            return text, times
    n = max(len(text), 1)
    dur = seg.end - seg.start
    return text, [seg.start + dur * i / n for i in range(len(text))]


def find_occurrences(
    raw_asr: "RawAsr", alias: str, *, max_per_alias: int = 3
) -> list[Occurrence]:
    """在各引擎原始轉錄中找別名（略過標點空白、可跨段落），最多回傳 ``max_per_alias`` 處。"""
    target = _norm(alias)
    found: list[Occurrence] = []
    if not target:
        return found
    engines: list[str] = []
    for seg in raw_asr.segments:
        for e in seg.results:
            if e not in engines:
                engines.append(e)
    for engine in engines:
        chars: list[str] = []
        times: list[float] = []
        for seg in raw_asr.segments:
            r = seg.results.get(engine)
            if r is None or not r.text:
                continue
            c, t = _char_times(seg, engine)
            chars.append(c)
            times.extend(t)
        joined = "".join(chars)
        pos = joined.find(target)
        while pos != -1:
            found.append(Occurrence(engine, times[pos]))
            if len(found) >= max_per_alias:
                return found
            pos = joined.find(target, pos + len(target))
    return found


def engine_context(
    raw_asr: "RawAsr", engine: str, t: float, alias: str, *, window: float = 10.0
) -> str:
    """取同一引擎在 ``[t-window, t+window]`` 內的原始文字，別名以 ``**…**`` 標示。"""
    lo, hi = t - window, t + window
    parts: list[str] = []
    for seg in raw_asr.segments:
        r = seg.results.get(engine)
        if r is None or not r.text or seg.end < lo or seg.start > hi:
            continue
        # 一律取 text（words 可能漏字、且保留簡體），按比例切出時間窗
        text = r.text
        n = len(text)
        dur = (seg.end - seg.start) or 1.0
        lo_i = max(0, int((lo - seg.start) / dur * n))
        hi_i = min(n, int((hi - seg.start) / dur * n) + 1)
        parts.append(text[lo_i:hi_i])
    ctx = "".join(parts).strip()
    return ctx.replace(alias, f"**{alias}**") if alias else ctx


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    """解析 SRT，回傳 (start, end, text) 清單；不是 SRT 時回傳空清單。"""
    cues: list[tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [ln for ln in block.strip().split("\n") if ln.strip()]
        for i, ln in enumerate(lines):
            m = _SRT_TIME_RE.search(ln)
            if m:
                g = [int(x) for x in m.groups()]
                start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                cues.append((start, end, "".join(lines[i + 1:])))
                break
    return cues


def gold_context(
    gold_text: str,
    t: float,
    *,
    window: float = 10.0,
    hint: str | None = None,
    search: float = 180.0,
) -> str | None:
    """正確稿是 SRT 時回傳對應時段的字幕；否則 None。

    有 ``hint``（引擎同段上下文）時，在 ``t ± search`` 秒內找文字最像的
    ``2 * window`` 秒字幕區段——正確稿時間軸常與錄音有偏移，只看時間會對錯段。
    """
    cues = parse_srt(gold_text)
    if not cues:
        return None

    def _window_at(center: float) -> str:
        lo, hi = center - window, center + window
        return "".join(txt for s, e, txt in cues if e >= lo and s <= hi).strip()

    if not hint:
        return _window_at(t)
    from difflib import SequenceMatcher  # noqa: PLC0415

    hint_n = _norm(hint)
    best_center, best_score = t, -1.0
    for s, e, _ in cues:
        center = (s + e) / 2
        if abs(center - t) > search:
            continue
        cand = _norm(_window_at(center))
        if not cand:
            continue
        sm = SequenceMatcher(None, hint_n, cand, autojunk=False)
        score = sum(b.size for b in sm.get_matching_blocks()) / max(len(hint_n), 1)
        if score > best_score:
            best_center, best_score = center, score
    return _window_at(best_center)


def _ts(seconds: float) -> str:
    return format_srt_timestamp(max(seconds, 0.0)).split(",")[0]


def render_review(
    pending: list[Any],
    raw_asr: "RawAsr",
    gold_text: str,
    *,
    window: float = 10.0,
    max_per_alias: int = 3,
) -> str:
    """產生可勾選的審查 Markdown（依原因分組，每筆附上下文）。"""
    has_srt = bool(parse_srt(gold_text))
    lines = [
        "# 待審別名",
        "",
        "勾選 `[x]` 代表確認為已驗證別名；可以改寫箭頭右側的詞條。",
        "完成後執行：`meeting glossary --url <詞庫> --domain <領域> apply-review <本檔>`",
        f"每筆附原始轉錄前後 {int(window)} 秒的內容"
        + ("與正確稿同時段內容。" if has_srt else "（正確稿無時間軸，不附正確稿內容）。"),
        "",
    ]
    order = {r: i for i, r in enumerate(_REASON_ORDER)}
    groups: dict[str, list[Any]] = {}
    for p in pending:
        groups.setdefault(p.reason, []).append(p)
    for reason in sorted(groups, key=lambda r: order.get(r, len(order))):
        lines += [f"## {_REASON_LABEL.get(reason, reason)}", ""]
        for p in groups[reason]:
            occ = find_occurrences(raw_asr, p.alias_text, max_per_alias=max_per_alias)
            engines = "、".join(sorted({o.engine for o in occ})) or "—"
            lines.append(f"- [ ] {p.alias_text} → {p.canonical_term}　（{reason}；{engines}）")
            if not occ:
                lines.append("  - （原始轉錄中找不到這個片段）")
            for o in occ:
                ctx = engine_context(raw_asr, o.engine, o.time, p.alias_text, window=window)
                lines.append(f"  - {_ts(o.time)} {o.engine}：{ctx}")
                if has_srt:
                    g = gold_context(gold_text, o.time, window=window, hint=ctx.replace('**', ''))
                    lines.append(f"  - {_ts(o.time)} 正確稿：{g or '（此時段無字幕）'}")
            lines.append("")
    return "\n".join(lines)


def parse_review(text: str) -> list[tuple[str, str]]:
    """讀出勾選的 (別名, 詞條)。接受 ``[x]``、``[ X]``、``[Ｘ ]``、``[✓]`` 等寫法。"""
    picked: list[tuple[str, str]] = []
    for ln in text.splitlines():
        m = _LINE_RE.match(ln)
        if m and m.group(1).strip() in _CHECK_MARKS:
            picked.append((m.group(2), m.group(3)))
    return picked
