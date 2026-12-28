from types import SimpleNamespace

import pytest

from pipeline.config import ProviderProfile
from pipeline.llm.registry import parse_provider
from pipeline.summary_method import resolve_options, LOW, BASE


def test_independent_inheritance():
    cfg = SimpleNamespace(summary_llm="qwen4-calibrated", pipeline=SimpleNamespace(
        summary_llm="profile:other", summary_options={"low_temperature": False}))
    assert resolve_options(cfg) == {"method": "checked", "low_temperature": False, "sampling": {}}
    assert resolve_options(cfg, "profile:third", {"method": "standard"})["method"] == "standard"


def test_other_model_and_stage_sampling():
    profile = ProviderProfile(kind="llama-server", model_path="/private/test.gguf")
    def build(**options):
        return parse_provider("profile:other", purpose="summary", profiles={"other": profile},
                              summary_options=options)
    checked = build(method="checked", low_temperature=True)
    assert checked._assess_sampling == LOW
    assert checked._temperature == BASE["temperature"]
    assert checked.summary_settings["model"] == "test.gguf"
    assert build(low_temperature=True)._temperature == LOW["temperature"]
    assert build(method="checked", sampling={**LOW, "top_k": 5})._assess_sampling["top_k"] == 5
    assert build()._temperature == profile.temperature


@pytest.mark.parametrize("options", [{"method": "checked"}, {"method": "invalid"},
    {"low_temperature": True}, {"sampling": {**LOW, "top_k": False}}])
def test_invalid_combination(options):
    with pytest.raises(ValueError):
        parse_provider("agy", purpose="summary", summary_options=options)


def test_endpoint_changes_only_assessment(monkeypatch):
    import json
    profile = ProviderProfile(kind="openai-compat", base_url="http://localhost:8080/v1",
                              supports_summary_json=True, supports_sampling=True)
    provider = parse_provider("profile:remote", purpose="summary", profiles={"remote": profile},
                              summary_options={"method": "checked", "low_temperature": True})
    sent = []
    def transport(*args, **kwargs):
        sent.append(json.loads(kwargs["body"]))
        return 200, {}, b'{"choices":[{"message":{"content":"ok"}}]}'
    monkeypatch.setattr(provider, "_transport", transport)
    for stage in ("segment", "assess", "compose"):
        provider.complete("", "test", json_schema={"name": stage})
    assert [{k: p[k] for k in BASE} for p in sent] == [BASE, LOW, BASE]
    profile.locality = "cloud"
    with pytest.raises(ValueError, match="本機模型"):
        parse_provider("profile:remote", purpose="summary", profiles={"remote": profile},
                       summary_options={"method": "checked"})
