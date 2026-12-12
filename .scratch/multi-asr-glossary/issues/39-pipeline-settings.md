# 39: [pipeline] 流程設定，CLI 與 API 共用

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §1

## 驗收重點

- [ ] `Config.pipeline` 解析 `[pipeline]`（engines、timing_engine、diarization、engine_concurrency、language、domain、correction_llm、summary_llm、no_summary、no_correction、docx），型別驗證錯誤時沿用 load_config 的錯誤型別
- [ ] 優先序：CLI 旗標或 API 表單 → `[pipeline]` → 頂層 llm 欄位 → 內建預設值；`meeting transcribe` 與 `import-raw` 都套用
- [ ] `GET/PUT /api/v1/settings/pipeline`：原子寫入、保留其他設定、無法解析時回 409、local-only 下拒絕雲端連線；共用 ticket 28 的寫檔 helper
- [ ] 更新 OpenAPI 契約與認證回歸測試；README 補上說明
