"""예상낙찰가 산정 검토서 전용 분석 — 금액 재계산 검증과 등급 판정.

"예상낙찰가 산정 검토서"(NPL/경매 낙찰가 추정 문서, 감정평가서 아님)는 섹션
구조뿐 아니라 숫자들이 서로 산식으로 묶여 있다(예: 시장가치 × 조정낙찰가율 =
최종산정가격). 이 모듈은 본문에서 그 숫자들을 뽑아 산식을 재계산해보고,
문서가 스스로 적어둔 상·하한 범위를 지켰는지 확인한 뒤, avm_project의
GRADE_COLORS 체계(적정/확인필요/편차주의/추가확인)로 등급을 매긴다.

실제 샘플 1건(Pepper-0001)을 기준으로 만들었다 — 다른 사례에서 레이블이나
산식이 다르게 나타나면 이 파일의 패턴을 그에 맞게 넓혀야 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REQUIRED_SECTION_KEYWORDS = [
    "물건의 표시",
    "평가 결론",
    "시장가치 산정 근거",
    "예상낙찰가 산정",
    "종합 검토 의견",
    "자료 출처",
]

_WON = r"([\d,]+)\s*원"
_PCT = r"([\d.]+)\s*%"


@dataclass
class BidPriceFigures:
    market_value: int  # 시장가치(기준가격)
    regional_rate_price: int  # ① 지역 낙찰가율 적용법 금액
    regional_rate: float  # 지역 낙찰가율 (%)
    comparable_price: int  # ② 사례비교 산정 금액
    comparable_base_price: int  # 사례비교 산정의 기준가격(거래사례 기준 시장가치 등, 시장가치와 다를 수 있음)
    comparable_ratio: float  # 적용 비율 (0~1)
    adjusted_rate: float  # 조정 낙찰가율 (0~1)
    final_price: int  # 최종 산정가격
    reference_price: int  # 공시가격
    upper_bound_pct: float  # 시장가치 대비 상한 (%)
    lower_bound_pct: float  # 공시가격 대비 하한 (%)


# GRADE_COLORS(CLAUDE.md) 순서대로: 등급이 뒤로 갈수록 심각하다.
GRADE_ORDER = ["적정", "확인필요", "편차주의", "추가확인"]
# 재계산 편차에 따른 등급 경계값 — 이 임계값보다 큰 첫 등급을 적용한다.
_DEVIATION_GRADE_BOUNDS = [(0.005, "적정"), (0.015, "확인필요"), (0.03, "편차주의")]


def _deviation_grade(deviation: float) -> str:
    for bound, label in _DEVIATION_GRADE_BOUNDS:
        if deviation <= bound:
            return label
    return "추가확인"


@dataclass
class ValidationIssue:
    field: str
    message: str
    severity: str  # GRADE_ORDER의 값 중 하나 (적정 제외, 문제가 있을 때만 생성됨)


def _won(label: str, text: str) -> int:
    m = re.search(re.escape(label) + r".{0,40}?" + _WON, text, re.DOTALL)
    if not m:
        raise ValueError(f"금액 항목을 찾을 수 없습니다: {label}")
    return int(m.group(1).replace(",", ""))


def _pct(label: str, text: str) -> float:
    m = re.search(re.escape(label) + r".{0,40}?" + _PCT, text, re.DOTALL)
    if not m:
        raise ValueError(f"비율 항목을 찾을 수 없습니다: {label}")
    return float(m.group(1))


def _comparable_base_price(text: str) -> int:
    """사례비교 산정은 '시장가치(기준가격)'가 아니라 별도 기준가격을 쓸 수 있다
    (예: '거래사례 기준 시장가치'). 있으면 그걸, 없으면 시장가치로 대체한다."""
    try:
        return _won("거래사례 기준 시장가치", text)
    except ValueError:
        return _won("시장가치(기준가격)", text)


def extract_bid_price_figures(text: str) -> BidPriceFigures:
    """본문에서 핵심 금액·비율을 뽑는다. 못 찾으면 ValueError(스키마 오류)."""
    ratio_m = re.search(r"적용\s*비율.{0,80}?=\s*([\d.]+)", text, re.DOTALL)
    if not ratio_m:
        raise ValueError("적용 비율(사례비교 산정)을 찾을 수 없습니다.")
    adjusted_m = re.search(r"조정\s*낙찰가율\s*([\d.]+)\s*→", text)
    if not adjusted_m:
        raise ValueError("조정 낙찰가율을 찾을 수 없습니다.")

    return BidPriceFigures(
        market_value=_won("시장가치(기준가격)", text),
        regional_rate_price=_won("① 지역 낙찰가율 적용법", text),
        regional_rate=_pct("적용 낙찰가율", text),
        comparable_price=_won("② 사례비교 산정", text),
        comparable_base_price=_comparable_base_price(text),
        comparable_ratio=float(ratio_m.group(1)),
        adjusted_rate=float(adjusted_m.group(1)),
        final_price=_won("최종 산정가격", text),
        reference_price=_won("공시가격", text),
        upper_bound_pct=_pct("시장가치의", text),
        lower_bound_pct=_pct("공시가격의", text),
    )


def missing_sections(section_titles: list[str]) -> list[str]:
    """필수 섹션 키워드 중 어느 제목에도 안 걸린 것을 반환한다."""
    joined = " ".join(section_titles)
    return [kw for kw in REQUIRED_SECTION_KEYWORDS if kw not in joined]


def _check_product(field: str, base: int, rate: float, reported: int) -> ValidationIssue | None:
    expected = base * rate
    deviation = abs(reported - expected) / expected if expected else 1.0
    severity = _deviation_grade(deviation)
    if severity == "적정":
        return None
    return ValidationIssue(
        field=field,
        message=(f"{field}: 보고값 {reported:,}원, 재계산값 {expected:,.0f}원 "
                  f"(편차 {deviation:.2%})"),
        severity=severity,
    )


def validate_calculations(f: BidPriceFigures) -> list[ValidationIssue]:
    """보고된 금액이 산식(기준값 × 비율)과 맞는지, 상·하한을 지켰는지 검증."""
    issues = [
        _check_product("지역 낙찰가율 적용법", f.market_value, f.regional_rate / 100,
                        f.regional_rate_price),
        _check_product("사례비교 산정", f.comparable_base_price, f.comparable_ratio,
                        f.comparable_price),
        _check_product("시장여건 조정(최종 산정가격)", f.market_value, f.adjusted_rate,
                        f.final_price),
    ]

    upper = f.market_value * f.upper_bound_pct / 100
    lower = f.reference_price * f.lower_bound_pct / 100
    if f.final_price > upper:
        issues.append(ValidationIssue(
            "상한 초과", f"최종 산정가격 {f.final_price:,}원 > 상한 {upper:,.0f}원", "추가확인"))
    if f.final_price < lower:
        issues.append(ValidationIssue(
            "하한 미달", f"최종 산정가격 {f.final_price:,}원 < 하한 {lower:,.0f}원", "추가확인"))

    return [i for i in issues if i is not None]


def grade(issues: list[ValidationIssue], missing: list[str]) -> str:
    """GRADE_COLORS 체계(CLAUDE.md)로 등급을 매긴다 — 가장 심각한 등급을 그대로 쓴다."""
    if missing:
        return "추가확인"
    if not issues:
        return "적정"
    return max(issues, key=lambda i: GRADE_ORDER.index(i.severity)).severity
