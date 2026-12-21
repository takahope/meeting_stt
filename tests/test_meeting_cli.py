"""meeting CLI 整合測試（票號 04）。

使用合成 RawAsr fixture 與假 Provider，不依賴 mlx-whisper / pyannote / 外部服務。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pipeline.cli import main
from pipeline.raw_asr import (
    RawAsr,
    RawEngineInfo,
    RawEngineResult,
    RawSegment,
    RawWordResult,
    write_raw_asr,
)

# ── 測試用 fixture ───────────────────────────────────────────────────────────


def _make_raw_asr(
    *,
    recording: str = "meeting.m4a",
    language: str = "zh",
    segments: list[RawSegment] | None = None,
    engines: dict[str, RawEngineInfo] | None = None,
) -> RawAsr:
    """建立最小可用的合成 RawAsr。"""
    if segments is None:
        segments = [
            RawSegment(
                segment_id=1,
                start=0.0,
                end=5.0,
                speaker="SPEAKER_00",
                results={
                    "cohere": RawEngineResult(
                        text="我們確認",
                        words=[
                            RawWordResult(word="我們", start=0.5, end=1.0),
                            RawWordResult(word="確認", start=1.2, end=1.8),
                        ],
                        error=None,
                    )
                },
            )
        ]
    if engines is None:
        engines = {
            "cohere": RawEngineInfo(
                model="cohere-transcribe-2.0",
                runtime="mlx-audio 0.6",
                seconds=10.0,
            )
        }
    return RawAsr(
        recording=recording,
        language=language,
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=segments,
        engines=engines,
    )


def _write_fixture(tmp_path: Path, raw_asr: RawAsr | None = None) -> Path:
    """把合成 RawAsr 寫成 raw_asr.json 並回傳路徑。"""
    if raw_asr is None:
        raw_asr = _make_raw_asr()
    p = tmp_path / "raw_asr.json"
    write_raw_asr(p, raw_asr)
    return p


# ── 快樂路徑 ───────────────────────────────────────────────────────────────────


def test_import_raw_happy_path_creates_outputs(tmp_path: Path, capsys):
    """import-raw 成功：建立 .srt 與 _transcript.md，總結被跳過（--no-summary）。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
        ]
    )

    assert code == 0
    assert (out_dir / "meeting.srt").exists()
    assert (out_dir / "meeting_transcript.md").exists()
    # 總結已跳過
    assert not (out_dir / "meeting_summary.md").exists()

    stderr = capsys.readouterr().err
    assert "已輸出" in stderr


def test_import_raw_with_summary(tmp_path: Path):
    """import-raw + 假 generate_meeting_summary：summary 成功，結束碼 0。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    with patch("pipeline.cli.generate_meeting_summary", return_value=True):
        code = main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
            ]
        )

    assert code == 0
    assert (out_dir / "meeting.srt").exists()
    assert (out_dir / "meeting_transcript.md").exists()


def test_import_raw_display_names_applied(tmp_path: Path):
    """--speakers 顯示名稱正確套用到輸出的 SRT。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
            "--speakers", "SPEAKER_00=王經理",
        ]
    )

    assert code == 0
    srt_text = (out_dir / "meeting.srt").read_text(encoding="utf-8")
    assert "王經理" in srt_text


# ── Timing Engine 失敗降級 ────────────────────────────────────────────────────


def test_import_raw_timing_engine_fallback(tmp_path: Path):
    """Timing Engine 失敗時改用 ensemble 第一個有文字的 Engine，結束碼 1（部分失敗回報）。

    此測試中 cohere 失敗（有 error），breeze 有文字 → 使用 breeze 輸出；cohere 失敗屬於
    部分失敗，依 spec §10.1 結束碼為 1。實際 fallback 路徑由 _pick_segment_text 控制。
    """
    segs = [
        RawSegment(
            segment_id=1,
            start=0.0,
            end=5.0,
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(text=None, words=None, error="timeout"),
                "breeze": RawEngineResult(
                    text="好的沒問題",
                    words=[RawWordResult(word="好的", start=0.5, end=1.0)],
                    error=None,
                ),
            },
        )
    ]
    raw_asr = _make_raw_asr(segments=segs)
    raw_path = _write_fixture(tmp_path, raw_asr)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
            "--timing-engine", "cohere",
        ]
    )

    # cohere 有 error 但 breeze 有文字 → 有輸出，部分失敗回報 1
    assert code == 1
    assert (out_dir / "meeting.srt").exists()


def test_import_raw_all_engines_failed_exit3(tmp_path: Path, capsys):
    """所有 Engine 失敗（text=None）→ 結束碼 3，不建立輸出目錄。"""
    segs = [
        RawSegment(
            segment_id=1,
            start=0.0,
            end=5.0,
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(text=None, words=None, error="gpu_oom"),
                "breeze": RawEngineResult(text=None, words=None, error="timeout"),
            },
        )
    ]
    raw_asr = _make_raw_asr(segments=segs)
    raw_path = _write_fixture(tmp_path, raw_asr)
    out_dir = tmp_path / "no_output"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
        ]
    )

    assert code == 3
    # exit 3：輸出目錄不應被建立
    assert not out_dir.exists()


# ── 參數錯誤 → exit 2 ──────────────────────────────────────────────────────────


def test_import_raw_missing_file_exit2():
    """找不到 raw_asr.json → 結束碼 2，在建立輸出目錄前拒絕。"""
    with pytest.raises(SystemExit) as exc:
        main(["import-raw", "/nonexistent/path/raw_asr.json"])
    assert exc.value.code == 2


def test_import_raw_bad_speakers_exit2(tmp_path: Path):
    """--speakers 格式錯誤 → 結束碼 2。"""
    raw_path = _write_fixture(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(["import-raw", str(raw_path), "--speakers", "SPEAKER_00:王經理"])
    assert exc.value.code == 2


def test_import_raw_privacy_rejection_exit2_no_dir(tmp_path: Path):
    """--local-only 搭配 cloud Provider → 結束碼 2，輸出目錄不存在。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "should_not_exist"

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
                "--local-only",
                "--summary-llm", "agy",
            ]
        )
    assert exc.value.code == 2
    assert not out_dir.exists()


def test_no_subcommand_exit2(capsys):
    """無子指令 → 結束碼 2。"""
    code = main([])
    assert code == 2


# ── --json 輸出 ────────────────────────────────────────────────────────────────


def test_import_raw_json_stdout_is_valid(tmp_path: Path, capsys):
    """--json 時 stdout 恰好一個可解析的 JSON 物件。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    # stdout 應只有一個 JSON 物件（結尾換行可接受）
    obj = json.loads(captured.out.strip())
    assert isinstance(obj, dict)
    assert "outputs" in obj
    assert "engines" in obj
    assert "segments" in obj
    assert "timing" in obj
    assert "summary" in obj
    assert "warnings" in obj

    # outputs 包含 srt 和 transcript
    assert obj["outputs"]["srt"].endswith(".srt")
    assert obj["outputs"]["transcript"].endswith("_transcript.md")

    # summary 為 "skipped"（因為 --no-summary）
    assert obj["summary"] == "skipped"

    # timing 有 aligned / proportional
    assert "aligned" in obj["timing"]
    assert "proportional" in obj["timing"]

    # segments 結構
    assert "used" in obj["segments"]
    assert "skipped" in obj["segments"]
    assert "per_segment" in obj["segments"]

    # 無 --json 時的進度訊息應在 stderr，不在 stdout
    assert "已輸出" not in captured.out

    assert code == 0


def test_import_raw_json_all_failed_exit3(tmp_path: Path, capsys):
    """--json + 全部失敗 → stdout 一個 JSON，結束碼 3，outputs 為 null。"""
    segs = [
        RawSegment(
            segment_id=1,
            start=0.0,
            end=5.0,
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(text=None, words=None, error="failed"),
            },
        )
    ]
    raw_asr = _make_raw_asr(segments=segs)
    raw_path = _write_fixture(tmp_path, raw_asr)

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--no-summary",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    obj = json.loads(captured.out.strip())
    assert obj["outputs"] is None
    assert obj["segments"]["used"] == 0
    assert code == 3


# ── 防覆寫 ─────────────────────────────────────────────────────────────────────


def test_import_raw_no_overwrite(tmp_path: Path):
    """第二次執行 import-raw 不覆寫既有輸出，改用 _1 suffix。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    # 第一次
    code1 = main(["import-raw", str(raw_path), "--output-dir", str(out_dir), "--no-summary"])
    assert code1 == 0
    assert (out_dir / "meeting.srt").exists()

    # 第二次
    code2 = main(["import-raw", str(raw_path), "--output-dir", str(out_dir), "--no-summary"])
    assert code2 == 0
    # 原始輸出未被覆寫
    assert (out_dir / "meeting.srt").exists()
    # 新的 suffix 輸出已建立
    assert (out_dir / "meeting_1.srt").exists()
    assert (out_dir / "meeting_1_transcript.md").exists()


# ── summarize 子指令 ───────────────────────────────────────────────────────────


def test_summarize_happy_path(tmp_path: Path):
    """summarize 子指令：委派給 generate_meeting_summary，結束碼 0。"""
    transcript = tmp_path / "weekly_sync_transcript.md"
    transcript.write_text("**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n我們確認\n", encoding="utf-8")

    with patch("pipeline.cli.generate_meeting_summary", return_value=True) as mock_sum:
        code = main(["summarize", str(transcript)])

    assert code == 0
    mock_sum.assert_called_once()


def test_summarize_missing_transcript_exit2(tmp_path: Path):
    """summarize 找不到逐字稿 → 結束碼 2。"""
    with pytest.raises(SystemExit) as exc:
        main(["summarize", str(tmp_path / "nonexistent_transcript.md")])
    assert exc.value.code == 2


def test_summarize_local_only_no_provider_skips(tmp_path: Path, capsys):
    """summarize --local-only 未設 Provider → 跳過，結束碼 0。"""
    transcript = tmp_path / "weekly_sync_transcript.md"
    transcript.write_text("內容", encoding="utf-8")

    with patch("pipeline.cli.generate_meeting_summary", return_value=True) as mock_sum:
        code = main(["summarize", str(transcript), "--local-only"])

    assert code == 0
    mock_sum.assert_not_called()


# ── summary 失敗 → exit 1 ─────────────────────────────────────────────────────


def test_import_raw_summary_failed_exit1(tmp_path: Path):
    """import-raw 總結失敗 → 結束碼 1，SRT / transcript 仍存在。"""
    raw_path = _write_fixture(tmp_path)
    out_dir = tmp_path / "out"

    with patch("pipeline.cli.generate_meeting_summary", return_value=False) as mock_sum:
        code = main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
            ]
        )

    assert code == 1
    # srt 和 transcript 仍存在（部分成功）
    assert (out_dir / "meeting.srt").exists()
    assert (out_dir / "meeting_transcript.md").exists()


# ── 多 Segment 測試 ───────────────────────────────────────────────────────────


def test_import_raw_multiple_segments(tmp_path: Path):
    """多個 Segment，每個使用 Timing Engine 文字。"""
    segs = [
        RawSegment(
            segment_id=i,
            start=float(i * 5),
            end=float(i * 5 + 4),
            speaker=f"SPEAKER_0{i % 2}",
            results={
                "cohere": RawEngineResult(
                    text=f"第{i}段文字",
                    words=[RawWordResult(word=f"第{i}段", start=i * 5.0 + 0.5, end=i * 5.0 + 2.0)],
                    error=None,
                )
            },
        )
        for i in range(1, 4)
    ]
    raw_asr = _make_raw_asr(segments=segs)
    raw_path = _write_fixture(tmp_path, raw_asr)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
            "--json",
        ]
    )

    captured_out = __import__("sys").stdout
    # 透過 capsys 以外的方式（已透過 capfd 看不到，故只驗結束碼）
    assert code == 0
    assert (out_dir / "meeting.srt").exists()


def test_import_raw_multiple_segments_with_capsys(tmp_path: Path, capsys):
    """多個 Segment 加 --json，驗證 segments.used。"""
    segs = [
        RawSegment(
            segment_id=i,
            start=float(i * 5),
            end=float(i * 5 + 4),
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(
                    text=f"文字{i}",
                    words=[RawWordResult(word=f"文字{i}", start=i * 5.0 + 0.5, end=i * 5.0 + 2.0)],
                    error=None,
                )
            },
        )
        for i in range(1, 4)
    ]
    raw_asr = _make_raw_asr(segments=segs)
    raw_path = _write_fixture(tmp_path, raw_asr)
    out_dir = tmp_path / "out"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--no-summary",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    obj = json.loads(captured.out.strip())
    assert obj["segments"]["used"] == 3
    assert obj["segments"]["skipped"] == 0
    assert code == 0


def test_import_raw_partial_engine_failure_exit1(tmp_path: Path):
    """spec §10.1：部分 Engine 失敗但已輸出 → 結束碼 1。"""
    seg = RawSegment(
        segment_id=1,
        start=0.0,
        end=5.0,
        speaker="SPEAKER_00",
        results={
            "cohere": RawEngineResult(
                text="我們確認",
                words=[RawWordResult(word="我們", start=0.5, end=1.0)],
                error=None,
            ),
            "qwen3": RawEngineResult(text=None, words=None, error="timeout"),
        },
    )
    raw_path = _write_fixture(tmp_path, _make_raw_asr(segments=[seg]))
    out_dir = tmp_path / "out"
    code = main(["import-raw", str(raw_path), "--output-dir", str(out_dir), "--no-summary"])
    assert code == 1
    assert (out_dir / "meeting.srt").exists()


def test_import_raw_skipped_segment_exit1(tmp_path: Path):
    """有 Segment 因所有 Engine 失敗而略過、其餘成功 → 結束碼 1。"""
    ok = _make_raw_asr().segments[0]
    dead = RawSegment(
        segment_id=2,
        start=6.0,
        end=9.0,
        speaker="SPEAKER_01",
        results={"cohere": RawEngineResult(text=None, words=None, error="boom")},
    )
    raw_path = _write_fixture(tmp_path, _make_raw_asr(segments=[ok, dead]))
    code = main(["import-raw", str(raw_path), "--output-dir", str(tmp_path / "out"), "--no-summary"])
    assert code == 1


def test_import_raw_all_engines_failed_marks_job_failed(tmp_path: Path):
    """CLI import-raw 所有 Segment 均無可用文字（結束碼 3）時，任務紀錄應收斂為 failed 而非滯留 pending。"""
    from pipeline.glossary.repo import open_job_repo

    segs = [
        RawSegment(
            segment_id=1,
            start=0.0,
            end=5.0,
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(text=None, words=None, error="gpu_oom"),
                "breeze": RawEngineResult(text=None, words=None, error="timeout"),
            },
        )
    ]
    raw_path = _write_fixture(tmp_path, _make_raw_asr(segments=segs))
    jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    out_dir = tmp_path / "no_output"

    code = main(
        [
            "import-raw",
            str(raw_path),
            "--output-dir", str(out_dir),
            "--jobs-db", jobs_db_url,
            "--no-summary",
        ]
    )

    assert code == 3
    assert not out_dir.exists()

    repo = open_job_repo(jobs_db_url)
    try:
        rows, total = repo.list_jobs()
    finally:
        repo.close()
    assert total == 1
    job = rows[0]
    assert job["job_status"] == "failed"
    assert job["error_message"]
    assert job["finished_at"] is not None


def test_import_raw_unexpected_exception_after_job_creation_marks_job_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """CLI import-raw 建單後若中途拋出未預期例外，任務紀錄應標記為 failed 且原例外照常向上拋出。"""
    from pipeline.glossary.repo import open_job_repo

    raw_path = _write_fixture(tmp_path)
    jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    out_dir = tmp_path / "out"

    def _boom(*_args, **_kwargs):
        raise RuntimeError("模擬磁碟寫入中斷")

    monkeypatch.setattr("pipeline.exporters.export_srt", _boom)

    with pytest.raises(RuntimeError, match="模擬磁碟寫入中斷"):
        main(
            [
                "import-raw",
                str(raw_path),
                "--output-dir", str(out_dir),
                "--jobs-db", jobs_db_url,
                "--no-summary",
            ]
        )

    repo = open_job_repo(jobs_db_url)
    try:
        rows, total = repo.list_jobs()
    finally:
        repo.close()
    assert total == 1
    job = rows[0]
    assert job["job_status"] == "failed"
    assert "模擬磁碟寫入中斷" in (job["error_message"] or "")
    assert job["finished_at"] is not None


def test_service_run_import_raw_all_engines_failed_marks_job_failed(tmp_path: Path):
    """直接呼叫 run_import_raw(skip_job_creation=False) 遇全段無文字（結束碼 3）應將任務更新為 failed。"""
    from pipeline.glossary.repo import open_job_repo
    from pipeline.import_service import ImportRawRequest, run_import_raw

    segs = [
        RawSegment(
            segment_id=1,
            start=0.0,
            end=5.0,
            speaker="SPEAKER_00",
            results={
                "cohere": RawEngineResult(text=None, words=None, error="gpu_oom"),
            },
        )
    ]
    raw_path = _write_fixture(tmp_path, _make_raw_asr(segments=segs))
    jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"

    res = run_import_raw(
        ImportRawRequest(
            raw_asr_path=raw_path,
            output_dir=tmp_path / "out",
            jobs_db_url=jobs_db_url,
            no_summary=True,
            no_correction=True,
            skip_job_creation=False,
        )
    )

    assert res.exit_code == 3
    assert res.job_id is not None

    repo = open_job_repo(jobs_db_url)
    try:
        job = repo.get_job(res.job_id)
    finally:
        repo.close()
    assert job is not None
    assert job["job_status"] == "failed"
    assert job["error_message"]
    assert job["finished_at"] is not None


def test_service_run_import_raw_unexpected_exception_after_job_creation_marks_job_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """直接呼叫 run_import_raw(skip_job_creation=False) 建單後發生例外應將任務標為 failed 再向上拋出。"""
    from pipeline.glossary.repo import open_job_repo
    from pipeline.import_service import ImportRawRequest, run_import_raw

    raw_path = _write_fixture(tmp_path)
    jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"

    def _boom(*_args, **_kwargs):
        raise RuntimeError("服務層寫檔中斷")

    monkeypatch.setattr("pipeline.exporters.export_srt", _boom)

    with pytest.raises(RuntimeError, match="服務層寫檔中斷"):
        run_import_raw(
            ImportRawRequest(
                raw_asr_path=raw_path,
                output_dir=tmp_path / "out",
                jobs_db_url=jobs_db_url,
                no_summary=True,
                no_correction=True,
                skip_job_creation=False,
            )
        )

    repo = open_job_repo(jobs_db_url)
    try:
        rows, total = repo.list_jobs()
    finally:
        repo.close()
    assert total == 1
    job = rows[0]
    assert job["job_status"] == "failed"
    assert "服務層寫檔中斷" in (job["error_message"] or "")
    assert job["finished_at"] is not None


class TestSummarizeRetryAndSigint:
    def test_summarize_prints_retry_progress_to_stderr_and_succeeds_on_retry(
        self, tmp_path: Path, capsys, monkeypatch
    ):
        """meeting summarize 遇雲端暫時錯誤重試時，應於 stderr 回報進度並於第 2 次成功。"""
        import http.server
        import threading

        from pipeline.llm.retry import RetryPolicy

        attempts = 0

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal attempts
                attempts += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if attempts == 1:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps({"choices": [{"message": {"content": "# 會議總結\n重試成功"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            cfg = tmp_path / "meeting_stt.toml"
            cfg.write_text(
                f'[providers.cloud_test]\n'
                f'kind = "openai-compat"\n'
                f'base_url = "http://127.0.0.1:{port}/v1"\n'
                f'model = "test-model"\n'
                f'locality = "cloud"\n',
                encoding="utf-8",
            )
            transcript = tmp_path / "demo_transcript.md"
            transcript.write_text("**[00:00:01,000 - 00:00:02,000] [SPEAKER_00]**\n測試\n", encoding="utf-8")

            monkeypatch.setattr(
                "pipeline.llm.retry.SUMMARY_RETRY_POLICY",
                RetryPolicy(timeout_sec=2.0, max_attempts=3, backoff_sec=(0.01, 0.02)),
            )
            code = main([
                "summarize",
                str(transcript),
                "--config", str(cfg),
                "--summary-llm", "profile:cloud_test",
            ])
        finally:
            srv.shutdown()
            srv.server_close()

        assert code == 0
        assert attempts == 2
        assert (tmp_path / "demo_summary.md").read_text(encoding="utf-8") == "# 會議總結\n重試成功\n"
        err = capsys.readouterr().err
        assert "1/3" in err
        assert "2/3" in err
        assert "重試" in err

    def test_summarize_subprocess_sigint_during_http_hang_exits_130_and_keeps_files(self, tmp_path: Path):
        """真實子程序 meeting summarize 在雲端 HTTP 卡住時收到 SIGINT，應立即中止、保留舊檔並以 130 離開。"""
        import http.server
        import signal
        import subprocess
        import threading
        import time

        entered = threading.Event()
        release = threading.Event()

        class HangingHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                entered.set()
                release.wait(timeout=10.0)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HangingHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            cfg = tmp_path / "meeting_stt.toml"
            cfg.write_text(
                f'[providers.cloud_test]\n'
                f'kind = "openai-compat"\n'
                f'base_url = "http://127.0.0.1:{port}/v1"\n'
                f'model = "test-model"\n'
                f'locality = "cloud"\n',
                encoding="utf-8",
            )
            srt = tmp_path / "demo.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n保留字幕\n", encoding="utf-8")
            transcript = tmp_path / "demo_transcript.md"
            transcript.write_text("逐字稿內容", encoding="utf-8")
            old_summary = tmp_path / "demo_summary.md"
            old_summary.write_text("舊版總結\n", encoding="utf-8")

            import os
            repo_root = str(Path(__file__).resolve().parents[1])
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import sys; from pipeline.cli import main; sys.exit(main())",
                    "summarize",
                    str(transcript),
                    "--config",
                    str(cfg),
                    "--summary-llm",
                    "profile:cloud_test",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={**os.environ, "PYTHONPATH": repo_root},
            )
            assert entered.wait(timeout=5.0), "CLI 未送出 HTTP 請求"
            time.sleep(0.05)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGINT)
            stdout, stderr = proc.communicate(timeout=3.0)
            elapsed = time.monotonic() - t0
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

        assert proc.returncode == 130
        assert elapsed < 2.0
        assert stdout == ""
        assert srt.read_text(encoding="utf-8") == "1\n00:00:00,000 --> 00:00:01,000\n保留字幕\n"
        assert transcript.read_text(encoding="utf-8") == "逐字稿內容"
        assert old_summary.read_text(encoding="utf-8") == "舊版總結\n"
        assert not (tmp_path / "demo_summary_1.md").exists()
        assert list(tmp_path.glob("*.tmp")) == []

    def test_summarize_subprocess_sigint_during_backoff_stops_before_next_request(self, tmp_path: Path):
        """真實子程序 meeting summarize 在 5 秒退避等待期間收到 SIGINT，不發第 2 次請求並以 130 離開。"""
        import http.server
        import signal
        import subprocess
        import threading
        import time

        calls = 0
        first_done = threading.Event()

        class FailOnceHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                first_done.set()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FailOnceHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            cfg = tmp_path / "meeting_stt.toml"
            cfg.write_text(
                f'[providers.cloud_test]\n'
                f'kind = "openai-compat"\n'
                f'base_url = "http://127.0.0.1:{port}/v1"\n'
                f'model = "test-model"\n'
                f'locality = "cloud"\n',
                encoding="utf-8",
            )
            transcript = tmp_path / "demo_transcript.md"
            transcript.write_text("逐字稿內容", encoding="utf-8")

            import os
            repo_root = str(Path(__file__).resolve().parents[1])
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import sys; from pipeline.cli import main; sys.exit(main())",
                    "summarize",
                    str(transcript),
                    "--config",
                    str(cfg),
                    "--summary-llm",
                    "profile:cloud_test",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={**os.environ, "PYTHONPATH": repo_root},
            )
            assert first_done.wait(timeout=5.0)
            time.sleep(0.15)  # 確認已進入 5 秒 backoff 等待
            t0 = time.monotonic()
            proc.send_signal(signal.SIGINT)
            _stdout, stderr = proc.communicate(timeout=3.0)
            elapsed = time.monotonic() - t0
        finally:
            srv.shutdown()
            srv.server_close()

        assert proc.returncode == 130
        assert elapsed < 2.0
        assert calls == 1
        assert "5 秒後重試" in stderr
        assert list(tmp_path.glob("*.tmp")) == []
