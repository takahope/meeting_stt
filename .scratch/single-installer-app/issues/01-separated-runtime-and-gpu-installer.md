# 01: 分離式運行期管理與按需本機 GPU（CUDA／MLX）套件安裝器

**What to build:** 讓桌面應用程式將主程式目錄、隔離運行期虛擬環境（`runtime`）與使用者資料目錄三層徹底分離，首次啟動自動以隨附 `uv` 與獨立 Python 建置基礎雲端環境，覆蓋升級新版主程式時保留既有的 4–5 GB GPU 套件與模型快取僅快速同步核心套件，並讓 Windows／Linux NVIDIA GPU 與 macOS Apple Silicon 使用者能一鍵按需安裝本機 GPU 推論套件。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 新增獨立的運行期管理模組，依作業系統解析分離式 `runtime` 虛擬環境目錄（Windows 位於 `LOCALAPPDATA`、macOS 位於 `Application Support`），並維持使用者資料目錄完全獨立不受異動。
- [x] 首次初始化或偵測到 Python 主次版本異動時，透過隨附 `uv` 與隨附獨立 Python 建立隔離 `.venv`、寫入版本與 Python 主次版本標記檔，並安裝專案本體與基礎雲端依賴（含 Web 服務、雲端 ASR、DOCX 與桌面啟動器套件）。
- [x] 覆蓋升級新版主程式且 Python 主次版本未變時，保留既有的隔離 `.venv`（不移除已安裝的 PyTorch CUDA／MLX 套件），僅快速同步主程式與核心純 Python 依賴並更新版本標記。
- [x] 提供跨平台按需本機 GPU 套件安裝器（支援從安裝精靈與系統匣兩處呼叫）：Windows／Linux 偵測 NVIDIA GPU（如 `nvidia-smi`）後以隨附 `uv` 安裝可設定 CUDA 索引之 PyTorch CUDA wheel 與專案 `cuda` 選用依賴；macOS Apple Silicon 透過 `uv` 安裝專案 `mac` 選用依賴；偵測失敗或安裝失敗時回傳清楚繁體中文錯誤訊息。
- [x] 新增臨時目錄自動化測試，覆蓋首次建立、同 Python 主次版本升級保留既有套件、Python 主次版本異動重建 `.venv`、以及 Windows CUDA／macOS MLX 按需安裝指令組裝與錯誤回報。

## Comments

- 已於分支 `ticket/installer-01-runtime` 實作（提交 `204a908`）並合併至 `integration/single-installer-app`（合併提交 `90c1201`）。
- 雙軸審查修復（提交 `66d28eb`，合併提交 `05000f1`）：補上同版本快速跳過 `uv pip install`（`skipped=True`）、跨版本 `--reinstall-package meeting-pipeline`、`install_gpu()` 於 metadata 遺失／毀損時主動探測 `.venv` Python 主次版本、`cuda_index_url` 協定驗證、原子暫存檔寫入、Windows 唯讀檔與 symlink 清理重試，以及 CLI 串流輸出寫入 `sync.log`／`gpu_install.log`。
