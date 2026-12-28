"""常駐 llama-server 程序管理員（ticket 40）。

在 ``meeting serve`` 模式下使用：同一個 ``model_path`` 共用一個 llama-server 程序，
最後一次呼叫結束後開始倒數 ``idle_timeout_min`` 分鐘，期間無新呼叫才關閉，
服務關閉時一併停止所有程序。

思考模式（``thinking``）是每次請求的參數，不同用途（校正／總結）可以共用同一個程序。
時鐘與程序工廠均可注入，供測試使用。
"""
from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Generator, Literal, Sequence

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.retry import AttemptProgress

if TYPE_CHECKING:
    pass


def _has_ctx_size_arg(extra_args: Sequence[str]) -> bool:
    """檢查額外命令列參數是否已手動指定 -c 或 --ctx-size。"""
    return any(
        arg in ("-c", "--ctx-size")
        or arg.startswith("--ctx-size=")
        or arg.startswith("-c=")
        for arg in extra_args
    )


def build_llama_server_args(
    context_size: int = 128000,
    extra_args: Sequence[str] | None = None,
) -> list[str]:
    """組裝 llama-server 啟動參數（context_size > 0 且未手動指定時前置 --ctx-size）。"""
    args = list(extra_args or [])
    if context_size > 0 and not _has_ctx_size_arg(args):
        return ["--ctx-size", str(context_size), *args]
    return args


def build_llama_request_body(
    thinking: bool,
    *,
    temperature: float = 1.0,
    top_p: float = 0.95,
    top_k: int = 20,
    min_p: float = 0.0,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """組裝 llama-server `/v1/chat/completions` 請求 body 的取樣與思考控制欄位。"""
    body: dict[str, Any] = {
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "min_p": min_p,
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if not thinking:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return body


# ── 狀態型別 ────────────────────────────────────────────────────────────────────

ServerState = Literal["stopped", "loading", "ready", "busy", "idle"]


@dataclass
class ServerStatus:
    """llama-server 程序的即時狀態（供系統狀態端點使用）。"""

    state: ServerState
    model: str
    """模型路徑的 basename。"""
    port: int | None
    rss_mb: float | None
    """程序 RSS 記憶體（MB），無法取得時為 None。"""
    loading_started_at: float | None
    """載入開始時的 monotonic 時戳；未在載入中時為 None。"""
    idle_remaining_sec: float | None
    """閒置剩餘秒數；非 idle 狀態時為 None。"""


def _find_free_port() -> int:
    """找一個可用的本機 TCP port。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _rss_mb(pid: int) -> float | None:
    """查詢程序 RSS 記憶體（MB）；失敗時回傳 None。"""
    try:
        import psutil  # type: ignore[import-untyped]  # noqa: PLC0415
        p = psutil.Process(pid)
        return p.memory_info().rss / (1024 * 1024)
    except Exception:
        pass
    if sys.platform == "win32":
        return None
    # fallback: ps
    try:
        out = subprocess.check_output(
            ["ps", "-o", "rss=", "-p", str(pid)],
            stderr=subprocess.DEVNULL,
        )
        kb = int(out.strip())
        return kb / 1024
    except Exception:
        return None


# ── 單一伺服器實例 ──────────────────────────────────────────────────────────────


class _ServerInstance:
    """管理單一 llama-server 程序的生命週期。"""

    _HEALTH_TIMEOUT_SEC = 900
    _STOP_TIMEOUT_SEC = 10

    def __init__(
        self,
        model_path: str,
        idle_timeout_sec: float,
        clock: Callable[[], float],
        popen_factory: Callable[..., Any],
        llama_server_cmd: str,
        extra_args: list[str],
    ) -> None:
        self._model_path = model_path
        self._idle_timeout_sec = idle_timeout_sec
        self._clock = clock
        self._popen_factory = popen_factory
        self._llama_server_cmd = llama_server_cmd
        self._extra_args = extra_args

        self._lock = threading.Lock()
        self._ready_event = threading.Event()
        self._state: ServerState = "stopped"
        self._proc: Any | None = None
        self._port: int | None = None
        self._inflight: int = 0
        self._idle_timer: threading.Timer | None = None
        self._loading_started_at: float | None = None
        self._idle_started_at: float | None = None
        self._start_error: str | None = None
        # 每次啟動或停止都遞增；背景啟動執行緒據此判斷自己是否已被取消
        self._generation: int = 0

    # ── 生命週期 ────────────────────────────────────────────────────────────────

    def ensure_ready(self, cancel_token: CancelToken | None = None) -> None:
        """確保伺服器已就緒（啟動或等待）。若失敗拋出 ProviderError；取消時只停止等待不停止共用程序。"""
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        with self._lock:
            if self._state in ("ready", "busy", "idle"):
                return
            if self._state == "loading":
                # 其他執行緒正在啟動，等待
                pass
            elif self._state == "stopped":
                self._start_locked()
                # _start_locked 以背景執行緒完成

        # 等待就緒（或失敗）；支援以 cancel_token 中止等待而不影響共用程序
        if cancel_token is None:
            self._ready_event.wait()
        else:
            while not self._ready_event.wait(timeout=0.05):
                cancel_token.raise_if_cancelled()
            cancel_token.raise_if_cancelled()

        if self._start_error:
            raise ProviderError(self._start_error)
        with self._lock:
            if self._state not in ("ready", "busy", "idle"):
                raise ProviderError(
                    f"llama-server 啟動失敗（路徑：{self._model_path}）"
                )

    def _start_locked(self) -> None:
        """在鎖中設定 loading 狀態，並在背景執行緒中完成啟動（持鎖期間呼叫）。"""
        self._state = "loading"
        self._loading_started_at = self._clock()
        self._start_error = None
        self._ready_event.clear()
        self._generation += 1
        t = threading.Thread(
            target=self._do_start, args=(self._generation,), daemon=True, name="llama-start"
        )
        t.start()

    @staticmethod
    def _terminate(proc: Any, timeout: float) -> None:
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
        except Exception:
            pass

    def _do_start(self, generation: int) -> None:
        """背景執行緒：啟動 llama-server 並等待 /health 就緒。

        程序一建立就登記到 ``self._proc``，讓載入中的 ``stop()`` 也能終止它；
        每次持鎖更新狀態前都比對 ``generation``，若已被停止則自行收尾。
        """
        port = _find_free_port()
        executable = shutil.which(self._llama_server_cmd) or self._llama_server_cmd
        cmd = [
            executable,
            "-m", self._model_path,
            "--port", str(port),
            "--jinja",
        ] + self._extra_args
        try:
            proc = self._popen_factory(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            with self._lock:
                if generation == self._generation:
                    self._state = "stopped"
                    self._start_error = f"llama-server 無法啟動：{exc}"
                    self._loading_started_at = None
                    self._ready_event.set()
            return

        with self._lock:
            if generation != self._generation:
                cancelled = True
            else:
                cancelled = False
                self._proc = proc
                self._port = port
        if cancelled:
            self._terminate(proc, self._STOP_TIMEOUT_SEC)
            return

        health_url = f"http://127.0.0.1:{port}/health"
        deadline = self._clock() + self._HEALTH_TIMEOUT_SEC
        while self._clock() < deadline:
            try:
                with urllib.request.urlopen(health_url, timeout=1):
                    # 就緒
                    with self._lock:
                        if generation != self._generation:
                            return  # 已被 stop()，程序由 stop() 終止
                        self._state = "ready"
                        self._ready_event.set()
                    return
            except Exception:
                with self._lock:
                    if generation != self._generation:
                        return
                    if proc.poll() is not None:
                        self._state = "stopped"
                        self._proc = None
                        self._port = None
                        self._start_error = (
                            f"llama-server 意外結束（路徑：{self._model_path}）"
                        )
                        self._loading_started_at = None
                        self._ready_event.set()
                        return
                time.sleep(0.05)  # 短暫等待後重試

        # 逾時
        with self._lock:
            if generation != self._generation:
                return
            self._generation += 1
            self._state = "stopped"
            self._proc = None
            self._port = None
            self._start_error = (
                f"llama-server 未能在 {self._HEALTH_TIMEOUT_SEC} 秒內就緒"
                f"（路徑：{self._model_path}）"
            )
            self._loading_started_at = None
            self._ready_event.set()
        self._terminate(proc, 5)

    def stop(self) -> None:
        """停止伺服器程序（包含載入中的程序）。"""
        with self._lock:
            self._cancel_idle_timer_locked()
            if self._state == "loading":
                # 喚醒等待中的 ensure_ready，讓它以錯誤結束
                self._start_error = f"llama-server 已在載入中被停止（路徑：{self._model_path}）"
                self._ready_event.set()
            self._generation += 1
            proc = self._proc
            self._proc = None
            self._port = None
            self._state = "stopped"
            self._loading_started_at = None
            self._idle_started_at = None
            self._inflight = 0
        if proc is not None:
            self._terminate(proc, self._STOP_TIMEOUT_SEC)

    # ── 忙碌 context manager ────────────────────────────────────────────────────

    def _enter_busy_locked(self) -> None:
        """登記一個進行中的呼叫並取消閒置倒數（持鎖期間呼叫）。"""
        self._cancel_idle_timer_locked()
        self._inflight += 1
        if self._state in ("ready", "idle"):
            self._state = "busy"
            self._idle_started_at = None

    def _leave_busy(self) -> None:
        """結束一個呼叫；最後一個結束時開始閒置倒數。"""
        with self._lock:
            self._inflight = max(0, self._inflight - 1)
            if self._inflight == 0 and self._state == "busy":
                self._state = "idle"
                self._idle_started_at = self._clock()
                self._start_idle_timer_locked()

    @contextmanager
    def busy(self) -> Generator[None, None, None]:
        """在此 context 期間將狀態設為 busy，退出後重設 idle 倒數。"""
        with self._lock:
            self._enter_busy_locked()
        try:
            yield
        finally:
            self._leave_busy()

    def _cancel_idle_timer_locked(self) -> None:
        """取消閒置倒數計時器（持鎖期間呼叫）。"""
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
            self._idle_started_at = None

    def _start_idle_timer_locked(self) -> None:
        """啟動閒置倒數計時器（持鎖期間呼叫）。"""
        t = threading.Timer(self._idle_timeout_sec, self._on_idle_timeout)
        t.daemon = True
        self._idle_timer = t
        t.start()

    def _on_idle_timeout(self) -> None:
        """閒置逾時後自動停止伺服器。"""
        with self._lock:
            if self._state != "idle" or self._inflight > 0:
                return  # 已有新呼叫，取消
            self._cancel_idle_timer_locked()
            self._state = "stopped"
            proc = self._proc
            self._proc = None
            self._port = None
            self._loading_started_at = None
            self._idle_started_at = None
            self._ready_event.clear()
            self._generation += 1
        if proc is not None:
            self._terminate(proc, self._STOP_TIMEOUT_SEC)

    # ── 狀態查詢 ────────────────────────────────────────────────────────────────

    def status(self) -> ServerStatus:
        """回傳目前狀態快照。"""
        with self._lock:
            state = self._state
            port = self._port
            proc = self._proc
            loading_started_at = self._loading_started_at
            idle_started_at = self._idle_started_at
            timeout_sec = self._idle_timeout_sec

        rss = _rss_mb(proc.pid) if proc is not None and proc.pid else None

        idle_remaining: float | None = None
        if state == "idle" and idle_started_at is not None:
            elapsed = self._clock() - idle_started_at
            remaining = timeout_sec - elapsed
            idle_remaining = max(0.0, remaining)

        return ServerStatus(
            state=state,
            model=os.path.basename(self._model_path),
            port=port,
            rss_mb=rss,
            loading_started_at=loading_started_at,
            idle_remaining_sec=idle_remaining,
        )

    def call(
        self,
        thinking: bool,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        temperature: float = 1.0,
        top_p: float = 0.95,
        top_k: int = 20,
        min_p: float = 0.0,
        max_tokens: int | None = None,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """執行一次 LLM 呼叫，自動管理 busy/idle 狀態。

        「確認就緒」與「登記為進行中」必須在同一把鎖內完成：否則兩者之間的空窗
        若剛好碰上閒置逾時，server 會被關閉，請求打到已關閉的 port。
        """
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        while True:
            if cancel_token is not None:
                self.ensure_ready(cancel_token=cancel_token)
            else:
                self.ensure_ready()
            with self._lock:
                if cancel_token is not None and cancel_token.is_cancelled:
                    raise CancelledError("使用者已手動停止處理")
                if self._state in ("ready", "busy", "idle") and self._port is not None:
                    self._enter_busy_locked()
                    port = self._port
                    break
            # 空窗期被關閉 → 重新啟動

        extra = build_llama_request_body(
            thinking,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            max_tokens=max_tokens,
        )
        delegate = OpenAICompatProvider(
            f"http://127.0.0.1:{port}/v1",
            extra_body=extra,
        )
        try:
            return delegate.complete(
                system,
                user,
                json_schema,
                cancel_token=cancel_token,
                on_attempt=on_attempt,
            )
        finally:
            self._leave_busy()


# ── LlamaServerManager ─────────────────────────────────────────────────────────


class LlamaServerManager:
    """常駐 llama-server 程序管理員（``meeting serve`` 模式使用）。

    一個 ``model_path`` 對應一個 ``_ServerInstance``，多個 Provider 共用同一個程序。
    思考模式是每次請求的參數，不影響程序共用。

    Parameters
    ----------
    clock:
        選填時鐘函式，預設 ``time.monotonic``；測試時注入假時鐘。
    popen_factory:
        選填程序工廠，預設 ``subprocess.Popen``；測試時注入假執行檔。
    llama_server_cmd:
        llama-server 執行檔名稱或路徑，預設 ``"llama-server"``。
    """

    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        popen_factory: Callable[..., Any] | None = None,
        llama_server_cmd: str = "llama-server",
    ) -> None:
        self._clock = clock or time.monotonic
        self._popen_factory = popen_factory or subprocess.Popen
        self._llama_server_cmd = llama_server_cmd
        self._instances: dict[str, _ServerInstance] = {}
        self._global_lock = threading.Lock()
        atexit.register(self.shutdown_all)

    def _get_or_create_instance(
        self,
        model_path: str,
        idle_timeout_min: int = 10,
        extra_args: list[str] | None = None,
        context_size: int | None = None,
    ) -> _ServerInstance:
        """取得或建立 model_path 對應的 _ServerInstance。"""
        effective_args = (
            build_llama_server_args(context_size, extra_args)
            if context_size is not None
            else list(extra_args or [])
        )
        with self._global_lock:
            if model_path not in self._instances:
                self._instances[model_path] = _ServerInstance(
                    model_path=model_path,
                    idle_timeout_sec=idle_timeout_min * 60,
                    clock=self._clock,
                    popen_factory=self._popen_factory,
                    llama_server_cmd=self._llama_server_cmd,
                    extra_args=effective_args,
                )
            else:
                # 工作台修改後立即生效：逾時用於下一次倒數，extra_args 用於下一次啟動
                inst = self._instances[model_path]
                with inst._lock:
                    inst._idle_timeout_sec = idle_timeout_min * 60
                    inst._extra_args = effective_args
            return self._instances[model_path]

    def call(
        self,
        model_path: str,
        thinking: bool,
        system: str,
        user: str,
        json_schema: dict | None = None,
        idle_timeout_min: int = 10,
        extra_args: list[str] | None = None,
        *,
        temperature: float = 1.0,
        top_p: float = 0.95,
        top_k: int = 20,
        min_p: float = 0.0,
        max_tokens: int | None = None,
        context_size: int = 128000,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """執行 LLM 呼叫（自動啟動伺服器、管理狀態）。"""
        instance = self._get_or_create_instance(
            model_path,
            idle_timeout_min,
            extra_args,
            context_size=context_size,
        )
        return instance.call(
            thinking,
            system,
            user,
            json_schema,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            max_tokens=max_tokens,
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )

    def status(self, model_path: str) -> ServerStatus:
        """查詢指定 model_path 的伺服器狀態。"""
        with self._global_lock:
            instance = self._instances.get(model_path)
        if instance is None:
            return ServerStatus(
                state="stopped",
                model=os.path.basename(model_path),
                port=None,
                rss_mb=None,
                loading_started_at=None,
                idle_remaining_sec=None,
            )
        return instance.status()

    def shutdown_all(self) -> None:
        """停止所有常駐 llama-server 程序（服務關閉時呼叫）。"""
        with self._global_lock:
            instances = list(self._instances.values())
        for inst in instances:
            try:
                inst.stop()
            except Exception:
                pass


# ── ResidentLlamaProvider ─────────────────────────────────────────────────────


class ResidentLlamaProvider:
    """使用 LlamaServerManager 的常駐模式 Provider。

    與 LocalProvider 介面相同，但程序不會在每次呼叫後關閉。
    """

    locality: Literal["local", "cloud"] = "local"
    max_prompt_bytes: int | None = None

    def __init__(
        self,
        model_path: str,
        thinking: bool,
        manager: LlamaServerManager,
        idle_timeout_min: int = 10,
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
        self._model_path = model_path
        self._thinking = thinking
        self._disable_json_thinking = disable_json_thinking
        self._assess_sampling = assess_sampling
        self._manager = manager
        self._idle_timeout_min = idle_timeout_min
        self._extra_args = extra_args or []
        self._temperature = temperature
        self._top_p = top_p
        self._top_k = top_k
        self._min_p = min_p
        self._max_tokens = max_tokens
        self._context_size = context_size
        self.name: str = f"resident:{model_path}"

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """呼叫常駐 llama-server。"""
        sampling = dict(temperature=self._temperature, top_p=self._top_p,
                        top_k=self._top_k, min_p=self._min_p)
        if self._assess_sampling and json_schema and json_schema.get("name") == "assess":
            sampling.update(self._assess_sampling)
        return self._manager.call(
            self._model_path,
            self._thinking and not (self._disable_json_thinking and json_schema is not None),
            system,
            user,
            json_schema,
            idle_timeout_min=self._idle_timeout_min,
            extra_args=self._extra_args,
            **sampling,
            max_tokens=self._max_tokens,
            context_size=self._context_size,
            cancel_token=cancel_token,
            on_attempt=on_attempt,
        )
