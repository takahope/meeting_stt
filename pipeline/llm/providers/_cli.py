"""CLI Provider 共用的可中止子程序執行輔助。"""
from __future__ import annotations

import shutil
import subprocess
from typing import Any, Callable

from pipeline.cancellation import CancelledError, CancelToken, terminate_process
from pipeline.llm.base import ProviderError
from pipeline.llm.retry import AttemptProgress


def run_cli_subprocess(
    cmd: list[str],
    *,
    cli_label: str,
    not_found_message: str,
    popen_fn: Callable[..., Any],
    timeout_sec: float | None = None,
    nonzero_message: Callable[[int, str], str] | None = None,
    empty_output_message: Callable[[str], str] | None = None,
    cancel_token: CancelToken | None = None,
    on_attempt: Callable[[AttemptProgress], None] | None = None,
) -> str:
    """以 ``Popen`` 執行 CLI Provider 並掛載取消 hook；不進行自動重試。"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    if on_attempt is not None:
        on_attempt(AttemptProgress(attempt=1, max_attempts=1, retry_in_sec=None))

    resolved_cmd = list(cmd)
    if resolved_cmd:
        resolved_cmd[0] = shutil.which(resolved_cmd[0]) or resolved_cmd[0]

    try:
        proc = popen_fn(
            resolved_cmd,
            stdin=subprocess.DEVNULL,  # 避免 CLI 嘗試讀取 stdin 而卡住或被拒絕
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise ProviderError(not_found_message)
    except OSError as exc:
        raise ProviderError(f"無法啟動 {cli_label}：{exc}")

    unregister = (
        cancel_token.register_hook(lambda: terminate_process(proc, grace_sec=1.5))
        if cancel_token is not None
        else (lambda: None)
    )
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            if cancel_token is not None and cancel_token.is_cancelled:
                raise CancelledError("使用者已手動停止處理")
            terminate_process(proc, grace_sec=0.5)
            try:
                proc.communicate(timeout=0.5)
            except Exception:
                pass
            raise ProviderError(f"{cli_label} 執行逾時")
        except OSError as exc:
            if cancel_token is not None and cancel_token.is_cancelled:
                raise CancelledError("使用者已手動停止處理") from exc
            raise ProviderError(f"{cli_label} 執行失敗：{exc}") from exc
    finally:
        unregister()

    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    if proc.returncode != 0:
        err_text = (stderr or "").strip()
        msg = (
            nonzero_message(proc.returncode, err_text)
            if nonzero_message is not None
            else f"{cli_label} 結束碼 {proc.returncode}：{err_text}"
        )
        raise ProviderError(msg)

    output = (stdout or "").strip()
    if not output:
        err_text = (stderr or "").strip()
        msg = (
            empty_output_message(err_text)
            if empty_output_message is not None
            else f"{cli_label} 沒有輸出任何內容"
        )
        raise ProviderError(msg)
    return output
