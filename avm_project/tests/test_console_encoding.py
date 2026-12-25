"""PC 미션의 도구는 출력이 cp949 파이프여도 죽지 않아야 한다(한국어 Windows)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"
sys.path.insert(0, str(Path(__file__).parent))

from test_stage1_phase_bridge import report as phase_report


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], env={**os.environ, "PYTHONIOENCODING": "cp949"},
                          capture_output=True, timeout=180)


@pytest.mark.parametrize("script", ["inspect_columns", "stage1_report_check", "stage1_doctor", "real_data_eval"])
def test_help_prints_on_a_cp949_pipe(script):
    result = _run(str(SCRIPTS / f"{script}.py"), "--help")

    assert result.returncode == 0, result.stderr[-800:]


def test_report_warnings_with_non_cp949_characters_do_not_crash(tmp_path):
    path = tmp_path / "eval_final.json"
    path.write_text(json.dumps(phase_report("final")), encoding="utf-8")

    result = _run(str(SCRIPTS / "stage1_report_check.py"), str(path))

    assert result.returncode == 0, result.stderr[-800:]
    assert "--ledger" in result.stdout.decode("cp949")
