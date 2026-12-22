"""子程序工作程序：在獨立程序中執行本機說話者辨識（Mac／CUDA）並將結果寫入 JSON。

用法（由 ``pipeline.diarization_backends._run_diarization_subprocess`` 呼叫）：
    python pipeline/_diarization_worker.py <task_json_path>

task.json 只含非敏感輸入（絕不寫入任何金鑰或權杖；``HF_TOKEN`` 經環境變數傳遞）：
{
  "backend": "nemotron3" | "pyannote-community-1" | "nemotron3-cuda" | "pyannote-community-1-cuda",
  "wav_path": "/path/to/16k.wav",
  "num_speakers": null | 2,
  "out_path": "/tmp/xxx/result.json"
}

result.json 格式：
{
  "turns": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 2.5}, ...],
  "embeddings": {"SPEAKER_00": [0.1, ...]},
  "error": null | "錯誤訊息"
}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _main(task_json_path: str) -> int:
    task_data = json.loads(Path(task_json_path).read_text(encoding="utf-8"))
    backend_name: str = task_data["backend"]
    wav_path = Path(task_data["wav_path"])
    num_speakers: int | None = task_data.get("num_speakers")
    out_path = Path(task_data["out_path"])

    from pipeline.diarization_backends import (  # noqa: PLC0415
        _Nemotron3CudaBackend,
        _PyannoteCommunity1CudaBackend,
        _is_mac,
        _nemotron3_mac_diarize,
        _pyannote_community1_mac_diarize,
    )

    try:
        if backend_name == "nemotron3":
            if _is_mac():
                turns = _nemotron3_mac_diarize(wav_path, num_speakers=num_speakers)
            else:
                turns = _Nemotron3CudaBackend().diarize(wav_path, num_speakers=num_speakers)
            embeddings: dict[str, list[float]] = {}
        elif backend_name == "nemotron3-cuda":
            turns = _Nemotron3CudaBackend().diarize(wav_path, num_speakers=num_speakers)
            embeddings = {}
        elif backend_name == "pyannote-community-1":
            if _is_mac():
                turns, embeddings = _pyannote_community1_mac_diarize(
                    wav_path, num_speakers=num_speakers
                )
            else:
                turns, embeddings = _PyannoteCommunity1CudaBackend().diarize_with_embeddings(
                    wav_path, num_speakers=num_speakers
                )
        elif backend_name == "pyannote-community-1-cuda":
            turns, embeddings = _PyannoteCommunity1CudaBackend().diarize_with_embeddings(
                wav_path, num_speakers=num_speakers
            )
        else:
            raise ValueError(f"子程序不支援的說話者辨識後端：{backend_name!r}")

        payload = {
            "turns": [
                {"speaker": t.speaker, "start": float(t.start), "end": float(t.end)}
                for t in turns
            ],
            "embeddings": embeddings,
            "error": None,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return 0
    except Exception as exc:  # noqa: BLE001
        payload = {
            "turns": [],
            "embeddings": {},
            "error": str(exc) or type(exc).__name__,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法：python pipeline/_diarization_worker.py <task_json_path>", file=sys.stderr)
        sys.exit(2)
    sys.exit(_main(sys.argv[1]))
