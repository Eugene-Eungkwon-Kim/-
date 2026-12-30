"""real_data_eval 추가 옵션: linear 표준화, 로그 타깃, 시험 구간 시작일. 합성 데이터만 쓴다."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import real_data_eval as ev
from exceptions import DataValidationError


def _frame(rows: int = 200) -> pd.DataFrame:
    rng = np.random.default_rng(5)
    big, ratio = rng.uniform(1e8, 1e10, rows), rng.normal(1.0, 0.3, rows).clip(0.3)
    return pd.DataFrame({"price": big + 2e9 * ratio, "big": big, "ratio": ratio,
                         "complex_id": [f"c{i}" for i in range(rows)],
                         "trade_date": pd.date_range("2024-01-01", periods=rows, freq="D")})


def _score(**options: object) -> dict:
    registry = {"linear": ev.model_registry()["linear"]}
    return ev.evaluate_frame(_frame(), "price", "trade_date", ["complex_id"], ["big", "ratio"], registry,
                             audit_thresholds={"correlation": 1.0, "dependence": 10.0, "split_gap": 10.0},
                             **options)


def test_linear_keeps_small_scale_feature() -> None:
    assert _score()["models"]["linear"]["validation"]["r2"] > 0.999


def test_log_target_reports_metrics_in_original_units() -> None:
    metrics = _score(log_target=True)["models"]["linear"]["validation"]
    assert metrics["mae"] > 1e6 and metrics["mape"] < 1.0


def test_test_start_fixes_holdout_boundary() -> None:
    parts = ev._partition(_frame().assign(trade_date=lambda f: f.trade_date.dt.tz_localize("UTC")),
                          "trade_date", "2024-06-01")
    assert parts[2]["trade_date"].min() == pd.Timestamp("2024-06-01", tz="UTC")
    assert parts[1]["trade_date"].max() < pd.Timestamp("2024-06-01", tz="UTC")
    assert len(parts[0]) == int((len(parts[0]) + len(parts[1])) * 70 / 85)


@pytest.mark.parametrize("value", ["2024/06/01", "2030-01-01", "2000-01-01"])
def test_bad_test_start_is_rejected(value: str) -> None:
    with pytest.raises(DataValidationError):
        _score(test_start=value)


def test_subgroups_split_rows_by_training_history() -> None:
    frame = _frame().assign(complex_id=lambda f: ["a" if i < 170 else f"new{i}" for i in range(len(f))])
    registry = {"linear": ev.model_registry()["linear"]}
    report = ev.evaluate_frame(frame, "price", "trade_date", ["complex_id"], ["big", "ratio"], registry,
                               audit_thresholds={"correlation": 1.0, "dependence": 10.0, "split_gap": 10.0,
                                                 "group_overlap": 1.0})
    groups = report["subgroups"]["linear"]
    assert groups["seen"]["rows"] == 30 and groups["unseen"]["rows"] == 0
    assert "mape" in groups["seen"] and "mape" not in groups["unseen"]
