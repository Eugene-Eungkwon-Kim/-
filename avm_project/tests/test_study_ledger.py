"""scripts/study_ledger.py 검증: 저널 밖 장부가 저널 삭제로 인한 재시작을 막는지.

저널만으로는 `final.claim.json` 두 개를 지우거나 저널 폴더를 통째로 지우는 것을 알 수 없다
(LIMITATIONS §31). 장부는 같은 스냅샷에 대한 청구 기록을 저널 밖에 따로 남겨 대조한다.
"""
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from sklearn.dummy import DummyRegressor

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))

import real_data_eval as ev
import study_ledger as sl
from exceptions import DataValidationError
from test_real_data_holdout import fixture, frame


@pytest.fixture(autouse=True)
def _light_pipeline(monkeypatch):
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(ev, name, lambda *_, **__: [])
    monkeypatch.setattr(ev, "model_registry", lambda: {"dummy": DummyRegressor()})


def _ledger(tmp_path: Path) -> Path:
    return tmp_path / "custodian" / "ledger.jsonl"


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestRecording:
    def test_every_claim_is_recorded_with_hashes(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ev.run(**kw, ledger=ledger)
        ev.run(**kw, ledger=ledger)
        final = ev.run(**kw, phase="final", approved_attempt=2, ledger=ledger)

        rows = _lines(ledger)
        assert [(r["event"], r["number"]) for r in rows] == [
            ("development_claim", 1), ("development_claim", 2), ("final_claim", 2)]
        assert all(len(r["config_sha256"]) == 64 for r in rows)
        assert rows[2]["evidence_sha256"] == final["approved_development_report_sha256"]
        assert rows[0]["evidence_sha256"] is None
        assert len({r["dataset"] for r in rows}) == 1

    def test_report_says_whether_the_ledger_was_used(self, tmp_path):
        kw = fixture(tmp_path)
        assert ev.run(**kw)["ledger_recorded"] is False
        assert ev.run(**kw, ledger=_ledger(tmp_path))["ledger_recorded"] is True

    def test_run_without_ledger_writes_nothing(self, tmp_path):
        ev.run(**fixture(tmp_path))
        assert not _ledger(tmp_path).exists()


class TestDeletionIsDetected:
    def test_deleting_both_final_files_no_longer_reopens_the_final(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ev.run(**kw, ledger=ledger)
        ev.run(**kw, phase="final", approved_attempt=1, ledger=ledger)
        (kw["study_dir"] / "final.claim.json").unlink()
        (kw["study_dir"] / "final.report.json").unlink()

        with pytest.raises(DataValidationError, match="final_claim"):
            ev.run(**kw, phase="final", approved_attempt=1, ledger=ledger)
        assert not (kw["study_dir"] / "final.claim.json").exists()

    def test_deleting_the_whole_study_directory_is_detected(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ev.run(**kw, ledger=ledger)
        shutil.rmtree(kw["study_dir"])

        with pytest.raises(DataValidationError, match="journal is missing"):
            ev.run(**kw, ledger=ledger)
        assert not (kw["study_dir"] / "study.json").exists()

    def test_deleting_the_last_attempt_does_not_hand_the_slot_back(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ev.run(**kw, ledger=ledger)
        ev.run(**kw, ledger=ledger)
        for name in ("attempt-2.claim.json", "attempt-2.report.json"):
            (kw["study_dir"] / name).unlink()

        with pytest.raises(DataValidationError, match="development_claim 2"):
            ev.run(**kw, ledger=ledger)

    def test_intact_journal_continues_normally(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        for _ in range(3):
            ev.run(**kw, ledger=ledger)
        assert ev.run(**kw, phase="final", approved_attempt=3, ledger=ledger)["final_claim_consumed"]
        with pytest.raises(DataValidationError, match="consumed"):
            ev.run(**kw, phase="final", approved_attempt=3, ledger=ledger)


class TestPreflightInteraction:
    def test_input_error_before_a_claim_leaves_no_ledger_entry_and_no_journal(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        with pytest.raises(DataValidationError, match="Missing columns"):
            ev.run(**(kw | {"features": ["a", "no_such_column"]}), ledger=ledger)

        assert not ledger.exists()
        assert not (kw["study_dir"] / "study.json").exists()
        assert ev.run(**kw, ledger=ledger)["attempt"] == 1

    def test_failed_development_input_does_not_use_up_an_attempt_on_the_ledger(self, tmp_path):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ev.run(**kw, ledger=ledger)
        with pytest.raises(DataValidationError):
            ev.run(**(kw | {"features": ["a", "no_such_column"]}), ledger=ledger)

        assert [(r["event"], r["number"]) for r in _lines(ledger)] == [("development_claim", 1)]


class TestSafety:
    def test_other_snapshots_in_a_shared_ledger_do_not_interfere(self, tmp_path):
        ledger = _ledger(tmp_path)
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        first = fixture(tmp_path / "a")
        ev.run(**first, ledger=ledger)
        shutil.rmtree(first["study_dir"])

        second = fixture(tmp_path / "b", frame().assign(price=lambda d: d["price"] + 1))
        assert ev.run(**second, ledger=ledger)["attempt"] == 1

    @pytest.mark.parametrize("where", ["study_dir", "data_root"])
    def test_ledger_inside_journal_or_data_root_is_rejected(self, tmp_path, where):
        kw = fixture(tmp_path)
        inside = (kw["study_dir"] if where == "study_dir" else kw["data_root"]) / "ledger.jsonl"
        with pytest.raises(DataValidationError, match="outside"):
            ev.run(**kw, ledger=inside)

    def test_ledger_without_a_journal_is_rejected(self, tmp_path):
        kw = fixture(tmp_path) | {"study_dir": None}
        with pytest.raises(DataValidationError, match="requires a study journal"):
            ev.run(**kw, ledger=_ledger(tmp_path))

    @pytest.mark.parametrize("bad", ["not json", '{"schema": "other"}', '{"schema": "avm.stage1.ledger.v1"}'])
    def test_corrupt_ledger_fails_closed_before_any_claim(self, tmp_path, bad):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)
        ledger.parent.mkdir(parents=True)
        ledger.write_text(bad + "\n", encoding="utf-8")

        with pytest.raises(DataValidationError, match="corrupt"):
            ev.run(**kw, ledger=ledger)
        assert not list(kw["study_dir"].glob("attempt-*"))

    def test_unreadable_ledger_fails_closed_before_any_claim(self, tmp_path):
        kw = fixture(tmp_path)
        ledger = _ledger(tmp_path)
        ledger.mkdir(parents=True)

        with pytest.raises(DataValidationError, match="cannot be read"):
            ev.run(**kw, ledger=ledger)
        assert not list(kw["study_dir"].glob("attempt-*"))

    def test_failed_ledger_write_leaves_the_journal_claim_consumed(self, tmp_path, monkeypatch):
        kw, ledger = fixture(tmp_path), _ledger(tmp_path)

        def broken(_fd: int) -> None:
            raise OSError("disk full")

        # 저널 잠금(holdout_state)도 os.fsync 를 쓰므로 장부 모듈이 보는 os 만 바꾼다.
        monkeypatch.setattr(sl, "os", SimpleNamespace(fsync=broken))
        with pytest.raises(DataValidationError, match="never retry final"):
            ev.run(**kw, ledger=ledger)
        assert (kw["study_dir"] / "attempt-1.claim.json").exists()


class TestModuleFunctions:
    def test_dataset_id_ignores_the_column_mapping_but_not_the_snapshot(self):
        assert sl.dataset_id("a" * 64, "", "trades") == sl.dataset_id("a" * 64, "", "trades")
        assert sl.dataset_id("a" * 64, "", "trades") != sl.dataset_id("b" * 64, "", "trades")
        assert sl.dataset_id("a" * 64, "t1", "trades") != sl.dataset_id("a" * 64, "t2", "trades")

    def test_digest_is_order_independent(self):
        assert sl.digest({"a": 1, "b": 2}) == sl.digest({"b": 2, "a": 1})
