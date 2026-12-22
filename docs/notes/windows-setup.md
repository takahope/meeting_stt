# Windows（原生與 WSL2）及 NVIDIA CUDA 安裝與驗收指南

本指南說明如何在 **Windows 11 / 10**（原生環境或 WSL2 Ubuntu）部署本專案的 `meeting` CLI 與 `meeting serve` 網頁工作台，涵蓋三條安裝路線、設定檔與金鑰安全建議，以及端對端實機驗收清單。

> **一般非工程師同仁請先看桌面單一安裝檔指南**
>
> 若您只需在辦公電腦上雙擊安裝、免終端機與免系統管理員（UAC）密碼快速啟用工作台，請直接參閱 [桌面單一安裝檔使用與發行放行指南（Windows／macOS）](desktop-installer-guide.md)（含未簽章安裝檔首次放行、系統匣操作、按需 GPU 套件安裝、覆蓋升級與資料保護說明）。

> **重要提醒：舊版入口腳本僅限 macOS**
>
> `meeting_pipeline.py` 僅供 macOS Apple Silicon（MLX）使用。在 Windows 與 Linux／WSL2 環境中直接執行會立即提示錯誤並回傳非零結束碼；請統一使用 **`meeting`** CLI（如 `meeting transcribe`、`meeting import-raw`、`meeting summarize`）與 **`meeting serve`** 網頁工作台。

---

## 一、安裝路線總覽

請依硬體與使用情境選擇對應路線：

| 路線 | 適用情境 | 安裝 extras | 轉錄與說話者辨識 | 系統狀態頁預期徽章 |
|---|---|---|---|---|
| **路線 A：原生 Windows NVIDIA GPU** | 具備 NVIDIA 顯卡（Windows 11/10），需本機 CUDA 轉錄／說話者辨識或搭配雲端 | `.[cuda,win-cloud]`（或 `.[cuda,serve]`） | 本機 CUDA `Engine`（`cohere`／`breeze`／`qwen3`）+ `nemotron3`／`pyannote-community-1`，亦可併用雲端 ASR | `Windows · CUDA · 已安裝`（純雲端任務組合時為 `Windows · 純雲端`） |
| **路線 B：WSL2 Ubuntu NVIDIA GPU** | 習慣 Linux 環境、已設定 WSL2 CUDA passthrough 的 Windows 主機 | `.[cuda,win-cloud]`（或 `.[cuda,serve]`） | 同路線 A（於 Linux CUDA 執行） | `Linux · CUDA · 已安裝`（純雲端任務組合時為 `Linux · 純雲端`） |
| **路線 C：無 GPU 純雲端模式** | 一般辦公 Windows 電腦（無 NVIDIA GPU），僅使用雲端 ASR 與雲端 LLM | `.[win-cloud]` | 雲端 ASR `Engine`（`asr:*`），且說話者辨識設為 `none` | `Windows · 純雲端` |

> **CUDA 支援的本機 `Engine` 限制**
>
> - 本機 CUDA 支援 `cohere`（`CohereLabs/cohere-transcribe-2.0`）、`breeze`（`MediaTek-Research/Breeze-ASR-25`）與 `qwen3`（`Qwen/Qwen3-ASR-1.7B-hf`）。
> - `whisper` 僅支援 macOS Apple Silicon MLX；在 CUDA 或 CPU 環境選用會被環境檢查明確拒絕並提示替代方案。
> - 本系統不提供純 CPU 本機 ASR 引擎，無 GPU 環境請一律使用雲端 ASR `Engine`（`asr:*`）並關閉說話者辨識（`diarization = "none"`）。

---

## 二、前置需求

### 1. Python 3.12（必要）

本專案要求 Python `>=3.11`，建議統一使用 **Python 3.12**：

- **原生 Windows（PowerShell）**：
  ```powershell
  winget install Python.Python.3.12
  ```
  安裝完成後重新開啟終端機，確認版本：
  ```powershell
  py -3.12 --version
  ```
- **WSL2 Ubuntu**：
  ```bash
  sudo apt update
  sudo apt install -y python3.12 python3.12-venv python3-pip
  python3.12 --version
  ```

### 2. FFmpeg（必要，轉錄 `Recording` 用）

- **原生 Windows（PowerShell）**：
  ```powershell
  winget install Gyan.FFmpeg
  ```
  重新開啟終端機後確認 `PATH` 可找到：
  ```powershell
  ffmpeg -version
  ```
- **WSL2 Ubuntu**：
  ```bash
  sudo apt update
  sudo apt install -y ffmpeg
  ffmpeg -version
  ```

### 3. Node.js（選用，僅自行建置前端靜態檔時需要）

若要在 `meeting serve --static-dir web/dist` 提供網頁工作台前端，請先安裝 Node.js LTS（`winget install OpenJS.NodeJS.LTS` 或 WSL2 `nvm`／`apt`），並於 `web/` 目錄執行：

```bash
cd web
npm install
npm run build
```

---

## 三、三條安裝路線步驟

先取得專案並建立虛擬環境：

- **原生 Windows（PowerShell）**：
  ```powershell
  git clone <repo-url> meeting_stt
  cd meeting_stt
  py -3.12 -m venv .venv
  .\.venv\Scripts\Activate.ps1
  python -m pip install --upgrade pip
  ```
- **WSL2 Ubuntu**：
  ```bash
  git clone <repo-url> meeting_stt
  cd meeting_stt
  python3.12 -m venv .venv
  source .venv/bin/activate
  python -m pip install --upgrade pip
  ```

### 路線 A：原生 Windows 11/10 NVIDIA GPU（CUDA 本機＋雲端）

1. 確認 NVIDIA 驅動程式與可用 CUDA 版本：
   ```powershell
   nvidia-smi
   ```
   記下右上角顯示的最高支援 CUDA Version（例如 `12.4`、`12.6`、`12.8`）。

2. **先從 PyTorch 官方索引安裝 CUDA 版 `torch` 與 `torchaudio`**（`cuda` extra 不內含 GPU wheel，避免誤裝 CPU 版）：
   ```powershell
   # 範例一：CUDA 12.4（cu124）
   pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124

   # 範例二：CUDA 12.6（cu126）
   # pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu126

   # 範例三：CUDA 12.8（cu128，RTX 50 系列建議使用）
   # pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
   ```

3. 安裝專案與 CUDA／網頁工作台選用依賴：
   ```powershell
   # 含本機 CUDA + 網頁工作台 + 雲端 ASR + DOCX 匯出 + psutil
   pip install -e ".[cuda,win-cloud]"
   ```
   （若完全不需雲端 ASR 或 DOCX 匯出，可改裝 `pip install -e ".[cuda,serve]"`。）

4. 驗證 PyTorch CUDA 與套件可用：
   ```powershell
   python -c "import torch; print('torch:', torch.__version__, 'cuda:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'N/A')"
   meeting --help
   ```

### 路線 B：WSL2 Ubuntu NVIDIA GPU

1. 確認 Windows 主機已安裝支援 WSL2 的 NVIDIA 驅動，並在 WSL2 終端機中確認可看到 GPU（切勿在 WSL2 內重複安裝 Linux NVIDIA 驅動）：
   ```bash
   nvidia-smi
   ```

2. 依 `nvidia-smi` 顯示的 CUDA 版本安裝 CUDA 版 `torch` 與 `torchaudio`：
   ```bash
   # CUDA 12.4（cu124）
   pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124

   # CUDA 12.6（cu126）
   # pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu126

   # CUDA 12.8（cu128）
   # pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
   ```

3. 安裝專案與 CUDA／網頁工作台選用依賴：
   ```bash
   pip install -e ".[cuda,win-cloud]"
   ```

4. 驗證 CUDA 可用：
   ```bash
   python -c "import torch; print('torch:', torch.__version__, 'cuda:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'N/A')"
   meeting --help
   ```

> **HuggingFace 說話者辨識模型授權提醒**
>
> - 使用 `pyannote-community-1` 說話者辨識後端前，請先於 HuggingFace 帳號頁面接受 `pyannote/speaker-diarization-community-1` 使用條款，並設定環境變數 `HF_TOKEN`（PowerShell：`$env:HF_TOKEN = "hf_..."`；WSL2：`export HF_TOKEN="hf_..."`）。
> - 使用 `nemotron3`（`nvidia/Nemotron-3-Diarization`）無需 `HF_TOKEN`；僅 `pyannote-community-1` 為 gated 模型必備。
> - 單卡消費級顯卡（`VRAM <= 10.0 GiB`）會自動套用低顯存批次大小（`cohere=1`、`breeze=2`、`qwen3=2`）；CUDA 平台選用多個本機 `Engine` 時亦會自動收斂為序列執行（`engine_concurrency = 1`），以防顯存不足（OOM）。

### 路線 C：無 GPU 純雲端模式（原生 Windows）

無須安裝 PyTorch 或 CUDA，直接安裝 `win-cloud` extra 即可：

```powershell
pip install -e ".[win-cloud]"
meeting --help
```

> 純雲端模式需在 `config.toml` 或前端設定中將轉錄 `Engine` 全數設為已建立的雲端設定檔（`asr:<name>`），並將說話者辨識設為 `none`，系統狀態頁即會顯示 `Windows · 純雲端` 並放行所有錄音上傳與重跑操作。

---

## 四、`llama-server.exe`（CUDA 版）安裝與 `config.toml` 設定

若要在 Windows 或 WSL2 本機執行融合校正與 `Summary`（包含 `local-only` 全地端隱私模式），可安裝 CUDA 版 `llama.cpp`（含 `llama-server.exe`）：

1. **下載並加入 `PATH`**：
   - 至 `llama.cpp` 官方 GitHub Releases 下載符合您 CUDA 版本的 Windows 壓縮檔（檔名通常含 `llama-...-bin-win-cuda-cu12.x-x64.zip` 與對應 `cudart` DLL 壓縮檔）。
   - 解壓縮至固定資料夾（例如 `C:\Tools\llama-cpp\`），確認目錄內有 `llama-server.exe` 及 CUDA runtime DLL，並將該資料夾加入 Windows 使用者環境變數 `PATH`。
   - 重新開啟 PowerShell 驗證：
     ```powershell
     where.exe llama-server
     llama-server --version
     ```
   - 系統會透過 `shutil.which` 自動解析 `llama-server.exe` 完整路徑，無需在設定檔寫死執行檔位置。

2. **下載 GGUF 模型**：
   - 將選用的 GGUF 模型（分片模型指向 `-00001-of-0000N.gguf`）放置於本機目錄（例如 `C:\Models\Qwen3-30B-A3B-Q4_K_M.gguf`）。

3. **設定 `config.toml`**：

   ```toml
   privacy = "local-only"  # 若需使用雲端 ASR 或雲端 Provider，請改為 "allow-cloud"

   [pipeline]
   engines = ["cohere", "breeze", "qwen3"]
   timing_engine = "cohere"
   diarization = "nemotron3"       # 或 "pyannote-community-1"
   language = "zh"
   correction_llm = "profile:local-llama"
   summary_llm = "profile:local-llama"

   # 方式一：由 meeting serve 託管的常駐 llama-server.exe（單卡 CUDA 執行本機轉錄前會自動卸載釋放 VRAM）
   [providers.local-llama]
   kind = "llama-server"
   model_path = "C:/Models/Qwen3-30B-A3B-Q4_K_M.gguf"
   correction_thinking = false     # 融合校正建議關閉思考模式以加速並維持穩定格式
   summary_thinking = true         # 會議總結預設開啟思考模式
   idle_timeout_min = 10
   context_size = 32768
   extra_args = ["-ngl", "99"]     # 依 VRAM 容量調整 GPU 卸載層數

   # 方式二：連接已自行啟動的 llama-server / vLLM / 其他 OpenAI 相容端點
   [providers.ext-reasoning]
   kind = "openai-compat"
   base_url = "http://127.0.0.1:8080/v1"
   model = "default"
   # 若連接的是推理型模型（reasoning model），建議明確關閉融合校正階段的思考模式：
   correction_reasoning_effort = "none"
   # summary_reasoning_effort = "medium"   # 可選：none / minimal / low / medium / high
   ```

   > **提醒：思考模式欄位名稱差異**
   >
   > - `kind = "llama-server"` 使用布林欄位：`correction_thinking = false`、`summary_thinking = true`。
   > - `kind = "openai-compat"`（例如自架或雲端推理模型）使用字串欄位：`correction_reasoning_effort = "none"`（允許值：`none`、`minimal`、`low`、`medium`、`high`），避免推理模型在逐段融合校正階段耗時過久或輸出過長。

   > **單卡顯存自動排程行為（CUDA）**
   >
   > - 當 `accelerator = "cuda"` 且本次任務包含任何本機 `Engine` 或本機說話者辨識時，`meeting serve` 會於開始轉錄前自動呼叫 `llama-server` 卸載釋放顯存；轉錄完成進入融合校正或 `Summary` 階段時會再自動重新啟動。
   > - 若本次任務為**純雲端轉錄組合**（全數為 `asr:*` 且 `diarization = "none"`），則**不會**卸載常駐 `llama-server`，讓校正與總結階段可直接沿用熱機模型。

4. **純雲端範例 `config.toml`（路線 C 參考）**：

   ```toml
   privacy = "allow-cloud"

   [asr_providers.gemini]
   kind = "gemini-transcribe"
   model = "gemini-transcribe-1"
   auth_mode = "ai-studio"
   api_key_env = "GEMINI_API_KEY"  # 或改寫入 secrets.toml 的 [asr_providers.gemini]
   mode = "verbatim"

   [pipeline]
   engines = ["asr:gemini"]
   timing_engine = "asr:gemini"
   diarization = "none"
   language = "zh"
   correction_llm = "profile:cloud-llm"
   summary_llm = "profile:cloud-llm"

   [providers.cloud-llm]
   kind = "openai-compat"
   base_url = "https://api.openai.com/v1"
   model = "gpt-4.1-mini"
   api_key_env = "OPENAI_API_KEY"
   correction_reasoning_effort = "none"
   ```

---

## 五、設定與資料目錄、SQLite URL 與金鑰安全

### 1. 跨平台一致的使用者目錄

為維持 macOS、WSL2 與原生 Windows 行為一致，本專案不遷移至 `%APPDATA%` 或 `%LOCALAPPDATA%`，統一使用家目錄下的相對結構（由 Python `Path.home()` 解析）：

| 用途 | 路徑（macOS / Linux / WSL2） | 路徑（原生 Windows） |
|---|---|---|
| 設定檔 | `~/.config/meeting-stt/config.toml` | `C:\Users\<使用者>\.config\meeting-stt\config.toml` |
| 金鑰檔 | `~/.config/meeting-stt/secrets.toml` | `C:\Users\<使用者>\.config\meeting-stt\secrets.toml` |
| 本機任務資料庫 | `~/.local/share/meeting-stt/jobs.db` | `C:\Users\<使用者>\.local\share\meeting-stt\jobs.db` |
| API 任務輸出目錄 | `~/.local/share/meeting-stt/jobs/` | `C:\Users\<使用者>\.local\share\meeting-stt\jobs\` |

### 2. Windows SQLite URL 格式

在 `config.toml`（`jobs_db`／`glossary_url`）或 CLI 參數（`--jobs-db`／`--glossary-url`）指定 Windows SQLite 檔案時，以下寫法皆可正常解析（建議優先使用正斜線 `/` 以免 TOML 字串跳脫錯誤）：

- 建議寫法：`sqlite:///C:/Users/me/.local/share/meeting-stt/jobs.db`
- 反斜線寫法：`sqlite:///C:\Users\me\.local\share\meeting-stt\jobs.db`（TOML 中請用單引號 `'sqlite:///C:\Users\me\.local\share\meeting-stt\jobs.db'` 或雙反斜線 `\\`）
- 容錯寫法：`sqlite:////C:/Users/me/.local/share/meeting-stt/jobs.db`（系統會自動移除磁碟機字母前多餘的 `/`）

### 3. `secrets.toml` 權限與環境變數安全建議

- **不會呼叫外部 `icacls`**：程式寫入 `secrets.toml` 時採原子置換並安全呼叫 `os.chmod(0o600)`；在原生 Windows 上，`os.chmod` 無法完整取代 NTFS ACL 控管，因此請依賴使用者家目錄本身的存取隔離。
- **建議將 API 金鑰優先存放於環境變數**：在 `config.toml` 設定 `api_key_env`（如 `GEMINI_API_KEY`、`OPENAI_API_KEY`），或於工作階段以 PowerShell 設定（僅對當前視窗有效，不落地磁碟）：
  ```powershell
  $env:GEMINI_API_KEY = "your-key"
  $env:OPENAI_API_KEY = "your-key"
  $env:HF_TOKEN = "hf_your_token"
  ```
- **如需持久化金鑰**：若必須寫入 `~/.config/meeting-stt/secrets.toml`，請確認該電腦為個人專用帳號、開啟 BitLocker 磁碟加密，並切勿將 `secrets.toml` 或包含金鑰的 `config.toml` 放入任何共用資料夾或 Git 版本庫。亦可透過環境變數 `MEETING_SECRETS_PATH` 指向加密磁區或自訂位置。
- **避免使用 `.gitignore` 外的輸出路徑**：`Recording` 與產出的 `Transcript`／`Summary` 屬機密資料，請妥善管理輸出目錄權限。

---

## 六、啟動方式

- **啟動網頁工作台 API（預設只綁 `127.0.0.1:8765`）**：
  ```powershell
  meeting serve --static-dir web/dist
  ```
  瀏覽器開啟 `http://127.0.0.1:8765/studio/system` 即可檢視系統狀態。
- **CLI 批次轉錄**：
  ```powershell
  meeting transcribe meeting.m4a --engines cohere,breeze,qwen3 --diarization nemotron3
  ```
- **純雲端 CLI 轉錄**：
  ```powershell
  meeting transcribe meeting.m4a --engines asr:gemini --timing-engine asr:gemini --diarization none
  ```
- **非 loopback 綁定提醒**：若指定 `--host 0.0.0.0` 對區網開放，請務必設定環境變數 `SERVICE_API_KEY`。

---

## 七、端對端實機驗收清單

完成安裝後，請依實際部署環境依序勾選驗證以下兩條端對端路徑。

### 驗收路徑 1：純雲端 ASR ＋ 雲端 LLM（適用路線 C，或於路線 A/B 確認純雲端不卸載常駐模型）

- [ ] **環境就緒**：安裝 `.[win-cloud]` 與 FFmpeg；`meeting serve` 成功啟動，無任何 PyTorch / CUDA 匯入錯誤。
- [ ] **系統狀態頁（`/studio/system`）**：
  - [ ] 平台徽章顯示 **`Windows · 純雲端`**（WSL2 為 **`Linux · 純雲端`**），整體狀態為綠燈就緒。
  - [ ] 實體記憶體用量正常顯示（透過 `psutil` 或 Windows 原生 API，無報錯）。
- [ ] **完整轉錄與產出**：
  - [ ] 上傳一段 1～3 分鐘短 `Recording`，確認不會被 HTTP 503 阻擋。
  - [ ] 順利完成轉錄、融合校正（確認 `correction_reasoning_effort = "none"` 時無過度思考延遲）與 `Summary`。
  - [ ] 輸出之 `.srt`、`_transcript.md`、`_summary.md` 繁體中文正常無亂碼。
- [ ] **重跑對話框**：進入已完成任務詳情頁，開啟重跑對話框，確認「從錄音完整重跑」按鈕為**可點擊啟用**狀態。
- [ ] **（若同時配置常駐 `llama-server.exe`）確認不誤卸載**：在預熱 `llama-server.exe` 後執行純雲端轉錄，確認 `/studio/system` 中該常駐程序維持在線未被關閉。

### 驗收路徑 2：本機 CUDA `Engine` ＋ CUDA 說話者辨識 ＋ 常駐 `llama-server.exe`（適用路線 A / B）

- [ ] **硬體與套件**：`torch.cuda.is_available()` 回傳 `True`；`where.exe llama-server`（WSL2 為 `which llama-server`）可解析到 CUDA 版執行檔。
- [ ] **系統狀態頁（`/studio/system`）**：
  - [ ] 平台徽章顯示 **`Windows · CUDA · 已安裝`**（WSL2 為 **`Linux · CUDA · 已安裝`**）。
  - [ ] 本機 `Engine` 卡片副標題顯示 **`NVIDIA CUDA`**（非 `Apple Silicon MLX`）。
  - [ ] 確認若將 `engines` 誤設為 `whisper`，送出任務會收到清楚的繁體中文錯誤訊息提示改用 `cohere`／`breeze`／`qwen3` 或雲端 ASR。
  - [ ] 預熱 `llama-server.exe`，確認狀態由 `loading` 轉為 `ready`／`idle` 並顯示合理 RSS 記憶體（MB）。
- [ ] **顯存排程與全地端轉錄**：
  - [ ] 設定 `privacy = "local-only"`，上傳一段 1～3 分鐘多人會議 `Recording`（含 `cohere,breeze,qwen3` 多引擎與 `nemotron3` 或 `pyannote-community-1`）。
  - [ ] 觀察 `/studio/system` 與 `nvidia-smi`：進入本機 CUDA 轉錄／說話者辨識前，常駐 `llama-server.exe` **自動停止並釋放 VRAM**；多個本機 CUDA `Engine` 依序載入／轉錄／釋放不 OOM（8～10 GiB 顯卡確認以低顯存批次檔位穩定運行）。
  - [ ] 轉錄完成進入融合校正與 `Summary` 階段時，`llama-server.exe` 自動重新啟動並完成輸出；確認 `pyannote-community-1`（若選用）可正常透過 `soundfile` 載入 WAV 並產出 `Speaker Turn` 與聲紋向量。
- [ ] **手動停止與即時釋放檢查**：
  - [ ] 重新送出一段 `Recording` 任務，在**說話者辨識階段**按下網頁「停止處理」（或於 CLI 按 `Ctrl+C`）。
  - [ ] 確認於 **2 秒內**終止說話者辨識子程序、任務狀態正確結束且未卡死共用佇列，並以 `nvidia-smi` 確認 GPU 顯存已釋放。
  - [ ] 回到 `/studio/system`，確認系統恢復閒置可接受下一筆任務。
- [ ] **重跑對話框與舊入口檢查**：
  - [ ] 確認已完成任務詳情頁的「從錄音完整重跑」按鈕為**啟用**狀態。
  - [ ] 執行 `python meeting_pipeline.py` 確認立即印出繁體中文引導訊息（要求改用 `meeting` CLI 或 `meeting serve`）並回傳非零結束碼。
