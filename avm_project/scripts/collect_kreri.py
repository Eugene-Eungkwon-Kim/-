#!/usr/bin/env python3
"""kreri.re.kr 자료 수집기 — 재개 가능한 다운로더 (DEV-4 골격).

PR #16 §6 질문 2(kreri.re.kr/32가 제공하는 자료 종류 — 통계표인지
연구보고서인지)의 답이 아직 없어 `fetch_listing()`의 실제 HTML
파싱 로직은 자리만 잡아뒀다 — 사이트 구조를 모르고 짠 셀렉터는
추측일 뿐이라 짜지 않는다. 답이 오면 그 함수 내부만 채우면 된다.
나머지(다운로드, `app/integrations/http_client.py` 재사용한 재시도·
오류 분류, 매니페스트 기반 재개, 종료 코드)는 자료 종류와 무관하게
확정 가능해 지금 완성·테스트했다.

종료 코드(CLAUDE.md 규약): 0 전체 성공(일시적 오류만으로 건너뛴 것
포함), 2 인증/접근 차단 — 즉시 중단, 3 스키마/파싱 오류 1건 이상 —
해당 건만 건너뛰고 계속 진행 후 끝에 보고, 75 목록 수집기 자체가
아직 구현되지 않음(= `fetch_listing` 미구현 상태로 호출됨).
"""

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

import requests

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.integrations.http_client import (
    AuthFetchError, SchemaFetchError, TransientFetchError, get_with_retry,
)

EXIT_OK, EXIT_AUTH, EXIT_SCHEMA, EXIT_NOT_IMPLEMENTED = 0, 2, 3, 75
# 연락처는 하드코딩하지 않는다 — 실행하는 사람이 환경변수로 직접 지정한다.
USER_AGENT = (
    f"Loan4U-AVM-Research/1.0 (dataset collection; contact: {os.environ.get('KRERI_CONTACT', 'unset')})"
)


@dataclass(frozen=True)
class ManifestEntry:
    url: str
    local_path: str
    sha256: str
    fetched_at: str
    status: str  # "ok" | "skipped" | "schema_error"


def fetch_listing(session: requests.Session, page_url: str) -> list[str]:
    """kreri.re.kr/32의 자료 다운로드 링크 목록을 수집한다.

    PR #16 §6 질문 2(자료 종류) 답변 전까지는 실제 파서를 작성하지
    않는다 — 사이트 구조를 모르고 짠 셀렉터는 추측일 뿐이다.
    """
    raise NotImplementedError(
        "kreri.re.kr 페이지 구조 미확인 — PR #16 §6 질문 2(자료 종류) 답변 대기 중. "
        "답변 후 이 함수만 채우면 run()/download()는 그대로 재사용 가능."
    )


def _load_manifest(path: Path) -> dict[str, ManifestEntry]:
    if not path.exists():
        return {}
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            data = json.loads(line)
            entries[data["url"]] = ManifestEntry(**data)
    return entries


def _append_manifest(path: Path, entry: ManifestEntry) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")


def download(session: requests.Session, url: str, dest: Path) -> ManifestEntry:
    """한 파일을 받아 매니페스트 항목으로 기록한다.

    네트워크 오류 분류는 `get_with_retry`에 위임한다 — 호출자(`run`)가
    `TransientFetchError`/`AuthFetchError`/`SchemaFetchError`를 받아
    CLAUDE.md 오류 분류 규약대로 처리한다.
    """
    response = get_with_retry(session, url, timeout=30)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(response.content)
    digest = hashlib.sha256(response.content).hexdigest()
    return ManifestEntry(
        url=url, local_path=str(dest), sha256=digest,
        fetched_at=datetime.now(timezone.utc).isoformat(), status="ok",
    )


def _skip_entry(url: str, status: str) -> ManifestEntry:
    return ManifestEntry(url, "", "", datetime.now(timezone.utc).isoformat(), status)


def run(
    page_url: str,
    out_dir: Path,
    delay_s: float = 1.0,
    *,
    listing_fn: Callable[[requests.Session, str], Sequence[str]] = fetch_listing,
) -> int:
    """목록 수집 → 재개 가능한 다운로드 → 매니페스트 기록. 종료 코드를 반환한다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.jsonl"
    done = _load_manifest(manifest_path)

    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    try:
        urls = list(listing_fn(session, page_url))
    except NotImplementedError as e:
        print(str(e))
        return EXIT_NOT_IMPLEMENTED
    except AuthFetchError as e:
        print(f"인증/접근 차단: {e}")
        return EXIT_AUTH
    except SchemaFetchError as e:
        print(f"목록 페이지 구조 오류: {e}")
        return EXIT_SCHEMA

    schema_errors = 0
    for url in urls:
        if done.get(url, _skip_entry(url, "")).status == "ok":
            print(f"이미 받음, 건너뜀: {url}")
            continue
        dest = out_dir / Path(url).name
        try:
            entry = download(session, url, dest)
            print(f"받음: {url} -> {dest}")
        except AuthFetchError as e:
            print(f"인증/접근 차단, 중단: {url} ({e})")
            return EXIT_AUTH
        except TransientFetchError as e:
            print(f"일시적 오류, 건너뜀: {url} ({e})")
            entry = _skip_entry(url, "skipped")
        except SchemaFetchError as e:
            print(f"스키마 오류, 건너뜀: {url} ({e})")
            entry = _skip_entry(url, "schema_error")
            schema_errors += 1
        _append_manifest(manifest_path, entry)
        time.sleep(delay_s)

    if schema_errors:
        print(f"\n주의: {schema_errors}건은 응답 구조가 예상과 달라 확인이 필요합니다.")
        return EXIT_SCHEMA
    return EXIT_OK


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--page-url", required=True, help="목록 페이지 URL")
    parser.add_argument("--out-dir", type=Path, required=True, help="다운로드·매니페스트 저장 폴더")
    parser.add_argument("--delay", type=float, default=1.0, help="요청 간 대기 시간(초)")
    args = parser.parse_args()
    return run(args.page_url, args.out_dir, args.delay)


if __name__ == "__main__":
    sys.exit(main())
