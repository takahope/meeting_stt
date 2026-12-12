# 28: 設定 API 與測試連線

**Labels:** `ready-for-agent`

**Status:** done

**Blocked by:** 27

**Spec:** `docs/specs/2026-12-12-review-frontend-design.md` §A2

## 驗收重點

- [x] `GET /api/v1/settings/llm`：回傳隱私模式、預設 LLM、設定檔清單（附 locality、api_key_set、遮罩金鑰）、config_path、presets（LM Studio、vLLM、LiteLLM、Ollama）；從不回傳明文金鑰
- [x] `PUT /api/v1/settings/llm`：原子寫入、保留未知鍵；api_key 省略＝不變、空字串＝刪除、有值＝更新；`local-only` 時若預設 LLM 指向雲端連線，回 400
- [x] `POST /api/v1/settings/llm/test`：接受已存的設定檔或草稿 → `{ok, models, latency_ms, locality, error}`，逾時 15 s
- [x] 用本機假的 OpenAI 相容 server 或注入 transport 測試；更新 OpenAPI 契約與認證回歸測試

## 審查修正（合併前）
- `ProviderOut` 拆成 `locality`（明確覆寫值，可為 null）和 `effective_locality`。原本 GET 回傳的是推算值，前端原樣 PUT 回寫後會被固化成覆寫，之後改成遠端 URL 仍會被當成本機，導致 `local-only` 失效。
- `toml_writer` 改寫為遞迴版：支援任意深度巢狀表、表陣列，同一張表可同時有純量和子表（原本會丟掉 `[server] port` 這類值），並新增 round-trip 測試。
- 既有設定檔無法解析時回 409，不再以空設定覆寫整份檔案。
