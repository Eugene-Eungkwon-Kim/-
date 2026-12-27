"""리뷰에서 재현한 결함: 감사의 조용한 통과, 빠진 데이터로의 평가 유도, 중단 흔적, 입력 오류 코드."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import GradientBoostingRegressor

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import collect_stage1_rtms as collector
import leakage_audit
import real_data_eval as ev
from app.integrations.http_client import TransientFetchError
from app.integrations.korea_api import TransactionRecord
from exceptions import DataValidationError
from real_data_contract import load_manifest


def _fail_one_fit(monkeypatch, call: int) -> None:
    real_fit, calls = GradientBoostingRegressor.fit, []

    def fit(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == call:
            raise MemoryError("fold")
        return real_fit(self, *args, **kwargs)

    monkeypatch.setattr(GradientBoostingRegressor, "fit", fit)


@pytest.mark.parametrize("audit", ["dependence", "split_gap"])
def test_a_failed_fold_stops_the_audit_instead_of_passing_it(monkeypatch, audit):
    rng = np.random.default_rng(1)
    X = pd.DataFrame({"a": rng.normal(size=100), "b": rng.normal(size=100)})
    y = X.a * 10 + rng.normal(size=100)
    _fail_one_fit(monkeypatch, 2)

    with pytest.raises(MemoryError):
        if audit == "dependence":
            leakage_audit.audit_feature_dependence(X, y)
        else:
            leakage_audit.audit_split_gap(X.assign(t=range(100)), X, y, "t")


def _record(year: int, month: int) -> TransactionRecord:
    return TransactionRecord(sgg_code="11680", address_dong="d", address_jibun="1", complex_name="c",
                             property_type="아파트", contract_year=year, contract_month=month, contract_day=1,
                             price_manwon=10000, exclusive_area=80.0, floor=3, build_year=2000)


def _collect(tmp_path, monkeypatch, fetch) -> int:
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)
    args = ["--data-root", str(tmp_path / "loan4u_avm_data"), "--sgg", "11680", "--start", "202301", "--end", "202303"]
    return collector.main(args, fetch=fetch)


def test_missing_month_does_not_offer_an_evaluation(tmp_path, monkeypatch, capsys):
    def gappy(sgg, year, month):
        if month == 2:
            raise TransientFetchError("503")
        return [_record(year, month)]

    assert _collect(tmp_path, monkeypatch, gappy) == 0

    out = capsys.readouterr().out
    assert "다음 명령" not in out and "평가하지 말고" in out


def test_no_trades_at_all_is_not_a_success(tmp_path, monkeypatch):
    assert _collect(tmp_path, monkeypatch, lambda *_: []) == collector.EXIT_SCHEMA


def test_interrupted_evaluation_leaves_an_abort_marker(monkeypatch):
    marked = []

    class FakeStudy:
        def record_abort(self, *args):
            marked.append(args)

    def interrupt(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(ev, "_evaluate", interrupt)

    with pytest.raises(KeyboardInterrupt):
        ev._evaluate_claimed(FakeStudy(), "attempt-1", None, None, None)
    assert marked == [("attempt-1", "KeyboardInterrupt", "")]


@pytest.mark.parametrize("content", [None, "x"])
def test_unreadable_manifest_is_an_input_error(tmp_path, content):
    path = tmp_path / "manifest.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")

    with pytest.raises(DataValidationError):
        load_manifest(path)
