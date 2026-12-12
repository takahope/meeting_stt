"""pipeline.toml_writer round-trip 測試。"""

from __future__ import annotations

import tomllib

import pytest

from pipeline.toml_writer import serialize_toml


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"a": "x", "b": True, "c": 3, "d": 1.5, "e": ["p", "q"]},
        {"providers": {"lm": {"kind": "openai-compat", "base_url": "http://h/v1"}}},
        {"server": {"port": 9000, "tls": {"enabled": True, "deep": {"k": "v"}}}},
        {"s": 'quote " back \\ nl \n tab \t 中文', "t": {"u": {"v": {"w": [1, 2]}}}},
        {"dotted.key": "v", "t": {"空 白": 1}},
        {"arr_of_tables": [{"a": 1}, {"a": 2, "sub": {"b": "c"}}]},
    ],
)
def test_serialize_toml_roundtrip(data: dict) -> None:
    assert tomllib.loads(serialize_toml(data)) == data


def test_serialize_toml_skips_none() -> None:
    assert tomllib.loads(serialize_toml({"a": None, "t": {"b": None, "c": 1}})) == {"t": {"c": 1}}
