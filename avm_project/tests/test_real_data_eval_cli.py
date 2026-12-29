"""real_data_eval.py의 CLI 진입점(main()) 종단 검증.

지금까지 evaluate_model/gate 단위 테스트(test_real_data_eval.py)와
Manifest 계약 단위 테스트(test_real_data_contract.py)는 있었지만,
`--data-root`부터 `--out`까지 실제 argparse 경로로 전체가 맞물려
도는지 확인하는 테스트가 없었다 — docs/PC_REAL_DATA_RUN.md의 예시
명령이 실제로 동작하는지는 PC에서 실데이터로 처음 돌려봐야 알 수
있었다는 뜻이다. 여기서는 합성 데이터로 그 전체 경로(Manifest 로딩 →
검증 → 시간순 분할 → 누수 감사 → 7개 모델 학습·평가 → 보고서 저장)를
미리 검증한다.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from real_data_eval import main


def _write_fixture(root: Path, *, n: int, id_pool: int, noise: float) -> Path:
    data_root = root / "loan4u_avm_data"
    data_root.mkdir()
    rng = np.random.default_rng(7)

    area = rng.uniform(40, 150, n)
    floor = rng.integers(1, 25, n)
    build_year = rng.integers(1990, 2023, n)
    price = 30000 + area * 150 + floor * 40 + rng.normal(0, noise, n)
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    complex_id = [f"C{c}" for c in rng.integers(0, id_pool, n)]

    df = pd.DataFrame({
        "거래금액": price.round(0).astype(int),
        "계약일": dates.strftime("%Y-%m-%d"),
        "단지ID": complex_id,
        "전용면적": area.round(1),
        "층": floor,
        "건축년도": build_year,
    })
    df.to_csv(data_root / "trades.csv", index=False, encoding="utf-8-sig")

    manifest = {
        "schema": "avm.real-data.manifest.v1",
        "tables": [{
            "name": "trades", "path": "trades.csv", "encoding": "utf-8-sig",
            "columns": {
                "거래금액": "price", "계약일": "trade_date", "단지ID": "complex_id",
                "전용면적": "area", "층": "floor", "건축년도": "build_year",
            },
            "dtypes": {
                "price": "numeric", "trade_date": "datetime",
                "area": "numeric", "floor": "numeric", "build_year": "numeric",
            },
        }],
    }
    manifest_path = data_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return data_root


def _run_cli(monkeypatch, data_root: Path, out: Path, *extra: str) -> int:
    argv = [
        "real_data_eval.py",
        "--data-root", str(data_root),
        "--manifest", str(data_root / "manifest.json"),
        "--table", "trades", "--target", "price", "--time-col", "trade_date",
        "--key-cols", "complex_id", "--features", "area", "floor", "build_year",
        "--study-dir", str(data_root.parent / "study"), "--out", str(out), *extra,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    return main()


class TestRealDataEvalCli:
    def test_full_path_scores_models_when_data_is_clean(self, tmp_path, monkeypatch):
        """현실적인 노이즈 수준(낮은 상관, 큰 ID 풀)이면 누수 없이 7개 모델까지 채점된다."""
        data_root = _write_fixture(tmp_path, n=400, id_pool=6000, noise=25000)
        out = tmp_path / "eval_report.json"

        code = _run_cli(monkeypatch, data_root, out)

        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["leakage"]["flags"] == []
        assert report["gate"]["test_opened"] is False
        assert set(report["models"]) == {
            "linear", "decision_tree", "random_forest",
            "gradient_boosting", "xgboost", "lightgbm", "voting",
        }
        for scores in report["models"].values():
            assert "test" not in scores
            assert set(scores["validation"]) == {"r2", "mape", "mae", "discrepancy", "median_discrepancy"}
        assert code in (0, 3)
        final_out = tmp_path / "final_report.json"
        code = _run_cli(monkeypatch, data_root, final_out, "--phase", "final", "--approved-attempt", "1")
        final = json.loads(final_out.read_text(encoding="utf-8"))
        assert final["gate"]["test_opened"] is True
        assert set(final["models"]) == set(report["models"])
        assert all("test" in score for score in final["models"].values())
        assert all(final["models"][name]["validation"] == report["models"][name]["validation"]
                   for name in final["models"])
        assert code in (0, 3)
        assert _run_cli(monkeypatch, data_root, tmp_path / "repeat.json", "--phase", "final",
                        "--approved-attempt", "1") == 75
        assert not (tmp_path / "repeat.json").exists()

    def test_group_leakage_blocks_the_test_set(self, tmp_path, monkeypatch):
        """같은 단지가 분할 전체에 반복되면(ID 풀이 작으면) 테스트셋을 열지 않고 종료한다."""
        data_root = _write_fixture(tmp_path, n=300, id_pool=60, noise=3000)
        out = tmp_path / "eval_report.json"

        code = _run_cli(monkeypatch, data_root, out)

        report = json.loads(out.read_text(encoding="utf-8"))
        assert code == 3
        assert report["gate"] == {
            "passed": False, "reasons": ["LEAKAGE_SUSPECTED"], "test_opened": False, "provisional": False,
        }
        assert report["models"] == {}

    def test_rejects_manifest_table_outside_data_root(self, tmp_path, monkeypatch):
        data_root = _write_fixture(tmp_path, n=50, id_pool=500, noise=25000)
        outside = tmp_path / "outside.csv"
        outside.write_text((data_root / "trades.csv").read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
        manifest = json.loads((data_root / "manifest.json").read_text(encoding="utf-8"))
        manifest["tables"][0]["path"] = str(outside)
        (data_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        out = tmp_path / "eval_report.json"

        code = _run_cli(monkeypatch, data_root, out)

        assert code == 75
        assert not out.exists()

    def test_new_options_are_frozen_between_development_and_final(self, tmp_path, monkeypatch):
        """--log-target, --test-start 는 저널에 고정되어 최종에서 달라지면 거부된다."""
        data_root = _write_fixture(tmp_path, n=400, id_pool=6000, noise=8000)
        audit = ("--audit-threshold", "dependence=10", "split_gap=10")
        options = ("--log-target", "--test-start", "2024-11-01", *audit)
        out = tmp_path / "dev.json"
        assert _run_cli(monkeypatch, data_root, out, *options) in (0, 3)
        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["leakage"]["flags"] == []
        assert report["configuration"]["log_target"] is True
        assert report["boundaries"]["validation_end"].startswith("2024-10-31")
        final = ("--phase", "final", "--approved-attempt", "1")
        assert _run_cli(monkeypatch, data_root, tmp_path / "changed.json", *final, *options[1:]) == 75  # log_target 만 뺌
        assert _run_cli(monkeypatch, data_root, tmp_path / "final.json", *final, *options) in (0, 3)
