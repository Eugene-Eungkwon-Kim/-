"""phase14_kr_threshold_checker: 합격선(MAPE<10.5%, R²>0.84) 미달이면 배포를 막아야 한다."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from phase14_kr_threshold_checker import check_thresholds, main


def _metrics(mape: float, r2: float) -> dict:
    return {"mape": mape, "r2": r2}


def _write_model(directory: Path, model_id: str, mape: float, r2: float) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"model_id": model_id, "scope": "regional", "region": "Seoul", "n_samples": 100,
               "performance": {"test_mape": mape, "test_r2": r2}}
    (directory / f"{model_id}_metadata.json").write_text(json.dumps(payload), encoding="utf-8")


def _run(tmp_path: Path) -> tuple[int, dict]:
    out = tmp_path / "check.json"
    code = main(["--models-dir", str(tmp_path / "models"), "--output", str(out)])
    return code, json.loads(out.read_text(encoding="utf-8"))["summary"]


def test_passing_models_are_approved(tmp_path):
    _write_model(tmp_path / "models", "good", 0.05, 0.95)

    code, summary = _run(tmp_path)

    assert code == 0 and summary["deployment_approved"] is True


def test_one_failing_model_blocks_deployment(tmp_path):
    _write_model(tmp_path / "models", "good", 0.05, 0.95)
    _write_model(tmp_path / "models", "bad", 0.788, 0.41)

    code, summary = _run(tmp_path)

    assert code == 3 and summary["deployment_approved"] is False
    assert summary["passed"] == 1 and summary["failed"] == 1


@pytest.mark.parametrize("mape,r2", [(0.105, 0.95), (0.05, 0.84), (float("nan"), 0.95), (0.05, float("nan"))])
def test_boundary_and_nan_metrics_fail(mape, r2):
    results = check_thresholds({"m": _metrics(mape, r2)})

    assert results["summary"]["deployment_approved"] is False


def test_no_models_is_not_approved(tmp_path):
    (tmp_path / "models").mkdir()

    code, summary = _run(tmp_path)

    assert code == 3 and summary["deployment_approved"] is False


def test_missing_models_dir_fails(tmp_path):
    assert main(["--models-dir", str(tmp_path / "absent"), "--output", str(tmp_path / "o.json")]) == 3
