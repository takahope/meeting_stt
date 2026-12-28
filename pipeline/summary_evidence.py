"""先擷取可回溯的原句，再組合總結。來源編號、時間及姓名由程式核對。"""
from __future__ import annotations

import json
import re
from typing import Callable

from pipeline.llm.base import ProviderError
from pipeline.prompts import render
from pipeline.summary_review import _object, _TEXT, _acknowledgment

Call = Callable[[str, dict], str]
_KINDS = ["決議", "要求", "承諾", "討論"]
_INT = {"type": "integer"}
_EXTRACT = {"name": "extract", "schema": _object(evidence={"type": "array", "items": _object(
    turn=_INT, kind={"type": "string", "enum": _KINDS}, quote=_TEXT)})}
_HEADER = re.compile(r"^\*\*\[(\d\d:\d\d:\d\d)[^\]\n]*\][ \t]*(?:\[([^\]\n]+)\]|([^*\n]+))?\*\*[　 \t]*", re.M)
_COMMIT = re.compile(r"我(?:們)?(?:會|來|去|再|負責|這邊會|就|可以幫|將)|由我|我們.{0,5}(?:提供|整理|寄出|開證明)")
_RESOLVE = re.compile(r"決定|決議|拍板|定案|一致同意|通過|就照|就按|就這樣辦")
_DOUBT = re.compile(
    r"如果|假如|有需要|若有|希望|建議|考慮|也許|能否|尚未|[？?]|"
    r"(?:未|沒有|不|並非)(?:一致)?(?:決定|決議|同意|通過|承諾|定案|拍板)"
)


def _turns(source: str) -> list[tuple[str, str, str]]:
    headers = list(_HEADER.finditer(source))
    turns = []
    for i, header in enumerate(headers):
        end = headers[i+1].start() if i+1 < len(headers) else len(source)
        words = source[header.end():end].split("\n\n", 1)[0].strip()
        turns.append((header[1], (header[2] or header[3] or "").strip(), words))
    return turns


def extract(source: str, call: Call) -> list[dict]:
    turns = _turns(source)
    if not turns:
        raise ProviderError("證據模式需要含段首時間的 Markdown 逐字稿")
    numbered = "\n".join(f"{i}│{speaker}│{words}" for i, (_, speaker, words) in enumerate(turns, 1))
    raw = call(render("summary_extract.md", turns=numbered), _EXTRACT)
    return _validate_quotes(turns, raw)


def _validate_quotes(turns: list[tuple[str, str, str]], raw: str) -> list[dict]:
    evidence = []
    seen = set()
    try:
        rows = json.loads(raw)["evidence"]
        if not isinstance(rows, list):
            raise ValueError
        for row in rows:
            n, kind, quote = row["turn"], row["kind"], row["quote"]
            if type(n) is not int or kind not in _KINDS or not isinstance(quote, str):
                raise ValueError
            if not 1 <= n <= len(turns):
                continue
            stamp, speaker, words = turns[n-1]
            quote = quote.strip()
            if quote and quote not in words:
                # 僅允許略過非語音標記及空白，保存時還原包含標記的連續原文。
                compact = []
                positions = []
                for token in re.finditer(r"\[多人交談\]|\[笑聲\]|\S", words):
                    if len(token[0]) == 1:
                        compact.append(token[0])
                        positions.append(token.start())
                needle = "".join(quote.split())
                pos = "".join(compact).find(needle)
                if pos < 0:
                    continue
                quote = words[positions[pos]:positions[pos + len(needle) - 1] + 1]
            if not quote or (n, quote) in seen:
                continue
            seen.add((n, quote))
            # 檢查引文所在完整句，避免截去前半句的假設或否定。
            start = words.index(quote)
            before = re.split(r"[。！？]", words[:start])[-1]
            after = re.split(r"[。！？]", words[start+len(quote):], 1)[0]
            context = before + quote + after
            if (_acknowledgment(quote) or
                    (kind == "要求" and re.search(r"[？?]$|是否|能否", quote)) or
                    (kind in ("決議", "承諾") and _DOUBT.search(context)) or
                    (kind == "承諾" and (not _COMMIT.search(quote) or "可以" in quote)) or
                    (kind == "決議" and not _RESOLVE.search(quote))):
                kind = "討論"
            nearby = turns[max(0, n - 3):n + 2] if len(words) < 180 else [turns[n - 1]]
            context_text = "\n".join(f"{t} {s} {w}" for t, s, w in nearby)
            evidence.append(dict(id=len(evidence) + 1, turn=n, time=stamp, speaker=speaker,
                                 kind=kind, quote=quote, context=context_text))
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ProviderError("證據擷取格式錯誤") from exc
    if not evidence:
        raise ProviderError("找不到可逐字核對的原句，未產生總結")
    return evidence


def _array(item: dict) -> dict:
    return {"type": "array", "items": item}


_BULLETS = _array(_object(text=_TEXT, ids=_array(_INT)))
_COMPOSE = {"name": "compose", "schema": _object(
    highlights=_BULLETS, discussion=_BULLETS, decisions=_array(_INT),
    tasks=_array(_object(id=_INT, task=_TEXT, deadline=_TEXT,
                         links=_array(_object(id=_INT, term=_TEXT, deadline=_TEXT)))))}
_TBD = "待確認（TBD）"
_DATE = re.compile(r"週|星期|月底|年底|日前|天內|今天|明天|[0-9一二三四五六七八九十]+[年月日號點時]")
_DECISIONS = "## 關鍵決議事項 (Decisions)"
_TASKS = "## 待辦事項清單 (Action Items)"


def _clean(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return " ".join(value.split()).replace("|", "｜")


_FOLLOW_UP = re.compile(r"追蹤|追件|跟催|催辦|追這件|記得追")
_VERSION = re.compile(r"(?:[甲乙丙丁新舊初終]|第?[一二三四五六七八九十\d]+|[A-Za-z])版|[vV]\d+(?:\.\d+)*")


def _same_subject(term: str, work: str, first: str, second: str) -> bool:
    """只接受兩處原句及工作內容都能對上的具體標的。"""
    if (len(term) < 2 or not re.search(r"[一-龥A-Za-z]", term)
            or term in {"我們", "你們", "他們", "這個", "那個", "提供", "確認", "處理",
                        "寄出", "開立", "負責", "完成", "追蹤", "相關", "待辦", "工作"}
            or _DATE.search(term)):
        return False
    if bool(_FOLLOW_UP.search(first)) != bool(_FOLLOW_UP.search(second)):
        return False
    if set(_VERSION.findall(first)) != set(_VERSION.findall(second)):
        return False
    return all(term.casefold() in value.casefold() for value in (work, first, second))


def _owner(entry: dict) -> str | None:
    speaker = entry["speaker"]
    if entry["kind"] == "承諾":
        if speaker and speaker != "與會者":
            return _clean(speaker)
        return None
    match = re.search(r"(?:請|交由|指派|由)([\w]{1,12}?)(?:負責|承辦|處理)", entry["quote"])
    if match and match[1] not in {"他們", "你們", "我們", "大家", "對方", "廠商", "我", "你", "他", "她", "您"}:
        return match[1]
    return None


_RELATIVE = re.compile(
    r"(?:下次|下回|下一次)[^，。！？、；\n]{1,12}?(?:的時候|時|之前|以前|前|後)"
    r"|(?:今年|明年|本月|下月|本季|下季|本週|下週)(?:年度?底|底|末|[一二三四五六日天])(?:之前|以前|前|內)?"
    r"|(?:會後|收到通知後|通知後)[一二三四五六七八九十兩\d]+(?:個工作日|天|日|週)內"
)


def relative_time(quote: str) -> str:
    """只回傳唯一的相對時點，不自行換算日期。"""
    times = set(_RELATIVE.findall(quote))
    return next(iter(times)) if len(times) == 1 else ""


def _action_row(work: str, linked: list[tuple[dict, str]], *, checked: bool = False) -> str:
    owners = set()
    dates = {"要求": set(), "承諾": set()}
    citations = {}
    for entry, date in linked:
        owner = _owner(entry)
        if owner:
            owners.add(owner)
        if not isinstance(date, str):
            raise ValueError
        when = ""
        if not checked and "group" in entry:
            when = relative_time(entry["quote"])
            if when and (when not in date or date not in entry["quote"]):
                date = when
        if date and date in entry["quote"] and (checked or _DATE.search(date) or when):
            dates[entry["kind"]].add(_clean(date))
        citations[entry["id"]] = f"{entry['time']}，證據 {entry['id']}"
    owner = next(iter(owners)) if len(owners) == 1 else _TBD
    deadlines = []
    for kind, values in dates.items():
        if values:
            value = next(iter(values)) if len(values) == 1 else _TBD
            deadlines.append(f"{kind}期限：{value}")
    deadline = "；".join(deadlines) or _TBD
    terms = re.findall(r"[A-Za-z][A-Za-z0-9_.-]*|\d+", work)
    context = " ".join(e["context"] for e, _ in linked).casefold()
    if any(term.casefold() not in context for term in terms):
        work = f"原話「{_clean(linked[0][0]['quote'])}」（範圍待確認）"
    return f"| {owner} | {work} | {deadline} | {'、'.join(citations.values())} |"


def compose(evidence: list[dict], call: Call, *, sections=None) -> str:
    numbered = "\n".join(f"{i}│{e['kind']}│{e['speaker']}│{e['quote']}\n前後文（僅供消歧）\n{e['context']}"
                         for i, e in enumerate(evidence, 1))
    if evidence and "group" in evidence[0]:
        groups = {}
        for e in evidence:
            if e.get("semantic"):
                continue
            groups.setdefault(e["group"], []).append(
                f"{e['id']}│{e['kind']}│{e['speaker']}│{e['quote']}")
        numbered = "\n".join(f"【議題 {title}】\n" + "\n".join(rows)
                              for title, rows in groups.items())
        numbered += (
            "\n請按上述議題分別整理，保留每個片段的重點與異議，優先納入具體要求與承諾。"
            "相對期限如「下次盤點時」須逐字放入對應期限欄。未指定日期請勿換算。"
            "每個主要議題均須在摘要、討論或待辦有對應的編號。"
        )
    if sections is not None:
        numbered += (
            "\n決議與待辦由另一程序查核，decisions 和 tasks 請回空陣列。"
            "摘要及討論只陳述有原句支持的內容，逐項區分要求日期與本人承諾。"
            "規格要求不代表已驗證現況或要做調整。不同主題即使在同一段也分開敘述。"
            "明確保留末段的補充說明。"
        )
    raw = call(render("summary_compose.md", evidence=numbered), _COMPOSE)

    def lookup(i: int) -> dict:
        if type(i) is not int or not 1 <= i <= len(evidence) or evidence[i-1].get("semantic"):
            raise ValueError
        return evidence[i-1]

    def bullets(entries: list) -> list[str]:
        rows = []
        for entry in entries:
            stamps = dict.fromkeys(lookup(i)["time"] for i in entry["ids"])
            if not stamps:
                raise ValueError
            rows.append(f"- {_clean(entry['text'])}（{'、'.join(stamps)}）")
        return rows

    try:
        data = json.loads(raw)
        if not all(isinstance(data[k], list) for k in _COMPOSE["schema"]["required"]):
            raise ValueError
        highlights = bullets(data["highlights"])
        if not highlights:
            raise ValueError
        discussion = bullets(data["discussion"])
        if sections is not None:
            return _render_summary(highlights, discussion, *sections)
        decisions = []
        for i in data["decisions"]:
            entry = lookup(i)
            if entry["kind"] == "決議":
                decisions.append(f"- 「{_clean(entry['quote'])}」（{entry['time']}，證據 {entry['id']}）")
        actions = []
        seen = set()
        used = set()
        follow_ups = {}
        for task in data["tasks"]:
            entry = lookup(task["id"])
            kind, quote = entry["kind"], entry["quote"]
            if kind not in ("要求", "承諾"):
                continue
            work = _clean(task["task"])
            linked = [(entry, task["deadline"])]
            for link in task.get("links", []):
                other = lookup(link["id"])
                term = link["term"].strip() if isinstance(link["term"], str) else ""
                if (other["kind"] not in ("要求", "承諾") or other == entry
                        or not _same_subject(term, work, quote, other["quote"])):
                    if other["kind"] == "要求" and _FOLLOW_UP.search(other["quote"]):
                        follow_ups[other["id"]] = (other, link["deadline"])
                    continue
                linked.append((other, link["deadline"]))
            key = frozenset(e["id"] for e, _ in linked)
            if (key, work) in seen:
                continue
            seen.add((key, work))
            used.update(key)
            actions.append(_action_row(work, linked))
        # 未通過合併的催辦不能移植期限，也不能隨錯誤連結一併消失。
        for i, (entry, date) in follow_ups.items():
            if i not in used:
                actions.append(_action_row(f"追蹤要求「{_clean(entry['quote'])}」", [(entry, date)]))
                used.add(i)
        if evidence and "group" in evidence[0]:
            for entry in evidence:
                if (entry["id"] not in used and entry["kind"] in ("要求", "承諾")
                        and relative_time(entry["quote"])):
                    actions.append(_action_row(f"原話「{_clean(entry['quote'])}」", [(entry, "")]))
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ProviderError("總結缺少有效的證據編號或必要欄位") from exc
    return _render_summary(highlights, discussion, decisions, actions)


def _render_summary(highlights, discussion, decisions, actions):
    return "\n".join(["## 會議核心摘要", "", *highlights, "", _DECISIONS, "",
                       *(decisions or ["無明確決議"]), "", "## 議題討論與待釐清事項", "",
                       *(discussion or ["無"]), "", _TASKS, "",
                       "| 負責人 | 待辦任務內容 | 預計完成期限 | 來源時間戳記 |",
                       "| --- | --- | --- | --- |", *(actions or ["| 無 | 無 | 無 | 無 |"])])
