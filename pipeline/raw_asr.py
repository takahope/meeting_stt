"""``raw_asr.json`` 的讀寫與 schema 驗證（spec §7.2）。

格式（schema_version: 1）：

```json
{
  "schema_version": 1,
  "recording": "meeting.m4a",
  "language": "zh",
  "diarization_backend": "nemotron3",
  "asr_prompts_ref": {"domain_tag": "資安", "generated_at": "2026-12-10T15:00:00+08:00"},
  "segments": [
    {
      "segment_id": 1,
      "start": 0.0,
      "end": 27.4,
      "speaker": "SPEAKER_00",
      "results": {
        "cohere": {"text": "…", "words": [{"word": "請", "start": 0.12, "end": 0.30}], "error": null},
        "breeze": {"text": "…", "words": null, "error": null},
        "qwen3":  {"text": null, "words": null, "error": "timeout"}
      }
    }
  ],
  "engines": {
    "cohere": {"model": "nativ-community/cohere-transcribe-2.0-bf16", "runtime": "mlx-audio 0.6.10", "seconds": 312.5}
  }
}
```

讀取時驗證：
- ``schema_version`` 必須存在且值為 ``1``（整數）。
- ``segments`` 為 list，每個元素含 ``segment_id``、``start``、``end``、``speaker``、``results``。
- 欄位缺失或型別不符時拋出 ``RawAsrValidationError``。

往返序列化保證：write → read 後資料與原始物件相等（lossless）。
寫入使用 UTF-8、``ensure_ascii=False``（保留中文字元）。
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pipeline.models import WordToken

SCHEMA_VERSION: int = 1


class RawAsrValidationError(ValueError):
    """``raw_asr.json`` schema 驗證失敗時拋出。"""


# ── 資料型別 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class RawWordResult:
    """單字級時間戳記（raw_asr.json ``results[engine].words[i]``）。"""

    word: str
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class RawEngineResult:
    """一個引擎對一個 Segment 的結果（raw_asr.json ``results[engine]``）。

    Attributes:
        text:  轉錄文字；幻覺過濾後為 None 時在 JSON 中存為 ``null``。
        words: 單字時間戳記清單；引擎不支援時為 None（JSON ``null``）。
        error: 失敗原因；成功時為 None（JSON ``null``）。
    """

    text: str | None
    words: list[RawWordResult] | None
    error: str | None


@dataclass(frozen=True, slots=True)
class RawSegment:
    """raw_asr.json 中的一個 Segment 條目。"""

    segment_id: int
    start: float
    end: float
    speaker: str
    results: dict[str, RawEngineResult]  # engine_name → result


@dataclass(frozen=True, slots=True)
class RawEngineInfo:
    """引擎的後設資訊（raw_asr.json ``engines[name]``）。"""

    model: str
    runtime: str
    seconds: float
    spec: str | None = None
    locality: str | None = None


@dataclass(frozen=True, slots=True)
class RawAsr:
    """raw_asr.json 的完整結構（schema_version: 1）。

    Attributes:
        recording:           錄音檔名（basename）。
        language:            語言代碼（``"zh"``、``"en"`` 等）。
        diarization_backend: 說話者辨識後端名稱。
        asr_prompts_ref:     來源 asr_prompts.json 的摘要資訊（非必填欄位可為空 dict）。
        segments:            所有 Segment 的轉錄結果清單。
        engines:             各引擎的後設資訊。
    """

    recording: str
    language: str
    diarization_backend: str
    asr_prompts_ref: dict[str, Any]
    segments: list[RawSegment]
    engines: dict[str, RawEngineInfo]


# ── 序列化 ────────────────────────────────────────────────────────────────────


def _word_to_dict(w: RawWordResult) -> dict[str, Any]:
    return {"word": w.word, "start": w.start, "end": w.end}


def _engine_result_to_dict(r: RawEngineResult) -> dict[str, Any]:
    words_list: list[dict[str, Any]] | None = None
    if r.words is not None:
        words_list = [_word_to_dict(w) for w in r.words]
    return {"text": r.text, "words": words_list, "error": r.error}


def _segment_to_dict(seg: RawSegment) -> dict[str, Any]:
    return {
        "segment_id": seg.segment_id,
        "start": seg.start,
        "end": seg.end,
        "speaker": seg.speaker,
        "results": {name: _engine_result_to_dict(r) for name, r in seg.results.items()},
    }


def _engine_info_to_dict(info: RawEngineInfo) -> dict[str, Any]:
    data: dict[str, Any] = {
        "model": info.model,
        "runtime": info.runtime,
        "seconds": info.seconds,
    }
    if info.spec is not None:
        data["spec"] = info.spec
    if info.locality is not None:
        data["locality"] = info.locality
    return data


def write_raw_asr(path: Path, raw_asr: RawAsr) -> None:
    """將 ``RawAsr`` 序列化為 JSON 並寫入檔案。

    格式：UTF-8、``ensure_ascii=False``、indent=2、末尾換行。

    Args:
        path:    輸出路徑（上層目錄必須已存在）。
        raw_asr: 要寫入的資料。
    """
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "recording": raw_asr.recording,
        "language": raw_asr.language,
        "diarization_backend": raw_asr.diarization_backend,
        "asr_prompts_ref": raw_asr.asr_prompts_ref,
        "segments": [_segment_to_dict(seg) for seg in raw_asr.segments],
        "engines": {name: _engine_info_to_dict(info) for name, info in raw_asr.engines.items()},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ── 反序列化與驗證 ────────────────────────────────────────────────────────────


def _require(d: dict[str, Any], key: str, expected_type: type, context: str) -> Any:
    """從字典中取出必填欄位並驗證型別；失敗時拋 ``RawAsrValidationError``。"""
    if key not in d:
        raise RawAsrValidationError(f"raw_asr.json {context} 缺少必填欄位 {key!r}")
    val = d[key]
    if not isinstance(val, expected_type):
        raise RawAsrValidationError(
            f"raw_asr.json {context}.{key} 型別應為 {expected_type.__name__}，"
            f"實際為 {type(val).__name__}"
        )
    return val


def _parse_word(d: Any, ctx: str) -> RawWordResult:
    if not isinstance(d, dict):
        raise RawAsrValidationError(f"raw_asr.json {ctx} word 條目應為 dict")
    return RawWordResult(
        word=_require(d, "word", str, ctx),
        start=float(_require(d, "start", (int, float), ctx)),
        end=float(_require(d, "end", (int, float), ctx)),
    )


def _parse_engine_result(d: Any, ctx: str) -> RawEngineResult:
    if not isinstance(d, dict):
        raise RawAsrValidationError(f"raw_asr.json {ctx} engine result 應為 dict")
    text = d.get("text")
    if text is not None and not isinstance(text, str):
        raise RawAsrValidationError(f"raw_asr.json {ctx}.text 應為 str 或 null")
    error = d.get("error")
    if error is not None and not isinstance(error, str):
        raise RawAsrValidationError(f"raw_asr.json {ctx}.error 應為 str 或 null")
    raw_words = d.get("words")
    words: list[RawWordResult] | None = None
    if raw_words is not None:
        if not isinstance(raw_words, list):
            raise RawAsrValidationError(f"raw_asr.json {ctx}.words 應為 list 或 null")
        words = [_parse_word(w, f"{ctx}.words[{i}]") for i, w in enumerate(raw_words)]
    return RawEngineResult(text=text, words=words, error=error)


def _parse_segment(d: Any, idx: int) -> RawSegment:
    ctx = f"segments[{idx}]"
    if not isinstance(d, dict):
        raise RawAsrValidationError(f"raw_asr.json {ctx} 應為 dict")
    segment_id = int(_require(d, "segment_id", (int, float), ctx))
    start = float(_require(d, "start", (int, float), ctx))
    end = float(_require(d, "end", (int, float), ctx))
    speaker = _require(d, "speaker", str, ctx)
    raw_results = _require(d, "results", dict, ctx)
    results: dict[str, RawEngineResult] = {}
    for engine_name, engine_data in raw_results.items():
        results[engine_name] = _parse_engine_result(engine_data, f"{ctx}.results.{engine_name}")
    return RawSegment(
        segment_id=segment_id,
        start=start,
        end=end,
        speaker=speaker,
        results=results,
    )


def _parse_engine_info(d: Any, name: str) -> RawEngineInfo:
    ctx = f"engines.{name}"
    if not isinstance(d, dict):
        raise RawAsrValidationError(f"raw_asr.json {ctx} 應為 dict")
    model = _require(d, "model", str, ctx)
    runtime = _require(d, "runtime", str, ctx)
    seconds = float(_require(d, "seconds", (int, float), ctx))
    spec = d.get("spec")
    locality = d.get("locality")
    if spec is not None and not isinstance(spec, str):
        raise RawAsrValidationError(f"raw_asr.json {ctx}.spec 應為 str 或 null")
    if locality not in (None, "local", "cloud"):
        raise RawAsrValidationError(f"raw_asr.json {ctx}.locality 應為 local、cloud 或 null")
    return RawEngineInfo(
        model=model,
        runtime=runtime,
        seconds=seconds,
        spec=spec,
        locality=locality,
    )


def _is_chinese(language: str) -> bool:
    lang = language.lower()
    return lang == "zh" or lang.startswith("zh-") or lang.startswith("zh_")


def _to_traditional_segment(seg: RawSegment) -> RawSegment:
    """把各引擎 ``text`` 以 OpenCC ``s2tw`` 轉繁體（只轉字形、不換詞）。

    Cohere／Qwen3 輸出簡體，不轉的話繁體別名的規則式替換與精確別名比對都會失效。
    ``words``（逐字時間戳記）不轉：逐字轉換會讓字與時間對不上，timing 對齊時自行轉換。
    """
    from pipeline.text import to_traditional_chars  # noqa: PLC0415

    results = {
        name: (
            dataclasses.replace(r, text=to_traditional_chars(r.text)) if r.text else r
        )
        for name, r in seg.results.items()
    }
    return dataclasses.replace(seg, results=results)


def read_raw_asr(path: Path) -> RawAsr:
    """從 JSON 檔案讀取並驗證 ``RawAsr``。

    語言為中文時，各引擎 ``text`` 讀入後以 ``s2tw`` 轉成繁體（檔案本身保留引擎原始輸出）。

    Args:
        path: ``raw_asr.json`` 路徑。

    Returns:
        驗證通過的 ``RawAsr`` 物件。

    Raises:
        RawAsrValidationError: schema_version 不符、必填欄位缺失或型別錯誤。
        json.JSONDecodeError:  檔案非有效 JSON。
        FileNotFoundError:    檔案不存在。
    """
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)

    if not isinstance(data, dict):
        raise RawAsrValidationError("raw_asr.json 頂層應為 JSON object")

    # schema_version 驗證（必須為整數 1）
    if "schema_version" not in data:
        raise RawAsrValidationError("raw_asr.json 缺少 schema_version 欄位")
    sv = data["schema_version"]
    if not isinstance(sv, int) or isinstance(sv, bool):
        raise RawAsrValidationError(
            f"raw_asr.json schema_version 應為整數，實際為 {type(sv).__name__}"
        )
    if sv != SCHEMA_VERSION:
        raise RawAsrValidationError(
            f"raw_asr.json schema_version 不符：預期 {SCHEMA_VERSION}，實際 {sv}"
        )

    recording = _require(data, "recording", str, "")
    language = _require(data, "language", str, "")
    diarization_backend = _require(data, "diarization_backend", str, "")
    asr_prompts_ref = data.get("asr_prompts_ref", {})
    if not isinstance(asr_prompts_ref, dict):
        raise RawAsrValidationError("raw_asr.json asr_prompts_ref 應為 dict 或不存在")

    raw_segs = _require(data, "segments", list, "")
    segments = [_parse_segment(seg, i) for i, seg in enumerate(raw_segs)]
    if _is_chinese(language):
        segments = [_to_traditional_segment(seg) for seg in segments]

    raw_engines = data.get("engines", {})
    if not isinstance(raw_engines, dict):
        raise RawAsrValidationError("raw_asr.json engines 應為 dict 或不存在")
    engines = {name: _parse_engine_info(info, name) for name, info in raw_engines.items()}

    return RawAsr(
        recording=recording,
        language=language,
        diarization_backend=diarization_backend,
        asr_prompts_ref=asr_prompts_ref,
        segments=segments,
        engines=engines,
    )
