# 평가서분석 (evaluation-report-analysis)

조직 내부용 평가서 분석 프로젝트입니다. 이 저장소의 다른 프로젝트(모바일 파일 정리 도구, MAARS, AVM)와 마찬가지로 독립적인 하위 프로젝트로 관리합니다.

다루는 평가서는 **부동산 감정평가서가 아니라 "예상낙찰가 산정 검토서"**(NPL/경매 낙찰가 추정 문서, `avm_project`의 NPL/경매 작업과 같은 계열)입니다. 실제 샘플(Pepper-0001) 기준으로 확인했습니다.

## 현재 상태 — v2 (구조 추출 + 금액 산식 검증 + 등급 판정)

```bash
pip install -r requirements.txt

python analyze.py 검토서.pdf
python analyze.py 검토서.docx --json 결과.json
```

지원 형식: PDF, DOCX, TXT. 제목이나 섹션에 "예상낙찰가"가 들어간 문서는 자동으로 `bid_price_review.py`의 검증을 추가로 수행합니다:

1. **필수 섹션 누락 검증** — 물건의 표시 / 평가 결론 / 시장가치 산정 근거 / 예상낙찰가 산정 / 종합 검토 의견 / 자료 출처
2. **금액 산식 재계산** — 시장가치 × 지역낙찰가율 = ①금액, (거래사례) 기준가격 × 적용비율 = ②금액, 시장가치 × 조정낙찰가율 = 최종산정가격이 실제로 맞는지 재계산해 비교
3. **상·하한 검증** — 문서가 스스로 적은 상한(시장가치 대비 %)·하한(공시가격 대비 %) 범위를 최종 산정가격이 지켰는지 확인
4. **등급 판정** — `CLAUDE.md`의 `GRADE_COLORS` 체계(적정/확인필요/편차주의/추가확인)를 그대로 적용. 필수 섹션 누락이나 상·하한 위반은 바로 "추가확인"

금액 패턴을 못 찾으면(문서 형식이 다르거나 레이블이 다르면) 크래시 대신 "스키마 오류"로 보고하고 종료 코드 3을 반환합니다 — 저장소 전역 오류 분류 규약과 동일합니다.

## 아직 안 정해진 것 / 알려진 한계

- **다른 서식**: `bid_price_review.py`는 실제 샘플 1건을 기준으로 만들었습니다. 번호 표기(①②③ ~ (1)(2)(3) ~ 1)2)3)), 단어 사이 공백 유무, 일부 동의어(최종 산정가격/최종 예상낙찰가, 공시가격/공시지가)는 자동으로 흡수하지만, 이건 추측으로 넓힌 것이지 다른 실제 샘플로 검증된 건 아닙니다. 산식 구성 자체가 다른 검토서가 나오면 여전히 패턴을 새로 넓혀야 합니다.
- **스캔 이미지(OCR)**: 지금은 텍스트 레이어가 있는 PDF/DOCX만 지원합니다. 스캔본이 입력이라면 OCR 단계가 추가로 필요합니다.
- **등급 경계값**: `_DEVIATION_GRADE_BOUNDS`(0.5%/1.5%/3%)는 임시로 정한 값입니다. 실제 운영 기준이 정해지면 조정이 필요합니다.

## 구조

```
evaluation-report-analysis/
├── analyze.py              # CLI 진입점
├── report_analyzer.py      # 텍스트 추출 + 섹션 분리 + 통계 (공통 로직)
├── bid_price_review.py     # 예상낙찰가 산정 검토서 전용: 금액 산식 검증 + 등급 판정
├── requirements.txt        # 런타임 의존성 (pdfplumber, python-docx)
├── requirements-dev.txt    # 테스트 의존성 (pytest, reportlab)
└── tests/
    ├── test_report_analyzer.py
    └── test_bid_price_review.py
```

## 테스트

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests/ -q
```
