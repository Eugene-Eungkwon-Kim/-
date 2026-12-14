import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bid_price_review import (
    extract_bid_price_figures,
    grade,
    missing_sections,
    validate_calculations,
)

# 실제 샘플(예상낙찰가_산정검토서_Pepper-0001)의 수치를 그대로 쓴 축약 본문.
SAMPLE = """예상낙찰가 산정 검토서
지역 낙찰가율 적용법 · 사례비교 산정 · 시장여건 조정 병행 검토

1. 물건의 표시
소재지 서울특별시 강남구 역삼동 755-4 110동 402호
공시가격 2,329,000,000원 (2026년 공동주택가격)

2. 평가 결론
시장가치(기준가격) 3,350,000,000원 KB 시세 상위 평균가 · 기준일 2026-09-25
① 지역 낙찰가율 적용법 3,073,290,000원 시장가치 × 지역 낙찰가율 91.74%
② 사례비교 산정
유사 낙찰사례 비교법 2,827,000,000원 시장가치 3,348,000,000원 × 사례 비율 0.8445
최종 산정가격 (시장여건 조정) 3,271,000,000원 32.71억원 · 시장가치 대비 97.64%

3. 시장가치 산정 근거
거래사례 기준 시장가치 2026-09-12 3,348,000,000원 (동일 단지·유사 면적 실거래 적용)

4. 예상낙찰가 산정
4-1. 지역 낙찰가율 적용법
적용 낙찰가율 91.74% — 강남구 / 아파트 최근 3개월 사례 9건

4-2. 사례비교 산정 — 유사 낙찰사례 비교법
적용 비율 인근 사례 5건의 낙찰가액 ÷ 단지 최고 거래가 평균 = 0.8445

4-3. 시장여건 조정 — 시장 여건 반영 조정
시장가치의 98%를 상한, 공시가격의 126%를 하한으로 둠
조정 낙찰가율 0.9764 → 시장가치 × 조정 낙찰가율 = 3,271,000,000원

5. 종합 검토 의견
최종 산정가격은 시장여건 조정에 의한 32.71억원(3,271,000,000원)으로 함.

6. 자료 출처 및 유의사항
본 검토서는 감정평가서가 아니며 투자·여신 승인을 뜻하지 않음.
"""

ALL_SECTION_TITLES = [
    "1. 물건의 표시", "2. 평가 결론", "3. 시장가치 산정 근거",
    "4. 예상낙찰가 산정", "5. 종합 검토 의견", "6. 자료 출처 및 유의사항",
]


def test_extract_bid_price_figures_matches_real_sample():
    f = extract_bid_price_figures(SAMPLE)
    assert f.market_value == 3_350_000_000
    assert f.regional_rate_price == 3_073_290_000
    assert f.regional_rate == 91.74
    assert f.comparable_price == 2_827_000_000
    assert f.comparable_base_price == 3_348_000_000
    assert f.comparable_ratio == 0.8445
    assert f.adjusted_rate == 0.9764
    assert f.final_price == 3_271_000_000
    assert f.reference_price == 2_329_000_000
    assert f.upper_bound_pct == 98
    assert f.lower_bound_pct == 126


def test_missing_sections_none_missing_for_full_document():
    assert missing_sections(ALL_SECTION_TITLES) == []


def test_missing_sections_detects_absent_section():
    titles = [t for t in ALL_SECTION_TITLES if "종합 검토 의견" not in t]
    assert missing_sections(titles) == ["종합 검토 의견"]


def test_validate_calculations_real_sample_is_internally_consistent():
    figures = extract_bid_price_figures(SAMPLE)
    issues = validate_calculations(figures)
    assert issues == []
    assert grade(issues, missing=[]) == "적정"


def test_validate_calculations_detects_large_deviation():
    figures = extract_bid_price_figures(SAMPLE)
    broken = replace(figures, final_price=2_000_000_000)
    issues = validate_calculations(broken)
    assert any("시장여건 조정" in i.field for i in issues)
    assert grade(issues, missing=[]) == "추가확인"


def test_validate_calculations_flags_upper_bound_violation():
    figures = extract_bid_price_figures(SAMPLE)
    broken = replace(figures, final_price=3_340_000_000, adjusted_rate=0.9970)
    issues = validate_calculations(broken)
    assert any(i.field == "상한 초과" for i in issues)


def test_grade_missing_section_overrides_issues():
    assert grade(issues=[], missing=["5. 종합 검토 의견"]) == "추가확인"


def test_extract_bid_price_figures_raises_on_unrelated_text():
    try:
        extract_bid_price_figures("아무 관계 없는 평범한 텍스트입니다.")
        assert False, "ValueError를 기대했지만 발생하지 않음"
    except ValueError:
        pass


def test_extract_tolerates_parenthesized_numbering_instead_of_circled():
    """①②③ 대신 (1)(2)(3)을 쓰는 서식도 같은 값을 뽑아야 한다."""
    variant = SAMPLE.replace("①", "(1)").replace("②", "(2)")
    f = extract_bid_price_figures(variant)
    assert f.regional_rate_price == 3_073_290_000
    assert f.comparable_price == 2_827_000_000


def test_extract_tolerates_missing_internal_spacing():
    """단어 사이 공백이 없는 레이블("거래사례기준시장가치")도 찾아야 한다."""
    variant = SAMPLE.replace("거래사례 기준 시장가치", "거래사례기준시장가치")
    f = extract_bid_price_figures(variant)
    assert f.comparable_base_price == 3_348_000_000


def test_extract_tolerates_synonym_final_price_label():
    """'최종 산정가격' 대신 '최종 예상낙찰가'를 쓰는 서식도 지원해야 한다."""
    variant = SAMPLE.replace("최종 산정가격", "최종 예상낙찰가")
    f = extract_bid_price_figures(variant)
    assert f.final_price == 3_271_000_000


def test_extract_tolerates_land_price_label_instead_of_apartment():
    """아파트 공시가격 대신 토지 공시지가를 쓰는 서식도 지원해야 한다."""
    variant = SAMPLE.replace("공시가격", "공시지가")
    f = extract_bid_price_figures(variant)
    assert f.reference_price == 2_329_000_000


def test_extract_error_message_lists_how_many_candidates_failed():
    """후보가 전부 실패하면 몇 개를 시도했는지가 에러 메시지에 남아야 한다
    (디버깅 시 "①만 안 됐나 전부 안 됐나"를 바로 구분할 수 있게)."""
    broken = SAMPLE.replace("공시가격", "그런거없음")
    try:
        extract_bid_price_figures(broken)
        assert False, "ValueError를 기대했지만 발생하지 않음"
    except ValueError as e:
        assert "2개 후보 모두 실패" in str(e)


def test_pipeline_through_real_pdf_extraction(tmp_path):
    """report_analyzer.extract_text()가 실제로 뽑아낸 텍스트로도 끝까지 동작하는지 확인.
    지금까지의 테스트는 전부 SAMPLE 문자열을 직접 넣었을 뿐, pdfplumber가 실제로
    PDF에서 뽑아낸 텍스트(줄바꿈·공백이 달라질 수 있음)로는 한 번도 검증하지
    않았다 — 이 테스트가 그 구간을 메운다."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    from report_analyzer import analyze, extract_text

    # 기본 Helvetica는 한글을 지원하지 않아 글자가 깨져 추출된다(실제로 "n"
    # 같은 글자로 치환됨) — CID 폰트를 등록해야 한글이 그대로 추출된다.
    pdfmetrics.registerFont(UnicodeCIDFont("HYSMyeongJo-Medium"))

    pdf_path = tmp_path / "review.pdf"
    c = canvas.Canvas(str(pdf_path))
    c.setFont("HYSMyeongJo-Medium", 10)
    y = 800
    for line in SAMPLE.splitlines():
        c.drawString(72, y, line)
        y -= 14
        if y < 40:
            c.showPage()
            c.setFont("HYSMyeongJo-Medium", 10)
            y = 800
    c.save()

    text = extract_text(pdf_path)
    result = analyze(text, source=str(pdf_path))
    assert any("예상낙찰가" in s.title for s in result.sections)
    assert missing_sections([s.title for s in result.sections]) == []

    figures = extract_bid_price_figures(text)
    assert figures.final_price == 3_271_000_000
    assert validate_calculations(figures) == []
    assert grade([], missing=[]) == "적정"
