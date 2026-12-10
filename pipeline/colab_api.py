"""Colab FastAPI 服務層（spec §10.2）。

提供兩個端點：
- ``GET  /health``：健康檢查，回傳 ``{"status": "ok"}``。
- ``POST /api/v1/transcribe``：multipart 音訊 + 選填 asr_prompts.json → 回傳 raw_asr.json。

選填 Bearer 認證：設定環境變數 ``SERVICE_API_KEY`` 後，所有請求須帶 ``Authorization: Bearer <key>``。
GPU 操作以 ``threading.Lock`` 序列化（單 GPU 環境）。

fastapi/uvicorn 為選填依賴（colab extra），延遲 import；非 Colab 環境可安全 import 本模組。
啟動方式（Colab notebook）：
    ``import uvicorn; uvicorn.run(create_app(), host="0.0.0.0", port=8000)``

注意：呼叫 ``create_app()`` 時才 import fastapi，確保非 Colab 環境不需安裝 fastapi。
"""

# 注意：本模組刻意不使用 ``from __future__ import annotations``。
# FastAPI 需在執行期解析端點參數型別，而 UploadFile 等是在 create_app() 內延遲 import 的
# 區域名稱；字串化註記會讓 pydantic 找不到它們（2026-12-10 Colab 實測 PydanticUserError）。

import os
import tempfile
import threading
from pathlib import Path
from typing import Any

# GPU 序列化鎖（單 GPU 環境）
_gpu_lock = threading.Lock()


def create_app() -> Any:
    """建立並回傳 FastAPI 應用實例。

    延遲 import fastapi/uvicorn，非 Colab 環境不需安裝。

    Returns:
        FastAPI 應用實例。

    Raises:
        ImportError: fastapi 未安裝時。
    """
    from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status  # noqa: PLC0415
    from fastapi.responses import JSONResponse  # noqa: PLC0415
    from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer  # noqa: PLC0415

    app = FastAPI(
        title="Meeting Pipeline Colab API",
        description="Colab CUDA 轉錄服務：音訊 → raw_asr.json",
        version="1.0.0",
    )

    _bearer_scheme = HTTPBearer(auto_error=False)
    _api_key: str = os.environ.get("SERVICE_API_KEY", "").strip()

    def _check_auth(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    ) -> None:
        """驗證 Bearer token（若設定 SERVICE_API_KEY）。"""
        if not _api_key:
            return  # 未設定 key，不驗證
        if credentials is None or credentials.credentials != _api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="需要有效的 Bearer token（SERVICE_API_KEY）",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/health")
    def health() -> dict[str, str]:
        """健康檢查端點。"""
        return {"status": "ok"}

    @app.post("/api/v1/transcribe")
    def transcribe(
        audio: UploadFile = File(..., description="輸入音訊檔（任何 FFmpeg 支援格式）"),
        asr_prompts: UploadFile | None = File(None, description="asr_prompts.json（選填）"),
        engines: str = "cohere,breeze,qwen3",
        diarization: str = "nemotron3-cuda",
        language: str = "zh",
        num_speakers: int | None = None,
        _auth: None = Depends(_check_auth),
    ) -> JSONResponse:
        """接收音訊（與選填 asr_prompts.json），回傳 raw_asr.json 內容。

        刻意用同步 ``def``：FastAPI 會放到執行緒池執行，GPU 轉錄期間 ``/health``
        仍可回應（``async def`` 會卡住整個事件迴圈）。

        Args:
            audio:        音訊檔（multipart upload）。
            asr_prompts:  asr_prompts.json（選填 multipart upload）。
            engines:      逗號分隔的引擎名稱，預設 ``"cohere,breeze,qwen3"``。
            diarization:  說話者辨識後端，預設 ``"nemotron3-cuda"``。
            language:     語言代碼，預設 ``"zh"``。
            num_speakers: 已知說話者人數（None 為自動偵測）。

        Returns:
            raw_asr.json 檔案（Content-Type: application/json）。
        """
        from pipeline.colab import run_colab_transcription  # noqa: PLC0415

        engine_list = [e.strip() for e in engines.split(",") if e.strip()]

        with tempfile.TemporaryDirectory(prefix="colab_api_") as tmp_dir:
            tmp_path = Path(tmp_dir)

            # 儲存音訊
            audio_suffix = Path(audio.filename or "audio.wav").suffix or ".wav"
            audio_file = tmp_path / f"input{audio_suffix}"
            audio_file.write_bytes(audio.file.read())

            # 儲存 asr_prompts.json（選填）
            prompts_file: Path | None = None
            if asr_prompts is not None:
                prompts_file = tmp_path / "asr_prompts.json"
                prompts_file.write_bytes(asr_prompts.file.read())

            # GPU 鎖序列化
            with _gpu_lock:
                try:
                    result_path = run_colab_transcription(
                        audio_path=audio_file,
                        asr_prompts_path=prompts_file,
                        engines=tuple(engine_list),
                        diarization=diarization,
                        language=language,
                        num_speakers=num_speakers,
                        output_dir=tmp_path,
                    )
                except Exception as exc:  # noqa: BLE001
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail=f"轉錄失敗：{exc}",
                    ) from exc

            # 讀取並回傳 raw_asr.json（在 tmp_dir 刪除前回傳）
            raw_json_bytes = result_path.read_bytes()

        # tmp_dir 已刪除，以 JSONResponse 回傳內容
        import json  # noqa: PLC0415
        return JSONResponse(
            content=json.loads(raw_json_bytes),
            media_type="application/json",
        )

    return app


def run_server(host: str = "0.0.0.0", port: int = 8000, **kwargs: Any) -> None:
    """以 uvicorn 啟動 Colab API 服務（供 notebook 呼叫）。

    Args:
        host:    監聽位址，預設 ``"0.0.0.0"``。
        port:    監聽埠，預設 ``8000``。
        **kwargs: 傳遞給 ``uvicorn.run()`` 的其他參數。
    """
    import uvicorn  # noqa: PLC0415
    uvicorn.run(create_app(), host=host, port=port, **kwargs)
