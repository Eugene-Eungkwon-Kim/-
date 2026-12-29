"""워크플로의 `run:` 블록을 꺼내 로컬 bash 로 실행하는 시험 도우미."""

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

needs_bash = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="bash 필요")


def step_script(workflow: str, name: str) -> str:
    """`- name:` 단계의 `run: |` 블록."""
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    step = text[text.index(f"- name: {name}"):]
    lines = step[step.index("run: |\n") + len("run: |\n"):].split("\n")
    indent = len(lines[0]) - len(lines[0].lstrip())
    body = []
    for line in lines:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body))


def bash(script: str, cwd: Path, **env: str) -> subprocess.CompletedProcess:
    # GitHub 의 기본 셸과 같은 옵션
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, "GITHUB_STEP_SUMMARY": str(cwd / "summary"), **env})
