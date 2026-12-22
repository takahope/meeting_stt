# 02: CUDA 單卡顯存排程、低顯存檔位與多引擎序列保護

**What to build:** 讓配備單張 NVIDIA GPU（含 8–10 GiB 消費級顯卡）的 Windows／WSL2 使用者，在同時使用常駐 `llama-server` 與多引擎本機 CUDA `Ensemble` 時，能自動釋放顯存、依序執行本機 CUDA `Engine` 並套用適當批次大小，穩定完成完整轉錄、融合校正與 `Summary` 不發生 CUDA OOM。

**Blocked by:** 01 (統一跨平台能力偵測、系統狀態契約與純雲端無 GPU 轉錄放行)

**Status:** resolved

- [x] CUDA GPU 規格偵測新增 `vram_gb <= 10.0` 低顯存檔位（`cohere` 批次 1、`breeze` 批次 2、`qwen3` 批次 2），既有 `<= 16.5`、`<= 28.0`、`> 28.0` 與 CPU 退化檔位維持不變。
- [x] 共用轉錄協調入口依平台能力模組動態寫入 `runtime_label`（不再寫死 `"mlx (mac)"`；macOS 仍維持 `"mlx (mac)"`，CUDA 寫入 `"cuda (<platform>)"`）。
- [x] 於 CUDA 平台執行包含 2 個以上本機 CUDA `Engine` 的 `Ensemble` 時，自動將本機轉錄併發度收斂為 `1`（逐一載入、轉錄並釋放 VRAM）並記錄清楚日誌；全雲端 `Ensemble` 與 macOS 環境維持原指定併發度。
- [x] 審閱 API 於啟動錄音前置轉錄前，若目前加速器為 `cuda` 且本次任務包含任何本機 `Engine` 或本機說話者辨識（非 `none`），自動呼叫常駐 `llama-server` 管理員的全部關閉方法以釋放 VRAM（後續進入融合校正或 `Summary` 時再自動懶啟動）；若本次為純雲端轉錄（全 `asr:*` 且 `diarization = none`），則保留常駐 `llama-server` 不卸載。
- [x] 新增自動化測試驗證 8–10 GiB 顯卡檔位、`runtime_label` 動態標示、CUDA 多本機引擎序列收斂、全雲端不收斂，以及 CUDA 本機轉錄卸載常駐 `llama-server`／純雲端不卸載的行為。

## Comments

- 已實作並合併至 `integration/windows-cuda-support`：commit `b8d5291`（merge `d3b545c`）。
- 雙軸 Code Review 補強（移除 CLI `meeting transcribe` 硬編碼 `runtime_label="mlx (mac)"`、複用 `is_pure_cloud_selection`、更新過時 docstring）已於 commit `480c11e`（merge `fa4112e`）修復。
