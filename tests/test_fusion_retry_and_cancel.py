"""Ticket 02：雲端融合校正逾時重試、權限熔斷與 import-raw CLI 中斷行為測試。"""
from __future__ import annotations

import http.server
import json
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.glossary.repo import GlossaryRepo, JobRepo, open_glossary_repo, open_job_repo
from pipeline.llm.providers.openai_compat import OpenAICompatProvider
from pipeline.llm.retry import AttemptProgress, CORRECTION_RETRY_POLICY, RetryPolicy
from pipeline.raw_asr import RawAsr, RawEngineInfo, RawEngineResult, RawSegment


def _start_test_server(handler_cls: type[http.server.BaseHTTPRequestHandler]) -> http.server.ThreadingHTTPServer:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _make_raw_asr(segments_data: list[dict[str, Any]], language: str = "zh") -> RawAsr:
    segments = []
    for d in segments_data:
        results: dict[str, RawEngineResult] = {}
        for engine in ["cohere", "breeze", "qwen3"]:
            if engine in d:
                text = d[engine]
                results[engine] = RawEngineResult(
                    text=text,
                    words=None,
                    error=None if text is not None else "timeout",
                )
        segments.append(
            RawSegment(
                segment_id=d["id"],
                start=float(d["id"] - 1) * 10.0,
                end=float(d["id"]) * 10.0,
                speaker="SPEAKER_00",
                results=results,
            )
        )
    return RawAsr(
        recording="meeting.m4a",
        language=language,
        diarization_backend="nemotron3",
        asr_prompts_ref={},
        segments=segments,
        engines={
            "cohere": RawEngineInfo(model="cohere-transcribe", runtime="mlx-audio", seconds=1.0),
            "breeze": RawEngineInfo(model="breeze-asr", runtime="mlx-whisper", seconds=1.0),
            "qwen3": RawEngineInfo(model="qwen3-asr", runtime="qwen3-asr-mlx", seconds=1.0),
        },
    )


def _valid_response(segment_ids: list[int], text_prefix: str = "校正文字") -> str:
    return json.dumps(
        {
            "segments": [
                {
                    "segment_id": sid,
                    "corrected_text": f"{text_prefix} {sid}",
                    "applied_corrections": [],
                }
                for sid in segment_ids
            ]
        },
        ensure_ascii=False,
    )


@pytest.fixture()
def glossary_repo(tmp_path: Path) -> Iterator[GlossaryRepo]:
    repo = open_glossary_repo(f"sqlite:///{tmp_path / 'glossary.db'}")
    yield repo
    repo.close()


@pytest.fixture()
def job_repo(tmp_path: Path) -> Iterator[JobRepo]:
    repo = open_job_repo(f"sqlite:///{tmp_path / 'jobs.db'}")
    yield repo
    repo.close()


class TestCloudFusionRetryNoStacking:
    def test_transient_503_does_not_stack_retries_and_uses_correction_policy_default(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """雲端 503 暫時錯誤只由重試層嘗試至多 2 次（不疊加成 4 次），並預設套用 CORRECTION_RETRY_POLICY。"""
        from pipeline.fusion import fuse_raw_asr

        # 驗證預設策略為 CORRECTION_RETRY_POLICY（60s / 2 次 / 5s）
        assert CORRECTION_RETRY_POLICY.timeout_sec == 60.0
        assert CORRECTION_RETRY_POLICY.max_attempts == 2
        assert CORRECTION_RETRY_POLICY.backoff_sec == (5.0,)

        # 測試加速：將 5s 退避縮短為 0.01s，但保留 max_attempts=2
        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class Always503Handler(http.server.BaseHTTPRequestHandler):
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

        srv = _start_test_server(Always503Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr([{"id": 1, "cohere": "治安署", "breeze": "治安署", "qwen3": "治安署"}])
            tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
            glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            progress_events: list[AttemptProgress] = []
            result = fuse_raw_asr(
                raw,
                provider,
                glossary_repo,
                job_repo,
                job_id,
                "資安",
                "zh",
                on_attempt=progress_events.append,
            )
        finally:
            srv.shutdown()
            srv.server_close()

        # 單批網路錯誤最多 2 次嘗試，絕不疊加成 4 次
        assert calls == 2
        assert result.stats.fallbacks == 1
        assert result.stats.retries == 0
        assert result.segment_results[0].method == "fallback"
        # 降級應套用已驗證別名規則替換
        assert result.segment_results[0].corrected_text == "資安署"
        assert [(p.attempt, p.max_attempts) for p in progress_events] == [(1, 2), (1, 2), (2, 2)]

    def test_cloud_503_then_200_succeeds_on_second_attempt(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """第 1 次 503、第 2 次 200 合法 JSON → 總呼叫 2 次，method='llm'。"""
        from pipeline.fusion import fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class RetrySuccessHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if calls == 1:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps(
                    {"choices": [{"message": {"content": _valid_response([1])}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _start_test_server(RetrySuccessHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr([{"id": 1, "cohere": "原文", "breeze": "原文", "qwen3": "原文"}])
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            result = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 2
        assert result.stats.fallbacks == 0
        assert result.segment_results[0].method == "llm"
        assert result.segment_results[0].corrected_text == "校正文字 1"

    def test_cloud_invalid_json_retries_once_and_can_recover_or_fallback(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """模型成功回傳但 JSON 驗證失敗時維持即時重試 1 次；第 2 次合法則成功，仍失敗則退回規則替換。"""
        from pipeline.fusion import fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        mode = "recover"
        calls = 0

        class JsonHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if calls == 1 or mode == "always_bad":
                    content = "not-valid-json"
                else:
                    content = _valid_response([1], text_prefix="重試修正")
                body = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _start_test_server(JsonHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
            glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
            raw = _make_raw_asr([{"id": 1, "cohere": "治安署", "breeze": "治安署", "qwen3": "治安署"}])
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            res_ok = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
            assert calls == 2
            assert res_ok.stats.retries == 1
            assert res_ok.stats.fallbacks == 0
            assert res_ok.segment_results[0].method == "llm"
            assert res_ok.segment_results[0].corrected_text == "重試修正 1"

            mode = "always_bad"
            calls = 0
            res_fb = fuse_raw_asr(raw, provider, glossary_repo, job_repo, job_id, "資安", "zh")
            assert calls == 2
            assert res_fb.stats.retries == 1
            assert res_fb.stats.fallbacks == 1
            assert res_fb.segment_results[0].method == "fallback"
            assert res_fb.segment_results[0].corrected_text == "資安署"
        finally:
            srv.shutdown()
            srv.server_close()

    def test_local_provider_does_not_apply_cloud_timeout_or_network_retry(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """本機 OpenAICompatProvider 不套用雲端逾時與網路重試（503 只嘗試 1 次即降級）。"""
        from pipeline.fusion import fuse_raw_asr

        calls = 0

        class Local503Handler(http.server.BaseHTTPRequestHandler):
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

        srv = _start_test_server(Local503Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", model="local-model")
            assert provider.locality == "local"
            raw = _make_raw_asr([{"id": 1, "cohere": "原文", "breeze": "原文", "qwen3": "原文"}])
            res = fuse_raw_asr(raw, provider, glossary_repo, None, None, "資安", "zh")
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 1
        assert res.stats.fallbacks == 1
        assert res.segment_results[0].method == "fallback"


class TestCloudFusionCircuitBreakerAndBadRequest:
    @pytest.mark.parametrize("status_code", [401, 403, 404])
    def test_auth_or_model_error_circuit_breaks_remaining_batches_with_one_warning(
        self,
        status_code: int,
        glossary_repo: GlossaryRepo,
        job_repo: JobRepo,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """HTTP 401/403/404 立刻熔斷剩餘所有批次，全部降級為規則替換並記一次明確警告。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class AuthErrHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                err_body = json.dumps({"error": {"message": f"bad-{status_code}"}}).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_body)))
                self.end_headers()
                self.wfile.write(err_body)

        srv = _start_test_server(AuthErrHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="bad-model",
                locality_override="cloud",
            )
            tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
            glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
            raw = _make_raw_asr(
                [
                    {"id": 1, "cohere": "第一段治安署", "breeze": "第一段", "qwen3": "第一段"},
                    {"id": 2, "cohere": "第二段治安署", "breeze": "第二段", "qwen3": "第二段"},
                    {"id": 3, "cohere": "第三段治安署", "breeze": "第三段", "qwen3": "第三段"},
                ]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            with caplog.at_level("WARNING", logger="pipeline.fusion"):
                result = fuse_raw_asr(
                    raw,
                    provider,
                    glossary_repo,
                    job_repo,
                    job_id,
                    "資安",
                    "zh",
                    config=FusionConfig(batch_size=1),
                )
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 1
        assert result.circuit_broken is True
        assert result.stats.fallbacks >= 1
        assert len(result.segment_results) == 3
        assert all(sr.method == "fallback" for sr in result.segment_results)
        assert [sr.corrected_text for sr in result.segment_results] == [
            "第一段資安署",
            "第二段資安署",
            "第三段資安署",
        ]
        assert len(result.warnings) == 1
        assert str(status_code) in result.warnings[0]
        assert "熔斷" in result.warnings[0]
        fusion_warnings = [r for r in caplog.records if r.name == "pipeline.fusion"]
        assert len(fusion_warnings) == 1

    def test_http_400_only_degrades_current_batch_and_continues_next(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """HTTP 400 不重試並僅降級當前批次，後續批次照常嘗試並成功。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class BadFirstBatchHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if calls == 1:
                    err_body = json.dumps({"error": {"message": "bad prompt"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err_body)))
                    self.end_headers()
                    self.wfile.write(err_body)
                    return
                body = json.dumps(
                    {"choices": [{"message": {"content": _valid_response([2])}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _start_test_server(BadFirstBatchHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr(
                [
                    {"id": 1, "cohere": "第一段原文", "breeze": "第一段原文", "qwen3": "第一段原文"},
                    {"id": 2, "cohere": "第二段原文", "breeze": "第二段原文", "qwen3": "第二段原文"},
                ]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            result = fuse_raw_asr(
                raw,
                provider,
                glossary_repo,
                job_repo,
                job_id,
                "資安",
                "zh",
                config=FusionConfig(batch_size=1),
            )
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 2
        assert result.circuit_broken is False
        assert result.stats.fallbacks == 1
        assert result.segment_results[0].method == "fallback"
        assert result.segment_results[0].corrected_text == "第一段原文"
        assert "400" in result.segment_results[0].warnings[0]
        assert result.segment_results[1].method == "llm"
        assert result.segment_results[1].corrected_text == "校正文字 2"


class TestCloudFusionCancellation:
    def test_cancel_during_second_batch_hang_propagates_and_skips_job_repo_write(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """第 1 批成功、第 2 批卡住時取消：立刻拋 CancelledError、不送第 3 批、不寫入不完整結果至 job_repo。"""
        import sqlite3
        import time
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=30.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0
        batch2_entered = threading.Event()
        release = threading.Event()

        class HangBatch2Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal calls
                calls += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if calls == 1:
                    body = json.dumps(
                        {"choices": [{"message": {"content": _valid_response([1])}}]}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                batch2_entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(HangBatch2Handler)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
            glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
            raw = _make_raw_asr(
                [
                    {"id": 1, "cohere": "治安署第一段", "breeze": "治安署第一段", "qwen3": "治安署第一段"},
                    {"id": 2, "cohere": "第二段", "breeze": "第二段", "qwen3": "第二段"},
                    {"id": 3, "cohere": "第三段", "breeze": "第三段", "qwen3": "第三段"},
                ]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            def _cancel_when_batch2_hangs() -> None:
                assert batch2_entered.wait(timeout=3.0)
                time.sleep(0.05)
                token.cancel()

            threading.Thread(target=_cancel_when_batch2_hangs, daemon=True).start()
            t0 = time.monotonic()
            with pytest.raises(CancelledError):
                fuse_raw_asr(
                    raw,
                    provider,
                    glossary_repo,
                    job_repo,
                    job_id,
                    "資安",
                    "zh",
                    config=FusionConfig(batch_size=1),
                    cancel_token=token,
                )
            elapsed = time.monotonic() - t0
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

        assert elapsed < 1.5
        assert calls == 2  # 第 3 批未送出
        job = job_repo.get_job(job_id)
        assert job is not None
        assert job["llm_corrected_text"] is None
        conn = sqlite3.connect(tmp_path / "jobs.db")
        try:
            logs = conn.execute("SELECT * FROM correction_logs WHERE job_id=?", (job_id,)).fetchall()
        finally:
            conn.close()
        assert logs == []

    def test_cancel_during_backoff_stops_before_second_attempt_and_skips_persist(
        self, glossary_repo: GlossaryRepo, job_repo: JobRepo
    ) -> None:
        """退避等待期間取消：立即拋 CancelledError、不送第 2 次請求、不寫入 job_repo。"""
        import time
        from pipeline.fusion import fuse_raw_asr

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

        srv = _start_test_server(FailOnceHandler)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr([{"id": 1, "cohere": "原文", "breeze": "原文", "qwen3": "原文"}])
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            def _cancel_in_backoff() -> None:
                assert first_done.wait(timeout=3.0)
                time.sleep(0.1)
                token.cancel()

            threading.Thread(target=_cancel_in_backoff, daemon=True).start()
            t0 = time.monotonic()
            with pytest.raises(CancelledError):
                fuse_raw_asr(
                    raw,
                    provider,
                    glossary_repo,
                    job_repo,
                    job_id,
                    "資安",
                    "zh",
                    cancel_token=token,
                    retry_policy=RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(5.0,)),
                )
            elapsed = time.monotonic() - t0
        finally:
            srv.shutdown()
            srv.server_close()

        assert elapsed < 1.5
        assert calls == 1
        job = job_repo.get_job(job_id)
        assert job is not None
        assert job["llm_corrected_text"] is None


class TestImportServiceCancelAndPreSummaryPersist:
    def test_import_service_persists_transcript_and_corrected_text_before_summary_and_handles_cancel(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """run_import_raw 於總結前先持久化 transcript_path 與 llm_corrected_text；總結階段取消依 Q19 回傳 summary='cancelled' 與持久化 summary_status='cancelled'。"""
        import time
        from pipeline.config import ProviderProfile
        from pipeline.import_service import ImportRawRequest, run_import_raw
        from pipeline.raw_asr import RawWordResult, write_raw_asr

        raw = RawAsr(
            recording="meeting.m4a",
            language="zh",
            diarization_backend="nemotron3",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=1,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="我們確認",
                            words=[
                                RawWordResult(word="我們", start=0.2, end=0.8),
                                RawWordResult(word="確認", start=1.0, end=1.6),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere", runtime="mlx", seconds=1.0)},
        )
        raw_path = tmp_path / "raw_asr.json"
        write_raw_asr(raw_path, raw)
        glossary_url = f"sqlite:///{tmp_path / 'glossary.db'}"
        jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"
        out_dir = tmp_path / "out"

        monkeypatch.setattr(
            "pipeline.llm.retry.SUMMARY_RETRY_POLICY",
            RetryPolicy(timeout_sec=30.0, max_attempts=3, backoff_sec=(0.01, 0.02)),
        )
        monkeypatch.setattr(
            "pipeline.fusion.CORRECTION_RETRY_POLICY",
            RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,)),
            raising=False,
        )

        observed_before_summary: dict[str, Any] = {}
        summary_entered = threading.Event()
        release_summary = threading.Event()

        class TwoStageHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if payload.get("response_format"):
                    # 融合階段
                    content = json.dumps(
                        {
                            "segments": [
                                {
                                    "segment_id": 1,
                                    "corrected_text": "我們確認融合",
                                    "applied_corrections": [],
                                }
                            ]
                        },
                        ensure_ascii=False,
                    )
                    body = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                # 總結階段：檢查 DB 是否已先持久化 transcript_path 與 llm_corrected_text
                r = open_job_repo(jobs_db_url)
                try:
                    rows, _ = r.list_jobs()
                    if rows:
                        observed_before_summary.update(rows[0])
                finally:
                    r.close()
                summary_entered.set()
                release_summary.wait(timeout=10.0)

        srv = _start_test_server(TwoStageHandler)
        token = CancelToken()
        try:
            port = srv.server_address[1]
            profiles = {
                "cloud_test": ProviderProfile(
                    kind="openai-compat",
                    base_url=f"http://127.0.0.1:{port}/v1",
                    model="test-model",
                    locality="cloud",
                )
            }

            def _cancel_in_summary() -> None:
                assert summary_entered.wait(timeout=5.0)
                time.sleep(0.05)
                token.cancel()

            threading.Thread(target=_cancel_in_summary, daemon=True).start()
            req = ImportRawRequest(
                raw_asr_path=raw_path,
                output_dir=out_dir,
                no_summary=False,
                effective_correction_llm="profile:cloud_test",
                effective_summary_llm="profile:cloud_test",
                glossary_url=glossary_url,
                jobs_db_url=jobs_db_url,
                profiles=profiles,
                skip_job_creation=False,
            )
            res = run_import_raw(req, cancel_token=token)
        finally:
            release_summary.set()
            srv.shutdown()
            srv.server_close()

        # 進入總結前已寫入 transcript_path 與 llm_corrected_text
        assert observed_before_summary.get("transcript_path")
        assert observed_before_summary.get("llm_corrected_text")
        assert observed_before_summary.get("llm_fusion_applied") == 1

        # Q19：總結階段被取消時回傳 summary='cancelled'，父任務不標 failed，持久化 summary_status='cancelled'
        assert res.summary == "cancelled"
        assert res.outputs["summary"] is None
        repo = open_job_repo(jobs_db_url)
        try:
            rows, total = repo.list_jobs()
        finally:
            repo.close()
        assert total == 1
        assert rows[0]["job_status"] == "partial"
        assert rows[0]["summary_status"] == "cancelled"
        assert rows[0]["summary_error"]
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()
        assert (out_dir / "meeting_ensemble_report.md").exists()
        assert not (out_dir / "meeting_summary.md").exists()
        assert list(out_dir.glob("*.tmp")) == []

    def test_import_service_before_summary_commit_false_and_all_fail_q17_and_pre_summary_cancel(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """before_summary_commit 回傳 False 阻擋寫檔（Q18/Q19）；總結 3 次全失敗記 summary_status='failed'（Q17）；summarizing 前取消穿透 CancelledError。"""
        import time
        from pipeline.config import ProviderProfile
        from pipeline.import_service import ImportRawRequest, run_import_raw
        from pipeline.raw_asr import RawWordResult, write_raw_asr

        raw = RawAsr(
            recording="meeting.m4a",
            language="zh",
            diarization_backend="nemotron3",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=1,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="我們確認",
                            words=[
                                RawWordResult(word="我們", start=0.2, end=0.8),
                                RawWordResult(word="確認", start=1.0, end=1.6),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere", runtime="mlx", seconds=1.0)},
        )
        raw_path = tmp_path / "raw_asr.json"
        write_raw_asr(raw_path, raw)
        glossary_url = f"sqlite:///{tmp_path / 'glossary.db'}"
        jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"

        monkeypatch.setattr(
            "pipeline.llm.retry.SUMMARY_RETRY_POLICY",
            RetryPolicy(timeout_sec=5.0, max_attempts=3, backoff_sec=(0.01, 0.01)),
        )

        mode = "ok"
        fusion_entered = threading.Event()
        release_fusion = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if payload.get("response_format"):
                    fusion_entered.set()
                    release_fusion.wait(timeout=10.0)
                    return
                if mode == "fail":
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps({"choices": [{"message": {"content": "# 不應寫出"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _start_test_server(Handler)
        try:
            port = srv.server_address[1]
            profiles = {
                "cloud_test": ProviderProfile(
                    kind="openai-compat",
                    base_url=f"http://127.0.0.1:{port}/v1",
                    model="test-model",
                    locality="cloud",
                )
            }

            # 1. before_summary_commit 回傳 False → 不寫 summary 檔，Q19 收束
            out1 = tmp_path / "out_commit_false"
            res1 = run_import_raw(
                ImportRawRequest(
                    raw_asr_path=raw_path,
                    output_dir=out1,
                    no_summary=False,
                    no_correction=True,
                    effective_summary_llm="profile:cloud_test",
                    glossary_url=glossary_url,
                    jobs_db_url=jobs_db_url,
                    profiles=profiles,
                    skip_job_creation=False,
                ),
                before_summary_commit=lambda: False,
            )
            assert res1.summary == "cancelled"
            assert res1.outputs["summary"] is None
            assert not (out1 / "meeting_summary.md").exists()
            assert list(out1.glob("*.tmp")) == []

            # 2. 3 次全失敗 → Q17 summary='failed'、明確原因與嘗試次數
            mode = "fail"
            out2 = tmp_path / "out_q17"
            res2 = run_import_raw(
                ImportRawRequest(
                    raw_asr_path=raw_path,
                    output_dir=out2,
                    no_summary=False,
                    no_correction=True,
                    effective_summary_llm="profile:cloud_test",
                    glossary_url=glossary_url,
                    jobs_db_url=jobs_db_url,
                    profiles=profiles,
                    skip_job_creation=False,
                ),
            )
            assert res2.summary == "failed"
            assert res2.summary_attempts == 3
            assert "3/3" in (res2.summary_error or "")
            repo = open_job_repo(jobs_db_url)
            try:
                j2 = repo.get_job(res2.job_id)
                assert j2 is not None
                assert j2["job_status"] == "partial"
                assert j2["summary_status"] == "failed"
                assert "3/3" in (j2["summary_error"] or "")
            finally:
                repo.close()

            # 3. summarizing 之前（融合校正）取消 → 穿透 CancelledError，job_status='cancelled'
            token3 = CancelToken()

            def _cancel_fusion() -> None:
                assert fusion_entered.wait(timeout=3.0)
                time.sleep(0.05)
                token3.cancel()

            threading.Thread(target=_cancel_fusion, daemon=True).start()
            out3 = tmp_path / "out_pre_cancel"
            with pytest.raises(CancelledError):
                run_import_raw(
                    ImportRawRequest(
                        raw_asr_path=raw_path,
                        output_dir=out3,
                        no_summary=False,
                        effective_correction_llm="profile:cloud_test",
                        effective_summary_llm="profile:cloud_test",
                        glossary_url=glossary_url,
                        jobs_db_url=jobs_db_url,
                        profiles=profiles,
                        skip_job_creation=False,
                        job_id="job-pre-cancel",
                    ),
                    cancel_token=token3,
                )
            repo = open_job_repo(jobs_db_url)
            try:
                j3 = repo.get_job("job-pre-cancel")
                assert j3 is not None
                assert j3["job_status"] == "cancelled"
            finally:
                repo.close()
        finally:
            release_fusion.set()
            srv.shutdown()
            srv.server_close()


class TestImportRawCliRetryAndSigint:
    def test_import_raw_cli_prints_correction_and_summary_retry_progress_to_stderr_and_clean_json_stdout(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """import-raw 在非 --json 時將校正與總結重試進度印至 stderr；--json 時不污染 stdout。"""
        from pipeline.cli import main as cli_main
        from pipeline.raw_asr import RawWordResult, write_raw_asr

        raw = RawAsr(
            recording="meeting.m4a",
            language="zh",
            diarization_backend="nemotron3",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=1,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="我們確認",
                            words=[
                                RawWordResult(word="我們", start=0.2, end=0.8),
                                RawWordResult(word="確認", start=1.0, end=1.6),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere", runtime="mlx", seconds=1.0)},
        )
        raw_path = tmp_path / "raw_asr.json"
        write_raw_asr(raw_path, raw)
        glossary_url = f"sqlite:///{tmp_path / 'glossary.db'}"
        jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"

        monkeypatch.setattr(
            "pipeline.llm.retry.SUMMARY_RETRY_POLICY",
            RetryPolicy(timeout_sec=2.0, max_attempts=3, backoff_sec=(0.01, 0.02)),
        )
        monkeypatch.setattr(
            "pipeline.fusion.CORRECTION_RETRY_POLICY",
            RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,)),
            raising=False,
        )

        corr_calls = 0
        sum_calls = 0

        class RetryBothHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal corr_calls, sum_calls
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if payload.get("response_format"):
                    corr_calls += 1
                    if corr_calls % 2 == 1:
                        self.send_response(503)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    content = _valid_response([1])
                else:
                    sum_calls += 1
                    if sum_calls % 2 == 1:
                        self.send_response(503)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    content = "# 會議總結\n成功"
                body = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _start_test_server(RetryBothHandler)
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

            out1 = tmp_path / "out_text"
            code1 = cli_main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir",
                    str(out1),
                    "--config",
                    str(cfg),
                    "--correction-llm",
                    "profile:cloud_test",
                    "--summary-llm",
                    "profile:cloud_test",
                    "--glossary-url",
                    glossary_url,
                    "--jobs-db",
                    jobs_db_url,
                ]
            )
            cap1 = capsys.readouterr()
            assert code1 == 0
            assert "[correction]" in cap1.err
            assert "1/2" in cap1.err
            assert "2/2" in cap1.err
            assert "[summary]" in cap1.err
            assert "1/3" in cap1.err
            assert "2/3" in cap1.err

            out2 = tmp_path / "out_json"
            code2 = cli_main(
                [
                    "import-raw",
                    str(raw_path),
                    "--output-dir",
                    str(out2),
                    "--config",
                    str(cfg),
                    "--correction-llm",
                    "profile:cloud_test",
                    "--summary-llm",
                    "profile:cloud_test",
                    "--glossary-url",
                    glossary_url,
                    "--jobs-db",
                    jobs_db_url,
                    "--json",
                ]
            )
            cap2 = capsys.readouterr()
            assert code2 == 0
            parsed = json.loads(cap2.out)
            assert parsed["summary"] == "ok"
            assert "[correction]" not in cap2.err
        finally:
            srv.shutdown()
            srv.server_close()

    def test_import_raw_cli_subprocess_sigint_during_fusion_marks_cancelled_and_exits_130(
        self, tmp_path: Path
    ) -> None:
        """真實子程序 import-raw 在雲端融合校正卡住時收到 SIGINT：寫入 cancelled（不寫不完整校正）、清 .tmp、結束碼 130。"""
        import os
        import signal
        import subprocess
        import sys
        import time
        from pipeline.raw_asr import RawWordResult, write_raw_asr

        raw = RawAsr(
            recording="meeting.m4a",
            language="zh",
            diarization_backend="nemotron3",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=1,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="我們確認",
                            words=[
                                RawWordResult(word="我們", start=0.2, end=0.8),
                                RawWordResult(word="確認", start=1.0, end=1.6),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere", runtime="mlx", seconds=1.0)},
        )
        raw_path = tmp_path / "raw_asr.json"
        write_raw_asr(raw_path, raw)
        glossary_url = f"sqlite:///{tmp_path / 'glossary.db'}"
        jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"
        out_dir = tmp_path / "out"

        entered = threading.Event()
        release = threading.Event()

        class HangingFusionHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(HangingFusionHandler)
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
            repo_root = str(Path(__file__).resolve().parents[1])
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import sys; from pipeline.cli import main; sys.exit(main())",
                    "import-raw",
                    str(raw_path),
                    "--output-dir",
                    str(out_dir),
                    "--config",
                    str(cfg),
                    "--correction-llm",
                    "profile:cloud_test",
                    "--glossary-url",
                    glossary_url,
                    "--jobs-db",
                    jobs_db_url,
                    "--no-summary",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={**os.environ, "PYTHONPATH": repo_root},
            )
            assert entered.wait(timeout=5.0), "CLI 未送出融合 HTTP 請求"
            time.sleep(0.05)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGINT)
            _stdout, _stderr = proc.communicate(timeout=3.0)
            elapsed = time.monotonic() - t0
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

        assert proc.returncode == 130
        assert elapsed < 2.0
        repo = open_job_repo(jobs_db_url)
        try:
            rows, total = repo.list_jobs()
        finally:
            repo.close()
        assert total == 1
        assert rows[0]["job_status"] == "cancelled"
        assert rows[0]["llm_corrected_text"] is None
        assert not (out_dir / "meeting.srt").exists()
        assert list(out_dir.glob("*.tmp")) == [] if out_dir.exists() else True

    def test_import_raw_cli_subprocess_sigint_during_summary_preserves_outputs_and_clean_json_stdout(
        self, tmp_path: Path
    ) -> None:
        """真實子程序 import-raw --json 在總結階段收到 SIGINT：保留已產出檔案與 DB 校正、清 .tmp、stdout 乾淨、結束碼 130。"""
        import os
        import signal
        import subprocess
        import sys
        import time
        from pipeline.raw_asr import RawWordResult, write_raw_asr

        raw = RawAsr(
            recording="meeting.m4a",
            language="zh",
            diarization_backend="nemotron3",
            asr_prompts_ref={},
            segments=[
                RawSegment(
                    segment_id=1,
                    start=0.0,
                    end=3.0,
                    speaker="SPEAKER_00",
                    results={
                        "cohere": RawEngineResult(
                            text="我們確認",
                            words=[
                                RawWordResult(word="我們", start=0.2, end=0.8),
                                RawWordResult(word="確認", start=1.0, end=1.6),
                            ],
                            error=None,
                        )
                    },
                )
            ],
            engines={"cohere": RawEngineInfo(model="cohere", runtime="mlx", seconds=1.0)},
        )
        raw_path = tmp_path / "raw_asr.json"
        write_raw_asr(raw_path, raw)
        glossary_url = f"sqlite:///{tmp_path / 'glossary.db'}"
        jobs_db_url = f"sqlite:///{tmp_path / 'jobs.db'}"
        out_dir = tmp_path / "out"

        summary_entered = threading.Event()
        release = threading.Event()

        class FusionOkSummaryHangHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if payload.get("response_format"):
                    body = json.dumps(
                        {"choices": [{"message": {"content": _valid_response([1], text_prefix="融合後")}}]}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                summary_entered.set()
                release.wait(timeout=10.0)

        srv = _start_test_server(FusionOkSummaryHangHandler)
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
            repo_root = str(Path(__file__).resolve().parents[1])
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import sys; from pipeline.cli import main; sys.exit(main())",
                    "import-raw",
                    str(raw_path),
                    "--output-dir",
                    str(out_dir),
                    "--config",
                    str(cfg),
                    "--correction-llm",
                    "profile:cloud_test",
                    "--summary-llm",
                    "profile:cloud_test",
                    "--glossary-url",
                    glossary_url,
                    "--jobs-db",
                    jobs_db_url,
                    "--json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env={**os.environ, "PYTHONPATH": repo_root},
            )
            assert summary_entered.wait(timeout=5.0), "CLI 未進入總結階段"
            time.sleep(0.05)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGINT)
            stdout, _stderr = proc.communicate(timeout=3.0)
            elapsed = time.monotonic() - t0
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()

        assert proc.returncode == 130
        assert elapsed < 2.0
        assert stdout == ""
        assert (out_dir / "meeting.srt").exists()
        assert (out_dir / "meeting_transcript.md").exists()
        assert (out_dir / "meeting_ensemble_report.md").exists()
        assert not (out_dir / "meeting_summary.md").exists()
        assert list(out_dir.glob("*.tmp")) == []

        repo = open_job_repo(jobs_db_url)
        try:
            rows, total = repo.list_jobs()
        finally:
            repo.close()
        assert total == 1
        assert rows[0]["job_status"] == "cancelled"
        assert rows[0]["transcript_path"]
        assert rows[0]["llm_corrected_text"]
        assert rows[0]["llm_fusion_applied"] == 1


class TestFusionConsecutiveFailureCircuitBreaker:
    """融合校正連續批次暫時性失敗自動熔斷測試。"""

    def test_three_consecutive_503_batches_circuit_breaks_remaining(
        self,
        glossary_repo: GlossaryRepo,
        job_repo: JobRepo,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """連續 3 批暫時性失敗（503）後立即熔斷，第 4、5 批不再呼叫雲端並全數規則替換。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class Always503Handler(http.server.BaseHTTPRequestHandler):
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

        srv = _start_test_server(Always503Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            tid = glossary_repo.add_term("資安署", "資安", "zh", created_by="test")
            glossary_repo.upsert_alias(tid, "治安署", "manual_seed", is_verified=1, created_by="test")
            raw = _make_raw_asr(
                [{"id": i, "cohere": f"第{i}段治安署", "breeze": f"第{i}段", "qwen3": f"第{i}段"} for i in range(1, 6)]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")

            with caplog.at_level("WARNING", logger="pipeline.fusion"):
                result = fuse_raw_asr(
                    raw,
                    provider,
                    glossary_repo,
                    job_repo,
                    job_id,
                    "資安",
                    "zh",
                    config=FusionConfig(batch_size=1),
                )
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 6  # 3 批 × 2 次嘗試；第 4、5 批未再送出
        assert result.circuit_broken is True
        assert len(result.segment_results) == 5
        assert all(sr.method == "fallback" for sr in result.segment_results)
        assert [sr.corrected_text for sr in result.segment_results] == [f"第{i}段資安署" for i in range(1, 6)]
        assert len(result.warnings) == 1
        assert "連續 3 批" in result.warnings[0]
        assert "熔斷" in result.warnings[0]

    def test_middle_success_resets_consecutive_failure_counter(
        self,
        glossary_repo: GlossaryRepo,
        job_repo: JobRepo,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """連續 2 批失敗後第 3 批成功，計數歸零；後續再失敗 2 批不觸發熔斷。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=1, backoff_sec=())
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        call_seq = 0

        class FlakyHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal call_seq
                call_seq += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if call_seq == 3:
                    resp_obj = {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "segments": [
                                                {
                                                    "segment_id": 3,
                                                    "corrected_text": "第3段已校正",
                                                    "applied_corrections": [],
                                                }
                                            ]
                                        }
                                    )
                                }
                            }
                        ]
                    }
                    body = json.dumps(resp_obj).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        srv = _start_test_server(FlakyHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr(
                [{"id": i, "cohere": f"第{i}段", "breeze": f"第{i}段", "qwen3": f"第{i}段"} for i in range(1, 6)]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")
            result = fuse_raw_asr(
                raw,
                provider,
                glossary_repo,
                job_repo,
                job_id,
                "資安",
                "zh",
                config=FusionConfig(batch_size=1),
            )
        finally:
            srv.shutdown()
            srv.server_close()

        assert call_seq == 5
        assert result.circuit_broken is False
        assert len(result.warnings) == 0
        assert result.segment_results[2].method == "llm"
        assert result.segment_results[2].corrected_text == "第3段已校正"

    def test_http_400_and_invalid_json_do_not_trigger_consecutive_breaker(
        self,
        glossary_repo: GlossaryRepo,
        job_repo: JobRepo,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """HTTP 400 與 JSON 驗證失敗屬內容問題，連續 4 批不觸發暫時性失敗熔斷。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=1, backoff_sec=())
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        call_seq = 0

        class ContentErrHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                nonlocal call_seq
                call_seq += 1
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                if call_seq <= 2:
                    body = json.dumps({"error": {"message": "bad prompt"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif call_seq <= 6:
                    # 2 批 × (1 + 1 JSON 重試) = 4 次非法 JSON 回應
                    resp_obj = {"choices": [{"message": {"content": "not json"}}]}
                    body = json.dumps(resp_obj).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    resp_obj = {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "segments": [
                                                {
                                                    "segment_id": 5,
                                                    "corrected_text": "第5段成功",
                                                    "applied_corrections": [],
                                                }
                                            ]
                                        }
                                    )
                                }
                            }
                        ]
                    }
                    body = json.dumps(resp_obj).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        srv = _start_test_server(ContentErrHandler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr(
                [{"id": i, "cohere": f"第{i}段", "breeze": f"第{i}段", "qwen3": f"第{i}段"} for i in range(1, 6)]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")
            result = fuse_raw_asr(
                raw,
                provider,
                glossary_repo,
                job_repo,
                job_id,
                "資安",
                "zh",
                config=FusionConfig(batch_size=1),
            )
        finally:
            srv.shutdown()
            srv.server_close()

        assert call_seq == 7
        assert result.circuit_broken is False
        assert result.segment_results[4].method == "llm"
        assert result.segment_results[4].corrected_text == "第5段成功"

    def test_max_consecutive_failures_zero_disables_breaker(
        self,
        glossary_repo: GlossaryRepo,
        job_repo: JobRepo,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """max_consecutive_failures=0 時停用連續失敗熔斷，5 批皆完整執行。"""
        from pipeline.fusion import FusionConfig, fuse_raw_asr

        fast_policy = RetryPolicy(timeout_sec=2.0, max_attempts=2, backoff_sec=(0.01,))
        monkeypatch.setattr("pipeline.fusion.CORRECTION_RETRY_POLICY", fast_policy, raising=False)

        calls = 0

        class Always503Handler(http.server.BaseHTTPRequestHandler):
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

        srv = _start_test_server(Always503Handler)
        try:
            port = srv.server_address[1]
            provider = OpenAICompatProvider(
                f"http://127.0.0.1:{port}/v1",
                model="test-model",
                locality_override="cloud",
            )
            raw = _make_raw_asr(
                [{"id": i, "cohere": f"第{i}段", "breeze": f"第{i}段", "qwen3": f"第{i}段"} for i in range(1, 6)]
            )
            job_id = str(uuid.uuid4())
            job_repo.create_job(job_id, "meeting.m4a", "資安")
            result = fuse_raw_asr(
                raw,
                provider,
                glossary_repo,
                job_repo,
                job_id,
                "資安",
                "zh",
                config=FusionConfig(batch_size=1, max_consecutive_failures=0),
            )
        finally:
            srv.shutdown()
            srv.server_close()

        assert calls == 10  # 5 批 × 2 次嘗試
        assert result.circuit_broken is False
        assert len(result.warnings) == 0



