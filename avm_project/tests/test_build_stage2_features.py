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
