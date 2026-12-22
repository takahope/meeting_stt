# 03: Windows Per-User 單一安裝檔（Inno Setup）與 PowerShell 建置管線

**What to build:** 讓維護者在原生 Windows 或 CI 環境一鍵產出免系統管理員（UAC）權限的輕量單一安裝檔（約 200 MB），一般同仁雙擊即可安裝完成並開箱使用雲端模式，配備 NVIDIA GPU 的機器可在安裝精靈最後一步勾選自動安裝本機 CUDA 套件，且覆蓋升級與解除安裝皆嚴格保護使用者會議資料與金鑰。

**Blocked by:** 02 (跨平台桌面啟動器控制器、單一實例鎖、自動選埠與系統匣安全退出)

**Status:** resolved

- [x] 新增 Windows PowerShell 建置腳本，自動編譯前端靜態資源、下載具版本鎖定之獨立 Python 3.12、`uv` 與 `ffmpeg`/`ffprobe`、組裝主程式與預先安裝純 Python 基礎雲端啟動依賴，並呼叫 Inno Setup 編譯器產出單一安裝檔（支援可設定版本號與輸出目錄，且不汙染開發工作區）。
- [x] 新增 Inno Setup 安裝腳本範本，設定 Per-User 免管理員權限（`PrivilegesRequired=lowest`）、預設安裝於使用者層級程式目錄、建立開始功能表與可選桌面捷徑、並以無黑窗方式啟動桌面啟動器。
- [x] 安裝精靈最後一步提供可選的「立即安裝本機 GPU（NVIDIA CUDA）推論套件」勾選項目，於執行時透過 `nvidia-smi` 偵測是否具備 NVIDIA GPU 以自動決定預設勾選狀態，勾選後呼叫隨附運行期管理器完成安裝。
- [x] 解除安裝流程僅移除主程式目錄，提供獨立選填確認是否一併清除 `runtime` 套件環境，且明確禁止刪除使用者家目錄下的設定檔、金鑰檔（`secrets.toml`）、詞庫、聲紋庫與任務產物。
- [x] 新增自動化測試驗證 Inno Setup 腳本與 PowerShell 建置腳本的關鍵安全與結構不變量（`PrivilegesRequired=lowest`、Per-User 路徑、無刪除使用者資料目錄、GPU 偵測與勾選邏輯、版本參數化）。

## Comments

- 已於分支 `ticket/installer-03-windows-inno` 實作（提交 `a31d42a`）並合併至 `integration/single-installer-app`（合併提交 `f095872`）。
- 雙軸審查修復（提交 `66d28eb`，合併提交 `05000f1`）：`MeetingSTT.iss` 改傳 `--base-python-path`、`postinstall` 啟動項目補 `--skip-sync`、`runtime sync` 改由 `CurStepChanged(ssPostInstall)` 檢查結束碼並於失敗時提示 `sync.log`；`build_installer.ps1` 更新暫存區 `pyproject.toml` 版本、排除 `.env`/`.env.*`/`.DS_Store`、優先使用 `System32\tar.exe`、修正註解用語並維持 UTF-8 BOM。
