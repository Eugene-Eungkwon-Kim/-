#!/usr/bin/env python3
"""C: 드라이브 정리 — 불필요한 파일 삭제, 백업·오래된 파일은 E: 로 이동.

세 단계로 쓴다. plan 은 아무것도 바꾸지 않고, apply 는 plan.csv 에 적힌 대로만 움직인다.

사용 예 (Windows PowerShell):
  python organize_c.py plan --keep AI_Workspace     # 1) 계획만 작성
  (plan.csv 를 열어 '작업' 열을 확인·수정)
  python organize_c.py apply <계획 폴더>             # 2) 실행
  python organize_c.py check <계획 폴더>             # 3) 옮긴 것이 온전한지 대조 (읽기 전용)
  python organize_c.py restore <계획 폴더>           # 4) 이동한 것을 되돌리기

표준 라이브러리만 쓰므로 이 파일 하나만 내려받아 실행해도 된다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

DELETE, MOVE, REVIEW, KEEP = "삭제", "이동", "검토", "유지"
ACTIONS = {DELETE, MOVE, REVIEW, KEEP}
BACKUP, ARCHIVE, DUPLICATE = "백업", "보관", "중복사본"
RESTORE = "복원"
DEST_FOLDER = "C드라이브_이동"
PARTIAL_SUFFIX = ".이동중"
LOG_NAME = "실행기록.jsonl"
DAY = 86_400
RESERVE_BYTES = 1024**3
CHUNK_BYTES = 1024 * 1024

# 읽는 순간 다운로드되는 OneDrive 클라우드 전용 파일.
CLOUD_ONLY_ATTRS = 0x1000 | 0x40000 | 0x400000
LINK_REPARSE_TAGS = {0xA0000003, 0xA000000C}

LIBRARY_DIRS = ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music")
HOME_SKIP = {
    "appdata", "contacts", "favorites", "links", "saved games", "searches", "3d objects",
    "anaconda3", "miniconda3", "go", "scoop",
} | {name.lower() for name in LIBRARY_DIRS}
DRIVE_SKIP = {
    "windows", "program files", "program files (x86)", "programdata", "users",
    "documents and settings", "$recycle.bin", "system volume information", "recovery",
    "perflogs", "msocache", "$winreagent", "$windows.~bt", "$windows.~ws", "windows.old",
    "boot", "efi", "config.msi", "onedrivetemp",
}
SHELL_FILES = {"desktop.ini", "thumbs.db"}
SHELL_SUFFIXES = {".lnk", ".url"}

BACKUP_SUFFIXES = {".bak", ".old", ".backup", ".bkf", ".wbk", ".xlk", ".gho", ".tib"}
BACKUP_NAME = re.compile(r"backups?(?![a-z])|(?<![a-z])(bak|bkup)(?![a-z])|백업", re.IGNORECASE)
# backup.py 같은 소스 파일은 백업본이 아니라 작업 파일이다.
CODE_SUFFIXES = {".py", ".ps1", ".bat", ".cmd", ".sh", ".js", ".ts", ".tsx", ".ipynb", ".md"}
HALF_DOWNLOAD_SUFFIXES = {".crdownload", ".opdownload", ".partial"}
COPY_NAME = re.compile(r"^(?P<base>.+?)(?: \(\d+\)| - (?:복사본|Copy)(?: \(\d+\))?)$", re.IGNORECASE)

SUFFIX_FLAGS = {
    **dict.fromkeys((".pst", ".ost"), "mail"),
    **dict.fromkeys((".pfx", ".p12", ".kdbx"), "cert"),
    **dict.fromkeys((".vdi", ".vmdk", ".vhd", ".vhdx", ".mdf"), "vm"),
    **dict.fromkeys((".dll", ".sys"), "program"),
}
NAME_FLAGS = {
    "npki": "cert", "signcert.der": "cert",
    ".git": "project", "package.json": "project", "pyproject.toml": "project",
    "requirements.txt": "project", ".venv": "project", "venv": "project",
}
# 위에서부터 먼저 걸리는 규칙을 쓴다. 백업 이름보다 우선한다.
BLOCKERS = (
    ("keep", KEEP, "지정", "--keep 으로 지정한 폴더"),
    ("mail", KEEP, "메일", "Outlook 데이터 — 옮기면 메일이 열리지 않음"),
    ("cert", KEEP, "인증서", "인증서·암호 파일 포함"),
    ("error", REVIEW, "읽기오류", "읽을 수 없는 항목 포함"),
    ("cloud", REVIEW, "클라우드", "OneDrive 클라우드 전용 파일 포함"),
    ("link", REVIEW, "링크", "바로 연결(정션·심볼릭 링크) 포함"),
)
# 오래됐더라도 옮기면 깨질 수 있는 것.
FRAGILE = (
    ("program", "프로그램", "설치된 프로그램일 수 있음 — 제거는 설정 > 앱"),
    ("vm", "가상머신", "가상머신·DB 파일 — 옮기면 등록 경로가 깨짐"),
    ("project", "작업폴더", "오래된 개발 프로젝트"),
)


class MoveError(Exception):
    """원본을 그대로 두고 이 항목만 건너뛰어야 하는 상황."""


@dataclass
class UnitInfo:
    size: int = 0
    files: int = 0
    newest: float = 0.0
    flags: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Rules:
    home: Path
    drive: Path
    cutoff: float
    temp_cutoff: float
    keep: frozenset[str]


@dataclass
class Row:
    id: int
    action: str
    kind: str
    reason: str
    path: str
    size: int
    files: int
    newest: float


# ── 파일 시스템 유틸 ────────────────────────────────────────────────────────

def _long(path: Path | str) -> str:
    """Windows 의 260자 경로 제한을 피한다."""
    text = os.path.abspath(path)
    if os.name != "nt" or text.startswith("\\\\"):
        return text
    return "\\\\?\\" + text


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(path))


def is_under(path: Path | str, root: Path | str) -> bool:
    p, r = _key(path), _key(root).rstrip("\\/")
    return p == r or p.startswith(r + os.sep)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


def is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)
    if is_junction is not None:
        return is_junction()
    return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) in LINK_REPARSE_TAGS


def _touched(st: os.stat_result) -> float:
    """수정 시각과 생성 시각 중 늦은 쪽 — 내려받은 파일은 수정 시각이 원본의 옛 날짜일 수 있다."""
    created = getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else 0.0)
    return max(st.st_mtime, created)


def list_dir(path: Path) -> list[os.DirEntry]:
    """링크를 뺀 바로 아래 항목. 없거나 읽을 수 없으면 빈 목록."""
    try:
        with os.scandir(path) as it:
            return sorted((e for e in it if not is_link(e)), key=lambda e: e.name.lower())
    except OSError:
        return []


def _flag_name(name: str, keep: frozenset[str], info: UnitInfo) -> None:
    lowered = name.lower()
    if lowered in keep:
        info.flags.add("keep")
    for flag in (NAME_FLAGS.get(lowered), SUFFIX_FLAGS.get(os.path.splitext(lowered)[1])):
        if flag:
            info.flags.add(flag)


def _add_file(st: os.stat_result, info: UnitInfo) -> None:
    if getattr(st, "st_file_attributes", 0) & CLOUD_ONLY_ATTRS:
        info.flags.add("cloud")
        return
    info.size += st.st_size
    info.files += 1
    info.newest = max(info.newest, _touched(st))


def inspect(path: Path, keep: frozenset[str] = frozenset()) -> UnitInfo:
    """폴더(또는 파일) 하나의 크기 · 최근 사용 시각 · 주의할 내용물을 모은다."""
    info = UnitInfo()
    _flag_name(path.name, keep, info)
    try:
        if not os.path.isdir(_long(path)):
            _add_file(os.stat(_long(path)), info)
            return info
        info.newest = _touched(os.stat(_long(path)))
    except OSError:
        info.flags.add("error")
        return info
    stack = [_long(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    _inspect_entry(entry, keep, info, stack)
        except OSError:
            info.flags.add("error")
    return info


def _inspect_entry(entry: os.DirEntry, keep: frozenset[str], info: UnitInfo, stack: list[str]) -> None:
    _flag_name(entry.name, keep, info)
    if is_link(entry):
        info.flags.add("link")
    elif entry.is_dir(follow_symlinks=False):
        stack.append(entry.path)
    else:
        _add_file(entry.stat(follow_symlinks=False), info)


def hash_file(path: str, algorithm: str = "") -> str:
    digest = hashlib.new(algorithm) if algorithm else hashlib.blake2b(digest_size=20)
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


# ── 1단계: 계획 ─────────────────────────────────────────────────────────────

def is_backup_name(path: Path, is_dir: bool) -> bool:
    suffix = "" if is_dir else path.suffix.lower()
    if suffix in BACKUP_SUFFIXES:
        return True
    return suffix not in CODE_SUFFIXES and bool(BACKUP_NAME.search(path.name if is_dir else path.stem))


def judge(path: Path, is_dir: bool, info: UnitInfo, rules: Rules) -> tuple[str, str, str]:
    """(작업, 분류, 이유)를 정한다."""
    for flag, action, kind, reason in BLOCKERS:
        if flag in info.flags:
            return action, kind, reason
    if is_backup_name(path, is_dir):
        return MOVE, BACKUP, "이름이 백업 파일·폴더"
    if info.newest >= rules.cutoff:
        return KEEP, "최근", "최근에 사용함"
    for flag, kind, reason in FRAGILE:
        if flag in info.flags:
            return REVIEW, kind, reason
    return MOVE, ARCHIVE, "오랫동안 바뀌지 않음"


def copy_original(path: Path) -> Path | None:
    """'보고서 (1).pdf' 와 내용이 완전히 같은 '보고서.pdf' 가 곁에 있으면 그 경로."""
    match = COPY_NAME.match(path.stem)
    if not match:
        return None
    original = path.with_name(match["base"] + path.suffix)
    try:
        if not original.is_file() or original.stat().st_size != path.stat().st_size:
            return None
        return original if hash_file(_long(original)) == hash_file(_long(path)) else None
    except OSError:
        return None


def _copy_root(path: Path) -> tuple[str, str]:
    """'보고서 (1) (2).pdf' 와 '보고서.pdf' 를 한 묶음으로 보는 이름."""
    stem = path.stem
    while match := COPY_NAME.match(stem):
        stem = match["base"]
    return stem.lower(), path.suffix.lower()


def surviving_twin(path: Path, leaving: Iterable[str]) -> Path | None:
    """곁에 있는 같은 내용의 파일 중 이번에 지우거나 옮기지 않고 그대로 남는 것."""
    try:
        size = path.stat().st_size
        digest = ""
        for entry in list_dir(path.parent):
            twin = path.parent / entry.name
            if _key(twin) == _key(path) or _copy_root(twin) != _copy_root(path):
                continue
            st = os.stat(_long(twin))
            if not stat.S_ISREG(st.st_mode) or st.st_size != size:
                continue
            if getattr(st, "st_file_attributes", 0) & CLOUD_ONLY_ATTRS or any(is_under(twin, p) for p in leaving):
                continue
            digest = digest or hash_file(_long(path))
            if hash_file(_long(twin)) == digest:
                return twin
    except OSError:
        return None
    return None


def junk_reason(path: Path, info: UnitInfo, rules: Rules) -> tuple[str, str] | None:
    """지워도 되는 파일이면 (분류, 이유)."""
    if info.flags & {"error", "cloud", "link", "keep"}:
        return None
    if info.newest < rules.temp_cutoff:
        if path.suffix.lower() in HALF_DOWNLOAD_SUFFIXES:
            return "중단된 다운로드", "받다가 멈춘 파일"
        if path.name.startswith("~$"):
            return "잠금파일", "Office 가 남긴 임시 잠금 파일"
    original = copy_original(path)
    return (DUPLICATE, f"{original.name} 과 내용이 같음") if original else None


class Planner:
    def __init__(self, rules: Rules) -> None:
        self.rules = rules
        self.rows: list[Row] = []

    def add(self, path: Path, info: UnitInfo, action: str, kind: str, reason: str) -> None:
        self.rows.append(Row(len(self.rows) + 1, action, kind, reason, str(path),
                             info.size, info.files, info.newest))

    def add_unit(self, path: Path, is_dir: bool) -> None:
        info = inspect(path, self.rules.keep)
        junk = None if is_dir else junk_reason(path, info, self.rules)
        if junk:
            self.add(path, info, DELETE, *junk)
            return
        action, kind, reason = judge(path, is_dir, info, self.rules)
        self.add(path, info, action, kind, reason)
        if is_dir and kind == "최근" and "project" not in info.flags:
            self.add_nested_backups(path)

    def add_nested_backups(self, folder: Path) -> None:
        """계속 쓰는 폴더 안에서도 백업본만 골라낸다."""
        for entry in list_dir(folder):
            path, is_dir = folder / entry.name, entry.is_dir(follow_symlinks=False)
            if is_backup_name(path, is_dir):
                info = inspect(path, self.rules.keep)
                self.add(path, info, *judge(path, is_dir, info, self.rules))
            elif is_dir:
                self.add_nested_backups(path)

    def scan_temp(self) -> None:
        temp = self.rules.home / "AppData" / "Local" / "Temp"
        for entry in list_dir(temp):
            path = temp / entry.name
            info = inspect(path, self.rules.keep)
            if info.newest < self.rules.temp_cutoff and not info.flags & {"error", "cloud", "link", "keep"}:
                self.add(path, info, DELETE, "임시파일", "오래된 임시 파일")

    def scan_libraries(self) -> None:
        for name in LIBRARY_DIRS:
            folder = self.rules.home / name
            print(f"조사: {folder}", file=sys.stderr)
            for entry in list_dir(folder):
                path = folder / entry.name
                if entry.name.lower() in SHELL_FILES or path.suffix.lower() in SHELL_SUFFIXES:
                    continue
                self.add_unit(path, entry.is_dir(follow_symlinks=False))

    def scan_home(self) -> None:
        for entry in list_dir(self.rules.home):
            name = entry.name.lower()
            if not entry.is_dir(follow_symlinks=False) or name in HOME_SKIP or name.startswith("."):
                continue
            path = self.rules.home / entry.name
            print(f"조사: {path}", file=sys.stderr)
            if name.startswith("onedrive"):
                self.add(path, inspect(path), REVIEW, "OneDrive",
                         "옮기면 클라우드에서도 삭제됨 — 우클릭 > 공간 확보 사용")
            else:
                self.add_unit(path, True)

    def scan_drive(self) -> None:
        for entry in list_dir(self.rules.drive):
            if not entry.is_dir(follow_symlinks=False) or entry.name.lower() in DRIVE_SKIP:
                continue
            path = self.rules.drive / entry.name
            print(f"조사: {path}", file=sys.stderr)
            info = inspect(path, self.rules.keep)
            action, kind, reason = judge(path, True, info, self.rules)
            if kind == ARCHIVE:
                action, reason = REVIEW, "C:\\ 바로 아래 폴더 — 프로그램이 쓰는지 확인 필요"
            self.add(path, info, action, kind, reason)

    def run(self) -> list[Row]:
        for step in (self.scan_temp, self.scan_libraries, self.scan_home, self.scan_drive):
            step()
        self.keep_last_copies()
        return self.rows

    def keep_last_copies(self) -> None:
        """원본이 E: 로 떠나는 중복 사본은 한 벌을 C: 에 남긴다."""
        leaving = {r.path for r in self.rows if r.action in (DELETE, MOVE)}
        for row in self.rows:
            if row.action == DELETE and row.kind == DUPLICATE and surviving_twin(Path(row.path), leaving) is None:
                leaving.discard(row.path)
                row.action, row.reason = KEEP, "원본을 옮기므로 C: 에 한 벌 남김"


def write_plan(out: Path, rows: list[Row], rules: Rules, dest: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    meta = {"created": time.time(), "home": str(rules.home), "drive": str(rules.drive),
            "dest": str(dest), "rows": [asdict(r) for r in rows]}
    (out / "plan.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    order = {DELETE: 0, MOVE: 1, REVIEW: 2, KEEP: 3}
    with open(out / "plan.csv", "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["번호", "작업", "분류", "크기(MB)", "파일수", "최근사용", "경로", "이유"])
        for r in sorted(rows, key=lambda r: (order[r.action], -r.size)):
            when = f"{datetime.fromtimestamp(r.newest):%Y-%m-%d}" if r.newest else ""
            writer.writerow([r.id, r.action, r.kind, round(r.size / 1024**2, 1), r.files, when, r.path, r.reason])


def print_summary(rows: list[Row], top: int = 15) -> None:
    totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        totals[r.action, r.kind][0] += 1
        totals[r.action, r.kind][1] += r.size
    print("\n작업   분류              항목수        크기")
    for (action, kind), (count, size) in sorted(totals.items(), key=lambda kv: (kv[0][0], -kv[1][1])):
        print(f"{action}   {kind:<14} {count:>6,}개  {human(size):>10}")
    for action in (DELETE, MOVE, REVIEW):
        biggest = sorted((r for r in rows if r.action == action), key=lambda r: -r.size)[:top]
        if biggest:
            print(f"\n[{action}] 큰 항목")
        for r in biggest:
            print(f"  {human(r.size):>10}  {r.path}  ({r.reason})")


def absolute_dest(text: str) -> Path:
    """'E:' 는 Windows 에서 E: 의 '현재 폴더'를 뜻하므로 드라이브 최상위로 바꾼다."""
    return Path(os.path.abspath(text + "\\" if re.fullmatch(r"[A-Za-z]:", text) else text))


def run_plan(args: argparse.Namespace) -> int:
    home = Path(args.home).resolve()
    drive = Path(args.drive or home.anchor).resolve()
    if not home.is_dir():
        print(f"오류: 사용자 폴더를 찾을 수 없습니다: {home}", file=sys.stderr)
        return 1
    now = time.time()
    rules = Rules(home, drive, now - args.days * DAY, now - args.temp_days * DAY,
                  frozenset(k.lower() for k in args.keep))
    rows = Planner(rules).run()
    out = Path(args.out or home / f"C드라이브_정리계획_{datetime.now():%Y%m%d_%H%M%S}").resolve()
    write_plan(out, rows, rules, absolute_dest(args.dest))
    print_summary(rows)
    if not Path(args.dest).is_dir():
        print(f"\n[경고] {args.dest} 를 찾을 수 없습니다. 외장하드를 연결하거나 --dest 로 드라이브를 지정하세요.")
    print(f"\n아직 아무것도 바꾸지 않았습니다. 계획: {out / 'plan.csv'}")
    print(f"'작업' 열을 확인·수정한 뒤 실행하세요:\n  python {sys.argv[0]} apply \"{out}\"")
    return 0


# ── 2단계: 실행 ─────────────────────────────────────────────────────────────

def read_actions(path: Path) -> dict[int, str]:
    """사용자가 고친 '작업' 열을 읽는다. 엑셀이 cp949 로 다시 저장했을 수도 있다."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949", errors="replace")
    actions: dict[int, str] = {}
    for line in csv.DictReader(io.StringIO(text, newline="")):
        action = (line.get("작업") or "").strip()
        if action not in ACTIONS:
            raise ValueError(f"{line.get('번호')}번 행의 작업 '{action}' 은 쓸 수 없습니다 ({'/'.join(sorted(ACTIONS))})")
        actions[int(line["번호"])] = action
    return actions


def is_protected(path: Path, home: Path, drive: Path) -> bool:
    """CSV 를 잘못 고쳐도 건드리면 안 되는 위치."""
    if not is_under(path, drive) or is_under(home, path):
        return True
    if any(is_under(home / name, path) for name in LIBRARY_DIRS):
        return True
    if is_under(path, home):
        top = Path(os.path.relpath(_key(path), _key(home))).parts[0].lower()
        temp = home / "AppData" / "Local" / "Temp"
        if top == "appdata":
            return not is_under(path, temp) or _key(path) == _key(temp)
        return top.startswith((".", "onedrive"))
    return Path(os.path.relpath(_key(path), _key(drive))).parts[0].lower() in DRIVE_SKIP


def collect_tree(root: str) -> tuple[list[str], list[str]]:
    """root 아래의 (폴더, 파일) 상대 경로. 링크가 있으면 멈춘다."""
    dirs, files, stack = [], [], [""]
    while stack:
        rel = stack.pop()
        with os.scandir(os.path.join(root, rel) if rel else root) as it:
            for entry in it:
                child = os.path.join(rel, entry.name)
                if is_link(entry):
                    raise MoveError(f"링크가 들어 있음: {child}")
                if entry.is_dir(follow_symlinks=False):
                    dirs.append(child)
                    stack.append(child)
                else:
                    files.append(child)
    return dirs, files


def copy_verified(src: str, dst: str, expected: str | None = None) -> str:
    """복사한 뒤 내용이 같은지 확인하고 해시를 돌려준다. 이미 같은 파일이 있으면 이어서 하는 것으로 본다."""
    digest = hash_file(src)
    if expected and digest != expected:
        raise MoveError("옮길 때와 내용이 달라짐 (손상 또는 수정)")
    if os.path.exists(dst):
        if os.path.isfile(dst) and hash_file(dst) == digest:
            return digest
        raise MoveError(f"목적지에 다른 파일이 이미 있음: {dst}")
    partial = dst + PARTIAL_SUFFIX
    try:
        shutil.copy2(src, partial)
        if hash_file(partial) != digest:
            raise MoveError(f"복사본 검증 실패: {src}")
        os.replace(partial, dst)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return digest


def _force(remove: Callable[[str], None], path: str) -> None:
    """Windows 는 읽기 전용 속성이 붙은 파일·폴더를 지우지 못하므로 속성을 풀고 다시 시도한다."""
    try:
        remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IRWXU)
        remove(path)


def remove_listed(root: str, dirs: list[str], files: list[str]) -> int:
    """목록에 있는 것만 지운다 — 그 사이 새로 생긴 파일은 남긴다. 남은 개수를 돌려준다."""
    deepest_first = sorted(dirs, key=lambda d: d.count(os.sep), reverse=True) + [""]
    left_files = _remove_each(os.unlink, [os.path.join(root, rel) for rel in files])
    left_dirs = _remove_each(os.rmdir, [os.path.join(root, rel) if rel else root for rel in deepest_first])
    return left_files or left_dirs


def _remove_each(remove: Callable[[str], None], paths: list[str]) -> int:
    left = 0
    for path in paths:
        try:
            _force(remove, path)
        except OSError:
            left += 1
    return left


def move_unit(src: Path, dst: Path, record: Callable[[dict[str, str]], None]) -> int:
    """전부 복사·검증하고 파일별 해시를 record 로 남긴 다음에만 원본을 지운다. 남은 원본 개수를 돌려준다."""
    source, target = _long(src), _long(dst)
    if not os.path.isdir(source):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        record({"": copy_verified(source, target)})
        _force(os.unlink, source)
        return 0
    dirs, files = collect_tree(source)
    for rel in ["", *dirs]:
        os.makedirs(_join(target, rel), exist_ok=True)
    record({rel: copy_verified(_join(source, rel), _join(target, rel)) for rel in files})
    return remove_listed(source, dirs, files)


def _join(root: str, rel: str) -> str:
    return os.path.join(root, rel) if rel else root


def delete_unit(row: Row, leaving: Iterable[str]) -> int:
    path = Path(row.path)
    if row.kind == DUPLICATE and surviving_twin(path, leaving) is None:
        raise MoveError("같은 내용의 파일이 C: 에 남지 않음 — 마지막 사본이라 지우지 않음")
    source = _long(path)
    if os.path.isdir(source):
        return remove_listed(source, *collect_tree(source))
    _force(os.unlink, source)
    return 0


def append_log(path: Path, **entry: object) -> None:
    """디스크에 쓰인 것까지 확인한다 — 이 기록이 있어야 원본을 지운 뒤에도 되돌릴 수 있다."""
    line = json.dumps({"시각": f"{datetime.now():%Y-%m-%d %H:%M:%S}", **entry}, ensure_ascii=False) + "\n"
    with open(path, "a+b") as fh:
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":  # 정전으로 잘린 줄에 새 기록이 이어 붙지 않게 한다
                line = "\n" + line
        fh.write(line.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())


class Executor:
    def __init__(self, plan_dir: Path) -> None:
        meta = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
        self.created: float = meta["created"]
        self.home, self.drive = Path(meta["home"]), Path(meta["drive"])
        self.dest = Path(meta["dest"])
        self.log_path = plan_dir / LOG_NAME
        if (plan_dir / "plan.xlsx").exists():
            raise ValueError("plan.xlsx 가 있습니다 — 엑셀에서 고친 내용은 plan.csv(CSV 형식)로 저장하고 xlsx 는 지우세요")
        actions = read_actions(plan_dir / "plan.csv")
        rows = [Row(**r) for r in meta["rows"]]
        for row in rows:
            row.action = actions.get(row.id, KEEP)
        self.deletes = [r for r in rows if r.action == DELETE]
        self.moves = [r for r in rows if r.action == MOVE]

    def target(self, row: Row) -> Path:
        group = BACKUP if row.kind == BACKUP else ARCHIVE
        # 계획마다 폴더를 나눠, 나중에 같은 이름을 또 옮겨도 먼저 옮긴 것과 섞이지 않게 한다.
        batch = f"{datetime.fromtimestamp(self.created):%Y%m%d_%H%M%S}"
        return self.dest / DEST_FOLDER / batch / group / os.path.relpath(row.path, self.drive)

    def blocking_problem(self) -> str | None:
        """실행 전에 전체를 멈춰야 하는 문제."""
        if not self.moves:
            return None
        if not self.dest.is_dir():
            return f"이동할 드라이브를 찾을 수 없습니다: {self.dest} (외장하드 연결과 드라이브 문자를 확인하세요)"
        if same_volume(self.dest, self.drive):
            return f"{self.dest} 는 {self.drive} 와 같은 드라이브라 옮겨도 공간이 생기지 않습니다"
        need, free = sum(r.size for r in self.moves), shutil.disk_usage(self.dest).free
        if need + RESERVE_BYTES > free:
            return f"{self.dest} 공간 부족: {human(need)} 필요, {human(free)} 남음"
        return None

    def log(self, **entry: object) -> None:
        append_log(self.log_path, **entry)

    def check(self, row: Row) -> None:
        path = Path(row.path)
        if is_protected(path, self.home, self.drive):
            raise MoveError("보호된 위치")
        if not os.path.lexists(_long(path)):
            raise MoveError("이미 없음")
        info = inspect(path)
        if info.newest > self.created:
            raise MoveError("계획을 세운 뒤에 바뀜 — plan 을 다시 실행하세요")
        if info.flags & {"cloud", "link", "error"}:
            raise MoveError("클라우드 전용 파일·링크·읽을 수 없는 항목이 있음")

    def _run_row(self, row: Row, work: Callable[[Row], int]) -> bool:
        try:
            self.check(row)
            left = work(row)
        except (MoveError, OSError) as exc:
            print(f"  [건너뜀] {row.path}: {exc}")
            self.log(작업=row.action, 원본=row.path, 결과="건너뜀", 이유=str(exc))
            return False
        self.log(작업=row.action, 원본=row.path, 결과="일부 남음" if left else "완료", 크기=row.size)
        print(f"  [{row.action}] {human(row.size):>10}  {row.path}" + (f"  (사용 중이라 {left}개 남음)" if left else ""))
        return left == 0

    def _move(self, row: Row) -> int:
        target = self.target(row)
        # 복사 도중 꺼져도 restore 가 목적지를 알 수 있게 먼저 적는다.
        self.log(작업=MOVE, 원본=row.path, 목적지=str(target), 결과="시작")
        return move_unit(Path(row.path), target,
                         lambda hashes: self.log(작업=MOVE, 원본=row.path, 결과="검증", 해시=hashes))

    def _delete(self, row: Row) -> int:
        return delete_unit(row, [r.path for r in (*self.deletes, *self.moves)])

    def run(self) -> int:
        """실패·부분 처리된 항목 수를 돌려준다. 중복 확인에 원본이 필요해 삭제를 먼저 한다."""
        results = [self._run_row(r, self._delete) for r in self.deletes]
        results += [self._run_row(r, self._move) for r in self.moves]
        return results.count(False)


def confirmed(args: argparse.Namespace) -> bool:
    if args.yes:
        return True
    try:
        if input("진행하려면 '실행' 을 입력하세요: ").strip() == "실행":
            return True
    except EOFError:
        pass
    print("취소했습니다. 바뀐 것은 없습니다.")
    return False


def same_volume(a: Path, b: Path) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def run_apply(args: argparse.Namespace) -> int:
    try:
        executor = Executor(Path(args.plan_dir).resolve())
    except (OSError, ValueError, KeyError) as exc:
        print(f"오류: 계획을 읽을 수 없습니다: {exc}", file=sys.stderr)
        return 1
    problem = executor.blocking_problem()
    if problem:
        print(f"오류: {problem}", file=sys.stderr)
        return 1
    print(f"삭제 {len(executor.deletes):,}개 ({human(sum(r.size for r in executor.deletes))}) — 휴지통을 거치지 않음")
    print(f"이동 {len(executor.moves):,}개 ({human(sum(r.size for r in executor.moves))}) → {executor.dest / DEST_FOLDER}")
    if not confirmed(args):
        return 0
    before = shutil.disk_usage(executor.drive).free
    failed = executor.run()
    gained = shutil.disk_usage(executor.drive).free - before
    print(f"\n끝: {executor.drive} 여유 공간 {human(gained)} 증가 | 건너뛰거나 일부 남은 항목 {failed}개")
    print(f"기록: {executor.log_path}")
    return 3 if failed else 0


# ── 3단계: 되돌리기 ─────────────────────────────────────────────────────────

@dataclass
class MoveRecord:
    source: str
    target: str = ""
    hashes: dict[str, str] = field(default_factory=dict)
    restored: bool = False

    @property
    def drive(self) -> Path:
        """옮긴 곳의 최상위 (예: E:\\) — 연결이 끊겼는지 확인하는 데 쓴다."""
        target = Path(self.target)
        return next((p.parent for p in target.parents if p.name == DEST_FOLDER), Path(target.anchor))

    def pending(self) -> bool:
        if not self.target or self.restored:
            return False
        # 해시를 남기지 않던 예전 기록: 옮긴 곳에 없고 원래 자리에 있으면 이미 되돌린 것으로 본다.
        return bool(self.hashes) or os.path.lexists(_long(self.target)) or not os.path.lexists(_long(self.source))


def read_records(log_path: Path) -> tuple[list[MoveRecord], int]:
    """(이동 기록, 읽을 수 없는 줄 수). 정전으로 잘린 줄이 있어도 나머지는 살린다."""
    records: dict[str, MoveRecord] = {}
    broken = 0
    for raw in log_path.read_bytes().split(b"\n"):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw.decode("utf-8"))
            record = records.setdefault(entry["원본"], MoveRecord(entry["원본"]))
        except (ValueError, KeyError, TypeError):
            broken += 1
            continue
        if "목적지" in entry:
            record.target, record.restored = entry["목적지"], False
        record.hashes.update(entry.get("해시", {}))
        if entry.get("작업") == RESTORE:
            record.restored = entry.get("결과") == "완료"
            for rel in list(record.hashes) if record.restored else entry.get("돌아온파일", []):
                record.hashes.pop(rel, None)
    return list(records.values()), broken


@dataclass
class RestoreResult:
    returned: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unverified: int = 0


def _already_back(path: str, digest: str) -> bool:
    try:
        return os.path.isfile(path) and hash_file(path) == digest
    except OSError:
        return False


def restore_unit(record: MoveRecord) -> RestoreResult:
    """온전한 파일만 원래 자리로 되돌린다. 사라지거나 달라진 파일은 problems 에 적고 E: 쪽은 그대로 둔다."""
    source, target = _long(record.source), _long(record.target)
    result = RestoreResult()
    exists, is_dir = os.path.lexists(target), os.path.isdir(target)
    dirs, files = collect_tree(target) if is_dir else ([], [""] if exists else [])
    for rel in sorted(record.hashes.keys() - set(files)):
        if _already_back(_join(source, rel), record.hashes[rel]):
            result.returned.append(rel)
        else:
            result.problems.append(f"옮긴 곳에서 사라짐: {_join(record.target, rel)}")
    if not exists and not record.hashes:
        result.problems.append(f"옮긴 곳에서 사라짐: {record.target}")
    for folder in ["", *dirs] if is_dir else []:
        os.makedirs(_join(source, folder), exist_ok=True)
    copied = [rel for rel in files if _restore_file(record, rel, source, target, result)]
    result.returned += copied
    if exists and (is_dir or copied):
        left = remove_listed(target, dirs, copied) if is_dir else _remove_each(os.unlink, [target])
        if left and not result.problems:
            result.problems.append(f"되돌렸지만 옮긴 곳에 {left}개를 지우지 못함: {record.target}")
    return result


def _restore_file(record: MoveRecord, rel: str, source: str, target: str, result: RestoreResult) -> bool:
    shown = _join(record.target, rel)
    digest = record.hashes.get(rel)
    if digest is None and shown.endswith(PARTIAL_SUFFIX):
        result.problems.append(f"옮기다 만 조각 파일: {shown}")
        return False
    destination = _join(source, rel)
    try:
        if digest is None and not os.path.lexists(destination):
            result.unverified += 1
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        copy_verified(_join(target, rel), destination, digest)
    except (MoveError, OSError) as exc:
        result.problems.append(f"{shown}: {exc}")
        return False
    return True


def _restore_all(records: list[MoveRecord], log_path: Path) -> tuple[int, int]:
    """(문제 있는 항목 수, 해시 기록이 없어 대조하지 못한 파일 수)"""
    failed = unverified = 0
    for number, record in enumerate(records):
        try:
            result = restore_unit(record)
        except (MoveError, OSError) as exc:
            result = RestoreResult(problems=[str(exc)])
        lost_drive = bool(result.problems) and not record.drive.is_dir()
        failed += bool(result.problems)
        unverified += result.unverified
        append_log(log_path, 작업=RESTORE, 원본=record.source, 결과="일부" if result.problems else "완료",
                   돌아온파일=result.returned, 문제=result.problems)
        if lost_drive:
            print(f"오류: 도중에 {record.drive} 연결이 끊겼습니다. 다시 연결한 뒤 restore 를 다시 실행하세요.", file=sys.stderr)
            return failed + len(records) - number - 1, unverified
        print(f"  [{'일부만 복원' if result.problems else '복원'}] {record.source}")
        for problem in result.problems:
            print(f"      [문제] {problem}")
    return failed, unverified


def open_records(plan_dir: Path) -> tuple[list[MoveRecord], int] | None:
    """아직 옮긴 곳에 있어야 할 이동 기록. 기록이 없거나 드라이브가 끊겼으면 알리고 None."""
    log_path = plan_dir / LOG_NAME
    if not log_path.is_file():
        print(f"오류: 실행 기록이 없습니다: {log_path}", file=sys.stderr)
        return None
    records, broken = read_records(log_path)
    records = [r for r in records if r.pending()]
    offline = sorted({str(r.drive) for r in records if not r.drive.is_dir()})
    if offline:
        print(f"오류: {', '.join(offline)} 를 찾을 수 없습니다 (외장하드 연결과 드라이브 문자를 확인하세요). "
              "바뀐 것은 없습니다.", file=sys.stderr)
        return None
    if broken:
        print(f"[경고] 실행 기록에 읽을 수 없는 줄이 {broken}개 있습니다 (정전 등으로 잘림). 읽을 수 있는 기록만으로 진행합니다.")
    return records, broken


def _file_problem(path: str, digest: str, algorithm: str = "") -> str | None:
    if not os.path.isfile(_long(Path(path))):
        return f"사라짐: {path}"
    try:
        return None if hash_file(_long(Path(path)), algorithm) == digest.lower() else f"내용이 달라짐: {path}"
    except OSError as exc:
        return f"읽을 수 없음: {path} ({exc})"


def check_record(record: MoveRecord, planned: dict[str, tuple[int, int]]) -> list[str]:
    """해시가 있으면 내용까지, 없으면 계획에 적힌 파일 수와 크기만 대조한다."""
    if record.hashes:
        found = (_file_problem(_join(record.target, rel), digest) for rel, digest in sorted(record.hashes.items()))
        return [problem for problem in found if problem]
    target = Path(record.target)
    if not os.path.lexists(_long(target)):
        return [f"사라짐: {target}"]
    info = inspect(target)
    if "error" in info.flags:
        return [f"읽을 수 없는 항목이 있음: {target}"]
    if record.source not in planned:
        return [f"계획에 크기가 없어 대조하지 못함: {target}"]
    size, files = planned[record.source]
    if (info.size, info.files) != (size, files):
        return [f"옮길 때와 다름: {target} (파일 {files:,}개 {size:,}바이트 → {info.files:,}개 {info.size:,}바이트)"]
    return []


def check_list(path: Path) -> tuple[int, list[str]]:
    """'sha256' 열과 '...위치' · '...원본' 열이 있는 백업 목록의 파일을 내용까지 대조한다."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    columns = [c for c in (rows[0] if rows else {}) if c and c.endswith(("위치", "원본"))]
    if not columns or "sha256" not in rows[0]:
        raise ValueError("'sha256' 열과 '위치' 또는 '원본' 열이 필요합니다")
    pairs = [(row[column], row["sha256"] or "") for row in rows for column in columns if row[column]]
    return len(pairs), [problem for file, digest in pairs if (problem := _file_problem(file, digest, "sha256"))]


def run_check(args: argparse.Namespace) -> int:
    plan_dir = Path(args.plan_dir).resolve()
    opened = open_records(plan_dir)
    if opened is None:
        return 1
    records, broken = opened
    try:
        rows = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))["rows"]
        lists = [(path, *check_list(Path(path))) for path in args.list]
    except (OSError, ValueError, KeyError) as exc:
        print(f"오류: 계획이나 목록을 읽을 수 없습니다: {exc}", file=sys.stderr)
        return 1
    planned = {r["path"]: (r["size"], r["files"]) for r in rows}
    problems = [problem for record in records for problem in check_record(record, planned)]
    by_hash = sum(bool(r.hashes) for r in records)
    print(f"옮긴 항목 {len(records):,}개 대조: 내용까지 {by_hash:,}개, 파일 수·크기만 {len(records) - by_hash:,}개")
    for path, count, found in lists:
        print(f"목록 {path}: 파일 {count:,}개를 내용까지 대조, 문제 {len(found):,}개")
        problems += found
    for problem in problems:
        print(f"  [문제] {problem}")
    print(f"끝: 문제 {len(problems):,}개 (읽기만 했으며 바뀐 것은 없습니다)")
    return 3 if problems or broken else 0


def read_db_log(path: Path) -> tuple[dict[str, tuple[int, str]], int]:
    """move_codex_db.py 기록에서 ({지금 있어야 할 파일: (크기, sha256)}, 읽을 수 없는 줄 수)."""
    expected: dict[str, tuple[int, str]] = {}
    broken = 0
    for raw in path.read_bytes().split(b"\n"):
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw.decode("utf-8"))
            # '완료' 줄은 '대조완료' 뒤에 원본을 지웠다는 표시라 새 정보가 없다.
            files = entry["파일"] if entry["상태"] == "대조완료" else []
            moves = [(f["원본"], f["사본"], int(f["크기"]), f["sha256"]) for f in files]
        except (ValueError, KeyError, TypeError):
            broken += 1
            continue
        for source, copy, size, digest in moves:
            # 되돌리면 같은 형식으로 원본과 사본이 뒤바뀌어 적힌다. 되돌린 파일은 다시 쓰일 수 있어 대조하지 않는다.
            if expected.pop(source, None) is None:
                expected[copy] = (size, digest)
    return expected, broken


def check_db_files(expected: dict[str, tuple[int, str]], full: bool) -> list[str] | None:
    """문제 목록. 도중에 드라이브가 끊기면 None."""
    problems = []
    for number, (file, (size, digest)) in enumerate(sorted(expected.items()), 1):
        if full:
            print(f"  {number:,}/{len(expected):,}  {human(size):>10}  {file}", flush=True)
        try:
            actual = os.stat(_long(Path(file))).st_size
            problem = None if actual == size else f"크기가 다름: {file} ({size:,} → {actual:,}바이트)"
        except OSError:
            problem = f"사라짐: {file}"
        if problem is None and full:
            problem = _file_problem(file, digest, "sha256")
        if problem and not Path(Path(file).anchor).is_dir():
            print(f"오류: {Path(file).anchor} 를 찾을 수 없어 멈춥니다. 바뀐 것은 없습니다.", file=sys.stderr)
            return None
        problems += [problem] if problem else []
    return problems


def run_check_db(args: argparse.Namespace) -> int:
    expected: dict[str, tuple[int, str]] = {}
    broken = 0
    try:
        for path in args.logs:
            files, bad = read_db_log(Path(path))
            expected.update(files)
            broken += bad
    except OSError as exc:
        print(f"오류: 이동 기록을 읽을 수 없습니다: {exc}", file=sys.stderr)
        return 1
    if broken:
        print(f"[경고] 이동 기록에 읽을 수 없는 줄이 {broken}개 있습니다. 그 줄의 파일은 대조하지 못합니다.")
    if not expected:
        print("오류: 이동 기록에 대조할 파일이 없습니다.", file=sys.stderr)
        return 1
    size = human(sum(size for size, _ in expected.values()))
    print(f"파일 {len(expected):,}개 ({size}) 대조: {'내용까지' if args.full else '있는지와 크기만'}", flush=True)
    problems = check_db_files(expected, args.full)
    if problems is None:
        return 1
    for problem in problems:
        print(f"  [문제] {problem}")
    print(f"끝: 문제 {len(problems):,}개 (읽기만 했으며 바뀐 것은 없습니다)")
    if not args.full:
        print("내용까지 대조하려면 --full 을 붙이세요 (파일 전체를 읽으므로 오래 걸립니다).")
    return 3 if problems or broken else 0


def run_restore(args: argparse.Namespace) -> int:
    plan_dir = Path(args.plan_dir).resolve()
    opened = open_records(plan_dir)
    if opened is None:
        return 1
    records, broken = opened
    log_path = plan_dir / LOG_NAME
    print(f"되돌릴 항목 {len(records):,}개 (삭제한 파일은 되돌릴 수 없습니다)")
    if not confirmed(args):
        return 0
    failed, unverified = _restore_all(records, log_path)
    if unverified:
        print(f"[경고] 해시 기록이 없어 손상·누락을 확인하지 못한 파일 {unverified:,}개")
    print(f"\n끝: 문제가 있는 항목 {failed}개 | 기록: {log_path}")
    return 3 if failed or broken or unverified else 0


# ── 명령줄 ──────────────────────────────────────────────────────────────────

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="C: 드라이브 정리 (계획 → 확인 → 실행 → 되돌리기)")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="조사해서 계획만 만든다 (읽기 전용)")
    plan.add_argument("--home", default=str(Path.home()), help="사용자 폴더 (기본: 현재 사용자)")
    plan.add_argument("--drive", help="정리할 드라이브 (기본: 사용자 폴더가 있는 드라이브)")
    plan.add_argument("--dest", default="E:\\", help="이동할 드라이브 (기본 E:\\)")
    plan.add_argument("--days", type=int, default=90, help="이 기간 안에 쓴 것은 C: 에 남긴다 (기본 90일)")
    plan.add_argument("--temp-days", type=int, default=7, help="이보다 오래된 임시 파일만 지운다 (기본 7일)")
    plan.add_argument("--keep", action="append", default=[], metavar="폴더이름",
                      help="반드시 C: 에 남길 폴더 이름 (여러 번 지정 가능)")
    plan.add_argument("--out", help="계획을 저장할 폴더")
    plan.set_defaults(run=run_plan)
    for name, run, text in (("apply", run_apply, "계획대로 삭제·이동한다"),
                            ("restore", run_restore, "이동한 것을 원래 자리로 되돌린다")):
        command = sub.add_parser(name, help=text)
        command.add_argument("plan_dir", help="plan 이 만든 폴더")
        command.add_argument("--yes", action="store_true", help="확인 질문 없이 진행")
        command.set_defaults(run=run)
    check = sub.add_parser("check", help="옮긴 것이 온전한지 대조한다 (읽기 전용)")
    check.add_argument("plan_dir", help="plan 이 만든 폴더")
    check.add_argument("--list", action="append", default=[], metavar="CSV",
                       help="sha256 이 적힌 백업 목록도 함께 대조 (여러 번 지정 가능)")
    check.set_defaults(run=run_check)
    check_db = sub.add_parser("check-db", help="move_codex_db.py 로 옮긴 DB 를 이동 기록과 대조한다 (읽기 전용)")
    check_db.add_argument("logs", nargs="+", metavar="이동기록.jsonl", help="codex_db_이동기록.jsonl 등")
    check_db.add_argument("--full", action="store_true", help="파일 전체를 읽어 sha256 까지 대조")
    check_db.set_defaults(run=run_check_db)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
