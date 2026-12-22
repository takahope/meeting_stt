# Windows（原生與 WSL2）及 NVIDIA CUDA 跨平台支援 Spec

Status: ready-for-agent

## Problem Statement

目前本系統雖然已內建 CUDA 版本的本機 ASR `Engine`、CUDA 版本的說話者辨識後端、跨平台 ONNX 聲紋抽取，以及雲端 ASR `Engine` 與雲端／本機 `Provider`，但整體仍受限於 macOS Apple Silicon 專屬假設，導致使用者在配備 NVIDIA GPU 的 Windows（原生 Windows 或 WSL2）環境上無法正常運作：

1. **平台硬性守門阻斷所有錄音與重跑**：審閱 API 的環境檢查將非 macOS 平台一律判為不可用並回傳 HTTP 503，連完全不依賴本機 GPU 的純雲端轉錄組合（雲端 ASR `Engine` 加上關閉說話者辨識）與具備 NVIDIA CUDA 的環境都會被拒絕；前端重跑對話框與系統狀態頁亦因非 macOS 而停用從 `Recording` 重跑並顯示錯誤警示。
2. **單卡 NVIDIA GPU 顯存（VRAM）容易碰撞 OOM**：在 Windows 單卡環境下，常駐 `llama-server` 佔用顯存時若新任務啟動本機 CUDA 轉錄或說話者辨識，或同時開啟多個本機 CUDA `Engine` 子程序，皆容易直接觸發顯存不足；且 8–10 GiB 消費級顯卡缺乏低顯存批次保護。
3. **CUDA 說話者辨識無法在 2 秒內真停止**：目前僅 macOS 路徑在帶有取消權杖時走獨立子程序，CUDA 路徑的說話者辨識仍於主程序執行，無法於手動停止時即時終止推論並釋放 GPU 顯存。
4. **原生 Windows 系統相容缺口**：非阻塞 TCP 連線在 Winsock 下若未監聽 `exceptional` 集合會導致連線拒絕時空等至逾時；繁體中文 Windows 預設 `cp950` 編碼會造成 FFmpeg 與 CLI `Provider` 子程序輸出解碼失敗；`.cmd`／`.bat`／`.exe` 執行檔解析、實體記憶體監控、Windows 磁碟機 SQLite URL、以及 `pyannote` 音訊載入皆缺少原生 Windows 驗證與保護。
5. **缺少 Windows／CUDA 安裝依賴與指南**：專案選用依賴僅針對 macOS MLX 與 Colab 設計，使用者缺乏對應原生 Windows 與 WSL2 的安裝 extras 與操作手冊。

## Solution

建立統一的跨平台能力抽象與原生 Windows／CUDA 相容層，使同一套 `meeting` CLI 與 `meeting serve` 網頁工作台能同時在 **macOS Apple Silicon**、**原生 Windows（NVIDIA CUDA 本機與純雲端）** 及 **WSL2／Linux CUDA** 穩定運行，且維持既有 macOS 行為 100% 向後相容：

1. **統一平台能力偵測與按需門檻**：將散落各處的作業系統、加速器（`mac`／`cuda`／`cpu`）、執行期套件與系統記憶體偵測收斂至單一平台能力模組。純雲端組合（全數選用雲端 ASR `Engine` 且關閉說話者辨識）在任何作業系統（含無 GPU 的 Windows）一律放行；僅在選用本機 `Engine` 或本機說話者辨識時檢查對應平台的必要套件與硬體能力，並同步擴充系統狀態 API 與前端跨平台介面顯示。
2. **CUDA 單卡顯存排程與低顯存保護**：在 CUDA 平台執行任何本機 GPU 轉錄或說話者辨識前，自動先卸載常駐 `llama-server` 釋放顯存（純雲端轉錄時不卸載）；當 CUDA 平台選用多個本機 `Engine` 時自動收斂為序列執行（雲端 `Engine` 不受限）；並於 GPU 規格設定補齊 `≤ 10.0 GiB` 低顯存批次檔位。
3. **CUDA 說話者辨識真停止與相容強化**：將說話者辨識子程序工作程序一般化，讓 CUDA 路徑的 `nemotron3` 與 `pyannote-community-1` 帶有取消權杖時同樣於子程序執行，手動停止可即時終止程序並釋放 GPU 顯存；同時補強 `pyannote` 於 Windows 的音訊波形載入相容性。
4. **原生 Windows 傳輸、編碼、路徑與執行檔相容**：修補可中止 HTTP 傳輸的 Winsock `select` 例外集合與錯誤碼；子程序顯式指定 UTF-8 編碼與容錯替代；外部執行檔（CLI `Provider` 與 `llama-server`）啟動前解析完整路徑以相容 `.exe`／`.cmd`；維持跨平台一致的使用者目錄路徑結構並相容 Windows 磁碟機 SQLite URL；系統記憶體監控同時支援 `psutil` 與 Windows 原生 API 退回。
5. **跨平台依賴與安裝手冊**：新增 CUDA 與純雲端專用選用依賴群組，保留舊單引擎相容腳本為 macOS 專用並於非 macOS 給出清楚引導，並提供涵蓋原生 Windows NVIDIA GPU、WSL2 Ubuntu GPU 與純雲端三條路線的繁體中文安裝手冊。

## User Stories

1. 身為在無 GPU 的原生 Windows 電腦上使用雲端 ASR `Engine` 與雲端 `Provider` 的使用者，我想要在不安裝 PyTorch 或任何本機推論套件的情況下直接上傳 `Recording` 並完成轉錄、融合校正與 `Summary`，以便一般辦公電腦也能執行完整流程。
2. 身為在配備 NVIDIA GPU 的原生 Windows 電腦上處理機密會議的使用者，我想要在 `local-only` 模式下使用本機 CUDA `Engine`（`cohere`、`breeze`、`qwen3`）、本機 CUDA 說話者辨識（`nemotron3` 或 `pyannote-community-1`）、ONNX 聲紋比對與本機 `llama-server` 完成全地端 `Transcript` 與 `Summary`，以便機密 `Recording` 完全不離機。
3. 身為在原生 Windows 或 WSL2 上同時配置常駐 `llama-server` 與本機 CUDA 轉錄的使用者，我想要系統在開始本機 CUDA 說話者辨識或 `Engine` 轉錄前自動先卸載常駐 `llama-server` 釋放顯存，並在轉錄完成進入融合校正或 `Summary` 時自動重新載入，以便單張 NVIDIA GPU 不會發生顯存不足當機。
4. 身為在原生 Windows 或 WSL2 上已預熱常駐 `llama-server`、但本次任務全數使用雲端 ASR `Engine` 且關閉說話者辨識的使用者，我想要系統不要卸載常駐 `llama-server`，以便轉錄完成後能立即進行本機融合校正與 `Summary` 而免去重新載入等待。
5. 身為在 CUDA 平台選用多引擎 `Ensemble`（例如同時啟用 `cohere`、`breeze`、`qwen3`）的使用者，我想要系統自動將多個本機 CUDA `Engine` 依序載入、轉錄並釋放顯存，以便單卡環境不會因為並行載入多個模型而顯存爆掉。
6. 身為在 CUDA 平台使用多個雲端 ASR `Engine` 的使用者，我想要雲端 `Engine` 仍保留既有並行轉錄能力，不受本機 CUDA 序列限制影響，以便縮短總轉錄耗時。
7. 身為使用 8 GB 消費級 NVIDIA 顯卡（VRAM ≤ 10 GiB）的 Windows 使用者，我想要 CUDA `Engine` 自動採用保守的低顯存批次大小（`cohere` 1、`breeze` 2、`qwen3` 2），以便在有限顯存下仍能穩定完成轉錄。
8. 身為在 Windows 或 WSL2 執行本機 CUDA 說話者辨識的使用者，我想要在網頁按下停止處理或 CLI 按下 `Ctrl+C` 時於 2 秒內真正終止說話者辨識子程序並釋放 GPU 顯存，以便不卡死共用佇列與顯卡資源。
9. 身為在 Windows 使用 `pyannote-community-1` 進行說話者辨識的使用者，我想要系統以跨平台穩定的方式讀取 WAV 音訊波形，即使缺少額外編解碼外掛也不會載入失敗，並正確產出 `Speaker Turn` 與聲紋向量。
10. 身為在原生 Windows 連不上遠端雲端 `Provider`（例如連線遭拒）的使用者，我想要系統立刻偵測到連線失敗並進入重試或錯誤回報，而不是因為 Winsock 非阻塞 `select` 差異而白等到 60 或 180 秒逾時。
11. 身為在繁體中文 Windows（預設 `cp950` 編碼）執行 FFmpeg 轉檔或 CLI `Provider`（`agy`、`claude`、`codex`）的使用者，我想要子程序輸出穩定以 UTF-8 解碼不拋出編碼例外，且系統能自動找到 `.exe` 或 `.cmd` 執行檔，以便中文錯誤訊息與 `Summary` 產出不亂碼也不中斷。
12. 身為在原生 Windows 啟動常駐或單次 `llama-server` 的使用者，我想要系統自動解析系統 `PATH` 中的 `llama-server.exe`，並在系統狀態頁透過 `psutil` 正確回報記憶體使用量（未安裝 `psutil` 時安全回傳未知而非呼叫失敗的 Unix 指令）。
13. 身為在原生 Windows 開啟系統狀態頁的使用者，我想要畫面正確顯示實際平台與加速器標籤（例如「Windows · CUDA · 已安裝」、「Linux · CUDA · 已安裝」或「Windows · 純雲端模式」）以及正確的實體記憶體用量，而不是誤顯示為「非 macOS · 缺少套件」。
14. 身為在 Windows CUDA 或純雲端環境下檢視已完成 `Recording` 任務詳情的使用者，我想要重跑對話框中的「從錄音完整重跑」選項依實際平台轉錄就緒狀態啟用，而不是因非 macOS 被強制停用。
15. 身為在 Windows 或 Linux CUDA 檢視 ASR 設定頁的使用者，我想要內建本機 `Engine` 卡片顯示與當前加速器相符的說明文字與能力中繼資料（例如 CUDA 環境反映實際執行環境，而非一律顯示 Apple Silicon MLX）。
16. 身為在無 GPU 的 Windows 機器上不小心選用本機 `Engine`（或於 CUDA 環境誤選僅支援 Mac MLX 的 `whisper`）的使用者，我想要在建立或重跑任務時收到清楚的繁體中文錯誤說明，告知缺少的套件或建議改用支援的 CUDA／雲端 `Engine`。
17. 身為在 Mac、WSL2 與原生 Windows 之間切換或對照設定的使用者，我想要設定檔、金鑰檔與本機任務資料庫維持一致的家目錄路徑結構（使用者目錄下的 `.config/meeting-stt` 與 `.local/share/meeting-stt`），且系統能正確解析 Windows 磁碟機格式的 SQLite 連線字串。
18. 身為在原生 Windows 使用 `secrets.toml` 儲存 API 金鑰的使用者，我想要金鑰讀寫流程不因呼叫 Unix 權限函式而報錯，也不因呼叫外部系統權限工具而受作業系統語系影響，並於安裝手冊獲得清楚的權限與環境變數安全建議。
19. 身為在 Windows 誤執行舊版單引擎相容入口腳本的使用者，我想要程式一開始就明確提示該舊腳本僅供 macOS MLX 使用並引導改用 `meeting` CLI 或 `meeting serve`，以便不會看到晦澀的套件匯入錯誤。
20. 身為在原生 Windows 或 WSL2 初次部署本系統的使用者，我想要透過標準的選用依賴群組與一份完整的繁體中文安裝手冊，照步驟安裝 FFmpeg、PyTorch CUDA、本專案套件與選用的 `llama-server`，快速完成環境建置並驗證。
21. 身為既有 macOS Apple Silicon 使用者與 API 消費者，我想要升級後所有既有的 MLX 轉錄、MPS 說話者辨識、API 欄位（`is_macos`、`mac_extras_ok`、`missing`）與既有自動化測試維持 100% 相容不退化。

## Implementation Decisions

### 1. 單一平台能力模組與自動偵測邊界
- 新增獨立的平台能力模組，統一封裝以下五項能力，且模組頂層絕不匯入任何重型機器學習套件：
  - **加速器偵測**：`darwin` 且 `arm64` 判定為 `mac`；否則於延遲匯入 `torch` 且 `torch.cuda.is_available()` 為真時判定為 `cuda`；其餘判定為 `cpu`。
  - **執行環境標籤**：依加速器與作業系統產生寫入 `raw_asr.json` 的 `runtime_label`（`mac` 維持 `"mlx (mac)"`；`cuda` 回傳 `"cuda (win32)"` 或 `"cuda (linux)"`；`cpu` 回傳 `"cpu (<platform>)"`）。
  - **按需轉錄環境檢查**：將選用 `Engine` 區分為雲端設定檔（`asr:*`）與本機 `Engine`。若完全無本機 `Engine` 且說話者辨識為 `none`，於任何作業系統皆回傳就緒。選用本機元件時：
    - `mac` 路徑維持既有 MLX／`torch`／`transformers`／`pyannote.audio` 檢查規則。
    - `cuda` 路徑對 `cohere`／`breeze`／`qwen3` 檢查 `torch`、`transformers`、`accelerate`、`soundfile`；對 `nemotron3` 檢查 `torch`、`torchaudio`、`transformers`；對 `pyannote-community-1` 檢查 `torch`、`torchaudio`、`pyannote.audio`。若選用僅支援 Mac MLX 的 `whisper`，回傳明確缺少說明。
    - `cpu` 路徑若選用任何本機 `Engine` 或本機說話者辨識，回傳未就緒並建議具備 Apple Silicon／NVIDIA CUDA 或改用雲端 ASR 並關閉說話者辨識。
  - **跨平台系統記憶體查詢**：優先使用 `psutil`；原生 Windows 未安裝 `psutil` 時，透過標準庫 `ctypes` 呼叫 `kernel32.GlobalMemoryStatusEx` 取得實體總記憶體與已用記憶體；macOS 與 Linux 保留既有 `os.sysconf` 與 `vm_stat` 退回。
  - **依加速器對應執行期檢查資訊**：提供系統狀態端點查詢各本機 `Engine` 在 `mac` 與 `cuda` 下各自對應的匯入檢查模組與 HuggingFace 快取模型識別碼。

### 2. CUDA 顯存排程、低顯存保護與單卡多引擎序列收斂
- **常駐 `llama-server` 自動卸載（Q1）**：因錄音建單、匯入、重跑與單獨補產 `Summary` 共用單一 FIFO 背景佇列，在審閱 API 啟動錄音前置轉錄前，若目前加速器為 `cuda` 且本次任務包含任何本機 `Engine` 或本機說話者辨識（非 `none`），自動呼叫常駐 `llama-server` 管理員的全部關閉方法以釋放 VRAM；後續進入融合校正或 `Summary` 階段時由常駐管理員自動懶啟動。若本次為純雲端轉錄（全為 `asr:*` 且 `diarization = none`），則不卸載。
- **本機 CUDA 多引擎序列執行（Q2）**：在共用轉錄協調入口偵測目前為 CUDA 且本次 `Ensemble` 包含 2 個以上本機 CUDA `Engine` 時，將轉錄併發度收斂為 `1`（依序載入、轉錄、釋放 VRAM），避免單卡並行 OOM；全為雲端 `Engine` 或 macOS 環境則保留原指定併發度。
- **低顯存 GPU 規格檔位（Q2）**：在 CUDA GPU 規格偵測新增 `vram_gb <= 10.0` 檔位（`cohere_bs = 1`、`breeze_bs = 2`、`qwen_bs = 2`），既有 `<= 16.5`、`<= 28.0` 與 `> 28.0` 檔位維持不變。

### 3. CUDA 說話者辨識可取消子程序與音訊載入相容
- 一般化說話者辨識子程序執行函式與子程序工作程序，同時支援 `mac` 與 `cuda` 路徑的 `nemotron3` 與 `pyannote-community-1`（並保留原有 Mac 子程序函式名稱別名以維持既有測試相容）。
- 平台中性說話者辨識後端在 CUDA 路徑且帶有取消權杖時，同樣透過子程序執行並在取消時終止行程、迅速釋放 GPU 顯存。
- `pyannote` 說話者辨識後端於讀取 WAV 檔時優先以 `soundfile` 載入並轉為波形張量字典傳入（失敗時再退回直接傳遞路徑），避免 Windows 環境因缺少額外音訊解碼後端而載入失敗。

### 4. 原生 Windows 網路、子程序、編碼、執行檔與路徑相容
- **可中止 TCP 連線（Winsock 相容）**：非阻塞 `connect_ex` 的進行中錯誤集合補納 `WSAEWOULDBLOCK` 與 `WSAEINPROGRESS`（以 `getattr` 安全取得）；`select.select` 同時監聽 `writable` 與 `exceptional` 集合，任一就緒即透過 `SO_ERROR` 讀取實際連線結果，確保 Windows 連線拒絕即時失敗不卡逾時。
- **子程序 UTF-8 編碼**：FFmpeg 轉檔與 CLI `Provider` 子程序呼叫顯式傳入 `encoding="utf-8", errors="replace"`，避免中文 Windows 預設系統編碼造成解碼例外。
- **Windows 執行檔解析**：CLI `Provider` 與本機 `llama-server`（單次與常駐）啟動前以 `shutil.which` 解析主執行檔路徑，讓 Windows `PATH` 中的 `.exe`／`.cmd`／`.bat` 不需 `shell=True` 即可啟動；常駐 `llama-server` 記憶體統計於 Windows 未安裝 `psutil` 時直接回傳 `None`，不呼叫 `ps`。
- **設定、金鑰與 SQLite 路徑（Q3、Q6）**：維持跨平台一致的家目錄路徑（`~/.config/meeting-stt` 與 `~/.local/share/meeting-stt`）；金鑰檔權限維持安全呼叫 `os.chmod`，不呼叫外部 `icacls`；本機資料庫開啟函式解析 `sqlite:///` URL 時正確處理 Windows 磁碟機路徑（包含誤寫四斜線的前導斜線正規化）。
- **舊版相容入口（Q4）**：舊單引擎腳本維持 macOS MLX 專用；於非 macOS 啟動時於執行前即印出繁體中文引導訊息並回傳非零結束碼，引導改用 `meeting` CLI 或 `meeting serve`。

### 5. 審閱 API 契約、OpenAPI 同步與前端介面更新
- **系統狀態平台契約（Q5）**：`PlatformStatus` 保留既有 `is_macos`、`mac_extras_ok`、`missing` 欄位（100% 向後相容，其中 `mac_extras_ok` 對應當前配置是否就緒），並新增：
  - `os_platform: str`（作業系統識別，如 `darwin`、`win32`、`linux`）
  - `accelerator: str`（加速器識別：`mac`、`cuda`、`cpu`）
  - `local_asr_ready: bool`（目前環境對當前選用轉錄組合是否就緒）
- **錄音與重跑守門訊息**：錄音建單與從錄音重跑端點依新環境檢查判定；未就緒時回傳 HTTP 503 與平台中性的繁體中文錯誤訊息（列明缺少項目或建議改用雲端 ASR）。
- **ASR 設定內建能力中繼資料**：依實際加速器回報內建本機 `Engine` 能力（例如 CUDA 下 `supports_word_timestamps` 依實際引擎能力回報，且反映當前執行環境）。
- **OpenAPI 與前端型別同步**：變更 API 模型後同步重新產生靜態 OpenAPI 規格與前端 TypeScript 契約型別。
- **前端介面更新**：
  - 系統狀態頁依 `os_platform`、`accelerator` 與 `local_asr_ready` 顯示對應平台與狀態徽章（如 `macOS · Apple Silicon`、`Windows · CUDA`、`Linux · CUDA`、`Windows · 純雲端`）。
  - 重跑任務對話框改以 `local_asr_ready`（缺席時退回 `is_macos && mac_extras_ok`）決定「從錄音完整重跑」是否啟用，並更新停用說明文案為平台中性描述。
  - ASR 設定頁的內建本機引擎副標題改為依平台顯示（不再寫死 Apple Silicon MLX）。

### 6. 選用依賴與安裝手冊（Q7）
- 專案套件設定新增 `cuda`（含 `transformers`、`accelerate`、`soundfile`、`pyannote.audio`、`onnxruntime`、`kaldi-native-fbank`、`huggingface_hub`、`psutil`，PyTorch CUDA wheel 依使用者 CUDA 版本另由官方索引安裝）與 `win-cloud`（含 Web 服務、雲端 ASR、DOCX 匯出與 `psutil`）兩組選用依賴。
- 新增繁體中文 Windows／WSL2 安裝指南文件，涵蓋三條路線（原生 Windows NVIDIA GPU、WSL2 Ubuntu GPU、無 GPU 純雲端）、FFmpeg 與 `llama-server.exe` 設定、金鑰檔權限與環境變數建議、以及首次驗證步驟。

## Testing Decisions

### 什麼是好的測試
- 只驗證各邊界的對外行為（HTTP 狀態碼與回應欄位、環境檢查回傳結果、子程序終止與參數、Winsock 連線錯誤即時回報、畫面標籤與按鈕啟停狀態），不耦合內部私有實作細節。
- 透過單一平台能力模組接縫切換平台狀態快照（`darwin/mac`、`win32/cuda`、`linux/cuda`、`win32/cpu`），避免在多處零碎 monkeypatch 系統模組。
- 所有測試均可在 macOS、Linux 與 Windows 無須真實 GPU 的情況下完整執行，並維持既有全部後端與前端測試零退化。

### 涵蓋測試模組與既有先例
- **平台能力與原生 Windows 相容測試**：新增跨平台與 CUDA 相容測試套件，覆蓋加速器偵測、按需環境檢查（純雲端於無 GPU Windows 放行、CUDA 本機引擎檢查、`whisper` 於 CUDA 明確拒絕）、低顯存 GPU 檔位（`≤ 10 GiB`）、CUDA 多引擎序列收斂、Winsock `select` 例外集合連線失敗、子程序 UTF-8 編碼與 `.cmd`/`.exe` 解析、Windows SQLite URL 正規化、以及舊入口非 macOS 提示。
- **說話者辨識子程序取消測試**：沿用既有取消測試模式，驗證 CUDA 路徑說話者辨識帶取消權杖時走子程序並於取消時終止行程。
- **審閱 API 系統狀態、錄音、重跑與顯存卸載測試**：沿用既有 `TestClient` + 假 `llama_manager` 注入模式，驗證 Windows CUDA 與純雲端下的系統狀態新舊欄位、錄音與重跑放行／阻擋行為，以及 CUDA 本機轉錄前自動呼叫 `shutdown_all()`、純雲端不呼叫。
- **API 契約與前端整合測試**：沿用既有 OpenAPI 靜態契約測試、`schema-sync` 型別同步測試，以及 MSW 頁面整合測試，覆蓋系統狀態頁、重跑對話框與 ASR 設定頁在 Windows CUDA、Linux CUDA、純雲端與 macOS 下的顯示與互動行為。

## Out of Scope

- 不實作純 CPU 專用本機 ASR 引擎（如 `faster-whisper` CPU 加速路徑）；無 GPU Windows 機器以雲端 ASR `Engine` 為官方路徑。
- 不實作 CUDA 版本的 `whisper` 本機 `Engine`（CUDA 本機轉錄以既有 `cohere`、`breeze`、`qwen3` 為主）。
- 不重寫舊版單引擎相容入口腳本以支援 CUDA（僅於非 macOS 給出明確導引錯誤）。
- 不新增 PowerShell／批次檔一鍵安裝封裝程式或 Windows GUI 安裝精靈。
- 不將設定與資料目錄遷移至 Windows `%APPDATA%`／`%LOCALAPPDATA%`，也不呼叫外部 `icacls` 修改 NTFS ACL。
- 不新增 Windows GitHub Actions CI 工作流程（保留為後續獨立考量）。

## Further Notes

- 專案現有設計已包含 ADR-0001（會議總結預設上雲）與 ADR-0002（可插拔 LLM `Provider` 與 `local-only`／`allow-cloud` 隱私開關），本規格完全遵循該兩項架構決策：`local-only` 模式下於 Windows CUDA 同樣會拒絕任何雲端 ASR 或雲端 `Provider`。
- 實機移至配備 NVIDIA GPU 的 Windows 電腦後，建議依安裝手冊依序驗證兩條端對端路徑：（1）純雲端 ASR + 雲端 `Provider`；（2）本機 CUDA `Engine` + CUDA 說話者辨識 + 常駐 `llama-server.exe`，並於任一階段實測「手動停止」與顯存釋放行為。
