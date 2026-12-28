"""離線驗收會議總結。依 docs/ai_agent.md 的維度順序接收逐項審核結果。"""
from dataclasses import dataclass
from typing import Sequence

# 各維度滿分 5 分，以整數計算每一分對總分的貢獻，避免門檻附近的浮點誤差。
DIMENSION_POINTS = (3, 3, 3, 2, 2, 3, 2, 2)
# 觸發紅線時，對應維度按一分錨點計分。
RED_LINE_DIMENSIONS = {"RL-01": 1, "RL-02": 6, "RL-03": 7, "RL-04": 8, "RL-05": 3}


@dataclass(frozen=True, slots=True)
class SummaryEvaluation:
    weighted_total_score: int
    pass_to_final: bool


def evaluate(scores: Sequence[int], triggered_codes: Sequence[str]) -> SummaryEvaluation:
    """依序傳入維度 1 到 8 的分數及已觸發紅線。語意查核由評審負責。"""
    if len(scores) != len(DIMENSION_POINTS) or any(type(s) is not int or not 1 <= s <= 5 for s in scores):
        raise ValueError("須依序提供八個介於 1 至 5 的整數分數")
    if any(code not in RED_LINE_DIMENSIONS for code in triggered_codes):
        raise ValueError("紅線代碼限 RL-01 至 RL-05")
    total = sum(s * points for s, points in zip(scores, DIMENSION_POINTS, strict=True))
    return SummaryEvaluation(total, total >= 90 and min(scores) >= 4 and not triggered_codes)
