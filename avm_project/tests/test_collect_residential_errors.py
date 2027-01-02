"""주거용 수집의 실패가 종료 코드에 반영되는지 확인한다. 네트워크 없이 HTTP 응답을 흉내 낸다."""
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import collect_all_transactions as collector_script
from app.integrations.http_client import AuthFetchError


def _body(items: str, total: int) -> str:
    return ("<response><header><resultCode>000</resultCode></header>"
            f"<body><items>{items}</items><totalCount>{total}</totalCount></body></response>")


class _Reply:
    def __init__(self, status: int, text: str) -> None:
        self.status_code, self.text = status, text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


def _collect(monkeypatch: pytest.MonkeyPatch, broken: str, status: int, text: str) -> dict:
    def fake_get(_session: requests.Session, url: str, **_: object) -> _Reply:
        return _Reply(status, text) if broken in url else _Reply(200, _body("", 0))

    monkeypatch.setattr(requests.Session, "get", fake_get)
    monkeypatch.setattr("time.sleep", lambda *_: None)
    everything = collector_script.build_collectors("dummy")
    residential = everything["residential"]
    only = {"residential": collector_script.Collector(residential.label, residential.fetch, lambda *_: {})}
    return collector_script.collect(None, only, ["11680"], 2026, 12, pause_sec=0)


@pytest.mark.parametrize("status, text, bucket, exit_code", [
    (200, _body("<item><renamed>1</renamed></item>", 1), "schema_errors", 3),
    (404, "", "schema_errors", 3),
    (500, "", "failed_calls", 0),
])
def test_failed_home_type_is_counted(monkeypatch: pytest.MonkeyPatch, status: int, text: str,
                                     bucket: str, exit_code: int) -> None:
    results = _collect(monkeypatch, "OffiTrade", status, text)
    assert results["residential"][bucket] == 1
    assert collector_script._exit_code(results) == exit_code


@pytest.mark.parametrize("status, text", [
    (403, ""),
    (200, "<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>30</returnReasonCode>"
          "</cmmMsgHeader></OpenAPI_ServiceResponse>"),
])
def test_auth_error_stops_the_run(monkeypatch: pytest.MonkeyPatch, status: int, text: str) -> None:
    with pytest.raises(AuthFetchError):
        _collect(monkeypatch, "OffiTrade", status, text)


def test_records_from_working_types_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    api = collector_script.build_collectors("dummy")["residential"].fetch.__self__
    monkeypatch.setattr("time.sleep", lambda *_: None)

    def fetch(_sgg: str, _year: int, _month: int, kind: str) -> list:
        if kind == "오피스텔":
            raise ValueError("boom")
        return [kind]

    monkeypatch.setattr(api, "_fetch", fetch)
    only = {"residential": collector_script.Collector(
        "r", api.fetch_all_types, lambda _db, records: {"inserted": len(records)})}
    stats = collector_script.collect(None, only, ["11680"], 2026, 12, pause_sec=0)["residential"]
    assert (stats["fetched"], stats["inserted"], stats["schema_errors"]) == (2, 2, 1)
