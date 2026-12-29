import csv
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from drive_audit import organize_c as oc

OLD = time.time() - 400 * oc.DAY


@pytest.fixture(autouse=True)
def _mtime_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows 의 생성 시각은 os.utime 으로 되돌릴 수 없어, 테스트는 수정 시각만 본다."""
    monkeypatch.setattr(oc, "_touched", lambda st: st.st_mtime)
    monkeypatch.setattr(oc, "same_volume", lambda a, b: False)
    monkeypatch.setattr(oc, "RESERVE_BYTES", 0)


class Pc:
    """tmp_path 안에 C: 와 E: 를 흉내 낸다."""

    def __init__(self, root: Path) -> None:
        self.drive, self.dest, self.out = root / "C", root / "E", root / "plan"
        self.home = self.drive / "Users" / "me"
        self.home.mkdir(parents=True)
        self.dest.mkdir()

    def file(self, rel: str, data: bytes = b"data", old: bool = True) -> Path:
        path = self.drive / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        when = OLD if old else time.time() - 60
        os.utime(path, (when, when))
        return path

    def age_dirs(self) -> None:
        for base, _, _ in os.walk(self.drive):
            os.utime(base, (OLD, OLD))

    def plan(self, *extra: str) -> dict[str, tuple[str, str]]:
        self.age_dirs()
        assert oc.main(["plan", "--home", str(self.home), "--drive", str(self.drive),
                        "--dest", str(self.dest), "--out", str(self.out), *extra]) == 0
        rows = json.loads((self.out / "plan.json").read_text(encoding="utf-8"))["rows"]
        return {Path(r["path"]).relative_to(self.drive.resolve()).as_posix(): (r["action"], r["kind"]) for r in rows}

    def edit(self, edits: dict[str, str], encoding: str = "utf-8-sig") -> None:
        path = self.out / "plan.csv"
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        for row in rows[1:]:
            row[1] = edits.get(Path(row[6]).name, row[1])
        # 엑셀은 cp949 에 없는 글자를 ? 로 바꿔 저장한다.
        with open(path, "w", encoding=encoding, errors="replace", newline="") as fh:
            csv.writer(fh).writerows(rows)

    def apply(self) -> int:
        return oc.main(["apply", str(self.out), "--yes"])

    def moved(self, group: str, rel: str) -> Path:
        batches = list((self.dest / oc.DEST_FOLDER).iterdir())
        assert len(batches) == 1
        return batches[0] / group / rel


@pytest.fixture
def pc(tmp_path: Path) -> Pc:
    return Pc(tmp_path)


def test_plan_sorts_items_and_changes_nothing(pc: Pc) -> None:
    pc.file("Users/me/Documents/작년 보고/a.docx")
    pc.file("Users/me/Documents/진행중/b.docx", old=False)
    pc.file("Users/me/Documents/DB_backup/c.sql", old=False)
    pc.file("Users/me/Downloads/setup.exe")
    pc.file("Users/me/Desktop/앱.lnk")
    pc.file("Users/me/AppData/Local/Temp/x.tmp")
    pc.file("Users/me/AppData/Local/Temp/new.tmp", old=False)
    pc.file("Users/me/AppData/Roaming/app.bak")
    pc.file("Users/me/NTUSER.DAT")
    pc.file("Windows/System32/k.dll")
    before = sorted(p for p in pc.drive.rglob("*"))
    assert pc.plan() == {
        "Users/me/Documents/작년 보고": ("이동", "보관"),
        "Users/me/Documents/진행중": ("유지", "최근"),
        "Users/me/Documents/DB_backup": ("이동", "백업"),
        "Users/me/Downloads/setup.exe": ("이동", "보관"),
        "Users/me/AppData/Local/Temp/x.tmp": ("삭제", "임시파일"),
    }
    assert sorted(p for p in pc.drive.rglob("*")) == before
    assert list(pc.dest.iterdir()) == []


@pytest.mark.parametrize("rel,expected", [
    ("Users/me/Documents/메일/outlook.pst", ("유지", "메일")),
    ("Users/me/Documents/인증/NPKI/signCert.der", ("유지", "인증서")),
    ("Users/me/Documents/툴/core.dll", ("검토", "프로그램")),
    ("Users/me/VMs/disk.vhdx", ("검토", "가상머신")),
    ("Users/me/oldrepo/.git/HEAD", ("검토", "작업폴더")),
    ("Users/me/OneDrive/Documents/a.docx", ("검토", "OneDrive")),
    ("Users/me/work/AI_Workspace/a.txt", ("유지", "지정")),
    ("Tools/a.txt", ("검토", "보관")),
])
def test_things_that_break_when_moved_are_not_moved(pc: Pc, rel: str, expected: tuple[str, str]) -> None:
    pc.file(rel)
    assert list(pc.plan("--keep", "AI_Workspace").values()) == [expected]


def test_backups_inside_active_folder_are_picked_but_code_is_not(pc: Pc) -> None:
    pc.file("Users/me/Documents/업무/현재.xlsx", old=False)
    pc.file("Users/me/Documents/업무/현재.xlsx.bak")
    pc.file("Users/me/Documents/업무/하위/월간_백업/1.xlsx")
    pc.file("Users/me/Documents/업무/backup.py")
    pc.file("Users/me/Documents/repo/main.py", old=False)
    pc.file("Users/me/Documents/repo/.git/HEAD")
    pc.file("Users/me/Documents/repo/db.bak")
    moves = {path for path, (action, _) in pc.plan().items() if action == "이동"}
    assert moves == {"Users/me/Documents/업무/현재.xlsx.bak", "Users/me/Documents/업무/하위/월간_백업"}


def test_only_identical_copies_are_deleted(pc: Pc) -> None:
    pc.file("Users/me/Downloads/a.pdf", b"same", old=False)
    copy = pc.file("Users/me/Downloads/a (1).pdf", b"same", old=False)
    pc.file("Users/me/Downloads/b.pdf", b"one1", old=False)
    pc.file("Users/me/Downloads/b (1).pdf", b"two2", old=False)
    pc.file("Users/me/Downloads/c - 복사본.pdf", b"alone", old=False)
    deletes = [path for path, (action, _) in pc.plan().items() if action == "삭제"]
    assert deletes == ["Users/me/Downloads/a (1).pdf"]
    assert pc.apply() == 0
    assert not copy.exists()
    assert len(list((pc.home / "Downloads").iterdir())) == 4


def test_copy_is_kept_when_its_original_disappeared(pc: Pc) -> None:
    original = pc.file("Users/me/Downloads/a.pdf", b"same", old=False)
    copy = pc.file("Users/me/Downloads/a (1).pdf", b"same", old=False)
    pc.plan()
    original.unlink()
    assert pc.apply() == 3
    assert copy.exists()


def test_apply_moves_with_structure_then_restore_brings_back(pc: Pc) -> None:
    pc.file("Users/me/Documents/작년/sub/a.docx", b"A")
    readonly = pc.file("Users/me/Documents/작년/b.docx", b"B")
    readonly.chmod(0o444)
    (pc.home / "Documents" / "작년" / "빈폴더").mkdir()
    temp = pc.file("Users/me/AppData/Local/Temp/d/x.tmp")
    pc.plan()
    assert pc.apply() == 0
    folder = pc.home / "Documents" / "작년"
    assert not folder.exists() and not temp.parent.exists()
    moved = pc.moved("보관", "Users/me/Documents/작년")
    assert (moved / "sub" / "a.docx").read_bytes() == b"A" and (moved / "빈폴더").is_dir()
    assert oc.main(["restore", str(pc.out), "--yes"]) == 0
    assert (folder / "sub" / "a.docx").read_bytes() == b"A" and (folder / "b.docx").read_bytes() == b"B"
    assert not moved.exists()


def test_corrupt_copy_leaves_original(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    source = pc.file("Users/me/Documents/old.docx", b"good")
    pc.plan()
    monkeypatch.setattr(oc.shutil, "copy2", lambda src, dst: Path(dst).write_bytes(b"bad!"))
    assert pc.apply() == 3
    assert source.read_bytes() == b"good"
    assert [p for p in pc.dest.rglob("*") if p.is_file()] == []


def test_changed_after_plan_is_skipped(pc: Pc) -> None:
    source = pc.file("Users/me/Documents/작년/a.docx")
    pc.plan()
    later = time.time() + 60
    os.utime(source, (later, later))
    assert pc.apply() == 3
    assert source.exists()


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp949"])
def test_user_edits_in_csv_are_respected(pc: Pc, encoding: str) -> None:
    keep = pc.file("Users/me/Documents/남길것.docx")
    tool = pc.file("Tools/a.txt")
    pc.plan()
    pc.edit({"남길것.docx": "유지", "Tools": "이동"}, encoding)
    assert pc.apply() == 0
    assert keep.exists() and not tool.exists()
    assert pc.moved("보관", "Tools/a.txt").exists()


def test_protected_places_stay_even_if_csv_says_delete(pc: Pc) -> None:
    cloud = pc.file("Users/me/OneDrive/a.docx")
    pc.plan()
    pc.edit({"OneDrive": "삭제"})
    assert pc.apply() == 3
    assert cloud.exists()
    for rel in ("", "Windows/x", "Program Files/x", "Users", "Users/me", "Users/other/x", "Users/me/Documents",
                "Users/me/AppData/Local/x", "Users/me/AppData/Local/Temp", "Users/me/.ssh/id"):
        assert oc.is_protected(pc.drive / rel, pc.home, pc.drive), rel
    assert oc.is_protected(pc.dest / "x", pc.home, pc.drive)
    assert not oc.is_protected(pc.home / "Documents" / "x", pc.home, pc.drive)


def test_apply_refuses_before_touching_anything(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    source = pc.file("Users/me/Documents/old.docx")
    temp = pc.file("Users/me/AppData/Local/Temp/x.tmp")
    pc.plan()
    monkeypatch.setattr(oc, "same_volume", lambda a, b: True)
    assert pc.apply() == 1
    monkeypatch.setattr(oc, "same_volume", lambda a, b: False)
    monkeypatch.setattr(oc, "RESERVE_BYTES", 10**18)
    assert pc.apply() == 1
    pc.dest.rmdir()
    assert pc.apply() == 1
    pc.edit({"old.docx": "이도"})
    assert pc.apply() == 1
    assert source.exists() and temp.exists()


def test_without_confirmation_nothing_happens(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    source = pc.file("Users/me/Documents/old.docx")
    pc.plan()
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert oc.main(["apply", str(pc.out)]) == 0
    assert source.exists()


def test_folder_links_are_never_followed_or_moved(pc: Pc) -> None:
    target = pc.file("Users/me/Documents/진짜/a.docx", old=False)
    folder = pc.file("Users/me/Documents/묶음/x.txt").parent
    try:
        os.symlink(target.parent, folder / "link", target_is_directory=True)
    except OSError:
        pytest.skip("심볼릭 링크 권한 없음")
    assert pc.plan()["Users/me/Documents/묶음"] == ("검토", "링크")


@pytest.mark.parametrize("name,is_dir,expected", [
    ("DBBackup_2024", True, True), ("backup", True, True), ("자료_백업.zip", False, True), ("a.OLD", False, True),
    ("BackupManager", True, False), ("bakery.jpg", False, False), ("backup.py", False, False), ("threshold.txt", False, False),
])
def test_backup_names(name: str, is_dir: bool, expected: bool) -> None:
    assert oc.is_backup_name(Path(name), is_dir) is expected


# ── 되돌리기: 누락 · 손상 · 연결 끊김 · 잘린 기록 ─────────────────────────────

def _moved_folder(pc: Pc) -> Path:
    """파일 세 개짜리 폴더와 단일 파일 하나를 옮긴 상태로 만들고, 옮긴 폴더를 돌려준다."""
    for name in ("a", "b", "c"):
        pc.file(f"Users/me/Documents/작년/sub/{name}.docx", name.encode() * 50)
    pc.file("Users/me/Downloads/one.zip", b"one")
    pc.plan()
    assert pc.apply() == 0
    return pc.moved("보관", "Users/me/Documents/작년")


def _restore(pc: Pc) -> int:
    return oc.main(["restore", str(pc.out), "--yes"])


def _log_lines(pc: Pc) -> list[dict]:
    return [json.loads(line) for line in (pc.out / oc.LOG_NAME).read_bytes().splitlines()]


def _drop_hashes(pc: Pc) -> None:
    """해시를 남기지 않던 예전 버전의 기록으로 바꾼다."""
    old = [entry for entry in _log_lines(pc) if "해시" not in entry]
    (pc.out / oc.LOG_NAME).write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in old), encoding="utf-8")


def test_restore_reports_missing_file_and_missing_member(pc: Pc, capsys: pytest.CaptureFixture[str]) -> None:
    folder = _moved_folder(pc)
    (folder / "sub" / "b.docx").unlink()
    pc.moved("보관", "Users/me/Downloads/one.zip").unlink()
    assert _restore(pc) == 3
    out = capsys.readouterr().out
    assert "b.docx" in out and "one.zip" in out and "사라짐" in out
    home = pc.home / "Documents" / "작년" / "sub"
    assert sorted(p.name for p in home.iterdir()) == ["a.docx", "c.docx"]
    assert _restore(pc) == 3, "찾지 못한 파일은 다음 실행에서도 계속 알린다"


def test_restore_succeeds_after_missing_file_is_recovered(pc: Pc) -> None:
    lost = _moved_folder(pc) / "sub" / "b.docx"
    lost.unlink()
    assert _restore(pc) == 3
    lost.parent.mkdir(parents=True, exist_ok=True)
    lost.write_bytes(b"b" * 50)
    assert _restore(pc) == 0
    assert (pc.home / "Documents" / "작년" / "sub" / "b.docx").read_bytes() == b"b" * 50


def test_restore_reports_whole_folder_missing(pc: Pc) -> None:
    oc.shutil.rmtree(_moved_folder(pc))
    assert _restore(pc) == 3
    assert (pc.home / "Downloads" / "one.zip").exists(), "나머지 항목은 되돌린다"


def test_restore_keeps_damaged_file_out_of_c(pc: Pc, capsys: pytest.CaptureFixture[str]) -> None:
    damaged = _moved_folder(pc) / "sub" / "b.docx"
    damaged.write_bytes(b"X" + b"b" * 49)
    assert _restore(pc) == 3
    assert "달라짐" in capsys.readouterr().out
    assert damaged.read_bytes().startswith(b"X"), "달라진 파일은 옮긴 곳에 그대로 둔다"
    home = pc.home / "Documents" / "작년" / "sub"
    assert sorted(p.name for p in home.iterdir()) == ["a.docx", "c.docx"]


def test_restore_stops_when_drive_is_offline(pc: Pc) -> None:
    _moved_folder(pc)
    log = (pc.out / oc.LOG_NAME).read_bytes()
    away = pc.dest.rename(pc.dest.with_name("분리됨"))
    assert _restore(pc) == 1
    assert (pc.out / oc.LOG_NAME).read_bytes() == log and not (pc.home / "Documents" / "작년").exists()
    away.rename(pc.dest)
    assert _restore(pc) == 0


def test_restore_resumes_when_drive_drops_midway(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    _moved_folder(pc)
    away, real = pc.dest.with_name("분리됨"), oc.copy_verified

    def unplug_on_second(src: str, dst: str, expected: str | None = None) -> str:
        if src.endswith("b.docx") and pc.dest.exists():
            pc.dest.rename(away)
        return real(src, dst, expected)

    monkeypatch.setattr(oc, "copy_verified", unplug_on_second)
    assert _restore(pc) == 3
    monkeypatch.undo()
    monkeypatch.setattr(oc, "same_volume", lambda a, b: False)
    away.rename(pc.dest)
    assert _restore(pc) == 0
    home = pc.home / "Documents" / "작년" / "sub"
    assert {p.name: p.read_bytes() for p in home.iterdir()} == {f"{n}.docx": n.encode() * 50 for n in "abc"}
    assert (pc.home / "Downloads" / "one.zip").exists()


@pytest.mark.parametrize("tail", [b'{"\xec\x8b\x9c\xea\xb0', b'{"a": ', b"\x00" * 64, b'"text"', b"[1]"])
def test_restore_survives_truncated_log(pc: Pc, tail: bytes, capsys: pytest.CaptureFixture[str]) -> None:
    _moved_folder(pc)
    with open(pc.out / oc.LOG_NAME, "ab") as fh:
        fh.write(tail)
    assert _restore(pc) == 3
    assert "읽을 수 없는 줄이 1개" in capsys.readouterr().out
    assert len(list((pc.home / "Documents" / "작년" / "sub").iterdir())) == 3
    assert (pc.home / "Downloads" / "one.zip").exists()


def test_new_entries_do_not_join_a_truncated_line(tmp_path: Path) -> None:
    log = tmp_path / oc.LOG_NAME
    log.write_bytes(b'{"cut": ')
    oc.append_log(log, 원본="x", 목적지="y")
    records, broken = oc.read_records(log)
    assert broken == 1 and [r.source for r in records] == ["x"]


def test_hashes_are_on_record_before_originals_go(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    pc.file("Users/me/Documents/작년/a.docx", b"A")
    pc.plan()

    def power_cut(*_: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(oc, "remove_listed", power_cut)
    with pytest.raises(KeyboardInterrupt):
        pc.apply()
    assert any(entry.get("해시") for entry in _log_lines(pc))
    monkeypatch.undo()
    assert (pc.home / "Documents" / "작년" / "a.docx").read_bytes() == b"A"
    assert _restore(pc) == 0


def test_restore_never_overwrites_and_can_run_twice(pc: Pc) -> None:
    folder = _moved_folder(pc)
    clash = pc.file("Users/me/Documents/작년/sub/b.docx", b"new")
    assert _restore(pc) == 3
    assert clash.read_bytes() == b"new" and (folder / "sub" / "b.docx").read_bytes() == b"b" * 50
    clash.unlink()
    assert _restore(pc) == 0
    clash.write_bytes(b"edited after restore")
    assert _restore(pc) == 0
    assert clash.read_bytes() == b"edited after restore"


def test_old_logs_without_hashes_restore_with_a_warning(pc: Pc, capsys: pytest.CaptureFixture[str]) -> None:
    _moved_folder(pc)
    _drop_hashes(pc)
    assert _restore(pc) == 3
    assert "확인하지 못한 파일 4개" in capsys.readouterr().out
    assert (pc.home / "Downloads" / "one.zip").exists()
    assert _restore(pc) == 0


def test_old_logs_still_report_a_vanished_item(pc: Pc, capsys: pytest.CaptureFixture[str]) -> None:
    _moved_folder(pc)
    _drop_hashes(pc)
    pc.moved("보관", "Users/me/Downloads/one.zip").unlink()
    assert _restore(pc) == 3
    assert "사라짐" in capsys.readouterr().out


# ── 마지막 사본 보존 ─────────────────────────────────────────────────────────

def test_one_copy_stays_on_c_when_original_moves(pc: Pc) -> None:
    for name in ("a.zip", "a (1).zip", "a (2).zip", "a (2) (1).zip"):
        pc.file(f"Users/me/Downloads/{name}", b"same")
    plan = pc.plan()
    kept = [path for path, (action, _) in plan.items() if action == "유지"]
    assert plan["Users/me/Downloads/a.zip"][0] == "이동" and len(kept) == 1
    assert pc.apply() == 0
    assert [p.read_bytes() for p in (pc.home / "Downloads").iterdir()] == [b"same"]


def test_last_copy_survives_even_if_csv_says_delete(pc: Pc) -> None:
    original = pc.file("Users/me/Downloads/a.zip", b"same", old=False)
    copy = pc.file("Users/me/Downloads/a (1).zip", b"same", old=False)
    assert pc.plan()["Users/me/Downloads/a (1).zip"][0] == "삭제"
    pc.edit({"a.zip": "이동"})
    assert pc.apply() == 3
    assert copy.exists() and not original.exists()


def test_last_copy_survives_when_original_is_deleted_too(pc: Pc) -> None:
    pc.file("Users/me/Downloads/a.zip", b"same", old=False)
    copy = pc.file("Users/me/Downloads/a (1).zip", b"same", old=False)
    pc.plan()
    pc.edit({"a.zip": "삭제"})
    assert pc.apply() == 3
    assert copy.read_bytes() == b"same"


# ── 대조 (읽기 전용) ─────────────────────────────────────────────────────────

def _snapshot(pc: Pc) -> dict[str, tuple[bytes, float]]:
    root = pc.drive.parent
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime) for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("old_log", [False, True])
@pytest.mark.parametrize("damage", ["none", "file", "member", "item", "grown"])
def test_check_finds_damage_and_changes_nothing(pc: Pc, old_log: bool, damage: str,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    folder = _moved_folder(pc)
    if old_log:
        _drop_hashes(pc)
    if damage == "file":
        pc.moved("보관", "Users/me/Downloads/one.zip").unlink()
    elif damage == "member":
        (folder / "sub" / "b.docx").unlink()
    elif damage == "item":
        oc.shutil.rmtree(folder)
    elif damage == "grown":
        (folder / "sub" / "b.docx").write_bytes(b"longer" * 50)
    before = _snapshot(pc)
    capsys.readouterr()
    assert oc.main(["check", str(pc.out)]) == (0 if damage == "none" else 3)
    assert ("[문제]" in capsys.readouterr().out) == (damage != "none")
    assert _snapshot(pc) == before


def test_check_same_size_damage_needs_a_hash(pc: Pc, tmp_path: Path) -> None:
    damaged = _moved_folder(pc) / "sub" / "b.docx"
    good = hashlib.sha256(damaged.read_bytes()).hexdigest()
    damaged.write_bytes(b"X" + b"b" * 49)
    assert oc.main(["check", str(pc.out)]) == 3
    _drop_hashes(pc)
    assert oc.main(["check", str(pc.out)]) == 0, "예전 기록만으로는 크기가 같은 손상을 알 수 없다"
    listing = tmp_path / "백업목록.csv"
    with open(listing, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows([["구분", "D: 위치", "크기", "sha256", "E: 원본"], ["문서", "", 50, good, str(damaged)]])
    assert oc.main(["check", str(pc.out), "--list", str(listing)]) == 3
    damaged.write_bytes(b"b" * 50)
    assert oc.main(["check", str(pc.out), "--list", str(listing)]) == 0


def test_check_refuses_when_offline_or_list_is_wrong(pc: Pc, tmp_path: Path) -> None:
    _moved_folder(pc)
    listing = tmp_path / "목록.csv"
    listing.write_text("a,b\n1,2\n", encoding="utf-8")
    assert oc.main(["check", str(pc.out), "--list", str(listing)]) == 1
    pc.dest.rename(pc.dest.with_name("분리됨"))
    assert oc.main(["check", str(pc.out)]) == 1


def test_check_skips_items_already_restored(pc: Pc) -> None:
    _moved_folder(pc)
    assert _restore(pc) == 0
    assert oc.main(["check", str(pc.out)]) == 0


# ── Codex DB 대조 (move_codex_db.py 의 기록 형식) ────────────────────────────

def _db_entry(files: list[tuple[Path, Path, bytes]]) -> str:
    rows = [{"원본": str(src), "사본": str(dst), "크기": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for src, dst, data in files]
    lines = [{"상태": "대조완료", "파일": rows, "시각": "t"}, {"상태": "완료", "세트": str(files[0][0]), "MB": 0.1, "시각": "t"}]
    return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)


@pytest.fixture
def moved_db(tmp_path: Path) -> tuple[Path, Path, str]:
    """(기록 파일, 옮긴 폴더, 되돌린 뒤의 기록 줄)"""
    source, moved, log = tmp_path / "C" / "db", tmp_path / "E" / "db", tmp_path / "codex_db_이동기록.jsonl"
    moved.mkdir(parents=True)
    files = [("issued.sqlite", b"db" * 500), ("issued.sqlite-wal", b""), ("issued.sqlite-shm", b"s" * 32)]
    for name, data in files:
        (moved / name).write_bytes(data)
    log.write_text(_db_entry([(source / n, moved / n, d) for n, d in files]), encoding="utf-8")
    return log, moved, _db_entry([(moved / n, source / n, d) for n, d in files])


def _check_db(log: Path, *extra: str) -> int:
    return oc.main(["check-db", str(log), *extra])


def test_check_db_passes_and_writes_nothing(moved_db: tuple[Path, Path, str]) -> None:
    log, moved, _ = moved_db
    before = {p: (p.read_bytes(), p.stat().st_mtime) for p in [log, *moved.iterdir()]}
    assert _check_db(log) == 0 and _check_db(log, "--full") == 0
    assert {p: (p.read_bytes(), p.stat().st_mtime) for p in [log, *moved.iterdir()]} == before


def test_check_db_finds_missing_resized_and_corrupt(moved_db: tuple[Path, Path, str],
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    log, moved, _ = moved_db
    db, shm = moved / "issued.sqlite", moved / "issued.sqlite-shm"
    db.write_bytes(b"DB" + b"db" * 499)
    assert _check_db(log) == 0, "크기가 같은 손상은 --full 에서만 드러난다"
    assert _check_db(log, "--full") == 3 and "내용이 달라짐" in capsys.readouterr().out
    db.write_bytes(b"short")
    shm.unlink()
    assert _check_db(log) == 3
    out = capsys.readouterr().out
    assert "크기가 다름" in out and "사라짐" in out and "문제 2개" in out


def test_check_db_skips_restored_files(moved_db: tuple[Path, Path, str]) -> None:
    log, moved, back = moved_db
    first = log.read_text(encoding="utf-8")
    for path in moved.iterdir():
        path.unlink()
    log.write_text(first + back, encoding="utf-8")
    assert _check_db(log) == 1, "모두 되돌렸으면 대조할 것이 없다"
    log.write_text(first + back + first, encoding="utf-8")
    assert _check_db(log) == 3, "되돌린 뒤 다시 옮겼으면 다시 대조한다"


def test_check_db_reports_broken_log(moved_db: tuple[Path, Path, str], tmp_path: Path) -> None:
    log = moved_db[0]
    with open(log, "ab") as fh:
        fh.write(b'{"\xec\x83')
    assert _check_db(log) == 3
    assert _check_db(tmp_path / "없음.jsonl") == 1


def test_check_db_stops_when_drive_drops(moved_db: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    log, moved, _ = moved_db
    (moved / "issued.sqlite").unlink()
    monkeypatch.setattr(oc.Path, "is_dir", lambda self: False)
    assert _check_db(log) == 1
