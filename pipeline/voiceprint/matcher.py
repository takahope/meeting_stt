"""雙向量聲紋比對決策與日文驗證閘門。

決策規則（依規格書 §4）：
1. 若語言為日文（``ja``）且 ``ja_verified=False``，強制保留未知
   （``unknown_japanese_unverified``，提示「日文聲紋尚未通過驗證」）。
2. 若具備 ``pyannote_community_1`` 原生向量且名冊內至少有一位人物具備該模型原型，
   先以原生向量比對：同時滿足 ``top1 >= pyannote_threshold`` 且
   （該模型可用原型數 ≥ 2 時）``top1 - top2 >= pyannote_margin``，
   即直接採信為 ``auto_matched``，**忽略 CAM++ 衝突**。
3. 若無原生向量、無原生原型、或原生比對未達標，則改以 ``campplus_zh_en_advanced``
   共用向量比對：同樣要求 ``top1 >= campplus_threshold`` 且（原型數 ≥ 2 時）
   ``top1 - top2 >= campplus_margin``。
4. 未達標依情況回傳 ``unknown_low_confidence``、``unknown_ambiguous_margin`` 或
   ``unknown_no_profiles``，並附上 Top-K 候選資訊。
5. 自動比對為純唯讀操作，絕不寫入或更新人物聲紋庫。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pipeline.voiceprint.extractor import (
    CAMPPLUS_MODEL_NAME,
    PYANNOTE_MODEL_NAME,
    cosine_similarity,
)
from pipeline.voiceprint.repo import VoiceprintPrototype, VoiceprintRepo

DEFAULT_THRESHOLD: float = 0.65
DEFAULT_MARGIN: float = 0.08
DEFAULT_TOP_K: int = 5


@dataclass(frozen=True, slots=True)
class VoiceprintCandidate:
    """單一候選人物之比對分數資訊。"""

    profile_id: str
    display_name: str
    score: float
    embedding_model: str

    def to_dict(self) -> dict[str, object]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "score": self.score,
            "embedding_model": self.embedding_model,
        }


@dataclass(frozen=True, slots=True)
class VoiceprintMatchResult:
    """單一說話者標籤之聲紋比對結果。"""

    status: str
    matched_profile_id: str | None
    matched_display_name: str | None
    score: float | None
    margin: float | None
    embedding_model: str | None
    candidates: list[VoiceprintCandidate]
    reason: str


def _is_japanese_language(language: str | None) -> bool:
    if not isinstance(language, str):
        return False
    norm = language.strip().lower()
    return norm == "ja" or norm.startswith("ja-") or norm.startswith("ja_")


def _score_model_prototypes(
    query_vector: Sequence[float],
    prototypes: Sequence[VoiceprintPrototype],
    model_name: str,
    *,
    threshold: float,
    margin_threshold: float,
    top_k: int,
) -> tuple[bool, VoiceprintMatchResult]:
    matching_protos = [
        p
        for p in prototypes
        if p.embedding_model == model_name and p.embedding_dim == len(query_vector)
    ]
    if not matching_protos:
        return False, VoiceprintMatchResult(
            status="unknown_no_profiles",
            matched_profile_id=None,
            matched_display_name=None,
            score=None,
            margin=None,
            embedding_model=None,
            candidates=[],
            reason="聲紋名冊尚無可用原型",
        )

    scored = [
        VoiceprintCandidate(
            profile_id=proto.profile_id,
            display_name=proto.display_name,
            score=cosine_similarity(query_vector, proto.vector),
            embedding_model=model_name,
        )
        for proto in matching_protos
    ]
    scored.sort(key=lambda c: (-c.score, c.profile_id))

    top1 = scored[0]
    margin = (top1.score - scored[1].score) if len(scored) >= 2 else None
    top_candidates = scored[: max(1, top_k)]

    passes_threshold = top1.score >= threshold
    passes_margin = margin is None or margin >= margin_threshold

    if passes_threshold and passes_margin:
        return True, VoiceprintMatchResult(
            status="auto_matched",
            matched_profile_id=top1.profile_id,
            matched_display_name=top1.display_name,
            score=top1.score,
            margin=margin,
            embedding_model=model_name,
            candidates=top_candidates,
            reason="高信心自動識別",
        )

    if not passes_threshold:
        return False, VoiceprintMatchResult(
            status="unknown_low_confidence",
            matched_profile_id=None,
            matched_display_name=None,
            score=top1.score,
            margin=margin,
            embedding_model=model_name,
            candidates=top_candidates,
            reason="相似度低於門檻",
        )

    return False, VoiceprintMatchResult(
        status="unknown_ambiguous_margin",
        matched_profile_id=None,
        matched_display_name=None,
        score=top1.score,
        margin=margin,
        embedding_model=model_name,
        candidates=top_candidates,
        reason="候選差距過小",
    )


def match_speaker_voiceprint(
    *,
    repo: VoiceprintRepo | None = None,
    prototypes: Sequence[VoiceprintPrototype] | None = None,
    campplus_vector: Sequence[float] | None = None,
    pyannote_vector: Sequence[float] | None = None,
    language: str | None = "zh",
    ja_verified: bool = False,
    campplus_threshold: float = DEFAULT_THRESHOLD,
    campplus_margin: float = DEFAULT_MARGIN,
    pyannote_threshold: float = DEFAULT_THRESHOLD,
    pyannote_margin: float = DEFAULT_MARGIN,
    top_k: int = DEFAULT_TOP_K,
) -> VoiceprintMatchResult:
    """執行雙向量聲紋比對決策並回傳匹配結果（絕不寫回聲紋庫）。"""
    all_prototypes = list(prototypes) if prototypes is not None else (
        repo.list_prototypes() if repo is not None else []
    )

    py_attempt: VoiceprintMatchResult | None = None
    if pyannote_vector is not None:
        matched_py, py_res = _score_model_prototypes(
            pyannote_vector,
            all_prototypes,
            PYANNOTE_MODEL_NAME,
            threshold=pyannote_threshold,
            margin_threshold=pyannote_margin,
            top_k=top_k,
        )
        if py_res.status != "unknown_no_profiles":
            py_attempt = py_res
        if matched_py and not (_is_japanese_language(language) and not ja_verified):
            return py_res

    cam_attempt: VoiceprintMatchResult | None = None
    if campplus_vector is not None:
        matched_cam, cam_res = _score_model_prototypes(
            campplus_vector,
            all_prototypes,
            CAMPPLUS_MODEL_NAME,
            threshold=campplus_threshold,
            margin_threshold=campplus_margin,
            top_k=top_k,
        )
        if cam_res.status != "unknown_no_profiles":
            cam_attempt = cam_res
        if matched_cam and not (_is_japanese_language(language) and not ja_verified):
            return cam_res

    # 日文驗證閘門：未驗證前強制保留未知，但若已有模型計算結果仍附帶候選分數供檢視
    if _is_japanese_language(language) and not ja_verified:
        diag = py_attempt or cam_attempt
        return VoiceprintMatchResult(
            status="unknown_japanese_unverified",
            matched_profile_id=None,
            matched_display_name=None,
            score=diag.score if diag else None,
            margin=diag.margin if diag else None,
            embedding_model=diag.embedding_model if diag else None,
            candidates=diag.candidates if diag else [],
            reason="日文聲紋尚未通過驗證",
        )

    if cam_attempt is not None:
        return cam_attempt
    if py_attempt is not None:
        return py_attempt

    return VoiceprintMatchResult(
        status="unknown_no_profiles",
        matched_profile_id=None,
        matched_display_name=None,
        score=None,
        margin=None,
        embedding_model=None,
        candidates=[],
        reason="聲紋名冊尚無可用原型",
    )
