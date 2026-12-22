from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from pipeline.cancellation import terminate_process

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken

SUPPORTED_EXTENSIONS = frozenset({".m4a", ".mp3", ".mp4", ".wav"})


@contextmanager
def normalized_audio_wav(
    input_path: Path,
    cancel_token: CancelToken | None = None,
) -> Iterator[Path]:
    """透過 FFmpeg 將輸入錄音正規化為 16 kHz mono s16le 暫存 WAV，任何退出路徑皆清理暫存檔。"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    if not input_path.is_file():
        raise FileNotFoundError(input_path)
    with tempfile.NamedTemporaryFile(prefix="meeting_16k_", suffix=".wav", delete=False) as handle:
        temp_path = Path(handle.name)

    proc: subprocess.Popen[str] | None = None
    unregister: Callable[[], None] | None = None
    try:
        ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(input_path),
            "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            str(temp_path),
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if cancel_token is not None:
            proc_ref = proc
            unregister = cancel_token.register_hook(
                lambda: terminate_process(proc_ref, grace_sec=1.5)
            )
        try:
            _, stderr = proc.communicate()
        except BaseException:
            terminate_process(proc, grace_sec=1.5)
            raise
        finally:
            if unregister is not None:
                unregister()
                unregister = None

        if cancel_token is not None and cancel_token.is_cancelled:
            cancel_token.raise_if_cancelled()
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg 轉檔失敗：{(stderr or '').strip()[-500:]}")
        yield temp_path
    finally:
        if unregister is not None:
            unregister()
        if proc is not None and proc.poll() is None:
            terminate_process(proc, grace_sec=1.5)
        temp_path.unlink(missing_ok=True)
