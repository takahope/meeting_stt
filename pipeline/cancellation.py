"""共用的手動停止與取消原語。

提供執行緒安全的 ``CancelToken``、專用取消例外 ``CancelledError``，
以及可先溫和終止再強制結束的子程序清理輔助函式 ``terminate_process``。
"""
from __future__ import annotations

import inspect
import signal
import subprocess
import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator


def accepts_cancel_token(fn: Any) -> bool:
    """檢查可呼叫物件是否接受 ``cancel_token`` 關鍵字參數或 ``**kwargs``。"""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ) or "cancel_token" in sig.parameters


class CancelledError(Exception):
    """使用者手動停止處理時拋出。"""


class CancelToken:
    """執行緒安全且可重入的取消權杖。

    觸發 ``cancel()`` 時會先於鎖內更新取消旗標並複製 hook 清單，
    再於**鎖外**逐一執行 hook，避免 hook 內查詢狀態或再註冊時發生死鎖。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._cancelled = False
        self._hooks: dict[int, Callable[[], None]] = {}
        self._next_hook_id = 0

    @property
    def is_cancelled(self) -> bool:
        """目前是否已觸發取消。"""
        return self._event.is_set()

    def raise_if_cancelled(self, message: str = "使用者已手動停止處理") -> None:
        """若已取消則拋出 ``CancelledError``。"""
        if self._event.is_set():
            raise CancelledError(message)

    def cancel(self) -> None:
        """冪等地標記取消並於鎖外執行所有已註冊的取消回呼。"""
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            self._event.set()
            hooks = list(self._hooks.values())
            self._hooks.clear()

        for fn in hooks:
            try:
                fn()
            except Exception:
                # 單一 hook 失敗不得阻斷其餘資源清理
                pass

    def register_hook(self, fn: Callable[[], None]) -> Callable[[], None]:
        """註冊取消回呼並回傳 ``unregister`` 函式；若已取消則立即觸發。"""
        run_now = False
        hook_id = -1
        with self._lock:
            if self._cancelled:
                run_now = True
            else:
                hook_id = self._next_hook_id
                self._next_hook_id += 1
                self._hooks[hook_id] = fn

        if run_now:
            try:
                fn()
            except Exception:
                pass
            return lambda: None

        def _unregister() -> None:
            with self._lock:
                self._hooks.pop(hook_id, None)

        return _unregister

    def sleep(self, sec: float, message: str = "使用者已手動停止處理") -> None:
        """可中斷的等待；於等待前或等待期間被取消時立即拋出 ``CancelledError``。"""
        self.raise_if_cancelled(message)
        if sec <= 0:
            return
        if self._event.wait(timeout=sec):
            raise CancelledError(message)


def terminate_process(proc: Any, grace_sec: float = 1.5) -> None:
    """終止子程序：先送出 ``terminate()``，於寬限期內未結束再送出 ``kill()``。"""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass

    try:
        proc.terminate()
    except ProcessLookupError:
        return
    except Exception:
        pass

    try:
        proc.wait(timeout=max(0.0, grace_sec))
        return
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass

    try:
        proc.kill()
    except ProcessLookupError:
        return
    except Exception:
        pass

    try:
        proc.wait(timeout=0.5)
    except Exception:
        pass


@contextmanager
def sigint_cancel_scope(token: CancelToken) -> Iterator[None]:
    """在主執行緒安裝 SIGINT 處理，將 Ctrl+C 轉為 KeyboardInterrupt 並於退出時標記取消。

    不在 Python signal handler 內直接取得 ``CancelToken`` 鎖（避免同執行緒死鎖），
    而是交由 ``signal.default_int_handler`` 拋出 ``KeyboardInterrupt``，
    再於 ``except KeyboardInterrupt`` 中安全呼叫 ``token.cancel()`` 後重拋。
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    prev = signal.getsignal(signal.SIGINT)

    def _on_sigint(signum: int, frame: Any) -> None:
        signal.default_int_handler(signum, frame)

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        yield
    except KeyboardInterrupt:
        token.cancel()
        raise
    finally:
        signal.signal(signal.SIGINT, prev)
