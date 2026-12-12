# 審閱前端與 LLM 連線設定規格書

> Labels: `ready-for-agent`
>
> 定案方式：2026-12-11～12 grilling 訪談（Q1–Q23），所有決策皆經使用者確認。
> **修訂（2026-12-12）**：`docs/specs/2026-12-12-one-click-meeting-design.md` 新增一鍵層；本規格的頁面改為「工作台」，路由移到 `/studio/…`（見該規格 §7.1），首頁 `/` 改為一鍵首頁。音訊上傳已移入範圍（ticket 41）。
>
> 前置：`docs/specs/2026-12-11-review-api-v2-spec.md`（審閱 API v2，tickets 22–26 已完成）。

## Problem Statement

審閱 API v2 已提供任務、產物、逐段、詞庫、量測與學習共 17 個 `/api/v1` 端點，但使用者仍只能透過 CLI 或手寫 HTTP 請求操作。實際接上瀏覽器前端時還有四個缺口：

1. **外接 LLM 只能改設定檔與環境變數**：Provider 規格 `openai-compat:<base_url>` 的模型固定為 `"default"`，無法指定 LM Studio／vLLM 已載入的特定模型；API 金鑰只能經單一環境變數 `MEETING_LLM_API_KEY` 提供；沒有讀寫設定或測試連線的 HTTP 端點。
2. **逐段資料缺少時間與說話者**：`GET /jobs/{id}/segments` 不含 `start`、`end`、`speaker`，審閱畫面無法標示段落位置與 Speaker。
3. **建立任務是同步請求**：融合校正可能執行數分鐘，瀏覽器或代理可能逾時，重新整理頁面即遺失狀態。
4. **沒有前端**：沒有可用的網頁介面。

## Solution

先補齊後端契約（tickets 27–30），同時在 Stitch Canvas 上以虛構資料設計 9 個畫面（ticket 31），設計定稿後在 repo 的 `web/` 實作 React 單頁應用（tickets 32–38），由 `meeting serve` 一行指令同時提供 API 與網頁。

## 使用情境與非功能需求

- **單人、本機**：使用者在自己的 Mac 上以 `meeting serve` 啟動，瀏覽 `http://127.0.0.1:8765`。不做登入頁、不顯示操作者欄位、不送 `X-Meeting-User`。
- **驗證**：回環位址免金鑰；僅在收到 HTTP 401 時跳出輸入 `SERVICE_API_KEY` 的對話框，存於 `localStorage`。
- **桌面版**（≥ 1280 px），不做手機版。介面全繁體中文，使用 `GLOSSARY.md` 術語。
- **隱私**（ADR 0001／0002）：送進 Stitch（雲端）的內容只能是虛構會議與虛構資安詞；repo 為公開，`web/dist/` 與 `.stitch/` 擷取產物不得提交。

## Implementation Decisions

### A. 後端

#### A1. LLM 具名連線設定檔（ticket 27）

設定檔（`meeting_stt.toml` 或 `~/.config/meeting-stt/config.toml`）新增具名 Provider 表：

```toml
llm = "profile:lmstudio"
correction_llm = "profile:lmstudio"
summary_llm = "agy"

[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
model = "qwen3-14b"
api_key_env = "LMSTUDIO_KEY"   # 選填；覆寫 secrets 檔
locality = "local"             # 選填；預設依 base_url 主機判定
```

- `parse_provider` 新增 `profile:<name>`，解析後建出對應 Provider（第一版只支援 `kind = "openai-compat"`），把 `model`、`locality` 傳入 `OpenAICompatProvider`。CLI 與 HTTP 共用此解析。
- 舊寫法 `openai-compat:<url>` 維持相容（模型仍為 `"default"`）。
- **金鑰**存於 `~/.config/meeting-stt/secrets.toml`（`[providers.<name>] api_key = "..."`），寫入時建立檔案並設權限 0600。優先序：`api_key_env` 指定的環境變數 → secrets 檔 → `MEETING_LLM_API_KEY`。
- 設定檔名稱限 `[a-z0-9_-]{1,32}`；引用不存在的設定檔時，CLI 以結束碼 2 回報，HTTP 回 400。

#### A2. 設定 API 與測試連線（ticket 28）

- `GET /api/v1/settings/llm` → `{privacy, llm, correction_llm, summary_llm, providers: [{name, kind, base_url, model, locality, api_key_set, api_key_masked}], config_path, presets}`。金鑰**只回傳遮罩**（如 `sk-…a3f`），從不回傳明文。
- `PUT /api/v1/settings/llm` 整份覆寫上述可編輯欄位；`api_key` 欄位語意為：省略表示不變、空字串表示刪除、有值表示更新。寫入目標固定為使用者層級 `~/.config/meeting-stt/config.toml`（若服務是以 `--config` 啟動則寫入該檔），以暫存檔加 `os.replace` 原子寫入，保留未知鍵。`local-only` 時若預設 LLM 指向雲端連線，回 400。
- `POST /api/v1/settings/llm/test`，body 為 `{name}`（已存的設定檔）或 `{base_url, model?, api_key?}`（尚未儲存的草稿）→ `{ok, models: [str], latency_ms, error}`。依序呼叫 `GET {base_url}/models` 與一次極短的 chat completion（逾時 15 s）。此端點**不受** `local-only` 限制，但回應附上 `locality`。
- `presets` 由後端提供：LM Studio `http://localhost:1234/v1`、vLLM `http://localhost:8000/v1`、LiteLLM `http://localhost:4000/v1`、Ollama `http://localhost:11434/v1`。
- 更新 `docs/api/openapi.json` 與契約測試。

#### A3. segments 補時間與說話者（ticket 29）

`JobSegmentOut` 新增 `start: float | null`、`end: float | null`、`speaker: str | null`（Speaker Label）、`display_name: str | null`（依任務建單時的 `--speakers` 對應，若無對應則為 null）。資料來源為 raw_asr 的 Segment。raw_asr 讀不到時以上四欄皆為 null，不報錯。任務必須保存建單時的 speakers 對應（ticket 30 會一併保存建單參數）。

#### A4. 非同步任務佇列（ticket 30）

- `POST /api/v1/jobs` 驗證表單、檔案與隱私後，**立即**回 `202 {job_id, job_status: "queued"}`；隱私與格式錯誤仍在建立輸出目錄前同步回 400。
- 單一背景 worker 執行緒，依先進先出處理。`job_status` 新增三種狀態：`queued`、`running`、`failed`（既有的 `pending`、`llm_done`、`human_reviewed` 不變），流程為 `queued → running → llm_done | failed`。
- 新增 `error_message`、`started_at`、`finished_at`、`warnings` 欄位；原同步回應中的 `engines/segments/timing/fusion/summary` 摘要存為 `result_summary`（JSON），由 `GET /jobs/{id}` 回傳。
- 保存建單參數（`request_params` JSON，不含檔案內容與金鑰），供 `POST /api/v1/jobs/{id}/rerun` 以相同參數重新排隊（建立新的 job_id，沿用同一份 raw_asr）。
- **不做取消。** 服務啟動時把殘留的 `queued`、`running` 任務標為 `failed`，`error_message` 寫「服務重啟中斷」。
- 前端每 2 秒輪詢 `GET /jobs/{id}`，直到進入終止狀態。

#### A5. 前端託管（ticket 32 一併處理）

`meeting serve` 未帶 `--static-dir` 時，自動尋找套件旁的 `web/dist/`：有就託管，沒有就只提供 API，並在啟動訊息提示「先執行 `cd web && npm run build`」。`web/dist/` 加進 `.gitignore`。

### B. 前端

#### B1. 技術棧（ticket 32）

`web/` 使用 React + Vite + TypeScript + Tailwind CSS，資料層為 TanStack Query，路由為 React Router（history 模式，靠既有 SPA fallback），型別以 `openapi-typescript` 從 `docs/api/openapi.json` 產生（`npm run gen:api`）。開發時 Vite 代理 `/api` 到 `127.0.0.1:8765`。

#### B2. 視覺基準（Design System 種子，ticket 31 定稿）

- 高資訊密度工具風（Linear／GitHub 類），亮色與暗色兩套，預設跟隨系統。
- 字體：介面用 Noto Sans TC 搭配 Inter；逐字稿與引擎原文用等寬字體 JetBrains Mono 搭配 Noto Sans Mono CJK。
- 基準字級 13–14 px，圓角 6 px，左側可收合導覽列，內容最大寬度不設限。
- 一個冷靜的藍或靛主色，只用於主要動作。語意色：校正標記用琥珀色，已驗證或核准用綠色，駁回或撤銷用紅色，本機標籤用綠色，雲端標籤用橘色。
- 主色與字體細節由 Stitch agent 在此框架內提出 2–3 個變體，由使用者挑選後寫入 `DESIGN.md`。

#### B3. 頁面清單

| # | 頁面 | 路由 | 主要 API | 必須呈現 |
|---|---|---|---|---|
| 1 | 儀表板 | `/` | `glossary/stats`、`jobs?limit=5`、`terms?pending=true` | 詞庫統計（標準詞、啟用、候選、別名、已驗證別名）、近期任務、待審別名數、`/health` 狀態 |
| 2 | 任務列表 | `/jobs` | `GET /jobs` | 分頁、狀態與領域篩選、狀態徽章（含 queued、running、failed）、可用產物圖示 |
| 3 | 新建任務 | `/jobs/new` | `POST /jobs` | 上傳 `raw_asr.json`（拖放）、speakers 對應、timing engine、語言、領域、校正與總結 LLM（下拉選單列出設定檔）、no_correction、no_summary、docx、local-only；送出後導向任務詳情 |
| 4 | 任務詳情 | `/jobs/:id` | `GET /jobs/{id}`、`files/{kind}`、`rerun` | metadata、執行中狀態（輪詢）、failed 原因與重跑按鈕、warnings、產物分頁預覽（srt、transcript、summary、ensemble report）與下載（含 docx）、進入審閱和量測的入口 |
| 5 | 逐段審閱與定稿 | `/jobs/:id/review` | `segments`、`PUT final` | 見 B4 |
| 6 | 正確稿量測與學習 | `/jobs/:id/eval` | `eval`、`learn-reference` | 貼上或上傳正確稿；各階段 CER 與命中率、漏詞、過度校正；觸發參考稿學習（可選 terms_only），並顯示新增、升格、待審與略過的結果 |
| 7 | 詞庫 | `/glossary` | `terms`、`POST terms`、`aliases`、`verify`、`unverify`、`DELETE alias`、`PATCH status` | 標準詞搜尋、狀態與領域篩選；展開看別名（來源、次數、信心、驗證）；**待審別名分頁**；新增標準詞與別名；升格或停用 |
| 8 | 維護 | `/maintenance` | `POST glossary/revoke` | 批次撤銷：指定建立者、起始時間、來源，先試算預覽清單，確認後才執行 |
| 9 | LLM 設定 | `/settings/llm` | `settings/llm` GET/PUT/test | 隱私模式切換；連線設定檔清單（本機／雲端標籤）；從範本新增；base_url、model（測試連線後可從下拉選）、金鑰（遮罩顯示）；預設 llm、correction、summary 的指定；`local-only` 時雲端連線呈灰色、不能選 |

第 1、6、7、8 頁的規格只定欄位與動作，版面交給 Stitch agent 出稿，再由使用者在 Canvas 留言迭代。

#### B4. 逐段審閱（核心互動）

- **三欄版面**：
  - 左欄：段落清單，顯示時間、說話者（優先顯示 Display Name）、已修改標記、校正筆數、完成勾選。
  - 中欄：目前段落的可編輯定稿區，預設帶入 `llm_corrected_text`（若無則用 timing engine 原文）。`applied_corrections` 的片段以琥珀底色標記，滑過時顯示「原文 → 校正、來源、信心」。
  - 右欄：各引擎原文對照，與中欄做字元級差異標示；可把整段或選取片段帶入定稿區。
- **草稿**：每段的修改即時存在 `localStorage`（鍵為 `review-draft:<job_id>`），重新整理不會遺失；頁首顯示「N 段已修改、M 段已完成」。
- **送出**：一次 `PUT /final`，用 `segments` 模式，只送有改動的段落。成功後清除草稿，顯示學習結果（新增別名、新標準詞、略過的修改），並提供前往詞庫待審分頁的連結。
- **快捷鍵**：`J`/`K` 切換段落；`⌘↵` 標記本段完成並跳到下一段；`?` 顯示快捷鍵說明。詞庫待審分頁：`J`/`K` 移動，`A` 核准（verify），`R` 駁回（delete alias）。

#### B5. 全域行為

- 401 時跳出金鑰對話框；其他錯誤以 toast 顯示後端的 `detail`（繁中）。
- 長時間任務：任務詳情顯示處理階段與經過時間；任務列表中 running 的任務也會輪詢更新。

### C. Stitch 設計流程（ticket 31）

- 走 Canvas 流程（`references/canvas-projects.md`），**不**使用 `stitch generate screen`。需先執行 `stitch login --api-key`。
- 依序：建 Canvas 專案「Meeting STT Review UI」→ 存入以 B2 為種子的 `DESIGN.md` → 請 Stitch agent 提出 2–3 個視覺變體 → 使用者挑選 → 依 B3 產出 9 個桌面畫面，先做逐段審閱 → 使用者以留言迭代 → 拉回定稿的 `DESIGN.md` 與畫面 HTML 作為 ticket 32 之後的實作參考（存在 `web/design/`，只含虛構資料）。
- 綁定專案（`stitch config set project`）與批次上傳前須先詢問使用者。

## Testing Decisions

- **後端**：沿用 `tests/test_review_api*.py` 的模式，注入暫存 SQLite、暫存設定檔與 secrets 路徑（不碰使用者家目錄）。
  - 測試連線端點用本機假的 OpenAI 相容 HTTP server，或注入 transport。
  - 非同步 worker 提供同步執行的測試接縫（例如 `executor` 注入），用來驗證狀態流轉、重啟時的殘留清理與重跑。
  - secrets 檔需斷言權限為 0600。
  - OpenAPI 契約測試需同步更新。
- **前端**：Vitest + Testing Library 做元件與資料層測試，API 用 MSW mock，型別來自產生的 OpenAPI 型別。重點測試：草稿保存與還原、只送出有改動的段落、快捷鍵、401 對話框、輪詢停止條件、`local-only` 時雲端連線不能選。
- **E2E**：1–2 支 Playwright 冒煙測試，打真實的 `meeting serve`（暫存 SQLite 加虛構的 raw_asr fixture，`--no-correction`），走「建任務 → 等完成 → 審閱改一段 → 送定稿 → 看到學習結果」。
- 實作偏離本規格時，先改測試與本規格。

## Out of Scope

- 逐段音訊播放（音訊上傳與轉錄的 HTTP 化已移入一鍵規格 ticket 41）
- 任務取消、任務刪除、多 worker 並行
- 多使用者、登入、操作者切換
- 手機版、多語系
- `openai-compat` 與 `llama-server`（一鍵規格 ticket 40）以外的 Provider 設定檔（agy、claude、codex 仍以規格字串指定）

## Tickets

| # | 內容 | Blocked by |
|---|---|---|
| 27 | LLM 具名連線設定檔與 secrets 檔 | — |
| 28 | 設定 API 與測試連線 | 27 |
| 29 | segments 補時間與說話者 | 30（需保存 speakers 對應） |
| 30 | 非同步任務佇列與重跑 | — |
| 31 | Stitch Canvas 設計與 DESIGN.md | —（需 Stitch API key；可與 27–30 並行） |
| 32 | `web/` 骨架、API client、版面、自動託管 | 28、29、30（契約定案）、31 |
| 33 | 儀表板、任務列表、新建任務、任務詳情 | 32 |
| 34 | 逐段審閱與定稿 | 32 |
| 35 | 正確稿量測與學習 | 32 |
| 36 | 詞庫與維護 | 32 |
| 37 | LLM 設定頁 | 32 |
| 38 | Playwright 冒煙測試與 README | 33–37 |
