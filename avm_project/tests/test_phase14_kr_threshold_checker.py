"""배포 판정: 기준에서 크게 벗어난 모델이나 빈 결과는 승인하지 않는다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from phase14_kr_threshold_checker import check_thresholds


def _model(mape: float, r2: float) -> dict:
    return {"m": {"mape": mape, "r2": r2}}


@pytest.mark.parametrize("mape, r2, bucket, approved", [
    (0.09, 0.95, "passed", True),
    (0.13, 0.95, "warned", True),
    (0.10, 0.46, "warned", True),
    (0.79, 0.41, "failed", False),
    (0.20, 0.95, "failed", False),
    (0.09, 0.30, "failed", False),
])
def test_only_near_misses_are_warnings(mape, r2, bucket, approved):
    results, all_passed = check_thresholds(_model(mape, r2))

    assert len(results[bucket]) == 1 and all_passed is approved
    assert results["summary"]["deployment_approved"] is approved


def test_strict_mode_fails_a_near_miss():
    assert check_thresholds(_model(0.13, 0.95), strict_mode=True)[1] is False


def test_no_models_is_not_approved():
    assert check_thresholds({})[1] is False
