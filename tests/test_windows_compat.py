"""Ticket 04 — 原生 Windows 網路傳輸、子程序編碼、執行檔解析、SQLite 路徑與舊入口保護測試。"""
from __future__ import annotations

import errno
import select as _select
import socket as _socket
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


# ── 1. Winsock 非阻塞 TCP connect ────────────────────────────────────────────


class TestWinsockAbortableTcpConnect:
    """驗證非阻塞 TCP connect 在 Winsock 錯誤碼與 exceptional 集合下的行為。"""

    @pytest.mark.parametrize(
        ("wsa_name", "wsa_code"),
        [
            ("WSAEWOULDBLOCK", 10035),
            ("WSAEINPROGRESS", 10036),
        ],
    )
    def test_connect_treats_winsock_in_progress_errnos_and_fails_immediately_on_exceptional(
        self, monkeypatch, wsa_name: str, wsa_code: int
    ) -> None:
        from pipeline.cancellation import CancelToken
        from pipeline.llm.providers.openai_compat import _AbortableHTTPConnection

        monkeypatch.setattr(errno, wsa_name, wsa_code, raising=False)

        select_calls: list[tuple[list, list, list, float | None]] = []

        class _RefusedSock:
            def __init__(self, af, socktype, proto) -> None:
                self.closed = False

            def setblocking(self, flag: bool) -> None:
                pass

            def settimeout(self, timeout: float | None) -> None:
                pass

            def bind(self, addr) -> None:
                pass

            def connect_ex(self, sa) -> int:
                return wsa_code

            def getsockopt(self, level: int, optname: int) -> int:
                assert level == _socket.SOL_SOCKET
                assert optname == _socket.SO_ERROR
                return errno.ECONNREFUSED

            def shutdown(self, how: int) -> None:
                pass

            def close(self) -> None:
                self.closed = True

        created: list[_RefusedSock] = []

        def _fake_socket(af, socktype, proto=0):
            s = _RefusedSock(af, socktype, proto)
            created.append(s)
            return s

        def _fake_select(r, w, x, timeout=None):
            select_calls.append((list(r), list(w), list(x), timeout))
            # 模擬 Winsock：連線拒絕只出現在 exceptional 集合，writable 為空
            return [], [], list(x)

        monkeypatch.setattr(
            _socket,
            "getaddrinfo",
            lambda host, port, type=0: [
                (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
            ],
        )
        monkeypatch.setattr(_socket, "socket", _fake_socket)
        monkeypatch.setattr(_select, "select", _fake_select)

        token = CancelToken()
        conn = _AbortableHTTPConnection("127.0.0.1", port=9999, timeout=30.0, cancel_token=token)

        t0 = time.monotonic()
        with pytest.raises(OSError) as exc_info:
            conn.connect()
        elapsed = time.monotonic() - t0

        assert exc_info.value.errno == errno.ECONNREFUSED
        assert elapsed < 1.0
        assert len(select_calls) == 1
        r_list, w_list, x_list, _ = select_calls[0]
        assert r_list == []
        assert w_list == [created[0]]
        assert x_list == [created[0]]
        assert created[0].closed is True

    def test_connect_preserves_winsock_error_code_when_strerror_unknown(self, monkeypatch) -> None:
        from pipeline.cancellation import CancelToken
        from pipeline.llm.providers.openai_compat import _AbortableHTTPConnection

        wsa_code = 10061  # WSAECONNREFUSED
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(errno, "WSAEWOULDBLOCK", 10035, raising=False)
        monkeypatch.setattr("os.strerror", lambda code: "Unknown error")

        class _RefusedSock:
            def setblocking(self, flag: bool) -> None:
                pass

            def settimeout(self, timeout: float | None) -> None:
                pass

            def bind(self, addr) -> None:
                pass

            def connect_ex(self, sa) -> int:
                return 10035

            def getsockopt(self, level: int, optname: int) -> int:
                return wsa_code

            def shutdown(self, how: int) -> None:
                pass

            def close(self) -> None:
                pass

        monkeypatch.setattr(
            _socket,
            "getaddrinfo",
            lambda host, port, type=0: [
                (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
            ],
        )
        monkeypatch.setattr(_socket, "socket", lambda af, st, pr=0: _RefusedSock())
        monkeypatch.setattr(_select, "select", lambda r, w, x, timeout=None: ([], [], list(x)))

        conn = _AbortableHTTPConnection("127.0.0.1", port=9999, timeout=30.0, cancel_token=CancelToken())
        with pytest.raises(OSError) as exc_info:
            conn.connect()

        assert exc_info.value.errno == wsa_code
        assert "10061" in str(exc_info.value)
        assert "Winsock error 10061" in str(exc_info.value)


# ── 2. 子程序 UTF-8 編碼 ──────────────────────────────────────────────────────


class TestSubprocessUtf8Encoding:
    """驗證 FFmpeg 與 CLI Provider 子程序顯式指定 encoding='utf-8', errors='replace'。"""

    def test_normalized_audio_wav_uses_utf8_replace(self, tmp_path: Path) -> None:
        from pipeline.audio import normalized_audio_wav

        audio = tmp_path / "meeting.m4a"
        audio.write_bytes(b"fake")
        fake_proc = MagicMock(returncode=0)
        fake_proc.poll.return_value = 0
        fake_proc.communicate.return_value = ("", "")

        with patch("pipeline.audio.subprocess.Popen", return_value=fake_proc) as mock_popen:
            with normalized_audio_wav(audio):
                pass

        kwargs = mock_popen.call_args.kwargs
        assert kwargs.get("text") is True
        assert kwargs.get("encoding") == "utf-8"
        assert kwargs.get("errors") == "replace"

    def test_run_cli_subprocess_uses_utf8_replace(self) -> None:
        from pipeline.llm.providers._cli import run_cli_subprocess

        captured_kwargs: dict = {}

        def _fake_popen(cmd, **kwargs):
            captured_kwargs.update(kwargs)
            proc = MagicMock(returncode=0)
            proc.communicate.return_value = ("摘要內容", "")
            return proc

        out = run_cli_subprocess(
            ["fake-cli", "-p", "hi"],
            cli_label="fake-cli",
            not_found_message="not found",
            popen_fn=_fake_popen,
        )

        assert out == "摘要內容"
        assert captured_kwargs.get("text") is True
        assert captured_kwargs.get("encoding") == "utf-8"
        assert captured_kwargs.get("errors") == "replace"

    def test_review_api_ffprobe_uses_utf8_replace_and_shutil_which(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        import json as _json
        import subprocess as _subprocess
        from fastapi.testclient import TestClient
        from pipeline.glossary.repo import open_job_repo
        from pipeline.review_api import create_app

        cfg = tmp_path / "config.toml"
        cfg.write_text(
            'privacy = "allow-cloud"\n\n[pipeline]\nengines = ["asr:remote"]\n'
            'timing_engine = "asr:remote"\ndiarization = "none"\n'
            'no_summary = true\nno_correction = true\n\n'
            '[asr_providers.remote]\nkind = "openai-audio-compat"\n'
            'base_url = "https://api.example.test/v1"\nmodel = "whisper-1"\n',
            encoding="utf-8",
        )
        db = f"sqlite:///{tmp_path / 'jobs.db'}"
        open_job_repo(db).close()

        captured: dict = {}

        def _fake_run(cmd, **kwargs):
            captured["cmd"] = list(cmd)
            captured["kwargs"] = dict(kwargs)
            return MagicMock(
                returncode=0,
                stdout=_json.dumps({"streams": [{"codec_type": "audio", "duration": "1.5"}]}),
                stderr="",
            )

        monkeypatch.setattr(
            "shutil.which",
            lambda name: r"C:\Tools\ffprobe.exe" if name == "ffprobe" else None,
        )
        monkeypatch.setattr(_subprocess, "run", _fake_run)

        app = create_app(
            jobs_db_url=db,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
            job_executor=lambda task: None,
        )
        client = TestClient(app)
        resp = client.post(
            "/api/v1/recordings",
            files={"audio": ("meeting.m4a", b"fake-audio", "audio/mp4")},
        )
        assert resp.status_code == 202, resp.text
        assert captured["cmd"][0] == r"C:\Tools\ffprobe.exe"
        assert captured["kwargs"].get("text") is True
        assert captured["kwargs"].get("encoding") == "utf-8"
        assert captured["kwargs"].get("errors") == "replace"

    def test_normalized_audio_wav_resolves_ffmpeg_via_shutil_which(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        from pipeline.audio import normalized_audio_wav

        audio = tmp_path / "meeting.m4a"
        audio.write_bytes(b"fake")
        seen_cmds: list[list[str]] = []

        def _fake_popen(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            proc = MagicMock(returncode=0)
            proc.poll.return_value = 0
            proc.communicate.return_value = ("", "")
            return proc

        monkeypatch.setattr(
            "shutil.which",
            lambda name: r"C:\Tools\ffmpeg.exe" if name == "ffmpeg" else None,
        )
        with patch("pipeline.audio.subprocess.Popen", side_effect=_fake_popen):
            with normalized_audio_wav(audio):
                pass
        assert seen_cmds[0][0] == r"C:\Tools\ffmpeg.exe"

        monkeypatch.setattr("shutil.which", lambda name: None)
        with patch("pipeline.audio.subprocess.Popen", side_effect=_fake_popen):
            with normalized_audio_wav(audio):
                pass
        assert seen_cmds[1][0] == "ffmpeg"


# ── 3. 可執行檔解析與 Windows _rss_mb 退回 ────────────────────────────────────


class TestExecutableResolutionAndWindowsRss:
    """驗證啟動前以 shutil.which 解析完整路徑，以及 Windows 無 psutil 時 _rss_mb 回傳 None。"""

    def test_run_cli_subprocess_resolves_executable_via_shutil_which(self, monkeypatch) -> None:
        from pipeline.llm.providers._cli import run_cli_subprocess

        seen_cmds: list[list[str]] = []

        def _fake_popen(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            proc = MagicMock(returncode=0)
            proc.communicate.return_value = ("ok", "")
            return proc

        monkeypatch.setattr("shutil.which", lambda name: r"C:\Tools\agy.cmd" if name == "agy" else None)

        run_cli_subprocess(
            ["agy", "-p", "hello"],
            cli_label="agy",
            not_found_message="missing",
            popen_fn=_fake_popen,
        )
        run_cli_subprocess(
            ["missing-cli", "-p", "hello"],
            cli_label="missing-cli",
            not_found_message="missing",
            popen_fn=_fake_popen,
        )

        assert seen_cmds[0] == [r"C:\Tools\agy.cmd", "-p", "hello"]
        assert seen_cmds[1] == ["missing-cli", "-p", "hello"]

    def test_local_provider_resolves_llama_server_via_shutil_which(self, monkeypatch) -> None:
        from pipeline.llm.providers import local as local_mod
        from pipeline.llm.providers.local import LocalProvider

        seen_cmds: list[list[str]] = []

        def _fake_popen(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            proc = MagicMock()
            proc.poll.return_value = None
            return proc

        monkeypatch.setattr(
            "shutil.which",
            lambda name: r"C:\llama\llama-server.exe" if name == "llama-server" else None,
        )
        monkeypatch.setattr(local_mod.subprocess, "Popen", _fake_popen)
        monkeypatch.setattr(local_mod.urllib.request, "urlopen", MagicMock())
        monkeypatch.setattr(local_mod, "_find_free_port", lambda: 18080)

        p = LocalProvider(r"C:\models\qwen.gguf")
        p._start()
        p._stop()

        assert seen_cmds[0][0] == r"C:\llama\llama-server.exe"
        assert seen_cmds[0][1:6] == ["-m", r"C:\models\qwen.gguf", "--port", "18080", "--jinja"]

    def test_llama_server_manager_resolves_cmd_via_shutil_which(self, monkeypatch) -> None:
        import pipeline.llm.llama_server_manager as mgr_mod
        from pipeline.llm.llama_server_manager import _ServerInstance

        seen_cmds: list[list[str]] = []

        def _fake_popen(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            proc = MagicMock()
            proc.poll.return_value = None
            return proc

        monkeypatch.setattr(
            "shutil.which",
            lambda name: r"C:\llama\llama-server.exe" if name == "llama-server" else None,
        )
        monkeypatch.setattr(mgr_mod, "_find_free_port", lambda: 18081)
        monkeypatch.setattr(mgr_mod.urllib.request, "urlopen", MagicMock())

        inst = _ServerInstance(
            model_path=r"C:\models\qwen.gguf",
            idle_timeout_sec=60,
            clock=time.monotonic,
            popen_factory=_fake_popen,
            llama_server_cmd="llama-server",
            extra_args=[],
        )
        inst.ensure_ready()
        inst.stop()

        assert seen_cmds[0][0] == r"C:\llama\llama-server.exe"

    def test_rss_mb_on_win32_returns_none_without_calling_ps_when_psutil_missing(
        self, monkeypatch
    ) -> None:
        import builtins
        import pipeline.llm.llama_server_manager as mgr_mod

        real_import = builtins.__import__

        def _block_psutil(name, *args, **kwargs):
            if name == "psutil":
                raise ImportError("No module named 'psutil'")
            return real_import(name, *args, **kwargs)

        ps_mock = MagicMock()
        monkeypatch.setattr(builtins, "__import__", _block_psutil)
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(mgr_mod.subprocess, "check_output", ps_mock)

        assert mgr_mod._rss_mb(12345) is None
        ps_mock.assert_not_called()

    def test_rss_mb_on_win32_uses_psutil_when_available(self, monkeypatch) -> None:
        import types
        import pipeline.llm.llama_server_manager as mgr_mod

        fake_proc = MagicMock()
        fake_proc.memory_info.return_value = types.SimpleNamespace(rss=256 * 1024 * 1024)
        fake_psutil = types.SimpleNamespace(Process=lambda pid: fake_proc)
        monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
        monkeypatch.setattr(sys, "platform", "win32")

        assert mgr_mod._rss_mb(12345) == 256.0


# ── 4. Windows SQLite URL 正規化 ──────────────────────────────────────────────


class TestWindowsSqliteUrlNormalization:
    """驗證 open_glossary_repo / open_job_repo 正規化 Windows 磁碟機路徑且不破壞 POSIX 路徑。"""

    @pytest.mark.parametrize(
        ("url", "expected_path"),
        [
            (r"sqlite:///C:\Users\me\meeting.db", r"C:\Users\me\meeting.db"),
            ("sqlite:///C:/Users/me/meeting.db", "C:/Users/me/meeting.db"),
            ("sqlite:////C:/Users/me/meeting.db", "C:/Users/me/meeting.db"),
            (r"sqlite:////c:\Users\me\meeting.db", r"c:\Users\me\meeting.db"),
            ("sqlite:////Users/me/.local/share/meeting-stt/jobs.db", "/Users/me/.local/share/meeting-stt/jobs.db"),
            ("sqlite:///relative/jobs.db", "relative/jobs.db"),
            ("sqlite:///:memory:", ":memory:"),
        ],
    )
    def test_open_glossary_repo_normalizes_sqlite_url(self, monkeypatch, url: str, expected_path: str) -> None:
        from pipeline.glossary import repo as repo_mod

        captured: list[str] = []

        class _FakeGlossaryRepo:
            def __init__(self, db_path: str) -> None:
                captured.append(db_path)

        monkeypatch.setattr(repo_mod, "_SqliteGlossaryRepo", _FakeGlossaryRepo)
        repo_mod.open_glossary_repo(url)
        assert captured == [expected_path]

    @pytest.mark.parametrize(
        ("url", "expected_path"),
        [
            (r"sqlite:///C:\Users\me\jobs.db", r"C:\Users\me\jobs.db"),
            ("sqlite:///C:/Users/me/jobs.db", "C:/Users/me/jobs.db"),
            ("sqlite:////C:/Users/me/jobs.db", "C:/Users/me/jobs.db"),
            (r"sqlite:////c:\Users\me\jobs.db", r"c:\Users\me\jobs.db"),
            ("sqlite:////Users/me/.local/share/meeting-stt/jobs.db", "/Users/me/.local/share/meeting-stt/jobs.db"),
            ("sqlite:///relative/jobs.db", "relative/jobs.db"),
            ("sqlite:///:memory:", ":memory:"),
        ],
    )
    def test_open_job_repo_normalizes_sqlite_url(self, monkeypatch, url: str, expected_path: str) -> None:
        from pipeline.glossary import repo as repo_mod

        captured: list[str] = []

        class _FakeJobRepo:
            def __init__(self, db_path: str) -> None:
                captured.append(db_path)

        monkeypatch.setattr(repo_mod, "_SqliteJobRepo", _FakeJobRepo)
        repo_mod.open_job_repo(url)
        assert captured == [expected_path]

    @pytest.mark.parametrize(
        ("url", "expected_path"),
        [
            (r"sqlite:///C:\Users\me\voiceprints.db", r"C:\Users\me\voiceprints.db"),
            ("sqlite:///C:/Users/me/voiceprints.db", "C:/Users/me/voiceprints.db"),
            ("sqlite:////C:/Users/me/voiceprints.db", "C:/Users/me/voiceprints.db"),
            (r"sqlite:////c:\Users\me\voiceprints.db", r"c:\Users\me\voiceprints.db"),
            ("sqlite:////Users/me/.local/share/meeting-stt/voiceprints.db", "/Users/me/.local/share/meeting-stt/voiceprints.db"),
            ("sqlite:///relative/voiceprints.db", "relative/voiceprints.db"),
            ("sqlite:///:memory:", ":memory:"),
        ],
    )
    def test_open_voiceprint_repo_normalizes_sqlite_url(self, monkeypatch, url: str, expected_path: str) -> None:
        from pipeline.voiceprint import repo as vp_repo_mod

        captured: list[str] = []

        class _FakeVoiceprintRepo:
            def __init__(self, db_path: str, clips_path: Path) -> None:
                captured.append(db_path)

        monkeypatch.setattr(vp_repo_mod, "_SqliteVoiceprintRepo", _FakeVoiceprintRepo)
        vp_repo_mod.open_voiceprint_repo(url)
        assert captured == [expected_path]


# ── 5. 舊版單引擎相容入口非 macOS 保護 ─────────────────────────────────────────


class TestLegacyEntryPointGuard:
    """驗證 meeting_pipeline.py 在非 darwin 平台立即印出繁中引導並回傳非零結束碼。"""

    @pytest.mark.parametrize("platform", ["win32", "linux"])
    def test_main_exits_nonzero_with_guidance_on_non_darwin(
        self, monkeypatch, capsys, platform: str
    ) -> None:
        import meeting_pipeline as mp

        monkeypatch.setattr(sys, "platform", platform)
        parse_mock = MagicMock()
        run_mock = MagicMock()
        monkeypatch.setattr(mp, "parse_args", parse_mock)
        monkeypatch.setattr(mp, "run_pipeline", run_mock)

        exit_code = mp.main(["meeting.m4a"])

        assert exit_code != 0
        err = capsys.readouterr().err
        assert "macOS" in err
        assert "meeting" in err
        assert "meeting serve" in err
        parse_mock.assert_not_called()
        run_mock.assert_not_called()




