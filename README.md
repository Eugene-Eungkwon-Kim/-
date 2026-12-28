# 저장소 개요

이 저장소에는 서로 의존하지 않는 네 프로젝트가 함께 있습니다.

| 프로젝트 | 위치 | 설명 |
|---|---|---|
| 모바일 파일 정리 도구 | 루트 (`organize.py`, `migrate.py`, `iphone_migrate.py`, `phonesort/`) | 아래 "모바일 기기 데이터 마이그레이션 & 정리 도구" 참고 |
| MAARS 플랫폼 | `src/`, `test/`, `docs/` 등 | 부동산 금융 백엔드·프론트엔드 (Node/TypeScript) |
| AVM 프로젝트 | `avm_project/` | Loan4U 자동감정가 모델 (Python) — 상세는 [`avm_project/README.md`](./avm_project/README.md) |
| 평가서분석 | `evaluation-report-analysis/` | 조직 내부용 평가서 분석 도구 — 착수 단계, 상세는 [`evaluation-report-analysis/README.md`](./evaluation-report-analysis/README.md) |

에이전트 작업 원칙(파이썬 퍼스트, 오류 분류 규약, AVM 전용 코드 표준)은 [`CLAUDE.md`](./CLAUDE.md)를 참고하세요.

---

## 모바일 기기 데이터 마이그레이션 & 정리 도구

휴대폰(iPhone, Android)에서 내보낸 파일을 **종류별 + 날짜별**로 자동 분류하고, 파일명을 정리하며, 중복 파일을 찾아냅니다.

### 스크립트

| 스크립트 | 용도 | 대상 |
|----------|------|------|
| `organize.py` | 기본 파일 정리 | 모든 기기 (일반) |
| `migrate.py` | 모바일 마이그레이션 | Android (ADB) 또는 로컬 폴더 |
| `iphone_migrate.py` | iPhone 전용 | Live Photo / 슬로모션 / 편집본 구분 |
| `cleanup.py` | 저장공간 분석·회수 | 기본은 읽기 전용 분석, `--apply`로 중복·캐시·빈폴더 삭제 |
| `battery.py` | 배터리 효율 진단 | 읽기 전용, ADB(Android)·libimobiledevice(iPhone) |

공통 로직은 `phonesort/` 패키지에 있고, 앞의 세 스크립트는 그 위에 얹은 얇은 CLI입니다. `cleanup.py`/`battery.py`는 독립 실행되는 진단 도구입니다.

### 주요 기능

**공통**
- **종류별 분류**: 사진, 동영상, 음악, 문서, 압축파일, APK, 기타
- **날짜별 분류**: `카테고리/YYYY/MM/` 구조
- **파일명 정리**: `YYYYMMDD_HHMMSS_원본이름.확장자`. 이미 정리된 이름은 다시 붙이지 않습니다(재실행해도 안전)
- **촬영일 우선**: 사진은 EXIF, 동영상은 QuickTime/MP4 메타데이터에서 실제 촬영일을 읽고, 없을 때만 파일 수정 시각을 씁니다
- **중복 탐지**: 같은 내용의 파일을 찾아 한 벌만 남깁니다. 어느 쪽을 남기는지는 아래 "보존본 선택" 참고
- **중단/재개**: 처리 기록을 저널에 남겨, 중간에 멈춰도 다시 실행하면 이어서 진행합니다

**iPhone 전용 (`iphone_migrate.py`)**
- **HEIC/HEIF**: `pillow-heif` 설치 시 촬영일까지 읽습니다
- **Live Photo**: 같은 폴더의 `IMG_0001.HEIC` + `IMG_0001.MOV` 쌍을 감지해 **둘 다** `라이브포토/`로 보냅니다
- **슬로모션 / 타임랩스**: 파일명 패턴으로 구분
- **편집본**: `IMG_E1234` 같은 아이폰 편집본 이름 규칙을 인식해 `편집본/`으로 분리
- **보고서**: `iphone_migration_report.json`

**Android 전용 (`migrate.py`)**
- **ADB 직접 연결**: USB 디버깅으로 기기 파일 자동 추출
- **로컬 폴더 지원**: 기존 백업 폴더 정리
- **보고서**: `migration_report.json`

### 데이터 안전 규칙

이 도구는 파일을 **이동**시킵니다. 다음 두 가지를 지킵니다.

1. **중복 파일은 기본적으로 삭제하지 않습니다.** `중복/` 폴더로 옮겨두므로, 결과를 확인한 뒤 직접 지우면 됩니다. 곧바로 삭제하려면 `--delete-duplicates`를 붙이세요.
2. **보존본이 목적지에 안전하게 도착한 뒤에만** 사본을 정리합니다. 보존본 이동이 실패하면 사본은 손대지 않습니다.

그 외에도:
- 목적지에 같은 이름의 **다른** 파일이 있으면 덮어쓰지 않고 `_1`, `_2`를 붙입니다
- 목적지에 같은 내용이 이미 있으면 다시 옮기지 않습니다
- 이미 정리된 결과물 폴더는 다시 훑지 않습니다 (`organize.py ~/phone ~/phone/정리결과`처럼 대상이 원본 안에 있어도 안전)

### 설치

- Python 3.10 이상
- macOS, Linux, Windows

```bash
# 선택 사항 — 촬영일을 정확히 읽으려면 권장
pip install Pillow pillow-heif
```

설치하지 않아도 동작하며, 이 경우 파일 수정 시각으로 분류합니다. 실행 시 어떤 의존성이 빠졌는지 알려줍니다.

> **HEIC를 쓴다면 `pillow-heif`를 꼭 설치하세요.** Pillow 단독으로는 HEIC를 열 수 없어 촬영일을 읽지 못하고, 아이폰에서 내보낸 파일의 수정 시각은 대개 촬영일이 아니라 내보낸 날짜입니다.

### 사용법

**1️⃣ iPhone**
```bash
# 1. iPhone을 USB로 연결하고 사진 앱에서 내보내기 (또는 Finder에서 DCIM 복사)

# 2. 미리보기 — 파일을 건드리지 않고 결과만 보여줍니다
python iphone_migrate.py ~/Desktop/iPhone_내보내기 ~/Desktop/정리결과 --dry-run

# 3. 실제 실행
python iphone_migrate.py ~/Desktop/iPhone_내보내기 ~/Desktop/정리결과
```

**2️⃣ Android (ADB)**
```bash
# 1. Android SDK Platform Tools 설치
# 2. 기기 연결 → 개발자 옵션 → USB 디버깅 허용

python migrate.py --android ./마이그레이션결과
```

**3️⃣ 로컬 폴더 정리**
```bash
python organize.py /path/to/phone_files ./정리결과
python organize.py /path/to/phone_files ./정리결과 --dry-run
```

### 옵션

모든 스크립트가 공통으로 받습니다.

| 옵션 | 설명 |
|------|------|
| `--dry-run` | 미리보기. 파일을 하나도 바꾸지 않습니다 |
| `--delete-duplicates` | 중복 파일을 격리하지 않고 삭제합니다 |
| `--verify` | 이동 후 내용 해시까지 다시 확인합니다 (느림) |
| `--no-resume` | 저널을 무시하고 처음부터 다시 처리합니다 |
| `--workers N` | 해싱 병렬 스레드 수 (기본: 자동) |
| `--prune-empty-dirs` | 정리 후 원본에 남은 빈 폴더를 지웁니다 |

`migrate.py` 전용:

| 옵션 | 설명 |
|------|------|
| `--android` | ADB로 기기에서 직접 가져오기 |
| `--source 폴더` | 정리할 로컬 폴더 |

### 결과 구조

```
정리결과/
├── 사진/
│   ├── 2024/01/
│   │   ├── 20240115_143022_IMG_1234.heic
│   │   └── 20240120_090500_photo.jpg
│   └── 2025/03/
├── 동영상/
├── 라이브포토/         (iPhone: HEIC + MOV 쌍이 함께)
├── 슬로모션/
├── 타임랩스/
├── 편집본/             (iPhone: IMG_Exxxx)
├── 음악/
├── 문서/
├── 압축파일/
├── APK/
├── 기타/
├── 중복/               (내용이 같아 격리된 사본)
├── .phonesort_journal.jsonl   (처리 기록 — 재개에 사용)
└── iphone_migration_report.json
```

### 보존본 선택

중복 묶음에서 **어느 파일을 남기는지**는 다음 순서로 정합니다. 어느 한 벌이
남느냐가 카메라 원본을 잃느냐를 가르므로, 삭제 옵션을 쓰기 전에 확인하세요.

1. **카메라 폴더를 앞으로** — 상위 폴더 이름이 `DCIM`, `camera`,
   `camera roll`, `raw`, `100APPLE` 같은 `숫자 3자리+APPLE` 인 경우.
   폴더 이름 전체가 일치해야 합니다(`drawings` 는 `raw` 가 아닙니다)
2. **사본처럼 보이는 이름을 뒤로** — `(1)`, `_copy`, `-copy`, `copy`, `사본`,
   `복사본`, `_dup`. 끝자리 숫자(`IMG_0001`, `photo_2`)는 사본으로 보지 않습니다
3. **오래된 파일을 원본으로** — 수정 시각 기준
4. 그래도 같으면 경로 깊이, 마지막으로 경로 문자열

경로 알파벳순으로만 고르면 `Backup/IMG_0001 (1).jpg` 가
`DCIM/100APPLE/IMG_0001.jpg` 보다 앞서서 **원본이 지워집니다.** 실제로 있던
버그이며, `tests/test_safety.py` 가 이 동작을 고정해 두었습니다.

`organize.py` 계열과 `cleanup.py` 가 같은 정책(`phonesort.hashing.keep_priority`)을
씁니다.

### 성능

중복 판정은 3단계로 좁혀 실제로 읽는 양을 줄입니다.

1. 파일 **크기**로 그룹핑 — 크기가 유일한 파일은 아예 해싱하지 않습니다
2. 같은 크기끼리만 앞/뒤 64KB **부분 해시**
3. 부분 해시까지 같은 것만 **전체 해시**

해싱은 스레드 풀로 병렬 처리하며, 알고리즘은 blake2b입니다. 대부분의 백업에서 전체 파일을 읽는 경우는 극히 일부로 줄어듭니다.

### 테스트

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -q
```

파일을 삭제·이동하는 도구이므로 안전 동작은 테스트로 고정해 두었습니다.
`tests/test_safety.py`가 깨지면 데이터 손실 가능성이 있다고 보면 됩니다.

### 주의사항

1. **백업 필수**: 원본 파일은 **이동**됩니다. 미리 백업하세요.
2. **미리보기 먼저**: `--dry-run`으로 결과를 확인한 뒤 실행하세요.
3. **저장 공간**: 같은 디스크 안에서의 이동은 공간을 거의 쓰지 않지만, 다른 디스크로 옮길 때는 원본만큼의 여유가 필요합니다.
4. **`중복/` 폴더 확인**: 삭제하기 전에 내용을 한 번 훑어보세요.
5. **원본 경로를 실행 중간에 바꾸지 마세요**: 재개 저널은 원본 파일의 절대경로로 처리 여부를 기록합니다. 폴더를 옮기거나 다른 표기(심볼릭 링크 등)로 다시 실행하면 이미 처리된 파일을 다시 처리하려 시도할 수 있습니다.

### 수정 이력

재현으로 확인한 결함과 그 조치는 [`CHANGELOG.md`](./CHANGELOG.md)에 날짜순으로
정리돼 있습니다. 파일을 이동·삭제하는 도구이므로, 과거에 어떤 문제가 있었고
무엇이 고쳐졌는지 확인한 뒤 쓰시기를 권합니다.

---

## MAARS 플랫폼

`src/` 아래에 MAARS(부동산 금융) 백엔드·프론트엔드가 통째로 들어 있습니다. 위 파이썬 도구, 아래 AVM 프로젝트와 서로 의존하지 않는 별개 프로젝트입니다.

**요구사항:** Node 18 또는 20, `maars_test`라는 이름의 PostgreSQL 데이터베이스, Redis (테스트·알림 기능에 필요). 접속 정보 기본값은 `localhost:5432`·사용자 `postgres`·비밀번호 없음이며, 다르면 `PG_HOST`/`PG_PORT`/`PG_USER`/`PG_PASSWORD`로 재정의한다. 전체 환경변수 목록은 `.github/workflows/test.yml` 참고.

```bash
createdb maars_test   # 최초 1회
npm ci

# 테스트
REDIS_URL=redis://localhost:6379 npm run test:ci

# 타입 체크
npm run type-check

# API 서버 + 프론트엔드 동시 실행
npm run dev:all
```

무엇이 있는지 한눈에 보려면:

- `src/server/app.ts` — Fastify 라우트 전체와 인증·권한 방식
- `src/notifications/` — 실시간 알림(SSE) 파이프라인: 판정 → 저장 → 팬아웃 → 스트림
- `docs/` — 마이그레이션·성능·캐싱 설계 문서
- `PERFORMANCE.md` — 성능 기준선과 목표치

`src/db/migrations/`의 마이그레이션은 SQLite/PostgreSQL 양쪽에서 그대로 유효한 SQL 부분집합으로 쓰고, `src/db/migrationRunner.ts`의 변환기가 타임스탬프 기본값과 부동소수 타입만 치환한다 — 새 마이그레이션을 추가할 때 참고할 것.

---

## AVM 프로젝트

Loan4U 자동감정가 모델(AVM) 개발 프로젝트입니다. 파이프라인·API·테스트는 동작하지만, **아직 실거래 데이터로 검증되지 않았습니다.**

자세한 현재 상태, 남은 작업, 알려진 한계는 [`avm_project/README.md`](./avm_project/README.md)와 `avm_project/docs/LIMITATIONS.md`를 참고하세요. 이 프로젝트에서 작업하는 에이전트는 `CLAUDE.md`의 "AVM 프로젝트 전용" 절과 `avm_project/README.md`의 "Claude 에이전트 주목" 절을 먼저 읽어야 합니다.

---

## 문의

버그 또는 기능 요청: GitHub Issues

MIT License (모바일 파일 정리 도구 기준 — MAARS·AVM은 각 프로젝트 문서 참고)
