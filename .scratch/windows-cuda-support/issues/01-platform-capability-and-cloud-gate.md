# 01: 統一跨平台能力偵測、系統狀態契約與純雲端無 GPU 轉錄放行

**What to build:** 讓在原生 Windows、WSL2／Linux 或 macOS 上使用 `meeting serve` 網頁工作台的使用者，能由統一的平台能力偵測正確判別目前作業系統與加速器（`mac`／`cuda`／`cpu`），在純雲端組合（全數選用雲端 ASR `Engine` 且關閉說話者辨識）或具備 NVIDIA CUDA 套件時直接上傳 `Recording` 與從錄音重跑，並在系統狀態頁、重跑對話框與 ASR 設定頁看到正確的跨平台徽章、實體記憶體與內建 `Engine` 說明，同時 100% 維持既有 macOS API 欄位與行為向後相容。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 新增獨立的平台能力模組（頂層不匯入重型機器學習套件），集中提供加速器偵測（`mac`／`cuda`／`cpu`）、`runtime_label` 產生、按需轉錄環境檢查、跨平台實體記憶體查詢（優先 `psutil`，Windows 退回標準庫 `GlobalMemoryStatusEx`，macOS／Linux 保留原有退回），以及依加速器對應本機 `Engine` 執行期模組與模型快取識別碼。
- [x] 純雲端轉錄組合（所有選用 `Engine` 皆為 `asr:*` 且說話者辨識為 `none`）於任何作業系統（包含無 GPU 的原生 Windows）均通過環境檢查，允許上傳 `Recording` 與從錄音重跑。
- [x] CUDA 平台選用本機 `Engine`（`cohere`、`breeze`、`qwen3`）與本機說話者辨識（`nemotron3`、`pyannote-community-1`）時改檢查對應 CUDA 套件；若於非 macOS 誤選僅支援 Mac MLX 的 `whisper` 或於無 GPU 平台選用本機元件，錄音與重跑端點回傳 HTTP 503 與清楚的平台中性繁體中文說明。
- [x] 系統狀態端點的 `PlatformStatus` 保留既有 `is_macos`、`mac_extras_ok`、`missing` 欄位，並新增 `os_platform`、`accelerator`、`local_asr_ready`；ASR 設定端點的內建本機 `Engine` 能力中繼資料依實際加速器反映 `supports_word_timestamps`。
- [x] 同步重新產生靜態 OpenAPI 契約與前端 TypeScript 型別，且契約同步測試通過。
- [x] 前端系統狀態頁依 `os_platform`／`accelerator`／`local_asr_ready` 顯示對應平台徽章（如 `Windows · CUDA`、`Linux · CUDA`、`macOS · Apple Silicon`、`Windows · 純雲端`）；重跑對話框改依 `local_asr_ready`（缺席退回 `is_macos && mac_extras_ok`）啟用「從錄音完整重跑」並更新平台中性停用說明；ASR 設定頁內建引擎副標題不再寫死 Apple Silicon MLX。
- [x] 新增後端與前端自動化測試，透過平台能力接縫覆蓋 `darwin/mac`、`win32/cuda`、`linux/cuda`、`win32/cpu` 與純雲端情境，既有全部測試零退化。

## Comments

- 已實作並合併至 `integration/windows-cuda-support`：commit `bfc3108`（merge `7630af8`）。
- 雙軸 Code Review 補強（`_MAC_ENGINE_RUNTIME_MODULES` 補列 `whisper`、Windows `ctypes.WinDLL` 宣告 `argtypes`/`restype`、明確區分 `cpu` 分支）已於 commit `480c11e`（merge `fa4112e`）修復。
