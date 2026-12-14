"""실데이터 평가 하네스 (DEV-3) + 실행 진입점.

시간순 분할 + 누수 감사를 통과한 수치만 성능으로 보고한다. 전체 흐름은
`run()`: 데이터 루트 확인 → Manifest 로딩(DEV-2) → 검증 → 분할 → 누수 감사
→ 7개 모델 학습·평가 → 보고서. 누수 의심이 있으면 테스트셋을 열지 않고
LEAKAGE_SUSPECTED로 종료한다. 검증 규칙은 개발용 기본값이며 Runbook 확정
규칙이 아니다(`rules_source`에 명시).

종료 코드: 0 합격, 3 합격선 미달/누수 의심, 75 입력·Manifest 검증 실패.
"""

import argparse
import contextlib
import io
import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor, VotingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_absolute_percentage_error, r2_score
from sklearn.tree import DecisionTreeRegressor

from data_locator import resolve_data_root
from exceptions import DataValidationError
from leakage_audit import (CORR_THRESHOLD, DROP_R2_THRESHOLD, GROUP_OVERLAP_THRESHOLD, SPLIT_GAP_THRESHOLD,
                           audit_correlations, audit_feature_dependence, audit_group_overlap, audit_split_gap)
from prediction_metrics import relative_errors_pct
from real_data_contract import (development_rules, enforce, load_manifest, numeric_series, to_model_frame,
                                validate_transactions)
from temporal_split import temporal_split

R2_TARGET = 0.84
MAPE_TARGET = 0.105


def evaluate_model(model: Any, X_test: pd.DataFrame, y_test: pd.Series) -> dict[str, float]:
    """테스트셋 기준 R²/MAPE/MAE와 괴리율(%)을 계산한다."""
    pred = model.predict(X_test)
    error = relative_errors_pct(y_test, pred)
    return {
        "r2": float(r2_score(y_test, pred)),
        "mape": float(mean_absolute_percentage_error(y_test, pred)),
        "mae": float(mean_absolute_error(y_test, pred)),
        "discrepancy": float(error.mean()),
        "median_discrepancy": float(np.median(error)),
    }


def gate(metrics: dict[str, float]) -> list[str]:
    """`CLAUDE.md` 합격선(R²>0.84, MAPE<10.5%) 미달 사유 목록. 비어 있으면 합격.

    NaN/누락 지표는 미달로 처리한다(비교가 항상 False라 통과해 버리는 것을 방지).
    """
    reasons = []
    r2 = metrics.get("r2", float("nan"))
    if not r2 > R2_TARGET:
        reasons.append(f"R² {r2:.4f} <= {R2_TARGET}")
    mape = metrics.get("mape", float("nan"))
    if not mape < MAPE_TARGET:
        reasons.append(f"MAPE {mape:.4f} >= {MAPE_TARGET}")
    return reasons


def model_registry() -> dict[str, Any]:
    from lightgbm import LGBMRegressor
    from xgboost import XGBRegressor

    models = {
        "linear": LinearRegression(),
        "decision_tree": DecisionTreeRegressor(max_depth=10, random_state=42),
        "random_forest": RandomForestRegressor(n_estimators=100, max_depth=15, n_jobs=1, random_state=42),
        "gradient_boosting": GradientBoostingRegressor(random_state=42),
        "xgboost": XGBRegressor(n_estimators=100, n_jobs=1, random_state=42),
        "lightgbm": LGBMRegressor(n_estimators=100, n_jobs=1, random_state=42, verbosity=-1),
    }
    models["voting"] = VotingRegressor([(name, clone(model)) for name, model in models.items()], n_jobs=1)
    return models


def _partition(frame: pd.DataFrame, time_col: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    train, val, test = temporal_split(frame, time_col)
    if min(len(train), len(val), len(test)) < 2:
        raise DataValidationError("Every split needs at least two rows")
    if train[time_col].max() >= val[time_col].min() or val[time_col].max() >= test[time_col].min():
        raise DataValidationError("Temporal split crosses equal timestamps; choose reviewed date boundaries")
    return train, val, test


def _feature_frames(parts: Sequence[pd.DataFrame], features: Sequence[str]) -> list[pd.DataFrame]:
    numeric = [part[list(features)].apply(numeric_series) for part in parts]
    if any(np.isinf(part.to_numpy(dtype=float, na_value=np.nan)).any() for part in numeric):
        raise DataValidationError("Infinite feature values")
    if numeric[0].isna().all().any():
        raise DataValidationError("Training feature has no finite observations")
    imputer = SimpleImputer(strategy="median").fit(numeric[0])
    return [pd.DataFrame(imputer.transform(part), columns=features, index=part.index) for part in numeric]


AUDIT_DEFAULTS = {"correlation": CORR_THRESHOLD, "dependence": DROP_R2_THRESHOLD,
                  "split_gap": SPLIT_GAP_THRESHOLD, "group_overlap": GROUP_OVERLAP_THRESHOLD}


def resolve_audit_thresholds(overrides: dict[str, float] | None) -> tuple[dict[str, float], list[str]]:
    overrides = overrides or {}
    unknown = set(overrides) - set(AUDIT_DEFAULTS)
    if unknown:
        raise DataValidationError(f"Unknown audit thresholds {sorted(unknown)}; use {sorted(AUDIT_DEFAULTS)}")
    if any(not math.isfinite(value) or value < 0 for value in overrides.values()):
        raise DataValidationError("Audit thresholds must be finite and non-negative")
    effective = {**AUDIT_DEFAULTS, **overrides}
    return effective, sorted(name for name, value in effective.items() if value != AUDIT_DEFAULTS[name])


def _leakage(parts: Sequence[pd.DataFrame], features: Sequence[str], target: str,
             time_col: str, keys: Sequence[str], limits: dict[str, float]) -> list[dict]:
    train, val, test = parts
    development = pd.concat([train, val], ignore_index=True)
    X = development[list(features)].apply(numeric_series)
    if X.isna().any().any():
        raise DataValidationError("Leakage audits require complete development features")
    if len(X.columns) < 2 or len(X) < 10:
        raise DataValidationError("Leakage audits need two features and ten development rows")
    with contextlib.redirect_stdout(io.StringIO()):
        flags = audit_correlations(development[[*features, target]], target, limits["correlation"])
        flags += audit_feature_dependence(X, development[target], limits["dependence"])
        flags += audit_split_gap(development, X, development[target], time_col, limits["split_gap"])
        for later, label in ((val, "train_val"), (test, "train_test")):
            flags += [{**flag, "split": label}
                      for flag in audit_group_overlap(train, later, list(keys), limits["group_overlap"])]
    return flags


def _check_columns(frame: pd.DataFrame, target: str, time_col: str,
                   key_cols: Sequence[str], features: Sequence[str]) -> None:
    excluded = {target, time_col, *key_cols}
    if not features or excluded.intersection(features) or len(set(features)) != len(features):
        raise DataValidationError("Features must be explicit, unique and exclude target, time and group keys")
    missing = {target, time_col, *key_cols, *features} - set(frame.columns)
    if missing:
        raise DataValidationError(f"Missing columns: {sorted(missing)}")


def _score_models(parts: Sequence[pd.DataFrame], features: Sequence[str], target: str,
                  models: dict[str, Any]) -> dict[str, Any]:
    X_train, X_val, X_test = _feature_frames(parts, features)
    scores = {}
    for name, model in models.items():
        fitted = clone(model).fit(X_train, parts[0][target])
        scores[name] = {"validation": evaluate_model(fitted, X_val, parts[1][target]),
                        "test": evaluate_model(fitted, X_test, parts[2][target])}
        scores[name]["gate_reasons"] = gate(scores[name]["test"])
    return scores


def evaluate_frame(frame: pd.DataFrame, target: str, time_col: str, key_cols: Sequence[str],
                   features: Sequence[str], models: dict[str, Any] | None = None,
                   audit_thresholds: dict[str, float] | None = None) -> dict[str, Any]:
    _check_columns(frame, target, time_col, key_cols, features)
    limits, overridden = resolve_audit_thresholds(audit_thresholds)
    frame = frame.copy().reset_index(drop=True)
    frame[target] = numeric_series(frame[target])
    frame[time_col] = pd.to_datetime(frame[time_col], errors="coerce", utc=True)
    validation = validate_transactions(frame, development_rules(target, time_col, key_cols))
    enforce(validation)
    frame = frame.drop(index=list(validation.invalid_positions)).reset_index(drop=True)
    parts = _partition(frame, time_col)
    flags = _leakage(parts, features, target, time_col, key_cols, limits)
    report = {"data": {"rows": len(frame), "date_range": [str(frame[time_col].min()), str(frame[time_col].max())]},
              "validation": asdict(validation), "rules_source": "DEVELOPMENT_DEFAULTS_NOT_RUNBOOK",
              "leakage": {"flags": flags, "thresholds": limits, "overridden": overridden},
              "models": {}, "operational_validation": False}
    if flags:
        report["gate"] = {"passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False,
                          "provisional": bool(overridden)}
        return report
    scores = _score_models(parts, features, target, model_registry() if models is None else models)
    report["models"] = scores
    report["gate"] = {"passed": bool(scores) and all(not value["gate_reasons"] for value in scores.values()),
                      "reasons": [name for name, value in scores.items() if value["gate_reasons"]],
                      "test_opened": True, "provisional": bool(overridden)}
    return report


def run(data_root: str | Path, target: str, time_col: str, key_cols: Sequence[str], *,
        manifest: Path, table: str, features: Sequence[str],
        audit_thresholds: dict[str, float] | None = None) -> dict[str, Any]:
    root = resolve_data_root(str(data_root)).root.resolve()
    specs = [spec for spec in load_manifest(manifest) if spec.name == table]
    if len(specs) != 1 or not specs[0].path.resolve().is_relative_to(root):
        raise DataValidationError("Requested table must exist in the manifest and remain under the data root")
    return evaluate_frame(to_model_frame(specs[0]), target, time_col, key_cols, features,
                          audit_thresholds=audit_thresholds)


def parse_threshold_args(items: Sequence[str]) -> dict[str, float]:
    parsed: dict[str, float] = {}
    for item in items:
        name, separator, value = item.partition("=")
        try:
            parsed[name] = float(value)
        except ValueError:
            parsed = {}
        if not name or not separator or not parsed:
            raise DataValidationError(f"--audit-threshold expects NAME=VALUE, got {item!r}")
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--table", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--time-col", required=True)
    parser.add_argument("--key-cols", nargs="+", required=True)
    parser.add_argument("--features", nargs="+", required=True)
    parser.add_argument("--audit-threshold", nargs="*", default=[], metavar="NAME=VALUE",
                        help=f"진단용 감사 임계값 재지정({', '.join(AUDIT_DEFAULTS)}). 사용하면 결과는 provisional로 표시된다")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = run(args.data_root, args.target, args.time_col, args.key_cols,
                     manifest=args.manifest, table=args.table, features=args.features,
                     audit_thresholds=parse_threshold_args(args.audit_threshold))
    except DataValidationError as exc:
        print(str(exc))
        return 75
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return 0 if report["gate"]["passed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
