"""引擎比對報告產生器（Ticket 13）。

依資料計算，確定性輸出（相同輸入 → 位元組相同報告）。
不含任何「當下時刻」戳記，所有 key 依字典序排序。

報告內容（spec §11.3）：
- 各 Engine 成功率與耗時（秒）
- 各 Engine 被校正的字元比例（字元級編輯距離 vs 融合文字）
- 命中的詞庫詞與次數
- 軌道 A 新增的別名
- 融合批次退回（fallback）次數
- ``[?]`` 標記數量
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipeline.fusion import FusionResult
    from pipeline.glossary.writeback import TrackAReport
    from pipeline.raw_asr import RawAsr


# ── 字元級編輯距離 ────────────────────────────────────────────────────────────


def _char_edit_distance(a: str, b: str) -> int:
    """計算兩字串的字元級 Levenshtein 編輯距離。

    使用動態規劃，空間 O(min(len(a), len(b)))。
    """
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    # 確保 a 是較短的字串（節省空間）
    if len(a) > len(b):
        a, b = b, a
    la, lb = len(a), len(b)
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * lb
        for j, cb in enumerate(b, 1):
            if ca == cb:
                curr[j] = prev[j - 1]
            else:
                curr[j] = 1 + min(prev[j], curr[j - 1], prev[j - 1])
        prev = curr
    return prev[lb]


# ── 主函式 ────────────────────────────────────────────────────────────────────


def build_ensemble_report(
    raw_asr: "RawAsr",
    fusion_result: "FusionResult | None",
    track_a_report: "TrackAReport | None",
) -> str:
    """依資料計算引擎比對報告，回傳 Markdown 字串。

    Args:
        raw_asr:         多引擎轉錄結果（含各 Engine 耗時與 Segment 結果）。
        fusion_result:   LLM 融合校正結果；``None`` 表示跳過融合（``--no-correction``
                         或 local-only 無 Provider），報告仍產出但無校正欄位。
        track_a_report:  軌道 A 回寫報告；``None`` 時視為無回寫。

    Returns:
        Markdown 字串（以 ``\\n`` 結尾）。
    """
    lines: list[str] = []

    # ── 標題 ──────────────────────────────────────────────────────────────────
    lines.append("# 引擎比對報告\n")

    # ── 1. 各 Engine 成功率與耗時 ─────────────────────────────────────────────
    lines.append("## 各 Engine 統計\n")

    # 計算每個 Engine 的成功/失敗 Segment 數
    engine_ok: dict[str, int] = {}
    engine_fail: dict[str, int] = {}
    for seg in raw_asr.segments:
        for engine_name, result in seg.results.items():
            if result.error:
                engine_fail[engine_name] = engine_fail.get(engine_name, 0) + 1
            else:
                engine_ok[engine_name] = engine_ok.get(engine_name, 0) + 1

    all_engines = sorted(set(list(engine_ok) + list(engine_fail) + list(raw_asr.engines)))

    lines.append("| 設定檔／規格 | 模型 | 位置 | 成功段落 | 失敗段落 | 成功率 | 耗時（秒）|")
    lines.append("|-------------|------|------|---------|---------|--------|-----------|")
    for name in all_engines:
        ok = engine_ok.get(name, 0)
        fail = engine_fail.get(name, 0)
        total = ok + fail
        rate = f"{ok / total * 100:.1f}%" if total > 0 else "—"
        eng_info = raw_asr.engines.get(name)
        spec = (eng_info.spec or name) if eng_info else name
        model = eng_info.model if eng_info else "—"
        locality = (
            {"local": "本機", "cloud": "雲端"}.get(eng_info.locality or "", "—")
            if eng_info and eng_info.locality
            else ("雲端" if name.startswith("asr:") else "本機")
        )
        seconds = f"{eng_info.seconds:.1f}" if eng_info and eng_info.seconds is not None else "—"
        lines.append(
            f"| {spec} | {model} | {locality} | {ok} | {fail} | {rate} | {seconds} |"
        )
    lines.append("")

    # ── 2. 各 Engine 被校正的字元比例 ────────────────────────────────────────
    lines.append("## 校正字元比例（vs 融合文字）\n")

    if fusion_result is None:
        lines.append("（本次跳過 LLM 融合，無校正資料）\n")
    else:
        # 建立 segment_id → corrected_text 映射
        fused_map = fusion_result.fused_texts()

        # 建立 segment_id → {engine: text} 映射
        seg_map: dict[int, dict[str, str]] = {}
        for seg in raw_asr.segments:
            seg_map[seg.segment_id] = {}
            for engine_name, result in seg.results.items():
                if result.text:
                    seg_map[seg.segment_id][engine_name] = result.text

        # 計算各 Engine 的總字元數與總編輯距離
        engine_total_chars: dict[str, int] = {name: 0 for name in all_engines}
        engine_total_edits: dict[str, int] = {name: 0 for name in all_engines}

        for seg_id, fused_text in sorted(fused_map.items()):
            engine_texts = seg_map.get(seg_id, {})
            for engine_name in all_engines:
                engine_text = engine_texts.get(engine_name, "")
                if engine_text:
                    dist = _char_edit_distance(engine_text, fused_text)
                    engine_total_chars[engine_name] += max(len(engine_text), len(fused_text))
                    engine_total_edits[engine_name] += dist

        lines.append("| 引擎 | 總字元數 | 編輯距離 | 校正比例 |")
        lines.append("|------|---------|---------|---------|")
        for name in all_engines:
            total_chars = engine_total_chars.get(name, 0)
            total_edits = engine_total_edits.get(name, 0)
            if total_chars > 0:
                ratio = f"{total_edits / total_chars * 100:.1f}%"
            else:
                ratio = "—"
            lines.append(f"| {name} | {total_chars} | {total_edits} | {ratio} |")
        lines.append("")

    # ── 3. 命中的詞庫詞與次數 ─────────────────────────────────────────────────
    lines.append("## 命中詞庫詞\n")

    if fusion_result is None:
        lines.append("（本次跳過 LLM 融合，無命中資料）\n")
    else:
        term_hits: dict[str, int] = {}
        for seg_result in fusion_result.segment_results:
            for corr in seg_result.applied_corrections:
                term = corr.canonical_term
                term_hits[term] = term_hits.get(term, 0) + 1

        if term_hits:
            lines.append("| 標準詞 | 命中次數 |")
            lines.append("|--------|---------|")
            for term in sorted(term_hits):
                lines.append(f"| {term} | {term_hits[term]} |")
        else:
            lines.append("（本次無命中詞庫詞）")
        lines.append("")

    # ── 4. 軌道 A 新增別名 ────────────────────────────────────────────────────
    lines.append("## 軌道 A 新增別名\n")

    if track_a_report is None:
        lines.append("（本次未執行軌道 A 回寫）\n")
    elif not track_a_report.accepted:
        lines.append("（本次無新增別名）\n")
    else:
        lines.append("| 別名 | 標準詞 | 動作 | 出現次數 | 已驗證 |")
        lines.append("|------|--------|------|---------|--------|")
        for aw in sorted(track_a_report.accepted, key=lambda x: (x.canonical_term, x.alias_text)):
            verified = "是" if aw.is_verified else "否"
            lines.append(f"| {aw.alias_text} | {aw.canonical_term} | {aw.action} | {aw.occurrence_count} | {verified} |")
        lines.append("")

    # ── 5. 融合批次退回次數 ───────────────────────────────────────────────────
    lines.append("## 融合批次統計\n")

    if fusion_result is None:
        lines.append("（本次跳過 LLM 融合）\n")
    else:
        stats = fusion_result.stats
        lines.append(f"- Provider 呼叫次數：{stats.calls}")
        lines.append(f"- 重試次數：{stats.retries}")
        lines.append(f"- 退回（fallback）批次數：{stats.fallbacks}")
        lines.append(f"- 最後批次 prompt 位元組數：{stats.prompt_bytes}")
        lines.append("")

        # 退回 Segment 明細
        fallback_segs = [r for r in fusion_result.segment_results if r.method == "fallback"]
        if fallback_segs:
            lines.append("### 退回的 Segment\n")
            lines.append("| Segment ID | 退回原因 |")
            lines.append("|-----------|---------|")
            for seg_r in sorted(fallback_segs, key=lambda x: x.segment_id):
                reason = "; ".join(seg_r.warnings) if seg_r.warnings else "批次 JSON 驗證失敗"
                lines.append(f"| {seg_r.segment_id} | {reason} |")
            lines.append("")

    # ── 6. [?] 標記數量 ───────────────────────────────────────────────────────
    lines.append("## `[?]` 標記\n")

    question_mark_count = 0
    if fusion_result is not None:
        for seg_result in fusion_result.segment_results:
            question_mark_count += seg_result.corrected_text.count("[?]")

    lines.append(f"- `[?]` 標記總數：{question_mark_count}\n")

    return "\n".join(lines) + "\n"
