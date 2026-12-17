from __future__ import annotations

from types import SimpleNamespace

from pipeline.glossary.prompts import AsrPrompts, build_pre_asr_prompts, to_engine_prompts


class Repo:
    def __init__(self, language: str = "en") -> None:
        self.language = language

    def list_terms_with_aliases(self, *, domain_tag: str, language: str, status: str):
        if status != "active":
            return []
        return [
            (SimpleNamespace(id=2, canonical_term="OAuth", priority_weight=2.0, hit_count=1), []),
            (SimpleNamespace(id=1, canonical_term="GCB", priority_weight=1.0, hit_count=1), []),
        ]


def test_cloud_prompt_terms_support_english_and_round_trip() -> None:
    prompts = build_pre_asr_prompts(Repo(), "資安", "en")

    assert prompts.prompt_terms == ["OAuth", "GCB"]
    assert prompts.prompts["openai-audio-compat"] is not None
    assert "OAuth" in prompts.prompts["openai-audio-compat"]
    assert prompts.prompts["breeze"] is None
    assert AsrPrompts.from_json(prompts.to_json()).prompt_terms == ["OAuth", "GCB"]


def test_dynamic_cloud_engine_prompt_contains_terms_and_text() -> None:
    prompts = build_pre_asr_prompts(Repo(), "資安", "en")
    mapped = to_engine_prompts(prompts, engine_names=["asr:google"])

    assert mapped["asr:google"].terms == ["OAuth", "GCB"]
    assert "OAuth" in mapped["asr:google"].text


class MultilingualRepo:
    def close(self) -> None:
        pass

    def list_terms_with_aliases(self, *, domain_tag: str, language: str, status: str):
        if status != "active":
            return []
        terms = {
            "zh": [(1, "資安治理", 3.0)],
            "en": [(2, "OAuth", 2.0)],
        }
        return [
            (SimpleNamespace(id=term_id, canonical_term=term, priority_weight=weight, hit_count=1), [])
            for term_id, term, weight in terms.get(language, [])
        ]


def test_auto_cloud_prompt_combines_multilingual_terms() -> None:
    prompts = build_pre_asr_prompts(MultilingualRepo(), "資安", "auto")

    assert prompts.prompt_terms == ["資安治理", "OAuth"]
    assert all(term in prompts.prompts["openai-audio-compat"] for term in prompts.prompt_terms)


def test_compiler_injects_each_cloud_engines_effective_language(tmp_path, monkeypatch) -> None:
    from pipeline.transcription import compile_glossary_asr_prompts

    monkeypatch.setattr(
        "pipeline.glossary.repo.open_glossary_repo",
        lambda _url: MultilingualRepo(),
    )
    path = compile_glossary_asr_prompts(
        "sqlite:///unused.db",
        domain="資安",
        language="zh",
        engines=["asr:zh-engine", "asr:en-engine"],
        engine_languages={"asr:en-engine": "en"},
    )

    assert path is not None
    prompts = AsrPrompts.from_json(path.read_text(encoding="utf-8"))
    mapped = to_engine_prompts(prompts, engine_names=["asr:zh-engine", "asr:en-engine"])
    assert mapped["asr:zh-engine"].terms == ["資安治理"]
    assert "資安治理" in mapped["asr:zh-engine"].text
    assert "OAuth" not in mapped["asr:zh-engine"].text
    assert mapped["asr:en-engine"].terms == ["OAuth"]
    assert "OAuth" in mapped["asr:en-engine"].text
    assert "資安治理" not in mapped["asr:en-engine"].text
