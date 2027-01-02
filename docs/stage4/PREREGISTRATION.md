# 4단계 사전등록 (작성 2026-12-30, 실행 전)

상태: **실행하지 않음.** 시험 데이터를 수집하기 전에 필요한 결정은 모두 반영했다.

## 고정하는 것
- 데이터: RTMS 공개 아파트 매매 실거래, 강남구(11680). Loan4U 내부 데이터 아님
- 수집: 202201~202704. 시험 구간 `--test-start 2026-11-01`
- 피처: 3단계와 동일 (`area`, `floor`, `build_year`, `ref_ppa`, `ref_value`, `dong_*`, `cx_rel`, `cx_n`)
- 학습: `--log-target`, `linear`은 표준화 후 학습. target·시점·키는 이전과 동일
- 합격선: R² > 0.84, MAPE < 10.5% (변경하지 않음)
- 감사: `correlation` 0.95, `dependence` 0.10, `split_gap` 0.10. 초과하면 BLOCKED (`dependence`는 아래 조건부 예외 1건)
- `group_overlap`: 1.00 재지정 (검사를 끄는 값이며 결과는 PROVISIONAL). 보고서 `subgroups`의 이력 유무별 지표를 함께 적는다
- 패키지: `avm_project/requirements-stage4.txt`


## 결정된 것
- **기존 홀드아웃(2026-02-19 이후 1,860건)은 4단계의 개발 데이터(학습·검증)로 흡수한다** (2026-12-30 사용자 승인). 이 행들은 채점한 적이 없다. 이후 유일한 홀드아웃은 새 기간(202611~)이며, 직전 설계안의 "계속 열지 않는다"는 이 결정으로 대체한다
- **합격 판정은 현행대로 7개 모델 전부 합격**이다 (2026-12-30 사용자 결정). 주 모델을 따로 두지 않으며 코드 변경은 없다
- **`cx_rel`의 `dependence` 조건부 재지정 허용** (2026-12-30 사용자 승인, 새 데이터를 보기 전). 지시서 S7의 물리·입지 속성 범위를 넓히는 예외다
  1. 1회차는 출력된 명령 그대로 실행한다
  2. 1회차의 감사 플래그가 `dependence`의 `cx_rel` **하나뿐**일 때만 2회차를 실행한다. `--audit-threshold group_overlap=1.00 dependence=<관측 r2_drop 을 0.05 단위로 올림>`
  3. 다른 피처의 `dependence`, `correlation`, `split_gap` 이 하나라도 있으면 BLOCKED 이며 2회차는 없다
  4. 임계값 옵션은 검사 전체에 적용되므로 "`cx_rel` 만"은 2번 조건으로 지킨다. 보고서에 관측값과 재지정 값을 적는다

## 중단 기준
- 202201~202704 중 확정되지 않은 달이 하나라도 있거나 시험 구간이 1,000건 미만이면 평가하지 않는다
- 개발 실행은 1회. 추가 실행은 입력·환경 오류, 또는 위의 `cx_rel` 조건에 해당할 때만
- 개발 검증 미달이면 같은 개발 데이터로 피처를 더 조정하지 않는다
- 최종 홀드아웃은 사용자 승인 후 1회

## 실행 환경과 보존
- 전용 가상환경(Python 3.13.x)에 `requirements-stage4.txt` 와 `pytest` 를 설치한다. `avm_project/requirements.txt` 환경과 섞지 않는다
- 개발과 최종은 같은 PC, 같은 가상환경, 같은 커밋에서 실행한다. 클라우드 컨테이너처럼 사라지는 환경에서는 실행하지 않는다
- 1회차 이후에는 `git pull`, 패키지·Python 갱신, 재수집, 재준비를 하지 않는다. 코드 해시, Python·SQLite·패키지 버전, 데이터 해시 중 하나만 달라도 최종이 거부된다
- 저널(`avm_work/stage4-study`), 장부(`avm_custody/stage4-ledger.jsonl`), 데이터 루트를 저장소 밖에 백업한다
- 1회차 전에 커밋 해시, `pip freeze`, `rtms_stage3/trades.csv` 의 SHA-256 을 기록한다

## 2회차와 최종 명령
- 모두 1회차에 출력된 명령에서 아래만 바꾼다. `--study-dir`, `--ledger`, 데이터 옵션은 그대로 둔다
- 2회차(`cx_rel` 조건일 때만): `--audit-threshold group_overlap=1.00 dependence=<값>`, `--out <...>/avm_work/eval_s4_run2.json`
- 최종(사용자 승인 후): 승인한 회차의 옵션 그대로 `--phase final --approved-attempt <N>`, `--out <...>/avm_work/eval_s4_final.json`

## 미승인 권장안 (1회차 전에 사용자가 정한다)
아래는 아직 결정이 아니다.
1. 개발 검증이 합격선 미달이면 최종을 열지 않는다. 현재 코드는 감사만 통과하면 최종을 허용한다
2. 시험 구간이 1,000건 미만이면 날짜별 건수만 보고 `--end-month` 를 한 달씩 늘려 기다린다
3. 보고는 `docs/stage4/STAGE4_REPORT.md` 와 평가 JSON(`git add -f`)을 새 결과 브랜치에 올린다. 원본 행·키는 올리지 않는다

## 실행 순서
```bash
pip install -r avm_project/requirements-stage4.txt
# DATAGOVKR_DECODING_KEY 는 환경 변수로만 설정 (avm_project/.env 에 두지 않는다)
python avm_project/scripts/collect_stage1_rtms.py --data-root <...>/loan4u_avm_data --sgg 11680 --start 202201 --end 202704
# 수집기가 출력하는 '다음 명령'은 실행하지 않는다 (아래 '수집 후 확인')
python avm_project/scripts/prepare_stage4_data.py --data-root <...>/loan4u_avm_data   # 종료 0일 때만 평가 명령 출력
# 출력된 명령을 그대로 1회 실행 (group_overlap=1.00 재지정 포함)
```

## 수집 후 확인
- 수집기가 끝에 출력하는 `다음 명령:` 은 **1단계 평가 명령**이다. 실행하지도 복사하지도 않고 `prepare_stage4_data.py` 로 넘어간다
  - 그 명령은 `stage1-study` 저널과 `stage1-ledger.jsonl` 로 `rtms_stage1` 데이터를 평가한다. 1단계는 개발 평가 3/3 으로 마감됐다(`docs/stage1/CLOSURE.md`)
  - 4단계 평가에는 `prepare_stage4_data.py` 가 종료 0으로 출력한 명령(`stage4-study`)만 쓴다
- `빠진 단위가 있습니다` 가 출력되면 다음 단계로 가지 않고 같은 수집 명령을 다시 실행한다. 일시 오류만 있으면 **종료 코드가 0** 이므로 종료 코드만 보지 않는다
- 종료 2(인증), 3(응답 구조 오류 또는 0건), 75(인자 오류)면 멈추고 출력 내용을 확인한다
- 수집기는 `python-dotenv` 가 있으면 `avm_project/.env` 도 읽는다. 키를 환경 변수로만 쓰려면 그 파일에 키가 없어야 한다

## 미확인
- 로그 타깃과 `linear` 수정 후의 성능 (실데이터로 실행한 적 없음)
- 신고 지연 2개월 가정, 해제 거래의 시점별 가용성, 다른 구·내부 데이터 성능
