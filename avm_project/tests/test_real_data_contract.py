"""scripts/real_data_contract.py + real_data_eval.run 경로 검증 (합성 데이터 범위)."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import real_data_eval as evaluation
from exceptions import DataValidationError
from prediction_metrics import relative_errors_pct
from real_data_contract import (
    ValidationReport,
    development_rules,
    enforce,
    load_manifest,
    to_model_frame,
    validate_transactions,
)


def _frame(count: int = 80) -> pd.DataFrame:
    rng = np.random.default_rng(413)
    return pd.DataFrame({
        "price": rng.uniform(100, 200, count),
        "time": pd.date_range("2020-01-01", periods=count),
        "key": [f"unit-{i}" for i in range(count)],
        "a": rng.normal(size=count),
        "b": rng.normal(size=count),
    })


@pytest.fixture
def audits_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """감사 자체는 test_leakage_audit_*가 검증한다. 여기서는 통과 후 경로만 본다."""
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(evaluation, name, lambda *_, **__: [])


def _write_manifest(directory: Path, frame: pd.DataFrame, table: str = "synthetic-only") -> Path:
    frame.to_csv(directory / "synthetic.csv", index=False)
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": table, "path": "synthetic.csv", "columns": {col: col for col in frame.columns},
        "dtypes": {"price": "numeric", "a": "numeric", "b": "numeric", "time": "datetime"}}]}),
        encoding="utf-8")
    return manifest


def test_validation_counts_overlapping_violations_once() -> None:
    frame = pd.DataFrame({"price": [-1, 10, 20], "area": [1, 30, 50],
                          "time": ["2020-01-01"] * 3, "key": ["a", "b", "c"]}, index=[8, 8, 3])
    result = validate_transactions(frame, development_rules("price", "time", ["key"], area_col="area"))
    assert sum(item.count for item in result.violations) == 2
    assert result.error_rate == pytest.approx(1 / 3)
    assert result.invalid_positions == (0,)


@pytest.mark.parametrize("invalid,allowed", [(1, True), (2, False)])
def test_validation_five_percent_boundary(invalid: int, allowed: bool) -> None:
    report = ValidationReport(20, [], tuple(range(invalid)))
    if allowed:
        enforce(report)
    else:
        with pytest.raises(DataValidationError):
            enforce(report)


def test_empty_input_is_rejected() -> None:
    with pytest.raises(DataValidationError):
        enforce(ValidationReport(0, []))


def test_manifest_preserves_group_identifiers(tmp_path: Path) -> None:
    (tmp_path / "source.csv").write_text("amount,parcel\n100,00123\n", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "source.csv", "columns": {"amount": "price", "parcel": "key"},
        "dtypes": {"price": "numeric"}}]}), encoding="utf-8")
    result = to_model_frame(load_manifest(manifest)[0])
    assert result.loc[0, "key"] == "00123"
    assert result.loc[0, "price"] == 100


def test_manifest_reads_cp949_exports(tmp_path: Path) -> None:
    (tmp_path / "source.csv").write_bytes("거래금액,단지\n100,가나다\n".encode("cp949"))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "source.csv", "encoding": "cp949",
        "columns": {"거래금액": "price", "단지": "key"}, "dtypes": {"price": "numeric"}}]}),
        encoding="utf-8")
    result = to_model_frame(load_manifest(manifest)[0])
    assert result.loc[0, "key"] == "가나다"


def test_numeric_columns_accept_thousands_separators_only_in_exact_form(tmp_path: Path) -> None:
    values = ["12,500", "1,234,567.5", "-3,000", "9800", " 7,300 ", "12,50", "1,2", "abc", ""]
    pd.DataFrame({"amount": values, "parcel": ["a"] * len(values)}).to_csv(tmp_path / "s.csv", index=False)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "t", "path": "s.csv", "columns": {"amount": "price", "parcel": "key"},
        "dtypes": {"price": "numeric"}}]}), encoding="utf-8")
    price = to_model_frame(load_manifest(manifest)[0])["price"]
    assert price.iloc[:5].tolist() == [12500, 1234567.5, -3000, 9800, 7300]
    assert price.iloc[5:].isna().all()


def test_unknown_manifest_does_not_invent_mapping(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text('{"files": ["anything.db"]}', encoding="utf-8")
    with pytest.raises(DataValidationError, match="UNSUPPORTED_MANIFEST"):
        load_manifest(path)


@pytest.mark.parametrize("metrics", [{"r2": .84, "mape": .01}, {"r2": .9, "mape": .105},
                                     {"r2": float("nan"), "mape": .01}, {"r2": .9, "mape": float("nan")}, {}])
def test_metric_gate_is_strict_and_nan_safe(metrics: dict[str, float]) -> None:
    assert evaluation.gate(metrics)


def test_discrepancy_uses_relative_error_definition() -> None:
    assert relative_errors_pct([100, 200], [90, 240]).tolist() == [10, 20]
    assert not evaluation.gate({"r2": .85, "mape": .1049})


def test_group_overlap_keeps_final_test_closed() -> None:
    frame = _frame()
    frame["key"] = "same-complex"
    result = evaluation.evaluate_frame(frame, "price", "time", ["key"], ["a", "b"],
                                       {"baseline": DummyRegressor()})
    assert result["gate"] == {"passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False,
                              "provisional": False}
    assert result["models"] == {}
    assert result["leakage"]["overridden"] == []


def test_target_copy_is_flagged_before_final_test() -> None:
    frame = _frame()
    frame["a"] = frame["price"]
    result = evaluation.evaluate_frame(frame, "price", "time", ["key"], ["a", "b"],
                                       {"baseline": DummyRegressor()})
    assert any(flag["check"] == "correlation" for flag in result["leakage"]["flags"])
    assert not result["gate"]["test_opened"]


def test_equal_dates_cannot_cross_split_boundaries() -> None:
    frame = _frame()
    frame["time"] = "2020-01-01"
    with pytest.raises(DataValidationError, match="equal timestamps"):
        evaluation.evaluate_frame(frame, "price", "time", ["key"], ["a", "b"])


def test_many_trades_per_day_split_on_date_changes() -> None:
    """실거래는 하루에 여러 건이다. 같은 날짜는 한 구간에만 들어가고 평가는 진행돼야 한다."""
    # 37일 × 7건: 70%·85% 지점(181, 220행)이 날짜 중간에 걸린다.
    days = pd.date_range("2024-01-01", periods=37)
    frame = pd.DataFrame({"time": days.repeat(7)[::-1], "row": range(259)})

    train, val, test = evaluation._partition(frame, "time")

    assert train["time"].max() < val["time"].min() and val["time"].max() < test["time"].min()
    assert [len(train), len(val), len(test)] == [182, 35, 42]


def test_split_without_ties_keeps_the_row_ratios() -> None:
    frame = pd.DataFrame({"time": pd.date_range("2024-01-01", periods=100)})

    assert [len(part) for part in evaluation._partition(frame, "time")] == [70, 15, 15]


def test_explicit_identifiers_cannot_be_features() -> None:
    with pytest.raises(DataValidationError, match="exclude"):
        evaluation.evaluate_frame(_frame(), "price", "time", ["key"], ["key"])


def test_clean_frame_evaluates_without_claiming_live_validation(audits_pass: None) -> None:
    result = evaluation.evaluate_frame(_frame(), "price", "time", ["key"], ["a", "b"],
                                       {"baseline": DummyRegressor()})
    assert not result["gate"]["test_opened"]
    assert len(result["models"]) == 1
    assert result["operational_validation"] is False
    assert "discrepancy" in result["models"]["baseline"]["validation"]


def test_run_is_not_blocked_on_windows_and_reads_under_data_root(
        audits_pass: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "loan4u_avm_data"
    root.mkdir()
    manifest = _write_manifest(root, _frame(400))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(evaluation, "model_registry", lambda: {"baseline": DummyRegressor()})
    report = evaluation.run(root, "price", "time", ["key"], manifest=manifest,
                            table="synthetic-only", features=["a", "b"])
    assert not report["gate"]["test_opened"]


def test_run_rejects_table_outside_data_root(tmp_path: Path) -> None:
    root = tmp_path / "loan4u_avm_data"
    root.mkdir()
    (root / "placeholder.txt").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    manifest = _write_manifest(outside, _frame(400))
    with pytest.raises(DataValidationError, match="under the data root"):
        evaluation.run(root, "price", "time", ["key"], manifest=manifest,
                       table="synthetic-only", features=["a", "b"])


def test_seven_models_synthetic_roundtrip(audits_pass: None, tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path, _frame(400))
    mapped = to_model_frame(load_manifest(manifest)[0])
    report = evaluation.evaluate_frame(mapped, "price", "time", ["key"], ["a", "b"])
    restored = json.loads(json.dumps(report, allow_nan=False))
    assert len(restored["models"]) == 7
    assert not restored["gate"]["test_opened"]
    assert not restored["gate"]["passed"]
    assert not restored["operational_validation"]
