# AVM 엔진 한계 및 정직한 현황 (LIMITATIONS)

**작성일**: 2026-06-30
**대상**: Loan4U AVM Engine v1.0-ensemble
**목적**: 현재 모델 성능 지표의 실제 의미를 왜곡 없이 기록한다.

---

## ⚠️ 한 줄 요약

> **R²는 여전히 합성 데이터 기반이라 실거래 일반화 성능이 아니다.**
> 단, 초기 버전의 **타깃 누수는 제거**했다(상관 0.999→0.976).
> 누수 제거 후 정직한 성능은 **R²=0.95, MAPE=11.2%**이며,
> 이는 목표(MAPE<10.5%)를 **초과(FAIL)**한다 — 이것이 정직한 현재 수준이다.

---

## 0. 변경 이력: 타깃 누수 제거 (2026-06-30)

| 지표 | 누수 버전 (이전) | 누수 제거 후 (현재) |
|------|------------------|---------------------|
| old_price ↔ new_price 상관 | 0.9989 (사실상 정답 복사) | 0.976 (상관된 별개 관측치) |
| 앙상블 R² | 0.984 | **0.949** |
| 앙상블 MAPE | 3.1% | **11.2%** |
| 트리비얼(old×k) MAPE | 2.7% | 11.8% |
| **앙상블의 트리비얼 대비 개선** | +0.06%p (무가치) | **+0.6%p (미미하나 실재)** |
| old_price 순열 중요도 | 0.987 | **0.930** |
| 펀더멘털(면적·위경도) 기여 | 1.3% | **7.0%** |

**무엇을 고쳤나**: 초기 생성기는 `old_price = new_price × uniform(0.88,0.98)`로
직전가를 정답의 ±5% 사본으로 만들었다(준-누수). 이를 **동일 물건의 과거(1~4년 전)
실거래가**로 재설계했다 — 같은 펀더멘털을 공유하되 (1)당시 시장수준, (2)당시 연식,
(3)**독립** idiosyncratic 노이즈로 분리. 이제 직전가는 정답의 사본이 아니라
현실의 직전 거래처럼 "상관은 높지만 별개"인 관측치다.

**남은 정직한 한계**: 그래도 R²=0.95는 높다. 직전가가 0.976 상관으로 여전히
대부분의 신호를 운반하기 때문이다(실거래에서도 직전가는 가장 강한 예측변수).
즉 이 모델의 실질 부가가치는 "직전가 × 시세상승률" 대비 MAPE 0.6%p 개선에 그친다.

---

## 1. 데이터의 본질: 합성(Synthetic), 실거래 아님

### 1.1 현재 상태
- `data/raw/KR_data.csv` (10,000행)는 `generate_kr_realistic_data.py`가
  **사람이 정한 공식**으로 만든 가상 데이터다.
- 국토교통부 실거래가 API(Data.go.kr) 데이터는 **현재 0건** 확보.
  (원격 실행 환경의 네트워크 정책이 `apis.data.go.kr` 도메인을 차단 →
  로컬 수집 스크립트 `collect_kr_data_local.py` 실행 대기 중)

### 1.2 왜 R²가 높을 수밖에 없는가 (순환성)
```
가격 공식 정의  →  공식으로 데이터 생성  →  같은 패턴을 모델이 학습
                                                  ↓
                              모델이 공식을 거의 복원 → R² 0.98 (당연)
```
이것은 모델 성능이 아니라 **"공식을 공식으로 맞췄다"**는 동어반복에 가깝다.

---

## 2. 정량적 증거: 강건성 검증 결과

`scripts/validate_robustness.py` 실행 결과 (`output/robustness_report.json`):

### 2.1 선형 베이스라인 대비 — 누수 제거로 앙상블이 정당화됨
| 모델 | 누수 버전 R² | 누수 제거 후 R² |
|------|-------------|------------------|
| 단순 선형회귀 (LinearRegression) | 0.9977 | 0.9495 |
| 3-모델 앙상블 (XGB+LGB+GB) | 0.9983 | 0.9734 |
| **실질 우위** | **+0.06%p (무가치)** | **+2.39%p (유의미)** |

> **누수 버전**에선 데이터가 거의 선형이라 단순 선형모델로도 동일 성능 →
> 비싼 앙상블이 정당화되지 않았다.
> **누수 제거 후**엔 직전가가 정답의 사본이 아니게 되어 비선형 펀더멘털 신호가
> 살아나고, 앙상블이 선형 대비 +2.39%p 우위를 보인다 → 앙상블·GPU·NPU 경로가
> 비로소 의미를 갖는다. (단, 절대 R²는 여전히 합성 데이터 기반)

### 2.2 노이즈 강건성 (현재, 누수 제거 후)
| 입력 노이즈 | R² | MAPE |
|------------|------|------|
| 0% | 0.977 | 9.0% |
| 5% | 0.869 | 15.8% |
| 10% | 0.850 | 17.1% |
| 20% | 0.810 | 20.2% |
| 30% | 0.745 | 24.2% |

> 무노이즈 MAPE조차 9.0%로 목표(10.5%)에 근접하고, 실거래에 항상 존재하는
> 5~15% 변동(개별 협상·급매·층/향)을 얹으면 즉시 목표를 초과한다.
> 현재 정확도는 깨끗한 합성 데이터에서만 성립한다.

### 2.3 피처 중요도 — old_price 지배 (현재, `feature_importance_report.json`)
| 피처 | 순열 중요도(3모델 평균) | 누수 버전(참고) |
|------|------------------------|------------------|
| **old_price** | **0.930** | 0.987 |
| area_sqm | 0.029 | 0.005 |
| latitude | 0.023 | 0.005 |
| longitude | 0.017 | 0.003 |
| property_type | 0.000 | 0.000 |

피처 격리 실험 (GradientBoosting, 현재 데이터):
| 입력 구성 | 홀드아웃 R² | MAPE | 누수 버전(참고) |
|-----------|-------------|------|------------------|
| old_price 단독 | 0.941 | 11.8% | 0.997 |
| 펀더멘털만 (면적·위경도·층·연식) | 0.859 | 17.7% | 0.857 |

> **현재 상태**: 누수 제거로 old_price 단독 R²이 0.997→0.941로 내려갔다
> (정답의 사본이 아니라 진짜 직전 거래가가 됐다는 증거). 그래도 old_price는
> 여전히 지배적(0.930)인데, 이는 실거래에서도 직전가가 가장 강한 예측변수이기
> 때문이라 비정상은 아니다. 펀더멘털만으로의 R²=0.859가 "직전가 없이 평가하는
> 능력"의 정직한 지표이며, MAPE 17.7%로 아직 부정확하다.
>
> **콜드스타트 제품화**: 이 펀더멘털 모델을 `avm_coldstart.py` +
> `AVMCoreEngine.valuate_coldstart()`로 제품화했다(R²≈0.87). 담보에 최근
> 실거래가 없을 때 면적·위경도·층·연식만으로 평가하며, 메인 엔진과 ±35% 이내로
> 일치(강남 27.3억 vs 27.6억). 신뢰도는 0.65로 보수적 고정. 직전가가 있으면
> 메인 valuate()를 쓰고, 없을 때만 콜드스타트를 쓴다.

### 2.4 분포 외(OOD) 입력 — ✅ 가드레일 추가됨 (해결)
`avm_core_engine._validate_inputs`로 다음을 처리:
| 입력 | 수정 전 | 수정 후 |
|------|---------|---------|
| 가격 0원 / 음수 | 그럴듯한 숫자 외삽 | **ValueError 거부** |
| 해외 좌표(위도 45) | 5.51억 산출 | 경고 + 신뢰도 ×0.5 (conf 0.35) |
| 비정상 면적/극단가 | 무방비 | input_warnings 플래그 |

---

## 3. 보정계수(correction factor) — ✅ 이중계상 수정됨

**수정 전 결함(이중계상)**: 모델 타깃이 new_price(실제 시세)이므로 base_price는
이미 시세 예측치인데, CorrectionLayer가 ×1.20~1.30을 곱해 출력을 체계적으로
+30% 부풀렸다(예: 강남 base 26.8억 → corrected 33.2억). 대출 담보 과대평가는
가장 위험한 조용한 오답이다.

**수정**: 보정계수를 **1.0 중심 잔차 조정**(±3%)으로 재정의 → corrected ≈ base.
이제 강남 84㎡는 33.2억이 아니라 27.6억(시세 타당). 낙찰가율(auction_module)은
별도로 1.0 미만(경매 할인)으로 교정됨.

**남은 한계**: 1.0 중심 ±3% 스프레드, 낙찰가율(0.65~0.93), 시장계수, 등급
앵커 좌표는 여전히 **가정값**이다. 코드에 `ASSUMPTION`/`TODO(calibration)`로
표기했으며 실거래 확보 시 잔차로 재추정해야 한다.

---

## 4. 프로덕션 적합성 판정

| 항목 | 상태 |
|------|------|
| 코드 구조/모듈화 | ✅ 양호 (단일 책임, 타입힌트, 76 테스트) |
| 입력 가드레일 | ✅ 추가됨 (0원/음수 거부, OOD 페널티) |
| 보정 이중계상 | ✅ 수정됨 (1.0 중심, +30% 인플레 제거) |
| 보정계수 근거 | ⚠️ 가정값 (ASSUMPTION 표기) |
| 실거래 데이터 | ❌ 0건 |
| 일반화 성능 | ❌ 미검증 (합성 데이터만) |
| **대출 심사 투입 가능 여부** | **❌ 불가** |

> 코드 품질·구조적 결함(누수·이중계상·죽은코드·가드레일)은 상당 부분 해소됐다.
> 그러나 파이프라인 위에 흐르는 **데이터가 합성**이므로 여전히 **예측값을
> 신뢰해선 안 된다.** 골격은 단단해졌으나 실거래 검증이 남았다.

---

## 5. 실거래 데이터 확보 후 달라지는 것

1. `collect_kr_data_local.py`로 국토부 실거래 수집 → `KR_data.csv` 교체
2. `train_kr_model.py` 재학습 → **이때 나오는 R²가 진짜 성능 지표**
3. 그 R²가 0.84를 넘으면 그제서야 의미 있는 모델
4. 선형 베이스라인 대비 우위가 커지면 앙상블이 정당화됨
5. 보정계수를 실거래로 캘리브레이션

**결론**: 지금의 0.98이 아니라, **실거래로 재학습한 뒤의 숫자**가 평가 대상이다.
이 문서는 그 전까지 현재 지표가 과대평가되지 않도록 하는 안전장치다.

---

## 6. NPU/OpenVINO 배포의 실제 한계 (Phase 13.4)

**"NPU 가속"은 트리 앙상블 모델에 적용되지 않는다.** OpenVINO의 ONNX 프론트엔드는
`ai.onnx.ml.TreeEnsembleRegressor` 연산자(XGBoost/LightGBM/GradientBoosting을
ONNX로 변환하면 나오는 연산)를 지원하지 않는다 — OpenVINO IR/NPU는 신경망
(CNN/RNN 등)을 위한 포맷이기 때문이다. `phase13_model_converter.py`로 4개
앙상블 모델 전부 ONNX 변환은 성공하지만, ONNX→OpenVINO IR 단계는 전부
`onnx_only`로 남는다 — 이는 버그가 아니라 라이브러리의 설계상 한계다.

**실제 채택한 가속 경로**: OpenVINO IR 대신 **ONNX Runtime**(onnxruntime)을
실제 추론 백엔드로 사용한다. 이는 ONNX-ML 연산을 정식 지원하며, 이번 세션에서
측정한 실제(워밍업 후) 지연시간은 **~0.3ms/요청**(CPU, 3-모델 앙상블)으로,
raw sklearn pickle 추론보다 빠르다. "NPU 1ms 목표"라는 표현은 애초에 이
모델군에 적용 불가능한 목표였다.

**추가로 발견/수정한 버그**:
- `preprocess_input()`의 old_price 정규화 범위가 학습 시 사용하는
  `avm_feature_engineering.FEATURE_MIN/MAX`(6,000,000,000원)와 1000배
  어긋나(5,000,000원 하드코딩) 추론 결과가 실제 시세와 무관한 값(예:
  37억원)을 냈다 — 학습-추론 정규화 소스를 통일해 수정.
- 컨버터가 XGBoost의 `save_model(".onnx")`를 "네이티브 ONNX"로 오인해
  실제로는 UBJSON을 저장하고 있었다 (OpenVINO가 파싱 실패로 알려줌) →
  onnxmltools 경로만 사용하도록 수정.
- 컨버터가 `xgboost_KR`/`lightgbm_KR`만 변환하고 Phase 13.3에서 실제로
  선정된 `best_model_KR`(이번 실행에서 gradient_boosting)은 변환 대상에서
  빠져 있었다 → 모델 타입 자동 감지로 4개 전부 변환하도록 확장.

---

## 7. `avm_ensemble_engine.py`가 국가 구분 없이 모델을 로드하던 버그 (Phase 13.1-GBL, 수정됨)

`tests/test_kr_valuation.py`의 여러 테스트가 Phase 13.1-GBL(글로벌 확장) 작업
중 간헐적으로 실패했다. 처음에는 "학습 재현성 문제"로 오진했으나(이전 버전의
이 섹션 참조), 근본 원인은 전혀 달랐다:

**실제 원인**: `AVMEnsembleEngine._load_pickled_models()`/`_load_ir_models()`가
`output/trained_models/`, `output/models_ir/`의 **모든** `*.pkl`/`*.xml`
파일을 국가 구분 없이 무조건 globbing해서 로드하고 있었다. KR만 존재할 때는
문제가 없었지만, Phase 13.1-GBL에서 SG/HK 모델을 같은 공유 디렉터리에
추가하자 KR 엔진이 `xgboost_HK.pkl`, `coldstart_KR.pkl`, `best_model_KR.pkl`,
`*_tuned.pkl` 등 의도치 않은 모델까지 전부 앙상블 평균에 섞어버렸다.
특히 HK 모델은 완전히 다른 통화/스케일(HKD, 수백만~수천만)로 정규화되어
있어 KR 정규화 특성 벡터를 넣으면 사실상 무작위에 가까운 값을 반환했고,
이것이 가중평균에 섞이며 예측이 실제값의 절반 수준(예: 12.9억, 정상 24~26억)
으로 크게 왜곡되었다.

개별 학습 함수(`train_xgboost`/`train_lightgbm`/`train_gradient_boosting`)는
검증해본 결과 완전히 결정론적이었다(`np.allclose` 100% 일치) — 즉 이 버그는
학습의 비결정성이 아니라 **다중 국가 모델이 공존할 때 앙상블 엔진의 필터링
누락**이었다.

**수정**: `AVMEnsembleEngine.__init__`에 `country` 파라미터(기본값 'KR')를
추가하고, `ENSEMBLE_MODEL_TYPES = ('xgboost', 'lightgbm', 'gradient_boosting')`
로 정확히 3개 파일(`{model_type}_{country}.{pkl,xml}`)만 로드하도록
`phase13_npu_inference.py`(Phase 13.4에서 이미 이 방식으로 구현됨)와 동일한
패턴으로 변경했다. 수정 후 `output/trained_models/`에 KR+SG+HK 모델이 모두
공존한 상태에서도 `test_kr_valuation.py` 38/38 안정적으로 통과함을 확인했다.

---

## 8. `app/` API 서버가 임포트 단계에서부터 죽어 있던 문제 (2026-09-07, 수정됨)

RAG 벡터 DB·XAI 구축 작업을 시작하려다 보니, `app/main.py`가 참조하는
`app.db.database`, `app.db.models`, `app.avm.comparator`,
`app.avm.rag_pipeline`, `app.avm.confidence_scorer` **다섯 모듈이 전부
실체 없이 import 문만 존재**했다. `python -c "import app.main"` 이 최초
`ModuleNotFoundError: No module named 'app.db'` 로 즉시 죽었다 — API
서버가 한 번도 부팅에 성공한 적이 없었다는 뜻이다.

engine.py/routes.py 가 실제로 쓰는 컬럼·쿼리를 전수 조사해 스키마를
역산하고 다섯 모듈을 신설했다(공식 설계 문서 없음 — 사용 패턴에서 역산한
초안). Milvus(pymilvus[milvus_lite], 서버 없이 파일 하나로 동작)로 실제
벡터 검색을 연결했고, OpenAI 는 키가 없어 결정적 템플릿 설명으로 대체했다.

### 8.1 부수적으로 발견·수정한 실제 버그 4건

- **재개 시 중복 제거 무효** (별개 프로젝트, phonesort — 저널의 해시를
  재개 시 대조하지 않아 이미 옮긴 보존본이 사본으로 승격되던 문제.
  `claude/phonesort-refactor` 브랜치에서 수정).
- **NULL 조인으로 비교사례가 조용히 0건**: `Appraisal.appraisal_date`
  를 비워두면 `_find_comparables`의 "최신 감정가" 조인
  (`appraisal_date == MAX(appraisal_date)`)이 SQL NULL 비교 규칙 때문에
  항상 실패한다. OnBid 데이터 임포터(`import_onbid_csv.py`)가 이 값을
  안 채우고 있어 데이터를 넣어도 비교사례 검색이 늘 0건이었다 —
  가져온 시점 날짜로 채우도록 수정.
- **Decimal/float TypeError**: SQLAlchemy `Numeric` 컬럼(`trade_amount`)
  이 `Decimal` 로 반환되는데, 엑셀 내보내기(`export_comparable_sales_
  excel.py`)가 `float` 와 그대로 나눠 실제 데이터로 돌리자마자 죽었다.
- **CI 의존성 충돌**: `.github/workflows/backend-test.yml` 이
  `backend/requirements.txt` 만 설치하고 `tests/` 전체를 돌리는데, 이
  파일에 새 테스트가 쓰는 sqlalchemy/pymilvus/openpyxl/requests 가 아예
  없었다 — 즉 이 항목들을 쓰는 커밋들이 CI를 계속 실패시키고 있었을
  가능성이 높다. 추가하자 `pymilvus`(python-dotenv>=1.0.1 요구)와
  `python-dotenv==1.0.0` 고정이 정면으로 충돌해 설치 자체가 실패하는
  것도 함께 드러났다 — 두 requirements 파일 모두 1.0.1 로 올려 해결.
  깨끗한 가상환경에 `backend/requirements.txt` 만 설치해 실제 CI와
  동일한 경로로 재현·검증했다.
- **관리자 화면 고정값**: `backend/main.py`의 `/data/quality`,
  `/data/price-distribution`, `/data/region-distribution` 세 엔드포인트가
  DB를 전혀 조회하지 않고 코드에 박힌 데모용 고정값을 리턴하고 있었다.
  기존 엔드포인트는 그대로 두고 `/data/comparable-sales/*` 를 신설해
  실측 조회로 대체했다 — `property_type` 으로 그냥 GROUP BY 하는 일반
  쿼리라 특정 자산유형에 매여 있지 않다(아파트/상가/공장창고/토지 4종을
  섞어 넣고 코드 변경 없이 정확히 집계됨을 테스트로 확인).

### 8.2 이 세션이 닫지 못한 것 — 코드가 아니라 정보 자체가 없어서

아래 네 가지는 추가 코드나 검색으로 해결되지 않는다. 이 README 상단에도
이미 적혀 있듯 이 프로젝트의 실데이터는 **외장하드**(`D:\NPL폴더`, 세션
따라 D:/E:/F: 로 잡힘)에 있고, 이 항목들은 전부 거기 있거나 사용자만
가진 정보다.

| 항목 | 상태 | 필요한 것 |
|---|---|---|
| 토지 실거래 API 서비스 코드 | 12회+ 웹 검색으로 확정 실패 → §12: 명명 규칙에서 유추한 후보(`RTMSDataSvcLandTrade`)로 수집기 구현, 미확정 표기 | data.go.kr 마이페이지 → 활용신청 내역에서 서비스명 확인 후 `korea_api_land.py`의 SERVICE 상수 대조 |
| OnBid 경매 데이터 | 임포터(`import_onbid_csv.py`)는 완성, 실데이터 0건 | 외장하드 `npl_avm.db`의 `onbid_auction_results` CSV 내보내기 |
| P6 가격 추정 모델 | 학습 데이터 없어 미구현 (가짜 모델 생성은 거부 — 대출 심사에 쓰일 수 있는 값이라 위험) | 외장하드의 학습 데이터 또는 이미 학습된 모델 파일 |
| Loan4U 업로드 엑셀 정확한 포맷 | 대체 도구(`export_comparable_sales_excel.py`, 기존 가격판정 로직 재사용)만 존재 | 실제 업로드 템플릿 파일 |
| 공장/상업 API 필드 태그명 | 서비스 코드는 확인됐으나 실응답 미검증(샌드박스 egress 정책이 apis.data.go.kr 차단) | 네트워크 제약 없는 환경에서 `--debug` 실행 |

### 8.3 회귀 검증 — 이번 세션이 기존 테스트를 깨뜨리지 않았는지 확인

`tests/` 전체(342개 기존 + 43개 신규)를 처음으로 한 번에 돌려봤다.
50개 실패 + 24개 수집 오류가 나왔지만, 전부 이번 세션 이전부터 있던
문제였다 — 실패한 파일 어디에도 이번 세션이 건드린 모듈(app.db,
app.avm.rag_pipeline/confidence_scorer/comparator, app.integrations.*,
backend.main 신규 엔드포인트)을 참조하는 곳이 없었고, 최초 커밋
(a473489)의 원본 파일로 되돌려 동일 테스트를 돌려도 **글자 하나
다르지 않게 같은 실패**가 재현됐다(예: test_avm_engine.py 4건 —
"All models failed prediction", 학습된 모델 파일이 애초에 없어서).
나머지도 원인이 전부 이번 세션과 무관하다: `models/` 디렉터리 부재,
`/mnt/avm_data` 외부 경로 부재, `torch`/`reportlab` 미설치,
`Phase12Validator` 생성자 시그니처 불일치(pre-existing) 등.

**결론**: 이번 세션의 변경은 기존 342개 테스트 중 어느 것도 새로
깨뜨리지 않았다. 신규 43개를 더해 전부 통과.

위 표의 OnBid·P6 모델 항목은 `scripts/sync_from_external_drive.py` 로
수작업 없이 한 번에 가져올 수 있다 — 외장하드를 연결한 PC에서
`python scripts/sync_from_external_drive.py` 실행 한 줄이면 드라이브
문자(D:/E:/F:)를 자동으로 훑어 `npl_avm.db`의 OnBid 데이터를 SQL 쿼리
직접 작성 없이 바로 적재하고, 학습된 P6 모델 파일을 찾아
`models/`(engine.py 가 이미 보는 위치)로 복사한다.

## 9. GitHub Actions 워크플로우 4종 실행 불가 버그 (2026-09-08, 수정됨)

`.github/workflows/`는 저장소 루트에 있는 파일만 GitHub이 실제로
인식한다 — `avm_project/.github/workflows/*.yml` 8개는 애초에
디스커버리 대상이 아니었다(경로 착오). 실제로 발동 가능한 건 루트의
4개(`korea_monthly_retrain.yml`, `phase14_deploy.yml`,
`phase14_global_train.yml`, `phase14_model_validation.yml`)뿐이었고,
전부 `working-directory` 미지정으로 모든 스텝이 "파일 없음"으로
죽는 상태였다 — 4개 전부 수정.

이후 실제 스크립트의 `argparse` 정의와 대조해 CLI 인자까지 정밀
검증한 결과, 추가로 3건의 실행 차단 버그를 발견·수정했다:

- **GHA 표현식 문법 오류**: `phase14_model_validation.yml`이
  `${{ matrix.country | lower }}`를 사용했다 — GitHub Actions
  표현식에는 파이프(`|`)나 `lower()` 함수 자체가 없다(Jinja/Ansible
  문법과 혼동). ONNX 변환·검증·추론 3개 스텝이 9개국 전부에서 항상
  실패하는 구조였다 — `matrix.include`로 `country_lower`를 값으로
  직접 명시하는 방식으로 교체.
- **존재하지 않는 argparse choice**: `phase14_global_train.yml`이
  `phase13_global_pipeline.py --country KR`을 호출했는데, 이 스크립트의
  `--country choices`에는 KR이 없다(한국은 `phase13_korea_model_
  trainer.py`/`korea_monthly_retrain.yml`로 완전히 분리된 전용
  파이프라인). 항상 argparse 오류로 실패하던 호출이라 제거.
- **JSON이 아닌 파일에 `.json` 확장자**: `phase13_model_registry.py`의
  `__main__`이 사람이 읽는 텍스트를 `print`하는데, `phase14_deploy.yml`이
  이 stdout을 그대로 `model_registry_status.json`으로 리다이렉트해
  커밋·아티팩트로 보관하고 있었다 — `json.dumps(get_model_summary())`로
  교체.

**검증**: 4개 워크플로우 YAML 전부 재파싱 성공, `avm_project` 전체
pytest 스위트 결과가 수정 전/후 정확히 동일(490 passed / 50 failed /
22 errors, 전부 `torch` 미설치·`ModelMetadata` 임포트 누락 등 이번
변경과 무관한 기존 문제임을 `git stash` 대조로 확인) — 회귀 없음.

**아직 막혀 있는 것**: 이 4개 워크플로우는 이제 코드상으로는 정상
동작하지만, 저장소 `default_branch`가 이 작업 브랜치
(`claude/eloquent-meitner-lqxu9r`)가 아닌 `claude/mobile-file-
organization-AuPIl`로 설정돼 있어 `workflow_dispatch` 수동 실행이
404로 거부된다. `default_branch` 변경 또는 이 브랜치 병합 중 하나가
필요하며, 저장소 설정을 세션이 임의로 바꾸지 않는다는 원칙에 따라
사용자 결정을 기다리는 중이다.

## 10. Phase 13.5 자동화 엔진이 애초에 임포트조차 안 되던 문제 (2026-09-08, 수정됨)

`phase13_automation_engine.py`(주간 KR 재학습→검증→배포결정→등록
파이프라인)는 `phase13_model_registry.py`에서 `ModelMetadata`를
임포트하고 `registry.register_model()`/`registry.list_models()`를
호출하는데, 그 모듈의 `ModelRegistry`는 추론 라우팅용 절반
(`load_model`/`get_info`/`get_model_summary`)만 구현돼 있었고 등록
API는 애초에 존재한 적이 없었다. 결과적으로
`tests/test_phase13_5_automation.py`는 수집 단계에서부터
`ImportError`로 죽어 있었고, 이 자동화 엔진 자체가 프로덕션에서도
임포트되지 않는 상태였다 — Phase 13.5는 이름만 있고 실행 불가능한
기능이었던 것.

`ModelMetadata` 데이터클래스와 `ModelRegistry.register_model()`/
`list_models()`(국가별 등록 이력을 `registry_dir` 아래 JSON으로 최신순
누적, 과거 이력을 지우지 않는 감사 가능한 구조)를 새로 구현해 해결.
기존 `model_dir`/`metadata_dir` 기반 추론 라우팅 API(`phase14_deploy.
yml`, `phase13_inference_api.py`가 사용)는 그대로 두고 `registry_dir`를
추가 파라미터로만 얹어 하위 호환을 유지했다.

**검증**: `test_phase13_5_automation.py` 10개 전부 수집 오류에서
통과로 전환. 전체 스위트 500 passed(기존 490에서 +10), 실패·에러
50/22건은 이번 변경 전후 완전히 동일한 목록(전부 `torch` 미설치,
`test_phase13_korea_model_trainer.py`/`test_model_performance.py`의
사전 학습 모델 파일 부재 등 무관한 기존 문제) — 회귀 없음.

## 11. 남아 있던 49 failed / 22 errors 정리 (2026-09-08, 수정됨)

섹션 8.3·10에서 "기존 문제"로 남겨 뒀던 실패를 원인별로 갈라 전부
처리했다. 결과: **555 passed / 9 skipped / 0 failed / 0 errors**
(`test_phase13_2_gpu_training.py` 는 `torch` 미설치 환경이라 제외).

코드 버그였던 것(수정):

- `tier2_monitoring.py`: 형제 모듈 `avm_paths` 를 flat 임포트해
  패키지 경로(`avm_project.scripts.…`)로 임포트하면 죽었다. 또 DB 기반
  메트릭 4개가 측정 실패 시 예외를 삼키고 메트릭 자체를 빠뜨려
  "5개 메트릭 보고"가 실제로는 1개만 나왔다 — 실패도 `UNAVAILABLE`
  상태로 남기게 바꾸고, 기본 `sqlite3.connect()` 가 DB가 없으면 빈
  파일을 만들어 버리던 것을 읽기 전용 URI 연결로 막았다.
- `phase12_validator.py`: 테스트와 파이프라인이 기대하는
  `Phase12Validator().validate_workbook(path) -> dict` API가 없고
  `Phase12Validator(path).validate_all()` 만 있었다(ModelRegistry와 같은
  "두 설계가 합쳐지지 않은" 패턴). 기존 API는 그대로 두고 추가.
- `api_server.py` `/predict/confidence`: 모델 로드를 입력 검증보다
  먼저 해서 잘못된 `confidence` 가 모델 없는 환경에선 400 대신 404로
  나왔다 — 순서 교정.
- `requirements.txt` 에 `pytest-benchmark` 누락(backend 쪽에만 있었다).

데이터·산출물 부재였던 것(테스트를 자급자족/명시적 skip으로):

- `test_phase13_korea_model_trainer.py` 16건: `data/raw/KR_raw.csv` 가
  없으면 즉시 에러였다. `phase13_real_data_kr.py` 가 실제로는 네트워크
  없이 도는 합성 생성기이므로, 파일이 없을 때 그걸로 임시 CSV를 만들어
  쓰게 했다 — 18/18 통과(스태킹 학습이라 약 4분).
- `test_kr_valuation.py`/`test_avm_engine.py` 34건: `output/trained_
  models/` 가 비어 있었다. 프로젝트 자체 파이프라인
  (`generate_kr_realistic_data.py` → `train_kr_model.py` →
  `avm_coldstart.py`, 전부 합성 데이터)으로 만들면 80/80 통과한다.
  산출물은 `.gitignore` 대상이라 커밋되지 않으므로, 모델이 없는
  환경에서는 "가격 ≤ 0" 같은 오해할 실패 대신 생성 명령을 적은 skip이
  나오게 픽스처를 고쳤다. 학습 결과(3/3 모델 목표 미달, MAPE 11~13%)는
  섹션 1·5의 정직한 현황과 일치한다 — 새 문제가 아니다.
- `test_model_performance.py`/`test_api_endpoints.py` 예측 3건:
  `models/*.joblib` 은 **실데이터**(외장하드의 real_estate_2024·signal)로
  학습한 산출물이라 이 환경에서 만들 수 없다(합성으로 만들면 "real"
  모델을 위조하는 셈). 산출물이 없으면 이유를 적어 skip.

**재현되지 않은 것**: 첫 전체 실행 직후 `config/automation_schedule.
json`·`crontab_entries.txt`·`monitoring_setup.json` 세 파일의 타임스탬프가
바뀌어 있었다. 쓰는 스크립트(`setup_cron_automation.py`,
`production_monitoring_setup.py`)를 테스트에서 부르는 경로는 없고, 이후
파일별 실행 1회 + 전체 실행 5회에서 재현되지 않았다. 원인 미상으로
남기며, 전체 실행 후 `git status config/` 확인을 습관으로 둔다.

## 12. 토지 수집기 + 4개 자산 유형 통합 수집 CLI (2026-09-08)

§8.2에서 "서비스 코드를 확인 못 해 만들지 않았다"고 둔 토지 수집기를,
확인 실패 상태 그대로 두는 대신 **후보 코드로 구현하고 미확정임을 코드에
박아 두는** 쪽으로 결정을 바꿨다. 근거: 후보가 틀리면 API가 오류 응답을
주므로 잘못된 데이터가 조용히 들어올 경로가 없고, 사용자가 data.go.kr
마이페이지에서 서비스명을 확인해 상수 하나만 고치면 바로 쓸 수 있다.

- **토지 수집기** `app/integrations/korea_api_land.py`: 서비스 코드
  `RTMSDataSvcLandTrade`는 확정된 같은 계열 이름(AptTradeDev / InduTrade
  [사용자 확인] / NrgTrade[웹 교차확인])의 규칙에서 유추한 **후보**다.
  토지는 건물면적이 없어 거래면적(대지)·지목·용도지역·지분거래 여부를
  받고, 해제된 거래(해제여부 `O`)는 파싱에서 버린다 — 나머지 세 수집기는
  이 필드를 안 본다(라이브 응답 확인 후 같은 처리를 붙일 것).
- **적재기 리팩터** `db_ingest.py`: 거의 같은 함수 3개가 4개가 될 참이라
  중복 방지·커밋·오류 집계를 `_bulk_ingest` 하나로 모으고 유형별 행 변환
  함수만 남겼다. 기존 주거/공장/상가 테스트 그대로 통과.
- **통합 수집 CLI** `scripts/collect_all_transactions.py`: 시군구 여러 개 ×
  4유형을 한 번에 수집·적재하고 `--export` 로 Loan4U 스타일 엑셀까지
  바로 낸다. 한 유형의 API 실패가 다른 유형을 막지 않고, 재실행 시
  `transaction_key` 로 중복이 걸리며, 기존 스크립트들이 제각각 쓰던 API 키
  환경변수 5종을 전부 받는다.
- **엑셀** `export_comparable_sales_excel.py`: 대지면적 컬럼을 추가하고
  건물이 없는 토지는 대지면적 기준으로 ㎡당 단가를 낸다 — 이전 로직은
  건물면적만 봐서 토지 행이 전부 '추가확인'으로 빠졌을 것이다.

**검증**: 신규 테스트 8건(토지 파싱·적재 4, 통합 CLI 4) + 엑셀 토지 1건
추가, 전부 합성 데이터. **여전히 라이브 미검증**: 토지 서비스 코드,
4개 수집기의 응답 필드 태그명(샌드박스가 apis.data.go.kr 을 차단). 첫
실행은 반드시 `--debug` 로 원본 XML을 확인할 것.

## 13. 수집기 공통 페이지네이션·해제거래 처리 + 관리자 화면 실측 연결 (2026-09-08)

명세서(다음 진행작업) 1번 중 실응답 없이도 할 수 있는 부분과 6번을 처리했다.

- **페이지가 잘리고 있었다**: 네 수집기 전부 `pageNo=1, numOfRows=10000`
  한 번만 호출했다. data.go.kr 계열은 한 페이지 상한(보편 1,000)이 있어
  거래가 많은 시군구·월은 뒷부분이 **조용히** 빠졌을 것이다. 공통 모듈
  `app/integrations/rtms_paging.py` 로 모아 `totalCount` 만큼 `pageNo` 를
  넘기고(페이지 크기 1,000 — 저장소의 `collect_kr_data_local.py` 도 같은
  값), 빈 페이지가 오면 멈춘다. 재시도·serviceKey 마스킹도 여기로 통일.
- **해제된 거래가 비교사례로 들어갈 수 있었다**: 토지 수집기에만 있던
  `해제여부`/`cdealType == 'O'` 제외를 네 수집기 전부에 적용. 주거용
  파서는 `resultCode` 를 `"00"` 만 받아 신형 API 의 `"000"` 을 오류로
  취급했을 것이라 함께 고쳤다.
- **관리자 화면이 고정값을 보고 있었다**: `frontend/lib/api.ts` 의
  `dataAPI` 4개 getter 가 전부 고정 예시값 엔드포인트(`/data/quality`
  등)와, 백엔드에 존재하지도 않는 `/data/summary` 를 가리켰다. 실측
  엔드포인트 `/data/comparable-sales/{summary,price-distribution}` 에
  같은 응답 모양의 `region-distribution`, `quality` 를 추가하고 프론트를
  그쪽으로 돌렸다. 고정값 3개는 `deprecated=True` 로 표시(OpenAPI 문서에
  드러남). `quality` 는 결측(면적·금액)과 이상치(㎡당 1만~5억 원 밖)를
  실제로 세어 점수를 낸다 — 데이터가 0건이면 `no_data` 를 준다.

**검증**: `tests/test_rtms_paging.py` 9건(페이지 순회, 빈 페이지 중단,
재시도 후 키 미노출, 네 수집기 공통 동작), 백엔드 4건 추가. 프론트는
TypeScript 빌드 환경이 없어 문자열 변경만 했고 미빌드.
**여전히 라이브 미검증**: 실제 페이지 상한이 1,000이 아니면 상한값만
`PAGE_SIZE` 에서 바꾸면 된다.

## 14. RAG 검색이 유형이 다른 사례를 근거로 낼 수 있던 문제 (2026-09-08, 수정됨)

`vector_index.search_similar`는 순수 벡터 거리로만 상위 5건을 뽑았다.
가격·면적 규모가 비슷하면 예를 들어 대형 상가가 소형 공장창고보다 벡터
거리가 더 가까워 섞여 들어올 수 있는데, 감정평가 근거로는 부적절하다.
같은 문제가 `explain_match`의 근거 축 선정에도 있었다 — 순수 거리차만
보면 토지 사례에 "건물면적"이 근거로 뽑힐 수 있다(토지는 건물이 없다).

이번 세션의 소비처(평가서 분석 에이전트, 이 AVM 서브 프로젝트를 통해
RAG `evidence`를 직접 인용)를 고려해 다음을 고쳤다:
- `search_similar`가 `property_type`을 받아 같은 유형을 우선 검색하고,
  부족분만 다른 유형으로 채우며 각 결과에 `type_matched`를 표시한다 —
  섞이는 것 자체를 막지 않고(비교사례가 아예 없는 것보다는 낫다)
  **드러낸다**.
- `explain_match`가 자산유형별 축 우선순위(토지=토지면적·지역·가격규모,
  공장/창고/상가=건물면적·토지면적·가격규모, 그 외=건물면적·가격규모·
  지역)로 재정렬한다. 새 `explain_match_detailed`는 축 이름과 diff 값을
  구조화된 dict로 노출 — 기존 문자열 `match_reasons`를 다시 파싱하지
  않고도 프로그램적으로 근거를 소비할 수 있다.
- `RAGPipeline.process()`가 `excluded_reason`을 계산해 반환하고, 템플릿
  ·OpenAI 설명 양쪽에 "※ 동일 유형 사례가 부족해 다른 유형 N건 포함"
  형태로 반영한다.

**검증**: 신규 테스트 13건 — 원시 거리로는 작은 diff가 유형에 안 맞는
축(예: 토지 쿼리에서 건물면적)을 1순위로 뽑는다는 것을 먼저 확인한 뒤,
유형 인지 로직이 그 축을 걸러낸다는 것을 검증(회귀 방지: 유형을 안 주면
기존 순수 거리 기반 동작 그대로). 기존 `match_reasons` 필드 형태는
그대로 유지해 기존 16개 테스트 무변경 통과. 전체 590 passed.

**남은 한계**: `evidence`의 축은 여전히 6차원 구조화 벡터(면적·가격·
유형·지역·낙찰가율) 기준이다 — 용도지역·지목·건축년도·층 같은 세부
속성은 벡터 자체에 없어 축으로 등장하지 않는다(§12의 `LandTransaction
Record`에는 이 필드들이 있지만 벡터 차원에 아직 반영 안 됨). 실거래가
유입되고 이 근거의 세밀도가 부족하다고 판단되면 `FEATURE_DIM`을 늘려야
한다 — 지금은 인덱스 재구축 없이 코드만 바꿔서 되는 범위가 아니다.

## 15. 프론트엔드가 지금까지 한 번도 빌드/렌더된 적이 없던 문제 (2026-09-08, 수정됨)

이번 세션 전까지 `frontend/`는 `node_modules`가 설치된 적조차 없었다 —
즉 `npm run build`도, `npx jest`도, 브라우저 렌더도 아무도 실행해 본
적이 없는 상태였다. `npm install` 후 직접 돌려보니 실제로 두 가지가
막혀 있었다:

- **`next build`가 항상 실패했다**: `styles/globals.css`와 여러
  페이지 컴포넌트가 `hover:bg-error-700`, `bg-success-50`,
  `text-info-900` 같은 색상 셰이드를 이미 쓰고 있었는데,
  `tailwind.config.js`에는 색상당 셰이드가 1~2개(대부분 500 하나)만
  정의돼 있었다. 기존에 정의된 값(예: `primary-500: #2196F3`)은 전혀
  건드리지 않고 빠진 셰이드만 채웠다 — success/error/info는 기존 500
  값이 공식 Material 팔레트와 정확히 일치해 그 팔레트를 그대로 확장.
- **`npx jest`로 "@/" 임포트를 쓰는 테스트는 전부 모듈을 못 찾았다**:
  `jest.config.js`의 `moduleNameMapper`가 `"@/*" -> "<rootDir>/src/$1"`
  였는데, 이 프로젝트엔 `src/` 디렉터리가 없다(`app/`, `components/`,
  `lib/`가 전부 루트). `tsconfig.json`은 이미 `"./*"`로 올바르게
  매핑돼 있어 `tsc`는 문제없었지만 jest는 별도 설정이라 어긋나 있었다.
  `<rootDir>/$1`로 맞췄다. 여기에 recharts의 `ResponsiveContainer`가
  요구하는 `ResizeObserver`가 jsdom에 없어 recharts를 쓰는 컴포넌트는
  렌더 자체가 죽는 문제도 있어(`jest.setup.js`에 최소 폴리필 추가)
  같이 고쳤다 — 이것도 지금까지 recharts 컴포넌트 테스트가 하나도
  없어 드러나지 않았던 문제다.

같은 세션에서 "데이터 분석" 페이지(`DataAnalysis.tsx`)가 `lib/api.ts`의
`dataAPI`를 한 번도 호출하지 않고 하드코딩된 데모값(총 5,000행 등)만
보여주던 것도 실제 호출로 교체했다 — §13에서 백엔드에 실측 엔드포인트를
만들어 뒀지만 프론트가 그걸 쓴 적이 없었다.

**검증**: 신규 `.github/workflows/frontend_ci.yml`(push마다 tsc →
jest → build). 직접 uvicorn 백엔드를 띄우고 Playwright 헤드리스
브라우저로 로그인 → "데이터 분석" 진입 → 0건 상태 확인 →
`ComparableSale` 4건을 실제 DB에 임시로 넣고 자산유형 배지·거래금액
분포·시군구 분포·품질 점수가 전부 실측치로 정확히 뜨는 것을 스크린샷
으로 확인 → 시딩 데이터 삭제로 원복.

**여전히 남은 것**: `next lint`(ESLint)는 이번에 돌려보지 않았다 —
CI에도 넣지 않았다. `npm audit`에서 9개의 high severity 취약점이
보고되는데(전부 `npm install`이 끌어온 전이 의존성), 이번 범위(타입
안전성 확보)와 무관해 손대지 않았다 — 별도로 검토 필요.

## 16. 라이브 검증용 GitHub Actions 워크플로우 2종 추가 (2026-09-08)

이 개발 샌드박스는 `apis.data.go.kr` 아웃바운드가 조직 정책으로 막혀
있어(§8.2·§12·§13에 반복 기록), 수집기 4종의 서비스 코드·필드 태그명을
실응답으로 검증하는 것 자체가 이 세션 안에서는 불가능했다. **GitHub
Actions 러너는 이 제약이 없다** — 그래서 사용자 PC 실행 없이도 시크릿
1개(`DATAGOVKR_DECODING_KEY`)만 등록하면 라이브 검증이 가능하다는 점을
이번에 활용했다.

- `rtms_live_probe.yml`: `workflow_dispatch`로 확정 데이터가 있는 과거
  월(기본 2025-06)을 대상으로 4개 수집기를 `--debug`로 실행, 원본 XML을
  아티팩트로 남긴다. 서비스 코드나 태그명이 틀리면 API 오류 응답
  자체가 로그에 남으므로 안전 — 잘못된 데이터가 조용히 들어올 경로가
  없다.
- `collect_monthly.yml`: 매월 5일 전월 실거래를 4개 유형 모두 수집해
  DB 적재 + 엑셀 내보내기까지 자동화. DB는 커밋하지 않고 아티팩트로만
  보관(90일).

시크릿이 등록되지 않은 동안은 두 워크플로우 모두 "시크릿 없음"만
기록하고 안전하게 끝난다(잡을 실패로 표시하지 않음 — 등록 여부는
설정 문제이지 코드 결함이 아니다).

**남은 것**: 시크릿 등록(사용자), 등록 후 `rtms_live_probe` 실행 결과로
B1(파서 보정) 착수. `collect_monthly`는 스케줄 실행이 되려면 이 브랜치가
저장소 default_branch여야 한다(그 전까지는 `workflow_dispatch` 수동
실행만 가능).

## 17. 관리자 화면 4개 페이지가 실제 백엔드를 호출한 적이 없던 문제 (2026-09-08, 수정됨)

§15에서 "데이터 분석" 페이지 하나를 고쳤는데, 같은 문제가 대시보드·모델
상세·설정 페이지에도 그대로 있었다 — 더 심각한 건, 그 페이지들이 부르는
백엔드 엔드포인트(`/dashboard/*`, `/models*`, `/settings`, `/retraining/*`)
자체가 전부 고정 예시값(R²=0.8450 등)을 돌려주고 있었다는 점이다. 그런데
그 뒤에서 실제로 동작하는 컴포넌트들은 이미 다 만들어져 있었다:

- `retraining_monitor.RetrainingMonitor`(`monitor`) — `logs/retrain_history.
  jsonl`을 실제로 읽어 추세·통계·성능저하 감지를 계산. 웹소켓 브로드캐스트
  루프(`broadcast_dashboard_updates`, 30초마다, `@app.on_event("startup")`
  으로 이미 실행되고 있었다)만 이걸 썼다.
- `ml_models.ModelManager`(`model_manager`) — `models/*.joblib`을 실제로
  로드. `backend/main.py`에 이미 임포트돼 있었는데 단 한 번도 호출되지
  않았다.
- `config/schedule_config.json` — `retraining_monitor.py`(성능 임계값)와
  `weekly_retrain_scheduler.py`(재학습 스케줄)가 이미 참조하는 실제 설정
  파일. `/settings`는 이 파일과 무관한 자기만의 가짜 응답을 돌려주고
  있었다.

REST 엔드포인트가 이 셋을 그대로 부르도록 연결했다:

- `/dashboard/summary·trend·recent-trainings·statistics` → `monitor` /
  `history_manager`(같은 jsonl을 읽는 `database.py`의 또 다른 매니저).
  학습 이력이 없으면(이 환경의 현재 상태) `status: "no_data"`로 정직하게
  응답 — 가짜 R²를 보여주지 않는다.
- `/models`, `/models/{id}`, `/models/{id}/feature-importance` →
  `model_manager`. 특성 중요도는 트리 기반 모델의 실제
  `feature_importances_`를 쓰고, `config/schedule_config.json`의
  `feature_columns`와 개수가 맞을 때만 그 이름을 쓴다(안 맞으면
  `feature_0` 식으로 정직하게 — 있지도 않은 컬럼명을 지어내지 않는다).
- `/settings` GET/PUT → `schedule_config.json`을 그대로 읽고 쓴다. 관리자
  화면에서 성능 임계값을 바꾸면 실제로 `retraining_monitor.py`가 다음에
  읽는 값이 바뀐다.
- `/retraining/status·history` → 같은 `monitor`/`history_manager`.

프론트 4개 페이지(`Dashboard.tsx`, `ModelDetails.tsx`, `Settings.tsx`,
그리고 A2의 `DataAnalysis.tsx`)를 이 엔드포인트를 실제로 부르도록
재작성했다. 그 과정에서 두 가지가 더 드러났다:

- **`ModelDetails`/`Settings` 페이지 자체가 `app/page.tsx`의 라우터에
  없었다** — 사이드바 메뉴는 있었는데 클릭해도 빈 화면만 나왔다(A2에서
  고친 "데이터 분석"과 같은 종류의 누락, 이번엔 라우팅 단계에서). 추가.
- `LineChart.tsx`의 Y축이 `[0.80, 0.85]`로 고정돼 있었다 — 실측 R²가 그
  범위 밖이면 선이 그래프 밖으로 잘려 안 보였을 것이다. `auto`로 변경.

**부수 발견**: `pip install playwright`(다른 검증 작업 중 이 세션에
설치)로 `tests/test_ui_performance.py` 전체가 "패키지 없음"으로 조용히
skip되던 상태에서 벗어나 실제로 실행되기 시작했는데, 이 파일은 서버가
없으면 skip이 아니라 `net::ERR_CONNECTION_REFUSED`로 하드 실패하도록
쓰여 있었다(서버 가용성 가드 없음) — 9개 테스트에 스킵 가드를 추가했다.
또한 이 파일의 대시보드 방문 테스트들이 로그인 없이 방문해, 이번에 실제
인증이 필요해진 API 호출이 401을 내는 것을 "네트워크 실패"로 오탐하고
있었다 — `browser_context`에 `localStorage.auth_token`을 미리 심어
실제 로그인된 방문을 재현하도록 고쳤다.

**검증**: 신규 백엔드 테스트 22건(`test_backend_admin_endpoints.py`) +
프론트 테스트 3건 그대로 통과. 실제로 uvicorn·next dev를 띄우고 진짜
모델 파일(`.joblib`)과 `retrain_history.jsonl`을 만들어 Playwright로
스크린샷 확인(대시보드 R²/추세/통계/최근학습표, 모델 상세의 특성
중요도, 설정 저장→파일 반영까지 전부 실측치로 정상 렌더링) 후 테스트
아티팩트 원복. `test_ui_performance.py` 10/10 통과(인증된 실제 서버
기준). 전체 pytest 622 passed.

**남은 것**: `/retraining/start`, `/models/{id}/deploy`,
`/models/{id}` DELETE 는 손대지 않았다 — 실제 학습 작업을 백그라운드로
띄우거나 실제 모델 파일을 지우는 부수효과가 있는 액션이라, "가짜
데이터 읽기"를 "가짜 아닌 것"으로 바꾸는 이번 범위와 달리 잘못 실행하면
되돌릴 수 없다. Settings.tsx에서 "자동 재학습 스케줄 선택"·"데이터
설정(전처리/Feature Engineering)" 섹션은 뺐다 — 원래도 어떤 실제 필드에도
연결되지 않는 순수 UI였고, 실제로 저장되는 것처럼 남겨두는 게 더
나쁘다고 판단했다.

## 18. `requirements.txt`가 애초에 설치조차 안 되던 문제 (2026-09-14, 수정됨)

`pip install -r requirements.txt`를 클린 환경에서 돌리면 두 단계에 걸쳐
`ResolutionImpossible`로 멈췄다 — 즉 이 저장소를 새로 체크아웃한 사람은
(CI든 신규 개발자 PC든) 지금까지 한 번도 정상적으로 개발환경을 만들 수
없었다.

1. **1차 충돌**: `lime==0.2.0`이 `pillow==5.4.1`을 강제하는데
   `matplotlib==3.7.1`은 `pillow>=6.2.0`을 요구. 코드 전체를 검색해보니
   `lime`은 어디서도 import되지 않았다(모델 해석은 `shap`만 실사용) —
   그냥 제거.
2. **2차 충돌**: `tensorflow==2.14.0`(`protobuf<5.0.0` 요구)과
   `pymilvus==3.0.1`(`protobuf>=5.27.2` 요구)이 충돌. `tensorflow`를
   `2.19.0`으로 올려 해결(2.18+부터 `protobuf<6.0.0dev` 범위로 완화돼
   pymilvus 쪽 하한과 겹친다). 이 버전대는 Keras 3를 기본으로 묶는데,
   `tensorflow`/`keras`를 쓰는 유일한 파일(`scripts/model_development.py`)의
   `keras.Sequential` 학습 경로를 직접 실행해 정상 동작을 확인했다
   (`input_dim` 인자 관련 deprecation 경고만 발생, 기능 영향 없음).
   같이 올라간 `numpy==1.26.4`는 `tensorflow==2.19.0`(`numpy>=1.26.0`)과
   `scikit-learn`(`numpy<2.0`)의 교집합.

**검증**: 클린 `pip install -r requirements.txt`가 충돌 없이 끝까지
완료됨을 확인. 전체 pytest 569 passed(53 skipped, 이 환경에 없는
GPU/Playwright 등 선택 기능)로 회귀 없음 확인.

## 19. GPU/NPU 파이프라인에 Random Forest 추가 (2026-09-16)

`scripts/phase13_2_gpu_trainer.py`(`GPUModelTrainer`, 실제 테스트가 붙어
있는 GPU/NPU 트랙)와 그 단순화 버전인 `scripts/phase13_model_trainer.py`가
XGBoost/LightGBM/GradientBoosting 3개만 학습하고 Random Forest가 빠져
있었다 — 코드·문서 어디에도 명시적으로 제외한 근거는 없었다(전세계
9개국 스태킹 모델(`phase13_brazil_model_trainer.py`)에는 이미 RF가
포함돼 있어 이 두 파일만 예외였다). scikit-learn `RandomForestRegressor`는
GPU 학습을 지원하지 않으므로, 이미 CPU로 도는 `GradientBoosting`과 같은
방식으로 `train_random_forest`를 추가했다.

**부수적으로 발견·수정**: 같은 파일의 `train_lightgbm_gpu`가
`model.fit(X, y, verbose=10)`을 호출하고 있었는데, 설치된
`lightgbm==4.0.0`의 `LGBMRegressor.fit()`은 `verbose`를 fit-time
인자로 받지 않아 항상 `TypeError`로 실패하고 있었다(회귀 아님 —
Random Forest 테스트를 검증하려고 `test_phase13_2_gpu_training.py`를
처음으로 돌려보다가 발견). `verbose=10`을 제거해 수정.

**검증**: `tests/test_phase13_2_gpu_training.py` 23개 전부 통과(RF용
2개 신규 포함). `scripts/phase13_model_trainer.py`의
`train_random_forest`도 직접 실행해 정상 동작 확인. 전체 pytest
569 passed 유지, 회귀 없음(`torch`는 이 저장소의 정식 의존성이
아니라 검증 중에만 설치했다가 제거했다 — 설치 상태에서는
tensorflow+torch+joblib 포크 충돌로 무관한 테스트 2건이 간헐적으로
깨지는데, 이는 이 세션의 검증 환경 문제이지 코드 변경과는 무관하다).

## 20. RAG 벡터 검색이 클린 설치에서 조용히 DB 폴백으로 빠지던 문제 (2026-10-19, 수정됨)

클린 환경에서 `pip install -r requirements.txt` 후 전체 테스트를 돌려보니
`test_app_rag_pipeline.py`의 Milvus 관련 테스트 2건이 실패했다:

```
ImportError: pyarrow requires NumPy 2.0 or newer, found 1.26.4
```

원인: `requirements.txt`가 `pymilvus[milvus_lite]==3.0.1`만 고정하고
`milvus-lite` 자체 버전은 pip 해석기에 맡겨뒀는데, 그 결과 최신
`milvus-lite==3.2.2`가 선택되고, 이게 내장한 `pyarrow` 빌드가
`numpy>=2.0`을 요구한다 — `tensorflow==2.19.0`·`scikit-learn==1.3.2`와의
교집합으로 고정해둔 `numpy==1.26.4`와 충돌. 그 결과
`app/avm/rag_pipeline.py`가 `[RAG] Milvus 연결 실패, DB 기반 검색으로
대체` 경고만 남기고 조용히 DB 전용 검색으로 빠지는데, 이 폴백 경로
자체도 `search_similar`가 `None` 클라이언트를 받아 `AttributeError`로
깨지는 상태였다 — 즉 RAG 벡터 검색이 클린 설치에서는 전혀 동작하지
않고 있었다.

**수정**: `milvus-lite==2.4.12`(2.4.x대, numpy 1.x와 호환되는 내장
pyarrow 빌드)를 `requirements.txt`에 명시적으로 고정.

**검증**: 클린 재설치 후 `test_app_rag_pipeline.py` 16개 전부 통과,
전체 테스트 569 passed 유지.

## 21. 외장하드 데이터 루트 탐색 로직 통합 — `scripts/data_locator.py` 신설 (2026-11-04, DEV-1)

같은 "드라이브 문자가 세션마다 D:/E:/F:로 바뀐다"는 문제를 해결하는
탐색 로직이 `avm_paths.py`·`sync_from_external_drive.py`·
`phase_c_step0_read_external_drive.py` 세 곳에 중복 구현돼 있었고,
데이터 루트 경로 하드코딩도 두 갈래였다 — `avm_paths.py`는
`D:\loan4u_avm_data\vworld_wfs_multi_layer`를 기본값으로 쓰는데,
`phase7_grounded_avm.py` 등 3개 파일은 `F:/loan4u_avm_data/...`를
직접 박아뒀다. 같은 외장하드를 가리키는 경로가 코드에 D:/F: 두 가지로
적혀 있었던 셈이다(다른 세션의 PR #16 분석으로 발견).

**추가**: `scripts/data_locator.py` — `loan4u_avm_data`라는 마커
디렉터리를 인자 > `AVM_DATA_ROOT` 환경변수 > 드라이브 스캔(D:~Z:,
C: 제외 / macOS·Linux는 `/Volumes`·`/mnt`·`/media`) 순으로 찾는
`resolve_data_root()`. 다중 후보가 있으면 최종 수정 시각이 최신인
것을 선택하고 나머지는 경고 로그로 남긴다. `DataRootNotFoundError`
(`scripts/exceptions.py`)를 신설.

**기존 코드 변경**:
- `avm_paths.py`: `AVM_DATA_PATH`가 설정돼 있으면 기존처럼 스캔 없이
  그대로 사용(의미 변경 없음). 없으면 `resolve_data_root()`로 찾은
  루트의 `vworld_wfs_multi_layer` 하위 폴더를 사용하고, 그마저 없거나
  스캔이 실패하면 기존 기본값(`D:\...`)으로 폴백 — 임포트 시점에
  절대 예외를 던지지 않는다
- `sync_from_external_drive.py`: 자체 `_candidate_roots` 구현 제거,
  `data_locator.candidate_roots`를 그대로 가져다 씀. `NPL전례/...`
  마커 탐색(이 스크립트 고유 로직)은 그대로 유지 — `data_locator`의
  마커(`loan4u_avm_data`)와 다르다
- `phase_c_step0_read_external_drive.py`: Windows 드라이브 문자 순회를
  `candidate_roots()` 호출로 교체(출력 형식 동일 유지)

**손대지 않은 것**: `phase7_grounded_avm.py`/`phase7_match_engine.py`/
`phase7_c_address_parser_v2.py`의 `F:/...` 하드코딩 3곳 — 지금도 쓰는
코드인지 과거 단계 잔재인지 미확인 상태라 PR #16 명세(§6 질문 7)대로
보류.

**검증**: 신규 테스트 14건(`test_data_locator.py`) + 기존
`test_sync_from_external_drive.py` 4건 전부 통과. 전체 스위트 583
passed, 회귀 없음. `grep -rnE "[A-Z]:[/\\]loan4u_avm_data"
--include=*.py avm_project` 결과가 `avm_paths.py` 기본값 1곳 +
보류된 `phase7_*.py` 3곳으로, 예상과 정확히 일치.

## 22. 실데이터 평가 하네스 — 합성 데이터로 테스트 가능한 범위만 구현 (2026-11-04, DEV-3 일부)

PR #16 명세의 DEV-3(실데이터 평가 하네스) 중, 실데이터·Manifest 없이도
지금 구현·검증 가능한 부분만 먼저 들어갔다. 전체 파이프라인
`real_data_eval.run()`(로드→검증→분할→누수감사→7개 모델 학습·평가→
보고서)은 DEV-2(`real_data_contract.py`, Manifest 형식 미확인으로
아직 미구현)에 의존해 **이번에 구현하지 않았다** — 미완성 상태로
반쪽만 만들어두지 않기 위함.

**추가한 것**:
- `scripts/leakage_audit.py`에 `audit_group_overlap()` 추가(검사 4) —
  시간순 분할이어도 같은 단지/필지 키가 train/test 양쪽에 있으면
  "동네를 외운" 결과일 수 있어 그 중복 비율을 본다. 기존 3종 검사와
  같은 `{"check": ..., ...}` 플래그 규약을 따른다
- `scripts/real_data_eval.py` 신설 — `evaluate_model()`(R²/MAPE/MAE),
  `gate()`(`CLAUDE.md` 합격선 R²>0.84·MAPE<10.5% 미달 사유 목록) 두
  순수 함수만. `run()`은 DEV-2 완료 후 추가 예정

**괴리율(discrepancy) 관련 변경 — 명세와 다르게 처리한 이유**: 명세는
기존 `discrepancy_rate_validation.py`의 정의를 재사용하라고 했지만,
확인해보니 그 파일은 임포트 시점에 고정 데이터 파일을 읽어 5개 모델을
학습하는 최상위 스크립트고 `if __name__` 가드가 없다 — 그대로
임포트하면 부작용이 발생해 지금은 재사용할 수 없다. `evaluate_model()`
에는 괴리율을 넣지 않았고, `run()` 구현 시 그 스크립트를 먼저 함수로
분리한 뒤 추가한다.

**정리 작업**: `phase_c_step3_retrain_models.py`가 `scripts/
temporal_split.py`와 글자 하나 다르지 않게 중복 정의하고 있던
`temporal_split()`을 제거하고 그 모듈을 임포트하도록 교체. 미사용
`train_test_split` 임포트도 제거.

**검증**: 신규 테스트 17건(`test_leakage_audit_group_overlap.py` 7,
`test_real_data_eval.py` 8, `test_phase_c_step3_temporal_split_import.py`
2 — 임포트 교체 후에도 `phase_c_step3_retrain_models.temporal_split`이
`temporal_split.temporal_split`과 동일 객체이고 분할 결과도 동일함을
확인) 전부 통과. 전체 스위트 600 passed, 회귀 없음.

## 23. `phase7_*.py`의 `F:/` 하드코딩 — "지금도 쓰는 코드인가" 확정 답변 (2026-12-14)

DEV-1(§21)과 DEV-3(§22) 양쪽에서 `phase7_grounded_avm.py`/
`phase7_match_engine.py`/`phase7_c_address_parser_v2.py`의 `F:/...`
하드코딩을 `data_locator`로 안 바꾸고 보류한 이유가 "지금도 쓰는
코드인지 미확인"(PR #16 §6 질문 7)이었다. 코드 분석만으로 확정
가능한 질문이라 직접 조사했다.

**결론: 레거시 — 지금은 안 쓰는 코드.** 근거:
- 이 세 파일을 임포트/호출하는 코드가 저장소 어디에도 없다(`app/`,
  `tests/`, `scripts/setup_cron_automation.*`, 크론 설정 전부 0건).
  유일하게 참조하는 곳은 `import_onbid_csv.py`·`sync_from_external_drive.py`
  의 주석("phase7_grounded_avm.py에서 확인된 실제 경로")과
  `test_import_onbid_csv.py`의 테스트 데이터 형식 설명뿐 — 전부
  "이 경로 형식을 참고해서 다른 걸 만들었다"는 역사적 각주지, 런타임
  의존성이 아니다
- 전용 테스트 파일이 없다
- `git log --follow` 결과 세 파일 다 커밋 1개(`229dd68`,
  2026-08-08)뿐이고 이후 수정 이력 없음 — `SESSION_21_COMPLETION_REPORT.md`
  를 보면 2026-07-03 "Session 21"이라는 1회성 검증 실험(외장 DuckDB
  비교사례 158,780건으로 그라운딩 기법이 순수 회귀보다 나은지 증명,
  MAPE 9.40%/15.12% vs 66.64%)이었고, 그 보고서 자체가 "Phase 7"로
  명명된 완료된 실험으로 기술한다
- 같은 목적(실거래 비교사례로 추정치 보정)을 지금은
  `app/avm/engine.py`의 `_find_comparables`가 외장 DuckDB 대신 앱
  자체 DB(`Property`/`Appraisal`/`Auction`)로 대체하고 있다 —
  `import_onbid_csv.py`가 그 대체 경로의 실제 배선이다(§2, §20-22의
  OnBid/실데이터 작업이 이 흐름)

**처리**: 코드는 그대로 두되(외장하드에 연결해 수동으로 돌리는 사람이
있을 가능성까지는 배제 못 함 — 그래서 삭제는 안 함), 세 파일의
`RTMS_DUCKDB` 줄 위에 이 결론을 한 줄 주석으로 남겨 같은 질문이 또
나오지 않게 했다. `data_locator`로의 교체는 하지 않는다 — 아무도
안 부르는 코드의 경로 탐색 로직을 고치는 건 효과가 없는 작업이다.

## 24. `real_data_eval.py` CLI 종단 검증 — 실데이터 없이 합성 데이터로 사전 확인 (2026-12-14)

DEV-2·DEV-3가 완성된 뒤에도 `python scripts/real_data_eval.py
--data-root ... --manifest ...`(`docs/PC_REAL_DATA_RUN.md`에 적힌
그 명령)를 argparse부터 끝까지 실제로 실행해 본 적은 없었다 —
단위 테스트(`test_real_data_eval.py`, `test_real_data_contract.py`)는
개별 함수만 검증했다. 사용자가 PC에서 실데이터로 처음 돌려보다
통합 버그를 만나는 상황을 막기 위해, 합성 Manifest+CSV로 CLI 전체
경로를 먼저 돌려봤다.

**결과**: 두 가지 시나리오 모두 정상 동작 확인.
- 단지ID 풀이 작은(겹침 많은) 합성 데이터 → `group_overlap` 플래그로
  `LEAKAGE_SUSPECTED`, 테스트셋 안 열고 종료(exit 3) — 설계대로.
- 단지ID 풀을 충분히 키운 데이터 → 누수 플래그 없음, 7개 모델
  (`linear`/`decision_tree`/`random_forest`/`gradient_boosting`/
  `xgboost`/`lightgbm`/`voting`) 전부 학습·채점, 보고서 스키마가
  문서와 정확히 일치.
- Manifest의 테이블 경로가 `--data-root` 바깥을 가리키면 exit 75로
  거부(`run()`의 `is_relative_to` 검사).

**추가**: `tests/test_real_data_eval_cli.py`(신규) — 위 세 시나리오를
`main()` 직접 호출(`sys.argv` 몽키패치)로 고정. 전체 스위트 653
passed, 회귀 없음.

## 25. kreri.re.kr 수집기 골격 — 자료 종류 확인 전 구현 가능한 부분만 (2026-12-14, DEV-4 일부)

PR #16 명세의 DEV-4(kreri.re.kr 자료 수집기)는 "사이트가 403으로
막혀 자료 종류를 모른다"는 이유로 차단 상태였다. 명세 자체가
"자료 종류와 무관하게 확정 가능한 골격"을 미리 적어뒀으므로, 그
부분만 `scripts/collect_kreri.py`로 구현했다.

**구현한 것**: `ManifestEntry`, `download()`(`app/integrations/
http_client.py`의 재시도·오류 분류 재사용), 매니페스트
JSONL 기반 재개(이미 `status: ok`인 URL은 건너뜀), 종료 코드
분류(CLAUDE.md 규약) — 0 전체 성공, 2 인증/차단 즉시 중단, 3
스키마 오류 1건 이상(해당 건만 건너뛰고 계속), 75 목록 수집기
미구현.

**구현하지 않은 것**: `fetch_listing()`의 실제 HTML 파싱 로직 —
PR #16 §6 질문 2(자료 종류: 통계표/연구보고서) 답변 전까지는 사이트
구조를 모르고 셀렉터를 짜는 추측을 하지 않는다. 호출하면
`NotImplementedError`(종료 코드 75)만 던진다. `run()`이
`listing_fn`을 주입받는 구조라, 답변이 오면 `fetch_listing` 내부만
채우고 `run()`/`download()`는 그대로 재사용한다.

**검증**: `tests/test_collect_kreri.py`(신규 8건) — 가짜
`listing_fn`/`get_with_retry`로 다운로드 성공, 인증 오류 즉시 중단,
일시적 오류 건너뛰고 계속, 스키마 오류 기록 후 종료 코드 3, 재실행
시 이미 받은 URL은 건너뛰고 실패했던 URL만 재시도하는 멱등성을
검증. 전체 스위트 661 passed, 회귀 없음.

---

## 26. `exceptions.py`가 이름이 같은 서로 다른 두 모듈로 공존 — sys.path 순서에 좌우되는 잠복 결함 (2026-12-14, 같은 날 수정 — 아래 '후속' 참고)

`app/api/routes.py`의 불필요한 `sqlfunc` 중복 import를 pyflakes로 찾아
제거한 뒤 회귀 확인 중 발견. 수정 대상이 아니어서 코드는 건드리지
않고 현상만 기록한다.

**현상**: `python3 -m pytest tests/test_api_server.py -q` 단독 실행은
21 passed. 그런데 `tests/test_api_server.py`와
`tests/test_backend_comparable_sales.py` 두 개만 같이 돌리면
`test_api_server.py`의 3개 테스트가
`ImportError: cannot import name 'AVMException' from 'exceptions'`로
실패한다. `app/api/routes.py` 변경과는 무관 — 변경 전 상태로
되돌려도 동일하게 재현됨을 확인했다.

**근본 원인**: 이름이 `exceptions.py`인 파일이 저장소에 **두 개** 있다.

- `avm_project/exceptions.py` (저장소 루트, `AVMException` 베이스
  클래스 없음, 플랫 계층) — `from avm_project.exceptions import ...`
  형태로 `tests/test_exceptions.py`(36건)·`tests/test_integration.py`
  일부가 의도적으로 참조한다. **삭제하면 안 됨.**
- `avm_project/scripts/exceptions.py` (`AVMException` 베이스 클래스
  있음, DEV-1에서 추가한 `DataRootNotFoundError` 포함) — bare
  `from exceptions import ...` 형태로 `scripts/`의 거의 모든
  수집기·테스트가 참조한다. **이것도 삭제하면 안 됨.**

문제는 각 테스트 파일이 `sys.path.insert(0, ...)`로 올리는 디렉터리가
제각각이라는 점이다. 일부는 `avm_project/scripts`를 올리고(의도한
`exceptions` = scripts 버전), 일부는 `avm_project/`를 통째로
올린다(`avm_project.exceptions`를 쓰려는 의도였겠지만, 부수효과로
bare `exceptions`도 루트 버전으로 가리키게 됨). pytest는 전체
테스트 파일의 모듈 최상단 코드를 수집(collect) 단계에서 먼저 다
실행하므로, **가장 나중에 수집된 파일의 insert가 전체 테스트 실행
동안의 `sys.path[0]`을 결정**한다. 두 파일만 돌리면
`test_backend_comparable_sales.py`(루트 insert)가 나중이라 깨지고,
전체 스위트(661 passed)에서는 알파벳상 더 뒤에 있는 다른 파일들이
scripts를 다시 앞에 꽂아줘서 우연히 안 깨진다.

**왜 지금 고치지 않았나**: 두 파일 모두 실사용처가 있어 단순 삭제가
불가능하고, 올바른 수정(둘 중 하나 리네임 또는 모든 소비처의 import
방식 통일)은 이름이 같은 두 모듈을 어떻게 구분할지에 대한 설계
결정이 필요하다 — "요청 이상으로 리팩터링하지 않는다"는 저장소
원칙과 "단독으로 병합·삭제하지 않는다"는 이번 세션 방침에 따라 코드
변경 없이 현상만 기록한다.

**현재 영향**: 없음 — 전체 스위트는 지금 661 passed, 0 failed로
그린이다. 다만 테스트 파일 추가/삭제/이름 변경으로 pytest의
수집 순서가 바뀌면 `test_api_server.py`류가 이유 없이 실패하기
시작할 수 있는 잠복 결함이다. CI가 실패하면 먼저 이 `exceptions.py`
이중 파일 문제부터 의심할 것.


---

## 27. 데이터 루트 자동 탐색이 실제 배치(`E:\DATA_ACTIVE\loan4u_avm_data`)를 못 찾던 문제 (2026-12-14, 수정됨)

DEV-1(§21)의 스캔은 드라이브 바로 밑(`E:\loan4u_avm_data`)만 확인했다. 그런데 Codex가
2026-10-23 PC에서 확인한 실제 위치는 `E:\DATA_ACTIVE\loan4u_avm_data`로 한 단계 아래였다 —
`--data-root`/`AVM_DATA_ROOT` 없이 스캔에 의존하는 경로(`avm_paths.py` 등)는 실데이터를 찾지
못하고 기본값으로 빠졌을 것이다.

**수정**: 스캔 범위를 "드라이브 바로 밑 + 그 하위 폴더 한 단계"로 넓혔다(그보다 깊이는 보지
않음 — 드라이브 전체 순회는 느리고 엉뚱한 사본을 잡을 위험이 크다). Windows 드라이브 루트의
`System Volume Information`처럼 접근이 거부되는 폴더와 연결되지 않은 드라이브는 예외 없이
건너뛴다. 여러 개가 잡히면 기존대로 가장 최근 수정된 것을 고르고 나머지는 경고로 남긴다.
`Resolution.drive`는 찾은 폴더의 부모가 아니라 스캔한 드라이브 기준으로 계산한다.

**검증**: `tests/test_data_locator.py`에 4건 추가(한 단계 아래 발견 + 드라이브 문자, 두 단계
아래는 미탐색, 접근 거부 폴더 건너뜀, 미연결 드라이브 건너뜀). 실제 Windows 드라이브로는
검증하지 못했다 — 접근 거부는 `PermissionError`를 흉내 내서 확인했다.

**후속 (같은 날 수정)**: 위에서 "두 파일 모두 실사용처가 있다"고 적었지만 다시 전수
조사하니 루트 `avm_project/exceptions.py`의 사용처는 **그 모듈 자체를 검사하는 테스트뿐**
이었다(`tests/test_exceptions.py` 36건, `tests/test_integration.py`의
`TestErrorHandlingIntegration` 4건 — 모두 "던지면 잡힌다"만 확인). 운영 코드(`app/`,
`scripts/`, `backend/`)는 0곳이고, 루트에만 있는 클래스(`ConfigurationError`,
`PathError`, `DatabaseError`, `APIError`, `TimeoutError`, `UnauthorizedError`)도 아무도
임포트하지 않는다. 그래서 루트 모듈과 `tests/test_exceptions.py`를 삭제하고, 통합 테스트
4건은 실제 쓰이는 `scripts/exceptions.py`를 검사하도록 바꿨다. 이제 bare `exceptions`는
어떤 실행 순서에서도 `scripts/exceptions.py` 하나만 가리킨다 — 예전에 3건 실패하던
`test_api_server.py` + `test_backend_comparable_sales.py` 조합이 정순·역순 모두 통과.
테스트 수가 36건 줄어드는 것은 의도된 결과다(검사 대상 모듈이 사라짐).

---

## 28. RTMS 수집기 오류 분류와 종료 코드 (2026-12-14, 수정됨)

네 RTMS 수집기는 모든 실패를 `RuntimeError`로 던졌고, `collect_all_transactions.py`는
"전부 실패면 1, 아니면 0"만 돌려줬다. 무인 실행(PC 미션, 월간 워크플로)에서 키 오류,
서비스명 오류, 네트워크 일시 장애를 구분할 수 없었다. 응답 코드 03(데이터 없음 —
거래가 없는 시군구·월)도 실패로 집계됐다.

**수정**: `rtms_paging.parse_items()`가 data.go.kr 공통 응답 코드를 분류한다 — 00/03
정상, 20~33 인증(키 미등록·만료·쿼터), 02/04/05 일시적, 그 밖(12 서비스 없음 등) 스키마.
게이트웨이가 XML 대신 주는 인증 오류 봉투(`returnReasonCode`)와 평문 인증 오류도 인증으로
본다. HTTP 401/403은 재시도 없이 인증, 429/5xx는 재시도 후 일시적, 그 밖의 HTTP 오류는
스키마. 오류 메시지에는 서비스키가 실린 URL을 넣지 않는다(공용 `http_client`는 원 예외
문자열을 그대로 싣기 때문에 RTMS 쪽은 자체 재시도 루프를 유지). 네 수집기에 복사돼 있던
응답 코드 판정은 이 함수 하나로 합쳤다. `collect_all_transactions.py` 종료 코드: 0 정상
(일시적 오류로 건너뛴 단위 포함), 2 인증/키 없음(즉시 중단), 3 스키마 오류 1건 이상.

**같이 정리**: 토지 API 서비스명 `RTMSDataSvcLandTrade`와 응답 태그는 data.go.kr 데이터셋
15126466 목록과 공개 호출 코드 3곳으로 교차확인했다(공식 명세 원문은 이 샌드박스에서
접속 불가). 같은 코드들이 해제일(`cdealDay`)이 있으면 해제 거래로 보므로 `is_cancelled`도
그렇게 바꿨다.

**한계**: 응답 코드 표는 data.go.kr 공통 규약 기준이며, 실제 RTMS 응답으로는 아직 확인하지
못했다(GitHub 시크릿 문제로 라이브 점검 불가). PC에서 실행하는 방법은
`docs/KOREAN_REAL_ESTATE_DATA_COLLECTION.md` 부록에 있다.

---

## 29. `MILVUS_URI`를 Milvus Lite 파일로 설정하면 RAG 모듈 임포트가 실패하던 문제 (2026-12-15, 수정됨)

전체 테스트를 **역순**으로 돌려 실행 순서 의존 결함을 찾다가 발견했다(정순 665 통과, 역순
10 실패). `tests/test_rag_type_aware_evidence.py`는 단독 실행만으로도 3건 실패했고, 이 세션의
변경 이전 커밋에서도 똑같이 실패했다 — 원래 있던 결함이다.

**원인**: pymilvus는 **임포트 시점에** `MILVUS_URI` 환경변수를 서버 주소로 파싱하고, 로컬
파일 경로(`*.db`)면 `ConnectionConfigException("Illegal uri")`를 던진다. 그런데 이 앱은 바로
그 변수에 Milvus Lite 파일 경로를 넣도록 되어 있다(`app/avm/rag_pipeline.py`). 이 예외는
`ImportError`가 아니라서 `rag_pipeline.py`의 `except ImportError`를 통과해 버린다 — 즉
**운영에서 `MILVUS_URI=...\milvus_lite.db`를 설정하고 서버를 띄우면 RAG 모듈 임포트 자체가
실패**한다(수정 전 코드로 재현 확인). 정순 전체 테스트에서는 앞선 테스트가 `MILVUS_URI` 없이
pymilvus를 먼저 임포트해 둔 덕분에 가려져 있었다.

**수정**: pymilvus를 임포트하는 동안만 `MILVUS_URI`를 환경에서 잠시 빼고 바로 되돌린다.
pymilvus는 이 값을 임포트 때 한 번만 읽고, 실제 접속 주소는 `_init_milvus`가
`MilvusClient(uri=...)`로 직접 넘기므로 부작용이 남지 않는다. 회귀 테스트는 새 인터프리터에서
`MILVUS_URI`를 로컬 파일로 잡고 시작해 실제 `MilvusClient`가 만들어지는지 확인한다(같은
프로세스에서는 pymilvus가 이미 임포트돼 있으면 재현되지 않기 때문). 수정 전 코드로는 이
테스트가 실패하는 것도 확인했다.

---

## 30. 1단계 보고서 자동 점검 도구 `scripts/stage1_report_check.py` (2026-12-21)

PC 미션은 `eval_run*.json`을 최대 4개 남기고 사람이 합격선과 감사 플래그를 읽어 판정한다.
수치를 눈으로 비교하면 틀리기 쉽고, 커밋하면 안 되는 흔적도 놓치기 쉬워 읽기 전용 점검 도구를
만들었다. 결과가 도착하지 않은 상태에서도 만들 수 있는 부분(보고서 구조는
`real_data_eval.evaluate_frame` 이 정의)만 구현했다.

**하는 일**: ① 모델별 테스트 지표에서 `gate()`를 다시 계산해 보고된 `gate_reasons`와
`gate.passed`와 대조(편집이나 오기록 탐지), ② 실행 이력 표(판정, 감사 플래그, 재지정 임계값),
③ 대표 실행 선정(마지막 CLEAN, 없으면 테스트 구간을 연 마지막 실행), ④ 경고 — `invalid_positions`
잔존, 1MB 초과, 테스트 R² 0.98 이상, `operational_validation` 이 false 가 아님, 임계값 재지정.
판정은 CLEAN/PROVISIONAL x PASS/FAIL 과 LEAKAGE_BLOCKED(테스트 구간을 열지 않음)로 나눈다.

**하지 않는 일**: 보고서를 고치거나, 합격선·감사를 바꾸거나, 판정 대신 결정하지 않는다. 개인 정보
포함 여부 같은 의미 판단은 사람이 보고서를 읽어서 해야 한다.

**검증**: `tests/test_stage1_report_check.py` 22건. 손으로 만든 보고서로 판정 규칙을 확인하고,
실제 `evaluate_frame` 이 만든 보고서로도 읽혀서 생산자와 소비자의 구조가 어긋나면 바로 실패한다.
실제 PC 결과로는 아직 돌려 보지 못했다.


---

## 31. 1단계 CLI 흐름 종단 검증과 저널의 실제 방어 범위 (2026-12-21)

Codex 브랜치(PR #39)를 병합한 뒤, 그 코드를 처음으로 제 쪽에서 독립 검증했다. 합성 데이터로 실제 CLI를 개발 2회와
최종 1회까지 돌려 나온 JSON 3개를 점검 도구에 넣었다.

**결과: 결함은 발견하지 못했다.** 점검 도구는 CLI가 실제로 만든 개발·최종 보고서를 모두 읽고 판정을 맞게 표시했다.
기존에는 점검 도구 테스트(손으로 만든 보고서)와 CLI 테스트(점검 도구 없이)가 따로 있어, 둘이 실제로 맞물리는지는
검증된 적이 없었다. `tests/test_stage1_cli_flow.py` 10건이 그 구간과 오용 경로를 고정한다 — 개발 3회와 4번째 거부, 최종 후
재사용 거부, 최종 전 개발 없음, 승인 번호 누락, 개발에 승인 번호 사용, 없는 시도 승인(최종 청구가 소진되지 않음),
출력이 저널 또는 데이터 루트 안, 기존 출력 파일 덮어쓰기. 저널 변조 2건은 종료 코드뿐 아니라 거부 사유 메시지까지
확인한다(`Noncontinuous attempt journal`, `Study identity changed`).

**작은 개선**: 점검 도구가 검증 규칙 위반을 train, validation, test 구분 없이 같은 줄로 나열해 `positive_price` 가 세 번
다른 건수로 보였다. 구간 이름을 붙여 `[train]`, `[validation]`, `[test]` 로 표시한다(과거 형식은 그대로).

**저널이 막는 범위를 실측으로 확인했다** (코드 주석의 "인증 경계가 아니다"를 숫자로 확인한 것):
- 막는다: 최종 재실행(`Final holdout already consumed`), 개발 4회째, 중간 시도 파일 누락, 같은 연구에서 원본 변경.
- 막지 못한다: `final.claim.json` 과 `final.report.json` 을 **둘 다** 지우면 최종이 다시 실행되고(종료 코드 3으로 정상 채점),
  저널 폴더를 통째로 지우면 새 연구가 시작된다. 코드가 알 수 있는 정보가 남지 않으므로 절차로 막아야 한다 — 저널은 데이터
  루트 밖의 접근 통제 위치에 두고, 최종 후 두 파일의 SHA-256을 검토자가 따로 기록한다(`docs/PC_REAL_DATA_RUN.md` §5-2).
  코드로 보완하려면 저널 외부에 시도 번호를 남기는 다른 증빙이 필요해 이번에는 하지 않았다.

**PC 가이드**: §7-2 에 결과가 저장소에 도착하지 않을 때의 절차를 추가했다 — 확인할 명령 네 줄, 푸시 마지막 줄별 뜻과 조치,
웹 업로드 폴백(올릴 파일, 올리면 안 되는 것), 최후의 수단으로 판정과 지표 표만 글자로 옮기는 방법. 푸시 출력이 첨부되지
않아 원인을 알 수 없던 상황을 반복하지 않기 위한 것이다.

---

## 32. 저널 밖 청구 장부 `--ledger` 추가 (2026-12-21, 선택 기능)

§31에서 실측한 한계 — `final.claim.json` 과 `final.report.json` 을 둘 다 지우면 최종이 다시 실행되고, 저널 폴더를 통째로
지우면 새 연구가 시작된다 — 를 코드로 일부 막는다. 사용자 승인을 받은 작업이며 Codex가 만든 저널(`holdout_state.py`)은
수정하지 않고 별도 모듈 `scripts/study_ledger.py` 를 `run()` 에 선택 인자로 연결했다.

**동작**: `--ledger <경로>` 를 주면 개발 청구와 최종 청구가 저널에 기록된 직후 장부(JSON Lines)에도 한 줄씩 남는다(시도
번호, 설정 해시, 최종은 승인된 개발 보고서 해시, 시각). 다음 실행은 청구를 만들기 전에 장부가 기억하는 청구가 저널에
아직 있는지 대조해, 없으면 거부한다 — 저널 폴더가 없음(`journal is missing`), 최종 청구 파일 없음(`Journal lost final_claim`),
개발 시도 파일 없음(`Journal lost development_claim N`). 시도 파일 하나를 지워 빈 자리를 되돌려 받는 것도 막는다.
장부 키는 **스냅샷**(원본 해시, 원본 테이블, 매핑 테이블)이라 컬럼 매핑을 바꿔도 새 홀드아웃으로 보이지 않는다. 장부가
깨졌거나 읽을 수 없으면 청구 전에 거부한다. 최종 보고서에는 `ledger_recorded` 가 남고, 점검 도구는 최종인데 값이 true 가
아니면 경고한다. 장부 경로가 데이터 루트나 저널 폴더 안이면 거부한다.

**검증**: `tests/test_study_ledger.py` 18건, CLI 경로 5건(`test_stage1_cli_flow.py`), 점검 경고 3건. 대조를 꺼 보면 삭제 탐지
테스트 3건이 실패하고 정상 흐름만 통과함을 확인했다. 실제 PC 에서는 아직 써 보지 못했다.

**한계 (보안 경계가 아니다)**
- 장부와 저널을 **둘 다** 지우면 여전히 재시작된다. 두 파일을 서로 다른 위치·권한에 두게 해 한 번의 실수나 한 곳의 삭제로는
  뚫리지 않게 할 뿐이다. 장부 경로는 검토자가 지정해야 의미가 있다.
- **첫 실행부터** 써야 한다. 장부 없이 한 청구는 장부가 모른다.
- 저널에 청구를 쓴 뒤 장부 쓰기가 실패하면 거부하지만 저널의 청구는 이미 소진된 상태로 남는다(보수적 방향). 최종이면 재시도하지 않는다.
- 장부 파일 끝 줄을 지우는 변조는 대조로 알 수 없다. 필요하면 검토자가 마지막 줄 해시를 따로 기록한다.

**병합 시 주의 — 진행 중인 연구가 막힌다**: `real_data_eval.py` 는 저널 신원(identity)에 코드 해시로 포함되는 모듈이다. 이 파일이
바뀌면 **이전 코드로 시작한 연구는 `Study identity changed` 로 거부된다.** 설계된 동작이지만 PC 에서 이미 개발 실행을 시작했다면
병합 후 `git pull` 한 새 코드로 새 저널을 시작해야 한다(개발 3회 한도도 새로 센다). 그래서 이 변경은 PC 에서 연구를 시작하기
**전에** 병합하는 것이 맞다. `study_ledger.py` 는 결과에 영향을 주지 않아 신원 목록에 넣지 않았다 — 앞으로 장부 코드만 고쳐도
진행 중인 연구는 막히지 않는다.

---

## 33. 사전 점검 브랜치와 장부 통합 (2026-12-21~22)

다른 Claude 세션이 `claude/stage1-preflight-12220137` 에서 "입력 점검을 개발 시도 소진 앞으로 옮기는" 변경을 만들었다 — 컬럼·시점
검사와 분할 정리가 저널 생성과 청구 **앞**에서 일어나 입력 오류로는 시도가 소진되지 않고, 파싱 불가·미래 시점 행은 시점만 보고
제외(최대 5%, 기록)하며, 기준일(`as_of`)을 개발 보고서에 저장해 최종이 그대로 쓴다. 이 브랜치는 PR #39 위에서 만들어져 PR #40, #41
보다 앞선 시점에서 갈라졌고, `real_data_eval.py` 한 파일에서 충돌했으며 그대로 합치면 `--ledger` 연결이 사라질 상태였다.

**통합**: 충돌을 풀면서 장부를 새 구조(`_run_study`)에 다시 붙였다. 대조(`reconcile`)는 잠금 직후 저널을 만들기 전에, 기록(`record`)은
청구 직후 평가 전에 한다. 사전 점검에서 거부된 입력 오류는 청구가 없으므로 **장부에도 남지 않는다**(`TestPreflightInteraction`).
점검 도구의 장부 경고, 구간별 위반 표시, PC 가이드 7-2 와 `--ledger` 안내는 자동 병합으로 모두 유지됐다.

**두 통합이 겹쳤다**: 같은 시각에 사전 점검 세션도 기본 브랜치를 자기 브랜치에 합치고 장부를 이어 붙여(`59d071e`) PR #42 로 먼저 병합됐다. 두 통합은 동작이 같다(대조는 잠금 직후, 기록은 청구 직후). 차이는 그쪽이 `_claim` 도우미로 `_run_study` 를 짧게 정리한 것뿐이라 그 버전을 채택했고, 이 문서와 사전 점검·장부 맞물림 테스트 2건만 추가로 남았다. 한쪽만 병합했다면 다른 쪽이 다시 충돌했을 상황이라 먼저 그쪽 최신 커밋을 합쳐 두 계보를 한 커밋 아래에 모았다.

**검증**: 장부 20건, CLI 흐름 15건, 사전 점검 8건을 포함한 1단계 관련 테스트와 전체 스위트 781건(CI 정순·역순 포함)이 통과했다. 실제 PC 에서는 아직 써 보지 못했다.

**참고**: `real_data_eval.py`, `holdout_state.py` 가 다시 바뀌어 저널 신원 해시가 한 번 더 달라진다 — 이 통합 이전 코드로 시작한
PC 연구는 `Study identity changed` 로 거부된다(§32 와 같은 성격). PC 연구는 이 통합이 병합된 뒤에 시작해야 한다.

---

## 34. 점검 도구가 사전 점검 필드를 읽고 최종↔개발을 교차 대조 (2026-12-22)

이번 주 두 세션이 각자 고친 부분 — 사전 점검(`timestamp_filter`, `as_of`)과 최종의 개발 승인 기록
(`approved_development_report_sha256` 등) — 이 점검 도구와 실제로 맞물리는지는 실제 결과가 오기 전에 확인된 적이 없었다.
사전 점검 이후의 실제 CLI(깨진 시점 3건, 미래 시점 2건을 섞은 합성 데이터)로 개발과 최종을 돌려 점검 도구에 넣어 보고 빈틈 두
곳을 찾았다.

1. **시점 제외가 보이지 않았다.** 입력의 1.25%(5/400)가 시점 불량으로 제외됐는데 점검 표 어디에도 없었다. 이제 대표 실행에
   기준일과 제외 행 수·비율이 표시되고, 비율이 2.5% 이상(평가기 상한 5%의 절반)이면 경고한다. 필드가 없거나 형식이 다른 이전
   보고서는 조용히 무시한다.
2. **최종이 승인한 개발 보고서를 실제 파일과 대조하지 않았다.** 최종 보고서는 승인한 개발 보고서의 SHA-256, 기준일, 분할 경계,
   설정, 스냅샷, 검증 지표를 기록하는데 점검기는 그 값을 쓰지 않았다. 개발 파일을 고치거나 다른 실행의 파일로 바꿔도 알 수 없었다.
   이제 함께 입력된 개발 보고서(시도 번호로 찾음)와 대조해 다르면 "불일치"로 표시하고 종료 코드 3을 낸다(실제로 개발 파일의
   지표 하나를 바꾸면 해시와 검증 지표 두 가지가 잡힌다). 승인된 개발 보고서가 입력에 없으면 경고만 한다. 해시는 원본, LF, CRLF
   변형을 모두 허용한다 — Windows 에서 CLI 가 CRLF 로 쓰고 git 이 LF 로 바꿔 저장하면 같은 내용도 해시가 달라지기 때문이다.

**검증**: `tests/test_stage1_cross_check.py` 22건(손으로 만든 쌍 규칙, 줄바꿈 변형, 시점 표시, 실제 CLI 보고서 2건). 교차 대조를
끄면 8건, 줄바꿈 허용을 끄면 3건이 실패함을 확인했다.

**한계**: 해시 대조는 입력된 개발 보고서가 **저널의 원본과 같은 바이트**라는 가정이다. 편집·재저장하지 말고 그대로 커밋해야 한다(가이드와
지침서에 명시). 저널의 `attempt-N.report.json` 자체는 점검기가 읽지 않는다. 실제 PC 결과로는 아직 돌려 보지 못했다.

---

## 35. `test_phase13_korea_model_trainer.py` 간헐 실패의 원인: gRPC 와 loky 의 fork 충돌 (2026-12-22, 조사 완료 · 수정 미적용)

두 번 간헐 실패했다(12월 15일 CI 역순 갈래 `test_feature_columns_preserved`, 12월 22일 로컬 `test_run_all_pipeline`). 둘 다 전체 스위트 안에서만
났고 그 파일 단독 실행(2회, 18/18)과 전체 스위트 4회 반복(803/803 x 4)은 통과해 재현되지 않았다. 처음 세운 가설(OpenMP 런타임 여러 벌, 중첩
병렬 과다)은 **근거가 없어 폐기**했다 — 프로세스·메모리 한도는 여유가 있었고 CI 로그에 OpenMP·메모리 메시지가 없었다.

**결정적 단서**: 12월 15일 CI 실패 로그의 `Captured stderr call` 에 gRPC 이벤트 엔진 오류 한 줄뿐이었다
(`ev_epoll1_linux.cc: (event_engine) Epoll1Poller ... encountered epoll_wait error: Bad file descriptor`). gRPC 는 `pymilvus`(Milvus Lite)가
쓰며, 앞선 RAG 테스트가 같은 pytest 프로세스에 gRPC 를 띄워 둔다.

**재현**(합성 데이터, 같은 프로세스에서 작업 프로세스를 매번 새로 띄우며 `StackingRegressor(n_jobs=-1)` 적합 반복):
| 조건 | 결과 |
|---|---|
| gRPC 없음 | 25회 중 중단 0 |
| gRPC 가 떠 있음(기본값) | 40회 중 8회 중단(치명 오류 덤프 8, `epoll_wait` 오류 8), 별도 25회 시행에서는 2회가 `TerminatedWorkerError` 로 노출 |
| gRPC 가 떠 있음 + `GRPC_ENABLE_FORK_SUPPORT=0` 또는 `false` | 각 40회 중 중단 0 |
| 같은 설정을 코드에서 **pymilvus 임포트 전에** 지정 | 40회 중 중단 0 |
| 같은 설정을 코드에서 **pymilvus 임포트 후에** 지정 | 40회 중 6회 중단 — 효과 없음 |

**메커니즘**: loky 의 `fork_exec`(`joblib/externals/loky/backend/fork_exec.py`)는 `os.fork()` 직후 자식에서 `close_fds(keep_fds)` 로 모든
파일 디스크립터를 닫고 `execve` 한다. 부모에 gRPC 가 있으면 gRPC 의 fork 후 처리가 자식에서 폴러 스레드를 되살리는데, 그 `epoll` 디스크립터를
`close_fds` 가 닫아 버려 `execve` 가 끝나기 전에 폴러가 `EBADF` 로 `abort` 하는 경쟁이 생긴다. 크래시 덤프의 스택이 `fork_exec` 안에서
멈춘 것이 이를 뒷받침한다. 경쟁이라 간헐적이고, 중단된 자식이 항상 `TerminatedWorkerError` 로 올라오는 것은 아니다(8회 중단에 노출 0건도 있었다).

**영향 범위**: 앱·백엔드 코드에는 `joblib`/`n_jobs` 가 없고 `pymilvus` 는 `app/avm/rag_pipeline.py` 한 곳에서만 임포트한다. 학습 스크립트는 `rag_pipeline`
을 임포트하지 않는다. 따라서 **운영 경로에서 충돌할 곳은 확인되지 않았고, RAG 테스트와 학습기 테스트가 한 pytest 프로세스에서 만나는 테스트
환경 한정 문제**다.

**수정(적용)**: `tests/conftest.py` 맨 위, 어떤 임포트보다 먼저 `os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")` 한 줄. 설정이 임포트 뒤면 소용없으므로 위치가 결정적이다. `setdefault` 라 개발자가 직접 지정한 값은 덮지 않는다. 운영 코드는 바꾸지 않았다.

**회귀 테스트**: `tests/test_grpc_fork_safety.py` — gRPC(Milvus Lite)를 새로 띄운 하위 프로세스에서 loky 작업 프로세스를 60회 반복 생성해 `epoll_wait` 오류나 치명 오류 없이 끝나는지 본다(약 13초). 위험을 켜면(`GRPC_ENABLE_FORK_SUPPORT=1`) 4/4회, `conftest.py` 줄을 지우면 3/3회 실패하고, 수정 상태에서는 4/4회 통과함을 확인했다. 가벼운 작업으로도 몇 초 안에 재현되므로 학습기 전체를 돌릴 필요가 없다.

**한계**: 재현은 합성 프로브로 했다 — 실패한 CI 실행 자체를 되살린 것은 아니다. 12월 22일 로컬 실패는 로그를 남기지 못해 같은 원인이라고 확인할 수
없다(같은 파일의 같은 종류 간헐 실패라는 정황뿐이다). 이 환경에서 단독 시행의 중단율(8/40)은 실제 스위트의 실패율(약 35회 중 2회)보다 훨씬 높다 —
프로브가 매 회 작업 프로세스를 새로 띄우기 때문이다.

---

## 36. 한국 전국 모델 MAPE 79% 의 원인과 배포 판정 (2026-12-23, 수정됨)

**원인**: 학습기는 숫자 컬럼만 특성으로 쓰는데 `region` 은 문자열이었고 위도·경도는 지역과 무관한 난수라, 전국 모델은 지역을 알 수
없었다. 합성 가격은 지역별 중앙값이 2억~17억원이다. 같은 데이터·모델에 지역 원-핫만 더하면 MAPE 79.52%→8.66%, R² 0.406→0.972.
가격에 ±10% 난수가 있어 8% 안팎이 사실상 하한이다. **합성 데이터 기준이며 실거래 성능이 아니다.**

**수정**: 생성기가 `region_*` 원-핫 컬럼을 저장한다(뒤의 스크립트도 숫자 컬럼을 그대로 읽어 일치한다).

**배포 판정**: 비엄격 모드에서는 어떤 값도 실패가 아니어서 MAPE 79% 도 `deployment_approved: true` 였고 종료 코드도 0 이었다.
이제 경고는 여유폭(MAPE 목표의 1.3배, R² 최소의 0.9배) 안일 때만이고, 벗어나거나 모델이 0개면 승인하지 않으며 종료 코드 1이다.

**남은 것**: R² 최소값 0.50 은 `CLAUDE.md` 의 0.84 보다 낮다(정책 결정이라 유지). 상수 특성 14개(`is_gangnam` 은 지역 값에
`Gangnam` 이 없어 항상 0)는 정리하지 않았다.
