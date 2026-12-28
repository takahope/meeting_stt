"""分段擷取、議題整合與獨立於模型分數的來源檢核。"""
from __future__ import annotations

import json
import re

from pipeline.llm.base import ProviderError
from pipeline.prompts import render
from pipeline.summary_evidence import Call, _array, _INT, _KINDS, _turns, _validate_quotes, relative_time, _RELATIVE
from pipeline.summary_review import _object, _TEXT

_SEGMENT = {"name": "segment", "schema": _object(evidence=_array(_object(
    turn=_INT, topic=_TEXT, kind={"type": "string", "enum": _KINDS}, quote=_TEXT)))}


def _segments(turns, limit):
    """保留全稿編號，段落邊界重疊一則。超長單則切成重疊片段。"""
    group = []
    size = 0
    for i, (_, speaker, words) in enumerate(turns, 1):
        prefix = f"{i}│{speaker}│"
        width = max(1, limit - len(prefix))
        step = width - min(80, width // 4)
        for offset in range(0, len(words), step):
            line = prefix + words[offset:offset + width]
            if group and size + len(line) > limit:
                yield group
                last = group[-1]
                group = [last] if len(group) > 1 and len(last[1]) + len(line) + 1 <= limit else []
                size = sum(len(x) + 1 for _, x in group)
            group.append((i, line))
            size += len(line) + 1
            if offset + width >= len(words):
                break
    if group:
        yield group


def _balance_tail(groups, limit):
    """末段不足半段時，重新選擇最後兩段的重疊發言。"""
    def width(group):
        return sum(len(line) + 1 for _, line in group) - 1

    if len(groups) < 2 or width(groups[-1]) >= limit // 2:
        return groups
    left, right = groups[-2:]
    if left[-1] == right[0]:
        right = right[1:]
    while len(left) > 2:
        candidate = [left[-2], left[-1], *right]
        if width(candidate) > limit or width(candidate) > width(left):
            break
        right = [left[-1], *right]
        left = left[:-1]
    if len(left) == len(groups[-2]):
        return groups
    return [*groups[:-2], left, [left[-1], *right]]


def extract_segments(source: str, call: Call, *, limit: int = 4600, balance: bool = False) -> list[dict]:
    turns = _turns(source)
    evidence = []
    seen = set()
    empty = []
    groups = _segments(turns, limit)
    if balance:
        groups = _balance_tail(list(groups), limit)
    for part, group in enumerate(groups, 1):
        prompt = render("summary_segment.md", turns="\n".join(line for _, line in group))
        raw = call(prompt, _SEGMENT)
        try:
            rows = json.loads(raw)["evidence"]
            if not isinstance(rows, list):
                raise ValueError
            fragments = {}
            for n, line in group:
                fragments.setdefault(n, []).append(line.split("│", 2)[2])
            topics = {}
            for row in rows:
                if not isinstance(row["topic"], str) or not row["topic"].strip():
                    raise ValueError
                topics[row["turn"], row["quote"].strip()] = " ".join(row["topic"].split())
            if not rows:
                empty.append(part)
                continue
            valid = _validate_quotes(turns, raw)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, ProviderError) as exc:
            raise ProviderError(f"第 {part} 段無法核對引文或格式錯誤") from exc
        accepted = 0
        for e in valid:
            key = e["turn"], e["quote"]
            if not any(e["quote"] in fragment for fragment in fragments.get(e["turn"], [])):
                continue
            accepted += 1
            if key in seen:
                continue
            seen.add(key)
            topic = topics.get(key)
            if topic is None:
                normalized = re.sub(r"\[多人交談\]|\[笑聲\]|\s", "", e["quote"])
                topic = next((label for (n, q), label in topics.items()
                              if n == e["turn"] and "".join(q.split()) == normalized), "其他")
            e.update(id=len(evidence)+1, segment=part, topic=topic)
            evidence.append(e)
        if evidence and evidence[-1]["segment"] != part:
            empty.append(part)
        if not accepted:
            raise ProviderError(f"第 {part} 段的引文未出現在該段")
    if not evidence:
        raise ProviderError("沒有可核對的分段證據")
    evidence[0]["empty_segments"] = empty
    return evidence

_GROUPS = {"name": "topics", "schema": _object(groups=_array(_object(title=_TEXT, ids=_array(_INT))))}


def aggregate(evidence: list[dict], call: Call) -> list[dict]:
    """按主題編組，不變更原始編號或讓模型捨棄未分組的證據。"""
    items = "\n".join(f"{e['id']}│{e['topic']}│{e['quote']}" for e in evidence)
    raw = call(render("summary_topics.md", items=items), _GROUPS)
    labels = {}
    try:
        groups = json.loads(raw)["groups"]
        if not isinstance(groups, list):
            raise ValueError
        for group in groups:
            title = " ".join(group["title"].split())
            if not title or not isinstance(group["ids"], list):
                raise ValueError
            for i in group["ids"]:
                if type(i) is not int or not 1 <= i <= len(evidence):
                    raise ValueError
                labels.setdefault(i, title)
    except (TypeError, KeyError, ValueError, AttributeError, RecursionError) as exc:
        raise ProviderError("議題整合回覆格式或證據編號錯誤") from exc
    return [dict(e, group=labels.get(e["id"], e["topic"])) for e in evidence]


def verify(source: str, draft: str, evidence: list[dict]) -> dict:
    """不採用任何模型分數，直接檢查原段、時間、證據列和相對時點。"""
    turns = _turns(source)
    by_id = {e["id"]: e for e in evidence}
    primary = [e for e in evidence if not e.get("semantic")]
    issues = []
    cited = set()
    cited_segments = set()
    covered = set()
    for e in evidence:
        n = e["turn"]
        if (not 1 <= n <= len(turns) or turns[n-1][:2] != (e["time"], e["speaker"])
                or e["quote"] not in turns[n-1][2]):
            issues.append(f"證據 {e['id']} 與原文不符")
    for line in draft.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        task = (line.startswith("|") and len(cells) == 4
                and cells[0] not in {"負責人", "---", "無"})
        refs = re.findall(r"(\d\d:\d\d:\d\d)，證據 (\d+)", cells[3] if task else line)
        if task and not refs:
            issues.append("待辦缺少有效引文")
        for stamp, index in refs:
            entry = by_id.get(int(index))
            if not entry or entry["time"] != stamp:
                issues.append(f"證據 {index} 的時間不符")
                continue
            cited.add(entry["id"])
            if task:
                when = relative_time(entry["quote"])
                if when and when not in cells[2]:
                    issues.append(f"證據 {index} 的相對時點未保留「{when}」")
        if not refs:
            times = set(re.findall(r"\d\d:\d\d:\d\d", line))
            for t in times:
                matches = [e for e in primary if e["time"] == t]
                # 同秒有多筆原句時，只計入能唯一辨識的片段或議題。
                parts = {e["segment"] for e in matches}
                if len(parts) == 1:
                    cited_segments.update(parts)
                titles = {e.get("group", e["topic"]) for e in matches}
                if len(titles) == 1:
                    covered.update(titles)
                if len(matches) == 1:
                    cited.add(matches[0]["id"])
    # 直接掃描原稿，避免擷取時就漏掉的交辦逃過檢查。
    for stamp, _, words in turns:
        for sentence in re.split(r"[。！？]", words):
            if not re.search(r"請|麻煩|記得|我會|務必|就把|必須", sentence):
                continue
            for when in _RELATIVE.findall(sentence):
                if when not in draft:
                    issues.append(f"{stamp} 的相對時點未見於總結「{when}」")
    segment_ids = {i for i in cited if not by_id[i].get("semantic")}
    segments = {e["segment"] for e in primary}
    empty = evidence[0].get("empty_segments", []) if evidence else []
    if empty:
        issues.append("以下片段沒有擷取到新引文，請查核原稿：" + "、".join(map(str, empty)))
    missing = sorted(segments - cited_segments - {by_id[i]["segment"] for i in segment_ids})
    if missing:
        issues.append("以下片段缺少引用：" + "、".join(map(str, missing)))
    groups = {e.get("group", e["topic"]) for e in primary}
    covered |= {by_id[i].get("group", by_id[i]["topic"]) for i in segment_ids}
    extra = {}
    if evidence and "semantic_issues" in evidence[0]:
        extra["excluded_candidates"] = evidence[0].get("excluded_candidates", [])
        extra["semantic_issues"] = evidence[0]["semantic_issues"]
        issues.extend(extra["semantic_issues"])
    return dict(**extra, passed=not issues, issues=issues, missing_segments=missing,
                segments=len(segments), empty_segments=empty, topics=len(groups), uncited_topics=sorted(groups-covered),
                cited_ids=sorted(cited))
