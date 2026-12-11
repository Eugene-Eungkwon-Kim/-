"""scripts/inspect_columns.py 검증 (합성 CSV)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import inspect_columns as ic
from exceptions import DataValidationError

ROWS = [
    ("서울 강남", "12,500", "00123", "2023-01-15", "", "84.9"),
    ("서울 강남", "9,800", "00123", "2023-02-20", "", "59.0"),
    ("서울 송파", "15,000", "00456", "2023-03-05", "", "114.2"),
    ("서울 송파", "7,300", "00456", "2023-04-11", "해제", "45.5"),
]
HEADER = "단지명,거래금액,필지,계약일,해제사유,전용면적"


def _csv(path: Path, encoding: str = "cp949", rows=ROWS) -> Path:
    text = HEADER + "\n" + "\n".join(",".join(f'"{c}"' if "," in c else c for c in row) for row in rows) + "\n"
    path.write_bytes(text.encode(encoding))
    return path


def _by_name(profiles: list[ic.ColumnProfile]) -> dict[str, ic.ColumnProfile]:
    return {item.name: item for item in profiles}


def test_cp949_is_detected_automatically(tmp_path: Path) -> None:
    profiles, encoding, rows, truncated = ic.inspect_file(_csv(tmp_path / "a.csv"))
    assert encoding == "cp949"
    assert rows == 4 and not truncated
    assert "단지명" in _by_name(profiles)


def test_utf8_is_preferred_when_valid(tmp_path: Path) -> None:
    _, encoding, _, _ = ic.inspect_file(_csv(tmp_path / "a.csv", "utf-8-sig"))
    assert encoding == "utf-8-sig"


def test_thousands_commas_are_flagged_and_still_numeric(tmp_path: Path) -> None:
    price = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv"))[0])["거래금액"]
    assert price.inferred_type == "numeric"
    assert "thousands_commas" in price.flags
    assert price.value_range == ["7300", "11150", "15000"]


def test_leading_zero_identifier_is_flagged(tmp_path: Path) -> None:
    parcel = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv"))[0])["필지"]
    assert "leading_zeros" in parcel.flags
    assert parcel.samples[0] == "00123"
    assert parcel.value_range == []


def test_datetime_and_plain_numeric(tmp_path: Path) -> None:
    profiles = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv"))[0])
    assert profiles["계약일"].inferred_type == "datetime"
    assert profiles["계약일"].value_range == ["2023-01-15", "2023-04-11"]
    assert profiles["전용면적"].inferred_type == "numeric"
    assert "thousands_commas" not in profiles["전용면적"].flags


def test_mostly_blank_column_reports_null_rate(tmp_path: Path) -> None:
    cancelled = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv"))[0])["해제사유"]
    assert cancelled.null_rate == pytest.approx(0.75)
    assert cancelled.samples == ["해제"]


def test_yyyymmdd_numbers_are_hinted_not_converted(tmp_path: Path) -> None:
    rows = [("a", "1", "1", d, "", "1") for d in ("20230115", "20230220", "20230305")]
    date = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv", rows=rows))[0])["계약일"]
    assert date.inferred_type == "numeric"
    assert "date_like_yyyymmdd" in date.flags


def test_all_blank_and_constant_columns(tmp_path: Path) -> None:
    rows = [("같음", "1", "1", "2023-01-01", "", "1"), ("같음", "2", "2", "2023-01-02", "", "2")]
    profiles = _by_name(ic.inspect_file(_csv(tmp_path / "a.csv", rows=rows))[0])
    assert profiles["해제사유"].inferred_type == "empty"
    assert "all_blank" in profiles["해제사유"].flags
    assert "constant" in profiles["단지명"].flags


def test_max_rows_marks_truncation(tmp_path: Path) -> None:
    _, _, rows, truncated = ic.inspect_file(_csv(tmp_path / "a.csv"), max_rows=2)
    assert rows == 2 and truncated


def test_no_samples_hides_values(tmp_path: Path) -> None:
    profiles = ic.inspect_file(_csv(tmp_path / "a.csv"), show_samples=False)[0]
    assert all(item.samples == [] for item in profiles)


def test_missing_file_and_empty_file_are_input_errors(tmp_path: Path) -> None:
    with pytest.raises(DataValidationError):
        ic.inspect_file(tmp_path / "none.csv")
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(DataValidationError):
        ic.inspect_file(empty)
    header_only = tmp_path / "header.csv"
    header_only.write_text(HEADER + "\n", encoding="utf-8")
    with pytest.raises(DataValidationError, match="데이터 행"):
        ic.inspect_file(header_only)


def test_undecodable_bytes_are_input_errors(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_bytes(b"a,b\n\xff\xfe\x00\x81,1\n")
    with pytest.raises(DataValidationError, match="디코딩"):
        ic.inspect_file(path, encoding="utf-8-sig")


def test_main_prints_and_writes_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "profile.json"
    monkeypatch.setattr(sys, "argv", ["inspect_columns.py", str(_csv(tmp_path / "a.csv")), "--json-out", str(out)])
    assert ic.main() == 0
    assert "[2] 거래금액" in capsys.readouterr().out
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["encoding"] == "cp949" and len(payload["columns"]) == 6


def test_main_returns_75_on_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["inspect_columns.py", str(tmp_path / "none.csv")])
    assert ic.main() == 75
