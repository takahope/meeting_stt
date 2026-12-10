# 01: M0：Mac 多引擎與說話者辨識實測（spike，需本人於 Mac 操作）

**What to build:** 在 M5 Max 128 GB 上確認三個 Engine、Nemotron-3、pyannote 4、本機 LLM 的實際行為，把結果寫成 `docs/notes/` 實測紀錄，讓 M1 的轉接介面不必猜。

**Blocked by:** None

**Status:** done（2026-12-10）

**實測紀錄：** `docs/notes/2026-12-10-m0-mac-engine-findings.md`

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §5.2、§6、§13；用語依 `GLOSSARY.md`。

- [x] cohere（mlx-audio 0.6.10）、breeze（mlx-whisper + Maxkuo q8；transformers MPS fallback）、qwen3（qwen3-asr-mlx 0.3.0 bf16）各自能載入並轉錄合成中文音訊；記錄套件版本、呼叫方式、記憶體、耗時
- [x] 確認 cohere 單字時間戳記：每 CJK 字元一筆（~80 ms 精度），英文為子詞片段；breeze `word_timestamps=True`（mlx-whisper 路徑）可用；transformers MPS `return_timestamps='word'` 無 word offset
- [x] A/B 詞彙提示：breeze `initial_prompt` 4/4 術語改善；qwen3 `context` 3/4 術語改善（數發部無效）
- [x] 並行 5.28 s vs 依序 8.22 s；建議 `engine_concurrency = 3`
- [x] Nemotron-3-Diarization 在 MPS ✓（0.67 s / 19 s）；pyannote.audio 4.2.0 與 torch 2.15 相容，四個版本上限可移除；pyannote/speaker-diarization-community-1 存取需使用者接受條款（403）
- [x] llama-server 1.1.1 Metal，`response_format json_schema` 生效（Qwen3-1.7B 代理確認）；Qwen4-35B-A3B GGUF 36 GB 下載進行中，完整 tokens/s 待補測
- [x] 實測紀錄已 commit；規格不符項目（cohere 時間精度 10ms→80ms；cohere 時間戳記字元/子詞級；breeze MLX repo；pyannote 3.1 需 community-1）記錄於 findings
