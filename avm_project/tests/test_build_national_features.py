"""build_national_features: 과거만 보는지, 대체 사슬, 결정성, 입출력 구조."""
import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import build_national_features as nb
from real_data_contract import load_manifest, to_model_frame


def pnu(sgg: int, dong: int, lot: int) -> str:
    return f"{sgg:05d}{dong:05d}1{lot:04d}0000"


def trades(months: int = 14, per_month: int = 4, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for number in range(months):
        stamp = pd.Timestamp("2022-01-01", tz="UTC") + pd.DateOffset(months=number, days=int(rng.integers(0, 25)))
        for item in range(per_month):
            sgg, dong, lot = 11680 + 10 * (item % 2), item % 3, item % 4
            area = 50.0 + 10 * item
            rows.append({"price": area * (1000 + 40 * number + 7 * item), "trade_date": stamp + pd.Timedelta(hours=item),
                         "complex_id": pnu(sgg, dong, lot), "area": area, "floor": 3 + item, "build_year": 2000.0,
                         "sido_code": 11.0})
    return pd.DataFrame(rows)


@pytest.fixture
def small_minimums(monkeypatch):
    monkeypatch.setattr(nb, "MIN_SGG", 2)
    monkeypatch.setattr(nb, "MIN_DONG", 2)


def build(frame: pd.DataFrame) -> pd.DataFrame:
    return nb.build_features(frame)[0]


def key(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.sort_values(["trade_date", "price"]).reset_index(drop=True)


FEATURES = ["idx_sgg", "idx_n_sgg", "idx_dong", "idx_n_dong", "ref_value", "cx_rel", "cx_n"]


def test_first_four_months_have_no_full_window_and_are_dropped(small_minimums) -> None:
    data = trades()
    out, summary = nb.build_features(data)
    assert pd.to_datetime(out["trade_date"]).min() >= pd.Timestamp("2022-05-01")
    assert summary["dropped_for_incomplete_index_window"] > 0
    assert summary["output_rows"] == len(out)


def test_index_uses_only_months_two_to_four_before(small_minimums) -> None:
    data = trades(months=8, per_month=4)
    out = build(data)
    month = nb.month_number(data["trade_date"])
    ppa = data["price"] / data["area"]
    sgg = data["complex_id"].str[:5]
    target = out.iloc[0]
    target_month = pd.Timestamp(target["trade_date"]).year * 12 + pd.Timestamp(target["trade_date"]).month
    window = (month >= target_month - 4) & (month <= target_month - 2) & (sgg == str(int(target["sgg_code"])).zfill(5))
    assert target["idx_sgg"] == pytest.approx(float(ppa[window].median()))
    assert target["idx_n_sgg"] == int(window.sum())


def test_features_ignore_previous_month_and_later_trades(small_minimums) -> None:
    data = trades()
    cutoff = data["trade_date"].sort_values().iloc[len(data) // 2]
    month = cutoff.year * 12 + cutoff.month
    changed = data.copy()
    later = nb.month_number(changed["trade_date"]) >= month - 1
    changed.loc[later, "price"] *= 7.0
    before, after = key(build(data)), key(build(changed))
    stable = nb.month_number(pd.to_datetime(before["trade_date"], utc=True).reset_index(drop=True)) <= month
    assert stable.any()
    pd.testing.assert_frame_equal(before.loc[stable, FEATURES], after.loc[stable, FEATURES])


def test_holdout_prices_never_change_development_features(small_minimums) -> None:
    data = trades(months=20)
    start = pd.Timestamp("2023-02-01", tz="UTC")
    changed = data.copy()
    changed.loc[changed["trade_date"] >= start, "price"] *= 0.1
    before, after = key(build(data)), key(build(changed))
    development = pd.to_datetime(before["trade_date"], utc=True) < start
    assert development.sum() > 10
    pd.testing.assert_frame_equal(before.loc[development, FEATURES], after.loc[development, FEATURES])


def test_dong_falls_back_to_sgg_then_sgg_to_sido_then_nation(monkeypatch) -> None:
    data = trades(months=8, per_month=4)
    monkeypatch.setattr(nb, "MIN_DONG", 10**6)
    monkeypatch.setattr(nb, "MIN_SGG", 2)
    out = build(data)
    assert np.allclose(out["idx_dong"], out["idx_sgg"])
    monkeypatch.setattr(nb, "MIN_SGG", 10**6)
    nation = build(data)
    assert nation["idx_sgg"].nunique() <= nation["trade_date"].nunique()
    assert nation["idx_n_sgg"].max() < 10**6


def test_complex_history_is_relative_to_the_index_and_defaults_to_one(small_minimums) -> None:
    data = trades(months=16, per_month=4)
    out = build(data)
    assert (out["cx_n"] >= 0).all() and out["cx_rel"].between(0.3, 3.0).all()
    first = out.iloc[0]
    assert first["cx_n"] == 0 and first["cx_rel"] == 1.0
    assert (out["cx_n"] > 0).any()


def test_rows_without_a_parcel_key_never_share_a_history(small_minimums) -> None:
    data = trades(months=12)
    data.loc[data.index % 2 == 0, "complex_id"] = None
    out = build(data)
    blank = out["complex_id"].isna()
    assert blank.any() and (out.loc[blank, "cx_n"] == 0).all() and (out.loc[blank, "cx_rel"] == 1.0).all()


def test_unusable_rows_are_removed_with_counts(small_minimums) -> None:
    data = trades(months=10).assign(canceled=None)
    data.loc[0, "canceled"] = "20220301"
    data.loc[1, "price"] = -5.0
    data.loc[2, "area"] = 0.0
    data.loc[3, "build_year"] = np.nan
    data.loc[4, "trade_date"] = pd.NaT
    summary = nb.build_features(data)[1]
    assert summary["dropped_by_reason"]["canceled"] == 1
    assert summary["dropped_by_reason"]["bad_price"] == 1 and summary["dropped_by_reason"]["bad_area"] == 1
    assert summary["dropped_by_reason"]["bad_build_year"] == 1 and summary["dropped_by_reason"]["bad_date"] == 1


def test_output_is_deterministic_and_complete(small_minimums) -> None:
    data = trades(months=12)
    first = build(data)
    shuffled = build(data.sample(frac=1.0, random_state=3).reset_index(drop=True))
    pd.testing.assert_frame_equal(key(first), key(shuffled))
    assert not first.drop(columns=["complex_id"]).isna().any().any()


def _write_sqlite(root: Path, frame: pd.DataFrame) -> Path:
    root.mkdir(parents=True)
    raw = frame.assign(trade_date=frame["trade_date"].dt.strftime("%Y-%m-%d")).rename(columns={
        "trade_date": "tx_date", "complex_id": "pnu", "area": "area_m2"}).assign(cancel_date=None)
    with sqlite3.connect(root / "platform.db") as connection:
        raw.to_sql("tx_apt_bulk", connection, index=False)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "apt_trades", "path": "platform.db", "source": {"format": "sqlite", "table": "tx_apt_bulk"},
        "columns": {"price": "price", "tx_date": "trade_date", "pnu": "complex_id", "area_m2": "area",
                    "floor": "floor", "build_year": "build_year", "sido_code": "sido_code",
                    "cancel_date": "canceled"},
        "dtypes": {"price": "numeric", "trade_date": "datetime", "complex_id": "string", "area": "numeric",
                   "floor": "numeric", "build_year": "numeric", "sido_code": "numeric"}}]}), encoding="utf-8")
    return manifest


def test_cli_reads_the_sqlite_manifest_and_never_overwrites(tmp_path: Path, small_minimums) -> None:
    root = tmp_path / "loan4u_avm_data"
    manifest = _write_sqlite(root, trades(months=12))
    args = ["--data-root", str(root), "--manifest", str(manifest), "--table", "apt_trades"]
    assert nb.main(args) == nb.EXIT_OK
    out = root / nb.DEFAULT_OUTPUT
    assert {"trades.csv", "manifest.json", "build_summary.json"} <= {path.name for path in out.iterdir()}
    spec = load_manifest(out / "manifest.json")[0]
    frame = to_model_frame(spec)
    assert {"idx_sgg", "cx_rel", "age_years", "sgg_code"} <= set(frame.columns)
    before = (out / "trades.csv").read_bytes()
    assert nb.main(args) == nb.EXIT_INPUT
    assert (out / "trades.csv").read_bytes() == before
    assert "pnu" not in (out / "build_summary.json").read_text(encoding="utf-8")


def test_cli_error_codes(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()
    missing = root / "none.json"
    assert nb.main(["--data-root", str(root), "--manifest", str(missing), "--table", "x"]) == nb.EXIT_INPUT
    short = _write_sqlite(tmp_path / "s", trades(months=3).drop(columns=["floor"]))
    # floor 컬럼이 DB 에 없으면 매니페스트 읽기 단계에서 입력 오류로 처리된다
    assert nb.main(["--data-root", str(root), "--manifest", str(short), "--table", "apt_trades"]) in (
        nb.EXIT_INPUT, nb.EXIT_SCHEMA)


def test_runs_in_reasonable_time_on_a_larger_synthetic_set(small_minimums) -> None:
    data = trades(months=48, per_month=2000, seed=5)
    data["complex_id"] = [pnu(11000 + 10 * (i % 50), i % 7, i % 300) for i in range(len(data))]
    started = time.perf_counter()
    out = build(data)
    assert len(out) > 80000 and time.perf_counter() - started < 90
