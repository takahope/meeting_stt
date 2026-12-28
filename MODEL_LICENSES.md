# 選用模型及資料

官方桌面安裝包不內附下列模型權重。模型和外部服務各有使用、下載及再散布條件，請依實際選用的模型卡、版本及服務條款辦理。下載量化版或轉換版時，也請核對上游來源。

## 語音辨識

- Whisper 與 MLX 轉換版 https://huggingface.co/mlx-community/whisper-large-v3-turbo
- Qwen3-ASR https://huggingface.co/Qwen/Qwen3-ASR-1.7B-hf 及 https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-bf16
- MediaTek Research Breeze-ASR-25（Apache-2.0）https://huggingface.co/MediaTek-Research/Breeze-ASR-25
- Cohere Transcribe 2.0（Apache-2.0）https://huggingface.co/CohereLabs/cohere-transcribe-2.0

## 說話者辨識及其他模型

- pyannote Community-1（CC BY 4.0）須先在模型頁接受存取條件。https://huggingface.co/pyannote/speaker-diarization-community-1
- NVIDIA Nemotron-3 Diarization（OpenMDW 1.1）https://huggingface.co/nvidia/Nemotron-3-Diarization
- 聲紋向量及自訂 GGUF 依實際下載來源授權。qwen4 是連線設定檔的名稱，無法據此判定權重來源。自行提供權重時請記錄原作者、模型 ID、版本、量化或其他變更及授權。
- 本機推論套件、PyTorch、CUDA、llama-server 及雲端模型服務另有各自條款。採用另行下載或自行部署方式。

## 詞典與會議資料

詞庫功能會按需取得 https://github.com/fxsjy/jieba 與 https://github.com/ldkrsi/jieba-zh_TW 的詞典，請按各來源的 MIT 條款保留原始聲明。隨安裝包提供的 OpenCC 詞典另列於 Python 聲明。會議音訊、逐字稿與聲紋不包含在專案授權內，請確認具備處理與分享權限。
