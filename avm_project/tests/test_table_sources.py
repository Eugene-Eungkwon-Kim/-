"""scripts/table_sources.py + DB 소스 경로(Manifest, inspect_columns) 검증 (합성 DB)."""

import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import inspect_columns as ic
import table_sources as ts
from exceptions import DataValidationError
from real_data_contract import load_manifest, to_model_frame

ROWS = [("00123", 12500, "2023-01-15", "서울 강남"), ("00123", 9800, "2023-02-20", "서울 강남"),
        ("00456", 15000, "2023-03-05", "서울 송파"), ("00456", None, "2023-04-11", "서울 송파")]


def _sqlite(path: Path) -> Path:
    with sqlite3.connect(path) as con:
        con.execute('CREATE TABLE trades (parcel TEXT, price INTEGER, "계약 일" TEXT, name TEXT)')
        con.executemany("INSERT INTO trades VALUES (?,?,?,?)", ROWS)
        con.execute("CREATE TABLE other (x INTEGER)")
    return path


def _duckdb(path: Path) -> Path:
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(str(path))
    con.execute('CREATE TABLE trades (parcel VARCHAR, price INTEGER, "계약 일" VARCHAR, name VARCHAR)')
    con.executemany("INSERT INTO trades VALUES (?,?,?,?)", ROWS)
    con.execute("CREATE TABLE other (x INTEGER)")
    con.close()
    return path


@pytest.fixture(params=["sqlite", "duckdb"])
def database(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, str]:
    builder = _sqlite if request.param == "sqlite" else _duckdb
    return builder(tmp_path / f"data.{request.param}"), request.param


def test_format_is_detected_from_file_header(database: tuple[Path, str], tmp_path: Path) -> None:
    path, fmt = database
    assert ts.detect_format(path) == fmt
    plain = tmp_path / "plain.csv"
    plain.write_text("a,b\n1,2\n", encoding="utf-8")
    assert ts.detect_format(plain) is None
    assert ts.detect_format(tmp_path / "missing.db") is None


def test_list_tables_reports_columns_and_rows(database: tuple[Path, str]) -> None:
    path, fmt = database
    tables = {item.name: item for item in ts.list_tables(path, fmt)}
    assert set(tables) == {"trades", "other"}
    assert tables["trades"].rows == 4
    assert tables["trades"].columns == ["parcel", "price", "계약 일", "name"]


def test_read_columns_keeps_text_identifiers_and_nulls(database: tuple[Path, str]) -> None:
    path, fmt = database
    frame = ts.read_columns(path, fmt, "trades", ["parcel", "price", "계약 일"])
    assert frame["parcel"].tolist() == ["00123", "00123", "00456", "00456"]
    assert frame["price"].isna().sum() == 1
    assert list(frame.columns) == ["parcel", "price", "계약 일"]
    assert all(str(dtype) == "string" for dtype in frame.dtypes)


def test_limit_and_missing_pieces_are_input_errors(database: tuple[Path, str]) -> None:
    path, fmt = database
    assert len(ts.read_columns(path, fmt, "trades", None, 2)) == 2
    with pytest.raises(DataValidationError):
        ts.read_columns(path, fmt, "no_such_table")
    with pytest.raises(DataValidationError, match="Missing source columns"):
        ts.read_columns(path, fmt, "trades", ["nope"])
    with pytest.raises(DataValidationError):
        ts.read_columns(path.with_name("absent.db"), fmt, "trades")


def test_identifier_quoting_blocks_injection(database: tuple[Path, str]) -> None:
    path, fmt = database
    with pytest.raises(DataValidationError):
        ts.read_columns(path, fmt, 'trades"; DROP TABLE trades; --')
    assert len(ts.read_columns(path, fmt, "trades")) == 4


def test_source_is_opened_read_only(database: tuple[Path, str]) -> None:
    path, fmt = database
    before = path.read_bytes()
    ts.read_columns(path, fmt, "trades")
    ts.list_tables(path, fmt)
    assert path.read_bytes() == before


def _manifest(directory: Path, source: object, path: str) -> Path:
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": path, "source": source,
        "columns": {"parcel": "key", "price": "price", "계약 일": "time"},
        "dtypes": {"price": "numeric", "time": "datetime"}}]}, ensure_ascii=False), encoding="utf-8")
    return manifest


def test_manifest_reads_database_source(database: tuple[Path, str], tmp_path: Path) -> None:
    path, fmt = database
    manifest = _manifest(tmp_path, {"format": fmt, "table": "trades"}, path.name)
    frame = to_model_frame(load_manifest(manifest)[0])
    assert frame["key"].tolist()[0] == "00123"
    assert frame["price"].sum() == 12500 + 9800 + 15000
    assert str(frame["time"].dtype).startswith("datetime64")


@pytest.mark.parametrize("source", ["trades", {"format": "excel"}, {"format": "sqlite"},
                                    {"format": "duckdb", "table": ""}])
def test_invalid_source_declarations_are_rejected(tmp_path: Path, source: object) -> None:
    with pytest.raises(DataValidationError):
        load_manifest(_manifest(tmp_path, source, "data.db"))


def test_non_csv_without_source_still_requires_csv(tmp_path: Path) -> None:
    (tmp_path / "data.db").write_bytes(b"x")
    with pytest.raises(DataValidationError, match="UNSUPPORTED_TABLE_FORMAT"):
        to_model_frame(load_manifest(_manifest(tmp_path, None, "data.db"))[0])


def test_inspect_lists_tables_then_profiles_one(database: tuple[Path, str], monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    path, fmt = database
    monkeypatch.setattr(sys, "argv", ["inspect_columns.py", str(path)])
    assert ic.main() == 0
    listing = capsys.readouterr().out
    assert "trades | rows=4" in listing and f"형식: {fmt}" in listing
    monkeypatch.setattr(sys, "argv", ["inspect_columns.py", str(path), "--table", "trades"])
    assert ic.main() == 0
    report = capsys.readouterr().out
    assert "leading_zeros" in report and "price" in report


def test_inspect_database_without_table_is_an_input_error(database: tuple[Path, str]) -> None:
    with pytest.raises(DataValidationError, match="--table"):
        ic.inspect_file(database[0])


def test_database_table_flows_into_evaluation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np
    from sklearn.dummy import DummyRegressor

    import real_data_eval as evaluation

    rng = np.random.default_rng(7)
    count = 300
    root = tmp_path / "loan4u_avm_data"
    root.mkdir()
    path = root / "mart.sqlite"
    frame = pd.DataFrame({"parcel": [f"{i:05d}" for i in range(count)],
                          "price": rng.uniform(100, 200, count),
                          "when": pd.date_range("2019-01-01", periods=count).strftime("%Y-%m-%d"),
                          "a": rng.normal(size=count), "b": rng.normal(size=count)})
    with sqlite3.connect(path) as con:
        frame.to_sql("trades", con, index=False)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "mart.sqlite", "source": {"format": "sqlite", "table": "trades"},
        "columns": {col: col for col in frame.columns},
        "dtypes": {"price": "numeric", "a": "numeric", "b": "numeric", "when": "datetime"}}]}), encoding="utf-8")
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(evaluation, name, lambda *_, **__: [])
    monkeypatch.setattr(evaluation, "model_registry", lambda: {"baseline": DummyRegressor()})
    before = path.read_bytes()
    kw = dict(manifest=manifest, table="trades", features=["a", "b"], study_dir=tmp_path / "study")
    report = evaluation.run(root, "price", "when", ["parcel"], **kw)
    assert not report["gate"]["test_opened"] and report["data"]["rows"] == int(count * .85)
    final = evaluation.run(root, "price", "when", ["parcel"], **kw, phase="final", approved_attempt=1)
    assert final["gate"]["test_opened"] and final["data"]["holdout_rows"] == count - int(count * .85)
    assert path.read_bytes() == before
