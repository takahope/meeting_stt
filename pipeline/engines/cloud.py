"""Gemini Transcribe 與 OpenAI 相容雲端／HTTP ASR 引擎。

雲端 SDK 與 HTTP 相依皆延遲載入。金鑰只保留於程序記憶體；文字轉繁與
幻覺過濾由 ``pipeline.ensemble`` 統一處理，避免重複轉換。
"""
from __future__ import annotations

import io
import json
import tempfile
import time
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipeline.cancellation import CancelledError
from pipeline.config import AsrProviderProfile
from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio, normalize_language_hint
from pipeline.models import WordToken

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken

_ASR_MODEL_KEYWORDS: tuple[str, ...] = (
    "transcribe",
    "whisper",
    "asr",
    "stt",
    "speech",
    "audio",
    "sensevoice",
    "paraformer",
    "canary",
    "parakeet",
    "breeze",
    "cohere",
    "qwen3-asr",
    "voxtral",
    "chirp",
)
_MAX_GEMINI_LIST_MODELS = 500


def _build_silent_wav_bytes(duration_sec: float = 0.5, sample_rate: int = 16000) -> bytes:
    """於記憶體內產生極短全靜音 WAV（零會議內容），供 ASR 模型探測使用。"""
    buf = io.BytesIO()
    frame_count = max(1, int(sample_rate * duration_sec))
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * frame_count)
    return buf.getvalue()


def _normalize_gemini_model_id(raw_name: str) -> str:
    """剝除 Gemini Developer / Vertex Google 預設前綴，保留非 Google publisher 完整路徑。"""
    cleaned = raw_name.strip()
    if cleaned.startswith("publishers/google/models/"):
        return cleaned.removeprefix("publishers/google/models/")
    if cleaned.startswith("models/"):
        return cleaned.removeprefix("models/")
    return cleaned


def _dedupe_strings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        item = raw.strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _partition_asr_models(models: list[str], *, kind: str) -> tuple[list[str], list[str]]:
    """將模型去重並依 ASR 關聯度排在前方，同時保留所有自訂／代理模型不隱藏。"""
    unique = _dedupe_strings(models)
    if kind == "gemini-transcribe":
        transcribe_hits: list[str] = []
        gemini_hits: list[str] = []
        rest: list[str] = []
        for model in unique:
            lower = model.lower()
            if "transcribe" in lower:
                transcribe_hits.append(model)
            elif "gemini" in lower:
                gemini_hits.append(model)
            else:
                rest.append(model)
        recommended = transcribe_hits + gemini_hits
        return recommended + rest, recommended

    recommended = [
        model for model in unique
        if any(keyword in model.lower() for keyword in _ASR_MODEL_KEYWORDS)
    ]
    recommended_set = set(recommended)
    rest = [model for model in unique if model not in recommended_set]
    return recommended + rest, recommended


def project_whole_audio_words(
    segments: list[SegmentAudio], words: list[WordToken]
) -> list[EngineResult]:
    """將全場絕對時間 Word 依中點與最近邊界投影至各說話者段落。"""
    grouped: list[list[WordToken]] = [[] for _ in segments]
    for word in words:
        midpoint = (word.start + word.end) / 2
        candidates = [
            (0.0, index) for index, segment in enumerate(segments)
            if segment.start <= midpoint <= segment.end
        ]
        if not candidates:
            candidates = [
                (
                    min(abs(midpoint - segment.start), abs(midpoint - segment.end)),
                    index,
                )
                for index, segment in enumerate(segments)
            ]
        if candidates:
            grouped[min(candidates)[1]].append(word)
    return [
        EngineResult(
            segment_id=segment.segment_id,
            text="".join(word.word for word in grouped[index]),
            words=grouped[index] or None,
            error=None,
        )
        for index, segment in enumerate(segments)
    ]


def _response_dict(response: Any) -> dict[str, Any]:
    if isinstance(response, dict):
        return response
    if hasattr(response, "model_dump"):
        return response.model_dump()
    if hasattr(response, "to_dict"):
        return response.to_dict()
    text = getattr(response, "text", None)
    if isinstance(text, str):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {"text": text}
    return {"text": text or ""}


def _response_text_and_words(response: Any) -> tuple[str, list[WordToken] | None]:
    payload = _response_dict(response)
    text = str(payload.get("text") or "")
    raw_words = payload.get("words")
    if raw_words is None:
        return text, None
    words: list[WordToken] = []
    for raw in raw_words:
        word = raw.get("word") if isinstance(raw, dict) else getattr(raw, "word", None)
        start = raw.get("start") if isinstance(raw, dict) else getattr(raw, "start", None)
        end = raw.get("end") if isinstance(raw, dict) else getattr(raw, "end", None)
        if word is None or start is None or end is None:
            return text, None
        words.append(WordToken(str(word), float(start), float(end)))
    return text, words


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _offset_seconds(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).removesuffix("s"))
    except ValueError:
        return None


def _interaction_text_and_words(response: Any) -> tuple[str, list[WordToken] | None]:
    """解析 Interactions API 的文字與 word_info annotations。"""
    text = str(_field(response, "output_text", "") or "")
    text_parts: list[str] = []
    words: list[WordToken] = []
    for step in _field(response, "steps", []) or []:
        for content in _field(step, "content", []) or []:
            content_text = _field(content, "text")
            if isinstance(content_text, str):
                text_parts.append(content_text)
            for annotation in _field(content, "annotations", []) or []:
                if _field(annotation, "type") != "word_info":
                    continue
                word = _field(annotation, "text")
                start = _offset_seconds(_field(annotation, "start_offset"))
                end = _offset_seconds(_field(annotation, "end_offset"))
                if word is None or start is None or end is None:
                    return text or "".join(text_parts), None
                words.append(WordToken(str(word), start, end))
    return text or "".join(text_parts), words or None


def _collect_segment_results(
    segments: list[SegmentAudio],
    request_one: Any,
    cancel_token: CancelToken | None = None,
) -> list[EngineResult]:
    """逐段收集結果，把單段供應商錯誤留在對應段落；手動停止時立即拋出。"""
    results: list[EngineResult] = []
    for segment in segments:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        try:
            text, words = request_one(Path(segment.wav_path))
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            results.append(EngineResult(segment.segment_id, text, words, None))
        except (CancelledError, KeyboardInterrupt):
            raise
        except Exception as exc:
            if cancel_token is not None and cancel_token.is_cancelled:
                cancel_token.raise_if_cancelled()
            results.append(EngineResult(segment.segment_id, None, None, str(exc)))
    return results


class _CloudAsrEngineBase:
    """雲端引擎共用的設定檔能力與逐段錯誤隔離。"""

    run_in_process = True
    supports_biasing = True

    def __init__(self, profile: AsrProviderProfile, *, client: Any | None = None) -> None:
        self.profile = profile
        self.name = f"asr:{profile.name}"
        self._model_id = profile.model
        self.supports_word_timestamps = profile.supports_word_timestamps
        self.whole_audio = profile.whole_audio
        self.supports_whole_audio = profile.whole_audio and profile.supports_word_timestamps
        self._injected_client = client
        self._client = client

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> list[EngineResult]:
        return _collect_segment_results(
            segments,
            lambda audio_path: self._request(audio_path, prompt, language, cancel_token=cancel_token),
            cancel_token=cancel_token,
        )

    def _request(
        self,
        audio_path: Path,
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> tuple[str, list[WordToken] | None]:
        raise NotImplementedError

    def list_models(self) -> list[str]:
        raise NotImplementedError

    def test_connection(self) -> str:
        raise NotImplementedError


class GeminiTranscribeEngine(_CloudAsrEngineBase):
    """Google Gemini Transcribe 整場／逐段轉接器（支援替換 client）。"""

    def load(self) -> None:
        if self._client is not None:
            return
        try:
            from google import genai  # type: ignore[import-not-found]  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeError("缺少 Gemini ASR 相依套件，請安裝 cloud-asr extras（google-genai）") from exc
        kwargs: dict[str, Any] = {}
        if self.profile.auth_mode == "ai-studio":
            kwargs["http_options"] = {"api_version": "v1beta"}
        if self.profile.auth_mode == "vertex-ai":
            kwargs.update(
                vertexai=True,
                project=self.profile.project,
                location=self.profile.location,
            )
        if self.profile.api_key:
            kwargs["api_key"] = self.profile.api_key
        self._client = genai.Client(**kwargs)

    def release(self) -> None:
        if self._injected_client is None:
            self._client = None

    def _request(
        self,
        audio_path: Path,
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> tuple[str, list[WordToken] | None]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        self.load()
        assert self._client is not None
        uploaded = self._client.files.upload(file=str(audio_path))
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            mode: dict[str, Any] | str
            if self.profile.mode == "verbatim":
                mode = {"type": "verbatim"}
                if self.profile.supports_word_timestamps:
                    mode["timestamp_granularities"] = ["word"]
            else:
                # Smart transcription 與單字時間戳不相容；缺時間時沿用逐段降級。
                mode = "smart"
            transcription: dict[str, Any] = {"mode": mode}
            if prompt is not None and prompt.terms:
                transcription["custom_vocabulary"] = list(prompt.terms[:1000])
            effective_language = normalize_language_hint(language)
            if effective_language:
                transcription["language_codes"] = [effective_language]
            interaction = self._client.interactions.create(
                model=self.profile.model,
                input=[{
                    "type": "audio",
                    "uri": uploaded.uri,
                    "mime_type": uploaded.mime_type,
                }],
                generation_config={"transcription_config": transcription},
                background=True,
            )
            deadline = time.monotonic() + self.profile.timeout_sec
            while _field(interaction, "status") in ("in_progress", "queued", "idle"):
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                if time.monotonic() >= deadline:
                    raise TimeoutError("Gemini Transcribe 背景轉錄逾時")
                interaction_id = _field(interaction, "id")
                if not interaction_id:
                    raise RuntimeError("Gemini Transcribe 背景任務缺少 interaction ID")
                if cancel_token is not None:
                    cancel_token.sleep(0.1)
                    cancel_token.raise_if_cancelled()
                else:
                    time.sleep(0.1)
                interaction = self._client.interactions.get(interaction_id)
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if _field(interaction, "status") != "completed":
                errors = _field(interaction, "errors")
                raise RuntimeError(f"Gemini Transcribe 轉錄失敗：{errors or _field(interaction, 'status')}")
            return _interaction_text_and_words(interaction)
        finally:
            name = getattr(uploaded, "name", None)
            if name:
                try:
                    self._client.files.delete(name=name)
                except Exception:
                    pass

    def transcribe_whole_audio(
        self,
        audio_wav_path: str | Path,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> list[EngineResult]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        _text, words = self._request(Path(audio_wav_path), prompt, language, cancel_token=cancel_token)
        if words is None:
            return self.transcribe(segments, prompt, language, cancel_token=cancel_token)
        return project_whole_audio_words(segments, words)

    def list_models(self) -> list[str]:
        self.load()
        assert self._client is not None
        listed = self._client.models.list(config={"page_size": 100})
        models: list[str] = []
        for index, item in enumerate(listed):
            if index >= _MAX_GEMINI_LIST_MODELS:
                break
            raw_name = getattr(item, "name", None)
            if isinstance(raw_name, str) and raw_name.strip():
                models.append(_normalize_gemini_model_id(raw_name))
        return _dedupe_strings(models)

    def test_connection(self) -> str:
        model_name = self.profile.model.strip()
        if not model_name:
            raise ValueError("請先輸入或載入並選擇要測試的模型名稱")
        self.load()
        assert self._client is not None
        model_obj = self._client.models.get(model=model_name)
        resolved = getattr(model_obj, "name", None) or model_name
        return _normalize_gemini_model_id(str(resolved))


class OpenAiAudioCompatEngine(_CloudAsrEngineBase):
    """OpenAI ``/audio/transcriptions`` multipart 相容轉接器。"""

    def __init__(
        self,
        profile: AsrProviderProfile,
        *,
        transport: Any | None = None,
        client: Any | None = None,
    ) -> None:
        super().__init__(profile, client=client)
        self._transport = transport

    def load(self) -> None:
        if self._client is not None:
            return
        try:
            import httpx  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeError("缺少 OpenAI 相容 ASR 相依套件，請安裝 cloud-asr extras（httpx）") from exc
        self._client = httpx.Client(
            transport=self._transport,
            timeout=self.profile.timeout_sec,
        )

    def release(self) -> None:
        if self._client is not None and self._injected_client is None:
            self._client.close()
            self._client = None

    @property
    def _url(self) -> str:
        base = self.profile.base_url.rstrip("/")
        return base if base.endswith("/audio/transcriptions") else base + "/audio/transcriptions"

    def _request(
        self,
        audio_path: Path,
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> tuple[str, list[WordToken] | None]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        self.load()
        assert self._client is not None
        data: dict[str, str] = {
            "model": self.profile.model,
            "response_format": "verbose_json" if self.profile.supports_word_timestamps else "json",
        }
        if self.profile.supports_word_timestamps:
            data["timestamp_granularities[]"] = "word"
        if prompt is not None and prompt.text:
            data["prompt"] = prompt.text
        effective_language = normalize_language_hint(language)
        if effective_language:
            data["language"] = effective_language
        headers = {"Authorization": f"Bearer {self.profile.api_key}"} if self.profile.api_key else {}

        unregister = None
        if cancel_token is not None:
            client_ref = self._client

            def _abort_client() -> None:
                if self._injected_client is None:
                    try:
                        client_ref.close()
                    except Exception:
                        pass

            unregister = cancel_token.register_hook(_abort_client)
        try:
            with audio_path.open("rb") as audio_file:
                response = self._client.post(
                    self._url,
                    data=data,
                    files={"file": (audio_path.name, audio_file, "audio/wav")},
                    headers=headers,
                )
        except Exception:
            if cancel_token is not None and cancel_token.is_cancelled:
                cancel_token.raise_if_cancelled()
            raise
        finally:
            if unregister is not None:
                unregister()
            if (
                cancel_token is not None
                and cancel_token.is_cancelled
                and self._injected_client is None
            ):
                self._client = None

        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if response.status_code >= 400:
            detail = response.text[:300]
            raise RuntimeError(f"OpenAI 相容 ASR HTTP {response.status_code}：{detail}")
        return _response_text_and_words(response.json())

    def _whole_words(
        self,
        audio_path: Path,
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> list[WordToken] | None:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if audio_path.stat().st_size <= self.profile.max_upload_mb * 1024 * 1024:
            return self._request(audio_path, prompt, language, cancel_token=cancel_token)[1]

        all_words: list[WordToken] = []
        with wave.open(str(audio_path), "rb") as source:
            params = source.getparams()
            frame_rate = source.getframerate()
            max_data_bytes = max(1, int(self.profile.max_upload_mb * 1024 * 1024) - 1024)
            frames_per_chunk = max(1, max_data_bytes // params.sampwidth // params.nchannels)
            with tempfile.TemporaryDirectory(prefix="openai_asr_chunks_") as temp_dir:
                chunk_index = 0
                while True:
                    if cancel_token is not None:
                        cancel_token.raise_if_cancelled()
                    offset_frames = source.tell()
                    frames = source.readframes(frames_per_chunk)
                    if not frames:
                        break
                    chunk_path = Path(temp_dir) / f"chunk_{chunk_index}.wav"
                    with wave.open(str(chunk_path), "wb") as chunk:
                        chunk.setparams(params)
                        chunk.writeframes(frames)
                    _text, words = self._request(
                        chunk_path, prompt, language, cancel_token=cancel_token
                    )
                    if words is None:
                        return None
                    offset = offset_frames / frame_rate
                    all_words.extend(
                        WordToken(word.word, word.start + offset, word.end + offset)
                        for word in words
                    )
                    chunk_index += 1
        return all_words or None

    def transcribe_whole_audio(
        self,
        audio_wav_path: str | Path,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
        cancel_token: CancelToken | None = None,
    ) -> list[EngineResult]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        words = self._whole_words(
            Path(audio_wav_path), prompt, language, cancel_token=cancel_token
        )
        if words is None:
            return self.transcribe(segments, prompt, language, cancel_token=cancel_token)
        return project_whole_audio_words(segments, words)

    def list_models(self) -> list[str]:
        self.load()
        assert self._client is not None
        headers = {"Authorization": f"Bearer {self.profile.api_key}"} if self.profile.api_key else {}
        response = self._client.get(
            self.profile.base_url.rstrip("/") + "/models",
            headers=headers,
            timeout=min(self.profile.timeout_sec, 15.0),
        )
        if response.status_code >= 400:
            detail = response.text[:300]
            hint = "（端點可能未提供模型清單，仍可手動輸入模型名稱）" if response.status_code in (404, 405) else ""
            raise RuntimeError(f"ASR 模型清單回應 HTTP {response.status_code}{hint}：{detail}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(f"ASR 模型清單回應格式異常：{exc}") from exc
        raw_items = payload.get("data", []) if isinstance(payload, dict) else []
        if not isinstance(raw_items, list):
            return []
        return _dedupe_strings([
            item["id"] for item in raw_items
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
        ])

    def test_connection(self) -> str:
        model_name = self.profile.model.strip()
        if not model_name:
            raise ValueError("請先輸入或載入並選擇要測試的模型名稱")
        self.load()
        assert self._client is not None
        data: dict[str, str] = {
            "model": model_name,
            "response_format": "verbose_json" if self.profile.supports_word_timestamps else "json",
        }
        if self.profile.supports_word_timestamps:
            data["timestamp_granularities[]"] = "word"
        headers = {"Authorization": f"Bearer {self.profile.api_key}"} if self.profile.api_key else {}
        wav_bytes = _build_silent_wav_bytes()
        response = self._client.post(
            self._url,
            data=data,
            files={"file": ("probe.wav", wav_bytes, "audio/wav")},
            headers=headers,
            timeout=min(self.profile.timeout_sec, 20.0),
        )
        if response.status_code >= 400:
            raise RuntimeError(f"ASR 模型測試回應 HTTP {response.status_code}：{response.text[:300]}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(f"ASR 模型測試回應格式異常：{exc}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("ASR 模型測試回應格式異常：預期 JSON 物件")
        return model_name


_CLOUD_ENGINE_REGISTRY: dict[str, type[_CloudAsrEngineBase]] = {
    "gemini-transcribe": GeminiTranscribeEngine,
    "openai-audio-compat": OpenAiAudioCompatEngine,
}


def create_cloud_asr_engine(profile: AsrProviderProfile, **kwargs: Any) -> _CloudAsrEngineBase:
    """依供應商能力登錄建立引擎，避免呼叫端重複分派 kind。"""
    try:
        engine_type = _CLOUD_ENGINE_REGISTRY[profile.kind]
    except KeyError as exc:
        raise ValueError(f"不支援的 ASR Provider 類型：{profile.kind}") from exc
    return engine_type(profile, **kwargs)


def list_asr_models(profile: AsrProviderProfile) -> dict[str, list[str]]:
    """查詢 ASR 供應商可用模型並將語音轉錄相關模型優先排序，不上傳會議音訊。"""
    engine = create_cloud_asr_engine(profile)
    try:
        raw_models = engine.list_models()
    finally:
        engine.release()
    ordered, recommended = _partition_asr_models(raw_models, kind=profile.kind)
    return {"models": ordered, "recommended_models": recommended}


def test_asr_connection(profile: AsrProviderProfile) -> dict[str, str]:
    """以最小請求驗證指定 ASR 模型與憑證，不上傳會議音訊。"""
    engine = create_cloud_asr_engine(profile)
    try:
        summary = engine.test_connection()
    finally:
        engine.release()
    return {"message": f"模型 {summary} 驗證成功", "summary": summary}
