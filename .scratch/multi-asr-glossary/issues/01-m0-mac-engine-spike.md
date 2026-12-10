# 01: M0：Mac 多引擎與說話者辨識實測（spike，需本人於 Mac 操作）

**What to build:** 在 M5 Max 128 GB 上確認三個 Engine、Nemotron-3、pyannote 4、本機 LLM 的實際行為，把結果寫成 `docs/notes/` 實測紀錄，讓 M1 的轉接介面不必猜。

**Blocked by:** None

**Status:** open

**參考：** spec `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` §5.2、§6、§13；用語依 `GLOSSARY.md`。

- [ ] cohere（mlx-audio）、breeze（mlx-whisper 轉換權重或 transformers MPS）、qwen3（qwen3-asr-mlx／mlx-qwen3-asr）各自能以 bf16 載入並轉錄一段 28 秒中文音訊；記錄套件版本、呼叫方式、記憶體、耗時
- [ ] 確認 cohere 單字時間戳記的實際輸出格式；breeze `return_timestamps="word"` 是否可用
- [ ] 以 test3 錄音的數段 + 10 個種子詞做 A/B：breeze `initial_prompt`、qwen3 system 上下文是否降低術語錯誤
- [ ] 三 Engine 並行 vs 依序的總耗時（決定 `engine_concurrency` 預設）
- [ ] Nemotron-3-Diarization 能否在 MPS 執行；pyannote.audio 4 + community-1 能否在 Mac 執行；可行則列出可移除的 `pyproject.toml` 版本上限
- [ ] llama-server（Metal）跑 Qwen4-35B-A3B：`response_format` json_schema 是否生效、每批 10 段的延遲
- [ ] 實測紀錄 commit；若與 spec 不符，先改 spec 再進 M1
