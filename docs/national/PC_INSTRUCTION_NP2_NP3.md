# PC 실행 지시문: 전국 데이터 NP2(점검) → NP3(피처 생성과 점검)

대상: PC의 Claude. 설계는 `docs/national/NATIONAL_DESIGN.md`. 이 지시문은 **모델 점수를 계산하지 않는다.**
데이터는 `platform.db :: tx_apt_bulk`(국토교통부 아파트 매매 적재본). Loan4U 내부 경매·NPL 데이터가 아니다.
계산은 모두 저장소 스크립트가 한다(`inspect_national_source.py`, `build_national_features.py`, `check_national_output.py`). 직접 집계 코드를 새로 짜지 않는다.

## 0. 금지

- 기존 작업 폴더(예: `D:/npl-avm-system`)와 그 origin, 실행 중인 프로세스, 기존 파이썬 환경을 바꾸지 않는다. 패키지를 설치하거나 업그레이드하지 않는다(필요하면 사용자 승인을 받는다).
- `real_data_eval.py`를 실행하지 않는다(개발 시도 보호). 모델을 학습하거나 점수를 계산하지 않는다. NP4는 이 지시문의 범위가 아니다.
- 원천 DB와 스냅샷, **E:의 어떤 파일도** 수정하거나 새로 쓰지 않는다. DB는 읽기 전용으로만 연다. 모든 출력은 3절의 scratch 루트에 둔다.
- **2026-01-19 이후 거래의 가격·면적 등 값은 읽거나 집계하지 않는다.** 스크립트가 그 구간은 날짜와 건수만 센다. 스크립트 밖에서 그 구간 값을 조회하지 않는다.
- 개별 거래, 주소, `pnu`, 거래키를 저장소·보고서·채팅에 쓰지 않는다. 집계만 쓴다.
- 저장소 코드(`avm_project/scripts/`)를 수정하지 않는다. 필요한 변경은 보고서 "제안"에만 적는다.
- 기본 브랜치 수정·병합, PR 생성 금지. 이전 연구(저널, 장부, 산출물) 삭제·덮어쓰기 금지. 푸시는 사용자 확인을 받은 뒤 새 브랜치 하나에만 한다.
- 막히면 기다리지 말고 실제 오류와 필요한 조치를 보고서에 적어 `BLOCKED`로 보고한다.

## 1. 준비 (실행 전 확인, 하나라도 어긋나면 시작하지 않고 보고)

1. 기존 폴더 밖의 **새 빈 폴더**에 복제한다. 브랜치와 SHA는 사용자가 알려 준 값과 일치해야 한다(`git rev-parse HEAD`).
   `git clone --depth 1 --branch <브랜치> --single-branch https://github.com/Eugene-Eungkwon-Kim/- <새 폴더>\loan4u-avm`
2. 환경 점검(설치 없음): `python --version`과 numpy, pandas 버전을 기록하고, `avm_project`에서
   `set PYTHONDONTWRITEBYTECODE=1` 후 `python -m pytest -q -p no:cacheprovider tests/test_build_national_features.py tests/test_national_checks.py`를 실행한다. 모두 통과해야 한다. scikit-learn이 없으면 평가기 사전 점검 시험 1개만 건너뛰는 것이 정상이다. 실패하면 설치하지 말고 실패 목록과 버전을 보고한다.
3. 스냅샷 확인: `E:\DATA_ACTIVE\loan4u_avm_data\snapshots_20261222\platform.db`의 크기와 수정시각을 적고 PC 1단계 보고서의 값과 같은지 본다. 다르면 멈추고 보고한다.
4. 같은 폴더에 `platform.db-wal`, `platform.db-journal`, `platform.db-shm`이 있으면 쓰는 중인 DB이므로 멈추고 보고한다. 이 DB를 읽는 실행 중 프로세스가 있어도 시작하지 않는다(읽기 경합으로 이전 평가가 매우 오래 걸렸다). 큰 DB 읽기는 한 번에 하나만 실행한다.
5. scratch 루트를 만든다: `<새 폴더>\scratch\loan4u_avm_data` (이 이름의 폴더여야 한다). 이 아래에만 쓴다.

## 2. NP2: 스키마·품질 점검 (집계만)

1. 매니페스트 `<scratch 루트>\national_manifest.json`을 만든다. PC 1단계의 `docs/stage1/manifest.json` 형식을 따르되, 경로는 **E:의 DB 절대 경로**(매니페스트는 절대 경로를 허용한다), `"source": {"format": "sqlite", "table": "tx_apt_bulk"}`, 테이블 이름 `apt_trades`, 컬럼은 `price, trade_date, complex_id(pnu), area, floor, build_year, sido_code`로 매핑한다. 취소를 나타내는 컬럼이 있으면 `canceled`로 매핑하고 없으면 뺀다. dtypes는 가격·면적·층·건축년도·시도 코드 numeric, 계약일 datetime, `complex_id` string.
   컬럼 이름은 `python avm_project\scripts\inspect_columns.py <DB 경로> --table tx_apt_bulk --names-only`로 본다. **`--names-only` 없이 실행하지 않는다**(행을 읽어 2026-01-19 이후 값의 범위가 출력될 수 있다). 값의 형식은 NP2 보고서로 확인한다. 취소 컬럼(`해제`·`취소`·`cancel`·`cdeal` 등)이 있으면 반드시 `canceled`로 매핑한다.
2. 실행:
   `python avm_project\scripts\inspect_national_source.py --manifest <scratch>\national_manifest.json --table apt_trades --dev-end 2026-01-19 --out <scratch>\np2.json`
   종료 코드 0이면 `NP2_OK`, 3이면 스크립트의 중단 조건(`blockers`)에 해당, 75면 입력 오류다.
3. `np2.json`을 `docs/national/np2_inspect.json`으로 복사하고 `docs/national/NP2_REPORT.md`에 요약한다: 행 수와 월별 건수, 이후 구간(시험) 행 수와 마지막 날짜, 값 분위수와 결측률, `pnu` 19자리 비율·시군구 수·필지당 거래 수, `sido_code`와 `pnu` 앞 2자리 일치율, 취소 컬럼의 값 종류, 중복 건수.

판단과 중단 기준 (스크립트의 `blockers`가 비어 있어도 아래는 사람이 본다):
- `pnu` 19자리 비율 < 90%, 또는 시군구 수나 시군구별 행 수 분포가 앞 5자리가 시군구 코드가 아님을 시사하면 **여기서 멈추고** 사용자에게 돌아온다.
- 이후 구간 행 수 < 5만이면 사실을 적고 사용자 판단을 받는다.
- `sido_code`와 `pnu` 앞 2자리 일치율 < 98%면 지수 대체 사슬이 흔들리므로 원인 후보를 적고 사용자 판단을 받는다.
- 취소 컬럼이 있으면 `top_values`를 본다. `-`는 취소 아님으로 센다. `0000-00-00` 같은 다른 자리표시자가 있으면 멈추고 보고한다(취소 비율 10% 초과는 스크립트가 막는다). 취소 컬럼이 이름 목록에 **실제로 없을 때만** `--allow-no-cancel-column`을 붙이고, 이전 PC 1단계 연구도 취소 규칙을 쓰지 않았다는 점과 함께 "없음"으로 기록한다.
- 학습·검증 구간 중 `pnu` 결측이 5%를 넘으면 스크립트가 막는다(평가기가 거부하는 기준).
- 개발 구간의 정확히 같은 날짜 중복 행 비율이 0.5%를 넘으면 사실을 적고 사용자 판단을 받는다. 이번 빌더는 중복을 제거하지 않는다(설계 9절).

## 3. NP3: 파생 스냅샷 생성과 점검 (점수 없음)

NP2에서 멈추지 않았을 때만 진행한다.

1. 생성:
   `python avm_project\scripts\build_national_features.py --data-root <scratch 루트> --manifest <scratch>\national_manifest.json --table apt_trades`
   출력은 `<scratch 루트>\national_stage1\`(`trades.csv`, `manifest.json`, `build_summary.json`). 이미 있으면 거부된다(덮어쓰지 말고 이유를 보고). 소요 시간을 기록한다.
   원천 해시는 `--hash-source`를 붙이면 `build_summary.json`에 기록된다. DB가 크면 오래 걸리므로 다른 읽기 작업이 없을 때만 쓰고, 생략하면 보고서에 "해시 미계산"이라고 적는다(파일명·크기·수정시각과 빌더 해시는 항상 기록된다).
2. 점검(홀드아웃 불변성 포함):
   `python avm_project\scripts\check_national_output.py --output-folder <scratch 루트>\national_stage1 --manifest <scratch>\national_manifest.json --table apt_trades --dev-end 2026-01-19 --test-start 2026-01-20 --invariance --out <scratch>\np3.json`
   - 이 점검은 원천을 메모리에서 복제해 2026-01-19 이후 가격에 0.5를 곱한 뒤 빌더를 한 번 더 돌려, 개발 구간 피처가 한 칸이라도 달라지는지 비교한다(DB를 복사하지 않는다). 메모리를 원천 크기의 몇 배 쓰므로 여유 메모리를 먼저 확인하고, 부족하면 시도하지 말고 보고한다.
   - `holdout_invariance_mismatches`가 `{}`가 아니면 **즉시 중단**하고 불일치 컬럼과 건수만 보고한다.
   - `evaluator_preflight.status`가 `failed`면 이유를 보고한다. `skipped`(scikit-learn 없음)는 사실로 기록한다. 이 사전 점검은 청구(claim)를 만들지 않고 점수도 계산하지 않는다.
3. `np3.json`을 `docs/national/np3_check.json`으로, `build_summary.json`을 `docs/national/np3_build_summary.json`으로 복사하고 `docs/national/NP3_REPORT.md`에 요약한다: 소요 시간, 이유별 제외 건수, 출력 행 수, 모든 피처의 결측률과 범위, 월별 `idx_sgg` 전국 중위가 시간에 따라 합리적으로 움직이는지, **시도별** 자기 지역 지수 비율과 이력 없는 행 비율(자기 시군구 지수 비율이 절반 미만인 시도가 있으면 표시), 분할 경계 예상(개발 구간 학습·검증 행 수와 시험 구간 행 수, 평가기 사전 점검 결과), 불변성 결과, 환경 버전.

## 4. 보고

1. `docs/national/` 아래의 위 파일들을 새 브랜치 `claude/national-np23-<YYYYMMDD>`에 커밋한다(같은 이름이 있으면 시각을 붙인다). 푸시는 사용자 확인 후 한다. 원본 행, `pnu`, 가격 목록, 절대 경로는 올리지 않는다.
2. 채팅에는 마지막에 다음 5줄만 남긴다.
   ```
   판정: <NP2_OK | NP3_OK | BLOCKED(...)> — 한 줄 근거
   브랜치: claude/national-np23-<날짜> (<푸시 완료 | 커밋만, 푸시 대기>)
   데이터: tx_apt_bulk, 개발 구간 <행 수>, 시험 구간 <행 수>(날짜만)
   점검: pnu 19자리 <비율>, 시군구 <수>, 홀드아웃 불변성 <일치|불일치>, 이력 없는 행 <비율>, 평가기 사전 점검 <ok|failed|skipped>
   다음 입력 필요: <없음 | 구체적 항목>
   ```
3. 여기서 멈춘다. 개발 시도(NP4)는 이 결과를 본 뒤 별도 지시문으로 진행한다.
