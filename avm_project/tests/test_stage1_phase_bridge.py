"""Contract checks for the phase-aware, read-only Stage 1 report checker."""
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stage1_report_check as checker


def report(phase="development", *, provisional=False, blocked=False):
    final = phase == "final"
    metric = {"r2": .9, "mape": .05, "mae": 2, "discrepancy": 5, "median_discrepancy": 5}
    group = {"rows": 30, "violations": []}
    item = {"validation": dict(metric), "gate_reasons": []}
    groups = {"train": dict(group), "validation": dict(group)}
    if final:
        groups["test"] = dict(group)
        item["test"] = dict(metric)
    label = "PROVISIONAL" if provisional else "CLEAN"
    return {
        "phase": phase, "gate_scope": "test" if final else "validation",
        "final_claim_consumed": final, "holdout_accessed": final, "operational_validation": False,
        "validation": groups, "data": {"rows": 60, "date_range": [], "scope": "development"},
        "leakage": {"flags": [{"check": "group_overlap"}] if blocked else [],
                    "overridden": ["group_overlap"] if provisional else []},
        "models": {} if blocked else {"linear": item},
        "gate": {"test_opened": final and not blocked, "provisional": provisional, "passed": not blocked,
                 "reasons": ["LEAKAGE_SUSPECTED"] if blocked else []},
        "verdict": "BLOCKED(LEAKAGE_SUSPECTED)" if blocked else (
            label + "_PASS" if final else "DEVELOPMENT_" + label)
    }


def save(tmp_path, data, name="report.json"):
    p = tmp_path / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_validation_never_awards_final_pass(tmp_path):
    dev = checker.summarize(save(tmp_path, report()))
    text = checker.render([dev], dev)
    assert dev.verdict == "DEVELOPMENT_CLEAN" and dev.passed_models == 1
    assert "DEVELOPMENT_CLEAN" in text and "검증 R²" in text and "5.00%" in text
    assert "테스트 R²" not in text and "CLEAN_PASS" not in text
    assert not dev.problems and checker.exit_code(dev) == 3


@pytest.mark.parametrize("phase", ["development", "final"])
def test_override_cannot_pass(tmp_path, phase):
    run = checker.summarize(save(tmp_path, report(phase, provisional=True)))
    assert "PROVISIONAL" in run.verdict and not run.problems and checker.exit_code(run) == 3


@pytest.mark.parametrize("phase", ["development", "final"])
def test_blocked_is_not_ordinary_development(tmp_path, phase):
    run = checker.summarize(save(tmp_path, report(phase, blocked=True)))
    assert run.verdict == "LEAKAGE_BLOCKED" and checker.exit_code(run) == 3
    assert run.holdout_accessed is (phase == "final")
    assert "LEAKAGE_BLOCKED" in checker.render([run], run)


@pytest.mark.parametrize("bad", ["extra_score", "extra_table", "access", "claimed", "opened", "scope",
                                 "phase", "no_phase", "nonfinite", "bool", "negative_mape", "empty_models"])
def test_inconsistent_development_refused(tmp_path, bad):
    d = report()
    item = d["models"]["linear"]
    if bad == "extra_score":
        item["test"] = dict(item["validation"])
    elif bad == "extra_table":
        d["validation"]["test"] = {}
    elif bad == "access":
        d["holdout_accessed"] = True
    elif bad == "claimed":
        d["final_claim_consumed"] = True
    elif bad == "opened":
        d["gate"]["test_opened"] = True
    elif bad == "scope":
        d["gate_scope"] = "test"
    elif bad == "phase":
        d["phase"] = "unknown"
    elif bad == "no_phase":
        del d["phase"]
    elif bad == "nonfinite":
        item["validation"]["r2"] = float("inf")
    elif bad == "bool":
        item["validation"]["r2"] = True
    elif bad == "negative_mape":
        item["validation"]["mape"] = -.01
    elif bad == "empty_models":
        d["models"] = {}
    assert checker.main([str(save(tmp_path, d))]) == 75


def test_final_requires_test_score(tmp_path):
    d = report("final")
    del d["models"]["linear"]["test"]
    assert checker.main([str(save(tmp_path, d))]) == 75


def test_untouched_final_and_nested_validation(tmp_path):
    d = report("final")
    d["validation"]["train"]["violations"] = [{"rule": "synthetic_check", "count": 2}]
    p = save(tmp_path, d)
    before = p.read_bytes()
    run = checker.summarize(p)
    assert run.verdict == "CLEAN_PASS" and checker.exit_code(run) == 0
    assert "synthetic_check" in checker.render([run], run)
    assert checker.main([str(p), "--out", str(p)]) == 75
    assert p.read_bytes() == before


def test_development_gate_recomputed(tmp_path):
    d = report()
    d["models"]["linear"]["validation"]["r2"] = .4
    run = checker.summarize(save(tmp_path, d))
    assert not run.passed_models and any("gate.passed" in p for p in run.problems)


def test_development_threshold_override_mismatch(tmp_path):
    d = report("final")
    d["leakage"]["overridden"] = ["correlation"]
    run = checker.summarize(save(tmp_path, d))
    assert run.problems and checker.exit_code(run) == 3


def test_history_does_not_hide_blocked_final(tmp_path):
    dev = checker.summarize(save(tmp_path, report(), "one.json"))
    final = checker.summarize(save(tmp_path, report("final", blocked=True), "two.json"))
    assert checker.pick_representative([final, dev]) is final


def test_no_choice_between_two_finals(tmp_path):
    p = save(tmp_path, report("final"))
    assert checker.main([str(p), str(p)]) == 75
