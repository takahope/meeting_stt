# 43: 說話者重新命名與重新匯出

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-one-click-meeting-design.md` §5

## 驗收重點

- [x] `PUT /api/v1/jobs/{id}/speakers` 重新匯出逐字稿、字幕與原本有產出的 docx；不重跑 ASR 或 LLM，不重新產生總結
- [x] human_reviewed 時使用人工定稿文字，否則使用 LLM 校正版
- [x] 只在 API 任務目錄內原子覆寫，覆寫前保留一份 `.prev`；CLI 輸出規則不變（需有測試）
- [x] 同步更新 request_params.speakers，讓 segments 的 display_name 一起更新
- [x] 更新 OpenAPI 契約

## 審查修正（合併前）
- 改名改為只替換匯出器寫出的標記位置（SRT 每個 cue 第一行開頭、逐字稿段落標頭），一次查表完成。原本對整份檔案依序做字串替換，會改到內文中相同的字樣，名稱對調時兩人也會變成同一個名字。
- 局部改名會保留其他說話者的既有名稱（原本 request_params 被改寫成只剩 body 裡的名字，之後再改名就對不上檔案）。
- 拒絕重複、與其他標籤相同、含 `]` 或換行的名稱（400），否則之後無法唯一定位。
- **不再使用 `human_final_text`**：工作台以 segments 模式定稿時，存的是各段以空格串接的純文字（沒有標頭），原本的實作會用它覆寫 transcript.md，毀掉逐字稿結構。現改為一律對磁碟上的檔案改名。
- **已知缺口（待決定）**：PUT /final 本身不會重新匯出逐字稿和字幕，所以人工定稿的內容不會出現在下載檔裡。見一鍵規格 Q33。
- 新增以真實 `pipeline.exporters` 產生檔案的改名測試。
