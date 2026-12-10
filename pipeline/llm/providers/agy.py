"""Antigravity CLI Provider（agy -p）。

agy 1.4.2 實測確認的怪癖（docs/notes/2026-10-19-agy-findings.md）：
- 提示詞必須放在 argv，不讀 stdin
- 預設無逾時，必須明確指定 --print-timeout
- 空白 stdout + 結束碼 0 視為失敗（headless 模式拒絕工具權限）
- --mode plan 產出計畫檔而非摘要，不使用
"""
import subprocess
from typing import Literal

from pipeline.llm.base import ProviderError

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
    ) -> str:
        """以 agy -p 呼叫，回傳 stdout。失敗時拋出 ProviderError。"""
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

        try:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,  # agy 會嘗試讀 stdin；關掉以免被拒絕或卡住
                capture_output=True,
                text=True,
                timeout=AGY_PRINT_TIMEOUT_SEC + _SUBPROCESS_GRACE_SEC,
            )
        except FileNotFoundError:
            raise ProviderError(
                "找不到 agy 執行檔，請確認 Antigravity CLI 已安裝並在 PATH 中"
            )
        except subprocess.TimeoutExpired:
            raise ProviderError("agy 執行逾時")
        except OSError as exc:
            raise ProviderError(f"無法啟動 agy：{exc}")

        if result.returncode != 0:
            raise ProviderError(
                f"agy 結束碼 {result.returncode}（可能未登入或模型名稱無效）："
                f"{(result.stderr or '').strip()}"
            )

        output = (result.stdout or "").strip()
        if not output:
            detail = (result.stderr or "").strip()
            raise ProviderError(
                "agy 沒有輸出任何內容" + (f"：{detail}" if detail else "")
            )
        return output
