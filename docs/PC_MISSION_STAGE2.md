# 미션 브리프 — 전국 연구 (PC 세션용, 보류)

> **보류.** 평가를 실행하지 않는다. 강남 2~4단계와의 관계와 다시 열 조건은 `docs/STUDY_MAP.md`.
> `--dry-run`(아무것도 쓰지 않음)은 해제 컬럼 확인용으로 실행해도 된다.

1단계는 합격선 미달로 마감했다(`docs/stage1/CLOSURE.md`; 최고 R² 0.793, MAPE 25.9%).
2단계의 첫 연구는 **입지 특성(시군구·법정동 코드)을 더하고 해제 거래를 뺀 새 고정본**으로 한다.
합격선(R² > 0.84, MAPE < 10.5%)과 감사 규칙은 바꾸지 않는다.

## 0. 규칙
- `docs/PC_MISSION_STAGE1.md` 의 §2(절대 규칙), §6(멈춤 조건), S7(판단 규칙), S8(반복 한도)을 그대로 따른다.
- **1단계의 저널·장부·보고서는 지우거나 고치지 않는다.** 1단계 개발 평가는 더 하지 않는다(합산 3/3 마감).
- 2단계는 새 연구이므로 개발 평가 횟수를 새로 센다(개발 최대 3 + 최종 1).
- 새 저널: `%USERPROFILE%\avm_work\stage2-study1`. 장부는 1단계와 같은 `%USERPROFILE%\avm_custody\stage1-ledger.jsonl`.
- 최종 홀드아웃은 검토자의 명시적 승인 없이 실행하지 않는다.

## 1. 준비
```powershell
git fetch origin
git checkout claude/mobile-file-organization-AuPIl
git pull
git checkout -b claude/stage2-study-<YYYYMMDD>
```
pull 전에 1단계 평가가 실행 중이 아닌지 확인한다.

## 2. 고정본 만들기 (원본은 읽기 전용)
원본은 1단계 전국 연구와 같은 `snapshots_20261222\platform.db` 의 `tx_apt_bulk`.
```powershell
python avm_project\scripts\build_stage2_snapshot.py --data-root <데이터 루트> --db <데이터 루트>\snapshots_20261222\platform.db --table tx_apt_bulk --dry-run
```
출력의 **해제 컬럼 이름**과 `cancelled` 건수를 확인한다. 다음 중 하나면 멈추고 출력 그대로 보고한다.
- 해제 컬럼을 찾지 못함, 10% 초과, PNU 형식 오류 5% 초과
- `cancelled` 가 0 인데 원본에 취소일 컬럼이 있다고 1단계 보고서가 적었다(값의 뜻을 확인해야 한다)

문제가 없으면 `--dry-run` 을 빼고 다시 실행한다. 마지막에 manifest 경로가 나온다.

## 3. 개발 평가
별도 PowerShell 창에서 실행한다. 절전을 끄고 창을 닫지 않는다.
```powershell
python avm_project\scripts\real_data_eval.py --data-root <데이터 루트> --manifest <위 manifest> `
  --table apt_trades --target price --time-col trade_date --key-cols complex_id `
  --features area floor build_year sgg_code bjd_code --phase development `
  --study-dir $env:USERPROFILE\avm_work\stage2-study1 --ledger $env:USERPROFILE\avm_custody\stage1-ledger.jsonl `
  --out $env:USERPROFILE\avm_work\stage2_run1.json 2>&1 | Tee-Object -FilePath $env:USERPROFILE\avm_work\stage2_run1.log
```
- 1단계에서 2회차는 약 9시간이 걸렸다. 특성이 하나 늘어 **더 걸릴 수 있다.**
  시간이 문제면 **첫 실행 전에** 고정본을 `--sido 11 41` 처럼 지역을 좁혀 만들지 검토자가 정한다(첫 평가 뒤에는 바꿀 수 없다).
- 임계값 재지정은 S7 규칙대로만 한다. `split_gap`·`correlation` 은 올리지 않는다.
- 로그에 `fits failed` 또는 `FitFailedWarning` 이 있는지 확인해 보고서에 건수를 적는다.

## 4. 보고
`docs/stage2/STAGE2_REPORT.md` 와 `stage2_run*.json`, `summary.json`(건수만 있음), manifest 를 커밋해 푸시한다.
원본 행·고정본·로그 전체는 커밋하지 않는다. 보고서에는 1단계와의 차이(행 수, 해제 제외 건수, 특성)를 적는다.
