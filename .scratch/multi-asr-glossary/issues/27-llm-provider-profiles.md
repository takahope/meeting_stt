# 27: LLM 具名連線設定檔與 secrets 檔

**Labels:** `ready-for-agent`

**Status:** todo

**Blocked by:** —

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A1

## 驗收重點

- [ ] 設定檔支援 `[providers.<name>]`（kind、base_url、model、api_key_env、locality），名稱限 `[a-z0-9_-]{1,32}`
- [ ] `parse_provider` 支援 `profile:<name>`，把 model 與 locality 傳入 `OpenAICompatProvider`；舊寫法 `openai-compat:<url>` 行為不變
- [ ] `~/.config/meeting-stt/secrets.toml` 讀寫；寫入時權限 0600；金鑰優先序：api_key_env → secrets → `MEETING_LLM_API_KEY`
- [ ] 引用不存在的設定檔：CLI 以結束碼 2 回報、HTTP 回 400；`local-only` 判定沿用設定檔的 locality
- [ ] 測試使用暫存的設定檔與 secrets 路徑，不碰家目錄
