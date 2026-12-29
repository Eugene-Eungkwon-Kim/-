"""Input mistakes must fail before a development attempt or the final is consumed."""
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
from tests.test_real_data_holdout import fixture as make_fixture, frame


@pytest.fixture
def fast(monkeypatch):
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(ev, name, lambda *_, **__: [])
    monkeypatch.setattr(ev, "model_registry", lambda: {"dummy": DummyRegressor()})


def journal(args: dict) -> list[str]:
    study = args["study_dir"]
    return sorted(path.name for path in study.iterdir() if path.name != "study.lock") if study.exists() else []


def with_bad_dates(count: int) -> pd.DataFrame:
    data = frame().astype({"time": object})
    data.loc[list(range(3, 3 + count)), "time"] = "unknown"
    return data


def test_wrong_column_names_never_consume_attempts(tmp_path, fast):
    args = make_fixture(tmp_path)
    for bad in ({"features": ["a", "typo"]}, {"time_col": "nope"}, {"key_cols": ["missing"]}):
        with pytest.raises(DataValidationError, match="Missing columns"):
            ev.run(**{**args, **bad})
    assert journal(args) == []
    assert ev.run(**args)["attempt"] == 1


def test_incomplete_development_features_do_not_consume_an_attempt(tmp_path, fast):
    data = frame()
    data.loc[10, "a"] = np.nan
    args = make_fixture(tmp_path, data)
    with pytest.raises(DataValidationError, match="complete development features"):
        ev.run(**args)
    assert journal(args) == []


def test_few_bad_dates_are_excluded_and_reported_not_fatal(tmp_path, fast):
    args = make_fixture(tmp_path, with_bad_dates(2))
    report = ev.run(**args)
    assert report["timestamp_filter"]["invalid_rows"] == 2
    assert report["timestamp_filter"]["rows"] == 100
    assert report["attempt"] == 1


def test_too_many_bad_dates_fail_before_any_claim(tmp_path, fast):
    args = make_fixture(tmp_path, with_bad_dates(10))
    with pytest.raises(DataValidationError, match="exceed the limit"):
        ev.run(**args)
    assert journal(args) == []


def test_final_reuses_the_approved_cutoff_date(tmp_path, fast):
    args = make_fixture(tmp_path, with_bad_dates(2))
    development = ev.run(**args)
    final = ev.run(**args, phase="final", approved_attempt=1)
    assert final["as_of"] == development["as_of"]
    assert final["timestamp_filter"] == development["timestamp_filter"]
    assert final["verdict"].endswith(("_PASS", "_FAIL"))


def test_final_preflight_failure_leaves_the_final_unclaimed(tmp_path, fast):
    args = make_fixture(tmp_path)
    ev.run(**args)
    path = args["study_dir"] / "attempt-1.report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    del report["as_of"]
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(DataValidationError, match="lacks as_of"):
        ev.run(**args, phase="final", approved_attempt=1)
    assert "final.claim.json" not in journal(args)


def test_abort_after_claim_is_marked_and_still_counts(tmp_path, fast, monkeypatch):
    args = make_fixture(tmp_path)
    monkeypatch.setattr(ev, "model_registry", lambda: (_ for _ in ()).throw(DataValidationError("boom")))
    with pytest.raises(DataValidationError):
        ev.run(**args)
    marker = json.loads((args["study_dir"] / "attempt-1.abort.json").read_text(encoding="utf-8"))
    assert marker == {"error_type": "DataValidationError", "message": "boom"}
    assert "attempt-1.report.json" not in journal(args)


def test_unexpected_error_marker_keeps_only_the_type(tmp_path, fast, monkeypatch):
    args = make_fixture(tmp_path)
    monkeypatch.setattr(ev, "model_registry", lambda: (_ for _ in ()).throw(RuntimeError("row 17 price 9")))
    with pytest.raises(RuntimeError):
        ev.run(**args)
    marker = json.loads((args["study_dir"] / "attempt-1.abort.json").read_text(encoding="utf-8"))
    assert marker == {"error_type": "RuntimeError", "message": ""}


def test_preflight_failure_writes_nothing_to_the_ledger(tmp_path, fast):
    args = make_fixture(tmp_path)
    ledger = tmp_path / "ledger" / "claims.jsonl"
    with pytest.raises(DataValidationError, match="Missing columns"):
        ev.run(**{**args, "features": ["a", "typo"]}, ledger=ledger)
    assert not ledger.exists()
    assert ev.run(**args, ledger=ledger)["ledger_recorded"] is True
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1
