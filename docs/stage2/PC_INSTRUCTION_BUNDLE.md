# PC 실행 지시문: 2단계 묶음 연구 (로그 타깃 + 같은 단지 과거 시세)

대상: 키와 데이터가 있는 PC의 Claude. 설계와 사전 등록 규칙은 `docs/stage2/STAGE2_BUNDLE_DESIGN.md`(같은 브랜치)가 정본이다.
데이터는 국토교통부 RTMS **공개** 아파트 매매 실거래(서울 강남구)이며 Loan4U 내부 데이터가 아니다. 결과 문서에 이 점을 반드시 적는다.

## 0. 범위와 금지 (먼저 읽는다)

할 일: 아래 순서로 **개발 시도 1회**를 실행하고, 결과를 보고한 뒤 **멈춘다.**

금지:
- 최종 홀드아웃(`--phase final`)을 실행하지 않는다. 별도 승인 전까지 열지 않는다.
- 개발 시도 2·3회는 사용자가 지시하기 전에는 실행하지 않는다.
- `avm_project/scripts/`의 코드를 수정하지 않는다(연구 신원 해시가 바뀐다). 필요한 변경은 보고서의 "제안"에만 적는다.
- 감사 임계값을 올리지 않는다. 예외는 사전 선언한 `group_overlap=1.00` 하나뿐이다.
- 기본 브랜치를 수정하거나 병합하지 않고, PR을 만들지 않는다.
- 원본 거래·주소·키를 저장소나 외부에 올리지 않는다. 보고서에는 집계 수치만 쓴다.
- 이전 연구(1단계, 2단계)의 저널·장부·`rtms_stage2` 산출물을 삭제하거나 덮어쓰지 않는다.
- 데이터 접근이 막히면 기다리지 말고 실제 오류 메시지와 필요한 설정을 보고서에 적고 `BLOCKED`로 올린다.

## 1. 준비

1. 저장소를 최신으로 받고 브랜치 `claude/stage2-bundle-impl-12290850`을 체크아웃한다.
2. 이 브랜치에서 결과용 **새 브랜치**를 만든다: `claude/stage2-bundle-run-<YYYYMMDD>`. 원격에 같은 이름이 있으면 시각을 붙여 다른 이름을 쓴다.
3. 먼저 시험을 돌려 통과를 확인한다(저장소 `avm_project/`에서):
   `tests/test_stage2_bundle_eval.py tests/test_build_stage2_features.py tests/test_stage1_preflight.py tests/test_real_data_holdout.py tests/test_real_data_eval_cli.py tests/test_real_data_eval.py tests/test_real_data_contract.py tests/test_audit_thresholds.py tests/test_stage1_report_check.py tests/test_stage1_cli_flow.py tests/test_stage1_cross_check.py tests/test_study_ledger.py`
   실패하면 시작하지 않고 실패 목록을 보고한다(환경 문제인지 코드 문제인지 구분해서).
4. 데이터 루트(`loan4u_avm_data`)를 찾고 `rtms_stage1/trades.csv`를 확인한다. 아래 값과 다르면 **멈추고 보고**한다.
   - 기대: 계약월 202201~202610, 약 12,688행(2단계 보고서 기준). 이 파일이 2단계 이후 다시 수집되어 바뀌었다면 스냅샷이 달라진 것이므로 사실만 적고 사용자 판단을 받는다.
5. 키 값은 출력하지 않는다. 재수집은 하지 않는다(이 연구는 기존 `trades.csv`를 쓴다).

## 2. 피처 만들기

데이터 루트에서(`avm_project/`):
`python scripts/build_stage2_features.py --data-root <loan4u_avm_data> --with-complex-ref`

- 산출물은 `<root>/rtms_stage2_bundle/`(trades.csv, manifest.json). 이미 있으면 종료 코드 75로 거부된다. 덮어쓰지 말고 이유를 보고한다.
- 마지막 줄 `features:`의 목록을 **그대로** 피처로 쓴다(`area floor build_year ref_ppa ref_value cx_ref_ppa cx_ref_n cx_ref_value dong_00..`).
- 출력된 `행 N -> M (지수 창 부족으로 제외 K)`를 기록한다.
- 점검: 컬럼이 누락되거나 결측이 있으면 시도를 쓰기 전에 원인을 보고한다.

## 3. 개발 시도 1 (사전 등록: 전체 묶음)

연구 저널과 장부는 **새 경로**를 쓴다. 데이터 루트와 저장소 밖에 둔다(예: `<작업폴더>\study_bundle_<날짜>`, `<작업폴더>\ledger_bundle_<날짜>.jsonl`). 이전 연구의 경로를 재사용하지 않는다.

`python scripts/real_data_eval.py --phase development --data-root <root> --manifest <root>\rtms_stage2_bundle\manifest.json --table trades --target price --time-col trade_date --key-cols complex_id --features <2절 features 그대로> --target-transform log --audit-threshold group_overlap=1.00 --study-dir <새 저널> --ledger <새 장부> --out <작업폴더>\bundle_eval_run1.json`

- `--audit-threshold`에는 `group_overlap=1.00`만 넣는다. 결과는 항상 **PROVISIONAL**이다.
- 입력 오류(종료 코드 75)가 청구 전에 걸리면 시도가 소진되지 않는다. 저널의 `attempt-1.claim.json` 유무로 소진 여부를 확인하고 보고한다.
- 결과가 `correlation`, `dependence`, `split_gap` 플래그로 BLOCKED면 임계값을 올리지 않고 관측값과 함께 그대로 보고한다.

## 4. 판정 규칙 (결과를 보기 전에 고정됨)

- 후보 모델: 검증 MAPE가 가장 낮은 모델(동률이면 검증 R²가 높은 쪽).
- 개발 합격: R² > 0.84이고 MAPE < 0.105인 모델이 하나 이상.
- R² 0.98 이상이면 누수를 의심하고 피처를 다시 점검해서 기록한다.
- `by_complex_novelty`에서 **신규 단지 MAPE가 기존 단지의 1.5배 이상**이면 단지 암기 의존을 의심하고 판정에서 일반화 성능으로 인정하지 않는다고 적는다(점검 도구가 경고를 낸다).
- 결과가 미달이면 **같은 검증 구간으로 더 조정하지 않는다.** 시도 2·3으로 새 피처 후보를 시험하지 않는다.

## 5. 점검과 보고

1. `python scripts/stage1_report_check.py <작업폴더>\bundle_eval_run1.json`로 판정을 다시 계산한다. 불일치나 경고가 있으면 모두 그대로 적는다.
2. 저장소의 `docs/stage2/`에 다음만 둔다(새 브랜치에 커밋):
   - `BUNDLE_REPORT.md`: `docs/PC_MISSION_STAGE1.md` 7절 형식(판정 / 데이터 / 매핑 / 실행 이력 / 누수 감사 해석 / 한계와 주의 / 다음 제안)을 따르고, 아래를 추가한다.
     - 데이터 성격(공개 RTMS, Loan4U 내부 아님), 개발 시도 사용량(1/3), 최종 0/1
     - 2단계(`docs/stage2/STAGE2_REPORT.md`)와의 비교표(검증 R², MAPE: 같은 모델끼리). 구간이 달라 직접 비교가 아니면 그렇게 적는다
     - 모델별 신규/기존 단지 표(점검 도구 출력 그대로)
     - 로그 변환의 편향 확인: 원 단위 평균 부호 오차(과소/과대 예측 경향)를 집계 한 줄로
     - 사전 등록 규칙과 달라진 점이 있으면 그 사실(없으면 "없음")
   - `bundle_eval_run1.json`과 `manifest.json`(원본 행은 올리지 않는다). 1MB를 넘지 않게 한다.
3. 새 브랜치를 푸시한다. 네트워크 오류는 최대 4번 재시도한다.
4. 채팅에는 마지막에 다음 5줄만 남긴다.
   ```
   판정: <DEVELOPMENT_ONLY(PROVISIONAL) | BLOCKED(...)> — 한 줄 근거
   브랜치: claude/stage2-bundle-run-<날짜> (푸시 완료)
   데이터: rtms_stage2_bundle, <행 수>, <기간>
   최고 모델 검증: R² <값>, MAPE <값> / 신규 단지 MAPE <값> vs 기존 <값> / 합격선 충족 <n>/7
   다음 입력 필요: <없음 | 구체적 항목>
   ```
5. 여기서 멈춘다. 시도 2·3과 최종 홀드아웃은 사용자의 지시를 기다린다.

## 6. 결과 이후 (사용자 결정)

| 결과 | 다음 |
|---|---|
| 합격, 신규 단지도 양호 | 독립 검토자 승인 기록 후 최종 홀드아웃 별도 승인 |
| 합격, 신규 단지 나쁨 | 일반화 성능으로 인정하지 않음. 3단계로 가지 않음 |
| 미달, 감사 통과 | 사전 규칙대로 더 조정하지 않음. 입지·단지 속성 또는 PC의 Loan4U 내부 데이터로 새 연구 |
| BLOCKED | 임계값 변경 없이 원인 보고 |
