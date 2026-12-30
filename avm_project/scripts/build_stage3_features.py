"""2단계 데이터셋에 같은 단지의 과거 상대 시세(cx_rel, cx_n)를 더해 3단계 데이터셋을 만든다.

사용 예:
    python scripts/build_stage3_features.py --data-root <...>/loan4u_avm_data

종료 코드: 0 정상, 3 입력 구조 오류, 75 인자/파일 오류.
"""

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

from build_stage2_features import EXIT_INPUT, EXIT_OK, EXIT_SCHEMA, write_dataset

REQUIRED = ("price", "trade_date", "complex_id", "area", "ref_ppa")
# 거래월 m 에는 m-25 ~ m-2 의 거래만 쓴다.
LAG_MONTHS = 2
WINDOW_MONTHS = 24


def _past_stats(group: pd.DataFrame) -> pd.DataFrame:
    """단지 하나의 행마다 과거 창의 상대 시세 중위값과 건수. 이력이 없으면 시장 평균(1.0)."""
    stats: dict[pd.Period, tuple[float, int]] = {}
    for current in group["month"].unique():
        first, last = current - (LAG_MONTHS + WINDOW_MONTHS - 1), current - LAG_MONTHS
        past = group.loc[(group["month"] >= first) & (group["month"] <= last), "ratio"]
        stats[current] = (float(past.median()) if len(past) else 1.0, len(past))
    values = [stats[month] for month in group["month"]]
    return pd.DataFrame(values, columns=["cx_rel", "cx_n"], index=group.index)


def add_complex_features(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [name for name in REQUIRED if name not in frame.columns]
    if missing:
        raise KeyError(f"입력에 없는 컬럼: {', '.join(missing)}")
    work = pd.DataFrame({
        "complex_id": frame["complex_id"],
        "month": pd.to_datetime(frame["trade_date"]).dt.to_period("M"),
        "ratio": frame["price"] / frame["area"] / frame["ref_ppa"],
    })
    parts = [_past_stats(group) for _, group in work.groupby("complex_id", sort=False)]
    return frame.join(pd.concat(parts))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        source = pd.read_csv(args.data_root / "rtms_stage2" / "trades.csv", dtype={"complex_id": str})
        data = add_complex_features(source)
    except OSError as error:
        print(f"입력 파일 오류: {error}")
        return EXIT_INPUT
    except (KeyError, ValueError) as error:
        print(f"입력 구조 오류: {error}")
        return EXIT_SCHEMA
    features = write_dataset(args.data_root / "rtms_stage3", data)
    print(f"행 {len(data):,}, 과거 이력 없는 행 {int((data['cx_n'] == 0).sum()):,}")
    print("features: " + " ".join(features))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
