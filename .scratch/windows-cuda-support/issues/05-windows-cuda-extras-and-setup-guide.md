# 05: Windows／CUDA 選用依賴封裝與原生 Windows／WSL2 安裝指南

**What to build:** 讓在原生 Windows 或 WSL2 初次部署本系統的使用者，能直接透過標準選用依賴群組完成安裝，並依照一份完整的繁體中文手冊完成 NVIDIA GPU（CUDA）本機模式、WSL2 GPU 模式或無 GPU 純雲端模式的環境建置與端對端驗收。

**Blocked by:** 01 (統一跨平台能力偵測、系統狀態契約與純雲端無 GPU 轉錄放行), 02 (CUDA 單卡顯存排程、低顯存檔位與多引擎序列保護), 03 (CUDA 說話者辨識可取消子程序與 Windows 音訊波形載入相容), 04 (原生 Windows 網路傳輸、子程序編碼、執行檔解析、SQLite 路徑與舊入口保護)

**Status:** resolved

- [x] 專案套件設定新增 `cuda` 選用依賴群組（含 `transformers`、`accelerate`、`soundfile`、`pyannote.audio`、`onnxruntime`、`kaldi-native-fbank`、`huggingface_hub`、`psutil`，並於註解說明 PyTorch CUDA wheel 依本機 CUDA 版本另由官方索引安裝）與 `win-cloud` 選用依賴群組（含 Web 服務、雲端 ASR、DOCX 匯出與 `psutil`），既有 `mac`／`colab`／`serve`／`dev` 群組不受影響。
- [x] 新增繁體中文 Windows／WSL2 安裝與驗收指南文件，完整涵蓋三條路線（原生 Windows 11/10 NVIDIA GPU、WSL2 Ubuntu NVIDIA GPU、無 GPU 純雲端）、Python 3.12 與 FFmpeg 安裝、`llama-server.exe`（CUDA 版）與模型設定、`secrets.toml` 家目錄權限與環境變數安全建議、以及兩條端對端實機驗收清單。
- [x] 確認專案可正常解析套件中繼資料且全量後端與前端測試維持 100% 通過。

## Comments

- 已實作並合併至 `integration/windows-cuda-support`：commit `8f23a8b`（merge `523b064`）。
- 雙軸 Code Review 補強（`cuda` extra 的 `pyannote.audio` 對齊為 `>=4.2.0`、文件釐清 `nemotron3` 無需 `HF_TOKEN`）已於 commit `480c11e`（merge `fa4112e`）修復。
