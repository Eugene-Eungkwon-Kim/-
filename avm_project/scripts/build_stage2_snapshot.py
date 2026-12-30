"""2단계 연구용 고정본을 만든다: 원본 거래 테이블(읽기 전용)에서 해제 거래를 빼고 법정동 코드를 붙인다.

산출물은 <data-root>/<출력 폴더>/ 의 trades.db, manifest.json, summary.json 이며 기존 폴더는 덮어쓰지 않는다.
`--dry-run` 은 아무것도 쓰지 않고 건수만 센다. 요약에는 건수만 담고 거래 값은 담지 않는다.

해제 판정: 해제 관련 컬럼에 값이 있으면 해제다. 빈 값, '-', N, 0, NULL 은 값이 없는 것으로 본다.

사용 예:
    python build_stage2_snapshot.py --data-root E:\\loan4u_avm_data --db <원본> --table tx_apt_bulk --dry-run

종료 코드: 0 완료, 75 입력 오류 또는 안전 기준 초과.
"""

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from console import tolerate_console_encoding
from data_locator import MARKER_DIRNAME
from exceptions import DataValidationError
from table_sources import detect_format, quote_ident, table_columns

EXIT_OK, EXIT_INPUT = 0, 75
CANCEL_COLUMN = re.compile(r"해제|취소|cancel|cdeal", re.I)
NOT_CANCELLED = {"", "-", "N", "0", "NONE", "NULL", "NAN", "NAT"}
# 해제 거래는 드물다. 이보다 많으면 컬럼의 뜻을 잘못 읽은 것이다.
MAX_CANCELLED_SHARE = 0.10
MAX_BAD_KEY_SHARE = 0.05
FEATURES = ("area", "floor", "build_year", "sgg_code", "bjd_code")
FIELDS = ("price", "trade_date", "complex_id", *FEATURES)
NUMERIC = ("price", *FEATURES)
SOURCE_DEFAULTS = {"price": "price", "date": "tx_date", "key": "pnu", "area": "area_m2",
                   "floor": "floor", "year": "build_year"}
BATCH = 50_000


def is_cancelled(values: Sequence[Any]) -> bool:
    return any(str(value if value is not None else "").strip().upper() not in NOT_CANCELLED for value in values)


def region_codes(pnu: str) -> Optional[tuple[int, int]]:
    """PNU 19자리의 앞 5자리(시군구)와 10자리(법정동). 형식이 다르면 None."""
    if len(pnu) != 19 or not pnu.isdigit():
        return None
    return int(pnu[:5]), int(pnu[:10])


def convert(row: Sequence[Any], cancel_count: int, sido: Sequence[str], tally: Counter) -> Optional[tuple]:
    """원본 한 행을 고정본 행으로 바꾼다. 빼는 행은 이유를 센다."""
    price, trade_date, key, area, floor, year = row[:6]
    if is_cancelled(row[6:6 + cancel_count]):
        tally["cancelled"] += 1
        return None
    key = str(key or "").strip()
    codes = region_codes(key)
    if codes is None:
        tally["bad_key"] += 1
    elif sido and key[:2] not in sido:
        tally["other_region"] += 1
    elif any(str(value if value is not None else "").strip() in ("", "-") for value in (area, floor, year)):
        tally["missing_feature"] += 1
    else:
        return (price, trade_date, key, area, floor, year, *codes)
    return None


def source_rows(path: Path, table: str, columns: Sequence[str]) -> Iterator[tuple]:
    fmt = detect_format(path)
    cast = "VARCHAR" if fmt == "duckdb" else "TEXT"
    select = ", ".join(f"CAST({quote_ident(name)} AS {cast})" for name in columns)
    if fmt == "duckdb":
        import duckdb
        connection = duckdb.connect(str(path), read_only=True)
    else:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        cursor = connection.execute(f"SELECT {select} FROM {quote_ident(table)}")
        while batch := cursor.fetchmany(BATCH):
            yield from batch
    finally:
        connection.close()


def select_columns(path: Path, table: str, source: dict[str, str], cancel: Optional[list[str]],
                   allow_none: bool) -> tuple[list[str], list[str]]:
    fmt = detect_format(path)
    if not fmt:
        raise DataValidationError("DuckDB 또는 SQLite 파일이 아닙니다")
    available = table_columns(path, fmt, table)
    cancel = cancel or [name for name in available if CANCEL_COLUMN.search(name)]
    missing = [name for name in (*source.values(), *cancel) if name not in available]
    if missing:
        raise DataValidationError(f"없는 컬럼: {missing}. 사용 가능: {available}")
    if not cancel and not allow_none:
        raise DataValidationError(f"해제 관련 컬럼을 찾지 못함. --cancel-col 로 지정하거나, 원본에 해제 거래가 "
                                  f"없다고 확인했으면 --no-cancel-column. 컬럼: {available}")
    return [*source.values(), *cancel], cancel


def check_shares(tally: Counter) -> None:
    total = tally["read"]
    if not total:
        raise DataValidationError("원본에 행이 없습니다")
    if tally["cancelled"] > total * MAX_CANCELLED_SHARE:
        raise DataValidationError(f"해제로 판정한 행이 {tally['cancelled']:,}/{total:,} 로 10% 초과 — 컬럼 뜻 확인 필요")
    if tally["bad_key"] > total * MAX_BAD_KEY_SHARE:
        raise DataValidationError(f"PNU 형식이 다른 행이 {tally['bad_key']:,}/{total:,} 로 5% 초과")


def scan(path: Path, table: str, columns: list[str], cancel_count: int, sido: Sequence[str],
         sink: Optional[sqlite3.Connection]) -> Counter:
    tally: Counter = Counter()
    insert = f"INSERT INTO trades VALUES ({', '.join('?' * len(FIELDS))})"
    pending: list[tuple] = []
    for row in source_rows(path, table, columns):
        tally["read"] += 1
        converted = convert(row, cancel_count, sido, tally)
        if not converted:
            continue
        tally["kept"] += 1
        if sink is None:
            continue
        pending.append(converted)
        if len(pending) >= BATCH:
            sink.executemany(insert, pending)
            pending.clear()
    if sink is not None:
        sink.executemany(insert, pending)
    return tally


def manifest_for() -> dict:
    return {"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "apt_trades", "path": "trades.db",
        "source": {"format": "sqlite", "table": "trades"},
        "columns": {name: name for name in FIELDS},
        "dtypes": {**{name: "numeric" for name in NUMERIC}, "trade_date": "datetime", "complex_id": "string"},
    }]}


def write_snapshot(root: Path, folder: str, args: argparse.Namespace, columns: list[str], cancel: list[str]) -> Counter:
    """임시 파일에 쓰고 모든 검사를 통과한 뒤에만 trades.db 이름을 붙인다."""
    target = root / folder
    target.mkdir(exist_ok=False)
    partial = target / "trades.partial"
    connection = sqlite3.connect(partial)
    try:
        connection.execute(f"CREATE TABLE trades ({', '.join(FIELDS)})")
        tally = scan(args.db, args.table, columns, len(cancel), args.sido, connection)
        check_shares(tally)
        connection.commit()
    except BaseException:
        connection.close()
        partial.unlink()
        target.rmdir()
        raise
    connection.close()
    partial.rename(target / "trades.db")
    (target / "manifest.json").write_text(json.dumps(manifest_for(), ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {"source_table": args.table, "cancel_columns": cancel, "sido": args.sido, "counts": dict(tally)}
    (target / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return tally


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True, help="원본 DuckDB/SQLite (읽기 전용)")
    parser.add_argument("--table", required=True)
    for name, default in SOURCE_DEFAULTS.items():
        parser.add_argument(f"--{name}-col", default=default)
    parser.add_argument("--cancel-col", nargs="+", help="해제 컬럼(기본: 이름으로 찾음)")
    parser.add_argument("--no-cancel-column", action="store_true")
    parser.add_argument("--sido", nargs="+", default=[], help="시도 코드 2자리로 제한(예: 11 41)")
    parser.add_argument("--folder", default=f"snapshots_stage2_{date.today():%Y%m%d}")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    tolerate_console_encoding()
    args = parse_args(argv)
    try:
        root = args.data_root.resolve()
        if root.name != MARKER_DIRNAME or not root.is_dir():
            raise DataValidationError(f"--data-root 는 {MARKER_DIRNAME} 폴더여야 합니다")
        source = {name: getattr(args, f"{name}_col") for name in SOURCE_DEFAULTS}
        columns, cancel = select_columns(args.db, args.table, source, args.cancel_col, args.no_cancel_column)
        if args.dry_run:
            tally = scan(args.db, args.table, columns, len(cancel), args.sido, None)
            check_shares(tally)
        else:
            tally = write_snapshot(root, args.folder, args, columns, cancel)
    except (DataValidationError, OSError, sqlite3.Error) as error:
        print(f"입력 오류: {error}")
        return EXIT_INPUT
    print(f"해제 컬럼: {', '.join(cancel) or '없음'}")
    print(" | ".join(f"{name} {tally[name]:,}" for name in
                     ("read", "kept", "cancelled", "bad_key", "other_region", "missing_feature")))
    if not args.dry_run:
        print(f"manifest: {root / args.folder / 'manifest.json'}\n특성: {' '.join(FEATURES)}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
