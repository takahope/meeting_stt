"""Ensemble：以多個 ASR 引擎對所有 Segment 進行轉錄（spec §5.3）。

## 執行策略

每個引擎依序：``load()`` → ``transcribe(所有 Segment)`` → ``release()``。
``release()`` 保證在 ``transcribe()`` 拋錯後仍被呼叫（try/finally）。
若引擎拋錯，該引擎的所有 Segment 結果改為 ``error`` 欄位記錄錯誤訊息，
其他引擎繼續執行。

``engine_concurrency`` 參數接受但目前僅實作依序執行（= 1 的行為）。
真正的多子程序 MLX 並行由 ticket 16 實作；此處提供 ``executor`` 介面作為插拔點。

## 後處理

每個 ``EngineResult`` 在回傳前套用：
1. 幻覺過濾：``hallucination.is_hallucination(text)`` 為 True → text 設為 ``None``。
2. OpenCC 繁體化：``language == "zh"`` 時，對 text 與每個 word 套用 ``text.to_traditional``。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipeline.engines.base import AsrEngine, EnginePrompt, EngineResult, SegmentAudio
from pipeline.hallucination import is_hallucination
from pipeline.models import WordToken
from pipeline.text import to_traditional


def run_ensemble(
    segments: list[SegmentAudio],
    engines: list[AsrEngine],
    prompts: dict[str, EnginePrompt | None],
    language: str | None,
    engine_concurrency: int = 1,
    executor: Callable[[list[AsrEngine], Any], Any] | None = None,
) -> dict[str, list[EngineResult]]:
    """以引擎組合對所有 Segment 進行轉錄，回傳各引擎的結果清單。

    目前實作：依序執行所有引擎，``engine_concurrency > 1`` 與 ``executor`` 預留給
    ticket 16（真正的 MLX 多子程序並行）。當前版本忽略 ``engine_concurrency > 1``
    與 ``executor`` 並僅做依序執行。

    Args:
        segments:           所有待轉錄的 SegmentAudio 清單。
        engines:            引擎組合（AsrEngine 實例清單）。
        prompts:            依引擎 name 鍵入的提示詞；不在表中或值為 None 均不注入。
        language:           語言代碼（``"zh"``、``"en"``、``"ja"`` 或 None）。
        engine_concurrency: 預留，目前忽略（依序執行）。
        executor:           預留插拔點，目前忽略（依序執行）。

    Returns:
        ``{engine_name: [EngineResult, ...]}`` 字典；
        所有引擎都有條目，失敗引擎的結果以 ``error`` 記錄。
    """
    results: dict[str, list[EngineResult]] = {}
    for engine in engines:
        results[engine.name] = _run_one_engine(
            engine,
            segments,
            prompts.get(engine.name),
            language,
        )
    return results


def _run_one_engine(
    engine: AsrEngine,
    segments: list[SegmentAudio],
    prompt: EnginePrompt | None,
    language: str | None,
) -> list[EngineResult]:
    """執行單一引擎：load → transcribe → release（即使失敗也 release）。

    若 ``transcribe()`` 拋錯，所有 Segment 均產生 error 結果。
    無論成功或失敗，``release()`` 保證被呼叫。

    Args:
        engine:   引擎實例。
        segments: 所有 SegmentAudio。
        prompt:   此引擎的提示詞（None 表示不注入）。
        language: 語言代碼。

    Returns:
        後處理後的 ``EngineResult`` 清單，長度與 ``segments`` 相同。
    """
    try:
        engine.load()
    except Exception as exc:  # noqa: BLE001
        # load() 本身失敗：所有段落標記錯誤，並嘗試 release
        try:
            engine.release()
        except Exception:  # noqa: BLE001
            pass
        error_msg = f"load() 失敗：{exc}"
        return [
            EngineResult(segment_id=seg.segment_id, text=None, words=None, error=error_msg)
            for seg in segments
        ]

    try:
        raw_results = engine.transcribe(segments, prompt, language)
    except Exception as exc:  # noqa: BLE001
        error_msg = f"transcribe() 失敗：{exc}"
        raw_results = [
            EngineResult(segment_id=seg.segment_id, text=None, words=None, error=error_msg)
            for seg in segments
        ]
    finally:
        engine.release()

    return [_postprocess(r, language) for r in raw_results]


def _postprocess(result: EngineResult, language: str | None) -> EngineResult:
    """對單一 EngineResult 套用幻覺過濾與 OpenCC 轉繁。

    規則：
    1. ``error`` 不為 None 時，原樣回傳（已是失敗結果）。
    2. text 非 None 且通過 ``is_hallucination`` 檢測 → text 設為 None、words 清空。
    3. language == "zh" 時：text 轉繁、每個 WordToken.word 轉繁。

    Args:
        result:   原始 EngineResult。
        language: 語言代碼。

    Returns:
        後處理後的 EngineResult（frozen dataclass 重新建立）。
    """
    if result.error is not None:
        return result

    text = result.text
    words = result.words

    # 幻覺過濾
    if text is not None and is_hallucination(text):
        text = None
        words = None

    # OpenCC 繁體化
    if language == "zh":
        if text is not None:
            text = to_traditional(text)
        if words is not None:
            words = [
                WordToken(word=to_traditional(w.word), start=w.start, end=w.end)
                for w in words
            ]

    return EngineResult(
        segment_id=result.segment_id,
        text=text,
        words=words,
        error=result.error,
    )
