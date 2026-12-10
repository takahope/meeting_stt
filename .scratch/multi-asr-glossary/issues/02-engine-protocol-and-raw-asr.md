# 02: M1：Engine 轉接介面、Segment 切分與 raw_asr.json

**What to build:** 定義 `AsrEngine` Protocol、`EngineResult`、說話者辨識後端介面與 Segment 切分（同說話者間隔 ≤ 1.5 s 合併、≤ 28 s、補 150 ms、失敗退回靜音切分），以及 `raw_asr.json` 的讀寫與 schema 驗證。以替身 Engine 測試，不需真實模型。

**Blocked by:** 01

**Status:** done

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §4、§5.1、§6、§7.2；用語依 `GLOSSARY.md`。

- [x] Segment 切分規則逐條有測試（含說話者辨識失敗的退回路徑）
- [x] N 個替身 Engine 跑完全部 Segment 後各自 `release()`，任一拋錯被記錄在 `results[engine].error` 且不中斷
- [x] `raw_asr.json` 往返序列化一致；schema_version 不符時明確報錯
- [x] OpenCC 轉繁與幻覺過濾套用在每個 Engine 的輸出

**實作說明（2026-12-10）：**
- `pipeline/engines/base.py`：`AsrEngine` Protocol、`SegmentAudio`、`EnginePrompt`、`EngineResult`
- `pipeline/diarization_backends.py`：`DiarizationBackend` Protocol + registry（nemotron3、pyannote-community-1、none）；真實模型呼叫由 ticket 16 實作
- `pipeline/segments.py`：`Segment` dataclass、`build_segments_from_turns`、`build_segments_from_silence`、`segment_wav_slices` context manager
- `pipeline/ensemble.py`：`run_ensemble`（依序執行；ticket 16 加入多子程序並行）
- `pipeline/raw_asr.py`：`RawAsr`、`write_raw_asr`、`read_raw_asr`、`RawAsrValidationError`
- `tests/test_ticket02.py`：62 個測試，全數通過；整體 suite 209 passed 3 skipped
