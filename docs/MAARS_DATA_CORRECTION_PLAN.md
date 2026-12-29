# MAARS 기존 데이터 점검·정정 계획

상태: **계획만 있음. 운영 데이터에는 실행하지 않았다.** 아래 SQL 은 합성 오류 데이터를 넣은 격리
PostgreSQL 에서만 확인했다. 실행 여부·시점·표시한 정책 항목은 운영 책임자가 정한다.

## 1. 영향 범위

| 옛 결함 | 남을 수 있는 잘못된 값 | 판별 | 정정 |
|---|---|---|---|
| 동시 상환 | `loans.current_balance`, `total_paid` | 확정 (§3 A) | 상환 기록에서 재계산 |
| `failed`·`pending` 상환 반영 | 잔액, 누계, 상태 `closed` | 확정 (§3 A) | 금액은 재계산, 상태는 수동 |
| 문자열 상환 금액 | `total_paid`, `total_interest_paid` | 확정 (§3 A) | 상환 기록에서 재계산 |
| 문자열 `termMonths` | `maturity_date` | 확정 (§3 B) | 시작일 + 기간 |
| 연체 판정 경합 | 완납·상환한 대출의 `delinquent` | 후보만 (§3 C) | 수동 (정책) |
| 위험 평가의 월 잉여금 | `financial_snapshots.monthly_surplus` | 후보만 (§3 D) | 분석 재실행 |
| 실제 0 을 임의 값으로 대체 | 스냅샷의 비율·점수 | 후보만 (§3 D) | 분석 재실행 |
| 리프레시 토큰 동시 재사용 | 한 로그인에서 살아 있는 토큰 여러 개 | 판별 불가 | 전체 폐기 여부는 정책 |
| 쓰기 중 백업 | 복원되지 않는 백업 파일 | 복원해 봐야 안다 | 새 백업 생성 |

날짜 거부(시간대)와 화면의 이전 사용자 거래 표시는 저장된 값을 바꾸지 않았다.

## 2. 순서

1. 수정 코드를 먼저 반영한다. 그전에 정정하면 같은 오류가 다시 생긴다.
2. 쓰기를 멈추고 전체 백업을 만든 뒤 **별도 DB 에 복원되는지 확인**한다.
3. 복원한 사본에서 §3 → §4 → §5 를 먼저 해 본다.
4. 운영 반영은 결과 건수를 검토자가 확인한 뒤에 한다.

## 3. 판별 (읽기 전용)

### A. 상환 기록과 맞지 않는 대출

```sql
-- detect-loans
WITH paid AS (
  SELECT loan_id,
         SUM(principal) AS principal,
         SUM(principal + interest + fees) AS total,
         SUM(interest) AS interest
  FROM loan_payments WHERE status = 'completed' GROUP BY loan_id
)
SELECT l.id, l.status, l.original_amount, l.current_balance,
       l.original_amount - COALESCE(p.principal, 0) AS expected_balance,
       l.total_paid, COALESCE(p.total, 0) AS expected_total_paid,
       l.total_interest_paid, COALESCE(p.interest, 0) AS expected_interest
FROM loans l LEFT JOIN paid p ON p.loan_id = l.id
WHERE l.current_balance <> l.original_amount - COALESCE(p.principal, 0)
   OR l.total_paid <> COALESCE(p.total, 0)
   OR l.total_interest_paid <> COALESCE(p.interest, 0)
ORDER BY l.id;
```

전제: 대출은 `current_balance = original_amount` 로 만들어지고, 잔액은 상환으로만 바뀐다. 다른 경로로
이관·수기 입력한 대출이 있으면 먼저 제외한다.

`expected_balance < 0` 은 동시 상환이 원금을 넘긴 경우다. 자동 정정하지 않고 환급 등을 따로 검토한다.

### B. 만기일이 기간과 맞지 않는 대출

```sql
-- detect-maturity
SELECT id, start_date, term_months, maturity_date,
       (start_date::date + make_interval(months => term_months))::date::text AS expected_maturity
FROM loans
WHERE ABS(maturity_date::date - (start_date::date + make_interval(months => term_months))::date) > 3
ORDER BY id;
```

3일 여유는 월말 계산 차이 때문이다.

### C. 잘못 연체로 표시됐을 수 있는 대출 (후보)

```sql
-- detect-delinquent
SELECT l.id, l.current_balance, l.next_payment_date, h.action_date AS marked_at
FROM loans l
LEFT JOIN LATERAL (
  SELECT action_date FROM loan_history
  WHERE loan_id = l.id AND action = 'STATUS_CHANGE'
  ORDER BY action_date DESC LIMIT 1
) h ON TRUE
WHERE l.status = 'delinquent'
  AND (l.current_balance = 0 OR l.next_payment_date >= LEFT(h.action_date, 10))
ORDER BY l.id;
```

연체 대출을 정상으로 되돌리는 규칙이 아직 없다(정책 미정). 목록을 검토자가 한 건씩 판단한다.
정상 상환 뒤에도 `delinquent` 로 남은 대출이 섞일 수 있다.

### D. 스냅샷 후보

```sql
-- detect-snapshots
SELECT s.user_id, s.snapshot_date, s.monthly_surplus, u.income, u.expenses, u.debt,
       s.debt_to_income_ratio
FROM financial_snapshots s JOIN users u ON u.id = s.user_id
WHERE (s.monthly_surplus = u.income AND (COALESCE(u.expenses, 0) > 0 OR COALESCE(u.debt, 0) > 0))
   OR (u.debt = 0 AND s.debt_to_income_ratio > 0)
ORDER BY s.user_id, s.snapshot_date;
```

`users` 는 현재 값이라 과거 스냅샷 시점과 다를 수 있다. 그래서 값을 덮어쓰지 않는다. 필요하면 분석을
새 날짜로 다시 실행한다. 같은 날짜로 실행하면 그 날짜의 기록이 덮인다.

## 4. 정정 (A·B 만)

하나의 트랜잭션으로 실행한다. 바꾸기 전 행을 그대로 보관한다. 테이블 이름의 날짜는 실행일로 바꾼다.

```sql
-- correct
BEGIN;

CREATE TABLE loans_before_fix_20261227 AS
SELECT l.* FROM loans l
WHERE l.id IN (
  SELECT l2.id FROM loans l2
  LEFT JOIN (
    SELECT loan_id, SUM(principal) AS principal, SUM(principal + interest + fees) AS total,
           SUM(interest) AS interest
    FROM loan_payments WHERE status = 'completed' GROUP BY loan_id
  ) p ON p.loan_id = l2.id
  WHERE l2.current_balance <> l2.original_amount - COALESCE(p.principal, 0)
     OR l2.total_paid <> COALESCE(p.total, 0)
     OR l2.total_interest_paid <> COALESCE(p.interest, 0)
     OR ABS(l2.maturity_date::date - (l2.start_date::date + make_interval(months => l2.term_months))::date) > 3
);

UPDATE loans l SET
  current_balance = l.original_amount - COALESCE(p.principal, 0),
  total_paid = COALESCE(p.total, 0),
  total_interest_paid = COALESCE(p.interest, 0),
  updated_at = CURRENT_TIMESTAMP
FROM loans_before_fix_20261227 b
LEFT JOIN (
  SELECT loan_id, SUM(principal) AS principal, SUM(principal + interest + fees) AS total,
         SUM(interest) AS interest
  FROM loan_payments WHERE status = 'completed' GROUP BY loan_id
) p ON p.loan_id = b.id
WHERE l.id = b.id AND l.original_amount >= COALESCE(p.principal, 0);

UPDATE loans SET
  maturity_date = (start_date::date + make_interval(months => term_months))::date::text,
  updated_at = CURRENT_TIMESTAMP
WHERE ABS(maturity_date::date - (start_date::date + make_interval(months => term_months))::date) > 3;

COMMIT;
```

`status`, `closed_at`, `next_payment_date` 는 자동으로 바꾸지 않는다. 잔액이 바뀐 대출 중 아래 목록은
검토자가 정한다.

```sql
-- review-status
SELECT id, status, current_balance, next_payment_date, closed_at FROM loans
WHERE (status = 'closed' AND current_balance > 0)
   OR (status <> 'closed' AND current_balance = 0)
ORDER BY id;
```

## 5. 검증과 복구

검증: `detect-loans` 결과에는 `expected_balance < 0` 인 행만 남고, `detect-maturity` 는 0건이어야 한다.

복구(정정 직후, 쓰기를 재개하기 전):

```sql
-- restore
BEGIN;
UPDATE loans l SET
  current_balance = b.current_balance, total_paid = b.total_paid,
  total_interest_paid = b.total_interest_paid, maturity_date = b.maturity_date,
  updated_at = b.updated_at
FROM loans_before_fix_20261227 b WHERE l.id = b.id;
COMMIT;
```

쓰기를 재개한 뒤에는 이 복구가 새 상환을 덮을 수 있으므로 쓰지 않는다. 보관 테이블은 검토가 끝날 때까지
지우지 않는다.

## 6. 파일정리 도구의 기존 결과

- 삭제된 사진: 저널의 `duplicate-delete` 항목에 해시가 있다. 같은 해시의 파일이 남아 있지 않으면 백업이나
  휴대폰 원본에서 복구해야 한다. 도구로는 되살릴 수 없다.
- 디스크가 찬 적이 있는 실행: 잘린 파일이 정리 폴더에 남았을 수 있다. 실패한 이동은 저널에 없으므로,
  같은 이름에 `_1` 이 붙은 쌍의 크기를 비교한다. 확인 전에는 지우지 않는다.
- UTC 로 분류된 동영상: 파일명의 시각이 현지 시각과 어긋날 수 있다(Asia/Seoul 이면 9시간). 다시 실행해도
  이름에 붙은 날짜는 바뀌지 않는다. 일괄 이름 변경은 별도 결정이 필요하다.
