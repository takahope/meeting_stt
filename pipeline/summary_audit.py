"""只讀取指定總結版本的評審，供任務詳情與手動下載使用。"""
import hashlib
import json
import os
from pathlib import Path
import re

from pipeline.summary_quality import RED_LINE_DIMENSIONS


def read_summary_audit(summary: Path | None) -> tuple[dict, str, bytes] | None:
    if summary is None or summary.is_symlink():
        return None
    pattern = re.compile(re.escape(summary.stem) + r"_eval_(\d{8}-\d{6})(?:_(\d+))?\.json")
    try:
        candidates = [(m[1], int(m[2] or 1), path) for path in summary.parent.iterdir()
                      if (m := pattern.fullmatch(path.name)) and not path.is_symlink() and path.is_file()]
        if not candidates:
            return None
        path = max(candidates)[2]
        with open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as f:
            raw = f.read()
        data = json.loads(raw)
        rounds = data["rounds"]
        selected = data["selected"]
        if (not isinstance(rounds, list) or not 1 <= len(rounds) <= 3
                or type(selected) is not int or not 1 <= selected <= len(rounds)):
            return None
        safe = []
        for i, row in enumerate(rounds, 1):
            score, passed = row["weighted_total_score"], row["pass_to_final"]
            codes = row["red_lines"]["triggered_codes"]
            issues = row.get("independent_checks", {}).get("issues", [])
            if (row["iteration"] != i or type(score) is not int or not 0 <= score <= 100
                    or type(passed) is not bool or not isinstance(issues, list)
                    or not isinstance(codes, list) or any(c not in RED_LINE_DIMENSIONS for c in codes)):
                return None
            safe.append(dict(score=score, passed=passed and score >= 90 and not codes and not issues,
                             codes=codes, issues=len(issues)))
        mode = data.get("provider_spec")
        if mode not in ("qwen4-checked", "qwen4-calibrated", "qwen4-topics", "qwen4-evidence", "qwen4-review"):
            mode = None
        version = hashlib.sha256(path.name.encode() + raw).hexdigest()
        return dict(version=version, provider_spec=mode, selected=selected, rounds=safe), path.name, raw
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # 缺失、未寫完或無效的評審不得影響總結預覽。
        return None
