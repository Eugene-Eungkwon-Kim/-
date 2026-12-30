"""루트의 setup_db_simple.py 는 avm_paths 를 가져다 쓴다. 읽는 쪽과 같은 곳에 DB 를 만드는지 확인한다."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "setup_db_simple.py"


def test_creates_the_database_where_the_collectors_read_it(tmp_path: Path) -> None:
    env = {**os.environ, "AVM_DATA_PATH": str(tmp_path / "data"), "PYTHONIOENCODING": "utf-8",
           "PYTHONDONTWRITEBYTECODE": "1"}

    done = subprocess.run([sys.executable, str(SCRIPT)], env=env, cwd=tmp_path,
                          capture_output=True, encoding="utf-8", timeout=60)

    assert done.returncode == 0, done.stderr
    database = tmp_path / "data" / "db" / "vworld_wfs_multi_layer.sqlite"
    with sqlite3.connect(database) as connection:
        tables = connection.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    assert tables >= 16
