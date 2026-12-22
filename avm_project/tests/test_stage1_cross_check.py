"""stage1_report_check 의 사전 점검 필드 표시와 최종↔개발 교차 대조 검증.

사전 점검(`timestamp_filter`, `as_of`)과 최종의 개발 승인 해시는 서로 다른 세션이 만든 부분인데, 점검 도구가
이를 읽는지는 실제 결과가 오기 전에는 확인된 적이 없었다. 손으로 만든 보고서로 규칙을, 실제 CLI 가 만든
보고서로 생산자와 소비자가 맞물리는지를 확인한다.
"""
import csv
import hashlib
import json
import sys
from pathlib import Path

import pytest
from sklearn.linear_model import LinearRegression
from sklearn.tree import DecisionTreeRegressor

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))

import real_data_eval as ev
import stage1_report_check as check
from test_real_data_eval_cli import _run_cli, _write_fixture
from test_stage1_phase_bridge import report as phase_report

FROZEN = {"as_of": "2026-12-22", "boundaries": {"train_end": "2024-06-01", "validation_end": "2024-09-01"},
          "configuration": {"features": ["area"], "audit_thresholds": {"group_overlap": 0.3}},
          "snapshot_sha256": "a" * 64, "timestamp_filter": {"rows": 400, "invalid_rows": 5, "error_rate": 0.0125}}


def _write(tmp_path: Path, name: str, data: dict, *, newline: str = "\n") -> Path:
    text = json.dumps(data, ensure_ascii=False, indent=2).replace("\n", newline)
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return path


def _pair(tmp_path: Path, *, dev_newline: str = "\n", recorded: str | None = None, **final_changes):
    dev = {**phase_report("development"), **FROZEN, "attempt": 1}
    dev_path = _write(tmp_path, "eval_run1.json", dev, newline=dev_newline)
    sha = recorded or hashlib.sha256(dev_path.read_bytes()).hexdigest()
    final = {**phase_report("final"), **FROZEN, "attempt": 1, "approved_development_attempt": 1,
             "approved_development_report_sha256": sha, "ledger_recorded": True, **final_changes}
    return dev_path, _write(tmp_path, "eval_final.json", final)


def _check(tmp_path: Path, **kwargs):
    dev_path, final_path = _pair(tmp_path, **kwargs)
    runs = [check.summarize(dev_path), check.summarize(final_path)]
    check.cross_check(runs)
    return runs[1]


class TestApprovalCrossCheck:
    def test_matching_pair_has_no_problems(self, tmp_path):
        final = _check(tmp_path)
        assert final.problems == [] and not any("해시" in item for item in final.warnings)

    def test_edited_development_file_is_caught(self, tmp_path):
        final = _check(tmp_path, recorded="b" * 64)
        assert any("해시가" in item for item in final.problems)

    @pytest.mark.parametrize("change,label", [
        ({"as_of": "2026-12-23"}, "as_of"),
        ({"boundaries": {"train_end": "x", "validation_end": "y"}}, "분할 경계"),
        ({"configuration": {"features": ["area", "floor"], "audit_thresholds": {}}}, "설정"),
        ({"snapshot_sha256": "c" * 64}, "스냅샷"),
    ])
    def test_frozen_items_must_match_the_approved_development(self, tmp_path, change, label):
        assert any(label in item for item in _check(tmp_path, **change).problems)

    def test_validation_metrics_must_match_the_approved_development(self, tmp_path):
        final = phase_report("final")
        final["models"]["linear"]["validation"]["r2"] = 0.5
        assert any("검증 지표" in item for item in _check(tmp_path, models=final["models"]).problems)

    def test_missing_development_file_is_a_warning_not_a_problem(self, tmp_path):
        _, final_path = _pair(tmp_path)
        run = check.summarize(final_path)
        check.cross_check([run])
        assert run.problems == [] and any("대조하지 못함" in item for item in run.warnings)

    def test_windows_line_endings_do_not_cause_a_false_alarm(self, tmp_path):
        crlf_dev = hashlib.sha256(json.dumps({**phase_report("development"), **FROZEN, "attempt": 1},
                                             ensure_ascii=False, indent=2).replace("\n", "\r\n").encode()).hexdigest()
        assert _check(tmp_path, dev_newline="\n", recorded=crlf_dev).problems == []

    def test_crlf_file_with_an_lf_recorded_hash_is_also_accepted(self, tmp_path):
        lf = hashlib.sha256(json.dumps({**phase_report("development"), **FROZEN, "attempt": 1},
                                       ensure_ascii=False, indent=2).encode()).hexdigest()
        assert _check(tmp_path, dev_newline="\r\n", recorded=lf).problems == []

    def test_digest_variants_cover_raw_lf_and_crlf(self):
        raw = b"a\r\nb\r\n"
        assert {hashlib.sha256(x).hexdigest() for x in (raw, b"a\nb\n", raw)} == set(check._digests(raw))


class TestTimestampFilterDisplay:
    def _run(self, tmp_path, info):
        data = {**phase_report("development"), **FROZEN, "attempt": 1}
        data["timestamp_filter"] = info
        return check.summarize(_write(tmp_path, "r.json", data))

    def test_line_shows_as_of_and_excluded_rows(self, tmp_path):
        line = check.timestamp_line(self._run(tmp_path, {"rows": 400, "invalid_rows": 5, "error_rate": 0.0125}))
        assert "2026-12-22" in line and "5/400" in line and "1.25%" in line

    def test_high_rate_is_warned_and_low_rate_is_not(self, tmp_path):
        high = self._run(tmp_path, {"rows": 100, "invalid_rows": 4, "error_rate": 0.04})
        low = self._run(tmp_path, {"rows": 400, "invalid_rows": 5, "error_rate": 0.0125})
        assert any("시점" in item for item in high.warnings)
        assert not any("시점" in item for item in low.warnings)

    @pytest.mark.parametrize("info", [{}, None, {"rows": "x"}, {"rows": 0, "invalid_rows": 0}, [], "bad"])
    def test_missing_or_malformed_info_is_ignored(self, tmp_path, info):
        run = self._run(tmp_path, info)
        assert check.timestamp_line(run) is None and not any("시점" in item for item in run.warnings)

    def test_legacy_report_without_the_field_is_still_read(self, tmp_path):
        data = {k: v for k, v in phase_report("development").items() if k != "timestamp_filter"}
        assert check.timestamp_line(check.summarize(_write(tmp_path, "r.json", data))) is None


class TestAgainstTheRealCli:
    @pytest.fixture
    def data_root(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ev, "model_registry",
                            lambda: {"linear": LinearRegression(), "tree": DecisionTreeRegressor(max_depth=4)})
        root = _write_fixture(tmp_path, n=400, id_pool=6000, noise=20000)
        rows = list(csv.reader((root / "trades.csv").open(encoding="utf-8-sig")))
        for index in (5, 50, 120):
            rows[index + 1][1] = "not-a-date"
        for index in (200, 300):
            rows[index + 1][1] = "2099-01-01"
        with (root / "trades.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            csv.writer(handle).writerows(rows)
        return root

    def _run(self, monkeypatch, root: Path):
        ledger = root.parent / "custodian" / "ledger.jsonl"
        dev, final = root.parent / "eval_run1.json", root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, root, dev, "--ledger", str(ledger)) in (0, 3)
        assert _run_cli(monkeypatch, root, final, "--phase", "final", "--approved-attempt", "1",
                        "--ledger", str(ledger)) in (0, 3)
        return dev, final

    def test_reports_from_the_real_evaluator_pass_the_cross_check(self, data_root, monkeypatch, capsys):
        dev, final = self._run(monkeypatch, data_root)
        capsys.readouterr()

        code = check.main([str(dev), str(final)])
        text = capsys.readouterr().out

        assert code in (0, 3)
        assert "불일치" not in text and "5/400" in text and "1.25%" in text
        assert not any("--ledger" in line for line in text.splitlines())

    def test_editing_the_development_report_after_the_fact_is_caught(self, data_root, monkeypatch, capsys):
        dev, final = self._run(monkeypatch, data_root)
        data = json.loads(dev.read_text(encoding="utf-8"))
        next(iter(data["models"].values()))["validation"]["r2"] = 0.99
        dev.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        capsys.readouterr()

        code = check.main([str(dev), str(final)])

        assert code == check.EXIT_NOT_PASS
        assert "## 불일치" in capsys.readouterr().out
