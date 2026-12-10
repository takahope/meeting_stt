"""Mac 本機會議錄音轉字幕、逐字稿與會議總結 CLI。

相容入口：meeting_pipeline.py <錄音> 與 --summarize-only 保留為 transcribe/summarize 的相容入口。
"""
import argparse
import sys
from pathlib import Path

from pipeline.aligner import assign_speakers, chunk_subtitles
from pipeline.asr import transcribe_words
from pipeline.audio import SUPPORTED_EXTENSIONS, normalized_audio_wav
from pipeline.config import load_config
from pipeline.diarization import diarize_speakers
from pipeline.exporters import export_srt, export_transcript_md
from pipeline.outputs import allocate_output_set, summary_path_for
from pipeline.speakers import parse_display_names, unknown_labels
from pipeline.summarizer import generate_meeting_summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mac 本機會議錄音轉字幕、逐字稿與會議總結")
    parser.add_argument("audio_path", nargs="?", type=Path, help="會議錄音（.m4a/.mp3/.mp4/.wav）")
    parser.add_argument("--summarize-only", type=Path, metavar="TRANSCRIPT", help="只根據既有逐字稿重新產生會議總結")
    parser.add_argument("--num-speakers", type=int)
    parser.add_argument("--min-speakers", type=int)
    parser.add_argument("--max-speakers", type=int)
    parser.add_argument("--speakers", help='顯示名稱，例如 "SPEAKER_00=王經理,SPEAKER_01=李工程師"')
    parser.add_argument("--agy-model")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--hf-token")
    parser.add_argument("-l", "--language", help="錄音主要語言代碼（例如 zh, en, ja；或 auto 自動偵測，預設為 zh）")
    parser.add_argument("--no-summary", action="store_true", help="不呼叫 LLM，逐字稿不離開本機")
    # ── 新增旗標 ──────────────────────────────────────────────────────────────
    parser.add_argument("--config", type=Path, metavar="TOML", help="設定檔路徑（預設依序讀 ./meeting_stt.toml 或 ~/.config/meeting-stt/config.toml）")
    parser.add_argument("--llm", metavar="SPEC", help="LLM Provider 規格（例如 agy、claude、local:/path.gguf）")
    parser.add_argument("--correction-llm", metavar="SPEC", help="融合校正專用 Provider（本 ticket 只驗證，融合為後續 ticket）")
    parser.add_argument("--summary-llm", metavar="SPEC", help="總結專用 Provider（覆寫 --llm）")
    parser.add_argument("--local-only", action="store_true", help="隱私模式：拒絕所有 cloud Provider（使用前確認已設定 local Provider）")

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

    # ── 載入設定檔並合併 CLI 旗標 ──────────────────────────────────────────
    try:
        config = load_config(args.config)
    except ValueError as exc:
        parser.error(str(exc))

    # agy_model：CLI 優先，其次設定檔
    if args.agy_model is None:
        args.agy_model = config.agy_model

    # 決定 privacy
    args.privacy = "local-only" if args.local_only else (config.privacy or "allow-cloud")

    # ── 決定各 LLM 的有效規格，以及是否為「明確指定」 ───────────────────────
    # 明確指定：CLI --llm／--summary-llm／--correction-llm 或設定檔中有對應鍵
    _summary_llm_explicit = False
    effective_summary_llm: str | None = None
    if args.summary_llm is not None:
        effective_summary_llm = args.summary_llm
        _summary_llm_explicit = True
    elif args.llm is not None:
        effective_summary_llm = args.llm
        _summary_llm_explicit = True
    elif config.summary_llm is not None:
        effective_summary_llm = config.summary_llm
        _summary_llm_explicit = True
    elif config.llm is not None:
        effective_summary_llm = config.llm
        _summary_llm_explicit = True
    # else: 內建預設 agy，不視為明確指定

    _correction_llm_explicit = False
    effective_correction_llm: str | None = None
    if args.correction_llm is not None:
        effective_correction_llm = args.correction_llm
        _correction_llm_explicit = True
    elif config.correction_llm is not None:
        effective_correction_llm = config.correction_llm
        _correction_llm_explicit = True
    elif config.llm is not None and not _summary_llm_explicit:
        # llm 設定檔也影響 correction_llm，但只在未設定明確 correction 時
        effective_correction_llm = config.llm
        _correction_llm_explicit = True

    # ── 驗證規格字串合法性 & 隱私開關 ──────────────────────────────────────
    from pipeline.llm.registry import parse_provider

    # 驗證所有明確指定的 Provider 規格，並在 local-only 下拒絕 cloud Provider
    _providers_to_check: list[tuple[str, str]] = []
    if _summary_llm_explicit and effective_summary_llm:
        _providers_to_check.append(("--summary-llm / --llm", effective_summary_llm))
    if _correction_llm_explicit and effective_correction_llm:
        _providers_to_check.append(("--correction-llm", effective_correction_llm))

    for flag_name, spec in _providers_to_check:
        try:
            p = parse_provider(spec)
        except ValueError as exc:
            parser.error(str(exc))
        if args.privacy == "local-only" and p.locality == "cloud":
            parser.error(
                f"--local-only 模式下不能使用雲端 Provider（{flag_name}={spec}）；"
                f"請改用 local: 或 openai-compat:http://localhost:... 等本機 Provider"
            )

    # 儲存有效設定供 run_pipeline 使用
    args._effective_summary_llm = effective_summary_llm
    args._summary_llm_explicit = _summary_llm_explicit

    return args


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def run_pipeline(args: argparse.Namespace) -> int:
    from pipeline.llm.registry import parse_provider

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
            provider = parse_provider(args._effective_summary_llm)
            ok = generate_meeting_summary(transcript, summary_path_for(transcript), provider=provider)
        else:
            ok = generate_meeting_summary(transcript, summary_path_for(transcript), agy_model=args.agy_model)
        return 0 if ok else 1

    output_dir = args.output_dir or args.audio_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = allocate_output_set(output_dir, args.audio_path.stem)

    _log("[1/4] 正規化音訊")
    with normalized_audio_wav(args.audio_path) as wav_path:
        _log("[2/4] 語音辨識（mlx-whisper）")
        words = transcribe_words(wav_path, language=args.language or "zh")
        _log("[2/4] 說話者辨識（pyannote）")
        turns = diarize_speakers(
            wav_path,
            hf_token=args.hf_token,
            num_speakers=args.num_speakers,
            min_speakers=args.min_speakers,
            max_speakers=args.max_speakers,
        )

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

    _log("[4/4] 會議總結")
    if args._effective_summary_llm:
        provider = parse_provider(args._effective_summary_llm)
        ok = generate_meeting_summary(outputs.transcript, outputs.summary, provider=provider)
    else:
        ok = generate_meeting_summary(outputs.transcript, outputs.summary, agy_model=args.agy_model)
    if ok:
        _log(f"已輸出 {outputs.summary}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    return run_pipeline(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
