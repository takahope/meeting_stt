"""子程序工作程序：在獨立程序中執行單一 ASR 引擎並將結果寫入 JSON。

用法（由 ``pipeline.ensemble._run_parallel`` 呼叫）：
    python -m pipeline._ensemble_worker <task_json_path>

task.json 格式：
{
  "engine_cls": "pipeline.engines.mac.cohere.CohereMacEngine",
  "engine_model_id": "nativ-community/cohere-transcribe-2.0-bf16",   # 可選
  "segments": [{"segment_id": 1, "start": 0.0, "end": 27.4, "speaker": "...", "wav_path": "..."}, ...],
  "prompt_text": "繁體中文逐字稿。..." | null,
  "language": "zh",
  "out_path": "/tmp/xxx/cohere_result.json"
}

result.json 格式（``EngineResult`` 序列化）：
[
  {"segment_id": 1, "text": "...", "words": [...] | null, "error": null},
  ...
]
"""

from __future__ import annotations

import importlib
import json
import sys
import time
from pathlib import Path


def _main(task_json_path: str) -> int:
    task_data = json.loads(Path(task_json_path).read_text(encoding="utf-8"))

    engine_cls_path: str = task_data["engine_cls"]
    engine_model_id: str | None = task_data.get("engine_model_id")
    segs_data: list[dict] = task_data["segments"]
    prompt_text: str | None = task_data.get("prompt_text")
    language: str | None = task_data.get("language")
    out_path = Path(task_data["out_path"])

    # 動態載入引擎類別
    module_path, cls_name = engine_cls_path.rsplit(".", 1)
    module = importlib.import_module(module_path)
    engine_cls = getattr(module, cls_name)

    # 建立引擎實例（若有 model_id 則傳入）
    if engine_model_id is not None:
        try:
            engine = engine_cls(model_id=engine_model_id)
        except TypeError:
            engine = engine_cls()
    else:
        engine = engine_cls()

    # 建立 SegmentAudio 清單
    from pipeline.engines.base import EnginePrompt, SegmentAudio  # noqa: PLC0415

    segments = [
        SegmentAudio(
            segment_id=s["segment_id"],
            start=s["start"],
            end=s["end"],
            speaker=s["speaker"],
            wav_path=s["wav_path"],
        )
        for s in segs_data
    ]
    prompt = EnginePrompt(text=prompt_text) if prompt_text is not None else None

    # 執行引擎（耗時寫入 <out>.seconds 供主程序讀取）
    t0 = time.monotonic()
    try:
        engine.load()
    except Exception as exc:  # noqa: BLE001
        try:
            engine.release()
        except Exception:  # noqa: BLE001
            pass
        error_msg = f"load() 失敗：{exc}"
        results_data = [
            {"segment_id": s.segment_id, "text": None, "words": None, "error": error_msg}
            for s in segments
        ]
        out_path.write_text(json.dumps(results_data, ensure_ascii=False), encoding="utf-8")
        _write_seconds(out_path, time.monotonic() - t0)
        return 1

    try:
        raw_results = engine.transcribe(segments, prompt, language)
    except Exception as exc:  # noqa: BLE001
        error_msg = f"transcribe() 失敗：{exc}"
        raw_results_err = [
            type("R", (), {
                "segment_id": s.segment_id, "text": None, "words": None, "error": error_msg
            })()
            for s in segments
        ]
        raw_results = raw_results_err  # type: ignore[assignment]
    finally:
        engine.release()

    # 序列化結果
    results_data = []
    for r in raw_results:
        words_data = None
        if hasattr(r, "words") and r.words is not None:
            words_data = [
                {"word": w.word, "start": w.start, "end": w.end}
                for w in r.words
            ]
        results_data.append({
            "segment_id": r.segment_id,
            "text": getattr(r, "text", None),
            "words": words_data,
            "error": getattr(r, "error", None),
        })

    out_path.write_text(json.dumps(results_data, ensure_ascii=False), encoding="utf-8")
    _write_seconds(out_path, time.monotonic() - t0)
    return 0


def _write_seconds(out_path: Path, seconds: float) -> None:
    """將引擎耗時寫入 ``<out_path>.seconds``（純文字浮點數）。"""
    out_path.with_suffix(".seconds").write_text(f"{seconds:.3f}", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法：python -m pipeline._ensemble_worker <task_json_path>", file=sys.stderr)
        sys.exit(2)
    sys.exit(_main(sys.argv[1]))
