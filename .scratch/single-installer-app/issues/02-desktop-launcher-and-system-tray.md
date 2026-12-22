# 02: 跨平台桌面啟動器控制器、單一實例鎖、自動選埠與系統匣安全退出

**What to build:** 讓一般使用者雙擊應用程式捷徑即可在無終端機視窗下自動啟動背景審閱服務並開啟預設瀏覽器工作台；重複雙擊直接喚起現有分頁不重啟第二套後端；埠號被佔用自動順延；並透過系統匣選單提供開啟工作台、查看日誌、按需安裝本機 GPU 套件與忙線確認安全退出，確保不中斷進行中任務且不殘留常駐 `llama-server` 或子程序。

**Blocked by:** 01 (分離式運行期管理與按需本機 GPU（CUDA／MLX）套件安裝器)

**Status:** resolved

- [x] 新增跨平台桌面啟動器協調控制器與可獨立呼叫的桌面啟動進入點，並於專案選用依賴新增輕量 `desktop` 群組。
- [x] 啟動背景服務前，自動將隨附 `bin/` 目錄前置注入子程序 `PATH`（使 `shutil.which` 優先命中隨附 `ffmpeg`、`ffprobe` 與 `uv`）並設定 `PYTHONUTF8=1`。
- [x] 於運行期目錄維護 JSON 單一實例鎖檔（記錄 `pid`、`port`、`started_at`）：重複啟動時若舊行程存活且對應 `/health` 正常，直接以預設瀏覽器開啟現有工作台並退出；若舊行程已消失或健康檢查失敗，安全回收過期鎖檔並重新啟動。
- [x] 預設僅監聽本機迴路 `127.0.0.1`，自 `8765` 依序探測至 `8799` 選用第一個可用埠啟動背景審閱服務並掛載預編譯靜態前端（支援 SPA 路由回退），將後端輸出導向輪替日誌檔，待 `/health` 就緒後自動開啟系統預設瀏覽器。
- [x] 提供純 Python 系統匣選單（「開啟工作台」、「查看日誌」、「安裝／修復本機 GPU 套件」、「結束」），無圖形環境時可優雅退化供無頭或測試使用；「結束」動作先查詢 `/api/v1/system/status` 的佇列狀態（`running_job_id` 與 `cancelling`），忙線時以作業系統原生確認對話框詢問（取消則不關閉，確認才優雅終止後端、卸載常駐 `llama-server` 並清除鎖檔），閒置時直接靜默關閉。
- [x] 新增控制器整合測試、真實子程序單一實例與隨附 `PATH` 測試，以及審閱 API 靜態前端／狀態契約對齊測試，既有全量測試零退化。

## Comments

- 已於分支 `ticket/installer-02-launcher` 實作（提交 `e97101e`）並合併至 `integration/single-installer-app`（合併提交 `c5150c7`）；一併補上原本缺少的 `pipeline/cli/__main__.py`。
- 雙軸審查修復（提交 `66d28eb`，合併提交 `05000f1`）：分離 `--base-python-path` 與 `--python-path` 確保後端優先執行 `runtime/.venv`、先檢查單一實例鎖再呼叫 `sync()`、加入 `startup.lock` 跨行程啟動互斥與 `lock_written` 安全清理、宣告 64-bit Win32 `ctypes` `argtypes`/`restype`、加強 `_quit_lock`／`_log_lock` 與系統匣背景執行緒安全、移除 `_run_foreground_wait` 遞迴並避免 POSIX `open`/`xdg-open` 殘留 zombie。
