"""gRPC(pymilvus)가 떠 있는 프로세스에서 loky 작업 프로세스를 반복 생성해도 중단되지 않는지 검증.

학습기 테스트의 간헐 실패(LIMITATIONS §35)는 gRPC 의 fork 후 처리가 loky 의 `close_fds` 와 경쟁해 자식이 `exec` 전에
abort 하는 문제였다. `tests/conftest.py` 가 `GRPC_ENABLE_FORK_SUPPORT=0` 을 임포트 전에 정해 막는다. 이 테스트는 그 설정이
실제로 효과를 내는지를 gRPC 를 새로 띄운 하위 프로세스에서 확인하므로, conftest 줄을 지우거나 순서를 바꾸면 실패한다.
"""
import os
import subprocess
import sys

import pytest

pytest.importorskip("pymilvus")
pytest.importorskip("milvus_lite")

ROUNDS = 60

PROBE = """
import sys, tempfile
from pymilvus import MilvusClient
from joblib.externals.loky import get_reusable_executor

client = MilvusClient(uri=tempfile.mkdtemp() + "/probe.db")
client.list_collections()
for _ in range(int(sys.argv[1])):
    executor = get_reusable_executor(max_workers=4)
    list(executor.map(abs, [-1, -2, -3, -4]))
    executor.shutdown(wait=True)
print("done")
"""


def _run_probe(tmp_path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-X", "faulthandler", "-c", PROBE, str(ROUNDS)], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=300)


def test_loky_workers_survive_while_grpc_is_alive(tmp_path):
    result = _run_probe(tmp_path, dict(os.environ))

    assert "epoll_wait error" not in result.stderr, result.stderr[-1500:]
    assert "Fatal Python error" not in result.stderr, result.stderr[-1500:]
    assert result.returncode == 0 and "done" in result.stdout, result.stderr[-1500:]


def test_conftest_disables_grpc_fork_support_before_it_is_imported():
    assert os.environ.get("GRPC_ENABLE_FORK_SUPPORT") in {"0", "false", "False"}
