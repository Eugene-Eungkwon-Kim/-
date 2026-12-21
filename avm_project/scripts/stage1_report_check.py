"""1단계 실데이터 미션 결과(`eval_run*.json`)를 읽어 판정 표를 만든다 (읽기 전용).

PC 세션이 올린 보고서는 사람이 읽고 해석해야 하는데, 합격선 비교와 감사 요약은 기계가 다시
계산해 두는 편이 정확하다. 이 도구는 (1) 보고된 게이트 판정을 지표에서 독립적으로 다시 계산해
불일치를 잡고, (2) 실행 이력과 감사 플래그를 한 표로 모으고, (3) 커밋하면 안 되는 흔적
(`invalid_positions`, 과대 크기)과 누수가 의심되는 수치(R² 0.98 이상)를 경고한다.

종료 코드: 0 대표 실행이 CLEAN 이며 모든 모델 합격, 3 그 외(미달, 누수 차단, 임시 판정, 불일치),
75 입력 파일 오류.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from exceptions import DataValidationError
from real_data_eval import MAPE_TARGET, R2_TARGET, gate

EXIT_OK, EXIT_NOT_PASS, EXIT_INPUT = 0, 3, 75
SUSPICIOUS_R2 = 0.98
MAX_COMMIT_BYTES = 1_000_000
REQUIRED_KEYS = ("data", "validation", "leakage", "models", "gate")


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

    @property
    def passed_models(self) -> int:
        return sum(1 for value in self.models.values() if not gate(value["test"]))

    @property
    def best_model(self) -> str:
        return max(self.models, key=lambda name: self.models[name]["test"]["r2"], default="")


def load_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DataValidationError(f"{path}: 읽을 수 없는 보고서 ({error})") from error
    missing = [key for key in REQUIRED_KEYS if not isinstance(report, dict) or key not in report]
    if missing:
        raise DataValidationError(f"{path}: 필수 키 없음 {missing}")
    for name, value in report["models"].items():
        if not all(isinstance(value.get(part, {}).get(metric), (int, float))
                   for part in ("validation", "test") for metric in ("r2", "mape")):
            raise DataValidationError(f"{path}: 모델 {name} 의 검증/테스트 지표가 없음")
    return report


def classify(report: dict[str, Any]) -> str:
    verdict = report["gate"]
    if not verdict.get("test_opened"):
        return "LEAKAGE_BLOCKED"
    prefix = "PROVISIONAL" if verdict.get("provisional") else "CLEAN"
    return f"{prefix}_{'PASS' if verdict.get('passed') else 'FAIL'}"


def consistency_problems(report: dict[str, Any]) -> list[str]:
    """보고된 게이트 판정이 지표를 다시 계산한 결과와 다르면 그 내용을 돌려준다."""
    problems = []
    for name, value in report["models"].items():
        recomputed = bool(gate(value["test"]))
        if recomputed != bool(value.get("gate_reasons")):
            problems.append(f"{name}: 보고된 합격 여부와 지표 재계산이 다름")
    if report["gate"].get("test_opened"):
        everyone_passes = bool(report["models"]) and not any(gate(m["test"]) for m in report["models"].values())
        if everyone_passes != bool(report["gate"].get("passed")):
            problems.append("gate.passed 가 모델별 재계산 결과와 다름")
    return problems


def warnings_for(report: dict[str, Any], path: Path) -> list[str]:
    found = []
    if "invalid_positions" in report["validation"]:
        found.append("validation.invalid_positions 가 남아 있음 — 커밋 전에 제거해야 하는 행 번호 목록")
    if path.stat().st_size > MAX_COMMIT_BYTES:
        found.append(f"파일이 {path.stat().st_size:,} 바이트 — 1MB 초과, models/leakage/gate/data 요약만 남길 것")
    suspicious = [name for name, m in report["models"].items() if m["test"]["r2"] >= SUSPICIOUS_R2]
    if suspicious:
        found.append(f"테스트 R² {SUSPICIOUS_R2} 이상 {suspicious} — 합격이 아니라 누수 의심으로 피처를 다시 점검")
    if report.get("operational_validation") is not False:
        found.append("operational_validation 이 false 가 아님 — 개발용 규칙 결과를 운영 검증으로 표기하면 안 됨")
    if report["leakage"].get("overridden"):
        found.append(f"임계값 재지정 {report['leakage']['overridden']} — 결과는 PROVISIONAL, 운영 근거 불가")
    return found


def summarize(path: Path) -> RunSummary:
    report = load_report(path)
    validation = report["validation"]
    return RunSummary(
        name=path.name, verdict=classify(report), rows=report["data"].get("rows", 0),
        date_range=report["data"].get("date_range", []), models=report["models"],
        flags=report["leakage"].get("flags", []), overridden=report["leakage"].get("overridden", []),
        thresholds=report["leakage"].get("thresholds", {}), violations=validation.get("violations", []),
        problems=consistency_problems(report), warnings=warnings_for(report, path))


def pick_representative(runs: Sequence[RunSummary]) -> RunSummary:
    """마지막 CLEAN 실행, 없으면 테스트 구간을 연 마지막 실행, 그것도 없으면 마지막 실행."""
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
        return ["테스트 구간을 열지 않아 모델 지표 없음 (LEAKAGE_BLOCKED)."]
    lines = ["| 모델 | 검증 R² | 검증 MAPE | 테스트 R² | 테스트 MAPE | 괴리율 평균 % | 괴리율 중앙 % | 합격선 |",
             "|---|---|---|---|---|---|---|---|"]
    for name, value in run.models.items():
        val, test = value["validation"], value["test"]
        lines.append(f"| {name} | {val['r2']:.4f} | {val['mape']:.4f} | {test['r2']:.4f} | {test['mape']:.4f} "
                     f"| {test.get('discrepancy', float('nan')):.2f} | {test.get('median_discrepancy', float('nan')):.2f} "
                     f"| {'합격' if not gate(test) else '미달'} |")
    return lines


def render_representative(run: RunSummary) -> list[str]:
    lines = [f"## 대표 실행: {run.name} — {run.verdict}",
             f"- 행 수 {run.rows:,}, 기간 {' ~ '.join(run.date_range) or '알 수 없음'}",
             f"- 합격선: R² > {R2_TARGET}, MAPE < {MAPE_TARGET}",
             f"- 모델 {run.passed_models}/{len(run.models)} 합격"
             + (f", 최고 테스트 R² 모델 {run.best_model}" if run.models else "")]
    for item in run.violations:
        lines.append(f"- 검증 규칙 {item.get('rule')}({item.get('column')}): {item.get('count')}건")
    for flag in run.flags:
        lines.append(f"- 감사 플래그 {flag.get('check')}: " + ", ".join(
            f"{key}={value}" for key, value in flag.items() if key != "check"))
    return lines + [""] + render_models(run)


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
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("reports", nargs="+", type=Path, help="eval_run*.json (실행 순서대로)")
    parser.add_argument("--out", type=Path, help="결과 표를 이 마크다운 파일에도 저장")
    args = parser.parse_args(argv)
    try:
        runs = [summarize(path) for path in args.reports]
    except DataValidationError as error:
        print(f"입력 오류: {error}", file=sys.stderr)
        return EXIT_INPUT
    representative = pick_representative(runs)
    text = render(runs, representative)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    return exit_code(representative)


if __name__ == "__main__":
    sys.exit(main())
