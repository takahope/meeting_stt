"""Antigravity CLI Provider（agy -p）。

agy 1.4.2 實測確認的怪癖（docs/notes/2026-10-19-agy-findings.md）：
- 提示詞必須放在 argv，不讀 stdin
- 預設無逾時，必須明確指定 --print-timeout
- 空白 stdout + 結束碼 0 視為失敗（headless 模式拒絕工具權限）
- --mode plan 產出計畫檔而非摘要，不使用
"""
from __future__ import annotations

import subprocess
from typing import Callable, Literal

from pipeline.cancellation import CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.providers._cli import run_cli_subprocess
from pipeline.llm.retry import AttemptProgress

AGY_PRINT_TIMEOUT = "5m"
AGY_PRINT_TIMEOUT_SEC = 300
_SUBPROCESS_GRACE_SEC = 30


class AgyProvider:
    """Antigravity CLI（agy -p）Provider。locality = cloud。"""

    locality: Literal["local", "cloud"] = "cloud"
    max_prompt_bytes: int | None = 100_000

    def __init__(self, model: str | None = None) -> None:
        self._model = model
        self.name: str = f"agy:{model}" if model else "agy"

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """以 agy -p 呼叫，回傳 stdout。失敗時拋出 ProviderError。"""
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        # agy 不支援 system/user 分離；合併為單一提示詞
        prompt = (system.strip() + "\n\n" + user) if system.strip() else user
        prompt_bytes = len(prompt.encode("utf-8"))
        if self.max_prompt_bytes is not None and prompt_bytes > self.max_prompt_bytes:
            raise ProviderError(
                f"提示詞過長（{prompt_bytes} bytes，上限 {self.max_prompt_bytes}）；"
                f"請將逐字稿分段後各別總結"
            )

        cmd = ["agy", "-p", prompt, "--print-timeout", AGY_PRINT_TIMEOUT]
        if self._model:
            cmd += ["--model", self._model]

        return run_cli_subprocess(
            cmd,
            cli_label="agy",
            not_found_message="找不到 agy 執行檔，請確認 Antigravity CLI 已安裝並在 PATH 中",
            popen_fn=subprocess.Popen,
            timeout_sec=AGY_PRINT_TIMEOUT_SEC + _SUBPROCESS_GRACE_SEC,
            nonzero_message=lambda code, err: (
                f"agy 結束碼 {code}（可能未登入或模型名稱無效）：{err}"
            ),
            empty_output_message=lambda err: (
                "agy 沒有輸出任何內容" + (f"：{err}" if err else "")
            ),
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )
