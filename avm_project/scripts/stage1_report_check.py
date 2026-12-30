"""1단계 실데이터 미션 결과(`eval_run*.json`)를 읽어 판정 표를 만든다 (읽기 전용).

PC 세션이 올린 보고서는 사람이 읽고 해석해야 하는데, 합격선 비교와 감사 요약은 기계가 다시
계산해 두는 편이 정확하다. 이 도구는 (1) 보고된 게이트 판정을 지표에서 독립적으로 다시 계산해
불일치를 잡고, (2) 실행 이력과 감사 플래그를 한 표로 모으고, (3) 커밋하면 안 되는 흔적
(`invalid_positions`, 과대 크기)과 누수가 의심되는 수치(R² 0.98 이상)를 경고한다.

종료 코드 0은 최종 또는 구버전 CLEAN 합격에 한정한다. 개발·잠정·보류·미달·불일치는 3,
입력 파일 오류는 75다.
"""

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

from console import tolerate_console_encoding
from exceptions import DataValidationError
from real_data_eval import MAPE_TARGET, R2_TARGET, gate

EXIT_OK, EXIT_NOT_PASS, EXIT_INPUT = 0, 3, 75
SUSPICIOUS_R2 = 0.98
TIMESTAMP_WARN_RATE = 0.025
MAX_COMMIT_BYTES = 1_000_000
REQUIRED_KEYS = ("data", "validation", "leakage", "models", "gate")
NOVELTY_WARN_RATIO = 1.5


@dataclass
class RunSummary:
    name: str
    verdict: str
    rows: int
    date_range: list[str]
    models: dict[str, Any]
    flags: list[dict]
    overridden: list[str]
    thresholds: dict[str, float]
    violations: list[dict]
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    phase: str = "legacy"
    holdout_accessed: bool | None = None
    as_of: str | None = None
    timestamp_filter: dict = field(default_factory=dict)
    attempt: int | None = None
    approved_attempt: int | None = None
    approved_sha: str | None = None
    file_digests: tuple[str, ...] = ()
    snapshot: str | None = None
    boundaries: dict = field(default_factory=dict)
    configuration: dict = field(default_factory=dict)
    target_transform: str = "none"

    @property
    def split(self) -> str:
        return "validation" if self.phase == "development" else "test"

    @property
    def passed_models(self) -> int:
        return sum(1 for value in self.models.values() if not gate(value[self.split]))

    @property
    def best_model(self) -> str:
        return max(self.models, key=lambda name: self.models[name][self.split]["r2"], default="")


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise DataValidationError(message)


def _validate_gate(report: dict[str, Any], blocked: bool) -> None:
    g, models, audit, data = report["gate"], report["models"], report["leakage"], report["data"]
    _require(all(type(g.get(k)) is bool for k in ("test_opened", "passed", "provisional")), "판정 값 오류")
    _require(isinstance(g.get("reasons"), list), "판정 사유 오류")
    _require(isinstance(audit.get("flags", []), list)
             and all(isinstance(x, dict) and isinstance(x.get("check", ""), str) for x in audit.get("flags", []))
             and isinstance(audit.get("overridden", []), list)
             and all(isinstance(x, str) for x in audit.get("overridden", [])), "감사 내역 오류")
    _require(type(data.get("rows")) is int and data["rows"] >= 0 and isinstance(data.get("date_range"), list)
             and all(isinstance(x, str) for x in data["date_range"]), "건수 또는 기간 오류")
    _require((not g["passed"] and not models) if blocked else bool(models), "차단 사유와 모델 유무 불일치")


def _validate_phase(report: dict[str, Any], blocked: bool) -> None:
    data, phase = report["data"], report.get("phase")
    if "phase" not in report:
        _require(not {"holdout_accessed", "gate_scope", "final_claim_consumed", "verdict"}.intersection(report)
                 and data.get("scope") != "development", "단계 표시 누락")
        return
    _require(phase in ("development", "final"), "알 수 없는 평가 단계")
    final = phase == "final"
    _require(report.get("gate_scope") == ("test" if final else "validation")
             and report.get("final_claim_consumed") is final, "평가 단계와 판정 범위가 다름")
    _require(type(report.get("holdout_accessed")) is bool
             and (report["holdout_accessed"] is final or (final and blocked)), "홀드아웃 접근 표시 오류")
    _require(report.get("operational_validation") is False, "운영 검증으로 표시된 개발용 보고서")
    if not final:
        _require("test" not in report["validation"] and not any(k.startswith("holdout_") for k in data)
                 and not any(k.startswith("approved_development_") for k in report),
                 "개발 보고서에 최종 구간 정보가 있음")
    _require(isinstance(report["validation"].get("train"), dict)
             and isinstance(report["validation"].get("validation"), dict), "분할별 검증 내역 누락")
    if final:
        _require(("test" in report["validation"]) == report["holdout_accessed"], "최종 구간 확인 기록 불일치")


def _validate_slices(name: str, block: Any) -> None:
    """신규/기존 단지 구분 집계. 행 수와 r2/mape 만 허용하고 개별 거래 정보는 없어야 한다."""
    if block is None:
        return
    _require(isinstance(block, dict) and set(block) <= {"seen_complex", "new_complex"}, f"{name} 모델의 단지 구분 형식 오류")
    for label, cell in block.items():
        _require(isinstance(cell, dict) and type(cell.get("rows")) is int and cell["rows"] >= 0
                 and set(cell) <= {"rows", "r2", "mape"}, f"{name} 모델의 단지 구분 {label} 항목 오류")
        for key in ("r2", "mape"):
            value = cell.get(key)
            _require(value is None or (type(value) in (int, float) and math.isfinite(value)),
                     f"{name} 모델의 단지 구분 {label} {key} 오류")


def _validate_models(models: dict[str, Any], phase: str | None) -> None:
    for name, score in models.items():
        _require(isinstance(score, dict) and isinstance(score.get("gate_reasons"), list), "모델 판정 사유 오류")
        if phase == "development":
            _require(set(score) - {"by_complex_novelty"} == {"validation", "gate_reasons"}, "개발 단계 모델에 허용되지 않은 필드")
        _validate_slices(name, score.get("by_complex_novelty"))
        for split in (("validation",) if phase == "development" else ("validation", "test")):
            metrics = score.get(split)
            _require(isinstance(metrics, dict), f"{name} 모델의 {split} 지표 누락")
            for k in {"r2", "mape"} | ({"mae", "discrepancy", "median_discrepancy"} & metrics.keys()):
                value = metrics.get(k)
                _require(type(value) in (int, float) and math.isfinite(value)
                         and (value <= 1 if k == "r2" else value >= 0), f"{name} 모델의 {split} 지표 오류")


def _validate(report: dict[str, Any]) -> None:
    """Reject contradictory phase metadata instead of guessing from an absent test score."""
    _require(isinstance(report, dict) and all(isinstance(report.get(k), dict) for k in REQUIRED_KEYS),
             "필수 보고서 항목이 없거나 형식이 다름")
    phase = report.get("phase")
    blocked = report["gate"].get("reasons") == ["LEAKAGE_SUSPECTED"]
    _validate_gate(report, blocked)
    _validate_phase(report, blocked)
    _require(report["gate"]["test_opened"] is (phase != "development" and not blocked), "채점 단계 불일치")
    for group in _validation_groups(report):
        _require(isinstance(group, dict) and isinstance(group.get("violations", []), list)
                 and all(isinstance(x, dict) for x in group.get("violations", [])), "검증 상세 형식 오류")
    _validate_models(report["models"], phase)


def _validation_groups(report: dict[str, Any]) -> Iterator[dict[str, Any]]:
    validation = report["validation"]
    yield validation
    if "phase" in report:
        for k in ("train", "validation", "test"):
            if k in validation:
                yield validation[k]


def load_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        _validate(report)
    except (OSError, ValueError, OverflowError, DataValidationError) as error:
        raise DataValidationError(f"{path}: {error}") from error
    return report


def classify(report: dict[str, Any]) -> str:
    verdict = report["gate"]
    if verdict.get("reasons") == ["LEAKAGE_SUSPECTED"]:
        return "LEAKAGE_BLOCKED"
    prefix = "PROVISIONAL" if verdict.get("provisional") else "CLEAN"
    if report.get("phase") == "development":
        return "DEVELOPMENT_" + prefix
    return f"{prefix}_{'PASS' if verdict.get('passed') else 'FAIL'}"


def consistency_problems(report: dict[str, Any]) -> list[str]:
    problems = []
    split = "validation" if report.get("phase") == "development" else "test"
    failures = []
    for name, value in report["models"].items():
        failed = bool(gate(value[split]))
        if failed:
            failures.append(name)
        if failed != bool(value.get("gate_reasons")):
            problems.append(f"{name} 모델의 판정과 지표 재계산이 다름")
    g = report["gate"]
    if report["models"]:
        if (not failures) != g.get("passed"):
            problems.append("gate.passed 가 모델별 재계산 결과와 다름")
        if set(failures) != set(str(x) for x in g["reasons"]):
            problems.append("gate.reasons 와 기준 미달 모델 목록이 다름")
        if report["leakage"].get("flags"):
            problems.append("감사 플래그가 남은 채로 채점됨")
    if bool(report["leakage"].get("overridden")) != g.get("provisional"):
        problems.append("감사 기준 재지정과 잠정 판정이 다름")
    if "phase" in report:
        expected = "BLOCKED(LEAKAGE_SUSPECTED)" if not report["models"] else classify(report)
        if report.get("verdict") != expected:
            problems.append("verdict 가 단계별 재계산과 다름")
    return problems


def warnings_for(report: dict[str, Any], path: Path) -> list[str]:
    found = []
    if any("invalid_positions" in part for part in _validation_groups(report)):
        found.append("validation.invalid_positions 에 원본 행 번호가 있음")
    if path.stat().st_size > MAX_COMMIT_BYTES:
        found.append(f"파일이 {path.stat().st_size:,} 바이트로 1MB 초과")
    dev = report.get("phase") == "development"
    split = "validation" if dev else "test"
    suspicious = [name for name, m in report["models"].items() if m[split]["r2"] >= SUSPICIOUS_R2]
    if suspicious:
        found.append(f"{split} R² {SUSPICIOUS_R2} 이상 {suspicious} 누수 의심으로 피처 재점검")
    if report.get("operational_validation") is not False:
        found.append("operational_validation 이 false 가 아님")
    found += novelty_warnings(report)
    if report.get("phase") == "final" and report.get("ledger_recorded") is not True:
        found.append("최종 시도가 저널 밖 장부(--ledger)에 기록되지 않음 — 저널 파일 삭제로 최종을 다시 실행할 수 있었던 연구")
    if report["leakage"].get("overridden"):
        found.append(f"임계값 재지정 {report['leakage']['overridden']} 결과는 PROVISIONAL, 운영 근거 불가")
    rate = _timestamp_rate(report.get("timestamp_filter"))
    if rate is not None and rate >= TIMESTAMP_WARN_RATE:
        found.append(f"시점 불량·기준일 이후 행 {rate:.1%} 를 시점만 보고 제외함(평가기 상한 5%) — 원천 데이터의 시점 품질 확인")
    return found


def novelty_warnings(report: dict[str, Any]) -> list[str]:
    """검증에서 신규 단지의 MAPE 가 기존 단지의 1.5배 이상이면 단지 암기 의존을 의심한다(참고 기준)."""
    found = []
    for name, score in report["models"].items():
        block = score.get("by_complex_novelty") or {}
        new, seen = (block.get(label, {}).get("mape") for label in ("new_complex", "seen_complex"))
        if new is not None and seen and new >= NOVELTY_WARN_RATIO * seen:
            found.append(f"{name}: 신규 단지 MAPE {new:.1%} 가 기존 단지 {seen:.1%} 의 {NOVELTY_WARN_RATIO}배 이상 — 단지 암기 의존 의심")
    return found


def _timestamp_rate(info: Any) -> float | None:
    """사전 점검이 기록한 시점 제외 비율. 이전 형식 보고서나 형식이 다르면 None."""
    if not isinstance(info, dict) or type(info.get("invalid_rows")) is not int or type(info.get("rows")) is not int:
        return None
    return info["invalid_rows"] / info["rows"] if info["rows"] else None


def _digests(raw: bytes) -> tuple[str, ...]:
    """원본, LF, CRLF 줄바꿈 변형의 SHA-256. Windows 와 git 의 줄바꿈 변환으로 해시가 어긋나는 거짓 경보를 막는다."""
    unix = raw.replace(b"\r\n", b"\n")
    variants = (raw, unix, unix.replace(b"\n", b"\r\n"))
    return tuple(dict.fromkeys(hashlib.sha256(item).hexdigest() for item in variants))


def labeled_violations(report: dict[str, Any]) -> list[dict]:
    """구간별(train/validation/test) 위반에는 구간 이름을 붙여, 같은 규칙이 여러 줄 나와도 구분되게 한다."""
    validation = report["validation"]
    items = list(validation.get("violations", []))
    if "phase" in report:
        items += [{**item, "split": name} for name in ("train", "validation", "test")
                  for item in validation.get(name, {}).get("violations", [])]
    return items


def violation_line(item: dict) -> str:
    where = f" [{item['split']}]" if item.get("split") else ""
    return f"- 검증 규칙 {item.get('rule')}({item.get('column')}){where}: {item.get('count')}건"


def summarize(path: Path) -> RunSummary:
    report = load_report(path)
    approved = report.get("approved_development_attempt")
    return RunSummary(
        name=path.name, verdict=classify(report), rows=report["data"]["rows"],
        date_range=report["data"]["date_range"], models=report["models"],
        flags=report["leakage"].get("flags", []), overridden=report["leakage"].get("overridden", []),
        thresholds=report["leakage"].get("thresholds", {}),
        violations=labeled_violations(report),
        problems=consistency_problems(report), warnings=warnings_for(report, path),
        phase=report.get("phase", "legacy"), holdout_accessed=report.get("holdout_accessed"),
        as_of=report.get("as_of"), timestamp_filter=report.get("timestamp_filter") or {},
        attempt=report.get("attempt"), approved_attempt=approved if type(approved) is int else None,
        approved_sha=report.get("approved_development_report_sha256"),
        file_digests=_digests(path.read_bytes()), snapshot=report.get("snapshot_sha256"),
        boundaries=report.get("boundaries") or {}, configuration=report.get("configuration") or {},
        target_transform=report.get("target_transform", "none"))


def _approval_mismatches(final: RunSummary, dev: RunSummary) -> list[str]:
    found = []
    if final.approved_sha not in dev.file_digests:
        found.append(f"{dev.name} 의 해시가 최종이 승인한 개발 보고서 해시와 다름 — 파일이 바뀌었거나 다른 실행의 보고서")
    frozen = (("기준일(as_of)", final.as_of, dev.as_of), ("분할 경계", final.boundaries, dev.boundaries),
              ("설정", final.configuration, dev.configuration), ("스냅샷", final.snapshot, dev.snapshot))
    found += [f"최종과 {dev.name} 의 {label} 이 다름" for label, a, b in frozen if a != b]
    found += [f"모델 {name} 의 검증 지표가 승인된 {dev.name} 와 다름"
              for name, score in final.models.items() if score["validation"] != dev.models.get(name, {}).get("validation")]
    return found


def cross_check(runs: Sequence[RunSummary]) -> None:
    """최종이 승인한 개발 보고서가 함께 제출됐으면 해시와 동결 항목을 대조해 결과를 최종 실행에 덧붙인다."""
    developments = {run.attempt: run for run in runs if run.phase == "development" and run.attempt is not None}
    for final in (run for run in runs if run.phase == "final"):
        dev = developments.get(final.approved_attempt)
        if dev is None:
            final.warnings.append(f"승인된 개발 시도 {final.approved_attempt} 의 보고서가 함께 제출되지 않아 해시를 대조하지 못함")
        else:
            final.problems += _approval_mismatches(final, dev)


def pick_representative(runs: Sequence[RunSummary]) -> RunSummary:
    """A consumed or blocked final cannot be superseded by a legacy or development run."""
    for r in reversed(runs):
        if r.phase == "final":
            return r
    current = [r for r in runs if r.phase == "development"]
    if current:
        return current[-1]
    for accepted in (lambda r: r.verdict.startswith("CLEAN"), lambda r: r.verdict != "LEAKAGE_BLOCKED"):
        candidates = [run for run in runs if accepted(run)]
        if candidates:
            return candidates[-1]
    return runs[-1]


def render_history(runs: Sequence[RunSummary]) -> list[str]:
    lines = ["## 실행 이력", "| 파일 | 판정 | 감사 플래그 | 재지정 임계값 |", "|---|---|---|---|"]
    for run in runs:
        checks = sorted({flag.get("check", "?") for flag in run.flags}) or ["없음"]
        lines.append(f"| {run.name} | {run.verdict} | {', '.join(checks)} | {', '.join(run.overridden) or '없음'} |")
    return lines


def render_models(run: RunSummary) -> list[str]:
    if not run.models:
        return ["누수 의심으로 채점을 보류했습니다. (LEAKAGE_BLOCKED)"]
    if run.phase == "development":
        lines = ["| 모델 | 검증 R² | 검증 MAPE | 개발 기준 |", "|---|---|---|---|"]
        for name, value in run.models.items():
            val = value["validation"]
            lines.append(f"| {name} | {val['r2']:.4f} | {val['mape']:.2%} | "
                         f"{'충족' if not gate(val) else '미달'} |")
        return lines
    lines = ["| 모델 | 검증 R² | 검증 MAPE | 테스트 R² | 테스트 MAPE | 괴리율 평균 % | 괴리율 중앙 % | 합격선 |",
             "|---|---|---|---|---|---|---|---|"]
    for name, value in run.models.items():
        val, test = value["validation"], value["test"]
        lines.append(f"| {name} | {val['r2']:.4f} | {val['mape']:.2%} | {test['r2']:.4f} | {test['mape']:.2%} "
                     f"| {test.get('discrepancy', float('nan')):.2f} | {test.get('median_discrepancy', float('nan')):.2f} "
                     f"| {'합격' if not gate(test) else '미달'} |")
    return lines


def render_slices(run: RunSummary) -> list[str]:
    rows = [(name, value["by_complex_novelty"]) for name, value in run.models.items() if value.get("by_complex_novelty")]
    if not rows:
        return []
    lines = ["", "| 모델 | 기존 단지 행 | 기존 단지 MAPE | 신규 단지 행 | 신규 단지 MAPE |", "|---|---|---|---|---|"]
    for name, block in rows:
        cells = []
        for label in ("seen_complex", "new_complex"):
            cell = block.get(label, {})
            mape = cell.get("mape")
            cells += [f"{cell.get('rows', 0):,}", "-" if mape is None else f"{mape:.2%}"]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return lines


def timestamp_line(run: RunSummary) -> str | None:
    rate = _timestamp_rate(run.timestamp_filter)
    if rate is None:
        return None
    info = run.timestamp_filter
    return f"- 기준일(as_of) {run.as_of}, 시점 불량·기준일 이후로 제외한 행 {info['invalid_rows']:,}/{info['rows']:,} ({rate:.2%})"


def render_representative(run: RunSummary) -> list[str]:
    phase = {"development": "개발", "final": "최종", "legacy": "이전 형식"}[run.phase]
    split = "검증" if run.phase == "development" else "테스트"
    data_label = "행 수" if run.phase == "legacy" else "개발 구간 행 수"
    lines = [f"## 대표 실행 {run.name} · {phase} · {run.verdict}",
             f"- {data_label} {run.rows:,}, 기간 {' ~ '.join(run.date_range) or '알 수 없음'}"]
    if run.phase == "development":
        lines.append("- 개발 검증 전용입니다. 최종 구간을 사용하지 않았습니다.")
    if run.phase == "final":
        lines.append(f"- 최종 시도 소진, 최종 구간 접근 {'예' if run.holdout_accessed else '아니요'}")
    if run.models:
        lines += [f"- {split} 기준 R² > {R2_TARGET}, MAPE < {MAPE_TARGET:.1%}",
                  f"- 기준 충족 모델 {run.passed_models}/{len(run.models)}, 최고 {split} R² 모델 {run.best_model}"]
    note = timestamp_line(run)
    lines += [note] if note else []
    lines += [violation_line(item) for item in run.violations]
    for flag in run.flags:
        lines.append(f"- 감사 플래그 {flag.get('check')}: " + ", ".join(
            f"{key}={value}" for key, value in flag.items() if key != "check"))
    if run.target_transform != "none":
        lines.append(f"- 타깃 변환: {run.target_transform} (학습만 변환, 지표는 원 단위)")
    return lines + [""] + render_models(run) + render_slices(run)


def render(runs: Sequence[RunSummary], representative: RunSummary) -> str:
    lines = render_history(runs) + [""] + render_representative(representative)
    for title, items in (("불일치", representative.problems), ("경고", representative.warnings)):
        if items:
            lines += ["", f"## {title}"] + [f"- {item}" for item in items]
    return "\n".join(lines)


def exit_code(run: RunSummary) -> int:
    clean_pass = run.verdict == "CLEAN_PASS" and run.passed_models == len(run.models)
    return EXIT_OK if clean_pass and not run.problems else EXIT_NOT_PASS


def main(argv: Sequence[str] | None = None) -> int:
    tolerate_console_encoding()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("reports", nargs="+", type=Path, help="eval_run*.json (실행 순서대로)")
    parser.add_argument("--out", type=Path, help="결과 표를 이 마크다운 파일에도 저장")
    args = parser.parse_args(argv)
    try:
        runs = [summarize(path) for path in args.reports]
    except DataValidationError as error:
        print(f"입력 오류: {error}", file=sys.stderr)
        return EXIT_INPUT
    if sum(run.phase == "final" for run in runs) > 1:
        print("한 이력에서 최종 보고서는 하나만 점검할 수 있습니다.", file=sys.stderr)
        return EXIT_INPUT
    cross_check(runs)
    representative = pick_representative(runs)
    text = render(runs, representative)
    print(text)
    if args.out:
        try:
            with args.out.open("x", encoding="utf-8") as output:
                output.write(text + "\n")
        except OSError as error:
            print(f"출력 오류 {error}", file=sys.stderr)
            return EXIT_INPUT
    return exit_code(representative)


if __name__ == "__main__":
    sys.exit(main())
