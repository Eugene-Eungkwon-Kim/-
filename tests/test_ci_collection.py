"""수집·probe 가 시크릿 부재와 수집 실패를 성공으로 표시하지 않는지."""

import os
import re

import pytest

from workflow_steps import WORKFLOWS, bash, needs_bash, step_script


@needs_bash
@pytest.mark.parametrize("workflow", ["collect_monthly.yml", "rtms_live_probe.yml"])
def test_missing_secret_fails_the_run(tmp_path, workflow):
    script = step_script(workflow, "Check secret is registered")

    assert bash(script, tmp_path, KEY="").returncode == 2
    assert bash(script, tmp_path, KEY="dummy").returncode == 0


@needs_bash
@pytest.mark.parametrize("code", [0, 2, 3])
def test_collector_exit_code_survives_the_log_pipe(tmp_path, code):
    script = re.sub(r"\$\{\{.*?\}\}", "1", step_script("collect_monthly.yml", "Collect all 4"))
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/sh\nexit {code}\n")
    fake.chmod(0o755)

    done = bash(script, tmp_path, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    assert done.returncode == code


def test_no_workflow_uses_a_retired_artifact_action():
    for path in WORKFLOWS.glob("*.yml"):
        assert not re.search(r"(upload|download)-artifact@v[123]\b", path.read_text(encoding="utf-8")), path
