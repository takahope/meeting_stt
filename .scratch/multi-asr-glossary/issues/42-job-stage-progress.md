# 42: 任務階段與進度回報

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 41

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §4

## 驗收重點

- [x] 任務新增 stage、stage_progress、stage_started_at、llm_loading（migration）
- [x] run_transcription 與 run_import_raw 接受選填的 progress callback；融合校正以批次回報 done/total；CLI 行為與 stderr 訊息不變
- [x] `GET /jobs/{id}` 回傳上述欄位；更新 OpenAPI 契約

## 審查修正（合併前）
- 錄音任務的轉錄前置函式原本拿不到 progress callback，API 看不到 diarizing／transcribing 階段；現已接上。
- 節流原本不分是否換階段，0.5 s 內換階段時新階段可能沒寫入；現在換階段一律寫入，只有同階段的進度才節流。
- `llm_loading` 原本只在進度回呼時計算；冷啟動期間沒有回呼，因此永遠是 false。現改為 `GET /jobs`、`GET /jobs/{id}` 即時查詢常駐 manager 的狀態。
