"""1단계 평가에 바로 쓸 수 있는 아파트 실거래 CSV 와 Manifest 를 국토부 API 로 만든다.

DB 적재 경로는 건축년도를 버리고 층을 메모 문자열에만 남기므로 평가 특성을 만들 수 없다. 여기서는
API 레코드를 그대로 CSV 로 남긴다. 시군구·월 단위로 저장해 중단 후 다시 실행하면 이어받는다.

사용 예:
    python scripts/collect_stage1_rtms.py --data-root E:\\loan4u_avm_data --sgg 11680 --start 202201 --end 202511

산출물은 <data-root>/rtms_stage1/ 에만 쓴다. 종료 코드: 0 정상(일시 오류로 건너뛴 단위 포함),
2 인증 또는 키 없음, 3 응답 구조 오류가 있는 단위 있음, 75 인자 오류.
"""

import argparse
import csv
import json
import logging
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.integrations.http_client import AuthFetchError, TransientFetchError
from app.integrations.korea_api import KoreaLandAPI
from console import tolerate_console_encoding
from data_locator import MARKER_DIRNAME

EXIT_OK, EXIT_AUTH, EXIT_SCHEMA, EXIT_INPUT = 0, 2, 3, 75
KEY_ENV_VARS = ("DATAGOVKR_DECODING_KEY", "KOREA_API_KEY", "RTMS_SERVICE_KEY",
                "DATA_GO_KR_SERVICE_KEY", "PUBLIC_DATA_SERVICE_KEY")
FIELDS = ("price", "trade_date", "complex_id", "area", "floor", "build_year")
PAUSE_SECONDS = 0.2
Fetch = Callable[[str, int, int], list]
log = logging.getLogger(__name__)


def months(start: str, end: str) -> list[tuple[int, int]]:
    first, last = (int(start[:4]) * 12 + int(start[4:]) - 1, int(end[:4]) * 12 + int(end[4:]) - 1)
    if len(start) != 6 or len(end) != 6 or not (1 <= int(start[4:]) <= 12 and 1 <= int(end[4:]) <= 12) or last < first:
        raise ValueError("--start/--end 는 YYYYMM 이고 start <= end 여야 합니다")
    return [(value // 12, value % 12 + 1) for value in range(first, last + 1)]


def to_row(record: Any) -> Optional[dict]:
    """평가 특성이 빠진 거래는 None. 누수 감사는 개발 구간의 특성 결측을 허용하지 않는다."""
    if not (record.build_year and record.floor and record.exclusive_area > 0 and record.price_won > 0):
        return None
    return {
        "price": record.price_won, "trade_date": record.contract_date.isoformat(),
        "complex_id": f"{record.sgg_code}|{record.address_dong}|{record.complex_name}",
        "area": record.exclusive_area, "floor": record.floor, "build_year": record.build_year,
    }


def write_csv(path: Path, rows: Iterable[dict], fields: Sequence[str] = FIELDS) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    count = 0
    with partial.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
            count += 1
    os.replace(partial, path)
    return count


def collect_units(fetch: Fetch, sgg_codes: Sequence[str], periods: Sequence[tuple[int, int]],
                  raw: Path, pause: float = PAUSE_SECONDS) -> dict[str, list[str]]:
    """받지 못한 단위만 가져온다. 인증 오류는 다음 호출도 실패하므로 그대로 올린다."""
    failed: dict[str, list[str]] = {"transient": [], "schema": []}
    for sgg in sgg_codes:
        for year, month in periods:
            unit = f"{sgg}_{year}{month:02d}"
            if (raw / f"{unit}.csv").exists():
                continue
            try:
                records = fetch(sgg, year, month)
            except AuthFetchError:
                raise
            except TransientFetchError as error:
                log.warning("건너뜀 %s: %s", unit, error)
                failed["transient"].append(unit)
                continue
            except Exception as error:
                log.error("응답 구조 오류 %s: %s", unit, error)
                failed["schema"].append(unit)
                continue
            rows = [row for row in map(to_row, records) if row]
            write_csv(raw / f"{unit}.csv", rows)
            log.info("%s: %d건 (특성 결측 %d건 제외)", unit, len(rows), len(records) - len(rows))
            time.sleep(pause)
    return failed


def _read_units(raw: Path, sgg_codes: Sequence[str], periods: Sequence[tuple[int, int]]) -> Iterable[dict]:
    for sgg in sgg_codes:
        for year, month in periods:
            path = raw / f"{sgg}_{year}{month:02d}.csv"
            if path.exists():
                with path.open(encoding="utf-8", newline="") as handle:
                    yield from csv.DictReader(handle)


def region_features(sgg_codes: Sequence[str]) -> list[str]:
    """시군구 원-핫. 지역을 모르면 모델이 가격 차이를 설명하지 못한다. 한 곳이면 상수라 넣지 않는다."""
    return [f"sgg_{code}" for code in sgg_codes] if len(sgg_codes) > 1 else []


def _with_region(rows: Iterable[dict], regions: Sequence[str]) -> Iterable[dict]:
    for row in rows:
        code = row["complex_id"].split("|", 1)[0]
        yield {**row, **{name: int(name == f"sgg_{code}") for name in regions}}


def write_dataset(folder: Path, sgg_codes: Sequence[str], periods: Sequence[tuple[int, int]]) -> int:
    regions = region_features(sgg_codes)
    fields = (*FIELDS, *regions)
    rows = _with_region(_read_units(folder / "raw", sgg_codes, periods), regions)
    count = write_csv(folder / "trades.csv", rows, fields)
    manifest = {"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "trades.csv", "encoding": "utf-8",
        "columns": {name: name for name in fields},
        "dtypes": {"price": "numeric", "trade_date": "datetime", "area": "numeric",
                   "floor": "numeric", "build_year": "numeric", **{name: "numeric" for name in regions}},
    }]}
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return count


def next_command(root: Path, sgg_codes: Sequence[str]) -> str:
    folder, home = root / "rtms_stage1", Path.home()
    return (f"python avm_project\\scripts\\real_data_eval.py --data-root {root} --manifest {folder / 'manifest.json'} "
            "--table trades --target price --time-col trade_date --key-cols complex_id "
            f"--features {' '.join(['area', 'floor', 'build_year', *region_features(sgg_codes)])} --phase development --study-dir {home / 'avm_work' / 'stage1-study'} "
            f"--ledger {home / 'avm_custody' / 'stage1-ledger.jsonl'} --out {home / 'avm_work' / 'eval_run1.json'}")


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True, help=f"이름이 {MARKER_DIRNAME} 인 폴더")
    parser.add_argument("--sgg", nargs="+", required=True, help="법정동코드 5자리")
    parser.add_argument("--start", required=True, help="YYYYMM")
    parser.add_argument("--end", required=True, help="YYYYMM (신고가 끝난 지난 달까지 권장)")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None, fetch: Optional[Fetch] = None) -> int:
    tolerate_console_encoding()
    args = parse_args(argv)
    try:
        periods = months(args.start, args.end)
    except ValueError as error:
        print(error)
        return EXIT_INPUT
    root = args.data_root.resolve()
    if root.name != MARKER_DIRNAME or not all(code.isdigit() and len(code) == 5 for code in args.sgg):
        print(f"--data-root 폴더 이름은 {MARKER_DIRNAME}, --sgg 는 5자리 숫자여야 합니다")
        return EXIT_INPUT
    key = next((os.environ[name] for name in KEY_ENV_VARS if os.environ.get(name)), "")
    if not (fetch or key):
        print(f"API 키가 없습니다: {', '.join(KEY_ENV_VARS)} 중 하나를 설정하세요")
        return EXIT_AUTH
    if (periods[-1]) >= (date.today().year, date.today().month):
        print("주의: 이번 달 이후가 포함돼 신고가 덜 된 달이 섞입니다")
    folder = root / "rtms_stage1"
    try:
        failed = collect_units(fetch or KoreaLandAPI(api_key=key).fetch_apt_transactions, args.sgg, periods,
                               folder / "raw")
    except AuthFetchError as error:
        print(f"인증 오류로 중단: {error}")
        return EXIT_AUTH
    count = write_dataset(folder, args.sgg, periods)
    print(f"거래 {count:,}건 -> {folder / 'trades.csv'}")
    for kind, units in failed.items():
        if units:
            print(f"{kind} 오류로 건너뜀 {len(units)}단위: {', '.join(units[:6])} (다시 실행하면 이어받음)")
    if count:
        print("다음 명령:\n" + next_command(root, args.sgg))
    return EXIT_SCHEMA if failed["schema"] else EXIT_OK


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).parent.parent / ".env")
    except ImportError:
        log.info("python-dotenv 가 없어 .env 는 읽지 않습니다(환경변수만 사용)")
    sys.exit(main())
