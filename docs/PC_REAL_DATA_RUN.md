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

## 5. 실행

```powershell
python avm_project\scripts\real_data_eval.py `
  --data-root <드라이브>:\loan4u_avm_data `
  --manifest <드라이브>:\loan4u_avm_data\manifest.json `
  --table trades --target price --time-col trade_date `
  --key-cols complex_id --features area floor build_year `
  --out <드라이브>:\loan4u_avm_data\eval_report.json
```

`--target/--time-col/--key-cols/--features`는 Manifest의 **매핑된 이름**(오른쪽 값)을 쓴다.
`--features`에는 타깃·시점·키를 넣을 수 없고, 2개 이상이어야 한다.

### 5-1. 감사 임계값 재지정 (진단용)

누수 감사는 기본 임계값으로 먼저 돌린다. 정당한 핵심 피처(예: 면적)나 같은 단지의 반복 거래 때문에 멈추면
`--audit-threshold 이름=값 ...`으로 해당 감사만 완화해 재실행할 수 있다
(`correlation`, `dependence`, `split_gap`, `group_overlap`). 재지정한 실행은 보고서에
`gate.provisional: true`, `leakage.overridden`(바꾼 감사 목록), `leakage.thresholds`(실제 값)로 남고,
운영 근거로 쓰면 안 된다. 어떤 감사를 완화할 수 있는지는 `docs/PC_MISSION_STAGE1.md` §4 S7을 따른다.

## 6. 종료 코드와 해석

| 코드 | 의미 | 다음 행동 |
|---|---|---|
| 0 | 7개 모델 모두 합격선(R² > 0.84, MAPE < 10.5%) 통과 | 보고서 검토 |
| 3 | 합격선 미달 또는 누수 의심 | `gate.reasons` 확인 |
| 75 | Manifest/컬럼/검증(무효 행 5% 초과 등) 실패 | 메시지대로 Manifest·CSV 수정 |

- `gate.reasons == ["LEAKAGE_SUSPECTED"]`이고 `test_opened: false`면 테스트셋을 열지 않고
  멈춘 것이다. `leakage.flags`의 `check`가 원인이다(`correlation`, `dependence`,
  `split_gap`, `group_overlap`). 신호가 강한 단일 피처는 `dependence`에 걸릴 수 있으니
  플래그를 보고 해당 피처가 정당한지(예: 면적) 판단한다.
- `group_overlap`은 검증/테스트 구간의 키가 학습 구간과 30% 넘게 겹치면 걸린다.
- 보고서의 `models.<name>.test`에 `r2`, `mape`(소수), `mae`, `discrepancy`(%, 괴리율 평균),
  `median_discrepancy`가 있다.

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

종료 코드: 0 대표 실행이 CLEAN이고 모든 모델이 합격, 3 그 외(미달, 누수 차단, 임시 판정, 불일치),
75 파일을 읽을 수 없거나 구조가 다름.

