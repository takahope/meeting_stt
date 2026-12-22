import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pipeline.audio import normalized_audio_wav
from pipeline.cancellation import CancelledError, CancelToken


@pytest.fixture
def temp_dir(tmp_path: Path, monkeypatch) -> Path:
    d = tmp_path / "tmp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


def _make_fake_proc(*, returncode: int = 0, stderr: str = "") -> MagicMock:
    proc = MagicMock()
    proc.returncode = returncode
    proc.poll.return_value = returncode
    proc.communicate.return_value = ("", stderr)
    return proc


def test_normalized_audio_wav_runs_ffmpeg_and_cleans_up_on_success(tmp_path: Path, temp_dir: Path):
    src = tmp_path / "meeting.m4a"
    src.write_bytes(b"fake-audio")
    fake_proc = _make_fake_proc(returncode=0)
    with patch("pipeline.audio.subprocess.Popen", return_value=fake_proc) as mock_popen:
        with normalized_audio_wav(src) as wav_path:
            assert wav_path.suffix == ".wav"
            assert wav_path.exists()
            cmd = mock_popen.call_args[0][0]
            assert cmd[0] == (shutil.which("ffmpeg") or "ffmpeg")
            assert cmd[cmd.index("-i") + 1] == str(src)
            assert cmd[cmd.index("-ar") + 1] == "16000"
            assert cmd[cmd.index("-ac") + 1] == "1"
            assert cmd[cmd.index("-c:a") + 1] == "pcm_s16le"
            assert "-vn" in cmd
            assert cmd[-1] == str(wav_path)
    assert list(temp_dir.iterdir()) == []


def test_normalized_audio_wav_cleans_up_on_exception(tmp_path: Path, temp_dir: Path):
    src = tmp_path / "meeting.mp4"
    src.write_bytes(b"fake-video")
    with patch("pipeline.audio.subprocess.Popen", return_value=_make_fake_proc(returncode=0)):
        with pytest.raises(RuntimeError, match="boom"):
            with normalized_audio_wav(src):
                raise RuntimeError("boom")
    assert list(temp_dir.iterdir()) == []


def test_normalized_audio_wav_reports_ffmpeg_failure_and_cleans_up(tmp_path: Path, temp_dir: Path):
    src = tmp_path / "broken.mp3"
    src.write_bytes(b"not-audio")
    fake_proc = _make_fake_proc(returncode=1, stderr="Invalid data found")
    with patch("pipeline.audio.subprocess.Popen", return_value=fake_proc):
        with pytest.raises(RuntimeError, match="Invalid data found"):
            with normalized_audio_wav(src):
                pass
    assert list(temp_dir.iterdir()) == []


def test_normalized_audio_wav_rejects_missing_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        with normalized_audio_wav(tmp_path / "missing.wav"):
            pass


def test_normalized_audio_wav_cancel_terminates_subprocess_and_deletes_temp_wav(
    tmp_path: Path, temp_dir: Path
):
    src = tmp_path / "meeting.m4a"
    src.write_bytes(b"fake-audio")
    token = CancelToken()
    started = threading.Event()
    spawned: list[subprocess.Popen] = []

    real_popen = subprocess.Popen

    def _fake_ffmpeg_popen(cmd, **kwargs):
        # 啟動真正的可控睡覺子程序取代 ffmpeg，驗證 terminate_process <= 1.5s 結束並清檔
        proc = real_popen(
            [sys.executable, "-c", "import time; print('started', flush=True); time.sleep(30)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "started"
        spawned.append(proc)
        started.set()
        return proc

    def _cancel_when_ready() -> None:
        assert started.wait(timeout=2.0)
        token.cancel()

    canceller = threading.Thread(target=_cancel_when_ready, daemon=True)
    canceller.start()
    t0 = time.monotonic()
    with patch("pipeline.audio.subprocess.Popen", side_effect=_fake_ffmpeg_popen):
        with pytest.raises(CancelledError):
            with normalized_audio_wav(src, cancel_token=token):
                pass
    elapsed = time.monotonic() - t0
    canceller.join(timeout=2.0)

    assert elapsed < 1.5
    assert len(spawned) == 1
    assert spawned[0].poll() is not None
    assert list(temp_dir.iterdir()) == []
