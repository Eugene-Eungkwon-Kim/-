"""NP3: build_national_features 출력의 집계 점검과 홀드아웃 불변성 점검 (모델·점수 없음).

피처 분포·월별 지수는 계약일 ≤ --dev-end 행만 본다. 불변성 점검은 원천을 메모리에서 복제해 --dev-end 이후 가격에
0.5 를 곱한 뒤 같은 빌더로 다시 만들고, 개발 구간 피처가 한 칸도 달라지지 않는지 비교한다(값은 열람하지 않는다).
종료 코드: 0 통과, 3 불변성 불일치 또는 평가기 사전 점검 실패, 75 입력/출력 오류.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

import pandas as pd

import build_national_features as nb
from exceptions import DataValidationError
from real_data_contract import load_manifest, read_mapped_frame, to_model_frame

EXIT_OK, EXIT_FAILED, EXIT_INPUT = 0, 3, 75
FEATURES = ("area", "floor", "build_year", "sido_code", "age_years", "sgg_code", "idx_sgg", "idx_n_sgg",
            "idx_dong", "idx_n_dong", "ref_value", "cx_rel", "cx_n")
PERTURB_FACTOR = 0.5


def development_rows(out: pd.DataFrame, dev_end: str) -> pd.DataFrame:
    return out[out["trade_date"] <= dev_end].reset_index(drop=True)


def feature_summary(dev: pd.DataFrame) -> dict[str, dict[str, float | None]]:
    summary: dict[str, dict[str, float | None]] = {}
    for name in FEATURES:
        values = pd.to_numeric(dev[name], errors="coerce")
        summary[name] = {"null_rate": float(values.isna().mean()), "min": _number(values.min()),
                         "median": _number(values.median()), "max": _number(values.max())}
    return summary


def _number(value: float) -> float | None:
    return None if pd.isna(value) else float(value)


def monthly_index(dev: pd.DataFrame) -> dict[str, dict[str, float]]:
    month = dev["trade_date"].str[:7]
    grouped = dev.groupby(month)
    return {key: {"rows": float(len(part)), "idx_sgg_median": float(part["idx_sgg"].median())}
            for key, part in grouped}


def share_by_sido(dev: pd.DataFrame) -> dict[str, dict[str, float]]:
    flags = pd.DataFrame({"sido": dev["sido_code"].astype("int64"),
                          "own_sgg_index": dev["idx_n_sgg"] >= nb.MIN_SGG,
                          "own_dong_index": dev["idx_n_dong"] >= nb.MIN_DONG,
                          "no_complex_history": dev["cx_n"] == 0})
    return {str(sido): {"rows": float(len(part)), **{col: float(part[col].mean()) for col in flags.columns[1:]}}
            for sido, part in flags.groupby("sido")}


def split_preview(out: pd.DataFrame, test_start: str) -> dict[str, int]:
    before = out["trade_date"] < test_start
    return {"rows_before_test_start": int(before.sum()), "rows_from_test_start": int((~before).sum())}


def perturbed_copy(frame: pd.DataFrame, dev_end: str) -> pd.DataFrame:
    later = frame["trade_date"].dt.normalize() > pd.Timestamp(dev_end, tz="UTC")
    return frame.assign(price=frame["price"].where(~later, frame["price"] * PERTURB_FACTOR))


def invariance_mismatches(frame: pd.DataFrame, dev_end: str) -> dict[str, int]:
    """개발 구간 행의 피처가 이후 구간 가격 변경에 흔들린 칸 수(0 이어야 한다)."""
    base = development_rows(nb.build_features(frame)[0], dev_end)
    moved = development_rows(nb.build_features(perturbed_copy(frame, dev_end))[0], dev_end)
    if len(base) != len(moved):
        return {"row_count_differs": abs(len(base) - len(moved))}
    columns = [name for name in FEATURES if name in base.columns]
    differing = {name: _differences(base[name], moved[name]) for name in columns}
    return {name: count for name, count in differing.items() if count}


def _differences(left: pd.Series, right: pd.Series) -> int:
    both_missing = left.isna() & right.isna()
    return int(((left != right) & ~both_missing).sum())


def evaluator_preflight(folder: Path, test_start: str) -> dict[str, Any]:
    """claim 없이 평가기의 구조 점검만 실행한다. scikit-learn 이 없으면 건너뛴다."""
    try:
        import real_data_eval as evaluator
    except ImportError as error:
        return {"status": "skipped", "reason": f"평가기 import 실패: {error}"}
    spec = load_manifest(folder / "manifest.json")[0]
    features = [name for name in spec.columns if name not in ("price", "trade_date", "complex_id")]
    request = evaluator._request("price", "trade_date", ["complex_id"], features, None, True, test_start)
    try:
        prepared = evaluator._prepare(read_mapped_frame(spec), request)
    except DataValidationError as error:
        return {"status": "failed", "reason": str(error)}
    return {"status": "ok", "train_rows": len(prepared.train), "validation_rows": len(prepared.val),
            "test_rows_not_opened": len(prepared.raw_test), "boundaries": prepared.boundaries}


def check_output(folder: Path, frame: pd.DataFrame | None, dev_end: str, test_start: str,
                 invariance: bool) -> dict[str, Any]:
    out = pd.read_csv(folder / "trades.csv", dtype={"complex_id": "string"})
    dev = development_rows(out, dev_end)
    report: dict[str, Any] = {"dev_end": dev_end, "output_rows": len(out), "development_rows": len(dev),
                              "features": feature_summary(dev), "monthly_index": monthly_index(dev),
                              "by_sido": share_by_sido(dev), "split_preview": split_preview(out, test_start),
                              "evaluator_preflight": evaluator_preflight(folder, test_start)}
    if invariance and frame is not None:
        report["holdout_invariance_mismatches"] = invariance_mismatches(frame, dev_end)
    report["passed"] = not report.get("holdout_invariance_mismatches") and \
        report["evaluator_preflight"].get("status") != "failed"
    return report


def write_report(path: Path, report: dict[str, Any]) -> None:
    if path.exists():
        raise FileExistsError(f"이미 있는 보고서는 덮어쓰지 않습니다: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-folder", type=Path, required=True, help="build_national_features 산출물 폴더")
    parser.add_argument("--manifest", type=Path, help="원천 매니페스트(불변성 점검에 필요)")
    parser.add_argument("--table", help="원천 테이블 이름(불변성 점검에 필요)")
    parser.add_argument("--dev-end", default="2026-01-19")
    parser.add_argument("--test-start", default="2026-01-20")
    parser.add_argument("--invariance", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.invariance and (args.manifest is None or args.table is None):
            raise DataValidationError("--invariance requires --manifest and --table")
        frame = to_model_frame(nb.select_spec(args.manifest, args.table)) if args.invariance else None
        report = check_output(args.output_folder, frame, args.dev_end, args.test_start, args.invariance)
        write_report(args.out, report)
    except (OSError, DataValidationError, KeyError, ValueError, TypeError) as error:
        print(f"입력/출력 오류: {error}")
        return EXIT_INPUT
    mismatches = report.get("holdout_invariance_mismatches", "미실행")
    print(f"passed={report['passed']} 개발 {report['development_rows']:,}행 불변성 불일치={mismatches} "
          f"평가기 사전 점검={report['evaluator_preflight']['status']}")
    return EXIT_OK if report["passed"] else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
