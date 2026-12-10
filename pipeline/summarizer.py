"""會議總結產生器。

提示詞文字集中存放於 ``pipeline/prompts/summary.md``；
``generate_meeting_summary`` 一律透過 Provider 介面呼叫 LLM，
預設建立 ``AgyProvider``（agy CLI）。
"""
from __future__ import annotations

import os
import shlex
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

# Linux 單一命令列參數上限為 128KiB；保留餘裕（與 AgyProvider.max_prompt_bytes 保持一致）
MAX_PROMPT_BYTES = 100_000

_CLI_PATH = Path(__file__).resolve().parents[1] / "meeting_pipeline.py"


def build_agy_prompt(transcript_text: str) -> str:
    """建立總結提示詞（從 pipeline/prompts/summary.md 讀取範本）。"""
    from pipeline.prompts import render
    return render("summary.md", transcript_text=transcript_text)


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
        agy model 名稱；未傳入 provider 時建立預設 AgyProvider（向後相容）。
    provider:
        若指定，使用此 Provider；否則自動建立 AgyProvider(model=agy_model)。

    Returns
    -------
    bool
        成功為 True；任何失敗回傳 False（不拋出例外），並在 stderr 印出
        失敗原因與可貼上的重跑指令。
    """
    from pipeline.llm.base import ProviderError

    # 未明確指定 Provider 時，以 AgyProvider 作為預設後端
    # 此路徑的失敗訊息沿用 --agy-model 重跑格式（向後相容）
    _implicit_agy = provider is None
    if _implicit_agy:
        from pipeline.llm.providers.agy import AgyProvider
        provider = AgyProvider(model=agy_model)
        provider_spec: str | None = None  # 重跑指令用 --agy-model
    else:
        agy_model = None  # 明確 Provider 不用 --agy-model
        provider_spec = getattr(provider, "name", None)

    transcript_text = transcript_path.read_text(encoding="utf-8")
    prompt = build_agy_prompt(transcript_text)

    if provider.max_prompt_bytes is not None:
        prompt_bytes = len(prompt.encode("utf-8"))
        if prompt_bytes > provider.max_prompt_bytes:
            return _fail(
                f"逐字稿過長（提示詞 {prompt_bytes} bytes，"
                f"上限 {provider.max_prompt_bytes}）；請將逐字稿分段後各別總結",
                transcript_path,
                agy_model,
                provider_spec,
            )

    try:
        summary_text = provider.complete(system="", user=prompt)
    except ProviderError as exc:
        return _fail(str(exc), transcript_path, agy_model, provider_spec)

    summary = summary_text.strip()
    if not summary:
        return _fail("Provider 沒有輸出任何內容", transcript_path, agy_model, provider_spec)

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
