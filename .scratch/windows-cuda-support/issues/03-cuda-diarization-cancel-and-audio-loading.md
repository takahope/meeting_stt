# 03: CUDA 說話者辨識可取消子程序與 Windows 音訊波形載入相容

**What to build:** 讓在 Windows／WSL2 上使用 CUDA 說話者辨識（`nemotron3` 或 `pyannote-community-1`）的使用者，在網頁點擊停止處理或 CLI 按下 `Ctrl+C` 後能於 2 秒內真正終止說話者辨識子程序並釋放 GPU 顯存；同時讓 `pyannote-community-1` 在原生 Windows 缺少額外解碼外掛時仍能以 `soundfile` 穩定載入 WAV 波形並產出 `Speaker Turn` 與聲紋向量。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 一般化說話者辨識子程序執行輔助與子程序工作程序，同時支援 `mac` 與 `cuda` 路徑的 `nemotron3` 與 `pyannote-community-1`（並保留既有 Mac 子程序函式別名以維持既有測試相容）。
- [x] 平台中性說話者辨識後端在非 Mac CUDA 路徑且傳入取消權杖時，同樣透過子程序執行；觸發取消後於 2 秒內終止子程序並拋出取消例外，不殘留背景程序或佔用 GPU 顯存。
- [x] `pyannote-community-1` 的 Mac 與 CUDA 後端於呼叫推論管線前，優先以 `soundfile` 讀取 WAV 為波形張量字典傳入（若讀取退化則回退直接傳遞路徑），正確產出 `Speaker Turn` 與原生聲紋向量。
- [x] 新增自動化測試覆蓋 CUDA 說話者辨識子程序執行、取消即時終止、以及 `soundfile` 波形字典載入與退回路徑。

## Comments

- 已實作並合併至 `integration/windows-cuda-support`：commit `223bcb6`（merge `a4e01ef`）。
- 雙軸 Code Review 補強（`_load_pyannote_audio_input` 退回直接傳遞路徑時加入 `WARNING` 日誌）已於 commit `480c11e`（merge `fa4112e`）修復。
