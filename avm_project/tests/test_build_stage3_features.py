"""build_stage3_features: 단지 과거 상대 시세가 과거 창만 보는지, 산출물, 오류 코드."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import build_stage3_features as builder


def _frame() -> pd.DataFrame:
    rows = [("2022-05", "a", 100), ("2022-06", "a", 200), ("2022-07", "a", 300),
            ("2022-07", "b", 500), ("2024-07", "a", 400)]
    return pd.DataFrame([{"price": price, "trade_date": f"{month}-10", "complex_id": name,
                          "area": 1.0, "ref_ppa": 100.0} for month, name, price in rows])


def test_history_is_lagged_windowed_and_per_complex() -> None:
    out = builder.add_complex_features(_frame())
    assert out["cx_n"].tolist() == [0, 0, 1, 0, 2]
    assert out["cx_rel"].tolist() == [1.0, 1.0, 1.0, 1.0, 2.5]


def test_later_prices_do_not_change_earlier_rows() -> None:
    changed = _frame()
    changed.loc[changed.index >= 1, "price"] = 999999
    assert builder.add_complex_features(changed)["cx_rel"].iloc[2] == 1.0


def test_cli_and_error_codes(tmp_path: Path) -> None:
    assert builder.main(["--data-root", str(tmp_path)]) == builder.EXIT_INPUT
    (tmp_path / "rtms_stage2").mkdir()
    _frame().to_csv(tmp_path / "rtms_stage2" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(tmp_path)]) == builder.EXIT_OK
    assert {"cx_rel", "cx_n"} <= set(pd.read_csv(tmp_path / "rtms_stage3" / "trades.csv").columns)
    pd.DataFrame({"price": [1]}).to_csv(tmp_path / "rtms_stage2" / "trades.csv", index=False)
    assert builder.main(["--data-root", str(tmp_path)]) == builder.EXIT_SCHEMA
