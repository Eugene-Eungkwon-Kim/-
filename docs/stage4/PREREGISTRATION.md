# 4단계 사전등록 (작성 2026-12-30, 실행 전)

상태: **실행하지 않음.** 아래 '미결정' 항목은 시험 데이터를 수집하기 전에 정한다.

## 고정하는 것
- 데이터: RTMS 공개 아파트 매매 실거래, 강남구(11680). Loan4U 내부 데이터 아님
- 수집: 202201~202704. 시험 구간 `--test-start 2026-11-01`
- 피처: 3단계와 동일 (`area`, `floor`, `build_year`, `ref_ppa`, `ref_value`, `dong_*`, `cx_rel`, `cx_n`)
- 학습: `--log-target`, `linear`은 표준화 후 학습. target·시점·키는 이전과 동일
- 합격선: R² > 0.84, MAPE < 10.5% (변경하지 않음)
- 감사: `correlation` 0.95, `dependence` 0.10, `split_gap` 0.10. 초과하면 BLOCKED
- `group_overlap`: 1.00 재지정 (검사를 끄는 값이며 결과는 PROVISIONAL). 보고서 `subgroups`의 이력 유무별 지표를 함께 적는다
- 패키지: `avm_project/requirements-stage4.txt`

## 중단 기준
- 새 기간 중 확정되지 않은 달이 있거나 시험 구간이 1,000건 미만이면 평가하지 않는다
- 개발 실행은 1회. 추가 실행은 입력·환경 오류일 때만
- 개발 검증 미달이면 같은 개발 데이터로 피처를 더 조정하지 않는다
- 최종 홀드아웃은 사용자 승인 후 1회

## 미결정 (사용자)
1. **주 모델과 합격 판정**: 7개 전부 합격인지, 사전에 정한 주 모델 하나인지. 주 모델로 lightgbm을 고르면 3단계 검증 결과를 보고 고른 것임을 보고서에 적는다
2. **기존 홀드아웃(2026-02-19 이후 1,860건)**: `--test-start 2026-11-01`이면 이 행들이 개발(학습·검증)에 들어간다.
   - (가) 허용: 새 기간(202611~)이 유일한 홀드아웃이 된다
   - (나) 계속 미사용: 개발 구간 끝을 지정하는 옵션이 추가로 필요하고, 학습 자료가 오래된 것만 남는다
   - 직전 설계안의 "기존 홀드아웃은 계속 열지 않는다"는 이 옵션 구조와 맞지 않았다. (가) 또는 (나)를 정하기 전에는 실행하지 않는다

## 실행 순서
```bash
pip install -r avm_project/requirements-stage4.txt
# DATAGOVKR_DECODING_KEY 는 환경 변수로만 설정
python avm_project/scripts/collect_stage1_rtms.py --data-root <...>/loan4u_avm_data --sgg 11680 --start 202201 --end 202704
python avm_project/scripts/prepare_stage4_data.py --data-root <...>/loan4u_avm_data   # 종료 0일 때만 평가 명령 출력
# 출력된 명령을 1회 실행 (group_overlap=1.00 재지정은 --audit-threshold group_overlap=1.00 추가)
```

## 미확인
- 로그 타깃과 `linear` 수정 후의 성능 (실데이터로 실행한 적 없음)
- 신고 지연 2개월 가정, 해제 거래의 시점별 가용성, 다른 구·내부 데이터 성능
