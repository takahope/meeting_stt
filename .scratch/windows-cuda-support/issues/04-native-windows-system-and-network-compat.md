# 04: 原生 Windows 網路傳輸、子程序編碼、執行檔解析、SQLite 路徑與舊入口保護

**What to build:** 讓原生 Windows（含繁體中文 `cp950` 系統環境）使用者能穩定執行雲端 LLM 連線、FFmpeg 轉檔、CLI `Provider`、本機 `llama-server.exe` 與本機 SQLite 任務／詞庫資料庫，且誤執行舊單引擎相容入口時立即獲得清楚引導。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 可中止 HTTP 傳輸的非阻塞 TCP 連線同時相容 Winsock `WSAEWOULDBLOCK`／`WSAEINPROGRESS`，且 `select.select` 同時監聽 `writable` 與 `exceptional` 集合；連線遭拒時立即透過 `SO_ERROR` 回報失敗而不空等至逾時。
- [x] FFmpeg 音訊正規化與 CLI `Provider` 子程序顯式指定 `encoding="utf-8", errors="replace"`，避免中文 Windows 預設系統編碼造成解碼錯誤。
- [x] CLI `Provider` 與本機 `llama-server`（單次與常駐）啟動前以 `shutil.which` 解析可執行檔完整路徑以相容 Windows `.exe`／`.cmd`／`.bat`；常駐 `llama-server` 記憶體統計在 Windows 未安裝 `psutil` 時安全回傳 `None` 而不呼叫 `ps`。
- [x] 本機資料庫開啟函式解析 `sqlite:///` URL 時正確處理 Windows 磁碟機路徑（含 `sqlite:///C:\...`、`sqlite:///C:/...` 與誤寫四斜線的 `sqlite:////C:/...`），並維持家目錄設定與金鑰路徑跨平台一致且不呼叫外部 `icacls`。
- [x] 舊單引擎相容入口腳本於非 macOS 執行時，於啟動前即印出繁體中文提示引導改用 `meeting` CLI 或 `meeting serve` 並以非零結束碼離開。
- [x] 新增自動化測試完整覆蓋 Winsock `exceptional` 連線拒絕、UTF-8 子程序編碼參數、`.cmd`/`.exe` 解析與 Windows 無 `psutil` 退回、Windows SQLite URL 正規化，以及舊入口非 macOS 引導。

## Comments

- 已實作並合併至 `integration/windows-cuda-support`：commit `369f3a7`（merge `306b197`）。
- 雙軸 Code Review 補強（`open_voiceprint_repo()` 共用 `sqlite_db_path_from_url`、`ffprobe` 補齊 UTF-8 編碼與 `shutil.which`、`ffmpeg` 補上 `shutil.which`、Windows `Unknown error` 保留 `Winsock error {so_err}`）已於 commit `480c11e`（merge `fa4112e`）修復。
