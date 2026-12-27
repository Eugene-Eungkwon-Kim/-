"""DuckDB·SQLite 테이블을 문자열 프레임으로 읽는 읽기 전용 리더.

CSV 경로(`real_data_contract.to_model_frame`)와 같은 규약을 맞추기 위해 모든
값을 문자열로 캐스팅해서 가져온다(식별자의 앞자리 0 보존, 이후 dtypes로 변환).
원본 파일은 읽기 전용으로만 연다.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from exceptions import DataValidationError

SQLITE_MAGIC = b"SQLite format 3\x00"
DUCKDB_MAGIC = b"DUCK"
DB_FORMATS = ("duckdb", "sqlite")


@dataclass(frozen=True)
class TableInfo:
    name: str
    columns: list[str]
    rows: int | None


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def detect_format(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(SQLITE_MAGIC):
        return "sqlite"
    if head[8:12] == DUCKDB_MAGIC:
        return "duckdb"
    return None


def _connect(path: Path, fmt: str) -> Any:
    if fmt not in DB_FORMATS:
        raise DataValidationError(f"지원하지 않는 DB 형식입니다: {fmt}")
    if not path.is_file():
        raise DataValidationError(f"DB 파일을 찾을 수 없습니다: {path}")
    if fmt == "sqlite":
        return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        import duckdb
    except ImportError as exc:
        raise DataValidationError("duckdb 패키지가 필요합니다: pip install duckdb") from exc
    return duckdb.connect(str(path), read_only=True)


def _db_errors() -> tuple[type[Exception], ...]:
    try:
        import duckdb
        return (sqlite3.Error, duckdb.Error)
    except ImportError:
        return (sqlite3.Error,)


def _fetch(path: Path, fmt: str, sql: str) -> tuple[list[str], list[tuple]]:
    try:
        connection = _connect(path, fmt)
    except _db_errors() as exc:
        raise DataValidationError(f"DB 를 열 수 없습니다(다른 프로그램이 쓰는 중일 수 있음): {exc}") from exc
    try:
        cursor = connection.execute(sql)
        names = [item[0] for item in cursor.description or []]
        return names, cursor.fetchall()
    except _db_errors() as exc:
        raise DataValidationError(f"DB 질의 실패: {exc}") from exc
    finally:
        connection.close()


def table_columns(path: Path, fmt: str, table: str) -> list[str]:
    names, _ = _fetch(path, fmt, f"SELECT * FROM {quote_ident(table)} LIMIT 0")
    return names


def list_tables(path: Path, fmt: str) -> list[TableInfo]:
    if fmt == "sqlite":
        sql = "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
    else:
        sql = "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name"
    _, rows = _fetch(path, fmt, sql)
    return [_describe(path, fmt, str(row[0])) for row in rows]


def _describe(path: Path, fmt: str, table: str) -> TableInfo:
    columns = table_columns(path, fmt, table)
    try:
        _, rows = _fetch(path, fmt, f"SELECT COUNT(*) FROM {quote_ident(table)}")
        count: int | None = int(rows[0][0])
    except DataValidationError:
        count = None
    return TableInfo(table, columns, count)


def read_columns(path: Path, fmt: str, table: str, columns: Sequence[str] | None = None,
                 limit: int | None = None) -> pd.DataFrame:
    available = table_columns(path, fmt, table)
    wanted = list(available if columns is None else columns)
    missing = set(wanted) - set(available)
    if missing:
        raise DataValidationError(f"Missing source columns: {sorted(missing)}")
    cast = "VARCHAR" if fmt == "duckdb" else "TEXT"
    select = ", ".join(f"CAST({quote_ident(name)} AS {cast}) AS {quote_ident(name)}" for name in wanted)
    sql = f"SELECT {select} FROM {quote_ident(table)}" + (f" LIMIT {int(limit)}" if limit is not None else "")
    names, rows = _fetch(path, fmt, sql)
    return pd.DataFrame(rows, columns=names, dtype="string")


def query_rows(path: Path, fmt: str, sql: str) -> list[tuple]:
    """읽기 전용 질의의 행만 돌려준다. 식별자는 호출자가 quote_ident 로 감싼다."""
    return _fetch(path, fmt, sql)[1]
