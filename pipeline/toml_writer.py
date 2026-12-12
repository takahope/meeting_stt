"""通用 TOML 序列化器（stdlib only，不依賴第三方 TOML 寫入庫）。

支援型別：字串、布林、整數、浮點數、純量陣列、任意深度的巢狀表，以及表陣列
（``[[name]]``）。同一張表可同時含純量與子表。``None`` 值一律略過。

Round-trip 相容：``tomllib.loads(serialize_toml(d)) == d``（略過 ``None`` 後）。
"""
from __future__ import annotations

import re
from typing import Any

_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _escape_toml_string(s: str) -> str:
    """把字串轉成 TOML 基本字串內容（雙引號內）所需的跳脫形式。"""
    out: list[str] = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return "".join(out)


def _key(k: str) -> str:
    """裸鍵可直接輸出，其餘（含點、空白、中文）以引號包住。"""
    return k if _BARE_KEY.match(k) else f'"{_escape_toml_string(k)}"'


def _value(v: Any) -> str:
    """序列化純量或純量陣列。"""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return f'"{_escape_toml_string(v)}"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v if x is not None) + "]"
    raise TypeError(f"不支援的 TOML 值型別：{type(v).__name__}")


def _is_table_array(v: Any) -> bool:
    return isinstance(v, (list, tuple)) and bool(v) and all(isinstance(x, dict) for x in v)


def _emit_table(
    path: list[str], table: dict, lines: list[str], *, header: str | None, force_header: bool = False
) -> None:
    """輸出一張表：先純量，再子表與表陣列（TOML 規定純量必須在子表標頭之前）。

    一般表若只含子表可省略自身標頭（隱式定義）；表陣列的每個元素都必須輸出標頭。
    """
    scalars = [
        (k, v) for k, v in table.items()
        if v is not None and not isinstance(v, dict) and not _is_table_array(v)
    ]
    if header is not None and (force_header or scalars or not any(
        isinstance(v, dict) or _is_table_array(v) for v in table.values()
    )):
        if lines:
            lines.append("")
        lines.append(header)
    for k, v in scalars:
        lines.append(f"{_key(k)} = {_value(v)}")

    for k, v in table.items():
        if isinstance(v, dict):
            sub = [*path, k]
            _emit_table(sub, v, lines, header="[" + ".".join(_key(p) for p in sub) + "]")
        elif _is_table_array(v):
            sub = [*path, k]
            for item in v:
                _emit_table(
                    sub, item, lines,
                    header="[[" + ".".join(_key(p) for p in sub) + "]]",
                    force_header=True,
                )


def serialize_toml(data: dict) -> str:
    """把設定字典序列化為 TOML 字串；空 dict 回傳 ``""``。"""
    lines: list[str] = []
    _emit_table([], data, lines, header=None)
    return "\n".join(lines) + "\n" if lines else ""
