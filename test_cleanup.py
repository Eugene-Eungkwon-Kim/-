#!/usr/bin/env python3
"""cleanup.py 안전장치·분류 로직 검증 — 임시 트리를 만들어 실행

실행:  python test_cleanup.py
"""

import shutil
import sys
import tempfile
from pathlib import Path

from cleanup import (
    find_duplicates,
    human,
    is_protected,
    parse_size,
    prune_protected,
    scan,
)

FAILURES: list[str] = []


def check(name: str, cond: bool, got=None):
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}  got={got!r}")
        FAILURES.append(name)


def build_tree(root: Path):
    """실제 상황을 흉내낸 트리 — .git 안에 내용이 같은 ref 를 둔다."""
    (root / "DCIM/100APPLE").mkdir(parents=True)
    (root / "Pictures").mkdir(parents=True)
    (root / ".thumbnails").mkdir(parents=True)
    (root / "node_modules/pkg").mkdir(parents=True)
    (root / ".git/refs/heads").mkdir(parents=True)
    (root / ".git/refs/remotes/origin").mkdir(parents=True)

    photo = b"X" * 40_000
    (root / "DCIM/100APPLE/IMG_0001.HEIC").write_bytes(photo)
    (root / "Pictures/IMG_0001 (1).HEIC").write_bytes(photo)      # 사본
    (root / "DCIM/100APPLE/IMG_0002.HEIC").write_bytes(b"Y" * 40_000)
    (root / ".thumbnails/thumbdata3--123").write_bytes(b"T" * 5_000)

    # git ref: 같은 커밋을 가리키면 내용이 완전히 동일하다 (실제 버그 재현)
    sha = b"a" * 40 + b"\n"
    (root / ".git/refs/heads/main").write_bytes(sha)
    (root / ".git/refs/remotes/origin/main").write_bytes(sha)
    (root / ".git/ORIG_HEAD").write_bytes(sha)

    # 의존성 폴더 안의 중복
    (root / "node_modules/pkg/index.js").write_bytes(b"Z" * 1_000)
    (root / "node_modules/pkg/index.copy.js").write_bytes(b"Z" * 1_000)


def test_protection(root: Path):
    print("── 보호 대상 폴더 제외 ──")
    data = scan(root)
    paths = [str(p) for p, _ in data["files"]]

    check("스캔 결과에 .git 파일 없음",
          not any(".git" in p for p in paths),
          [p for p in paths if ".git" in p])
    check("스캔 결과에 node_modules 파일 없음",
          not any("node_modules" in p for p in paths),
          [p for p in paths if "node_modules" in p])
    check("건너뛴 폴더 기록됨",
          {d.name for d in data["skipped_dirs"]} == {".git", "node_modules"},
          [d.name for d in data["skipped_dirs"]])
    check("사진은 정상 수집", sum(1 for p in paths if p.endswith(".HEIC")) == 3)
    check(".thumbnails 는 캐시 대상으로 수집 (보호 아님)",
          len(data["cache_files"]) == 1, data["cache_files"])
    return data


def test_duplicates_exclude_git(root: Path, data: dict):
    print("\n── 중복 탐지가 git ref 를 건드리지 않음 ──")
    groups, reclaimable = find_duplicates(data["files"])
    flat = [str(p) for g in groups for p in g]

    check("중복 그룹에 .git 경로 없음",
          not any(".git" in p for p in flat), [p for p in flat if ".git" in p])
    check("사진 중복 1그룹 검출", len(groups) == 1, len(groups))
    check("회수 가능 용량 = 사본 1장", reclaimable == 40_000, reclaimable)

    if groups:
        keep = groups[0][0]
        check("카메라 원본을 유지 대상으로 선택",
              "DCIM" in str(keep) and "(1)" not in keep.name, str(keep))


def test_is_protected(root: Path):
    print("\n── is_protected / prune_protected ──")
    check(".git 하위 경로 보호", is_protected(root / ".git/refs/heads/main", root))
    check("대소문자 무관 보호", is_protected(root / ".GIT/x", root) or
          is_protected(root / "Node_Modules/x", root))
    check("일반 경로는 보호 아님",
          not is_protected(root / "DCIM/100APPLE/IMG_0001.HEIC", root))
    check("root 밖 경로는 보호 처리", is_protected(Path("/etc/passwd"), root))

    names = ["DCIM", ".git", "Pictures", "node_modules"]
    skipped = prune_protected(names)
    check("prune 이 dirnames 를 제자리에서 수정",
          names == ["DCIM", "Pictures"], names)
    check("prune 이 제외한 이름 반환", sorted(skipped) == [".git", "node_modules"], skipped)


def test_helpers():
    print("\n── 단위 변환 ──")
    check("parse_size 100MB", parse_size("100MB") == 100 * 1024**2)
    check("parse_size 1.5G", parse_size("1.5G") == int(1.5 * 1024**3))
    check("parse_size 숫자만", parse_size("2048") == 2048)
    check("human 왕복", human(1024**2) == "1.0MB", human(1024**2))


def main():
    print("=" * 46)
    print("  cleanup.py 검증")
    print("=" * 46 + "\n")

    tmp = Path(tempfile.mkdtemp(prefix="cleanup_test_"))
    try:
        root = tmp / "phone"
        root.mkdir()
        build_tree(root)

        data = test_protection(root)
        test_duplicates_exclude_git(root, data)
        test_is_protected(root)
        test_helpers()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 46)
    if FAILURES:
        print(f"  실패 {len(FAILURES)}건: {', '.join(FAILURES)}")
        sys.exit(1)
    print("  전체 통과")


if __name__ == "__main__":
    main()
