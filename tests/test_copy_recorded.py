from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drive_audit"))
import copy_recorded as c  # noqa: E402


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "RESERVE", 0)
    root, files = tmp_path / "E", []
    for name, data in {"run1/issued.sqlite": b"a" * (c.BUF + 5), "run1/issued.sqlite-wal": b"",
                       "한글 폴더/issued.sqlite": b"b" * 100}.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        files.append({"원본": "C:/x", "사본": str(p), "크기": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    record = tmp_path / "r.jsonl"
    rows = [{"상태": "대조완료", "파일": files}, {"상태": "완료", "세트": "x"}]
    record.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    dest, lease = tmp_path / "D" / "copy", tmp_path / "e.lock"
    args = ["copy", "--record", str(record), "--source-root", str(root), "--dest", str(dest), "--lease", str(lease)]
    return root, dest, lease, record, args


def tree(p: Path) -> dict[str, bytes]:
    return {str(f.relative_to(p)): f.read_bytes() for f in p.rglob("*") if f.is_file()}


def test_copy_then_resume(setup, capsys):
    root, dest, _, _, args = setup
    before = tree(root)
    assert c.main(args) == 0
    assert tree(dest) == before == tree(root)
    assert c.main(args) == 0
    assert "'복사': 0, '이미 있음': 3" in capsys.readouterr().out


def test_lease_blocks_and_is_kept(setup):
    _, dest, lease, _, args = setup
    lease.write_text("dead")
    assert c.main(args) == 2
    assert lease.read_text() == "dead" and not dest.exists()


def test_lease_appearing_midway_stops(setup, monkeypatch):
    _, dest, lease, _, args = setup
    real = c.copy_one

    def once(item, target):
        lease.write_text("other")
        return real(item, target)

    monkeypatch.setattr(c, "copy_one", once)
    assert c.main(args) == 2
    assert len(tree(dest)) == 1


def test_never_overwrites(setup):
    root, dest, _, _, args = setup
    (dest / "run1").mkdir(parents=True)
    (dest / "run1/issued.sqlite").write_bytes(b"mine")
    assert c.main(args) == 3
    assert tree(dest) == {str(Path("run1/issued.sqlite")): b"mine"}


def test_changed_source_is_not_published(setup):
    root, dest, _, _, args = setup
    (root / "run1/issued.sqlite").write_bytes(b"z" * (c.BUF + 5))
    assert c.main(args) == 3
    assert not (dest / "run1/issued.sqlite").exists()


def test_bad_write_is_not_published(setup, monkeypatch):
    _, dest, _, _, args = setup
    monkeypatch.setattr(c, "disk_hash", lambda p: "0" * 64)
    assert c.main(args) == 3
    assert not (dest / "run1/issued.sqlite").exists()


def test_missing_source_copies_nothing(setup, capsys):
    root, dest, _, record, args = setup
    (root / "run1/issued.sqlite-wal").unlink()
    assert c.main(["check", "--record", str(record)]) == 3
    assert "없음" in capsys.readouterr().out
    assert c.main(args) == 3 and not dest.exists()


def test_low_space_and_disk_error(setup, monkeypatch):
    _, dest, _, _, args = setup
    monkeypatch.setattr(c, "RESERVE", 2**60)
    assert c.main(args) == 2 and not dest.exists()
    monkeypatch.setattr(c, "RESERVE", 0)
    monkeypatch.setattr(c, "disk_errors", lambda since: 1)
    assert c.main(args) == 3 and len(tree(dest)) == 1


def test_source_outside_root(setup):
    _, dest, _, _, args = setup
    args[args.index("--source-root") + 1] = "/elsewhere"
    assert c.main(args) == 3 and not dest.exists()
