"""DuckDB·SQLite 거래 테이블의 해제 표시와 완전 중복 행을 세는 읽기 전용 점검.

평가기는 해제 거래를 걸러내지 않는다. 지우거나 판정을 바꾸지 않고 건수만 보고한다. 해제의 뜻은
수집기(`rtms_paging.is_cancelled`)와 같다: 여부 'O' 또는 해제일 기재. 원본에 동·호가 없으면 완전
중복 행이 같은 거래인지 다른 세대인지 구분할 수 없으므로 중복은 참고 수치다.

종료 코드: 0 점검 완료, 75 입력 오류.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Optional, Sequence

from console import tolerate_console_encoding
from exceptions import DataValidationError
from table_sources import detect_format, query_rows, quote_ident, table_columns

EXIT_OK, EXIT_INPUT = 0, 75
CANCEL_COLUMN = re.compile(r"해제|cancel|cdeal", re.I)


def _count(path: Path, fmt: str, sql: str) -> int:
    return int(query_rows(path, fmt, sql)[0][0])


def inspect(path: Path, table: str, columns: Optional[Sequence[str]] = None) -> dict:
    fmt = detect_format(path)
    if not fmt:
        raise DataValidationError("DuckDB 또는 SQLite 파일이 아닙니다")
    available = table_columns(path, fmt, table)
    chosen = list(columns or available)
    if set(chosen) - set(available):
        raise DataValidationError(f"없는 컬럼: {sorted(set(chosen) - set(available))}")
    source, cast = quote_ident(table), "VARCHAR" if fmt == "duckdb" else "TEXT"
    cancel = {}
    for name in filter(CANCEL_COLUMN.search, available):
        value = f"UPPER(TRIM(COALESCE(CAST({quote_ident(name)} AS {cast}), '')))"
        cancel[name] = {"filled": _count(path, fmt, f"SELECT COUNT(*) FROM {source} WHERE {value} <> ''"),
                        "flag_O": _count(path, fmt, f"SELECT COUNT(*) FROM {source} WHERE {value} = 'O'")}
    rows = _count(path, fmt, f"SELECT COUNT(*) FROM {source}")
    select = ", ".join(map(quote_ident, chosen))
    distinct = _count(path, fmt, f"SELECT COUNT(*) FROM (SELECT DISTINCT {select} FROM {source}) AS d")
    return {"rows": rows, "cancel_columns": cancel, "extra_identical_rows": rows - distinct}


def render(result: dict) -> str:
    lines = [f"전체 {result['rows']:,}행"]
    for name, counts in result["cancel_columns"].items():
        lines.append(f"해제 관련 컬럼 {name}: 값 있음 {counts['filled']:,}행, 'O' {counts['flag_O']:,}행")
    if not result["cancel_columns"]:
        lines.append("해제 관련 컬럼 없음 — 해제 거래가 이미 빠졌는지는 이 점검으로 알 수 없음")
    lines.append(f"완전히 같은 행의 초과분 {result['extra_identical_rows']:,}행 (같은 거래인지는 판정하지 않음)")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    tolerate_console_encoding()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--table", required=True)
    parser.add_argument("--columns", nargs="+", help="중복을 판단할 컬럼(기본: 전체)")
    args = parser.parse_args(argv)
    try:
        print(render(inspect(args.db, args.table, args.columns)))
    except DataValidationError as error:
        print(error)
        return EXIT_INPUT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
