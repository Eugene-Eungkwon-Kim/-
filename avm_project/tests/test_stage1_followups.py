"""강제 종료 뒤 잠금 복구, 해석 실패 거래, 해제·중복 집계, 감사 기준 학습 재사용."""
import contextlib
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import GradientBoostingRegressor

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import collect_stage1_rtms as collector
import count_cancelled_duplicates as counts
import stage1_doctor as doctor
import table_sources
import leakage_audit
from app.integrations.korea_api import KoreaLandAPI
from exceptions import DataValidationError
from holdout_state import LOCK_MARKER, Study, study_lock

HOLDER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from holdout_state import study_lock
with study_lock(Path(sys.argv[2])):
    print("held", flush=True)
    time.sleep(120)
"""


@contextlib.contextmanager
def _holder(directory: Path):
    process = subprocess.Popen([sys.executable, "-c", HOLDER, str(ROOT / "scripts"), str(directory)],
                               stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "held"
        yield process
    finally:
        process.kill()
        process.wait(timeout=30)


def test_a_live_holder_blocks_and_a_killed_one_does_not(tmp_path):
    with _holder(tmp_path) as process:
        with pytest.raises(DataValidationError, match="locked"):
            with study_lock(tmp_path):
                pass
        process.kill()
        process.wait(timeout=30)
        with study_lock(tmp_path):
            pass


def test_lock_file_starts_with_its_marker_and_can_be_taken_again(tmp_path):
    for _ in range(2):
        with study_lock(tmp_path):
            pass

    assert (tmp_path / "study.lock").read_bytes() == LOCK_MARKER


@pytest.mark.parametrize("content", [b"Evaluation in progress; stale lock requires custodian review.\n", b""])
def test_a_lock_left_by_the_old_version_is_not_recovered(tmp_path, content):
    (tmp_path / "study.lock").write_bytes(content)

    with pytest.raises(DataValidationError, match="custodian"):
        with study_lock(tmp_path):
            pass
    assert (tmp_path / "study.lock").read_bytes() == content


def test_orphaned_claim_stays_consumed_and_is_marked(tmp_path):
    identity = {"code": "x"}
    with study_lock(tmp_path):
        Study(tmp_path, identity, final=False).claim_development({})
    with study_lock(tmp_path):
        number = Study(tmp_path, identity, final=False).claim_development({})

    assert number == 2
    assert json.loads((tmp_path / "attempt-1.abort.json").read_text())["error_type"] == "ProcessEnded"


def _item(day: int = 5, price: str = "50,000") -> str:
    return (f"<item><거래금액>{price}</거래금액><전용면적>80</전용면적><아파트>a</아파트><년>2023</년>"
            f"<월>3</월><일>{day}</일><층>3</층><건축년도>2000</건축년도></item>")


def _parse(items: list[str]):
    api = KoreaLandAPI(api_key="x")
    body = f"<response><header><resultCode>00</resultCode></header><body><items>{''.join(items)}</items></body></response>"
    return api, api._parse_xml(body, "11680", "아파트")


def test_unreadable_items_are_counted():
    api, records = _parse([_item()] * 6 + [_item(price="5만")] * 4)

    assert len(records) == 6 and api.unreadable_items == 4


@pytest.mark.parametrize("bad,stored", [(0, True), (2, True), (3, False)])
def test_unit_with_many_unreadable_items_is_not_stored(tmp_path, bad, stored):
    records = _parse([_item()] * 20)[1]
    path = tmp_path / "unit.csv"

    assert collector.store_unit(path, records, "u", bad) is stored
    assert path.exists() is stored


def test_invalid_day_is_excluded_instead_of_moved_to_the_first(tmp_path):
    path = tmp_path / "unit.csv"

    assert collector.store_unit(path, _parse([_item()] * 5 + [_item(day=40)])[1], "u")

    assert "2023-03-01" not in path.read_text(encoding="utf-8")


def _database(path: Path, fmt: str) -> Path:
    duckdb = pytest.importorskip("duckdb") if fmt == "duckdb" else sqlite3
    connection = duckdb.connect(str(path))
    connection.execute('CREATE TABLE t (price INTEGER, "해제여부" VARCHAR, cdeal_day VARCHAR)')
    for row in [(1, None, None), (1, None, None), (2, "O", "26.01.02"), (3, "", "26.02.03"), (4, " o ", None)]:
        connection.execute("INSERT INTO t VALUES (?, ?, ?)", row)
    connection.commit()
    connection.close()
    return path


@pytest.mark.parametrize("fmt", ["sqlite", "duckdb"])
def test_cancelled_and_identical_rows_are_counted_without_writing(tmp_path, fmt):
    path = _database(tmp_path / "t.db", fmt)
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    result = counts.inspect(path, "t")

    assert result["rows"] == 5 and result["extra_identical_rows"] == 1
    assert result["cancel_columns"] == {"해제여부": {"filled": 2, "flag_O": 2}, "cdeal_day": {"filled": 2, "flag_O": 0}}
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_shared_baseline_gives_identical_flags_with_fewer_fits(monkeypatch):
    rng = np.random.default_rng(3)
    X = pd.DataFrame(rng.normal(size=(120, 3)), columns=list("abc"))
    y, frame = X.a * 5 + rng.normal(size=120), X.assign(t=range(120))
    fits, real = [], GradientBoostingRegressor.fit
    monkeypatch.setattr(GradientBoostingRegressor, "fit", lambda self, *a, **k: fits.append(1) or real(self, *a, **k))

    def run(base):
        with contextlib.redirect_stdout(io.StringIO()):
            return (leakage_audit.audit_feature_dependence(X, y, 0.1, base_r2=base),
                    leakage_audit.audit_split_gap(frame, X, y, "t", -1.0, random_r2=base))

    separate, separate_fits = run(None), len(fits)
    fits.clear()
    shared = run(leakage_audit.cv_r2(X, y))

    assert shared == separate
    assert (separate_fits, len(fits)) == (26, 21)


@pytest.mark.parametrize("content,blocked", [(None, False), (LOCK_MARKER, False), (b"Evaluation in progress\n", True)])
def test_doctor_reports_a_lock_that_will_refuse_the_next_run(tmp_path, content, blocked):
    study = tmp_path / "avm_work" / "stage1-study"
    study.mkdir(parents=True)
    if content is not None:
        (study / "study.lock").write_bytes(content)

    assert bool(doctor.check_lock(tmp_path)) is blocked


def test_database_held_by_another_program_is_reported_not_crashed(tmp_path):
    duckdb = pytest.importorskip("duckdb")
    root = tmp_path / "loan4u_avm_data"
    root.mkdir()
    path = root / "held.duckdb"
    duckdb.connect(str(path)).execute("CREATE TABLE t (price INTEGER)").close()
    code = "import duckdb,sys,time\nc=duckdb.connect(sys.argv[1])\nprint('held',flush=True)\ntime.sleep(120)"
    holder = subprocess.Popen([sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(DataValidationError, match="열 수 없습니다"):
            table_sources.table_columns(path, "duckdb", "t")
        assert any("읽기 실패 held.duckdb" in line for line in doctor.check_data(str(root))[0])
    finally:
        holder.kill()
        holder.wait(timeout=30)
