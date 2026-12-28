"""``import-raw`` 服務層（Ticket 15）。

將 ``_run_import_raw`` 的核心業務邏輯抽出為獨立服務函式，
供 CLI（``meeting import-raw``）與 HTTP API（``POST /api/v1/jobs``）共用。

CLI 路徑：
    1. argparse 解析與驗證 → parser.error（exit 2）
    2. 建立 ``ImportRawRequest``
    3. 呼叫 ``run_import_raw(request)``
    4. 轉換結果為結束碼並輸出

HTTP 路徑：
    1. FastAPI 表單解析與驗證 → HTTP 400
    2. 建立 ``ImportRawRequest``
    3. 在 threadpool 中呼叫 ``run_import_raw(request)``
    4. 以 ``ImportRawResult`` 組成 JSON 回應
"""

from __future__ import annotations

import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken
    from pipeline.llm.retry import AttemptProgress


# ── 常數與共用失敗收斂 ────────────────────────────────────────────────────

EXIT_CODE_ALL_SEGMENTS_FAILED = 3
ALL_SEGMENTS_FAILED_MESSAGE = "所有 Segment 均無可用文字，無法產生輸出（結束碼 3）"


def mark_job_failed_quietly(
    job_repo: Any,
    job_id: str | None,
    error_message: str,
    warnings: list[str] | None = None,
) -> None:
    """靜默將任務標為 failed，不讓收尾寫入失敗掩蓋原始結果或例外。"""
    if job_repo is None or job_id is None:
        return
    try:
        job_repo.update_job_finished(
            job_id,
            "failed",
            warnings=warnings,
            error_message=error_message,
        )
    except Exception:
        pass


# ── 請求／結果資料結構 ────────────────────────────────────────────────────


@dataclass
class ImportRawRequest:
    """``import-raw`` 服務請求參數。"""

    raw_asr_path: Path
    output_dir: Path
    timing_engine: str = "cohere"
    speakers: str | None = None
    language: str | None = None
    no_summary: bool = True
    effective_summary_llm: str | None = None
    effective_correction_llm: str | None = None
    no_correction: bool = False
    domain: str = "資安"
    glossary_url: str | None = None
    jobs_db_url: str | None = None
    created_by: str = "system"
    privacy: str = "allow-cloud"
    agy_model: str | None = None
    docx: bool = False
    json_output: bool = False
    # HTTP API 用：預先產生 job_id（None 時由服務層自行產生）
    job_id: str | None = None
    # HTTP 非同步路徑：job 已由 API 預先建立，服務層只需開啟 repo 而不再呼叫 create_job
    skip_job_creation: bool = False
    # Provider 解析來源：呼叫端已載入的具名設定檔（None 時才退回預設路徑的設定檔），
    # 以及 meeting serve 的常駐 llama-server 管理員（None → CLI 單次模式）
    profiles: Any = None
    summary_options: dict | None = None
    llama_manager: Any = None


@dataclass
class ImportRawResult:
    """``import-raw`` 服務結果。"""

    job_id: str | None
    outputs: dict[str, str | None]
    engines: dict[str, Any]
    segments: dict[str, Any]
    timing: dict[str, int]
    fusion: dict[str, Any]
    summary: str
    warnings: list[str]
    exit_code: int  # 0=成功, 1=部分失敗, 3=全部失敗
    summary_error: str | None = None
    summary_attempts: int = 0


# ── 服務例外 ──────────────────────────────────────────────────────────────


class ImportRawError(Exception):
    """驗證失敗，不應建立輸出目錄（對應 exit 2）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# ── 服務函式 ──────────────────────────────────────────────────────────────


def _pick_segment_text(seg: Any, timing_engine: str) -> tuple[str | None, str | None]:
    """選取 Segment 的最佳文字。"""
    results = seg.results
    te_result = results.get(timing_engine)
    if te_result and te_result.text:
        return te_result.text, timing_engine
    for engine_name, result in results.items():
        if result.text:
            return result.text, engine_name
    return None, None


def project_and_export_cues(
    raw_asr: Any,
    timing_engine: str,
    fused_texts: dict[int, str],
    *,
    display_names: dict[str, str] | None = None,
    srt_path: Path,
    transcript_path: Path,
    job_id: str | None = None,
    include_speakers: bool | None = None,
    before_export: "Callable[[list[Any]], None] | None" = None,
) -> tuple[list[Any], list[Any]]:
    """將融合或定稿文字投影到 raw_asr 時間軸、切分字幕並匯出 SRT 與逐字稿 Markdown。

    供 ``run_import_raw`` 與審閱 API 定稿後重新匯出共用，確保兩條路徑產出完全一致。
    """
    from pipeline.aligner import chunk_subtitles
    from pipeline.exporters import export_srt, export_transcript_md
    from pipeline.timing import project_raw_asr_with_report

    aligned_words, timing_reports = project_raw_asr_with_report(
        raw_asr, timing_engine, fused_texts
    )
    cues = chunk_subtitles(aligned_words)
    if before_export is not None:
        before_export(cues)
    effective_include_speakers = (
        getattr(raw_asr, "diarization_backend", None) != "none"
        if include_speakers is None
        else include_speakers
    )
    export_srt(cues, srt_path, display_names, include_speakers=effective_include_speakers)
    export_transcript_md(
        cues,
        transcript_path,
        display_names,
        job_id=job_id,
        include_speakers=effective_include_speakers,
    )
    return cues, timing_reports


def run_import_raw(
    request: ImportRawRequest,
    progress: "Callable[[str, int | None, int | None], None] | None" = None,
    cancel_token: "CancelToken | None" = None,
    on_correction_attempt: "Callable[[AttemptProgress], None] | None" = None,
    on_summary_attempt: "Callable[[AttemptProgress], None] | None" = None,
    before_summary_commit: "Callable[[], bool | None] | None" = None,
) -> ImportRawResult:
    """執行 import-raw 核心業務邏輯，回傳 ImportRawResult。

    CLI 與 HTTP 共用同一實作，確保輸出位元組相容。

    Args:
        request: 服務請求參數。

    Returns:
        ImportRawResult — 包含輸出路徑、統計與結束碼。

    Raises:
        ImportRawError: 在建立輸出目錄前的驗證失敗（對應 exit 2）。
    """
    from pipeline.cancellation import CancelledError
    from pipeline.outputs import allocate_output_set
    from pipeline.raw_asr import RawAsrValidationError, read_raw_asr
    from pipeline.speakers import parse_display_names, unknown_labels

    warnings: list[str] = []

    def _check_cancel() -> None:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

    def _log(msg: str) -> None:
        if not request.json_output:
            print(msg, file=sys.stderr, flush=True)

    def _report(stage: str, done: "int | None" = None, total: "int | None" = None) -> None:
        if progress is not None:
            try:
                progress(stage, done, total)
            except Exception:  # noqa: BLE001
                pass

    # ── 驗證輸入 ──────────────────────────────────────────────────────────
    if not request.raw_asr_path.is_file():
        raise ImportRawError(f"找不到 raw_asr.json：{request.raw_asr_path}")

    try:
        display_names = parse_display_names(request.speakers)
    except ValueError as exc:
        raise ImportRawError(str(exc)) from exc

    # ── 讀取 RawAsr ───────────────────────────────────────────────────────
    try:
        raw_asr = read_raw_asr(request.raw_asr_path)
    except RawAsrValidationError as exc:
        raise ImportRawError(f"raw_asr.json schema 驗證失敗：{exc}") from exc
    except Exception as exc:
        raise ImportRawError(f"raw_asr.json 讀取失敗：{exc}") from exc

    # ── 語言 ──────────────────────────────────────────────────────────────
    language = request.language or raw_asr.language

    # ── 收集各 engine 統計 ────────────────────────────────────────────────
    engine_stats: dict[str, dict[str, int]] = {}
    for seg in raw_asr.segments:
        for engine_name, result in seg.results.items():
            if engine_name not in engine_stats:
                engine_stats[engine_name] = {"segments_ok": 0, "segments_failed": 0}
            if result.error:
                engine_stats[engine_name]["segments_failed"] += 1
            else:
                engine_stats[engine_name]["segments_ok"] += 1

    # ── 開啟 Repository ───────────────────────────────────────────────────
    glossary_repo = None
    if request.glossary_url:
        try:
            from pipeline.glossary.repo import open_glossary_repo
            glossary_repo = open_glossary_repo(request.glossary_url)
        except Exception as exc:
            w = f"警告：詞庫 Repository 開啟失敗（{request.glossary_url}）：{exc}，降級為無詞庫模式"
            warnings.append(w)
            _log(w)
            glossary_repo = None

    job_repo = None
    job_id: str = request.job_id or str(uuid.uuid4())
    created_job = False
    effective_jobs_url = request.jobs_db_url
    if effective_jobs_url is None:
        _default_jobs = Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
        try:
            _default_jobs.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        effective_jobs_url = f"sqlite:///{_default_jobs}"
    try:
        from pipeline.glossary.repo import open_job_repo
        job_repo = open_job_repo(effective_jobs_url)
        if not request.skip_job_creation:
            job_repo.create_job(
                job_id,
                audio_uri=raw_asr.recording,
                domain_tag=request.domain,
                raw_asr_path=str(request.raw_asr_path.resolve()),
            )
            created_job = True
    except Exception as exc:
        w = f"警告：任務 Repository 開啟失敗：{exc}，跳過任務持久化"
        warnings.append(w)
        _log(w)
        job_repo = None

    job_finalized = False
    outputs = None
    try:
        _check_cancel()
        # ── 規則式別名替換 ────────────────────────────────────────────────────
        rule_replaced_texts: dict[int, str] = {}
        if glossary_repo is not None and language == "zh":
            from pipeline.glossary.replace import apply_verified_aliases
            for seg in raw_asr.segments:
                text, _ = _pick_segment_text(seg, request.timing_engine)
                if text:
                    replaced_text, _ = apply_verified_aliases(
                        text, glossary_repo, domain_tag=request.domain, language=language
                    )
                    rule_replaced_texts[seg.segment_id] = replaced_text

        # ── 決定融合文字 ──────────────────────────────────────────────────────
        fusion_result = None
        fused_texts: dict[int, str] = {}
        segment_sources: list[dict[str, Any]] = []
        segments_skipped = 0

        can_do_fusion = (
            request.effective_correction_llm is not None
            and not request.no_correction
        )

        if can_do_fusion:
            try:
                from pipeline.fusion import FusionConfig, fuse_raw_asr
                from pipeline.llm.registry import parse_provider
                correction_provider = parse_provider(  # type: ignore[arg-type]
                    request.effective_correction_llm,
                    purpose="correction",
                    profiles=request.profiles,
                    llama_manager=request.llama_manager,
                )
                fusion_config = FusionConfig(timing_engine=request.timing_engine)
                if not request.json_output:
                    _log("[1/4] LLM 融合校正…")
                _report("correcting", 0, len(raw_asr.segments))
                fusion_result = fuse_raw_asr(
                    raw_asr=raw_asr,
                    provider=correction_provider,
                    glossary_repo=glossary_repo,
                    job_repo=job_repo,
                    job_id=job_id,
                    domain_tag=request.domain,
                    language=language,
                    config=fusion_config,
                    created_by=request.created_by,
                    progress=progress,
                    cancel_token=cancel_token,
                    on_attempt=on_correction_attempt,
                )
                fusion_warnings = getattr(fusion_result, "warnings", None)
                if isinstance(fusion_warnings, (list, tuple)):
                    for w in fusion_warnings:
                        warnings.append(w)
                        _log(w)
                fused_texts = fusion_result.fused_texts()
                fused_seg_ids = set(fused_texts)
                for seg in raw_asr.segments:
                    if seg.segment_id in fused_seg_ids:
                        seg_result = next(
                            (r for r in fusion_result.segment_results if r.segment_id == seg.segment_id),
                            None,
                        )
                        method = seg_result.method if seg_result else "llm"
                        segment_sources.append(
                            {"segment_id": seg.segment_id, "engine": "fusion", "method": method, "skipped": False}
                        )
                    else:
                        segments_skipped += 1
                        segment_sources.append(
                            {"segment_id": seg.segment_id, "engine": None, "skipped": True}
                        )
            except (CancelledError, KeyboardInterrupt):
                raise
            except Exception as exc:
                w = f"警告：LLM 融合校正失敗：{exc}，降級為規則式替換"
                warnings.append(w)
                _log(w)
                fusion_result = None
                for seg in raw_asr.segments:
                    text_v = rule_replaced_texts.get(seg.segment_id)
                    if text_v is None:
                        text_v, source_engine = _pick_segment_text(seg, request.timing_engine)
                        if text_v is None:
                            segments_skipped += 1
                            segment_sources.append(
                                {"segment_id": seg.segment_id, "engine": None, "skipped": True}
                            )
                            continue
                        source_engine_name = source_engine
                    else:
                        source_engine_name = "rule_replace"
                    fused_texts[seg.segment_id] = text_v
                    segment_sources.append(
                        {"segment_id": seg.segment_id, "engine": source_engine_name, "skipped": False}
                    )
        else:
            for seg in raw_asr.segments:
                text_v = rule_replaced_texts.get(seg.segment_id)
                if text_v is None:
                    text_v, source_engine = _pick_segment_text(seg, request.timing_engine)
                    if text_v is None:
                        segments_skipped += 1
                        segment_sources.append(
                            {"segment_id": seg.segment_id, "engine": None, "skipped": True}
                        )
                        continue
                    source_engine_name = source_engine
                else:
                    source_engine_name = "rule_replace"
                fused_texts[seg.segment_id] = text_v
                segment_sources.append(
                    {"segment_id": seg.segment_id, "engine": source_engine_name, "skipped": False}
                )

        _check_cancel()
        total_segments = len(raw_asr.segments)
        segments_used = total_segments - segments_skipped

        # ── 全部 Segment 失敗 → exit 3 ───────────────────────────────────────
        if segments_used == 0:
            msg = ALL_SEGMENTS_FAILED_MESSAGE
            all_warnings = warnings + [msg]
            if created_job:
                mark_job_failed_quietly(job_repo, job_id, msg, all_warnings)
            job_finalized = True
            return ImportRawResult(
                job_id=job_id,
                outputs={"srt": None, "transcript": None, "ensemble_report": None, "summary": None},
                engines=engine_stats,
                segments={"used": 0, "skipped": segments_skipped, "per_segment": segment_sources},
                timing={"aligned": 0, "proportional": 0},
                fusion={"enabled": can_do_fusion, "fallbacks": 0},
                summary="skipped",
                warnings=all_warnings,
                exit_code=EXIT_CODE_ALL_SEGMENTS_FAILED,
            )

        # ── 建立輸出目錄 ──────────────────────────────────────────────────────
        request.output_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(raw_asr.recording).stem
        outputs = allocate_output_set(request.output_dir, stem)

        # ── 軌道 A 自動回寫 ───────────────────────────────────────────────────
        track_a_report = None
        if fusion_result is not None and glossary_repo is not None:
            try:
                from pipeline.glossary.writeback import apply_track_a
                track_a_report = apply_track_a(
                    fusion_result=fusion_result,
                    glossary_repo=glossary_repo,
                    domain_tag=request.domain,
                    language=language,
                    created_by=request.created_by,
                )
            except Exception as exc:
                w = f"警告：軌道 A 回寫失敗：{exc}"
                warnings.append(w)
                _log(w)

        # ── 計時投影與字幕分塊 & 匯出 ─────────────────────────────────────────
        _check_cancel()
        if not request.json_output:
            step = "2" if can_do_fusion else "1"
            total = "4" if can_do_fusion else "3"
            _log(f"[{step}/{total}] 計時投影…")

        def _before_export(cues: list[Any]) -> None:
            if display_names:
                for label in unknown_labels(display_names, {cue.speaker for cue in cues}):
                    w = f"警告：--speakers 指定的 {label} 不存在於本次錄音的說話者標籤中，已忽略"
                    warnings.append(w)
                    _log(w)

            next_step = 3 if can_do_fusion else 2
            total_steps = 4 if can_do_fusion else 3
            if not request.json_output:
                _log(f"[{next_step}/{total_steps}] 匯出字幕、逐字稿與引擎比對報告…")
            _report("exporting")

        _cues, timing_reports = project_and_export_cues(
            raw_asr,
            request.timing_engine,
            fused_texts,
            display_names=display_names,
            srt_path=outputs.srt,
            transcript_path=outputs.transcript,
            job_id=job_id,
            before_export=_before_export,
        )

        timing_counts: dict[str, int] = {"aligned": 0, "proportional": 0}
        for tr in timing_reports:
            timing_counts[tr.method] = timing_counts.get(tr.method, 0) + 1

        timing_by_seg = {tr.segment_id: tr.method for tr in timing_reports}
        for entry in segment_sources:
            if not entry.get("skipped"):
                entry["timing_method"] = timing_by_seg.get(entry["segment_id"], "unknown")

        if not request.json_output:
            _log(f"已輸出 {outputs.srt}")
            _log(f"已輸出 {outputs.transcript}")

        if job_repo is not None:
            try:
                job_repo.update_transcript_path(job_id, str(outputs.transcript.resolve()))
                job_repo.update_llm_corrected_text(
                    job_id,
                    {str(k): v for k, v in fused_texts.items()},
                    fusion_applied=fusion_result is not None,
                )
            except Exception:
                pass

        # ── 引擎比對報告 ──────────────────────────────────────────────────────
        from pipeline.ensemble_report import build_ensemble_report
        report_md = build_ensemble_report(raw_asr, fusion_result, track_a_report)
        outputs.ensemble_report.write_text(report_md, encoding="utf-8")
        if not request.json_output:
            _log(f"已輸出 {outputs.ensemble_report}")

        # ── docx 轉換 ─────────────────────────────────────────────────────────
        if request.docx:
            _convert_to_docx(outputs.transcript, json_output=request.json_output, log_fn=_log, warnings=warnings)
            _convert_to_docx(outputs.ensemble_report, json_output=request.json_output, log_fn=_log, warnings=warnings)

        _check_cancel()

        # ── 總結 ──────────────────────────────────────────────────────────────
        import pipeline.summarizer as _summarizer_mod
        from pipeline.summarizer import SummaryResult, run_meeting_summary

        summary_status: str
        summary_error: str | None = None
        summary_attempts = 0
        summary_path_out: Path | None = None

        if request.no_summary:
            summary_status = "skipped"
        elif request.privacy == "local-only" and not request.effective_summary_llm:
            w = "注意：--local-only 模式下未設定本機 Provider，跳過總結（已保留字幕與逐字稿）"
            warnings.append(w)
            _log(w)
            summary_status = "skipped"
        else:
            last_step = 4 if can_do_fusion else 3
            total_steps = 4 if can_do_fusion else 3
            if not request.json_output:
                _log(f"[{last_step}/{total_steps}] 會議總結…")
            _report("summarizing")
            summary_path_out = outputs.summary
            use_legacy_summary = (
                _summarizer_mod.generate_meeting_summary
                is not _summarizer_mod._DEFAULT_GENERATE_MEETING_SUMMARY
            )
            try:
                if request.effective_summary_llm:
                    from pipeline.llm.registry import parse_provider
                    provider = parse_provider(
                        request.effective_summary_llm,
                        purpose="summary",
                        profiles=request.profiles,
                        llama_manager=request.llama_manager,
                        **({"summary_options": request.summary_options} if request.summary_options else {}),
                    )
                    if use_legacy_summary:
                        ok = _summarizer_mod.generate_meeting_summary(
                            outputs.transcript, summary_path_out, provider=provider
                        )
                        if (
                            (before_summary_commit is not None and before_summary_commit() is False)
                            or (cancel_token is not None and cancel_token.is_cancelled)
                        ):
                            summary_path_out.unlink(missing_ok=True)
                            summary_res = SummaryResult(
                                ok=False,
                                cancelled=True,
                                error="使用者已手動停止處理",
                            )
                        elif ok:
                            summary_res = SummaryResult(ok=True, attempts=1)
                        else:
                            summary_res = SummaryResult(
                                ok=False,
                                cancelled=False,
                                error="產生會議總結失敗，請確認模型設定與服務連線後重試",
                                attempts=1,
                            )
                    else:
                        summary_res = run_meeting_summary(
                            outputs.transcript,
                            summary_path_out,
                            provider=provider,
                            cancel_token=cancel_token,
                            on_attempt=on_summary_attempt,
                            before_commit=before_summary_commit,
                        )
                else:
                    if use_legacy_summary:
                        ok = _summarizer_mod.generate_meeting_summary(
                            outputs.transcript,
                            summary_path_out,
                            agy_model=request.agy_model,
                        )
                        if (
                            (before_summary_commit is not None and before_summary_commit() is False)
                            or (cancel_token is not None and cancel_token.is_cancelled)
                        ):
                            summary_path_out.unlink(missing_ok=True)
                            summary_res = SummaryResult(
                                ok=False,
                                cancelled=True,
                                error="使用者已手動停止處理",
                            )
                        elif ok:
                            summary_res = SummaryResult(ok=True, attempts=1)
                        else:
                            summary_res = SummaryResult(
                                ok=False,
                                cancelled=False,
                                error="產生會議總結失敗，請確認模型設定與服務連線後重試",
                                attempts=1,
                            )
                    else:
                        summary_res = run_meeting_summary(
                            outputs.transcript,
                            summary_path_out,
                            agy_model=request.agy_model,
                            cancel_token=cancel_token,
                            on_attempt=on_summary_attempt,
                            before_commit=before_summary_commit,
                        )
            except CancelledError as exc:
                summary_res = SummaryResult(
                    ok=False,
                    cancelled=True,
                    error=str(exc) or "使用者已手動停止處理",
                )

            summary_attempts = summary_res.attempts
            if summary_res.cancelled:
                outputs.summary.with_name(outputs.summary.name + ".tmp").unlink(missing_ok=True)
                summary_status = "cancelled"
                summary_error = summary_res.error or "使用者已手動停止處理"
                summary_path_out = None
                if job_repo is not None:
                    try:
                        job_repo.update_summary_status(job_id, "cancelled", summary_error)
                    except Exception:
                        pass
            elif summary_res.ok:
                summary_status = "ok"
                summary_error = None
                if job_repo is not None:
                    try:
                        job_repo.update_summary_status(job_id, None, None)
                    except Exception:
                        pass
                if not request.json_output:
                    _log(f"已輸出 {summary_path_out}")
                if request.docx:
                    _convert_to_docx(summary_path_out, json_output=request.json_output, log_fn=_log, warnings=warnings)
            else:
                summary_status = "failed"
                summary_error = summary_res.error or "產生會議總結失敗，請確認模型設定與服務連線後重試"
                summary_path_out = None
                if job_repo is not None:
                    try:
                        job_repo.update_summary_status(job_id, "failed", summary_error)
                    except Exception:
                        pass

        # ── 更新任務狀態 ──────────────────────────────────────────────────────
        if job_repo is not None:
            try:
                final_status = "done" if summary_status in ("ok", "skipped") else "partial"
                job_repo.update_job_status(job_id, final_status)
            except Exception:
                pass
        job_finalized = True
    except (CancelledError, KeyboardInterrupt):
        if cancel_token is not None:
            cancel_token.cancel()
        if outputs is not None:
            outputs.summary.with_name(outputs.summary.name + ".tmp").unlink(missing_ok=True)
        if not job_finalized and created_job and job_repo is not None:
            try:
                job_repo.update_job_status(job_id, "cancelled")
            except Exception:
                pass
        job_finalized = True
        raise
    except Exception as exc:
        if not job_finalized and created_job:
            mark_job_failed_quietly(job_repo, job_id, str(exc) or type(exc).__name__, warnings)
        raise
    finally:
        _cleanup(glossary_repo, job_repo)

    # ── 決定結束碼 ────────────────────────────────────────────────────────
    any_engine_failed = any(s["segments_failed"] > 0 for s in engine_stats.values())
    fusion_had_fallbacks = fusion_result is not None and fusion_result.stats.fallbacks > 0
    if (
        summary_status in ("failed", "cancelled")
        or any_engine_failed
        or segments_skipped > 0
        or fusion_had_fallbacks
    ):
        exit_code = 1
    else:
        exit_code = 0

    return ImportRawResult(
        job_id=job_id,
        outputs={
            "srt": str(outputs.srt),
            "transcript": str(outputs.transcript),
            "ensemble_report": str(outputs.ensemble_report),
            "summary": str(summary_path_out) if summary_status == "ok" else None,
        },
        engines={
            name: {"status": "ok" if s["segments_failed"] == 0 else "partial", **s}
            for name, s in engine_stats.items()
        },
        segments={
            "used": segments_used,
            "skipped": segments_skipped,
            "per_segment": segment_sources,
        },
        timing=timing_counts,
        fusion={
            "enabled": can_do_fusion,
            "fallbacks": fusion_result.stats.fallbacks if fusion_result else 0,
        },
        summary=summary_status,
        warnings=warnings,
        exit_code=exit_code,
        summary_error=summary_error,
        summary_attempts=summary_attempts,
    )


def _cleanup(glossary_repo: Any, job_repo: Any) -> None:
    """關閉 Repository 連線（靜默忽略錯誤）。"""
    for repo in (glossary_repo, job_repo):
        if repo is not None:
            try:
                repo.close()
            except Exception:
                pass


def _convert_to_docx(
    md_path: Path, *, json_output: bool, log_fn: Any, warnings: list[str]
) -> bool:
    """以 pypandoc_binary 將 Markdown 轉換為 .docx。"""
    docx_path = md_path.with_suffix(".docx")

    def _warn(msg: str) -> None:
        warnings.append(msg)
        if not json_output:
            log_fn(msg)

    try:
        import pypandoc  # type: ignore[import-untyped]
    except ImportError:
        _warn(f"警告：pypandoc_binary 未安裝，跳過 {md_path.name} → docx 轉換（pip install meeting-pipeline[docx]）")
        return False
    try:
        pypandoc.convert_file(str(md_path), "docx", outputfile=str(docx_path))
        if not json_output:
            log_fn(f"已輸出 {docx_path}")
        return True
    except Exception as exc:
        _warn(f"警告：{md_path.name} → docx 轉換失敗：{exc}")
        return False
