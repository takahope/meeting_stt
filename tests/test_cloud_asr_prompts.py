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
