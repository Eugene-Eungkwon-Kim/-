#!/usr/bin/env python3
"""prune_backups.py 선별 로직 검증 — 전량 삭제를 막는 안전장치 중심.

실행:  python test_prune_backups.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# 작업 디렉토리와 무관하게 같은 폴더의 prune_backups 를 찾도록 한다.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from prune_backups import (
    group_by_snapshot,
    parse_snapshot_time,
    select_expired,
)

FAILURES: list[str] = []


def check(name: str, cond: bool, got: object = None) -> None:
    if cond:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}  got={got!r}")
        FAILURES.append(name)


def test_parse() -> None:
    print("── parse_snapshot_time ──")
    check("표준 suffix",
          parse_snapshot_time(Path("random_forest.pkl_20260624_085030.bak"))
          == datetime(2026, 6, 24, 8, 50, 30))
    check(".bak 없는 형태",
          parse_snapshot_time(Path("model_20260101_000000"))
          == datetime(2026, 1, 1, 0, 0, 0))
    check("suffix 없으면 None",
          parse_snapshot_time(Path("production_model.joblib")) is None)
    check("불가능한 날짜는 None",
          parse_snapshot_time(Path("x_20261345_999999.bak")) is None)
    check("안쪽 날짜가 아니라 끝 suffix 를 읽음",
          parse_snapshot_time(Path("rf_20260612_104627.pkl_20260624_085030.bak"))
          == datetime(2026, 6, 24, 8, 50, 30))


def test_keep_latest_guard() -> None:
    print("\n── keep_latest 안전장치 (전량 삭제 방지) ──")
    old = datetime(2026, 6, 24, 8, 50, 30)
    groups = {old: [Path("a"), Path("b")]}
    cutoff = datetime(2026, 11, 18)

    expired, kept = select_expired(groups, cutoff, keep_latest=1)
    check("스냅샷이 1개뿐이면 기본값에서 아무것도 제거 안 됨",
          expired == [] and kept == [old], (expired, kept))

    expired, kept = select_expired(groups, cutoff, keep_latest=0)
    check("keep_latest=0 이면 문자 그대로 전량 제거",
          expired == [old] and kept == [], (expired, kept))


def test_rotation() -> None:
    print("\n── 여러 스냅샷이 회전할 때 ──")
    now = datetime.now()
    stamps = [now - timedelta(days=d) for d in (1, 10, 40, 100)]
    groups = {s: [Path(f"f{i}")] for i, s in enumerate(stamps)}
    cutoff = now - timedelta(days=30)

    expired, kept = select_expired(groups, cutoff, keep_latest=1)
    check("30일 경과분만 제거",
          sorted(expired) == sorted(stamps[2:]), expired)
    check("기준 내 스냅샷은 유지",
          all(s in kept for s in stamps[:2]), kept)

    expired, kept = select_expired(groups, cutoff, keep_latest=3)
    check("keep_latest 가 컷오프보다 우선",
          expired == [stamps[3]] and len(kept) == 3, (expired, kept))

    check("유지+제거 가 전체와 일치",
          len(set(expired) | set(kept)) == len(groups))


def test_grouping() -> None:
    print("\n── group_by_snapshot ──")
    tmp = Path(tempfile.mkdtemp(prefix="prune_test_"))
    try:
        root = tmp / "hourly"
        root.mkdir()
        (root / "a.pkl_20260624_085030.bak").write_bytes(b"1")
        (root / "b.pkl_20260624_085030.bak").write_bytes(b"2")
        (root / "c.pkl_20260701_120000.bak").write_bytes(b"3")
        (root / "README.md").write_text("x", encoding="utf-8")

        groups, unparsed = group_by_snapshot(root)
        check("같은 시각 파일이 한 스냅샷으로 묶임",
              len(groups[datetime(2026, 6, 24, 8, 50, 30)]) == 2, groups)
        check("스냅샷 2개", len(groups) == 2, len(groups))
        check("판독 불가 파일은 따로 분리",
              [p.name for p in unparsed] == ["README.md"], unparsed)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    print("=" * 46)
    print("  prune_backups.py 검증")
    print("=" * 46 + "\n")

    test_parse()
    test_keep_latest_guard()
    test_rotation()
    test_grouping()

    print("\n" + "=" * 46)
    if FAILURES:
        print(f"  실패 {len(FAILURES)}건: {', '.join(FAILURES)}")
        return 1
    print("  전체 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
