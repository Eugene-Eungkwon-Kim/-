"""stage1_doctor: 막는 원인을 정확히 가리키고, 데이터 값과 인증 정보를 출력하지 않는지."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import stage1_doctor as doctor


def _db(path: Path, table: str, columns: list[str], value: str = "SECRET-VALUE") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute(f'CREATE TABLE "{table}" ({", ".join(f"{c} TEXT" for c in columns)})')
        conn.execute(f'INSERT INTO "{table}" VALUES ({", ".join("?" * len(columns))})', [value] * len(columns))
    conn.close()


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "loan4u_avm_data"
    folder.mkdir()
    return folder


def test_trade_table_is_reported_as_usable_without_values(root):
    _db(root / "mart" / "rtms.db", "trades", ["dealAmount", "contract_date", "complex_id"])

    lines, blockers = doctor.check_data(str(root))

    assert blockers == []
    assert any("[완전] mart/rtms.db :: trades (1행)" in line for line in lines)
    assert "SECRET-VALUE" not in "\n".join(lines)


def test_auction_only_data_is_a_blocker(root):
    _db(root / "npl_avm.db", "auction_results", ["낙찰금액", "sale_date", "address"])

    lines, blockers = doctor.check_data(str(root))

    assert any("§6-1" in item for item in blockers)
    assert any("경매계열" in line for line in lines)


def test_trade_table_inside_an_npl_named_file_is_still_usable(root):
    _db(root / "npl_avm.db", "rtms_trades", ["price", "trade_date", "complex_id"])

    assert doctor.check_data(str(root))[1] == []


def test_missing_data_root_is_a_blocker(tmp_path):
    lines, blockers = doctor.check_data(str(tmp_path / "nowhere"))

    assert blockers == ["§6-1 데이터 루트를 찾지 못함"] and "없음" in lines[0]


def test_unreadable_file_is_listed_not_fatal(root):
    (root / "broken.db").write_bytes(b"not a database")
    _db(root / "rtms.db", "trades", ["price", "trade_date", "complex_id"])

    lines, blockers = doctor.check_data(str(root))

    assert blockers == [] and any("읽기 실패 broken.db" in line for line in lines)


def test_csv_header_in_cp949_is_recognised(root):
    (root / "trades.csv").write_bytes("거래금액,계약일,단지ID\n1,2,3\n".encode("cp949"))

    assert doctor.check_data(str(root))[1] == []


def test_journal_counts_attempts_and_ledger(tmp_path):
    study = tmp_path / "avm_work" / "stage1-study"
    study.mkdir(parents=True)
    (study / "attempt-1.claim.json").write_text("{}")

    assert doctor.check_journal(tmp_path) == "저널: 개발 시도 1/3, 최종 없음, 장부 없음"


def test_credentials_in_remote_url_are_hidden():
    assert doctor.redact_url("https://user:ghp_token@github.com/o/r") == "https://***@github.com/o/r"


def test_push_failure_is_a_blocker(monkeypatch, tmp_path):
    def fake_git(*args, cwd):
        return (128, "fatal: Authentication failed") if args[0] == "push" else (0, "main")

    monkeypatch.setattr(doctor, "_git", fake_git)

    lines, blockers = doctor.check_git(tmp_path)

    assert blockers == ["git 푸시 불가"] and "Authentication failed" in lines[1]


def test_main_exit_code_follows_blockers(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "diagnose", lambda *_: (["진단: 시작 가능"], []))
    assert doctor.main([]) == doctor.EXIT_OK
    monkeypatch.setattr(doctor, "diagnose", lambda *_: (["진단: x"], ["x"]))
    assert doctor.main([]) == doctor.EXIT_BLOCKED
    assert "진단: x" in capsys.readouterr().out


def test_runs_without_pandas_and_names_it(tmp_path):
    """패키지가 없을 때가 진단이 가장 필요한 때다."""
    script = Path(doctor.__file__)
    code = ("import runpy, sys; sys.modules['pandas'] = None; "
            f"sys.path.insert(0, {str(script.parent)!r}); sys.argv = ['x', '--data-root', {str(tmp_path)!r}]; "
            f"runpy.run_path({str(script)!r}, run_name='__main__')")

    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", "HOME": str(tmp_path)}, timeout=120)

    assert done.returncode == doctor.EXIT_BLOCKED, done.stderr
    assert "없는 패키지: pandas" in done.stdout and "Traceback" not in done.stderr


def test_many_csv_files_do_not_hide_the_database(root, monkeypatch):
    real_walk = os.walk

    def name_order(top):
        for folder, dirs, names in real_walk(top):
            dirs.sort()
            yield folder, dirs, names

    monkeypatch.setattr(doctor.os, "walk", name_order)
    (root / "a_logs").mkdir()
    for number in range(doctor.MAX_CSV_FILES + 5):
        (root / "a_logs" / f"log_{number:03d}.csv").write_text("id,note\n1,x\n", encoding="utf-8")
    _db(root / "z_db" / "rtms.db", "trades", ["price", "trade_date", "complex_id"])

    lines, blockers = doctor.check_data(str(root))

    assert blockers == []
    assert f"CSV {doctor.MAX_CSV_FILES}개만 점검" in lines[0]


def test_headerless_csv_never_prints_its_first_row(root):
    (root / "memo.csv").write_text("12000,2025-01-03,서울 아파트 감정가 메모,010-0000-0000\n", encoding="utf-8")

    output = "\n".join(doctor.check_data(str(root))[0])

    assert "감정가" in output
    assert not any(value in output for value in ("서울", "메모", "12000", "010-0000"))


def test_collector_raw_pieces_are_not_listed(root):
    """수집기의 월별 원본 조각은 trades.csv 로 합쳐지므로 후보도, 200개 한도 대상도 아니다."""
    header = "price,trade_date,complex_id\n1,2025-01-01,a\n"
    raw = root / "rtms_stage1" / "raw"
    raw.mkdir(parents=True)
    for month in range(1, 13):
        (raw / f"11680_2025{month:02d}.csv").write_text(header, encoding="utf-8")
    (root / "rtms_stage1" / "trades.csv").write_text(header, encoding="utf-8")
    (root / "raw").mkdir()
    (root / "raw" / "other.csv").write_text(header, encoding="utf-8")

    listed = "\n".join(doctor.check_data(str(root))[0])

    assert "데이터 파일 2개" in listed and "rtms_stage1/raw/" not in listed
    assert "raw/other.csv" in listed


@pytest.fixture
def no_keys(monkeypatch):
    for name in doctor.KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(doctor, "check_git", lambda _: ([], []))


def test_missing_trade_table_is_not_a_blocker_when_collection_is_ready(root, tmp_path, no_keys):
    _db(root / "npl_avm.db", "auction_results", ["낙찰금액", "sale_date", "address"])
    env = tmp_path / "repo" / "avm_project" / ".env"
    env.parent.mkdir(parents=True)
    env.write_text("DATAGOVKR_DECODING_KEY=SECRET-KEY\n", encoding="utf-8")

    lines, blockers = doctor.diagnose(str(root), tmp_path / "repo", tmp_path)

    assert blockers == [] and any("직접 수집 가능" in line for line in lines)
    assert "SECRET-KEY" not in "\n".join(lines)


def test_missing_trade_table_without_a_key_names_what_to_add(root, tmp_path, no_keys):
    _db(root / "npl_avm.db", "auction_results", ["낙찰금액", "sale_date", "address"])
    blockers = doctor.diagnose(str(root), tmp_path, tmp_path)[1]

    assert len(blockers) == 1 and "§6-1" in blockers[0] and "DATAGOVKR_DECODING_KEY" in blockers[0]


def test_runs_without_requests_and_names_it(tmp_path):
    """requests 는 지침서 §3 설치 목록에 없다. 없어도 진단은 끝까지 돌고 이름을 알려야 한다."""
    folder = tmp_path / "loan4u_avm_data"
    _db(folder / "npl_avm.db", "auction_results", ["낙찰금액", "sale_date", "address"])
    script = Path(doctor.__file__)
    code = ("import runpy, sys; sys.modules['requests'] = None; "
            f"sys.path.insert(0, {str(script.parent)!r}); sys.argv = ['x', '--data-root', {str(folder)!r}]; "
            f"runpy.run_path({str(script)!r}, run_name='__main__')")

    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", "HOME": str(tmp_path)}, timeout=120)

    assert done.returncode == doctor.EXIT_BLOCKED, done.stderr
    assert "requests 패키지" in done.stdout and "Traceback" not in done.stderr
