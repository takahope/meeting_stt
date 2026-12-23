"""macOS ``.app``／``.dmg`` 打包腳本靜態檢查與本機實機煙霧驗證測試。"""

from __future__ import annotations

import os
import plistlib
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from pipeline.desktop.launcher import build_parser as build_launcher_parser

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = REPO_ROOT / "packaging" / "macos" / "build_dmg.sh"

_SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|hf_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z]{20,}|ghp_[0-9A-Za-z]{20,})"
)


def _read_script() -> str:
    return BUILD_SCRIPT.read_text(encoding="utf-8")


def test_build_script_exists_and_is_executable() -> None:
    assert BUILD_SCRIPT.is_file(), f"找不到打包腳本：{BUILD_SCRIPT}"
    mode = BUILD_SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR, "packaging/macos/build_dmg.sh 必須具備執行權限"


def test_build_script_passes_bash_syntax_check() -> None:
    completed = subprocess.run(
        ["bash", "-n", str(BUILD_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, f"bash -n 語法檢查失敗：\n{completed.stderr}"


def test_build_script_enforces_strict_mode_and_three_layer_separation() -> None:
    content = _read_script()
    assert content.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in content
    assert "Library/Application Support/MeetingSTT/runtime" in content
    assert "LSUIElement" in content
    assert "hdiutil create" in content
    assert "ln -s /Applications" in content
    assert "PYTHONPATH=" in content
    assert "export PYTHONPATH=" not in content
    assert "PYTHONUTF8=1" in content
    assert 'PATH="$BIN_DIR:${PATH:-}"' in content
    assert "trap cleanup EXIT" in content
    assert "bundle_portable_binary" in content
    assert "codesign --force --deep --sign -" in content
    assert 'DEFAULT_PYTHON_STANDALONE_VERSION="3.12.8"' in content
    assert 'DEFAULT_PYTHON_STANDALONE_TAG="20250106"' in content
    assert 'DEFAULT_UV_VERSION="0.5.14"' in content
    for sha_flag in ("--python-sha256", "--uv-sha256", "--ffmpeg-sha256"):
        assert sha_flag in content, f"build_dmg.sh 缺少雜湊驗證參數 {sha_flag}"
    assert "sync_staged_pyproject_version" in content


def test_build_script_launcher_flags_match_launcher_parser() -> None:
    content = _read_script()
    parser = build_launcher_parser()
    known_flags: set[str] = set()
    for action in parser._actions:
        known_flags.update(action.option_strings)

    expected_flags = (
        "--app-dir",
        "--static-dir",
        "--bin-dir",
        "--runtime-dir",
        "--app-version",
        "--base-python-path",
        "--uv-path",
    )
    for flag in expected_flags:
        assert flag in known_flags, f"launcher.py 解析器缺少參數 {flag}"
        assert flag in content, f"build_dmg.sh 啟動入口缺少參數 {flag}"
    assert "LAUNCHER_ARGS+=(--base-python-path" in content
    assert "LAUNCHER_ARGS+=(--python-path" not in content


def test_build_script_contains_no_personal_paths_or_secrets() -> None:
    content = _read_script()
    assert "/Users/" not in content, "打包腳本不可硬編碼個人家目錄路徑 /Users/"
    assert not _SECRET_PATTERN.search(content), "打包腳本疑似包含明文金鑰"


def test_build_script_braces_variables_before_non_ascii_for_bash32() -> None:
    """macOS 內建 Bash 3.2 在 set -u 下會把緊貼變數的 UTF-8 中文位元組誤視為變數名稱。"""
    pattern = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7f]")
    offenders: list[str] = []
    for lineno, line in enumerate(_read_script().splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        for match in pattern.finditer(line):
            offenders.append(f"line {lineno}: {match.group(0)!r}")
    assert not offenders, (
        "以下變數緊貼非 ASCII 字元而未使用 ${var} 花括號，將在 macOS Bash 3.2 觸發 unbound variable：\n"
        + "\n".join(offenders)
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="需於 macOS 實機執行 hdiutil 煙霧驗證")
def test_macos_smoke_build_produces_valid_app_and_dmg(tmp_path: Path) -> None:
    smoke_version = "0.2.3-smoke"
    out_dir = tmp_path / "out"
    mount_point = tmp_path / "mnt"

    completed = subprocess.run(
        [
            str(BUILD_SCRIPT),
            "--version",
            smoke_version,
            "--out-dir",
            str(out_dir),
            "--smoke",
            "--skip-web-build",
            "--keep-app",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, (
        f"煙霧打包失敗（exit {completed.returncode}）\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )

    # 1. 驗證 .app 結構與 Info.plist
    app_bundle = out_dir / "MeetingSTT.app"
    assert app_bundle.is_dir()

    plist_path = app_bundle / "Contents" / "Info.plist"
    assert plist_path.is_file()
    plist_data = plistlib.loads(plist_path.read_bytes())
    assert plist_data["CFBundleIdentifier"] == "org.meeting-stt.desktop"
    assert plist_data["CFBundleShortVersionString"] == smoke_version
    assert plist_data["CFBundleVersion"] == smoke_version
    assert plist_data["CFBundleExecutable"] == "MeetingSTT"
    assert plist_data["CFBundlePackageType"] == "APPL"
    assert plist_data["LSUIElement"] is True
    assert plist_data["NSHighResolutionCapable"] is True

    # 2. 驗證啟動入口可執行且通過語法檢查
    launcher_bin = app_bundle / "Contents" / "MacOS" / "MeetingSTT"
    assert launcher_bin.is_file()
    assert os.access(launcher_bin, os.X_OK)
    syntax_check = subprocess.run(
        ["bash", "-n", str(launcher_bin)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax_check.returncode == 0, f"啟動入口 bash -n 失敗：{syntax_check.stderr}"

    # 3. 驗證隨附資源與無敏感／多餘檔案外洩
    resources_dir = app_bundle / "Contents" / "Resources"
    assert (resources_dir / "web_dist" / "index.html").is_file()
    assert (resources_dir / "app" / "pipeline" / "desktop" / "launcher.py").is_file()
    assert (resources_dir / "app" / "pipeline" / "desktop" / "runtime.py").is_file()
    assert (resources_dir / "app" / "meeting_pipeline.py").is_file()
    assert (resources_dir / "app" / "pyproject.toml").is_file()
    assert (resources_dir / "VERSION").read_text(encoding="utf-8").strip() == smoke_version

    assert not (resources_dir / "app" / "secrets.toml").exists()
    assert not (resources_dir / "app" / ".git").exists()
    assert not (resources_dir / "app" / "node_modules").exists()
    assert not (resources_dir / "app" / "web" / "node_modules").exists()

    # 3b. 驗證 ad-hoc 簽署有效（於安裝有 codesign 的 macOS 執行）
    import shutil

    if shutil.which("codesign"):
        verify_sign = subprocess.run(
            ["codesign", "-v", "--deep", "--strict", str(app_bundle)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert verify_sign.returncode == 0, (
            f"codesign 驗證失敗：{verify_sign.stderr or verify_sign.stdout}"
        )

    # 4. 驗證 .dmg 存在、非空，且可唯讀掛載並檢驗內容後乾淨卸載
    dmg_path = out_dir / f"MeetingSTT-{smoke_version}-arm64.dmg"
    assert dmg_path.is_file()
    assert dmg_path.stat().st_size > 0

    mount_point.mkdir(parents=True, exist_ok=True)
    attached = False
    try:
        attach = subprocess.run(
            [
                "hdiutil",
                "attach",
                "-nobrowse",
                "-readonly",
                "-mountpoint",
                str(mount_point),
                str(dmg_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert attach.returncode == 0, (
            f"hdiutil attach 失敗（exit {attach.returncode}）\n"
            f"stdout:\n{attach.stdout}\nstderr:\n{attach.stderr}"
        )
        attached = True

        mounted_app = mount_point / "MeetingSTT.app"
        mounted_apps_link = mount_point / "Applications"
        assert mounted_app.is_dir()
        assert (mounted_app / "Contents" / "Info.plist").is_file()
        assert mounted_apps_link.is_symlink()
        assert os.readlink(mounted_apps_link) == "/Applications"
    finally:
        if attached:
            detach = subprocess.run(
                ["hdiutil", "detach", str(mount_point)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            assert detach.returncode == 0, (
                f"hdiutil detach 失敗（exit {detach.returncode}）\n"
                f"stdout:\n{detach.stdout}\nstderr:\n{detach.stderr}"
            )
