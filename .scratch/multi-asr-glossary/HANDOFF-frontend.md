# 交接：審閱前端與一鍵層（tickets 32–38、45–48）

> 給接手實作的 agent。開工前讀完本文件、`CLAUDE.md`，以及你負責的 ticket。完成後由主 session 審查程式碼再合併。

## 1. 現況

- 分支 `feat/review-frontend`（從 master 開出）。後端 tickets 27–30、39–44 已完成並通過審查；全套 `pytest` 986 passed，約 30 s。
- API 契約：`docs/api/openapi.json`（30 個端點，由測試保證與程式同步）。前端型別**只能**由它產生。
- 設計稿：`web/design/`（對照表見 `web/design/README.md`）。
- 規格：
  - `docs/specs/2026-12-12-one-click-meeting-design.md`：一鍵層，以及路由總表 §7.1
  - `docs/specs/2026-12-12-review-frontend-design.md`：工作台頁面 B3、逐段審閱 B4、技術棧 B1

## 2. 執行順序與並行

| 波次 | Tickets | 說明 |
|---|---|---|
| A（可並行） | **32** 前端骨架、**47** 定稿重新匯出（後端）、**48** 前端所需後端補強 | 47、48 只改 Python；32 只改 `web/` 與 `meeting serve` 的自動託管 |
| B（32 完成後，可並行） | **45** 一鍵層（需 48）、**46** 工作台新頁、**33**、**34**、**35**、**36**、**37** | 37 與 46 共用 LLM 設定頁，請同一位 agent 做，或 46 等 37 完成 |
| C | **38** E2E 與文件 | 需要全部完成 |

優先順序：45 是最終使用者的主流程，波次 B 先做 45。

## 3. 工作方式

- 每張 ticket 從 `feat/review-frontend` 開一個分支 `ticket/<編號>-<短名>`，每張 ticket 一個或數個 commit。不要合併，交由主 session 審查。
- commit 訊息用繁體中文，格式比照現有歷史（`feat(web): …（ticket 45）`）。
- 完成時：勾選 ticket 的驗收項目，把 Status 改為 `done`，並在 ticket 末尾加上「## 實作備註」，寫明偏離規格之處與不確定的地方。
- **不要使用 git worktree**：`.venv` 是指向主 checkout 的 editable install，在 worktree 裡跑 pytest 會測到主 checkout 的程式碼。
- 指令：
  - Python：`.venv/bin/pytest -q`（全套必須通過，時間應維持在 30 s 左右）
  - 前端：`cd web && npm ci && npm run gen:api && npm test && npm run build`
  - 本機試跑：`.venv/bin/meeting serve`（需 `pip install -e ".[serve]"`，已安裝），瀏覽 `http://127.0.0.1:8765`

## 4. 必守約定

- **介面文字、註解、commit 一律繁體中文（台灣用語）**，術語依 `GLOSSARY.md`（Recording、Speaker Label、Display Name、Transcript、Summary……）。
- **repo 是公開的**：不可提交任何會議內容、真實逐字稿、錄音、docx。測試 fixture 只用虛構內容。
- **隱私**：前端不可呼叫任何外部服務（不載入外部 CDN 字型或腳本；字型改用 npm 套件，例如 `@fontsource/*`，打包進 `web/dist`）。設計稿 HTML 裡的 Google Fonts 與 Tailwind CDN 只用於預覽，**不可**帶進產品程式碼。
- 錯誤一律顯示後端回傳的 `detail`（已是繁中）；401 時跳出 `SERVICE_API_KEY` 對話框（存於 localStorage）。
- 輪詢：任務在 queued 或 running 時每 2 秒一次；進入終止狀態就停止。分頁不可見時（`document.hidden`）降到每 10 秒一次。
- 可及性：所有互動元件都要能用鍵盤操作，並有可見的焦點樣式（DESIGN.md 規定 primary 色 2px ring）。

## 5. 審查時會特別檢查的事（前幾輪實際抓到的問題）

主 session 審查後端時，子代理的測試全綠，真實路徑卻壞掉的情況出現了好幾次：

- 匯入不存在的函式；只有注入假實作的測試，所以沒抓到。
- 常駐 llama-server 的管理員從未傳進真實的任務流程。
- 預設值被改成會把逐字稿送上雲端。
- 用依序字串替換做改名，名稱一對調就錯。

所以前端審查會檢查：

1. **每個畫面至少一個測試打「真的」資料流**：MSW 回應要用從 `openapi.json` 產生的型別建構，不可手寫與契約不符的假資料。另外 38 的 E2E 會打真實的 `meeting serve`。
2. **契約語意**：特別是 `locality` 與 `effective_locality`（見 ticket 37）、`api_key` 的三種狀態、PUT 回 409 時不可重試、`[pipeline]` 的 PUT 只送改過的欄位。
3. **狀態與競態**：輪詢的停止條件、元件卸載時取消請求、草稿與伺服器資料衝突時的處理（逐段審閱）、連點送出。
4. **隱私**：bundle 內沒有外部網址（審查時會 `grep -r "https://" web/dist`）。
5. **測試要快、要穩**：不可有任意 `sleep`，用 fake timers。

## 6. 後端 tickets（47、48）的額外提醒

- 重用既有程式路徑（import_service 的匯出、ticket 43 的 `_atomic_write_jobs_dir`、ticket 44 的佇列追蹤），不要另寫一套。
- 每條新路徑至少一個測試打真實的預設實作，並斷言 `error_message` 或回應內容，不能只看狀態碼。
- 更新 `docs/api/openapi.json`：從一個隔離的 `create_app`（空設定檔、暫存 secrets_path）產生，`json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"`，契約測試會比對。
