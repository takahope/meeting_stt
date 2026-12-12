"""CLI 以 --config 指定非預設設定檔時，profile:<name> 必須從該檔解析（不可退回預設路徑）。"""

from __future__ import annotations

import socket
from pathlib import Path

from pipeline.raw_asr import RawAsr, RawEngineInfo, RawEngineResult, RawSegment, write_raw_asr


def _raw(tmp_path: Path) -> Path:
    p = tmp_path / "m_raw_asr.json"
    write_raw_asr(p, RawAsr(
        recording="m.m4a", language="zh", diarization_backend="nemotron3", asr_prompts_ref={},
        segments=[RawSegment(segment_id=1, start=0.0, end=2.0, speaker="SPEAKER_00",
                             results={"cohere": RawEngineResult(text="測試", words=[], error=None)})],
        engines={"cohere": RawEngineInfo(model="m", runtime="r", seconds=1.0)},
    ))
    return p


def test_import_raw_resolves_profile_from_custom_config(tmp_path: Path, capsys, monkeypatch) -> None:
    from pipeline.cli import main

    with socket.socket() as s:  # 沒人監聽的 port：連線立即失敗，不碰網路
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = tmp_path / "custom.toml"
    cfg.write_text(
        f'[providers.x]\nkind = "openai-compat"\nbase_url = "http://127.0.0.1:{port}/v1"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # 預設路徑下沒有任何設定檔
    monkeypatch.chdir(tmp_path)
    main([
        "import-raw", str(_raw(tmp_path)), "--config", str(cfg),
        "--correction-llm", "profile:x", "--no-summary",
        "--output-dir", str(tmp_path / "out"), "--jobs-db", f"sqlite:///{tmp_path / 'j.db'}",
    ])
    err = capsys.readouterr().err
    assert "找不到" not in err and "不存在" not in err, err


def test_summarize_resolves_profile_from_custom_config(tmp_path: Path, capsys, monkeypatch) -> None:
    """meeting summarize --config X --summary-llm profile:x 也必須從 X 解析。"""
    from pipeline.cli import main

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = tmp_path / "custom.toml"
    cfg.write_text(
        f'[providers.x]\nkind = "openai-compat"\nbase_url = "http://127.0.0.1:{port}/v1"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    transcript = tmp_path / "m_transcript.md"
    transcript.write_text("# 逐字稿\n\n**主持人**：測試\n", encoding="utf-8")
    main(["summarize", str(transcript), "--config", str(cfg), "--summary-llm", "profile:x"])
    err = capsys.readouterr().err
    assert "找不到 LLM 設定檔" not in err and "NameError" not in err, err
