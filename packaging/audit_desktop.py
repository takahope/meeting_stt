"""檢查實際隨附的 Python 套件，未修補弱點逐項報告。"""
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def check(report, expected):
    seen = set()
    blocked = False
    for dep in report["dependencies"]:
        if "skip_reason" in dep:
            raise ValueError(f"無法稽核 {dep['name']}")
        seen.add(dep["name"].lower().replace("_", "-") + "==" + dep["version"])
        for issue in dep["vulns"]:
            fixes = issue["fix_versions"]
            level = "error" if fixes else "warning"
            print(f"::{level}::{dep['name']} {dep['version']} {issue['id']} "
                  f"修補版本 {', '.join(fixes) if fixes else '尚未提供，發布前請人工審查'}")
            blocked |= bool(fixes)
    if seen != expected or not seen:
        raise ValueError(f"套件稽核清單不符 {seen ^ expected}")
    if blocked:
        raise ValueError("請更新已有修補版的套件")


def audit(archive):
    with TemporaryDirectory() as temp, ZipFile(archive) as files:
        requirements = Path(temp) / "requirements.txt"
        data = files.read("requirements.txt").decode()
        if not all(re.fullmatch(r"[a-z0-9-]+==[A-Za-z0-9.+!-]+", row) for row in data.splitlines()):
            raise ValueError("套件名稱或版本無效")
        requirements.write_text(data, encoding="utf-8")
        proc = subprocess.run([sys.executable, "-m", "pip_audit", "--no-deps", "--disable-pip",
                               "--format", "json", "-r", str(requirements)], stdout=subprocess.PIPE)
        report = json.loads(proc.stdout)
        check(report, set(data.splitlines()))
        if proc.returncode and not (proc.returncode == 1 and any(d["vulns"] for d in report["dependencies"])):
            raise RuntimeError("pip-audit 執行失敗")


if __name__ == "__main__":
    audit(sys.argv[1])
