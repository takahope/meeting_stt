"""HTTP 審閱 API（Ticket 15 + Review API v2 + Ticket 28 設定 API + Ticket 29 + Ticket 30 + Ticket 39 + Ticket 41 + Ticket 42）。

提供以下 26 個端點（25 個 ``/api/v1`` 端點 + ``/health``）：
- ``GET    /health``                                      健康檢查（免認證）
- ``POST   /api/v1/jobs``                                 上傳 raw_asr.json 建立任務（非同步，回傳 202）
- ``POST   /api/v1/recordings``                          上傳音訊錄音建立轉錄任務（非同步，回傳 202）（Ticket 41）
- ``GET    /api/v1/jobs``                                 查詢歷史轉錄任務列表
- ``GET    /api/v1/jobs/{job_id}``                        查詢單筆任務狀態與產物清單
- ``POST   /api/v1/jobs/{job_id}/rerun``                  以相同參數重新排隊建立新任務（回傳 202）
- ``DELETE /api/v1/jobs/{job_id}/audio``                  刪除任務保留的音訊檔（Ticket 41）
- ``GET    /api/v1/jobs/{job_id}/files/{kind}``           預覽或下載任務白名單產物
- ``GET    /api/v1/jobs/{job_id}/segments``               逐段原文、校正稿、時間戳記與說話者（Ticket 29）
- ``PUT    /api/v1/jobs/{job_id}/final``                  送出人工定稿，觸發軌道 B 學習
- ``POST   /api/v1/jobs/{job_id}/eval``                   貼上正確稿執行唯讀評測
- ``POST   /api/v1/jobs/{job_id}/learn-reference``        貼上正確稿挖掘既有標準詞誤聽別名
- ``GET    /api/v1/glossary/terms``                       查詢詞庫標準詞與別名明細
- ``POST   /api/v1/glossary/terms``                       手動新增標準詞
- ``POST   /api/v1/glossary/terms/{term_id}/aliases``     為既有標準詞手動新增誤聽別名
- ``GET    /api/v1/glossary/stats``                       查詢詞庫整體或分領域統計
- ``POST   /api/v1/glossary/terms/{term_id}/aliases/verify`` 人工確認誤聽別名為已驗證
- ``POST   /api/v1/glossary/terms/{term_id}/aliases/unverify`` 取消誤聽別名的驗證
- ``DELETE /api/v1/glossary/aliases/{alias_id}``          單筆駁回並刪除誤聽別名
- ``PATCH  /api/v1/glossary/terms/{term_id}/status``      變更標準詞狀態
- ``POST   /api/v1/glossary/revoke``                      依條件批次撤銷誤聽別名
- ``GET    /api/v1/settings/llm``                         讀取 LLM 設定（Ticket 28）
- ``PUT    /api/v1/settings/llm``                         寫入 LLM 設定（Ticket 28）
- ``POST   /api/v1/settings/llm/models``                  載入 LLM 可用模型清單
- ``POST   /api/v1/settings/llm/test``                    測試 LLM 模型連線（Ticket 28）
- ``GET    /api/v1/settings/asr``                         讀取 ASR 設定（Ticket 71）
- ``PUT    /api/v1/settings/asr``                         寫入 ASR 設定（Ticket 71）
- ``POST   /api/v1/settings/asr/models``                  載入 ASR 可用模型清單
- ``POST   /api/v1/settings/asr/test``                    測試 ASR 模型連線（Ticket 71）
- ``GET    /api/v1/settings/pipeline``                    讀取流程設定（Ticket 39）
- ``PUT    /api/v1/settings/pipeline``                    寫入流程設定（Ticket 39）

選填 Bearer 認證：非 loopback ``--host`` 時必設 ``SERVICE_API_KEY``。
所有做阻塞性 I/O 的端點均使用同步 ``def``（FastAPI 放到 threadpool）。

注意：本模組刻意不使用 ``from __future__ import annotations``。
FastAPI 需在執行期解析端點參數型別，而 UploadFile 等是在 create_app() 內延遲 import 的
區域名稱；字串化註記會讓 pydantic 找不到它們。
"""

import contextlib
import hmac
import json
import math
import os
import queue
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
import uuid as _uuid_module
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import quote

# ── 預設值 ────────────────────────────────────────────────────────────────
def _default_jobs_base() -> Path:
    """回傳預設任務工作根目錄（於執行期動態依當前 HOME 解析）。"""
    return Path.home() / ".local" / "share" / "meeting-stt" / "jobs"


@dataclass
class _SummaryTaskState:
    """單獨補產會議總結執行期狀態。"""

    status: Literal["queued", "running", "cancelling", "cancelled", "failed"]
    error: str | None = None
    summary_llm_spec: str | None = None


@dataclass
class _ActiveTaskHandle:
    """背景任務或補產總結的執行期狀態與取消控制柄。"""

    queue_id: str
    job_id: str
    kind: Literal["job", "summarize"]
    token: Any
    state: Literal["queued", "running", "cancelling", "committed", "cancelled", "finished"] = "queued"
    retry_info: dict[str, Any] | None = None


def _summarize_queue_id(job_id: str) -> str:
    """回傳補產會議總結任務在背景佇列中的識別碼。"""
    return f"summarize:{job_id}"


def _build_retry_info(progress: Any, now_mono: float) -> dict[str, Any]:
    """將 AttemptProgress 轉為供任務 handle 存放的即時重試資訊字典。"""
    retry_in = (
        float(progress.retry_in_sec)
        if progress.retry_in_sec is not None
        else None
    )
    return {
        "attempt": int(progress.attempt),
        "max_attempts": int(progress.max_attempts),
        "retry_in_sec": retry_in,
        "retry_until": (now_mono + retry_in) if retry_in is not None else None,
        "last_error": progress.last_error,
    }


def _resolve_summary_llm_spec(cfg: Any, override: str | None = None) -> str | None:
    """依優先序解析總結 LLM 規格：override → [pipeline].summary_llm → cfg.summary_llm → cfg.llm。"""
    pl = getattr(cfg, "pipeline", None)
    candidates = (
        override,
        getattr(pl, "summary_llm", None) if pl is not None else None,
        getattr(cfg, "summary_llm", None),
        getattr(cfg, "llm", None),
    )
    for val in candidates:
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    return None


def create_app(
    *,
    glossary_url: str | None = None,
    jobs_db_url: str | None = None,
    config_path: Path | None = None,
    domain: str | None = None,
    jobs_base_dir: Path | None = None,
    cors_origins: list[str] | None = None,
    static_dir: Path | None = None,
    job_executor: Callable[[Callable[[], None]], None] | None = None,
    secrets_path: Path | None = None,
    llama_manager: Any | None = None,
    transcribe_fn: Callable[..., Path] | None = None,
    mac_env_check_fn: Callable[..., "tuple[bool, list[str]]"] | None = None,
    asr_test_fn: Callable[..., Any] | None = None,
    asr_list_models_fn: Callable[..., Any] | None = None,
    ffprobe_fn: "Callable[[Path], float | None] | None" = None,
    status_clock: "Callable[[], float] | None" = None,
    voiceprints_db_url: str | None = None,
    voiceprints_clips_dir: Path | None = None,
    voiceprint_extractor: Any | None = None,
) -> Any:
    """建立並回傳 FastAPI 審閱 API 應用實例。

    參數全部為選填，以便測試注入不同的 SQLite 路徑。

    Args:
        glossary_url:  詞庫 DB URL（``sqlite:///...`` 或 ``postgresql://...``）。
        jobs_db_url:   本機任務 DB URL（``sqlite:///...``）。
        config_path:   設定檔路徑（TOML）。
        domain:        詞庫領域標籤（預設 ``'資安'``）。
        jobs_base_dir: API 任務輸出根目錄（預設 ``~/.local/share/meeting-stt/jobs/``）。
        cors_origins:  額外允許跨來源存取的來源清單（與 ``MEETING_CORS_ORIGINS`` 合併）。
        static_dir:    選填打包後的前端靜態資源目錄（支援單頁應用路由回退）。
        job_executor:  選填任務執行器，主要供測試注入同步執行；``None`` 時使用背景 worker 執行緒。
                       介面：``executor(task: Callable[[], None]) -> None``。
        secrets_path:      選填 secrets 檔路徑（TOML），供測試注入，不碰使用者家目錄。
        llama_manager:     選填 LlamaServerManager 實例（``meeting serve`` 模式時傳入）；
                           ``None`` 時 llama-server 設定檔的測試連線將回傳錯誤。
        transcribe_fn:     選填轉錄函式（供測試注入假實作）；介面與 ``run_transcription`` 相同；
                           ``None`` 時呼叫真正的 ``pipeline.transcription.run_transcription``。
        mac_env_check_fn:  選填 macOS 環境檢查函式，回傳 ``(ok, missing_packages)``；
                           ``None`` 時使用內建 ``importlib.util.find_spec`` 檢查。
        asr_test_fn:       選填 ASR 模型測試函式，接受 ``AsrProviderProfile``；
                           ``None`` 時呼叫 ``pipeline.engines.cloud.test_asr_connection``。
        asr_list_models_fn: 選填 ASR 可用模型查詢函式，接受 ``AsrProviderProfile``；
                           ``None`` 時呼叫 ``pipeline.engines.cloud.list_asr_models``。
        ffprobe_fn:        選填 ffprobe 探測函式，接受音訊 Path，回傳秒數（float）或 None；
                           ``None`` 時使用真正的 ffprobe subprocess。

    Returns:
        FastAPI 應用實例。

    Raises:
        ImportError: fastapi 未安裝時。
    """
    # ── 背景工作佇列（單一 FIFO daemon thread）──────────────────────────────
    _job_queue: queue.Queue[Callable[[], None]] = queue.Queue()

    # ── 佇列狀態追蹤（供 ticket 44 系統狀態端點與 ticket 48 queue_position 使用）──
    _running_job_id: list[str | None] = [None]   # 目前正在執行的任務 ID
    _queued_job_ids: list[str] = []              # 佇列中等待的任務 ID（依 FIFO 順序）
    _summary_tasks: dict[str, _SummaryTaskState] = {}  # 單獨補產會議總結執行期狀態（以 job_id 為鍵）
    _handles: dict[str, _ActiveTaskHandle] = {}  # 以 queue_id 為鍵的執行控制柄
    _queue_lock = threading.Lock()
    _config_lock = threading.RLock()

    # ── 系統狀態快取（5 秒）──────────────────────────────────────────────────
    import time as _time_mod  # noqa: PLC0415

    _sys_status_cache: list[dict[str, Any] | None] = [None]
    _sys_status_cache_at: list[float] = [0.0]
    _SYS_STATUS_TTL = 5.0
    _status_clock_fn = status_clock or _time_mod.monotonic

    def _invalidate_system_status_cache() -> None:
        """清除系統狀態快取，讓佇列與停止狀態立即反映。"""
        _sys_status_cache[0] = None

    def _make_tracked_task(
        job_id_str: str,
        inner: Callable[[], None],
        handle: "_ActiveTaskHandle | None" = None,
    ) -> Callable[[], None]:
        """包裝任務以追蹤執行中的 job_id 與排隊順位，並於啟動前檢查是否已被取消。"""
        def _wrapper() -> None:
            with _queue_lock:
                if handle is not None and handle.state in ("cancelled", "cancelling", "finished"):
                    if job_id_str in _queued_job_ids:
                        _queued_job_ids.remove(job_id_str)
                    if _handles.get(job_id_str) is handle:
                        _handles.pop(job_id_str, None)
                    _invalidate_system_status_cache()
                    return
                if handle is not None:
                    handle.state = "running"
                _running_job_id[0] = job_id_str
                if job_id_str in _queued_job_ids:
                    _queued_job_ids.remove(job_id_str)
                _invalidate_system_status_cache()
            try:
                inner()
            finally:
                with _queue_lock:
                    _running_job_id[0] = None
                    if handle is not None and _handles.get(job_id_str) is handle:
                        if handle.state != "finished":
                            handle.state = "finished"
                        handle.retry_info = None
                        _handles.pop(job_id_str, None)
                    _invalidate_system_status_cache()
        return _wrapper

    def _enqueue_job(
        job_id_str: str,
        inner: Callable[[], None],
        handle: "_ActiveTaskHandle | None" = None,
    ) -> None:
        """將任務放入佇列（或在注入的 executor 中執行），並記錄佇列順序。"""
        tracked = _make_tracked_task(job_id_str, inner, handle=handle)
        with _queue_lock:
            if handle is not None and handle.state != "queued":
                return
            if handle is not None:
                _handles[job_id_str] = handle
            _queued_job_ids.append(job_id_str)
            _invalidate_system_status_cache()
        if job_executor is not None:
            try:
                job_executor(tracked)
            except Exception:
                with _queue_lock:
                    if job_id_str in _queued_job_ids:
                        _queued_job_ids.remove(job_id_str)
                    if handle is not None and _handles.get(job_id_str) is handle:
                        _handles.pop(job_id_str, None)
                    _invalidate_system_status_cache()
                raise
        else:
            _job_queue.put(tracked)

    # ── E2E 測試模式（明確 opt-in；未設定時行為完全不變）──────────────────
    e2e_fake_raw_asr_str = os.environ.get("MEETING_E2E_FAKE_TRANSCRIBE", "").strip()
    e2e_fake_raw_asr_path: Path | None = (
        Path(e2e_fake_raw_asr_str) if e2e_fake_raw_asr_str else None
    )
    if e2e_fake_raw_asr_path is not None:
        print(
            f"[warning] 已啟用 E2E 測試模式（MEETING_E2E_FAKE_TRANSCRIBE={e2e_fake_raw_asr_path}）：錄音將使用假轉錄",
            file=sys.stderr,
        )

    def _effective_mac_env_check(
        engines: list[str] | None = None,
        diarization: str | None = None,
    ) -> "tuple[bool, list[str]]":
        """依實際本機選擇檢查環境，同時保留舊有零參數注入介面。"""
        if mac_env_check_fn is not None:
            import inspect  # noqa: PLC0415
            try:
                signature = inspect.signature(mac_env_check_fn)
                accepts_selection = any(
                    parameter.kind == inspect.Parameter.VAR_KEYWORD
                    for parameter in signature.parameters.values()
                ) or (
                    "engines" in signature.parameters
                    and "diarization" in signature.parameters
                )
            except (TypeError, ValueError):
                accepts_selection = False
            if accepts_selection:
                return mac_env_check_fn(engines=engines, diarization=diarization)
            return mac_env_check_fn()
        if e2e_fake_raw_asr_path is not None:
            return True, []
        return _default_mac_env_check(engines, diarization)

    def _e2e_fake_transcribe(
        *,
        audio_path: Path,
        output_dir: Path,
        engines: "list[str] | None" = None,
        diarization: "str | None" = None,
        language: "str | None" = None,
        engine_concurrency: int = 3,
        glossary_url: "str | None" = None,
        domain: str = "資安",
        progress: "Callable[..., None] | None" = None,
        engine_languages: "dict[str, str] | None" = None,
        on_diarized: Any = None,
    ) -> Path:
        assert e2e_fake_raw_asr_path is not None
        if not e2e_fake_raw_asr_path.is_file():
            raise FileNotFoundError(
                f"MEETING_E2E_FAKE_TRANSCRIBE 指定的檔案不存在：{e2e_fake_raw_asr_path}"
            )
        if progress is not None:
            progress("transcribing", 1, 1)
            progress("diarizing", 1, 1)
        output_dir.mkdir(parents=True, exist_ok=True)
        dest = output_dir / f"{audio_path.stem}_raw_asr.json"
        shutil.copyfile(e2e_fake_raw_asr_path, dest)
        return dest

    def _effective_transcribe() -> "Callable[..., Path]":
        if transcribe_fn is not None:
            return transcribe_fn
        if e2e_fake_raw_asr_path is not None:
            return _e2e_fake_transcribe
        return _default_transcribe()

    def _invoke_transcribe(fn: "Callable[..., Path]", **kwargs: Any) -> Path:
        import inspect  # noqa: PLC0415

        try:
            sig = inspect.signature(fn)
            accepts_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
            accepts_on_diarized = accepts_var_kw or "on_diarized" in sig.parameters
            accepts_cancel_token = accepts_var_kw or "cancel_token" in sig.parameters
        except (TypeError, ValueError):
            accepts_on_diarized = False
            accepts_cancel_token = False
        if not accepts_on_diarized:
            kwargs.pop("on_diarized", None)
        if not accepts_cancel_token:
            kwargs.pop("cancel_token", None)
        return fn(**kwargs)

    def _release_llama_for_cuda_transcription(
        engines: "list[str]",
        diarization: str,
    ) -> None:
        """CUDA 執行本機轉錄或說話者辨識前，卸載常駐 llama-server 以釋放單卡顯存。"""
        if llama_manager is None:
            return
        if not engines and diarization == "none":
            return
        from pipeline import platform_info  # noqa: PLC0415

        if platform_info.is_pure_cloud_selection(engines, diarization):
            return
        if platform_info.get_platform_snapshot().accelerator != "cuda":
            return
        llama_manager.shutdown_all()

    def _make_voiceprint_on_diarized(
        *,
        job_id: str,
        job_dir: Path,
        diarization: str,
        language: str,
        import_request: Any,
        jobs_db_url_local: str,
        warnings_out: list[str],
    ) -> "Callable[[Path, Any, Any], None]":
        """建立供轉錄協調層呼叫的聲紋預覽抽取與自動比對回呼。"""

        def _on_diarized(
            wav_path: Path,
            turns: Any,
            native_embeddings: Any = None,
        ) -> None:
            if diarization == "none" or not turns:
                return
            try:
                from pipeline.config import VoiceprintSettings as _VPS  # noqa: PLC0415
                from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
                from pipeline.speakers import format_display_names, parse_display_names  # noqa: PLC0415
                from pipeline.voiceprint.clips import (  # noqa: PLC0415
                    InsufficientCleanSpeechError,
                    extract_clean_clip_for_speaker,
                )
                from pipeline.voiceprint.extractor import (  # noqa: PLC0415
                    PYANNOTE_MODEL_NAME,
                    l2_normalize,
                )
                from pipeline.voiceprint.matcher import match_speaker_voiceprint  # noqa: PLC0415

                cfg_now = _resolve_config()
                vp_cfg = getattr(cfg_now, "voiceprint", None) or _VPS()
                manual_map = parse_display_names(getattr(import_request, "speakers", None))
                labels = sorted({t.speaker for t in turns if getattr(t, "speaker", None)})
                if not labels:
                    return

                clips_dir = job_dir / "speaker_clips"
                native_map = dict(native_embeddings or {})

                vp_repo = _open_voiceprint_repo()
                try:
                    prototypes = vp_repo.list_prototypes() if vp_cfg.enabled else []
                    auto_filled: dict[str, str] = {}

                    for label in labels:
                        clip_out = clips_dir / f"{label}.wav"
                        preview_clip: str | None = None
                        try:
                            extract_clean_clip_for_speaker(wav_path, label, turns, clip_out)
                            preview_clip = str(clip_out)
                        except InsufficientCleanSpeechError:
                            preview_clip = None

                        raw_py = native_map.get(label)
                        py_vec: list[float] | None = None
                        if raw_py is not None:
                            try:
                                py_vec = l2_normalize(raw_py)
                            except (TypeError, ValueError):
                                py_vec = None
                        native_model_arg = PYANNOTE_MODEL_NAME if py_vec is not None else None

                        if not vp_cfg.enabled:
                            vp_repo.upsert_job_speaker_voiceprint(
                                job_id=job_id,
                                speaker_label=label,
                                status="disabled",
                                preview_clip_path=preview_clip,
                                confirmed_to_voiceprint=False,
                                native_model=native_model_arg,
                                native_vector=py_vec,
                            )
                            continue

                        if not prototypes:
                            vp_repo.upsert_job_speaker_voiceprint(
                                job_id=job_id,
                                speaker_label=label,
                                status="unknown_no_profiles",
                                preview_clip_path=preview_clip,
                                confirmed_to_voiceprint=False,
                                native_model=native_model_arg,
                                native_vector=py_vec,
                            )
                            continue

                        cam_vec: list[float] | None = None
                        if preview_clip is not None:
                            try:
                                cam_vec = _effective_voiceprint_extractor().extract(Path(preview_clip))
                            except Exception as ext_exc:
                                warnings_out.append(
                                    f"警告：說話者 {label} 的聲紋向量抽取失敗（不影響轉錄）：{ext_exc}"
                                )

                        if cam_vec is None and py_vec is None:
                            vp_repo.upsert_job_speaker_voiceprint(
                                job_id=job_id,
                                speaker_label=label,
                                status="unknown_insufficient_speech",
                                preview_clip_path=preview_clip,
                                confirmed_to_voiceprint=False,
                            )
                            continue

                        res = match_speaker_voiceprint(
                            prototypes=prototypes,
                            campplus_vector=cam_vec,
                            pyannote_vector=py_vec,
                            language=language,
                            ja_verified=bool(vp_cfg.ja_verified),
                            campplus_threshold=float(vp_cfg.campplus_threshold),
                            campplus_margin=float(vp_cfg.campplus_margin),
                            pyannote_threshold=float(vp_cfg.pyannote_threshold),
                            pyannote_margin=float(vp_cfg.pyannote_margin),
                        )
                        vp_repo.upsert_job_speaker_voiceprint(
                            job_id=job_id,
                            speaker_label=label,
                            status=res.status,
                            matched_profile_id=res.matched_profile_id,
                            score=res.score,
                            margin=res.margin,
                            embedding_model=res.embedding_model,
                            candidates=[c.to_dict() for c in res.candidates],
                            preview_clip_path=preview_clip,
                            confirmed_to_voiceprint=False,
                            native_model=native_model_arg,
                            native_vector=py_vec,
                        )
                        if (
                            res.status == "auto_matched"
                            and res.matched_display_name
                            and label not in manual_map
                        ):
                            auto_filled[label] = res.matched_display_name

                    if auto_filled:
                        merged = {**auto_filled, **manual_map}
                        merged_str = format_display_names(merged)
                        import_request.speakers = merged_str
                        jr_upd = open_job_repo(jobs_db_url_local)
                        try:
                            rec = jr_upd.get_job(job_id)
                            if rec is not None:
                                rp = _parse_json_dict(rec.get("request_params"))
                                rp["speakers"] = merged_str
                                jr_upd.update_request_params(
                                    job_id, json.dumps(rp, ensure_ascii=False)
                                )
                        finally:
                            _close_quietly(jr_upd)
                finally:
                    _close_quietly(vp_repo)
            except Exception as exc:  # noqa: BLE001
                warnings_out.append(f"警告：聲紋自動比對失敗（不影響轉錄）：{exc}")

        return _on_diarized

    if job_executor is None:
        def _bg_worker() -> None:
            while True:
                task = _job_queue.get()
                try:
                    task()
                except Exception:
                    pass
                finally:
                    _job_queue.task_done()

        _bg_thread = threading.Thread(target=_bg_worker, daemon=True, name="job-worker")
        _bg_thread.start()
    from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile, status  # noqa: PLC0415
    from fastapi.middleware.cors import CORSMiddleware  # noqa: PLC0415
    from fastapi.responses import FileResponse, Response  # noqa: PLC0415
    from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer  # noqa: PLC0415
    from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator  # noqa: PLC0415
    from pydantic_core import PydanticUndefined  # noqa: PLC0415

    # ── 任務與詞庫請求／回應 Pydantic 模型（延遲定義以維持選填依賴安全）──

    class HealthResponse(BaseModel):
        """健康檢查回應模型。"""

        status: str = Field(..., description="服務健康狀態")

    class JobAsrEngineOut(BaseModel):
        """任務各 ASR 引擎的可比較中繼資料（不含音訊或憑證）。"""

        name: str
        spec: str
        model: str
        locality: Literal["local", "cloud"]
        seconds: float

    class RetryInfoOut(BaseModel):
        """雲端 LLM 重試即時進度資訊（不含金鑰）。"""

        attempt: int
        max_attempts: int
        retry_in_sec: float | None = None
        last_error: str | None = None

    class SummaryRoundOut(BaseModel):
        score: int
        passed: bool
        codes: list[str]
        issues: int

    class SummaryReviewOut(BaseModel):
        version: str
        provider_spec: str | None = None
        selected: int
        rounds: list[SummaryRoundOut]

    class JobOut(BaseModel):
        """單筆任務摘要模型（已過濾敏感會議內容）。"""

        job_id: str
        audio_uri: str
        domain_tag: str
        raw_asr_path: str | None = None
        output_stem: str | None = None
        transcript_path: str | None = None
        job_status: str
        created_at: str | None = None
        reviewed_at: str | None = None
        available_files: list[str] = Field(default_factory=list)
        # 非同步佇列新增欄位（ticket 30）
        error_message: str | None = None
        started_at: str | None = None
        finished_at: str | None = None
        warnings: list[str] = Field(default_factory=list)
        result_summary: dict[str, Any] | None = None
        request_params: dict[str, Any] | None = None
        asr_engines: list[JobAsrEngineOut] = Field(default_factory=list)
        # ticket 41 新增欄位
        title: str | None = None
        kind: str = "raw_asr"
        audio_duration_sec: float | None = None
        has_audio: bool = False
        # ticket 65 新增欄位（含安全回溯父任務之可播放錄音狀態）
        has_playable_audio: bool = False
        # ticket 42 新增欄位
        stage: str | None = None
        stage_progress: dict[str, Any] | None = None
        stage_started_at: str | None = None
        llm_loading: bool = False
        # ticket 48 新增欄位
        queue_position: int | None = None
        # ticket 49 新增欄位（補產會議總結執行期與資格狀態）
        summary_settings: dict[str, Any] | None = None
        summary_review: SummaryReviewOut | None = None
        summary_status: Literal["queued", "running", "cancelling", "cancelled", "failed"] | None = None
        summary_error: str | None = None
        summary_updated_at: str | None = None
        summary_queue_position: int | None = None
        summary_retry_info: RetryInfoOut | None = None
        retry_info: RetryInfoOut | None = None
        can_summarize: bool = False
        summarize_disabled_reason: str | None = None
        # ticket 59 新增欄位（會議總結重新生成資格狀態）
        can_resummarize: bool = False
        resummarize_disabled_reason: str | None = None
        # ticket 50 新增欄位（是否啟用說話者辨識）
        diarization_enabled: bool = True

    class SummarizeJobRequest(BaseModel):
        """單獨補產會議總結請求模型。"""

        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        docx: bool | None = None
        force: bool = False

    class RerunJobRequest(BaseModel):
        """三階段任務重跑請求模型（所有欄位皆選填，未傳入者繼承原任務或系統預設）。"""

        stage: Literal["from_audio", "from_fusion"] | None = None
        engines: list[str] | None = None
        timing_engine: str | None = None
        engine_concurrency: int | None = None
        diarization: str | None = None
        speakers: str | None = None
        language: str | None = None
        engine_languages: dict[str, str | None] | None = None
        domain: str | None = None
        correction_llm: str | None = None
        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        no_correction: bool | None = None
        no_summary: bool | None = None
        docx: bool | None = None
        local_only: bool | None = None

    class SummarizeJobAcceptedResponse(BaseModel):
        """單獨補產會議總結非同步回應模型（202 Accepted）。"""

        job_id: str
        summary_status: Literal["queued"]

    class CancelSummarizeResponse(BaseModel):
        """取消單獨補產會議總結回應模型（202 Accepted）。"""

        job_id: str
        summary_status: Literal["cancelling", "cancelled"]

    class CancelJobResponse(BaseModel):
        """取消主任務回應模型（202 Accepted）。"""

        job_id: str
        job_status: Literal["cancelling", "cancelled"]

    class JobListResponse(BaseModel):
        """任務列表回應模型。"""

        jobs: list[JobOut]
        total: int
        limit: int
        offset: int

    class CreateJobAcceptedResponse(BaseModel):
        """建立任務非同步回應模型（202 Accepted）。"""

        job_id: str
        job_status: Literal["queued"]

    class AudioTokenResponse(BaseModel):
        """短效單任務音訊存取票券回應模型。"""

        token: str
        expires_in_sec: int

    class DeleteJobResponse(BaseModel):
        """單筆刪除任務回應模型。"""

        deleted: bool = True
        job_id: str

    class BatchDeleteJobsRequest(BaseModel):
        """批次刪除任務請求模型。"""

        job_ids: list[str] = Field(..., min_length=1, max_length=200)

    class BatchDeleteSkippedItem(BaseModel):
        """批次刪除略過項目模型。"""

        job_id: str
        reason: str

    class BatchDeleteJobsResponse(BaseModel):
        """批次刪除任務回應模型。"""

        deleted_ids: list[str]
        skipped: list[BatchDeleteSkippedItem]

    class GlossaryAliasOut(BaseModel):
        """誤聽別名輸出模型。"""

        id: int
        alias_text: str
        source: str
        occurrence_count: int
        confidence_score: float
        is_verified: bool
        created_by: str
        last_seen_at: str

    class GlossaryTermOut(BaseModel):
        """標準詞輸出模型（含誤聽別名清單）。"""

        id: int
        canonical_term: str
        domain_tag: str
        language: str
        description: str
        status: str
        priority_weight: float
        hit_count: int
        aliases: list[GlossaryAliasOut]

    class GlossaryTermsResponse(BaseModel):
        """詞庫查詢回應模型。"""

        terms: list[GlossaryTermOut]
        total: int

    class GlossaryStatsResponse(BaseModel):
        """詞庫統計回應模型。"""

        total_terms: int
        active_terms: int
        candidate_terms: int
        total_aliases: int
        verified_aliases: int
        domains: list[str]

    class GlossaryDomainOut(BaseModel):
        """領域詳情與詞庫統計回應模型。"""

        name: str
        description: str
        term_count: int
        active_term_count: int
        alias_count: int
        verified_alias_count: int
        created_at: str
        updated_at: str
        is_default: bool

    class GlossaryDomainsResponse(BaseModel):
        """領域清單回應模型。"""

        domains: list[GlossaryDomainOut]
        default_domain: str
        total: int

    class CreateGlossaryDomainRequest(BaseModel):
        """建立領域請求模型。"""

        name: str = Field(..., min_length=1, description="領域名稱")
        description: str = Field("", description="領域用途說明")

        @field_validator("name")
        @classmethod
        def _validate_name(cls, v: str) -> str:
            from pipeline.glossary.repo import validate_domain_name  # noqa: PLC0415

            return validate_domain_name(v)

    class UpdateGlossaryDomainRequest(BaseModel):
        """編輯領域（改名與／或修改說明）請求模型。"""

        new_name: str | None = Field(None, description="新領域名稱（選填）")
        description: str | None = Field(None, description="新領域用途說明（選填）")

        @field_validator("new_name")
        @classmethod
        def _validate_new_name(cls, v: str | None) -> str | None:
            if v is None:
                return None
            from pipeline.glossary.repo import validate_domain_name  # noqa: PLC0415

            return validate_domain_name(v)

        @model_validator(mode="after")
        def _require_any_field(self) -> Any:
            if self.new_name is None and self.description is None:
                raise ValueError("請至少提供 new_name 或 description")
            return self

    class DeleteGlossaryDomainResponse(BaseModel):
        """刪除領域回應模型。"""

        deleted: bool = True
        name: str
        mode: Literal["delete_terms", "migrate"]
        target_domain: str | None = None
        affected_terms: int = 0
        affected_aliases: int = 0

    class CreateGlossaryTermRequest(BaseModel):
        """手動新增標準詞請求模型。"""

        canonical_term: str = Field(..., min_length=1, description="標準詞")
        domain: str | None = Field(None, description="領域標籤（未指定時使用服務有效領域）")
        language: str = Field("zh", min_length=1, description="語言代碼")
        description: str = Field("", description="語意說明")
        priority_weight: float = Field(1.0, description="優先權重")
        status: Literal["active", "candidate"] = Field(
            "active", description="初始狀態（僅允許 active 或 candidate）"
        )
        aliases: list[str] = Field(default_factory=list, description="可選初始誤聽別名清單")

        @field_validator("canonical_term", "language")
        @classmethod
        def _must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "欄位")

    class CreateAliasRequest(BaseModel):
        """手動新增誤聽別名請求模型。"""

        alias_text: str = Field(..., min_length=1, description="誤聽別名文字")
        source: str = Field("manual_seed", min_length=1, description="別名來源")
        is_verified: bool = Field(True, description="是否已驗證")

        @field_validator("alias_text", "source")
        @classmethod
        def _must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "欄位")

    class CreateAliasResponse(GlossaryAliasOut):
        """手動新增誤聽別名回應模型。"""

        term_id: int

    class VerifyAliasRequest(BaseModel):
        """人工確認誤聽別名請求模型。"""

        alias_text: str = Field(..., min_length=1, description="要確認為已驗證的誤聽別名文字")

        @field_validator("alias_text")
        @classmethod
        def _must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "alias_text")

    class VerifyAliasResponse(BaseModel):
        """人工確認誤聽別名回應模型。"""

        id: int
        term_id: int
        canonical_term: str
        alias_text: str
        is_verified: bool

    class DeleteAliasResponse(BaseModel):
        """單筆刪除誤聽別名回應模型。"""

        deleted: bool
        alias_id: int
        term_id: int
        alias_text: str

    class UpdateTermStatusRequest(BaseModel):
        """變更標準詞狀態請求模型。"""

        status: Literal["active", "candidate", "deprecated"]

    class UpdateTermStatusResponse(BaseModel):
        """變更標準詞狀態回應模型。"""

        id: int
        canonical_term: str
        previous_status: str
        status: Literal["active", "candidate", "deprecated"]

    class JobEvalRequest(BaseModel):
        """任務正確稿唯讀評測請求模型。"""

        reference_text: str = Field(..., min_length=1, description="人工確認的正確稿文字")
        domain: str | None = Field(None, description="詞庫領域標籤（選填，預設沿用服務有效領域）")

        @field_validator("reference_text")
        @classmethod
        def _reference_must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "reference_text")

    class MissedTermOut(BaseModel):
        """評測報告漏詞項目。"""

        term: str
        expected: int
        found: int
        misheard: list[str]

    class RuleOvercorrectionOut(BaseModel):
        """評測報告規則替換誤改項目。"""

        alias: str
        canonical: str
        context: str

    class EvalStageOut(BaseModel):
        """評測報告單一階段結果。"""

        stage: str
        cer: float
        term_hit_rate: float
        term_hits: int
        term_total: int
        missed_terms: list[MissedTermOut]
        rule_overcorrections: list[RuleOvercorrectionOut]

    class JobEvalResponse(BaseModel):
        """任務正確稿唯讀評測回應模型。"""

        raw_asr_path: str
        gold_chars: int
        stages: list[EvalStageOut]

    class JobLearnReferenceRequest(BaseModel):
        """任務參考稿學習請求模型。"""

        reference_text: str = Field(..., min_length=1, description="人工確認的正確稿文字")
        terms_only: bool = Field(False, description="是否啟用嚴格音韻相似篩選模式")
        domain: str | None = Field(None, description="詞庫領域標籤（選填，預設沿用服務有效領域）")

        @field_validator("reference_text")
        @classmethod
        def _reference_must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "reference_text")

    class LearnAliasResultOut(BaseModel):
        """參考稿學習新增或更新的誤聽別名項目。"""

        alias_text: str
        canonical_term: str
        term_id: int
        action: str
        is_new_term: bool

    class LearnSkippedChangeOut(BaseModel):
        """參考稿學習跳過項目。"""

        wrong_span: str
        corrected_span: str
        reason: str

    class LearnPromotedAliasOut(BaseModel):
        """參考稿學習自動升級的誤聽別名項目。"""

        alias_text: str
        canonical_term: str

    class LearnPendingAliasOut(BaseModel):
        """參考稿學習待人工確認的誤聽別名項目。"""

        alias_text: str
        canonical_term: str
        reason: str

    class JobLearnReferenceResponse(BaseModel):
        """任務參考稿學習回應模型。"""

        raw_asr_path: str
        gold_path: str
        added_aliases: list[LearnAliasResultOut]
        new_terms: list[str]
        skipped: list[LearnSkippedChangeOut]
        promoted: list[LearnPromotedAliasOut]
        pending: list[LearnPendingAliasOut]
        exit_code: int

    class RevokeAliasesRequest(BaseModel):
        """批次撤銷誤聽別名請求模型。"""

        created_by: str = Field(..., min_length=1, description="要撤銷的別名建立者")
        since: str | None = Field(None, description="選填 ISO-8601 起始時間字串")
        source: str = Field("llm_auto", min_length=1, description="別名來源")
        dry_run: bool = Field(False, description="試算模式：true 時只預覽不實際刪除")

        @field_validator("created_by", "source")
        @classmethod
        def _must_not_be_blank(cls, v: str, info: ValidationInfo) -> str:
            return _strip_non_empty(v, info.field_name or "欄位")

        @field_validator("since")
        @classmethod
        def _validate_since_iso(cls, v: str | None) -> str | None:
            if v is None:
                return None
            stripped = v.strip()
            try:
                datetime.fromisoformat(stripped)
            except ValueError as exc:
                raise ValueError("since 須為合法的 ISO-8601 時間格式") from exc
            return stripped

    class RevokeAliasPreviewItem(BaseModel):
        """批次撤銷試算別名明細模型。"""

        id: int
        term_id: int
        alias_text: str
        source: str
        created_by: str
        last_seen_at: str
        canonical_term: str | None = Field(None, description="所屬標準詞（查無時為 null）")
        is_verified: bool = False

    class RevokeAliasesResponse(BaseModel):
        """批次撤銷誤聽別名回應模型。"""

        dry_run: bool
        created_by: str
        source: str
        since: str | None = None
        affected_count: int
        deleted: int
        aliases: list[RevokeAliasPreviewItem]

    class AppliedCorrectionOut(BaseModel):
        """單筆已套用詞庫或 LLM 校正紀錄。"""

        wrong_span: str
        corrected_span: str
        correction_source: str
        confidence: float

    class JobSegmentOut(BaseModel):
        """單一說話段落的各引擎原文、校正稿與校正紀錄。"""

        segment_id: int | str
        engine_texts: dict[str, str | None]
        llm_corrected_text: str | None = None
        applied_corrections: list[AppliedCorrectionOut]
        # Ticket 29：時間戳記與說話者資訊（raw_asr 無法讀取時為 null）
        start: float | None = None
        end: float | None = None
        speaker: str | None = None
        display_name: str | None = None

    class JobSegmentsResponse(BaseModel):
        """任務逐段審閱資料回應模型。"""

        job_id: str
        diarization_backend: str | None = None
        segments: list[JobSegmentOut]

    class PutJobFinalRequest(BaseModel):
        """送出人工定稿請求模型（``transcript`` 或 ``segments`` 二擇一）。"""

        transcript: str | None = Field(None, description="完整逐字稿 Markdown 文字")
        segments: dict[str, str] | None = Field(
            None, description="依 segment_id 對應的人工定稿段落文字"
        )

        @model_validator(mode="after")
        def _require_transcript_or_segments(self) -> Any:
            if self.transcript is None and self.segments is None:
                raise ValueError("body 需含 'transcript' 或 'segments' 欄位")
            return self

    class PutJobFinalResponse(BaseModel):
        """送出人工定稿後軌道 B 學習與重新匯出回應模型。"""

        job_id: str
        transcript_path: str
        added_aliases: list[LearnAliasResultOut]
        new_terms: list[str]
        skipped: list[LearnSkippedChangeOut]
        exit_code: int
        re_exported_kinds: list[str] = Field(default_factory=list)
        warnings: list[str] = Field(default_factory=list)

    app = FastAPI(
        title="Meeting Pipeline 審閱 API",
        description="會議轉錄任務管理、產物預覽、詞庫審閱與正確稿評測／學習 HTTP API",
        version="1.0.0",
    )

    @app.on_event("startup")
    def _startup_cleanup() -> None:
        """服務啟動時清除殘留的 queued / running 任務（標為 failed）。"""
        from pipeline.config import Config, load_config  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        try:
            cfg = load_config(config_path)
        except Exception:
            cfg = Config()
        url = jobs_db_url or getattr(cfg, "jobs_db", None)
        if not url:
            default = Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
            try:
                default.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            url = f"sqlite:///{default}"
        try:
            j_repo = open_job_repo(url)
            count = j_repo.mark_stale_jobs_failed("服務重啟中斷")
            j_repo.close()
            if count:
                print(f"[startup] 已將 {count} 筆殘留任務標為 failed（服務重啟中斷）", file=sys.stderr)
        except Exception:
            pass

    env_origins_raw = os.environ.get("MEETING_CORS_ORIGINS", "")
    raw_origins = list(cors_origins or ()) + env_origins_raw.split(",")
    allowed_origins: list[str] = []
    for item in raw_origins:
        cleaned = item.strip()
        if cleaned and cleaned != "*" and cleaned not in allowed_origins:
            allowed_origins.append(cleaned)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Meeting-User"],
    )

    _bearer_scheme = HTTPBearer(auto_error=False)
    _api_key: str = os.environ.get("SERVICE_API_KEY", "").strip()

    def _check_auth(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    ) -> None:
        """驗證 Bearer token（僅在設定了 SERVICE_API_KEY 時）。"""
        if not _api_key:
            return
        if credentials is None or credentials.credentials != _api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="需要有效的 Bearer token（SERVICE_API_KEY）",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # ── Repository 工廠（延遲開啟，每次請求各自開關）─────────────────────

    def _resolve_config() -> Any:
        """讀取設定檔，回傳 config 物件。"""
        from pipeline.config import load_config  # noqa: PLC0415
        try:
            return load_config(config_path)
        except ValueError:
            from pipeline.config import Config  # noqa: PLC0415
            return Config()

    def _effective_glossary_url(cfg: Any) -> str | None:
        return glossary_url or getattr(cfg, "glossary_url", None)

    def _effective_jobs_db_url(cfg: Any) -> str:
        url = jobs_db_url or getattr(cfg, "jobs_db", None)
        if not url:
            default = Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
            default.parent.mkdir(parents=True, exist_ok=True)
            url = f"sqlite:///{default}"
        return url

    def _effective_jobs_base() -> Path:
        return jobs_base_dir or _default_jobs_base()

    _MAX_AUDIO_PARENT_DEPTH = 8
    _AUDIO_TOKEN_TTL_SEC = 600
    _AUDIO_MEDIA_TYPES: dict[str, str] = {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
    }
    _audio_tokens_lock = threading.Lock()
    _audio_tokens: dict[str, tuple[str, float]] = {}

    def _audio_clock() -> float:
        return status_clock() if status_clock is not None else time.monotonic()

    def _prune_expired_audio_tokens(now: float) -> None:
        """清理所有已過期的短效音訊存取票券（須於持有 _audio_tokens_lock 時呼叫）。"""
        expired_keys = [tok for tok, (_, exp) in _audio_tokens.items() if exp <= now]
        for tok in expired_keys:
            _audio_tokens.pop(tok, None)

    def _issue_audio_token(job_id: str) -> tuple[str, int]:
        """為指定任務簽發綁定單一 job_id 的短效隨機不透明音訊存取票券。"""
        now = _audio_clock()
        tok = secrets.token_urlsafe(32)
        expires_at = now + _AUDIO_TOKEN_TTL_SEC
        with _audio_tokens_lock:
            _prune_expired_audio_tokens(now)
            _audio_tokens[tok] = (job_id, expires_at)
        return tok, _AUDIO_TOKEN_TTL_SEC

    def _verify_audio_token(token: str, job_id: str) -> bool:
        """驗證短效音訊存取票券是否有效、未過期且嚴格綁定指定 job_id。"""
        if not token:
            return False
        now = _audio_clock()
        with _audio_tokens_lock:
            _prune_expired_audio_tokens(now)
            entry = _audio_tokens.get(token)
            if entry is None:
                return False
            bound_job_id, expires_at = entry
            if expires_at <= now:
                _audio_tokens.pop(token, None)
                return False
            return hmac.compare_digest(bound_job_id, job_id)

    def _check_audio_stream_auth(
        job_id: str,
        request: Request,
        token: str | None,
    ) -> None:
        """驗證 GET /audio 存取權限（無金鑰開放；有金鑰時接受 Bearer 或綁定該任務之短效票券）。"""
        if not _api_key:
            return

        auth_header = request.headers.get("authorization") or ""
        scheme, _, param = auth_header.partition(" ")
        bearer_ok = (
            scheme.lower() == "bearer"
            and bool(param.strip())
            and hmac.compare_digest(param.strip(), _api_key)
        )
        if bearer_ok:
            return

        if token is not None and _verify_audio_token(token, job_id):
            return

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要有效的 Bearer token（SERVICE_API_KEY）或短效音訊存取票券",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def _extract_parent_job_id(record: dict[str, Any]) -> str | None:
        """從任務記錄的 request_params 解析 parent_job_id（無效或空白時回傳 None）。"""
        params = _parse_json_dict(record.get("request_params"))
        pid = params.get("parent_job_id")
        if not isinstance(pid, str):
            return None
        stripped = pid.strip()
        return stripped or None

    def _validate_job_audio_path(raw_path: Any) -> Path | None:
        """驗證單一任務音訊路徑位於受管理目錄內、副檔名合法且為一般檔案。"""
        from pipeline.audio import SUPPORTED_EXTENSIONS  # noqa: PLC0415

        if not isinstance(raw_path, str) or not raw_path.strip():
            return None
        candidate = Path(raw_path)
        if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return None
        try:
            base_resolved = _effective_jobs_base().resolve()
            resolved = candidate.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(base_resolved):
            return None
        if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return None
        if not resolved.is_file():
            return None
        return resolved

    def _resolve_playable_audio_path(
        record: dict[str, Any],
        j_repo: Any,
        *,
        cache: dict[str, dict[str, Any] | None] | None = None,
    ) -> Path | None:
        """解析任務可播放的原始錄音路徑。

        優先檢核本任務 ``audio_path``；若無自有錄音（例如 ``from_fusion`` 重跑子任務），
        沿 ``request_params['parent_job_id']`` 向上回溯（防循環參照、最多 8 層），
        找到第一個仍存在於受管理目錄內的合法錄音檔。
        """
        own_raw = record.get("audio_path")
        if isinstance(own_raw, str) and own_raw.strip():
            own_resolved = _validate_job_audio_path(own_raw)
            if own_resolved is not None:
                return own_resolved
            # 本任務已明確記錄 audio_path 但不合規或不存在時，不靜默回溯父任務
            return None

        visited: set[str] = set()
        cur_id = record.get("job_id")
        if isinstance(cur_id, str) and cur_id:
            visited.add(cur_id)

        parent_id = _extract_parent_job_id(record)
        for _ in range(_MAX_AUDIO_PARENT_DEPTH):
            if not parent_id or parent_id in visited:
                break
            visited.add(parent_id)
            if cache is not None and parent_id in cache:
                parent_record = cache[parent_id]
            else:
                parent_record = j_repo.get_job(parent_id)
                if cache is not None:
                    cache[parent_id] = parent_record
            if parent_record is None:
                break
            resolved = _validate_job_audio_path(parent_record.get("audio_path"))
            if resolved is not None:
                return resolved
            parent_id = _extract_parent_job_id(parent_record)

        return None

    _vp_extractor_lock = threading.Lock()
    _vp_extractor_cache: list[Any] = [voiceprint_extractor]

    def _effective_voiceprint_extractor() -> Any:
        with _vp_extractor_lock:
            if _vp_extractor_cache[0] is None:
                from pipeline.voiceprint.extractor import CampplusOnnxExtractor  # noqa: PLC0415

                _vp_extractor_cache[0] = CampplusOnnxExtractor()
            return _vp_extractor_cache[0]

    def _open_voiceprint_repo() -> Any:
        from pipeline.voiceprint.repo import open_voiceprint_repo  # noqa: PLC0415

        return open_voiceprint_repo(
            voiceprints_db_url,
            clips_dir=voiceprints_clips_dir,
        )

    def _effective_domain(cfg: Any) -> str:
        pl = getattr(cfg, "pipeline", None)
        pl_dom = (getattr(pl, "domain", None) or "").strip() if pl is not None else ""
        app_dom = (domain or "").strip()
        top_dom = (getattr(cfg, "domain", None) or "").strip()
        return pl_dom or app_dom or top_dom or "資安"

    def _open_repos(cfg: Any) -> tuple[Any, Any]:
        """開啟詞庫與任務 Repository；詞庫開啟失敗時返回 None。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        g_url = _effective_glossary_url(cfg)
        g_repo = None
        if g_url:
            try:
                from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415
                g_repo = open_glossary_repo(g_url)
            except Exception:
                pass

        j_repo = open_job_repo(_effective_jobs_db_url(cfg))
        return g_repo, j_repo

    def _open_glossary_repo_or_error(cfg: Any, *, error_status_code: int = 500) -> Any:
        """開啟詞庫 Repository，未設定 URL 時回傳 HTTP 400、開啟失敗時回傳指定錯誤碼（預設 500）。"""
        g_url = _effective_glossary_url(cfg)
        if not g_url:
            raise HTTPException(
                status_code=400,
                detail="詞庫 URL 未設定，請在 meeting_stt.toml 或 --glossary-url 指定",
            )
        try:
            from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415
            return open_glossary_repo(g_url)
        except Exception as exc:
            raise HTTPException(
                status_code=error_status_code,
                detail=f"詞庫 Repository 開啟失敗：{exc}",
            ) from exc

    def _domain_to_out(dom: Any, default_domain: str) -> GlossaryDomainOut:
        return GlossaryDomainOut(
            name=dom.name,
            description=dom.description or "",
            term_count=dom.term_count,
            active_term_count=dom.active_term_count,
            alias_count=dom.alias_count,
            verified_alias_count=dom.verified_alias_count,
            created_at="" if dom.created_at is None else str(_utc_iso(dom.created_at)),
            updated_at="" if dom.updated_at is None else str(_utc_iso(dom.updated_at)),
            is_default=(dom.name == default_domain),
        )

    def _alias_to_out(a: Any) -> GlossaryAliasOut:
        return GlossaryAliasOut(
            id=a.id,
            alias_text=a.alias_text,
            source=a.source,
            occurrence_count=a.occurrence_count,
            confidence_score=a.confidence_score,
            is_verified=bool(a.is_verified),
            created_by=a.created_by,
            last_seen_at="" if a.last_seen_at is None else str(_utc_iso(a.last_seen_at)),
        )

    def _term_to_out(term: Any, aliases: list[Any]) -> GlossaryTermOut:
        return GlossaryTermOut(
            id=term.id,
            canonical_term=term.canonical_term,
            domain_tag=term.domain_tag,
            language=term.language,
            description=term.description or "",
            status=term.status,
            priority_weight=term.priority_weight,
            hit_count=term.hit_count,
            aliases=[_alias_to_out(a) for a in aliases],
        )

    # ── 健康檢查 ──────────────────────────────────────────────────────────

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        """健康檢查端點。"""
        return HealthResponse(status="ok")

    # ── POST /api/v1/jobs ─────────────────────────────────────────────────

    @app.post(
        "/api/v1/jobs",
        response_model=CreateJobAcceptedResponse,
        status_code=202,
    )
    def create_job(
        raw_asr: UploadFile = File(..., description="raw_asr.json 檔案"),
        title: str | None = Form(None, description="任務名稱（選填；預設取上傳檔名去掉 .json 與 _raw_asr）"),
        speakers: str | None = Form(None, description='顯示名稱，例如 "SPEAKER_00=王經理"'),
        timing_engine: str | None = Form(None),
        language: str | None = Form(None),
        no_summary: bool | None = Form(None),
        no_correction: bool | None = Form(None),
        docx: bool | None = Form(None),
        correction_llm: str | None = Form(None),
        summary_llm: str | None = Form(None),
        summary_options: str | None = Form(None),
        local_only: bool = Form(False),
        domain_override: str | None = Form(None, alias="domain"),
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> CreateJobAcceptedResponse:
        """上傳 raw_asr.json 建立任務，驗證後立即回傳 202 並排入背景佇列。

        刻意用同步 ``def``：FastAPI 放到 threadpool，不阻塞事件迴圈。

        狀態流程：``queued → running → llm_done | failed``
        前端每 2 秒輪詢 ``GET /api/v1/jobs/{job_id}`` 直到進入終止狀態。

        Returns:
            ``{job_id, job_status: "queued"}``
        """
        from pipeline.import_service import ImportRawError, ImportRawRequest, run_import_raw  # noqa: PLC0415

        cfg = _resolve_config()
        _pl = getattr(cfg, "pipeline", None)

        # 解析 no_summary / no_correction / docx（表單 → [pipeline] → 內建預設）
        # API 內建預設為「不產總結」：未明確設定時絕不默默退回雲端 agy（與 ticket 15 起的行為一致）
        effective_no_summary: bool = no_summary if no_summary is not None else (
            (_pl.no_summary if _pl and _pl.no_summary is not None else True)
        )
        effective_no_correction: bool = no_correction if no_correction is not None else (
            (_pl.no_correction if _pl and _pl.no_correction is not None else False)
        )
        effective_docx: bool = docx if docx is not None else (
            (_pl.docx if _pl and _pl.docx is not None else False)
        )

        # 解析 timing_engine（表單 → [pipeline] → 內建預設）
        effective_timing_engine: str = timing_engine or (
            (_pl.timing_engine if _pl and _pl.timing_engine else "cohere")
        )

        # 解析 domain（表單 → [pipeline] → 頂層 config → 內建預設）
        dom = (domain_override or "").strip() or _effective_domain(cfg)
        created_by: str = _resolve_actor(x_meeting_user, cfg)

        # 繼承設定檔預設 Provider（顯式關閉時不繼承；優先序：表單 → [pipeline] → 頂層 config）
        correction_input = (
            (correction_llm.strip() or None) if correction_llm is not None else None
        )
        summary_input = (
            (summary_llm.strip() or None) if summary_llm is not None else None
        )
        pipeline_correction_llm = _pl.correction_llm if _pl else None
        pipeline_summary_llm = _pl.summary_llm if _pl else None
        effective_correction_llm: str | None = (
            None
            if effective_no_correction
            else (
                correction_input
                or pipeline_correction_llm
                or getattr(cfg, "correction_llm", None)
                or getattr(cfg, "llm", None)
            )
        )
        effective_summary_llm: str | None = (
            None
            if effective_no_summary
            else (
                summary_input
                or pipeline_summary_llm
                or getattr(cfg, "summary_llm", None)
                or getattr(cfg, "llm", None)
            )
        )

        # 隱私檢查（exit 2 鏡像，HTTP 400，必須在建立輸出目錄前執行）
        privacy = "local-only" if local_only else (getattr(cfg, "privacy", None) or "allow-cloud")
        explicit_options, options = _summary_options(
            cfg, effective_summary_llm, summary_input, summary_options, disabled=effective_no_summary)
        _validate_llm_specs_and_privacy(
            cfg,
            privacy=privacy,
            correction_llm=effective_correction_llm,
            summary_llm=effective_summary_llm,
        )

        # 格式驗證（同步 400，必須在建立輸出目錄與任務記錄前執行）
        raw_bytes = raw_asr.file.read()
        parsed_raw_asr, invalid_reason = _parse_raw_asr_bytes(raw_bytes)
        if invalid_reason is not None or parsed_raw_asr is None:
            raise HTTPException(status_code=400, detail=f"raw_asr 格式不合法：{invalid_reason}")
        raw_diarization: str = parsed_raw_asr.diarization_backend
        effective_speakers: str | None = None if raw_diarization == "none" else speakers

        job_id = str(_uuid_module.uuid4())
        base_dir = _effective_jobs_base() / job_id
        base_dir.mkdir(parents=True, exist_ok=True)

        # 儲存上傳的 raw_asr.json
        raw_asr_save_path = base_dir / "raw_asr.json"
        try:
            raw_asr_save_path.write_bytes(raw_bytes)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"檔案儲存失敗：{exc}") from exc

        # 建立 request_params（不含金鑰；儲存展開後的有效值）
        req_params_dict = {
            "timing_engine": effective_timing_engine,
            "diarization": raw_diarization,
            "speakers": effective_speakers,
            "language": language,
            "no_summary": effective_no_summary,
            "no_correction": effective_no_correction,
            "docx": effective_docx,
            "correction_llm": correction_llm,
            **({"summary_options": explicit_options} if explicit_options else {}),
            "summary_llm": summary_llm,
            "local_only": local_only,
            "domain": dom,
            "created_by": created_by,
        }
        req_params_json = json.dumps(req_params_dict, ensure_ascii=False)

        # 預先建立任務記錄（狀態：queued）
        j_url = _effective_jobs_db_url(cfg)
        try:
            from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
            j_repo_init = open_job_repo(j_url)
            j_repo_init.create_job(
                job_id,
                audio_uri=raw_asr_save_path.name,
                domain_tag=dom,
                raw_asr_path=str(raw_asr_save_path),
                job_status="queued",
                request_params=req_params_json,
                title=_raw_asr_job_title(title, raw_asr.filename),
            )
            j_repo_init.close()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"任務記錄建立失敗：{exc}") from exc

        import_request = ImportRawRequest(
            raw_asr_path=raw_asr_save_path,
            output_dir=base_dir,
            timing_engine=effective_timing_engine,
            speakers=effective_speakers,
            language=language,
            no_summary=effective_no_summary,
            effective_summary_llm=effective_summary_llm,
            summary_options=options,
            effective_correction_llm=effective_correction_llm,
            no_correction=effective_no_correction or (effective_correction_llm is None),
            domain=dom,
            glossary_url=_effective_glossary_url(cfg),
            profiles=getattr(cfg, "providers", {}),
            llama_manager=llama_manager,
            jobs_db_url=j_url,
            created_by=created_by,
            privacy=privacy,
            agy_model=getattr(cfg, "agy_model", None) if not effective_summary_llm else None,
            docx=effective_docx,
            json_output=True,
            job_id=job_id,
            skip_job_creation=True,
        )

        from pipeline.cancellation import CancelToken  # noqa: PLC0415

        main_handle = _ActiveTaskHandle(
            queue_id=job_id,
            job_id=job_id,
            kind="job",
            token=CancelToken(),
            state="queued",
        )

        def _task() -> None:
            _run_job_task(job_id, import_request, j_url, handle=main_handle)

        _enqueue_job(job_id, _task, handle=main_handle)

        return CreateJobAcceptedResponse(job_id=job_id, job_status="queued")

    def _run_job_task(
        job_id: str,
        import_request: Any,
        jobs_db_url_local: str,
        *,
        pre_import_fn: "Callable[..., None] | None" = None,
        pre_warnings: "list[str] | None" = None,
        handle: "_ActiveTaskHandle | None" = None,
    ) -> None:
        """背景 worker：執行 import_raw（或先跑轉錄再 import_raw）並更新任務狀態。

        Args:
            job_id:           任務 UUID。
            import_request:   ``ImportRawRequest``；``kind='recording'`` 任務中
                              ``raw_asr_path`` 尚未存在，``pre_import_fn`` 負責產生它。
            jobs_db_url_local: 本機任務 DB URL。
            pre_import_fn:    選填前置函式（轉錄步驟）；執行完後 ``import_request.raw_asr_path``
                              應指向已生成的 ``raw_asr.json``。
            handle:           選填背景任務控制柄（含取消權杖與即時重試狀態）。
        """
        import time  # noqa: PLC0415

        from pipeline.cancellation import CancelledError  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        from pipeline.import_service import (  # noqa: PLC0415
            ALL_SEGMENTS_FAILED_MESSAGE,
            EXIT_CODE_ALL_SEGMENTS_FAILED,
            run_import_raw,
        )

        cancel_token = handle.token if handle is not None else None
        if cancel_token is not None and cancel_token.is_cancelled:
            try:
                _jr_c = open_job_repo(jobs_db_url_local)
                _jr_c.update_job_finished(
                    job_id,
                    "cancelled",
                    warnings=list(pre_warnings) if pre_warnings else [],
                    error_message="使用者已手動停止處理",
                )
                _jr_c.close()
            except Exception:
                pass
            return

        # ── 節流 DB 寫入（至多每 0.5 s 更新一次 stage）─────────────────────
        _last_stage_write: list[float] = [0.0]  # 用 list 以便閉包修改
        _last_stage_name: list[str | None] = [None]
        _THROTTLE_SECS = 0.5

        def _write_stage(
            stage: str | None,
            stage_progress: "dict[str, int] | None" = None,
            *,
            llm_loading: bool = False,
            force: bool = False,
        ) -> None:
            if cancel_token is not None and cancel_token.is_cancelled:
                return
            now = time.monotonic()
            # 換階段一律寫入；同階段內的進度更新才節流
            if not force and stage == _last_stage_name[0] and (now - _last_stage_write[0]) < _THROTTLE_SECS:
                return
            if stage != _last_stage_name[0] and handle is not None:
                with _queue_lock:
                    handle.retry_info = None
            _last_stage_write[0] = now
            _last_stage_name[0] = stage
            try:
                _jr = open_job_repo(jobs_db_url_local)
                _jr.update_job_stage(job_id, stage, stage_progress, llm_loading=llm_loading)
                _jr.close()
            except Exception:
                pass

        def _progress_callback(
            stage: str,
            done: "int | None",
            total: "int | None",
        ) -> None:
            sp: "dict[str, int] | None" = None
            if done is not None and total is not None:
                sp = {"done": done, "total": total}
            # llm_loading 不在此計算：冷啟動期間不會有進度回呼，改由查詢任務時即時判斷
            _write_stage(stage, sp)

        def _on_attempt(progress: Any) -> None:
            if handle is None:
                return
            info = _build_retry_info(progress, time.monotonic())
            with _queue_lock:
                if handle.state in ("running", "cancelling"):
                    handle.retry_info = info

        def _before_summary_commit() -> bool:
            if handle is None:
                return True
            with _queue_lock:
                if handle.state != "running" or handle.token.is_cancelled:
                    return False
                handle.state = "committed"
                handle.retry_info = None
                return True

        # queued → running
        try:
            j_repo = open_job_repo(jobs_db_url_local)
            j_repo.update_job_started(job_id)
            j_repo.close()
        except Exception:
            pass

        # 前置步驟（轉錄 → raw_asr.json），僅 kind=recording 任務使用
        pre_error: str | None = None
        cancelled_exc: CancelledError | None = None
        if cancel_token is not None and cancel_token.is_cancelled:
            cancelled_exc = CancelledError("使用者已手動停止處理")

        if cancelled_exc is None and pre_import_fn is not None:
            try:
                pre_import_fn(_progress_callback)
            except CancelledError as exc:
                cancelled_exc = exc
            except Exception as exc:
                if cancel_token is not None and cancel_token.is_cancelled:
                    cancelled_exc = CancelledError(str(exc) or "使用者已手動停止處理")
                else:
                    pre_error = f"轉錄失敗：{exc}"
            else:
                if cancel_token is not None and cancel_token.is_cancelled:
                    cancelled_exc = CancelledError("使用者已手動停止處理")
                else:
                    # transcribe_recording 實際寫出的檔名為 <stem>_raw_asr.json，於前置轉錄成功後回寫 DB
                    try:
                        resolved_raw = str(Path(import_request.raw_asr_path).resolve())
                        _jr_raw = open_job_repo(jobs_db_url_local)
                        _jr_raw.update_job_raw_asr_path(job_id, resolved_raw)
                        _jr_raw.close()
                    except Exception:
                        pass

        # 執行核心業務
        result = None
        error_msg: str | None = pre_error
        if cancelled_exc is None and error_msg is None:
            try:
                result = run_import_raw(
                    import_request,
                    progress=_progress_callback,
                    cancel_token=cancel_token,
                    on_correction_attempt=_on_attempt,
                    on_summary_attempt=_on_attempt,
                    before_summary_commit=_before_summary_commit,
                )
            except CancelledError as exc:
                cancelled_exc = exc
            except Exception as exc:
                if cancel_token is not None and cancel_token.is_cancelled:
                    cancelled_exc = CancelledError(str(exc) or "使用者已手動停止處理")
                else:
                    error_msg = str(exc)

        if cancelled_exc is not None:
            final_status = "cancelled"
            error_msg = str(cancelled_exc) or "使用者已手動停止處理"
            result = None
        elif error_msg is not None:
            final_status = "failed"
        elif result is not None and result.exit_code == EXIT_CODE_ALL_SEGMENTS_FAILED:
            error_msg = (
                result.warnings[-1]
                if result.warnings
                else ALL_SEGMENTS_FAILED_MESSAGE
            )
            final_status = "failed"
        elif result is not None and result.summary == "skipped":
            if handle is not None:
                with _queue_lock:
                    if handle.state == "running" and not handle.token.is_cancelled:
                        handle.state = "committed"
                        handle.retry_info = None
                        final_status = "llm_done"
                    elif handle.state == "committed":
                        final_status = "llm_done"
                    else:
                        final_status = "cancelled"
                        error_msg = "使用者已手動停止處理"
                        result = None
            else:
                final_status = "llm_done"
        else:
            if handle is not None:
                with _queue_lock:
                    if handle.state == "running":
                        handle.state = "committed"
                    handle.retry_info = None
            final_status = "llm_done"

        result_summary: dict[str, Any] | None = None
        final_warnings: list[str] = list(pre_warnings) if pre_warnings else []
        if result is not None:
            result_summary = {
                "engines": result.engines,
                "segments": result.segments,
                "timing": result.timing,
                "fusion": result.fusion,
                "summary": result.summary,
                "summary_attempts": result.summary_attempts,
                "outputs": result.outputs,
                "exit_code": result.exit_code,
            }
            final_warnings.extend(result.warnings)
        try:
            j_repo2 = open_job_repo(jobs_db_url_local)
            try:
                j_repo2.update_job_finished(
                    job_id,
                    final_status,
                    result_summary=result_summary,
                    warnings=final_warnings,
                    error_message=error_msg,
                )
                if final_status == "llm_done" and result is not None:
                    if result.summary == "cancelled":
                        j_repo2.update_summary_status(
                            job_id,
                            "cancelled",
                            result.summary_error or "使用者已手動停止處理",
                        )
                    elif result.summary == "failed":
                        j_repo2.update_summary_status(
                            job_id,
                            "failed",
                            result.summary_error or "產生會議總結失敗，請確認模型設定與服務連線後重試",
                        )
                    elif result.summary == "ok":
                        j_repo2.update_summary_status(job_id, None, None)
            finally:
                _close_quietly(j_repo2)
        except Exception:
            pass

    # ── POST /api/v1/jobs/{id}/rerun ─────────────────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/rerun",
        response_model=CreateJobAcceptedResponse,
        status_code=202,
        responses={
            400: {"description": "重跑參數驗證失敗或違反 local-only 隱私限制"},
            404: {"description": "任務不存在"},
            409: {"description": "任務仍在等待/執行中、缺少前置檔案或參數格式損毀"},
            503: {"description": "目前平台轉錄環境未就緒或缺少必要套件（僅 from_audio 階段）"},
        },
    )
    def rerun_job(
        job_id: str,
        body: RerunJobRequest | None = Body(default=None),
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> CreateJobAcceptedResponse:
        """從錄音完整重跑（``from_audio``）或沿用轉錄結果重跑融合校正（``from_fusion``）。

        未傳請求本文時，完全沿用原任務類型與參數（向後相容）。

        Returns:
            ``{job_id: <新 job_id>, job_status: "queued"}``
        """
        from pipeline.config import validate_engine_languages  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo, validate_domain_name  # noqa: PLC0415
        from pipeline.import_service import ImportRawRequest  # noqa: PLC0415
        from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

        cfg = _resolve_config()
        _pl = getattr(cfg, "pipeline", None)
        j_url = _effective_jobs_db_url(cfg)

        j_repo = open_job_repo(j_url)
        try:
            original = j_repo.get_job(job_id)
        finally:
            j_repo.close()

        if original is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        orig_status = original.get("job_status", "")
        with _queue_lock:
            orig_handle = _handles.get(job_id)
            orig_active_in_mem = (
                orig_handle is not None
                and orig_handle.state in ("queued", "running", "cancelling", "committed")
            )
        if orig_status in ("queued", "running", "cancelling") or orig_active_in_mem:
            raise HTTPException(status_code=409, detail="原任務仍在等待、執行或停止中，無法重跑")

        # ── 解析原任務 request_params（缺參數時以系統設定與任務欄位補齊；僅 JSON 損毀才回 409）
        raw_params_val = original.get("request_params")
        if raw_params_val is None or (isinstance(raw_params_val, str) and not raw_params_val.strip()):
            params: dict[str, Any] = {}
        elif isinstance(raw_params_val, dict):
            params = raw_params_val
        else:
            try:
                parsed_params = json.loads(raw_params_val)
            except Exception as exc:
                raise HTTPException(status_code=409, detail=f"建單參數解析失敗：{exc}") from exc
            if not isinstance(parsed_params, dict):
                raise HTTPException(status_code=409, detail="建單參數解析失敗：格式必須為 JSON 物件")
            params = parsed_params

        fields_set = body.model_fields_set if body is not None else set()
        orig_kind: str = original.get("kind") or params.get("kind") or "raw_asr"

        if body is not None and "stage" in fields_set and body.stage is not None:
            effective_stage: Literal["from_audio", "from_fusion"] = body.stage
        else:
            effective_stage = "from_audio" if orig_kind == "recording" else "from_fusion"

        # ── 階段前置條件檢查（409 / 503，必須在建立任何新目錄前完成）──────────
        orig_audio_path_str: str | None = None
        orig_raw_asr_path: Path | None = None
        raw_engines_order: list[str] = []
        raw_asr_diarization: str | None = None

        if effective_stage == "from_audio":
            if orig_kind != "recording":
                raise HTTPException(status_code=409, detail="僅錄音任務支援從錄音完整重跑")
            orig_audio_path_str = original.get("audio_path")
            if not orig_audio_path_str or not Path(orig_audio_path_str).is_file():
                raise HTTPException(status_code=409, detail="原任務的音訊檔不存在（已刪除），無法重跑")
            # 環境檢查延後到最終 engines／diarization 覆寫皆解析完成後執行。
        else:
            orig_raw_asr_path = _resolve_job_raw_asr_path(original)
            if orig_raw_asr_path is None:
                raise HTTPException(status_code=409, detail="原任務的 raw_asr.json 不存在，無法重跑")
            try:
                parsed_raw_asr = read_raw_asr(orig_raw_asr_path)
            except (RawAsrValidationError, ValueError, OSError) as exc:
                raise HTTPException(status_code=409, detail=f"原任務的 raw_asr.json 格式無效：{exc}") from exc
            raw_asr_diarization = parsed_raw_asr.diarization_backend or None
            for eng_key in (parsed_raw_asr.engines or {}).keys():
                if eng_key not in raw_engines_order:
                    raw_engines_order.append(eng_key)
            for seg in parsed_raw_asr.segments or []:
                for eng_key in (seg.results or {}).keys():
                    if eng_key not in raw_engines_order:
                        raw_engines_order.append(eng_key)

        # ── 跨階段參數解析與驗證（400）────────────────────────────────────────
        created_by: str = _resolve_actor(x_meeting_user, cfg) or params.get("created_by", "system")

        if "domain" in fields_set:
            if body is not None and body.domain is not None and body.domain.strip():
                try:
                    dom = validate_domain_name(body.domain)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            else:
                dom = _effective_domain(cfg)
        else:
            dom = params.get("domain") or original.get("domain_tag") or _effective_domain(cfg)

        default_no_summary = _pl.no_summary if _pl and _pl.no_summary is not None else True
        if "no_summary" in fields_set and body is not None:
            no_summary = bool(body.no_summary) if body.no_summary is not None else default_no_summary
        elif "no_summary" in params and params["no_summary"] is not None:
            no_summary = bool(params["no_summary"])
        else:
            no_summary = default_no_summary

        default_no_correction = _pl.no_correction if _pl and _pl.no_correction is not None else False
        if "no_correction" in fields_set and body is not None:
            no_correction = bool(body.no_correction) if body.no_correction is not None else default_no_correction
        elif "no_correction" in params and params["no_correction"] is not None:
            no_correction = bool(params["no_correction"])
        else:
            no_correction = default_no_correction

        default_docx = _pl.docx if _pl and _pl.docx is not None else False
        if "docx" in fields_set and body is not None:
            docx_flag = bool(body.docx) if body.docx is not None else default_docx
        elif "docx" in params and params["docx"] is not None:
            docx_flag = bool(params["docx"])
        else:
            docx_flag = default_docx

        if "local_only" in fields_set and body is not None:
            local_only = bool(body.local_only) if body.local_only is not None else False
        else:
            local_only = bool(params.get("local_only", False))

        if "correction_llm" in fields_set and body is not None:
            correction_llm_spec: str | None = (
                (body.correction_llm.strip() or None) if body.correction_llm is not None else None
            )
        else:
            raw_c = params.get("correction_llm")
            correction_llm_spec = (raw_c.strip() or None) if isinstance(raw_c, str) else None

        if "summary_llm" in fields_set and body is not None:
            summary_llm_spec: str | None = (
                (body.summary_llm.strip() or None) if body.summary_llm is not None else None
            )
        else:
            raw_s = params.get("summary_llm")
            summary_llm_spec = (raw_s.strip() or None) if isinstance(raw_s, str) else None

        pipeline_correction_llm = _pl.correction_llm if _pl else None
        pipeline_summary_llm = _pl.summary_llm if _pl else None
        effective_correction_llm: str | None = (
            None
            if no_correction
            else (
                correction_llm_spec
                or pipeline_correction_llm
                or getattr(cfg, "correction_llm", None)
                or getattr(cfg, "llm", None)
            )
        )
        effective_summary_llm: str | None = (
            None
            if no_summary
            else (
                summary_llm_spec
                or pipeline_summary_llm
                or getattr(cfg, "summary_llm", None)
                or getattr(cfg, "llm", None)
            )
        )

        privacy = "local-only" if local_only else (getattr(cfg, "privacy", None) or "allow-cloud")
        from pipeline.summary_method import layer
        raw_options = (body.summary_options if "summary_options" in fields_set
                       else layer(params.get("summary_llm"), params.get("summary_options")))
        explicit_options, options = _summary_options(
            cfg, effective_summary_llm, summary_llm_spec, raw_options, disabled=no_summary)
        _validate_llm_specs_and_privacy(
            cfg,
            privacy=privacy,
            correction_llm=effective_correction_llm,
            summary_llm=effective_summary_llm,
            no_summary=no_summary,
            require_summary_in_local_only=True,
        )

        # 驗證明確傳入的跨階段欄位
        parsed_body_engines: list[str] | None = None
        if "engines" in fields_set and body is not None and body.engines is not None:
            parsed_body_engines = _validate_mac_engines(body.engines)

        if "engine_concurrency" in fields_set and body is not None and body.engine_concurrency is not None:
            if body.engine_concurrency <= 0:
                raise HTTPException(status_code=400, detail="engine_concurrency 須為正整數")

        validated_body_diarization: str | None = None
        if "diarization" in fields_set and body is not None and body.diarization is not None and body.diarization.strip():
            validated_body_diarization = _validate_diarization_backend(body.diarization)

        validated_body_el: dict[str, str | None] | None = None
        if "engine_languages" in fields_set and body is not None and body.engine_languages is not None:
            try:
                validated_body_el = validate_engine_languages(
                    body.engine_languages,
                    allow_none_values=True,
                    prefix="engine_languages",
                    asr_profiles=getattr(cfg, "asr_providers", {}),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        # ── 依階段解析最終參數 ────────────────────────────────────────────
        new_kind: Literal["recording", "raw_asr"] = (
            "recording" if effective_stage == "from_audio" else "raw_asr"
        )

        def _resolve_timing_engine(
            allowed_engines: list[str],
            error_detail_fn: Callable[[str], str],
        ) -> str:
            default_te = _pl.timing_engine if _pl and _pl.timing_engine else "cohere"
            fallback_te = (
                default_te
                if (not allowed_engines or default_te in allowed_engines)
                else allowed_engines[0]
            )
            if "timing_engine" in fields_set and body is not None:
                timing_input = body.timing_engine.strip() if body.timing_engine is not None else ""
                resolved_te = timing_input or fallback_te
            elif params.get("timing_engine"):
                resolved_te = str(params["timing_engine"]).strip()
            else:
                resolved_te = fallback_te
            if allowed_engines and resolved_te not in allowed_engines:
                raise HTTPException(status_code=400, detail=error_detail_fn(resolved_te))
            return resolved_te

        rerun_engines: list[str] = []
        rerun_diarization: str = ""
        rerun_concurrency: int = 3
        rerun_engine_languages: dict[str, str] | None = None
        raw_diarization_out: str | None = None

        if new_kind == "recording":
            if parsed_body_engines is not None:
                rerun_engines = parsed_body_engines
            elif "engines" not in fields_set and params.get("engines"):
                rerun_engines = [str(e).strip() for e in params["engines"] if str(e).strip()]
            else:
                rerun_engines = list(_pl.engines) if _pl and _pl.engines else ["cohere", "breeze", "qwen3"]

            timing_engine = _resolve_timing_engine(
                rerun_engines,
                lambda te: f"timing_engine（{te!r}）必須在本次啟用的 engines（{', '.join(rerun_engines)}）內",
            )

            if validated_body_diarization is not None:
                rerun_diarization = validated_body_diarization
            elif "diarization" in fields_set:
                rerun_diarization = _pl.diarization if _pl and _pl.diarization else "nemotron3"
            elif params.get("diarization"):
                rerun_diarization = _validate_diarization_backend(str(params["diarization"]))
            else:
                rerun_diarization = _pl.diarization if _pl and _pl.diarization else "nemotron3"

            if "engine_concurrency" in fields_set and body is not None and body.engine_concurrency is not None:
                rerun_concurrency = int(body.engine_concurrency)
            elif "engine_concurrency" in fields_set:
                rerun_concurrency = int(_pl.engine_concurrency if _pl and _pl.engine_concurrency else 3)
            elif params.get("engine_concurrency") is not None:
                rerun_concurrency = int(params["engine_concurrency"])
                if rerun_concurrency <= 0:
                    raise HTTPException(status_code=400, detail="engine_concurrency 須為正整數")
            else:
                rerun_concurrency = int(_pl.engine_concurrency if _pl and _pl.engine_concurrency else 3)

            if "engine_languages" in fields_set:
                if validated_body_el is None:
                    rerun_engine_languages = (
                        dict(_pl.engine_languages) if _pl and _pl.engine_languages else None
                    )
                else:
                    cleaned_el = {k: v for k, v in validated_body_el.items() if v is not None}
                    rerun_engine_languages = cleaned_el or None
            elif "engine_languages" in params:
                rerun_engine_languages = params["engine_languages"]
            else:
                rerun_engine_languages = (
                    dict(_pl.engine_languages) if _pl and _pl.engine_languages else None
                )
        else:
            raw_diarization_out = raw_asr_diarization or params.get("diarization")
            timing_engine = _resolve_timing_engine(
                raw_engines_order,
                lambda te: (
                    f"計時引擎 {te!r} 不在原轉錄結果可用引擎清單內"
                    f"（可用引擎：{', '.join(raw_engines_order)}）"
                ),
            )

        default_lang: str | None = (
            (_pl.language if _pl and _pl.language else "zh")
            if new_kind == "recording"
            else (_pl.language if _pl else None)
        )
        if "language" in fields_set and body is not None:
            lang_input = body.language.strip() if body.language is not None else ""
            language: str | None = lang_input or default_lang
        elif "language" in params:
            language = params["language"]
        else:
            language = default_lang
        rerun_language: str = language or "zh"

        if new_kind == "recording":
            _validate_asr_engines_and_privacy(cfg, rerun_engines, privacy=privacy)
            env_ok, env_missing = _effective_mac_env_check(rerun_engines, rerun_diarization)
            if not env_ok:
                raise HTTPException(
                    status_code=503,
                    detail=_format_env_not_ready_detail(env_missing),
                )

        if "speakers" in fields_set and body is not None:
            speakers: str | None = (body.speakers.strip() or None) if body.speakers is not None else None
        else:
            speakers = params.get("speakers")
        effective_diarization_out = rerun_diarization if new_kind == "recording" else raw_diarization_out
        if effective_diarization_out == "none":
            speakers = None

        # ── 建立新任務目錄並複製所需輸入（失敗時清理暫存目錄）────────────────
        new_job_id = str(_uuid_module.uuid4())
        new_base_dir = _effective_jobs_base() / new_job_id
        new_base_dir.mkdir(parents=True, exist_ok=True)
        new_audio_path: Path | None = None

        if new_kind == "recording":
            assert orig_audio_path_str is not None
            new_audio_suffix = Path(orig_audio_path_str).suffix
            new_audio_path = new_base_dir / f"audio{new_audio_suffix}"
            try:
                shutil.copy2(orig_audio_path_str, new_audio_path)
            except Exception as exc:
                shutil.rmtree(new_base_dir, ignore_errors=True)
                raise HTTPException(status_code=500, detail=f"音訊複製失敗：{exc}") from exc
            new_raw_asr_path = new_base_dir / f"{new_audio_path.stem}_raw_asr.json"  # 佔位符；轉錄後才產生
        else:
            assert orig_raw_asr_path is not None
            new_raw_asr_path = new_base_dir / "raw_asr.json"
            try:
                shutil.copy2(orig_raw_asr_path, new_raw_asr_path)
            except Exception as exc:
                shutil.rmtree(new_base_dir, ignore_errors=True)
                raise HTTPException(status_code=500, detail=f"raw_asr 複製失敗：{exc}") from exc

        # ── 保存建單參數到新任務（沿用原標題不加後綴，並寫入來源追溯）──────────
        new_req_params_dict: dict[str, Any] = {
            "timing_engine": timing_engine,
            "speakers": speakers,
            "language": language,
            "no_summary": no_summary,
            "no_correction": no_correction,
            "docx": docx_flag,
            "correction_llm": correction_llm_spec,
            **({"summary_options": explicit_options} if explicit_options else {}),
            "summary_llm": summary_llm_spec,
            "local_only": local_only,
            "domain": dom,
            "created_by": created_by,
            "kind": new_kind,
            "parent_job_id": job_id,
            "rerun_stage": effective_stage,
        }
        if new_kind == "recording":
            new_req_params_dict.update({
                "engines": rerun_engines,
                "diarization": rerun_diarization,
                "engine_concurrency": rerun_concurrency,
                "engine_languages": rerun_engine_languages,
            })
        else:
            raw_engines_out = raw_engines_order or params.get("engines")
            if raw_engines_out:
                new_req_params_dict["engines"] = raw_engines_out
            if raw_diarization_out:
                new_req_params_dict["diarization"] = raw_diarization_out
        new_req_params_json = json.dumps(new_req_params_dict, ensure_ascii=False)

        orig_title = original.get("title")
        orig_duration = original.get("audio_duration_sec")
        try:
            j_repo2 = open_job_repo(j_url)
            j_repo2.create_job(
                new_job_id,
                audio_uri=new_audio_path.name if new_audio_path is not None else new_raw_asr_path.name,
                domain_tag=dom,
                raw_asr_path=str(new_raw_asr_path),
                job_status="queued",
                request_params=new_req_params_json,
                title=orig_title,
                audio_path=str(new_audio_path) if new_audio_path is not None else None,
                audio_duration_sec=orig_duration,
                kind=new_kind,
            )
            j_repo2.close()
        except Exception as exc:
            if new_audio_path is not None:
                new_audio_path.unlink(missing_ok=True)
            shutil.rmtree(new_base_dir, ignore_errors=True)
            raise HTTPException(status_code=500, detail=f"新任務記錄建立失敗：{exc}") from exc

        import_request = ImportRawRequest(
            raw_asr_path=new_raw_asr_path,
            output_dir=new_base_dir,
            timing_engine=timing_engine,
            speakers=speakers,
            language=language,
            no_summary=no_summary,
            effective_summary_llm=effective_summary_llm,
            summary_options=options,
            effective_correction_llm=effective_correction_llm,
            no_correction=no_correction or (effective_correction_llm is None),
            domain=dom,
            glossary_url=_effective_glossary_url(cfg),
            profiles=getattr(cfg, "providers", {}),
            llama_manager=llama_manager,
            jobs_db_url=j_url,
            created_by=created_by,
            privacy=privacy,
            agy_model=getattr(cfg, "agy_model", None) if not effective_summary_llm else None,
            docx=docx_flag,
            json_output=True,
            job_id=new_job_id,
            skip_job_creation=True,
        )

        from pipeline.cancellation import CancelToken  # noqa: PLC0415

        rerun_handle = _ActiveTaskHandle(
            queue_id=new_job_id,
            job_id=new_job_id,
            kind="job",
            token=CancelToken(),
            state="queued",
        )

        # 僅 from_audio（recording）需要前置轉錄步驟；from_fusion 直接跳過 ASR
        rerun_pre_fn: "Callable[..., None] | None" = None
        rerun_pre_warnings: list[str] = []
        if new_kind == "recording":
            assert new_audio_path is not None
            _rerun_audio = new_audio_path
            _rerun_engines = rerun_engines
            _rerun_diarization = rerun_diarization
            _rerun_concurrency = rerun_concurrency
            _rerun_language = rerun_language
            _rerun_import_request = import_request

            _rerun_glossary_url = _effective_glossary_url(cfg)
            _rerun_domain = dom
            _rerun_engine_languages = rerun_engine_languages
            _rerun_on_diarized = _make_voiceprint_on_diarized(
                job_id=new_job_id,
                job_dir=new_base_dir,
                diarization=_rerun_diarization,
                language=_rerun_language,
                import_request=_rerun_import_request,
                jobs_db_url_local=j_url,
                warnings_out=rerun_pre_warnings,
            )

            def _rerun_pre_transcribe(progress: "Callable[..., None] | None" = None) -> None:
                _release_llama_for_cuda_transcription(_rerun_engines, _rerun_diarization)
                _rerun_import_request.raw_asr_path = _invoke_transcribe(
                    _effective_transcribe(),
                    audio_path=_rerun_audio,
                    output_dir=new_base_dir,
                    engines=_rerun_engines,
                    diarization=_rerun_diarization,
                    language=_rerun_language,
                    engine_concurrency=_rerun_concurrency,
                    glossary_url=_rerun_glossary_url,
                    domain=_rerun_domain,
                    progress=progress,
                    engine_languages=_rerun_engine_languages,
                    on_diarized=_rerun_on_diarized,
                    cancel_token=rerun_handle.token,
                )

            rerun_pre_fn = _rerun_pre_transcribe

        def _task() -> None:
            _run_job_task(
                new_job_id,
                import_request,
                j_url,
                pre_import_fn=rerun_pre_fn,
                pre_warnings=rerun_pre_warnings,
                handle=rerun_handle,
            )

        _enqueue_job(new_job_id, _task, handle=rerun_handle)

        return CreateJobAcceptedResponse(job_id=new_job_id, job_status="queued")

    # ── POST /api/v1/jobs/{id}/cancel ─────────────────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/cancel",
        response_model=CancelJobResponse,
        status_code=202,
        responses={
            404: {"description": "任務不存在"},
            409: {"description": "任務已完成或已終止結束"},
        },
    )
    def cancel_job(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> CancelJobResponse:
        """手動停止排隊中或執行中的主任務（建單或重跑）。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        token_to_cancel: Any = None
        action: Literal[
            "none",
            "cancelled_queued",
            "cancelling_running",
            "already_cancelling",
            "already_committed",
        ] = "none"

        with _queue_lock:
            handle = _handles.get(job_id)
            if handle is not None:
                if handle.state == "queued":
                    handle.state = "cancelled"
                    if job_id in _queued_job_ids:
                        _queued_job_ids.remove(job_id)
                    _handles.pop(job_id, None)
                    token_to_cancel = handle.token
                    action = "cancelled_queued"
                elif handle.state == "running":
                    handle.state = "cancelling"
                    handle.retry_info = None
                    token_to_cancel = handle.token
                    action = "cancelling_running"
                elif handle.state == "cancelling":
                    action = "already_cancelling"
                elif handle.state == "committed":
                    action = "already_committed"

        if action == "already_committed":
            raise HTTPException(status_code=409, detail="任務已完成")

        if action == "already_cancelling":
            return CancelJobResponse(job_id=job_id, job_status="cancelling")

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)

        if action == "cancelled_queued":
            if token_to_cancel is not None:
                token_to_cancel.cancel()
            j_repo_c = open_job_repo(j_url)
            try:
                j_repo_c.update_job_finished(
                    job_id,
                    "cancelled",
                    error_message="使用者已手動停止處理",
                )
            finally:
                _close_quietly(j_repo_c)
            _invalidate_system_status_cache()
            return CancelJobResponse(job_id=job_id, job_status="cancelled")

        if action == "cancelling_running":
            if token_to_cancel is not None:
                token_to_cancel.cancel()
            j_repo_r = open_job_repo(j_url)
            try:
                j_repo_r.update_job_cancelling(job_id)
            finally:
                _close_quietly(j_repo_r)
            _invalidate_system_status_cache()
            return CancelJobResponse(job_id=job_id, job_status="cancelling")

        # 記憶體中無活躍 handle：檢查 DB 狀態判定 404 / 409 / queued 取消
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
        finally:
            _close_quietly(j_repo)

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        db_status = record.get("job_status", "")
        norm_status = "llm_done" if db_status in _LEGACY_DONE_STATUSES else db_status
        if db_status == "cancelling":
            return CancelJobResponse(job_id=job_id, job_status="cancelling")
        if norm_status in ("llm_done", "human_reviewed"):
            raise HTTPException(status_code=409, detail="任務已完成")
        if db_status == "cancelled":
            raise HTTPException(status_code=409, detail="任務已停止")
        if db_status == "failed":
            raise HTTPException(status_code=409, detail="任務已失敗結束")
        if db_status == "queued":
            j_repo_q = open_job_repo(j_url)
            try:
                j_repo_q.update_job_finished(
                    job_id,
                    "cancelled",
                    error_message="使用者已手動停止處理",
                )
            finally:
                _close_quietly(j_repo_q)
            return CancelJobResponse(job_id=job_id, job_status="cancelled")
        raise HTTPException(status_code=409, detail="任務無法停止")

    # ── POST /api/v1/jobs/{id}/summarize ──────────────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/summarize",
        response_model=SummarizeJobAcceptedResponse,
        status_code=202,
        responses={
            400: {"description": "LLM 服務設定無效或違反 local-only 隱私限制"},
            404: {"description": "任務不存在"},
            409: {"description": "任務狀態不符、已有總結、缺少或外部逐字稿，或已有補產進行中"},
        },
    )
    def summarize_job(
        job_id: str,
        body: SummarizeJobRequest | None = Body(default=None),
        _auth: None = Depends(_check_auth),
    ) -> SummarizeJobAcceptedResponse:
        """為已完成且尚無會議總結的任務單獨排入補產會議總結。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        from pipeline.llm.registry import parse_provider  # noqa: PLC0415

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)

        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
        finally:
            j_repo.close()

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        force = bool(body.force) if body is not None else False
        resolved_files = _resolve_job_files(record)
        ok_prereq, prereq_reason, transcript_path = _check_summarize_prereqs(
            record,
            set(resolved_files.keys()),
            allow_existing=force,
        )
        if not ok_prereq or transcript_path is None:
            raise HTTPException(
                status_code=409,
                detail=prereq_reason or "此任務目前無法補產會議總結",
            )

        req_params = _parse_json_dict(record.get("request_params"))
        orig_local_only = bool(req_params.get("local_only", False))
        privacy = (
            "local-only"
            if (orig_local_only or getattr(cfg, "privacy", None) == "local-only")
            else "allow-cloud"
        )

        pl = getattr(cfg, "pipeline", None)
        effective_summary_llm = _resolve_summary_llm_spec(
            cfg, body.summary_llm if body is not None else None
        )

        _, options = _summary_options(cfg, effective_summary_llm,
                                      body.summary_llm if body else None,
                                      body.summary_options if body else None)
        if body is not None and body.docx is not None:
            effective_docx = bool(body.docx)
        elif pl is not None and getattr(pl, "docx", None) is not None:
            effective_docx = bool(pl.docx)
        else:
            effective_docx = False

        if effective_summary_llm:
            try:
                provider = parse_provider(
                    effective_summary_llm,
                    **({"summary_options": options} if options else {}),
                    purpose="summary",
                    profiles=getattr(cfg, "providers", {}),
                    llama_manager=llama_manager,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"總結 LLM 服務設定無效：{exc}") from exc
            if privacy == "local-only" and provider.locality == "cloud":
                raise HTTPException(
                    status_code=400,
                    detail=f"local-only 模式下不允許使用雲端模型（{effective_summary_llm}）",
                )
            agy_model = None
        else:
            if privacy == "local-only":
                raise HTTPException(
                    status_code=400,
                    detail="local-only 模式下尚未設定本機總結 LLM 服務，請先至設定頁指定模型",
                )
            provider = None
            agy_model = getattr(cfg, "agy_model", None)

        from pipeline.cancellation import CancelToken, CancelledError  # noqa: PLC0415

        if record.get("summary_status") in ("queued", "running", "cancelling"):
            raise HTTPException(status_code=409, detail="此任務已有會議總結正在排隊或產生中")

        sum_qid = _summarize_queue_id(job_id)
        token = CancelToken()
        handle = _ActiveTaskHandle(
            queue_id=sum_qid,
            job_id=job_id,
            kind="summarize",
            token=token,
            state="queued",
        )

        with _queue_lock:
            existing = _summary_tasks.get(job_id)
            existing_handle = _handles.get(sum_qid)
            if (
                (existing is not None and existing.status in ("queued", "running", "cancelling"))
                or (
                    existing_handle is not None
                    and existing_handle.state in ("queued", "running", "cancelling", "committed")
                )
            ):
                raise HTTPException(status_code=409, detail="此任務已有會議總結正在排隊或產生中")
            _handles[sum_qid] = handle
            _summary_tasks[job_id] = _SummaryTaskState(
                status="queued",
                summary_llm_spec=effective_summary_llm,
            )

        try:
            j_repo_q = open_job_repo(j_url)
            try:
                j_repo_q.update_summary_status(job_id, "queued", None)
            finally:
                _close_quietly(j_repo_q)
        except Exception as exc:
            with _queue_lock:
                if _handles.get(sum_qid) is handle:
                    _handles.pop(sum_qid, None)
                _summary_tasks.pop(job_id, None)
            raise HTTPException(status_code=500, detail=f"資料庫更新失敗：{exc}") from exc

        def _persist_summary_state(
            status_val: str | None,
            err_val: str | None = None,
            *,
            only_if_status: Any = None,
        ) -> None:
            try:
                repo_tmp = open_job_repo(j_url)
                try:
                    repo_tmp.update_summary_status(
                        job_id, status_val, err_val, only_if_status=only_if_status
                    )
                finally:
                    _close_quietly(repo_tmp)
            except Exception:
                pass

        def _run_summarize() -> None:
            with _queue_lock:
                if handle.state != "running" or handle.token.is_cancelled:
                    skip_run = True
                else:
                    skip_run = False
                    if job_id in _summary_tasks:
                        _summary_tasks[job_id].status = "running"
                        _summary_tasks[job_id].error = None
            if skip_run:
                _persist_summary_state("cancelled", "使用者已手動停止處理")
                with _queue_lock:
                    _summary_tasks.pop(job_id, None)
                    handle.retry_info = None
                    handle.state = "finished"
                return

            _persist_summary_state("running", None, only_if_status="queued")
            if handle.token.is_cancelled:
                _persist_summary_state("cancelled", "使用者已手動停止處理")
                with _queue_lock:
                    _summary_tasks.pop(job_id, None)
                    handle.retry_info = None
                    handle.state = "finished"
                return

            def _on_attempt(progress: Any) -> None:
                info = _build_retry_info(progress, time.monotonic())
                with _queue_lock:
                    if handle.state in ("running", "cancelling"):
                        handle.retry_info = info

            def _before_commit() -> bool:
                with _queue_lock:
                    if handle.state != "running" or handle.token.is_cancelled:
                        return False
                    handle.state = "committed"
                    handle.retry_info = None
                    return True

            try:
                import pipeline.summarizer as _summarizer  # noqa: PLC0415
                from pipeline.outputs import summary_path_for  # noqa: PLC0415

                target = summary_path_for(transcript_path)
                default_gen = getattr(
                    _summarizer,
                    "_DEFAULT_GENERATE_MEETING_SUMMARY",
                    _summarizer.generate_meeting_summary,
                )
                if _summarizer.generate_meeting_summary is not default_gen:
                    ok_legacy = _summarizer.generate_meeting_summary(
                        transcript_path,
                        target,
                        agy_model=agy_model,
                        provider=provider,
                    )
                    if not _before_commit():
                        target.unlink(missing_ok=True)
                        target.with_name(target.name + ".tmp").unlink(missing_ok=True)
                        res = _summarizer.SummaryResult(
                            ok=False,
                            cancelled=True,
                            error="使用者已手動停止處理",
                        )
                    elif ok_legacy:
                        res = _summarizer.SummaryResult(ok=True)
                    else:
                        res = _summarizer.SummaryResult(
                            ok=False,
                            cancelled=False,
                            error="產生會議總結失敗，請確認模型設定與服務連線後重試",
                        )
                else:
                    res = _summarizer.run_meeting_summary(
                        transcript_path,
                        target,
                        agy_model=agy_model,
                        provider=provider,
                        cancel_token=handle.token,
                        on_attempt=_on_attempt,
                        before_commit=_before_commit,
                    )

                if res.cancelled:
                    cancel_reason = res.error or "使用者已手動停止處理"
                    _persist_summary_state("cancelled", cancel_reason)
                    with _queue_lock:
                        _summary_tasks.pop(job_id, None)
                        handle.retry_info = None
                        handle.state = "finished"
                    return

                if not res.ok:
                    fail_reason = res.error or "產生會議總結失敗，請確認模型設定與服務連線後重試"
                    _persist_summary_state("failed", fail_reason)
                    with _queue_lock:
                        _summary_tasks[job_id] = _SummaryTaskState(
                            status="failed",
                            error=fail_reason,
                        )
                        handle.retry_info = None
                        handle.state = "finished"
                    return

                if effective_docx:
                    from pipeline.import_service import _convert_to_docx  # noqa: PLC0415

                    _docx_warnings: list[str] = []
                    _convert_to_docx(
                        target,
                        json_output=True,
                        log_fn=lambda msg: print(msg, file=sys.stderr),
                        warnings=_docx_warnings,
                    )
                    if _docx_warnings:
                        w_repo = open_job_repo(j_url)
                        try:
                            w_repo.append_job_warnings(job_id, _docx_warnings)
                        finally:
                            _close_quietly(w_repo)

                _persist_summary_state(None, None)
                with _queue_lock:
                    _summary_tasks.pop(job_id, None)
                    handle.retry_info = None
                    handle.state = "finished"
            except CancelledError as exc:
                cancel_reason = str(exc) or "使用者已手動停止處理"
                _persist_summary_state("cancelled", cancel_reason)
                with _queue_lock:
                    _summary_tasks.pop(job_id, None)
                    handle.retry_info = None
                    handle.state = "finished"
            except Exception as exc:  # noqa: BLE001
                if handle.token.is_cancelled:
                    _persist_summary_state("cancelled", "使用者已手動停止處理")
                    with _queue_lock:
                        _summary_tasks.pop(job_id, None)
                        handle.retry_info = None
                        handle.state = "finished"
                else:
                    err_msg = str(exc) or "產生會議總結時發生未預期錯誤"
                    _persist_summary_state("failed", err_msg)
                    with _queue_lock:
                        _summary_tasks[job_id] = _SummaryTaskState(
                            status="failed",
                            error=err_msg,
                        )
                        handle.retry_info = None
                        handle.state = "finished"

        try:
            _enqueue_job(sum_qid, _run_summarize, handle=handle)
        except Exception:
            with _queue_lock:
                if _handles.get(sum_qid) is handle:
                    _handles.pop(sum_qid, None)
                _summary_tasks.pop(job_id, None)
            _persist_summary_state(None, None)
            raise

        return SummarizeJobAcceptedResponse(job_id=job_id, summary_status="queued")

    # ── POST /api/v1/jobs/{id}/summarize/cancel ───────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/summarize/cancel",
        response_model=CancelSummarizeResponse,
        status_code=202,
        responses={
            404: {"description": "任務不存在"},
            409: {"description": "會議總結已完成、已停止或目前無進行中之總結任務"},
        },
    )
    def cancel_summarize_job(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> CancelSummarizeResponse:
        """手動停止排隊中或執行中的單獨補產會議總結工作。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        sum_qid = _summarize_queue_id(job_id)
        token_to_cancel: Any = None
        action: Literal[
            "none",
            "cancelled_queued",
            "cancelling_running",
            "already_cancelling",
            "already_committed",
        ] = "none"

        with _queue_lock:
            handle = _handles.get(sum_qid)
            if handle is not None:
                if handle.state == "queued":
                    handle.state = "cancelled"
                    if sum_qid in _queued_job_ids:
                        _queued_job_ids.remove(sum_qid)
                    _handles.pop(sum_qid, None)
                    _summary_tasks.pop(job_id, None)
                    token_to_cancel = handle.token
                    action = "cancelled_queued"
                elif handle.state == "running":
                    handle.state = "cancelling"
                    handle.retry_info = None
                    if job_id in _summary_tasks:
                        _summary_tasks[job_id].status = "cancelling"
                    token_to_cancel = handle.token
                    action = "cancelling_running"
                elif handle.state == "cancelling":
                    action = "already_cancelling"
                elif handle.state == "committed":
                    action = "already_committed"

        if action == "already_committed":
            raise HTTPException(status_code=409, detail="會議總結已完成")

        if action == "already_cancelling":
            return CancelSummarizeResponse(job_id=job_id, summary_status="cancelling")

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)

        if action == "cancelled_queued":
            if token_to_cancel is not None:
                token_to_cancel.cancel()
            j_repo_c = open_job_repo(j_url)
            try:
                j_repo_c.update_summary_status(job_id, "cancelled", "使用者已手動停止處理")
            finally:
                _close_quietly(j_repo_c)
            _invalidate_system_status_cache()
            return CancelSummarizeResponse(job_id=job_id, summary_status="cancelled")

        if action == "cancelling_running":
            if token_to_cancel is not None:
                token_to_cancel.cancel()
            j_repo_r = open_job_repo(j_url)
            try:
                j_repo_r.update_summary_status(
                    job_id,
                    "cancelling",
                    None,
                    only_if_status=("queued", "running"),
                )
            finally:
                _close_quietly(j_repo_r)
            _invalidate_system_status_cache()
            return CancelSummarizeResponse(job_id=job_id, summary_status="cancelling")

        # 記憶體中無活躍 handle：檢查 DB 狀態判定 404 或 409
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
        finally:
            _close_quietly(j_repo)

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        db_sum_status = record.get("summary_status")
        if db_sum_status == "cancelling":
            return CancelSummarizeResponse(job_id=job_id, summary_status="cancelling")
        if db_sum_status == "cancelled":
            raise HTTPException(status_code=409, detail="會議總結已停止")
        if db_sum_status == "failed":
            raise HTTPException(status_code=409, detail="會議總結已失敗結束")
        if "summary" in _resolve_job_files(record):
            raise HTTPException(status_code=409, detail="會議總結已完成")
        raise HTTPException(status_code=409, detail="目前沒有進行中的會議總結任務")

    def _validate_diarization_backend(raw_value: str) -> str:
        """驗證並修剪說話者辨識後端名稱；空值或未知後端時拋出 400 HTTPException。"""
        from pipeline.diarization_backends import list_backends  # noqa: PLC0415

        cleaned = raw_value.strip()
        valid_backends = list_backends()
        if not cleaned or cleaned not in valid_backends:
            raise HTTPException(
                status_code=400,
                detail=f"未知的說話者辨識後端：{cleaned!r}；可用後端：{', '.join(valid_backends)}",
            )
        return cleaned

    def _validate_mac_engines(raw_items: Any) -> list[str]:
        """解析、去重並驗證本機與已設定 ``asr:<name>`` 引擎清單。"""
        from pipeline.asr_settings import validate_asr_engines  # noqa: PLC0415
        try:
            return validate_asr_engines(raw_items, getattr(_resolve_config(), "asr_providers", {}))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _validate_asr_engines_and_privacy(
        cfg: Any,
        engines: list[str],
        *,
        privacy: str,
    ) -> None:
        """對最終有效引擎組合執行共用存在性檢查與 ASR 隱私守門。"""
        from pipeline.asr_settings import validate_asr_engines, validate_asr_privacy  # noqa: PLC0415
        try:
            validate_asr_engines(engines, getattr(cfg, "asr_providers", {}))
            validate_asr_privacy(engines, getattr(cfg, "asr_providers", {}), privacy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _summary_options(cfg, model, spec, raw, *, disabled=False):
        from pipeline.summary_method import resolve_options, validate_options
        from pipeline.llm.registry import parse_provider
        import json

        if disabled:
            return {}, {}
        try:
            explicit = validate_options(json.loads(raw) if isinstance(raw, str) else raw)
            options = resolve_options(cfg, spec, explicit)
            if options:
                parse_provider(model or "agy", profiles=getattr(cfg, "providers", {}),
                               purpose="summary", summary_options=options)
            return explicit, options
        except (ValueError, OverflowError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail=f"總結設定無效：{exc}") from exc

    def _validate_llm_specs_and_privacy(
        cfg: Any,
        *,
        privacy: str,
        correction_llm: str | None,
        summary_llm: str | None,
        no_summary: bool = True,
        require_summary_in_local_only: bool = False,
    ) -> None:
        """驗證校正／總結 LLM 規格與 local-only 隱私限制，違規時同步拋出 400。"""
        from pipeline.llm.registry import parse_provider  # noqa: PLC0415

        providers = getattr(cfg, "providers", {})
        for label, spec in [
            ("correction_llm", correction_llm),
            ("summary_llm", summary_llm),
        ]:
            if spec:
                try:
                    p = parse_provider(spec, profiles=providers, purpose="summary" if label == "summary_llm" else "correction")
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"{label} 規格不合法：{exc}") from exc
                if privacy == "local-only" and p.locality == "cloud":
                    raise HTTPException(
                        status_code=400,
                        detail=f"local_only=true 下不能使用雲端 Provider（{label}={spec}）",
                    )
        if require_summary_in_local_only and privacy == "local-only" and not no_summary and not summary_llm:
            raise HTTPException(
                status_code=400,
                detail="local-only 模式下尚未設定本機總結 LLM 服務，請先至設定頁指定模型或停用會議總結",
            )

    # ── POST /api/v1/recordings ───────────────────────────────────────────

    @app.post(
        "/api/v1/recordings",
        response_model=CreateJobAcceptedResponse,
        status_code=202,
        responses={
            400: {"description": "副檔名不支援或音訊無法解碼"},
            503: {"description": "目前平台轉錄環境未就緒或缺少必要套件"},
            507: {"description": "磁碟空間不足"},
        },
    )
    def create_recording_job(
        audio: UploadFile = File(..., description="音訊檔（.m4a/.mp3/.mp4/.wav）"),
        title: str | None = Form(None, description="錄音標題（選填）"),
        speakers: str | None = Form(None, description='顯示名稱，例如 "SPEAKER_00=王經理"'),
        diarization: str | None = Form(
            None, description="說話者辨識後端覆寫（例如 nemotron3、pyannote-community-1、none）"
        ),
        engines: str | None = Form(
            None, description="逗號分隔的 ASR 引擎組合覆寫（例如 cohere,breeze,qwen3）"
        ),
        timing_engine: str | None = Form(
            None, description="計時引擎覆寫（須在本次啟用的 engines 內）"
        ),
        engine_languages: str | None = Form(
            None, description="各引擎語言覆寫的 JSON 物件（含 asr:<name> 鍵）"
        ),
        engine_concurrency: int | None = Form(
            None, description="ASR 引擎並行數覆寫（正整數）"
        ),
        language: str | None = Form(None),
        no_summary: bool | None = Form(None),
        no_correction: bool | None = Form(None),
        docx: bool | None = Form(None),
        correction_llm: str | None = Form(None),
        summary_llm: str | None = Form(None),
        summary_options: str | None = Form(None),
        local_only: bool = Form(False),
        domain_override: str | None = Form(None, alias="domain"),
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> CreateJobAcceptedResponse:
        """上傳音訊錄音建立轉錄任務：串流暫存 → ffprobe 驗證 → 保存 → 排入佇列。

        Returns:
            ``{job_id, job_status: "queued"}``
        """
        from pipeline.audio import SUPPORTED_EXTENSIONS  # noqa: PLC0415

        # ── 副檔名驗證（同步 400）─────────────────────────────────────────
        filename = audio.filename or ""
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"不支援的音訊格式：{suffix!r}；支援：{', '.join(sorted(SUPPORTED_EXTENSIONS))}",
            )

        # ── 解析設定 ──────────────────────────────────────────────────────
        cfg = _resolve_config()
        _pl = getattr(cfg, "pipeline", None)

        effective_no_summary: bool = no_summary if no_summary is not None else (
            (_pl.no_summary if _pl and _pl.no_summary is not None else True)
        )
        effective_no_correction: bool = no_correction if no_correction is not None else (
            (_pl.no_correction if _pl and _pl.no_correction is not None else False)
        )
        effective_docx: bool = docx if docx is not None else (
            (_pl.docx if _pl and _pl.docx is not None else False)
        )
        # ── 解析並驗證 engines / timing_engine / diarization / engine_concurrency ──
        if engines is not None:
            effective_engines = _validate_mac_engines(engines.split(","))
        else:
            effective_engines = _pl.engines if _pl and _pl.engines else ["cohere", "breeze", "qwen3"]

        timing_input = timing_engine.strip() if timing_engine is not None else ""
        if timing_input:
            if timing_input not in effective_engines:
                raise HTTPException(
                    status_code=400,
                    detail=f"timing_engine（{timing_input!r}）必須在本次啟用的 engines（{', '.join(effective_engines)}）內",
                )
            effective_timing_engine = timing_input
        else:
            default_timing_engine = _pl.timing_engine if _pl and _pl.timing_engine else "cohere"
            effective_timing_engine = (
                default_timing_engine
                if default_timing_engine in effective_engines
                else effective_engines[0]
            )

        if diarization is not None and diarization.strip():
            effective_diarization = _validate_diarization_backend(diarization)
        else:
            effective_diarization = _pl.diarization if _pl and _pl.diarization else "nemotron3"

        if engine_concurrency is not None:
            if engine_concurrency <= 0:
                raise HTTPException(status_code=400, detail="engine_concurrency 須為正整數")
            effective_concurrency = engine_concurrency
        else:
            effective_concurrency = _pl.engine_concurrency if _pl and _pl.engine_concurrency else 3

        effective_speakers: str | None = None if effective_diarization == "none" else speakers
        effective_language: str = language or (_pl.language if _pl and _pl.language else "zh")
        effective_engine_languages: dict[str, str] | None = (
            dict(_pl.engine_languages) if _pl and _pl.engine_languages else None
        )
        if engine_languages is not None and engine_languages.strip():
            from pipeline.config import validate_engine_languages  # noqa: PLC0415
            try:
                raw_form_languages = json.loads(engine_languages)
                validated_form_languages = validate_engine_languages(
                    raw_form_languages,
                    allow_none_values=True,
                    prefix="engine_languages",
                    asr_profiles=getattr(cfg, "asr_providers", {}),
                )
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"engine_languages 格式無效：{exc}") from exc
            effective_engine_languages = {
                key: value for key, value in (validated_form_languages or {}).items()
                if value is not None
            } or None

        dom = (domain_override or "").strip() or _effective_domain(cfg)
        created_by: str = _resolve_actor(x_meeting_user, cfg)

        correction_input = (correction_llm.strip() or None) if correction_llm is not None else None
        summary_input = (summary_llm.strip() or None) if summary_llm is not None else None
        pipeline_correction_llm = _pl.correction_llm if _pl else None
        pipeline_summary_llm = _pl.summary_llm if _pl else None
        effective_correction_llm: str | None = (
            None
            if effective_no_correction
            else (
                correction_input
                or pipeline_correction_llm
                or getattr(cfg, "correction_llm", None)
                or getattr(cfg, "llm", None)
            )
        )
        effective_summary_llm: str | None = (
            None
            if effective_no_summary
            else (
                summary_input
                or pipeline_summary_llm
                or getattr(cfg, "summary_llm", None)
                or getattr(cfg, "llm", None)
            )
        )

        # ── 隱私檢查（同步 400）───────────────────────────────────────────
        privacy = "local-only" if local_only else (getattr(cfg, "privacy", None) or "allow-cloud")
        explicit_options, options = _summary_options(
            cfg, effective_summary_llm, summary_input, summary_options, disabled=effective_no_summary)
        _validate_llm_specs_and_privacy(
            cfg,
            privacy=privacy,
            correction_llm=effective_correction_llm,
            summary_llm=effective_summary_llm,
        )
        _validate_asr_engines_and_privacy(cfg, effective_engines, privacy=privacy)
        env_ok, env_missing = _effective_mac_env_check(effective_engines, effective_diarization)
        if not env_ok:
            raise HTTPException(
                status_code=503,
                detail=_format_env_not_ready_detail(env_missing),
            )

        # ── 磁碟空間檢查（同步 507）───────────────────────────────────────
        base_jobs_dir = _effective_jobs_base()
        base_jobs_dir.mkdir(parents=True, exist_ok=True)
        content_length: int | None = None
        try:
            cl_header = getattr(audio, "size", None)
            if cl_header:
                content_length = int(cl_header)
        except (TypeError, ValueError):
            pass
        try:
            usage = shutil.disk_usage(base_jobs_dir)
            free = usage.free
            needed = max(1 * 1024 ** 3, (content_length * 2) if content_length else 0)
            if free < needed:
                raise HTTPException(
                    status_code=507,
                    detail=f"磁碟可用空間不足（剩餘 {free // 1024 // 1024} MiB）",
                )
        except HTTPException:
            raise
        except Exception:
            pass  # 無法取得磁碟用量時繼續

        # ── 串流寫入暫存檔 ────────────────────────────────────────────────
        import tempfile  # noqa: PLC0415
        tmp_fd, tmp_name_str = tempfile.mkstemp(prefix="meeting-upload-", suffix=suffix)
        tmp_path = Path(tmp_name_str)
        try:
            with open(tmp_fd, "wb") as fh:
                while True:
                    chunk = audio.file.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"音訊暫存失敗：{exc}") from exc

        # ── ffprobe 驗證（同步 400；驗證失敗時刪除暫存、不建任何記錄）───
        import subprocess  # noqa: PLC0415
        audio_duration: float | None = None
        if ffprobe_fn is not None:
            # 注入的 ffprobe 函式（測試用）
            try:
                audio_duration = ffprobe_fn(tmp_path)
            except Exception as exc:
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail=f"音訊無法解碼：{exc}") from exc
        else:
            try:
                ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
                probe_cmd = [
                    ffprobe_bin, "-v", "quiet", "-print_format", "json",
                    "-show_streams", str(tmp_path),
                ]
                probe_result = subprocess.run(
                    probe_cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                if probe_result.returncode != 0:
                    raise ValueError(probe_result.stderr or "ffprobe 無輸出")
                probe_data = json.loads(probe_result.stdout)
                streams = probe_data.get("streams", [])
                audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
                if not audio_streams:
                    raise ValueError("找不到音訊串流")
                # 取 duration（優先從音訊串流，退回容器 format）
                dur_str = audio_streams[0].get("duration")
                if not dur_str:
                    fmt_dur = probe_data.get("format", {}).get("duration")
                    dur_str = fmt_dur
                if dur_str:
                    audio_duration = float(dur_str)
            except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail=f"音訊驗證失敗（ffprobe 不可用）：{exc}") from exc
            except (ValueError, json.JSONDecodeError, KeyError, OSError) as exc:
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail=f"音訊無法解碼：{exc}") from exc

        # ── 建立任務目錄，移動音訊 ────────────────────────────────────────
        job_id = str(_uuid_module.uuid4())
        job_dir = base_jobs_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        audio_dest = job_dir / f"audio{suffix}"
        try:
            shutil.move(str(tmp_path), str(audio_dest))
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=500, detail=f"音訊儲存失敗：{exc}") from exc

        # ── 建立 request_params（不含金鑰）───────────────────────────────
        req_params_dict: dict[str, Any] = {
            "engines": effective_engines,
            "timing_engine": effective_timing_engine,
            "diarization": effective_diarization,
            "engine_concurrency": effective_concurrency,
            "speakers": effective_speakers,
            "language": effective_language,
            "engine_languages": effective_engine_languages,
            "no_summary": effective_no_summary,
            "no_correction": effective_no_correction,
            "docx": effective_docx,
            "correction_llm": correction_llm,
            **({"summary_options": explicit_options} if explicit_options else {}),
            "summary_llm": summary_llm,
            "local_only": local_only,
            "domain": dom,
            "created_by": created_by,
            "kind": "recording",
        }
        req_params_json = json.dumps(req_params_dict, ensure_ascii=False)
        raw_asr_path_placeholder = job_dir / f"{audio_dest.stem}_raw_asr.json"

        # ── 建立任務記錄（queued）────────────────────────────────────────
        j_url = _effective_jobs_db_url(cfg)
        try:
            from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
            j_repo_init = open_job_repo(j_url)
            j_repo_init.create_job(
                job_id,
                audio_uri=audio_dest.name,
                domain_tag=dom,
                raw_asr_path=str(raw_asr_path_placeholder),
                job_status="queued",
                request_params=req_params_json,
                title=title,
                audio_path=str(audio_dest),
                audio_duration_sec=audio_duration,
                kind="recording",
            )
            j_repo_init.close()
        except Exception as exc:
            audio_dest.unlink(missing_ok=True)
            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(status_code=500, detail=f"任務記錄建立失敗：{exc}") from exc

        # ── 組裝 ImportRawRequest ─────────────────────────────────────────
        from pipeline.import_service import ImportRawRequest  # noqa: PLC0415
        import_request = ImportRawRequest(
            raw_asr_path=raw_asr_path_placeholder,
            output_dir=job_dir,
            timing_engine=effective_timing_engine,
            speakers=effective_speakers,
            language=effective_language,
            no_summary=effective_no_summary,
            effective_summary_llm=effective_summary_llm,
            summary_options=options,
            effective_correction_llm=effective_correction_llm,
            no_correction=effective_no_correction or (effective_correction_llm is None),
            domain=dom,
            glossary_url=_effective_glossary_url(cfg),
            profiles=getattr(cfg, "providers", {}),
            llama_manager=llama_manager,
            jobs_db_url=j_url,
            created_by=created_by,
            privacy=privacy,
            agy_model=getattr(cfg, "agy_model", None) if not effective_summary_llm else None,
            docx=effective_docx,
            json_output=True,
            job_id=job_id,
            skip_job_creation=True,
        )

        from pipeline.cancellation import CancelToken  # noqa: PLC0415

        rec_handle = _ActiveTaskHandle(
            queue_id=job_id,
            job_id=job_id,
            kind="job",
            token=CancelToken(),
            state="queued",
        )

        # ── 組裝轉錄前置函式 ─────────────────────────────────────────────
        _rec_glossary_url = _effective_glossary_url(cfg)
        _rec_pre_warnings: list[str] = []
        _rec_on_diarized = _make_voiceprint_on_diarized(
            job_id=job_id,
            job_dir=job_dir,
            diarization=effective_diarization,
            language=effective_language,
            import_request=import_request,
            jobs_db_url_local=j_url,
            warnings_out=_rec_pre_warnings,
        )

        def _pre_transcribe(progress: "Callable[..., None] | None" = None) -> None:
            """錄音 → raw_asr.json（與 CLI meeting transcribe 共用 transcribe_recording）。"""
            _release_llama_for_cuda_transcription(effective_engines, effective_diarization)
            import_request.raw_asr_path = _invoke_transcribe(
                _effective_transcribe(),
                audio_path=audio_dest,
                output_dir=job_dir,
                engines=effective_engines,
                diarization=effective_diarization,
                language=effective_language,
                engine_concurrency=effective_concurrency,
                glossary_url=_rec_glossary_url,
                domain=dom,
                progress=progress,
                engine_languages=effective_engine_languages,
                on_diarized=_rec_on_diarized,
                cancel_token=rec_handle.token,
            )

        def _task() -> None:
            _run_job_task(
                job_id,
                import_request,
                j_url,
                pre_import_fn=_pre_transcribe,
                pre_warnings=_rec_pre_warnings,
                handle=rec_handle,
            )

        _enqueue_job(job_id, _task, handle=rec_handle)

        return CreateJobAcceptedResponse(job_id=job_id, job_status="queued")

    # ── DELETE /api/v1/jobs/{id}/audio ────────────────────────────────────

    @app.delete(
        "/api/v1/jobs/{job_id}/audio",
        status_code=200,
        responses={
            404: {"description": "任務不存在"},
            409: {"description": "任務仍在等待/執行中，無法刪除音訊"},
        },
    )
    def delete_job_audio(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> dict:
        """刪除任務保留的原始音訊檔，並清除資料庫中的 audio_path。

        Returns:
            ``{deleted: true, job_id: "..."}``
        """
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
        finally:
            j_repo.close()

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        job_status = record.get("job_status", "")
        with _queue_lock:
            h_audio = _handles.get(job_id)
            h_audio_active = (
                h_audio is not None
                and h_audio.state in ("queued", "running", "cancelling", "committed")
            )
        if job_status in ("queued", "running", "cancelling") or h_audio_active:
            raise HTTPException(status_code=409, detail="任務仍在等待、執行或停止中，無法刪除音訊")

        audio_path_str = record.get("audio_path")
        if audio_path_str:
            try:
                Path(audio_path_str).unlink(missing_ok=True)
            except Exception:
                pass

        try:
            j_repo2 = open_job_repo(j_url)
            j_repo2.update_job_audio_path(job_id, None)
            j_repo2.close()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"資料庫更新失敗：{exc}") from exc

        return {"deleted": True, "job_id": job_id}

    # ── 共用任務與可播放錄音載入 helper ────────────────────────────────────

    def _load_job_and_playable_audio(
        job_id: str,
    ) -> tuple[dict[str, Any] | None, Path | None]:
        """讀取任務紀錄並解析可播放的原始錄音路徑，確保關閉 repo 連線。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
            audio_path = (
                _resolve_playable_audio_path(record, j_repo)
                if record is not None
                else None
            )
            return record, audio_path
        finally:
            _close_quietly(j_repo)

    # ── GET /api/v1/jobs/{id}/audio ───────────────────────────────────────

    @app.get(
        "/api/v1/jobs/{job_id}/audio",
        responses={
            200: {"description": "任務原始錄音串流（支援 HTTP Range 206）"},
            206: {"description": "部分音訊位元組範圍內容"},
            401: {"description": "未授權或票券無效／已過期"},
            404: {"description": "任務或可播放錄音不存在"},
        },
    )
    def get_job_audio(
        job_id: str,
        request: Request,
        token: str | None = Query(default=None, description="短效單任務音訊存取票券"),
    ) -> Any:
        """串流任務的可播放原始錄音（支援 HTTP Range 206 與安全回溯父任務）。"""
        _check_audio_stream_auth(job_id, request, token)
        record, audio_path = _load_job_and_playable_audio(job_id)

        if record is None or audio_path is None:
            raise HTTPException(status_code=404, detail=f"找不到任務的可播放原始錄音：{job_id}")

        media_type = _AUDIO_MEDIA_TYPES.get(audio_path.suffix.lower())
        if media_type is None:
            raise HTTPException(status_code=404, detail=f"找不到任務的可播放原始錄音：{job_id}")

        headers = {"Content-Disposition": _content_disposition(audio_path.name, download=False)}
        return FileResponse(audio_path, media_type=media_type, headers=headers)

    # ── POST /api/v1/jobs/{id}/audio-token ────────────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/audio-token",
        response_model=AudioTokenResponse,
        responses={
            404: {"description": "任務不存在"},
            409: {"description": "任務無可播放的原始錄音"},
        },
    )
    def create_job_audio_token(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> AudioTokenResponse:
        """簽發綁定單一任務的短效音訊存取票券（供啟用金鑰時瀏覽器 <audio> 串流使用）。"""
        record, audio_path = _load_job_and_playable_audio(job_id)

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")
        if audio_path is None:
            raise HTTPException(status_code=409, detail="此任務無可播放的原始錄音")

        tok, ttl = _issue_audio_token(job_id)
        return AudioTokenResponse(token=tok, expires_in_sec=ttl)

    def _delete_single_job(j_url: str, job_id: str) -> tuple[bool, int, str | None]:
        """安全刪除單筆任務；回傳 ``(ok, http_status_if_failed, reason)``。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        if not job_id or "/" in job_id or "\\" in job_id or ".." in job_id or job_id == ".":
            return False, 404, "任務不存在"

        j_repo = open_job_repo(j_url)
        try:
            with _queue_lock:
                record = j_repo.get_job(job_id)
                if record is None:
                    return False, 404, "任務不存在"

                summary_state = _summary_tasks.get(job_id)
                sum_qid = _summarize_queue_id(job_id)
                main_handle = _handles.get(job_id)
                sum_handle = _handles.get(sum_qid)
                is_active = (
                    record.get("job_status") in ("queued", "running", "cancelling")
                    or record.get("summary_status") in ("queued", "running", "cancelling")
                    or job_id == _running_job_id[0]
                    or job_id in _queued_job_ids
                    or sum_qid == _running_job_id[0]
                    or sum_qid in _queued_job_ids
                    or (main_handle is not None and main_handle.state in ("queued", "running", "cancelling", "committed"))
                    or (sum_handle is not None and sum_handle.state in ("queued", "running", "cancelling", "committed"))
                    or (summary_state is not None and summary_state.status in ("queued", "running", "cancelling"))
                )
                if is_active:
                    return False, 409, "任務仍在排隊、執行中或正在補產會議總結，無法刪除"

                deleted = j_repo.delete_job(job_id)
                if not deleted:
                    return False, 404, "任務不存在"
                _summary_tasks.pop(job_id, None)
        finally:
            _close_quietly(j_repo)

        # 清理 voiceprints.db 中此任務的比對狀態紀錄（不動已確認人物與樣本）
        try:
            vp_repo = _open_voiceprint_repo()
            try:
                vp_repo.delete_job_speaker_voiceprints(job_id)
            finally:
                _close_quietly(vp_repo)
        except Exception:
            pass

        # 安全清理 <jobs_base_dir>/<job_id>/（絕不刪除 symlink 或外部目錄）
        effective_base = _effective_jobs_base().resolve()
        candidate = effective_base / job_id
        if (
            not candidate.is_symlink()
            and candidate.is_dir()
            and candidate.resolve().parent == effective_base
        ):
            shutil.rmtree(candidate, ignore_errors=True)

        return True, 200, None

    # ── DELETE /api/v1/jobs/{job_id} ──────────────────────────────────────

    @app.delete(
        "/api/v1/jobs/{job_id}",
        response_model=DeleteJobResponse,
        status_code=200,
        responses={
            404: {"description": "任務不存在"},
            409: {"description": "任務仍在排隊、執行中或正在補產會議總結，無法刪除"},
        },
    )
    def delete_job(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> DeleteJobResponse:
        """永久刪除單筆任務紀錄與網頁任務專屬產物目錄（不影響外部 CLI 目錄與共用詞庫）。"""
        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        ok, err_status, reason = _delete_single_job(j_url, job_id)
        if not ok:
            raise HTTPException(status_code=err_status, detail=reason or "無法刪除任務")
        return DeleteJobResponse(deleted=True, job_id=job_id)

    # ── POST /api/v1/jobs/batch-delete ────────────────────────────────────

    @app.post(
        "/api/v1/jobs/batch-delete",
        response_model=BatchDeleteJobsResponse,
        status_code=200,
        responses={
            400: {"description": "未提供有效的任務 ID"},
        },
    )
    def batch_delete_jobs(
        body: BatchDeleteJobsRequest,
        _auth: None = Depends(_check_auth),
    ) -> BatchDeleteJobsResponse:
        """批次刪除多筆任務紀錄（採部分成功容錯，回傳已刪與略過明細）。"""
        deduped_ids: list[str] = []
        seen: set[str] = set()
        for raw_id in body.job_ids:
            cleaned = raw_id.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            deduped_ids.append(cleaned)

        if not deduped_ids:
            raise HTTPException(status_code=400, detail="請提供至少一筆有效的任務 ID")

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)

        deleted_ids: list[str] = []
        skipped: list[BatchDeleteSkippedItem] = []
        for jid in deduped_ids:
            ok, _, reason = _delete_single_job(j_url, jid)
            if ok:
                deleted_ids.append(jid)
            else:
                skipped.append(
                    BatchDeleteSkippedItem(
                        job_id=jid,
                        reason=reason or "無法刪除任務",
                    )
                )

        return BatchDeleteJobsResponse(deleted_ids=deleted_ids, skipped=skipped)

    # ── GET /api/v1/jobs ──────────────────────────────────────────────────

    def _check_summarize_prereqs(
        record: dict[str, Any],
        available_files: set[str],
        *,
        allow_existing: bool = False,
    ) -> tuple[bool, str | None, Path | None]:
        """檢核任務是否符合單獨補產或重新生成會議總結的前置條件，並回傳逐字稿路徑。"""
        raw_status = record.get("job_status", "")
        norm_status = "llm_done" if raw_status in _LEGACY_DONE_STATUSES else raw_status
        if norm_status not in ("llm_done", "human_reviewed"):
            return False, "僅限已完成或已審閱的任務可補產會議總結", None

        if not allow_existing and "summary" in available_files:
            return False, "此任務已存在會議總結檔案", None

        transcript_raw = record.get("transcript_path")
        if not transcript_raw:
            return False, "找不到逐字稿檔案，無法產生會議總結", None
        transcript_path = Path(transcript_raw)
        if not transcript_path.is_file():
            return False, "找不到逐字稿檔案，無法產生會議總結", None

        effective_base = _effective_jobs_base().resolve()
        try:
            is_rel = transcript_path.resolve().is_relative_to(effective_base)
        except Exception:  # noqa: BLE001
            is_rel = False
        if not is_rel:
            return False, "外部 CLI 任務不支援透過網頁寫入檔案", None

        if not transcript_path.name.endswith("_transcript.md"):
            return False, f"逐字稿檔名必須以 _transcript.md 結尾：{transcript_path.name}", None

        return True, None, transcript_path

    def _compute_summarize_eligibility(
        record: dict[str, Any], available_files: set[str]
    ) -> tuple[bool, str | None]:
        """判定已完成任務是否可透過網頁補產會議總結。"""
        raw_status = record.get("job_status", "")
        norm_status = "llm_done" if raw_status in _LEGACY_DONE_STATUSES else raw_status
        if norm_status not in ("llm_done", "human_reviewed") or "summary" in available_files:
            return False, None
        ok, reason, _ = _check_summarize_prereqs(record, available_files)
        return ok, reason

    def _is_llama_loading_for_spec(cfg: Any, spec: Any) -> bool:
        """判斷指定 Provider 規格是否指向正在載入中的常駐 llama-server。"""
        if spec in ("qwen4-checked", "qwen4-calibrated"):
            spec = "profile:qwen4"
        if llama_manager is None or not spec or not str(spec).startswith("profile:"):
            return False
        prof = getattr(cfg, "providers", {}).get(str(spec)[len("profile:"):])
        if prof is None or prof.kind != "llama-server" or not prof.model_path:
            return False
        return bool(llama_manager.status(prof.model_path).state == "loading")

    def _format_live_retry_info(raw_info: "dict[str, Any] | None") -> "RetryInfoOut | None":
        """將記憶體重試進度快照轉換為 RetryInfoOut，並即時計算剩餘倒數秒數。"""
        if not raw_info:
            return None
        retry_in: float | None = raw_info.get("retry_in_sec")
        deadline = raw_info.get("retry_until")
        if retry_in is not None and deadline is not None:
            remaining = max(0.0, float(deadline) - time.monotonic())
            if float(retry_in) >= 1.0:
                retry_in = float(math.ceil(remaining)) if remaining > 0.0 else 0.0
            else:
                retry_in = round(remaining, 2)
        return RetryInfoOut(
            attempt=int(raw_info["attempt"]),
            max_attempts=int(raw_info["max_attempts"]),
            retry_in_sec=retry_in,
            last_error=raw_info.get("last_error"),
        )

    def _with_live_job_fields(job: dict[str, Any]) -> dict[str, Any]:
        """附加即時執行狀態：llm_loading、queue_position 與補產總結執行期欄位。"""
        jid = job.get("job_id")
        available = set(job.get("available_files") or [])

        job["queue_position"] = None
        job["summary_queue_position"] = None
        job["summary_retry_info"] = None
        job["retry_info"] = None
        summary_llm_spec: str | None = None

        with _queue_lock:
            if jid:
                main_handle = _handles.get(jid)
                if main_handle is not None and main_handle.state in ("queued", "running", "cancelling", "committed"):
                    job["job_status"] = (
                        "running" if main_handle.state == "committed" else main_handle.state
                    )
                    job["retry_info"] = _format_live_retry_info(main_handle.retry_info)
            if job.get("job_status") == "queued" and jid in _queued_job_ids:
                job["queue_position"] = _queued_job_ids.index(jid)

            sum_handle = _handles.get(_summarize_queue_id(jid)) if jid else None
            if sum_handle is not None and sum_handle.state in ("queued", "running", "cancelling", "committed"):
                job["summary_status"] = (
                    "running" if sum_handle.state == "committed" else sum_handle.state
                )
                if sum_handle.state in ("queued", "running"):
                    job["summary_error"] = None
                job["summary_retry_info"] = _format_live_retry_info(sum_handle.retry_info)
            if jid and jid in _summary_tasks:
                s_info = _summary_tasks[jid]
                if sum_handle is None:
                    job["summary_status"] = s_info.status
                    job["summary_error"] = s_info.error
                summary_llm_spec = s_info.summary_llm_spec

            if job.get("summary_status") == "queued" and jid:
                sum_qid = _summarize_queue_id(jid)
                if sum_qid in _queued_job_ids:
                    job["summary_queue_position"] = _queued_job_ids.index(sum_qid)

        can_sum, disabled_reason = _compute_summarize_eligibility(job, available)
        if job.get("summary_status") in ("queued", "running", "cancelling"):
            job["can_summarize"] = False
            job["summarize_disabled_reason"] = None
            job["can_resummarize"] = False
            job["resummarize_disabled_reason"] = (
                "會議總結正在停止中"
                if job.get("summary_status") == "cancelling"
                else "此任務已有會議總結正在排隊或產生中"
            )
        else:
            job["can_summarize"] = can_sum
            job["summarize_disabled_reason"] = disabled_reason
            can_resum, resum_disabled_reason, _ = _check_summarize_prereqs(
                job, available, allow_existing=True
            )
            job["can_resummarize"] = can_resum
            job["resummarize_disabled_reason"] = resum_disabled_reason

        job["llm_loading"] = False
        stage = job.get("stage")
        if llama_manager is None:
            return job

        try:
            if job.get("job_status") == "running" and stage in ("correcting", "summarizing"):
                cfg = _resolve_config()
                if stage == "correcting":
                    pl = getattr(cfg, "pipeline", None)
                    spec = (
                        (job.get("request_params") or {}).get("correction_llm")
                        or (getattr(pl, "correction_llm", None) if pl is not None else None)
                        or getattr(cfg, "correction_llm", None)
                        or getattr(cfg, "llm", None)
                    )
                else:
                    spec = _resolve_summary_llm_spec(
                        cfg,
                        (job.get("request_params") or {}).get("summary_llm"),
                    )
                job["llm_loading"] = _is_llama_loading_for_spec(cfg, spec)
            elif job.get("summary_status") == "running" and summary_llm_spec:
                cfg = _resolve_config()
                job["llm_loading"] = _is_llama_loading_for_spec(cfg, summary_llm_spec)
        except Exception:  # noqa: BLE001
            pass
        return job

    @app.get("/api/v1/jobs", response_model=JobListResponse)
    def list_jobs(
        status: str | None = None,
        domain: str | None = None,
        kind: Literal["recording", "raw_asr"] | None = Query(None, description="依任務來源類型篩選（recording 或 raw_asr）"),
        q: str | None = Query(None, max_length=200, description="依任務名稱、音訊名稱、輸出檔名搜尋（不分大小寫子字串）"),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        _auth: None = Depends(_check_auth),
    ) -> JobListResponse:
        """查詢歷史轉錄任務列表（依建立時間降序，不含敏感會議內文）。"""
        cfg = _resolve_config()
        _, j_repo = _open_repos(cfg)
        status_filter = status.strip() or None if status is not None else None
        domain_filter = domain.strip() or None if domain is not None else None
        # llm_done 一併納入 CLI 寫入的 done／partial（對外統一顯示為 llm_done）
        status_query: Any = (
            ("llm_done", *_LEGACY_DONE_STATUSES) if status_filter == "llm_done" else status_filter
        )
        try:
            rows, total = j_repo.list_jobs(
                status=status_query,
                domain_tag=domain_filter,
                kind=kind,
                q=q,
                limit=limit,
                offset=offset,
            )
            lookup_cache: dict[str, dict[str, Any] | None] = {
                r["job_id"]: r for r in rows if r.get("job_id")
            }
            playable_map = {
                r["job_id"]: (_resolve_playable_audio_path(r, j_repo, cache=lookup_cache) is not None)
                for r in rows
                if r.get("job_id")
            }
        finally:
            _close_quietly(j_repo)

        out_jobs: list[JobOut] = []
        for r in rows:
            item = _with_live_job_fields(_sanitize_job(r))
            item["has_playable_audio"] = playable_map.get(r.get("job_id", ""), False)
            out_jobs.append(JobOut(**item))

        return JobListResponse(
            jobs=out_jobs,
            total=total,
            limit=limit,
            offset=offset,
        )

    # ── GET /api/v1/jobs/{id} ─────────────────────────────────────────────

    @app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
    def get_job(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> JobOut:
        """回傳任務狀態與輸出路徑。"""
        cfg = _resolve_config()
        _, j_repo = _open_repos(cfg)
        try:
            record = j_repo.get_job(job_id)
            has_playable = (
                _resolve_playable_audio_path(record, j_repo) is not None
                if record is not None
                else False
            )
        finally:
            _close_quietly(j_repo)

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        item = _with_live_job_fields(_sanitize_job(record))
        from pipeline.summary_audit import read_summary_audit
        audit = read_summary_audit(_resolve_job_files(record).get("summary"))
        from pipeline.summary_method import read_settings
        item["summary_settings"] = read_settings(_resolve_job_files(record).get("summary"))
        item["summary_review"] = audit[0] if audit else None
        item["has_playable_audio"] = has_playable
        item["asr_engines"] = []
        raw_path = _resolve_job_raw_asr_path(record)
        if raw_path is not None:
            try:
                from pipeline.raw_asr import read_raw_asr  # noqa: PLC0415

                raw_data = read_raw_asr(raw_path)
                item["asr_engines"] = [
                    JobAsrEngineOut(
                        name=name,
                        spec=info.spec or name,
                        model=info.model,
                        locality=(
                            info.locality
                            or ("cloud" if name.startswith("asr:") else "local")
                        ),
                        seconds=info.seconds,
                    )
                    for name, info in raw_data.engines.items()
                ]
            except Exception:  # noqa: BLE001
                # 舊任務缺檔或格式錯誤時，任務詳情維持既可用行為。
                pass
        return JobOut(**item)

    # ── GET /api/v1/jobs/{id}/files/{kind} ────────────────────────────────

    @app.get(
        "/api/v1/jobs/{job_id}/files/{kind:path}",
        responses={
            200: {"description": "產物檔案內容"},
            400: {"description": "非法的產物類型"},
            404: {"description": "任務或產物檔案不存在"},
        },
    )
    def get_job_file(
        job_id: str,
        kind: str,
        download: bool = False,
        review_version: str | None = None,
        _auth: None = Depends(_check_auth),
    ) -> Any:
        """預覽或下載任務白名單產物。"""
        if (
            (kind not in _ALLOWED_FILE_KINDS and kind != "summary_review")
            or ".." in kind
            or "/" in kind
            or "\\" in kind
        ):
            raise HTTPException(
                status_code=400,
                detail=f"不支援的產物類型：{kind}",
            )

        cfg = _resolve_config()
        _, j_repo = _open_repos(cfg)
        try:
            record = j_repo.get_job(job_id)
        finally:
            _close_quietly(j_repo)

        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        resolved = _resolve_job_files(record)
        if kind == "summary_review":
            from pipeline.summary_audit import read_summary_audit
            if not download or not review_version:
                raise HTTPException(status_code=400, detail="請從總結詳情下載指定版本的評審紀錄")
            audit = read_summary_audit(resolved.get("summary"))
            if audit is None:
                raise HTTPException(status_code=404, detail="此總結無評審紀錄")
            meta, filename, raw = audit
            if meta["version"] != review_version:
                raise HTTPException(status_code=409, detail="總結版本已更新，請重新整理後再下載")
            return Response(raw, media_type="application/json", headers={
                "Content-Disposition": _content_disposition(filename, download=True),
                "Cache-Control": "private, no-store",
            })
        target_path = resolved.get(kind)
        if target_path is None or not target_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"找不到任務產物：{kind}",
            )

        media_type = _FILE_MEDIA_TYPES[kind]
        headers = {
            "Content-Disposition": _content_disposition(
                target_path.name, download=download
            )
        }
        return FileResponse(target_path, media_type=media_type, headers=headers)

    # ── GET /api/v1/jobs/{id}/segments ───────────────────────────────────

    @app.get(
        "/api/v1/jobs/{job_id}/segments",
        response_model=JobSegmentsResponse,
        responses={404: {"description": "任務不存在"}},
    )
    def get_job_segments(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> JobSegmentsResponse:
        """回傳逐段原文、校正稿與已套用的校正紀錄。"""
        from pipeline.raw_asr import read_raw_asr, RawAsrValidationError  # noqa: PLC0415

        cfg = _resolve_config()
        _, j_repo = _open_repos(cfg)
        try:
            record = j_repo.get_job(job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

            corrections = j_repo.list_corrections(job_id)
        finally:
            _close_quietly(j_repo)

        # 解析 llm_corrected_text
        llm_texts = _parse_llm_corrected_segments(record.get("llm_corrected_text"))

        # 建立 corrections 依 segment_id 分組
        corr_by_seg: dict[str, list[dict[str, Any]]] = {}
        for c in corrections:
            sid = str(c.get("segment_id", ""))
            corr_by_seg.setdefault(sid, []).append({
                "wrong_span": c.get("wrong_span", ""),
                "corrected_span": c.get("corrected_span", ""),
                "correction_source": c.get("correction_source", ""),
                "confidence": c.get("confidence", 0.0),
            })

        # 讀取 raw_asr.json 取得各引擎原文、時間戳記與說話者
        raw_asr_path = _resolve_job_raw_asr_path(record)
        engine_texts_by_seg: dict[str, dict[str, str | None]] = {}
        timing_by_seg: dict[str, tuple[float, float, str]] = {}  # sid → (start, end, speaker)
        diarization_backend: str | None = None
        if raw_asr_path is not None:
            try:
                raw_asr = read_raw_asr(raw_asr_path)
                diarization_backend = raw_asr.diarization_backend
                for seg in raw_asr.segments:
                    sid = str(seg.segment_id)
                    engine_texts_by_seg[sid] = {
                        engine: (r.text if not r.error else None)
                        for engine, r in seg.results.items()
                    }
                    timing_by_seg[sid] = (seg.start, seg.end, seg.speaker)
            except (RawAsrValidationError, Exception):
                pass

        # 解析 speakers 對應（來自 request_params.speakers）
        from pipeline.speakers import parse_display_names  # noqa: PLC0415
        display_names: dict[str, str] = {}
        req_params = _parse_json_dict(record.get("request_params"))
        speakers_str = req_params.get("speakers")
        if speakers_str:
            try:
                display_names = parse_display_names(speakers_str)
            except Exception:
                pass

        # 彙整各 segment
        all_seg_ids = sorted(
            set(llm_texts.keys()) | set(engine_texts_by_seg.keys()),
            key=_segment_sort_key,
        )
        segments_out: list[JobSegmentOut] = []
        for sid in all_seg_ids:
            timing = timing_by_seg.get(sid)
            start_val: float | None = timing[0] if timing else None
            end_val: float | None = timing[1] if timing else None
            speaker_val: str | None = timing[2] if timing else None
            dname: str | None = display_names.get(speaker_val) if speaker_val else None
            segments_out.append(
                JobSegmentOut(
                    segment_id=int(sid) if sid.isdigit() else sid,
                    engine_texts=engine_texts_by_seg.get(sid, {}),
                    llm_corrected_text=llm_texts.get(sid),
                    applied_corrections=[
                        AppliedCorrectionOut(**c) for c in corr_by_seg.get(sid, [])
                    ],
                    start=start_val,
                    end=end_val,
                    speaker=speaker_val,
                    display_name=dname,
                )
            )

        return JobSegmentsResponse(
            job_id=job_id,
            diarization_backend=diarization_backend,
            segments=segments_out,
        )

    # ── PUT /api/v1/jobs/{id}/final ───────────────────────────────────────

    @app.put(
        "/api/v1/jobs/{job_id}/final",
        response_model=PutJobFinalResponse,
        responses={
            400: {"description": "任務不存在、缺少校正稿或未設定詞庫"},
        },
    )
    def put_job_final(
        job_id: str,
        body: PutJobFinalRequest,
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> PutJobFinalResponse:
        """送出人工定稿，觸發軌道 B 回寫並重新匯出 jobs_base_dir 內的產物。

        body 格式（二擇一）：
        - ``{"segments": {"<segment_id>": "final text", ...}}``
        - ``{"transcript": "<full transcript.md text>"}``

        透過與 ``meeting learn`` 相同的 ``run_learn_from_text`` 函式產生詞庫變更，
        確保二者對同一份編輯產生完全相同的結果。
        """
        import tempfile  # noqa: PLC0415
        from pipeline.glossary.learn import run_learn_from_text  # noqa: PLC0415
        from pipeline.import_service import _pick_segment_text, project_and_export_cues  # noqa: PLC0415
        from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415
        from pipeline.speakers import parse_display_names  # noqa: PLC0415

        if body.transcript is None and body.segments is None:
            raise HTTPException(status_code=422, detail="body 需含 'transcript' 或 'segments' 欄位")

        cfg = _resolve_config()
        dom = _effective_domain(cfg)
        created_by: str = _resolve_actor(x_meeting_user, cfg)
        g_url = _effective_glossary_url(cfg)

        if not g_url:
            raise HTTPException(
                status_code=400,
                detail="詞庫 URL 未設定，請在 meeting_stt.toml 或 --glossary-url 指定",
            )

        g_repo, j_repo = _open_repos(cfg)
        if g_repo is None:
            _close_quietly(j_repo)
            raise HTTPException(status_code=500, detail="詞庫 Repository 開啟失敗")

        re_exported_kinds: list[str] = []
        re_export_warnings: list[str] = []

        try:
            job_record = j_repo.get_job(job_id) if j_repo is not None else None
            merged_segments: dict[str, str] = {}

            if body.transcript is not None:
                final_text: str = body.transcript
            else:
                # segments 模式：以定稿段落覆蓋 llm_corrected_text（未送出的段落沿用 LLM 校正文字）
                merged_segments = _parse_llm_corrected_segments(
                    job_record.get("llm_corrected_text") if job_record else None
                )
                for seg_k, seg_v in _parse_llm_corrected_segments(body.segments).items():
                    merged_segments[seg_k] = seg_v
                ordered_merged = sorted(
                    merged_segments.items(), key=lambda kv: _segment_sort_key(kv[0])
                )
                merged_segments = dict(ordered_merged)
                final_text = " ".join(merged_segments.values())

            report = run_learn_from_text(
                final_text,
                g_repo,
                j_repo,
                domain=dom,
                language="zh",
                created_by=created_by,
                job_id=job_id,
            )

            # 重新取得最新任務記錄以進行匯出
            latest_record = j_repo.get_job(job_id) if j_repo is not None else job_record
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"軌道 B 回寫失敗：{exc}") from exc
        finally:
            _close_quietly(g_repo, j_repo)

        # ── 重新匯出逐字稿、字幕與既有的 docx ────────────────────────────────
        # 詞庫學習此時已寫入：匯出失敗只能以 warnings 回報，不可回 5xx 讓前端誤判而重送（會重複學習）
        try:
            transcript_raw = latest_record.get("transcript_path") if latest_record else None
            if transcript_raw:
                t_path = Path(transcript_raw)
                effective_base = _effective_jobs_base().resolve()
                if not t_path.resolve().is_relative_to(effective_base):
                    re_export_warnings.append(
                        "任務檔案位於 jobs_base_dir 以外（CLI 輸出），僅學習詞庫未寫檔"
                    )
                else:
                    resolved_files = _resolve_job_files(latest_record or {})
                    stem = (
                        t_path.name[: -len("_transcript.md")]
                        if t_path.name.endswith("_transcript.md")
                        else t_path.stem
                    )
                    docx_target = resolved_files.get("transcript_docx")

                    if body.transcript is not None:
                        # transcript 模式：只寫入 transcript.md（及既有 docx），不動 .srt
                        _atomic_write_jobs_dir(t_path, body.transcript)
                        re_exported_kinds.append("transcript")
                        if docx_target is not None:
                            if _reexport_docx_atomic(t_path, docx_target, re_export_warnings):
                                re_exported_kinds.append("transcript_docx")
                        re_export_warnings.append(
                            "transcript 模式僅更新逐字稿（與既有的 docx），字幕（.srt）未同步更新"
                        )
                    else:
                        # segments 模式：沿用 raw_asr 時間軸與 request_params.speakers 重新匯出
                        resolved_raw_asr = (
                            _resolve_job_raw_asr_path(latest_record) if latest_record else None
                        )
                        if resolved_raw_asr is None:
                            re_export_warnings.append(
                                "找不到 raw_asr.json，無法重新投影時間軸與匯出逐字稿／字幕"
                            )
                        else:
                            try:
                                raw_asr = read_raw_asr(resolved_raw_asr)
                            except (RawAsrValidationError, Exception) as exc:
                                re_export_warnings.append(f"raw_asr.json 讀取失敗，未重新匯出：{exc}")
                                raw_asr = None

                            if raw_asr is not None:
                                req_params = _parse_json_dict(
                                    latest_record.get("request_params") if latest_record else None
                                )
                                timing_engine = str(req_params.get("timing_engine") or "cohere")
                                speakers_str = req_params.get("speakers")
                                display_names = (
                                    parse_display_names(speakers_str) if speakers_str else {}
                                )

                                fused_texts: dict[int, str] = {}
                                for seg_k, seg_v in merged_segments.items():
                                    if seg_k.lstrip("-").isdigit():
                                        fused_texts[int(seg_k)] = seg_v
                                for seg in raw_asr.segments:
                                    if seg.segment_id not in fused_texts:
                                        fallback_txt, _ = _pick_segment_text(seg, timing_engine)
                                        if fallback_txt is not None:
                                            fused_texts[seg.segment_id] = fallback_txt

                                with tempfile.TemporaryDirectory() as tmpdir:
                                    tmp_dir_path = Path(tmpdir)
                                    tmp_srt = tmp_dir_path / f"{stem}.srt"
                                    tmp_transcript = tmp_dir_path / f"{stem}_transcript.md"
                                    project_and_export_cues(
                                        raw_asr,
                                        timing_engine,
                                        fused_texts,
                                        display_names=display_names,
                                        srt_path=tmp_srt,
                                        transcript_path=tmp_transcript,
                                        job_id=job_id,
                                    )
                                    srt_target = resolved_files.get("srt") or (
                                        t_path.parent / f"{stem}.srt"
                                    )
                                    _atomic_write_jobs_dir(
                                        t_path, tmp_transcript.read_text(encoding="utf-8")
                                    )
                                    re_exported_kinds.append("transcript")
                                    _atomic_write_jobs_dir(
                                        srt_target, tmp_srt.read_text(encoding="utf-8")
                                    )
                                    re_exported_kinds.append("srt")

                                if docx_target is not None:
                                    if _reexport_docx_atomic(t_path, docx_target, re_export_warnings):
                                        re_exported_kinds.append("transcript_docx")

        except HTTPException as exc:
            re_export_warnings.append(f"詞庫已學習，但重新匯出失敗：{exc.detail}")
        except Exception as exc:  # noqa: BLE001
            re_export_warnings.append(f"詞庫已學習，但重新匯出失敗：{exc}")

        payload = report.to_json()
        payload["re_exported_kinds"] = re_exported_kinds
        payload["warnings"] = re_export_warnings
        return PutJobFinalResponse.model_validate(payload)

    # ── GET /api/v1/glossary/terms ────────────────────────────────────────

    @app.get("/api/v1/glossary/terms", response_model=GlossaryTermsResponse)
    def list_glossary_terms(
        domain: str | None = None,
        language: str = "zh",
        status: str | None = None,
        q: str | None = None,
        pending: bool = False,
        _auth: None = Depends(_check_auth),
    ) -> GlossaryTermsResponse:
        """查詢詞庫詞條（含別名；只回傳驗證旗標與來源，不含會議內容）。"""
        cfg = _resolve_config()
        if not _effective_glossary_url(cfg):
            return GlossaryTermsResponse(terms=[], total=0)

        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            dom = domain or _effective_domain(cfg)
            terms_with_aliases = g_repo.list_terms_with_aliases(
                domain_tag=dom,
                language=language,
                status=status,  # 未指定 → 全部狀態（含軌道 B 剛建立的 candidate）
            )
        finally:
            _close_quietly(g_repo)

        result: list[GlossaryTermOut] = []
        for term, aliases in terms_with_aliases:
            # 待審篩選：candidate 詞條，或底下至少有一筆未驗證別名
            if pending and term.status != "candidate" and not any(
                a.is_verified == 0 for a in aliases
            ):
                continue
            # 可選關鍵字過濾
            if q:
                needle = q.lower()
                if needle not in term.canonical_term.lower() and not any(
                    needle in a.alias_text.lower() for a in aliases
                ):
                    continue
            result.append(_term_to_out(term, aliases))

        return GlossaryTermsResponse(terms=result, total=len(result))

    # ── POST /api/v1/glossary/terms ───────────────────────────────────────

    @app.post(
        "/api/v1/glossary/terms",
        response_model=GlossaryTermOut,
        status_code=status.HTTP_201_CREATED,
        responses={409: {"description": "同領域、同語言的標準詞已存在（含已停用）"}},
    )
    def create_glossary_term(
        body: CreateGlossaryTermRequest,
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> GlossaryTermOut:
        """手動新增標準詞（自動計算無調號拼音並寫入可選初始手動別名）。"""
        from pipeline.glossary.phonetic import to_pinyin  # noqa: PLC0415

        cfg = _resolve_config()
        if body.domain is not None and body.domain.strip():
            from pipeline.glossary.repo import validate_domain_name  # noqa: PLC0415

            try:
                dom = validate_domain_name(body.domain)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            dom = _effective_domain(cfg)
        created_by = _resolve_actor(x_meeting_user, cfg)
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            # add_term 遇唯一鍵衝突只會回傳既有 id，請求內容會被丟掉 → 明確回 409
            existing = g_repo.get_term_by_canonical(body.canonical_term, dom, body.language)
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"標準詞已存在（id={existing.id}，狀態 {existing.status}）：{body.canonical_term}",
                )
            term_id = g_repo.add_term(
                body.canonical_term,
                dom,
                body.language,
                phonetic_pinyin=to_pinyin(body.canonical_term),
                description=body.description,
                priority_weight=body.priority_weight,
                status=body.status,
                created_by=created_by,
            )
            for raw_alias in body.aliases:
                alias_text = raw_alias.strip()
                if not alias_text:
                    continue
                g_repo.upsert_alias(
                    term_id,
                    alias_text,
                    "manual_seed",
                    alias_pinyin=to_pinyin(alias_text),
                    is_verified=1,
                    created_by=created_by,
                )
            term = g_repo.get_term(term_id)
            if term is None:
                raise HTTPException(status_code=500, detail="標準詞寫入後無法讀取")
            aliases = g_repo.list_aliases(term_id)
            return _term_to_out(term, aliases)
        finally:
            _close_quietly(g_repo)

    # ── POST /api/v1/glossary/terms/{term_id}/aliases ─────────────────────

    @app.post(
        "/api/v1/glossary/terms/{term_id}/aliases",
        response_model=CreateAliasResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            404: {"description": "標準詞不存在"},
            409: {"description": "此標準詞下已有相同別名"},
        },
    )
    def create_glossary_alias(
        term_id: int,
        body: CreateAliasRequest,
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> CreateAliasResponse:
        """替指定標準詞手動新增單筆誤聽別名（自動計算別名拼音）。"""
        from pipeline.glossary.phonetic import to_pinyin  # noqa: PLC0415

        cfg = _resolve_config()
        created_by = _resolve_actor(x_meeting_user, cfg)
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            term = g_repo.get_term(term_id)
            if term is None:
                raise HTTPException(status_code=404, detail=f"找不到標準詞：{term_id}")
            # upsert 會累加出現次數、保留舊來源與驗證狀態，與請求不符 → 明確回 409
            existing_alias = g_repo.get_alias(term_id, body.alias_text)
            if existing_alias is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"別名已存在（id={existing_alias.id}）：{body.alias_text}",
                )
            alias_id = g_repo.upsert_alias(
                term_id,
                body.alias_text,
                body.source,
                alias_pinyin=to_pinyin(body.alias_text),
                is_verified=1 if body.is_verified else 0,
                created_by=created_by,
            )
            alias = g_repo.get_alias_by_id(alias_id)
            if alias is None:
                raise HTTPException(status_code=500, detail="別名寫入後無法讀取")
            base_out = _alias_to_out(alias)
            return CreateAliasResponse(**base_out.model_dump(), term_id=term_id)
        finally:
            _close_quietly(g_repo)

    # ── GET /api/v1/glossary/stats ────────────────────────────────────────

    @app.get("/api/v1/glossary/stats", response_model=GlossaryStatsResponse)
    def get_glossary_stats(
        domain: str | None = None,
        _auth: None = Depends(_check_auth),
    ) -> GlossaryStatsResponse:
        """查詢詞庫整體或分領域統計。"""
        cfg = _resolve_config()
        if not _effective_glossary_url(cfg):
            return GlossaryStatsResponse(
                total_terms=0,
                active_terms=0,
                candidate_terms=0,
                total_aliases=0,
                verified_aliases=0,
                domains=[],
            )

        g_repo = _open_glossary_repo_or_error(cfg)
        domain_filter = domain.strip() or None if domain is not None else None
        try:
            s = g_repo.stats(domain_tag=domain_filter)
        finally:
            _close_quietly(g_repo)

        return GlossaryStatsResponse(
            total_terms=s.total_terms,
            active_terms=s.active_terms,
            candidate_terms=s.candidate_terms,
            total_aliases=s.total_aliases,
            verified_aliases=s.verified_aliases,
            domains=s.domains,
        )

    # ── POST /api/v1/glossary/terms/{term_id}/aliases/verify ──────────────

    @app.post(
        "/api/v1/glossary/terms/{term_id}/aliases/verify",
        response_model=VerifyAliasResponse,
    )
    def verify_glossary_alias(
        term_id: int,
        body: VerifyAliasRequest,
        _auth: None = Depends(_check_auth),
    ) -> VerifyAliasResponse:
        """將指定標準詞下的誤聽別名標記為已驗證。"""
        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            term = g_repo.get_term(term_id)
            if term is None:
                raise HTTPException(status_code=404, detail=f"找不到標準詞：{term_id}")
            try:
                g_repo.verify_alias(term_id, body.alias_text)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            alias = g_repo.get_alias(term_id, body.alias_text)
            if alias is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"找不到別名：{body.alias_text}",
                )
            return VerifyAliasResponse(
                id=alias.id,
                term_id=term_id,
                canonical_term=term.canonical_term,
                alias_text=alias.alias_text,
                is_verified=bool(alias.is_verified),
            )
        finally:
            _close_quietly(g_repo)

    # ── POST /api/v1/glossary/terms/{term_id}/aliases/unverify ────────────

    @app.post(
        "/api/v1/glossary/terms/{term_id}/aliases/unverify",
        response_model=VerifyAliasResponse,
    )
    def unverify_glossary_alias(
        term_id: int,
        body: VerifyAliasRequest,
        _auth: None = Depends(_check_auth),
    ) -> VerifyAliasResponse:
        """取消誤聽別名的驗證（is_verified → 0）；別名保留，但規則替換不再使用。"""
        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            term = g_repo.get_term(term_id)
            if term is None:
                raise HTTPException(status_code=404, detail=f"找不到標準詞：{term_id}")
            try:
                g_repo.unverify_alias(term_id, body.alias_text)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            alias = g_repo.get_alias(term_id, body.alias_text)
            if alias is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"找不到別名：{body.alias_text}",
                )
            return VerifyAliasResponse(
                id=alias.id,
                term_id=term_id,
                canonical_term=term.canonical_term,
                alias_text=alias.alias_text,
                is_verified=bool(alias.is_verified),
            )
        finally:
            _close_quietly(g_repo)

    # ── DELETE /api/v1/glossary/aliases/{alias_id} ────────────────────────

    @app.delete(
        "/api/v1/glossary/aliases/{alias_id}",
        response_model=DeleteAliasResponse,
    )
    def delete_glossary_alias(
        alias_id: int,
        _auth: None = Depends(_check_auth),
    ) -> DeleteAliasResponse:
        """依主鍵識別碼刪除單筆誤聽別名，不調整標準詞命中次數。"""
        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            alias = g_repo.get_alias_by_id(alias_id)
            if alias is None:
                raise HTTPException(status_code=404, detail=f"找不到別名：{alias_id}")
            deleted = g_repo.delete_alias(alias_id)
            if not deleted:
                raise HTTPException(status_code=404, detail=f"找不到別名：{alias_id}")
            return DeleteAliasResponse(
                deleted=True,
                alias_id=alias_id,
                term_id=alias.term_id,
                alias_text=alias.alias_text,
            )
        finally:
            _close_quietly(g_repo)

    # ── PATCH /api/v1/glossary/terms/{term_id}/status ─────────────────────

    @app.patch(
        "/api/v1/glossary/terms/{term_id}/status",
        response_model=UpdateTermStatusResponse,
    )
    def update_glossary_term_status(
        term_id: int,
        body: UpdateTermStatusRequest,
        _auth: None = Depends(_check_auth),
    ) -> UpdateTermStatusResponse:
        """變更標準詞狀態（deprecated 詞條不可復原為其他狀態）。"""
        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            term = g_repo.get_term(term_id)
            if term is None:
                raise HTTPException(status_code=404, detail=f"找不到標準詞：{term_id}")
            if term.status == "deprecated" and body.status != "deprecated":
                raise HTTPException(
                    status_code=409,
                    detail=f"標準詞 {term_id} 目前已為 deprecated，不可轉為 {body.status}",
                )
            try:
                g_repo.set_term_status(term_id, body.status)
            except ValueError as exc:
                msg = str(exc)
                code = 409 if "deprecated" in msg else 404
                raise HTTPException(status_code=code, detail=msg) from exc
            return UpdateTermStatusResponse(
                id=term.id,
                canonical_term=term.canonical_term,
                previous_status=term.status,
                status=body.status,
            )
        finally:
            _close_quietly(g_repo)

    # ── POST /api/v1/glossary/revoke ──────────────────────────────────────

    @app.post(
        "/api/v1/glossary/revoke",
        response_model=RevokeAliasesResponse,
    )
    def revoke_glossary_aliases(
        body: RevokeAliasesRequest,
        _auth: None = Depends(_check_auth),
    ) -> RevokeAliasesResponse:
        """依建立者、起始時間與來源批次撤銷誤聽別名（支援 dry_run 試算）。"""
        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        since_dt = datetime.fromisoformat(body.since) if body.since is not None else None
        try:
            if body.dry_run:
                matched = g_repo.preview_revoke_aliases(
                    created_by=body.created_by,
                    since=since_dt,
                    source=body.source,
                )
                _canonical_by_term: dict[int, str] = {}
                for _tid in {a.term_id for a in matched}:
                    _term = g_repo.get_term(_tid)
                    if _term is not None:
                        _canonical_by_term[_tid] = _term.canonical_term
                return RevokeAliasesResponse(
                    dry_run=True,
                    created_by=body.created_by,
                    source=body.source,
                    since=body.since,
                    affected_count=len(matched),
                    deleted=0,
                    aliases=[
                        RevokeAliasPreviewItem(
                            id=a.id,
                            term_id=a.term_id,
                            alias_text=a.alias_text,
                            source=a.source,
                            created_by=a.created_by,
                            last_seen_at="" if a.last_seen_at is None else str(_utc_iso(a.last_seen_at)),
                            canonical_term=_canonical_by_term.get(a.term_id),
                            is_verified=bool(a.is_verified),
                        )
                        for a in matched
                    ],
                )
            deleted_count = g_repo.revoke_aliases(
                created_by=body.created_by,
                since=since_dt,
                source=body.source,
            )
            return RevokeAliasesResponse(
                dry_run=False,
                created_by=body.created_by,
                source=body.source,
                since=body.since,
                affected_count=deleted_count,
                deleted=deleted_count,
                aliases=[],
            )
        finally:
            _close_quietly(g_repo)

    # ── GET /api/v1/glossary/domains ──────────────────────────────────────

    @app.get("/api/v1/glossary/domains", response_model=GlossaryDomainsResponse)
    def list_glossary_domains(
        _auth: None = Depends(_check_auth),
    ) -> GlossaryDomainsResponse:
        """查詢所有已登記領域與詞庫規模統計。"""
        cfg = _resolve_config()
        default_dom = _effective_domain(cfg)
        if not _effective_glossary_url(cfg):
            return GlossaryDomainsResponse(domains=[], default_domain=default_dom, total=0)

        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            items = [_domain_to_out(d, default_dom) for d in g_repo.list_domains()]
        finally:
            _close_quietly(g_repo)
        return GlossaryDomainsResponse(
            domains=items,
            default_domain=default_dom,
            total=len(items),
        )

    # ── POST /api/v1/glossary/domains ─────────────────────────────────────

    @app.post(
        "/api/v1/glossary/domains",
        response_model=GlossaryDomainOut,
        status_code=status.HTTP_201_CREATED,
        responses={409: {"description": "同名領域已存在"}},
    )
    def create_glossary_domain(
        body: CreateGlossaryDomainRequest,
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> GlossaryDomainOut:
        """建立新領域（支援無標準詞的空領域持久化）。"""
        from pipeline.glossary.repo import DomainAlreadyExistsError  # noqa: PLC0415

        cfg = _resolve_config()
        default_dom = _effective_domain(cfg)
        created_by = _resolve_actor(x_meeting_user, cfg)
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            created = g_repo.create_domain(
                body.name,
                description=body.description,
                created_by=created_by,
            )
            _sys_status_cache[0] = None
            return _domain_to_out(created, default_dom)
        except DomainAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            _close_quietly(g_repo)

    # ── PATCH /api/v1/glossary/domains/{name} ─────────────────────────────

    @app.patch(
        "/api/v1/glossary/domains/{name}",
        response_model=GlossaryDomainOut,
        responses={
            404: {"description": "來源領域不存在"},
            409: {"description": "新領域名稱與既有領域撞名"},
        },
    )
    def update_glossary_domain(
        name: str,
        body: UpdateGlossaryDomainRequest,
        _auth: None = Depends(_check_auth),
    ) -> GlossaryDomainOut:
        """更新領域說明或改名；改名時同步更新詞庫、本機任務／觀察記錄與設定檔。"""
        from pipeline.glossary.repo import (  # noqa: PLC0415
            DomainAlreadyExistsError,
            DomainNotFoundError,
            open_job_repo,
        )

        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        try:
            if g_repo.get_domain(name) is None:
                raise HTTPException(status_code=404, detail=f"找不到領域：{name}")
            if body.new_name is not None and body.new_name == name and body.description is None:
                raise HTTPException(
                    status_code=400,
                    detail="新領域名稱與原名稱相同，請至少提供一項有效變更",
                )
            updated = g_repo.update_domain(
                name,
                new_name=body.new_name,
                description=body.description,
            )
        except DomainNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DomainAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            _close_quietly(g_repo)

        if updated.name != name:
            j_repo = open_job_repo(_effective_jobs_db_url(cfg))
            try:
                j_repo.rename_domain_references(name, updated.name)
            finally:
                _close_quietly(j_repo)
            _sync_domain_in_config(name, updated.name)
            cfg = _resolve_config()

        _sys_status_cache[0] = None
        return _domain_to_out(updated, _effective_domain(cfg))

    # ── DELETE /api/v1/glossary/domains/{name} ────────────────────────────

    @app.delete(
        "/api/v1/glossary/domains/{name}",
        response_model=DeleteGlossaryDomainResponse,
        responses={
            404: {"description": "來源或目標領域不存在"},
            409: {"description": "該領域仍有進行中任務，無法刪除"},
        },
    )
    def delete_glossary_domain(
        name: str,
        mode: Literal["delete_terms", "migrate"] = Query("delete_terms", description="刪除模式：delete_terms 或 migrate"),
        target_domain: str | None = Query(None, description="mode=migrate 時的目標領域名稱"),
        _auth: None = Depends(_check_auth),
    ) -> DeleteGlossaryDomainResponse:
        """刪除領域：進行中任務阻擋 409，支援 delete_terms 與 migrate（同名合併）。"""
        from pipeline.glossary.repo import (  # noqa: PLC0415
            DomainNotFoundError,
            open_job_repo,
        )

        cfg = _resolve_config()
        g_repo = _open_glossary_repo_or_error(cfg)
        j_repo = open_job_repo(_effective_jobs_db_url(cfg))
        try:
            existing = g_repo.get_domain(name)
            if existing is None:
                raise HTTPException(status_code=404, detail=f"找不到領域：{name}")

            active_count = j_repo.count_active_jobs_for_domain(name)
            if active_count > 0:
                raise HTTPException(
                    status_code=409,
                    detail=f"領域「{name}」尚有 {active_count} 筆進行中任務，請待任務完成後再刪除",
                )

            try:
                g_repo.delete_domain(name, mode=mode, target_domain=target_domain)
            except DomainNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            cleaned_target = (
                target_domain.strip() if mode == "migrate" and target_domain is not None else None
            )

            if mode == "migrate":
                assert cleaned_target is not None
                j_repo.rename_domain_references(name, cleaned_target)
                _sync_domain_in_config(name, cleaned_target)
            else:
                j_repo.clear_domain_observations(name)
                _sync_domain_in_config(name, None)

            _sys_status_cache[0] = None
            return DeleteGlossaryDomainResponse(
                deleted=True,
                name=name,
                mode=mode,
                target_domain=cleaned_target,
                affected_terms=existing.term_count,
                affected_aliases=existing.alias_count,
            )
        finally:
            _close_quietly(g_repo, j_repo)

    def _load_raw_asr_from_record(job_id: str, record: dict[str, Any]) -> tuple[Path, Any]:
        """從任務紀錄讀取並驗證 raw_asr.json，缺失或無效時拋出 HTTP 400。"""
        from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

        raw_asr_path_str = record.get("raw_asr_path")
        if not raw_asr_path_str:
            raise HTTPException(
                status_code=400,
                detail=f"任務 {job_id} 未關聯有效的 raw_asr.json 檔案",
            )
        raw_asr_path = _resolve_job_raw_asr_path(record)
        if raw_asr_path is None:
            raise HTTPException(
                status_code=400,
                detail=f"找不到任務 {job_id} 的 raw_asr.json 檔案：{raw_asr_path_str}",
            )
        try:
            raw_asr = read_raw_asr(raw_asr_path)
        except (RawAsrValidationError, Exception) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"raw_asr.json 無效或讀取失敗：{exc}",
            ) from exc
        return raw_asr_path, raw_asr

    # ── POST /api/v1/jobs/{job_id}/eval ───────────────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/eval",
        response_model=JobEvalResponse,
        responses={
            400: {"description": "raw_asr.json 無效或讀取失敗"},
            404: {"description": "任務不存在"},
            503: {"description": "已設定詞庫 URL 但無法開啟"},
        },
    )
    def eval_job(
        job_id: str,
        body: JobEvalRequest,
        _auth: None = Depends(_check_auth),
    ) -> JobEvalResponse:
        """針對既有任務執行純唯讀正確稿評測，不寫入磁碟或改動詞庫。"""
        from pipeline.eval import run_eval  # noqa: PLC0415

        cfg = _resolve_config()
        dom = (body.domain.strip() if body.domain else None) or _effective_domain(cfg)
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        # 有設定詞庫 URL 但開不起來時要回報錯誤，不能默默只算 raw 階段（看起來像正確稿沒有詞條）
        g_repo = (
            _open_glossary_repo_or_error(cfg, error_status_code=503)
            if _effective_glossary_url(cfg)
            else None
        )
        j_repo = None
        try:
            j_repo = open_job_repo(_effective_jobs_db_url(cfg))
            record = j_repo.get_job(job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

            raw_asr_path, raw_asr = _load_raw_asr_from_record(job_id, record)

            # 只有真的跑過 LLM 融合才產出 llm 階段；未融合時存的是規則替換或引擎原文，
            # 標成 llm 會誤導（舊任務 llm_fusion_applied 為 NULL，狀態未知，也不產出）
            transcript_paragraphs: list[str] | None = None
            if record.get("llm_fusion_applied") == 1:
                llm_texts = _parse_llm_corrected_segments(record.get("llm_corrected_text"))
                transcript_paragraphs = list(llm_texts.values()) or None

            report = run_eval(
                raw_asr,
                body.reference_text,
                glossary_repo=g_repo,
                job_repo=None,
                transcript_paragraphs=transcript_paragraphs,
                domain=dom,
                raw_asr_path=str(raw_asr_path),
            )
            return JobEvalResponse.model_validate(report.to_dict())
        finally:
            _close_quietly(g_repo, j_repo)

    # ── POST /api/v1/jobs/{job_id}/learn-reference ────────────────────────

    @app.post(
        "/api/v1/jobs/{job_id}/learn-reference",
        response_model=JobLearnReferenceResponse,
    )
    def learn_job_from_reference(
        job_id: str,
        body: JobLearnReferenceRequest,
        x_meeting_user: str | None = Header(None, alias="X-Meeting-User"),
        _auth: None = Depends(_check_auth),
    ) -> JobLearnReferenceResponse:
        """從正確稿挖掘既有標準詞的誤聽別名，寫入詞庫與觀察紀錄。"""
        from pipeline.glossary.learn import run_learn_from_reference  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        cfg = _resolve_config()
        dom = (body.domain.strip() if body.domain else None) or _effective_domain(cfg)
        actor = _resolve_actor(x_meeting_user, cfg)

        j_repo = open_job_repo(_effective_jobs_db_url(cfg))
        g_repo = None
        try:
            record = j_repo.get_job(job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

            g_repo = _open_glossary_repo_or_error(cfg, error_status_code=400)
            raw_asr_path, raw_asr = _load_raw_asr_from_record(job_id, record)

            from pipeline.raw_asr import _is_chinese  # noqa: PLC0415

            report = run_learn_from_reference(
                raw_asr,
                body.reference_text,
                glossary_repo=g_repo,
                job_repo=j_repo,
                domain=dom,
                # 詞庫詞條一律存為 zh（與 CLI 一致）；zh-TW、zh_Hant 等變體統一對應
                language="zh" if _is_chinese(raw_asr.language or "zh") else raw_asr.language,
                created_by=actor,
                terms_only=body.terms_only,
                raw_asr_path=str(raw_asr_path),
                gold_path="<http-request>",
            )
            return JobLearnReferenceResponse.model_validate(report.to_json())
        finally:
            _close_quietly(g_repo, j_repo)

    # ── 設定 API Pydantic 模型 ────────────────────────────────────────────────

    class ProviderOut(BaseModel):
        """已存的 LLM Provider 設定檔摘要（不含明文金鑰）。"""

        name: str
        kind: str
        base_url: str | None = None
        model: str = "default"
        api_key_env: str | None = None
        locality: str | None = Field(
            None, description="設定檔中明確指定的 locality 覆寫值；null 表示依 base_url 主機判定"
        )
        effective_locality: str = Field(..., description="實際生效的 locality：'local' | 'cloud'")
        api_key_set: bool
        api_key_masked: str | None = None
        correction_reasoning_effort: str | None = None
        supports_sampling: bool | None = None
        supports_summary_json: bool | None = None
        summary_reasoning_effort: str | None = None
        # llama-server 專用欄位（ticket 40）
        model_path: str | None = None
        correction_thinking: bool | None = None
        summary_thinking: bool | None = None
        idle_timeout_min: int | None = None
        extra_args: list[str] | None = None
        # llama-server 推論取樣與上下文欄位（ticket 55）
        temperature: float | None = None
        top_p: float | None = None
        top_k: int | None = None
        min_p: float | None = None
        max_tokens: int | None = None
        context_size: int | None = None

    class SettingsPresetOut(BaseModel):
        """本機 LLM server 範本。"""

        id: str
        label: str
        base_url: str

    class SettingsLlmResponse(BaseModel):
        """GET/PUT /api/v1/settings/llm 回應模型。"""

        privacy: str | None = None
        llm: str | None = None
        correction_llm: str | None = None
        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        providers: list[ProviderOut] = Field(default_factory=list)
        config_path: str | None = None
        presets: list[SettingsPresetOut] = Field(default_factory=list)

    class PutProviderIn(BaseModel):
        """PUT 請求中單一 Provider 的可編輯欄位。"""

        name: str
        kind: str = "openai-compat"
        base_url: str | None = None
        model: str = "default"
        api_key_env: str | None = None
        locality: str | None = None
        api_key: str | None = Field(None, description="省略=不變、空字串=刪除、值=更新")
        correction_reasoning_effort: str | None = None
        supports_sampling: bool | None = None
        supports_summary_json: bool | None = None
        summary_reasoning_effort: str | None = None
        # llama-server 專用欄位（ticket 40）
        model_path: str | None = None
        correction_thinking: bool | None = None
        summary_thinking: bool | None = None
        idle_timeout_min: int | None = None
        extra_args: list[str] | None = None
        # llama-server 推論取樣與上下文欄位（ticket 55）
        temperature: float | None = None
        top_p: float | None = None
        top_k: int | None = None
        min_p: float | None = None
        max_tokens: int | None = None
        context_size: int | None = None

        @field_validator("temperature", "top_p", "min_p", mode="before")
        @classmethod
        def _reject_bool_for_float_params(cls, v: Any) -> Any:
            if isinstance(v, bool):
                raise ValueError("推論取樣參數不可為布林值")
            return v

        @field_validator("top_k", "max_tokens", "context_size", mode="before")
        @classmethod
        def _reject_bool_and_float_for_int_params(cls, v: Any) -> Any:
            if isinstance(v, bool) or isinstance(v, float):
                raise ValueError("整數參數不可為布林值或小數")
            return v

    class PutSettingsLlmRequest(BaseModel):
        """PUT /api/v1/settings/llm 請求模型。"""

        privacy: str | None = None
        llm: str | None = None
        correction_llm: str | None = None
        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        providers: list[PutProviderIn] = Field(default_factory=list)

    class ListLlmModelsRequest(BaseModel):
        """POST /api/v1/settings/llm/models 請求模型。"""

        name: str | None = Field(None, description="已存的設定檔名稱（用於沿用已存設定或金鑰）")
        base_url: str | None = Field(None, description="草稿 base_url")
        api_key: str | None = Field(None, description="草稿 API 金鑰；省略沿用已存金鑰，空字串表示不使用已存金鑰")
        api_key_env: str | None = Field(None, description="草稿 API 金鑰環境變數名稱")
        locality: Literal["local", "cloud"] | None = Field(None, description="草稿連線位置覆寫")

    class ListLlmModelsResponse(BaseModel):
        """POST /api/v1/settings/llm/models 回應模型。"""

        ok: bool
        models: list[str] = Field(default_factory=list)
        latency_ms: float = 0.0
        locality: str = "local"
        error: str | None = None

    class TestConnectionRequest(BaseModel):
        """POST /api/v1/settings/llm/test 請求模型。"""

        name: str | None = Field(None, description="已存的設定檔名稱")
        base_url: str | None = Field(None, description="草稿 base_url")
        model: str | None = Field(None, description="草稿模型名稱")
        api_key: str | None = Field(None, description="草稿 API 金鑰；空字串表示不使用已存金鑰")
        api_key_env: str | None = Field(None, description="草稿 API 金鑰環境變數名稱")
        locality: Literal["local", "cloud"] | None = Field(None, description="草稿連線位置覆寫")
        reasoning_effort: str | None = Field(None, description="草稿測試用思考模式強度（選填）")

    class TestConnectionResponse(BaseModel):
        """POST /api/v1/settings/llm/test 回應模型。"""

        ok: bool
        model: str | None = None
        models: list[str] = Field(default_factory=list)
        latency_ms: float = 0.0
        locality: str = "local"
        error: str | None = None

    class BuiltinAsrEngineOut(BaseModel):
        """內建本機 ASR 引擎能力中繼資料。"""

        name: str
        effective_locality: Literal["local"] = "local"
        supports_biasing: bool
        supports_word_timestamps: bool = True
        supports_auto_language: bool

    class AsrPresetOut(BaseModel):
        """建議的 ASR Provider 初始範本。"""

        id: str
        label: str
        kind: Literal["gemini-transcribe", "openai-audio-compat"]
        model: str
        auth_mode: Literal["ai-studio", "vertex-ai"] = "ai-studio"
        base_url: str | None = None
        project: str | None = None
        location: str | None = None
        supports_word_timestamps: bool = True
        whole_audio: bool = True

    class AsrProviderEditableFields(BaseModel):
        """API 輸入與輸出共用的可編輯 ASR Provider 欄位型別。"""

        name: str
        kind: Literal["gemini-transcribe", "openai-audio-compat"] = "openai-audio-compat"
        model: str = ""
        auth_mode: Literal["ai-studio", "vertex-ai"] = "ai-studio"
        project: str | None = None
        location: str | None = None
        mode: Literal["verbatim", "smart"] = "verbatim"
        base_url: str | None = None
        api_key_env: str | None = None
        locality: Literal["local", "cloud"] | None = None
        supports_word_timestamps: bool = True
        whole_audio: bool = True
        max_upload_mb: float = 24.0
        timeout_sec: float = 120.0

    class AsrProviderOut(AsrProviderEditableFields):
        """不含明文凭證的具名 ASR Provider 設定。"""

        effective_locality: Literal["local", "cloud"]
        has_api_key: bool
        api_key_masked: str | None = None

    # 輸出維持既有 required 契約；輸入欄位仍沿用共用型別中的草稿預設值。
    for _required_asr_out_field in (
        "kind", "model", "supports_word_timestamps", "whole_audio",
        "max_upload_mb", "timeout_sec",
    ):
        AsrProviderOut.model_fields[_required_asr_out_field].default = PydanticUndefined
    AsrProviderOut.model_rebuild(force=True)

    class SettingsAsrResponse(BaseModel):
        """GET／PUT ASR 設定回應。"""

        privacy: str | None = None
        builtins: list[BuiltinAsrEngineOut] = Field(default_factory=list)
        providers: list[AsrProviderOut] = Field(default_factory=list)
        presets: list[AsrPresetOut] = Field(default_factory=list)
        config_path: str | None = None

    class PutAsrProviderIn(AsrProviderEditableFields):
        """可編輯 ASR Provider；api_key 省略保留、空字串刪除。"""

        api_key: str | None = None

        @field_validator("max_upload_mb", "timeout_sec", mode="before")
        @classmethod
        def _reject_boolean_numbers(cls, value: Any) -> Any:
            if isinstance(value, bool):
                raise ValueError("max_upload_mb 與 timeout_sec 須為大於 0 的數值，不可為布林值")
            return value

    class PutSettingsAsrRequest(BaseModel):
        """全量覆寫具名 ASR Provider 清單。"""

        providers: list[PutAsrProviderIn] = Field(default_factory=list)

    class ListAsrModelsRequest(PutAsrProviderIn):
        """POST /api/v1/settings/asr/models 請求模型（name 與 model 皆可留空）。"""

        name: str = ""

    class ListAsrModelsResponse(BaseModel):
        """ASR 可用模型清單查詢結果。"""

        ok: bool
        models: list[str] = Field(default_factory=list)
        recommended_models: list[str] = Field(default_factory=list)
        latency_ms: float = 0.0
        locality: Literal["local", "cloud"] | None = None
        error: str | None = None

    class TestAsrConnectionRequest(PutAsrProviderIn):
        """已存設定設定檔（僅 name）或完整 ASR 草稿的測試請求。"""

        name: str

    class TestAsrConnectionResponse(BaseModel):
        """ASR 模型與憑證探測結果。"""

        ok: bool
        latency_ms: float = 0.0
        message: str = ""
        summary: str | None = None
        locality: Literal["local", "cloud"] | None = None
        error: str | None = None

    # ── 設定 API 輔助函式 ─────────────────────────────────────────────────────

    _SETTINGS_PRESETS: list[dict[str, str]] = [
        {"id": "lmstudio", "label": "LM Studio", "base_url": "http://localhost:1234/v1"},
        {"id": "vllm", "label": "vLLM", "base_url": "http://localhost:8000/v1"},
        {"id": "litellm", "label": "LiteLLM", "base_url": "http://localhost:4000/v1"},
        {"id": "ollama", "label": "Ollama", "base_url": "http://localhost:11434/v1"},
    ]

    def _effective_config_write_path() -> Path:
        """回傳設定檔寫入目標路徑（未顯式指定時於執行期動態依當前 HOME 解析）。"""
        from pipeline.config import default_user_config_path  # noqa: PLC0415

        return config_path or default_user_config_path()

    def _get_provider_key(profile_name: str) -> str | None:
        """依優先序取得 Provider 的 API 金鑰（環境變數 → secrets 檔）。"""
        from pipeline.config import ProviderProfile, _parse_providers  # noqa: PLC0415
        from pipeline.llm.secrets import read_api_key  # noqa: PLC0415

        # 先嘗試從設定檔讀取 api_key_env
        cfg = _resolve_config()
        prof = getattr(cfg, "providers", {}).get(profile_name)
        if prof is not None and prof.api_key_env:
            env_val = os.environ.get(prof.api_key_env) or None
            if env_val:
                return env_val
        return read_api_key(profile_name, secrets_path=secrets_path)

    def _build_provider_out(name: str) -> ProviderOut:
        """將設定檔中的 Provider 轉換為 ProviderOut。"""
        from pipeline.llm.providers.openai_compat import _is_local_host  # noqa: PLC0415
        from pipeline.llm.secrets import mask_api_key, read_api_key  # noqa: PLC0415

        cfg = _resolve_config()
        prof = getattr(cfg, "providers", {}).get(name)
        if prof is None:
            raise KeyError(name)

        if prof.kind == "llama-server":
            # llama-server：locality 固定 local，無 API 金鑰
            return ProviderOut(
                name=name,
                kind=prof.kind,
                base_url=None,
                model=prof.model,
                locality=None,  # 不回傳覆寫值（固定 local）
                effective_locality="local",
                api_key_set=False,
                api_key_masked=None,
                model_path=prof.model_path,
                correction_thinking=prof.correction_thinking,
                summary_thinking=prof.summary_thinking,
                idle_timeout_min=prof.idle_timeout_min,
                extra_args=list(prof.extra_args),
                temperature=prof.temperature,
                top_p=prof.top_p,
                top_k=prof.top_k,
                min_p=prof.min_p,
                max_tokens=prof.max_tokens,
                context_size=prof.context_size,
            )

        # openai-compat
        # 有效 locality（覆寫值與推算值分開回傳，避免前端原樣回寫時把推算值固化為覆寫）
        if prof.locality is not None:
            effective_locality = prof.locality
        else:
            effective_locality = "local" if _is_local_host(prof.base_url) else "cloud"

        # api_key_set：先查 api_key_env 環境變數，再查 secrets 檔
        api_key_val: str | None = None
        if prof.api_key_env:
            api_key_val = os.environ.get(prof.api_key_env) or None
        if not api_key_val:
            api_key_val = read_api_key(name, secrets_path=secrets_path)

        api_key_set = bool(api_key_val)
        api_key_masked = mask_api_key(api_key_val) if api_key_val else None

        return ProviderOut(
            name=name,
            kind=prof.kind,
            base_url=prof.base_url or None,
            model=prof.model,
            api_key_env=prof.api_key_env,
            locality=prof.locality,
            effective_locality=effective_locality,
            api_key_set=api_key_set,
            api_key_masked=api_key_masked,
            correction_reasoning_effort=prof.correction_reasoning_effort,
            supports_sampling=prof.supports_sampling,
            supports_summary_json=prof.supports_summary_json,
            summary_reasoning_effort=prof.summary_reasoning_effort,
        )

    def _build_settings_response() -> SettingsLlmResponse:
        """以當前設定檔建立 SettingsLlmResponse。"""
        cfg = _resolve_config()
        providers_out = [
            _build_provider_out(name) for name in getattr(cfg, "providers", {})
        ]
        write_path = _effective_config_write_path()
        return SettingsLlmResponse(
            privacy=getattr(cfg, "privacy", None),
            llm=getattr(cfg, "llm", None),
            correction_llm=getattr(cfg, "correction_llm", None),
            summary_options=getattr(cfg, "summary_options", None),
            summary_llm=getattr(cfg, "summary_llm", None),
            providers=providers_out,
            config_path=str(write_path),
            presets=[SettingsPresetOut(**p) for p in _SETTINGS_PRESETS],
        )

    # ── 設定檔原子寫入共用 helper ─────────────────────────────────────────────────

    def _write_toml_atomic(write_path: Path, new_data: dict[str, Any]) -> None:
        from pipeline.toml_writer import serialize_toml  # noqa: PLC0415

        write_path.parent.mkdir(parents=True, exist_ok=True)
        toml_str = serialize_toml(new_data)
        tmp_p = write_path.with_suffix(".toml.tmp")
        try:
            tmp_p.write_text(toml_str, encoding="utf-8")
            os.replace(str(tmp_p), str(write_path))
        except Exception as exc:
            tmp_p.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"設定檔寫入失敗：{exc}") from exc

    def _restore_file_snapshot(
        path: Path,
        content: bytes | None,
        mode: int | None,
    ) -> None:
        """以 atomic replace 還原完整檔案；原本不存在則移除本次新建檔。"""
        if content is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(path.name + ".asr-rollback.tmp")
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
            if mode is not None:
                os.chmod(tmp_path, mode)
            os.replace(str(tmp_path), str(path))
        finally:
            tmp_path.unlink(missing_ok=True)

    def _atomic_config_write(
        update_fn: "Callable[[dict[str, Any]], dict[str, Any] | None]",
        *,
        require_existing: bool = False,
    ) -> bool:
        """原子讀合並寫設定檔；現有設定無法解析時拋出 HTTPException 409。

        :param update_fn: 接受現有資料 dict，回傳合並後的新 dict；回傳 None 表示無須寫入。
        :param require_existing: 若為 True 且設定檔不存在，直接回傳 False 不建檔。
        """
        import tomllib as _tomllib  # noqa: PLC0415

        write_path = _effective_config_write_path()
        with _config_lock:
            existing_data: dict[str, Any] = {}
            if write_path.is_file():
                try:
                    with open(write_path, "rb") as f:
                        existing_data = _tomllib.load(f)
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        status_code=409,
                        detail=f"現有設定檔無法解析，已拒絕寫入以免覆蓋：{write_path}（{exc}）",
                    ) from exc
            elif require_existing:
                return False

            new_data = update_fn(existing_data)
            if new_data is None:
                return False
            _write_toml_atomic(write_path, new_data)
            return True

    def _sync_domain_in_config(old_name: str, new_name: str | None) -> bool:
        """在設定鎖保護下，同步更新或清除 config.toml 頂層 domain 與 [pipeline].domain。"""

        def _update(existing_data: dict[str, Any]) -> dict[str, Any] | None:
            changed = False
            if existing_data.get("domain") == old_name:
                if new_name is None:
                    existing_data.pop("domain", None)
                else:
                    existing_data["domain"] = new_name
                changed = True

            pipeline_sec = existing_data.get("pipeline")
            if isinstance(pipeline_sec, dict) and pipeline_sec.get("domain") == old_name:
                pipeline_copy = dict(pipeline_sec)
                if new_name is None:
                    pipeline_copy.pop("domain", None)
                else:
                    pipeline_copy["domain"] = new_name
                if pipeline_copy:
                    existing_data["pipeline"] = pipeline_copy
                else:
                    existing_data.pop("pipeline", None)
                changed = True

            return existing_data if changed else None

        return _atomic_config_write(_update, require_existing=True)

    # ── Pipeline 設定 Pydantic 模型 ───────────────────────────────────────────

    class PipelineSettingsOut(BaseModel):
        """GET/PUT /api/v1/settings/pipeline 回應模型。"""

        engines: list[str] | None = None
        timing_engine: str | None = None
        diarization: str | None = None
        engine_concurrency: int | None = None
        language: str | None = None
        domain: str | None = None
        correction_llm: str | None = None
        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        no_summary: bool | None = None
        no_correction: bool | None = None
        docx: bool | None = None
        engine_languages: dict[str, str] | None = None
        voiceprint_enabled: bool | None = None
        # 有效值（套用 [pipeline] 後的展開值，供前端顯示）
        effective_engines: list[str] = Field(default_factory=lambda: ["cohere", "breeze", "qwen3"])
        effective_timing_engine: str = "cohere"
        effective_diarization: str = "nemotron3"
        effective_engine_concurrency: int = 3
        effective_language: str = "zh"
        effective_domain: str = "資安"
        effective_no_summary: bool = True  # API 內建預設：不產總結
        effective_no_correction: bool = False
        effective_docx: bool = False
        effective_engine_languages: dict[str, str] = Field(
            default_factory=lambda: {"cohere": "zh", "breeze": "zh", "qwen3": "zh"}
        )
        effective_voiceprint_enabled: bool = True

    class PutPipelineSettingsRequest(BaseModel):
        """PUT /api/v1/settings/pipeline 請求模型。"""

        engines: list[str] | None = None
        timing_engine: str | None = None
        diarization: str | None = None
        engine_concurrency: int | None = None
        language: str | None = None
        domain: str | None = None
        correction_llm: str | None = None
        summary_llm: str | None = None
        summary_options: dict[str, Any] | None = None
        no_summary: bool | None = None
        no_correction: bool | None = None
        docx: bool | None = None
        engine_languages: dict[str, str | None] | None = None
        voiceprint_enabled: bool | None = None

    def _read_raw_voiceprint_enabled() -> bool | None:
        """從設定檔讀取顯式設定的 ``[voiceprint].enabled``，未設定時回傳 ``None``。"""
        from pipeline.config import read_raw_config_toml  # noqa: PLC0415

        try:
            raw = read_raw_config_toml(config_path)
        except Exception:
            return None
        vp_sec = raw.get("voiceprint")
        if isinstance(vp_sec, dict) and "enabled" in vp_sec and isinstance(vp_sec["enabled"], bool):
            return vp_sec["enabled"]
        return None

    def _build_pipeline_settings_response() -> PipelineSettingsOut:
        """以當前設定檔建立 PipelineSettingsOut。"""
        cfg = _resolve_config()
        pl = getattr(cfg, "pipeline", None)
        from pipeline.config import (  # noqa: PLC0415
            PipelineSettings as _PS,
            VoiceprintSettings as _VPS,
            resolve_engine_language,
        )
        from pipeline.engines.base import normalize_language_hint  # noqa: PLC0415
        if pl is None:
            pl = _PS()
        vp = getattr(cfg, "voiceprint", None)
        if vp is None:
            vp = _VPS()

        effective_lang = pl.language or "zh"
        effective_engines = pl.engines or ["cohere", "breeze", "qwen3"]
        eff_engine_langs: dict[str, str] = {}
        for eng_name in effective_engines:
            resolved = resolve_engine_language(eng_name, effective_lang, pl.engine_languages) or "zh"
            if eng_name == "cohere":
                resolved = normalize_language_hint(resolved) or "zh"
            eff_engine_langs[eng_name] = resolved

        raw_vp_enabled = _read_raw_voiceprint_enabled()

        return PipelineSettingsOut(
            engines=pl.engines,
            timing_engine=pl.timing_engine,
            diarization=pl.diarization,
            engine_concurrency=pl.engine_concurrency,
            language=pl.language,
            domain=pl.domain,
            correction_llm=pl.correction_llm,
            summary_options=getattr(pl, "summary_options", None),
            summary_llm=pl.summary_llm,
            no_summary=pl.no_summary,
            no_correction=pl.no_correction,
            docx=pl.docx,
            engine_languages=pl.engine_languages,
            voiceprint_enabled=raw_vp_enabled,
            # effective（套用 [pipeline] 後的展開值）
            effective_engines=effective_engines,
            effective_timing_engine=(pl.timing_engine or "cohere") if (pl.timing_engine or "cohere") in effective_engines else effective_engines[0],
            effective_diarization=pl.diarization or "nemotron3",
            effective_engine_concurrency=pl.engine_concurrency or 3,
            effective_language=effective_lang,
            effective_domain=_effective_domain(cfg),
            effective_no_summary=bool(pl.no_summary) if pl.no_summary is not None else True,
            effective_no_correction=bool(pl.no_correction) if pl.no_correction is not None else False,
            effective_docx=bool(pl.docx) if pl.docx is not None else False,
            effective_engine_languages=eff_engine_langs,
            effective_voiceprint_enabled=bool(vp.enabled),
        )

    # ── GET /api/v1/settings/pipeline ────────────────────────────────────────────

    @app.get(
        "/api/v1/settings/pipeline",
        response_model=PipelineSettingsOut,
    )
    def get_settings_pipeline(
        _auth: None = Depends(_check_auth),
    ) -> PipelineSettingsOut:
        """回傳目前的流程設定（``[pipeline]`` 區段）。"""
        return _build_pipeline_settings_response()

    # ── PUT /api/v1/settings/pipeline ────────────────────────────────────────────

    @app.put(
        "/api/v1/settings/pipeline",
        response_model=PipelineSettingsOut,
    )
    def put_settings_pipeline(
        body: PutPipelineSettingsRequest,
        _auth: None = Depends(_check_auth),
    ) -> PipelineSettingsOut:
        """原子寫入流程設定（保留未知鍵；local-only 下拒絕雲端 LLM）。"""
        from pipeline.config import validate_engine_languages  # noqa: PLC0415
        from pipeline.llm.registry import parse_provider  # noqa: PLC0415

        # 1. 驗證 LLM 規格（correction_llm / summary_llm）
        cfg = _resolve_config()
        new_profiles = getattr(cfg, "providers", {})
        effective_privacy = getattr(cfg, "privacy", None) or "allow-cloud"
        if body.engines is not None:
            _validate_mac_engines(body.engines)
        pl_now = getattr(cfg, "pipeline", None)
        resolved_engines = (
            body.engines if "engines" in body.model_fields_set and body.engines is not None
            else list(getattr(pl_now, "engines", None) or ["cohere", "breeze", "qwen3"])
        )
        _validate_asr_engines_and_privacy(cfg, resolved_engines, privacy=effective_privacy)
        configured_timing = getattr(pl_now, "timing_engine", None)
        if "timing_engine" in body.model_fields_set and body.timing_engine:
            resolved_timing = body.timing_engine
        else:
            fallback_timing = configured_timing or "cohere"
            resolved_timing = fallback_timing if fallback_timing in resolved_engines else resolved_engines[0]
        if resolved_timing not in resolved_engines:
            raise HTTPException(
                status_code=400,
                detail=f"pipeline.timing_engine（{resolved_timing!r}）必須在 engines（{', '.join(resolved_engines)}）內",
            )

        from types import SimpleNamespace
        top = SimpleNamespace(summary_llm=getattr(cfg, "summary_llm", None), llm=getattr(cfg, "llm", None),
                              summary_options=getattr(cfg, "summary_options", None), providers=new_profiles)
        model = body.summary_llm if "summary_llm" in body.model_fields_set else getattr(pl_now, "summary_llm", None)
        raw = body.summary_options if "summary_options" in body.model_fields_set else getattr(pl_now, "summary_options", None)
        _summary_options(top, model or top.summary_llm or top.llm, model, raw)
        for field_label, spec in [
            ("pipeline.correction_llm", body.correction_llm),
            ("pipeline.summary_llm", body.summary_llm),
        ]:
            if not spec:
                continue
            try:
                p = parse_provider(spec, profiles=new_profiles,
                                   purpose="summary" if field_label.endswith("summary_llm") else "correction")
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"{field_label} 規格不合法：{exc}",
                ) from exc
            if effective_privacy == "local-only" and getattr(p, "locality", None) == "cloud":
                raise HTTPException(
                    status_code=400,
                    detail=f"local-only 模式下不能使用雲端 Provider（{field_label}={spec}）",
                )

        # 2. 驗證 engine_concurrency 與 diarization
        if body.engine_concurrency is not None and body.engine_concurrency <= 0:
            raise HTTPException(
                status_code=400,
                detail="pipeline.engine_concurrency 須為正整數",
            )
        cleaned_diarization: str | None = (
            _validate_diarization_backend(body.diarization)
            if body.diarization is not None
            else None
        )

        # 2b. 驗證 engine_languages（已知引擎鍵；cohere 不可設為 auto）
        try:
            validated_engine_languages = validate_engine_languages(
                body.engine_languages,
                allow_none_values=True,
                asr_profiles=getattr(cfg, "asr_providers", {}),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # 2c. 驗證 domain（空字串視為清除，非空時套用領域名稱規範）
        cleaned_domain: str | None = None
        if body.domain is not None:
            if body.domain.strip():
                from pipeline.glossary.repo import validate_domain_name  # noqa: PLC0415
                try:
                    cleaned_domain = validate_domain_name(body.domain)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

        # 3. 原子寫入
        def _update(existing: dict[str, Any]) -> dict[str, Any]:
            pipeline_data: dict[str, Any] = dict(existing.get("pipeline") or {})
            # 以 body 中明確設定的欄位覆寫
            fields_map = {
                "engines": body.engines,
                "timing_engine": body.timing_engine,
                "diarization": cleaned_diarization,
                "engine_concurrency": body.engine_concurrency,
                "language": body.language,
                "domain": cleaned_domain,
                "correction_llm": body.correction_llm,
                "summary_llm": body.summary_llm,
                "summary_options": body.summary_options,
                "no_summary": body.no_summary,
                "no_correction": body.no_correction,
                "docx": body.docx,
            }
            for key, value in fields_map.items():
                if value is not None:
                    pipeline_data[key] = value
                elif key in pipeline_data and body.model_fields_set and key in body.model_fields_set:
                    pipeline_data.pop(key, None)

            if "engine_languages" in body.model_fields_set:
                if validated_engine_languages is None:
                    pipeline_data.pop("engine_languages", None)
                else:
                    merged_el = dict(pipeline_data.get("engine_languages") or {})
                    for eng_name, lang_val in validated_engine_languages.items():
                        if lang_val is None:
                            merged_el.pop(eng_name, None)
                        else:
                            merged_el[eng_name] = lang_val
                    if merged_el:
                        pipeline_data["engine_languages"] = merged_el
                    else:
                        pipeline_data.pop("engine_languages", None)

            if pipeline_data:
                existing["pipeline"] = pipeline_data
            elif "pipeline" in existing:
                del existing["pipeline"]

            if "voiceprint_enabled" in body.model_fields_set:
                vp_data: dict[str, Any] = dict(existing.get("voiceprint") or {})
                if body.voiceprint_enabled is not None:
                    vp_data["enabled"] = bool(body.voiceprint_enabled)
                else:
                    vp_data.pop("enabled", None)
                if vp_data:
                    existing["voiceprint"] = vp_data
                else:
                    existing.pop("voiceprint", None)
            return existing

        _atomic_config_write(_update)
        _sys_status_cache[0] = None
        return _build_pipeline_settings_response()

    # ── ASR 引擎設定（Ticket 71）─────────────────────────────────────────

    _ASR_PRESETS = [
        AsrPresetOut(id="gemini-ai-studio", label="Google AI Studio", kind="gemini-transcribe", model="gemini-transcribe-1"),
        AsrPresetOut(id="gemini-vertex", label="Google Vertex AI", kind="gemini-transcribe", model="gemini-transcribe-1", auth_mode="vertex-ai", location="global"),
        AsrPresetOut(id="openai-whisper", label="OpenAI Whisper", kind="openai-audio-compat", model="whisper-1", base_url="https://api.openai.com/v1"),
        AsrPresetOut(id="openai-gpt4o", label="OpenAI GPT-4o Transcribe", kind="openai-audio-compat", model="gpt-4o-transcribe", base_url="https://api.openai.com/v1"),
        AsrPresetOut(id="groq-whisper", label="Groq Whisper", kind="openai-audio-compat", model="whisper-large-v3-turbo", base_url="https://api.groq.com/openai/v1"),
    ]

    def _asr_profile_values(profile: PutAsrProviderIn) -> dict[str, Any]:
        values = profile.model_dump(exclude={"api_key"}, exclude_none=True)
        values.pop("name", None)
        return values

    def _asr_api_key(profile_name: str, profile: Any) -> str | None:
        from pipeline.llm.secrets import read_asr_api_key  # noqa: PLC0415
        if profile.api_key_env:
            value = os.environ.get(profile.api_key_env) or None
            if value:
                return value
        return read_asr_api_key(profile_name, secrets_path=secrets_path)

    def _asr_provider_out(name: str, profile: Any) -> AsrProviderOut:
        from pipeline.llm.secrets import mask_api_key  # noqa: PLC0415
        key = _asr_api_key(name, profile)
        return AsrProviderOut(
            name=name,
            kind=profile.kind,
            model=profile.model,
            auth_mode=profile.auth_mode,
            project=profile.project,
            location=profile.location,
            mode=profile.mode,
            base_url=profile.base_url or None,
            api_key_env=profile.api_key_env,
            locality=profile.locality,
            effective_locality=profile.effective_locality,
            supports_word_timestamps=profile.supports_word_timestamps,
            whole_audio=profile.whole_audio,
            max_upload_mb=profile.max_upload_mb,
            timeout_sec=profile.timeout_sec,
            has_api_key=bool(key),
            api_key_masked=mask_api_key(key) if key else None,
        )

    def _build_asr_settings_response() -> SettingsAsrResponse:
        from pipeline import platform_info as _platform_info  # noqa: PLC0415

        cfg = _resolve_config()
        snap = _platform_info.get_platform_snapshot()
        builtins = [
            BuiltinAsrEngineOut(**item)
            for item in _platform_info.builtin_engine_capabilities(snap.accelerator)
        ]
        return SettingsAsrResponse(
            privacy=getattr(cfg, "privacy", None),
            builtins=builtins,
            providers=[
                _asr_provider_out(name, profile)
                for name, profile in getattr(cfg, "asr_providers", {}).items()
            ],
            presets=_ASR_PRESETS,
            config_path=str(_effective_config_write_path()),
        )

    @app.get("/api/v1/settings/asr", response_model=SettingsAsrResponse)
    def get_settings_asr(_auth: None = Depends(_check_auth)) -> SettingsAsrResponse:
        """回傳本機引擎、ASR Provider 範本與遮罩後的設定；永不回傳明文金鑰。"""
        return _build_asr_settings_response()

    @app.put("/api/v1/settings/asr", response_model=SettingsAsrResponse)
    def put_settings_asr(
        body: PutSettingsAsrRequest,
        _auth: None = Depends(_check_auth),
    ) -> SettingsAsrResponse:
        """原子更新 config 與獨立 secrets 區段，並阻擋刪除仍被預設流程引用的設定。"""
        from pipeline.asr_settings import validate_asr_privacy  # noqa: PLC0415
        from pipeline.config import _PROVIDER_NAME_RE, _parse_asr_providers  # noqa: PLC0415
        from pipeline.llm.secrets import delete_asr_api_key, write_asr_api_key  # noqa: PLC0415

        names = [profile.name for profile in body.providers]
        if len(names) != len(set(names)):
            raise HTTPException(status_code=400, detail="providers 不可包含重複名稱")
        for name in names:
            if not _PROVIDER_NAME_RE.match(name):
                raise HTTPException(status_code=400, detail=f"ASR Provider 名稱不合法：{name!r}")
        raw_profiles = {profile.name: _asr_profile_values(profile) for profile in body.providers}
        try:
            new_profiles = _parse_asr_providers({"asr_providers": raw_profiles}, _effective_config_write_path())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        cfg = _resolve_config()
        pl = getattr(cfg, "pipeline", None)
        referenced = {
            engine for engine in (getattr(pl, "engines", None) or [])
            if engine.startswith("asr:") and engine[4:] not in new_profiles
        }
        default_timing = getattr(pl, "timing_engine", None)
        if default_timing and default_timing.startswith("asr:") and default_timing[4:] not in new_profiles:
            referenced.add(default_timing)
        for engine in (getattr(pl, "engine_languages", None) or {}):
            if engine.startswith("asr:") and engine[4:] not in new_profiles:
                referenced.add(engine)
        if referenced:
            raise HTTPException(
                status_code=409,
                detail=f"設定檔仍被預設流程引用，請先更新 engines、timing_engine 或 engine_languages：{'、'.join(sorted(referenced))}",
            )
        try:
            effective_engines = list(getattr(pl, "engines", None) or ["cohere", "breeze", "qwen3"])
            validate_asr_privacy(effective_engines, new_profiles, getattr(cfg, "privacy", None) or "allow-cloud")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        def _update_asr(existing: dict[str, Any]) -> dict[str, Any]:
            if raw_profiles:
                existing["asr_providers"] = raw_profiles
            else:
                existing.pop("asr_providers", None)
            return existing

        # config.toml 與 secrets.toml 視為單一交易：任一寫入失敗即還原兩個完整快照。
        from pipeline.llm.secrets import _get_secrets_path  # noqa: PLC0415

        config_write_path = _effective_config_write_path()
        effective_secrets_path = _get_secrets_path(secrets_path)
        with _config_lock:
            snapshots = {
                path: (
                    path.read_bytes() if path.is_file() else None,
                    (path.stat().st_mode & 0o777) if path.is_file() else None,
                )
                for path in (config_write_path, effective_secrets_path)
            }
            try:
                _atomic_config_write(_update_asr)
                for removed in getattr(cfg, "asr_providers", {}):
                    if removed not in raw_profiles:
                        delete_asr_api_key(removed, secrets_path=secrets_path)
                for profile in body.providers:
                    if profile.api_key is None:
                        continue
                    if profile.api_key == "":
                        delete_asr_api_key(profile.name, secrets_path=secrets_path)
                    else:
                        write_asr_api_key(profile.name, profile.api_key, secrets_path=secrets_path)
            except Exception as exc:
                rollback_errors: list[str] = []
                for path in (effective_secrets_path, config_write_path):
                    content, mode = snapshots[path]
                    try:
                        _restore_file_snapshot(path, content, mode)
                    except Exception as rollback_exc:  # noqa: BLE001
                        rollback_errors.append(f"{path.name}: {rollback_exc}")
                if isinstance(exc, HTTPException) and not rollback_errors:
                    raise
                detail = f"ASR 設定寫入失敗：{exc}"
                if rollback_errors:
                    detail += "；還原失敗：" + "、".join(rollback_errors)
                raise HTTPException(status_code=500, detail=detail) from exc
        _sys_status_cache[0] = None
        return _build_asr_settings_response()

    def _redact_probe_secret(text: str, api_key: str | None) -> str:
        """避免探測錯誤訊息洩漏 API 金鑰。"""
        if not api_key:
            return text
        return text.replace(api_key, "***")

    def _resolve_asr_probe_profile(
        body: PutAsrProviderIn,
        *,
        require_model: bool,
    ) -> tuple[Any | None, str | None]:
        """解析已存或草稿 ASR 探測設定，修正明確清空金鑰（api_key=''）不回退舊金鑰。"""
        from dataclasses import replace  # noqa: PLC0415
        from pipeline.config import _PROVIDER_NAME_RE, _parse_asr_providers  # noqa: PLC0415

        cfg = _resolve_config()
        saved = getattr(cfg, "asr_providers", {}).get(body.name) if body.name else None
        is_saved_only = saved is not None and bool(body.name) and body.model_fields_set <= {"name"}
        if is_saved_only:
            profile = replace(saved)
        elif body.name and saved is None and body.model_fields_set <= {"name"}:
            return None, f"找不到 ASR 設定檔：{body.name!r}"
        else:
            values = _asr_profile_values(body)
            # 若允許無模型查詢清單，但草稿帶了已存名稱且未送完整欄位，則以已存設定為基準套用覆寫
            if saved is not None:
                base_values = {
                    "kind": saved.kind,
                    "model": saved.model,
                    "auth_mode": saved.auth_mode,
                    "project": saved.project,
                    "location": saved.location,
                    "mode": saved.mode,
                    "base_url": saved.base_url or None,
                    "api_key_env": saved.api_key_env,
                    "locality": saved.locality,
                    "supports_word_timestamps": saved.supports_word_timestamps,
                    "whole_audio": saved.whole_audio,
                    "max_upload_mb": saved.max_upload_mb,
                    "timeout_sec": saved.timeout_sec,
                }
                for key in body.model_fields_set - {"name", "api_key"}:
                    if key in values:
                        base_values[key] = values[key]
                    else:
                        base_values.pop(key, None)
                values = {k: v for k, v in base_values.items() if v is not None}
            raw_model = str(values.get("model") or "")
            if require_model and not raw_model.strip():
                return None, "請先輸入或載入並選擇要測試的模型名稱"
            placeholder_model_used = False
            if not require_model and not raw_model.strip():
                values["model"] = "_probe"
                placeholder_model_used = True
            probe_name = body.name if _PROVIDER_NAME_RE.match(body.name) else "draft"
            try:
                profile = _parse_asr_providers(
                    {"asr_providers": {probe_name: values}},
                    _effective_config_write_path(),
                )[probe_name]
            except ValueError as exc:
                return None, str(exc)
            if placeholder_model_used:
                profile = replace(profile, model="")
            if saved is not None:
                profile = replace(profile, name=body.name)

        explicit_key = "api_key" in body.model_fields_set and body.api_key is not None
        if explicit_key:
            if body.api_key != "":
                profile = replace(profile, api_key=body.api_key)
            else:
                env_key = os.environ.get(profile.api_key_env) or None if profile.api_key_env else None
                profile = replace(profile, api_key=env_key)
        elif profile.api_key is None:
            env_key = os.environ.get(profile.api_key_env) or None if profile.api_key_env else None
            if env_key:
                profile = replace(profile, api_key=env_key)
            elif saved is not None:
                from pipeline.llm.secrets import read_asr_api_key  # noqa: PLC0415

                profile = replace(profile, api_key=read_asr_api_key(body.name, secrets_path=secrets_path))

        if require_model and not profile.model.strip():
            return None, "請先輸入或載入並選擇要測試的模型名稱"
        return profile, None

    @app.post("/api/v1/settings/asr/models", response_model=ListAsrModelsResponse)
    def list_settings_asr_models(
        body: ListAsrModelsRequest,
        _auth: None = Depends(_check_auth),
    ) -> ListAsrModelsResponse:
        """查詢已存或草稿 ASR 端點的可用模型清單，不儲存設定且不上傳任何音訊。"""
        profile, err = _resolve_asr_probe_profile(body, require_model=False)
        if err is not None or profile is None:
            return ListAsrModelsResponse(ok=False, error=err or "無法解析 ASR 設定")

        lister = asr_list_models_fn
        if lister is None:
            from pipeline.engines.cloud import list_asr_models  # noqa: PLC0415

            lister = list_asr_models

        started = time.monotonic()
        try:
            raw_result = lister(profile)
            if isinstance(raw_result, list):
                models_list = [str(item) for item in raw_result if isinstance(item, str) and item.strip()]
                recommended_list: list[str] = []
            elif isinstance(raw_result, dict):
                models_list = [
                    str(item) for item in (raw_result.get("models") or [])
                    if isinstance(item, str) and item.strip()
                ]
                recommended_list = [
                    str(item) for item in (raw_result.get("recommended_models") or [])
                    if isinstance(item, str) and item.strip()
                ]
            else:
                models_list = []
                recommended_list = []
            return ListAsrModelsResponse(
                ok=True,
                models=models_list,
                recommended_models=recommended_list,
                latency_ms=(time.monotonic() - started) * 1000,
                locality=profile.effective_locality,
            )
        except Exception as exc:
            detail = _redact_probe_secret(str(exc) or type(exc).__name__, profile.api_key)
            return ListAsrModelsResponse(
                ok=False,
                latency_ms=(time.monotonic() - started) * 1000,
                locality=profile.effective_locality,
                error=detail,
            )

    @app.post("/api/v1/settings/asr/test", response_model=TestAsrConnectionResponse)
    def test_settings_asr(
        body: TestAsrConnectionRequest,
        _auth: None = Depends(_check_auth),
    ) -> TestAsrConnectionResponse:
        """測試已存或草稿 ASR 指定模型；測試替身邊界之外不儲存、不上傳會議音訊。"""
        profile, err = _resolve_asr_probe_profile(body, require_model=True)
        if err is not None or profile is None:
            return TestAsrConnectionResponse(ok=False, message="測試失敗", error=err or "無法解析 ASR 設定")

        probe = asr_test_fn
        if probe is None:
            from pipeline.engines.cloud import test_asr_connection  # noqa: PLC0415

            probe = test_asr_connection
        started = time.monotonic()
        try:
            result = probe(profile)
            if isinstance(result, str):
                result = {"message": result}
            result = result or {}
            return TestAsrConnectionResponse(
                ok=True,
                latency_ms=(time.monotonic() - started) * 1000,
                message=str(result.get("message") or f"模型 {profile.model} 驗證成功"),
                summary=str(result["summary"]) if result.get("summary") is not None else profile.model,
                locality=profile.effective_locality,
            )
        except Exception as exc:
            detail = _redact_probe_secret(str(exc) or type(exc).__name__, profile.api_key)
            return TestAsrConnectionResponse(
                ok=False,
                latency_ms=(time.monotonic() - started) * 1000,
                message="ASR 模型測試失敗",
                locality=profile.effective_locality,
                error=detail,
            )

    # ── 聲紋設定 Pydantic 模型與端點（Ticket 62）──────────────────────────

    class VoiceprintSettingsOut(BaseModel):
        """GET/PUT /api/v1/voiceprints/settings 回應模型。"""

        enabled: bool = True
        campplus_threshold: float = 0.65
        campplus_margin: float = 0.08
        pyannote_threshold: float = 0.65
        pyannote_margin: float = 0.08
        ja_verified: bool = False

    class PutVoiceprintSettingsRequest(BaseModel):
        """PUT /api/v1/voiceprints/settings 請求模型。"""

        enabled: bool | None = None
        campplus_threshold: float | None = None
        campplus_margin: float | None = None
        pyannote_threshold: float | None = None
        pyannote_margin: float | None = None
        ja_verified: bool | None = None

        @field_validator(
            "campplus_threshold",
            "campplus_margin",
            "pyannote_threshold",
            "pyannote_margin",
            mode="before",
        )
        @classmethod
        def _reject_bool_for_floats(cls, v: Any) -> Any:
            if isinstance(v, bool):
                raise ValueError("聲紋門檻與 Margin 參數不可為布林值")
            return v

        @field_validator("enabled", "ja_verified", mode="before")
        @classmethod
        def _reject_non_bool_flags(cls, v: Any) -> Any:
            if v is not None and not isinstance(v, bool):
                raise ValueError("聲紋布林旗標須為布林值")
            return v

    def _build_voiceprint_settings_response() -> VoiceprintSettingsOut:
        from pipeline.config import VoiceprintSettings as _VPS  # noqa: PLC0415

        cfg = _resolve_config()
        vp = getattr(cfg, "voiceprint", None) or _VPS()
        return VoiceprintSettingsOut(
            enabled=bool(vp.enabled),
            campplus_threshold=float(vp.campplus_threshold),
            campplus_margin=float(vp.campplus_margin),
            pyannote_threshold=float(vp.pyannote_threshold),
            pyannote_margin=float(vp.pyannote_margin),
            ja_verified=bool(vp.ja_verified),
        )

    @app.get(
        "/api/v1/voiceprints/settings",
        response_model=VoiceprintSettingsOut,
    )
    def get_voiceprints_settings(
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintSettingsOut:
        """回傳目前的聲紋比對設定（``[voiceprint]`` 區段）。"""
        return _build_voiceprint_settings_response()

    @app.put(
        "/api/v1/voiceprints/settings",
        response_model=VoiceprintSettingsOut,
        responses={400: {"description": "聲紋設定數值超出允許範圍"}},
    )
    def put_voiceprints_settings(
        body: PutVoiceprintSettingsRequest,
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintSettingsOut:
        """原子寫入 ``[voiceprint]`` 設定並與流程設定的 ``voiceprint_enabled`` 同步。"""
        from pipeline.config import VoiceprintSettings as _VPS, validate_voiceprint_settings  # noqa: PLC0415

        cfg = _resolve_config()
        cur = getattr(cfg, "voiceprint", None) or _VPS()
        try:
            validated = validate_voiceprint_settings(
                enabled=body.enabled if body.enabled is not None else cur.enabled,
                campplus_threshold=(
                    body.campplus_threshold
                    if body.campplus_threshold is not None
                    else cur.campplus_threshold
                ),
                campplus_margin=(
                    body.campplus_margin
                    if body.campplus_margin is not None
                    else cur.campplus_margin
                ),
                pyannote_threshold=(
                    body.pyannote_threshold
                    if body.pyannote_threshold is not None
                    else cur.pyannote_threshold
                ),
                pyannote_margin=(
                    body.pyannote_margin
                    if body.pyannote_margin is not None
                    else cur.pyannote_margin
                ),
                ja_verified=(
                    body.ja_verified if body.ja_verified is not None else cur.ja_verified
                ),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        def _update(existing: dict[str, Any]) -> dict[str, Any]:
            existing["voiceprint"] = {
                "enabled": validated.enabled,
                "campplus_threshold": validated.campplus_threshold,
                "campplus_margin": validated.campplus_margin,
                "pyannote_threshold": validated.pyannote_threshold,
                "pyannote_margin": validated.pyannote_margin,
                "ja_verified": validated.ja_verified,
            }
            return existing

        _atomic_config_write(_update)
        return _build_voiceprint_settings_response()

    # ── 聲紋名冊、樣本管理與音訊串流端點（Ticket 62）─────────────────────

    _VOICEPRINT_AUDIO_EXTENSIONS = frozenset({
        ".m4a", ".mp3", ".mp4", ".wav", ".aac", ".flac", ".ogg", ".mov", ".webm", ".mkv", ".m4v",
    })

    class VoiceprintProfileOut(BaseModel):
        """人物聲紋名冊摘要模型。"""

        profile_id: str
        display_name: str
        notes: str = ""
        sample_count: int = 0
        prototype_models: list[str] = Field(default_factory=list)
        created_at: str
        updated_at: str

    class VoiceprintProfilesResponse(BaseModel):
        """人物聲紋名冊列表回應模型。"""

        profiles: list[VoiceprintProfileOut]
        total: int

    class VoiceprintSampleOut(BaseModel):
        """單筆乾淨語音樣本模型。"""

        sample_id: str
        profile_id: str
        source_type: str
        source_job_id: str | None = None
        source_speaker_label: str | None = None
        language: str
        duration_sec: float
        embedding_models: list[str] = Field(default_factory=list)
        created_at: str

    class VoiceprintPrototypeSummaryOut(BaseModel):
        """人物依模型分類之聲紋原型摘要模型。"""

        embedding_model: str
        embedding_dim: int
        sample_count: int
        updated_at: str

    class VoiceprintProfileDetailOut(VoiceprintProfileOut):
        """單一人物聲紋詳情回應模型（含樣本與原型摘要）。"""

        samples: list[VoiceprintSampleOut] = Field(default_factory=list)
        prototypes: list[VoiceprintPrototypeSummaryOut] = Field(default_factory=list)

    class CreateVoiceprintProfileRequest(BaseModel):
        """建立人物聲紋 Profile 請求模型。"""

        display_name: str = Field(..., min_length=1, description="人物顯示名稱")
        notes: str = Field("", description="備註")

        @field_validator("display_name")
        @classmethod
        def _validate_name(cls, v: str) -> str:
            from pipeline.voiceprint.repo import _validate_display_name  # noqa: PLC0415

            return _validate_display_name(v)

    class UpdateVoiceprintProfileRequest(BaseModel):
        """更新人物聲紋 Profile 請求模型。"""

        display_name: str | None = None
        notes: str | None = None

        @field_validator("display_name")
        @classmethod
        def _validate_name(cls, v: str | None) -> str | None:
            if v is None:
                return None
            from pipeline.voiceprint.repo import _validate_display_name  # noqa: PLC0415

            return _validate_display_name(v)

        @model_validator(mode="after")
        def _require_any_field(self) -> Any:
            if self.display_name is None and self.notes is None:
                raise ValueError("請至少提供 display_name 或 notes")
            return self

    class DeleteVoiceprintProfileResponse(BaseModel):
        """永久刪除人物 Profile 回應模型。"""

        deleted: bool = True
        profile_id: str

    class UploadVoiceprintSampleResponse(BaseModel):
        """新增／匯入聲紋樣本回應模型。"""

        sample: VoiceprintSampleOut
        duration_sec: float
        embedding_model: str
        prototype_models: list[str]
        profile_sample_count: int

    class DeleteVoiceprintSampleResponse(BaseModel):
        """刪除單筆聲紋樣本回應模型。"""

        deleted: bool = True
        sample_id: str
        profile_id: str
        prototype_models: list[str]

    def _vp_profile_to_out(p: Any) -> VoiceprintProfileOut:
        return VoiceprintProfileOut(
            profile_id=p.profile_id,
            display_name=p.display_name,
            notes=p.notes,
            sample_count=int(p.sample_count),
            prototype_models=list(p.prototype_models),
            created_at=str(p.created_at),
            updated_at=str(p.updated_at),
        )

    def _vp_sample_to_out(s: Any) -> VoiceprintSampleOut:
        return VoiceprintSampleOut(
            sample_id=s.sample_id,
            profile_id=s.profile_id,
            source_type=s.source_type,
            source_job_id=s.source_job_id,
            source_speaker_label=s.source_speaker_label,
            language=s.language,
            duration_sec=float(s.duration_sec),
            embedding_models=list(s.embedding_models),
            created_at=str(s.created_at),
        )

    def _validate_vp_id_segment(value: str, label: str) -> str:
        from pipeline.voiceprint.repo import validate_safe_identifier  # noqa: PLC0415

        try:
            return validate_safe_identifier(value, label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _stream_upload_to_temp_file(upload: UploadFile, suffix: str) -> Path:
        fd, tmp_name = tempfile.mkstemp(prefix="vp-upload-", suffix=suffix)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                while True:
                    chunk = upload.file.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"音訊暫存失敗：{exc}") from exc
        return tmp_path

    def _safe_wav_stream_response(
        target_path: Path,
        managed_base_dir: Path,
        *,
        not_found_detail: str,
    ) -> Any:
        if target_path.is_symlink():
            raise HTTPException(status_code=403, detail="不允許存取符號連結音訊檔")
        base_resolved = managed_base_dir.resolve()
        resolved = target_path.resolve()
        if not resolved.is_relative_to(base_resolved):
            raise HTTPException(status_code=403, detail="不允許存取受管理目錄以外的音訊路徑")
        if resolved.suffix.lower() != ".wav":
            raise HTTPException(status_code=403, detail="僅允許串流受管理的 .wav 音訊檔")
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail=not_found_detail)
        headers = {"Content-Disposition": _content_disposition(resolved.name, download=False)}
        return FileResponse(resolved, media_type="audio/wav", headers=headers)

    @app.get(
        "/api/v1/voiceprints/profiles",
        response_model=VoiceprintProfilesResponse,
    )
    def list_voiceprint_profiles(
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintProfilesResponse:
        """列出本機聲紋名冊中的所有人物。"""
        vp_repo = _open_voiceprint_repo()
        try:
            profiles = vp_repo.list_profiles()
        finally:
            _close_quietly(vp_repo)
        items = [_vp_profile_to_out(p) for p in profiles]
        return VoiceprintProfilesResponse(profiles=items, total=len(items))

    @app.get(
        "/api/v1/voiceprints/profiles/{profile_id}",
        response_model=VoiceprintProfileDetailOut,
        responses={404: {"description": "人物 Profile 不存在"}},
    )
    def get_voiceprint_profile(
        profile_id: str,
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintProfileDetailOut:
        """取得單一人物聲紋詳情（含樣本明細與依模型分類之原型摘要）。"""
        _validate_vp_id_segment(profile_id, "profile_id")
        vp_repo = _open_voiceprint_repo()
        try:
            prof = vp_repo.get_profile(profile_id)
            if prof is None:
                raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{profile_id}")
            samples = vp_repo.list_samples(profile_id)
            protos = vp_repo.list_prototypes(profile_id=profile_id)
        finally:
            _close_quietly(vp_repo)
        return VoiceprintProfileDetailOut(
            **_vp_profile_to_out(prof).model_dump(),
            samples=[_vp_sample_to_out(s) for s in samples],
            prototypes=[
                VoiceprintPrototypeSummaryOut(
                    embedding_model=pt.embedding_model,
                    embedding_dim=pt.embedding_dim,
                    sample_count=pt.sample_count,
                    updated_at=str(pt.updated_at),
                )
                for pt in protos
            ],
        )

    @app.post(
        "/api/v1/voiceprints/profiles",
        response_model=VoiceprintProfileOut,
        status_code=201,
        responses={400: {"description": "人物名稱不合法"}},
    )
    def create_voiceprint_profile(
        body: CreateVoiceprintProfileRequest,
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintProfileOut:
        """建立本機人物聲紋 Profile。"""
        vp_repo = _open_voiceprint_repo()
        try:
            created = vp_repo.create_profile(body.display_name, body.notes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            _close_quietly(vp_repo)
        return _vp_profile_to_out(created)

    @app.patch(
        "/api/v1/voiceprints/profiles/{profile_id}",
        response_model=VoiceprintProfileOut,
        responses={
            400: {"description": "更新參數不合法"},
            404: {"description": "人物 Profile 不存在"},
        },
    )
    def update_voiceprint_profile(
        profile_id: str,
        body: UpdateVoiceprintProfileRequest,
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintProfileOut:
        """修改人物顯示名稱或備註。"""
        _validate_vp_id_segment(profile_id, "profile_id")
        vp_repo = _open_voiceprint_repo()
        try:
            updated = vp_repo.update_profile(
                profile_id,
                display_name=body.display_name,
                notes=body.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            _close_quietly(vp_repo)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{profile_id}")
        return _vp_profile_to_out(updated)

    @app.delete(
        "/api/v1/voiceprints/profiles/{profile_id}",
        response_model=DeleteVoiceprintProfileResponse,
        responses={404: {"description": "人物 Profile 不存在"}},
    )
    def delete_voiceprint_profile(
        profile_id: str,
        _auth: None = Depends(_check_auth),
    ) -> DeleteVoiceprintProfileResponse:
        """永久刪除人物 Profile（含樣本、向量、原型、任務映射與磁碟音訊檔；不動舊逐字稿／總結）。"""
        _validate_vp_id_segment(profile_id, "profile_id")
        vp_repo = _open_voiceprint_repo()
        try:
            ok = vp_repo.delete_profile(profile_id)
        finally:
            _close_quietly(vp_repo)
        if not ok:
            raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{profile_id}")
        return DeleteVoiceprintProfileResponse(deleted=True, profile_id=profile_id)

    @app.post(
        "/api/v1/voiceprints/profiles/{profile_id}/samples",
        response_model=UploadVoiceprintSampleResponse,
        status_code=201,
        responses={
            400: {"description": "音訊格式不支援、語言不合法或有效語音不足 2 秒"},
            404: {"description": "人物 Profile 不存在"},
        },
    )
    def upload_voiceprint_sample(
        profile_id: str,
        audio: UploadFile = File(..., description="自然語音音訊／視訊檔"),
        language: str = Form("unknown", description="語音語言標記（zh / en / ja / unknown）"),
        _auth: None = Depends(_check_auth),
    ) -> UploadVoiceprintSampleResponse:
        """上傳自然語音檔，擷取 2–20 秒乾淨單人語音、計算聲紋向量並更新原型。"""
        from pipeline.voiceprint.clips import (  # noqa: PLC0415
            InsufficientCleanSpeechError,
            extract_clean_clip_from_upload,
        )
        from pipeline.voiceprint.repo import VALID_SAMPLE_LANGUAGES  # noqa: PLC0415

        _validate_vp_id_segment(profile_id, "profile_id")
        lang = (language or "unknown").strip().lower()
        if lang not in VALID_SAMPLE_LANGUAGES:
            raise HTTPException(
                status_code=400,
                detail=f"不支援的語言標記：{language!r}；可用：{', '.join(sorted(VALID_SAMPLE_LANGUAGES))}",
            )

        suffix = Path(audio.filename or "").suffix.lower()
        if suffix not in _VOICEPRINT_AUDIO_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"不支援的音訊格式：{suffix!r}",
            )

        vp_repo = _open_voiceprint_repo()
        tmp_upload: Path | None = None
        target_clip: Path | None = None
        try:
            if vp_repo.get_profile(profile_id) is None:
                raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{profile_id}")

            tmp_upload = _stream_upload_to_temp_file(audio, suffix)
            sample_id = str(_uuid_module.uuid4())
            target_clip = vp_repo.sample_clip_path(profile_id, sample_id)
            try:
                duration_sec = extract_clean_clip_from_upload(tmp_upload, target_clip)
            except InsufficientCleanSpeechError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except (ValueError, RuntimeError, FileNotFoundError) as exc:
                raise HTTPException(status_code=400, detail=f"音訊處理失敗：{exc}") from exc

            try:
                extractor = _effective_voiceprint_extractor()
                vector = extractor.extract(target_clip)
                model_name = str(getattr(extractor, "model_name", "campplus_zh_en_advanced"))
            except Exception as exc:
                target_clip.unlink(missing_ok=True)
                raise HTTPException(status_code=500, detail=f"聲紋向量抽取失敗：{exc}") from exc

            try:
                created_sample = vp_repo.add_sample(
                    profile_id=profile_id,
                    sample_id=sample_id,
                    source_type="enrollment_upload",
                    duration_sec=duration_sec,
                    clip_path=target_clip,
                    embeddings={model_name: vector},
                    language=lang,
                )
            except Exception:
                target_clip.unlink(missing_ok=True)
                raise

            refreshed = vp_repo.get_profile(profile_id)
            assert refreshed is not None
            return UploadVoiceprintSampleResponse(
                sample=_vp_sample_to_out(created_sample),
                duration_sec=float(duration_sec),
                embedding_model=model_name,
                prototype_models=list(refreshed.prototype_models),
                profile_sample_count=int(refreshed.sample_count),
            )
        finally:
            if tmp_upload is not None:
                tmp_upload.unlink(missing_ok=True)
            _close_quietly(vp_repo)

    @app.get(
        "/api/v1/voiceprints/samples/{sample_id}/audio",
        responses={
            200: {"description": "乾淨語音樣本 WAV 音訊串流"},
            403: {"description": "路徑安全校驗失敗"},
            404: {"description": "樣本或音訊檔不存在"},
        },
    )
    def get_voiceprint_sample_audio(
        sample_id: str,
        _auth: None = Depends(_check_auth),
    ) -> Any:
        """串流聲紋樣本之乾淨 WAV 音訊（嚴格防路徑穿越）。"""
        _validate_vp_id_segment(sample_id, "sample_id")
        vp_repo = _open_voiceprint_repo()
        try:
            sample = vp_repo.get_sample(sample_id)
            if sample is None:
                raise HTTPException(status_code=404, detail=f"找不到聲紋樣本：{sample_id}")
            try:
                resolved_clip = vp_repo.resolve_sample_clip_path(sample)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            return _safe_wav_stream_response(
                resolved_clip,
                vp_repo.clips_dir,
                not_found_detail=f"找不到樣本音訊檔：{sample_id}",
            )
        finally:
            _close_quietly(vp_repo)

    @app.delete(
        "/api/v1/voiceprints/samples/{sample_id}",
        response_model=DeleteVoiceprintSampleResponse,
        responses={404: {"description": "樣本不存在"}},
    )
    def delete_voiceprint_sample(
        sample_id: str,
        _auth: None = Depends(_check_auth),
    ) -> DeleteVoiceprintSampleResponse:
        """刪除單筆語音樣本、移除磁碟音訊檔並重算所屬人物原型。"""
        _validate_vp_id_segment(sample_id, "sample_id")
        vp_repo = _open_voiceprint_repo()
        try:
            sample = vp_repo.get_sample(sample_id)
            if sample is None:
                raise HTTPException(status_code=404, detail=f"找不到聲紋樣本：{sample_id}")
            profile_id = sample.profile_id
            vp_repo.delete_sample(sample_id)
            prof = vp_repo.get_profile(profile_id)
            proto_models = list(prof.prototype_models) if prof is not None else []
        finally:
            _close_quietly(vp_repo)
        return DeleteVoiceprintSampleResponse(
            deleted=True,
            sample_id=sample_id,
            profile_id=profile_id,
            prototype_models=proto_models,
        )

    class VoiceprintCandidateOut(BaseModel):
        """單一聲紋比對候選人物分數模型。"""

        profile_id: str
        display_name: str
        score: float
        embedding_model: str

    class VoiceprintTestMatchResponse(BaseModel):
        """單檔快速聲紋比對測試回應模型。"""

        status: str
        matched_profile_id: str | None = None
        matched_display_name: str | None = None
        score: float | None = None
        margin: float | None = None
        embedding_model: str | None = None
        reason: str
        duration_sec: float
        candidates: list[VoiceprintCandidateOut] = Field(default_factory=list)

    class RecomputeVoiceprintsResponse(BaseModel):
        """一鍵重算聲紋樣本向量與原型回應模型。"""

        total_samples: int
        recomputed_samples: int
        failed_samples: int
        total_prototypes: int
        embedding_model: str
        errors: list[str] = Field(default_factory=list)

    class ImportJobSampleRequest(BaseModel):
        """從已完成任務匯入說話者乾淨樣本請求模型。"""

        job_id: str = Field(..., min_length=1)
        speaker_label: str = Field(..., min_length=1)
        language: str | None = None

    def _wav_duration_seconds(wav_path: Path) -> float:
        import wave as _wave  # noqa: PLC0415

        with _wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            n_frames = wf.getnframes()
        if sr <= 0 or n_frames <= 0:
            raise ValueError(f"無效的 WAV 音訊檔：{wav_path}")
        return n_frames / float(sr)

    def _extract_clean_clip_from_wav(
        *,
        job_id: str,
        speaker_label: str,
        wav_path: Path,
        turns: list[Any],
    ) -> Path:
        """從 16 kHz mono WAV 擷取指定說話者之防重疊乾淨片段，快取至任務 speaker_clips 目錄。"""
        from pipeline.voiceprint.clips import extract_clean_clip_for_speaker  # noqa: PLC0415

        safe_job_id = _validate_vp_id_segment(job_id, "job_id")
        safe_label = _validate_vp_id_segment(speaker_label, "speaker_label")
        job_dir = (_effective_jobs_base() / safe_job_id).resolve()
        clip_out = (job_dir / "speaker_clips" / f"{safe_label}.wav").resolve()
        if not clip_out.is_relative_to(job_dir):
            raise HTTPException(status_code=403, detail="說話者音訊路徑越界，拒絕存取")
        clip_out.parent.mkdir(parents=True, exist_ok=True)
        extract_clean_clip_for_speaker(wav_path, safe_label, turns, clip_out)
        return clip_out

    def _resolve_job_preview_clip_path(
        job_id: str,
        speaker_label: str,
        vp_repo: Any,
    ) -> Path | None:
        """安全解析任務內指定說話者的乾淨預覽 WAV 路徑；不合法或不存在時回傳 None。"""
        from pipeline.voiceprint.repo import validate_safe_identifier  # noqa: PLC0415

        try:
            safe_job_id = validate_safe_identifier(job_id, "job_id")
            safe_speaker_label = validate_safe_identifier(speaker_label, "speaker_label")
        except ValueError:
            return None
        job_dir = (_effective_jobs_base() / safe_job_id).resolve()
        jsv = vp_repo.get_job_speaker_voiceprint(safe_job_id, safe_speaker_label)
        candidates: list[Path] = []
        if jsv is not None and jsv.preview_clip_path:
            candidates.append(Path(jsv.preview_clip_path))
        candidates.append(job_dir / "speaker_clips" / f"{safe_speaker_label}.wav")
        for cand in candidates:
            if cand.is_symlink():
                continue
            resolved = cand.resolve()
            if resolved.is_relative_to(job_dir) and resolved.suffix.lower() == ".wav" and resolved.is_file():
                return resolved
        return None

    def _normalize_job_sample_language(raw_lang: str | None, *, strict: bool = False) -> str:
        from pipeline.voiceprint.repo import VALID_SAMPLE_LANGUAGES  # noqa: PLC0415

        if raw_lang is None:
            return "unknown"
        cleaned = raw_lang.strip().lower()
        if cleaned in VALID_SAMPLE_LANGUAGES:
            return cleaned
        if strict:
            raise HTTPException(
                status_code=400,
                detail=f"不支援的語言標記：{raw_lang!r}；可用：{', '.join(sorted(VALID_SAMPLE_LANGUAGES))}",
            )
        for prefix in ("zh", "en", "ja"):
            if cleaned.startswith(prefix):
                return prefix
        return "unknown"

    def _enroll_wav_clip_to_profile(
        vp_repo: Any,
        *,
        profile_id: str,
        source_wav: Path,
        source_type: str,
        language: str,
        source_job_id: str | None = None,
        source_speaker_label: str | None = None,
    ) -> tuple[Any, float, str]:
        """將現有乾淨 16 kHz WAV 複製入受管理目錄、抽取向量並寫入樣本（同步重算原型）。"""
        duration_sec = _wav_duration_seconds(source_wav)
        if duration_sec < 2.0:
            raise HTTPException(status_code=400, detail="語音片段不足 2 秒，無法建立聲紋樣本")
        sample_id = str(_uuid_module.uuid4())
        target_clip = vp_repo.sample_clip_path(profile_id, sample_id)
        target_clip.parent.mkdir(parents=True, exist_ok=True)
        tmp_copy = target_clip.with_name(f".{sample_id}.tmp.wav")
        try:
            shutil.copy2(source_wav, tmp_copy)
            os.replace(str(tmp_copy), str(target_clip))
            extractor = _effective_voiceprint_extractor()
            vector = extractor.extract(target_clip)
            model_name = str(getattr(extractor, "model_name", "campplus_zh_en_advanced"))
            embeddings: dict[str, Any] = {model_name: vector}
            if source_job_id and source_speaker_label:
                jsv = vp_repo.get_job_speaker_voiceprint(source_job_id, source_speaker_label)
                if jsv is not None and jsv.native_model and jsv.native_vector:
                    embeddings[jsv.native_model] = jsv.native_vector
            created = vp_repo.add_sample(
                profile_id=profile_id,
                sample_id=sample_id,
                source_type=source_type,
                duration_sec=duration_sec,
                clip_path=target_clip,
                embeddings=embeddings,
                language=language,
                source_job_id=source_job_id,
                source_speaker_label=source_speaker_label,
            )
            return created, duration_sec, model_name
        except HTTPException:
            tmp_copy.unlink(missing_ok=True)
            target_clip.unlink(missing_ok=True)
            raise
        except Exception as exc:
            tmp_copy.unlink(missing_ok=True)
            target_clip.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"聲紋樣本入庫失敗：{exc}") from exc

    @app.post(
        "/api/v1/voiceprints/profiles/{profile_id}/samples/from-job",
        response_model=UploadVoiceprintSampleResponse,
        status_code=201,
        responses={
            400: {"description": "說話者無乾淨預覽片段或參數不合法"},
            404: {"description": "人物 Profile 或任務不存在"},
            409: {"description": "任務仍在執行中，無法匯入樣本"},
        },
    )
    def import_voiceprint_sample_from_job(
        profile_id: str,
        body: ImportJobSampleRequest,
        _auth: None = Depends(_check_auth),
    ) -> UploadVoiceprintSampleResponse:
        """從已完成任務的指定說話者匯入乾淨語音樣本至人物聲紋庫（無預切檔時按需防重疊擷取）。"""
        from pipeline.audio import normalized_audio_wav  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        from pipeline.voiceprint.clips import InsufficientCleanSpeechError  # noqa: PLC0415

        _validate_vp_id_segment(profile_id, "profile_id")
        _validate_vp_id_segment(body.job_id, "job_id")
        _validate_vp_id_segment(body.speaker_label, "speaker_label")

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(body.job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{body.job_id}")
            if record.get("job_status", "") in ("queued", "running", "cancelling"):
                raise HTTPException(status_code=409, detail="任務仍在排隊或執行中，無法匯入樣本")
            playable_audio_path = _resolve_playable_audio_path(record, j_repo)
        finally:
            _close_quietly(j_repo)

        req_params = _parse_json_dict(record.get("request_params"))
        if body.language is not None:
            lang = _normalize_job_sample_language(body.language, strict=True)
        else:
            lang = _normalize_job_sample_language(req_params.get("language"), strict=False)

        vp_repo = _open_voiceprint_repo()
        try:
            if vp_repo.get_profile(profile_id) is None:
                raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{profile_id}")

            preview_clip = _resolve_job_preview_clip_path(
                body.job_id, body.speaker_label, vp_repo
            )
            extracted_now = False
            if preview_clip is None:
                if playable_audio_path is None:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"此任務未留存說話者 {body.speaker_label} 的乾淨語音片段"
                            "且無可播放原始錄音，無法匯入"
                        ),
                    )
                turns, valid_turn_speakers = _read_job_speaker_turns(record)
                if not turns or body.speaker_label not in valid_turn_speakers:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"此任務缺乏說話者 {body.speaker_label} 的有效段落時間軸，"
                            "無法擷取乾淨語音片段"
                        ),
                    )
                with normalized_audio_wav(playable_audio_path) as tmp_wav:
                    try:
                        preview_clip = _extract_clean_clip_from_wav(
                            job_id=body.job_id,
                            speaker_label=body.speaker_label,
                            wav_path=tmp_wav,
                            turns=turns,
                        )
                    except InsufficientCleanSpeechError as exc:
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"說話者 {body.speaker_label} 因乾淨單人語音不足（{exc}），"
                                "無法匯入聲紋庫"
                            ),
                        ) from exc
                extracted_now = True

            created_sample, duration_sec, model_name = _enroll_wav_clip_to_profile(
                vp_repo,
                profile_id=profile_id,
                source_wav=preview_clip,
                source_type="job_confirmed",
                language=lang,
                source_job_id=body.job_id,
                source_speaker_label=body.speaker_label,
            )

            if extracted_now:
                existing_jsv = vp_repo.get_job_speaker_voiceprint(
                    body.job_id, body.speaker_label
                )
                if existing_jsv is not None:
                    vp_repo.upsert_job_speaker_voiceprint(
                        job_id=body.job_id,
                        speaker_label=body.speaker_label,
                        status=existing_jsv.status,
                        matched_profile_id=existing_jsv.matched_profile_id,
                        score=existing_jsv.score,
                        margin=existing_jsv.margin,
                        embedding_model=existing_jsv.embedding_model,
                        candidates=existing_jsv.candidates,
                        preview_clip_path=str(preview_clip),
                        confirmed_to_voiceprint=bool(existing_jsv.confirmed_to_voiceprint),
                        native_model=existing_jsv.native_model,
                        native_vector=existing_jsv.native_vector,
                    )
                else:
                    vp_repo.upsert_job_speaker_voiceprint(
                        job_id=body.job_id,
                        speaker_label=body.speaker_label,
                        status="unprocessed",
                        preview_clip_path=str(preview_clip),
                        confirmed_to_voiceprint=False,
                    )

            refreshed = vp_repo.get_profile(profile_id)
            assert refreshed is not None
            return UploadVoiceprintSampleResponse(
                sample=_vp_sample_to_out(created_sample),
                duration_sec=float(duration_sec),
                embedding_model=model_name,
                prototype_models=list(refreshed.prototype_models),
                profile_sample_count=int(refreshed.sample_count),
            )
        finally:
            _close_quietly(vp_repo)

    @app.post(
        "/api/v1/voiceprints/test-match",
        response_model=VoiceprintTestMatchResponse,
        responses={400: {"description": "音訊格式不支援或有效語音不足 2 秒"}},
    )
    def test_voiceprint_match(
        audio: UploadFile = File(..., description="測試用單人語音檔"),
        language: str = Form("zh", description="模擬會議語言（zh / en / ja / auto）"),
        _auth: None = Depends(_check_auth),
    ) -> VoiceprintTestMatchResponse:
        """上傳單檔執行即時聲紋比對測試（絕不寫入資料庫）。"""
        from pipeline.config import VoiceprintSettings as _VPS  # noqa: PLC0415
        from pipeline.voiceprint.clips import (  # noqa: PLC0415
            InsufficientCleanSpeechError,
            extract_clean_clip_from_upload,
        )
        from pipeline.voiceprint.matcher import match_speaker_voiceprint  # noqa: PLC0415

        suffix = Path(audio.filename or "").suffix.lower()
        if suffix not in _VOICEPRINT_AUDIO_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"不支援的音訊格式：{suffix!r}")

        cfg = _resolve_config()
        vp_cfg = getattr(cfg, "voiceprint", None) or _VPS()

        tmp_upload = _stream_upload_to_temp_file(audio, suffix)
        fd_clean, tmp_clean_str = tempfile.mkstemp(prefix="vp-test-", suffix=".wav")
        os.close(fd_clean)
        tmp_clean = Path(tmp_clean_str)
        vp_repo = _open_voiceprint_repo()
        try:
            try:
                duration_sec = extract_clean_clip_from_upload(tmp_upload, tmp_clean)
            except InsufficientCleanSpeechError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except (ValueError, RuntimeError, FileNotFoundError) as exc:
                raise HTTPException(status_code=400, detail=f"音訊處理失敗：{exc}") from exc

            extractor = _effective_voiceprint_extractor()
            vec = extractor.extract(tmp_clean)
            res = match_speaker_voiceprint(
                repo=vp_repo,
                campplus_vector=vec,
                pyannote_vector=None,
                language=language,
                ja_verified=bool(vp_cfg.ja_verified),
                campplus_threshold=float(vp_cfg.campplus_threshold),
                campplus_margin=float(vp_cfg.campplus_margin),
                pyannote_threshold=float(vp_cfg.pyannote_threshold),
                pyannote_margin=float(vp_cfg.pyannote_margin),
            )
            return VoiceprintTestMatchResponse(
                status=res.status,
                matched_profile_id=res.matched_profile_id,
                matched_display_name=res.matched_display_name,
                score=res.score,
                margin=res.margin,
                embedding_model=res.embedding_model,
                reason=res.reason,
                duration_sec=float(duration_sec),
                candidates=[
                    VoiceprintCandidateOut(
                        profile_id=c.profile_id,
                        display_name=c.display_name,
                        score=float(c.score),
                        embedding_model=c.embedding_model,
                    )
                    for c in res.candidates
                ],
            )
        finally:
            tmp_upload.unlink(missing_ok=True)
            tmp_clean.unlink(missing_ok=True)
            _close_quietly(vp_repo)

    @app.post(
        "/api/v1/voiceprints/recompute",
        response_model=RecomputeVoiceprintsResponse,
    )
    def recompute_voiceprints(
        _auth: None = Depends(_check_auth),
    ) -> RecomputeVoiceprintsResponse:
        """依現行聲紋抽取模型重算全部保留乾淨音訊的向量與所有人物原型。"""
        extractor = _effective_voiceprint_extractor()
        model_name = str(getattr(extractor, "model_name", "campplus_zh_en_advanced"))

        vp_repo = _open_voiceprint_repo()
        try:
            samples = vp_repo.list_all_samples()
            recomputed = 0
            errors: list[str] = []
            for sample in samples:
                try:
                    clip_path = vp_repo.resolve_sample_clip_path(sample)
                    if not clip_path.is_file():
                        raise FileNotFoundError(f"找不到保留音訊檔：{sample.clip_path}")
                    vec = extractor.extract(clip_path)
                    vp_repo.upsert_sample_embedding(
                        sample.sample_id,
                        model_name,
                        vec,
                        recompute=False,
                    )
                    recomputed += 1
                except Exception as exc:
                    errors.append(f"樣本 {sample.sample_id}（人物 {sample.profile_id}）重算失敗：{exc}")
            total_prototypes = vp_repo.recompute_all_prototypes()
            return RecomputeVoiceprintsResponse(
                total_samples=len(samples),
                recomputed_samples=recomputed,
                failed_samples=len(errors),
                total_prototypes=total_prototypes,
                embedding_model=model_name,
                errors=errors,
            )
        finally:
            _close_quietly(vp_repo)

    # ── GET /api/v1/settings/llm ──────────────────────────────────────────────

    @app.get(
        "/api/v1/settings/llm",
        response_model=SettingsLlmResponse,
    )
    def get_settings_llm(
        _auth: None = Depends(_check_auth),
    ) -> SettingsLlmResponse:
        """回傳目前的 LLM 設定（Provider 設定檔清單、隱私模式、presets 等）。金鑰只回傳遮罩。"""
        return _build_settings_response()

    # ── PUT /api/v1/settings/llm ──────────────────────────────────────────────

    @app.put(
        "/api/v1/settings/llm",
        response_model=SettingsLlmResponse,
    )
    def put_settings_llm(
        body: PutSettingsLlmRequest,
        _auth: None = Depends(_check_auth),
    ) -> SettingsLlmResponse:
        """原子寫入 LLM 設定（保留未知鍵；providers 移除的一併刪除其 secret）。"""
        from pipeline.config import (  # noqa: PLC0415
            ProviderProfile,
            _PROVIDER_NAME_RE,
            validate_llama_server_params,
            validate_reasoning_effort,
        )
        from pipeline.llm.registry import parse_provider  # noqa: PLC0415
        from pipeline.llm.secrets import delete_api_key, write_api_key  # noqa: PLC0415

        # 1. 驗證 provider 名稱與 kind
        for prov in body.providers:
            if not _PROVIDER_NAME_RE.match(prov.name):
                raise HTTPException(
                    status_code=400,
                    detail=f"Provider 名稱不合法：{prov.name!r}；僅允許 [a-z0-9_-]，長度 1–32",
                )
            if prov.kind not in ("openai-compat", "llama-server"):
                raise HTTPException(
                    status_code=400,
                    detail=f"providers.{prov.name}.kind 不支援：{prov.kind!r}；支援 'openai-compat' 與 'llama-server'",
                )
            if prov.kind == "openai-compat" and not prov.base_url:
                raise HTTPException(
                    status_code=400,
                    detail=f"providers.{prov.name}.base_url 為必填（kind=openai-compat）",
                )
            if prov.kind == "llama-server" and not prov.model_path:
                raise HTTPException(
                    status_code=400,
                    detail=f"providers.{prov.name}.model_path 為必填（kind=llama-server）",
                )

        # 2. 建立新的 providers 映射（供 parse_provider 驗證使用）
        new_profiles: dict[str, Any] = {}
        for prov in body.providers:
            if prov.kind == "llama-server":
                try:
                    temperature, top_p, top_k, min_p, max_tokens, context_size = validate_llama_server_params(
                        temperature=prov.temperature if prov.temperature is not None else 1.0,
                        top_p=prov.top_p if prov.top_p is not None else 0.95,
                        top_k=prov.top_k if prov.top_k is not None else 20,
                        min_p=prov.min_p if prov.min_p is not None else 0.0,
                        max_tokens=prov.max_tokens,
                        context_size=prov.context_size if prov.context_size is not None else 128000,
                        prefix=f"providers.{prov.name}.",
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

                new_profiles[prov.name] = ProviderProfile(
                    kind=prov.kind,
                    locality="local",
                    model_path=prov.model_path,
                    correction_thinking=prov.correction_thinking if prov.correction_thinking is not None else False,
                    summary_thinking=prov.summary_thinking if prov.summary_thinking is not None else True,
                    idle_timeout_min=prov.idle_timeout_min if prov.idle_timeout_min is not None else 10,
                    extra_args=prov.extra_args or [],
                    temperature=temperature,
                    top_p=top_p,
                    top_k=top_k,
                    min_p=min_p,
                    max_tokens=max_tokens,
                    context_size=context_size,
                )
            else:
                locality_val = prov.locality  # type: ignore[assignment]
                if locality_val not in (None, "local", "cloud"):
                    raise HTTPException(
                        status_code=400,
                        detail=f"providers.{prov.name}.locality 無效：{locality_val!r}；應為 'local' 或 'cloud'",
                    )
                try:
                    corr_effort = validate_reasoning_effort(
                        prov.correction_reasoning_effort,
                        field_name="correction_reasoning_effort",
                        prefix=f"providers.{prov.name}.",
                    )
                    sum_effort = validate_reasoning_effort(
                        prov.summary_reasoning_effort,
                        field_name="summary_reasoning_effort",
                        prefix=f"providers.{prov.name}.",
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                new_profiles[prov.name] = ProviderProfile(
                    kind=prov.kind,
                    base_url=prov.base_url or "",
                    model=prov.model,
                    api_key_env=prov.api_key_env,
                    locality=locality_val,
                    correction_reasoning_effort=corr_effort,
                    supports_sampling=bool(prov.supports_sampling),
                    supports_summary_json=bool(prov.supports_summary_json),
                    summary_reasoning_effort=sum_effort,
                )

        from types import SimpleNamespace
        current = _resolve_config()
        def proposed(key):
            return getattr(body, key) if key in body.model_fields_set else getattr(current, key, None)
        model = proposed("summary_llm") or proposed("llm")
        top = SimpleNamespace(summary_llm=model, summary_options=proposed("summary_options"), providers=new_profiles)
        _summary_options(top, model, None, None)
        pl = getattr(current, "pipeline", None)
        if pl and (getattr(pl, "summary_options", None) or top.summary_options or pl.summary_llm in ("qwen4-checked", "qwen4-calibrated")):
            _summary_options(top, pl.summary_llm or model, pl.summary_llm, pl.summary_options)
        # 3. 驗證 llm/correction_llm/summary_llm 規格
        for field_label, spec in [
            ("llm", body.llm),
            ("correction_llm", body.correction_llm),
            ("summary_llm", body.summary_llm),
        ]:
            if not spec:
                continue
            try:
                p = parse_provider(spec, profiles=new_profiles,
                                   purpose="summary" if field_label.endswith("summary_llm") else "correction")
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"{field_label} 規格不合法：{exc}",
                ) from exc
            # 4. local-only 下不能使用雲端 Provider
            effective_privacy = body.privacy or getattr(_resolve_config(), "privacy", None) or "allow-cloud"
            if effective_privacy == "local-only" and getattr(p, "locality", None) == "cloud":
                raise HTTPException(
                    status_code=400,
                    detail=f"local-only 模式下不能使用雲端 Provider（{field_label}={spec}）",
                )

        # 5. 原子寫入（使用共用 helper）
        def _update_llm(existing_data: dict[str, Any]) -> dict[str, Any]:
            # 覆寫可編輯欄位（None 表示清除）
            for fld, value in [
                ("privacy", body.privacy),
                ("llm", body.llm),
                ("correction_llm", body.correction_llm),
                ("summary_llm", body.summary_llm),
                ("summary_options", body.summary_options),
            ]:
                if value is not None:
                    existing_data[fld] = value
                elif fld in existing_data and value is None and body.model_fields_set and fld in body.model_fields_set:
                    existing_data.pop(fld, None)

            # 更新 providers 區段
            new_providers_dict: dict[str, Any] = {}
            for prov in body.providers:
                if prov.kind == "llama-server":
                    prov_data: dict[str, Any] = {
                        "kind": prov.kind,
                        "model_path": prov.model_path,
                    }
                    if prov.correction_thinking is not None:
                        prov_data["correction_thinking"] = prov.correction_thinking
                    if prov.summary_thinking is not None:
                        prov_data["summary_thinking"] = prov.summary_thinking
                    if prov.idle_timeout_min is not None:
                        prov_data["idle_timeout_min"] = prov.idle_timeout_min
                    if prov.extra_args:
                        prov_data["extra_args"] = prov.extra_args
                    if prov.temperature is not None:
                        prov_data["temperature"] = float(prov.temperature)
                    if prov.top_p is not None:
                        prov_data["top_p"] = float(prov.top_p)
                    if prov.top_k is not None:
                        prov_data["top_k"] = int(prov.top_k)
                    if prov.min_p is not None:
                        prov_data["min_p"] = float(prov.min_p)
                    if prov.max_tokens is not None:
                        prov_data["max_tokens"] = int(prov.max_tokens)
                    if prov.context_size is not None:
                        prov_data["context_size"] = int(prov.context_size)
                else:
                    prov_data = {
                        "kind": prov.kind,
                        "base_url": prov.base_url,
                    }
                    if prov.model and prov.model != "default":
                        prov_data["model"] = prov.model
                    if prov.api_key_env:
                        prov_data["api_key_env"] = prov.api_key_env
                    if prov.locality:
                        prov_data["locality"] = prov.locality
                    corr_effort_out = validate_reasoning_effort(
                        prov.correction_reasoning_effort,
                        field_name="correction_reasoning_effort",
                    )
                    sum_effort_out = validate_reasoning_effort(
                        prov.summary_reasoning_effort,
                        field_name="summary_reasoning_effort",
                    )
                    if corr_effort_out is not None:
                        prov_data["correction_reasoning_effort"] = corr_effort_out
                    if sum_effort_out is not None:
                        prov_data["summary_reasoning_effort"] = sum_effort_out
                    if prov.supports_summary_json:
                        prov_data["supports_summary_json"] = True
                    if prov.supports_sampling:
                        prov_data["supports_sampling"] = True
                new_providers_dict[prov.name] = prov_data

            # 刪除從列表移除的 provider 的 secrets
            old_providers = existing_data.get("providers", {})
            for removed_name in list(old_providers.keys()):
                if removed_name not in new_providers_dict:
                    try:
                        delete_api_key(removed_name, secrets_path=secrets_path)
                    except Exception:
                        pass

            if new_providers_dict:
                existing_data["providers"] = new_providers_dict
            elif "providers" in existing_data:
                del existing_data["providers"]

            return existing_data

        _atomic_config_write(_update_llm)

        # 6. 處理 api_key 欄位
        for prov in body.providers:
            if prov.api_key is None:
                continue  # 省略 → 不變
            if prov.api_key == "":
                try:
                    delete_api_key(prov.name, secrets_path=secrets_path)
                except Exception:
                    pass
            else:
                write_api_key(prov.name, prov.api_key, secrets_path=secrets_path)

        return _build_settings_response()

    def _server_args_for_profile(prof: Any) -> list[str]:
        """組裝 llama-server 設定檔對應的啟動參數清單（供連線測試與預熱共用）。"""
        from pipeline.llm.llama_server_manager import build_llama_server_args  # noqa: PLC0415

        return build_llama_server_args(
            getattr(prof, "context_size", 128000),
            list(getattr(prof, "extra_args", []) or []),
        )

    def _resolve_llm_probe_params(
        body: Any,
        *,
        include_model: bool,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """解析已存或草稿 LLM 探測參數（支援以 name 沿用金鑰並覆寫草稿欄位；api_key='' 絕不回退舊金鑰）。"""
        from pipeline.llm.providers.openai_compat import _is_local_host  # noqa: PLC0415

        prof: Any = None
        if body.name is not None:
            cfg = _resolve_config()
            profiles = getattr(cfg, "providers", {})
            prof = profiles.get(body.name)
            if prof is None:
                return None, f"找不到 LLM 設定檔：{body.name!r}"
            if getattr(prof, "kind", "openai-compat") == "llama-server":
                return {"kind": "llama-server", "prof": prof}, None

        fields_set = body.model_fields_set
        if "base_url" in fields_set and body.base_url is not None:
            test_base_url = body.base_url.strip().rstrip("/")
        elif prof is not None:
            test_base_url = (prof.base_url or "").strip().rstrip("/")
        else:
            return None, "需提供 name（已存設定檔）或 base_url（草稿）"

        if not test_base_url:
            return None, "請先輸入 Base URL"

        test_model: str | None = None
        if include_model:
            if "model" in fields_set:
                raw_model = body.model
            elif prof is not None:
                raw_model = prof.model
            else:
                raw_model = None
            test_model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None

        if "api_key_env" in fields_set:
            effective_api_key_env = (body.api_key_env or "").strip() or None
        elif prof is not None:
            effective_api_key_env = prof.api_key_env or None
        else:
            effective_api_key_env = None

        if "locality" in fields_set:
            effective_locality_override = body.locality
        elif prof is not None:
            effective_locality_override = prof.locality
        else:
            effective_locality_override = None

        explicit_key = "api_key" in fields_set and body.api_key is not None
        test_api_key: str | None = None
        if explicit_key:
            if body.api_key != "":
                test_api_key = body.api_key
            elif effective_api_key_env:
                test_api_key = os.environ.get(effective_api_key_env) or None
        else:
            if effective_api_key_env:
                test_api_key = os.environ.get(effective_api_key_env) or None
            if not test_api_key and prof is not None:
                from pipeline.llm.secrets import read_api_key  # noqa: PLC0415

                test_api_key = read_api_key(body.name, secrets_path=secrets_path)

        locality = effective_locality_override or ("local" if _is_local_host(test_base_url) else "cloud")
        saved_reasoning_effort = (
            (prof.correction_reasoning_effort or prof.summary_reasoning_effort)
            if prof is not None
            else None
        )
        return {
            "kind": "openai-compat",
            "base_url": test_base_url,
            "model": test_model,
            "api_key": test_api_key,
            "locality": locality,
            "saved_reasoning_effort": saved_reasoning_effort,
        }, None

    # ── POST /api/v1/settings/llm/models ─────────────────────────────────────

    @app.post(
        "/api/v1/settings/llm/models",
        response_model=ListLlmModelsResponse,
    )
    def list_llm_models(
        body: ListLlmModelsRequest,
        _auth: None = Depends(_check_auth),
    ) -> ListLlmModelsResponse:
        """查詢 LLM OpenAI 相容端點的可用模型清單（GET /models），不執行推論。"""
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415

        params, err = _resolve_llm_probe_params(body, include_model=False)
        if err is not None or params is None:
            return ListLlmModelsResponse(ok=False, error=err or "無法解析 LLM 設定")
        if params["kind"] == "llama-server":
            return ListLlmModelsResponse(
                ok=False,
                locality="local",
                error="llama-server 為本機 GGUF 模型，不支援載入遠端模型清單",
            )

        test_base_url: str = params["base_url"]
        test_api_key: str | None = params["api_key"]
        locality: str = params["locality"]
        headers: dict[str, str] = {"Accept": "application/json"}
        if test_api_key:
            headers["Authorization"] = f"Bearer {test_api_key}"

        models_url = test_base_url.rstrip("/") + "/models"
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(models_url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
            models_data = json.loads(raw)
            raw_items = models_data.get("data", []) if isinstance(models_data, dict) else []
            seen: set[str] = set()
            models_list: list[str] = []
            if isinstance(raw_items, list):
                for m in raw_items:
                    if isinstance(m, dict) and isinstance(m.get("id"), str):
                        mid = m["id"].strip()
                        if mid and mid not in seen:
                            seen.add(mid)
                            models_list.append(mid)
        except urllib.error.HTTPError as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            hint = "（端點可能未提供模型清單，仍可手動輸入模型名稱）" if exc.code in (404, 405) else ""
            detail = _redact_probe_secret(f"無法取得模型列表（HTTP {exc.code}）{hint}：{exc.reason}", test_api_key)
            return ListLlmModelsResponse(
                ok=False,
                models=[],
                latency_ms=latency_ms,
                locality=locality,
                error=detail,
            )
        except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            detail = _redact_probe_secret(f"無法取得模型列表：{exc}", test_api_key)
            return ListLlmModelsResponse(
                ok=False,
                models=[],
                latency_ms=latency_ms,
                locality=locality,
                error=detail,
            )

        latency_ms = (time.monotonic() - t0) * 1000
        return ListLlmModelsResponse(
            ok=True,
            models=models_list,
            latency_ms=latency_ms,
            locality=locality,
            error=None,
        )

    # ── POST /api/v1/settings/llm/test ───────────────────────────────────────

    @app.post(
        "/api/v1/settings/llm/test",
        response_model=TestConnectionResponse,
    )
    def test_llm_connection(
        body: TestConnectionRequest,
        _auth: None = Depends(_check_auth),
    ) -> TestConnectionResponse:
        """測試指定 LLM 模型連線：直接執行極短 chat completion（不再相依 GET /models）。"""
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415

        from pipeline.config import validate_reasoning_effort  # noqa: PLC0415

        try:
            draft_reasoning_effort = (
                validate_reasoning_effort(body.reasoning_effort, field_name="reasoning_effort")
                if body.reasoning_effort is not None
                else None
            )
        except ValueError as exc:
            return TestConnectionResponse(ok=False, error=str(exc))

        params, err = _resolve_llm_probe_params(body, include_model=True)
        if err is not None or params is None:
            return TestConnectionResponse(ok=False, error=err or "無法解析 LLM 設定")

        # llama-server 設定檔：需要常駐管理員
        if params["kind"] == "llama-server":
            prof = params["prof"]
            if llama_manager is None:
                return TestConnectionResponse(
                    ok=False,
                    error="llama-server 設定檔測試模型僅在 meeting serve 模式下支援",
                )
            from pipeline.llm.base import ProviderError as _ProviderError  # noqa: PLC0415

            t0 = time.monotonic()
            try:
                server_args = _server_args_for_profile(prof)
                inst = llama_manager._get_or_create_instance(
                    prof.model_path,
                    idle_timeout_min=prof.idle_timeout_min,
                    extra_args=server_args,
                )
                inst.ensure_ready()
                with inst._lock:
                    _srv_port = inst._port
            except _ProviderError as exc:
                latency_ms = (time.monotonic() - t0) * 1000
                return TestConnectionResponse(
                    ok=False,
                    model=prof.model,
                    latency_ms=latency_ms,
                    locality="local",
                    error=str(exc),
                )
            latency_ms = (time.monotonic() - t0) * 1000
            return TestConnectionResponse(
                ok=True,
                model=prof.model,
                models=[],
                latency_ms=latency_ms,
                locality="local",
                error=None,
            )

        test_base_url: str = params["base_url"]
        use_model: str | None = params["model"]
        test_api_key: str | None = params["api_key"]
        locality: str = params["locality"]
        saved_reasoning_effort: str | None = params["saved_reasoning_effort"]

        if not use_model:
            return TestConnectionResponse(
                ok=False,
                locality=locality,
                error="請先輸入或載入並選擇要測試的模型名稱",
            )

        headers: dict[str, str] = {"Accept": "application/json", "Content-Type": "application/json"}
        if test_api_key:
            headers["Authorization"] = f"Bearer {test_api_key}"

        test_reasoning_effort = (
            draft_reasoning_effort
            if body.reasoning_effort is not None
            else saved_reasoning_effort
        )
        chat_payload: dict[str, Any] = {
            "model": use_model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
        }
        if test_reasoning_effort is not None:
            chat_payload["reasoning_effort"] = test_reasoning_effort
        payload = json.dumps(chat_payload).encode("utf-8")
        chat_url = test_base_url.rstrip("/") + "/chat/completions"

        _TIMEOUT = 15
        t0 = time.monotonic()
        try:
            chat_req = urllib.request.Request(
                chat_url, data=payload, headers=headers, method="POST"
            )
            with urllib.request.urlopen(chat_req, timeout=_TIMEOUT) as chat_resp:
                chat_resp.read()  # 讀掉 body，不解析
        except urllib.error.HTTPError as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            detail = _redact_probe_secret(
                f"chat completion 失敗（HTTP {exc.code}）：{exc.reason}", test_api_key
            )
            return TestConnectionResponse(
                ok=False,
                model=use_model,
                models=[],
                latency_ms=latency_ms,
                locality=locality,
                error=detail,
            )
        except (urllib.error.URLError, OSError) as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            detail = _redact_probe_secret(f"chat completion 失敗：{exc}", test_api_key)
            return TestConnectionResponse(
                ok=False,
                model=use_model,
                models=[],
                latency_ms=latency_ms,
                locality=locality,
                error=detail,
            )

        latency_ms = (time.monotonic() - t0) * 1000
        return TestConnectionResponse(
            ok=True,
            model=use_model,
            models=[],
            latency_ms=latency_ms,
            locality=locality,
            error=None,
        )

    # ── Ticket 43：說話者重新命名與重新匯出 ───────────────────────────────

    class PutSpeakersResponse(BaseModel):
        """PUT /api/v1/jobs/{id}/speakers 回應模型。"""

        job_id: str
        speakers: dict[str, str]
        re_exported_kinds: list[str]

    # 只匹配匯出器（pipeline.exporters）寫出的說話者標記位置，內文中的相同字樣不受影響
    _TS = r"\d{2}:\d{2}:\d{2},\d{3}"
    _TRANSCRIPT_SPEAKER_RE = re.compile(
        rf"^(\*\*\[{_TS} - {_TS}\] \[)([^\]\n]+)(\]\*\*)$", re.MULTILINE
    )
    _SRT_SPEAKER_RE = re.compile(rf"^({_TS} --> {_TS}\n\[)([^\]\n]+)(\] )", re.MULTILINE)

    def _relabel_speakers(text: str, pattern: "re.Pattern[str]", mapping: dict[str, str]) -> str:
        """單次掃描把標記中的「目前顯示名稱」換成新名稱（對調名稱也安全）。"""
        return pattern.sub(lambda m: m.group(1) + mapping.get(m.group(2), m.group(2)) + m.group(3), text)

    def _atomic_write_jobs_dir(
        target_path: Path,
        content: "str | bytes",
        *,
        binary: bool = False,
    ) -> None:
        """原子寫入 jobs_base_dir 底下的檔案，覆寫前將舊檔更名為 .prev（只保留一份）。

        安全性：先 resolve() 再驗證路徑在 jobs_base_dir 底下；
        不在目錄內時拋出 HTTPException 500。
        """
        effective_base = _effective_jobs_base().resolve()
        try:
            resolved = target_path.resolve()
            if not resolved.is_relative_to(effective_base):
                raise HTTPException(
                    status_code=500,
                    detail=f"安全性檢查失敗：目標路徑不在 jobs 目錄下：{target_path}",
                )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"路徑解析失敗：{exc}") from exc

        # 備份現有檔案（只保留一份 .prev）
        prev_path = target_path.with_name(target_path.name + ".prev")
        if target_path.is_file():
            try:
                os.replace(str(target_path), str(prev_path))
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"備份舊檔案失敗：{exc}") from exc

        # 原子寫入
        tmp_path = target_path.with_name(target_path.name + ".tmp")
        try:
            if binary:
                tmp_path.write_bytes(content)  # type: ignore[arg-type]
            else:
                tmp_path.write_text(content, encoding="utf-8")  # type: ignore[arg-type]
            os.replace(str(tmp_path), str(target_path))
        except HTTPException:
            raise
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"檔案寫入失敗：{exc}") from exc

    def _reexport_docx_atomic(
        transcript_path: Path,
        docx_path: Path,
        warnings_list: list[str],
    ) -> bool:
        """從逐字稿 Markdown 重新轉出 docx 並原子寫入（含 .prev 備份）。"""
        import tempfile  # noqa: PLC0415

        try:
            import pypandoc  # type: ignore[import-untyped]  # noqa: PLC0415
        except ImportError:
            warnings_list.append("pypandoc 未安裝，略過重新產生 transcript.docx")
            return False

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_docx = Path(tmpdir) / docx_path.name
                pypandoc.convert_file(str(transcript_path), "docx", outputfile=str(tmp_docx))
                _atomic_write_jobs_dir(docx_path, tmp_docx.read_bytes(), binary=True)
            return True
        except Exception as exc:
            warnings_list.append(f"重新產生 transcript.docx 失敗：{exc}")
            return False

    def _apply_job_speakers_update(
        job_id: str,
        updates: dict[str, str],
        *,
        allow_duplicate_names: bool = False,
    ) -> tuple[dict[str, str], list[str], dict[str, Any], set[str], list[str]]:
        """驗證任務狀態與說話者標籤，原子重寫逐字稿／SRT／DOCX 並更新 ``request_params.speakers``。

        回傳 ``(merged_names, re_exported_kinds, req_params_parsed, valid_labels, warnings)``。
        """
        from pipeline.raw_asr import read_raw_asr, RawAsrValidationError  # noqa: PLC0415
        from pipeline.speakers import format_display_names, parse_display_names  # noqa: PLC0415

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        j_repo = None
        try:
            from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

            j_repo = open_job_repo(j_url)
            record = j_repo.get_job(job_id)
        except Exception as exc:
            if j_repo is not None:
                _close_quietly(j_repo)
            raise HTTPException(status_code=500, detail=f"任務 DB 讀取失敗：{exc}") from exc

        if record is None:
            _close_quietly(j_repo)
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        job_status = record.get("job_status", "")
        if job_status in ("queued", "running", "cancelling"):
            _close_quietly(j_repo)
            raise HTTPException(status_code=409, detail="任務仍在等待或執行中，無法重新匯出")

        resolved_raw_asr = _resolve_job_raw_asr_path(record)
        raw_data = None
        valid_labels: set[str] = set()
        if resolved_raw_asr is not None:
            try:
                raw_data = read_raw_asr(resolved_raw_asr)
                valid_labels = {seg.speaker for seg in raw_data.segments if seg.speaker}
            except (RawAsrValidationError, Exception):
                pass

        req_params_raw = record.get("request_params")
        req_params_parsed = _parse_json_dict(req_params_raw)
        if (
            req_params_parsed.get("diarization") == "none"
            or (raw_data is not None and raw_data.diarization_backend == "none")
        ):
            _close_quietly(j_repo)
            raise HTTPException(
                status_code=409,
                detail="此任務已停用說話者辨識，無法設定說話者名稱",
            )

        if valid_labels:
            unknown = [lbl for lbl in updates if lbl not in valid_labels]
            if unknown:
                _close_quietly(j_repo)
                raise HTTPException(
                    status_code=400,
                    detail=f"說話者標籤不存在於任務中：{unknown}；有效標籤：{sorted(valid_labels)}",
                )

        old_display_names: dict[str, str] = {}
        if req_params_parsed:
            try:
                old_spk_str = req_params_parsed.get("speakers")
                if old_spk_str:
                    old_display_names = parse_display_names(old_spk_str)
            except Exception:
                pass

        merged_names: dict[str, str] = {k: v for k, v in old_display_names.items() if v}
        for lbl, new_name in updates.items():
            name = (new_name or "").strip()
            if name:
                merged_names[lbl] = name
            else:
                merged_names.pop(lbl, None)

        all_labels = set(valid_labels) | set(updates) | set(old_display_names)
        shown = {lbl: merged_names.get(lbl, lbl) for lbl in all_labels}
        bad = [n for n in merged_names.values() if "]" in n or "\n" in n or "\r" in n]
        if allow_duplicate_names:
            # 允許同一真人的多個標籤對應同一真實姓名，但仍禁止與另一未改名之匿名標籤撞名
            unmapped_labels = {lbl for lbl in all_labels if lbl not in merged_names}
            dup = sorted(
                {
                    shown[lbl]
                    for lbl in all_labels
                    if lbl in merged_names and shown[lbl] in (unmapped_labels - {lbl})
                }
            )
        else:
            dup = sorted({n for n in shown.values() if list(shown.values()).count(n) > 1})
        if bad or dup:
            _close_quietly(j_repo)
            reason = (
                f"名稱含不允許的字元（] 或換行）：{bad}"
                if bad
                else f"名稱重複，之後將無法分辨：{dup}"
            )
            raise HTTPException(status_code=400, detail=f"說話者名稱不合法：{reason}")

        resolved_files = _resolve_job_files(record)
        transcript_path = resolved_files.get("transcript")
        srt_path = resolved_files.get("srt")

        old_shown_names = [old_display_names.get(lbl) or lbl for lbl in all_labels]
        has_duplicate_old_names = len(old_shown_names) != len(set(old_shown_names))
        effective_base = _effective_jobs_base().resolve()
        can_reproject_from_raw = (
            has_duplicate_old_names
            and raw_data is not None
            and transcript_path is not None
            and transcript_path.is_file()
            and transcript_path.resolve().is_relative_to(effective_base)
        )

        transcript_content: str | None = None
        srt_content: str | None = None
        if can_reproject_from_raw:
            from pipeline.import_service import _pick_segment_text, project_and_export_cues  # noqa: PLC0415

            assert transcript_path is not None
            assert raw_data is not None
            stem = (
                transcript_path.name[: -len("_transcript.md")]
                if transcript_path.name.endswith("_transcript.md")
                else transcript_path.stem
            )
            timing_engine = str(req_params_parsed.get("timing_engine") or "cohere")
            llm_segments = _parse_llm_corrected_segments(record.get("llm_corrected_text"))
            human_segments = (
                _parse_llm_corrected_segments(record.get("human_final_text"))
                if job_status == "human_reviewed"
                else {}
            )
            merged_seg_texts = {**llm_segments, **human_segments}
            fused_texts: dict[int, str] = {}
            for seg_k, seg_v in merged_seg_texts.items():
                if seg_k.lstrip("-").isdigit():
                    fused_texts[int(seg_k)] = seg_v
            for seg in raw_data.segments:
                if seg.segment_id not in fused_texts:
                    fallback_txt, _ = _pick_segment_text(seg, timing_engine)
                    if fallback_txt is not None:
                        fused_texts[seg.segment_id] = fallback_txt

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_dir_path = Path(tmpdir)
                tmp_srt = tmp_dir_path / f"{stem}.srt"
                tmp_transcript = tmp_dir_path / f"{stem}_transcript.md"
                project_and_export_cues(
                    raw_data,
                    timing_engine,
                    fused_texts,
                    display_names=merged_names,
                    srt_path=tmp_srt,
                    transcript_path=tmp_transcript,
                    job_id=job_id,
                )
                transcript_content = tmp_transcript.read_text(encoding="utf-8")
                if srt_path is not None and srt_path.is_file():
                    srt_content = tmp_srt.read_text(encoding="utf-8")
        else:
            mapping = {old_display_names.get(lbl) or lbl: shown[lbl] for lbl in all_labels}
            if transcript_path is not None and transcript_path.is_file():
                transcript_content = _relabel_speakers(
                    transcript_path.read_text(encoding="utf-8"), _TRANSCRIPT_SPEAKER_RE, mapping
                )
            if srt_path is not None and srt_path.is_file():
                srt_content = _relabel_speakers(
                    srt_path.read_text(encoding="utf-8"), _SRT_SPEAKER_RE, mapping
                )

        re_exported: list[str] = []
        warnings_list: list[str] = []

        try:
            if transcript_content is not None and transcript_path is not None:
                _atomic_write_jobs_dir(transcript_path, transcript_content)
                re_exported.append("transcript")

            if srt_content is not None and srt_path is not None:
                _atomic_write_jobs_dir(srt_path, srt_content)
                re_exported.append("srt")

            if transcript_path is not None and "transcript_docx" in resolved_files:
                if _reexport_docx_atomic(
                    transcript_path, resolved_files["transcript_docx"], warnings_list
                ):
                    re_exported.append("transcript_docx")
        except Exception:
            _close_quietly(j_repo)
            raise

        new_speakers_str = format_display_names(merged_names)
        req_params_new: dict[str, Any] = dict(req_params_parsed)
        req_params_new["speakers"] = new_speakers_str
        new_params_json = json.dumps(req_params_new, ensure_ascii=False)

        try:
            j_repo.update_request_params(job_id, new_params_json)
        except Exception as exc:
            _close_quietly(j_repo)
            raise HTTPException(status_code=500, detail=f"更新說話者設定失敗：{exc}") from exc
        finally:
            _close_quietly(j_repo)

        return merged_names, re_exported, req_params_new, valid_labels, warnings_list

    @app.put(
        "/api/v1/jobs/{job_id}/speakers",
        response_model=PutSpeakersResponse,
        responses={
            400: {"description": "說話者標籤不存在於任務中"},
            404: {"description": "任務不存在"},
            409: {"description": "任務仍在等待/執行中，或任務已停用說話者辨識"},
            500: {"description": "路徑安全性驗證失敗或檔案寫入錯誤"},
        },
    )
    def put_job_speakers(
        job_id: str,
        body: dict[str, str],
        _auth: None = Depends(_check_auth),
    ) -> PutSpeakersResponse:
        """更新說話者顯示名稱並重新匯出逐字稿、字幕與（原本有產出的）docx。

        不重跑 ASR 或 LLM，不重新產生會議總結。
        任務狀態為 ``human_reviewed`` 時使用人工定稿文字；否則使用 LLM 校正版。
        會議總結中的說話者名稱**不自動替換**。

        Returns:
            ``{job_id, speakers, re_exported_kinds}``
        """
        merged_names, re_exported, _, _, _ = _apply_job_speakers_update(
            job_id, body, allow_duplicate_names=False
        )
        return PutSpeakersResponse(
            job_id=job_id,
            speakers=merged_names,
            re_exported_kinds=re_exported,
        )

    # ── 任務端說話者聲紋確認與試聽端點（Ticket 62）────────────────────────

    _VOICEPRINT_STATUS_REASONS: dict[str, str] = {
        "auto_matched": "高信心自動識別",
        "human_confirmed": "人工已確認",
        "unknown_low_confidence": "相似度低於門檻",
        "unknown_ambiguous_margin": "候選差距過小",
        "unknown_japanese_unverified": "日文聲紋尚未通過驗證",
        "unknown_no_profiles": "聲紋名冊尚無可用原型",
        "unknown_insufficient_speech": "語音片段過短或皆為重疊發聲",
        "disabled": "已停用自動聲紋辨識",
        "unprocessed": "尚未執行聲紋比對",
    }

    class SpeakerPreviewSegmentOut(BaseModel):
        """單一說話者代表性試聽段落摘要模型。"""

        segment_id: int
        start: float
        end: float
        text: str

    class JobSpeakerVoiceprintOut(BaseModel):
        """單場任務中單一說話者標籤之聲紋狀態模型。"""

        speaker_label: str
        display_name: str | None = None
        status: str
        matched_profile_id: str | None = None
        matched_display_name: str | None = None
        score: float | None = None
        margin: float | None = None
        embedding_model: str | None = None
        reason: str
        candidates: list[VoiceprintCandidateOut] = Field(default_factory=list)
        has_preview_clip: bool = False
        preview_segments: list[SpeakerPreviewSegmentOut] = Field(default_factory=list)
        can_enroll_voiceprint: bool = False
        confirmed_to_voiceprint: bool = False

    class JobSpeakersVoiceprintsResponse(BaseModel):
        """任務說話者聲紋確認狀態列表回應模型。"""

        job_id: str
        diarization_enabled: bool = True
        has_playable_audio: bool = False
        speakers: list[JobSpeakerVoiceprintOut] = Field(default_factory=list)

    class ConfirmJobSpeakerItem(BaseModel):
        """任務說話者確認單筆項目。"""

        speaker_label: str = Field(..., min_length=1)
        display_name: str | None = None
        profile_id: str | None = None
        new_profile_name: str | None = None
        new_profile_notes: str = ""
        add_to_voiceprint: bool = False
        language: str | None = None

    class ConfirmJobSpeakersRequest(BaseModel):
        """POST /api/v1/jobs/{job_id}/speakers/confirm 請求模型。"""

        speakers: list[ConfirmJobSpeakerItem] = Field(..., min_length=1)

    class ConfirmJobSpeakersResponse(BaseModel):
        """POST /api/v1/jobs/{job_id}/speakers/confirm 回應模型。"""

        job_id: str
        speakers: dict[str, str]
        re_exported_kinds: list[str]
        enrolled_sample_ids: list[str] = Field(default_factory=list)
        created_profiles: list[VoiceprintProfileOut] = Field(default_factory=list)
        voiceprints: list[JobSpeakerVoiceprintOut] = Field(default_factory=list)
        warnings: list[str] = Field(default_factory=list)

    def _build_job_speaker_voiceprints_list(
        job_id: str,
        record: dict[str, Any],
        vp_repo: Any,
        *,
        j_repo: Any | None = None,
    ) -> tuple[bool, bool, list[JobSpeakerVoiceprintOut]]:
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        from pipeline.raw_asr import read_raw_asr, RawAsrValidationError  # noqa: PLC0415
        from pipeline.speakers import parse_display_names  # noqa: PLC0415

        req_params = _parse_json_dict(record.get("request_params"))
        resolved_raw_asr = _resolve_job_raw_asr_path(record)
        raw_data = None
        valid_labels: set[str] = set()
        if resolved_raw_asr is not None:
            try:
                raw_data = read_raw_asr(resolved_raw_asr)
                valid_labels = {
                    seg.speaker.strip()
                    for seg in raw_data.segments
                    if seg.speaker and seg.speaker.strip()
                }
            except (RawAsrValidationError, Exception):
                pass

        if j_repo is not None:
            has_playable_audio = _resolve_playable_audio_path(record, j_repo) is not None
        else:
            tmp_j_repo = open_job_repo(_effective_jobs_db_url(_resolve_config()))
            try:
                has_playable_audio = _resolve_playable_audio_path(record, tmp_j_repo) is not None
            finally:
                _close_quietly(tmp_j_repo)

        diar_enabled = not (
            req_params.get("diarization") == "none"
            or (raw_data is not None and raw_data.diarization_backend == "none")
        )
        if not diar_enabled:
            return False, has_playable_audio, []

        preview_by_speaker, speakers_with_valid_segments = (
            _select_representative_preview_segments(raw_data, record)
            if raw_data is not None
            else ({}, set())
        )

        display_names: dict[str, str] = {}
        if req_params.get("speakers"):
            try:
                display_names = parse_display_names(req_params.get("speakers"))
            except Exception:
                pass

        vp_rows = {
            row.speaker_label: row for row in vp_repo.list_job_speaker_voiceprints(job_id)
        }
        profile_names = {p.profile_id: p.display_name for p in vp_repo.list_profiles()}
        all_labels = sorted(set(valid_labels) | set(vp_rows.keys()) | set(display_names.keys()))

        items: list[JobSpeakerVoiceprintOut] = []
        for lbl in all_labels:
            row = vp_rows.get(lbl)
            preview_ok = _resolve_job_preview_clip_path(job_id, lbl, vp_repo) is not None
            seg_outs = [
                SpeakerPreviewSegmentOut(**seg_item)
                for seg_item in preview_by_speaker.get(lbl, [])
            ]
            can_enroll = bool(
                preview_ok or (has_playable_audio and lbl in speakers_with_valid_segments)
            )
            if row is not None:
                cands = [
                    VoiceprintCandidateOut(
                        profile_id=str(c.get("profile_id", "")),
                        display_name=profile_names.get(
                            str(c.get("profile_id", "")),
                            str(c.get("display_name", "")),
                        ),
                        score=float(c.get("score", 0.0)),
                        embedding_model=str(c.get("embedding_model", "")),
                    )
                    for c in row.candidates
                    if isinstance(c, dict) and c.get("profile_id")
                ]
                matched_name = (
                    profile_names.get(row.matched_profile_id)
                    if row.matched_profile_id
                    else None
                )
                status_val = row.status
                items.append(
                    JobSpeakerVoiceprintOut(
                        speaker_label=lbl,
                        display_name=display_names.get(lbl),
                        status=status_val,
                        matched_profile_id=row.matched_profile_id,
                        matched_display_name=matched_name,
                        score=row.score,
                        margin=row.margin,
                        embedding_model=row.embedding_model,
                        reason=_VOICEPRINT_STATUS_REASONS.get(status_val, status_val),
                        candidates=cands,
                        has_preview_clip=preview_ok,
                        preview_segments=seg_outs,
                        can_enroll_voiceprint=can_enroll,
                        confirmed_to_voiceprint=bool(row.confirmed_to_voiceprint),
                    )
                )
            else:
                status_val = "unprocessed"
                items.append(
                    JobSpeakerVoiceprintOut(
                        speaker_label=lbl,
                        display_name=display_names.get(lbl),
                        status=status_val,
                        reason=_VOICEPRINT_STATUS_REASONS[status_val],
                        has_preview_clip=preview_ok,
                        preview_segments=seg_outs,
                        can_enroll_voiceprint=can_enroll,
                        confirmed_to_voiceprint=False,
                    )
                )
        return True, has_playable_audio, items

    @app.get(
        "/api/v1/jobs/{job_id}/speakers/voiceprints",
        response_model=JobSpeakersVoiceprintsResponse,
        responses={404: {"description": "任務不存在"}},
    )
    def get_job_speakers_voiceprints(
        job_id: str,
        _auth: None = Depends(_check_auth),
    ) -> JobSpeakersVoiceprintsResponse:
        """查詢任務內每位說話者標籤的聲紋比對／確認狀態、候選分數與可試聽狀態。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        _validate_vp_id_segment(job_id, "job_id")
        cfg = _resolve_config()
        j_repo = open_job_repo(_effective_jobs_db_url(cfg))
        try:
            record = j_repo.get_job(job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

            vp_repo = _open_voiceprint_repo()
            try:
                diar_enabled, has_playable_audio, items = _build_job_speaker_voiceprints_list(
                    job_id, record, vp_repo, j_repo=j_repo
                )
            finally:
                _close_quietly(vp_repo)
        finally:
            _close_quietly(j_repo)
        return JobSpeakersVoiceprintsResponse(
            job_id=job_id,
            diarization_enabled=diar_enabled,
            has_playable_audio=has_playable_audio,
            speakers=items,
        )

    @app.get(
        "/api/v1/jobs/{job_id}/speakers/{speaker_label}/audio",
        responses={
            200: {"description": "任務說話者乾淨預覽片段 WAV 音訊串流"},
            403: {"description": "路徑安全校驗失敗"},
            404: {"description": "任務或說話者預覽音訊檔不存在"},
        },
    )
    def get_job_speaker_audio(
        job_id: str,
        speaker_label: str,
        _auth: None = Depends(_check_auth),
    ) -> Any:
        """串流任務目錄下指定說話者的乾淨預覽 WAV（嚴格防路徑穿越）。"""
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

        _validate_vp_id_segment(job_id, "job_id")
        _validate_vp_id_segment(speaker_label, "speaker_label")

        cfg = _resolve_config()
        j_repo = open_job_repo(_effective_jobs_db_url(cfg))
        try:
            record = j_repo.get_job(job_id)
        finally:
            _close_quietly(j_repo)
        if record is None:
            raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")

        job_dir = (_effective_jobs_base() / job_id).resolve()
        vp_repo = _open_voiceprint_repo()
        try:
            jsv = vp_repo.get_job_speaker_voiceprint(job_id, speaker_label)
            if jsv is not None and jsv.preview_clip_path:
                target = Path(jsv.preview_clip_path)
            else:
                target = job_dir / "speaker_clips" / f"{speaker_label}.wav"
        finally:
            _close_quietly(vp_repo)

        return _safe_wav_stream_response(
            target,
            job_dir,
            not_found_detail=f"找不到說話者 {speaker_label} 的乾淨預覽片段",
        )

    @app.post(
        "/api/v1/jobs/{job_id}/speakers/confirm",
        response_model=ConfirmJobSpeakersResponse,
        responses={
            400: {"description": "請求參數不合法或缺乏乾淨語音片段"},
            404: {"description": "任務或指定人物 Profile 不存在"},
            409: {"description": "任務仍在執行中或已停用說話者辨識"},
            500: {"description": "重匯出或檔案寫入失敗"},
        },
    )
    def confirm_job_speakers(
        job_id: str,
        body: ConfirmJobSpeakersRequest,
        _auth: None = Depends(_check_auth),
    ) -> ConfirmJobSpeakersResponse:
        """人工確認任務說話者映射、原子重匯出逐字稿／SRT／DOCX 並依勾選將乾淨片段入庫更新聲紋。"""
        from pipeline.audio import normalized_audio_wav  # noqa: PLC0415
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        from pipeline.voiceprint.clips import InsufficientCleanSpeechError  # noqa: PLC0415
        from pipeline.voiceprint.repo import _validate_display_name  # noqa: PLC0415

        _validate_vp_id_segment(job_id, "job_id")

        seen_labels: set[str] = set()
        for item in body.speakers:
            lbl = item.speaker_label.strip()
            if not lbl:
                raise HTTPException(status_code=400, detail="speaker_label 不可為空")
            _validate_vp_id_segment(lbl, "speaker_label")
            if lbl in seen_labels:
                raise HTTPException(status_code=400, detail=f"說話者標籤重複：{lbl}")
            seen_labels.add(lbl)

        cfg = _resolve_config()
        j_url = _effective_jobs_db_url(cfg)
        j_repo = open_job_repo(j_url)
        try:
            record = j_repo.get_job(job_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"任務不存在：{job_id}")
            if record.get("job_status", "") in ("queued", "running", "cancelling"):
                raise HTTPException(status_code=409, detail="任務仍在等待或執行中，無法確認說話者")
            playable_audio_path = _resolve_playable_audio_path(record, j_repo)
        finally:
            _close_quietly(j_repo)

        req_params_parsed = _parse_json_dict(record.get("request_params"))
        default_lang = _normalize_job_sample_language(req_params_parsed.get("language"), strict=False)

        turns_cache: tuple[list[Any], set[str]] | None = None

        def _get_turns() -> tuple[list[Any], set[str]]:
            nonlocal turns_cache
            if turns_cache is None:
                turns_cache = _read_job_speaker_turns(record)
            return turns_cache

        vp_repo = _open_voiceprint_repo()
        try:
            # 1. 前置驗證所有項目（profile 存在性、新建名稱合法性、語言與預覽片段／按需擷取資格）
            resolved_plan: list[dict[str, Any]] = []
            speaker_updates: dict[str, str] = {}

            for item in body.speakers:
                lbl = item.speaker_label.strip()
                pid = item.profile_id.strip() if item.profile_id and item.profile_id.strip() else None
                new_name = (
                    item.new_profile_name.strip()
                    if item.new_profile_name and item.new_profile_name.strip()
                    else None
                )
                if pid and new_name:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{lbl} 不可同時指定 profile_id 與 new_profile_name",
                    )

                existing_prof = None
                if pid is not None:
                    existing_prof = vp_repo.get_profile(pid)
                    if existing_prof is None:
                        raise HTTPException(status_code=404, detail=f"找不到聲紋人物：{pid}")

                cleaned_new_prof_name: str | None = None
                if new_name is not None:
                    try:
                        cleaned_new_prof_name = _validate_display_name(new_name)
                    except ValueError as exc:
                        raise HTTPException(status_code=400, detail=str(exc)) from exc

                if item.add_to_voiceprint and pid is None and cleaned_new_prof_name is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"說話者 {lbl} 勾選加入聲紋庫時，必須指定既有或新建人物 Profile",
                    )

                preview_clip = _resolve_job_preview_clip_path(job_id, lbl, vp_repo)
                if item.add_to_voiceprint and preview_clip is None:
                    if playable_audio_path is None:
                        raise HTTPException(
                            status_code=400,
                            detail=f"說話者 {lbl} 未留存乾淨預覽片段且任務無可播放原始錄音，無法加入聲紋庫",
                        )
                    _, valid_turn_labels = _get_turns()
                    if lbl not in valid_turn_labels:
                        raise HTTPException(
                            status_code=400,
                            detail=f"說話者 {lbl} 未留存乾淨預覽片段且缺乏段落時間軸，無法加入聲紋庫",
                        )

                sample_lang = (
                    _normalize_job_sample_language(item.language, strict=True)
                    if item.language is not None
                    else default_lang
                )

                if item.display_name is not None and item.display_name.strip():
                    chosen_display = item.display_name.strip()
                elif existing_prof is not None and item.display_name is None:
                    chosen_display = existing_prof.display_name
                elif cleaned_new_prof_name is not None and item.display_name is None:
                    chosen_display = cleaned_new_prof_name
                else:
                    chosen_display = ""

                speaker_updates[lbl] = chosen_display
                resolved_plan.append(
                    {
                        "label": lbl,
                        "profile_id": pid,
                        "new_profile_name": cleaned_new_prof_name,
                        "new_profile_notes": item.new_profile_notes,
                        "add_to_voiceprint": bool(item.add_to_voiceprint),
                        "preview_clip": preview_clip,
                        "language": sample_lang,
                    }
                )

            # 2. 先套用全部顯示名稱並原子重匯出逐字稿／SRT／DOCX
            merged_names, re_exported, _, _, warnings_list = _apply_job_speakers_update(
                job_id, speaker_updates, allow_duplicate_names=True
            )

            # 3. 依計畫就地新建 Profile、按需防重疊擷取並寫入樣本＋向量＋重算原型、更新任務聲紋狀態
            created_profiles: list[VoiceprintProfileOut] = []
            created_by_name: dict[str, Any] = {}
            enrolled_sample_ids: list[str] = []

            needs_on_demand = any(
                entry["add_to_voiceprint"] and entry["preview_clip"] is None
                for entry in resolved_plan
            )
            turns_for_extract: list[Any] = _get_turns()[0] if needs_on_demand else []
            wav_ctx = (
                normalized_audio_wav(playable_audio_path)
                if needs_on_demand and playable_audio_path is not None
                else contextlib.nullcontext(None)
            )

            with wav_ctx as shared_wav:
                for entry in resolved_plan:
                    lbl = entry["label"]
                    target_pid = entry["profile_id"]
                    if target_pid is None and entry["new_profile_name"] is not None:
                        np_name = entry["new_profile_name"]
                        if np_name in created_by_name:
                            target_pid = created_by_name[np_name].profile_id
                        else:
                            new_prof = vp_repo.create_profile(np_name, entry["new_profile_notes"])
                            created_by_name[np_name] = new_prof
                            created_profiles.append(_vp_profile_to_out(new_prof))
                            target_pid = new_prof.profile_id

                    existing_jsv = vp_repo.get_job_speaker_voiceprint(job_id, lbl)
                    enrolled_now = False
                    clip_for_enroll: Path | None = entry["preview_clip"]

                    if entry["add_to_voiceprint"] and target_pid is not None:
                        if clip_for_enroll is None:
                            assert shared_wav is not None
                            try:
                                clip_for_enroll = _extract_clean_clip_from_wav(
                                    job_id=job_id,
                                    speaker_label=lbl,
                                    wav_path=shared_wav,
                                    turns=turns_for_extract,
                                )
                                entry["preview_clip"] = clip_for_enroll
                            except InsufficientCleanSpeechError as exc:
                                warnings_list.append(
                                    f"說話者 {lbl} 因乾淨單人語音不足（{exc}），未能加入聲紋庫"
                                )
                                clip_for_enroll = None

                        if clip_for_enroll is not None:
                            created_sample, _, _ = _enroll_wav_clip_to_profile(
                                vp_repo,
                                profile_id=target_pid,
                                source_wav=clip_for_enroll,
                                source_type="job_confirmed",
                                language=entry["language"],
                                source_job_id=job_id,
                                source_speaker_label=lbl,
                            )
                            enrolled_sample_ids.append(created_sample.sample_id)
                            enrolled_now = True

                    vp_repo.upsert_job_speaker_voiceprint(
                        job_id=job_id,
                        speaker_label=lbl,
                        status="human_confirmed",
                        matched_profile_id=target_pid,
                        score=existing_jsv.score if existing_jsv else None,
                        margin=existing_jsv.margin if existing_jsv else None,
                        embedding_model=existing_jsv.embedding_model if existing_jsv else None,
                        candidates=existing_jsv.candidates if existing_jsv else [],
                        preview_clip_path=(
                            str(entry["preview_clip"])
                            if entry["preview_clip"] is not None
                            else (existing_jsv.preview_clip_path if existing_jsv else None)
                        ),
                        confirmed_to_voiceprint=bool(
                            (existing_jsv.confirmed_to_voiceprint if existing_jsv else False)
                            or enrolled_now
                        ),
                        native_model=existing_jsv.native_model if existing_jsv else None,
                        native_vector=existing_jsv.native_vector if existing_jsv else None,
                    )

            j_repo2 = open_job_repo(j_url)
            try:
                updated_record = j_repo2.get_job(job_id) or record
                _, _, vp_items = _build_job_speaker_voiceprints_list(
                    job_id, updated_record, vp_repo, j_repo=j_repo2
                )
            finally:
                _close_quietly(j_repo2)

            return ConfirmJobSpeakersResponse(
                job_id=job_id,
                speakers=merged_names,
                re_exported_kinds=re_exported,
                enrolled_sample_ids=enrolled_sample_ids,
                created_profiles=created_profiles,
                voiceprints=vp_items,
                warnings=warnings_list,
            )
        finally:
            _close_quietly(vp_repo)

    # ── Ticket 44：系統狀態端點 ───────────────────────────────────────────

    class PlatformStatus(BaseModel):
        """平台環境狀態。"""

        is_macos: bool
        mac_extras_ok: bool
        missing: list[str]
        os_platform: str = ""
        accelerator: str = ""
        local_asr_ready: bool = False

    class EngineStatus(BaseModel):
        """ASR 引擎狀態。"""

        name: str
        importable: bool
        model_cached: bool

    class DiarizationStatus(BaseModel):
        """說話者辨識狀態。"""

        name: str
        importable: bool
        model_cached: bool

    class LlmProviderStatus(BaseModel):
        """LLM Provider 狀態。"""

        name: str
        spec: str
        kind: str
        locality: str
        # llama-server 專用欄位
        state: str | None = None
        model_path: str | None = None
        port: int | None = None
        rss_mb: float | None = None
        idle_remaining_sec: float | None = None

    class GlossaryStatus(BaseModel):
        """詞庫狀態。"""

        configured: bool
        ok: bool
        domain: str | None = None
        term_count: int | None = None
        error: str | None = None

    class QueueStatusOut(BaseModel):
        """任務佇列狀態。"""

        queued: int
        running_job_id: str | None = None
        cancelling: int = 0

    class DiskStatusOut(BaseModel):
        """磁碟狀態。"""

        free_bytes: int

    class MemoryStatusOut(BaseModel):
        """記憶體狀態。"""

        total_bytes: int
        used_bytes: int

    class SystemStatusResponse(BaseModel):
        """GET /api/v1/system/status 回應模型。"""

        ready: str = Field(..., description="green | yellow | red")
        reasons: list[str]
        platform: PlatformStatus
        engines: list[EngineStatus]
        diarization: DiarizationStatus
        llm: list[LlmProviderStatus]
        glossary: GlossaryStatus
        queue: QueueStatusOut
        disk: DiskStatusOut
        memory: MemoryStatusOut

    class LlmActionResponse(BaseModel):
        """llm stop / warmup 動作回應模型。"""

        name: str
        state: str
        ok: bool

    def _hf_model_cached(model_id: str) -> bool:
        """便宜的 HuggingFace 快取存在性檢查（不載入模型）。"""
        # 嘗試 huggingface_hub
        try:
            from huggingface_hub import scan_cache_dir  # type: ignore[import-untyped]  # noqa: PLC0415
            info = scan_cache_dir()
            for repo in info.repos:
                if repo.repo_id == model_id:
                    return True
            return False
        except Exception:
            pass
        # 退回目錄存在性檢查
        cache_dir = Path.home() / ".cache" / "huggingface" / "hub"
        safe_id = "models--" + model_id.replace("/", "--")
        return (cache_dir / safe_id).is_dir()

    def _check_importable(module_name: str) -> bool:
        """檢查指定模組是否可匯入（不執行匯入）。"""
        import importlib.util as _ilu  # noqa: PLC0415
        try:
            return _ilu.find_spec(module_name) is not None
        except (ImportError, ValueError):  # 父套件不存在時 find_spec 會拋錯
            return False

    def _get_memory() -> tuple[int, int]:
        """回傳 (total_bytes, used_bytes)；委派至跨平台能力模組。"""
        from pipeline import platform_info as _platform_info  # noqa: PLC0415

        return _platform_info.get_system_memory()

    def _compute_system_status() -> dict[str, Any]:
        """計算目前系統狀態（不快取）。"""
        import shutil as _shutil  # noqa: PLC0415
        from pipeline import platform_info as _platform_info  # noqa: PLC0415

        cfg = _resolve_config()
        pl = getattr(cfg, "pipeline", None)
        dom = _effective_domain(cfg)
        snap = _platform_info.get_platform_snapshot()

        # ── 平台（只檢查實際選用本機元件）────────────────────────────────
        active_engines: list[str] = (pl.engines if pl and pl.engines else ["cohere", "breeze", "qwen3"])
        diarization_name = (pl.diarization if pl and pl.diarization else "nemotron3")
        env_ok, env_missing = _effective_mac_env_check(active_engines, diarization_name)
        platform_st = {
            "is_macos": snap.os_platform == "darwin",
            "mac_extras_ok": env_ok,
            "missing": env_missing,
            "os_platform": snap.os_platform,
            "accelerator": snap.accelerator,
            "local_asr_ready": env_ok,
        }

        # ── ASR 引擎（本機檢查套件；HTTP／雲端設定檔不需本機模型）─────────
        runtime_modules = _platform_info.engine_runtime_modules(snap.accelerator)
        diar_modules = _platform_info.diarization_runtime_modules()
        model_ids = _platform_info.status_model_ids(snap.accelerator)
        engines_out: list[dict[str, Any]] = []
        for eng_name in active_engines:
            if eng_name.startswith("asr:") and eng_name[4:] in getattr(cfg, "asr_providers", {}):
                engines_out.append({"name": eng_name, "importable": True, "model_cached": True})
                continue
            mod_name = runtime_modules.get(eng_name)
            model_id = model_ids.get(eng_name, "")
            importable = _check_importable(mod_name) if mod_name else False
            cached = _hf_model_cached(model_id) if model_id else False
            engines_out.append({"name": eng_name, "importable": importable, "model_cached": cached})

        # ── 說話者辨識 ────────────────────────────────────────────────────
        if diarization_name == "none":
            diarization_out = {
                "name": "none",
                "importable": True,
                "model_cached": True,
            }
        else:
            diar_mod = diar_modules.get(diarization_name)
            diar_model_id = model_ids.get(diarization_name, "")
            diarization_out = {
                "name": diarization_name,
                "importable": _check_importable(diar_mod) if diar_mod else False,
                "model_cached": _hf_model_cached(diar_model_id) if diar_model_id else False,
            }

        # ── LLM Providers ─────────────────────────────────────────────────
        llm_specs: list[tuple[str, str]] = []
        for field_name in ("correction_llm", "summary_llm"):
            pl_spec = getattr(pl, field_name, None) if pl else None
            top_spec = getattr(cfg, field_name, None)
            default_spec = getattr(cfg, "llm", None)
            spec = pl_spec or top_spec or default_spec
            if spec and (field_name, spec) not in llm_specs:
                llm_specs.append((field_name, spec))

        llm_out: list[dict[str, Any]] = []
        seen_specs: set[str] = set()
        for field_name, spec in llm_specs:
            if spec in seen_specs:
                continue
            seen_specs.add(spec)
            try:
                from pipeline.llm.registry import parse_provider  # noqa: PLC0415
                p = parse_provider(spec, profiles=getattr(cfg, "providers", {}))
                kind = getattr(p, "kind", "openai-compat") if hasattr(p, "kind") else "openai-compat"
            except Exception:
                kind = "openai-compat"
                p = None

            # 嘗試判斷 kind 與 locality
            locality_val = "local"
            if p is not None:
                locality_val = getattr(p, "locality", "local") or "local"

            entry: dict[str, Any] = {
                "name": field_name,
                "spec": spec,
                "kind": "openai-compat",
                "locality": locality_val,
            }

            # llama-server Provider
            if spec.startswith("profile:") or spec in ("qwen4-checked", "qwen4-calibrated"):
                prof_name = spec[len("profile:"):] if spec.startswith("profile:") else "qwen4"
                prof = getattr(cfg, "providers", {}).get(prof_name)
                if prof is not None and getattr(prof, "kind", "") == "llama-server":
                    entry["kind"] = "llama-server"
                    entry["model_path"] = prof.model_path
                    if llama_manager is not None and prof.model_path:
                        st = llama_manager.status(prof.model_path)
                        entry["state"] = st.state
                        entry["port"] = st.port
                        entry["rss_mb"] = st.rss_mb
                        entry["idle_remaining_sec"] = st.idle_remaining_sec
                    else:
                        entry["state"] = "stopped"

            llm_out.append(entry)

        # ── 詞庫 ──────────────────────────────────────────────────────────
        g_url = _effective_glossary_url(cfg)
        glossary_out: dict[str, Any] = {"configured": bool(g_url), "ok": False, "domain": dom, "term_count": None}
        if g_url:
            try:
                from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415
                g_repo_tmp = open_glossary_repo(g_url)
                try:
                    stats = g_repo_tmp.stats(domain_tag=dom)
                    glossary_out["ok"] = True
                    glossary_out["term_count"] = stats.total_terms
                except Exception as exc:
                    glossary_out["error"] = str(exc)
                finally:
                    g_repo_tmp.close()
            except Exception as exc:
                glossary_out["error"] = str(exc)

        # ── 佇列 ──────────────────────────────────────────────────────────
        with _queue_lock:
            queue_queued = len(_queued_job_ids)
            queue_running = _running_job_id[0]
            cancelling_ids: set[str] = {
                qid
                for qid, h in _handles.items()
                if h.state == "cancelling"
            }
            for jid, st in _summary_tasks.items():
                if st.status == "cancelling":
                    cancelling_ids.add(_summarize_queue_id(jid))

        j_url_status = _effective_jobs_db_url(cfg)
        try:
            from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415

            j_repo_st = open_job_repo(j_url_status)
            try:
                db_job_ids, db_summary_ids = j_repo_st.list_cancelling_job_ids()
                cancelling_ids.update(db_job_ids)
                for jid in db_summary_ids:
                    cancelling_ids.add(_summarize_queue_id(jid))
            finally:
                _close_quietly(j_repo_st)
        except Exception:
            pass
        queue_cancelling = len(cancelling_ids)

        # ── 磁碟 ──────────────────────────────────────────────────────────
        base_jobs = _effective_jobs_base()
        try:
            base_jobs.mkdir(parents=True, exist_ok=True)
            free_bytes = _shutil.disk_usage(base_jobs).free
        except Exception:
            free_bytes = 0

        # ── 記憶體 ────────────────────────────────────────────────────────
        total_mem, used_mem = _get_memory()

        # ── ready 判定 ────────────────────────────────────────────────────
        reasons: list[str] = []
        is_red = False
        is_yellow = False

        if not env_ok:
            is_red = True
            if snap.accelerator == "mac":
                reasons.append(f"macOS 環境未就緒：缺少 {', '.join(env_missing)}")
            else:
                reasons.append(
                    f"轉錄環境未就緒（{snap.os_platform} / {snap.accelerator}）：缺少 {', '.join(env_missing)}"
                )

        if e2e_fake_raw_asr_path is None:
            for eng in engines_out:
                if not eng["importable"]:
                    is_red = True
                    reasons.append(f"ASR 引擎 {eng['name']} 無法匯入")

            if not diarization_out["importable"]:
                is_red = True
                reasons.append(f"說話者辨識後端 {diarization_name} 無法匯入")
        else:
            reasons.append("已啟用 E2E 測試模式（錄音將使用假轉錄）")

        if g_url and not glossary_out["ok"]:
            is_red = True
            reasons.append(f"詞庫已設定但無法連線：{glossary_out.get('error', '未知錯誤')}")

        for llm_entry in llm_out:
            if llm_entry.get("kind") == "llama-server" and llm_entry.get("state") == "loading":
                is_yellow = True
                reasons.append(f"LLM {llm_entry['name']} 正在載入模型")

        if queue_queued > 0:
            is_yellow = True
            reasons.append(f"佇列中有 {queue_queued} 個任務等待")

        if queue_running:
            is_yellow = True
            if queue_running in cancelling_ids:
                reasons.append(f"任務 {queue_running} 正在停止中")
            else:
                reasons.append(f"任務 {queue_running} 正在執行中")

        extra_cancelling = (
            cancelling_ids - {queue_running} if queue_running else cancelling_ids
        )
        if extra_cancelling:
            is_yellow = True
            reasons.append(f"有 {len(extra_cancelling)} 個任務正在停止中")

        if is_red:
            ready = "red"
        elif is_yellow:
            ready = "yellow"
        else:
            ready = "green"

        return {
            "ready": ready,
            "reasons": reasons,
            "platform": platform_st,
            "engines": engines_out,
            "diarization": diarization_out,
            "llm": llm_out,
            "glossary": glossary_out,
            "queue": {
                "queued": queue_queued,
                "running_job_id": queue_running,
                "cancelling": queue_cancelling,
            },
            "disk": {"free_bytes": free_bytes},
            "memory": {"total_bytes": total_mem, "used_bytes": used_mem},
        }

    def _get_or_compute_system_status() -> dict[str, Any]:
        """回傳系統狀態（快取 5 秒）。"""
        now = _status_clock_fn()
        if _sys_status_cache[0] is not None and (now - _sys_status_cache_at[0]) < _SYS_STATUS_TTL:
            return _sys_status_cache[0]
        result = _compute_system_status()
        _sys_status_cache[0] = result
        _sys_status_cache_at[0] = now
        return result

    @app.get(
        "/api/v1/system/status",
        response_model=SystemStatusResponse,
    )
    def get_system_status(
        _auth: None = Depends(_check_auth),
    ) -> SystemStatusResponse:
        """查詢系統狀態（平台、引擎、LLM、詞庫、佇列、磁碟、記憶體）；結果快取 5 秒。"""
        data = _get_or_compute_system_status()
        return SystemStatusResponse.model_validate(data)

    @app.post(
        "/api/v1/system/llm/{name}/stop",
        response_model=LlmActionResponse,
        responses={
            400: {"description": "Provider 不是 llama-server kind"},
            404: {"description": "找不到 LLM 設定檔"},
            503: {"description": "僅在 meeting serve 模式下支援"},
        },
    )
    def stop_llm(
        name: str,
        model_path: str | None = Query(
            None,
            description="指定要停止的舊模型路徑（切換 model_path 後清理原執行中實例用）",
        ),
        _auth: None = Depends(_check_auth),
    ) -> LlmActionResponse:
        """立即停止指定 llama-server 設定檔的常駐程序。"""
        cfg = _resolve_config()
        profiles = getattr(cfg, "providers", {})
        if name not in profiles:
            raise HTTPException(status_code=404, detail=f"找不到 LLM 設定檔：{name!r}")
        prof = profiles[name]
        if getattr(prof, "kind", "") != "llama-server":
            raise HTTPException(status_code=400, detail=f"設定檔 {name!r} 不是 llama-server kind")
        if llama_manager is None:
            raise HTTPException(status_code=503, detail="llm stop 僅在 meeting serve 模式下支援（需傳入 llama_manager）")
        target_model_path = model_path if (model_path and model_path.strip()) else prof.model_path
        with llama_manager._global_lock:
            inst = llama_manager._instances.get(target_model_path)
        if inst is not None:
            try:
                inst.stop()
            except Exception:
                pass
        # 清快取，讓下次查詢立即反映新狀態
        _sys_status_cache[0] = None
        state = llama_manager.status(prof.model_path).state
        return LlmActionResponse(name=name, state=state, ok=True)

    @app.post(
        "/api/v1/system/llm/{name}/warmup",
        response_model=LlmActionResponse,
        status_code=202,
        responses={
            400: {"description": "Provider 不是 llama-server kind"},
            404: {"description": "找不到 LLM 設定檔"},
            503: {"description": "僅在 meeting serve 模式下支援"},
        },
    )
    def warmup_llm(
        name: str,
        _auth: None = Depends(_check_auth),
    ) -> LlmActionResponse:
        """在背景啟動 llama-server（非阻塞），立即回傳 202 與目前狀態。"""
        cfg = _resolve_config()
        profiles = getattr(cfg, "providers", {})
        if name not in profiles:
            raise HTTPException(status_code=404, detail=f"找不到 LLM 設定檔：{name!r}")
        prof = profiles[name]
        if getattr(prof, "kind", "") != "llama-server":
            raise HTTPException(status_code=400, detail=f"設定檔 {name!r} 不是 llama-server kind")
        if llama_manager is None:
            raise HTTPException(status_code=503, detail="llm warmup 僅在 meeting serve 模式下支援（需傳入 llama_manager）")

        model_path = prof.model_path
        idle_min = getattr(prof, "idle_timeout_min", 10) or 10
        server_args = _server_args_for_profile(prof)

        # 在背景執行緒中非阻塞地啟動（觸發 loading 狀態後立即返回）
        def _bg_warmup() -> None:
            try:
                inst = llama_manager._get_or_create_instance(
                    model_path, idle_timeout_min=idle_min, extra_args=server_args
                )
                with inst._lock:
                    if inst._state == "stopped":
                        inst._start_locked()
                # 不呼叫 ensure_ready()，避免阻塞
            except Exception:
                pass

        warmup_thread = threading.Thread(target=_bg_warmup, daemon=True, name="llm-warmup")
        warmup_thread.start()

        # 清快取，讓下次查詢反映新狀態
        _sys_status_cache[0] = None
        state = llama_manager.status(model_path).state
        return LlmActionResponse(name=name, state=state, ok=True)

    if static_dir is not None:
        static_root = Path(static_dir).resolve()
        if static_root.is_dir():
            @app.get("/{full_path:path}", include_in_schema=False)
            def serve_spa(full_path: str) -> Any:
                """提供前端靜態資源，非 API 路徑找不到實體檔時回退 index.html。"""
                if full_path == "api" or full_path.startswith("api/"):
                    raise HTTPException(status_code=404, detail="Not Found")

                if full_path:
                    candidate = (static_root / full_path).resolve()
                    if candidate.is_relative_to(static_root) and candidate.is_file():
                        return FileResponse(candidate)

                index_file = static_root / "index.html"
                if index_file.is_file():
                    return FileResponse(index_file)
                raise HTTPException(status_code=404, detail="Not Found")

    return app


# ── 輔助函式 ──────────────────────────────────────────────────────────────


def _format_env_not_ready_detail(missing: list[str]) -> str:
    """組合平台中性的 HTTP 503 環境未就緒繁體中文錯誤訊息。"""
    from pipeline import platform_info as _platform_info  # noqa: PLC0415

    snap = _platform_info.get_platform_snapshot()
    return (
        f"目前平台（{snap.os_platform} / {snap.accelerator}）轉錄環境未就緒；"
        f"缺少：{', '.join(missing)}"
    )


def _status_model_ids() -> dict[str, str]:
    """系統狀態使用的模型 ID，委派至跨平台能力模組。"""
    from pipeline import platform_info as _platform_info  # noqa: PLC0415

    return _platform_info.status_model_ids()


def _default_mac_env_check(
    engines: list[str] | None = None,
    diarization: str | None = None,
) -> "tuple[bool, list[str]]":
    """委派至跨平台能力模組的按需環境檢查（保留既有函式名稱與零參數相容）。"""
    from pipeline import platform_info as _platform_info  # noqa: PLC0415

    return _platform_info.check_transcription_env(engines, diarization)


def _parse_raw_asr_bytes(raw_bytes: bytes) -> tuple[Any | None, str | None]:
    """以 ``read_raw_asr`` 解析並驗證上傳內容；合法回傳 ``(raw_asr, None)``，否則回傳 ``(None, reason)``。"""
    from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="meeting-raw-asr-") as tmp:
        tmp_path = Path(tmp) / "raw_asr.json"
        tmp_path.write_bytes(raw_bytes)
        try:
            return read_raw_asr(tmp_path), None
        except (RawAsrValidationError, ValueError, UnicodeDecodeError) as exc:
            return None, str(exc)


def _default_transcribe() -> "Callable[..., Path]":
    """預設的錄音轉錄函式（延遲匯入，讓本模組在非 Mac 環境也能載入）。"""
    from pipeline.transcription import transcribe_recording  # noqa: PLC0415

    return transcribe_recording


def _close_quietly(*repos: Any) -> None:
    """安全關閉一個或多個 Repository，忽略 None 與關閉時的例外。"""
    for repo in repos:
        if repo is None:
            continue
        try:
            repo.close()
        except Exception:
            pass


def _strip_non_empty(value: str, field_name: str = "欄位") -> str:
    """修剪字串前後空白，若為空字串則拋出 ValueError。"""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} 不可為空或純空白")
    return stripped


def _segment_sort_key(segment_id: str) -> tuple[int, str]:
    """段落識別碼排序鍵：純整數（含負數）依數值排序，其餘回退至 0 並以字串次序比較。"""
    sid = str(segment_id)
    if re.fullmatch(r"-?\d+", sid):
        return (int(sid), sid)
    return (0, sid)


def _parse_llm_corrected_segments(
    raw_text: str | dict[str, Any] | None,
) -> dict[str, str]:
    """解析 ``llm_corrected_text`` JSON 或段落對應字典，並依段落編號升序排列。"""
    import json  # noqa: PLC0415

    if not raw_text:
        return {}

    parsed: Any = raw_text
    if isinstance(raw_text, str):
        try:
            parsed = json.loads(raw_text)
        except Exception:
            return {}

    if not isinstance(parsed, dict):
        return {}

    ordered = sorted(parsed.items(), key=lambda kv: _segment_sort_key(str(kv[0])))
    return {str(k): ("" if v is None else str(v)) for k, v in ordered}


def _clean_actor(value: str | None) -> str:
    """過濾控制字元、修剪空白並限制上限 64 字元。"""
    if not value:
        return ""
    cleaned = "".join(ch for ch in value if not unicodedata.category(ch).startswith("C"))
    return cleaned.strip()[:64].strip()


def _raw_asr_job_title(title: str | None, filename: str | None) -> str | None:
    """raw_asr 任務名稱：明確指定者優先，否則取上傳檔名去掉 ``.json`` 與 ``_raw_asr`` 後綴。"""
    if title and title.strip():
        return title.strip()[:200]
    if not filename:
        return None
    stem = Path(filename).name
    if stem.lower().endswith(".json"):
        stem = stem[: -len(".json")]
    if stem.endswith("_raw_asr"):
        stem = stem[: -len("_raw_asr")]
    stem = stem.strip()
    return stem[:200] or None


def _resolve_actor(x_meeting_user: str | None, cfg: Any) -> str:
    """依優先序解析操作者身分：``X-Meeting-User`` → 設定檔 ``user`` → ``"system"``。"""
    actor = _clean_actor(x_meeting_user)
    if actor:
        return actor
    cfg_user = _clean_actor(getattr(cfg, "user", None))
    if cfg_user:
        return cfg_user
    return "system"


_ALLOWED_FILE_KINDS: frozenset[str] = frozenset({
    "srt",
    "transcript",
    "ensemble_report",
    "summary",
    "raw_asr",
    "transcript_docx",
    "ensemble_report_docx",
    "summary_docx",
})

_FILE_MEDIA_TYPES: dict[str, str] = {
    "srt": "text/plain; charset=utf-8",
    "transcript": "text/markdown; charset=utf-8",
    "ensemble_report": "text/markdown; charset=utf-8",
    "summary": "text/markdown; charset=utf-8",
    "raw_asr": "application/json; charset=utf-8",
    "transcript_docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "ensemble_report_docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "summary_docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _content_disposition(filename: str, *, download: bool) -> str:
    """組合支援中文檔名的 RFC 5987 Content-Disposition 標頭值。"""
    disposition = "attachment" if download else "inline"
    ascii_fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename
    ) or "download"
    utf8_encoded = quote(filename, safe="")
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}'


def _find_latest_summary(base_dir: Path, stem: str, ext: str) -> Path | None:
    """在輸出目錄中尋找最新的總結檔（``<stem>_summary_N.<ext>`` 或 ``<stem>_summary.<ext>``）。"""
    if not base_dir.is_dir():
        return None
    pattern = re.compile(rf"^{re.escape(stem)}_summary(?:_(\d+))?\.{re.escape(ext)}$")
    best_idx = -1
    best_path: Path | None = None
    for entry in base_dir.iterdir():
        if not entry.is_file():
            continue
        match = pattern.match(entry.name)
        if not match:
            continue
        idx = int(match.group(1)) if match.group(1) is not None else 0
        if idx > best_idx:
            best_idx = idx
            best_path = entry
    return best_path


def _normalize_preview_text(raw_text: str | None, max_len: int = 80) -> str:
    """壓縮換行與連續空白為單行，並截短至 ``max_len`` 字元以內（超出加 ``…``）。"""
    if not raw_text:
        return ""
    collapsed = re.sub(r"\s+", " ", raw_text).strip()
    if not collapsed:
        return ""
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    """將 DB 欄位或 dict 安全解析為 dict，失敗時回傳空字典。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def _compute_interval_overlap_ratio(
    start: float,
    end: float,
    other_intervals: list[tuple[float, float]],
) -> float:
    """計算指定時間區間與其他說話者時間區間之聯集重疊比例（0.0–1.0）。"""
    duration = end - start
    if duration <= 0.0 or not other_intervals:
        return 0.0
    from pipeline.voiceprint.clips import _merge_intervals  # noqa: PLC0415

    clipped = [
        (max(start, os_start), min(end, os_end))
        for os_start, os_end in other_intervals
        if os_end > start and os_start < end
    ]
    if not clipped:
        return 0.0
    merged = _merge_intervals(clipped, merge_touching=True)
    overlap_sec = sum(me - ms for ms, me in merged)
    return min(1.0, max(0.0, overlap_sec / duration))


def _resolve_segment_preview_text(
    seg: Any,
    *,
    timing_engine: str,
    final_texts: dict[str, str],
    human_texts: dict[str, str],
    llm_texts: dict[str, str],
) -> str:
    """依「定稿文字 → LLM 校正文字 → timing_engine 原文 → 首個非空引擎原文」取得單行摘要。"""
    sid = str(seg.segment_id)
    for mapping in (final_texts, human_texts, llm_texts):
        candidate = _normalize_preview_text(mapping.get(sid))
        if candidate:
            return candidate

    results = getattr(seg, "results", {}) or {}
    if timing_engine and timing_engine in results:
        res = results[timing_engine]
        if res is not None and not getattr(res, "error", None):
            candidate = _normalize_preview_text(getattr(res, "text", None))
            if candidate:
                return candidate

    for res in results.values():
        if res is not None and not getattr(res, "error", None):
            candidate = _normalize_preview_text(getattr(res, "text", None))
            if candidate:
                return candidate

    return ""


def _pick_dispersed_from_pool(
    pool: list[dict[str, Any]],
    count: int,
) -> list[dict[str, Any]]:
    """從同一品質層級的候選段落中兼顧時序分散與品質分數挑選最多 ``count`` 筆。"""
    if len(pool) <= count or count <= 0:
        return list(pool[:count])

    by_time = sorted(pool, key=lambda item: (item["start"], item["segment_id"]))
    min_start = by_time[0]["start"]
    max_start = by_time[-1]["start"]
    if max_start <= min_start:
        return sorted(pool, key=lambda item: item["quality_key"])[:count]

    buckets: list[list[dict[str, Any]]] = [[] for _ in range(count)]
    span = max_start - min_start
    for item in by_time:
        idx = min(count - 1, int(((item["start"] - min_start) / span) * count))
        buckets[idx].append(item)

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[int] = set()
    for bucket in buckets:
        if not bucket:
            continue
        best = min(bucket, key=lambda item: item["quality_key"])
        chosen.append(best)
        chosen_ids.add(best["segment_id"])

    if len(chosen) < count:
        remaining = [
            item
            for item in sorted(pool, key=lambda item: item["quality_key"])
            if item["segment_id"] not in chosen_ids
        ]
        chosen.extend(remaining[: count - len(chosen)])

    return chosen


def _select_representative_preview_segments(
    raw_data: Any,
    record: dict[str, Any],
    *,
    max_segments: int = 5,
) -> tuple[dict[str, list[dict[str, Any]]], set[str]]:
    """從 ``raw_asr`` 挑選每位說話者最多 5 段具代表性且低重疊的試聽段落。

    回傳 ``(speaker_label -> [segment_dict, ...], speakers_with_valid_segments)``。
    """
    if raw_data is None:
        return {}, set()

    req_params = _parse_json_dict(record.get("request_params"))
    timing_engine = str(req_params.get("timing_engine") or "cohere")

    final_texts = _parse_llm_corrected_segments(record.get("final_transcript_text"))
    human_texts = _parse_llm_corrected_segments(record.get("human_final_text"))
    llm_texts = _parse_llm_corrected_segments(record.get("llm_corrected_text"))

    segs_by_speaker: dict[str, list[Any]] = {}
    intervals_by_speaker: dict[str, list[tuple[float, float]]] = {}
    for seg in getattr(raw_data, "segments", []):
        speaker = (getattr(seg, "speaker", None) or "").strip()
        start_val = getattr(seg, "start", None)
        end_val = getattr(seg, "end", None)
        if not speaker or start_val is None or end_val is None:
            continue
        s_f = float(start_val)
        e_f = float(end_val)
        if not (math.isfinite(s_f) and math.isfinite(e_f) and e_f > s_f):
            continue
        segs_by_speaker.setdefault(speaker, []).append(seg)
        intervals_by_speaker.setdefault(speaker, []).append((s_f, e_f))

    valid_speakers = set(segs_by_speaker.keys())
    selected_by_speaker: dict[str, list[dict[str, Any]]] = {}

    for speaker, segs in segs_by_speaker.items():
        other_intervals = [
            iv
            for other_lbl, ivs in intervals_by_speaker.items()
            if other_lbl != speaker
            for iv in ivs
        ]

        candidates: list[dict[str, Any]] = []
        for seg in segs:
            s_f = float(seg.start)
            e_f = float(seg.end)
            duration = e_f - s_f
            overlap_ratio = _compute_interval_overlap_ratio(s_f, e_f, other_intervals)
            clean_duration = duration * (1.0 - overlap_ratio)
            text_val = _resolve_segment_preview_text(
                seg,
                timing_engine=timing_engine,
                final_texts=final_texts,
                human_texts=human_texts,
                llm_texts=llm_texts,
            )

            if overlap_ratio <= 1e-6 and 2.5 <= duration <= 15.0:
                tier = 0
            elif overlap_ratio <= 1e-6 and duration > 15.0:
                tier = 1
            elif overlap_ratio <= 0.20 and clean_duration >= 2.5:
                tier = 2
            elif overlap_ratio < 0.85:
                tier = 3
            else:
                tier = 4

            quality_key = (
                tier,
                0 if text_val else 1,
                round(overlap_ratio, 4),
                -min(clean_duration, 15.0),
                -clean_duration,
                s_f,
                int(seg.segment_id),
            )
            candidates.append(
                {
                    "segment_id": int(seg.segment_id),
                    "start": s_f,
                    "end": e_f,
                    "text": text_val,
                    "tier": tier,
                    "quality_key": quality_key,
                }
            )

        if len(candidates) <= max_segments:
            picked = list(candidates)
        else:
            picked = []
            for tier_id in range(5):
                need = max_segments - len(picked)
                if need <= 0:
                    break
                tier_pool = [c for c in candidates if c["tier"] == tier_id]
                if not tier_pool:
                    continue
                picked.extend(_pick_dispersed_from_pool(tier_pool, need))

        picked.sort(key=lambda item: (item["start"], item["segment_id"]))
        selected_by_speaker[speaker] = [
            {
                "segment_id": item["segment_id"],
                "start": item["start"],
                "end": item["end"],
                "text": item["text"],
            }
            for item in picked[:max_segments]
        ]

    return selected_by_speaker, valid_speakers


def _read_job_speaker_turns(record: dict[str, Any]) -> tuple[list[Any], set[str]]:
    """從任務 ``raw_asr.json`` 讀取全場有效說話區間（供防重疊乾淨片段擷取使用）。"""
    from pipeline.models import SpeakerTurn  # noqa: PLC0415
    from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

    resolved_raw_asr = _resolve_job_raw_asr_path(record)
    if resolved_raw_asr is None:
        return [], set()
    try:
        raw_data = read_raw_asr(resolved_raw_asr)
    except (RawAsrValidationError, Exception):
        return [], set()

    turns: list[SpeakerTurn] = []
    valid_speakers: set[str] = set()
    for seg in raw_data.segments:
        speaker = (seg.speaker or "").strip()
        if not speaker:
            continue
        s_f = float(seg.start)
        e_f = float(seg.end)
        if not (math.isfinite(s_f) and math.isfinite(e_f) and e_f > s_f):
            continue
        turns.append(SpeakerTurn(speaker=speaker, start=s_f, end=e_f))
        valid_speakers.add(speaker)
    return turns, valid_speakers


def _resolve_job_raw_asr_path(record: dict[str, Any]) -> Path | None:
    """從任務記錄解析可用的 ``raw_asr.json`` 路徑（含舊錄音／相對路徑回退）。

    解析順序：
    1. 若 DB 記錄的 ``raw_asr_path`` 指向現存檔案，直接回傳；
    2. 若為相對路徑且 ``transcript_path`` 存在，嘗試相對於 ``transcript_path.parent`` 解析；
    3. 舊版錄音任務（建單佔位符錯存為 ``<job_dir>/raw_asr.json``，實際轉錄輸出為
       ``<job_dir>/<audio_stem>_raw_asr.json``）時，於同目錄檢查對應的 ``*_raw_asr.json``
       或 ``audio_raw_asr.json``。
    """
    raw_asr_raw = record.get("raw_asr_path")
    if not isinstance(raw_asr_raw, str) or not raw_asr_raw.strip():
        return None
    raw_path = Path(raw_asr_raw)
    if raw_path.is_file():
        return raw_path

    if not raw_path.is_absolute():
        transcript_raw = record.get("transcript_path")
        if isinstance(transcript_raw, str) and transcript_raw.strip():
            rel_candidate = Path(transcript_raw).parent / raw_path
            if rel_candidate.is_file():
                return rel_candidate.resolve()

    if raw_path.name == "raw_asr.json":
        candidates: list[Path] = []
        audio_raw = record.get("audio_path")
        if isinstance(audio_raw, str) and audio_raw.strip():
            stem = Path(audio_raw).stem
            if stem:
                candidates.append(raw_path.parent / f"{stem}_raw_asr.json")
        candidates.append(raw_path.parent / "audio_raw_asr.json")
        for cand in candidates:
            if cand.is_file():
                return cand

    return None


def _resolve_job_files(record: dict[str, Any]) -> dict[str, Path]:
    """依任務記錄推導目前磁碟上存在的白名單產物路徑。

    路徑完全由資料庫中的 ``raw_asr_path`` 與 ``transcript_path`` 推導，
    絕不拼接任何來自 HTTP 請求的字串。
    """
    resolved: dict[str, Path] = {}

    raw_asr_path = _resolve_job_raw_asr_path(record)
    if raw_asr_path is not None:
        resolved["raw_asr"] = raw_asr_path

    transcript_raw = record.get("transcript_path")
    if transcript_raw:
        transcript_path = Path(transcript_raw)
        if transcript_path.is_file():
            resolved["transcript"] = transcript_path

        if transcript_path.name.endswith("_transcript.md"):
            stem = transcript_path.name[: -len("_transcript.md")]
        else:
            stem = transcript_path.stem
        base_dir = transcript_path.parent

        candidates = {
            "srt": base_dir / f"{stem}.srt",
            "ensemble_report": base_dir / f"{stem}_ensemble_report.md",
            "transcript_docx": base_dir / f"{stem}_transcript.docx",
            "ensemble_report_docx": base_dir / f"{stem}_ensemble_report.docx",
        }
        for kind, path in candidates.items():
            if path.is_file():
                resolved[kind] = path

        latest_summary = _find_latest_summary(base_dir, stem, "md")
        if latest_summary is not None:
            resolved["summary"] = latest_summary
            corresponding_docx = latest_summary.with_suffix(".docx")
            if corresponding_docx.is_file():
                resolved["summary_docx"] = corresponding_docx

        if "summary_docx" not in resolved:
            latest_summary_docx = _find_latest_summary(base_dir, stem, "docx")
            if latest_summary_docx is not None:
                resolved["summary_docx"] = latest_summary_docx

    return resolved


# CLI（meeting import-raw／transcribe）寫入的完成狀態；API 對外統一為 llm_done
_LEGACY_DONE_STATUSES = ("done", "partial")

_JOB_TIMESTAMP_FIELDS = (
    "created_at",
    "started_at",
    "finished_at",
    "reviewed_at",
    "stage_started_at",
    "summary_updated_at",
)


def _utc_iso(value: Any) -> Any:
    """將資料庫時間轉成帶時區的 ISO 8601。

    SQLite ``CURRENT_TIMESTAMP`` 存的是不帶時區的 UTC 字串（``YYYY-MM-DD HH:MM:SS``）；
    原樣回傳時瀏覽器會當成本地時間解析（台灣差 8 小時）。無時區者一律視為 UTC。
    """
    if value is None or value == "":
        return value
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _sanitize_job(record: dict[str, Any]) -> dict[str, Any]:
    """移除含會議內容的欄位並附加目前存在的可存取產物清單。

    同時解析 JSON 型別欄位（``warnings``、``result_summary``、``request_params``、``stage_progress``），
    並計算衍生欄位（``has_audio``）。
    不回傳 ``audio_path``（絕對路徑；使用 ``has_audio`` 代替）。
    """
    _PRIVATE_FIELDS = {
        "llm_corrected_text",
        "human_final_text",
        "llm_fusion_applied",
        "audio_path",   # 不暴露本機絕對路徑
    }
    sanitized = {k: v for k, v in record.items() if k not in _PRIVATE_FIELDS}
    if sanitized.get("job_status") in _LEGACY_DONE_STATUSES:
        sanitized["job_status"] = "llm_done"
    for ts_field in _JOB_TIMESTAMP_FIELDS:
        if ts_field in sanitized:
            sanitized[ts_field] = _utc_iso(sanitized[ts_field])
    sanitized["available_files"] = sorted(_resolve_job_files(record).keys())

    # has_audio：依 audio_path 是否指向存在的檔案
    audio_path_raw = record.get("audio_path")
    sanitized["has_audio"] = bool(
        audio_path_raw and Path(audio_path_raw).is_file()
    )

    # 確保 kind 有預設值（舊資料庫記錄可能缺少）
    if sanitized.get("kind") is None:
        sanitized["kind"] = "raw_asr"

    # llm_loading：整數 0/1 → bool
    sanitized["llm_loading"] = bool(sanitized.get("llm_loading", 0))

    # 將 DB 中儲存的 JSON 字串解析為 Python 物件
    for json_field in ("warnings", "result_summary", "request_params", "stage_progress"):
        raw = sanitized.get(json_field)
        if raw is None:
            if json_field == "warnings":
                sanitized[json_field] = []
            # 其餘 JSON 欄位保持 None
        elif isinstance(raw, str):
            try:
                sanitized[json_field] = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                sanitized[json_field] = [] if json_field == "warnings" else None
    req_params_obj = sanitized.get("request_params")
    sanitized["diarization_enabled"] = (
        not isinstance(req_params_obj, dict)
        or req_params_obj.get("diarization") != "none"
    )
    return sanitized


# ── serve CLI 入口（供 pipeline.cli 呼叫）────────────────────────────────


def _default_web_dist_dir() -> Path:
    """回傳套件旁的前端編譯產物目錄（``<repo>/web/dist``）。"""
    return Path(__file__).resolve().parent.parent / "web" / "dist"


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    glossary_url: str | None = None,
    jobs_db_url: str | None = None,
    config_path: Path | None = None,
    domain: str | None = None,
    jobs_base_dir: Path | None = None,
    cors_origins: list[str] | None = None,
    static_dir: Path | None = None,
) -> None:
    """以 uvicorn 啟動審閱 API 服務。

    Args:
        host:          監聽位址，預設 ``"127.0.0.1"``（loopback）。
        port:          監聽埠，預設 ``8765``。
        glossary_url:  詞庫 DB URL。
        jobs_db_url:   本機任務 DB URL。
        config_path:   設定檔路徑。
        domain:        詞庫領域標籤。
        jobs_base_dir: API 任務輸出根目錄。
        cors_origins:  額外允許跨來源存取的來源清單。
        static_dir:    選填前端靜態資源目錄。

    Raises:
        SystemExit: host 非 loopback 且未設定 SERVICE_API_KEY，或 static_dir 不存在時以 exit 2 拒絕。
    """
    import ipaddress  # noqa: PLC0415

    effective_static_dir: Path | None = static_dir
    if effective_static_dir is not None:
        static_path = Path(effective_static_dir)
        if not static_path.is_dir():
            print(
                f"錯誤：找不到靜態前端目錄：{static_path}",
                file=sys.stderr,
            )
            sys.exit(2)
    else:
        default_dist = _default_web_dist_dir()
        if (default_dist / "index.html").is_file():
            effective_static_dir = default_dist
        else:
            print(
                "提示：找不到 web/dist/index.html，僅啟動 API 服務；如需網頁介面，請先執行 cd web && npm run build",
                file=sys.stderr,
            )

    # ── 安全性：非 loopback 必須設定 SERVICE_API_KEY ─────────────────────
    _LOOPBACK_NETWORKS = (
        ipaddress.ip_network("127.0.0.0/8"),
        ipaddress.ip_network("::1/128"),
    )
    try:
        host_addr = ipaddress.ip_address(host)
        is_loopback = any(host_addr in net for net in _LOOPBACK_NETWORKS)
    except ValueError:
        is_loopback = (host in ("localhost", "::1"))

    if not is_loopback:
        api_key = os.environ.get("SERVICE_API_KEY", "").strip()
        if not api_key:
            print(
                f"錯誤：--host {host} 為非 loopback 位址，必須設定環境變數 SERVICE_API_KEY",
                file=sys.stderr,
            )
            sys.exit(2)
        print(
            f"警告：監聽非 loopback 位址 {host}，請確認已設定 SERVICE_API_KEY",
            file=sys.stderr,
        )

    try:
        import uvicorn  # noqa: PLC0415
    except ImportError as exc:
        print(
            "錯誤：uvicorn 未安裝，請執行 pip install meeting-pipeline[serve]",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc

    # ── 建立常駐 llama-server 管理員（meeting serve 模式）──────────────────────
    from pipeline.llm.llama_server_manager import LlamaServerManager  # noqa: PLC0415
    _llama_manager = LlamaServerManager()

    app = create_app(
        glossary_url=glossary_url,
        jobs_db_url=jobs_db_url,
        config_path=config_path,
        domain=domain,
        jobs_base_dir=jobs_base_dir,
        cors_origins=cors_origins,
        static_dir=effective_static_dir,
        llama_manager=_llama_manager,
    )
    uvicorn.run(app, host=host, port=port)
    _llama_manager.shutdown_all()
