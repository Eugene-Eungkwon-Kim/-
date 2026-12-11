#!/usr/bin/env python3
"""평가서 분석 CLI — PDF/DOCX/TXT 평가서에서 구조와 기본 통계를 뽑는다.

"예상낙찰가 산정 검토서" 형식(제목에 "예상낙찰가"가 들어간 문서)은 구조 추출에
더해 금액 산식 재계산 검증과 등급 판정(GRADE_COLORS)까지 자동으로 수행한다.
그 외 형식은 아직 텍스트 추출·섹션 분리·기본 통계까지만 다룬다 — 실제 샘플이
더 생기면 해당 형식별 모듈을 bid_price_review.py와 같은 방식으로 추가한다.

사용 예:
  python analyze.py report.pdf
  python analyze.py report.docx --json out.json
"""

import argparse
import json
import sys
from pathlib import Path

from bid_price_review import (
    extract_bid_price_figures,
    grade,
    missing_sections,
    validate_calculations,
)
from report_analyzer import analyze, extract_text


def print_bid_price_review(section_titles: list[str], text: str) -> int:
    """예상낙찰가 산정 검토서 전용 검증을 출력한다. 반환값은 종료 코드
    (금액 패턴을 못 찾으면 스키마 오류로 보고 3, 그 외는 0 — CLAUDE.md 오류
    분류 규약과 동일하게, 등급이 나쁘더라도 검증 자체가 성공했으면 0이다)."""
    print("예상낙찰가 산정 검토서로 인식 — 금액 산식 검증 수행")

    missing = missing_sections(section_titles)
    if missing:
        print(f"  누락된 필수 섹션: {', '.join(missing)}")

    try:
        figures = extract_bid_price_figures(text)
    except ValueError as e:
        print(f"  스키마 오류: 금액 패턴을 찾을 수 없습니다 — {e}")
        print(f"  등급: {grade([], missing)}")
        return 3

    issues = validate_calculations(figures)
    if issues:
        for issue in issues:
            print(f"  [{issue.severity}] {issue.message}")
    else:
        print("  산식 재계산 결과: 전부 일치")
    print(f"  등급: {grade(issues, missing)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="평가서 분석 (PDF/DOCX/TXT)")
    parser.add_argument("report", help="분석할 평가서 파일 경로")
    parser.add_argument("--json", help="분석 결과를 저장할 JSON 파일 경로")
    args = parser.parse_args()

    path = Path(args.report)
    if not path.exists():
        print(f"오류: 파일을 찾을 수 없습니다: {path}")
        return 1

    try:
        text = extract_text(path)
    except ValueError as e:
        print(f"오류: {e}")
        return 1

    result = analyze(text, source=str(path))

    print(f"파일: {result.source}")
    print(f"글자 수: {result.char_count:,}  단어 수: {result.word_count:,}  줄 수: {result.line_count:,}")
    print(f"감지된 섹션: {len(result.sections)}개")
    for section in result.sections:
        preview = section.body.strip().replace("\n", " ")[:60]
        line = f"  - {section.title}"
        if preview:
            line += f"  ({preview}...)"
        print(line)

    bid_review_exit = 0
    if "예상낙찰가" in text[:200] or any("예상낙찰가" in s.title for s in result.sections):
        print()
        bid_review_exit = print_bid_price_review([s.title for s in result.sections], text)

    if args.json:
        payload = {
            "source": result.source,
            "char_count": result.char_count,
            "word_count": result.word_count,
            "line_count": result.line_count,
            "sections": [
                {"title": s.title, "start_line": s.start_line, "body": s.body.strip()}
                for s in result.sections
            ],
        }
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\nJSON 저장: {args.json}")

    return bid_review_exit


if __name__ == "__main__":
    sys.exit(main())
