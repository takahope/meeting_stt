# 47: 送出人工定稿時重新匯出逐字稿、字幕與 docx

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —（後端；可與 32 並行）

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §5（Q33）、本 ticket

## 背景

`PUT /api/v1/jobs/{id}/final` 目前只把定稿交給軌道 B 學習詞庫（`run_learn_from_text`），**不會更新下載的檔案**。工作台逐段校好的內容不會出現在一鍵結果頁與 docx 裡。segments 模式存進 `human_final_text` 的是各段以空格串接的純文字（沒有時間與說話者標頭），不能直接當逐字稿使用。

## 驗收重點

- [ ] **segments 模式**：以定稿的逐段文字取代 LLM 校正文字（沒送到的段落沿用 `llm_corrected_text`），用 raw_asr 的時間軸重跑時間投影與字幕切分，再用 `pipeline.exporters` 匯出 srt 與 transcript.md；原本有 docx 時一併重新產生。**必須重用** `pipeline/import_service.py` 現有的「融合文字 → 時間投影 → cues → 匯出」程式路徑（先把它抽成可共用的函式），不可另寫一套。不呼叫 LLM，不重新產生總結。
- [ ] **transcript 模式**（body 是整份 Markdown）：原子寫入 transcript.md（以及 docx）；srt 不變，並在回應的 `warnings` 註明字幕未更新。
- [ ] 說話者顯示名稱沿用 `request_params.speakers`（與 ticket 43 一致）。
- [ ] 只在 `jobs_base_dir` 內寫檔：原子寫入，舊檔保留一份 `.prev`。重用 ticket 43 的 `_atomic_write_jobs_dir`；任務檔案在 jobs_base_dir 以外時（CLI 輸出），只學習不寫檔，並在 warnings 註明。
- [ ] `PutJobFinalResponse` 新增 `re_exported_kinds: list[str]` 與 `warnings: list[str]`。
- [ ] 測試：以**真實的** import_service 匯出路徑產生初始檔案，再送 segments 定稿，斷言新逐字稿含定稿文字且保有時間與說話者標頭、未送出的段落不變、`.prev` 存在、改名（ticket 43）之後再定稿時名稱保留。
- [ ] 更新 OpenAPI 契約（重新產生 `docs/api/openapi.json`）、README 端點表。
