# 미션 브리프 — 1단계: 실데이터 기준선 (PC 세션용)

이 문서는 **PC에서 실행하는 Claude Code 세션**이 끝까지 자율적으로 수행할 미션이다.
사용자는 `claude`를 저장소 폴더에서 실행하고 한 문장만 입력한다:
**"docs/PC_MISSION_STAGE1.md대로 진행해"**. 중간에 사용자에게 묻지 말고, 아래 "멈춤 조건"에
해당할 때만 멈춘다. 결과는 **채팅이 아니라 저장소(git)로 돌려준다** — 클라우드 쪽 세션이
브랜치를 읽는다.

## 1. 왜 하는가

Loan4U AVM(담보 부동산 자동평가 모델)의 기존 성능 R² 0.9983은 합성/PoC 수치라 데이터 누수 영향을
배제할 수 없다. 실데이터로 **누수 없는 정직한 성능**을 한 번 측정하는 것이 1단계의 전부다.
합격선은 `R² > 0.84`, `MAPE < 10.5%`(코드의 `mape`는 소수 0.105)이다. 이 숫자를 맞추기 위해
기준·감사를 바꾸지 않는다. 낮게 나와도 정직한 숫자가 성공이다.

## 2. 절대 규칙

1. 원본 데이터(DuckDB/SQLite/CSV)는 **읽기 전용**. 수정·삭제·이동하지 않는다.
2. 원본 행, 주소, 사람 이름 등 **개별 레코드를 저장소에 커밋하지 않는다**. 보고서에는 컬럼명, 행 수,
   기간, 집계 지표만 쓴다.
3. 기본 브랜치(`claude/mobile-file-organization-AuPIl`)에 직접 커밋하지 않는다. 새 브랜치
   `claude/stage1-realdata-<YYYYMMDD>`를 만들어 쓴다. **이미 쓴 브랜치 이름을 재사용하지 않는다.**
4. PR을 만들지 않는다. 머지하지 않는다. 브랜치 푸시까지만 한다.
5. 코드를 고치지 않는다(`avm_project/scripts/`). 필요한 코드 변경은 보고서의 "2단계 제안"에 적는다.
   예외: 아래 §5의 실행용 임시 스크립트는 저장소 밖(`%USERPROFILE%\avm_work\`)에 둔다.
6. 감사를 끄거나 합격선을 바꾸지 않는다. 테스트 구간 수치로 피처를 고르지 않는다 — **피처·설정
   결정은 검증(validation) 지표만 보고 한다.**
7. `phase7_*.py`, kreri 수집, 서비스(API) 코드는 건드리지 않는다.

## 3. 준비

```powershell
git fetch origin
git checkout claude/mobile-file-organization-AuPIl
git pull
git checkout -b claude/stage1-realdata-<YYYYMMDD>
pip install pandas numpy scikit-learn lightgbm xgboost duckdb
```
`duckdb` 버전 오류로 파일이 안 열리면 `pip install -U duckdb`. 도구 설명은 `docs/PC_REAL_DATA_RUN.md`.

## 4. 순서

### S1. 데이터 루트 찾기
`loan4u_avm_data` 폴더(비어 있지 않음)를 찾는다. 1순위 후보: `E:\DATA_ACTIVE\loan4u_avm_data`(Codex가
2026-10-23 확인, 아래에 `npl_avm_integrated.db`, `auction_precedents_delta_onbid-*.sqlite`). 그 밖의 후보:
`F:\loan4u_avm_data`(phase7 스크립트가 쓰던 경로), 각 드라이브 바로 밑과 한 단계 아래 폴더.
이 이름의 폴더가 여러 개면 **가장 최근 수정된 것**을 쓰고 보고서에 나머지를 적는다.

### S2. 인벤토리
- 루트 아래 데이터 파일(`.csv`, `.duckdb`, `.db`, `.sqlite`, `.parquet` 등)의 경로, 크기, 수정일을 나열한다.
- 후보 마트: `loan4u_working_db\db\loan4u_rtms_comparable_mart.duckdb`(RTMS=국토부 실거래), `npl_avm.db`,
  `npl_avm_integrated.db`. 경매·NPL 계열 DB는 낙찰가 기반일 수 있으니 실거래 테이블인지 먼저 확인한다.
- DB 파일은 `python avm_project\scripts\inspect_columns.py <파일>`로 테이블 목록(행 수·컬럼)을 본다.
  CSV는 `inspect_columns.py <파일>`로 컬럼을 본다.

### S3. 실거래 테이블 고르기
다음 기준으로 고르고 **이유를 보고서에 적는다**.
1. 거래금액(가격), 거래/계약일, 단지·필지 식별자 컬럼이 모두 있다.
2. **원천 거래 이력**이 가공·집계 테이블보다 우선한다(평균·비교사례 요약본 제외).
3. 위를 만족하는 후보 중 행 수가 크고 기간이 긴 것.
4. 가격에서 파생된 컬럼(평당가, 단가, 낙찰가율 등)은 후보 선정에는 쓰되 피처로는 쓰지 않는다.
후보가 둘 이상 비슷해 기준 1~3으로도 못 가리면 §6 멈춤 조건.

### S4. 컬럼 매핑
`inspect_columns.py <파일> --table <테이블>` 출력으로 정한다. 불확실하면 추측하지 말고 §6.
- **target**: 실거래 가격. 단위(원/만원) 확인은 값 범위로. 단위는 보고서에 적는다.
- **time_col**: 계약일(거래일). 연월일 숫자(`date_like_yyyymmdd`)면 날짜로 변환.
- **key_cols**: 단지/필지 식별자(문자열 유지). 값이 앞자리 0을 가지면 `leading_zeros`.
- **features** (2개 이상, 모두 수치): 거래 시점에 **이미 알 수 있는** 속성만. 예: 전용면적, 층, 건축년도,
  지역/법정동 코드(수치화), 대지면적 등.
  - 제외: 가격에서 파생된 컬럼, 거래 이후에 생기는 정보(낙찰가율, 사후 보정값), 식별자, 날짜,
    거래 취소/해제 표시 컬럼(대신 취소 건 제외 규칙을 따른다).
  - 공시가격 등 별도 시점 값은 거래일 이전 기준일인지 확실할 때만 쓴다. 불확실하면 쓰지 않고 보고서에 적는다.

### S5. Manifest와 전처리
- `<데이터 루트>\manifest.json`(또는 `%USERPROFILE%\avm_work\manifest.json`)을 `docs/PC_REAL_DATA_RUN.md`
  형식으로 만든다. DB는 `"source": {"format": "duckdb"|"sqlite", "table": "..."}`.
- 천 단위 쉼표(`12,500`, 정확한 형식만)는 `numeric` 변환과 타깃 변환에서 **자동 처리**된다. 그 밖의 특수 형식
  (괄호 음수, 단위 문자 등)은 Manifest만으로 변환되지 않으므로 §5의 Python 실행 스크립트로 평가한다(저장소 밖에 둔다).
- 행이 매우 많아 메모리가 부족하면(약 300만 행 이상) **최근 5년**으로 제한하고 보고서에 명시한다.

### S6. 평가 실행 (실행 1)
```powershell
python avm_project\scripts\real_data_eval.py `
  --data-root <데이터 루트> --manifest <manifest.json> --table <이름> `
  --target price --time-col trade_date --key-cols complex_id `
  --features area floor build_year --out <작업폴더>\eval_run1.json
```
종료 코드: `0` 합격, `3` 미달 또는 누수 의심, `75` 입력 오류.

### S7. 결과 판단 규칙
| 결과 | 행동 |
|---|---|
| 75 | 메시지대로 Manifest/컬럼/형식 수정 후 재실행. 같은 원인으로 2회 실패하면 §6 |
| 3, `LEAKAGE_SUSPECTED` | 아래 플래그 규칙 적용 |
| 3, 모델 미달(`test_opened: true`) | 정상 결과. 모델별 지표를 그대로 기록 |
| 0 | 정상 결과. **R²가 0.98 이상이면 오히려 누수를 의심**해 피처를 한 번 더 점검하고 기록 |

**누수 플래그 규칙** (`leakage.flags[].check`)
- `correlation` — **임계값을 올리지 않는다.** 가격에서 파생된 피처면 제외 후 재실행. 파생이 아닌 면적·층 같은 속성이
  가격과 |r| > 0.95인 것은 실데이터에서는 매우 이례적이다 — 타깃 복사, 단위 오류, 잘못된 조인을 먼저 확인하고,
  설명되지 않으면 BLOCKED(correlation)로 관측값과 함께 보고한다.
- `split_gap` — **임계값을 올리지 않는다.** 랜덤 분할이 시간 분할보다 크게 좋다는 것은 시기 드리프트 또는
  누수 신호다. 관측 격차를 기록하고 해결 불가로 보고(BLOCKED).
- `dependence` — 해당 피처가 면적·층·지역처럼 **물리/입지 속성이며 거래 이전에 아는 값**이면 정당한 핵심
  피처다. 이때만 `--audit-threshold dependence=<관측값을 0.05 단위로 올림>`으로 재실행하고,
  왜 정당한지 한 줄 근거를 적는다. 아니면 피처를 제외한다.
- `group_overlap` — key가 단지·필지이고 같은 단지가 반복 거래되는 것이 데이터 성격이면(아파트 등) 정상이다.
  `--audit-threshold group_overlap=<관측 비율을 0.05 단위로 올림>`으로 재실행하고 관측 비율을 기록한다.
- **임계값을 재지정한 실행의 결과는 반드시 `PROVISIONAL`로 표기한다.** 보고서 `gate.provisional`이 `true`다.
  감사를 아예 통과(또는 임계값 변경 없이 통과)한 실행만 `CLEAN`이다.

### S8. 반복 한도
- 평가 실행은 **최대 4회**. 매 실행의 설정, 종료 코드, 검증·테스트 지표를 모두 보고서에 적는다(좋은 것만 고르지 않는다).
- 피처 변경은 검증 지표와 감사 결과로만 정당화한다. "테스트 R²가 더 높아서"는 이유가 될 수 없다.
- 4회 안에 CLEAN 결과가 없으면 PROVISIONAL 중 가장 정직한 것을 대표로 하고 이유를 쓴다.

### S9. 보고서와 커밋
`docs/stage1/` 아래에 만든다.
- `STAGE1_REPORT.md` (형식은 §7)
- `eval_run<N>.json` — **커밋 전에 `validation.invalid_positions` 키를 제거**한다(행 번호 목록이라 크다).
  1MB를 넘으면 `models`와 `leakage`, `gate`, `data` 요약만 남긴다.
- `manifest.json` — 절대 경로 대신 상대 경로로 정리하고 개인 정보가 없는지 확인.

커밋 형식(저장소 규칙):
```
[Phase STAGE1] Real-data baseline report: <verdict>

<무엇을 측정했는지 2~3줄>

Completion checklist:
- Source data untouched ✓
- No raw records committed ✓
- Audits not disabled; overrides recorded ✓
```
```powershell
git add docs/stage1
git commit
git push -u origin claude/stage1-realdata-<YYYYMMDD>
```
푸시 후 **채팅에 §8의 다섯 줄**만 출력하고 끝낸다.

## 5. 실행용 임시 스크립트 (필요할 때만)

`avm_project\scripts`를 `sys.path`에 넣고 사용한다. 저장소에 커밋하지 않는다.
```python
import json, sys
import pandas as pd
sys.path.insert(0, r"avm_project\scripts")
from real_data_contract import load_manifest
from real_data_eval import evaluate_frame
from table_sources import read_columns

spec = next(s for s in load_manifest(r"<manifest.json>") if s.name == "<이름>")
if spec.source_format in ("duckdb", "sqlite"):
    raw = read_columns(spec.path, spec.source_format, spec.table, list(spec.columns))
else:
    raw = pd.read_csv(spec.path, dtype="string", encoding=spec.encoding)[list(spec.columns)]
raw = raw.rename(columns=spec.columns)
# 쉼표 외의 특수 형식은 여기서 직접 정리한다. 예: raw["price"] = raw["price"].str.replace("원", "", regex=False)
raw["trade_date"] = pd.to_datetime(raw["trade_date"], errors="coerce", utc=True)
for col in ("area", "floor", "build_year"):
    raw[col] = pd.to_numeric(raw[col], errors="coerce")
report = evaluate_frame(raw, "price", "trade_date", ["complex_id"], ["area", "floor", "build_year"],
                        audit_thresholds=None)   # 재지정은 {"group_overlap": 0.7} 형태
report["validation"].pop("invalid_positions", None)
open(r"<작업폴더>\eval_run1.json", "w", encoding="utf-8").write(
    json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
```

## 6. 멈춤 조건 (이때만 사용자에게 묻거나 멈춘다)

다음 중 하나면 **브랜치에 `STAGE1_REPORT.md`를 "BLOCKED" 판정으로 쓰고 푸시한 뒤** 이유와 필요한 입력을
채팅에 적는다. 추측해서 진행하지 않는다.
1. 데이터 루트나 실거래로 보이는 테이블을 찾지 못함.
2. S3 기준 1~3으로도 후보가 갈리지 않음(어느 테이블인지 사용자가 알아야 함).
3. 타깃/시점/키 컬럼이 불확실함.
4. 같은 원인으로 종료 코드 75가 2회 이어짐.
5. 원본 수정이 필요해 보이거나, 개인 정보가 보고서에 들어갈 위험이 있음.
6. 4회 한도를 넘겨야만 결론이 나는 상황.

## 7. 보고서 형식 (`docs/stage1/STAGE1_REPORT.md`)

```
# 1단계 실데이터 기준선 보고 (<날짜>)

## 판정
<CLEAN_PASS | CLEAN_FAIL | PROVISIONAL_PASS | PROVISIONAL_FAIL | BLOCKED(<사유>)> — 한 줄 근거
(합격선: R² > 0.84, MAPE < 0.105. 가장 좋은 모델과 7개 전체 합격 여부를 구분해 적는다)

## 데이터
- 데이터 루트, 파일, 테이블, 행 수(원본/검증 후), 기간(date_range), 가격 단위
- 선택 이유(S3 기준 대비), 탈락 후보와 이유
- 제외 규칙에 걸린 행 비율과 규칙별 건수(validation.violations)

## 매핑
target, time_col, key_cols, features (각 피처가 거래 시점에 아는 값인 근거 한 줄)
제외한 컬럼과 이유

## 실행 이력 (최대 4회, 전부)
| 실행 | 변경점 | 종료코드 | 감사 플래그 | 임계값 재지정 | CLEAN/PROVISIONAL |

## 대표 실행의 모델별 지표
| 모델 | 검증 R² | 검증 MAPE | 테스트 R² | 테스트 MAPE | 테스트 괴리율(평균/중앙) | 합격선 |
(7개 전부, mape는 소수, discrepancy는 퍼센트)

## 누수 감사 해석
플래그별: 관측값, 판단(정당/의심), 근거. 재지정한 임계값과 관측값.

## 한계와 주의
(개발용 검증 규칙 사용, operational_validation=false, 기간 제한, 샘플링 등)

## 2단계 제안
- 코드 변경이 필요하면 무엇을 왜 (예: 감사 설계, 전처리 옵션)
- 성능이 미달이면 추정 원인 후보 3개 이내와 확인 방법
```

## 8. 채팅에 남길 마지막 다섯 줄

```
판정: <...>
브랜치: claude/stage1-realdata-<YYYYMMDD> (푸시 완료)
데이터: <테이블>, <행 수>, <기간>
최고 모델 테스트: R² <...> / MAPE <...> / 괴리율 평균 <...>%
다음 입력 필요: <없음 | 구체적 항목>
```
