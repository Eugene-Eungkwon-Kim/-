"""scripts/collect_kreri.py 검증 (DEV-4 골격).

실제 kreri.re.kr 페이지 구조는 아직 모르므로 `fetch_listing()`은
검증 대상이 아니다(호출 시 NotImplementedError). 여기서는 자료
종류와 무관하게 확정된 부분 — 다운로드, 오류 분류, 매니페스트
기반 재개, 종료 코드 — 만 가짜 세션으로 검증한다.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from app.integrations.http_client import AuthFetchError, SchemaFetchError, TransientFetchError
from collect_kreri import EXIT_AUTH, EXIT_NOT_IMPLEMENTED, EXIT_OK, EXIT_SCHEMA, run


class FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content


def _listing(urls: list[str]):
    def fn(session, page_url):
        return urls
    return fn


class TestRunNotImplemented:
    def test_default_listing_fn_returns_not_implemented_code(self, tmp_path):
        """fetch_listing을 주입하지 않으면(= 실제 파서 미구현) 75로 끝난다, 트레이스백 아님."""
        code = run("http://kreri.example/32", tmp_path)
        assert code == EXIT_NOT_IMPLEMENTED


class TestRunDownloadPaths:
    def test_all_files_download_successfully(self, tmp_path, monkeypatch):
        calls = []

        def fake_get_with_retry(session, url, **kwargs):
            calls.append(url)
            return FakeResponse(f"content-of-{url}".encode())

        monkeypatch.setattr("collect_kreri.get_with_retry", fake_get_with_retry)

        code = run("http://kreri.example/32", tmp_path, delay_s=0,
                    listing_fn=_listing(["http://x/a.csv", "http://x/b.csv"]))

        assert code == EXIT_OK
        assert calls == ["http://x/a.csv", "http://x/b.csv"]
        assert (tmp_path / "a.csv").read_bytes() == b"content-of-http://x/a.csv"
        manifest_lines = (tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(manifest_lines) == 2

    def test_auth_error_stops_immediately(self, tmp_path, monkeypatch):
        def fake_get_with_retry(session, url, **kwargs):
            raise AuthFetchError("403")

        monkeypatch.setattr("collect_kreri.get_with_retry", fake_get_with_retry)

        code = run("http://kreri.example/32", tmp_path, delay_s=0,
                    listing_fn=_listing(["http://x/a.csv", "http://x/b.csv"]))

        assert code == EXIT_AUTH
        # 중단됐으므로 두 번째 파일은 시도조차 안 됨 — 매니페스트도 비어 있다
        assert not (tmp_path / "manifest.jsonl").exists()

    def test_transient_error_is_skipped_and_run_still_succeeds(self, tmp_path, monkeypatch):
        def fake_get_with_retry(session, url, **kwargs):
            raise TransientFetchError("3회 재시도 후 실패")

        monkeypatch.setattr("collect_kreri.get_with_retry", fake_get_with_retry)

        code = run("http://kreri.example/32", tmp_path, delay_s=0,
                    listing_fn=_listing(["http://x/a.csv"]))

        assert code == EXIT_OK
        entry = (tmp_path / "manifest.jsonl").read_text(encoding="utf-8")
        assert '"status": "skipped"' in entry

    def test_schema_error_is_recorded_and_run_reports_exit_3(self, tmp_path, monkeypatch):
        def fake_get_with_retry(session, url, **kwargs):
            raise SchemaFetchError("예기치 않은 응답")

        monkeypatch.setattr("collect_kreri.get_with_retry", fake_get_with_retry)

        code = run("http://kreri.example/32", tmp_path, delay_s=0,
                    listing_fn=_listing(["http://x/a.csv"]))

        assert code == EXIT_SCHEMA
        entry = (tmp_path / "manifest.jsonl").read_text(encoding="utf-8")
        assert '"status": "schema_error"' in entry

    def test_listing_auth_error_stops_before_any_download(self, tmp_path):
        def listing_fn(session, page_url):
            raise AuthFetchError("목록 페이지도 막힘")

        code = run("http://kreri.example/32", tmp_path, listing_fn=listing_fn)

        assert code == EXIT_AUTH


class TestResume:
    def test_rerun_skips_already_downloaded_urls(self, tmp_path, monkeypatch):
        calls = []

        def fake_get_with_retry(session, url, **kwargs):
            calls.append(url)
            return FakeResponse(b"data")

        monkeypatch.setattr("collect_kreri.get_with_retry", fake_get_with_retry)
        urls = ["http://x/a.csv", "http://x/b.csv"]

        run("http://kreri.example/32", tmp_path, delay_s=0, listing_fn=_listing(urls))
        assert len(calls) == 2

        code = run("http://kreri.example/32", tmp_path, delay_s=0, listing_fn=_listing(urls))

        assert code == EXIT_OK
        assert len(calls) == 2  # 재실행에서 새로 받은 게 없음 — 멱등

    def test_rerun_retries_only_the_previously_skipped_url(self, tmp_path, monkeypatch):
        attempts = {"n": 0}

        def flaky_get_with_retry(session, url, **kwargs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise TransientFetchError("첫 시도는 실패")
            return FakeResponse(b"data")

        monkeypatch.setattr("collect_kreri.get_with_retry", flaky_get_with_retry)
        urls = ["http://x/a.csv"]

        first = run("http://kreri.example/32", tmp_path, delay_s=0, listing_fn=_listing(urls))
        assert first == EXIT_OK  # 일시적 오류만으로는 전체 실패가 아님

        second = run("http://kreri.example/32", tmp_path, delay_s=0, listing_fn=_listing(urls))

        assert second == EXIT_OK
        assert attempts["n"] == 2  # 재실행에서 "skipped" 였던 항목만 다시 시도함
