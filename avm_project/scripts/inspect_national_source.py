"""NP2: 전국 거래 원천의 스키마·품질을 집계로만 점검한다 (모델·점수 없음).

계약일이 --dev-end 이후인 행은 날짜와 건수만 센다. 그 구간의 가격·면적 등 값은 어떤 통계에도 쓰지 않는다.
개별 거래, 주소, PNU 는 출력하지 않는다. 종료 코드: 0 점검 통과, 3 중단 조건 해당, 75 입력/출력 오류.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

from build_national_features import NOT_CANCELED, select_spec
from exceptions import DataValidationError
from real_data_contract import to_model_frame

EXIT_OK, EXIT_BLOCKED, EXIT_INPUT = 0, 3, 75
MIN_PNU_SHARE = 0.90
MIN_TEST_ROWS = 50_000
# 평가기는 학습·검증 구간 각각에서 키 결측 5% 초과를 거부한다(70:15 분할).
MAX_BLANK_PNU_SHARE = 0.05
TRAIN_FRACTION = 70 / 85
# 실제 해제 비율보다 훨씬 크면 '취소 아님' 자리표시자를 취소로 읽고 있을 가능성이 높다.
MAX_CANCELED_SHARE = 0.10
NEAR_DUPLICATE_DAYS = 60
QUANTILES = (0.01, 0.5, 0.99)


def split_by_date(frame: pd.DataFrame, dev_end: str) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """(개발 구간, 이후 구간 날짜만, 날짜 무효 행 수). 이후 구간에서는 날짜 열만 남긴다."""
    stamps = frame["trade_date"]
    valid = stamps.notna()
    early = valid & (stamps.dt.normalize() <= pd.Timestamp(dev_end, tz="UTC"))
    later = frame.loc[valid & ~early, ["trade_date"]]
    return frame[early].reset_index(drop=True), later, int((~valid).sum())


def later_summary(later: pd.DataFrame) -> dict[str, object]:
    months = later["trade_date"].dt.strftime("%Y-%m").value_counts().sort_index()
    last = later["trade_date"].max()
    return {"rows": len(later), "last_trade_date": None if later.empty else str(last.date()),
            "rows_by_month": {key: int(value) for key, value in months.items()}}


def quantile_row(series: pd.Series) -> dict[str, float | None]:
    values = series.dropna()
    if values.empty:
        return {"min": None, "q01": None, "median": None, "q99": None, "max": None}
    low, mid, high = (float(values.quantile(q)) for q in QUANTILES)
    return {"min": float(values.min()), "q01": low, "median": mid, "q99": high, "max": float(values.max())}


def value_ranges(dev: pd.DataFrame) -> dict[str, object]:
    ranges = {name: quantile_row(dev[name]) for name in ("price", "area", "floor", "build_year") if name in dev}
    area_bad = ~dev["area"].between(5, 2000) if "area" in dev else pd.Series(False, index=dev.index)
    return {"quantiles": ranges, "share_area_outside_5_2000": float(area_bad.mean()) if len(dev) else 0.0,
            "null_rate": {name: float(dev[name].isna().mean()) for name in dev.columns} if len(dev) else {}}


def cancel_summary(dev: pd.DataFrame) -> dict[str, object]:
    if "canceled" not in dev.columns:
        return {"column": "없음"}
    text = dev["canceled"].astype("string").str.strip().str.lower()
    counted = text.notna() & ~text.isin(NOT_CANCELED)
    top = text.fillna("<결측>").value_counts().head(10)
    return {"column": "canceled", "share_counted_as_canceled": float(counted.mean()) if len(dev) else 0.0,
            "top_values": {str(key): int(value) for key, value in top.items()}}


def pnu_summary(dev: pd.DataFrame) -> dict[str, object]:
    pnu = dev["complex_id"].astype("string").str.strip()
    valid = pnu.str.fullmatch(r"\d{19}").fillna(False).astype(bool)
    lengths = pnu.str.len().value_counts().head(8)
    good = pnu[valid]
    sgg_rows = good.str[:5].value_counts()
    trades_per_parcel = good.value_counts()
    agree = pd.to_numeric(good.str[:2]) == pd.to_numeric(dev.loc[valid, "sido_code"], errors="coerce")
    return {"share_19_digits": float(valid.mean()) if len(dev) else 0.0,
            "share_missing_or_blank": float((pnu.isna() | pnu.eq("")).mean()) if len(dev) else 0.0,
            "length_counts": {str(key): int(value) for key, value in lengths.items()},
            "sgg_count": int(len(sgg_rows)),
            "sgg_rows": {"min": int(sgg_rows.min()), "median": float(sgg_rows.median()), "max": int(sgg_rows.max())}
            if len(sgg_rows) else {},
            "dong_count": int(good.str[:10].nunique()), "parcel_count": int(len(trades_per_parcel)),
            "trades_per_parcel_quantiles": {f"q{int(q * 100):02d}": float(trades_per_parcel.quantile(q))
                                            for q in (0.5, 0.9, 0.99)} if len(trades_per_parcel) else {},
            "share_sido_matches_pnu_prefix": float(agree.mean()) if valid.any() else None}


def blank_pnu_share_by_split(dev: pd.DataFrame) -> float:
    """시간순 학습·검증 구간 중 PNU 결측 비율이 큰 쪽."""
    if dev.empty:
        return 0.0
    ordered = dev.sort_values("trade_date", kind="stable")["complex_id"].astype("string").str.strip()
    blank = (ordered.isna() | ordered.eq("")).astype(bool)
    cut = int(len(blank) * TRAIN_FRACTION)
    return max(float(part.mean()) for part in (blank.iloc[:cut], blank.iloc[cut:]) if len(part))


def duplicate_summary(dev: pd.DataFrame) -> dict[str, object]:
    """같은 (필지, 면적, 층, 가격) 묶음에서 계약일 간격으로 정확·근접 중복을 센다. 개발 구간만 본다."""
    keys = ["complex_id", "area", "floor", "price"]
    group = dev.groupby(keys, sort=False)["trade_date"]
    size = group.transform("size")
    span = (group.transform("max") - group.transform("min")).dt.days
    repeated = size > 1
    exact = repeated & (span == 0)
    near = repeated & (span > 0) & (span <= NEAR_DUPLICATE_DAYS)
    return {"rows_in_repeated_groups": int(repeated.sum()), "rows_exact_same_date": int(exact.sum()),
            "rows_near_dates_within_days": {"days": NEAR_DUPLICATE_DAYS, "rows": int(near.sum())},
            "share_rows_exact_same_date": float(exact.mean()) if len(dev) else 0.0}


def cancel_blockers(cancel: dict[str, object], allow_no_column: bool) -> list[str]:
    if cancel["column"] == "없음":
        return [] if allow_no_column else ["CANCEL_COLUMN_NOT_MAPPED"]
    if cancel["share_counted_as_canceled"] > MAX_CANCELED_SHARE:
        return [f"CANCELED_SHARE_ABOVE_{MAX_CANCELED_SHARE:.0%}"]
    return []


def blockers(report: dict[str, object], allow_no_cancel_column: bool = False) -> list[str]:
    reasons = cancel_blockers(report["cancel"], allow_no_cancel_column)
    if report["pnu"]["max_blank_share_by_split"] > MAX_BLANK_PNU_SHARE:
        reasons.append(f"PNU_BLANK_ABOVE_{MAX_BLANK_PNU_SHARE:.0%}")
    if report["pnu"]["share_19_digits"] < MIN_PNU_SHARE:
        reasons.append(f"PNU_19_DIGITS_BELOW_{MIN_PNU_SHARE:.0%}")
    if report["later_period"]["rows"] < MIN_TEST_ROWS:
        reasons.append(f"TEST_PERIOD_ROWS_BELOW_{MIN_TEST_ROWS}")
    if report["development"]["rows"] == 0:
        reasons.append("NO_DEVELOPMENT_ROWS")
    return reasons


def inspect_frame(frame: pd.DataFrame, dev_end: str, allow_no_cancel_column: bool = False) -> dict[str, object]:
    dev, later, bad_dates = split_by_date(frame, dev_end)
    monthly = dev["trade_date"].dt.strftime("%Y-%m").value_counts().sort_index()
    report = {"dev_end": dev_end, "source_rows": len(frame), "invalid_date_rows": bad_dates,
              "development": {"rows": len(dev), "rows_by_month": {k: int(v) for k, v in monthly.items()}},
              "later_period": later_summary(later), "values": value_ranges(dev), "cancel": cancel_summary(dev),
              "pnu": {**pnu_summary(dev), "max_blank_share_by_split": blank_pnu_share_by_split(dev)},
              "duplicates": duplicate_summary(dev)}
    report["blockers"] = blockers(report, allow_no_cancel_column)
    report["verdict"] = "NP2_OK" if not report["blockers"] else f"BLOCKED({','.join(report['blockers'])})"
    return report


def write_report(path: Path, report: dict[str, object]) -> None:
    if path.exists():
        raise FileExistsError(f"이미 있는 보고서는 덮어쓰지 않습니다: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--table", required=True)
    parser.add_argument("--dev-end", default="2026-01-19", help="이 날짜(포함)까지만 값을 집계")
    parser.add_argument("--out", type=Path, required=True, help="새 JSON 보고서 경로(기존 파일은 거부)")
    parser.add_argument("--allow-no-cancel-column", action="store_true",
                        help="원천에 취소 컬럼이 실제로 없음을 확인한 경우에만")
    args = parser.parse_args(argv)
    try:
        report = inspect_frame(to_model_frame(select_spec(args.manifest, args.table)), args.dev_end,
                               args.allow_no_cancel_column)
        write_report(args.out, report)
    except (OSError, DataValidationError, KeyError, ValueError) as error:
        print(f"입력/출력 오류: {error}")
        return EXIT_INPUT
    print(f"{report['verdict']} 개발 {report['development']['rows']:,}행, 이후 구간 {report['later_period']['rows']:,}행 "
          f"(날짜만), PNU 19자리 {report['pnu']['share_19_digits']:.1%}")
    return EXIT_OK if not report["blockers"] else EXIT_BLOCKED


if __name__ == "__main__":
    sys.exit(main())
