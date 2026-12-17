"""ASR 引擎規格解析與 ADR 0002 隱私守門（API／CLI 共用）。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from pipeline.config import AsrProviderProfile, KNOWN_ASR_ENGINES


def validate_asr_engines(
    raw_items: Iterable[object],
    asr_profiles: Mapping[str, AsrProviderProfile] | None = None,
    *,
    allow_whisper: bool = False,
) -> list[str]:
    """正規化、去重並驗證非空的本機與 ``asr:<name>`` 引擎清單。"""
    cleaned: list[str] = []
    for item in raw_items:
        name = str(item).strip()
        if name and name not in cleaned:
            cleaned.append(name)
    local = [*KNOWN_ASR_ENGINES, *(["whisper"] if allow_whisper else [])]
    if not cleaned:
        raise ValueError(f"engines 不可為空，請至少指定一個合法引擎（{'、'.join(local)} 或 asr:<name>）")
    profiles = asr_profiles or {}
    unknown = [
        name for name in cleaned
        if name not in local and not (name.startswith("asr:") and name[4:] in profiles)
    ]
    if unknown:
        raise ValueError(
            f"不支援或未設定的 ASR 引擎：{', '.join(unknown)}；"
            f"合法引擎：{'、'.join(local)} 與已設定的 asr:<name>"
        )
    return cleaned


def validate_asr_privacy(
    engines: Iterable[str],
    asr_profiles: Mapping[str, AsrProviderProfile] | None,
    privacy: str,
) -> None:
    """``local-only`` 下拒絕任何有效位置為雲端的 ASR 設定檔。"""
    if privacy != "local-only":
        return
    profiles = asr_profiles or {}
    blocked = []
    for engine in engines:
        if not engine.startswith("asr:"):
            continue
        profile = profiles.get(engine[4:])
        if profile is not None and profile.effective_locality == "cloud":
            blocked.append(engine)
    if blocked:
        raise ValueError(
            "local_only=true／local-only 模式下不能使用雲端 ASR 引擎："
            + "、".join(blocked)
            + "；請改用本機引擎或將允許上雲的引擎標記為 local"
        )
