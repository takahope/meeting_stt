"""pipeline.prompts：提示詞範本載入器。

所有提示詞範本集中存放於此套件；以 importlib.resources 讀取，
安裝後仍可正確存取（見 pyproject.toml package-data 設定）。

範本語法：{placeholder_name}，僅支援 ASCII 識別字（a-z, A-Z, 0-9, _，不可
以數字開頭）。JSON 大括號（如 ``{"key": "value"}``）不受影響，因為大括號內
緊接的是引號或非識別字字元。

提供多餘或缺少替換值時，render() 會立即拋出 KeyError，不靜默失敗。
"""
from __future__ import annotations

import importlib.resources
import re

# 只匹配 {identifier}，不匹配 JSON 的 {"key": ...}
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def load_prompt(name: str) -> str:
    """讀取 pipeline/prompts/<name> 的文字內容，去除結尾換行。

    Parameters
    ----------
    name:
        檔名，含副檔名，例如 ``"summary.md"``、``"asr_breeze.txt"``。

    Raises
    ------
    FileNotFoundError
        檔案不存在時。
    """
    package = importlib.resources.files(__name__)
    text = (package / name).read_text(encoding="utf-8")
    return text.rstrip("\n")


def render(name: str, **values: str) -> str:
    """讀取提示詞範本並以 values 替換 {placeholder}。

    Parameters
    ----------
    name:
        同 load_prompt 的 name 參數。
    **values:
        替換值，鍵名必須與範本中的佔位符完全相符；多餘或缺少均視為程式錯誤。

    Returns
    -------
    str
        替換後的完整提示詞文字。

    Raises
    ------
    KeyError
        範本中存在但未提供的佔位符，或提供了範本中不存在的鍵。
    """
    template = load_prompt(name)
    found = set(_PLACEHOLDER_RE.findall(template))
    missing = found - set(values)
    extra = set(values) - found
    if missing:
        raise KeyError(
            f"prompt '{name}' 缺少必要替換值：{sorted(missing)}"
        )
    if extra:
        raise KeyError(
            f"提供了 prompt '{name}' 中未定義的替換值：{sorted(extra)}"
        )
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], template)
