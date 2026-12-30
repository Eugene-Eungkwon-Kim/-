"""묶음 연구: 로그 타깃, 신규/기존 단지 구분, 점검 도구의 새 필드."""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import real_data_eval as ev
import stage1_report_check as check
from exceptions import DataValidationError
from tests.test_real_data_holdout import fixture as make_fixture, frame


@pytest.fixture
def quiet(monkeypatch):
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(ev, name, lambda *_, **__: [])
    monkeypatch.setattr(ev, "model_registry", lambda: {"dummy": DummyRegressor()})


def _exponential_frame(count: int = 200) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    a, b = rng.normal(size=count), rng.normal(size=count)
    return pd.DataFrame({"price": np.exp(5 + 0.8 * a + 0.5 * b), "time": pd.date_range("2020-01-01", periods=count),
                         "key": [f"U{i}" for i in range(count)], "a": a, "b": b})


def _validation_metrics(transform: str, quiet_audits: None = None) -> dict:
    report = ev.evaluate_frame(_exponential_frame(), "price", "time", ["key"], ["a", "b"],
                               {"linear": LinearRegression()}, target_transform=transform)
    assert report["target_transform"] == transform
    return report["models"]["linear"]["validation"]


def test_log_target_is_scored_on_the_original_price_scale(quiet) -> None:
    plain, logged = _validation_metrics("none"), _validation_metrics("log")
    assert logged["mape"] < 0.01 < plain["mape"]
    # 가격은 약 150 안팎이므로 원 단위 MAE 는 가격 규모에 비례한다. ln 스케일이었다면 1 미만이다.
    assert logged["mae"] > 0.0 and logged["r2"] > 0.99


def test_log_target_requires_positive_training_prices() -> None:
    train = frame().assign(price=-1.0)
    with pytest.raises(DataValidationError, match="positive"):
        ev._score_models(train, train, ["a", "b"], "price", {"d": DummyRegressor()}, split="validation",
                         transform="log")


def test_unknown_transform_is_rejected_before_any_journal(tmp_path, quiet) -> None:
    args = make_fixture(tmp_path)
    with pytest.raises(DataValidationError, match="target transform"):
        ev.run(**args, target_transform="sqrt")
    assert not args["study_dir"].exists()


def test_final_must_use_the_same_transform_as_the_approved_development(tmp_path, quiet) -> None:
    args = make_fixture(tmp_path)
    assert ev.run(**args, target_transform="log")["configuration"]["target_transform"] == "log"
    with pytest.raises(DataValidationError):
        ev.run(**args, phase="final", approved_attempt=1)
    assert not (args["study_dir"] / "final.claim.json").exists()
    final = ev.run(**args, phase="final", approved_attempt=1, target_transform="log")
    assert final["target_transform"] == "log" and final["final_claim_consumed"] is True


def _novelty_frame() -> pd.DataFrame:
    data = frame()
    data["key"] = [f"C{i % 5}" for i in range(100)]
    data.loc[70:74, "key"] = "NEW"
    return data


def test_validation_is_split_into_new_and_seen_complexes(quiet) -> None:
    report = ev.evaluate_frame(_novelty_frame(), "price", "time", ["key"], ["a", "b"],
                               {"dummy": DummyRegressor()}, {"group_overlap": 1.0})
    block = report["models"]["dummy"]["by_complex_novelty"]
    assert (block["new_complex"]["rows"], block["seen_complex"]["rows"]) == (5, 10)
    assert set(block["new_complex"]) <= {"rows", "r2", "mape"}


def test_slice_with_fewer_than_two_rows_reports_only_the_count(quiet) -> None:
    data = frame()
    data["key"] = [f"C{i % 5}" for i in range(100)]
    data.loc[70, "key"] = "NEW"
    block = ev.evaluate_frame(data, "price", "time", ["key"], ["a", "b"], {"dummy": DummyRegressor()},
                              {"group_overlap": 1.0})["models"]["dummy"]["by_complex_novelty"]
    assert block["new_complex"] == {"rows": 1}


def _write(tmp_path: Path, report: dict) -> Path:
    path = tmp_path / "eval_run1.json"
    path.write_text(json.dumps(report, default=float), encoding="utf-8")
    return path


def _real_report(quiet) -> dict:
    report = ev.evaluate_frame(_novelty_frame(), "price", "time", ["key"], ["a", "b"],
                               {"dummy": DummyRegressor()}, {"group_overlap": 1.0}, "log")
    report["validation"].pop("invalid_positions", None)
    return json.loads(json.dumps(report, default=float))


def test_checker_reads_and_renders_the_new_fields(tmp_path, quiet) -> None:
    run = check.summarize(_write(tmp_path, _real_report(quiet)))
    text = check.render([run], run)
    assert run.problems == [] and run.target_transform == "log"
    assert "신규 단지 MAPE" in text and "타깃 변환: log" in text


def test_checker_rejects_extra_fields_in_the_novelty_block(tmp_path, quiet) -> None:
    report = _real_report(quiet)
    report["models"]["dummy"]["by_complex_novelty"]["new_complex"]["sample_index"] = [3, 4]
    with pytest.raises(Exception, match="단지 구분"):
        check.summarize(_write(tmp_path, report))


def test_checker_warns_when_new_complexes_are_much_worse(tmp_path, quiet) -> None:
    report = _real_report(quiet)
    block = report["models"]["dummy"]["by_complex_novelty"]
    block["seen_complex"].update(mape=0.10)
    block["new_complex"].update(mape=0.25)
    run = check.summarize(_write(tmp_path, report))
    assert any("단지 암기 의존 의심" in item for item in run.warnings)
    ok = copy.deepcopy(report)
    ok["models"]["dummy"]["by_complex_novelty"]["new_complex"]["mape"] = 0.12
    assert not any("암기" in item for item in check.summarize(_write(tmp_path, ok)).warnings)
