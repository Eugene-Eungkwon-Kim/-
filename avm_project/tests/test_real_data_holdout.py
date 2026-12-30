"""Regression tests for repeated exposure, approval, one-shot and fail closed."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import real_data_eval as ev
from exceptions import DataValidationError
from holdout_state import study_lock


def frame():
    rng = np.random.default_rng(42)
    return pd.DataFrame({"price": rng.uniform(150, 300, 100),
                         "time": pd.date_range("2020-01-01", periods=100),
                         "key": [f"K{i}" for i in range(100)],
                         "a": rng.normal(size=100), "b": rng.normal(size=100),
                         "c": rng.normal(size=100)})


@pytest.fixture
def fast(monkeypatch):
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(ev, name, lambda *_, **__: [])
    # Keep group audit real. The production registry itself is tested in CLI tests.
    monkeypatch.setattr(ev, "model_registry", lambda: {"dummy": DummyRegressor()})


def fixture(tmp_path, data=None):
    root = tmp_path / "loan4u_avm_data"
    root.mkdir()
    data = frame() if data is None else data
    data.to_csv(root / "data.csv", index=False)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [
        {"name": "trades", "path": "data.csv", "columns": {c: c for c in data.columns}}
    ]}), encoding="utf-8")
    return dict(data_root=root, target="price", time_col="time", key_cols=["key"],
                manifest=manifest, table="trades", features=["a", "b"],
                study_dir=tmp_path / "study")


def test_development_never_scores_or_validates_test_even_if_test_poisoned(fast, monkeypatch):
    raw = frame()
    poison = raw.copy()
    poison.loc[85:, "price"] = -1
    poison.loc[85:, "key"] = "K0"
    poison.loc[85:, "a"] = np.inf
    original = ev.evaluate_model
    calls = []
    def spy(model, X, y):
        calls.append(len(X))
        assert y.min() > 0
        assert not np.isinf(X.to_numpy()).any()
        return original(model, X, y)
    monkeypatch.setattr(ev, "evaluate_model", spy)
    normal = ev.evaluate_frame(raw, "price", "time", ["key"], ["a", "b"])
    for _ in range(3):
        report = ev.evaluate_frame(poison, "price", "time", ["key"], ["a", "b"])
        assert report == normal
        assert report["holdout_accessed"] is False
        assert report["gate"]["test_opened"] is False
        assert report["leakage"]["holdout_group_audit"] == "deferred"
        assert set(report["models"]["dummy"]) == {"validation", "gate_reasons", "by_complex_novelty"}
        assert set(report["validation"]) == {"train", "validation"}
    # 전체 검증 구간 채점은 실행마다 한 번, 신규/기존 단지 집계는 검증 행의 부분집합만 쓴다.
    assert set(calls) == {15}


def test_three_development_attempts_and_one_final_then_closed(tmp_path, fast):
    kwargs = fixture(tmp_path)
    for i in range(1, 4):
        report = ev.run(**kwargs)
        assert report["attempt"] == i
        assert not report["gate"]["test_opened"]
    with pytest.raises(DataValidationError, match="limit"):
        ev.run(**kwargs)
    final = ev.run(**kwargs, phase="final", approved_attempt=2)
    assert final["approved_development_attempt"] == 2
    assert final["gate_scope"] == "test" and final["holdout_accessed"]
    assert final["gate"]["test_opened"] and final["final_claim_consumed"]
    assert final["verdict"] in {"CLEAN_PASS", "CLEAN_FAIL"}
    assert set(final["models"]["dummy"]) == {"validation", "test", "gate_reasons", "by_complex_novelty"}
    assert (kwargs["study_dir"] / "final.claim.json").exists()
    for opts in ({}, {"phase": "final", "approved_attempt": 2}):
        with pytest.raises(DataValidationError, match="consumed"):
            ev.run(**kwargs, **opts)


def test_final_requires_prior_approval_and_exact_configuration(tmp_path, fast):
    kw = fixture(tmp_path)
    with pytest.raises(DataValidationError, match="requires"):
        ev.run(**kw, phase="final")
    with pytest.raises(DataValidationError, match="not initialized"):
        ev.run(**kw, phase="final", approved_attempt=1)
    ev.run(**kw)
    for change in ({"features": ["a", "c"]}, {"audit_thresholds": {"group_overlap": .6}}):
        with pytest.raises(DataValidationError, match="identical"):
            ev.run(**(kw | change), phase="final", approved_attempt=1)
    assert not (kw["study_dir"] / "final.claim.json").exists()
    ev.run(**kw, phase="final", approved_attempt=1)


def test_same_study_rejects_snapshot_mutation(tmp_path, fast):
    kw = fixture(tmp_path)
    ev.run(**kw)
    source = kw["data_root"] / "data.csv"
    source.write_text(source.read_text() + "\n")
    with pytest.raises(DataValidationError, match="identity changed"):
        ev.run(**kw, phase="final", approved_attempt=1)


def test_final_only_group_overlap_blocks_scoring_and_consumes(tmp_path, fast, monkeypatch):
    raw = frame()
    raw.loc[85:, "key"] = "K0"
    kw = fixture(tmp_path, raw)
    dev = ev.run(**kw)
    assert dev["leakage"]["flags"] == []
    def unexpected(*_args, **_kwargs):
        pytest.fail("holdout scoring should be blocked")
    monkeypatch.setattr(ev, "_score_models", unexpected)
    final = ev.run(**kw, phase="final", approved_attempt=1)
    assert final["holdout_accessed"] and not final["gate"]["test_opened"]
    assert final["models"] == {}
    assert final["leakage"]["flags"][0]["split"] == "train_test"
    assert final["verdict"].startswith("BLOCKED")
    with pytest.raises(DataValidationError, match="consumed"):
        ev.run(**kw, phase="final", approved_attempt=1)


def test_failed_final_validation_consumes_attempt(tmp_path, fast):
    raw = frame()
    raw.loc[85:, "price"] = -1
    kw = fixture(tmp_path, raw)
    assert not ev.run(**kw)["gate"]["test_opened"]
    with pytest.raises(DataValidationError, match="Validation rejected"):
        ev.run(**kw, phase="final", approved_attempt=1)
    assert (kw["study_dir"] / "final.claim.json").exists()
    with pytest.raises(DataValidationError, match="consumed"):
        ev.run(**kw, phase="final", approved_attempt=1)


def test_provisional_preserved_on_final(tmp_path, fast):
    raw = frame()
    raw.loc[85:, "key"] = "K0"
    kw = fixture(tmp_path, raw) | {"audit_thresholds": {"group_overlap": 1.0}}
    dev = ev.run(**kw)
    assert dev["gate"]["provisional"] and dev["verdict"] == "DEVELOPMENT_PROVISIONAL"
    final = ev.run(**kw, phase="final", approved_attempt=1)
    assert final["gate"]["provisional"] and final["gate"]["test_opened"]
    assert final["verdict"] in {"PROVISIONAL_PASS", "PROVISIONAL_FAIL"}
    assert final["leakage"]["overridden"] == ["group_overlap"]


def test_blocked_development_cannot_be_approved(tmp_path, fast):
    raw = frame()
    raw["key"] = "K0"
    kw = fixture(tmp_path, raw)
    assert ev.run(**kw)["models"] == {}
    with pytest.raises(DataValidationError, match="audit-clear"):
        ev.run(**kw, phase="final", approved_attempt=1)


def test_journal_lock_prevents_concurrent_execution(tmp_path, fast):
    kw = fixture(tmp_path)
    with study_lock(kw["study_dir"]):
        with pytest.raises(DataValidationError, match="locked"):
            ev.run(**kw)


def test_final_claim_precedes_score_and_failure_never_allows_retry(tmp_path, fast, monkeypatch):
    kw = fixture(tmp_path)
    ev.run(**kw)
    def failed(*_args, **_kwargs):
        assert (kw["study_dir"] / "final.claim.json").exists()
        raise RuntimeError("simulated crash")
    monkeypatch.setattr(ev, "_score_models", failed)
    with pytest.raises(RuntimeError, match="simulated crash"):
        ev.run(**kw, phase="final", approved_attempt=1)
    with pytest.raises(DataValidationError, match="consumed"):
        ev.run(**kw, phase="final", approved_attempt=1)


def test_train_only_imputation_and_prediction_partitions(fast, monkeypatch):
    data = frame()
    data.loc[85:, "a"] = 1e10
    original = ev.SimpleImputer
    class SpyImputer(original):
        def fit(self, X, y=None):
            assert len(X) == 70 and X["a"].max() < 100
            return super().fit(X, y)
        def transform(self, X):
            assert len(X) in {70, 15} and X["a"].max() < 100
            return super().transform(X)
    monkeypatch.setattr(ev, "SimpleImputer", SpyImputer)
    ev.evaluate_frame(data, "price", "time", ["key"], ["a", "b"])
