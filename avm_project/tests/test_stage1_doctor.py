"""stage1_doctor: 막는 원인을 정확히 가리키고, 데이터 값과 인증 정보를 출력하지 않는지."""
import sqlite3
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
