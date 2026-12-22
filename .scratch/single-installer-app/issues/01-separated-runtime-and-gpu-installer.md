# 01: 分離式運行期管理與按需本機 GPU（CUDA／MLX）套件安裝器

**What to build:** 讓桌面應用程式將主程式目錄、隔離運行期虛擬環境（`runtime`）與使用者資料目錄三層徹底分離，首次啟動自動以隨附 `uv` 與獨立 Python 建置基礎雲端環境，覆蓋升級新版主程式時保留既有的 4–5 GB GPU 套件與模型快取僅快速同步核心套件，並讓 Windows／Linux NVIDIA GPU 與 macOS Apple Silicon 使用者能一鍵按需安裝本機 GPU 推論套件。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] 新增獨立的運行期管理模組，依作業系統解析分離式 `runtime` 虛擬環境目錄（Windows 位於 `LOCALAPPDATA`、macOS 位於 `Application Support`），並維持使用者資料目錄完全獨立不受異動。
- [ ] 首次初始化或偵測到 Python 主次版本異動時，透過隨附 `uv` 與隨附獨立 Python 建立隔離 `.venv`、寫入版本與 Python 主次版本標記檔，並安裝專案本體與基礎雲端依賴（含 Web 服務、雲端 ASR、DOCX 與桌面啟動器套件）。
- [ ] 覆蓋升級新版主程式且 Python 主次版本未變時，保留既有的隔離 `.venv`（不移除已安裝的 PyTorch CUDA／MLX 套件），僅快速同步主程式與核心純 Python 依賴並更新版本標記。
- [ ] 提供跨平台按需本機 GPU 套件安裝器（支援從安裝精靈與系統匣兩處呼叫）：Windows／Linux 偵測 NVIDIA GPU（如 `nvidia-smi`）後以隨附 `uv` 安裝可設定 CUDA 索引之 PyTorch CUDA wheel 與專案 `cuda` 選用依賴；macOS Apple Silicon 透過 `uv` 安裝專案 `mac` 選用依賴；偵測失敗或安裝失敗時回傳清楚繁體中文錯誤訊息。
- [ ] 新增臨時目錄自動化測試，覆蓋首次建立、同 Python 主次版本升級保留既有套件、Python 主次版本異動重建 `.venv`、以及 Windows CUDA／macOS MLX 按需安裝指令組裝與錯誤回報。
