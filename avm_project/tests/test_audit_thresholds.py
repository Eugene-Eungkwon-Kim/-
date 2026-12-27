"""감사 임계값 재지정(진단용)과 provisional 표시 검증."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import leakage_audit as audit
import real_data_eval as evaluation
from exceptions import DataValidationError


def _frame(count: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(413)
    return pd.DataFrame({"price": rng.uniform(100, 200, count),
                         "time": pd.date_range("2020-01-01", periods=count),
                         "key": ["same-complex"] * count,
                         "a": rng.normal(size=count), "b": rng.normal(size=count)})


@pytest.fixture
def quiet_audits(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(evaluation, name, lambda *_, **__: [])


def test_group_overlap_override_remains_development_only_and_provisional(quiet_audits: None) -> None:
    result = evaluation.evaluate_frame(_frame(), "price", "time", ["key"], ["a", "b"],
                                       {"baseline": DummyRegressor()}, {"group_overlap": 1.0})
    assert result["gate"]["provisional"] is True
    assert result["gate"]["test_opened"] is False and result["holdout_accessed"] is False
    assert result["phase"] == "development" and result["gate_scope"] == "validation"
    assert result["verdict"] == "DEVELOPMENT_PROVISIONAL"
    assert "validation" in result["models"]["baseline"] and "test" not in result["models"]["baseline"]
    assert result["leakage"]["overridden"] == ["group_overlap"]
    assert result["leakage"]["thresholds"]["group_overlap"] == 1.0
    assert result["leakage"]["thresholds"]["correlation"] == audit.CORR_THRESHOLD


def test_default_run_is_not_provisional(quiet_audits: None) -> None:
    frame = _frame()
    frame["key"] = [f"unit-{i}" for i in range(len(frame))]
    result = evaluation.evaluate_frame(frame, "price", "time", ["key"], ["a", "b"], {"baseline": DummyRegressor()})
    assert result["gate"]["provisional"] is False and result["leakage"]["overridden"] == []


def test_override_that_still_flags_stays_closed_and_provisional(quiet_audits: None) -> None:
    result = evaluation.evaluate_frame(_frame(), "price", "time", ["key"], ["a", "b"],
                                       {"baseline": DummyRegressor()}, {"group_overlap": 0.5})
    assert not result["gate"]["test_opened"] and result["gate"]["provisional"] is True


@pytest.mark.parametrize("bad", [{"unknown": 0.5}, {"correlation": float("nan")}, {"dependence": -0.1}])
def test_invalid_overrides_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(DataValidationError):
        evaluation.resolve_audit_thresholds(bad)


def test_audit_functions_honor_threshold() -> None:
    rng = np.random.default_rng(1)
    base = rng.normal(size=200)
    frame = pd.DataFrame({"x": base + rng.normal(scale=0.05, size=200), "y": base})
    assert audit.audit_correlations(frame, "y", threshold=0.95)
    assert not audit.audit_correlations(frame, "y", threshold=0.9999)
    assert audit.audit_correlations(frame, "y") == audit.audit_correlations(frame, "y", audit.CORR_THRESHOLD)


def test_cli_parses_threshold_pairs() -> None:
    assert evaluation.parse_threshold_args(["dependence=0.5", "group_overlap=0.9"]) == {
        "dependence": 0.5, "group_overlap": 0.9}
    assert evaluation.parse_threshold_args([]) == {}
    for bad in ("dependence", "dependence=abc", "=0.5"):
        with pytest.raises(DataValidationError):
            evaluation.parse_threshold_args([bad])
