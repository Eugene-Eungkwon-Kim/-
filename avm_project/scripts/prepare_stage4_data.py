"""4단계 평가 전 준비: 새 기간이 확정됐는지 확인하고 데이터셋을 만든 뒤 평가 명령을 출력한다.

수집은 하지 않는다. 먼저 collect_stage1_rtms.py 로 --start-month(202201) 부터 --end-month 까지 받아 둔다.

사용 예:
    python scripts/prepare_stage4_data.py --data-root <...>/loan4u_avm_data

종료 코드: 0 평가 가능, 3 아직 불가(미확정 월, 표본 부족, 구조 오류), 75 인자/파일 오류.
"""

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

import build_stage2_features
import build_stage3_features
from build_stage2_features import EXIT_INPUT, EXIT_OK, EXIT_SCHEMA
from collect_stage1_rtms import is_settled, months

NON_FEATURES = ("price", "trade_date", "complex_id")
# 사전등록(docs/stage4/PREREGISTRATION.md) 값. 빠지면 1회뿐인 개발 실행이 감사 차단으로 소진된다.
AUDIT_OVERRIDE = "group_overlap=1.00"


def unsettled_months(raw: Path, sgg: str, start: str, end: str) -> list[str]:
    """신고 기한이 지난 뒤에 받은 파일이 없는 달."""
    return [f"{year}{month:02d}" for year, month in months(start, end)
            if not is_settled(raw / f"{sgg}_{year}{month:02d}.csv", year, month)]


def build_datasets(root: Path) -> int:
    for builder in (build_stage2_features, build_stage3_features):
        code = builder.main(["--data-root", str(root)])
        if code != EXIT_OK:
            return code
    return EXIT_OK


def count_test_rows(data: pd.DataFrame, test_start: str, end: str) -> int:
    """날짜만 본다. 시험 구간의 가격은 읽어도 집계하지 않는다."""
    stamps = pd.to_datetime(data["trade_date"])
    last = pd.Period(f"{end[:4]}-{end[4:]}", freq="M").end_time
    return int(((stamps >= pd.Timestamp(test_start)) & (stamps <= last)).sum())


def eval_command(root: Path, features: Sequence[str], test_start: str) -> str:
    folder = root / "rtms_stage3"
    home = Path.home()
    return (f"python avm_project/scripts/real_data_eval.py --data-root {root} --manifest {folder / 'manifest.json'} "
            f"--table trades --target price --time-col trade_date --key-cols complex_id "
            f"--features {' '.join(features)} --phase development --log-target --test-start {test_start} --audit-threshold {AUDIT_OVERRIDE} "
            f"--study-dir {home / 'avm_work' / 'stage4-study'} "
            f"--ledger {home / 'avm_custody' / 'stage4-ledger.jsonl'} --out {home / 'avm_work' / 'eval_s4_run1.json'}")


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--sgg", default="11680")
    parser.add_argument("--start-month", default="202201")
    parser.add_argument("--test-start", default="2026-11-01")
    parser.add_argument("--end-month", default="202704")
    parser.add_argument("--min-test-rows", type=int, default=1000)
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    root = args.data_root.resolve()
    test_month = args.test_start[:7].replace("-", "")
    if not args.start_month <= test_month <= args.end_month:
        print("--test-start 의 달은 --start-month 와 --end-month 사이여야 합니다")
        return EXIT_INPUT
    try:
        # 학습·검증 구간의 빠진 달도 막는다. 수집기는 일시 오류로 건너뛴 달이 있어도 지나칠 수 있다.
        missing = unsettled_months(root / "rtms_stage1" / "raw", args.sgg, args.start_month, args.end_month)
    except ValueError as error:
        print(error)
        return EXIT_INPUT
    if missing:
        print(f"아직 평가 불가: 확정되지 않은 달 {', '.join(missing)}")
        return EXIT_SCHEMA
    code = build_datasets(root)
    if code != EXIT_OK:
        return code
    data = pd.read_csv(root / "rtms_stage3" / "trades.csv", dtype={"complex_id": str})
    rows = count_test_rows(data, args.test_start, args.end_month)
    if rows < args.min_test_rows:
        print(f"아직 평가 불가: 시험 구간 {rows:,}건 < {args.min_test_rows:,}건")
        return EXIT_SCHEMA
    features = [name for name in data.columns if name not in NON_FEATURES]
    print(f"시험 구간 {rows:,}건. 평가 명령:\n{eval_command(root, features, args.test_start)}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
