"""NP2 점검(inspect_national_source)과 NP3 점검(check_national_output): 이후 구간 값 비열람, 불변성 탐지, CLI."""
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))

import build_national_features as nb
import check_national_output as co
import inspect_national_source as ins
import inspect_columns
from test_build_national_features import _write_sqlite, pnu, trades

DEV_END = "2022-12-15"


@pytest.fixture
def small_minimums(monkeypatch):
    monkeypatch.setattr(nb, "MIN_SGG", 2)
    monkeypatch.setattr(nb, "MIN_DONG", 2)


def frame_with_later(months: int = 16) -> pd.DataFrame:
    return trades(months=months, per_month=6, seed=1)


def test_later_period_keeps_dates_only_and_values_do_not_move_the_report() -> None:
    data = frame_with_later()
    dev, later, _ = ins.split_by_date(data, DEV_END)
    assert list(later.columns) == ["trade_date"]
    assert len(dev) + len(later) == len(data)
    hidden = data.copy()
    after = hidden["trade_date"].dt.normalize() > pd.Timestamp(DEV_END, tz="UTC")
    hidden.loc[after, ["price", "area", "floor", "build_year", "sido_code", "complex_id"]] = np.nan
    assert ins.inspect_frame(data, DEV_END) == ins.inspect_frame(hidden, DEV_END)


def test_pnu_summary_counts_shape_and_sido_agreement() -> None:
    data = frame_with_later(6)
    data.loc[0, "complex_id"] = "12345"
    data.loc[1, "complex_id"] = None
    data.loc[2, "sido_code"] = 26.0
    report = ins.pnu_summary(data)
    assert report["share_19_digits"] == pytest.approx((len(data) - 2) / len(data))
    assert report["share_missing_or_blank"] == pytest.approx(1 / len(data))
    assert report["share_sido_matches_pnu_prefix"] == pytest.approx((len(data) - 3) / (len(data) - 2))
    assert "11680" not in json.dumps({k: v for k, v in report.items() if k != "sgg_count"})


def test_duplicates_separate_exact_from_nearby_dates() -> None:
    day = pd.Timestamp("2022-03-01", tz="UTC")
    row = {"complex_id": pnu(11680, 1, 1), "area": 84.0, "floor": 5.0, "price": 1e9}
    frame = pd.DataFrame([{**row, "trade_date": day}, {**row, "trade_date": day},
                          {**row, "complex_id": pnu(11680, 1, 2), "trade_date": day},
                          {**row, "complex_id": pnu(11680, 1, 3), "trade_date": day},
                          {**row, "complex_id": pnu(11680, 1, 3), "trade_date": day + pd.Timedelta(days=20)},
                          {**row, "complex_id": pnu(11680, 1, 4), "trade_date": day},
                          {**row, "complex_id": pnu(11680, 1, 4), "trade_date": day + pd.Timedelta(days=400)}])
    report = ins.duplicate_summary(frame)
    assert report["rows_exact_same_date"] == 2
    assert report["rows_near_dates_within_days"]["rows"] == 2
    assert report["rows_in_repeated_groups"] == 6


def test_cancel_summary_treats_dash_as_not_canceled() -> None:
    frame = pd.DataFrame({"canceled": ["", None, "-", "-", "20220301", "0"]})
    report = ins.cancel_summary(frame)
    assert report["top_values"]["-"] == 2
    assert report["share_counted_as_canceled"] == pytest.approx(1 / 6)
    assert ins.cancel_summary(pd.DataFrame({"price": [1.0]})) == {"column": "없음"}


def test_blockers_fire_on_short_pnu_and_small_test_period() -> None:
    data = frame_with_later(16)
    data["complex_id"] = "short"
    report = ins.inspect_frame(data, DEV_END)
    assert report["verdict"].startswith("BLOCKED(")
    assert any(reason.startswith("PNU_19_DIGITS") for reason in report["blockers"])
    assert any(reason.startswith("TEST_PERIOD_ROWS") for reason in report["blockers"])


def test_cancel_blockers_need_a_column_and_a_plausible_share() -> None:
    assert ins.cancel_blockers({"column": "없음"}, False) == ["CANCEL_COLUMN_NOT_MAPPED"]
    assert ins.cancel_blockers({"column": "없음"}, True) == []
    assert ins.cancel_blockers({"column": "canceled", "share_counted_as_canceled": 0.02}, False) == []
    assert ins.cancel_blockers({"column": "canceled", "share_counted_as_canceled": 0.4}, False)


def test_blank_pnu_blocks_when_either_split_exceeds_the_evaluator_limit() -> None:
    days = pd.date_range("2024-01-01", periods=100, tz="UTC")
    frame = pd.DataFrame({"trade_date": days, "complex_id": ["x"] * 90 + [None] * 10})
    assert ins.blank_pnu_share_by_split(frame) > ins.MAX_BLANK_PNU_SHARE
    assert ins.blank_pnu_share_by_split(frame.assign(complex_id="x")) == 0.0


def test_column_names_only_reads_no_values(tmp_path: Path, capsys, monkeypatch) -> None:
    database = tmp_path / "t.db"
    with sqlite3.connect(database) as connection:
        pd.DataFrame({"price": [987654321], "pnu": ["secret"]}).to_sql("tx", connection, index=False)
    monkeypatch.setattr(sys, "argv", ["x", str(database), "--table", "tx", "--names-only"])
    assert inspect_columns.main() == 0
    assert capsys.readouterr().out.split() == ["price", "pnu"]


def test_inspect_cli_codes_and_never_overwrites(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "loan4u_avm_data"
    manifest = _write_sqlite(root, frame_with_later())
    out = tmp_path / "np2.json"
    args = ["--manifest", str(manifest), "--table", "apt_trades", "--dev-end", DEV_END, "--out", str(out)]
    assert ins.main(args) == ins.EXIT_BLOCKED
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"].startswith("BLOCKED")
    assert ins.main(args) == ins.EXIT_INPUT
    monkeypatch.setattr(ins, "MIN_TEST_ROWS", 1)
    assert ins.main(args[:-1] + [str(tmp_path / "np2_ok.json")]) == ins.EXIT_OK
    assert ins.main(["--manifest", str(tmp_path / "none.json"), "--table", "x", "--out", str(tmp_path / "z.json")]) \
        == ins.EXIT_INPUT


def straddling_data() -> pd.DataFrame:
    """경계 달(2022-12)에 개발 구간(12-01)과 이후 구간(12-28) 거래가 함께 있는 자료."""
    data = trades(months=16, per_month=6, seed=2)
    month = data["trade_date"].dt.strftime("%Y-%m") == DEV_END[:7]
    early = pd.Timestamp("2022-12-01", tz="UTC") + pd.to_timedelta(np.arange(month.sum()), unit="h")
    data.loc[month, "trade_date"] = [stamp if i < 4 else stamp + pd.Timedelta(days=27)
                                     for i, stamp in enumerate(early)]
    return data


def test_invariance_holds_for_the_builder(small_minimums) -> None:
    assert co.invariance_mismatches(straddling_data(), DEV_END) == {}


def test_invariance_check_catches_a_builder_that_peeks_into_the_current_month(small_minimums, monkeypatch) -> None:
    data = straddling_data()
    monkeypatch.setattr(nb, "LAG_MONTHS", 0)
    assert co.invariance_mismatches(data, DEV_END) != {}


def test_summaries_cover_features_months_and_sidos(small_minimums) -> None:
    out = nb.build_features(trades(months=16, per_month=6, seed=3))[0]
    dev = co.development_rows(out, DEV_END)
    assert set(co.feature_summary(dev)) == set(co.FEATURES)
    assert all(info["null_rate"] == 0 for info in co.feature_summary(dev).values())
    assert max(co.monthly_index(dev)) <= DEV_END[:7]
    assert set(co.share_by_sido(dev)) == {"11"}
    assert co.split_preview(out, "2022-12-16")["rows_before_test_start"] == len(dev)


def test_evaluator_preflight_runs_without_scoring(tmp_path: Path, small_minimums) -> None:
    pytest.importorskip("sklearn")
    data = trades(months=40, per_month=40, seed=4)
    out, summary = nb.build_features(data)
    folder = tmp_path / "national_stage1"
    nb.write_dataset(folder, out, summary)
    result = co.evaluator_preflight(folder, "2024-09-01")
    assert result["status"] == "ok"
    assert result["train_rows"] > result["validation_rows"] > 0
    assert result["test_rows_not_opened"] > 0


def test_check_cli_end_to_end_with_invariance(tmp_path: Path, small_minimums) -> None:
    root = tmp_path / "loan4u_avm_data"
    manifest = _write_sqlite(root, trades(months=40, per_month=40, seed=5))
    assert nb.main(["--data-root", str(root), "--manifest", str(manifest), "--table", "apt_trades"]) == nb.EXIT_OK
    report_path = tmp_path / "np3.json"
    args = ["--output-folder", str(root / nb.DEFAULT_OUTPUT), "--manifest", str(manifest), "--table", "apt_trades",
            "--dev-end", "2024-08-31", "--test-start", "2024-09-01", "--invariance", "--out", str(report_path)]
    assert co.main(args) == co.EXIT_OK
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["holdout_invariance_mismatches"] == {} and report["passed"] is True
    assert co.main(args) == co.EXIT_INPUT
    assert co.main(["--output-folder", str(root / nb.DEFAULT_OUTPUT), "--invariance",
                    "--out", str(tmp_path / "x.json")]) == co.EXIT_INPUT


def test_builder_summary_records_provenance_without_paths(tmp_path: Path, small_minimums) -> None:
    root = tmp_path / "loan4u_avm_data"
    manifest = _write_sqlite(root, trades(months=12))
    assert nb.main(["--data-root", str(root), "--manifest", str(manifest), "--table", "apt_trades",
                    "--hash-source"]) == nb.EXIT_OK
    text = (root / nb.DEFAULT_OUTPUT / "build_summary.json").read_text(encoding="utf-8")
    summary = json.loads(text)
    assert summary["source"]["file_name"] == "platform.db" and len(summary["source"]["sha256"]) == 64
    assert summary["source"]["size_bytes"] == (root / "platform.db").stat().st_size
    assert len(summary["builder_sha256"]) == 64 and summary["parameters"]["lag_months"] == nb.LAG_MONTHS
    assert str(tmp_path) not in text
