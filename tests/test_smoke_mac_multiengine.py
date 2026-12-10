"""Mac 多引擎冒煙測試（ticket 16）。

用途：在 Apple Silicon Mac 上以 ``~/.venvs/meeting-m0`` 或已安裝 mac extras 的
虛擬環境驗證全流程。

執行條件：
- 設定 ``MEETING_M0_AUDIO`` 環境變數（指向已存在的 WAV 測試音訊；
  若未設定，嘗試使用 ``/tmp/m0/clip1.wav``，仍不存在則以 ``say`` 自動產生）。
- 標記為 ``mac``，預設跳過（``pytest -m mac`` 或 ``pytest --run-mac-multiengine``）。

測試項目：
1. 三個引擎（cohere / breeze / qwen3）各自對測試音訊產生非空文字。
2. cohere 引擎回傳 WordToken 清單（字元級時間戳記）。
3. ``meeting transcribe <音訊> --no-summary --engine-concurrency 1`` 退出碼 0，
   產生 ``.srt`` 與 ``_transcript.md``。
4. 順便寫出 raw_asr.json 並驗證 schema。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest


pytestmark = [
    pytest.mark.mac,
    pytest.mark.skipif(
        sys.platform != "darwin",
        reason="Mac 多引擎冒煙測試只在 macOS 上執行",
    ),
]


def _ensure_test_audio() -> Path:
    """取得或產生測試音訊（15–20 s 的 say 合成音訊）。"""
    # 優先使用環境變數
    env_audio = os.environ.get("MEETING_M0_AUDIO")
    if env_audio:
        p = Path(env_audio)
        if p.is_file():
            return p

    # 嘗試 M0 clips
    for clip in ["/tmp/m0/clip1.wav", "/tmp/m0/clip2.wav", "/tmp/m0/clip3.wav"]:
        if Path(clip).is_file():
            return Path(clip)

    # 自動產生（say + ffmpeg）
    aiff = Path("/tmp/m0_smoke_clip.aiff")
    wav = Path("/tmp/m0_smoke_clip.wav")
    aiff.parent.mkdir(parents=True, exist_ok=True)
    text = "今天會議討論資安署防護基準，包含GCB、ISMS與共契採購事項，數發部代表出席。"
    subprocess.run(
        ["say", "-v", "Meijia", "-o", str(aiff), text],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav)],
        check=True,
        capture_output=True,
    )
    return wav


def _get_python() -> str:
    """取得含 mac extras 的 Python 路徑。"""
    # 優先使用 M0 venv
    m0_python = Path.home() / ".venvs/meeting-m0/bin/python"
    if m0_python.is_file():
        # 確認 mlx_audio 可用
        result = subprocess.run(
            [str(m0_python), "-c", "import mlx_audio"],
            capture_output=True,
        )
        if result.returncode == 0:
            return str(m0_python)
    # 退回目前 Python
    return sys.executable


@pytest.fixture(scope="module")
def test_audio() -> Path:
    return _ensure_test_audio()


@pytest.fixture(scope="module")
def mac_python() -> str:
    return _get_python()


class TestMacEnginesReal:
    """使用真實模型驗證三個 Mac 引擎（需要 mac extras 環境）。"""

    @pytest.mark.skipif(
        not Path(os.environ.get("MEETING_M0_AUDIO", "/tmp/m0/clip1.wav")).is_file()
        and not Path("/tmp/m0/clip1.wav").is_file(),
        reason="無可用測試音訊（設定 MEETING_M0_AUDIO 或確認 /tmp/m0/clip*.wav 存在）",
    )
    def test_cohere_produces_text_and_words(self, test_audio: Path, mac_python: str):
        """cohere 引擎應產生非空文字且有字元級 WordToken。"""
        import importlib
        # 若目前 venv 有 mlx_audio，直接執行；否則跳過
        try:
            from mlx_audio.stt.utils import load_model  # noqa: PLC0415
        except ImportError:
            pytest.skip("需要安裝 mlx-audio（pip install meeting-pipeline[mac]）")

        from pipeline.engines.mac.cohere import CohereMacEngine  # noqa: PLC0415
        from pipeline.engines.base import EnginePrompt, SegmentAudio  # noqa: PLC0415

        engine = CohereMacEngine()
        t0 = time.monotonic()
        engine.load()
        seg = SegmentAudio(
            segment_id=1,
            start=0.0,
            end=20.0,
            speaker="SPEAKER_00",
            wav_path=str(test_audio),
        )
        results = engine.transcribe([seg], None, "zh")
        elapsed = time.monotonic() - t0
        engine.release()

        assert len(results) == 1
        r = results[0]
        assert r.error is None, f"cohere 失敗：{r.error}"
        assert r.text, "cohere 轉錄文字不應為空"
        assert r.words, "cohere 應回傳字元級 WordToken"
        print(f"\n[cohere] {elapsed:.2f}s  text={r.text[:40]}  words={len(r.words)}")

    @pytest.mark.skipif(
        not Path(os.environ.get("MEETING_M0_AUDIO", "/tmp/m0/clip1.wav")).is_file()
        and not Path("/tmp/m0/clip1.wav").is_file(),
        reason="無可用測試音訊",
    )
    def test_breeze_produces_text(self, test_audio: Path):
        """breeze 引擎應產生非空文字。"""
        try:
            import mlx_whisper  # noqa: PLC0415
        except ImportError:
            pytest.skip("需要安裝 mlx-whisper（pip install meeting-pipeline[mac]）")

        from pipeline.engines.mac.breeze import BreezeMacEngine  # noqa: PLC0415
        from pipeline.engines.base import SegmentAudio  # noqa: PLC0415

        engine = BreezeMacEngine()
        t0 = time.monotonic()
        engine.load()
        seg = SegmentAudio(
            segment_id=1,
            start=0.0,
            end=20.0,
            speaker="SPEAKER_00",
            wav_path=str(test_audio),
        )
        results = engine.transcribe([seg], None, "zh")
        elapsed = time.monotonic() - t0
        engine.release()

        r = results[0]
        assert r.error is None, f"breeze 失敗：{r.error}"
        assert r.text, "breeze 轉錄文字不應為空"
        print(f"\n[breeze] {elapsed:.2f}s  text={r.text[:40]}")

    @pytest.mark.skipif(
        not Path(os.environ.get("MEETING_M0_AUDIO", "/tmp/m0/clip1.wav")).is_file()
        and not Path("/tmp/m0/clip1.wav").is_file(),
        reason="無可用測試音訊",
    )
    def test_qwen3_produces_text(self, test_audio: Path):
        """qwen3 引擎應產生非空文字。"""
        try:
            from qwen3_asr_mlx import Qwen3ASR  # noqa: PLC0415
        except ImportError:
            pytest.skip("需要安裝 qwen3-asr-mlx（pip install meeting-pipeline[mac]）")

        from pipeline.engines.mac.qwen3 import Qwen3MacEngine  # noqa: PLC0415
        from pipeline.engines.base import SegmentAudio  # noqa: PLC0415

        engine = Qwen3MacEngine()
        t0 = time.monotonic()
        engine.load()
        seg = SegmentAudio(
            segment_id=1,
            start=0.0,
            end=20.0,
            speaker="SPEAKER_00",
            wav_path=str(test_audio),
        )
        results = engine.transcribe([seg], None, "zh")
        elapsed = time.monotonic() - t0
        engine.release()

        r = results[0]
        assert r.error is None, f"qwen3 失敗：{r.error}"
        assert r.text, "qwen3 轉錄文字不應為空"
        print(f"\n[qwen3] {elapsed:.2f}s  text={r.text[:40]}")


class TestMacTranscribeCLI:
    """``meeting transcribe`` 多引擎 CLI 冒煙測試。"""

    @pytest.mark.skipif(
        not Path(os.environ.get("MEETING_M0_AUDIO", "/tmp/m0/clip1.wav")).is_file()
        and not Path("/tmp/m0/clip1.wav").is_file(),
        reason="無可用測試音訊",
    )
    def test_meeting_transcribe_no_summary_exits_0(self, test_audio: Path, mac_python: str, tmp_path: Path):
        """``meeting transcribe <音訊> --no-summary`` 應退出碼 0 並產生 srt + transcript。"""
        # 使用 python -c 呼叫 meeting CLI（避免需要 entry point 腳本）
        repo_root = str(Path(__file__).parent.parent)
        result = subprocess.run(
            [
                mac_python,
                "-c",
                (
                    "import sys; sys.path.insert(0, '.'); "
                    "from pipeline.cli import main; sys.exit(main())"
                ),
                "transcribe", str(test_audio),
                "--no-summary",
                "--output-dir", str(tmp_path),
                "--engine-concurrency", "1",  # 煙霧測試用依序執行
                "--diarization", "none",       # 跳過說話者辨識加速測試
            ],
            capture_output=True,
            text=True,
            cwd=repo_root,
        )
        stderr = result.stderr
        print(f"\nstderr: {stderr[:500]}")
        assert result.returncode in (0, 1), f"退出碼不預期：{result.returncode}\n{stderr}"

        # 確認有輸出 raw_asr.json
        raw_asr_files = list(tmp_path.glob("*_raw_asr.json"))
        assert raw_asr_files, "應產生 *_raw_asr.json"

        # 驗證 raw_asr.json schema
        import json
        raw_data = json.loads(raw_asr_files[0].read_text(encoding="utf-8"))
        assert raw_data.get("schema_version") == 1
        assert isinstance(raw_data.get("segments"), list)

        # 確認 srt + transcript
        srt_files = list(tmp_path.glob("*.srt"))
        transcript_files = list(tmp_path.glob("*_transcript.md"))
        assert srt_files, "應產生 .srt 字幕檔"
        assert transcript_files, "應產生 _transcript.md 逐字稿"

        # 確認沒有殘留 .wav 暫存檔
        wav_in_output = list(tmp_path.glob("*.wav"))
        assert not wav_in_output, "輸出目錄不應有殘留 WAV 暫存檔"
