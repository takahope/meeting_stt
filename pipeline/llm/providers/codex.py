"""OpenAI Codex CLI Provider（codex exec）。"""
import subprocess
from typing import Literal

from pipeline.llm.base import ProviderError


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
    ) -> str:
        """以 codex exec 呼叫，讀取 stdout 最終訊息。"""
        prompt = (system.strip() + "\n\n" + user) if system.strip() else user
        cmd = ["codex", "exec", prompt]

        try:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError:
            raise ProviderError("找不到 codex 執行檔，請確認 OpenAI Codex CLI 已安裝並在 PATH 中")
        except OSError as exc:
            raise ProviderError(f"無法啟動 codex：{exc}")

        if result.returncode != 0:
            raise ProviderError(
                f"codex 結束碼 {result.returncode}：{(result.stderr or '').strip()}"
            )

        output = (result.stdout or "").strip()
        if not output:
            raise ProviderError("codex 沒有輸出任何內容")
        return output
