"""meeting transcribe 的參數驗證順序與詞庫提示詞自動帶入（以替身取代真實轉錄）。"""

from __future__ import annotations

import json
import wave
from pathlib import Path
from struct import pack

import pytest


def _wav(path: Path) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pack("<16000h", *([0] * 16000)))
    return path


def test_local_only_with_cloud_correction_llm_rejected_before_transcription(tmp_path, monkeypatch):
    """--local-only + 雲端 --correction-llm：exit 2，不轉錄、不建立輸出目錄。"""
    import pipeline.transcription as tr
    from pipeline.cli import main

    called = []
    monkeypatch.setattr(tr, "run_transcription", lambda **kw: called.append(kw))
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(out),
              "--local-only", "--correction-llm", "agy", "--no-summary"])
    assert exc.value.code == 2
    assert called == []
    assert not out.exists()


def test_unknown_engine_rejected_before_output_dir(tmp_path):
    from pipeline.cli import main

    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(out),
              "--engines", "nope", "--no-summary"])
    assert exc.value.code == 2
    assert not out.exists()


def test_glossary_prompts_built_automatically(tmp_path, monkeypatch):
    """有 --glossary-url 但沒給 --asr-prompts 時，由詞庫編譯提示詞交給轉錄，用完刪除暫存檔。"""
    import pipeline.transcription as tr
    from pipeline.cli import main
    from pipeline.glossary.repo import open_glossary_repo

    g_url = f"sqlite:///{tmp_path / 'g.db'}"
    repo = open_glossary_repo(g_url)
    repo.add_term("資安署", "資安", "zh")
    repo.close()

    seen = {}

    def _fake(**kw):
        p = Path(kw["asr_prompts_path"])
        seen["path"] = p
        seen["prompts"] = json.loads(p.read_text(encoding="utf-8"))["prompts"]
        raise RuntimeError("停在這裡，不跑後段")

    monkeypatch.setattr(tr, "run_transcription", _fake)
    with pytest.raises(RuntimeError):
        main(["transcribe", str(_wav(tmp_path / "a.wav")), "--output-dir", str(tmp_path / "out"),
              "--glossary-url", g_url, "--no-correction", "--no-summary"])
    assert "資安署" in seen["prompts"]["breeze"]
    assert "資安署" in seen["prompts"]["qwen3"]
    assert not seen["path"].exists()
