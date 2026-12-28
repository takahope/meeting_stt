"""本機 llama-server GGUF Provider（以子程序啟動 llama-server，支援 context manager）。"""
import atexit
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from typing import Callable, Literal

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.llama_server_manager import build_llama_request_body, build_llama_server_args
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.retry import AttemptProgress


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
        self,
        model_path: str,
        model: str = "default",
        thinking: bool | None = None,
        purpose: str | None = None,
        extra_args: list[str] | None = None,
        *,
        temperature: float = 1.0,
        top_p: float = 0.95,
        top_k: int = 20,
        min_p: float = 0.0,
        max_tokens: int | None = None,
        context_size: int = 128000,
        disable_json_thinking: bool = False,
        assess_sampling: dict | None = None,
    ) -> None:
        """``thinking`` 為 None 時依 ``purpose`` 讀環境變數決定（ticket 26）：

        - ``"correction"``（融合校正）→ ``MEETING_CORRECTION_THINKING``，預設 off：
          分批呼叫數十次，思考佔 85% 以上時間且不提升命中率（ticket 23 實測）。
        - 其他（``"summary"`` 或 None）→ ``MEETING_SUMMARY_THINKING``，預設 on：
          總結只呼叫一次、需要整體歸納，保留模型原本的思考行為。
        """
        if thinking is None:
            var, default = (
                ("MEETING_CORRECTION_THINKING", "off")
                if purpose == "correction"
                else ("MEETING_SUMMARY_THINKING", "on")
            )
            thinking = os.environ.get(var, default).strip().lower() in ("on", "1", "true")
        self._purpose = purpose
        self._thinking = thinking
        self._model_path = model_path
        self._model = model
        self._extra_args: list[str] = extra_args or []
        self._temperature = temperature
        self._top_p = top_p
        self._top_k = top_k
        self._min_p = min_p
        self._max_tokens = max_tokens
        self._context_size = context_size
        self._disable_json_thinking = disable_json_thinking
        self._assess_sampling = assess_sampling
        self._json_delegate: OpenAICompatProvider | None = None
        self._assess_delegate: OpenAICompatProvider | None = None
        self.name: str = f"local:{model_path}"
        self._proc: subprocess.Popen | None = None
        self._delegate: OpenAICompatProvider | None = None

    # ── 生命週期 ──────────────────────────────────────────────────────────────

    def __enter__(self) -> "LocalProvider":
        self._start()
        return self

    def __exit__(self, *_) -> None:
        self._stop()

    def _start(self, cancel_token: CancelToken | None = None) -> None:
        """啟動 llama-server 並等待 /health。"""
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        port = _find_free_port()
        executable = shutil.which("llama-server") or "llama-server"
        cmd = [executable, "-m", self._model_path, "--port", str(port), "--jinja"]
        cmd.extend(build_llama_server_args(self._context_size, self._extra_args))
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f"http://127.0.0.1:{port}/v1"
        extra = build_llama_request_body(
            self._thinking,
            temperature=self._temperature,
            top_p=self._top_p,
            top_k=self._top_k,
            min_p=self._min_p,
            max_tokens=self._max_tokens,
        )
        self._delegate = OpenAICompatProvider(base_url, model=self._model, extra_body=extra)

        if self._disable_json_thinking:
            # 與初稿共用同一個程序，僅結構化請求關閉思考。
            self._json_delegate = OpenAICompatProvider(
                base_url, model=self._model,
                extra_body={**extra, "chat_template_kwargs": {"enable_thinking": False}},
            )
            if self._assess_sampling:
                self._assess_delegate = OpenAICompatProvider(
                    base_url, model=self._model,
                    extra_body={**extra, **self._assess_sampling, "chat_template_kwargs": {"enable_thinking": False}},
                )

        health_url = f"http://127.0.0.1:{port}/health"
        deadline = time.monotonic() + self._HEALTH_TIMEOUT_SEC
        try:
            while time.monotonic() < deadline:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                try:
                    with urllib.request.urlopen(health_url, timeout=1):
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        return  # server 就緒
                except CancelledError:
                    raise
                except Exception:
                    if self._proc.poll() is not None:
                        raise ProviderError(
                            f"llama-server 意外結束（路徑：{self._model_path}）"
                        )
                    if cancel_token is not None:
                        cancel_token.sleep(0.5)
                    else:
                        time.sleep(0.5)
        except CancelledError:
            self._stop()
            raise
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
            self._json_delegate = None
            self._assess_delegate = None

    # ── Provider 介面 ─────────────────────────────────────────────────────────

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """呼叫本機 llama-server；尚未啟動則懶啟動。"""
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if self._delegate is None:
            self._start(cancel_token=cancel_token)
            atexit.register(self._stop)
        delegate = self._delegate
        if json_schema is not None and self._json_delegate is not None:
            delegate = self._json_delegate
            if json_schema.get("name") == "assess" and self._assess_delegate is not None:
                delegate = self._assess_delegate
        return delegate.complete(
            system,
            user,
            json_schema,
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )
