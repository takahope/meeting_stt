"""驗證發行材料不會漏掉授權與來源。"""
import importlib.util
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_tool():
    spec = importlib.util.spec_from_file_location("notices", ROOT / "packaging/notices.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_distribution():
    assert "Copyright (c) 2026 takahope" in (ROOT / "LICENSE").read_text()
    for script in ["windows/build_installer.ps1", "macos/build_dmg.sh"]:
        assert "notices.py" in (ROOT / "packaging" / script).read_text()
    workflow = (ROOT / ".github/workflows/build-installers.yml").read_text()
    for name in ["npm audit", "pip-audit", "ThirdParty-Sources.zip", "Licenses.zip", "build_ffmpeg.sh"]:
        assert name in workflow
    assert "--clobber" not in workflow and "-X DELETE" not in workflow
    assert "packaging/update_draft.py" in workflow


def test_ffmpeg_uses_platform_specific_targets():
    # FFmpeg 的 all 會根據 EXESUF 選取 Windows 的 .exe 或 macOS 的無副檔名目標。
    script = (ROOT / "packaging/build_ffmpeg.sh").read_text()
    targets = [line.split()[-1] for line in script.splitlines() if line.startswith("make ")]
    assert targets == ["all"]


def test_fail_closed(tmp_path):
    tool = load_tool()
    with pytest.raises(ValueError, match="授權"):
        tool.check_python("unreviewed", "MIT")
    with pytest.raises(ValueError, match="授權"):
        tool.check_python("requests", "UNKNOWN")
    path = tmp_path / "test.tar.gz"
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA256"):
        tool.verify(path, "0" * 64)
    with pytest.raises(ValueError):
        tool.release(tmp_path, "1.0.0")


def test_merge_archives_rejects_mismatch_and_includes_sources(tmp_path, monkeypatch):
    import hashlib
    tool = load_tool()
    archive = tmp_path / "test.tar.gz"
    archive.write_bytes(b"upstream source")
    monkeypatch.setattr(tool, "SOURCES", {archive.name: ("unused", hashlib.sha256(archive.read_bytes()).hexdigest())})
    monkeypatch.setattr(tool, "CACHE", tmp_path)

    def fixture(platform, version):
        with ZipFile(tmp_path / f"{platform}-notices.zip", "w") as z:
            for name in tool.REQUIRED - {"index.json"}:
                z.writestr(name, "test")
            z.writestr("index.json", json.dumps(dict(platform=platform, version=version)))
            z.writestr("certifi/cacert.pem", "test")

    fixture("windows", "1.0.1")
    fixture("macos", "1.0.0")
    with pytest.raises(ValueError, match="版本不符"):
        tool.release(tmp_path, "1.0.0")
    fixture("windows", "1.0.0")
    tool.release(tmp_path, "1.0.0")
    with ZipFile(tmp_path / "MeetingSTT-1.0.0-ThirdParty-Sources.zip") as z:
        assert z.read(archive.name) == archive.read_bytes()
        assert "packaging/build_ffmpeg.sh" in z.namelist()
    with ZipFile(tmp_path / "MeetingSTT-1.0.0-Licenses.zip") as z:
        for platform in ("windows", "macos"):
            assert z.read(platform + "/terms.txt") == b"test"


def test_audit_must_cover_inventory_and_stop_on_fixable_issues():
    import runpy
    check = runpy.run_path(str(ROOT / "packaging/audit_desktop.py"))["check"]
    report = {"dependencies": [{"name":"demo", "version":"1", "vulns":[]}]}
    check(report, {"demo==1"})
    with pytest.raises(ValueError):
        check(report, {"missing==1"})
    report["dependencies"][0]["vulns"] = [{"id":"test", "fix_versions":["2"]}]
    with pytest.raises(ValueError, match="修補版"):
        check(report, {"demo==1"})
