# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A single-CLI batch pipeline for Apple Silicon Macs: a finished meeting recording → speaker-labelled `.srt` + `_transcript.md` (fully local, mlx-whisper + pyannote on MPS) → `_summary.md` via the Antigravity CLI (`agy -p`, cloud). User-facing strings, docs, and comments are in Traditional Chinese; keep it that way.

Source of truth for behaviour: `docs/specs/2026-10-19-mlx-pyannote-meeting-pipeline-design.md` (spec), `docs/plans/...` (implementation plan, "if you deviate, change the tests first"), `GLOSSARY.md` (domain terms — use them: Recording, Word, Speaker Turn, Speaker Label, Display Name, Cue, Text Unit, Transcript, Summary). Work is tracked as tickets in `.scratch/meeting-pipeline/issues/` with status in `.scratch/progress.md`; tickets 01 (Mac env spike for mlx-whisper/pyannote) and 10 (Mac smoke test + README) are still open.

**In-flight redesign (2026-12-10):** `docs/specs/2026-12-10-multi-asr-self-evolving-glossary-design.md` supersedes the old spec's ASR/alignment/data-flow sections — Mac and Colab share this package; diarize → ≤28 s Segments → N Engines → batched LLM fusion with a shared PostgreSQL glossary; pluggable LLM Providers behind a `local-only` privacy switch (ADR 0002). Tickets in `.scratch/multi-asr-glossary/issues/`. The repo is **public**: `colab/` tracks only `stt.ipynb` and `prompt.md`; never commit transcripts, reports, or docx.

## Commands

```bash
brew install ffmpeg
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # unit tests only (any platform)
pip install -e ".[mac,dev]"      # + mlx, mlx-whisper, torch, pyannote.audio

pytest                            # all tests; the mac smoke test auto-skips
pytest tests/test_aligner.py -v   # one file
pytest tests/test_text.py::test_name   # one test
MEETING_SMOKE_AUDIO=/path/short.m4a pytest -m mac   # real-model end-to-end (macOS only)

python meeting_pipeline.py meeting.m4a [--speakers "SPEAKER_00=王經理"] [--num-speakers N] [-l zh|en|ja|auto] [--no-summary]
python meeting_pipeline.py --summarize-only out/meeting_transcript.md [--agy-model "..."]

# meeting umbrella CLI (ticket 04+, 13)
meeting import-raw raw_asr.json [--output-dir DIR] [--timing-engine cohere] [--speakers "SPEAKER_00=王經理"] [-l zh] [--no-summary] [--json] [--summary-llm SPEC] [--local-only] [--correction-llm SPEC] [--glossary-url URL] [--jobs-db sqlite:///path] [--domain 資安] [--no-correction] [--docx]
meeting summarize out/meeting_transcript.md [--summary-llm SPEC] [--local-only]
meeting transcribe meeting.m4a [--speakers "..."] [--num-speakers N] [-l zh] [--no-summary] [--engines cohere,breeze,qwen3] [--timing-engine cohere] [--diarization nemotron3] [--engine-concurrency 3] [--asr-prompts asr_prompts.json] [--correction-llm SPEC] [--glossary-url URL] [--jobs-db sqlite:///path] [--domain 資安] [--no-correction] [--docx]  # Mac 多引擎路徑（ticket 16）
meeting learn out/meeting_transcript.md [--json] [--glossary-url URL] [--jobs-db PATH] [--domain 資安] [--job-id UUID]  # 軌道 B 人工回寫（ticket 14）
meeting learn raw_asr.json --reference gold.txt [--terms-only] [--review-output PATH] [--json] [--glossary-url URL] [--jobs-db PATH] [--domain 資安]  # 從正確稿挖別名（ticket 18）
meeting eval raw_asr.json --reference gold.txt [--transcript X_transcript.md | --job-id UUID] [--glossary-url URL] [--jobs-db PATH] [--domain 資安] [--json] [--output PATH]  # 正確稿量測 CER 與命中率（ticket 17）
meeting serve [--host 127.0.0.1] [--port 8765] [--glossary-url URL] [--jobs-db sqlite:///path] [--config TOML] [--domain 資安] [--jobs-base-dir DIR]  # HTTP 審閱 API（ticket 15；需 pip install -e ".[serve]"）
meeting glossary import seeds/資安.csv        # delegates to pipeline.glossary.cli
meeting glossary --url URL --domain 資安 apply-review X_alias_review.md  # 套用 learn --reference 產生的審查檔勾選（ticket 22）

# 網頁前端（web/：React + Vite + Tailwind + TanStack Query；未帶 --static-dir 時 meeting serve 自動託管 web/dist/）
cd web && npm ci && npm run gen:api && npm run build   # 從 docs/api/openapi.json 產生 schema.d.ts 並打包 web/dist/
cd web && npm run dev                                  # 開發模式（Vite 代理 /api 與 /health 至 127.0.0.1:8765）
cd web && npm test                                     # Vitest + Testing Library + MSW 單元測試（含 schema 同步檢查）
cd web && npm run test:e2e                             # Playwright E2E（打真實 meeting serve + MEETING_E2E_FAKE_TRANSCRIBE）
```

Web routes: one-click layer `/` & `/m/:id` (upload recordings, stage progress, summary/transcript/speaker rename); studio `/studio/...` (dashboard, jobs, segment review, eval/learn, glossary, maintenance, `/studio/settings/pipeline`, `/studio/settings/llm` with `openai-compat` & `llama-server` kinds + `effective_locality` vs `locality` override semantics, and `/studio/system` with `llama-server` warmup/stop).

On the Mac use Homebrew `python3.12` (system Python is 3.9). **Ticket 16 (2026-12-10)** updated `mac` extras to the M0 §6.2 set — all old version caps (`torch<2.6`, `torchaudio<2.6`, `huggingface_hub<1.0`, `speechbrain<1.1`, `pyannote.audio<4`) have been **removed**; the new required set is `mlx`, `mlx-whisper`, `mlx-audio`, `qwen3-asr-mlx`, `torch>=2.15`, `torchaudio>=2.11`, `transformers>=5.27`, `huggingface_hub>=2.6`, `pyannote.audio>=4.2`, `accelerate`, `soundfile`. pyannote 4.x uses `token=` (not deprecated `use_auth_token=`) and defaults to `pyannote/speaker-diarization-community-1`; users must accept its HuggingFace terms. The legacy path (`meeting_pipeline.py` / `pipeline/diarization.py`) also updated to community-1 model and pyannote 4 API. For the new multi-engine path, diarization defaults to `nemotron3` (Nemotron-3-Diarization, MPS, no HF_TOKEN needed). See `docs/notes/2026-12-10-m0-mac-engine-findings.md` for version details.

## Architecture

`meeting_pipeline.py` does arg validation (bad input → `parser.error`, exit 2, before any output dir is created) and orchestrates the `pipeline/` modules in order:

1. `audio.normalized_audio_wav` — context manager; FFmpeg → 16 kHz mono s16le temp WAV shared by both engines, deleted on every exit path.
2. `asr.transcribe_words` then `diarization.diarize_speakers` — run **sequentially**, and each must free its model afterwards (MLX `ModelHolder` reset + `clear_cache`; pyannote `del` + `torch.mps.empty_cache`). Heavy imports (`mlx_whisper`, `torch`, `pyannote`) are lazy inside `_call_*`/`_load_*`/`_release_*` helpers so the package imports on non-Macs; tests patch these helpers (see `tests/test_engines.py`). ASR drops whole segments matching `hallucination.HALLUCINATION_PHRASES`, converts each word with OpenCC `s2twp`, and merges English subword pieces (with `language="zh"`, Whisper emits `'AP','I'`; only a leading space marks a new English word) so each Word is a whole English word.
3. `aligner.assign_speakers` (word-level: max overlap, ties → earlier turn; zero overlap → nearest by midpoint; no turns → `SPEAKER_00`) → `aligner.chunk_subtitles` (split on speaker change, gap > 1.2 s, > 28 Text Units, > 6 s; min display 0.8 s without overlapping the next cue) → `exporters` (SRT ≤ 2 lines split at 14 units; transcript paragraphs per speaker ≤ 60 s). Text Units and CJK/English spacing live in `text.py`.
4. `summarizer.generate_meeting_summary` — returns bool, never raises for agy failures.

Data types are frozen dataclasses in `models.py`. Speaker Labels are used for all alignment/chunking; Display Names (`--speakers`) are applied only at export time.

## Invariants that are easy to break

- **Never overwrite outputs.** `outputs.allocate_output_set` picks a `<stem>_N` suffix so that none of srt/transcript/summary exist; `summary_path_for` picks `_summary_N.md` for reruns. `--summarize-only` requires a `*_transcript.md` filename.
- **No empty/partial summary file.** Summary is written to `.tmp` then `os.replace`d. On any failure, keep srt/transcript, print the reason plus a pasteable rerun command (absolute `sys.executable` + absolute CLI path) to stderr, exit 1.
- **agy quirks** (`docs/notes/2026-10-19-agy-findings.md`): `agy -p` ignores stdin, so the transcript goes in the argv prompt with `stdin=DEVNULL`; prompts > 100,000 bytes are refused; `--print-timeout 5m` must be explicit (default is no timeout); empty stdout with exit 0 is a failure (tool permission denied); don't use `--mode plan`.
- **Privacy** (ADR 0001): everything except the summary step is local; `--no-summary` keeps the transcript on-device. Recordings and outputs are gitignored — never commit meeting content.

## Agent skills

### Issue tracker

本機 Markdown 檔案，存於 `.scratch/<feature-slug>/`。詳見 `docs/agents/issue-tracker.md`。

### Triage labels

採用預設 5 個角色標籤（`needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`、`wontfix`）。詳見 `docs/agents/triage-labels.md`。

### Domain docs

single-context（根目錄 `GLOSSARY.md` 與 `docs/adr/`）。詳見 `docs/agents/domain.md`。
