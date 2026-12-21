"""Ensemble：以多個 ASR 引擎對所有 Segment 進行轉錄（spec §5.3）。

## 執行策略

每個引擎依序：``load()`` → ``transcribe(所有 Segment)`` → ``release()``。
``release()`` 保證在 ``transcribe()`` 拋錯後仍被呼叫（try/finally）。
若引擎拋錯，該引擎的所有 Segment 結果改為 ``error`` 欄位記錄錯誤訊息，
其他引擎繼續執行。

## engine_concurrency > 1（Mac 多子程序並行，ticket 16）

``engine_concurrency > 1`` 時，每個引擎在獨立子程序執行（``subprocess.Popen``），
結果以 JSON 暫存檔序列化後合併。Metal GPU 可同時服務多個程序，
M0 實測三引擎並行節省約 37%（8.22 s → 5.28 s）。

``engine_concurrency = 1``（預設）維持依序執行（非 Mac / 測試路徑）。

## 後處理

每個 ``EngineResult`` 在回傳前套用：
1. 幻覺過濾：``hallucination.is_hallucination(text)`` 為 True → text 設為 ``None``。
2. OpenCC 繁體化：有效語言為 ``"zh"``、``"auto"`` 或 ``None`` 時，對 text 與每個 word 套用 ``text.to_traditional``；明確指定 ``"en"``、``"ja"`` 等其他語言時跳過。
"""

from __future__ import annotations

import inspect
import json
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipeline.cancellation import CancelledError, terminate_process
from pipeline.config import resolve_engine_language
from pipeline.engines.base import AsrEngine, EnginePrompt, EngineResult, SegmentAudio, normalize_language_hint
from pipeline.hallucination import is_hallucination
from pipeline.models import WordToken
from pipeline.text import to_traditional

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken


def _is_builtin_mac_engine(engine: AsrEngine) -> bool:
    """判斷是否為內建本機 MLX 引擎（cohere/breeze/qwen3/whisper），且未標記 run_in_process=True。"""
    if getattr(engine, "run_in_process", False) is True:
        return False
    return type(engine).__module__.startswith("pipeline.engines.mac.")


def _accepts_cancel_token(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ) or "cancel_token" in sig.parameters


def _terminate_processes_concurrently(procs: list[Any], grace_sec: float = 1.5) -> None:
    """同時終止所有活躍子程序，避免多程序依序等待寬限期加總超過 2 秒。"""
    if not procs:
        return
    if len(procs) == 1:
        terminate_process(procs[0], grace_sec=grace_sec)
        return
    threads = [
        threading.Thread(target=terminate_process, args=(p, grace_sec), daemon=True)
        for p in procs
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=grace_sec + 0.6)


def run_ensemble(
    segments: list[SegmentAudio],
    engines: list[AsrEngine],
    prompts: dict[str, EnginePrompt | None],
    language: str | None,
    engine_concurrency: int = 1,
    executor: Callable[[list[AsrEngine], Any], Any] | None = None,
    timings: dict[str, float] | None = None,
    engine_languages: Mapping[str, str] | None = None,
    whole_audio_path: str | Path | None = None,
    cancel_token: CancelToken | None = None,
) -> dict[str, list[EngineResult]]:
    """以引擎組合對所有 Segment 進行轉錄，回傳各引擎的結果清單。

    Args:
        segments:           所有待轉錄的 SegmentAudio 清單。
        engines:            引擎組合（AsrEngine 實例清單）。
        prompts:            依引擎 name 鍵入的提示詞；不在表中或值為 None 均不注入。
        language:           全域語言代碼（``"zh"``、``"en"``、``"ja"``、``"auto"`` 或 None）。
        engine_concurrency: 並行子程序數（> 1 → Mac 子程序並行；= 1 → 依序執行）。
        executor:           預留插拔點，目前忽略。
        timings:            若提供，填入各引擎 load→transcribe→release 的耗時（秒）。
        engine_languages:   各引擎個別語言覆寫映射（優先於 ``language``）。
        cancel_token:       選填取消權杖；傳入時內建本機 MLX 引擎亦走可終止子程序。

    Returns:
        ``{engine_name: [EngineResult, ...]}`` 字典；
        所有引擎都有條目，失敗引擎的結果以 ``error`` 記錄。
    """
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    multi_concurrency = engine_concurrency > 1 and len(engines) > 1
    has_builtin_mac = any(_is_builtin_mac_engine(e) for e in engines)
    if multi_concurrency or (cancel_token is not None and has_builtin_mac):
        return _run_parallel(
            segments,
            engines,
            prompts,
            language,
            max(1, engine_concurrency),
            timings,
            engine_languages=engine_languages,
            whole_audio_path=whole_audio_path,
            cancel_token=cancel_token,
            mac_only_subproc=not multi_concurrency,
        )

    # 依序執行（engine_concurrency == 1 或只有單一引擎）
    results: dict[str, list[EngineResult]] = {}
    for engine in engines:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        t0 = time.monotonic()
        effective_lang = resolve_engine_language(engine.name, language, engine_languages)
        results[engine.name] = _run_one_engine(
            engine,
            segments,
            prompts.get(engine.name),
            effective_lang,
            whole_audio_path=whole_audio_path,
            cancel_token=cancel_token,
        )
        if timings is not None:
            timings[engine.name] = time.monotonic() - t0
    return results


def _run_parallel(
    segments: list[SegmentAudio],
    engines: list[AsrEngine],
    prompts: dict[str, EnginePrompt | None],
    language: str | None,
    max_workers: int,
    timings: dict[str, float] | None = None,
    engine_languages: Mapping[str, str] | None = None,
    whole_audio_path: str | Path | None = None,
    cancel_token: CancelToken | None = None,
    mac_only_subproc: bool = False,
) -> dict[str, list[EngineResult]]:
    """以子程序執行本機引擎（支援並行與手動取消終止）。

    每個引擎在獨立子程序中執行，結果透過 JSON 暫存檔傳回。
    最多同時起 ``max_workers`` 個子程序。
    """
    import subprocess  # noqa: PLC0415

    results: dict[str, list[EngineResult]] = {}

    # HTTP／SDK 引擎（包含自建 local 端點）一律程序內執行，設定與金鑰不落地；
    # 單引擎或 concurrency=1 僅於帶 cancel_token 時將內建本機 MLX 引擎移入子程序。
    if mac_only_subproc:
        local_engines = [engine for engine in engines if _is_builtin_mac_engine(engine)]
        in_process = [engine for engine in engines if engine not in local_engines]
    else:
        in_process = [engine for engine in engines if getattr(engine, "run_in_process", False) is True]
        local_engines = [engine for engine in engines if engine not in in_process]

    for engine in in_process:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        started = time.monotonic()
        effective_lang = resolve_engine_language(engine.name, language, engine_languages)
        results[engine.name] = _run_one_engine(
            engine,
            segments,
            prompts.get(engine.name),
            effective_lang,
            whole_audio_path=whole_audio_path,
            cancel_token=cancel_token,
        )
        if timings is not None:
            timings[engine.name] = time.monotonic() - started
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    if not local_engines:
        return results

    with tempfile.TemporaryDirectory(prefix="ensemble_") as tmpdir:
        tmp = Path(tmpdir)

        # 序列化共用輸入（segments, prompts, language）
        segs_data = [
            {
                "segment_id": s.segment_id,
                "start": s.start,
                "end": s.end,
                "speaker": s.speaker,
                "wav_path": str(s.wav_path),
            }
            for s in segments
        ]
        prompts_data: dict[str, str | None] = {
            k: (v.text if v is not None else None)
            for k, v in prompts.items()
        }

        # 準備各引擎的子程序任務
        tasks: list[tuple[AsrEngine, Path]] = []  # (engine, result_json_path)
        for engine in local_engines:
            out_path = tmp / f"{engine.name}_result.json"
            tasks.append((engine, out_path))

        # 以滑動視窗控制並行度
        active: list[tuple[AsrEngine, Path, Any]] = []  # (engine, out_path, proc)
        active_lock = threading.Lock()
        active_procs: list[Any] = []
        pending = list(tasks)

        def _cancel_all_active() -> None:
            with active_lock:
                procs_to_kill = list(active_procs)
            _terminate_processes_concurrently(procs_to_kill, grace_sec=1.5)

        unregister_cancel = (
            cancel_token.register_hook(_cancel_all_active)
            if cancel_token is not None
            else None
        )

        def _launch(engine: AsrEngine, out_path: Path) -> Any:
            """啟動單一引擎子程序。"""
            engine_cls = type(engine).__module__ + "." + type(engine).__name__
            engine_model_id = getattr(engine, "_model_id", None)
            effective_lang = resolve_engine_language(engine.name, language, engine_languages)
            task_data = {
                "engine_cls": engine_cls,
                "engine_model_id": engine_model_id,
                "segments": segs_data,
                "prompt_text": prompts_data.get(engine.name),
                "language": effective_lang,
                "out_path": str(out_path),
            }
            task_json = tmp / f"{engine.name}_task.json"
            task_json.write_text(json.dumps(task_data, ensure_ascii=False), encoding="utf-8")

            worker_script = Path(__file__).parent / "_ensemble_worker.py"
            # stderr 導向檔案而非 PIPE：模型下載進度條等大量輸出會塞滿管線緩衝區，
            # 造成子程序阻塞、主程序 wait() 永遠等不到（死結）。
            with open(tmp / f"{engine.name}_stderr.log", "wb") as err_f:
                proc = subprocess.Popen(  # noqa: S603
                    [sys.executable, str(worker_script), str(task_json)],
                    stdout=subprocess.DEVNULL,
                    stderr=err_f,
                )
            return proc

        def _launch_tracked(engine: AsrEngine, out_path: Path) -> Any:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            proc = _launch(engine, out_path)
            with active_lock:
                active_procs.append(proc)
            if cancel_token is not None and cancel_token.is_cancelled:
                terminate_process(proc, grace_sec=1.5)
                cancel_token.raise_if_cancelled()
            return proc

        try:
            # 啟動初始批次
            while pending and len(active) < max_workers:
                engine, out_path = pending.pop(0)
                proc = _launch_tracked(engine, out_path)
                active.append((engine, out_path, proc))

            # 等待完成後補充；輪詢取消狀態以立即終止全部活躍子程序
            while active:
                if cancel_token is not None and cancel_token.is_cancelled:
                    _cancel_all_active()
                    cancel_token.raise_if_cancelled()

                finished_idx: int | None = None
                for idx, (_eng, _out, p) in enumerate(active):
                    try:
                        rc = p.poll()
                    except Exception:  # noqa: BLE001
                        rc = None
                    if isinstance(rc, int) and not isinstance(rc, bool):
                        finished_idx = idx
                        break

                if finished_idx is None:
                    _, _, first_proc = active[0]
                    try:
                        first_proc.wait(timeout=0.05)
                        finished_idx = 0
                    except TypeError:
                        first_proc.wait()
                        finished_idx = 0
                    except subprocess.TimeoutExpired:
                        continue

                if cancel_token is not None and cancel_token.is_cancelled:
                    _cancel_all_active()
                    cancel_token.raise_if_cancelled()

                engine, out_path, proc = active.pop(finished_idx)
                with active_lock:
                    if proc in active_procs:
                        active_procs.remove(proc)

                seconds_path = out_path.with_suffix(".seconds")
                if timings is not None and seconds_path.is_file():
                    try:
                        timings[engine.name] = float(seconds_path.read_text(encoding="utf-8"))
                    except ValueError:
                        pass

                # 讀取結果
                if out_path.is_file():
                    try:
                        raw = json.loads(out_path.read_text(encoding="utf-8"))
                        results[engine.name] = [
                            EngineResult(
                                segment_id=r["segment_id"],
                                text=r.get("text"),
                                words=[
                                    WordToken(word=w["word"], start=w["start"], end=w["end"])
                                    for w in (r.get("words") or [])
                                ] or None,
                                error=r.get("error"),
                            )
                            for r in raw
                        ]
                    except Exception as exc:  # noqa: BLE001
                        _err = f"子程序結果讀取失敗：{exc}"
                        results[engine.name] = [
                            EngineResult(segment_id=s.segment_id, text=None, words=None, error=_err)
                            for s in segments
                        ]
                else:
                    _log = tmp / f"{engine.name}_stderr.log"
                    _stderr = _log.read_text(encoding="utf-8", errors="replace")[-200:] if _log.is_file() else ""
                    _err = f"子程序未產生結果（exit {proc.returncode}）：{_stderr}"
                    results[engine.name] = [
                        EngineResult(segment_id=s.segment_id, text=None, words=None, error=_err)
                        for s in segments
                    ]

                # 後處理（幻覺過濾 + OpenCC）
                effective_lang = resolve_engine_language(engine.name, language, engine_languages)
                results[engine.name] = [_postprocess(r, effective_lang) for r in results[engine.name]]

                # 補充下一個任務（已取消則不再啟動待排引擎）
                if pending:
                    if cancel_token is not None:
                        cancel_token.raise_if_cancelled()
                    next_engine, next_path = pending.pop(0)
                    next_proc = _launch_tracked(next_engine, next_path)
                    active.append((next_engine, next_path, next_proc))
        except BaseException:
            _cancel_all_active()
            raise
        finally:
            if unregister_cancel is not None:
                unregister_cancel()
            with active_lock:
                leftover = [p for p in active_procs if _is_proc_alive(p)]
                active_procs.clear()
            if leftover:
                _terminate_processes_concurrently(leftover, grace_sec=1.5)

    return results


def _is_proc_alive(proc: Any) -> bool:
    try:
        rc = proc.poll()
    except Exception:  # noqa: BLE001
        return False
    return rc is None


def _run_one_engine(
    engine: AsrEngine,
    segments: list[SegmentAudio],
    prompt: EnginePrompt | None,
    language: str | None,
    whole_audio_path: str | Path | None = None,
    cancel_token: CancelToken | None = None,
) -> list[EngineResult]:
    """執行單一引擎：load → transcribe → release（即使失敗也 release）。

    若 ``transcribe()`` 拋錯，所有 Segment 均產生 error 結果。
    無論成功或失敗，``release()`` 保證被呼叫；若被手動取消則立即穿透 ``CancelledError``。

    Args:
        engine:       引擎實例。
        segments:     所有 SegmentAudio。
        prompt:       此引擎的提示詞（None 表示不注入）。
        language:     語言代碼。
        cancel_token: 選填取消權杖。

    Returns:
        後處理後的 ``EngineResult`` 清單，長度與 ``segments`` 相同。
    """
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    try:
        engine.load()
    except (CancelledError, KeyboardInterrupt):
        try:
            engine.release()
        except Exception:  # noqa: BLE001
            pass
        raise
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
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if whole_audio_path is not None and getattr(engine, "supports_whole_audio", False) is True:
            kwargs: dict[str, Any] = {}
            if cancel_token is not None and _accepts_cancel_token(engine.transcribe_whole_audio):
                kwargs["cancel_token"] = cancel_token
            raw_results = engine.transcribe_whole_audio(
                whole_audio_path, segments, prompt, language, **kwargs
            )
        else:
            kwargs = {}
            if cancel_token is not None and _accepts_cancel_token(engine.transcribe):
                kwargs["cancel_token"] = cancel_token
            raw_results = engine.transcribe(segments, prompt, language, **kwargs)
    except (CancelledError, KeyboardInterrupt):
        raise
    except Exception as exc:  # noqa: BLE001
        if cancel_token is not None and cancel_token.is_cancelled:
            cancel_token.raise_if_cancelled()
        error_msg = f"transcribe() 失敗：{exc}"
        raw_results = [
            EngineResult(segment_id=seg.segment_id, text=None, words=None, error=error_msg)
            for seg in segments
        ]
    finally:
        engine.release()

    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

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

    # OpenCC 繁體化：有效語言為 zh / auto / None 時套用，明確指定 en / ja 等時跳過
    normalized_lang = (normalize_language_hint(language) or "").lower()
    should_to_traditional = (
        normalized_lang in ("", "zh")
        or normalized_lang.startswith("zh-")
        or normalized_lang.startswith("zh_")
    )
    if should_to_traditional:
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
