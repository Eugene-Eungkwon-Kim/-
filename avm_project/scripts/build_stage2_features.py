"""1단계 실거래 CSV 에 법정동 원-핫과 과거 시세 지수를 더해 2단계 평가 데이터셋을 만든다.

사용 예:
    python scripts/build_stage2_features.py --data-root <...>/loan4u_avm_data

종료 코드: 0 정상, 3 입력 구조 오류, 75 인자/파일 오류.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

EXIT_OK, EXIT_SCHEMA, EXIT_INPUT = 0, 3, 75
SOURCE_COLUMNS = ("price", "trade_date", "complex_id", "area", "floor", "build_year")
# 거래월 m 의 지수는 m-4 ~ m-2 만 쓴다. m-1 은 신고 기한(30일) 때문에 거래 시점에 다 알 수 없다.
LAG_MONTHS = 2
WINDOW_MONTHS = 3


def reference_ppa(frame: pd.DataFrame) -> pd.Series:
    """행마다 거래월보다 앞선 창의 ㎡당 중위가. 창이 다 차지 않으면 결측."""
    month = pd.to_datetime(frame["trade_date"]).dt.to_period("M")
    ppa = frame["price"] / frame["area"]
    first = month.min()
    index: dict[pd.Period, float] = {}
    for current in month.unique():
        start = current - (LAG_MONTHS + WINDOW_MONTHS - 1)
        window = ppa[(month >= start) & (month <= current - LAG_MONTHS)]
        index[current] = window.median() if start >= first else float("nan")
    return month.map(index).astype(float)


def dong_dummies(complex_id: pd.Series) -> pd.DataFrame:
    """complex_id 는 '시군구|법정동|단지명'. 열 이름은 지명 대신 순번으로 둔다."""
    parts = complex_id.str.split("|")
    if not (parts.str.len() >= 3).all():
        raise KeyError("complex_id 형식이 '시군구|법정동|단지명' 이 아닙니다")
    dong = parts.str[0] + "|" + parts.str[1]
    names = {value: f"dong_{number:02d}" for number, value in enumerate(sorted(dong.unique()))}
    return pd.DataFrame({name: (dong == value).astype(int) for value, name in names.items()})


def add_features(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [name for name in SOURCE_COLUMNS if name not in frame.columns]
    if missing:
        raise KeyError(f"입력에 없는 컬럼: {', '.join(missing)}")
    ref = reference_ppa(frame)
    out = frame[list(SOURCE_COLUMNS)].assign(ref_ppa=ref, ref_value=ref * frame["area"])
    return pd.concat([out, dong_dummies(frame["complex_id"])], axis=1).dropna(subset=["ref_ppa"])


def write_dataset(folder: Path, data: pd.DataFrame) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    data.to_csv(folder / "trades.csv", index=False, encoding="utf-8")
    columns = list(data.columns)
    numeric = [name for name in columns if name not in ("trade_date", "complex_id")]
    manifest = {"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "trades.csv", "encoding": "utf-8",
        "columns": {name: name for name in columns},
        "dtypes": {"trade_date": "datetime", **{name: "numeric" for name in numeric}},
    }]}
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return [name for name in columns if name not in ("price", "trade_date", "complex_id")]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        source = pd.read_csv(args.data_root / "rtms_stage1" / "trades.csv", dtype={"complex_id": str})
        data = add_features(source)
    except OSError as error:
        print(f"입력 파일 오류: {error}")
        return EXIT_INPUT
    except (KeyError, ValueError) as error:
        print(f"입력 구조 오류: {error}")
        return EXIT_SCHEMA
    features = write_dataset(args.data_root / "rtms_stage2", data)
    print(f"행 {len(source):,} -> {len(data):,} (지수 창 부족으로 제외 {len(source) - len(data):,})")
    print("features: " + " ".join(features))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
