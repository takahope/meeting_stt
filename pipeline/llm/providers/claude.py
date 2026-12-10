"""Claude CLI Provider（claude -p --output-format json）。"""
import json
import subprocess
from typing import Literal

from pipeline.llm.base import ProviderError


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
    ) -> str:
        """以 claude -p 呼叫，解析 JSON 中的 ``result`` 欄位。"""
        prompt = (system.strip() + "\n\n" + user) if system.strip() else user
        cmd = ["claude", "-p", prompt, "--output-format", "json"]

        try:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError:
            raise ProviderError("找不到 claude 執行檔，請確認 Claude CLI 已安裝並在 PATH 中")
        except OSError as exc:
            raise ProviderError(f"無法啟動 claude：{exc}")

        if result.returncode != 0:
            raise ProviderError(
                f"claude 結束碼 {result.returncode}：{(result.stderr or '').strip()}"
            )

        output = (result.stdout or "").strip()
        if not output:
            raise ProviderError("claude 沒有輸出任何內容")

        try:
            data = json.loads(output)
            return data["result"]
        except json.JSONDecodeError as exc:
            raise ProviderError(f"claude 輸出格式異常（非 JSON）：{exc}") from exc
        except KeyError:
            raise ProviderError(
                f"claude 輸出格式異常：缺少 'result' 欄位；實際欄位：{list(data.keys())}"
            )
