"""總結方法與取樣分層繼承。只有舊版規格會同時指定模型和方法。"""
from pathlib import Path
import json
import os

BASE = dict(temperature=0.3, top_p=0.85, top_k=15, min_p=0.02)
LOW = dict(temperature=0.1, top_p=0.8, top_k=10, min_p=0.03)
ALIASES = ("qwen4-checked", "qwen4-calibrated")


def validate_options(options):
    from pipeline.config import validate_llama_server_params

    if options is None:
        return {}
    if not isinstance(options, dict) or options.keys() - {"method", "low_temperature", "sampling"}:
        raise ValueError("總結設定僅接受 method、low_temperature、sampling")
    if options.get("method", "standard") not in ("standard", "checked"):
        raise ValueError("整理方法須為 standard 或 checked")
    if type(options.get("low_temperature", False)) is not bool:
        raise ValueError("低溫取樣須為布林值")
    sampling = options.get("sampling", {})
    if not isinstance(sampling, dict) or (sampling and sampling.keys() != BASE.keys()):
        raise ValueError("自訂取樣須同時指定 temperature、top_p、top_k、min_p")
    try:
        validate_llama_server_params(**sampling)
    except OverflowError as exc:
        raise ValueError("取樣參數超出可接受範圍") from exc
    return options


def layer(spec, options):
    legacy = {}
    if spec in ALIASES:
        legacy = dict(method="checked", low_temperature=spec == ALIASES[1], sampling={})
    return {**legacy, **validate_options(options)}


def resolve_options(cfg, spec=None, options=None):
    pl = getattr(cfg, "pipeline", None)
    return {
        **layer(getattr(cfg, "summary_llm", None) or getattr(cfg, "llm", None),
                getattr(cfg, "summary_options", None)),
        **layer(getattr(pl, "summary_llm", None), getattr(pl, "summary_options", None)),
        **layer(spec, options),
    }


def safe_name(value):
    if not isinstance(value, str) or "://" in value or "@" in value or "?" in value:
        return ""
    return Path(value).name[:200]


def read_settings(summary):
    if not summary or summary.is_symlink() or not summary.is_file():
        return None
    path = summary.with_name(summary.stem + "_settings.json")
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with open(path, encoding="utf-8", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as f:
            data = json.loads(f.read(8192))
        result = validate_options(dict(method=data["method"], low_temperature=data["low_temperature"]))
        for key in ("base", "assessment"):
            if data.get(key):
                result[key] = validate_options({"sampling": data[key]})["sampling"]
        return dict(result, model=safe_name(data["model"]), profile=safe_name(data.get("profile")))
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        return None
