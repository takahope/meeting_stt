"""共用取消原語（pipeline.cancellation）的行為測試。"""
from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from pipeline.cancellation import CancelledError, CancelToken, terminate_process


class TestCancelToken:
    def test_cancel_is_idempotent_and_updates_flag(self):
        token = CancelToken()
        assert token.is_cancelled is False
        token.raise_if_cancelled()  # 未取消不應拋出

        calls = 0

        def on_cancel() -> None:
            nonlocal calls
            calls += 1

        token.register_hook(on_cancel)
        token.cancel()
        token.cancel()  # 第二次呼叫應為冪等

        assert token.is_cancelled is True
        assert calls == 1
        with pytest.raises(CancelledError):
            token.raise_if_cancelled()

    def test_register_hook_after_cancel_runs_immediately_and_unregister_skips(self):
        token = CancelToken()
        ran: list[str] = []

        unregister = token.register_hook(lambda: ran.append("removed"))
        unregister()
        token.register_hook(lambda: ran.append("kept"))

        token.cancel()
        assert ran == ["kept"]

        # 已取消後再註冊應立即執行
        token.register_hook(lambda: ran.append("late"))
        assert ran == ["kept", "late"]

    def test_hook_exception_does_not_block_other_hooks_and_runs_outside_lock(self):
        token = CancelToken()
        order: list[str] = []

        def bad_hook() -> None:
            order.append("bad")
            raise RuntimeError("boom")

        def reentrant_hook() -> None:
            # 驗證執行 hook 時未持有內部鎖（否則此處會死鎖）
            assert token.is_cancelled is True
            token.register_hook(lambda: order.append("nested"))
            order.append("good")

        token.register_hook(bad_hook)
        token.register_hook(reentrant_hook)
        token.cancel()

        assert "bad" in order
        assert "good" in order
        assert "nested" in order

    def test_sleep_completes_when_not_cancelled(self):
        token = CancelToken()
        token.sleep(0.01)

    def test_sleep_raises_immediately_when_cancelled_before_or_during(self):
        already = CancelToken()
        already.cancel()
        with pytest.raises(CancelledError):
            already.sleep(5.0)

        token = CancelToken()
        t0 = time.monotonic()
        timer = threading.Timer(0.05, token.cancel)
        timer.start()
        try:
            with pytest.raises(CancelledError):
                token.sleep(5.0)
        finally:
            timer.cancel()
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5


class TestTerminateProcess:
    def test_terminate_process_stops_sleeping_subprocess_within_grace(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        t0 = time.monotonic()
        terminate_process(proc, grace_sec=1.5)
        elapsed = time.monotonic() - t0
        assert proc.poll() is not None
        assert elapsed < 2.0

    def test_terminate_process_escalates_to_kill_when_sigterm_ignored(self):
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('ready', flush=True); time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ready"
        t0 = time.monotonic()
        terminate_process(proc, grace_sec=0.1)
        elapsed = time.monotonic() - t0
        assert proc.poll() is not None
        assert elapsed < 1.5


class TestDiarizationCancellation:
    def test_mac_diarization_runs_in_subprocess_passes_hf_token_via_env_only_and_returns_embeddings(
        self, tmp_path, monkeypatch
    ):
        import json
        from unittest.mock import MagicMock

        import pipeline.diarization_backends as db
        from pipeline.models import SpeakerTurn

        wav = tmp_path / "meeting.wav"
        wav.write_bytes(b"RIFFfake")
        monkeypatch.setattr(db, "_is_mac", lambda: True)
        monkeypatch.setenv("HF_TOKEN", "hf_secret_never_in_json")

        seen_tasks: list[tuple[str, dict]] = []

        def _fake_popen(cmd, **kwargs):
            task_path = tmp_path / "copied_task.json"
            raw_task = open(cmd[2], encoding="utf-8").read()
            task = json.loads(raw_task)
            seen_tasks.append((raw_task, kwargs))
            Path_out = task["out_path"]
            with open(Path_out, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "turns": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 2.5}],
                        "embeddings": {"SPEAKER_00": [0.6, 0.8]},
                        "error": None,
                    },
                    fh,
                )
            proc = MagicMock()
            proc.returncode = 0
            proc.poll.return_value = 0
            proc.wait.return_value = 0
            return proc

        monkeypatch.setattr(db.subprocess, "Popen", _fake_popen)

        turns, embs = db.run_diarization_with_embeddings(
            db.get_backend("pyannote-community-1"),
            wav,
            num_speakers=2,
            cancel_token=CancelToken(),
        )
        assert turns == [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.5)]
        assert embs == {"SPEAKER_00": [0.6, 0.8]}
        assert len(seen_tasks) == 1
        raw_task, popen_kwargs = seen_tasks[0]
        assert "hf_secret_never_in_json" not in raw_task
        assert popen_kwargs["env"]["HF_TOKEN"] == "hf_secret_never_in_json"

        # nemotron3 亦走子程序
        seen_tasks.clear()
        turns_n, embs_n = db.run_diarization_with_embeddings(
            db.get_backend("nemotron3"),
            wav,
            cancel_token=CancelToken(),
        )
        assert turns_n == [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.5)]
        assert embs_n == {}
        assert json.loads(seen_tasks[0][0])["backend"] == "nemotron3"

    def test_mac_diarization_cancel_terminates_real_subprocess_within_2s(
        self, tmp_path, monkeypatch
    ):
        import pipeline.diarization_backends as db

        wav = tmp_path / "meeting.wav"
        wav.write_bytes(b"RIFFfake")
        monkeypatch.setattr(db, "_is_mac", lambda: True)

        token = CancelToken()
        started = threading.Event()
        spawned: list[subprocess.Popen] = []
        real_popen = subprocess.Popen

        def _fake_popen(cmd, **kwargs):
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            started.set()
            return proc

        monkeypatch.setattr(db.subprocess, "Popen", _fake_popen)

        def _cancel_soon() -> None:
            assert started.wait(timeout=2.0)
            token.cancel()

        t = threading.Thread(target=_cancel_soon, daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            db.run_diarization_with_embeddings(
                db.get_backend("nemotron3"),
                wav,
                cancel_token=token,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(spawned) == 1
        assert spawned[0].poll() is not None

    def test_diarization_worker_main_writes_turns_and_embeddings(self, tmp_path, monkeypatch):
        import json
        import platform
        import sys

        import pipeline._diarization_worker as worker
        import pipeline.diarization_backends as db
        from pipeline.models import SpeakerTurn

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(platform, "machine", lambda: "arm64")

        monkeypatch.setattr(
            db,
            "_pyannote_community1_mac_diarize",
            lambda wav_path, num_speakers=None: (
                [SpeakerTurn(speaker="SPEAKER_01", start=1.0, end=3.0)],
                {"SPEAKER_01": [1.0, 0.0]},
            ),
        )
        out_json = tmp_path / "out.json"
        task_json = tmp_path / "task.json"
        task_json.write_text(
            json.dumps(
                {
                    "backend": "pyannote-community-1",
                    "wav_path": str(tmp_path / "in.wav"),
                    "num_speakers": 2,
                    "out_path": str(out_json),
                }
            ),
            encoding="utf-8",
        )
        rc = worker._main(str(task_json))
        assert rc == 0
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["error"] is None
        assert payload["turns"] == [{"speaker": "SPEAKER_01", "start": 1.0, "end": 3.0}]
        assert payload["embeddings"] == {"SPEAKER_01": [1.0, 0.0]}

    @pytest.mark.parametrize(
        ("backend_name", "is_mac", "expected_target", "expected_embs"),
        [
            ("nemotron3-cuda", True, "nemotron_cuda", {}),
            ("pyannote-community-1-cuda", True, "pyannote_cuda", {"SPEAKER_02": [0.0, 1.0]}),
            ("nemotron3", False, "nemotron_cuda", {}),
            ("pyannote-community-1", False, "pyannote_cuda", {"SPEAKER_02": [0.0, 1.0]}),
            ("nemotron3", True, "nemotron_mac", {}),
        ],
    )
    def test_diarization_worker_main_dispatches_mac_and_cuda_backends(
        self, tmp_path, monkeypatch, backend_name, is_mac, expected_target, expected_embs
    ):
        import json

        import pipeline._diarization_worker as worker
        import pipeline.diarization_backends as db
        from pipeline.models import SpeakerTurn

        called: list[str] = []
        turn = SpeakerTurn(speaker="SPEAKER_02", start=0.5, end=2.0)

        monkeypatch.setattr(db, "_is_mac", lambda: is_mac)
        monkeypatch.setattr(
            db,
            "_nemotron3_mac_diarize",
            lambda wav_path, num_speakers=None: (called.append("nemotron_mac") or [turn]),
        )
        monkeypatch.setattr(
            db._Nemotron3CudaBackend,
            "diarize",
            lambda self, wav_path, num_speakers=None: (called.append("nemotron_cuda") or [turn]),
        )
        monkeypatch.setattr(
            db._PyannoteCommunity1CudaBackend,
            "diarize_with_embeddings",
            lambda self, wav_path, num_speakers=None: (
                called.append("pyannote_cuda") or ([turn], {"SPEAKER_02": [0.0, 1.0]})
            ),
        )

        out_json = tmp_path / "out.json"
        task_json = tmp_path / "task.json"
        task_json.write_text(
            json.dumps(
                {
                    "backend": backend_name,
                    "wav_path": str(tmp_path / "in.wav"),
                    "num_speakers": 2,
                    "out_path": str(out_json),
                }
            ),
            encoding="utf-8",
        )
        rc = worker._main(str(task_json))
        assert rc == 0
        assert called == [expected_target]
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["error"] is None
        assert payload["turns"] == [{"speaker": "SPEAKER_02", "start": 0.5, "end": 2.0}]
        assert payload["embeddings"] == expected_embs

    def test_run_diarization_with_embeddings_keeps_test_double_in_process_compat(self, tmp_path):
        import pipeline.diarization_backends as db
        from pipeline.models import SpeakerTurn

        class _TestDoubleBackend:
            name = "custom-double"

            def diarize(self, wav_path, num_speakers=None):
                return [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=1.0)]

        turns, embs = db.run_diarization_with_embeddings(
            _TestDoubleBackend(),
            tmp_path / "w.wav",
            cancel_token=CancelToken(),
        )
        assert turns == [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=1.0)]
        assert embs == {}

    def test_cuda_diarization_runs_in_subprocess_passes_hf_token_via_env_only_and_returns_embeddings(
        self, tmp_path, monkeypatch
    ):
        import json
        from unittest.mock import MagicMock

        import pipeline.diarization_backends as db
        from pipeline.models import SpeakerTurn

        assert hasattr(db, "_run_diarization_subprocess")
        assert db._run_mac_diarization_subprocess is db._run_diarization_subprocess

        wav = tmp_path / "meeting.wav"
        wav.write_bytes(b"RIFFfake")
        monkeypatch.setattr(db, "_is_mac", lambda: False)
        monkeypatch.setenv("HF_TOKEN", "hf_cuda_secret_never_in_json")

        seen_tasks: list[tuple[str, dict]] = []

        def _fake_popen(cmd, **kwargs):
            raw_task = open(cmd[2], encoding="utf-8").read()
            task = json.loads(raw_task)
            seen_tasks.append((raw_task, kwargs))
            with open(task["out_path"], "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "turns": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 2.5}],
                        "embeddings": {"SPEAKER_00": [0.6, 0.8]},
                        "error": None,
                    },
                    fh,
                )
            proc = MagicMock()
            proc.returncode = 0
            proc.poll.return_value = 0
            proc.wait.return_value = 0
            return proc

        monkeypatch.setattr(db.subprocess, "Popen", _fake_popen)

        turns, embs = db.run_diarization_with_embeddings(
            db.get_backend("pyannote-community-1"),
            wav,
            num_speakers=2,
            cancel_token=CancelToken(),
        )
        assert turns == [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.5)]
        assert embs == {"SPEAKER_00": [0.6, 0.8]}
        assert len(seen_tasks) == 1
        raw_task, popen_kwargs = seen_tasks[0]
        assert json.loads(raw_task)["backend"] == "pyannote-community-1-cuda"
        assert "hf_cuda_secret_never_in_json" not in raw_task
        assert popen_kwargs["env"]["HF_TOKEN"] == "hf_cuda_secret_never_in_json"

        seen_tasks.clear()
        turns_n, embs_n = db.run_diarization_with_embeddings(
            db.get_backend("nemotron3"),
            wav,
            cancel_token=CancelToken(),
        )
        assert turns_n == [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=2.5)]
        assert embs_n == {}
        assert json.loads(seen_tasks[0][0])["backend"] == "nemotron3-cuda"

    @pytest.mark.parametrize("backend_name", ["nemotron3", "pyannote-community-1"])
    def test_cuda_diarization_cancel_terminates_real_subprocess_within_2s(
        self, tmp_path, monkeypatch, backend_name
    ):
        import pipeline.diarization_backends as db

        wav = tmp_path / "meeting.wav"
        wav.write_bytes(b"RIFFfake")
        monkeypatch.setattr(db, "_is_mac", lambda: False)

        token = CancelToken()
        started = threading.Event()
        spawned: list[subprocess.Popen] = []
        real_popen = subprocess.Popen

        def _fake_popen(cmd, **kwargs):
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            started.set()
            return proc

        monkeypatch.setattr(db.subprocess, "Popen", _fake_popen)

        def _cancel_soon() -> None:
            assert started.wait(timeout=2.0)
            token.cancel()

        t = threading.Thread(target=_cancel_soon, daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            db.run_diarization_with_embeddings(
                db.get_backend(backend_name),
                wav,
                cancel_token=token,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(spawned) == 1
        assert spawned[0].poll() is not None


class TestEnsembleCancellation:
    def test_single_builtin_mac_engine_with_cancel_token_uses_subprocess_and_cancels(
        self, tmp_path, monkeypatch
    ):
        import subprocess as sp
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.cohere import CohereMacEngine
        from pipeline.ensemble import run_ensemble

        wav = tmp_path / "s.wav"
        wav.write_bytes(b"RIFFfake")
        seg = SegmentAudio(1, 0.0, 1.0, "SPEAKER_00", str(wav))

        token = CancelToken()
        started = threading.Event()
        spawned: list[sp.Popen] = []
        launched_cmds: list[list[str]] = []
        real_popen = sp.Popen

        def _fake_popen(cmd, **kwargs):
            launched_cmds.append(list(cmd))
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            started.set()
            return proc

        monkeypatch.setattr(sp, "Popen", _fake_popen)

        def _cancel_soon() -> None:
            assert started.wait(timeout=2.0)
            token.cancel()

        t = threading.Thread(target=_cancel_soon, daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            run_ensemble(
                [seg],
                [CohereMacEngine()],
                {},
                "zh",
                engine_concurrency=1,
                cancel_token=token,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(launched_cmds) == 1
        assert "_ensemble_worker.py" in launched_cmds[0][1]
        assert spawned[0].poll() is not None

    def test_multi_engine_cancel_terminates_all_active_and_skips_pending(
        self, tmp_path, monkeypatch
    ):
        import json
        import subprocess as sp
        from pipeline.engines.base import SegmentAudio
        from pipeline.engines.mac.breeze import BreezeMacEngine
        from pipeline.engines.mac.cohere import CohereMacEngine
        from pipeline.engines.mac.qwen3 import Qwen3MacEngine
        from pipeline.ensemble import run_ensemble

        wav = tmp_path / "s.wav"
        wav.write_bytes(b"RIFFfake")
        seg = SegmentAudio(1, 0.0, 1.0, "SPEAKER_00", str(wav))

        token = CancelToken()
        both_started = threading.Event()
        spawned: list[sp.Popen] = []
        launched_engines: list[str] = []
        real_popen = sp.Popen

        def _fake_popen(cmd, **kwargs):
            task = json.loads(open(cmd[2], encoding="utf-8").read())
            launched_engines.append(task["engine_cls"])
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            if len(spawned) == 2:
                both_started.set()
            return proc

        monkeypatch.setattr(sp, "Popen", _fake_popen)

        def _cancel_soon() -> None:
            assert both_started.wait(timeout=3.0)
            token.cancel()

        t = threading.Thread(target=_cancel_soon, daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            run_ensemble(
                [seg],
                [CohereMacEngine(), BreezeMacEngine(), Qwen3MacEngine()],
                {},
                "zh",
                engine_concurrency=2,
                cancel_token=token,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(launched_engines) == 2
        assert all(p.poll() is not None for p in spawned)
        assert not any("Qwen3" in cls for cls in launched_engines)

    def test_builtin_mac_engine_with_run_in_process_true_stays_in_process(
        self, tmp_path, monkeypatch
    ):
        import subprocess as sp
        from pipeline.engines.base import EngineResult, SegmentAudio
        from pipeline.engines.mac.whisper import WhisperMacEngine
        from pipeline.ensemble import run_ensemble

        class _InProcessMacStub(WhisperMacEngine):
            run_in_process = True
            name = "whisper"

            def load(self) -> None:
                pass

            def transcribe(self, segments, prompt, language):
                return [EngineResult(s.segment_id, "ok", None, None) for s in segments]

            def release(self) -> None:
                pass

        monkeypatch.setattr(
            sp,
            "Popen",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不應啟動子程序")),
        )
        seg = SegmentAudio(1, 0.0, 1.0, "SPEAKER_00", str(tmp_path / "s.wav"))
        res = run_ensemble([seg], [_InProcessMacStub()], {}, "zh", engine_concurrency=1, cancel_token=CancelToken())
        assert res["whisper"][0].text == "ok"


class TestTranscriptionStageCancellation:
    @staticmethod
    def _make_wav(path) -> None:
        import struct
        import wave

        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(struct.pack("<16000h", *([0] * 16000)))

    def test_run_transcription_cancels_during_diarization_without_fallback_or_asr(
        self, tmp_path, monkeypatch
    ):
        import subprocess as sp
        import tempfile
        import pipeline.diarization_backends as db
        from pipeline.audio import normalized_audio_wav
        from pipeline.engines.base import EngineResult
        from pipeline.transcription import run_transcription

        tmp_root = tmp_path / "tmp"
        tmp_root.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_root))
        monkeypatch.setattr(db, "_is_mac", lambda: True)

        audio = tmp_path / "meeting.wav"
        self._make_wav(audio)
        out_dir = tmp_path / "out"

        # 真實 FFmpeg 可能不在 PATH 或不需執行：用 pass-through 假轉檔在 tmp_root 建暫存 WAV 並驗證清理
        from contextlib import contextmanager

        @contextmanager
        def _fake_norm(input_path, cancel_token=None):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            wav = tmp_root / "meeting_16k_test.wav"
            self._make_wav(wav)
            try:
                yield wav
            finally:
                wav.unlink(missing_ok=True)

        monkeypatch.setattr("pipeline.audio.normalized_audio_wav", _fake_norm)

        started = threading.Event()
        spawned: list[sp.Popen] = []
        real_popen = sp.Popen

        def _fake_diarize_popen(cmd, **kwargs):
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            started.set()
            return proc

        monkeypatch.setattr(db.subprocess, "Popen", _fake_diarize_popen)

        called_on_diarized: list[bool] = []
        engine_called: list[bool] = []

        class _ShouldNeverRunEngine:
            name = "never"
            supports_biasing = False
            supports_word_timestamps = False

            def load(self) -> None:
                engine_called.append(True)

            def transcribe(self, segments, prompt, language):
                engine_called.append(True)
                return [EngineResult(s.segment_id, "x", None, None) for s in segments]

            def release(self) -> None:
                pass

        token = CancelToken()

        def _cancel_soon() -> None:
            assert started.wait(timeout=2.0)
            token.cancel()

        t = threading.Thread(target=_cancel_soon, daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            run_transcription(
                audio_path=audio,
                engine_list=[_ShouldNeverRunEngine()],
                backend=db.get_backend("nemotron3"),
                output_dir=out_dir,
                on_diarized=lambda *_a: called_on_diarized.append(True),
                cancel_token=token,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(spawned) == 1
        assert spawned[0].poll() is not None
        assert called_on_diarized == []
        assert engine_called == []
        assert not (out_dir / "meeting_raw_asr.json").exists()
        assert list(tmp_root.iterdir()) == []

    def test_run_transcription_cancels_after_on_diarized_and_during_ensemble(
        self, tmp_path, monkeypatch
    ):
        import subprocess as sp
        import tempfile
        from contextlib import contextmanager
        from pipeline.engines.mac.cohere import CohereMacEngine
        from pipeline.models import SpeakerTurn
        from pipeline.transcription import run_transcription

        tmp_root = tmp_path / "tmp"
        tmp_root.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_root))

        audio = tmp_path / "meeting.wav"
        self._make_wav(audio)
        out_dir = tmp_path / "out"

        @contextmanager
        def _fake_norm(input_path, cancel_token=None):
            wav = tmp_root / "meeting_16k_test.wav"
            self._make_wav(wav)
            try:
                yield wav
            finally:
                wav.unlink(missing_ok=True)

        monkeypatch.setattr("pipeline.audio.normalized_audio_wav", _fake_norm)

        class _FastBackend:
            name = "fast-double"

            def diarize(self, wav_path, num_speakers=None):
                return [SpeakerTurn(speaker="SPEAKER_00", start=0.0, end=0.8)]

        # 1. on_diarized 階段觸發取消 → 不進入 run_ensemble、不寫 raw_asr.json
        real_popen = sp.Popen
        token1 = CancelToken()
        monkeypatch.setattr(
            sp,
            "Popen",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不應啟動 ASR 子程序")),
        )
        with pytest.raises(CancelledError):
            run_transcription(
                audio_path=audio,
                engine_list=[CohereMacEngine()],
                backend=_FastBackend(),
                output_dir=out_dir,
                on_diarized=lambda *_a: token1.cancel(),
                cancel_token=token1,
            )
        assert not (out_dir / "meeting_raw_asr.json").exists()
        assert list(tmp_root.iterdir()) == []

        # 2. run_ensemble 階段觸發取消 → 終止子程序、清暫存、不寫 raw_asr.json
        token2 = CancelToken()
        started = threading.Event()
        spawned: list[sp.Popen] = []

        def _fake_asr_popen(cmd, **kwargs):
            proc = real_popen(
                [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            spawned.append(proc)
            started.set()
            return proc

        monkeypatch.setattr(sp, "Popen", _fake_asr_popen)
        t = threading.Thread(target=lambda: (started.wait(2.0), token2.cancel()), daemon=True)
        t.start()
        t0 = time.monotonic()
        with pytest.raises(CancelledError):
            run_transcription(
                audio_path=audio,
                engine_list=[CohereMacEngine()],
                backend=_FastBackend(),
                output_dir=out_dir,
                engine_concurrency=1,
                cancel_token=token2,
            )
        elapsed = time.monotonic() - t0
        t.join(timeout=2.0)

        assert elapsed < 2.0
        assert len(spawned) == 1
        assert spawned[0].poll() is not None
        assert not (out_dir / "meeting_raw_asr.json").exists()
        assert list(tmp_root.iterdir()) == []

    def test_transcribe_recording_forwards_cancel_token_and_cleans_prompts(
        self, tmp_path, monkeypatch
    ):
        import pipeline.transcription as tr

        audio = tmp_path / "m.wav"
        self._make_wav(audio)
        prompt_tmp = tmp_path / "auto_prompts.json"
        prompt_tmp.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(tr, "compile_glossary_asr_prompts", lambda *a, **kw: prompt_tmp)

        token = CancelToken()
        seen: dict = {}

        def _fake_run(**kw):
            seen.update(kw)
            raise CancelledError("中斷")

        monkeypatch.setattr(tr, "run_transcription", _fake_run)
        with pytest.raises(CancelledError):
            tr.transcribe_recording(
                audio,
                output_dir=tmp_path / "out",
                engines=["cohere"],
                diarization="none",
                cancel_token=token,
            )
        assert seen["cancel_token"] is token
        assert not prompt_tmp.exists()

    def test_meeting_pipeline_passes_cancel_token_to_normalized_audio_wav(
        self, tmp_path, monkeypatch
    ):
        import sys
        from contextlib import contextmanager
        import meeting_pipeline as mp

        monkeypatch.setattr(sys, "platform", "darwin")

        audio = tmp_path / "meeting.m4a"
        audio.write_bytes(b"fake")
        seen: dict = {}

        @contextmanager
        def _fake_norm(input_path, cancel_token=None):
            seen["cancel_token"] = cancel_token
            raise CancelledError("中斷")
            yield input_path  # pragma: no cover

        monkeypatch.setattr(mp, "normalized_audio_wav", _fake_norm)
        rc = mp.main([str(audio), "--output-dir", str(tmp_path / "out"), "--no-summary"])
        assert rc == 130
        assert isinstance(seen.get("cancel_token"), CancelToken)
        assert seen["cancel_token"].is_cancelled is True

    def test_sigint_cancel_scope_cancels_token_on_keyboard_interrupt_and_restores_handler(self):
        import signal
        from pipeline.cancellation import sigint_cancel_scope

        token = CancelToken()
        prev = signal.getsignal(signal.SIGINT)
        with pytest.raises(KeyboardInterrupt):
            with sigint_cancel_scope(token):
                raise KeyboardInterrupt()
        assert token.is_cancelled is True
        assert signal.getsignal(signal.SIGINT) == prev

    def test_accepts_cancel_token_helper(self):
        from pipeline.cancellation import accepts_cancel_token

        assert accepts_cancel_token(lambda x, cancel_token=None: None) is True
        assert accepts_cancel_token(lambda x, **kwargs: None) is True
        assert accepts_cancel_token(lambda x: None) is False





