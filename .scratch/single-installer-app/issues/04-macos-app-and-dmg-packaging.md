# 04: macOS `.app`／`.dmg` 打包管線與本機實機煙霧驗證

**What to build:** 讓維護者在 macOS Apple Silicon 上直接建置標準可拖曳安裝的應用程式套件與 `.dmg` 映像檔，團隊成員拖進應用程式資料夾後雙擊即可透過選單列圖示啟動工作台與按需安裝 MLX 本機 GPU 套件，並在目前開發機實測驗證打包產物結構完整。

**Blocked by:** 02 (跨平台桌面啟動器控制器、單一實例鎖、自動選埠與系統匣安全退出)

**Status:** resolved

- [x] 新增 macOS 打包 Shell 腳本，編譯預編譯前端靜態資源、組裝標準 `.app` 套件結構（有效 `Info.plist`、無終端視窗啟動入口、隨附應用程式碼、預編譯前端與資源目錄、支援隨附或引用 `ffmpeg`/`ffprobe`/`uv` 與獨立 Python），並以 `hdiutil` 封裝為 `.dmg`（含「應用程式」替身方便拖曳安裝）。
- [x] 打包腳本支援版本號與輸出路徑參數，並提供快速本機煙霧驗證模式（可選擇跳過重複下載外部大型二進位檔，仍完整產出可檢驗的 `.app` 與 `.dmg`）。
- [x] 應用程式入口同樣採三層分離目錄（主程式於 `.app` 內、運行期 `.venv` 置於 `Application Support` 跨版本保留、使用者資料維持家目錄不受升級或移除影響）。
- [x] 新增自動化測試並於本機 macOS 實機執行煙霧打包，驗證產出的 `.app` 結構、`Info.plist` 可解析、入口具執行權限、預編譯前端存在且 `.dmg` 成功建立後清理暫存輸出。

## Comments

- 已於分支 `ticket/installer-04-macos-dmg` 實作（提交 `faf56fd`）並合併至 `integration/single-installer-app`（合併提交 `391f3b3`），已於本機 macOS 實機完成 `.app` / `.dmg` 建立、掛載與卸載驗證。
- 雙軸審查修復（提交 `66d28eb`，合併提交 `05000f1`）：新增 `bundle_portable_binary()` 遞迴打包 Homebrew `.dylib` 並以 `install_name_tool` 重寫為 `@loader_path`、封裝 `.dmg` 前執行 `codesign --force --deep --sign -`、與 Windows 對齊預設 `python-build-standalone 3.12.8+20250106` 與 `uv 0.5.14` 並補上 SHA-256 驗證選項、改傳 `--base-python-path` 且取消全域 `export PYTHONPATH`、同步暫存區 `pyproject.toml` 版本及排除清單。
