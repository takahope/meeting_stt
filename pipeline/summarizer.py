"""會議總結產生器。

預設以 agy CLI 呼叫（維持向後相容）；傳入 ``provider`` 可切換至任意 Provider。
提示詞文字（build_agy_prompt）暫時留在此處，待 ticket 07 集中至 pipeline/prompts/。
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.llm.base import Provider

# agy 1.4.2 實測（docs/notes/2026-10-19-agy-findings.md）：
# - 預設不設逾時，必須明確指定 --print-timeout
# - 不會把 stdin 當作提示詞內容，逐字稿只能放進提示詞（argv）
# - --mode plan 會產出實作計畫檔而不是摘要，不使用
AGY_PRINT_TIMEOUT = "5m"
AGY_PRINT_TIMEOUT_SEC = 300

# Linux 單一命令列參數上限為 128KiB；保留餘裕
MAX_PROMPT_BYTES = 100_000

_SUBPROCESS_GRACE_SEC = 30
_CLI_PATH = Path(__file__).resolve().parents[1] / "meeting_pipeline.py"


def build_agy_prompt(transcript_text: str) -> str:
    return (
        "你是專業的會議記錄助理。以下是一份會議逐字稿，"
        "每段以 **[開始 - 結束] [說話者]** 標示時間與說話者。"
        "請只根據逐字稿內容，不要使用任何工具，以繁體中文 Markdown 輸出以下三個章節，不要輸出其他前言或結語：\n\n"
        "## 會議核心摘要\n3 至 5 點濃縮重點。\n\n"
        "## 關鍵決議事項 (Decisions)\n會議中拍板定案的結論；若無，寫「無」。\n\n"
        "## 待辦事項清單 (Action Items)\n"
        "以 Markdown 表格呈現，欄位依序為："
        "| 負責人 (Owner) | 待辦任務內容 (Task) | 預計完成期限 (Deadline) | 來源時間戳記 (Timestamp) |。\n"
        "負責人請寫逐字稿中的說話者，並依上下文在括號內推論其姓名或角色；"
        "期限未提及時寫「未指定」；來源時間戳記必須是逐字稿中對應段落的開始時間。\n\n"
        "=== 逐字稿開始 ===\n"
        f"{transcript_text}\n"
        "=== 逐字稿結束 ==="
    )


def build_agy_command(transcript_text: str, agy_model: str | None = None) -> list[str]:
    cmd = ["agy", "-p", build_agy_prompt(transcript_text), "--print-timeout", AGY_PRINT_TIMEOUT]
    if agy_model:
        cmd += ["--model", agy_model]
    return cmd


def format_rerun_command(
    transcript_path: Path,
    agy_model: str | None = None,
    provider_spec: str | None = None,
) -> str:
    cmd = [sys.executable, str(_CLI_PATH), "--summarize-only", str(transcript_path.resolve())]
    if provider_spec is not None:
        cmd += ["--summary-llm", provider_spec]
    elif agy_model:
        cmd += ["--agy-model", agy_model]
    return shlex.join(cmd)


def generate_meeting_summary(
    transcript_path: Path,
    summary_path: Path,
    agy_model: str | None = None,
    provider: "Provider | None" = None,
) -> bool:
    """產生會議總結並寫入 summary_path（atomic replace）。

    Parameters
    ----------
    transcript_path:
        已存在的逐字稿 Markdown 檔案。
    summary_path:
        輸出目標路徑（先寫 .tmp 再 os.replace，確保不留半殘檔）。
    agy_model:
        agy model 名稱（provider=None 時使用；向後相容）。
    provider:
        若指定，使用此 Provider 取代預設 agy 路徑。

    Returns
    -------
    bool
        成功為 True；任何失敗回傳 False（不拋出例外），並在 stderr 印出
        失敗原因與可貼上的重跑指令。
    """
    transcript_text = transcript_path.read_text(encoding="utf-8")

    # ── 新式 Provider 路徑 ─────────────────────────────────────────────────
    if provider is not None:
        from pipeline.llm.base import ProviderError

        prompt = build_agy_prompt(transcript_text)  # 保留提示詞文字字節相同
        provider_spec = getattr(provider, "name", None)

        if provider.max_prompt_bytes is not None:
            prompt_bytes = len(prompt.encode("utf-8"))
            if prompt_bytes > provider.max_prompt_bytes:
                return _fail(
                    f"逐字稿過長（提示詞 {prompt_bytes} bytes，"
                    f"上限 {provider.max_prompt_bytes}）；請將逐字稿分段後各別總結",
                    transcript_path,
                    None,
                    provider_spec,
                )

        try:
            summary_text = provider.complete(system="", user=prompt)
        except ProviderError as exc:
            return _fail(str(exc), transcript_path, None, provider_spec)

        summary = summary_text.strip()
        if not summary:
            return _fail("Provider 沒有輸出任何內容", transcript_path, None, provider_spec)

        temp_path = summary_path.with_name(summary_path.name + ".tmp")
        temp_path.write_text(summary + "\n", encoding="utf-8")
        os.replace(temp_path, summary_path)
        return True

    # ── 舊式 agy 路徑（向後相容；既有測試覆蓋此路徑）────────────────────────
    cmd = build_agy_command(transcript_text, agy_model)
    prompt_bytes = len(cmd[2].encode("utf-8"))
    if prompt_bytes > MAX_PROMPT_BYTES:
        return _fail(
            f"逐字稿過長（提示詞 {prompt_bytes} bytes，上限 {MAX_PROMPT_BYTES}）；請將逐字稿分段後各別總結",
            transcript_path,
            agy_model,
        )
    try:
        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,  # agy 會嘗試讀 stdin；關掉以免被拒絕或卡住
            capture_output=True,
            text=True,
            timeout=AGY_PRINT_TIMEOUT_SEC + _SUBPROCESS_GRACE_SEC,
        )
    except FileNotFoundError:
        return _fail("找不到 agy 執行檔，請確認 Antigravity CLI 已安裝並在 PATH 中", transcript_path, agy_model)
    except subprocess.TimeoutExpired:
        return _fail("agy 執行逾時", transcript_path, agy_model)
    except OSError as exc:
        return _fail(f"無法啟動 agy：{exc}", transcript_path, agy_model)
    if result.returncode != 0:
        return _fail(
            f"agy 結束碼 {result.returncode}（可能未登入或模型名稱無效）：{(result.stderr or '').strip()}",
            transcript_path,
            agy_model,
        )
    summary = (result.stdout or "").strip()
    if not summary:
        detail = (result.stderr or "").strip()
        return _fail(
            "agy 沒有輸出任何內容" + (f"：{detail}" if detail else ""), transcript_path, agy_model
        )
    temp_path = summary_path.with_name(summary_path.name + ".tmp")
    temp_path.write_text(summary + "\n", encoding="utf-8")
    os.replace(temp_path, summary_path)
    return True


def _fail(
    reason: str,
    transcript_path: Path,
    agy_model: str | None,
    provider_spec: str | None = None,
) -> bool:
    print(
        f"[summary] 會議總結失敗：{reason}\n"
        f"已保留字幕與逐字稿。修正後可執行以下指令只重新產生總結：\n"
        f"  {format_rerun_command(transcript_path, agy_model, provider_spec)}",
        file=sys.stderr,
    )
    return False
