"""全測試共用 fixture。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """把 HOME 指向暫存目錄，避免 CLI 預設的 ~/.local/share/meeting-stt/jobs.db
    與 ~/.config/meeting-stt/ 設定檔在測試時讀寫使用者真實家目錄。"""
    real_home = Path.home()
    # 保留真實的 Hugging Face 快取，否則 Mac 煙霧測試會把模型重新下載到暫存目錄
    if "HF_HOME" not in os.environ:
        monkeypatch.setenv("HF_HOME", str(real_home / ".cache" / "huggingface"))
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
