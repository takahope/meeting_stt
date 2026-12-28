"""雙平台 GitHub Actions 建置工作流程與桌面安裝檔發行指南之靜態驗證測試。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "build-installers.yml"
GUIDE_PATH = REPO_ROOT / "docs" / "notes" / "desktop-installer-guide.md"
WINDOWS_SETUP_PATH = REPO_ROOT / "docs" / "notes" / "windows-setup.md"
WIN_SCRIPT_PATH = REPO_ROOT / "packaging" / "windows" / "build_installer.ps1"
MAC_SCRIPT_PATH = REPO_ROOT / "packaging" / "macos" / "build_dmg.sh"

_SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|hf_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z]{20,}|ghp_[0-9A-Za-z]{20,})"
)


def _load_workflow() -> dict[str, Any]:
    assert WORKFLOW_PATH.is_file(), f"找不到工作流程檔案：{WORKFLOW_PATH}"
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "GitHub Actions YAML 頂層必須為物件"
    return data


def _workflow_triggers(data: dict[str, Any]) -> dict[str, Any]:
    # PyYAML 1.1 會將未加引號的 `on` 鍵解析為布林值 True
    triggers = data.get("on")
    if triggers is None:
        triggers = data.get(True)
    assert isinstance(triggers, dict), "工作流程必須定義 on 觸發條件"
    return triggers


def _collect_run_blocks(data: dict[str, Any]) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    jobs = data.get("jobs", {})
    assert isinstance(jobs, dict)
    for job_name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        for idx, step in enumerate(job.get("steps", [])):
            if isinstance(step, dict) and "run" in step:
                label = f"{job_name}.steps[{idx}] ({step.get('name', '')})"
                blocks.append((label, str(step["run"])))
    return blocks


def test_node24_actions_and_web_build() -> None:
    versions = {
        "actions/checkout": "v6",
        "actions/setup-python": "v6",
        "actions/setup-node": "v6",
        "actions/upload-artifact": "v6",
        "actions/download-artifact": "v7",
    }
    for job in _load_workflow()["jobs"].values():
        for step in job["steps"]:
            action, _, version = step.get("uses", "").partition("@")
            if action in versions:
                assert version == versions[action], action
            if action == "actions/setup-node":
                assert str(step["with"]["node-version"]) == "24"


def test_workflow_triggers_and_minimal_permissions() -> None:
    data = _load_workflow()
    triggers = _workflow_triggers(data)

    assert "workflow_dispatch" in triggers, "必須支援手動觸發 workflow_dispatch"
    dispatch_inputs = triggers["workflow_dispatch"].get("inputs", {})
    assert "version" in dispatch_inputs, "workflow_dispatch 必須提供 version 參數"
    assert "cuda_index_url" in dispatch_inputs, "workflow_dispatch 必須提供 cuda_index_url 參數"
    assert "cu124" in str(dispatch_inputs["cuda_index_url"].get("default", ""))
    assert "publish_release" in dispatch_inputs, "workflow_dispatch 必須提供 publish_release 開關"
    assert dispatch_inputs["publish_release"].get("type") == "boolean"
    assert dispatch_inputs["publish_release"].get("default") is False

    assert "push" in triggers, "必須支援標籤推送觸發 push"
    tags = triggers["push"].get("tags", [])
    assert "v*" in tags, f"push.tags 必須包含 'v*'，實際：{tags}"

    permissions = data.get("permissions")
    assert permissions == {"contents": "read"}, (
        f"工作流程權限必須保持最小集合 contents: read，實際：{permissions}"
    )


def test_workflow_test_gate_and_dual_platform_build_jobs() -> None:
    data = _load_workflow()
    jobs = data.get("jobs", {})

    # 1. 打包前測試閘門
    assert "test" in jobs, "必須包含 test 測試閘門工作"
    test_job = jobs["test"]
    assert test_job.get("runs-on") == "ubuntu-latest"
    test_runs = "\n".join(str(step.get("run", "")) for step in test_job.get("steps", []))
    assert "pytest" in test_runs, "test 工作必須執行後端 pytest"
    assert "win-cloud" in test_runs and "desktop" in test_runs
    assert "npm ci" in test_runs, "test 工作必須執行 npm ci"
    assert "npm test" in test_runs, "test 工作必須執行前端 npm test"
    assert "npm run build" in test_runs, "test 工作必須執行前端 npm run build"

    # 2. Windows 建置工作
    assert "build-windows" in jobs, "必須包含 build-windows 工作"
    win_job = jobs["build-windows"]
    assert win_job.get("runs-on") == "windows-latest"
    assert win_job.get("needs") == "test" or "test" in (win_job.get("needs") or [])
    win_steps = win_job.get("steps", [])
    win_runs = "\n".join(str(step.get("run", "")) for step in win_steps)
    assert "innosetup" in win_runs.lower(), "build-windows 必須確保安裝 Inno Setup"
    assert "packaging/windows/build_installer.ps1" in win_runs

    win_uploads = [s for s in win_steps if str(s.get("uses", "")).startswith("actions/upload-artifact@v6")]
    assert len(win_uploads) == 1, "build-windows 必須透過 upload-artifact@v6 上傳安裝檔"
    win_with = win_uploads[0].get("with", {})
    assert str(win_with.get("path", "")).splitlines()[0].endswith("*.exe")
    assert win_with.get("if-no-files-found") == "error"
    assert win_with.get("retention-days") == 30
    assert "MeetingSTT-Setup-" in str(win_with.get("name", ""))
    assert ".exe" in str(win_with.get("name", ""))

    # 3. macOS Apple Silicon 建置工作
    assert "build-macos" in jobs, "必須包含 build-macos 工作"
    mac_job = jobs["build-macos"]
    assert mac_job.get("runs-on") == "macos-15"
    assert mac_job.get("needs") == "test" or "test" in (mac_job.get("needs") or [])
    mac_steps = mac_job.get("steps", [])
    mac_runs = "\n".join(str(step.get("run", "")) for step in mac_steps)
    assert "ffmpeg" in mac_runs and "ffprobe" in mac_runs
    assert "packaging/macos/build_dmg.sh" in mac_runs

    mac_uploads = [s for s in mac_steps if str(s.get("uses", "")).startswith("actions/upload-artifact@v6")]
    assert len(mac_uploads) == 1, "build-macos 必須透過 upload-artifact@v6 上傳 .dmg"
    mac_with = mac_uploads[0].get("with", {})
    assert str(mac_with.get("path", "")).splitlines()[0].endswith("*.dmg")
    assert mac_with.get("if-no-files-found") == "error"
    assert mac_with.get("retention-days") == 30
    assert "MeetingSTT-" in str(mac_with.get("name", ""))
    assert "-arm64.dmg" in str(mac_with.get("name", ""))


def test_workflow_release_job_draft_and_permissions() -> None:
    data = _load_workflow()
    jobs = data.get("jobs", {})

    # 建置與測試工作不可覆寫權限（繼承頂層唯讀 contents: read）
    for readonly_job in ("test", "build-windows", "build-macos"):
        assert "permissions" not in jobs[readonly_job], (
            f"{readonly_job} 不應覆寫頂層唯讀 permissions"
        )

    assert "release" in jobs, "必須包含 release 工作"
    rel_job = jobs["release"]
    assert rel_job.get("runs-on") == "ubuntu-latest"
    needs = rel_job.get("needs") or []
    assert "build-windows" in needs and "build-macos" in needs
    assert rel_job.get("permissions") == {"contents": "write"}, (
        "僅 release 工作可宣告最小寫入權限 contents: write"
    )

    rel_if = str(rel_job.get("if", ""))
    assert "refs/tags/v" in rel_if, "release 條件必須限定 v* 標籤推送"
    assert "inputs.publish_release" in rel_if, "release 條件必須支援手動 publish_release 開關"

    rel_steps = rel_job.get("steps", [])
    downloads = [s for s in rel_steps if str(s.get("uses", "")).startswith("actions/download-artifact@v7")]
    assert len(downloads) == 1, "release 工作必須透過 download-artifact@v7 下載產物"
    assert downloads[0].get("with", {}).get("merge-multiple") is True

    rel_runs = "\n".join(str(s.get("run", "")) for s in rel_steps)
    for token in (
        "SHA256SUMS.txt",
        "--draft",
        "--generate-notes",
        "--prerelease",
        "gh release create",
        "Licenses.zip",
        "--repo",
        "ThirdParty-Sources.zip",
    ):
        assert token in rel_runs, f"release 工作缺少必要邏輯：{token}"


def test_workflow_invocations_match_actual_script_parameters() -> None:
    data = _load_workflow()
    jobs = data["jobs"]

    win_script = WIN_SCRIPT_PATH.read_text(encoding="utf-8-sig")
    mac_script = MAC_SCRIPT_PATH.read_text(encoding="utf-8")

    # 驗證 Windows 呼叫參數存在於 build_installer.ps1 param(...)
    win_runs = "\n".join(str(s.get("run", "")) for s in jobs["build-windows"]["steps"])
    win_cmd_lines = [line for line in win_runs.splitlines() if "build_installer.ps1" in line]
    assert win_cmd_lines, "找不到呼叫 build_installer.ps1 的指令"
    win_args = win_cmd_lines[0].split("build_installer.ps1", 1)[1]
    win_flags = re.findall(r"-([A-Z][A-Za-z0-9]+)", win_args)
    assert {"Version", "CudaIndexUrl", "OutDir"}.issubset(set(win_flags))
    assert "pwsh -NoProfile -ExecutionPolicy Bypass -File" not in win_cmd_lines[0]
    assert "& packaging/windows/build_installer.ps1" in win_cmd_lines[0]
    for flag in win_flags:
        assert f"${flag}" in win_script, f"build_installer.ps1 未定義參數 -{flag}"

    # 驗證 macOS 呼叫參數存在於 build_dmg.sh 選項解析
    mac_runs = "\n".join(str(s.get("run", "")) for s in jobs["build-macos"]["steps"])
    match = re.search(r"build_dmg\.sh(.*?)(?:\n\n|\Z)", mac_runs, flags=re.DOTALL)
    assert match, "找不到呼叫 build_dmg.sh 的指令"
    mac_flags = re.findall(r"--([a-z][a-z0-9-]*)", match.group(1))
    assert {"version", "out-dir", "ffmpeg-bin", "ffprobe-bin"}.issubset(set(mac_flags))
    for flag in mac_flags:
        assert f"--{flag}" in mac_script, f"build_dmg.sh 未支援參數 --{flag}"


def test_workflow_avoids_script_injection_and_secrets_and_personal_paths() -> None:
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    data = _load_workflow()

    # 禁止在 run: 區塊直接插值不可信輸入（須透過 env: 傳遞）
    for label, run_script in _collect_run_blocks(data):
        assert "${{ inputs." not in run_script, f"{label} 不可直接於 run: 插值 inputs.*"
        assert "${{ github.event." not in run_script, f"{label} 不可直接於 run: 插值 github.event.*"
        assert "${{ github.ref" not in run_script, f"{label} 不可直接於 run: 插值 github.ref*"
        assert "${{ steps." not in run_script, f"{label} 建議透過 env: 傳遞 steps.* 輸出"

    assert "/Users/" not in raw, "工作流程不可包含個人絕對路徑 /Users/"
    assert "C:\\Users\\" not in raw, "工作流程不可包含個人絕對路徑 C:\\Users\\"
    assert not _SECRET_PATTERN.search(raw), "工作流程疑似包含明文金鑰或權杖"


@pytest.mark.parametrize("path", [GUIDE_PATH, WINDOWS_SETUP_PATH])
def test_docs_contain_no_secrets(path: Path) -> None:
    assert path.is_file(), f"找不到文件：{path}"
    text = path.read_text(encoding="utf-8")
    assert not _SECRET_PATTERN.search(text), f"{path.name} 疑似包含明文金鑰或權杖"


def test_desktop_installer_guide_content_and_cross_links() -> None:
    guide = GUIDE_PATH.read_text(encoding="utf-8")
    win_setup = WINDOWS_SETUP_PATH.read_text(encoding="utf-8")

    # 指南本身不包含硬編碼個人家目錄路徑
    assert "/Users/" not in guide, "desktop-installer-guide.md 不可包含 /Users/"
    assert "C:\\Users\\" not in guide, "desktop-installer-guide.md 不可包含 C:\\Users\\"

    # 互相連結
    assert "windows-setup.md" in guide, "發行指南必須連結至 windows-setup.md"
    assert "desktop-installer-guide.md" in win_setup, "windows-setup.md 必須連結至 desktop-installer-guide.md"

    # 必要主題檢查
    for keyword in (
        "SmartScreen",
        "其他資訊",
        "仍要執行",
        "打開",
        "強制打開",
        "開啟工作台",
        "查看日誌",
        "安裝／修復本機 GPU 套件",
        "結束",
        "8765",
        "8799",
        "nvidia-smi",
        "覆蓋升級",
        "保留",
        "絕不刪除",
        "secrets.toml",
        ".config/meeting-stt",
        ".local/share/meeting-stt",
        "127.0.0.1",
        "local-only",
        "allow-cloud",
        "不含商業程式碼簽章",
    ):
        assert keyword in guide, f"desktop-installer-guide.md 缺少必要說明關鍵字：{keyword}"


def test_draft_update_requires_both_manual_options() -> None:
    data = _load_workflow()
    inputs = _workflow_triggers(data)["workflow_dispatch"]["inputs"]
    for key in ("publish_release", "update_draft"):
        assert inputs[key]["type"] == "boolean" and inputs[key]["default"] is False
    job = data["jobs"]["release"]
    assert "inputs.publish_release == true" in job["if"]
    step = next(s for s in job["steps"] if s.get("id") == "draft")
    assert "github.event_name == 'workflow_dispatch' && inputs.update_draft == true" in step["env"]["UPDATE_DRAFT"]
    create = next(s for s in job["steps"] if "gh release create" in s.get("run", ""))
    assert create["if"] == "steps.draft.outputs.updated != 'true'"
