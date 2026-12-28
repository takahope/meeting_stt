"""``meeting`` 傘型 CLI：統一入口，分派至各子指令。

子指令：
  import-raw <raw_asr.json>  從 Colab 帶回的 raw_asr.json 產生字幕、逐字稿與引擎比對報告
  summarize <transcript.md>  根據既有逐字稿產生會議總結（等同舊 --summarize-only）
  transcribe <錄音>           多引擎轉錄（呼叫既有 mlx-whisper + pyannote 流程）
  glossary ...               詞庫管理（委派給 pipeline.glossary.cli）

結束碼：
  0  成功
  1  部分失敗（總結失敗、或部分 Segment 失敗、或融合批次退回）但輸出已寫入
  2  參數 / 設定 / 隱私錯誤（在建立輸出目錄前拒絕）
  3  所有 Engine 均失敗，無任何 Segment 可用（不寫入輸出目錄）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

# 模組級匯入，允許測試 patch（pipeline.cli.generate_meeting_summary）
from pipeline.cancellation import CancelledError, CancelToken, sigint_cancel_scope
from pipeline.summarizer import generate_meeting_summary, run_cli_summary

_DEFAULT_GENERATE_MEETING_SUMMARY = generate_meeting_summary

# ── 共用 LLM/隱私參數解析 ──────────────────────────────────────────────────────


def add_llm_args(parser: argparse.ArgumentParser) -> None:
    """把 --llm / --summary-llm / --correction-llm / --local-only / --config 加到 parser。"""
    parser.add_argument(
        "--config",
        type=Path,
        metavar="TOML",
        help="設定檔路徑（預設依序讀 ./meeting_stt.toml 或 ~/.config/meeting-stt/config.toml）",
    )
    parser.add_argument(
        "--llm",
        metavar="SPEC",
        help="LLM Provider 規格（例如 agy、claude、local:/path.gguf）",
    )
    parser.add_argument("--summary-sampling", type=json.loads, metavar="JSON",
                        help="自訂四項取樣參數，傳入 {} 恢復預設")
    parser.add_argument("--summary-method", choices=("standard", "checked"), help="整理方法")
    parser.add_argument("--low-temperature", action=argparse.BooleanOptionalAction, help="低溫取樣")
    parser.add_argument(
        "--summary-llm",
        metavar="SPEC",
        help="總結專用 Provider（覆寫 --llm）",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="隱私模式：拒絕所有 cloud Provider（校正與總結均適用）",
    )
    parser.add_argument(
        "--agy-model",
        metavar="MODEL",
        help="agy 模型名稱（向後相容，等同 --summary-llm agy:<MODEL>）",
    )


def resolve_llm_args(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> tuple[str | None, bool]:
    """
    解析 LLM 相關旗標，回傳 (effective_summary_llm, summary_llm_explicit)。

    同時驗證 Provider 規格合法性與隱私限制；不符則呼叫 parser.error（exit 2）。
    """
    from pipeline.config import load_config
    from pipeline.llm.registry import parse_provider

    try:
        config = load_config(getattr(args, "config", None))
    except ValueError as exc:
        parser.error(str(exc))

    # privacy
    args.privacy = "local-only" if args.local_only else (config.privacy or "allow-cloud")

    # 決定有效 summary_llm
    summary_llm_explicit = False
    effective_summary_llm: str | None = None

    _pipeline_cfg = getattr(config, "pipeline", None)

    if args.summary_llm is not None:
        effective_summary_llm = args.summary_llm
        summary_llm_explicit = True
    elif args.llm is not None:
        effective_summary_llm = args.llm
        summary_llm_explicit = True
    elif _pipeline_cfg is not None and _pipeline_cfg.summary_llm is not None:
        effective_summary_llm = _pipeline_cfg.summary_llm
        summary_llm_explicit = True
    elif config.summary_llm is not None:
        effective_summary_llm = config.summary_llm
        summary_llm_explicit = True
    elif config.llm is not None:
        effective_summary_llm = config.llm
        summary_llm_explicit = True

    # agy_model 向後相容（只在未明確指定 provider 時）
    if not summary_llm_explicit and not hasattr(args, "agy_model"):
        args.agy_model = getattr(config, "agy_model", None)
    elif not summary_llm_explicit:
        if getattr(args, "agy_model", None) is None:
            args.agy_model = getattr(config, "agy_model", None)

    from pipeline.summary_method import resolve_options
    override = dict(sampling=getattr(args, "summary_sampling", None),
                    method=getattr(args, "summary_method", None), low_temperature=getattr(args, "low_temperature", None))
    try:
        args.summary_options = resolve_options(config, args.summary_llm or args.llm,
                                               {k: v for k, v in override.items() if v is not None})
    except ValueError as exc:
        parser.error(str(exc))
    # 驗證 Provider 規格 & 隱私限制
    to_check: list[tuple[str, str]] = []
    if summary_llm_explicit and effective_summary_llm:
        to_check.append(("--summary-llm / --llm", effective_summary_llm))

    elif args.summary_options and not getattr(args, "no_summary", False):
        to_check.append(("--summary-method", "agy"))
    for flag_name, spec in to_check:
        try:
            if args.summary_options and not getattr(args, "no_summary", False):
                p = parse_provider(spec, profiles=config.providers, purpose="summary", summary_options=args.summary_options)
            else:
                p = parse_provider(spec, profiles=config.providers)
        except ValueError as exc:
            parser.error(str(exc))
        if args.privacy == "local-only" and p.locality == "cloud":
            parser.error(
                f"--local-only 模式下不能使用雲端 Provider（{flag_name}={spec}）；"
                f"請改用 local: 或 openai-compat:http://localhost:... 等本機 Provider"
            )

    return effective_summary_llm, summary_llm_explicit


def resolve_correction_llm_args(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    config: Any,
) -> str | None:
    """解析校正 LLM 旗標，回傳 effective_correction_llm 或 None。

    隱私限制：``--local-only`` 時若指定 cloud Provider 以 exit 2 拒絕，
    在輸出目錄建立前呼叫。
    ``args.privacy`` 必須已由 ``resolve_llm_args`` 設好。
    """
    from pipeline.llm.registry import parse_provider

    # 優先序：--correction-llm > --llm > [pipeline].correction_llm > 頂層 correction_llm > 頂層 llm > None
    spec: str | None = None
    if getattr(args, "correction_llm", None) is not None:
        spec = args.correction_llm
    elif getattr(args, "llm", None) is not None:
        spec = args.llm
    else:
        _pipeline_cfg = getattr(config, "pipeline", None)
        pipeline_clm = getattr(_pipeline_cfg, "correction_llm", None) if _pipeline_cfg else None
        if pipeline_clm is not None:
            spec = pipeline_clm
        elif config.correction_llm is not None:
            spec = config.correction_llm
        elif config.llm is not None:
            spec = config.llm

    if spec is None:
        return None

    try:
        p = parse_provider(spec, purpose="correction", profiles=getattr(config, "providers", {}))
    except ValueError as exc:
        parser.error(str(exc))

    privacy = getattr(args, "privacy", "allow-cloud")
    if privacy == "local-only" and p.locality == "cloud":
        parser.error(
            f"--local-only 模式下不能使用雲端 Provider（--correction-llm={spec}）；"
            f"請改用 local: 或 openai-compat:http://localhost:... 等本機 Provider"
        )

    return spec


# ── import-raw 子指令 ──────────────────────────────────────────────────────────


def _build_import_raw_parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    p = sub.add_parser(
        "import-raw",
        help="從 raw_asr.json 產生字幕、逐字稿與引擎比對報告（含 LLM 融合校正）",
        description=(
            "讀取 Colab 轉錄結果（raw_asr.json），執行已驗證別名規則式替換，"
            "再透過 LLM 融合校正（若設定 Provider），套用計時投影後輸出 .srt、"
            "_transcript.md、_ensemble_report.md，並可選地產生 _summary.md。\n\n"
            "票號 13：此版本加入 LLM 融合（--correction-llm）與軌道 A 自動回寫。"
        ),
    )
    p.add_argument("raw_asr_path", type=Path, metavar="raw_asr.json", help="raw_asr.json 路徑")
    p.add_argument("--output-dir", type=Path, help="輸出目錄（預設：raw_asr.json 所在目錄）")
    p.add_argument(
        "--timing-engine",
        metavar="ENGINE",
        help="Timing Engine 名稱（預設：設定檔 timing_engine，再退到 cohere）",
    )
    p.add_argument("--speakers", help='顯示名稱，例如 "SPEAKER_00=王經理,SPEAKER_01=李工程師"')
    p.add_argument("-l", "--language", help="語言覆寫（預設：raw_asr.json 中的語言）")
    p.add_argument("--no-summary", action="store_const", const=True, default=None, help="不產生 _summary.md")
    p.add_argument("--json", action="store_true", dest="json_output", help="stdout 只輸出一個 JSON 物件；進度訊息至 stderr")
    # 票號 13：LLM 融合相關旗標
    p.add_argument(
        "--correction-llm",
        metavar="SPEC",
        help="校正專用 Provider（例如 local:/path.gguf、agy；覆寫 --llm）",
    )
    p.add_argument(
        "--glossary-url",
        metavar="URL",
        help="詞庫 Repository URL（sqlite:///path 或 postgresql://...；預設讀設定檔）",
    )
    p.add_argument(
        "--jobs-db",
        metavar="PATH",
        help="本機任務 SQLite 路徑（格式：sqlite:///path；預設讀設定檔，再退到 ~/.local/share/meeting-stt/jobs.db）",
    )
    p.add_argument(
        "--domain",
        metavar="TAG",
        help="詞庫領域標籤（預設：設定檔 domain，再退到 資安）",
    )
    p.add_argument(
        "--no-correction",
        action="store_const",
        const=True,
        default=None,
        help="跳過 LLM 融合校正（僅做規則式別名替換）",
    )
    p.add_argument(
        "--docx",
        action="store_const",
        const=True,
        default=None,
        help="將各 Markdown 輸出（逐字稿、總結、引擎比對報告）各轉換一份 .docx",
    )
    add_llm_args(p)
    return p


def _pick_segment_text(seg: Any, timing_engine: str) -> tuple[str | None, str | None]:
    """選取 Segment 的最佳文字。

    回傳 (text, source_engine) 或 (None, None)。
    優先序：Timing Engine → Ensemble 第一個有文字的 Engine → None。
    """
    results = seg.results

    # 1. Timing Engine
    te_result = results.get(timing_engine)
    if te_result and te_result.text:
        return te_result.text, timing_engine

    # 2. 第一個有文字的 Engine（ensemble 順序依 dict 插入序）
    for engine_name, result in results.items():
        if result.text:
            return result.text, engine_name

    return None, None


def _convert_to_docx(
    md_path: Path, *, json_output: bool, log_fn: Any, warnings: list[str]
) -> bool:
    """以 pypandoc_binary 將 Markdown 轉換為 .docx。

    若 pypandoc_binary 未安裝或轉換失敗，警告（寫入 ``warnings``，--json 時也看得到）
    並回傳 False；不拋例外。
    """
    docx_path = md_path.with_suffix(".docx")

    def _warn(msg: str) -> None:
        warnings.append(msg)
        if not json_output:
            log_fn(msg)

    try:
        import pypandoc  # type: ignore[import-untyped]  # noqa: PLC0415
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


def _run_import_raw(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    *,
    cancel_token: CancelToken | None = None,
) -> int:
    """import-raw 子指令的執行邏輯。回傳結束碼。"""
    from pipeline.aligner import chunk_subtitles
    from pipeline.config import default_user_config_path, load_config
    from pipeline.exporters import export_srt, export_transcript_md
    from pipeline.import_service import (
        ALL_SEGMENTS_FAILED_MESSAGE,
        EXIT_CODE_ALL_SEGMENTS_FAILED,
        mark_job_failed_quietly,
    )
    from pipeline.llm.registry import parse_provider
    from pipeline.outputs import allocate_output_set, summary_path_for
    from pipeline.raw_asr import RawAsrValidationError, read_raw_asr
    from pipeline.speakers import parse_display_names, unknown_labels
    from pipeline.timing import project_raw_asr_with_report

    json_output: bool = args.json_output
    warnings: list[str] = []

    def _log(msg: str) -> None:
        print(msg, file=sys.stderr, flush=True)

    # ── 載入設定檔（供 correction_llm / glossary_url / jobs_db / domain / user）────
    try:
        config = load_config(getattr(args, "config", None))
    except ValueError as exc:
        parser.error(str(exc))

    # ── 解析 LLM 旗標（exit 2 在輸出目錄建立前，含 summary privacy）──────────
    effective_summary_llm, summary_llm_explicit = resolve_llm_args(args, parser)

    # ── 解析校正 LLM 旗標（exit 2 在輸出目錄建立前）─────────────────────────
    effective_correction_llm = resolve_correction_llm_args(args, parser, config)

    # 解析 no_correction（CLI → [pipeline] → 內建預設 False）
    _pipeline = config.pipeline
    no_correction_raw = getattr(args, "no_correction", None)
    if no_correction_raw is None:
        no_correction_raw = _pipeline.no_correction
    no_correction: bool = bool(no_correction_raw) if no_correction_raw is not None else False

    # 解析 no_summary（CLI → [pipeline] → 內建預設 False）
    no_summary_raw = getattr(args, "no_summary", None)
    if no_summary_raw is None:
        no_summary_raw = _pipeline.no_summary
    args.no_summary = bool(no_summary_raw) if no_summary_raw is not None else False

    # 解析 docx（CLI → [pipeline] → 內建預設 False）
    docx_raw = getattr(args, "docx", None)
    if docx_raw is None:
        docx_raw = _pipeline.docx
    args.docx = bool(docx_raw) if docx_raw is not None else False

    # 決定 domain：CLI → [pipeline] → 頂層 config.domain → 內建預設
    # ── 決定 domain、glossary_url、jobs_db、created_by ──────────────────────
    domain: str = (
        getattr(args, "domain", None)
        or _pipeline.domain
        or config.domain
        or "資安"
    )
    glossary_url: str | None = (
        getattr(args, "glossary_url", None)
        or config.glossary_url
    )
    jobs_db_url: str | None = (
        getattr(args, "jobs_db", None)
        or config.jobs_db
    )
    created_by: str = config.user or "system"

    # ── 驗證輸入 ──────────────────────────────────────────────────────────────
    raw_asr_path: Path = args.raw_asr_path
    if not raw_asr_path.is_file():
        parser.error(f"找不到 raw_asr.json：{raw_asr_path}")

    try:
        display_names = parse_display_names(args.speakers)
    except ValueError as exc:
        parser.error(str(exc))

    # ── 讀取 RawAsr（exit 2 on schema error）─────────────────────────────────
    try:
        raw_asr = read_raw_asr(raw_asr_path)
    except RawAsrValidationError as exc:
        parser.error(f"raw_asr.json schema 驗證失敗：{exc}")
    except Exception as exc:
        parser.error(f"raw_asr.json 讀取失敗：{exc}")

    # ── 決定 timing_engine（CLI → [pipeline] → 頂層 TOML → 內建預設）────────
    timing_engine = getattr(args, "timing_engine", None)
    if not timing_engine:
        timing_engine = _pipeline.timing_engine
    if not timing_engine:
        # 向後相容：讀取頂層 timing_engine（非 [pipeline] 區段）
        try:
            import tomllib  # noqa: PLC0415

            for cfg_path in [
                Path("meeting_stt.toml"),
                default_user_config_path(),
            ]:
                if cfg_path.is_file():
                    data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                    timing_engine = data.get("timing_engine")
                    if timing_engine:
                        break
        except Exception:
            pass
        if not timing_engine:
            timing_engine = "cohere"

    # ── 語言（CLI 覆寫 > raw_asr 中的語言）──────────────────────────────────
    language = args.language or raw_asr.language

    # ── 收集各 engine 的成功/失敗統計 ────────────────────────────────────────
    engine_stats: dict[str, dict[str, int]] = {}
    for seg in raw_asr.segments:
        for engine_name, result in seg.results.items():
            if engine_name not in engine_stats:
                engine_stats[engine_name] = {"segments_ok": 0, "segments_failed": 0}
            if result.error:
                engine_stats[engine_name]["segments_failed"] += 1
            else:
                engine_stats[engine_name]["segments_ok"] += 1

    # ── 開啟詞庫 Repository（可選；失敗時降級為無詞庫）──────────────────────
    glossary_repo = None
    if glossary_url:
        try:
            from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415
            glossary_repo = open_glossary_repo(glossary_url)
        except Exception as exc:
            w = f"警告：詞庫 Repository 開啟失敗（{glossary_url}）：{exc}，降級為無詞庫模式"
            warnings.append(w)
            if not json_output:
                _log(w)
            glossary_repo = None

    # ── 開啟任務 Repository（可選；僅 SQLite）────────────────────────────────
    job_repo = None
    job_id: str | None = None
    _effective_jobs_url = jobs_db_url
    if _effective_jobs_url is None:
        _default_jobs = Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
        try:
            _default_jobs.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass  # 開不了時下方 open_job_repo 會失敗並降級為警告
        _effective_jobs_url = f"sqlite:///{_default_jobs}"
    try:
        from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
        job_repo = open_job_repo(_effective_jobs_url)
        import uuid as _uuid  # noqa: PLC0415
        job_id = str(_uuid.uuid4())
        job_repo.create_job(
            job_id,
            audio_uri=raw_asr.recording,
            domain_tag=domain,
            raw_asr_path=str(raw_asr_path),
        )
    except Exception as exc:
        w = f"警告：任務 Repository 開啟失敗：{exc}，跳過任務持久化"
        warnings.append(w)
        if not json_output:
            _log(w)
        job_repo = None
        job_id = None

    token = cancel_token or CancelToken()
    job_finalized = False
    outputs = None
    with sigint_cancel_scope(token):
        try:
            token.raise_if_cancelled()
            # ── 規則式別名替換（預處理；僅 is_verified=1 別名）────────────────────────
            # 建立 segment_id → 規則式替換後文字 的映射，供融合或直接使用
            rule_replaced_texts: dict[int, str] = {}
            if glossary_repo is not None and language == "zh":
                from pipeline.glossary.replace import apply_verified_aliases  # noqa: PLC0415
                for seg in raw_asr.segments:
                    # 對每個引擎的文字都做替換（Timing Engine 優先）
                    text, _ = _pick_segment_text(seg, timing_engine)
                    if text:
                        replaced_text, _ = apply_verified_aliases(
                            text, glossary_repo, domain_tag=domain, language=language
                        )
                        rule_replaced_texts[seg.segment_id] = replaced_text

            # ── 決定融合文字與 FusionResult ───────────────────────────────────────────
            fusion_result = None
            fused_texts: dict[int, str] = {}
            segment_sources: list[dict[str, Any]] = []
            segments_skipped = 0

            can_do_fusion = (
                effective_correction_llm is not None
                and not no_correction
                and not (args.privacy == "local-only" and effective_correction_llm is None)
            )

            if can_do_fusion:
                # LLM 融合路徑
                try:
                    from pipeline.fusion import (  # noqa: PLC0415
                        FusionConfig,
                        format_correction_attempt_progress,
                        fuse_raw_asr,
                    )
                    correction_provider = parse_provider(
                        effective_correction_llm, purpose="correction", profiles=config.providers
                    )
                    fusion_config = FusionConfig(timing_engine=timing_engine)
                    if not json_output:
                        _log("[1/4] LLM 融合校正…")

                    def _on_correction_attempt(progress: Any) -> None:
                        if json_output:
                            return
                        msg = format_correction_attempt_progress(progress)
                        if msg:
                            _log(msg)

                    fusion_result = fuse_raw_asr(
                        raw_asr=raw_asr,
                        provider=correction_provider,
                        glossary_repo=glossary_repo,
                        job_repo=job_repo,
                        job_id=job_id,
                        domain_tag=domain,
                        language=language,
                        config=fusion_config,
                        created_by=created_by,
                        cancel_token=token,
                        on_attempt=_on_correction_attempt,
                    )
                    fusion_warnings = getattr(fusion_result, "warnings", None)
                    if isinstance(fusion_warnings, (list, tuple)):
                        for w in fusion_warnings:
                            warnings.append(w)
                            if not json_output:
                                _log(w)
                    fused_texts = fusion_result.fused_texts()
                    # 把融合結果轉為 segment_sources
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
                    if not json_output:
                        _log(w)
                    fusion_result = None
                    # 降級：使用規則式替換文字或原始選取文字
                    for seg in raw_asr.segments:
                        text = rule_replaced_texts.get(seg.segment_id)
                        if text is None:
                            text, source_engine = _pick_segment_text(seg, timing_engine)
                            if text is None:
                                segments_skipped += 1
                                segment_sources.append(
                                    {"segment_id": seg.segment_id, "engine": None, "skipped": True}
                                )
                                continue
                            source_engine_name = source_engine
                        else:
                            source_engine_name = "rule_replace"
                        fused_texts[seg.segment_id] = text
                        segment_sources.append(
                            {"segment_id": seg.segment_id, "engine": source_engine_name, "skipped": False}
                        )
            else:
                # 非 LLM 路徑：規則式替換 + 原始文字選取
                for seg in raw_asr.segments:
                    text = rule_replaced_texts.get(seg.segment_id)
                    if text is None:
                        text, source_engine = _pick_segment_text(seg, timing_engine)
                        if text is None:
                            segments_skipped += 1
                            segment_sources.append(
                                {"segment_id": seg.segment_id, "engine": None, "skipped": True}
                            )
                            continue
                        source_engine_name = source_engine
                    else:
                        source_engine_name = "rule_replace"
                    fused_texts[seg.segment_id] = text
                    segment_sources.append(
                        {"segment_id": seg.segment_id, "engine": source_engine_name, "skipped": False}
                    )

            token.raise_if_cancelled()
            total_segments = len(raw_asr.segments)
            segments_used = total_segments - segments_skipped

            # ── 全部 Segment 失敗 → exit 3 ───────────────────────────────────────────
            if segments_used == 0:
                msg = ALL_SEGMENTS_FAILED_MESSAGE
                all_warnings = warnings + [msg]
                mark_job_failed_quietly(job_repo, job_id, msg, all_warnings)
                job_finalized = True
                if json_output:
                    _emit_json(
                        {
                            "outputs": None,
                            "engines": engine_stats,
                            "segments": {
                                "used": 0,
                                "skipped": segments_skipped,
                                "per_segment": segment_sources,
                            },
                            "timing": {"aligned": 0, "proportional": 0},
                            "summary": "skipped",
                            "warnings": all_warnings,
                        }
                    )
                else:
                    _log(msg)
                return EXIT_CODE_ALL_SEGMENTS_FAILED

            # ── 建立輸出目錄 & 配置輸出路徑 ─────────────────────────────────────────
            output_dir = args.output_dir or raw_asr_path.parent
            output_dir.mkdir(parents=True, exist_ok=True)

            stem = Path(raw_asr.recording).stem
            outputs = allocate_output_set(output_dir, stem)

            # ── 軌道 A 自動回寫 ───────────────────────────────────────────────────────
            track_a_report = None
            if fusion_result is not None and glossary_repo is not None:
                try:
                    from pipeline.glossary.writeback import apply_track_a  # noqa: PLC0415
                    track_a_report = apply_track_a(
                        fusion_result=fusion_result,
                        glossary_repo=glossary_repo,
                        domain_tag=domain,
                        language=language,
                        created_by=created_by,
                    )
                except Exception as exc:
                    w = f"警告：軌道 A 回寫失敗：{exc}"
                    warnings.append(w)
                    if not json_output:
                        _log(w)

            # ── 計時投影 → AlignedWord ───────────────────────────────────────────────
            if not json_output:
                step = "2" if can_do_fusion else "1"
                total = "4" if can_do_fusion else "3"
                _log(f"[{step}/{total}] 計時投影…")
            aligned_words, timing_reports = project_raw_asr_with_report(raw_asr, timing_engine, fused_texts)

            # 整理計時方式統計
            timing_counts = {"aligned": 0, "proportional": 0}
            for tr in timing_reports:
                timing_counts[tr.method] = timing_counts.get(tr.method, 0) + 1

            # 把 timing_method 加入 per_segment 資訊
            timing_by_seg = {tr.segment_id: tr.method for tr in timing_reports}
            for entry in segment_sources:
                if not entry.get("skipped"):
                    entry["timing_method"] = timing_by_seg.get(entry["segment_id"], "unknown")

            # ── 字幕分塊 ─────────────────────────────────────────────────────────────
            cues = chunk_subtitles(aligned_words)

            # 警告：--speakers 中有不存在於輸出的 Speaker Label
            if display_names:
                for label in unknown_labels(display_names, {cue.speaker for cue in cues}):
                    w = f"警告：--speakers 指定的 {label} 不存在於本次錄音的說話者標籤中，已忽略"
                    warnings.append(w)
                    if not json_output:
                        _log(w)

            # ── 匯出 ─────────────────────────────────────────────────────────────────
            next_step = 3 if can_do_fusion else 2
            total_steps = 4 if can_do_fusion else 3
            if not json_output:
                _log(f"[{next_step}/{total_steps}] 匯出字幕、逐字稿與引擎比對報告…")
            include_speakers = getattr(raw_asr, "diarization_backend", None) != "none"
            export_srt(cues, outputs.srt, display_names, include_speakers=include_speakers)
            export_transcript_md(
                cues,
                outputs.transcript,
                display_names,
                job_id=job_id,
                include_speakers=include_speakers,
            )
            if not json_output:
                _log(f"已輸出 {outputs.srt}")
                _log(f"已輸出 {outputs.transcript}")
            # 記錄逐字稿路徑與校正後文字至任務 DB（進入總結前先持久化，供 meeting learn 與取消後保留）
            if job_repo is not None and job_id is not None:
                try:
                    job_repo.update_transcript_path(job_id, str(outputs.transcript.resolve()))
                    job_repo.update_llm_corrected_text(
                        job_id,
                        {str(k): v for k, v in fused_texts.items()},
                        fusion_applied=fusion_result is not None,
                    )
                except Exception:
                    pass

            # ── 引擎比對報告 ─────────────────────────────────────────────────────────
            from pipeline.ensemble_report import build_ensemble_report  # noqa: PLC0415
            report_md = build_ensemble_report(raw_asr, fusion_result, track_a_report)
            outputs.ensemble_report.write_text(report_md, encoding="utf-8")
            if not json_output:
                _log(f"已輸出 {outputs.ensemble_report}")

            # ── docx 轉換 ─────────────────────────────────────────────────────────────
            docx_enabled = getattr(args, "docx", False)
            if docx_enabled:
                _convert_to_docx(outputs.transcript, json_output=json_output, log_fn=_log, warnings=warnings)
                _convert_to_docx(outputs.ensemble_report, json_output=json_output, log_fn=_log, warnings=warnings)

            token.raise_if_cancelled()

            # ── 總結 ─────────────────────────────────────────────────────────────────
            summary_status: str
            summary_path_out: Path | None = None

            if args.no_summary:
                summary_status = "skipped"
            elif args.privacy == "local-only" and not summary_llm_explicit:
                # local-only + 未指定 Provider → 跳過（不視為錯誤）
                w = "注意：--local-only 模式下未設定本機 Provider，跳過總結（已保留字幕與逐字稿）"
                warnings.append(w)
                if not json_output:
                    _log(w)
                summary_status = "skipped"
            else:
                last_step = 4 if can_do_fusion else 3
                if not json_output:
                    _log(f"[{last_step}/{total_steps}] 會議總結…")
                summary_path_out = outputs.summary
                legacy_fn = (
                    None
                    if generate_meeting_summary is _DEFAULT_GENERATE_MEETING_SUMMARY
                    else generate_meeting_summary
                )
                if effective_summary_llm:
                    provider = parse_provider(effective_summary_llm, purpose="summary", profiles=config.providers,
                                              **({"summary_options": args.summary_options} if args.summary_options else {}))
                    res = run_cli_summary(
                        outputs.transcript,
                        summary_path_out,
                        provider=provider,
                        cancel_token=token,
                        legacy_fn=legacy_fn,
                        quiet=json_output,
                    )
                else:
                    res = run_cli_summary(
                        outputs.transcript,
                        summary_path_out,
                        agy_model=getattr(args, "agy_model", None),
                        cancel_token=token,
                        legacy_fn=legacy_fn,
                        quiet=json_output,
                    )
                if res.cancelled:
                    raise CancelledError(res.error or "使用者已手動停止處理")
                if res.ok:
                    summary_status = "ok"
                    if not json_output:
                        _log(f"已輸出 {summary_path_out}")
                    if docx_enabled:
                        _convert_to_docx(summary_path_out, json_output=json_output, log_fn=_log, warnings=warnings)
                else:
                    summary_status = "failed"
                    summary_path_out = None

            # ── 更新任務狀態 ──────────────────────────────────────────────────────────
            if job_repo is not None and job_id is not None:
                try:
                    final_status = "done" if summary_status in ("ok", "skipped") else "partial"
                    job_repo.update_job_status(job_id, final_status)
                except Exception:
                    pass
            job_finalized = True
        except (CancelledError, KeyboardInterrupt):
            token.cancel()
            if outputs is not None:
                outputs.summary.with_name(outputs.summary.name + ".tmp").unlink(missing_ok=True)
            if job_repo is not None and job_id is not None and not job_finalized:
                try:
                    job_repo.update_job_status(job_id, "cancelled")
                except Exception:
                    pass
            job_finalized = True
            if not json_output:
                _log("已手動停止，保留既成輸出")
            return 130
        except Exception as exc:
            if not job_finalized:
                mark_job_failed_quietly(job_repo, job_id, str(exc) or type(exc).__name__, warnings)
            raise
        finally:
            # ── 清理 Repository ───────────────────────────────────────────────────────
            if glossary_repo is not None:
                try:
                    glossary_repo.close()
                except Exception:
                    pass
            if job_repo is not None:
                try:
                    job_repo.close()
                except Exception:
                    pass

    # ── 輸出 JSON 或人類可讀訊息 ─────────────────────────────────────────────
    result_obj: dict[str, Any] = {
        "outputs": {
            "srt": str(outputs.srt),
            "transcript": str(outputs.transcript),
            "ensemble_report": str(outputs.ensemble_report),
            "summary": str(outputs.summary) if summary_status == "ok" else None,
        },
        "engines": {
            name: {"status": "ok" if s["segments_failed"] == 0 else "partial", **s}
            for name, s in engine_stats.items()
        },
        "segments": {
            "used": segments_used,
            "skipped": segments_skipped,
            "per_segment": segment_sources,
        },
        "timing": timing_counts,
        "fusion": {
            "enabled": can_do_fusion,
            "fallbacks": fusion_result.stats.fallbacks if fusion_result else 0,
        },
        "summary": summary_status,
        "warnings": warnings,
    }

    if json_output:
        _emit_json(result_obj)
    else:
        if warnings:
            pass  # already logged above
        _log(
            f"完成：{segments_used}/{total_segments} 個 Segment，"
            f"aligned={timing_counts['aligned']}，"
            f"proportional={timing_counts['proportional']}"
        )

    # 結束碼：輸出已保留但有部分失敗 → 1；全部成功 → 0
    # 部分失敗條件：總結失敗、任一 Engine 有失敗段落、有 Segment 略過、融合有退回
    any_engine_failed = any(s["segments_failed"] > 0 for s in engine_stats.values())
    fusion_had_fallbacks = fusion_result is not None and fusion_result.stats.fallbacks > 0
    if summary_status == "failed" or any_engine_failed or segments_skipped > 0 or fusion_had_fallbacks:
        return 1
    return 0


# ── summarize 子指令 ───────────────────────────────────────────────────────────


def _build_summarize_parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    p = sub.add_parser(
        "summarize",
        help="根據既有逐字稿重新產生會議總結（等同舊 --summarize-only）",
    )
    p.add_argument(
        "transcript_path",
        type=Path,
        metavar="TRANSCRIPT",
        help="*_transcript.md 路徑",
    )
    add_llm_args(p)
    return p


def _run_summarize(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from pipeline.llm.registry import parse_provider
    from pipeline.outputs import summary_path_for

    transcript: Path = args.transcript_path
    if not transcript.is_file():
        parser.error(f"找不到逐字稿：{transcript}")

    effective_summary_llm, summary_llm_explicit = resolve_llm_args(args, parser)

    # local-only + 未設定 Provider → 跳過
    if args.privacy == "local-only" and not summary_llm_explicit:
        print("注意：--local-only 模式下未設定本機 Provider，跳過總結（已保留逐字稿）", file=sys.stderr)
        return 0

    target = summary_path_for(transcript)
    token = CancelToken()
    legacy_fn = (
        None
        if generate_meeting_summary is _DEFAULT_GENERATE_MEETING_SUMMARY
        else generate_meeting_summary
    )
    with sigint_cancel_scope(token):
        try:
            if effective_summary_llm:
                from pipeline.config import load_config  # noqa: PLC0415

                provider = parse_provider(
                    effective_summary_llm,
                    purpose="summary",
                    **({"summary_options": args.summary_options} if args.summary_options else {}),
                    profiles=load_config(getattr(args, "config", None)).providers,
                )
                res = run_cli_summary(
                    transcript,
                    target,
                    provider=provider,
                    cancel_token=token,
                    legacy_fn=legacy_fn,
                )
            else:
                res = run_cli_summary(
                    transcript,
                    target,
                    agy_model=getattr(args, "agy_model", None),
                    cancel_token=token,
                    legacy_fn=legacy_fn,
                )
        except (CancelledError, KeyboardInterrupt):
            token.cancel()
            print("[summary] 已手動停止，保留既成檔案", file=sys.stderr, flush=True)
            return 130

    if res.cancelled:
        print("[summary] 已手動停止，保留既成檔案", file=sys.stderr, flush=True)
        return 130
    return 0 if res.ok else 1


# ── learn 子指令 ─────────────────────────────────────────────────────────────


def _allocate_review_path(raw_asr_path: Path, explicit: "Path | None" = None) -> Path:
    """審查檔路徑：<stem>_alias_review_<時間戳>.md（或 --review-output 加時間戳），不覆蓋既有檔。"""
    from pipeline.outputs import timestamped_path  # noqa: PLC0415

    if explicit is not None:
        return timestamped_path(Path(explicit))
    name = raw_asr_path.name
    stem = name[: -len("_raw_asr.json")] if name.endswith("_raw_asr.json") else raw_asr_path.stem
    return timestamped_path(raw_asr_path.with_name(f"{stem}_alias_review.md"))


def _build_learn_parser(sub: "argparse._SubParsersAction") -> "argparse.ArgumentParser":  # type: ignore[type-arg]
    p = sub.add_parser(
        "learn",
        help="解析人工修改後的逐字稿，回寫已驗證別名至詞庫（軌道 B）；"
             "加 --reference 可從正確稿挖掘各引擎誤聽（Ticket 18）",
    )
    p.add_argument(
        "input_path",
        type=Path,
        metavar="INPUT",
        help="無 --reference：人工修改後的 *_transcript.md；"
             "有 --reference：raw_asr.json 路徑",
    )
    p.add_argument(
        "--reference",
        type=Path,
        metavar="GOLD.txt",
        help="正確稿路徑（有此旗標時 INPUT 為 raw_asr.json，啟用從正確稿學習模式）",
    )
    p.add_argument(
        "--terms-only",
        action="store_true",
        help="（搭配 --reference）額外要求誤聽與正確寫法音韻相近（正確稿非逐字稿時使用）",
    )
    p.add_argument(
        "--review-output",
        type=Path,
        metavar="PATH",
        help="（搭配 --reference）待審別名審查檔路徑（預設 raw_asr 同目錄 <stem>_alias_review.md；檔名自動加 _YYYYMMDD-HHMMSS，不覆蓋）",
    )
    p.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="stdout 只輸出一個 JSON 物件（寫入別名、新詞、跳過原因）",
    )
    p.add_argument(
        "--glossary-url",
        metavar="URL",
        help="詞庫 DB 連線字串（預設讀 meeting_stt.toml 或環境變數 MEETING_GLOSSARY_URL）",
    )
    p.add_argument(
        "--jobs-db",
        metavar="PATH",
        help="任務 DB 路徑（sqlite:///... 或 ~/.local/share/meeting-stt/jobs.db）",
    )
    p.add_argument(
        "--domain",
        metavar="DOMAIN",
        help="領域標籤（預設讀設定檔，再退到 資安，與 import-raw 一致）",
    )
    p.add_argument(
        "--job-id",
        metavar="UUID",
        help="（無 --reference）明確指定 job ID（若逐字稿無 <!-- meeting-job: ... --> 注釋時必填）",
    )
    return p


def _run_learn(args: "argparse.Namespace", parser: "argparse.ArgumentParser") -> int:
    """執行 ``meeting learn`` 軌道 B 回寫，或從正確稿學習（--reference）。"""
    from pipeline.config import load_config
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo

    input_path: Path = args.input_path
    reference: "Path | None" = getattr(args, "reference", None)

    if not input_path.is_file():
        label = "raw_asr.json" if reference else "逐字稿"
        parser.error(f"找不到{label}：{input_path}")

    if reference is not None and not reference.is_file():
        parser.error(f"找不到正確稿：{reference}")

    # 讀取設定檔
    try:
        config = load_config(getattr(args, "config", None))
    except ValueError as exc:
        parser.error(str(exc))

    # 解析詞庫 URL
    import os
    glossary_url: str | None = (
        getattr(args, "glossary_url", None)
        or os.environ.get("MEETING_GLOSSARY_URL")
        or getattr(config, "glossary_url", None)
    )
    if not glossary_url:
        parser.error(
            "找不到詞庫連線字串，請使用 --glossary-url 或在 meeting_stt.toml 設定 glossary_url"
        )

    # 解析任務 DB
    jobs_db: str | None = getattr(args, "jobs_db", None) or getattr(config, "jobs_db", None)
    if not jobs_db:
        from pathlib import Path as _Path
        _default = _Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
        jobs_db = f"sqlite:///{_default}"

    # 解析 domain
    domain: str = (
        getattr(args, "domain", None)
        or getattr(config, "domain", None)
        or "資安"
    )

    # 解析 created_by
    created_by: str = getattr(config, "user", None) or "system"

    json_output: bool = getattr(args, "json_output", False)

    try:
        glossary_repo = open_glossary_repo(glossary_url)
    except Exception as exc:
        parser.error(f"詞庫 Repository 開啟失敗：{exc}")

    try:
        job_repo = open_job_repo(jobs_db)
    except Exception as exc:
        glossary_repo.close()
        parser.error(f"任務 Repository 開啟失敗：{exc}")

    # ── 分支：有 --reference → 從正確稿學習（Ticket 18）─────────────────
    if reference is not None:
        from pipeline.glossary.learn import run_learn_from_reference  # noqa: PLC0415
        from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

        terms_only: bool = getattr(args, "terms_only", False)

        try:
            raw_asr = read_raw_asr(input_path)
        except RawAsrValidationError as exc:
            glossary_repo.close()
            job_repo.close()
            parser.error(f"raw_asr.json schema 驗證失敗：{exc}")
        except Exception as exc:
            glossary_repo.close()
            job_repo.close()
            parser.error(f"raw_asr.json 讀取失敗：{exc}")

        try:
            gold_text = reference.read_text(encoding="utf-8")
        except Exception as exc:
            glossary_repo.close()
            job_repo.close()
            parser.error(f"正確稿讀取失敗：{exc}")

        try:
            ref_report = run_learn_from_reference(
                raw_asr,
                gold_text,
                glossary_repo,
                job_repo,
                domain=domain,
                language="zh",
                created_by=created_by,
                raw_asr_path=str(input_path),
                gold_path=str(reference),
                terms_only=terms_only,
            )
        except Exception as exc:
            glossary_repo.close()
            job_repo.close()
            if json_output:
                print(
                    __import__("json").dumps({"error": str(exc), "exit_code": 1}),
                    flush=True,
                )
            else:
                print(f"錯誤：{exc}", file=sys.stderr)
            return 1
        finally:
            try:
                glossary_repo.close()
            except Exception:
                pass
            try:
                job_repo.close()
            except Exception:
                pass

        review_path: Path | None = None
        if ref_report.pending:
            from pipeline.glossary.review import render_review  # noqa: PLC0415

            review_path = _allocate_review_path(input_path, getattr(args, "review_output", None))
            review_path.write_text(
                render_review(ref_report.pending, raw_asr, gold_text), encoding="utf-8"
            )

        if json_output:
            import json as _json
            obj = ref_report.to_json()
            obj["review_path"] = str(review_path) if review_path else None
            print(_json.dumps(obj, ensure_ascii=False), flush=True)
        else:
            n_added = len(ref_report.added_aliases)
            n_promoted = len(ref_report.promoted)
            n_pending = len(ref_report.pending)
            n_skipped = len(ref_report.skipped)
            print(
                f"[正確稿學習] 完成：{n_added} 筆別名寫入，"
                f"{n_promoted} 筆升級，{n_pending} 筆待審，{n_skipped} 筆跳過",
                file=sys.stderr,
            )
            for p in ref_report.promoted:
                print(f"  ↑ {p.alias_text!r} → {p.canonical_term!r}（已升級）", file=sys.stderr)
            for p in ref_report.pending:
                print(f"  ~ {p.alias_text!r} → {p.canonical_term!r}（{p.reason}）", file=sys.stderr)
            if review_path is not None:
                print(f"待審別名審查檔（含前後 10 秒上下文）：{review_path}", file=sys.stderr)

        return ref_report.exit_code

    # ── 原路徑：軌道 B 人工回寫 ──────────────────────────────────────────
    from pipeline.glossary.learn import run_learn  # noqa: PLC0415

    transcript: Path = input_path
    explicit_job_id: str | None = getattr(args, "job_id", None)

    try:
        report = run_learn(
            transcript,
            glossary_repo,
            job_repo,
            domain=domain,
            language="zh",
            created_by=created_by,
            job_id=explicit_job_id,
        )
    except ValueError as exc:
        glossary_repo.close()
        job_repo.close()
        if json_output:
            print(
                __import__("json").dumps({"error": str(exc), "exit_code": 2}),
                flush=True,
            )
        else:
            print(f"錯誤：{exc}", file=sys.stderr)
        return 2
    finally:
        try:
            glossary_repo.close()
        except Exception:
            pass
        try:
            job_repo.close()
        except Exception:
            pass

    if json_output:
        import json as _json
        print(_json.dumps(report.to_json(), ensure_ascii=False), flush=True)
    else:
        n_added = len(report.added_aliases)
        n_new = len(report.new_terms)
        n_skipped = len(report.skipped)
        print(
            f"[軌道 B] 完成：{n_added} 筆別名寫入"
            + (f"（含 {n_new} 個新標準詞）" if n_new else "")
            + f"，{n_skipped} 筆跳過",
            file=sys.stderr,
        )
        for a in report.added_aliases:
            tag = "（新詞）" if a.is_new_term else ""
            print(f"  + {a.alias_text!r} → {a.canonical_term!r}{tag}", file=sys.stderr)

    return report.exit_code


# ── transcribe 子指令 ──────────────────────────────────────────────────────────


def _build_transcribe_parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    p = sub.add_parser(
        "transcribe",
        help="多引擎轉錄（Mac：Cohere / Breeze / Qwen3 並行；非 Mac：CUDA 路徑）",
        description=(
            "Mac 本機多引擎路徑：正規化音訊 → 說話者辨識 → Segments → 多引擎 Ensemble（並行）"
            " → raw_asr.json → LLM 融合校正 → 匯出字幕、逐字稿與引擎比對報告。\n\n"
            "引擎預設：cohere、breeze、qwen3（Mac）。\n"
            "說話者辨識預設：nemotron3（Mac MPS，無需 HF_TOKEN）。"
        ),
    )
    p.add_argument("audio_path", type=Path, metavar="AUDIO", help="會議錄音（.m4a/.mp3/.mp4/.wav）")
    p.add_argument("--num-speakers", type=int)
    p.add_argument("--min-speakers", type=int)
    p.add_argument("--max-speakers", type=int)
    p.add_argument("--speakers", help='顯示名稱，例如 "SPEAKER_00=王經理,SPEAKER_01=李工程師"')
    p.add_argument("--output-dir", type=Path)
    p.add_argument("--hf-token")
    p.add_argument("-l", "--language", default=None)
    p.add_argument("--no-summary", action="store_const", const=True, default=None)
    p.add_argument(
        "--engines",
        default=None,
        metavar="ENGINE,...",
        help="使用的 ASR 引擎（逗號分隔，預設：cohere,breeze,qwen3）",
    )
    p.add_argument(
        "--timing-engine",
        default=None,
        metavar="ENGINE",
        help="Timing Engine 名稱（預設：cohere）",
    )
    p.add_argument(
        "--diarization",
        default=None,
        metavar="BACKEND",
        help="說話者辨識後端（預設：nemotron3）",
    )
    p.add_argument(
        "--engine-concurrency",
        type=int,
        default=None,
        metavar="N",
        help="並行引擎數（預設：3，=1 為依序執行）",
    )
    p.add_argument(
        "--asr-prompts",
        type=Path,
        metavar="JSON",
        help="asr_prompts.json 路徑（選填）",
    )
    p.add_argument("--json", action="store_true", dest="json_output", help="stdout 只輸出 JSON；進度至 stderr")
    # 票號 13：LLM 融合相關旗標（與 import-raw 相同）
    p.add_argument(
        "--correction-llm",
        metavar="SPEC",
        help="校正專用 Provider（例如 local:/path.gguf、agy；覆寫 --llm）",
    )
    p.add_argument(
        "--glossary-url",
        metavar="URL",
        help="詞庫 Repository URL（預設讀設定檔）",
    )
    p.add_argument(
        "--jobs-db",
        metavar="PATH",
        help="本機任務 SQLite URL（格式：sqlite:///path；預設讀設定檔）",
    )
    p.add_argument(
        "--domain",
        metavar="TAG",
        help="詞庫領域標籤（預設：設定檔 domain，再退到 資安）",
    )
    p.add_argument(
        "--no-correction",
        action="store_const",
        const=True,
        default=None,
        help="跳過 LLM 融合校正（僅做規則式別名替換）",
    )
    p.add_argument(
        "--docx",
        action="store_const",
        const=True,
        default=None,
        help="將各 Markdown 輸出各轉換一份 .docx",
    )
    add_llm_args(p)
    return p


def _run_transcribe(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Mac 多引擎轉錄路徑：正規化 → 說話者辨識 → Ensemble → import-raw 後段。"""
    from pipeline.audio import SUPPORTED_EXTENSIONS  # noqa: PLC0415
    from pipeline.diarization_backends import get_backend  # noqa: PLC0415
    from pipeline.engines import get_engine  # noqa: PLC0415
    from pipeline.outputs import allocate_output_set  # noqa: PLC0415
    from pipeline.raw_asr import write_raw_asr  # noqa: PLC0415
    from pipeline.speakers import parse_display_names  # noqa: PLC0415
    from pipeline.transcription import run_transcription  # noqa: PLC0415

    audio_path: Path = args.audio_path
    if audio_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        parser.error(f"不支援的錄音格式：{audio_path.suffix}（支援 {', '.join(sorted(SUPPORTED_EXTENSIONS))}）")
    if not audio_path.is_file():
        parser.error(f"找不到錄音：{audio_path}")

    try:
        display_names = parse_display_names(args.speakers)
    except ValueError as exc:
        parser.error(str(exc))

    # 解析 LLM 旗標（含隱私開關）。必須在轉錄與建立輸出目錄之前完成：
    # 否則 --local-only 搭配雲端校正 LLM 要等整段錄音轉錄完才在 import-raw 被拒絕。
    from pipeline.config import load_config  # noqa: PLC0415

    try:
        config = load_config(getattr(args, "config", None))
    except ValueError as exc:
        parser.error(str(exc))
    effective_summary_llm, summary_llm_explicit = resolve_llm_args(args, parser)
    resolve_correction_llm_args(args, parser, config)

    # 套用 [pipeline] 預設值（CLI 旗標 → [pipeline] → 內建預設）
    _pipeline = config.pipeline

    # engines
    if args.engines is None:
        args.engines = (
            ",".join(_pipeline.engines) if _pipeline.engines else "cohere,breeze,qwen3"
        )

    # timing_engine
    if args.timing_engine is None:
        args.timing_engine = _pipeline.timing_engine or "cohere"

    # diarization
    if args.diarization is None:
        args.diarization = _pipeline.diarization or "nemotron3"

    # engine_concurrency
    if args.engine_concurrency is None:
        args.engine_concurrency = _pipeline.engine_concurrency or 3

    # language（transcribe 預設 zh；[pipeline] 可覆寫）
    if args.language is None:
        args.language = _pipeline.language or "zh"

    # no_summary（CLI → [pipeline] → False）
    no_summary_raw = args.no_summary  # None or True
    if no_summary_raw is None:
        no_summary_raw = _pipeline.no_summary
    args.no_summary = bool(no_summary_raw) if no_summary_raw is not None else False

    # no_correction（CLI → [pipeline] → False）
    no_correction_raw = args.no_correction
    if no_correction_raw is None:
        no_correction_raw = _pipeline.no_correction
    args.no_correction = bool(no_correction_raw) if no_correction_raw is not None else False

    # docx（CLI → [pipeline] → False）
    docx_raw = args.docx
    if docx_raw is None:
        docx_raw = _pipeline.docx
    args.docx = bool(docx_raw) if docx_raw is not None else False

    # domain（CLI → [pipeline] → 頂層 config.domain → 資安）
    if args.domain is None:
        args.domain = _pipeline.domain or config.domain or "資安"

    # 解析引擎清單
    engine_names = [e.strip() for e in args.engines.split(",") if e.strip()]
    if not engine_names:
        parser.error("--engines 至少需指定一個引擎")

    from pipeline.asr_settings import validate_asr_engines, validate_asr_privacy  # noqa: PLC0415
    try:
        engine_names = validate_asr_engines(engine_names, config.asr_providers, allow_whisper=True)
        validate_asr_privacy(engine_names, config.asr_providers, args.privacy)
    except ValueError as exc:
        parser.error(str(exc))
    if args.timing_engine not in engine_names:
        if args.timing_engine == "cohere" and "cohere" not in engine_names:
            args.timing_engine = engine_names[0]
        else:
            parser.error(f"--timing-engine（{args.timing_engine!r}）必須在 --engines（{', '.join(engine_names)}）內")

    # 建立引擎清單與說話者辨識後端（名稱錯誤 → exit 2，尚未建立輸出目錄）
    try:
        engine_list = [
            get_engine(name, asr_profiles=config.asr_providers)
            for name in engine_names
        ]
    except (KeyError, ValueError) as exc:
        parser.error(str(exc))
    try:
        backend = get_backend(args.diarization)
    except KeyError as exc:
        parser.error(str(exc))

    language = args.language  # already resolved above
    output_dir = args.output_dir or audio_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)

    json_output: bool = getattr(args, "json_output", False)
    warnings_list: list[str] = []

    def _log(msg: str) -> None:
        print(msg, file=sys.stderr, flush=True)

    # 未給 --asr-prompts 但有詞庫時，直接由詞庫編譯本次的 ASR 提示詞
    from pipeline.transcription import compile_glossary_asr_prompts  # noqa: PLC0415

    asr_prompts_path = getattr(args, "asr_prompts", None)
    glossary_url = getattr(args, "glossary_url", None) or config.glossary_url
    auto_prompts_tmp: Path | None = None
    if asr_prompts_path is None:
        auto_prompts_tmp = compile_glossary_asr_prompts(
            glossary_url,
            domain=args.domain,  # already resolved above
            language=language,
            log=None if json_output else _log,
            warnings=warnings_list,
        )
        asr_prompts_path = auto_prompts_tmp

    if not json_output:
        _log(f"[1/4] 多引擎轉錄（{', '.join(engine_names)}）→ 說話者辨識（{args.diarization}）")

    # 步驟 1-5：正規化 → 說話者辨識 → Segments → Ensemble → raw_asr.json
    token = CancelToken()
    with sigint_cancel_scope(token):
        try:
            raw_asr_path = run_transcription(
                audio_path=audio_path,
                engine_list=engine_list,
                backend=backend,
                language=language,
                num_speakers=args.num_speakers,
                output_dir=output_dir,
                asr_prompts_path=asr_prompts_path,
                engine_concurrency=args.engine_concurrency,
                engine_languages=_pipeline.engine_languages,
                cancel_token=token,
            )
        except (CancelledError, KeyboardInterrupt):
            token.cancel()
            if not json_output:
                _log("已手動停止，保留既成輸出")
            return 130
        finally:
            if auto_prompts_tmp is not None:
                auto_prompts_tmp.unlink(missing_ok=True)

        if not json_output:
            _log(f"[2/4] raw_asr.json → {raw_asr_path}")

        # 步驟 6-8：與 import-raw 後段共用（讀取 raw_asr.json → 融合 → 匯出）
        import argparse as _argparse  # noqa: PLC0415

        import_args = _argparse.Namespace(
            raw_asr_path=raw_asr_path,
            output_dir=output_dir,
            timing_engine=args.timing_engine,
            speakers=args.speakers,
            language=language,
            no_summary=args.no_summary,
            json_output=json_output,
            # LLM 相關
            config=getattr(args, "config", None),
            llm=getattr(args, "llm", None),
            summary_llm=getattr(args, "summary_llm", None),
            summary_method=getattr(args, "summary_method", None),
            low_temperature=getattr(args, "low_temperature", None),
            summary_sampling=getattr(args, "summary_sampling", None),
            local_only=getattr(args, "local_only", False),
            agy_model=getattr(args, "agy_model", None),
            # 票號 13 新旗標
            correction_llm=getattr(args, "correction_llm", None),
            glossary_url=getattr(args, "glossary_url", None),
            jobs_db=getattr(args, "jobs_db", None),
            domain=getattr(args, "domain", None),
            no_correction=getattr(args, "no_correction", False),
            docx=getattr(args, "docx", False),
        )
        return _run_import_raw(import_args, parser, cancel_token=token)


# ── glossary 子指令 ────────────────────────────────────────────────────────────


def _build_glossary_parser(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    sub.add_parser(
        "glossary",
        help="詞庫管理（委派給 pipeline.glossary.cli）",
        add_help=False,  # glossary 子指令自有 --help
    )


def _build_desktop_parser(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    sub.add_parser(
        "desktop",
        help="啟動跨平台桌面工作台啟動器與系統匣（委派給 pipeline.desktop.launcher）",
        add_help=False,  # desktop 子指令自有 --help
    )


# ── 主程式 ─────────────────────────────────────────────────────────────────────


def _emit_json(obj: Any) -> None:
    """把單一 JSON 物件輸出到 stdout。"""
    print(json.dumps(obj, ensure_ascii=False, indent=2), flush=True)


# ── eval 子指令（Ticket 17）─────────────────────────────────────────────────


def _build_eval_parser(sub: "argparse._SubParsersAction") -> "argparse.ArgumentParser":  # type: ignore[type-arg]
    p = sub.add_parser(
        "eval",
        help="以正確稿（gold）量測各階段 CER 與專業詞命中率（Ticket 17）",
        description=(
            "以人工確認的正確逐字稿為基準，量測 raw_asr.json 各引擎的：\n"
            "  - 字元錯誤率 CER（以 difflib 近似值計算）\n"
            "  - 專業詞命中率（需提供 --glossary-url）\n"
            "  - 規則替換誤改數（rule_overcorrections）\n\n"
            "報告寫入 <raw_asr_stem>_eval.json（不覆寫既有檔案）。"
        ),
    )
    p.add_argument(
        "raw_asr_path",
        type=Path,
        metavar="raw_asr.json",
        help="raw_asr.json 路徑",
    )
    p.add_argument(
        "--reference",
        type=Path,
        metavar="GOLD.txt",
        required=False,
        help="人工確認的正確逐字稿路徑（必填）",
    )
    p.add_argument(
        "--transcript",
        type=Path,
        metavar="TRANSCRIPT",
        help="LLM 校正逐字稿（*_transcript.md）；提供時新增 llm 量測階段",
    )
    p.add_argument(
        "--job-id",
        metavar="UUID",
        help="任務 ID（從 jobs DB 讀取 llm_corrected_text）",
    )
    p.add_argument(
        "--glossary-url",
        metavar="URL",
        help="詞庫 DB 連線字串（預設讀設定檔或環境變數 MEETING_GLOSSARY_URL）",
    )
    p.add_argument(
        "--jobs-db",
        metavar="PATH",
        help="任務 DB 路徑（sqlite:///... 或預設 ~/.local/share/meeting-stt/jobs.db）",
    )
    p.add_argument(
        "--domain",
        metavar="TAG",
        default="資安",
        help="詞庫領域標籤（預設：資安）",
    )
    p.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="stdout 只輸出一個 JSON 物件（含 report_path 欄位）",
    )
    p.add_argument(
        "--output",
        type=Path,
        metavar="PATH",
        help="指定輸出路徑（預設：raw_asr.json 同目錄 <stem>_eval.json；檔名自動加 _YYYYMMDD-HHMMSS，不覆寫）",
    )
    return p


def _run_eval(args: "argparse.Namespace", parser: "argparse.ArgumentParser") -> int:
    """執行 ``meeting eval`` 量測。"""
    import os  # noqa: PLC0415

    from pipeline.config import load_config  # noqa: PLC0415
    from pipeline.eval import allocate_eval_path, run_eval  # noqa: PLC0415
    from pipeline.glossary.learn import parse_transcript_paragraphs  # noqa: PLC0415
    from pipeline.raw_asr import RawAsrValidationError, read_raw_asr  # noqa: PLC0415

    # ── 驗證必填：--reference ────────────────────────────────────────────
    if not getattr(args, "reference", None):
        parser.error("必須提供 --reference GOLD.txt")

    raw_asr_path: Path = args.raw_asr_path
    reference_path: Path = args.reference

    # ── 驗證輸入路徑（exit 2 不寫檔）──────────────────────────────────────
    if not raw_asr_path.is_file():
        parser.error(f"找不到 raw_asr.json：{raw_asr_path}")

    if not reference_path.is_file():
        parser.error(f"找不到正確稿：{reference_path}")

    # ── 讀取設定檔 ────────────────────────────────────────────────────────
    try:
        config = load_config(getattr(args, "config", None))
    except ValueError as exc:
        parser.error(str(exc))

    # ── 解析 raw_asr.json ─────────────────────────────────────────────────
    try:
        raw_asr = read_raw_asr(raw_asr_path)
    except RawAsrValidationError as exc:
        parser.error(f"raw_asr.json schema 驗證失敗：{exc}")
    except Exception as exc:
        parser.error(f"raw_asr.json 讀取失敗：{exc}")

    # ── 讀取 gold 文字 ────────────────────────────────────────────────────
    try:
        gold_text = reference_path.read_text(encoding="utf-8")
    except Exception as exc:
        parser.error(f"正確稿讀取失敗：{exc}")

    # ── 解析 LLM 校正逐字稿（可選）────────────────────────────────────────
    transcript_paragraphs: list[str] | None = None
    transcript_path = getattr(args, "transcript", None)
    if transcript_path is not None:
        if not Path(transcript_path).is_file():
            parser.error(f"找不到逐字稿：{transcript_path}")
        try:
            txt = Path(transcript_path).read_text(encoding="utf-8")
            transcript_paragraphs = parse_transcript_paragraphs(txt)
        except Exception as exc:
            parser.error(f"逐字稿讀取失敗：{exc}")

    # ── 解析詞庫 URL ──────────────────────────────────────────────────────
    glossary_url: str | None = (
        getattr(args, "glossary_url", None)
        or os.environ.get("MEETING_GLOSSARY_URL")
        or getattr(config, "glossary_url", None)
    )

    # ── 解析任務 DB（僅 --job-id 時用）────────────────────────────────────
    job_repo = None
    explicit_job_id = getattr(args, "job_id", None)
    if explicit_job_id is not None:
        jobs_db: str | None = getattr(args, "jobs_db", None) or getattr(config, "jobs_db", None)
        if not jobs_db:
            _default_jobs = Path.home() / ".local" / "share" / "meeting-stt" / "jobs.db"
            jobs_db = f"sqlite:///{_default_jobs}"
        try:
            from pipeline.glossary.repo import open_job_repo  # noqa: PLC0415
            job_repo = open_job_repo(jobs_db)
            # 讀取 llm_corrected_text
            job_record = job_repo.get_job(explicit_job_id)
            if job_record is not None and job_record.get("llm_fusion_applied") != 1:
                if not getattr(args, "json_output", False):
                    print(
                        f"警告：任務 {explicit_job_id} 沒有 LLM 融合紀錄，不量測 llm 階段",
                        file=sys.stderr,
                    )
            elif job_record is not None:
                llm_raw = job_record.get("llm_corrected_text")
                if llm_raw:
                    import json as _json  # noqa: PLC0415
                    llm_texts = _json.loads(llm_raw)
                    if isinstance(llm_texts, dict):
                        ordered = sorted(llm_texts.items(), key=lambda kv: int(kv[0]))
                        transcript_paragraphs = [v for _, v in ordered]
        except Exception as exc:
            if not getattr(args, "json_output", False):
                print(f"警告：任務 DB 讀取失敗：{exc}", file=sys.stderr)

    # ── 開啟詞庫 Repo（可選）──────────────────────────────────────────────
    glossary_repo = None
    if glossary_url:
        try:
            from pipeline.glossary.repo import open_glossary_repo  # noqa: PLC0415
            glossary_repo = open_glossary_repo(glossary_url)
        except Exception as exc:
            if not getattr(args, "json_output", False):
                print(f"警告：詞庫 Repository 開啟失敗：{exc}，跳過命中率計算", file=sys.stderr)

    # ── 決定輸出路徑 ──────────────────────────────────────────────────────
    from pipeline.eval import allocate_eval_path  # noqa: PLC0415
    output_path = allocate_eval_path(raw_asr_path, getattr(args, "output", None))

    domain = getattr(args, "domain", None) or "資安"
    json_output: bool = getattr(args, "json_output", False)

    # ── 執行量測 ──────────────────────────────────────────────────────────
    try:
        report = run_eval(
            raw_asr,
            gold_text,
            glossary_repo=glossary_repo,
            job_repo=job_repo,
            transcript_paragraphs=transcript_paragraphs,
            domain=domain,
            raw_asr_path=str(raw_asr_path),
        )
    except Exception as exc:
        if glossary_repo is not None:
            try:
                glossary_repo.close()
            except Exception:
                pass
        if job_repo is not None:
            try:
                job_repo.close()
            except Exception:
                pass
        parser.error(f"量測失敗：{exc}")
    finally:
        if glossary_repo is not None:
            try:
                glossary_repo.close()
            except Exception:
                pass
        if job_repo is not None:
            try:
                job_repo.close()
            except Exception:
                pass

    # ── 寫入報告 JSON ─────────────────────────────────────────────────────
    report_dict = report.to_dict()
    output_path.write_text(
        __import__("json").dumps(report_dict, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # ── 輸出 ─────────────────────────────────────────────────────────────
    if json_output:
        _emit_json({"report_path": str(output_path), "stages": [s.stage for s in report.stages]})
    else:
        # 人類可讀表格
        print(f"報告已寫入：{output_path}", file=sys.stderr)
        print(f"{'階段':<20} {'CER':>8} {'命中率':>8} {'命中/總數':>12}", flush=True)
        print("-" * 55, flush=True)
        for stage in report.stages:
            print(
                f"{stage.stage:<20} {stage.cer:>8.3f} {stage.term_hit_rate:>8.3f}"
                f" {stage.term_hits:>5}/{stage.term_total:<6}",
                flush=True,
            )

    return 0


# ── serve 子指令 ─────────────────────────────────────────────────────────────


def _build_serve_parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    p = sub.add_parser(
        "serve",
        help="啟動 HTTP 審閱 API（FastAPI + uvicorn）",
        description=(
            "在本機啟動 FastAPI 審閱 API，提供任務管理、逐段審閱與詞庫查詢端點。\n"
            "預設只綁 127.0.0.1（loopback）；非 loopback 位址需設定 SERVICE_API_KEY。"
        ),
    )
    p.add_argument("--host", default="127.0.0.1", help="監聽位址（預設：127.0.0.1）")
    p.add_argument("--port", type=int, default=8765, help="監聽埠（預設：8765）")
    p.add_argument("--glossary-url", metavar="URL", help="詞庫 DB URL（sqlite:///... 或 postgresql://...）")
    p.add_argument("--jobs-db", metavar="PATH", help="本機任務 DB URL（sqlite:///...）")
    p.add_argument("--config", type=Path, metavar="TOML", help="設定檔路徑")
    p.add_argument("--domain", metavar="TAG", help="詞庫領域標籤（預設讀設定檔，再退到 資安）")
    p.add_argument("--jobs-base-dir", type=Path, metavar="DIR", help="API 任務輸出根目錄（預設：~/.local/share/meeting-stt/jobs/）")
    p.add_argument(
        "--cors-origins",
        action="append",
        metavar="ORIGINS",
        help="額外允許跨來源存取的來源（逗號分隔或重複指定）",
    )
    p.add_argument(
        "--static-dir",
        type=Path,
        metavar="DIR",
        help="打包後的前端靜態資源目錄（支援單頁應用路由回退）",
    )
    return p


def _run_serve(args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    """執行 ``meeting serve``：啟動 FastAPI 審閱 API。"""
    from pipeline.review_api import run_server  # noqa: PLC0415

    raw_cors: list[str] | None = getattr(args, "cors_origins", None)
    cors_origins: list[str] | None = None
    if raw_cors:
        cors_origins = [
            item.strip()
            for entry in raw_cors
            for item in entry.split(",")
            if item.strip()
        ]

    run_server(
        host=args.host,
        port=args.port,
        glossary_url=getattr(args, "glossary_url", None),
        jobs_db_url=getattr(args, "jobs_db", None),
        config_path=getattr(args, "config", None),
        domain=getattr(args, "domain", None),
        jobs_base_dir=getattr(args, "jobs_base_dir", None),
        cors_origins=cors_origins,
        static_dir=getattr(args, "static_dir", None),
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meeting",
        description=(
            "會議錄音處理工具\n\n"
            "子指令：\n"
            "  import-raw   從 raw_asr.json 產生字幕、逐字稿與引擎比對報告\n"
            "  summarize    根據既有逐字稿產生總結\n"
            "  transcribe   多引擎轉錄（mlx-whisper；含 LLM 融合校正）\n"
            "  learn        解析人工修改後的逐字稿，回寫已驗證別名至詞庫（軌道 B）\n"
            "  eval         以正確稿量測各階段 CER 與專業詞命中率（Ticket 17）\n"
            "  serve        啟動 HTTP 審閱 API（FastAPI + uvicorn）\n"
            "  desktop      啟動跨平台桌面工作台啟動器與系統匣\n"
            "  glossary     詞庫管理"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="subcommand", metavar="<子指令>")
    _build_import_raw_parser(sub)
    _build_summarize_parser(sub)
    _build_learn_parser(sub)
    _build_transcribe_parser(sub)
    _build_eval_parser(sub)
    _build_serve_parser(sub)
    _build_desktop_parser(sub)
    _build_glossary_parser(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()

    # 特別處理 glossary 與 desktop：把剩餘引數交給各自獨立 CLI
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "glossary":
        from pipeline.glossary.cli import main as glossary_main

        return glossary_main(argv[1:])
    if argv and argv[0] == "desktop":
        from pipeline.desktop.launcher import main as desktop_main

        return desktop_main(argv[1:])

    args = parser.parse_args(argv)
    if args.subcommand is None:
        parser.print_help(sys.stderr)
        return 2

    if args.subcommand == "import-raw":
        # 找到對應的 subparser 以便呼叫 parser.error
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "import-raw":
                    sub_parser = p
                    break
        return _run_import_raw(args, sub_parser or parser)

    if args.subcommand == "summarize":
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "summarize":
                    sub_parser = p
                    break
        return _run_summarize(args, sub_parser or parser)

    if args.subcommand == "transcribe":
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "transcribe":
                    sub_parser = p
                    break
        return _run_transcribe(args, sub_parser or parser)

    if args.subcommand == "learn":
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "learn":
                    sub_parser = p
                    break
        return _run_learn(args, sub_parser or parser)

    if args.subcommand == "eval":
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "eval":
                    sub_parser = p
                    break
        return _run_eval(args, sub_parser or parser)

    if args.subcommand == "serve":
        sub_parser = None
        for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
            for name, p in action.choices.items():
                if name == "serve":
                    sub_parser = p
                    break
        return _run_serve(args, sub_parser or parser)

    # glossary は上で処理済み
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
