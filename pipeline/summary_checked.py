"""依完整發言重新檢查決議與交辦，保留可回溯的原句。"""
import json
import re

from pipeline.llm.base import ProviderError
from pipeline.prompts import render
from pipeline.summary_evidence import (
    Call, _array, _INT, _turns, _validate_quotes, _clean, _action_row,
    _same_subject, _DOUBT, _FOLLOW_UP, relative_time,
)
from pipeline.summary_review import _object, _TEXT

_ITEM = _object(kind={"type": "string", "enum": ["決議", "要求", "承諾"]},
                turn=_INT, quote=_TEXT, work=_TEXT, deadline=_TEXT,
                support_turn=_INT, support_quote=_TEXT, request_deadline=_TEXT)
_ASSESS = {"name": "assess", "schema": _object(items=_array(_ITEM))}


def assess(source: str, call: Call, *, limit: int = 4600) -> list[dict]:
    from pipeline.summary_topics import _balance_tail, _segments
    turns = _turns(source)
    rows = []
    for group in _balance_tail(list(_segments(turns, limit)), limit):
        numbered = "\n".join(line for _, line in group)
        def present(turn, quote):
            def compact(text):
                return re.sub(r"\[多人交談\]|\[笑聲\]|\s", "", text)
            return bool(compact(quote)) and any(
                turn == n and compact(quote) in compact(line.split("│", 2)[2]) for n, line in group
            )

        for item in _assess_part(numbered, call):
            if not present(item["turn"], item["quote"]):
                continue
            if not present(item["support_turn"], item["support_quote"]):
                item.update(support_turn=0, support_quote="")
            if item not in rows:
                rows.append(item)
    return rows


def _assess_part(numbered: str, call: Call) -> list[dict]:
    raw = call(render("summary_assess.md", turns=numbered), _ASSESS)
    try:
        items = json.loads(raw)["items"]
        if not isinstance(items, list):
            raise ValueError
        for item in items:
            if not isinstance(item, dict) or item["kind"] not in _ITEM["properties"]["kind"]["enum"]:
                raise ValueError
            for key in _ITEM["required"]:
                if type(item[key]) is not (int if key in ("turn", "support_turn") else str):
                    raise ValueError
            _clean(item["work"])
        return items
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise ProviderError("決議與交辦查核回覆格式錯誤") from exc


_DIRECT = re.compile(r"(?<![邀申敬])請|麻煩|務必|記得|幫我們|交由|指派|把.{1,24}(?:改成|加上|列入|補上|交給)|須於|必須")
_NEGATIVE = re.compile(r"不必|無需|不用|不要|暫緩|取消|不需要|不再|不會|未決|不通過|未通過|不同意|不確定")
_DATE = re.compile(
    r"(?:[零〇一二三四五六七八九十兩\d]+\s*年\s*的?\s*)?"
    r"(?:[一二三四五六七八九十\d]+\s*月\s*)?[一二三四五六七八九十\d]+\s*[日號](?:之前|以前|前|內)"
    r"|[一二三四五六七八九十\d]+月[一二三四五六七八九十\d]+(?:之前|以前|前)"
    r"|(?:星期|週)[一二三四五六日天](?:之前|以前|前)?|(?<!類似)(?:今天|明天|後天)"
)


def _deadline(quote, proposed):
    relative = relative_time(quote)
    if relative:
        return relative
    if re.search(r"[日號]\s*(?:起|至|到|[-~～])", quote):
        return ""
    dates = set(_DATE.findall(quote))
    for when in ("今天", "明天", "後天"):
        if when in dates and (when != proposed or re.search(when + r"(?:提到|所說|的|這樣)", quote)):
            dates.remove(when)
    if len(dates) == 1:
        return dates.pop()
    if not dates and proposed and proposed in quote and re.fullmatch(
            r"(?:[一二三四五六七八九十\d]+月)?[一二三四五六七八九十\d]+[日號]", proposed):
        return proposed
    return ""


def _shared(work, first, second):
    generic = {"寄送", "提交", "交付", "調整", "開啟", "修改", "整理", "準備", "填寫", "申請", "執行"}
    return any(work[i:i+2] not in generic and _same_subject(work[i:i+2], work, first, second)
               for i in range(len(work)-1))


def adjudicate(source, evidence, items):
    """核對每筆獨立判讀，拒絕無來源的歸屬、日期或決議。"""
    turns = _turns(source)
    issues = []
    speakers = {speaker for _, speaker, _ in turns}
    questions = {}
    decisions, tasks = [], []
    task_keys = []
    seen = set()

    def quote_at(n, quote, kind):
        if not quote or not 1 <= n <= len(turns):
            return None
        raw = json.dumps({"evidence": [dict(turn=n, quote=quote, kind=kind)]})
        try:
            entry = _validate_quotes(turns, raw)[0]
        except ProviderError:
            return None
        words = turns[n-1][2]
        before, _, after = words.partition(entry["quote"])
        sentence = re.split("[。！？]", before)[-1] + entry["quote"] + re.split("[。！？]", after)[0]
        if kind == "要求":
            instruction = re.split(r"[，,](?:否則|不然|那如果)", sentence, maxsplit=1)[0]
            if _NEGATIVE.search(instruction) or re.search(r"能否|是否|也許|可能|[？?]", instruction):
                return None
        elif _NEGATIVE.search(sentence) or _DOUBT.search(sentence):
            return None
        return entry

    def register(entry):
        for old in evidence:
            if (old["turn"], old["quote"], old["kind"]) == (entry["turn"], entry["quote"], entry["kind"]):
                return old
        entry.update(id=len(evidence)+1, semantic=True)
        evidence.append(entry)
        return entry

    # 保留擷取和複核中能逐字確認的明示決議與限期交辦。
    candidates = list(items)
    for e in evidence:
        if (e["kind"] in ("決議", "承諾") or
                (e["kind"] == "要求" and _DIRECT.search(e["quote"]))):
            candidates.append(dict(turn=e["turn"], kind=e["kind"], quote=e["quote"],
                                   work=f"原話「{e['quote']}」", deadline="", support_turn=0,
                                   support_quote="", request_deadline=""))
    for item in candidates:
        n, kind, work = item["turn"], item["kind"], _clean(item["work"])
        entry = quote_at(n, item["quote"], kind)
        if not entry:
            reason = f"發言 {n} 的{kind}缺乏可核實的肯定原句"
            if (1 <= n <= len(turns) and item["quote"] == turns[n-1][2]
                    and re.fullmatch(r"[^。！？!?]+[？?]", item["quote"])):
                questions[reason] = n
            issues.append(reason)
            continue
        # 催辦的短引文可能截去同一句前方的期限。只補回已擷取的唯一原句。
        if kind == "要求" and _FOLLOW_UP.search(entry["quote"]) and not _deadline(entry["quote"], ""):
            longer = {e["quote"] for e in evidence
                      if e["turn"] == n and e["kind"] == kind and entry["quote"] in e["quote"]
                      and _deadline(e["quote"], "") and not e.get("semantic")}
            if len(longer) == 1:
                full = longer.pop()
                prefix = full.partition(entry["quote"])[0]
                rest = prefix.partition(_deadline(full, ""))[2]
                if (not re.search(r"[。！？].*[。！？]|稽核|會議|驗收", prefix)
                        and re.fullmatch(r"(?:[，。喔啊哦呀\s]|\[多人交談\]|你們|大家)*", rest)):
                    entry = quote_at(n, full, kind) or entry
        quote = entry["quote"]
        other = quote_at(item["support_turn"], item["support_quote"], "要求")
        key = (n, kind, quote)
        if any(t == n and k == kind and (q in quote or quote in q) for t, k, q in seen):
            continue
        if kind == "決議":
            agreement = (other and other["speaker"] and entry["speaker"]
                         and other["speaker"] != entry["speaker"]
                         and _shared(work, quote, other["quote"])
                         and re.search("同意|就照|就按|那就|確認採用", other["quote"] + quote))
            agreement = (agreement and speakers == {entry["speaker"], other["speaker"]}
                         and "與會者" not in speakers)
            explicit = (entry["kind"] == "決議"
                        and re.search(r"決定|決議|拍板|定案|一致同意|就照|就按|就這樣辦|表決通過|一致通過", quote))
            if not explicit and not agreement:
                issues.append(f"發言 {n} 的決議尚缺明確拍板或雙方確認")
                continue
            refs = [register(entry)]
            if agreement:
                other["kind"] = "討論"
                refs.append(register(other))
            decisions.append("- " + "、".join(
                f"「{_clean(e['quote'])}」（{e['time']}，證據 {e['id']}）" for e in refs))
        else:
            if (kind == "承諾" and entry["kind"] != kind and _DIRECT.search(quote)
                    and not re.search(r"我(?:們)?(?:會|來|負責)", quote)):
                kind = entry["kind"] = "要求"
                key = (n, kind, quote)
                if key in seen:
                    continue
            if entry["kind"] != kind or (kind == "要求" and not _DIRECT.search(quote)):
                issues.append(f"發言 {n} 的{kind}未確認為具體交辦")
                continue
            date = _deadline(quote, item["deadline"])
            if item["deadline"] and not date:
                issues.append(f"發言 {n} 的期限缺乏明確日期依據")
            linked = [(register(entry), date)]
            if other and other["turn"] != n and _DIRECT.search(other["quote"]) and _shared(work, quote, other["quote"]):
                linked.append((register(other), _deadline(other["quote"], item["request_deadline"])))
                support_key = (other["turn"], "要求", other["quote"])
                if support_key in task_keys:
                    pos = task_keys.index(support_key)
                    task_keys.pop(pos)
                    tasks.pop(pos)
                seen.add(support_key)
            if item["request_deadline"] and len(linked) == 1:
                issues.append(f"發言 {n} 的補充要求期限未能連結至相同工作")
            if _FOLLOW_UP.search(quote) and not _FOLLOW_UP.search(work):
                work = f"追蹤要求「{_clean(quote)}」"
            elif "如果" in quote or "若" in quote:
                work = f"原話「{_clean(quote)}」"
            elif not _shared(work, quote, quote):
                work = f"原話「{_clean(quote)}」（範圍待確認）"
            tasks.append(_action_row(work, linked, checked=True))
            task_keys.append(key if len(linked) == 1 else None)
        seen.add(key)
    # 僅整則都是問句且未被決議、待辦採用時，才能確定此判讀已排除。
    refs = {int(i) for line in decisions + tasks for i in re.findall(r"證據 (\d+)", line)}
    cited = {e["turn"] for e in evidence if e["id"] in refs}
    excluded = [reason for reason, n in questions.items() if n not in cited]
    evidence[0]["excluded_candidates"] = excluded
    evidence[0]["semantic_issues"] = [issue for issue in dict.fromkeys(issues) if issue not in excluded]
    return decisions, tasks
