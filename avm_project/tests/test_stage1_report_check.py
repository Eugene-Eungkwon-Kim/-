"""scripts/stage1_report_check.py 검증.

실제 `real_data_eval.evaluate_frame` 이 만든 보고서로도 확인해 생산자/소비자 구조가 어긋나면
바로 실패하게 한다. 나머지는 손으로 만든 보고서로 판정 규칙을 확인한다.
"""

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LinearRegression

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import stage1_report_check as check
from real_data_eval import evaluate_frame

GOOD = {"r2": 0.91, "mape": 0.06, "mae": 1.0, "discrepancy": 6.0, "median_discrepancy": 5.0}
BAD = {**GOOD, "r2": 0.70, "mape": 0.20}


def _model(test: dict) -> dict:
    return {"validation": dict(GOOD), "test": dict(test), "gate_reasons": check.gate(test)}


def _report(**overrides) -> dict:
    models = {"linear": _model(GOOD), "xgboost": _model(GOOD)}
    report = {
        "data": {"rows": 1200, "date_range": ["2020-01-01", "2024-12-31"]},
        "validation": {"rows": 1200, "violations": [{"rule": "price_positive", "column": "price", "count": 3,
                                                      "sample_index": [1]}]},
        "rules_source": "DEVELOPMENT_DEFAULTS_NOT_RUNBOOK",
        "leakage": {"flags": [], "thresholds": {"group_overlap": 0.3}, "overridden": []},
        "models": models,
        "gate": {"passed": True, "reasons": [], "test_opened": True, "provisional": False},
        "operational_validation": False,
    }
    report.update(overrides)
    return report


def _write(tmp_path: Path, report: dict, name: str = "eval_run1.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


class TestClassify:
    def test_clean_pass(self):
        assert check.classify(_report()) == "CLEAN_PASS"

    def test_clean_fail_when_a_model_misses(self):
        report = _report()
        report["models"]["linear"] = _model(BAD)
        report["gate"].update(passed=False, reasons=["linear"])
        assert check.classify(report) == "CLEAN_FAIL"

    def test_overridden_thresholds_are_provisional(self):
        report = _report()
        report["gate"]["provisional"] = True
        assert check.classify(report) == "PROVISIONAL_PASS"

    def test_leakage_block_has_no_performance_verdict(self):
        report = _report(models={})
        report["gate"] = {"passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False,
                          "provisional": False}
        assert check.classify(report) == "LEAKAGE_BLOCKED"


class TestConsistency:
    def test_matching_report_has_no_problems(self):
        assert check.consistency_problems(_report()) == []

    def test_edited_gate_reasons_are_caught(self):
        report = _report()
        report["models"]["linear"]["test"] = dict(BAD)
        assert any("linear" in problem for problem in check.consistency_problems(report))

    def test_passed_flag_contradicting_metrics_is_caught(self):
        report = _report()
        for name in report["models"]:
            report["models"][name] = _model(BAD)
        assert any("gate.passed" in problem for problem in check.consistency_problems(report))


class TestWarnings:
    def test_invalid_positions_and_suspicious_r2_and_override_are_flagged(self, tmp_path):
        report = _report()
        report["validation"]["invalid_positions"] = [1, 2, 3]
        report["models"]["xgboost"] = _model({**GOOD, "r2": 0.995})
        report["leakage"]["overridden"] = ["group_overlap"]
        found = " ".join(check.warnings_for(report, _write(tmp_path, report)))
        assert "invalid_positions" in found and "누수 의심" in found and "PROVISIONAL" in found

    def test_oversized_file_is_flagged(self, tmp_path, monkeypatch):
        monkeypatch.setattr(check, "MAX_COMMIT_BYTES", 10)
        found = check.warnings_for(_report(), _write(tmp_path, _report()))
        assert any("1MB" in item for item in found)

    def test_operational_validation_true_is_flagged(self, tmp_path):
        report = _report(operational_validation=True)
        assert any("operational_validation" in item for item in check.warnings_for(report, _write(tmp_path, report)))

    def test_clean_report_has_no_warnings(self, tmp_path):
        assert check.warnings_for(_report(), _write(tmp_path, _report())) == []


class TestRepresentative:
    def _run(self, verdict: str, name: str) -> check.RunSummary:
        return check.RunSummary(name, verdict, 1, [], {}, [], [], {}, [])

    def test_prefers_last_clean_run(self):
        runs = [self._run("CLEAN_FAIL", "1"), self._run("PROVISIONAL_PASS", "2"), self._run("CLEAN_PASS", "3"),
                self._run("PROVISIONAL_FAIL", "4")]
        assert check.pick_representative(runs).name == "3"

    def test_falls_back_to_last_run_that_opened_the_test_set(self):
        runs = [self._run("PROVISIONAL_FAIL", "1"), self._run("LEAKAGE_BLOCKED", "2")]
        assert check.pick_representative(runs).name == "1"

    def test_all_blocked_uses_last(self):
        assert check.pick_representative([self._run("LEAKAGE_BLOCKED", "1"), self._run("LEAKAGE_BLOCKED", "2")]).name == "2"


class TestMainExitCodes:
    def test_clean_pass_exits_zero_and_writes_markdown(self, tmp_path, capsys):
        out = tmp_path / "summary.md"
        code = check.main([str(_write(tmp_path, _report())), "--out", str(out)])
        assert code == check.EXIT_OK
        assert "CLEAN_PASS" in capsys.readouterr().out and "linear" in out.read_text(encoding="utf-8")

    def test_one_failing_model_exits_three(self, tmp_path):
        report = _report()
        report["models"]["linear"] = _model(BAD)
        report["gate"].update(passed=False, reasons=["linear"])
        assert check.main([str(_write(tmp_path, report))]) == check.EXIT_NOT_PASS

    def test_missing_file_exits_75(self, tmp_path):
        assert check.main([str(tmp_path / "nope.json")]) == check.EXIT_INPUT

    def test_report_without_required_keys_exits_75(self, tmp_path):
        bad = copy.deepcopy(_report())
        del bad["gate"]
        assert check.main([str(_write(tmp_path, bad))]) == check.EXIT_INPUT

    def test_model_without_metrics_exits_75(self, tmp_path):
        bad = _report()
        bad["models"]["linear"] = {"test": {"r2": 0.9}}
        assert check.main([str(_write(tmp_path, bad))]) == check.EXIT_INPUT

    def test_history_lists_every_run(self, tmp_path, capsys):
        first = _write(tmp_path, _report(), "eval_run1.json")
        blocked = _report(models={})
        blocked["gate"] = {"passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False,
                           "provisional": False}
        blocked["leakage"]["flags"] = [{"check": "group_overlap", "ratio": 0.5}]
        second = _write(tmp_path, blocked, "eval_run2.json")

        check.main([str(first), str(second)])

        text = capsys.readouterr().out
        assert "eval_run1.json" in text and "eval_run2.json" in text and "group_overlap" in text


class TestAgainstRealEvaluator:
    def test_report_from_evaluate_frame_is_readable(self, tmp_path):
        rng = np.random.default_rng(3)
        n = 600
        area = rng.uniform(40, 150, n)
        floor = rng.integers(1, 25, n)
        frame = pd.DataFrame({
            "price": 30000 + area * 150 + floor * 40 + rng.normal(0, 25000, n),
            "trade_date": pd.date_range("2022-01-01", periods=n, freq="D").strftime("%Y-%m-%d"),
            "complex_id": [f"C{c}" for c in rng.integers(0, 6000, n)],
            "area": area, "floor": floor,
        })
        report = evaluate_frame(frame, "price", "trade_date", ["complex_id"], ["area", "floor"],
                                models={"linear": LinearRegression()})
        report["validation"].pop("invalid_positions", None)
        path = _write(tmp_path, json.loads(json.dumps(report, default=float)))

        run = check.summarize(path)

        assert run.models and run.problems == [] and run.rows == report["data"]["rows"]
        # The separated evaluator deliberately returns validation metrics only.
        assert run.verdict == report["verdict"] == "DEVELOPMENT_CLEAN"
        assert run.holdout_accessed is False and not report["gate"]["test_opened"]
        assert "test" not in run.models["linear"]
        assert check.exit_code(run) == check.EXIT_NOT_PASS

    @pytest.mark.parametrize("name", ["linear"])
    def test_summary_renders_for_real_report(self, tmp_path, name):
        rng = np.random.default_rng(5)
        n = 400
        frame = pd.DataFrame({
            "price": rng.uniform(1e4, 9e4, n), "trade_date": pd.date_range("2022-01-01", periods=n).strftime("%Y-%m-%d"),
            "complex_id": [f"C{c}" for c in rng.integers(0, 6000, n)],
            "area": rng.uniform(40, 150, n), "floor": rng.integers(1, 25, n),
        })
        report = evaluate_frame(frame, "price", "trade_date", ["complex_id"], ["area", "floor"],
                                models={name: LinearRegression()})
        report["validation"].pop("invalid_positions", None)
        run = check.summarize(_write(tmp_path, json.loads(json.dumps(report, default=float))))
        assert "## 실행 이력" in check.render([run], run)


class TestViolationLabels:
    def _phase_report(self) -> dict:
        group = lambda count: {"rows": 100, "violations": [{"rule": "positive_price", "column": "price", "count": count}]}
        return {"phase": "final", "validation": {"train": group(11), "validation": group(3), "test": group(2)}}

    def test_each_phase_split_is_labeled(self):
        items = check.labeled_violations(self._phase_report())
        assert [(item["split"], item["count"]) for item in items] == [("train", 11), ("validation", 3), ("test", 2)]

    def test_legacy_report_keeps_unlabeled_violations(self):
        legacy = {"validation": {"violations": [{"rule": "price_positive", "column": "price", "count": 3}]}}
        items = check.labeled_violations(legacy)
        assert items == legacy["validation"]["violations"] and "split" not in items[0]

    def test_line_shows_the_split_only_when_present(self):
        assert "[test]" in check.violation_line({"rule": "r", "column": "c", "count": 2, "split": "test"})
        assert "[" not in check.violation_line({"rule": "r", "column": "c", "count": 2})


class TestLedgerWarning:
    def _warnings(self, tmp_path, phase: str, **extra) -> list[str]:
        from test_stage1_phase_bridge import report as phase_report, save
        return check.summarize(save(tmp_path, {**phase_report(phase), **extra})).warnings

    def test_final_without_a_ledger_is_warned(self, tmp_path):
        assert any("--ledger" in item for item in self._warnings(tmp_path, "final"))
        assert any("--ledger" in item for item in self._warnings(tmp_path, "final", ledger_recorded=False))

    def test_final_with_a_ledger_is_not_warned(self, tmp_path):
        assert not any("--ledger" in item for item in self._warnings(tmp_path, "final", ledger_recorded=True))

    def test_development_report_is_not_warned(self, tmp_path):
        assert not any("--ledger" in item for item in self._warnings(tmp_path, "development"))

