"""1단계 CLI 흐름 종단 검증: 개발 실행 → 최종 실행 → 점검 도구, 그리고 오용 경로의 거부.

저널 로직은 test_real_data_holdout.py 가 함수 호출로, 7개 모델 전체 경로는 test_real_data_eval_cli.py 가
이미 검증한다. 여기서는 PC 에서 실제로 치게 될 명령(argparse → 저널 → 보고서 파일)과 그 출력을
`stage1_report_check.py` 가 읽는 구간, 그리고 CLI 종료 코드(75)와 최종 청구의 소진 여부를 확인한다.
"""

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

EXIT_OK_OR_GATE = (0, 3)


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "model_registry",
                        lambda: {"linear": LinearRegression(), "tree": DecisionTreeRegressor(max_depth=4)})
    return _write_fixture(tmp_path, n=400, id_pool=6000, noise=25000)


def _study(data_root: Path) -> Path:
    return data_root.parent / "study"


def _develop(monkeypatch, data_root: Path, name: str) -> Path:
    out = data_root.parent / name
    assert _run_cli(monkeypatch, data_root, out) in EXIT_OK_OR_GATE
    return out


class TestFullFlow:
    def test_three_development_runs_then_one_final_are_readable_by_the_checker(self, data_root, monkeypatch, capsys):
        outs = [_develop(monkeypatch, data_root, f"eval_run{n}.json") for n in (1, 2, 3)]
        fourth = data_root.parent / "eval_run4.json"
        assert _run_cli(monkeypatch, data_root, fourth) == 75 and not fourth.exists()

        final = data_root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, data_root, final, "--phase", "final", "--approved-attempt", "3") in EXIT_OK_OR_GATE
        assert json.loads(final.read_text(encoding="utf-8"))["approved_development_attempt"] == 3

        capsys.readouterr()
        code = check.main([*map(str, outs), str(final)])
        text = capsys.readouterr().out

        assert code in EXIT_OK_OR_GATE
        assert all(path.name in text for path in (*outs, final))
        assert "DEVELOPMENT" in text and "최종" in text

        again = data_root.parent / "eval_final2.json"
        assert _run_cli(monkeypatch, data_root, again, "--phase", "final", "--approved-attempt", "3") == 75
        assert not again.exists()


class TestMisuseIsRejected:
    def test_final_before_any_development_is_rejected(self, data_root, monkeypatch):
        out = data_root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, data_root, out, "--phase", "final", "--approved-attempt", "1") == 75
        assert not out.exists()

    def test_final_without_approval_number_is_rejected(self, data_root, monkeypatch):
        _develop(monkeypatch, data_root, "eval_run1.json")
        out = data_root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, data_root, out, "--phase", "final") == 75
        assert not out.exists() and not (_study(data_root) / "final.claim.json").exists()

    def test_approval_number_on_a_development_run_is_rejected(self, data_root, monkeypatch):
        out = data_root.parent / "eval_run1.json"
        assert _run_cli(monkeypatch, data_root, out, "--approved-attempt", "1") == 75
        assert not out.exists()

    def test_approving_a_nonexistent_attempt_does_not_consume_the_final(self, data_root, monkeypatch):
        _develop(monkeypatch, data_root, "eval_run1.json")
        bad = data_root.parent / "eval_final_bad.json"
        assert _run_cli(monkeypatch, data_root, bad, "--phase", "final", "--approved-attempt", "2") == 75
        assert not bad.exists() and not (_study(data_root) / "final.claim.json").exists()

        good = data_root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, data_root, good, "--phase", "final", "--approved-attempt", "1") in EXIT_OK_OR_GATE

    @pytest.mark.parametrize("inside", ["study", "data_root"])
    def test_output_inside_journal_or_data_root_is_rejected(self, data_root, monkeypatch, inside):
        out = (_study(data_root) if inside == "study" else data_root) / "eval_run1.json"
        assert _run_cli(monkeypatch, data_root, out) == 75
        assert not out.exists()

    def test_existing_output_file_is_never_overwritten(self, data_root, monkeypatch):
        out = data_root.parent / "eval_run1.json"
        out.write_text("keep", encoding="utf-8")
        assert _run_cli(monkeypatch, data_root, out) == 75
        assert out.read_text(encoding="utf-8") == "keep"
        assert not _study(data_root).exists()


class TestJournalTamperDetection:
    def test_deleting_an_early_attempt_breaks_the_journal(self, data_root, monkeypatch, capsys):
        _develop(monkeypatch, data_root, "eval_run1.json")
        _develop(monkeypatch, data_root, "eval_run2.json")
        (_study(data_root) / "attempt-1.claim.json").unlink()

        capsys.readouterr()
        out = data_root.parent / "eval_run3.json"
        assert _run_cli(monkeypatch, data_root, out) == 75 and not out.exists()
        assert "Noncontinuous attempt journal" in capsys.readouterr().out

    def test_changing_the_source_snapshot_is_rejected_for_the_same_study(self, data_root, monkeypatch, capsys):
        _develop(monkeypatch, data_root, "eval_run1.json")
        with (data_root / "trades.csv").open("a", encoding="utf-8") as handle:
            handle.write("60000,2030-01-01,CX,80.0,3,2010\n")

        capsys.readouterr()
        out = data_root.parent / "eval_run2.json"
        assert _run_cli(monkeypatch, data_root, out) == 75 and not out.exists()
        assert "identity changed" in capsys.readouterr().out


class TestLedgerThroughTheCli:
    def _ledger(self, data_root: Path) -> Path:
        return data_root.parent / "custodian" / "ledger.jsonl"

    def test_deleting_the_final_claim_files_is_caught_when_a_ledger_is_used(self, data_root, monkeypatch, capsys):
        ledger = self._ledger(data_root)
        _run_cli(monkeypatch, data_root, data_root.parent / "eval_run1.json", "--ledger", str(ledger))
        final = data_root.parent / "eval_final.json"
        assert _run_cli(monkeypatch, data_root, final, "--phase", "final", "--approved-attempt", "1",
                        "--ledger", str(ledger)) in EXIT_OK_OR_GATE
        assert json.loads(final.read_text(encoding="utf-8"))["ledger_recorded"] is True

        (_study(data_root) / "final.claim.json").unlink()
        (_study(data_root) / "final.report.json").unlink()
        capsys.readouterr()
        again = data_root.parent / "eval_final2.json"
        assert _run_cli(monkeypatch, data_root, again, "--phase", "final", "--approved-attempt", "1",
                        "--ledger", str(ledger)) == 75
        assert not again.exists()
        assert "final_claim" in capsys.readouterr().out

    def test_ledger_is_optional(self, data_root, monkeypatch):
        out = data_root.parent / "eval_run1.json"
        assert _run_cli(monkeypatch, data_root, out) in EXIT_OK_OR_GATE
        assert json.loads(out.read_text(encoding="utf-8"))["ledger_recorded"] is False

    @pytest.mark.parametrize("place", ["study", "data_root", "output"])
    def test_ledger_in_a_forbidden_place_is_rejected(self, data_root, monkeypatch, place):
        out = data_root.parent / "eval_run1.json"
        ledger = {"study": _study(data_root) / "ledger.jsonl", "data_root": data_root / "ledger.jsonl",
                  "output": out}[place]
        assert _run_cli(monkeypatch, data_root, out, "--ledger", str(ledger)) == 75
        assert not out.exists()
