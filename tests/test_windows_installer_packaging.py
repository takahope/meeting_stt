"""Windows Per-User Inno Setup 安裝腳本與 PowerShell 建置管線之靜態結構與安全不變量測試。"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pipeline.desktop import launcher as desktop_launcher
from pipeline.desktop import runtime as desktop_runtime

REPO_ROOT = Path(__file__).resolve().parent.parent
ISS_PATH = REPO_ROOT / "packaging" / "windows" / "MeetingSTT.iss"
PS1_PATH = REPO_ROOT / "packaging" / "windows" / "build_installer.ps1"


def _read_utf8_with_bom(path: Path) -> tuple[bytes, str]:
    raw = path.read_bytes()
    return raw, raw.decode("utf-8-sig")


def _parse_iss_sections(text: str) -> dict[str, list[str]]:
    """將 .iss 檔案解析為區塊字典（保留原始行以利註解剝離）。"""
    sections: dict[str, list[str]] = {"__header__": []}
    current = "__header__"
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and len(stripped) > 2:
            current = stripped[1:-1].strip()
            sections.setdefault(current, [])
            continue
        sections[current].append(line)
    return sections


def _strip_ini_comments(lines: list[str]) -> list[str]:
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        result.append(stripped)
    return result


def _strip_pascal_comments(lines: list[str]) -> str:
    """剝離 Pascal Script 中的 ``//`` 與 ``(* ... *)`` 註解（保留單引號字串內容）。"""
    cleaned_lines: list[str] = []
    in_paren_comment = False
    for line in lines:
        out: list[str] = []
        i = 0
        in_quote = False
        n = len(line)
        while i < n:
            if in_paren_comment:
                if line[i : i + 2] == "*)":
                    in_paren_comment = False
                    i += 2
                else:
                    i += 1
                continue
            if in_quote:
                ch = line[i]
                out.append(ch)
                if ch == "'":
                    if i + 1 < n and line[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    in_quote = False
                i += 1
                continue
            if line[i : i + 2] == "//":
                break
            if line[i : i + 2] == "(*":
                in_paren_comment = True
                i += 2
                continue
            if line[i] == "'":
                in_quote = True
            out.append(line[i])
            i += 1
        cleaned_lines.append("".join(out))
    return "\n".join(cleaned_lines)


def _strip_ps_comments(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _extract_iss_kv(lines: list[str]) -> dict[str, str]:
    kv: dict[str, str] = {}
    for line in _strip_ini_comments(lines):
        if "=" in line:
            key, val = line.split("=", 1)
            kv[key.strip()] = val.strip()
    return kv


def _extract_iss_param(entry_line: str) -> str:
    match = re.search(r'Parameters:\s*"((?:""|[^"])*)"', entry_line)
    assert match, f"找不到 Parameters 欄位：{entry_line}"
    return match.group(1).replace('""', '"')


def _extract_long_flags(param_str: str) -> set[str]:
    return set(re.findall(r"--[a-z][a-z0-9-]*", param_str))


def _parser_option_strings(parser) -> set[str]:
    return {opt for action in parser._actions for opt in action.option_strings if opt.startswith("--")}


def _subcommand_option_strings(parser, subcommand: str) -> set[str]:
    subparsers_action = next(
        action for action in parser._actions if hasattr(action, "choices") and isinstance(action.choices, dict)
    )
    sub_parser = subparsers_action.choices[subcommand]
    return _parser_option_strings(sub_parser)


def test_packaging_files_exist_with_utf8_bom() -> None:
    for path in (ISS_PATH, PS1_PATH):
        assert path.is_file(), f"缺少打包檔案：{path}"
        raw, _ = _read_utf8_with_bom(path)
        assert raw.startswith(b"\xef\xbb\xbf"), (
            f"{path.name} 必須使用 UTF-8 BOM 編碼，以避免 Windows PowerShell 5.1 / Inno Setup 6 繁體中文亂碼"
        )


def test_iss_per_user_and_version_parameterization() -> None:
    _, text = _read_utf8_with_bom(ISS_PATH)
    sections = _parse_iss_sections(text)

    header = "\n".join(sections["__header__"])
    for macro in ("MyAppVersion", "StageDir", "OutputDir", "CudaIndexUrl"):
        assert f"#ifndef {macro}" in header
        assert f"#define {macro}" in header

    setup = _extract_iss_kv(sections["Setup"])
    assert setup.get("PrivilegesRequired") == "lowest"
    assert setup.get("DefaultDirName") == r"{localappdata}\Programs\MeetingSTT"
    assert "{autopf}" not in text.lower()
    assert "{pf}" not in text.lower()
    assert "{pf64}" not in text.lower()
    assert "{pf32}" not in text.lower()
    assert setup.get("OutputBaseFilename") == "MeetingSTT-Setup-{#MyAppVersion}"
    assert setup.get("OutputDir") == "{#OutputDir}"
    assert setup.get("ArchitecturesAllowed") == "x64compatible"
    assert setup.get("AppId", "").startswith("{{") and setup["AppId"].endswith("}")

    # 不得引用不存在的 SetupIconFile，避免 iscc.exe 編譯失敗
    if "SetupIconFile" in setup:
        icon_file = ISS_PATH.parent / setup["SetupIconFile"]
        assert icon_file.is_file(), f"SetupIconFile 指向不存在的檔案：{icon_file}"


def test_iss_shortcuts_and_run_flags_match_desktop_clis() -> None:
    _, text = _read_utf8_with_bom(ISS_PATH)
    sections = _parse_iss_sections(text)

    launcher_flags = _parser_option_strings(desktop_launcher.build_parser())
    runtime_parser = desktop_runtime.build_parser()
    sync_flags = _subcommand_option_strings(runtime_parser, "sync")
    install_gpu_flags = _subcommand_option_strings(runtime_parser, "install-gpu")

    icon_lines = _strip_ini_comments(sections["Icons"])
    assert len(icon_lines) >= 2, "應至少包含開始功能表與可選桌面捷徑"
    for line in icon_lines:
        assert "pythonw.exe" in line or "{#MyAppExeName}" in line
        assert "python.exe\"" not in line.lower().split("parameters:")[0]
        params = _extract_iss_param(line)
        assert "-m pipeline.desktop.launcher" in params
        used_flags = _extract_long_flags(params)
        unknown = used_flags - launcher_flags
        assert not unknown, f"捷徑使用未定義的 launcher CLI 參數：{unknown}"
        assert "--base-python-path" in used_flags, "捷徑應使用 --base-python-path 以免覆寫後端 .venv"
        assert "--python-path" not in used_flags, "捷徑不可使用 --python-path 覆寫後端執行檔"

    run_lines = _strip_ini_comments(sections["Run"])
    gpu_entries = [l for l in run_lines if "pipeline.desktop.runtime install-gpu" in l]
    launch_entries = [l for l in run_lines if "pipeline.desktop.launcher" in l]
    code = _strip_pascal_comments(sections["Code"])

    # runtime sync 已改為於 [Code] CurStepChanged(ssPostInstall) 檢查結束碼並提示錯誤日誌
    assert "CurStepChanged" in code
    assert "ssPostInstall" in code
    assert "pipeline.desktop.runtime sync" in code
    assert "MsgBox" in code
    assert "sync.log" in code
    sync_code_match = re.search(r"-m pipeline\.desktop\.runtime sync[^']*", code)
    assert sync_code_match is not None
    sync_flags_used = _extract_long_flags(sync_code_match.group(0))
    assert not (sync_flags_used - sync_flags), f"sync 參數不符：{sync_flags_used - sync_flags}"
    assert "--app-dir" in sync_flags_used
    assert "--app-version" in sync_flags_used

    assert len(gpu_entries) == 1, "應包含可選 GPU 套件 install-gpu 步驟"
    assert len(launch_entries) == 1, "應包含安裝完成後立即啟動桌面啟動器步驟"

    gpu_entry = gpu_entries[0]
    gpu_params = _extract_iss_param(gpu_entry)
    gpu_flags_used = _extract_long_flags(gpu_params)
    assert not (gpu_flags_used - install_gpu_flags), f"install-gpu 參數不符：{gpu_flags_used - install_gpu_flags}"
    assert "--app-dir" in gpu_flags_used
    assert "--cuda-index-url" in gpu_flags_used
    assert "{#CudaIndexUrl}" in gpu_params
    assert "postinstall" in gpu_entry
    assert "skipifsilent" in gpu_entry
    assert "unchecked" in gpu_entry

    launch_entry = launch_entries[0]
    assert "pythonw.exe" in launch_entry or "{#MyAppExeName}" in launch_entry
    launch_flags_used = _extract_long_flags(_extract_iss_param(launch_entry))
    assert not (launch_flags_used - launcher_flags), f"launch 參數不符：{launch_flags_used - launcher_flags}"
    assert "--base-python-path" in launch_flags_used
    assert "--python-path" not in launch_flags_used
    assert "--skip-sync" in launch_flags_used
    assert "postinstall" in launch_entry
    assert "nowait" in launch_entry


def test_iss_nvidia_smi_detection_drives_gpu_checkbox() -> None:
    _, text = _read_utf8_with_bom(ISS_PATH)
    sections = _parse_iss_sections(text)
    code = _strip_pascal_comments(sections["Code"])

    assert "function HasNvidiaGpu(): Boolean;" in code
    assert "nvidia-smi" in code
    assert "procedure CurPageChanged(CurPageID: Integer);" in code
    assert "wpFinished" in code
    assert "WizardForm.RunList.Checked" in code
    assert "HasNvidiaGpu()" in code


def test_iss_uninstall_protects_user_data_and_only_optionally_deletes_runtime() -> None:
    _, text = _read_utf8_with_bom(ISS_PATH)
    sections = _parse_iss_sections(text)

    # 不應存在任何未經使用者確認的 [UninstallDelete] 刪除使用者資料
    uninstall_delete_lines = _strip_ini_comments(sections.get("UninstallDelete", []))
    forbidden_targets = (
        r".config\meeting-stt",
        ".config/meeting-stt",
        r".local\share\meeting-stt",
        ".local/share/meeting-stt",
        "secrets.toml",
        "config.toml",
    )
    for line in uninstall_delete_lines:
        lower = line.lower()
        for target in forbidden_targets:
            assert target not in lower, f"[UninstallDelete] 嚴禁刪除：{target}"

    code = _strip_pascal_comments(sections["Code"])
    assert "procedure CurUninstallStepChanged" in code
    assert "usPostUninstall" in code
    assert "not UninstallSilent" in code
    assert "MB_DEFBUTTON2" in code
    assert "IDYES" in code

    deltree_calls = re.findall(r"DelTree\s*\(([^)]+)\)", code, flags=re.IGNORECASE)
    assert len(deltree_calls) == 1, f"解除安裝僅允許單一可選 runtime DelTree 呼叫，實際：{deltree_calls}"
    assert r"{localappdata}\MeetingSTT\runtime" in code

    lower_code = code.lower()
    for target in (
        r".config\meeting-stt",
        ".config/meeting-stt",
        r".local\share\meeting-stt",
        ".local/share/meeting-stt",
    ):
        assert target not in lower_code, f"解除安裝程式碼嚴禁參照或刪除使用者目錄：{target}"


def test_iss_and_ps1_contain_no_personal_paths_or_secrets() -> None:
    for path in (ISS_PATH, PS1_PATH):
        _, text = _read_utf8_with_bom(path)
        assert "/Users/" not in text, f"{path.name} 不得包含個人路徑 /Users/"
        assert "C:\\Users\\" not in text, f"{path.name} 不得包含個人路徑 C:\\Users\\"
        assert not re.search(r"hf_[A-Za-z0-9]{20,}", text), f"{path.name} 不得包含明文 HF Token"
        assert not re.search(r"AIza[0-9A-Za-z\-_]{20,}", text), f"{path.name} 不得包含明文 Google API Key"
        assert not re.search(r"sk-[A-Za-z0-9]{20,}", text), f"{path.name} 不得包含明文 OpenAI Key"


def test_build_installer_ps1_structure_and_invariants() -> None:
    _, text = _read_utf8_with_bom(PS1_PATH)
    active = _strip_ps_comments(text)

    assert '$ErrorActionPreference = "Stop"' in active

    for param in (
        "$Version",
        "$OutDir",
        "$WorkDir",
        "$CudaIndexUrl",
        "$PythonStandaloneVersion",
        "$PythonStandaloneTag",
        "$PythonStandaloneSha256",
        "$UvVersion",
        "$UvSha256",
        "$FfmpegUrl",
        "$FfmpegSha256",
        "$SkipWebBuild",
        "$SkipBinaryDownload",
        "$IsccPath",
    ):
        assert param in active, f"build_installer.ps1 缺少參數：{param}"

    # 預設輸出與暫存目錄位於 build\windows（已在 .gitignore）
    assert r"build\windows\stage" in active
    assert r"build\windows\dist" in active

    # 編譯前端並確認 index.html
    assert "npm run build" in active
    assert "index.html" in active

    # 下載固定來源之 python-build-standalone、uv、ffmpeg 與 SHA-256 驗證
    assert "python-build-standalone" in active
    assert "install_only" in active
    assert "uv-x86_64-pc-windows-msvc.zip" in active
    assert "ffmpeg.exe" in active and "ffprobe.exe" in active
    assert "Get-FileHash -Algorithm SHA256" in active

    # 預先安裝基礎雲端啟動依賴（win-cloud, desktop），絕不含 cuda/torch/mac
    assert "[win-cloud,desktop]" in active
    install_lines = [line for line in active.splitlines() if "pip install" in line]
    assert install_lines, "應使用 uv pip install 安裝基礎雲端依賴"
    for line in install_lines:
        lower = line.lower()
        assert "cuda" not in lower
        assert "torch" not in lower
        assert "[mac]" not in lower

    # 呼叫 iscc.exe 並傳遞必要 /D 巨集
    assert "iscc.exe" in active.lower()
    for macro in ("/DMyAppVersion=", "/DStageDir=", "/DOutputDir=", "/DCudaIndexUrl="):
        assert macro in active, f"iscc 呼叫缺少巨集參數：{macro}"

    # 檢查排除清單與原生 tar.exe 偏好及暫存區 pyproject.toml 版本同步
    for excluded in ('".env"', '".env.*"', '".DS_Store"'):
        assert excluded in active, f"build_installer.ps1 缺少排除項目：{excluded}"
    assert r"System32\tar.exe" in active
    assert "pyproject.toml" in active and "pep440Pattern" in active

    # 檢查原生命令結束碼
    assert "$LASTEXITCODE" in active


def test_build_installer_ps1_syntax_with_pwsh_if_available() -> None:
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        pytest.skip("本機未安裝 pwsh，略過 PowerShell 語法解析檢查")

    escaped_ps1_path = str(PS1_PATH).replace("'", "''")
    script = (
        "$errors = $null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped_ps1_path}', [ref]$null, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.ToString() }; exit 1 }"
    )
    completed = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, f"PowerShell 語法解析失敗：{completed.stderr or completed.stdout}"
