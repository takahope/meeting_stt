# 41: 音訊上傳建任務（ffprobe 檢查、錄音保留與清除）

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 39

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §3

## 驗收重點

- [x] `POST /api/v1/recordings`（audio、選填 title）→ 202；以串流寫入；磁碟空間不足回 507；ffprobe 無法解碼時同步回 400，且不建立任務、不留下檔案
- [x] 參數取自 `[pipeline]`，展開後的值存進 request_params；worker 依序執行 run_transcription → run_import_raw；rerun 支援 recording 類型
- [x] 任務新增 title、audio_path、audio_duration_sec、kind（migration）
- [x] `DELETE /api/v1/jobs/{id}/audio` 只刪錄音
- [x] 非 macOS 或缺少 mac extras 時回 503，並說明缺少的元件
- [x] 以假的 transcribe 函式注入測試；更新 OpenAPI 契約

## 審查修正（合併前）
- worker 的轉錄步驟原本匯入不存在的 `pipeline.engines.mac.build_mac_engines`，真實錄音任務一定失敗；測試因為注入假轉錄、又沒檢查 error_message 而沒抓到。現改為共用 `pipeline.transcription.transcribe_recording`（CLI 與 API 共用；也補回原本漏掉的「由詞庫編譯 ASR 提示詞」）。
- 任務的 Provider 解析原本不帶 `profiles` 和 `llama_manager`：常駐 llama-server 在真實任務中完全沒被使用（每場冷啟動），且 `meeting serve --config X` 的連線設定檔會被忽略。`ImportRawRequest` 新增 `profiles`、`llama_manager`；CLI 的 import-raw 與 summarize 也改從 `--config` 解析 profile（summarize 另修一個缺少 import 的 NameError）。
- 新增真實 ffprobe 的端點測試（壞檔 400、不留檔；wav 記錄長度）。
