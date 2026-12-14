"""국토부 RTMS 계열 실거래 API 공통 처리 — 페이지 순회, 재시도, 해제 거래 판정.

네 수집기(korea_api / _industrial / _commercial / _land)가 각자 들고 있던
"pageNo=1, numOfRows=10000 한 번" 호출을 여기로 모았다. 실제 API는 한 페이지
상한이 있어(data.go.kr 계열 보편 1,000) 거래가 많은 시군구·월은 뒷부분이
조용히 잘렸다 — totalCount 를 보고 페이지를 끝까지 넘긴다.
"""

import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

import requests

from app.integrations.http_client import AuthFetchError, SchemaFetchError, TransientFetchError

logger = logging.getLogger(__name__)

PAGE_SIZE = 1000
# data.go.kr 공통 응답 코드. 03(데이터 없음)은 오류가 아니라 빈 결과다.
OK_CODES = {0, 3}
AUTH_CODES = {20, 21, 22, 30, 31, 32, 33}
TRANSIENT_CODES = {2, 4, 5}
# 게이트웨이가 XML 대신 평문/다른 루트로 인증 오류를 줄 때 본문에 남는 표식.
AUTH_MARKERS = (
    "SERVICE_KEY_IS_NOT_REGISTERED", "SERVICE_ACCESS_DENIED", "DEADLINE_HAS_EXPIRED",
    "UNREGISTERED_IP", "LIMITED_NUMBER_OF_SERVICE_REQUESTS", "TEMPORARILY_DISABLE_THE_SERVICEKEY",
    "UNSIGNED_CALL",
)
CANCEL_TAGS = ("해제여부", "cdealType")
# 해제 여부 표시가 비어도 해제일이 찍혀 있으면 해제 거래다(공개 RTMS 호출 코드들도 이렇게 판정).
CANCEL_DATE_TAGS = ("해제사유발생일", "cdealDay")


def _tag_text(item: ET.Element, tag: str) -> str:
    el = item.find(tag)
    return el.text.strip() if el is not None and el.text else ""


def is_cancelled(item: ET.Element) -> bool:
    """해제된 거래(해제여부 'O' 또는 해제일 기재)는 비교사례로 쓰면 안 된다."""
    if any(_tag_text(item, tag).upper() == "O" for tag in CANCEL_TAGS):
        return True
    return any(_tag_text(item, tag) for tag in CANCEL_DATE_TAGS)


def _safe_error(error: Exception) -> str:
    # 요청 예외 문자열에 serviceKey 가 그대로 실려 로그에 남는다.
    return re.sub(r"(serviceKey=)[^&\s)]+", r"\1***", str(error))


def _page_stats(xml_text: str) -> Tuple[Optional[int], int]:
    """(totalCount, 이 페이지의 item 수). 파싱 불가면 (None, 0) — 오류 판정은 수집기 _parse_xml 몫."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None, 0
    total_text = root.findtext(".//totalCount")
    try:
        total = int(total_text) if total_text else None
    except ValueError:
        total = None
    return total, len(root.findall(".//item"))


def _raise_for_code(code_text: str, message: str) -> None:
    try:
        code = int(code_text)
    except ValueError:
        raise SchemaFetchError(f"응답 코드를 해석할 수 없음: {code_text!r} {message}") from None
    if code in OK_CODES:
        return
    detail = f"API 오류 응답: {code_text} - {message}"
    if code in AUTH_CODES:
        raise AuthFetchError(detail)
    if code in TRANSIENT_CODES:
        raise TransientFetchError(detail)
    raise SchemaFetchError(detail)


def parse_items(xml_text: str) -> List[ET.Element]:
    """응답 코드를 분류(인증/일시적/스키마)한 뒤 item 목록을 돌려준다. 데이터 없음(03)은 빈 목록."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        if any(marker in xml_text for marker in AUTH_MARKERS):
            raise AuthFetchError(f"인증 오류 응답: {xml_text[:200]}") from e
        raise SchemaFetchError(f"XML 파싱 오류(응답 구조 변경 가능성): {e}") from e
    code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or ""
    message = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or ""
    _raise_for_code(code.strip(), message.strip())
    return root.findall(".//item")


def _classify_http_error(error: requests.HTTPError) -> Optional[Exception]:
    """재시도해도 소용없는 HTTP 오류면 그 예외를, 재시도할 오류면 None."""
    status = error.response.status_code if error.response is not None else None
    if status in (401, 403):
        return AuthFetchError(f"인증 오류 (HTTP {status})")
    if status == 429 or (status is not None and 500 <= status < 600):
        return None
    return SchemaFetchError(f"예기치 않은 HTTP 오류 ({status})")


def _get_with_retry(session: requests.Session, url: str, params: Dict[str, object],
                    timeout: int, retry: int, label: str, debug: bool) -> str:
    last_error: Optional[Exception] = None
    for attempt in range(retry):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            if debug:
                logger.info(f"[DEBUG] {label} p{params['pageNo']} 원본 응답(앞 2000자):\n{resp.text[:2000]}")
            return resp.text
        except requests.HTTPError as e:
            fatal = _classify_http_error(e)
            if fatal is not None:
                raise fatal from None  # 원 예외 문자열에 serviceKey 가 실린 URL이 들어 있다
            last_error = e
        except requests.RequestException as e:
            last_error = e
        logger.warning(f"API 오류 (시도 {attempt + 1}/{retry}) [{label}]: {_safe_error(last_error)}")
        time.sleep(1 * (attempt + 1))
    raise TransientFetchError(f"API 최대 재시도 초과: {label} ({_safe_error(last_error)})")


def fetch_all_pages(session: requests.Session, url: str, params: Dict[str, object], *,
                    timeout: int = 30, retry: int = 3, label: str = "",
                    debug: bool = False, page_size: int = PAGE_SIZE) -> List[str]:
    """totalCount 만큼 pageNo 를 넘기며 모든 페이지의 원본 XML 을 모은다."""
    pages: List[str] = []
    fetched = 0
    page = 1
    while True:
        page_params = {**params, "pageNo": page, "numOfRows": page_size}
        text = _get_with_retry(session, url, page_params, timeout, retry, label, debug)
        pages.append(text)
        total, n_items = _page_stats(text)
        fetched += n_items
        if total is None or n_items == 0 or fetched >= total:
            return pages
        page += 1
