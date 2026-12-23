#!/usr/bin/env python3
"""백업 보관 정책 적용 — 오래된 스냅샷을 기준에 따라 제거.

백업은 한 번에 여러 파일이 같은 시각 suffix 로 묶여 생성되므로
(`<원본이름>_YYYYMMDD_HHMMSS.bak`) 개별 파일이 아니라 스냅샷 단위로 판단한다.
한 스냅샷의 일부만 남기면 복원에 쓸 수 없기 때문이다.

파일 mtime 은 쓰지 않는다. 체크아웃·복사 과정에서 갱신되어 실제 백업
시각과 무관해지기 때문이며, 시각은 파일명 suffix 에서 읽는다.

기본은 계획만 출력하는 읽기 전용이고, 삭제는 --apply 를 명시해야 한다.

사용 예:
  python prune_backups.py backups/hourly --days 30
  python prune_backups.py backups/hourly --days 30 --keep-latest 3 --apply
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

SNAPSHOT_SUFFIX = re.compile(r"_(\d{8})_(\d{6})(?:\.bak)?$")

EXIT_OK = 0
EXIT_USAGE = 2


def parse_snapshot_time(path: Path) -> datetime | None:
    """파일명 끝의 _YYYYMMDD_HHMMSS 를 백업 시각으로 해석."""
    match = SNAPSHOT_SUFFIX.search(path.name)
    if not match:
        return None
    try:
        return datetime.strptime(f"{match.group(1)}{match.group(2)}", "%Y%m%d%H%M%S")
    except ValueError:
        return None


def group_by_snapshot(root: Path) -> tuple[dict[datetime, list[Path]], list[Path]]:
    """백업 시각별로 파일을 묶고, 시각을 못 읽은 파일을 따로 돌려준다."""
    groups: dict[datetime, list[Path]] = defaultdict(list)
    unparsed: list[Path] = []

    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        stamp = parse_snapshot_time(path)
        if stamp is None:
            unparsed.append(path)
        else:
            groups[stamp].append(path)

    return dict(groups), unparsed


def total_size(paths: list[Path]) -> int:
    """존재하는 파일만 더한다 (삭제 중 경쟁 상태 대비)."""
    out = 0
    for p in paths:
        try:
            out += p.stat().st_size
        except OSError:
            continue
    return out


def select_expired(
    groups: dict[datetime, list[Path]],
    cutoff: datetime,
    keep_latest: int,
) -> tuple[list[datetime], list[datetime]]:
    """(제거할 스냅샷, 유지할 스냅샷) 을 최신순 기준으로 나눈다.

    keep_latest 는 컷오프보다 우선한다. 전부 오래됐을 때 백업이 0개가 되는
    것을 막는 안전장치이기 때문이다.
    """
    ordered = sorted(groups, reverse=True)
    protected = set(ordered[:keep_latest]) if keep_latest > 0 else set()

    expired = [s for s in ordered if s < cutoff and s not in protected]
    kept = [s for s in ordered if s not in expired]
    return expired, kept


def human(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(size) < 1024.0:
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024.0
    return f"{size:.1f}TB"


def print_plan(
    groups: dict[datetime, list[Path]],
    expired: list[datetime],
    kept: list[datetime],
    unparsed: list[Path],
    cutoff: datetime,
    keep_latest: int,
) -> None:
    print(f"\n{'=' * 56}")
    print(f"  보관 정책: {cutoff:%Y-%m-%d} 이전 스냅샷 제거"
          f"{f', 최신 {keep_latest}개는 보존' if keep_latest else ''}")
    print(f"{'=' * 56}")
    print(f"  스냅샷 {len(groups)}개 · 파일 {sum(len(v) for v in groups.values())}개")

    if kept:
        print("\n── 유지 ──")
        for stamp in kept:
            files = groups[stamp]
            reason = "최신 보존" if stamp >= cutoff or keep_latest else "기준 내"
            if stamp < cutoff:
                reason = "최신 보존 (기준보다 오래됨)"
            print(f"  {stamp:%Y-%m-%d %H:%M:%S}  "
                  f"{len(files):>3}개  {human(total_size(files)):>9}  [{reason}]")

    if expired:
        print("\n── 제거 ──")
        for stamp in expired:
            files = groups[stamp]
            age = (datetime.now() - stamp).days
            print(f"  {stamp:%Y-%m-%d %H:%M:%S}  "
                  f"{len(files):>3}개  {human(total_size(files)):>9}  [{age}일 경과]")
        removal = sum(total_size(groups[s]) for s in expired)
        print(f"  {'-' * 44}")
        print(f"  회수 예상  {human(removal)}")
    else:
        print("\n  제거 대상 없음.")

    if unparsed:
        print(f"\n── 시각 판독 불가 {len(unparsed)}개 (건드리지 않음) ──")
        for path in unparsed[:5]:
            print(f"  {path.name}")
        if len(unparsed) > 5:
            print(f"  외 {len(unparsed) - 5}개")


def apply_removal(groups: dict[datetime, list[Path]], expired: list[datetime]) -> int:
    """제거 대상 스냅샷의 파일을 삭제하고 회수 용량을 돌려준다."""
    freed = 0
    for stamp in expired:
        for path in groups[stamp]:
            try:
                size = path.stat().st_size
                path.unlink()
                freed += size
            except OSError as exc:
                print(f"  [오류] {path}: {exc}")
    return freed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="백업 보관 정책 적용 (스냅샷 단위)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
예시:
  # 계획만 확인 (파일 변경 없음)
  python prune_backups.py backups/hourly --days 30

  # 최신 3개 스냅샷은 무조건 남기고 나머지 중 30일 경과분 제거
  python prune_backups.py backups/hourly --days 30 --keep-latest 3 --apply

주의: 백업 시각은 파일명의 _YYYYMMDD_HHMMSS 에서 읽습니다.
      파일 mtime 은 체크아웃 시 갱신되므로 사용하지 않습니다.
""",
    )
    parser.add_argument("path", help="백업 폴더 경로")
    parser.add_argument("--days", type=int, default=30,
                        help="보관 기간(일). 이보다 오래된 스냅샷이 제거 대상 (기본: 30)")
    parser.add_argument("--keep-latest", type=int, default=1, metavar="N",
                        help="기간과 무관하게 남길 최신 스냅샷 수 (기본: 1, 0 이면 비활성)")
    parser.add_argument("--apply", action="store_true",
                        help="실제로 삭제 (기본은 계획만 출력)")
    return parser


def main() -> int:
    args = build_parser().parse_args()

    root = Path(args.path).resolve()
    if not root.is_dir():
        print(f"오류: 폴더가 아닙니다 — {root}")
        return EXIT_USAGE
    if args.days < 0 or args.keep_latest < 0:
        print("오류: --days 와 --keep-latest 는 0 이상이어야 합니다.")
        return EXIT_USAGE

    groups, unparsed = group_by_snapshot(root)
    if not groups:
        print(f"백업 스냅샷을 찾지 못했습니다 — {root}")
        return EXIT_OK

    cutoff = datetime.now() - timedelta(days=args.days)
    expired, kept = select_expired(groups, cutoff, args.keep_latest)

    if not args.apply:
        print("*** 계획 모드: 파일은 변경되지 않습니다 (삭제하려면 --apply) ***")

    print_plan(groups, expired, kept, unparsed, cutoff, args.keep_latest)

    if args.apply and expired:
        freed = apply_removal(groups, expired)
        print(f"\n  삭제 완료 — 회수 {human(freed)}")
    elif args.apply:
        print("\n  삭제할 항목이 없습니다.")

    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
