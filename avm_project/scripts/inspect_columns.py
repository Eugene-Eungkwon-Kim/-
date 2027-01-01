"""실데이터 CSV·DuckDB·SQLite 컬럼 점검 도우미.

Manifest를 쓰기 전에 원본 CSV의 컬럼별 추정 형식, 결측률, 고유값 수,
값 범위, 샘플, 주의 플래그를 한 번에 출력한다. 매핑은 추측하지 않으며
Manifest도 쓰지 않는다 — 출력만 보고 사람이 매핑한다.

종료 코드: 0 정상, 75 입력 오류(파일 없음, 디코딩 불가, 빈 파일).
"""

from __future__ import annotations

import argparse
import json
import re
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

import pandas as pd

from console import tolerate_console_encoding
from exceptions import DataValidationError
from table_sources import TableInfo, detect_format, list_tables, read_columns, table_columns

ENCODINGS = ("utf-8-sig", "cp949")
TYPE_THRESHOLD = 0.9
SAMPLE_COUNT = 3
SAMPLE_WIDTH = 30
LEADING_ZERO = r"^0\d+$"
DATE_8_DIGITS = r"^(19|20)\d{6}$"


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    inferred_type: str
    null_rate: float
    unique: int
    parse_ratio: float
    value_range: list[str]
    flags: list[str]
    samples: list[str]


def read_table(path: Path, encoding: str, max_rows: int) -> tuple[pd.DataFrame, str, bool]:
    candidates = ENCODINGS if encoding == "auto" else (encoding,)
    for name in candidates:
        try:
            frame = pd.read_csv(path, dtype="string", encoding=name, nrows=max_rows + 1)
        except UnicodeDecodeError:
            continue
        except (FileNotFoundError, pd.errors.EmptyDataError, pd.errors.ParserError, LookupError) as exc:
            raise DataValidationError(f"CSV를 읽을 수 없습니다: {exc}") from exc
        return frame.head(max_rows), name, len(frame) > max_rows
    raise DataValidationError(f"인코딩 {list(candidates)} 로 디코딩할 수 없습니다: {path}")


def _present(series: pd.Series) -> pd.Series:
    text = series.astype("string").str.strip()
    return text[text.fillna("") != ""]


def _ratio(parsed: pd.Series) -> float:
    return float(parsed.notna().mean())


def _numeric_profile(values: pd.Series, numbers: pd.Series, flags: list[str]) -> list[str]:
    if values.str.match(LEADING_ZERO).any():
        flags.append("leading_zeros")
        return []
    if values.str.match(DATE_8_DIGITS).mean() >= TYPE_THRESHOLD:
        flags.append("date_like_yyyymmdd")
    valid = numbers.dropna()
    return [f"{valid.min():g}", f"{valid.median():g}", f"{valid.max():g}"]


def _datetime_ratio(values: pd.Series) -> tuple[float, pd.Series]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        parsed = pd.to_datetime(values, errors="coerce")
    return _ratio(parsed), parsed


def _infer(values: pd.Series) -> tuple[str, float, list[str], list[str]]:
    if values.empty:
        return "empty", 0.0, ["all_blank"], []
    flags: list[str] = []
    raw = _ratio(pd.to_numeric(values, errors="coerce"))
    stripped = values.str.replace(",", "", regex=False)
    comma = _ratio(pd.to_numeric(stripped, errors="coerce"))
    if raw >= TYPE_THRESHOLD:
        return "numeric", raw, flags, _numeric_profile(values, pd.to_numeric(values, errors="coerce"), flags)
    if comma >= TYPE_THRESHOLD and values.str.contains(",", regex=False).any():
        flags.append("thousands_commas")
        return "numeric", comma, flags, _numeric_profile(stripped, pd.to_numeric(stripped, errors="coerce"), flags)
    date_ratio, parsed = _datetime_ratio(values)
    if date_ratio >= TYPE_THRESHOLD:
        return "datetime", date_ratio, flags, [str(parsed.min().date()), str(parsed.max().date())]
    if 0.1 < raw < TYPE_THRESHOLD:
        flags.append("mixed_numeric")
    return "string", max(raw, date_ratio), flags, []


def _samples(values: pd.Series, show: bool) -> list[str]:
    if not show:
        return []
    return [value[:SAMPLE_WIDTH] for value in values.drop_duplicates().head(SAMPLE_COUNT)]


def profile_column(name: str, series: pd.Series, show_samples: bool = True) -> ColumnProfile:
    values = _present(series)
    inferred, ratio, flags, value_range = _infer(values)
    if values.nunique() == 1 and len(values) > 1:
        flags.append("constant")
    return ColumnProfile(
        name=name, inferred_type=inferred, null_rate=float(1 - len(values) / len(series)) if len(series) else 1.0,
        unique=int(values.nunique()), parse_ratio=round(ratio, 4), value_range=value_range,
        flags=flags, samples=_samples(values, show_samples),
    )


def profile_frame(frame: pd.DataFrame, show_samples: bool = True) -> list[ColumnProfile]:
    return [profile_column(str(name), frame[name], show_samples) for name in frame.columns]


def render_text(profiles: Sequence[ColumnProfile], path: Path, encoding: str, rows: int, truncated: bool) -> str:
    lines = [f"파일: {path}", f"인코딩/형식: {encoding}",
             f"읽은 행: {rows}" + (" (--max-rows 초과분은 읽지 않음)" if truncated else ""),
             f"컬럼 수: {len(profiles)}", ""]
    for index, item in enumerate(profiles, 1):
        kind = item.inferred_type if item.inferred_type in ("string", "empty") else f"{item.inferred_type}({item.parse_ratio:.0%})"
        parts = [f"[{index}] {item.name}", f"type={kind}", f"null={item.null_rate:.1%}", f"unique={item.unique}"]
        if item.value_range:
            parts.append("range=" + " ~ ".join(item.value_range))
        if item.flags:
            parts.append("flags=" + ",".join(item.flags))
        if item.samples:
            parts.append("samples=" + json.dumps(item.samples, ensure_ascii=False))
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def read_database_table(path: Path, fmt: str, table: str, max_rows: int) -> tuple[pd.DataFrame, str, bool]:
    frame = read_columns(path, fmt, table, None, max_rows + 1)
    return frame.head(max_rows), fmt, len(frame) > max_rows


def render_tables(tables: Sequence[TableInfo], path: Path, fmt: str) -> str:
    lines = [f"파일: {path}", f"형식: {fmt}", f"테이블 수: {len(tables)}",
             "점검할 테이블을 --table 로 지정하세요.", ""]
    for index, item in enumerate(tables, 1):
        rows = "?" if item.rows is None else f"{item.rows:,}"
        lines.append(f"[{index}] {item.name} | rows={rows} | columns={len(item.columns)} | "
                     + ", ".join(item.columns[:12]) + (" ..." if len(item.columns) > 12 else ""))
    return "\n".join(lines)


def inspect_file(path: Path, encoding: str = "auto", max_rows: int = 100_000,
                 show_samples: bool = True, table: str | None = None) -> tuple[list[ColumnProfile], str, int, bool]:
    fmt = detect_format(path)
    if fmt and not table:
        raise DataValidationError(f"{fmt} 파일입니다. --table 로 테이블을 지정하세요")
    frame, used, truncated = (read_database_table(path, fmt, table, max_rows) if fmt and table
                              else read_table(path, encoding, max_rows))
    if frame.empty:
        raise DataValidationError("CSV에 데이터 행이 없습니다")
    return profile_frame(frame, show_samples), used, len(frame), truncated


def main() -> int:
    tolerate_console_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="CSV 또는 DuckDB/SQLite 파일")
    parser.add_argument("--table", help="DB 파일일 때 점검할 테이블 (없으면 테이블 목록을 출력)")
    parser.add_argument("--encoding", default="auto", help="auto(utf-8-sig→cp949) 또는 코덱 이름")
    parser.add_argument("--max-rows", type=int, default=100_000)
    parser.add_argument("--no-samples", action="store_true", help="샘플 값을 출력하지 않음")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--names-only", action="store_true", help="DB 테이블의 컬럼 이름만 출력(행을 읽지 않음)")
    args = parser.parse_args()
    try:
        fmt = detect_format(args.path)
        if fmt and not args.table:
            print(render_tables(list_tables(args.path, fmt), args.path, fmt))
            return 0
        if fmt and args.names_only:
            print("\n".join(table_columns(args.path, fmt, args.table)))
            return 0
        if args.names_only:
            raise DataValidationError("--names-only 는 DB 파일에만 씁니다")
        profiles, used, rows, truncated = inspect_file(args.path, args.encoding, args.max_rows,
                                                       not args.no_samples, args.table)
    except DataValidationError as exc:
        print(str(exc))
        return 75
    print(render_text(profiles, args.path, used, rows, truncated))
    if args.json_out:
        payload = {"encoding": used, "rows": rows, "truncated": truncated,
                   "columns": [asdict(item) for item in profiles]}
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
