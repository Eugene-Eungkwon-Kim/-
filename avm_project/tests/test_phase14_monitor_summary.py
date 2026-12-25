"""phase14_monitor: 변환기의 실제 출력을 읽어 요약하고 SLA 를 판정한다. 빈 결과는 실패해야 한다."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from phase14_monitor import check_sla, summarize_reports


def _report(directory: Path, name: str, status: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    model = "output/models/" + name.replace("_conversion_report.json", ".pkl")
    (directory / name).write_text(json.dumps({"model": model, "status": status}), encoding="utf-8")


def _summary(tmp_path: Path) -> tuple[int, dict]:
    out = tmp_path / "summary.json"
    code = summarize_reports(str(tmp_path / "reports"), str(out))
    return code, json.loads(out.read_text(encoding="utf-8"))


def test_reads_the_filenames_the_converter_writes(tmp_path):
    _report(tmp_path / "reports" / "a", "br_production_v1.0_conversion_report.json", "PASS")

    code, summary = _summary(tmp_path)

    assert code == 0 and summary["overall_status"] == "PASS" and list(summary["models"]) == ["BR"]


def test_no_reports_is_a_failure_not_a_pass(tmp_path):
    (tmp_path / "reports").mkdir()

    code, summary = _summary(tmp_path)

    assert code == 1 and summary["overall_status"] == "FAIL" and summary["models"] == {}


def test_sla_with_no_models_fails(tmp_path):
    path = tmp_path / "summary.json"
    path.write_text(json.dumps({"models": {}}), encoding="utf-8")

    assert check_sla(str(path), 5.0) == 1


@pytest.mark.parametrize("latency, expected", [(0.67, 0), (12.0, 1), (None, 1)])
def test_sla_uses_the_latency_the_converter_measured(tmp_path, latency, expected):
    validation = {} if latency is None else {"onnx_single_latency_ms": latency}
    path = tmp_path / "summary.json"
    path.write_text(json.dumps({"models": {"BR": {"validation": validation}}}), encoding="utf-8")

    assert check_sla(str(path), 5.0) == expected
