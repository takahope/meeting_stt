"""
常見詞詞典模組（Ticket 18）。

從 jieba（fxsjy/jieba 與 ldkrsi/jieba-zh_TW）下載詞典（固定 commit + sha256），
取各行第一欄建立聯集，提供 ``is_common_word(text)`` 查詢。

詞典來源（MIT 授權）：
  dict.txt.big  — https://github.com/fxsjy/jieba
  dict.txt      — https://github.com/ldkrsi/jieba-zh_TW

快取目錄：~/.cache/meeting_stt/dicts/（可用環境變數 MEETING_DICT_DIR 覆寫）。
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable

# ── 固定來源（2026-12-11 查得）────────────────────────────────────────────

_DICT_SOURCES: list[tuple[str, str, str]] = [
    # (filename, url, expected_sha256)
    (
        "dict.txt.big",
        "https://raw.githubusercontent.com/fxsjy/jieba/"
        "67fa2e36e72f69d9134b8a1037b83fbb070b9775/extra_dict/dict.txt.big",
        "b16011275c42955ccd81fc1adecc93a59dbb7926af69d93fc95d4943d40f6aad",
    ),
    (
        "jieba_zh_TW_dict.txt",
        "https://raw.githubusercontent.com/ldkrsi/jieba-zh_TW/"
        "38694b9d6d306f1338351a97f2ef942ba6759e75/jieba/dict.txt",
        "72250ef62afd80f56044befbcaaa39a8450c4efbf61ca1f70f45cc92fb654ac5",
    ),
]


def _default_dict_dir() -> Path:
    """回傳詞典快取目錄（可由 MEETING_DICT_DIR 環境變數覆寫）。"""
    env = os.environ.get("MEETING_DICT_DIR")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "meeting_stt" / "dicts"


def _sha256_file(path: Path) -> str:
    """計算檔案的 sha256（hex）。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_file(url: str, dest: Path) -> None:
    """以 urllib 下載 url，原子性寫入 dest（先寫 .tmp 再 os.replace）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            with urllib.request.urlopen(url, timeout=30) as resp:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# 全域快取（None = 未嘗試；set = 已載入；"unavailable" = 失敗）
_common_words_cache: set[str] | None | str = None
# 上次載入失敗的時間（time.monotonic）；冷卻期內不重試，避免每個請求都卡在下載
_common_words_failed_at: float | None = None
_COMMON_WORDS_RETRY_SECONDS = 300.0


def _load_common_words(
    dict_dir: Path | None = None,
    downloader: Callable[[str, Path], None] | None = None,
    expected_hashes: dict[str, str] | None = None,
) -> set[str] | None:
    """載入常見詞集合。

    首次呼叫時下載（若本機無快取），驗證 sha256，讀取每行第一欄建 set。
    任一詞典下載失敗或雜湊不符 → 回傳 None（表示詞典不可用）。

    Args:
        dict_dir:       詞典快取目錄（None → 預設路徑）。
        downloader:     下載函式（預設 _download_file），可注入以供測試。
        expected_hashes: 覆寫雜湊驗證值的 dict（filename → sha256），
                         供測試使用 fixture 詞典繞過網路驗證。

    Returns:
        常見詞 set；詞典不可用時回傳 None。
    """
    base = dict_dir or _default_dict_dir()
    dl = downloader or _download_file
    words: set[str] = set()

    for filename, url, default_hash in _DICT_SOURCES:
        expected_hash = (expected_hashes or {}).get(filename, default_hash)
        dest = base / filename

        # 嘗試下載（若本機尚無此檔）
        if not dest.exists():
            try:
                dl(url, dest)
            except Exception:
                return None  # 下載失敗 → 詞典不可用

        # 驗證 sha256
        actual = _sha256_file(dest)
        if actual != expected_hash:
            return None  # 雜湊不符 → 詞典不可用

        # 讀取每行第一欄
        try:
            with dest.open(encoding="utf-8", errors="replace") as f:
                for line in f:
                    col = line.split()
                    if col:
                        words.add(col[0])
        except Exception:
            return None

    return words


def _get_common_words(
    dict_dir: Path | None = None,
    downloader: Callable[[str, Path], None] | None = None,
    expected_hashes: dict[str, str] | None = None,
) -> set[str] | None:
    """取得全域常見詞快取（有注入參數時不使用快取，直接呼叫 _load_common_words）。"""
    global _common_words_cache
    # 有注入參數 → 不用全域快取（通常是測試）
    if dict_dir is not None or downloader is not None or expected_hashes is not None:
        return _load_common_words(dict_dir=dict_dir, downloader=downloader, expected_hashes=expected_hashes)

    global _common_words_failed_at
    if isinstance(_common_words_cache, set):
        return _common_words_cache
    # 失敗不永久快取：長駐的 meeting serve 遇到一次網路抖動後，冷卻期過了就重試
    if _common_words_failed_at is not None and (
        time.monotonic() - _common_words_failed_at < _COMMON_WORDS_RETRY_SECONDS
    ):
        return None
    result = _load_common_words()
    if result is None:
        _common_words_failed_at = time.monotonic()
        return None
    _common_words_cache = result
    _common_words_failed_at = None
    return result


def is_common_word(
    text: str,
    *,
    dict_dir: Path | None = None,
    downloader: Callable[[str, Path], None] | None = None,
    expected_hashes: dict[str, str] | None = None,
) -> bool | None:
    """判斷 text 是否為常見詞。

    使用前先以 OpenCC s2twp 正規化，同時也查原字。

    Args:
        text:           要查詢的文字。
        dict_dir:       詞典快取目錄（測試用覆寫）。
        downloader:     下載函式（測試用注入）。
        expected_hashes: 雜湊覆寫（測試用）。

    Returns:
        True  → 是常見詞；
        False → 不是常見詞；
        None  → 詞典不可用（下載失敗或雜湊不符），呼叫方應視同不升級。
    """
    words = _get_common_words(
        dict_dir=dict_dir,
        downloader=downloader,
        expected_hashes=expected_hashes,
    )
    if words is None:
        return None

    # 查原字
    if text in words:
        return True

    # 嘗試 OpenCC s2twp 正規化後再查
    try:
        import opencc  # type: ignore[import]
        converted = opencc.OpenCC("s2twp").convert(text)
        if converted in words:
            return True
    except Exception:
        pass

    return False
