import csv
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
