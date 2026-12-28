"""會議總結依八項分數與紅線重新驗收，忽略評審自行計算的總分。"""
import pytest

from pipeline.summary_quality import evaluate


def test_spec_example_is_75_and_fails():
    result = evaluate([5, 4, 4, 5, 5, 2, 3, 2], ["RL-02", "RL-04"])
    assert result.weighted_total_score == 75
    assert not result.pass_to_final


@pytest.mark.parametrize(("scores", "codes", "total", "passed"), [
    ([4, 4, 5, 4, 4, 5, 5, 5], [], 90, True),
    ([4] * 8, [], 80, False),
    ([3] + [5] * 7, [], 94, False),
    ([5] * 8, ["RL-05"], 100, False),
])
def test_all_conditions_required(scores, codes, total, passed):
    result = evaluate(scores, codes)
    assert result.weighted_total_score == total
    assert result.pass_to_final is passed


@pytest.mark.parametrize(("scores", "codes"), [
    ([5] * 7, []), ([5] * 9, []), ([5] * 7 + [True], []),
    ([5] * 7 + [6], []), ([5] * 7 + [4.5], []), ([5] * 8, ["RL-06"]),
])
def test_invalid_inputs_are_rejected(scores, codes):
    with pytest.raises(ValueError):
        evaluate(scores, codes)
