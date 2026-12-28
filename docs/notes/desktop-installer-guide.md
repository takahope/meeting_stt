# 桌面單一安裝檔使用與發行放行指南（Windows／macOS）

本指南適用於使用**單一安裝檔（`MeetingSTT-Setup-<version>.exe`／`MeetingSTT-<version>-arm64.dmg`）**部署「會議語音轉錄工作台」的機構內部同仁與專案維護者，涵蓋安裝檔取得與建置、未簽章內部安裝檔首次放行、系統匣操作、按需安裝本機 GPU 套件、覆蓋升級與資料保護。

> **給開發者與 WSL2 使用者**
>
> 若您需要從原始碼手動部署、使用 WSL2 Ubuntu、或在伺服器環境進行端對端 CUDA 驗收，請參閱 [Windows（原生與 WSL2）及 NVIDIA CUDA 安裝與驗收指南](windows-setup.md)。

---

## 一、適用對象與三層分離架構

桌面單一安裝檔專為**非工程師同仁**設計：無需手動安裝 Python、虛擬環境或 FFmpeg，也無需本機系統管理員（UAC）密碼。安裝後即提供**基礎雲端版本**（輕量安裝檔，開箱即可使用雲端 ASR `Engine`、雲端 LLM `Provider`、詞庫維護與 DOCX 匯出）；需要本機離線推論的使用者，再按需安裝本機 GPU 推論套件。

為避免主程式升級影響數 GB 的推論套件或使用者會議資料，桌面版採用**三層分離目錄架構**：

| 層級 | Windows 路徑 | macOS 路徑 | 職責與升級／解除安裝行為 |
|---|---|---|---|
| **主程式目錄** | `%LOCALAPPDATA%\Programs\MeetingSTT` | `/Applications/MeetingSTT.app` | 啟動器、預編譯靜態前端、隨附獨立 Python 3.12、`uv`、`ffmpeg`、`ffprobe` 與核心程式碼；升級時直接覆蓋，解除安裝時移除。 |
| **運行期虛擬環境（`runtime`）** | `%LOCALAPPDATA%\MeetingSTT\runtime` | `~/Library/Application Support/MeetingSTT/runtime` | 隔離 `.venv`、執行日誌（`logs/`）、單一實例鎖與已安裝 GPU 套件狀態；**同 Python 主次版本覆蓋升級時完整保留**。 |
| **使用者資料目錄** | `%USERPROFILE%\.config\meeting-stt`<br>`%USERPROFILE%\.local\share\meeting-stt` | `~/.config/meeting-stt`<br>`~/.local/share/meeting-stt` | `config.toml`、`secrets.toml`、詞庫資料庫、聲紋庫與所有 `Recording`、`Transcript`、`Summary` 產物；**升級與解除安裝皆絕不刪除**。 |

---

## 二、取得與建置安裝檔

### 方式一：從 GitHub Releases 頁面下載（正式發行推薦）

前往專案 GitHub 儲存庫的 **Releases** 頁面，直接下載對應版本的安裝檔與校驗檔（無須解壓 `.zip`）：

- Windows：`MeetingSTT-Setup-<version>.exe`
- macOS（Apple Silicon）：`MeetingSTT-<version>-arm64.dmg`
- 校驗檔：`SHA256SUMS.txt`

下載後可選用以下指令比對 SHA-256 校驗碼：

```powershell
# Windows (PowerShell)
Get-FileHash .\MeetingSTT-Setup-<version>.exe -Algorithm SHA256
```

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt --ignore-missing
```

### 方式二：從 GitHub Actions Artifacts 下載（測試建置）

專案提供雙平台自動化建置工作流程 [`.github/workflows/build-installers.yml`](../../.github/workflows/build-installers.yml)，支援兩種觸發方式：

1. **推送版本標籤**：推送 `v*` 標籤（例如 `v0.1.0`）後自動觸發建置，產出版本號自動去除前綴 `v`，並於建置完成後自動建立 **GitHub Draft Release（草稿）** 供維護者檢視後手動發布。
2. **手動觸發（`workflow_dispatch`）**：於 GitHub 儲存庫的 **Actions → 建置雙平台桌面安裝檔 → Run workflow**，可自訂：
   - `version`：安裝檔版本號（預設 `0.1.0`）。
   - `cuda_index_url`：Windows 按需安裝 GPU 套件之預設 PyTorch CUDA wheel 索引網址（預設 `https://download.pytorch.org/whl/cu124`）。
   - `publish_release`：布林開關（預設 `false`）；關閉時僅上傳 Actions Artifacts 供測試，勾選時額外建立 **GitHub Draft Release（草稿）**。
   - `update_draft` 預設關閉。手動重建同版本時，請同時勾選 `publish_release` 與 `update_draft`。沒有草稿時會建立新草稿。單獨勾選 `update_draft` 只產生 Actions Artifacts。

工作流程會**先執行測試閘門（`test`）**（於 `ubuntu-latest` 執行後端 `pytest` 與前端 `npm ci && npm audit && npm test && npm run build`），通過後才並行建置並上傳以下 Artifacts（保留 30 天）：

- Windows：`MeetingSTT-Setup-<version>.exe`
- macOS（Apple Silicon）：`MeetingSTT-<version>-arm64.dmg`

### 維護者發布新版本標準流程（Release SOP）

> **一次性前置檢查**
>
> 於 GitHub 儲存庫 **Settings → Actions → General** 確認已啟用 Actions。工作流程頂層維持唯讀 `contents: read`，僅 `release` 工作宣告 `contents: write` 使用內建 `GITHUB_TOKEN`，無須額外申請 PAT 或設定 Secrets。

1. **同步 `master` 至 GitHub**（僅上架工作流程與最新程式碼，推 `master` 本身**不會**自動觸發打包）：

   ```bash
   git checkout master
   git push origin master
   ```

2. **觸發雙平台打包並建立 Draft Release**（二擇一）：
   - **正式標籤發布（推薦）**：
     ```bash
     git tag -a v0.1.0 -m "Release v0.1.0：雙平台單一安裝檔首次發行"
     git push origin v0.1.0
     ```
   - **網頁手動發布草稿**：於 **Actions → 建置雙平台桌面安裝檔 → Run workflow** 填入 `version` 並勾選 `publish_release`。
3. **檢視草稿並手動發布**：
   - 待 `test` → `build-windows` / `build-macos` → `compliance` → `release` 全數綠燈。
   - 前往 **Releases** 頁面檢視自動建立的 Draft（若版本號含 `-`，如 `v0.1.0-rc.1`，會自動標記為 Pre-release），確認附掛 `.exe`、`.dmg`、`Licenses.zip`、`ThirdParty-Sources.zip` 與 `SHA256SUMS.txt` 後，點擊 **Publish release** 公開給同仁下載。
   - 同版本草稿更新會保留標題、說明、預覽版設定及其他附件，更新目標提交並替換上述五個檔案。舊草稿的說明如未提及兩份授權相關壓縮檔，請在公開前補上。
   - 已公開的正式版與預覽版、同名多份草稿、Git 標籤指向其他提交時，流程都會停止。推送標籤不會更新既有草稿。
   - 更新期間請勿編輯或發布。新檔先以暫存名稱上傳並驗證，切換失敗會嘗試復原。若流程中斷，請先檢查 `ci-…-old-` 備份與 `ci-…-new-` 暫存檔，確認五個附件及校驗碼一致才發布。

### 第三方授權與來源驗收

1. 打包前由 Vite 收集實際用到的網頁模組，另列字型、Tailwind 和圖示。桌面打包時由內附 Python 執行 `packaging/notices.py stage`，產生 `web_dist/licenses` 與各平台的 notices.zip。出現新套件、授權變更或缺少條款時，請確認上游授權原文與適用義務，再更新 `licenses/frontend.json`、`licenses/python.json` 及必要的逐版授權文件。
2. CI 在兩個平台以同一份 SHA256 已鎖定的 FFmpeg 9.1 來源編譯。Windows 使用 MSYS2 UCRT64 的 GCC 與 make，macOS 使用 Xcode Command Line Tools。執行 `bash packaging/build_ffmpeg.sh` 後，ffmpeg 和 ffprobe 位於 `build/media`。啟用內建解碼器與 PCM、AAC 編碼，停用網路輸入、外部自動偵測、裝置擷取與播放器。適用本機會議檔案。更新版本時同步核對來源雜湊、編譯旗標及授權。若另選外部二進位檔，必須另行確認完整對應來源。
3. `compliance` 使用 pip-audit 檢查兩平台的已安裝版本。掃描失敗、有可用修補版本的漏洞會阻止建立草稿。沒有修補版本的漏洞列為警告，發布前請確認影響、記錄處置並檢查上游公告。npm audit 有警告時會中止前端建置。
4. 本機可把 `windows-notices.zip` 與 `macos-notices.zip` 放入同一目錄，於同一版倉庫執行 `python3.12 packaging/notices.py release dist/combined 0.0.2`，目錄與版本請依實際產物代入。程式核對版本、平台及上游來源 SHA256，輸出兩份 ZIP。原始碼附件提供 FFmpeg、Pandoc、pypandoc、pystray、uv、certifi 涵蓋檔案及建置資料。各專案依原始碼內的建置說明重建，Pandoc 參考 `INSTALL.md` 與 `stack.yaml`。對應的 MeetingSTT 來源由同一版本標籤取得。
5. 掛載 DMG、在 Windows 測試環境安裝 EXE，檢查工作台「關於與開源授權」的各項離線連結，核對 `tools.txt`、Python 套件版本、來源包、授權全文、可替換性與 SHA256SUMS.txt。逐版人工審查原生或靜態內嵌依賴，尤其是 Pandoc 的 Haskell 函式庫、uv 的 Rust 相依項、獨立 Python 與 wheel 內的原生函式庫。若缺少應提供的對應程式碼、腳本、版權或授權，保留草稿並補齊。自動掃描不涵蓋所有內嵌程式碼。發布後請讓對應原始碼與安裝檔一起持續可用。

### 方式三：本機手動建置

- **Windows（PowerShell 7，需已安裝 Node.js 24（與 CI 一致）與 Inno Setup 6）**：

  ```powershell
  # 先在 MSYS2 UCRT64 執行 bash packaging/build_ffmpeg.sh
  pwsh -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build_installer.ps1 `
    -Version "0.1.0" `
    -CudaIndexUrl "https://download.pytorch.org/whl/cu124" `
    -OutDir "dist/windows"
  ```

  建置完成後產物位於 `dist/windows/MeetingSTT-Setup-0.1.0.exe`。正式發行時建議額外傳入 `-PythonStandaloneSha256`、`-UvSha256` 與 `-FfmpegSha256` 鎖定外部二進位檔雜湊值。

- **macOS Apple Silicon（需已安裝 Node.js 24（與 CI 一致）與 Xcode Command Line Tools）**：

  ```bash
  (cd web && npm ci)
  bash packaging/macos/build_dmg.sh --version "0.1.0" --out-dir "dist/macos"
  ```

  建置完成後產物位於 `dist/macos/MeetingSTT-0.1.0-arm64.dmg`。若僅欲快速驗證打包結構，可加上 `--smoke --skip-web-build --keep-app`。正式發行時建議額外傳入 `--python-sha256`、`--uv-sha256` 與 `--ffmpeg-sha256` 鎖定外部二進位檔雜湊值；腳本亦會自動偵測並打包動態連結之 `ffmpeg`／`ffprobe` 相依 `.dylib`，並於封裝前執行 ad-hoc 簽署（`codesign --force --deep --sign -`）。

---

## 三、首次安裝與未簽章內部安裝檔放行指引

> **內部發行聲明**
>
> 本專案採開源發行，**不含商業程式碼簽章**（Windows EV Code Signing／Apple Developer Notarization），亦**不含遠端自動更新伺服器**。首次安裝或啟動時出現作業系統安全性提示屬正常現象，請向團隊維護者確認檔案來自官方 GitHub Release後，再依下方步驟放行。

### Windows（Per-User 免 UAC 安裝）

1. 雙擊下載的 `MeetingSTT-Setup-<version>.exe`。本安裝檔預設安裝於 `%LOCALAPPDATA%\Programs\MeetingSTT`，**不會跳出管理員（UAC）密碼視窗**。
2. 若畫面出現 **Microsoft SmartScreen**「Windows 已保護您的電腦」提示：
   - 點擊文字連結 **「其他資訊」**。
   - 再點擊右下角按鈕 **「仍要執行」**。
3. 依精靈指示完成安裝（可勾選建立桌面捷徑）。
4. 精靈最後一步會自動執行 `nvidia-smi` 偵測：
   - 若偵測到 NVIDIA GPU，會自動預勾 **「立即安裝本機 GPU（NVIDIA CUDA）推論套件」**（可視網路與需求取消勾選，日後再由系統匣補裝）。
   - 若無 NVIDIA GPU，預設不勾選，直接完成即可使用雲端模式。
5. 勾選「立即啟動會議語音轉錄工作台」或雙擊捷徑，瀏覽器會自動開啟工作台畫面。

### macOS Apple Silicon（`.dmg` 安裝）

1. 雙擊 `MeetingSTT-<version>-arm64.dmg` 掛載映像檔。
2. 將 **MeetingSTT.app** 拖曳至視窗內的 **Applications（應用程式）** 資料夾，完成後退出映像檔。
3. 首次開啟時，若出現 **Gatekeeper**「無法打開，因為無法驗證開發者」提示：
   - **方式 A（推薦）**：於 Finder「應用程式」資料夾中對 **MeetingSTT.app** 按**右鍵（或 Control＋點擊）→「打開」**，再於對話框點擊 **「打開」**。
   - **方式 B（macOS 15+ 若右鍵仍被攔截）**：前往 **「系統設定」→「隱私權與安全性」**，捲動至下方「安全性」區塊，點擊 MeetingSTT 旁的 **「強制打開」** 並輸入本機密碼確認。
4. 通過首次放行後，應用程式會於右上角選單列出現圖示（不佔用 Dock 與終端機視窗），並自動開啟預設瀏覽器進入工作台。

---

## 四、日常操作與系統匣選單

啟動器背景執行時，不會彈出黑色命令提示字元／終端機視窗，而是常駐於 Windows 系統匣或 macOS 選單列，提供以下**四項功能**：

1. **開啟工作台**：以系統預設瀏覽器重新開啟目前運行中的工作台網址。
2. **查看日誌**：開啟運行期日誌目錄／檔案（`logs/launcher.log` 與 `logs/server.log`），方便快速排查問題或回報錯誤。
3. **安裝／修復本機 GPU 套件**：透過隨附 `uv` 執行按需本機 GPU 套件安裝或修復（詳見下一節）。
4. **結束**：安全關閉背景審閱服務與常駐子程序。

### 單一實例與背景保護機制

- **自動選埠**：啟動器僅綁定本機迴路 `127.0.0.1`，預設優先使用 `8765`；若已被其他程式佔用，會自動依序改用 `8766–8799` 並以正確網址開啟瀏覽器。
- **單一實例鎖與過期回收**：重複雙擊捷徑時，啟動器會檢查 `launcher.lock` 中的行程狀態與 `/health` 端點；若後端健康存活，只會喚起瀏覽器分頁而不重複啟動第二套服務。若前次因電腦當機殘留過期鎖檔，會自動判定並安全回收重建。
- **忙線退出確認**：點擊「結束」前會查詢 `/api/v1/system/status` 的佇列狀態；若仍有 `Recording` 轉錄、融合校正、`Summary` 執行中或停止中任務，會跳出作業系統原生確認視窗。取消則繼續執行，確認後才優雅終止後端並自動卸載常駐 `llama-server`、清理鎖檔。若目前閒置，則直接靜默關閉。

---

## 五、按需安裝本機 GPU 套件

基礎安裝檔不含數 GB 的本機推論框架，使用者可視硬體隨時啟用：

- **Windows（NVIDIA CUDA）**：
  - 可於安裝精靈最後一步直接勾選安裝（精靈依 `nvidia-smi` 偵測結果自動建議預設勾選狀態）。
  - 亦可在日後點擊系統匣 **「安裝／修復本機 GPU 套件」** 補裝或修復。安裝程序會透過隨附 `uv` 下載對應 CUDA 索引（預設 `cu124`）的 PyTorch CUDA wheel 與專案 `cuda` 選用依賴。
- **macOS（Apple Silicon MLX）**：
  - 點擊選單列 **「安裝／修復本機 GPU 套件」**，由隨附 `uv` 自動安裝專案 `mac` 選用依賴（MLX 本機 `Engine` 與說話者辨識）。
- **外部推論服務與模型權重**：
  - 本機大型語言模型推論伺服器（如 CUDA 版 `llama-server`）與所有語音／LLM 模型權重皆維持**按需下載或由既有設定路徑管理**，不會預先封裝進基礎安裝檔。相關設定步驟請參閱 [windows-setup.md](windows-setup.md) 第四節。

安裝完成後，依提示重新啟動背景服務，即可在工作台的 **「系統狀態」** 頁面確認 `Windows · CUDA` 或 `macOS · Apple Silicon` 已就緒。

---

## 六、覆蓋升級（保留 GPU 套件與資料）

升級新版本時，無須先解除安裝舊版：

- **Windows**：直接下載新版 `MeetingSTT-Setup-<version>.exe` 執行覆蓋安裝（固定 `AppId` 確保正確識別為同產品升級）。
- **macOS**：開啟新版 `.dmg`，將 `MeetingSTT.app` 拖曳至「應用程式」並選擇 **「取代」**。

**覆蓋升級行為保證**：

- 只要 Python 主次版本未變（例如同為 `3.12`），啟動／安裝時會依 `runtime_meta.json` 判斷：
  - 若版本相同，直接略過依賴安裝以確保離線快速啟動。
  - 若偵測到新版號，僅會透過隨附 `uv`（`--reinstall-package meeting-pipeline`）**快速同步核心程式碼與純 Python 基礎依賴**。
- 既有的 **4–5 GB GPU 套件環境（`runtime/.venv`）與所有模型快取皆會完整保留**，無需重新下載。
- 啟動器透過 `--base-python-path` 指定建立 `.venv` 用的基礎 Python，後端服務預設一律優先使用 `runtime/.venv`（僅於明確傳入 `--python-path` 時覆寫）。
- 若 Windows 安裝精靈的運行期同步步驟發生異常，精靈會明確跳出警告視窗並指引使用者檢視 `%LOCALAPPDATA%\MeetingSTT\runtime\logs\sync.log`。
- 僅在 `runtime` 尚未建立、`runtime_meta.json` 遺失／毀損或 Python 主次版本變更時，才會重建 `.venv`。

---

## 七、解除安裝與資料保護

- **Windows**：透過「設定 → 應用程式 → 會議語音轉錄工作台 → 解除安裝」移除主程式目錄（`%LOCALAPPDATA%\Programs\MeetingSTT`）。
  - 解除安裝精靈最後會**選填詢問**是否一併清除 `%LOCALAPPDATA%\MeetingSTT\runtime`（約 4–5 GB 的 `.venv` 與 GPU 套件）；預設按鈕為「否」，避免誤刪。
  - **絕不刪除**任何使用者資料目錄（`%USERPROFILE%\.config\meeting-stt`、`%USERPROFILE%\.local\share\meeting-stt`）、`secrets.toml`、詞庫資料庫、聲紋庫與所有會議 `Transcript`／`Summary` 產物。
- **macOS**：將 `/Applications/MeetingSTT.app` 移至垃圾桶即可移除主程式；若需手動釋放套件空間，可自行刪除 `~/Library/Application Support/MeetingSTT/runtime`，同樣不會影響 `~/.config/meeting-stt` 與 `~/.local/share/meeting-stt` 下的任何資料與金鑰。

---

## 八、隱私與資安說明

- **僅限本機存取**：桌面啟動器預設強制僅監聽本機迴路 `127.0.0.1`，不對區域網路或外網暴露服務埠。
- **隱私開關沿用 ADR-0002**：完全沿用既有 `privacy = "local-only"`／`"allow-cloud"` 設定與可插拔 `Provider` 機制；使用者可明確控管是否允許呼叫雲端 ASR 或雲端 LLM `Provider`。
- **金鑰隔離保存**：所有 API 金鑰僅存放於使用者家目錄的獨立 `~/.config/meeting-stt/secrets.toml`（或由環境變數提供），絕不打包進安裝檔、主程式目錄或 CI 產物。
- **機密不入版控**：`Recording` 與產出的 `Transcript`／`Summary` 皆保留在使用者本機資料目錄。

---

## 九、常見問題排查

1. **啟動後瀏覽器未開啟或畫面顯示異常**
   - 點擊系統匣 **「查看日誌」**（或手動開啟 `runtime/logs/launcher.log` 與 `runtime/logs/server.log`），檢查最後的錯誤訊息。
   - 確認先前是否殘留異常行程佔用資源；重新結束後再雙擊捷徑即可回收過期鎖檔。
2. **預設連接埠 `8765` 被其他程式佔用**
   - 啟動器會自動順延嘗試 `8766–8799`，無需手動關閉其他軟體。若欲直接開啟工作台網址，請透過系統匣點擊 **「開啟工作台」**。
   - 若 `8765–8799` 全部被佔用，請於日誌確認並釋放其中一個本機埠。
3. **Windows 安裝精靈未自動勾選「安裝本機 GPU 套件」（`nvidia-smi` 未偵測）**
   - 代表目前系統 `PATH` 找不到 `nvidia-smi` 或尚未安裝 NVIDIA 顯示卡驅動程式。
   - 請先安裝／更新 NVIDIA 官方驅動，於 PowerShell 執行 `nvidia-smi` 確認正常顯示顯卡資訊後，再從系統匣點擊 **「安裝／修復本機 GPU 套件」** 補裝。
4. **純雲端模式下需要安裝 PyTorch 或 CUDA 嗎？**
   - **不需要**。請在工作台設定中將轉錄 `Engine` 設為雲端設定檔（`asr:*`）、說話者辨識設為 `none`，基礎安裝檔即可直接運作。

---

## 十、相關文件

- [Windows（原生與 WSL2）及 NVIDIA CUDA 安裝與驗收指南](windows-setup.md)（進階手動部署、WSL2、`llama-server` 與端對端驗收清單）
- [單一執行安裝應用程式規格](../../.scratch/single-installer-app/spec.md)
