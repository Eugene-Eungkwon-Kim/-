"""실데이터 평가 하네스 (DEV-3) + 실행 진입점.

시간순 분할 + 누수 감사를 통과한 수치만 성능으로 보고한다. 전체 흐름은
`run()`: 데이터 루트 확인 → Manifest 로딩(DEV-2) → 검증 → 분할 → 누수 감사
→ 개발 검증 또는 승인된 최종 홀드아웃 1회 → 보고서.
기본 경로는 검증셋만 채점한다. 최종 평가는 전용 로컬 저널에서 승인된 설정으로만 실행한다. 검증 규칙은 개발용 기본값이며 Runbook 확정
규칙이 아니다(`rules_source`에 명시).

종료 코드: 0 합격, 3 합격선 미달/누수 의심, 75 입력·Manifest 검증 실패.
"""

import argparse
import contextlib
import io
import json
import math
import re
import sys
import sqlite3
from importlib.metadata import version
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor, VotingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_absolute_percentage_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeRegressor

from data_locator import resolve_data_root
from exceptions import DataValidationError
from leakage_audit import (CORR_THRESHOLD, DROP_R2_THRESHOLD, GROUP_OVERLAP_THRESHOLD, SPLIT_GAP_THRESHOLD,
                           audit_correlations, audit_feature_dependence, audit_group_overlap, audit_split_gap, cv_r2)
from prediction_metrics import relative_errors_pct
from real_data_contract import (TableSpec, development_rules, enforce, load_manifest, numeric_series, read_mapped_frame,
                                validate_transactions)
from holdout_state import Study, file_digest, study_lock
from study_ledger import dataset_id, record, reconcile
from temporal_split import temporal_split

R2_TARGET = 0.84
MAPE_TARGET = 0.105
MAX_INVALID_TIMESTAMP_RATE = 0.05


def evaluate_model(model: Any, X_test: pd.DataFrame, y_test: pd.Series) -> dict[str, float]:
    """지정된 평가 구간의 R²/MAPE/MAE와 괴리율(%)을 계산한다."""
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
        # 원 단위(1e9)와 비율(1) 열이 섞이면 tol 때문에 작은 열의 계수가 버려진다.
        "linear": make_pipeline(StandardScaler(), LinearRegression()),
        "decision_tree": DecisionTreeRegressor(max_depth=10, random_state=42),
        "random_forest": RandomForestRegressor(n_estimators=100, max_depth=15, n_jobs=1, random_state=42),
        "gradient_boosting": GradientBoostingRegressor(random_state=42),
        "xgboost": XGBRegressor(n_estimators=100, n_jobs=1, random_state=42),
        "lightgbm": LGBMRegressor(n_estimators=100, n_jobs=1, random_state=42, verbosity=-1),
    }
    models["voting"] = VotingRegressor([(name, clone(model)) for name, model in models.items()], n_jobs=1)
    return models


def _date_edge(times: pd.Series, cut: int) -> int:
    """같은 시점의 행이 두 구간에 나뉘지 않도록 cut 을 가까운 시점 변경 지점으로 옮긴다."""
    first = int(times.searchsorted(times.iloc[cut], side="left"))
    after = int(times.searchsorted(times.iloc[cut], side="right"))
    return first if cut - first <= after - cut else after


def _split_cuts(ordered: pd.DataFrame, time_col: str, test_start: str | None) -> tuple[int, int]:
    """test_start 가 없으면 70/15/15, 있으면 그 날 이후를 시험 구간으로 두고 앞을 70:15 로 나눈다."""
    times = ordered[time_col]
    if test_start is None:
        train, val, _ = temporal_split(ordered, time_col)
        return _date_edge(times, len(train)), _date_edge(times, len(train) + len(val))
    second = int(times.searchsorted(pd.Timestamp(test_start, tz="UTC"), side="left"))
    if not 0 < second < len(times):
        raise DataValidationError("--test-start must leave rows on both sides")
    return _date_edge(times.iloc[:second], int(second * 70 / 85)), second


def _partition(frame: pd.DataFrame, time_col: str,
               test_start: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ordered = frame.sort_values(time_col).reset_index(drop=True)
    first, second = _split_cuts(ordered, time_col, test_start)
    parts = ordered.iloc[:first], ordered.iloc[first:second], ordered.iloc[second:]
    if min(len(part) for part in parts) < 2:
        raise DataValidationError("Every split needs at least two rows; too many equal timestamps to separate")
    return parts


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


def _development_matrix(train: pd.DataFrame, val: pd.DataFrame, features: Sequence[str]) -> pd.DataFrame:
    X = pd.concat([train, val], ignore_index=True)[list(features)].apply(numeric_series)
    if X.isna().any().any():
        raise DataValidationError("Leakage audits require complete development features")
    if len(X.columns) < 2 or len(X) < 10:
        raise DataValidationError("Leakage audits need two features and ten development rows")
    return X


def _leakage(parts: Sequence[pd.DataFrame], features: Sequence[str], target: str,
             time_col: str, keys: Sequence[str], limits: dict[str, float]) -> list[dict]:
    train, val = parts
    development = pd.concat([train, val], ignore_index=True)
    X = _development_matrix(train, val, features)
    with contextlib.redirect_stdout(io.StringIO()):
        flags = audit_correlations(X.assign(**{target: development[target]}), target, limits["correlation"])
        base = cv_r2(X, development[target])
        flags += audit_feature_dependence(X, development[target], limits["dependence"], base_r2=base)
        flags += audit_split_gap(development, X, development[target], time_col, limits["split_gap"], random_r2=base)
        flags += [{**flag, "split": "train_val"}
                  for flag in audit_group_overlap(train, val, list(keys), limits["group_overlap"])]
    return flags


def _check_columns(frame: pd.DataFrame, target: str, time_col: str,
                   key_cols: Sequence[str], features: Sequence[str]) -> None:
    excluded = {target, time_col, *key_cols}
    if not key_cols or len(set(key_cols)) != len(key_cols):
        raise DataValidationError("Group keys must be explicit and unique")
    if not features or excluded.intersection(features) or len(set(features)) != len(features):
        raise DataValidationError("Features must be explicit, unique and exclude target, time and group keys")
    missing = {target, time_col, *key_cols, *features} - set(frame.columns)
    if missing:
        raise DataValidationError(f"Missing columns: {sorted(missing)}")


def _history_metrics(actual: pd.Series, pred: np.ndarray, seen: np.ndarray) -> dict[str, Any]:
    """학습에 같은 키가 있던 행(seen)과 없던 행(unseen)을 나눈 보조 지표. 합격 판정에는 쓰지 않는다."""
    result: dict[str, Any] = {}
    for name, mask in (("seen", seen), ("unseen", ~seen)):
        result[name] = {"rows": int(mask.sum())}
        if mask.any():
            y, p = actual[mask], pred[mask]
            result[name].update(mape=float(mean_absolute_percentage_error(y, p)),
                                mae=float(mean_absolute_error(y, p)))
    return result


def _seen_keys(train: pd.DataFrame, evaluation: pd.DataFrame, key_cols: Sequence[str]) -> np.ndarray:
    known = set(train[list(key_cols)].itertuples(index=False, name=None))
    return np.array([key in known for key in evaluation[list(key_cols)].itertuples(index=False, name=None)])


def _score_models(train: pd.DataFrame, evaluation: pd.DataFrame, features: Sequence[str],
                  target: str, models: dict[str, Any], *, split: str,
                  log_target: bool = False, key_cols: Sequence[str] = (),
                  subgroups: dict[str, Any] | None = None) -> dict[str, Any]:
    """Exactly one evaluation partition. Fit and impute only on train."""
    X_train, X_eval = _feature_frames((train, evaluation), features)
    scores = {}
    for name, model in models.items():
        estimator = clone(model)
        if log_target:  # 학습만 로그, 지표는 원 단위
            estimator = TransformedTargetRegressor(estimator, func=np.log, inverse_func=np.exp)
        fitted = estimator.fit(X_train, train[target])
        metrics = evaluate_model(fitted, X_eval, evaluation[target])
        if not all(math.isfinite(value) for value in metrics.values()):
            raise DataValidationError("Nonfinite model metric")
        scores[name] = {split: metrics, "gate_reasons": gate(metrics)}
        if subgroups is not None:
            seen = _seen_keys(train, evaluation, key_cols)
            subgroups[name] = _history_metrics(evaluation[target], np.asarray(fitted.predict(X_eval)), seen)
    return scores


def _clean_partition(frame: pd.DataFrame, target: str, time_col: str,
                     key_cols: Sequence[str]) -> tuple[pd.DataFrame, dict]:
    frame = frame.copy().reset_index(drop=True)
    frame[target] = numeric_series(frame[target])
    validation = validate_transactions(frame, development_rules(target, time_col, key_cols))
    enforce(validation)
    cleaned = frame.drop(index=list(validation.invalid_positions)).reset_index(drop=True)
    if len(cleaned) < 2:
        raise DataValidationError("Every split needs at least two valid rows")
    # Aggregate only; never emit record indices.
    return cleaned, {"rows": validation.rows, "invalid_rows": len(validation.invalid_positions),
                     "error_rate": validation.error_rate,
                     "violations": [{k: v for k, v in asdict(item).items() if k != "sample_index"}
                                    for item in validation.violations]}


@dataclass(frozen=True)
class Request:
    target: str
    time_col: str
    key_cols: tuple[str, ...]
    features: tuple[str, ...]
    limits: dict[str, float]
    overridden: list[str]
    log_target: bool = False
    test_start: str | None = None


@dataclass(frozen=True)
class Prepared:
    train: pd.DataFrame
    val: pd.DataFrame
    raw_test: pd.DataFrame
    boundaries: dict[str, str]
    as_of: str
    timestamps: dict[str, Any]
    validation: dict[str, Any]


def _as_of(approved: dict | None) -> str:
    if approved is None:
        return str(pd.Timestamp.now(tz="UTC").date())
    value = approved.get("as_of")
    if not isinstance(value, str):
        raise DataValidationError("Approved development report lacks as_of")
    return value


def _timestamp_filter(frame: pd.DataFrame, time_col: str, as_of: str) -> tuple[pd.DataFrame, dict]:
    """Drop rows by timestamp alone, so price/key filtering can never move split boundaries."""
    stamps = pd.to_datetime(frame[time_col], errors="coerce", utc=True)
    invalid = stamps.isna() | (stamps.dt.normalize() > pd.Timestamp(as_of, tz="UTC"))
    count, rows = int(invalid.sum()), len(frame)
    summary = {"rows": rows, "invalid_rows": count, "error_rate": count / rows if rows else 1.0}
    if rows == 0 or summary["error_rate"] > MAX_INVALID_TIMESTAMP_RATE:
        raise DataValidationError(f"Invalid/future timestamps in {count}/{rows} rows exceed the limit")
    return frame.assign(**{time_col: stamps})[~invalid].reset_index(drop=True), summary


def _prepare(frame: pd.DataFrame, req: Request, approved: dict | None = None) -> Prepared:
    """Every structural check that needs no claim; failures here must not consume an attempt."""
    _check_columns(frame, req.target, req.time_col, req.key_cols, req.features)
    as_of = _as_of(approved)
    kept, stamps = _timestamp_filter(frame, req.time_col, as_of)
    raw_train, raw_val, raw_test = _partition(kept, req.time_col, req.test_start)
    boundaries = {"train_end": str(raw_train[req.time_col].max()),
                  "validation_end": str(raw_val[req.time_col].max())}
    if approved is not None and boundaries != approved.get("boundaries"):
        raise DataValidationError("Frozen split boundaries changed")
    train, train_validation = _clean_partition(raw_train, req.target, req.time_col, req.key_cols)
    val, val_validation = _clean_partition(raw_val, req.target, req.time_col, req.key_cols)
    _development_matrix(train, val, req.features)
    return Prepared(train, val, raw_test, boundaries, as_of, stamps,
                    {"train": train_validation, "validation": val_validation})


def _base_report(prep: Prepared, req: Request, final: bool, flags: list[dict]) -> dict[str, Any]:
    development = pd.concat([prep.train, prep.val], ignore_index=True)
    dates = development[req.time_col]
    return {"phase": "final" if final else "development", "boundaries": prep.boundaries,
            "as_of": prep.as_of, "timestamp_filter": prep.timestamps, "gate_scope": "test" if final else "validation",
            "holdout_accessed": False, "final_claim_consumed": final,
            "data": {"rows": len(development), "date_range": [str(dates.min()), str(dates.max())],
                     "scope": "development"},
            "validation": dict(prep.validation), "rules_source": "DEVELOPMENT_DEFAULTS_NOT_RUNBOOK",
            "leakage": {"flags": flags, "thresholds": req.limits, "overridden": req.overridden,
                        "holdout_group_audit": "not_run" if final else "deferred"},
            "models": {}, "operational_validation": False,
            "gate": {"passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False,
                     "provisional": bool(req.overridden)},
            "verdict": "BLOCKED(LEAKAGE_SUSPECTED)"}


def _audit_holdout(prep: Prepared, req: Request, report: dict[str, Any]) -> pd.DataFrame:
    """Holdout labels and keys are first touched here, after the final claim."""
    report["holdout_accessed"] = True
    test, test_validation = _clean_partition(prep.raw_test, req.target, req.time_col, req.key_cols)
    with contextlib.redirect_stdout(io.StringIO()):
        found = audit_group_overlap(prep.train, test, list(req.key_cols), req.limits["group_overlap"])
    report["leakage"]["flags"] += [{**flag, "split": "train_test"} for flag in found]
    report["leakage"]["holdout_group_audit"] = "completed"
    report["validation"]["test"] = test_validation
    report["data"]["holdout_rows"] = len(test)
    report["data"]["holdout_date_range"] = [str(test[req.time_col].min()), str(test[req.time_col].max())]
    return test


def _finish(report: dict[str, Any], scores: dict[str, Any], split: str, req: Request,
            approved: dict | None) -> None:
    if approved is not None:
        if set(scores) != set(approved["models"]):
            raise DataValidationError("Frozen model registry changed")
        for name, score in scores.items():
            score["validation"] = approved["models"][name]["validation"]
    passed = bool(scores) and all(not score["gate_reasons"] for score in scores.values())
    report["models"] = scores
    report["gate"] = {"passed": passed, "reasons": [name for name, score in scores.items() if score["gate_reasons"]],
                      "test_opened": approved is not None, "provisional": bool(req.overridden)}
    report["gate_scope"] = split
    label = "PROVISIONAL" if req.overridden else "CLEAN"
    report["verdict"] = (label + ("_PASS" if passed else "_FAIL")) if approved is not None else "DEVELOPMENT_" + label


def _evaluate(prep: Prepared, req: Request, models: dict[str, Any] | None, *,
              approved: dict | None = None) -> dict[str, Any]:
    final = approved is not None
    flags = _leakage((prep.train, prep.val), req.features, req.target, req.time_col, req.key_cols, req.limits)
    report = _base_report(prep, req, final, flags)
    if flags:
        return report
    split, evaluation = "validation", prep.val
    if final:
        split, evaluation = "test", _audit_holdout(prep, req, report)
        if report["leakage"]["flags"]:
            return report
    registry = model_registry() if models is None else models
    scores = _score_models(prep.train, evaluation, req.features, req.target, registry, split=split, log_target=req.log_target,
                           key_cols=req.key_cols, subgroups=report.setdefault("subgroups", {}))
    _finish(report, scores, split, req, approved)
    return report


def _request(target: str, time_col: str, key_cols: Sequence[str], features: Sequence[str],
             audit_thresholds: dict[str, float] | None, log_target: bool = False,
             test_start: str | None = None) -> Request:
    limits, overridden = resolve_audit_thresholds(audit_thresholds)
    if test_start is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", test_start):
        raise DataValidationError("--test-start expects YYYY-MM-DD")
    return Request(target, time_col, tuple(key_cols), tuple(features), limits, overridden, log_target, test_start)


def evaluate_frame(frame: pd.DataFrame, target: str, time_col: str, key_cols: Sequence[str],
                   features: Sequence[str], models: dict[str, Any] | None = None,
                   audit_thresholds: dict[str, float] | None = None, log_target: bool = False,
                   test_start: str | None = None) -> dict[str, Any]:
    """Untracked development-only API; not eligible for final approval."""
    req = _request(target, time_col, key_cols, features, audit_thresholds, log_target, test_start)
    return _evaluate(_prepare(frame, req), req, models)


def _snapshot_digest(path: Path) -> str:
    # Mutable DB/WAL snapshots cannot be reliably frozen by the file hash alone.
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal", ".wal")):
        raise DataValidationError("Active DB journal/WAL: use a reviewed immutable snapshot")
    return file_digest(path)


def _implementation_identity(source_format: str) -> dict:
    directory = Path(__file__).resolve().parent
    modules = ("real_data_eval.py", "holdout_state.py", "real_data_contract.py", "table_sources.py",
               "temporal_split.py", "leakage_audit.py", "prediction_metrics.py", "data_locator.py",
               "exceptions.py")
    packages = ("numpy", "pandas", "scikit-learn", "lightgbm", "xgboost", "scipy")
    if source_format == "duckdb":
        packages += ("duckdb",)
    return {"code": {name: file_digest(directory / name) for name in modules},
            "python": list(sys.version_info[:3]), "sqlite": sqlite3.sqlite_version,
            "packages": {name: version(name) for name in packages}}


def _select_spec(data_root: str | Path, manifest: Path, table: str) -> tuple[Path, TableSpec]:
    root = resolve_data_root(str(data_root)).root.resolve()
    specs = [spec for spec in load_manifest(manifest) if spec.name == table]
    if len(specs) != 1 or not specs[0].path.resolve().is_relative_to(root):
        raise DataValidationError("Requested table must exist in the manifest and remain under the data root")
    return root, specs[0]


def _read_frozen(spec: TableSpec) -> tuple[pd.DataFrame, str]:
    source = spec.path.resolve()
    digest = _snapshot_digest(source)
    frame = read_mapped_frame(spec)
    if _snapshot_digest(source) != digest:
        raise DataValidationError("Source changed during read; do not reuse a consumed final")
    return frame, digest


def _options(req: Request) -> dict[str, Any]:
    return {"log_target": req.log_target, "test_start": req.test_start}


def _study_identity(spec: TableSpec, table: str, req: Request, digest: str) -> dict[str, Any]:
    return {"source_sha256": digest, "source_format": spec.source_format, "source_table": spec.table,
            "table": table, "columns": spec.columns, "dtypes": spec.dtypes, "encoding": spec.encoding,
            "target": req.target, "time_col": req.time_col, "key_cols": list(req.key_cols),
            "implementation": _implementation_identity(spec.source_format),
            "split_policy": "chronological_raw_70_15_15_date_edges_v2", **_options(req)}


def _checked_ledger(ledger: Path | None, root: Path, study_dir: Path) -> Path | None:
    if ledger is None:
        return None
    resolved = Path(ledger).resolve()
    if resolved.is_relative_to(root) or resolved.is_relative_to(study_dir):
        raise DataValidationError("Ledger must be outside the source data root and the study journal")
    return resolved


def _claim(study: Study, final: bool, approved_attempt: int | None, config: dict,
           ledger: Path | None, dataset: str) -> int:
    if final:
        study.claim_final(approved_attempt, config)
        number, event = approved_attempt, "final_claim"
    else:
        number, event = study.claim_development(config), "development_claim"
    if ledger:
        evidence = file_digest(study.directory / f"attempt-{number}.report.json") if final else None
        record(ledger, dataset, event, number, config, evidence)
    return number


def _evaluate_claimed(study: Study, label: str, prep: Prepared, req: Request,
                      approved: dict | None) -> dict[str, Any]:
    """The claim is already consumed; leave a diagnostic marker if evaluation aborts."""
    try:
        return _evaluate(prep, req, None, approved=approved)
    except BaseException as exc:  # 사용자 중단(Ctrl+C)도 시도를 소진하므로 흔적을 남긴다.
        message = str(exc)[:300] if isinstance(exc, DataValidationError) else ""
        with contextlib.suppress(DataValidationError):
            study.record_abort(label, type(exc).__name__, message)
        raise


def _run_study(study_dir: Path, identity: dict, req: Request, frame: pd.DataFrame, digest: str, *,
               final: bool, approved_attempt: int | None, ledger: Path | None, dataset: str) -> dict[str, Any]:
    config = {"features": list(req.features), "audit_thresholds": req.limits, **_options(req)}
    with study_lock(study_dir):
        if ledger:
            reconcile(ledger, dataset, study_dir)
        study = Study(study_dir, identity, final=True) if final else None
        approved = study.approved_development(approved_attempt, config) if final else None
        prep = _prepare(frame, req, approved)
        study = study or Study(study_dir, identity, final=False)
        number = _claim(study, final, approved_attempt, config, ledger, dataset)
        report = _evaluate_claimed(study, "final" if final else f"attempt-{number}", prep, req, approved)
        report.update(configuration=config, snapshot_sha256=digest, attempt=number,
                      ledger_recorded=ledger is not None)
        if not final:
            study.record_development(number, report)
            return report
        report["approved_development_attempt"] = number
        report["approved_development_report_sha256"] = file_digest(study_dir / f"attempt-{number}.report.json")
        study.record_final(report)
        return report


def run(data_root: str | Path, target: str, time_col: str, key_cols: Sequence[str], *,
        manifest: Path, table: str, features: Sequence[str],
        audit_thresholds: dict[str, float] | None = None,
        phase: str = "development", study_dir: Path | None = None,
        approved_attempt: int | None = None, ledger: Path | None = None,
        log_target: bool = False, test_start: str | None = None) -> dict[str, Any]:
    if phase not in ("development", "final"):
        raise DataValidationError("Unknown evaluation phase")
    if ledger is not None and study_dir is None:
        raise DataValidationError("Ledger requires a study journal")
    if phase == "final" and (study_dir is None or approved_attempt is None):
        raise DataValidationError("Final requires study directory and approved development attempt")
    if phase == "development" and approved_attempt is not None:
        raise DataValidationError("Approval is final-only")
    root, spec = _select_spec(data_root, manifest, table)
    if study_dir is None:
        return evaluate_frame(read_mapped_frame(spec), target, time_col, key_cols, features,
                              audit_thresholds=audit_thresholds, log_target=log_target, test_start=test_start)
    study_dir = Path(study_dir).resolve()
    if study_dir.is_relative_to(root):
        raise DataValidationError("Study evidence must be outside the source data root")
    ledger = _checked_ledger(ledger, root, study_dir)
    req = _request(target, time_col, key_cols, features, audit_thresholds, log_target, test_start)
    frame, digest = _read_frozen(spec)
    dataset = dataset_id(digest, spec.table, table)
    return _run_study(study_dir, _study_identity(spec, table, req, digest), req, frame, digest,
                      final=phase == "final", approved_attempt=approved_attempt, ledger=ledger, dataset=dataset)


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
    parser.add_argument("--phase", choices=("development", "final"), default="development")
    parser.add_argument("--study-dir", type=Path, required=True,
                        help="One custodian-controlled journal directory per immutable snapshot, outside data root")
    parser.add_argument("--approved-attempt", type=int, help="Explicitly approved development attempt (final only)")
    parser.add_argument("--ledger", type=Path,
                        help="Optional claim ledger kept outside the journal and data root; use it from the first run")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log-target", action="store_true", help="로그 가격으로 학습(지표는 원 단위)")
    parser.add_argument("--test-start", help="YYYY-MM-DD 이후를 시험 구간으로 지정(최종에도 같은 값)")
    args = parser.parse_args()
    try:
        out = args.out.resolve()
        if (out.exists() or out.is_relative_to(args.study_dir.resolve())
                or out.is_relative_to(Path(args.data_root).resolve())
                or out == args.manifest.resolve() or (args.ledger and out == args.ledger.resolve())):
            raise DataValidationError("Output must be a new file outside source root, manifest and journal")
        report = run(args.data_root, args.target, args.time_col, args.key_cols,
                     manifest=args.manifest, table=args.table, features=args.features,
                     audit_thresholds=parse_threshold_args(args.audit_threshold), phase=args.phase,
                     study_dir=args.study_dir, approved_attempt=args.approved_attempt, ledger=args.ledger,
                     log_target=args.log_target, test_start=args.test_start)
    except DataValidationError as exc:
        print(str(exc))
        return 75
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
    except OSError:
        print("Output write failed; recover report from study journal, never repeat final")
        return 75
    return 0 if report["gate"]["passed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
