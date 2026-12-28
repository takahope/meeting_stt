"""Mac 本機會議錄音轉字幕、逐字稿與會議總結 CLI（相容入口）。

相容入口：``meeting_pipeline.py <錄音>`` 與 ``--summarize-only`` 保留為
``meeting transcribe``／``meeting summarize`` 的相容入口（單引擎 mlx-whisper + pyannote 路徑）。
LLM/隱私參數解析統一使用 ``pipeline.cli.add_llm_args``／``pipeline.cli.resolve_llm_args``。
"""
import argparse
import sys
from pathlib import Path

from pipeline.aligner import assign_speakers, chunk_subtitles
from pipeline.asr import transcribe_words
from pipeline.audio import SUPPORTED_EXTENSIONS, normalized_audio_wav
from pipeline.cancellation import CancelledError, CancelToken, sigint_cancel_scope
from pipeline.cli import add_llm_args, resolve_llm_args
from pipeline.diarization import diarize_speakers

from pipeline.exporters import export_srt, export_transcript_md
from pipeline.outputs import allocate_output_set, summary_path_for
from pipeline.speakers import parse_display_names, unknown_labels
from pipeline.summarizer import generate_meeting_summary, run_cli_summary

_DEFAULT_GENERATE_MEETING_SUMMARY = generate_meeting_summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mac 本機會議錄音轉字幕、逐字稿與會議總結（相容入口）")
    parser.add_argument("audio_path", nargs="?", type=Path, help="會議錄音（.m4a/.mp3/.mp4/.wav）")
    parser.add_argument("--summarize-only", type=Path, metavar="TRANSCRIPT", help="只根據既有逐字稿重新產生會議總結")
    parser.add_argument("--num-speakers", type=int)
    parser.add_argument("--min-speakers", type=int)
    parser.add_argument("--max-speakers", type=int)
    parser.add_argument("--speakers", help='顯示名稱，例如 "SPEAKER_00=王經理,SPEAKER_01=李工程師"')
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--hf-token")
    parser.add_argument("-l", "--language", help="錄音主要語言代碼（例如 zh, en, ja；或 auto 自動偵測，預設為 zh）")
    parser.add_argument("--no-summary", action="store_true", help="不呼叫 LLM，逐字稿不離開本機")
    # ── LLM/隱私旗標（共用 helper：加入 --config, --llm, --summary-llm, --local-only, --agy-model）
    # 保留 --correction-llm 以免舊呼叫者出錯（只驗證，不做融合）
    parser.add_argument("--correction-llm", metavar="SPEC", help="融合校正專用 Provider（預留，融合為後續 ticket）")
    add_llm_args(parser)

    args = parser.parse_args(argv)

    # ── 基本互斥驗證 ─────────────────────────────────────────────────────────
    if (args.audio_path is None) == (args.summarize_only is None):
        parser.error("必須擇一提供 audio_path 或 --summarize-only")
    if args.summarize_only is not None:
        audio_only = [
            args.num_speakers, args.min_speakers, args.max_speakers,
            args.speakers, args.output_dir, args.hf_token, args.language,
        ]
        if args.no_summary or any(v is not None for v in audio_only):
            parser.error("--summarize-only 只能搭配 --agy-model、--llm、--summary-llm、--config 或 --local-only")
    else:
        if args.audio_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            parser.error(f"不支援的錄音格式：{args.audio_path.suffix}（支援 {', '.join(sorted(SUPPORTED_EXTENSIONS))}）")
        if not args.audio_path.is_file():
            parser.error(f"找不到錄音：{args.audio_path}")
    if args.num_speakers is not None and (args.min_speakers is not None or args.max_speakers is not None):
        parser.error("--num-speakers 不可與 --min-speakers/--max-speakers 併用")
    for value in (args.num_speakers, args.min_speakers, args.max_speakers):
        if value is not None and value < 1:
            parser.error("說話者人數必須 >= 1")
    if args.min_speakers is not None and args.max_speakers is not None and args.min_speakers > args.max_speakers:
        parser.error("--min-speakers 不可大於 --max-speakers")
    try:
        args.display_names = parse_display_names(args.speakers)
    except ValueError as exc:
        parser.error(str(exc))

    # ── 共用 LLM/隱私參數解析 ────────────────────────────────────────────────
    effective_summary_llm, _summary_llm_explicit = resolve_llm_args(args, parser)

    # 額外驗證：--correction-llm（若有）的隱私限制
    if getattr(args, "correction_llm", None):
        from pipeline.llm.registry import parse_provider
        try:
            p = parse_provider(args.correction_llm)
        except ValueError as exc:
            parser.error(str(exc))
        if args.privacy == "local-only" and p.locality == "cloud":
            parser.error(
                f"--local-only 模式下不能使用雲端 Provider（--correction-llm={args.correction_llm}）"
            )

    # 儲存有效設定供 run_pipeline 使用
    args._effective_summary_llm = effective_summary_llm
    args._summary_llm_explicit = _summary_llm_explicit

    return args


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def run_pipeline(args: argparse.Namespace) -> int:
    from pipeline.config import load_config
    from pipeline.llm.registry import parse_provider

    token = CancelToken()
    legacy_fn = (
        None
        if generate_meeting_summary is _DEFAULT_GENERATE_MEETING_SUMMARY
        else generate_meeting_summary
    )

    def _build_summary_provider():
        profiles = load_config(getattr(args, "config", None)).providers
        return parse_provider(args._effective_summary_llm, purpose="summary", profiles=profiles,
                              **({"summary_options": args.summary_options} if args.summary_options else {}))

    with sigint_cancel_scope(token):
        try:
            if args.summarize_only is not None:
                transcript = args.summarize_only
                if not transcript.is_file():
                    _log(f"找不到逐字稿：{transcript}")
                    return 1

                # local-only + 未明確指定 Provider → 跳過
                if args.privacy == "local-only" and not args._summary_llm_explicit:
                    _log("注意：--local-only 模式下未設定本機 Provider，跳過總結（已保留逐字稿）")
                    return 0

                if args._effective_summary_llm:
                    provider = _build_summary_provider()
                    res = run_cli_summary(
                        transcript,
                        summary_path_for(transcript),
                        provider=provider,
                        cancel_token=token,
                        legacy_fn=legacy_fn,
                    )
                else:
                    res = run_cli_summary(
                        transcript,
                        summary_path_for(transcript),
                        agy_model=args.agy_model,
                        cancel_token=token,
                        legacy_fn=legacy_fn,
                    )
                if res.cancelled:
                    _log("[summary] 已手動停止，保留既成檔案")
                    return 130
                return 0 if res.ok else 1

            output_dir = args.output_dir or args.audio_path.parent
            output_dir.mkdir(parents=True, exist_ok=True)
            outputs = allocate_output_set(output_dir, args.audio_path.stem)

            _log("[1/4] 正規化音訊")
            with normalized_audio_wav(args.audio_path, cancel_token=token) as wav_path:
                token.raise_if_cancelled()
                _log("[2/4] 語音辨識（mlx-whisper）")
                words = transcribe_words(wav_path, language=args.language or "zh")
                token.raise_if_cancelled()
                _log("[2/4] 說話者辨識（pyannote）")
                turns = diarize_speakers(
                    wav_path,
                    hf_token=args.hf_token,
                    num_speakers=args.num_speakers,
                    min_speakers=args.min_speakers,
                    max_speakers=args.max_speakers,
                )

            token.raise_if_cancelled()
            _log("[3/4] 對齊與匯出")
            cues = chunk_subtitles(assign_speakers(words, turns))
            for label in unknown_labels(args.display_names, {cue.speaker for cue in cues}):
                _log(f"警告：--speakers 指定的 {label} 不存在於本次錄音的說話者標籤中，已忽略")
            export_srt(cues, outputs.srt, args.display_names)
            export_transcript_md(cues, outputs.transcript, args.display_names)
            _log(f"已輸出 {outputs.srt}\n已輸出 {outputs.transcript}")

            if args.no_summary:
                return 0

            # local-only + 未明確指定 Provider → 跳過總結（不視為錯誤）
            if args.privacy == "local-only" and not args._summary_llm_explicit:
                _log("注意：--local-only 模式下未設定本機 Provider，跳過總結（已保留字幕與逐字稿）")
                return 0

            token.raise_if_cancelled()
            _log("[4/4] 會議總結")
            if args._effective_summary_llm:
                provider = _build_summary_provider()
                res = run_cli_summary(
                    outputs.transcript,
                    outputs.summary,
                    provider=provider,
                    cancel_token=token,
                    legacy_fn=legacy_fn,
                )
            else:
                res = run_cli_summary(
                    outputs.transcript,
                    outputs.summary,
                    agy_model=args.agy_model,
                    cancel_token=token,
                    legacy_fn=legacy_fn,
                )
            if res.cancelled:
                _log("已手動停止，保留既成輸出")
                return 130
            if res.ok:
                _log(f"已輸出 {outputs.summary}")
            return 0 if res.ok else 1
        except (CancelledError, KeyboardInterrupt):
            token.cancel()
            _log("已手動停止，保留既成輸出")
            return 130


def main(argv: list[str] | None = None) -> int:
    if sys.platform != "darwin":
        _log(
            "錯誤：舊版相容入口 meeting_pipeline.py 僅支援 macOS Apple Silicon（MLX）。\n"
            "請改用跨平台入口：meeting CLI（例如 meeting transcribe / meeting summarize）或 meeting serve。"
        )
        return 1
    return run_pipeline(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
