"""以人工標註的來源時間與必要詞組離線比對決議和待辦。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import unicodedata

from pipeline.summary_evidence import _DECISIONS, _TASKS, _TBD

_TIME = re.compile(r"\b\d{2}:[0-5]\d:[0-5]\d\b")


def _norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _validate(gold):
    def strings(values):
        return isinstance(values, list) and all(isinstance(x, str) and x.strip() for x in values)

    for section in ("decisions", "tasks"):
        if not isinstance(gold, dict) or not isinstance(gold.get(section), list):
            raise ValueError(f"缺少標準答案清單 {section}")
        ids = set()
        for item in gold[section]:
            if (not isinstance(item, dict) or not strings([item.get("id")])
                    or item["id"] in ids or not strings(item.get("times")) or not item["times"]
                    or not all(_TIME.fullmatch(t) for t in item["times"])
                    or not isinstance(item.get("terms"), list) or not item["terms"]
                    or not all(strings(g) and g for g in item["terms"])):
                raise ValueError(f"{section} 編號重複或時間、必要詞組不完整")
            ids.add(item["id"])
            if section == "tasks" and not all(strings(item.get(k)) for k in ("owners","deadlines")):
                raise ValueError("每筆待辦須標註承辦人及期限，未知用空陣列")


def _parse(text):
    def section(title):
        if text.splitlines().count(title) != 1:
            raise ValueError(f"缺少或重複的章節 {title}")
        return [line.strip() for line in text.split(title, 1)[1].split("\n## ", 1)[0].splitlines()
                if line.strip()]

    decisions, tasks = [], []
    lines = section(_DECISIONS)
    if lines != ["無明確決議"]:
        if not lines or any(not line.startswith("- ") for line in lines):
            raise ValueError("決議格式錯誤")
        for line in lines:
            decisions.append(dict(work=line, times=_TIME.findall(line)))
    lines = section(_TASKS)
    if len(lines) < 3 or not lines[0].startswith("| 負責人 |") or not lines[1].startswith("| --- |"):
        raise ValueError("待辦表缺少表頭或內容")
    for line in lines[2:]:
        if line == "| 無 | 無 | 無 | 無 |" and len(lines) == 3:
            continue
        cells = [x.strip() for x in line[1:-1].split("|")]
        if not (line.startswith("|") and line.endswith("|") and len(cells) == 4 and all(cells)):
            raise ValueError("待辦表列格式錯誤")
        owner, work, deadline, refs = cells
        tasks.append(dict(work=work, times=_TIME.findall(refs), owners=owner, deadlines=deadline))
    return decisions, tasks


def _metric(tp, actual, expected):
    return dict(tp=tp, fp=actual-tp, fn=expected-tp,
                precision=tp/actual if actual else None,
                recall=tp/expected if expected else None,
                f1=2*tp/(actual+expected) if actual+expected else None)


def _match(items, rows, field=None):
    # 最大二分匹配。只有需要讓出位置時才移動先前配對，不以承辦人或期限挑選高分列。
    choices = []
    for row in rows:
        text = _norm(row["work"])
        choices.append([i for i, item in enumerate(items)
                        if not re.search(r"無需|不需|不用|不必|取消|尚未決議|未通過|不通過|暫緩|不再|不要", text)
                        and set(row["times"]).intersection(item["times"])
                        and (field is None or (_norm(row[field]) != _norm(_TBD)
                             and _norm(row[field]) in {_norm(x) for x in item[field]}))
                        and all(any(_norm(word) in text for word in group) for group in item["terms"])])
    pairs = {}

    def assign(j, visited):
        for i in choices[j]:
            if i in visited:
                continue
            visited.add(i)
            if i not in pairs or assign(pairs[i], visited):
                pairs[i] = j
                return True
        return False

    for j in range(len(rows)):
        assign(j, set())
    used = set(pairs.values())
    result = _metric(len(pairs), len(rows), len(items))
    result.update(matches={items[i]["id"]: j+1 for i,j in pairs.items()},
                  missing=[item["id"] for i,item in enumerate(items) if i not in pairs],
                  duplicates=[j+1 for j,c in enumerate(choices) if c and j not in used],
                  unmatched=[j+1 for j,c in enumerate(choices) if not c])
    return result, pairs


def compare(gold: dict, text: str) -> dict:
    """欄位依配對後的任務計分，未填值不計為正確預測。"""
    _validate(gold)
    decisions, rows = _parse(text)
    result = {}
    result["decisions"], _ = _match(gold["decisions"], decisions)
    items = gold["tasks"]
    result["tasks"], _ = _match(items, rows)
    for key in ("owners", "deadlines"):
        predicted = {j for j,row in enumerate(rows) if _norm(row[key]) != _norm(_TBD)}
        expected = {i for i,item in enumerate(items) if item[key]}
        # 各欄位獨立做一對一配對，避免先列未定承辦的要求時漏算後列的正確承諾。
        _, correct = _match(items, rows, key)
        result[key] = _metric(len(correct), len(predicted), len(expected))
        result[key].update(missing=[items[i]["id"] for i in sorted(expected-correct.keys())],
                           unmatched=sorted(j+1 for j in predicted-set(correct.values())))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gold", type=Path, help="人工標準答案 JSON")
    parser.add_argument("summary", type=Path, help="含決議和待辦表的本機總結")
    parser.add_argument("--output", type=Path, help="另存 JSON，不覆蓋舊檔")
    args = parser.parse_args(argv)
    try:
        report = compare(json.loads(args.gold.read_text(encoding="utf-8")),
                         args.summary.read_text(encoding="utf-8"))
        data = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            with args.output.open("x", encoding="utf-8") as f:
                f.write(data + "\n")
        else:
            print(data)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
