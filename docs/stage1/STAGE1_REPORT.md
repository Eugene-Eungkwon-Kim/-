# 1단계 실데이터 기준선 보고 (2026-12-23)

## 판정
BLOCKED(cloud session cannot reach the PC; real data was never read or evaluated)

이 보고서는 클라우드 세션이 PC 접근을 시도하다 막힌 기록이다. 데이터 인벤토리, 매핑, 평가를 하나도
실행하지 않았으므로 성능 수치와 누수 판정은 없다. 이 브랜치를 1단계 결과로 해석하지 않는다.
PC 세션이 올리는 `claude/stage1-realdata-<날짜>` 결과가 1단계 결과다.

## 데이터
- 데이터 루트, 테이블, 행 수, 기간: 확인하지 못함 (미접근)
- 읽기 전용 경로 확인 결과 (Desktop Commander `list_directory`)

| 경로 | 결과 |
|---|---|
| `E:\DATA_ACTIVE\loan4u_avm_data` | `[NOT_FOUND] path does not exist` |
| `F:\loan4u_avm_data` | `[NOT_FOUND] path does not exist` |
| `loan4u_working_db\db` | 상위 루트를 찾지 못해 확인 불가 |

- **원인:** Desktop Commander는 PC가 아니라 이 클라우드 컨테이너에서 실행 중이다. 같은 호스트명(`vm`),
  같은 커널(`Linux 6.18.44-fc-v4990`), 같은 저장소 경로(`/home/user/-`)로 확인했다. 설정의
  `systemInfo.platform`은 `linux`, `allowedDirectories`는 빈 목록이다. 그래서 `E:\`, `F:\` 같은
  Windows 드라이브 경로는 이 환경에 존재할 수 없고, 위 NOT_FOUND는 "PC에 폴더가 없다"는 뜻이 아니다.
- PC의 실행 프로세스, 작업 로그, 평가 저널과 실행 이력은 같은 이유로 확인하지 못했다. 중복 실행은
  하지 않았다.
- Remote Control 목록 (`list_computer_folders`, 2026-12-23): 컴퓨터 `EugeneKim`의 폴더 `00_admin`,
  `NPL전례`, `AI_Workspace` 세 개가 모두 `cannot_be_used`, 사유 `not_available`이다. 사용 가능한
  폴더(`folders`)는 비어 있다. 도구가 알려 준 일반 원인: PC의 Claude 앱이 Windows에서 해당 폴더를
  제공하는 버전보다 낮거나, 클라우드 세션의 명령 실행이 PC에서 허용되지 않았거나, 폴더가 홈 아래 숨김
  디렉터리에 있다. 이 중 실제 원인이 무엇인지는 클라우드에서 확인할 수 없다.

## 매핑
미수행. target, time_col, key_cols, features 모두 정해지지 않았다.

## 실행 이력 (최대 4회, 전부)
| 실행 | 변경점 | 종료코드 | 감사 플래그 | 임계값 재지정 | CLEAN/PROVISIONAL |
|---|---|---|---|---|---|
| 없음 | 평가를 한 번도 실행하지 않음 (개발 시도 소진 0/3, 최종 미청구) | - | - | - | - |

## 승인된 최종 실행의 모델별 지표 (최종 미개봉이면 테스트 칸은 미평가)
최종 홀드아웃은 열지 않았다. 모든 칸이 미평가다.

## 누수 감사 해석
수행하지 않음.

## 한계와 주의
- 원본 데이터를 읽지도 쓰지도 않았다. 외부 업로드도 없다. 이 문서에는 개별 거래 정보가 없다.
- 이 결과로 R² 0.84, MAPE 0.105 합격선에 대해 말할 수 있는 것은 없다.

## 2단계 제안
2단계는 실데이터 결과가 나온 뒤에 정한다. 지금 필요한 것은 아래 중 하나다.
1. PC의 Claude 세션이 `docs/PC_MISSION_STAGE1.md`대로 실행하고 `claude/stage1-realdata-<날짜>`를 올린다.
2. 클라우드 세션이 PC를 쓰려면 PC에서 Claude 데스크톱 앱을 업데이트하고 설정 → Claude Code →
   Remote Control에서 클라우드 세션의 명령 실행을 허용한 뒤, `list_computer_folders`의 `folders`에
   데이터 폴더가 나타나는지 확인한다.
