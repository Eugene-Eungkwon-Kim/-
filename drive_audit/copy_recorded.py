#!/usr/bin/env python3
"""이동 기록(jsonl)에 있는 파일을 다른 디스크에 한 벌 더 복사하고 기록된 SHA256과 대조한다.

    python copy_recorded.py check --record 기록.jsonl [--record 기록2.jsonl]
    python copy_recorded.py copy  --record 기록.jsonl --source-root E:\\... --dest D:\\새폴더 --lease E사용권.lock

check 는 파일 유무와 크기만 본다(내용은 읽지 않는다). copy 도 원본은 읽기만 하며,
기존 파일을 지우거나 덮어쓰지 않는다. 이미 끝난 사본은 내용을 대조한 뒤 건너뛰므로 이어서 실행할 수 있다.
종료 코드: 0 정상 · 2 시작 불가(사용권 점유, 공간 부족) · 3 불일치·누락·오류로 중단
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import mmap
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BUF = 8 * 2**20
RESERVE = 20 * 2**30
PARTIAL = ".partial"


class Blocked(Exception):
    """아무것도 하지 않고 물러난다."""


class Mismatch(Exception):
    """사람이 확인해야 한다."""


@dataclass(frozen=True)
class Item:
    path: Path
    size: int
    sha256: str


def load_records(records: list[Path]) -> list[Item]:
    items: dict[str, Item] = {}
    for record in records:
        for line in record.read_text(encoding="utf-8").splitlines():
            row = json.loads(line) if line.strip() else {}
            if row.get("상태") != "대조완료":
                continue
            for f in row["파일"]:
                item = Item(Path(f["사본"]), int(f["크기"]), f["sha256"])
                if items.setdefault(str(item.path), item) != item:
                    raise Mismatch(f"기록끼리 다름: {item.path}")
    if not items:
        raise Mismatch("기록에 대조완료 항목이 없음")
    return list(items.values())


def problems(items: list[Item]) -> list[str]:
    out = []
    for i in items:
        if not i.path.is_file():
            out.append(f"없음: {i.path}")
        elif i.path.stat().st_size != i.size:
            out.append(f"크기 다름: {i.path}")
    return out


def _open_uncached(path: Path) -> int:
    """캐시가 아니라 디스크에서 읽어야 기록 오류를 잡을 수 있다."""
    if os.name != "nt":
        return os.open(path, os.O_RDONLY)
    import ctypes
    import msvcrt
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    h = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x20000000 | 0x08000000, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise Mismatch(f"열 수 없음(err {ctypes.get_last_error()}): {path}")
    return msvcrt.open_osfhandle(h, os.O_RDONLY)


def disk_hash(path: Path) -> str:
    digest, buf = hashlib.sha256(), mmap.mmap(-1, BUF)
    with os.fdopen(_open_uncached(path), "rb", buffering=0) as f:
        while n := f.readinto(buf):
            digest.update(buf[:n])
    return digest.hexdigest()


def disk_errors(since: str) -> int:
    if os.name != "nt":
        return 0
    query = ("$ErrorActionPreference='Stop'; try { $e = Get-WinEvent -FilterHashtable "
             f"@{{LogName='System';StartTime=[datetime]'{since}'}} }} catch {{ "
             "if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') { $e=@() } else { exit 9 } }; "
             "@($e | ? { $_.Id -in 7,11,51,129,140,153,157 -and "
             "$_.ProviderName -match 'disk|Ntfs|stor|UASP' }).Count")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True, text=True)
    if r.returncode or not r.stdout.strip().isdigit():
        raise Mismatch("디스크 이벤트를 읽지 못함")
    return int(r.stdout)


def copy_one(item: Item, dest: Path) -> str:
    if os.path.lexists(dest):
        if dest.is_file() and dest.stat().st_size == item.size and disk_hash(dest) == item.sha256:
            return "이미 있음"
        raise Mismatch(f"다른 파일이 이미 있음(그대로 둠): {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + PARTIAL)
    digest = hashlib.sha256()
    with open(item.path, "rb") as src, open(partial, "xb") as out:
        while chunk := src.read(BUF):
            digest.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    if digest.hexdigest() != item.sha256:
        raise Mismatch(f"원본이 이동 때 기록과 다름: {item.path} (임시 파일 {partial})")
    if disk_hash(partial) != item.sha256:
        raise Mismatch(f"사본이 원본과 다름: {partial}")
    shutil.copystat(item.path, partial)
    if os.path.lexists(dest):
        raise Mismatch(f"복사 중에 같은 이름이 생김: {dest}")
    os.rename(partial, dest)
    return "복사"


def assert_lease_free(leases: list[Path]) -> None:
    """죽은 표시여도 치우지 않는다. 정리는 사람이 결정한다."""
    held = [str(p) for p in leases if os.path.lexists(p)]
    if held:
        raise Blocked(f"E: 사용권 표시가 있음: {', '.join(held)}")


def copy_all(items: list[Item], root: Path, dest: Path, leases: list[Path]) -> dict[str, int]:
    assert_lease_free(leases)
    if bad := problems(items):
        raise Mismatch("원본 확인 필요\n" + "\n".join(bad))
    targets = [(i, dest / i.path.relative_to(root)) for i in items]
    need = sum(i.size for i, t in targets if not t.exists())
    anchor = next(p for p in (dest, *dest.parents) if p.exists())
    if shutil.disk_usage(anchor).free < need + RESERVE:
        raise Blocked("여유 공간 부족")
    since = datetime.datetime.now().isoformat(timespec="seconds")
    count = {"복사": 0, "이미 있음": 0}
    for item, target in targets:
        assert_lease_free(leases)
        result = copy_one(item, target)
        count[result] += 1
        print(f"{result} {item.size / 2**20:,.1f}MB {target}", flush=True)
        if disk_errors(since):
            raise Mismatch("새 디스크 오류로 중단")
    return count


def parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["check", "copy"])
    p.add_argument("--record", type=Path, action="append", required=True)
    p.add_argument("--source-root", type=Path)
    p.add_argument("--dest", type=Path)
    p.add_argument("--lease", type=Path, action="append")
    a = p.parse_args(argv)
    if a.mode == "copy" and not (a.source_root and a.dest and a.lease):
        p.error("copy 에는 --source-root, --dest, --lease 가 모두 필요합니다")
    return a


def main(argv: list[str] | None = None) -> int:
    a = parse(argv)
    try:
        items = load_records(a.record)
        print(f"기록 {len(items)}개 {sum(i.size for i in items) / 2**30:,.2f}GB")
        if a.mode == "check":
            bad = problems(items)
            print("\n".join(bad) or "모두 있고 크기가 같음(내용은 확인하지 않음)")
            return 3 if bad else 0
        print(copy_all(items, a.source_root, a.dest, a.lease))
        return 0
    except Blocked as e:
        print(f"시작하지 않음: {e}", file=sys.stderr)
        return 2
    except (Mismatch, OSError, ValueError, KeyError) as e:
        print(f"중단: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
