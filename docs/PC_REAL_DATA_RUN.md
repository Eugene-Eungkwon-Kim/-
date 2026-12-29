# PC에서 실데이터 평가 돌리기

클라우드 세션은 PC의 C:/D:/E: 드라이브에 접근할 수 없어서, 실데이터 평가는 PC에서
직접 실행한다. 이 문서는 `avm_project/scripts/real_data_eval.py`(DEV-2 계약 + DEV-3 평가)
실행 절차다. 결과는 **개발용 기본 규칙 기준의 오프라인 평가**이며 운영 검증이 아니다
(보고서의 `rules_source`, `operational_validation: false`).

## 1. 준비 (최초 1회)

```powershell
git fetch origin
git checkout claude/mobile-file-organization-AuPIl
git pull
pip install pandas numpy scikit-learn lightgbm xgboost duckdb
```

## 2. 데이터 루트

`loan4u_avm_data` 폴더(비어 있지 않아야 함)의 경로를 `--data-root`로 넘긴다. 예:
`<드라이브>:\loan4u_avm_data`. 환경변수 `AVM_DATA_ROOT`는 `--data-root` 대신 쓸 수 없고,
이 CLI는 항상 인자를 요구한다. 드라이브 문자는 어디든 상관없다(E: 전용 아님).

Codex가 2026-10-23 PC에서 확인한 위치(읽기만 함, 이후 바뀌었을 수 있음): 데이터 루트가 드라이브
바로 밑이 아니라 `E:\DATA_ACTIVE\loan4u_avm_data`이고, 그 아래
`phase_A_migration_20260907_175713\npl_avm_integrated.db`와
`auction_precedents_delta_onbid-official-20261023-v1.sqlite`가 있었다. 둘 다 경매·NPL 계열 이름이라
실거래(RTMS) 테이블인지는 `inspect_columns.py`로 먼저 확인한다. `data_locator.py`의 자동 탐색은
드라이브 바로 밑과 그 한 단계 아래 폴더(`E:\DATA_ACTIVE\loan4u_avm_data` 같은 배치)까지 찾는다.

## 3. 실제 CSV의 컬럼 확인

Manifest는 컬럼 이름을 **추측하지 않는다**. 점검 도우미로 컬럼별 형식·결측률·샘플을 한 번에 본다.

```powershell
python avm_project\scripts\inspect_columns.py <드라이브>:\loan4u_avm_data\<파일>.csv --json-out <드라이브>:\loan4u_avm_data\columns.json
```

- 인코딩은 `utf-8-sig` → `cp949` 순으로 자동 판별한다(`--encoding`으로 지정 가능).
- 큰 파일은 앞 100,000행만 읽는다(`--max-rows`).
- 화면에 나오는 샘플 값을 공유하고 싶지 않으면 `--no-samples`를 붙인다.
- 출력 전체를 그대로 이 세션에 붙여 주면 Manifest를 바로 만들 수 있다.
- 주의 플래그: `thousands_commas`(금액의 쉼표 — `12,500` 같은 정확한 형식은 평가 경로가 자동으로 숫자로 변환),
  `leading_zeros`(식별자 — 숫자로 쓰지 말고 문자열 키로 사용), `date_like_yyyymmdd`(숫자로 보이는 날짜),
  `mixed_numeric`, `constant`, `all_blank`.
- 종료 코드: 0 정상, 75 입력 오류(파일 없음, 디코딩 불가, 데이터 행 없음).

### 3-1. 데이터가 DuckDB/SQLite 파일일 때

실거래 마트가 `.duckdb`나 `.db`(SQLite)이면 CSV로 내보낼 필요 없이 바로 읽는다(읽기 전용, 원본 수정 없음).
`duckdb` 파일을 읽으려면 `pip install duckdb`가 필요하다. 파일 형식은 확장자가 아니라 파일 머리글로 판별한다.

```powershell
# 1) 테이블 목록 (행 수, 컬럼 수, 컬럼명 일부)
python avm_project\scripts\inspect_columns.py <드라이브>:\loan4u_avm_data\<경로>\<파일>.duckdb

# 2) 고른 테이블의 컬럼 점검 (CSV와 같은 출력)
python avm_project\scripts\inspect_columns.py <드라이브>:\loan4u_avm_data\<경로>\<파일>.duckdb --table <테이블명> --json-out columns.json
```

- DB의 모든 값은 문자열로 읽은 뒤 `dtypes`로 변환한다. 따라서 식별자가 DB에서 정수형이면 앞자리 0은 이미 사라져 있다
  (이 경우 `leading_zeros` 플래그는 나오지 않는다).
- 큰 테이블은 점검 시 앞 100,000행만 읽는다(`--max-rows`). 평가(`real_data_eval.py`)는 매핑한 컬럼의 **전 행**을 메모리로 읽는다.

## 4. Manifest 작성

`<드라이브>:\loan4u_avm_data\manifest.json` (CSV 또는 DuckDB/SQLite, 상대 경로는 manifest 위치 기준):

```json
{
  "schema": "avm.real-data.manifest.v1",
  "tables": [
    {
      "name": "trades",
      "path": "<파일>.csv",
      "encoding": "cp949",
      "columns": {
        "<원본 거래금액 컬럼>": "price",
        "<원본 계약일 컬럼>": "trade_date",
        "<원본 단지/필지 키 컬럼>": "complex_id",
        "<원본 전용면적 컬럼>": "area",
        "<원본 층 컬럼>": "floor",
        "<원본 건축년도 컬럼>": "build_year"
      },
      "dtypes": {
        "price": "numeric", "trade_date": "datetime",
        "area": "numeric", "floor": "numeric", "build_year": "numeric"
      }
    }
  ]
}
```

DB 테이블을 쓰려면 `path`에 DB 파일을, `source`에 형식과 테이블을 적는다(`format`은 `duckdb` 또는 `sqlite`).
`columns`의 왼쪽은 DB의 **컬럼명**이고 `encoding`은 쓰지 않는다.

```json
{
  "name": "trades",
  "path": "loan4u_working_db/db/loan4u_rtms_comparable_mart.duckdb",
  "source": {"format": "duckdb", "table": "<테이블명>"},
  "columns": {"<DB 컬럼>": "price", "<DB 컬럼>": "trade_date", "<DB 컬럼>": "complex_id"},
  "dtypes": {"price": "numeric", "trade_date": "datetime"}
}
```

- 거래금액의 천 단위 쉼표(`12,500`)는 숫자 변환 때 자동 처리된다(정확한 형식만; `12,50`, `1,2` 같은 값은 무효 행).
- 그룹 키(`complex_id`)는 문자열로 유지된다(앞자리 0 보존).

## 5. 개발 실행 (기본)
같은 연구는 사전에 검토된 읽기 전용 스냅샷과 **동일한** `--study-dir`을 사용한다.
저널과 출력은 원본 데이터 루트 밖에 두고, 재실행마다 신규 출력 파일명을 사용한다.
이 CLI는 기존 70/15/15 시간순 분할을 유지하되 가격/키 유효성으로 경계가 이동하지 않게 원시 시점 순서에서 먼저 나눈다. 경계가 같은 시점의 거래 중간에 걸리면 가장 가까운 시점 변경 지점으로 옮기므로 구간 비율은 70/15/15 에서 조금 달라질 수 있다. 잘못된/미래 시점이 5% 를 넘으면 사전 정리한 새 스냅샷이 필요하다. 개발은 학습·검증만 검사·채점하며 테스트 구간의 날짜 분할 외 타깃/피처/키 감사는 수행하지 않는다.

```powershell
python avm_project\scripts\real_data_eval.py `
  --data-root <드라이브>:\loan4u_avm_data `
  --manifest <드라이브>:\loan4u_avm_data\manifest.json `
  --table trades --target price --time-col trade_date `
  --key-cols complex_id --features area floor build_year --phase development `
  --study-dir <작업폴더>\stage1-study --ledger <검토자 지정 위치>\stage1-ledger.jsonl `
  --out <작업폴더>\eval_run1.json
```

`--ledger`는 선택이지만 **첫 개발 실행부터** 모든 개발·최종 실행에 같은 경로로 붙인다(아래 5-2의 저널 한계 참고).
`--target/--time-col/--key-cols/--features`는 Manifest의 **매핑된 이름**(오른쪽 값)을 쓴다.
`--features`에는 타깃·시점·키를 넣을 수 없고, 2개 이상이어야 한다.

### 5-1. 감사 임계값 재지정 (진단용)

누수 감사는 기본 임계값으로 먼저 돌린다. 정당한 핵심 피처(예: 면적)나 같은 단지의 반복 거래 때문에 멈추면
`--audit-threshold 이름=값 ...`으로 해당 감사만 완화해 재실행할 수 있다
(`correlation`, `dependence`, `split_gap`, `group_overlap`). 재지정한 실행은 보고서에
`gate.provisional: true`, `leakage.overridden`(바꾼 감사 목록), `leakage.thresholds`(실제 값)로 남고,
운영 근거로 쓰면 안 된다. 어떤 감사를 완화할 수 있는지는 `docs/PC_MISSION_STAGE1.md` §4 S7을 따른다.

### 5-2. 승인된 최종 홀드아웃 평가
개발 최대 3회와 최종 최대 1회로 총 4회 한도를 유지한다. 감사가 통과된 개발 실행을 검증 성능과 사전 규칙만으로 선택한다. 독립 검토자가 미노출 홀드아웃과 개발 실행 번호·설정을 승인한 후 아래처럼 동일 설정으로 호출한다.

```powershell
python avm_project\scripts\real_data_eval.py `
  --data-root <드라이브>:\loan4u_avm_data --manifest <manifest.json> `
  --table trades --target price --time-col trade_date `
  --key-cols complex_id --features area floor build_year `
  --phase final --approved-attempt 1 `
  --study-dir <작업폴더>\stage1-study --ledger <검토자 지정 위치>\stage1-ledger.jsonl `
  --out <작업폴더>\eval_final.json
```

재지정 임계값이 있으면 승인된 값 그대로 전달한다. `final.claim.json`은 최종 검사·채점 이전에 독점적으로 생성되며 오류·실패·중단 시에도 삭제하지 않는다. 출력 실패는 저널의 `final.report.json`에서 복구한다. stale lock/손상은 검토자에게 보고하고 우회하지 않는다.
이 저널은 같은 디렉터리의 정상 CLI/API 호출을 제어하지만 임의로 새 경로를 사용하거나 원본을 직접 읽는 사람까지 막는 보안 경계는 아니다. 운영자는 저널과 데이터 접근권한을 분리하고, 이미 테스트 결과가 노출된 데이터는 새 홀드아웃으로 간주하지 않는다. DB는 WAL 없는 고정 스냅샷을 사용한다.

**저널이 막는 범위 (2026-12-21 합성 데이터로 직접 확인)**
- 막는 것: 이미 소진된 최종의 재실행, 4번째 개발 실행, 중간 시도 파일이 빠진 저널, 같은 연구에서 원본 파일이 바뀐 경우
  (`Final holdout already consumed`, `Development attempt limit reached`, `Noncontinuous attempt journal`, `Study identity changed`).
- 저널만으로는 막지 못하는 것: `final.claim.json`과 `final.report.json`을 **둘 다** 지우면 최종이 다시 실행되고, 저널 폴더를
  통째로 지우면 새 연구가 시작된다. 저널은 자기 삭제를 알 수 없기 때문이다.
- **`--ledger`로 막는 것** (2026-12-21 추가): 같은 스냅샷에 대한 개발·최종 청구를 저널 밖 파일에 한 줄씩 따로 남기고,
  다음 실행 전에 장부가 기억하는 청구가 저널에 그대로 있는지 대조한다. 위의 두 삭제는 `Journal lost final_claim ...`,
  `journal is missing`, `Journal lost development_claim N ...`으로 거부되고 청구는 새로 만들어지지 않는다.
  - 장부 경로는 **검토자가 지정**하며 데이터 루트와 저널 폴더 밖이어야 한다(안이면 거부). 저널과 **다른 위치·다른 권한**에 둔다.
  - **첫 실행부터 계속** 같은 경로를 쓴다. 장부 없이 한 청구는 장부가 모른다. 새 연구는 새 장부 파일로 시작한다.
  - 장부와 저널을 **둘 다** 지우면 여전히 재시작된다 — 보안 경계가 아니라 두 파일을 따로 관리하게 하는 장치다.
  - 최종 보고서에 `ledger_recorded`가 기록되며, 점검 도구는 최종인데 장부 기록이 없으면 경고한다.
- 장부를 쓰지 않았다면 절차로 보완한다 — 저널 폴더를 데이터 루트 밖의 접근 통제 위치에 두고, 최종이 끝나면 두 파일의 해시를 검토자가 따로 기록한다.

```powershell
Get-FileHash <작업폴더>\stage1-study\final.claim.json, <작업폴더>\stage1-study\final.report.json -Algorithm SHA256
```

## 6. 종료 코드와 해석

| 코드 | 의미 | 다음 행동 |
|---|---|---|
| 0 | 현재 단계의 7개 모델 모두 합격선(R² > 0.84, MAPE < 10.5%) 통과 | 개발 합격과 최종 합격 구분 |
| 3 | 합격선 미달 또는 누수 의심 | `gate.reasons` 확인 |
| 75 | 입력/검증(분할별 무효 행 5% 초과 등)/저널·승인 오류 | 원인 검토; 사전 점검 오류(컬럼명, 날짜 무효 5% 초과, 개발 구간 피처 결측)는 시도를 소진하지 않음; 청구 후 중단은 `*.abort.json`으로 확인하고 최종 청구 후 재실행 금지 |

- `gate.reasons == ["LEAKAGE_SUSPECTED"]`이고 `test_opened: false`면 테스트 **채점** 없이 멈춘 것이다. 최종 구간을 검증·감사했는지는 `holdout_accessed`로 구분한다. `leakage.flags`의 `check`가 원인이다(`correlation`, `dependence`,
  `split_gap`, `group_overlap`). 신호가 강한 단일 피처는 `dependence`에 걸릴 수 있으니
  플래그를 보고 해당 피처가 정당한지(예: 면적) 판단한다.
- `group_overlap`은 개발에서 train-val, 승인 후 최종에서 train-test를 기존 30% 기본값으로 검사한다.
- 개발 보고서는 `models.<name>.validation`만 포함한다. 최종 보고서의 승인된 검증 지표와 `models.<name>.test`에 `r2`, `mape`(소수), `mae`, `discrepancy`(%, 괴리율 평균),
  `median_discrepancy`가 있다.

- `gate_scope`는 validation/test, 최종만 CLEAN_PASS/CLEAN_FAIL 또는 PROVISIONAL_PASS/FAIL 판정이 가능하다. 개발은 DEVELOPMENT_CLEAN/PROVISIONAL(감사 성격)이고 누수는 BLOCKED다. 모든 결과의 `operational_validation`은 false다.

## 7. 결과 공유

`eval_report.json`은 원본 데이터를 포함하지 않는 요약이지만, 컬럼명·행 수·기간이 들어
있으므로 공유 전에 내용을 확인한다. 이 세션에 붙여넣으면 해석을 이어서 할 수 있다.

### 7-1. 보고서 자동 점검

공유 전에 한 번 돌리면 합격선 판정을 지표에서 다시 계산해 보고된 게이트와 대조하고, 커밋하면 안 되는
흔적(`validation.invalid_positions`, 1MB 초과)과 R² 0.98 이상 같은 누수 의심 수치를 경고한다.
읽기 전용이며 파일은 바꾸지 않는다. 실행 순서대로 여러 파일을 넘기면 이력 표도 만든다.

```powershell
python avm_project\scripts\stage1_report_check.py docs\stage1\eval_run1.json docs\stage1\eval_run2.json --out docs\stage1\check.md
```

개발 보고서는 검증 지표만 대조하며 DEVELOPMENT_CLEAN 또는 DEVELOPMENT_PROVISIONAL로 표기한다.
개발 보고서에 최종 지표가 섞이면 입력 오류로 거절한다. 누수로 중단된 실행은 LEAKAGE_BLOCKED로 표기한다.
최종 시도에서 누수로 중단돼도 시도는 소진된다. 승인된 최종 실행이 있으면 개발 결과보다 먼저 표시한다.
같은 연구의 이력만 입력하며 두 개 이상의 최종 보고서를 섞지 않는다. 과거 형식은 별도로 표시한다.
출력은 새 파일에만 작성한다. 이미 존재하는 파일을 덮어쓰지 않는다.

**개발 보고서와 최종 보고서는 한 번에 함께 입력한다.** 최종 보고서는 승인한 개발 시도의 보고서 SHA-256과 기준일(`as_of`),
분할 경계, 설정, 스냅샷, 검증 지표를 기록해 두며, 점검기는 함께 입력된 개발 보고서가 그 값과 같은지 대조한다. 해시가 다르면
파일이 바뀌었거나 다른 실행의 보고서라는 뜻이라 "불일치"로 표시하고 종료 코드 3을 낸다. 승인된 개발 시도의 보고서가 입력에
없으면 대조하지 못했다는 경고만 낸다. 그러므로 **`eval_run<N>.json`은 CLI가 만든 파일을 편집하거나 다른 도구로 다시 저장하지 말고
그대로 커밋한다.** Windows/git의 줄바꿈 변환(CRLF↔LF)은 허용한다.

대표 실행에는 기준일(`as_of`)과 시점이 깨졌거나 기준일 이후라서 사전 점검이 시점만 보고 제외한 행 수와 비율이 표시된다. 평가기는
5%까지 허용하지만 점검기는 2.5% 이상이면 원천 데이터의 시점 품질을 확인하라고 경고한다.

점검기 종료 코드는 평가 실행기의 종료 코드와 목적이 다르다. 0은 최종 또는 구버전 보고서의
CLEAN 합격과 판정 일치, 3은 개발 전용 또는 잠정·미달·차단·불일치, 75는 입출력·형식 오류다.
코드 0은 승인 기록의 진위나 운영 적합성을 보증하지 않는다. 지표 외에 운영 승인 및 원천 증빙을 확인한다.

### 7-2. 결과가 저장소에 도착하지 않을 때

푸시가 됐는지 확인하려면 PC에서 아래 네 줄의 출력을 **글자로 옮겨** 알려 준다(붙여넣기가 첨부되지 않을 수 있다).

```powershell
git branch --show-current
git remote -v
git status -sb
git log --oneline -3
```

- `git remote -v` 주소가 `github.com/Eugene-Eungkwon-Kim/-` 인지, 현재 브랜치가 `claude/stage1-realdata-<날짜>` 인지 확인한다.
  다른 이름(`main`, `codex/...`)이면 그 브랜치로 올라간 것이다.
- 푸시를 다시 실행하고 **마지막 줄**을 읽는다.

```powershell
git push -u origin HEAD
```

| 마지막 줄 | 뜻 | 조치 |
|---|---|---|
| `* [new branch] ... -> ...` 또는 `set up to track` | 성공 | 저장소 브랜치 목록에 보이는지 확인 |
| `Everything up-to-date` | 이미 올라감 | 다른 이름으로 올라갔을 수 있으니 브랜치 목록 확인 |
| `Authentication failed`, `Permission denied`, 403 | 로그인 또는 쓰기 권한 | 다시 로그인, 토큰에 저장소 쓰기 권한이 있는지 확인 |
| `! [rejected] ... (fetch first)`, `non-fast-forward` | 같은 이름 브랜치가 이미 있음 | 강제 푸시하지 말고 **새 이름**(날짜와 시각을 넣어)으로 푸시 — 이미 쓴 브랜치 이름은 재사용하지 않는다 |
| `Could not resolve host` | 네트워크 | 연결 확인 후 재시도 |
| `Repository not found` | 주소가 다른 저장소 | `git remote -v` 확인 |

푸시가 끝내 안 되면 GitHub 웹에서 올린다: 저장소 페이지 → **Add file → Upload files** →
"Create a new branch for this commit"에 `claude/stage1-realdata-<날짜>`.

- 올릴 파일: `docs/stage1/STAGE1_REPORT.md`, `eval_run*.json`, `eval_final.json`(승인된 최종이 있을 때), 상대 경로로 정리한 `manifest.json`.
- 올리면 안 되는 것: 데이터 원본, `--study-dir` 저널 폴더, `validation.invalid_positions`(행 번호)가 남은 JSON, 토큰과 `.env`.

그것도 어려우면 `STAGE1_REPORT.md`의 "판정"과 모델 지표 표만 채팅에 글자로 옮긴다. 원본 행이나 주소, 키는 넣지 않는다.


## 8. 평가 옵션 (새 연구에서만)

- `--log-target`: 로그 가격으로 학습합니다. 지표와 감사는 원 단위 그대로입니다.
- `--test-start YYYY-MM-DD`: 그 날 이후를 시험 구간으로 두고, 앞 구간을 학습:검증 = 70:15 로 나눕니다.
- 두 값은 연구 식별값에 들어갑니다. 최종 실행에는 개발 실행과 같은 값을 줘야 합니다.
- `linear` 모델은 표준화 후 학습합니다. 이전 연구의 `linear`, `voting` 지표와는 비교하지 않습니다.
