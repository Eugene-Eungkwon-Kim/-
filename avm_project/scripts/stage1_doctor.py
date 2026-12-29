"""1단계 PC 미션이 막히는 원인을 몇 줄로 보여 주는 읽기 전용 진단.

PC 화면의 출력이 클라우드로 전달되기 어려워, 캡처 한 장에 담기는 분량으로 (1) 패키지,
(2) git 브랜치와 푸시 권한, (3) 데이터 루트, (4) 실거래로 보이는 테이블, (5) 저널 상태를 점검한다.
데이터 값은 출력하지 않고 테이블·컬럼 이름과 행 수만 쓴다. 평가는 실행하지 않는다.

종료 코드: 0 시작 가능, 75 막는 문제 있음.
"""

import argparse
import csv
import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from console import tolerate_console_encoding
from data_locator import resolve_data_root
from exceptions import DataRootNotFoundError, DataValidationError
from holdout_state import LOCK_MARKER
from rtms_keys import KEY_ENV_VARS

EXIT_OK, EXIT_BLOCKED = 0, 75
PACKAGES = ("pandas", "numpy", "sklearn", "lightgbm", "xgboost", "duckdb")
DB_SUFFIXES = (".duckdb", ".db", ".sqlite", ".sqlite3")
MAX_CSV_FILES, MAX_CANDIDATES = 200, 8
COLLECTOR_RAW = ("rtms_stage1", "raw")
ROLES = {
    "가격": re.compile(r"price|amount|amt|거래금액|매매가|낙찰가|낙찰금액|감정가", re.I),
    "거래일": re.compile(r"date|ymd|계약일|거래일|deal_?(year|month|day)", re.I),
    "단지키": re.compile(r"complex|apt|단지|pnu|parcel|jibun|지번|building|address", re.I),
}
AUCTION = re.compile(r"auction|bid|npl|apprais|낙찰|경매|감정", re.I)
NO_TRADE_TABLE = "§6-1 실거래로 보이는 테이블(가격·거래일·단지키, 경매 아님)이 없음"


@dataclass(frozen=True)
class Candidate:
    file: str
    table: str
    rows: Optional[int]
    matched: dict[str, str]

    @property
    def complete(self) -> bool:
        return len(self.matched) == len(ROLES)

    @property
    def auction_like(self) -> bool:
        # 파일 이름은 보지 않는다: npl_avm.db 안에도 실거래 테이블이 있을 수 있다.
        return bool(AUCTION.search(f"{self.table} {' '.join(self.matched.values())}"))


def match_roles(columns: Sequence[str]) -> dict[str, str]:
    found = {}
    for role, pattern in ROLES.items():
        hit = next((name for name in columns if pattern.search(name)), None)
        if hit:
            found[role] = hit
    return found


def redact_url(url: str) -> str:
    return re.sub(r"//[^/@\s]+@", "//***@", url)


def _git(*args: str, cwd: Path) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, type(error).__name__
    lines = (done.stdout + done.stderr).strip().splitlines()
    return done.returncode, lines[-1] if lines else ""


def check_git(repo: Path) -> tuple[list[str], list[str]]:
    branch = _git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)[1]
    url = redact_url(_git("remote", "get-url", "origin", cwd=repo)[1])
    code, last = _git("push", "--dry-run", "origin", "HEAD:refs/heads/claude/stage1-doctor-dryrun", cwd=repo)
    lines = [f"git: 브랜치 {branch} | {url}", f"푸시 시험(실제 전송 없음): {'가능' if code == 0 else redact_url(last)}"]
    return lines, [] if code == 0 else ["git 푸시 불가"]


def data_files(root: Path) -> tuple[list[Path], int]:
    """DB 는 전부, CSV 는 MAX_CSV_FILES 개까지. CSV 가 많아도 DB 가 밀려나지 않는다."""
    databases, tables = [], []
    for folder, _, names in os.walk(root):
        # 수집기의 월별 조각은 trades.csv 로 합쳐진다. 목록과 CSV 한도를 채우지 않게 뺀다.
        if Path(folder).relative_to(root).parts[:2] == COLLECTOR_RAW:
            continue
        for name in sorted(names):
            suffix = Path(name).suffix.lower()
            if suffix in DB_SUFFIXES:
                databases.append(Path(folder) / name)
            elif suffix == ".csv":
                tables.append(Path(folder) / name)
    return databases + tables[:MAX_CSV_FILES], max(0, len(tables) - MAX_CSV_FILES)


def _csv_header(path: Path) -> list[str]:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            with path.open(encoding=encoding, newline="") as handle:
                return next(csv.reader(handle), [])
        except UnicodeDecodeError:
            continue
    return []


def _tables(path: Path) -> list[tuple[str, list[str], Optional[int]]]:
    # pandas 가 없어도 진단은 돌아야 하므로 여기서 불러온다.
    from table_sources import detect_format, list_tables

    fmt = detect_format(path)
    if fmt:
        return [(info.name, info.columns, info.rows) for info in list_tables(path, fmt)]
    if path.suffix.lower() == ".csv":
        return [(path.stem, _csv_header(path), None)]
    raise DataValidationError("알 수 없는 DB 형식")


def safe_columns(path: Path, matched: dict[str, str]) -> dict[str, str]:
    """CSV 첫 줄은 머리글이 아니라 데이터일 수 있어, 걸린 검색어만 남긴다."""
    if path.suffix.lower() != ".csv":
        return matched
    return {role: ROLES[role].search(column).group(0) for role, column in matched.items()}


def scan(root: Path) -> tuple[list[Candidate], list[str], int, int]:
    candidates, unreadable = [], []
    paths, skipped = data_files(root)
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            tables = _tables(path)
        except (DataValidationError, OSError) as error:
            unreadable.append(f"{name}: {str(error)[:80]}")
            continue
        for table, columns, rows in tables:
            matched = match_roles(columns)
            if "가격" in matched:
                candidates.append(Candidate(name, table, rows, safe_columns(path, matched)))
    candidates.sort(key=lambda c: (not c.complete, c.auction_like, -(c.rows or 0)))
    return candidates, unreadable, len(paths), skipped


def check_data(explicit: Optional[str]) -> tuple[list[str], list[str]]:
    try:
        root = resolve_data_root(explicit).root
    except DataRootNotFoundError as error:
        return [f"데이터 루트: 없음 — {str(error)[:200]}"], ["§6-1 데이터 루트를 찾지 못함"]
    candidates, unreadable, total, skipped = scan(root)
    limit = f", CSV {MAX_CSV_FILES}개만 점검하고 {skipped}개 생략" if skipped else ""
    lines = [f"데이터 루트: {root} (데이터 파일 {total}개{limit}, 가격 컬럼 있는 테이블 {len(candidates)}개)"]
    for c in candidates[:MAX_CANDIDATES]:
        tag = ("완전" if c.complete else "부족") + (", 경매계열" if c.auction_like else "")
        rows = "행 수 미상" if c.rows is None else f"{c.rows:,}행"
        lines.append(f"  [{tag}] {c.file} :: {c.table} ({rows}) "
                     + " ".join(f"{role}={column}" for role, column in c.matched.items()))
    lines += [f"  읽기 실패 {item}" for item in unreadable[:3]]
    usable = [c for c in candidates if c.complete and not c.auction_like]
    return lines, [] if usable else [NO_TRADE_TABLE]


def has_api_key(env_file: Path) -> bool:
    """키 값은 읽어서 어디에도 내보내지 않고, 설정 여부만 본다."""
    if any(os.environ.get(name) for name in KEY_ENV_VARS):
        return True
    if not env_file.is_file() or importlib.util.find_spec("dotenv") is None:
        return False
    from dotenv import dotenv_values

    values = dotenv_values(env_file)
    return any(values.get(name) for name in KEY_ENV_VARS)


def check_collector(repo: Path) -> tuple[list[str], list[str]]:
    """실거래 테이블이 없을 때, 국토부에서 직접 받을 수 있는 상태인지 본다."""
    missing = [] if importlib.util.find_spec("requests") else ["requests 패키지(pip install requests python-dotenv)"]
    if not has_api_key(repo / "avm_project" / ".env"):
        missing.append("API 키(avm_project\\.env 의 DATAGOVKR_DECODING_KEY, python-dotenv 필요)")
    if missing:
        return [], [f"{NO_TRADE_TABLE}, 직접 수집에 필요한 것: {', '.join(missing)}"]
    return ["실거래 테이블 없음 → 국토부에서 직접 수집 가능(지침서 S1-2). 키가 유효한지는 수집해 봐야 안다"], []


def check_lock(home: Path) -> list[str]:
    """이전 형식의 잠금은 평가 중이거나 강제 종료 흔적이다. 둘 다 다음 실행이 거부된다."""
    lock = home / "avm_work" / "stage1-study" / "study.lock"
    try:
        stale = lock.is_file() and not lock.read_bytes().startswith(LOCK_MARKER)
    except OSError:
        stale = True
    return ["저널 잠금 있음(평가 실행 중이거나 강제 종료 흔적) — 지우지 말고 검토자 확인"] if stale else []


def check_journal(home: Path) -> str:
    study = home / "avm_work" / "stage1-study"
    attempts = len(list(study.glob("attempt-*.claim.json"))) if study.is_dir() else 0
    final = "청구됨" if (study / "final.claim.json").exists() else "없음"
    ledger = "있음" if (home / "avm_custody" / "stage1-ledger.jsonl").exists() else "없음"
    return f"저널: 개발 시도 {attempts}/3, 최종 {final}, 장부 {ledger}"


def diagnose(explicit: Optional[str], repo: Path, home: Path) -> tuple[list[str], list[str]]:
    missing = [name for name in PACKAGES if importlib.util.find_spec(name) is None]
    lines = [f"Python {sys.version.split()[0]} | 없는 패키지: {', '.join(missing) or '없음'}"]
    blockers = [f"패키지 없음: {', '.join(missing)}"] if missing else []
    data = (["데이터 점검 건너뜀: pandas 설치 후 다시 실행"], []) if "pandas" in missing else check_data(explicit)
    if data[1] == [NO_TRADE_TABLE]:
        extra, blocked = check_collector(repo)
        data = (data[0] + extra, blocked)
    for part_lines, part_blockers in (check_git(repo), data):
        lines += part_lines
        blockers += part_blockers
    lines.append(check_journal(home))
    blockers += check_lock(home)
    lines.append("진단: " + ("; ".join(blockers) if blockers else "시작 가능"))
    return lines, blockers


def main(argv: Optional[Sequence[str]] = None) -> int:
    tolerate_console_encoding()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", help="loan4u_avm_data 폴더(없으면 드라이브를 찾는다)")
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    lines, blockers = diagnose(args.data_root, repo, Path.home())
    print("\n".join(lines))
    return EXIT_BLOCKED if blockers else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
