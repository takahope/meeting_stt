"""會議總結產生器。

提示詞範本為 ``pipeline/prompts/summary.md`` 和本機草稿用的 ``summary_qwen4.md``。
``generate_meeting_summary``／``run_meeting_summary`` 一律透過 Provider 介面呼叫 LLM，
預設建立 ``AgyProvider``（agy CLI）。
"""
from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken
    from pipeline.llm.base import Provider
    from pipeline.llm.retry import AttemptProgress, RetryPolicy

# agy 1.4.2 實測（docs/notes/2026-10-19-agy-findings.md）：
# - 預設不設逾時，必須明確指定 --print-timeout
# - 不會把 stdin 當作提示詞內容，逐字稿只能放進提示詞（argv）
# - --mode plan 會產出實作計畫檔而不是摘要，不使用
AGY_PRINT_TIMEOUT = "5m"

# Linux 單一命令列參數上限為 128KiB；保留餘裕（與 AgyProvider.max_prompt_bytes 保持一致）
MAX_PROMPT_BYTES = 100_000

_CLI_PATH = Path(__file__).resolve().parents[1] / "meeting_pipeline.py"


@dataclass(frozen=True)
class SummaryResult:
    """``run_meeting_summary`` 的結構化執行結果。"""

    ok: bool
    cancelled: bool = False
    error: str | None = None
    attempts: int = 0


def build_agy_prompt(transcript_text: str) -> str:
    """建立總結提示詞（從 pipeline/prompts/summary.md 讀取範本）。"""
    from pipeline.prompts import render
    return render("summary.md", transcript_text=transcript_text)


def build_agy_command(transcript_text: str, agy_model: str | None = None) -> list[str]:
    cmd = ["agy", "-p", build_agy_prompt(transcript_text), "--print-timeout", AGY_PRINT_TIMEOUT]
    if agy_model:
        cmd += ["--model", agy_model]
    return cmd


def format_rerun_command(
    transcript_path: Path,
    agy_model: str | None = None,
    provider_spec: str | None = None,
    options: dict | None = None,
) -> str:
    cmd = [sys.executable, str(_CLI_PATH), "--summarize-only", str(transcript_path.resolve())]
    if provider_spec is not None:
        cmd += ["--summary-llm", provider_spec]
    elif agy_model:
        cmd += ["--agy-model", agy_model]
    if options:
        import json
        if "method" in options:
            cmd += ["--summary-method", options["method"]]
        if "low_temperature" in options:
            cmd.append("--low-temperature" if options["low_temperature"] else "--no-low-temperature")
        if "sampling" in options:
            cmd += ["--summary-sampling", json.dumps(options["sampling"])]
    return shlex.join(cmd)


def run_meeting_summary(
    transcript_path: Path,
    summary_path: Path,
    agy_model: str | None = None,
    provider: "Provider | None" = None,
    *,
    cancel_token: "CancelToken | None" = None,
    on_attempt: "Callable[[AttemptProgress], None] | None" = None,
    before_commit: "Callable[[], bool | None] | None" = None,
    retry_policy: "RetryPolicy | None" = None,
) -> SummaryResult:
    """產生會議總結並寫入 summary_path（atomic replace），回傳結構化結果。

    於取得回應後、寫入 ``.tmp`` 與 ``os.replace`` 覆寫目標檔案之前呼叫
    ``before_commit()`` 確認點；若此時已取消（``cancel_token`` 已觸發、
    ``before_commit()`` 回傳 ``False`` 或拋出 ``CancelledError``），
    絕不寫出目標檔並清除任何殘留 ``.tmp``。
    """
    from pipeline.cancellation import CancelledError
    from pipeline.llm.base import ProviderError
    from pipeline.llm.retry import SUMMARY_RETRY_POLICY, invoke_provider_complete

    temp_path = summary_path.with_name(summary_path.name + ".tmp")

    if cancel_token is not None and cancel_token.is_cancelled:
        temp_path.unlink(missing_ok=True)
        return SummaryResult(ok=False, cancelled=True, error="使用者已手動停止處理", attempts=0)

    # 未明確指定 Provider 時，以 AgyProvider 作為預設後端
    # 此路徑的失敗訊息沿用 --agy-model 重跑格式（向後相容）
    _implicit_agy = provider is None
    if _implicit_agy:
        from pipeline.llm.providers.agy import AgyProvider
        provider = AgyProvider(model=agy_model)
        provider_spec: str | None = None  # 重跑指令用 --agy-model
    else:
        agy_model = None  # 明確 Provider 不用 --agy-model
        provider_spec = getattr(provider, "name", None)

    settings = getattr(provider, "summary_settings", None)
    retry_spec = provider.summary_spec if isinstance(settings, dict) else provider_spec
    retry_options = provider.summary_options if isinstance(settings, dict) else None
    checked = (isinstance(settings, dict) and settings.get("method") == "checked") or provider_spec in (
        "qwen4-checked", "qwen4-calibrated")
    transcript_text = transcript_path.read_text(encoding="utf-8")
    if checked or provider_spec in ("qwen4-evidence", "qwen4-topics"):
        prompt = ""
    elif provider_spec in ("qwen4-draft", "qwen4-review"):
        from pipeline.prompts import render
        prompt = render("summary_qwen4.md", transcript_text=transcript_text)
    else:
        prompt = build_agy_prompt(transcript_text)

    if provider.max_prompt_bytes is not None:
        prompt_bytes = len(prompt.encode("utf-8"))
        if prompt_bytes > provider.max_prompt_bytes:
            reason = (
                f"逐字稿過長（提示詞 {prompt_bytes} bytes，"
                f"上限 {provider.max_prompt_bytes}）；請將逐字稿分段後各別總結"
            )
            _fail(reason, transcript_path, agy_model, retry_spec, retry_options)
            return SummaryResult(ok=False, cancelled=False, error=reason, attempts=0)

    attempts_seen = 0

    def _track_attempt(progress: "AttemptProgress") -> None:
        nonlocal attempts_seen
        if progress.retry_in_sec is None:
            attempts_seen = max(attempts_seen, progress.attempt)
        if on_attempt is not None:
            on_attempt(progress)

    effective_policy = retry_policy
    if effective_policy is None and getattr(provider, "locality", None) == "cloud":
        effective_policy = SUMMARY_RETRY_POLICY

    def _complete(user: str, schema: dict | None = None) -> str:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        return invoke_provider_complete(
            provider,
            system="",
            user=user,
            json_schema=schema,
            cancel_token=cancel_token,
            on_attempt=_track_attempt,
            retry_policy=effective_policy,
        )

    review = None
    try:
        evidence = None
        if checked or provider_spec in ("qwen4-evidence", "qwen4-topics"):
            from pipeline.summary_evidence import compose, extract

            if getattr(provider, "locality", None) != "local":
                raise ProviderError("證據模式僅支援本機模型")
            if checked or provider_spec == "qwen4-topics":
                from pipeline.summary_topics import aggregate, extract_segments
                evidence = aggregate(extract_segments(transcript_text, _complete, balance=checked), _complete)
            else:
                evidence = extract(transcript_text, _complete)
            if checked:
                from pipeline.summary_checked import adjudicate, assess
                sections = adjudicate(transcript_text, evidence, assess(transcript_text, _complete))
                summary_text = compose(evidence, _complete, sections=sections)
            else:
                summary_text = compose(evidence, _complete)
        else:
            summary_text = _complete(prompt)
        if checked or provider_spec in ("qwen4-review", "qwen4-evidence", "qwen4-topics"):
            from pipeline.summary_review import review_summary

            review = review_summary(transcript_text, summary_text.strip(), _complete, evidence=evidence)
            summary_text = review.text
    except KeyboardInterrupt:
        temp_path.unlink(missing_ok=True)
        if cancel_token is not None:
            cancel_token.cancel()
        raise
    except CancelledError as exc:
        temp_path.unlink(missing_ok=True)
        return SummaryResult(
            ok=False,
            cancelled=True,
            error=str(exc) or "使用者已手動停止處理",
            attempts=attempts_seen,
        )
    except ProviderError as exc:
        temp_path.unlink(missing_ok=True)
        attempts = getattr(exc, "attempts", None) or attempts_seen or 1
        reason = str(exc)
        _fail(reason, transcript_path, agy_model, retry_spec, retry_options)
        return SummaryResult(ok=False, cancelled=False, error=reason, attempts=attempts)

    attempts_final = attempts_seen or 1
    summary = summary_text.strip()
    if not summary:
        reason = "Provider 沒有輸出任何內容"
        _fail(reason, transcript_path, agy_model, retry_spec, retry_options)
        return SummaryResult(ok=False, cancelled=False, error=reason, attempts=attempts_final)

    if cancel_token is not None and cancel_token.is_cancelled:
        temp_path.unlink(missing_ok=True)
        return SummaryResult(
            ok=False,
            cancelled=True,
            error="使用者已手動停止處理",
            attempts=attempts_final,
        )

    if before_commit is not None:
        try:
            allowed = before_commit()
        except CancelledError as exc:
            temp_path.unlink(missing_ok=True)
            return SummaryResult(
                ok=False,
                cancelled=True,
                error=str(exc) or "使用者已手動停止處理",
                attempts=attempts_final,
            )
        if allowed is False:
            temp_path.unlink(missing_ok=True)
            return SummaryResult(
                ok=False,
                cancelled=True,
                error="使用者已手動停止處理",
                attempts=attempts_final,
            )

    try:
        temp_path.write_text(summary + "\n", encoding="utf-8")
        os.replace(temp_path, summary_path)
    finally:
        temp_path.unlink(missing_ok=True)

    if _implicit_agy:
        from pipeline.summary_method import safe_name
        settings = dict(model=safe_name(agy_model or "agy"), method="standard", low_temperature=False)
    if isinstance(settings, dict):
        import json
        try:
            with summary_path.with_name(summary_path.stem + "_settings.json").open("x", encoding="utf-8") as f:
                json.dump(settings, f, ensure_ascii=False)
        except OSError as exc:
            print(f"[summary] 無法寫入總結設定紀錄：{exc}", file=sys.stderr)
    if review is not None:
        scores = " → ".join(str(r["weighted_total_score"]) for r in review.rounds)
        status = "通過" if review.rounds[review.selected - 1]["pass_to_final"] else "未通過，請覆核"
        print(f"[summary] 本機評審 {scores} 分，選用第 {review.selected} 輪（{status}）",
              file=sys.stderr, flush=True)
        try:
            audit = review.save_audit(summary_path, provider_spec=provider_spec if (provider_spec or "").startswith("qwen4-") else None)
            print(f"[summary] 評審紀錄 {audit}", file=sys.stderr)
        except OSError as exc:
            print(f"[summary] 總結已保存，但評審紀錄寫入失敗：{exc}", file=sys.stderr)
    return SummaryResult(ok=True, cancelled=False, error=None, attempts=attempts_final)


def generate_meeting_summary(
    transcript_path: Path,
    summary_path: Path,
    agy_model: str | None = None,
    provider: "Provider | None" = None,
) -> bool:
    """產生會議總結並寫入 summary_path（atomic replace）。

    Parameters
    ----------
    transcript_path:
        已存在的逐字稿 Markdown 檔案。
    summary_path:
        輸出目標路徑（先寫 .tmp 再 os.replace，確保不留半殘檔）。
    agy_model:
        agy model 名稱；未傳入 provider 時建立預設 AgyProvider（向後相容）。
    provider:
        若指定，使用此 Provider；否則自動建立 AgyProvider(model=agy_model)。

    Returns
    -------
    bool
        成功為 True；任何失敗回傳 False（不拋出例外），並在 stderr 印出
        失敗原因與可貼上的重跑指令。
    """
    return run_meeting_summary(
        transcript_path,
        summary_path,
        agy_model=agy_model,
        provider=provider,
    ).ok


# 供 review_api 等呼叫端偵測測試是否 monkeypatch 了 generate_meeting_summary
_DEFAULT_GENERATE_MEETING_SUMMARY = generate_meeting_summary


def format_summary_attempt_progress(progress: "AttemptProgress") -> str | None:
    """將雲端重試進度格式化為 CLI stderr 輸出字串。"""
    if progress.retry_in_sec is not None:
        sec = progress.retry_in_sec
        sec_str = f"{int(sec)}" if float(sec).is_integer() else f"{sec:.1f}"
        err_part = f"（{progress.last_error}）" if progress.last_error else ""
        return (
            f"[summary] 第 {progress.attempt}/{progress.max_attempts} 次嘗試失敗"
            f"{err_part}，{sec_str} 秒後重試…"
        )
    if progress.max_attempts > 1:
        return f"[summary] 第 {progress.attempt}/{progress.max_attempts} 次嘗試…"
    return None


def run_cli_summary(
    transcript_path: Path,
    summary_path: Path,
    *,
    agy_model: str | None = None,
    provider: "Provider | None" = None,
    cancel_token: "CancelToken | None" = None,
    legacy_fn: Callable[..., bool] | None = None,
    quiet: bool = False,
) -> SummaryResult:
    """CLI 共用總結執行器：輸出重試進度至 stderr，並相容既有 monkeypatch。"""
    if legacy_fn is not None:
        if provider is not None:
            ok = legacy_fn(transcript_path, summary_path, provider=provider)
        else:
            ok = legacy_fn(transcript_path, summary_path, agy_model=agy_model)
        return SummaryResult(ok=bool(ok))

    def _on_attempt(progress: "AttemptProgress") -> None:
        if quiet:
            return
        msg = format_summary_attempt_progress(progress)
        if msg:
            print(msg, file=sys.stderr, flush=True)

    return run_meeting_summary(
        transcript_path,
        summary_path,
        agy_model=agy_model,
        provider=provider,
        cancel_token=cancel_token,
        on_attempt=_on_attempt,
    )


def _fail(
    reason: str,
    transcript_path: Path,
    agy_model: str | None,
    provider_spec: str | None = None,
    options: dict | None = None,
) -> bool:
    print(
        f"[summary] 會議總結失敗：{reason}\n"
        f"已保留字幕與逐字稿。修正後可執行以下指令只重新產生總結：\n"
        f"  {format_rerun_command(transcript_path, agy_model, provider_spec, options)}",
        file=sys.stderr,
    )
    return False
