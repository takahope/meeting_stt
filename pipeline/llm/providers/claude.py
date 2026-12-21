"""Claude CLI Provider（claude -p --output-format json）。"""
from __future__ import annotations

import json
import subprocess
from typing import Callable, Literal

from pipeline.cancellation import CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.providers._cli import run_cli_subprocess
from pipeline.llm.retry import AttemptProgress


class ClaudeProvider:
    """Claude CLI（``claude -p --output-format json``）Provider。locality = cloud。"""

    name: str = "claude"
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
        """以 claude -p 呼叫，解析 JSON 中的 ``result`` 欄位。"""
        prompt = (system.strip() + "\n\n" + user) if system.strip() else user
        cmd = ["claude", "-p", prompt, "--output-format", "json"]

        output = run_cli_subprocess(
            cmd,
            cli_label="claude",
            not_found_message="找不到 claude 執行檔，請確認 Claude CLI 已安裝並在 PATH 中",
            popen_fn=subprocess.Popen,
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )

        try:
            data = json.loads(output)
            return data["result"]
        except json.JSONDecodeError as exc:
            raise ProviderError(f"claude 輸出格式異常（非 JSON）：{exc}") from exc
        except KeyError:
            raise ProviderError(
                f"claude 輸出格式異常：缺少 'result' 欄位；實際欄位：{list(data.keys())}"
            )
