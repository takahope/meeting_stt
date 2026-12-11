"""本機 llama-server GGUF Provider（以子程序啟動 llama-server，支援 context manager）。"""
import atexit
import os
import socket
import subprocess
import time
import urllib.request
from typing import Literal

from pipeline.llm.base import ProviderError
from pipeline.llm.providers.openai_compat import OpenAICompatProvider


def _find_free_port() -> int:
    """找一個可用的本機 TCP port。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalProvider:
    """本機 llama-server GGUF Provider。

    以 ``llama-server -m <model_path> --port <free_port> --jinja`` 啟動子程序，
    等待 ``/health`` 就緒後以 openai-compat 委派。關閉時停止 server。

    可作為 context manager 使用（server 在 ``__enter__`` 啟動，``__exit__`` 停止）；
    也可直接呼叫 ``complete()``：首次呼叫時懶啟動，server 持續執行到程式結束（以 atexit 停止），
    避免每次呼叫都重新載入模型，也避免留下孤兒程序。
    """

    locality: Literal["local", "cloud"] = "local"
    max_prompt_bytes: int | None = None
    _HEALTH_TIMEOUT_SEC = 900  # 35B 等級 GGUF 冷啟動載入可能需要數分鐘
    _STOP_TIMEOUT_SEC = 10

    def __init__(
        self, model_path: str, model: str = "default", thinking: bool | None = None
    ) -> None:
        """``thinking``：None → 讀環境變數 ``MEETING_LLM_THINKING``（on/off，預設 off）。

        思考模式（Qwen 系列 ``enable_thinking``）每批會先產生數千 tokens 的推理，
        實測佔融合校正 85% 以上時間（ticket 23），故本機預設關閉。
        """
        if thinking is None:
            thinking = os.environ.get("MEETING_LLM_THINKING", "off").strip().lower() in ("on", "1", "true")
        self._thinking = thinking
        self._model_path = model_path
        self._model = model
        self.name: str = f"local:{model_path}"
        self._proc: subprocess.Popen | None = None
        self._delegate: OpenAICompatProvider | None = None

    # ── 生命週期 ──────────────────────────────────────────────────────────────

    def __enter__(self) -> "LocalProvider":
        self._start()
        return self

    def __exit__(self, *_) -> None:
        self._stop()

    def _start(self) -> None:
        """啟動 llama-server 並等待 /health。"""
        port = _find_free_port()
        self._proc = subprocess.Popen(
            ["llama-server", "-m", self._model_path, "--port", str(port), "--jinja"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f"http://127.0.0.1:{port}/v1"
        extra = None if self._thinking else {"chat_template_kwargs": {"enable_thinking": False}}
        self._delegate = OpenAICompatProvider(base_url, model=self._model, extra_body=extra)

        health_url = f"http://127.0.0.1:{port}/health"
        deadline = time.monotonic() + self._HEALTH_TIMEOUT_SEC
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(health_url, timeout=1):
                    return  # server 就緒
            except Exception:
                if self._proc.poll() is not None:
                    raise ProviderError(
                        f"llama-server 意外結束（路徑：{self._model_path}）"
                    )
                time.sleep(0.5)
        self._stop()
        raise ProviderError(
            f"llama-server 未能在 {self._HEALTH_TIMEOUT_SEC} 秒內就緒"
            f"（路徑：{self._model_path}）"
        )

    def _stop(self) -> None:
        """停止 llama-server 子程序。"""
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=self._STOP_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None
            self._delegate = None

    # ── Provider 介面 ─────────────────────────────────────────────────────────

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
    ) -> str:
        """呼叫本機 llama-server；尚未啟動則懶啟動。"""
        if self._delegate is None:
            self._start()
            atexit.register(self._stop)
        return self._delegate.complete(system, user, json_schema)
