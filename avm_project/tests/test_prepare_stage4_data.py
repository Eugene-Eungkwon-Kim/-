"""prepare_stage4_data: 미확정 월과 표본 부족이면 평가 명령을 내지 않는다. 합성 데이터만 쓴다."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import prepare_stage4_data as prepare


def _root(tmp_path: Path) -> Path:
    """2025년 거래를 만들고 원본 월 파일도 둔다(mtime 이 지금이라 확정 상태)."""
    root = tmp_path / "loan4u_avm_data"
    raw = root / "rtms_stage1" / "raw"
    raw.mkdir(parents=True)
    rows = []
    for month in range(1, 13):
        (raw / f"11680_2025{month:02d}.csv").write_text("price\n", encoding="utf-8")
        rows.append({"price": 1000 * month, "trade_date": f"2025-{month:02d}-10",
                     "complex_id": "11680|동|단지", "area": 10.0, "floor": 3, "build_year": 2000})
    pd.DataFrame(rows).to_csv(root / "rtms_stage1" / "trades.csv", index=False)
    return root


def _run(root: Path, *extra: str) -> int:
    return prepare.main(["--data-root", str(root), "--start-month", "202501", "--test-start", "2025-11-01", "--end-month", "202512", *extra])


def test_ready_prints_command(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert _run(_root(tmp_path), "--min-test-rows", "2") == prepare.EXIT_OK
    out = capsys.readouterr().out
    assert "--log-target --test-start 2025-11-01" in out and "cx_rel" in out
    assert "--audit-threshold group_overlap=1.00" in out


def test_too_few_test_rows(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert _run(_root(tmp_path), "--min-test-rows", "3") == prepare.EXIT_SCHEMA
    assert "평가 명령" not in capsys.readouterr().out


def test_unsettled_month_stops_before_building(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "rtms_stage1" / "raw" / "11680_202512.csv").unlink()
    assert _run(root) == prepare.EXIT_SCHEMA
    assert not (root / "rtms_stage3").exists()


def test_missing_training_month_stops_before_building(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "rtms_stage1" / "raw" / "11680_202503.csv").unlink()
    assert _run(root) == prepare.EXIT_SCHEMA
    assert not (root / "rtms_stage3").exists()


def test_start_month_after_test_start_is_rejected(tmp_path: Path) -> None:
    assert _run(_root(tmp_path), "--start-month", "202512") == prepare.EXIT_INPUT


def test_bad_month_argument(tmp_path: Path) -> None:
    assert _run(_root(tmp_path), "--end-month", "202501") == prepare.EXIT_INPUT
