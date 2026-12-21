"""OpenAI Codex CLI Provider（codex exec）。"""
from __future__ import annotations

import subprocess
from typing import Callable, Literal

from pipeline.cancellation import CancelToken
from pipeline.llm.providers._cli import run_cli_subprocess
from pipeline.llm.retry import AttemptProgress


class CodexProvider:
    """Codex CLI（``codex exec``）Provider。locality = cloud。"""

    name: str = "codex"
    locality: Literal["local", "cloud"] = "cloud"
    max_prompt_bytes: int | None = None

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """以 codex exec 呼叫，讀取 stdout 最終訊息。"""
        prompt = (system.strip() + "\n\n" + user) if system.strip() else user
        cmd = ["codex", "exec", prompt]

        return run_cli_subprocess(
            cmd,
            cli_label="codex",
            not_found_message="找不到 codex 執行檔，請確認 OpenAI Codex CLI 已安裝並在 PATH 中",
            popen_fn=subprocess.Popen,
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )
