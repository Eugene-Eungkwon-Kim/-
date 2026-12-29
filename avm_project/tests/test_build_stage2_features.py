"""build_stage2_features: 지수가 과거 창만 보는지, 산출물 구조, 오류 종료 코드."""
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import build_stage2_features as builder


def _frame(months: int = 8) -> pd.DataFrame:
    rows = [{"price": 1000 * month * 10, "trade_date": f"2022-{month:02d}-15",
             "complex_id": f"11680|동{month % 2}|단지", "area": 10.0, "floor": 3, "build_year": 2000}
            for month in range(1, months + 1)]
    return pd.DataFrame(rows)


def test_index_uses_only_months_two_to_four_before() -> None:
    ref = builder.reference_ppa(_frame())
    assert ref.iloc[:4].isna().all()
    assert ref.iloc[4] == 2000.0  # 5월: 1~3월 ㎡당 1000,2000,3000


def test_index_ignores_same_and_later_months() -> None:
    frame = _frame()
    changed = frame.copy()
    changed.loc[changed.index >= 3, "price"] = 999999999
    assert builder.reference_ppa(changed).iloc[4] == builder.reference_ppa(frame).iloc[4]


def test_dataset_and_manifest(tmp_path: Path) -> None:
    root = tmp_path / "loan4u_avm_data"
    (root / "rtms_stage1").mkdir(parents=True)
    _frame().to_csv(root / "rtms_stage1" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(root)]) == builder.EXIT_OK
    data = pd.read_csv(root / "rtms_stage2" / "trades.csv")
    manifest = json.loads((root / "rtms_stage2" / "manifest.json").read_text(encoding="utf-8"))
    assert len(data) == 4
    assert {"ref_ppa", "ref_value", "dong_00", "dong_01"} <= set(manifest["tables"][0]["columns"])


def test_error_codes(tmp_path: Path) -> None:
    assert builder.main(["--data-root", str(tmp_path)]) == builder.EXIT_INPUT
    (tmp_path / "rtms_stage1").mkdir()
    pd.DataFrame({"price": [1]}).to_csv(tmp_path / "rtms_stage1" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(tmp_path)]) == builder.EXIT_SCHEMA


def _complex_frame() -> pd.DataFrame:
    rows = []
    for month in range(1, 21):
        year, mon = 2022 + (month - 1) // 12, (month - 1) % 12 + 1
        for complex_id, base in (("11680|동0|가", 100.0), ("11680|동1|나", 300.0)):
            rows.append({"price": base * month * 10, "trade_date": f"{year}-{mon:02d}-10", "complex_id": complex_id,
                         "area": 10.0, "floor": 3, "build_year": 2000})
    return pd.DataFrame(rows)


def _cx(frame: pd.DataFrame) -> pd.DataFrame:
    return builder.complex_reference(frame, builder.reference_ppa(frame))


def test_complex_window_is_months_two_to_thirteen_before() -> None:
    frame = _complex_frame()
    target = frame.index[(frame["complex_id"] == "11680|동0|가") & (frame["trade_date"] == "2023-08-10")][0]
    cx = _cx(frame)
    # 2023-08 은 22번째 개월 번호. 창은 2022-07 ~ 2023-06 = 7..18번째 달, 가 단지 ㎡당 가격은 100*월*10/10
    expected = pd.Series([100.0 * month for month in range(7, 19)]).median()
    assert cx.loc[target, "cx_ref_n"] == 12
    assert cx.loc[target, "cx_ref_ppa"] == expected


def test_complex_reference_ignores_previous_month_and_later_trades() -> None:
    frame = _complex_frame()
    row = frame.index[(frame["complex_id"] == "11680|동0|가") & (frame["trade_date"] == "2023-04-10")][0]
    changed = frame.copy()
    later = pd.to_datetime(changed["trade_date"]) >= pd.Timestamp("2023-03-01")
    changed.loc[later, "price"] = 999999999
    assert _cx(changed).loc[row].equals(_cx(frame).loc[row])


def test_complex_reference_falls_back_to_market_when_no_own_history() -> None:
    frame = _complex_frame()
    frame.loc[len(frame)] = {"price": 77.0, "trade_date": "2023-04-20", "complex_id": "11680|동2|다",
                            "area": 10.0, "floor": 1, "build_year": 2010}
    market = builder.reference_ppa(frame)
    cx = builder.complex_reference(frame, market)
    new = frame.index[-1]
    assert cx.loc[new, "cx_ref_n"] == 0
    assert cx.loc[new, "cx_ref_ppa"] == market.loc[new]


def test_complex_dataset_has_no_missing_values_and_separate_output(tmp_path: Path) -> None:
    root = tmp_path / "loan4u_avm_data"
    (root / "rtms_stage1").mkdir(parents=True)
    _complex_frame().to_csv(root / "rtms_stage1" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(root), "--with-complex-ref"]) == builder.EXIT_OK
    data = pd.read_csv(root / builder.BUNDLE_OUTPUT / "trades.csv")
    assert {"cx_ref_ppa", "cx_ref_n", "cx_ref_value"} <= set(data.columns)
    assert not data.drop(columns=["trade_date", "complex_id"]).isna().any().any()
    assert not (root / builder.DEFAULT_OUTPUT).exists()


def test_existing_output_is_never_overwritten(tmp_path: Path) -> None:
    root = tmp_path / "loan4u_avm_data"
    (root / "rtms_stage1").mkdir(parents=True)
    _frame().to_csv(root / "rtms_stage1" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(root)]) == builder.EXIT_OK
    before = (root / builder.DEFAULT_OUTPUT / "trades.csv").read_bytes()
    assert builder.main(["--data-root", str(root)]) == builder.EXIT_INPUT
    assert (root / builder.DEFAULT_OUTPUT / "trades.csv").read_bytes() == before
