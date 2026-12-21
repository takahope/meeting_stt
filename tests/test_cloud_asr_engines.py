from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from pipeline.config import AsrProviderProfile
from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio
from pipeline.engines.cloud import GeminiTranscribeEngine, OpenAiAudioCompatEngine
from pipeline.ensemble import run_ensemble


def _segments(tmp_path: Path) -> list[SegmentAudio]:
    return [
        SegmentAudio(1, 0.0, 1.0, "SPEAKER_00", str(tmp_path / "one.wav")),
        SegmentAudio(2, 2.0, 3.0, "SPEAKER_01", str(tmp_path / "two.wav")),
    ]


def _profile(kind: str = "openai-audio-compat", **changes) -> AsrProviderProfile:
    values = dict(
        name="cloud",
        kind=kind,
        model="test-model",
        base_url="https://example.test/v1",
        api_key="super-secret-key",
    )
    values.update(changes)
    return AsrProviderProfile(**values)


def test_gemini_whole_audio_uses_interactions_api_and_projects_word_annotations(
    tmp_path: Path,
) -> None:
    """真實 SDK schema 必須接受請求，word_info 必須投影回說話者段落。"""
    interaction_types = pytest.importorskip("google.genai.interactions")
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"wav")
    uploaded = SimpleNamespace(
        name="files/one", uri="https://files.test/one", mime_type="audio/wav"
    )
    files = MagicMock()
    files.upload.return_value = uploaded
    interactions = MagicMock()
    captured: dict = {}

    def create(**kwargs):
        # 不用 MagicMock 接受任意 JSON；讓目前安裝的 SDK 驗證真實請求型別。
        interaction_types.CreateModelInteraction(**kwargs)
        captured.update(kwargs)
        return interaction_types.Interaction(status="in_progress", id="interaction-1")

    interactions.create.side_effect = create
    interactions.get.return_value = interaction_types.Interaction(
        status="completed",
        output_text="我们开会",
        steps=[{
            "type": "model_output",
            "content": [{
                "type": "text",
                "text": "我们开会",
                "annotations": [
                    {
                        "type": "word_info",
                        "text": "我们",
                        "start_offset": "0.200s",
                        "end_offset": "0.500s",
                    },
                    {
                        "type": "word_info",
                        "text": "开会",
                        "start_offset": "2.200s",
                        "end_offset": "2.500s",
                    },
                ],
            }],
        }],
    )
    client = SimpleNamespace(files=files, interactions=interactions)
    engine = GeminiTranscribeEngine(_profile("gemini-transcribe"), client=client)

    results = engine.transcribe_whole_audio(
        audio,
        _segments(tmp_path),
        EnginePrompt("領域詞：GCB", terms=["GCB", "ISMS"]),
        "zh",
    )

    transcription = captured["generation_config"]["transcription_config"]
    assert captured["background"] is True
    assert captured["input"] == [{
        "type": "audio",
        "uri": "https://files.test/one",
        "mime_type": "audio/wav",
    }]
    assert transcription["mode"] == {
        "type": "verbatim",
        "timestamp_granularities": ["word"],
    }
    assert transcription["custom_vocabulary"] == ["GCB", "ISMS"]
    assert transcription["language_codes"] == ["zh"]
    interactions.get.assert_called_once_with("interaction-1")
    # OpenCC 只在 ensemble 統一後處理，引擎不重複轉換。
    assert [r.text for r in results] == ["我们", "开会"]
    assert results[1].words[0].start == 2.2
    files.delete.assert_called_once_with(name="files/one")


def test_openai_word_timestamps_form_and_principal_projection(tmp_path: Path) -> None:
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"small")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "text": "我们开会",
                "words": [
                    {"word": "我们", "start": 0.2, "end": 0.5},
                    {"word": "开会", "start": 1.4, "end": 1.6},
                ],
            },
        )

    engine = OpenAiAudioCompatEngine(
        _profile(max_upload_mb=24),
        transport=httpx.MockTransport(handler),
    )
    results = engine.transcribe_whole_audio(
        audio,
        _segments(tmp_path),
        EnginePrompt("GCB、ISMS", terms=["GCB", "ISMS"]),
        "en",
    )

    assert len(requests) == 1
    body = requests[0].content.decode("utf-8")
    assert 'name="response_format"\r\n\r\nverbose_json' in body
    assert 'name="timestamp_granularities[]"\r\n\r\nword' in body
    assert 'name="prompt"\r\n\r\nGCB、ISMS' in body
    assert requests[0].headers["authorization"] == "Bearer super-secret-key"
    # 夾縫 1.5 距離第一段結尾（0.5）比第二段起點（0.5）相同，歸前段。
    assert results[0].text == "我们开会"
    assert results[1].text == ""


def test_openai_without_word_timestamps_uses_segments_and_returns_none(tmp_path: Path) -> None:
    for segment in _segments(tmp_path):
        Path(segment.wav_path).write_bytes(b"audio")
    formats: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8")
        formats.append("verbose_json" if "verbose_json" in body else "json")
        return httpx.Response(200, json={"text": "plain text"})

    engine = OpenAiAudioCompatEngine(
        _profile(supports_word_timestamps=False),
        transport=httpx.MockTransport(handler),
    )
    results = engine.transcribe(_segments(tmp_path), EnginePrompt(None), "en")

    assert len(formats) == 2
    assert all(fmt == "json" for fmt in formats)
    assert [r.words for r in results] == [None, None]


def test_openai_text_only_whole_response_falls_back_to_segments(tmp_path: Path) -> None:
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"whole")
    segments = _segments(tmp_path)
    for segment in segments:
        Path(segment.wav_path).write_bytes(b"part")
    requested_files: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_files.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"text": "segment text"})

    engine = OpenAiAudioCompatEngine(_profile(), transport=httpx.MockTransport(handler))
    results = engine.transcribe_whole_audio(audio, segments, None, "en")

    assert len(requested_files) == 3
    assert [r.text for r in results] == ["segment text", "segment text"]
    assert all(r.words is None for r in results)


def test_openai_empty_word_list_is_silence_not_missing_timestamp_support(tmp_path: Path) -> None:
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"whole")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"text": "", "words": []})

    engine = OpenAiAudioCompatEngine(_profile(), transport=httpx.MockTransport(handler))
    results = engine.transcribe_whole_audio(audio, _segments(tmp_path), None, "en")

    assert calls == 1
    assert [r.text for r in results] == ["", ""]


def test_openai_oversized_wav_is_split_and_offsets_are_absolute(tmp_path: Path) -> None:
    audio = tmp_path / "large.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 1600)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"text": "x", "words": [{"word": "x", "start": 0.005, "end": 0.01}]},
        )

    engine = OpenAiAudioCompatEngine(
        _profile(max_upload_mb=0.001),
        transport=httpx.MockTransport(handler),
    )
    results = engine.transcribe_whole_audio(
        audio,
        [SegmentAudio(1, 0.0, 0.02, "S", str(audio)), SegmentAudio(2, 0.03, 0.05, "S", str(audio))],
        None,
        "en",
    )

    assert calls > 1
    all_words = [word for result in results for word in (result.words or [])]
    assert any(word.start > 0.02 for word in all_words)
    assert [r.error for r in results] == [None, None]


def test_mixed_parallel_keeps_secrets_out_of_local_tasks_and_isolates_cloud_errors(tmp_path: Path) -> None:
    from pipeline.engines.mac.cohere import CohereMacEngine

    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"small")
    segments = _segments(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "denied"})

    cloud = OpenAiAudioCompatEngine(_profile(), transport=httpx.MockTransport(handler))
    tasks: list[str] = []

    def fake_popen(command, **kwargs):
        task_text = Path(command[2]).read_text(encoding="utf-8")
        tasks.append(task_text)
        task = json.loads(task_text)
        Path(task["out_path"]).write_text(json.dumps([
            {"segment_id": 1, "text": "本地一", "words": None, "error": None},
            {"segment_id": 2, "text": "本地二", "words": None, "error": None},
        ]), encoding="utf-8")
        process = MagicMock()
        process.returncode = 0
        return process

    with patch.object(subprocess, "Popen", side_effect=fake_popen):
        results = run_ensemble(
            segments,
            [CohereMacEngine(), cloud],
            {},
            "zh",
            engine_concurrency=2,
            whole_audio_path=audio,
        )

    assert len(tasks) == 1
    assert "super-secret-key" not in tasks[0]
    assert [r.text for r in results["cohere"]] == ["本地一", "本地二"]
    assert all(r.error is not None for r in results["asr:cloud"])


def test_raw_engine_metadata_round_trip_preserves_profile_model_locality_and_time(tmp_path: Path) -> None:
    from pipeline.raw_asr import RawAsr, RawEngineInfo, read_raw_asr, write_raw_asr

    path = tmp_path / "raw_asr.json"
    write_raw_asr(path, RawAsr(
        recording="meeting.wav",
        language="zh",
        diarization_backend="none",
        asr_prompts_ref={},
        segments=[],
        engines={
            "asr:gemini-prod": RawEngineInfo(
                spec="asr:gemini-prod",
                model="gemini-transcribe-1",
                runtime="google-genai",
                locality="cloud",
                seconds=12.345,
            ),
        },
    ))

    info = read_raw_asr(path).engines["asr:gemini-prod"]
    assert info.spec == "asr:gemini-prod"
    assert info.model == "gemini-transcribe-1"
    assert info.locality == "cloud"
    assert info.seconds == 12.345


def test_transcription_records_cloud_profile_and_locality(tmp_path: Path) -> None:
    from pipeline.diarization_backends import get_backend
    from pipeline.raw_asr import read_raw_asr
    from pipeline.transcription import run_transcription

    audio = tmp_path / "meeting.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 1600)

    engine = OpenAiAudioCompatEngine(
        _profile(name="openai-prod"),
        transport=httpx.MockTransport(lambda _request: httpx.Response(
            200,
            json={"text": "text", "words": [{"word": "text", "start": 0.0, "end": 0.05}]},
        )),
    )
    output = run_transcription(
        audio,
        [engine],
        get_backend("none"),
        language="en",
        output_dir=tmp_path / "out",
    )

    info = read_raw_asr(output).engines["asr:openai-prod"]
    assert info.spec == "asr:openai-prod"
    assert info.model == "test-model"
    assert info.locality == "cloud"
    assert info.seconds >= 0


def test_gemini_transcribe_cancels_during_polling_and_between_segments(tmp_path: Path) -> None:
    import threading
    import time

    from pipeline.cancellation import CancelledError, CancelToken

    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"wav")
    uploaded = SimpleNamespace(
        name="files/cancel-me", uri="https://files.test/cancel", mime_type="audio/wav"
    )
    files = MagicMock()
    files.upload.return_value = uploaded
    interactions = MagicMock()
    interactions.create.return_value = SimpleNamespace(status="in_progress", id="int-1")
    interactions.get.return_value = SimpleNamespace(status="in_progress", id="int-1")

    client = SimpleNamespace(files=files, interactions=interactions)
    engine = GeminiTranscribeEngine(
        _profile("gemini-transcribe", timeout_sec=30.0), client=client
    )

    token = CancelToken()
    timer = threading.Timer(0.05, token.cancel)
    timer.start()
    t0 = time.monotonic()
    try:
        with pytest.raises(CancelledError):
            engine.transcribe_whole_audio(
                audio, _segments(tmp_path), None, "zh", cancel_token=token
            )
    finally:
        timer.cancel()
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    files.delete.assert_called_once_with(name="files/cancel-me")

    # 逐段呼叫間取消：第 1 段後取消，第 2 段不應送出且直接拋 CancelledError
    segs = _segments(tmp_path)
    for seg in segs:
        Path(seg.wav_path).write_bytes(b"wav")
    token2 = CancelToken()
    upload_calls = 0

    def _upload_and_cancel(file: str):
        nonlocal upload_calls
        upload_calls += 1
        token2.cancel()
        return uploaded

    files2 = MagicMock()
    files2.upload.side_effect = _upload_and_cancel
    interactions2 = MagicMock()
    interactions2.create.return_value = SimpleNamespace(status="completed", output_text="第一段", steps=[])
    engine2 = GeminiTranscribeEngine(_profile("gemini-transcribe"), client=SimpleNamespace(files=files2, interactions=interactions2))
    with pytest.raises(CancelledError):
        engine2.transcribe(segs, None, "zh", cancel_token=token2)
    assert upload_calls == 1


def test_openai_audio_compat_cancels_between_segments_and_chunks(tmp_path: Path) -> None:
    from pipeline.cancellation import CancelledError, CancelToken

    segs = _segments(tmp_path)
    for seg in segs:
        Path(seg.wav_path).write_bytes(b"audio")

    token = CancelToken()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        token.cancel()
        return httpx.Response(200, json={"text": "first"})

    engine = OpenAiAudioCompatEngine(_profile(), transport=httpx.MockTransport(handler))
    with pytest.raises(CancelledError):
        engine.transcribe(segs, None, "en", cancel_token=token)
    assert calls == 1

    # 整場切分塊上傳期間取消：第 1 塊後立即中止
    audio = tmp_path / "large.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 1600)

    token2 = CancelToken()
    chunk_calls = 0

    def chunk_handler(request: httpx.Request) -> httpx.Response:
        nonlocal chunk_calls
        chunk_calls += 1
        token2.cancel()
        return httpx.Response(
            200,
            json={"text": "x", "words": [{"word": "x", "start": 0.005, "end": 0.01}]},
        )

    engine2 = OpenAiAudioCompatEngine(
        _profile(max_upload_mb=0.001),
        transport=httpx.MockTransport(chunk_handler),
    )
    with pytest.raises(CancelledError):
        engine2.transcribe_whole_audio(
            audio,
            [SegmentAudio(1, 0.0, 0.02, "S", str(audio))],
            None,
            "en",
            cancel_token=token2,
        )
    assert chunk_calls == 1

