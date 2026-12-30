"""2차 연구 고정본: 원본을 바꾸지 않고, 해제 거래를 빼고, 평가기가 그대로 읽는다."""
import hashlib
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from sklearn.linear_model import LinearRegression

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import build_stage1_snapshot as builder
import real_data_eval as ev

SOURCE_COLUMNS = ("price", "tx_date", "pnu", "area_m2", "floor", "build_year", "cancel_date")


def _rows(n: int = 1500) -> list[tuple]:
    rng = np.random.default_rng(5)
    rows = []
    for i in range(n):
        area, floor, built = float(rng.uniform(40, 140)), int(rng.integers(1, 25)), int(rng.integers(1990, 2020))
        pnu = f"11{rng.choice(['680', '650'])}{rng.integers(10100, 10104)}1{rng.integers(1, 9999):04d}0000"
        day = date(2022, 1, 1) + timedelta(days=int(i * 1000 / n))
        price = int(area * 900 + floor * 50 + (built - 1990) * 300 + rng.normal(0, 3000)) * 10000
        cancel = "26.01.02" if i % 100 == 0 else "-" if i % 2 else None
        rows.append((price, day.isoformat(), pnu, area, floor, built, cancel))
    return rows


def _source(root: Path, rows: list[tuple], columns: tuple = SOURCE_COLUMNS) -> Path:
    root.mkdir()
    path = root / "platform.db"
    with sqlite3.connect(path) as connection:
        connection.execute(f"CREATE TABLE tx ({', '.join(columns)})")
        connection.executemany(f"INSERT INTO tx VALUES ({', '.join('?' * len(columns))})", rows)
    connection.close()
    return path


def _run(root: Path, db: Path, *extra: str) -> int:
    return builder.main(["--data-root", str(root), "--db", str(db), "--table", "tx", "--folder", "snap", *extra])


@pytest.fixture
def root(tmp_path):
    return tmp_path / "loan4u_avm_data"


def test_snapshot_drops_cancelled_rows_without_touching_the_source(root):
    db = _source(root, _rows())
    before = hashlib.sha256(db.read_bytes()).hexdigest()

    assert _run(root, db) == 0

    counts = json.loads((root / "snap" / "summary.json").read_text(encoding="utf-8"))["counts"]
    assert counts["read"] == 1500 and counts["cancelled"] == 15 and counts["kept"] == 1485
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    with sqlite3.connect(root / "snap" / "trades.db") as connection:
        key, sgg, bjd = connection.execute("SELECT complex_id, sgg_code, bjd_code FROM trades").fetchone()
    assert (sgg, bjd) == (int(key[:5]), int(key[:10]))


def test_snapshot_is_accepted_by_the_development_evaluation(root, tmp_path, monkeypatch):
    assert _run(root, _source(root, _rows())) == 0
    monkeypatch.setattr(ev, "model_registry", lambda: {"linear": LinearRegression()})

    report = ev.run(root, "price", "trade_date", ["complex_id"], manifest=root / "snap" / "manifest.json",
                    table="apt_trades", features=list(builder.FEATURES), study_dir=tmp_path / "study",
                    audit_thresholds={"correlation": 1, "dependence": 9, "split_gap": 9, "group_overlap": 1})

    assert report["phase"] == "development" and report["models"] and report["data"]["rows"] > 1000


def test_dry_run_writes_nothing(root):
    db = _source(root, _rows(200))

    assert _run(root, db, "--dry-run") == 0

    assert sorted(path.name for path in root.iterdir()) == ["platform.db"]


def test_region_filter_and_bad_keys_are_counted(root):
    rows = _rows(200)
    rows[1] = (*rows[1][:2], "123", *rows[1][3:])
    rows[3] = (*rows[3][:2], "26" + rows[3][2][2:], *rows[3][3:])

    assert _run(root, _source(root, rows), "--sido", "11") == 0

    counts = json.loads((root / "snap" / "summary.json").read_text(encoding="utf-8"))["counts"]
    assert counts["bad_key"] == 1 and counts["other_region"] == 1


def test_missing_cancel_column_stops_unless_confirmed(root):
    db = _source(root, [row[:6] for row in _rows(100)], SOURCE_COLUMNS[:6])

    assert _run(root, db) == 75
    assert not (root / "snap").exists()
    assert _run(root, db, "--no-cancel-column") == 0


def test_implausible_cancellation_share_leaves_nothing_behind(root):
    rows = [(*row[:6], "Y") for row in _rows(100)]

    assert _run(root, _source(root, rows)) == 75
    assert not (root / "snap").exists()


def test_existing_snapshot_is_never_overwritten(root):
    db = _source(root, _rows(100))
    assert _run(root, db) == 0

    assert _run(root, db) == 75
