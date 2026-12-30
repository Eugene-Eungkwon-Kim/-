import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// UTC 보다 앞선 시간대의 서버에서 '오늘' 날짜가 미래로 거부되던 결함.
// 워커 스레드 안에서는 TZ 를 바꿔도 적용되지 않아 별도 프로세스에서 확인한다.
const SCRIPT = `
import { validateLoanPayment, validateTransaction } from '${path.resolve('src/validation/requestValidation.ts')}';
const userId = '3f2504e0-4f89-41d3-9a0c-0305e82c3301';
const local = (offset: number) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return new Intl.DateTimeFormat('en-CA').format(d);
};
const accepted = (run: () => void) => {
  try { run(); return true; } catch { return false; }
};
const check = (date: string) => [
  accepted(() => validateTransaction({ userId, transactionType: 'deposit', amount: 1, occurredAt: date })),
  accepted(() => validateLoanPayment({ principal: 1, interest: 0, paymentDate: date })),
];
console.log(JSON.stringify({ today: check(local(0)), tomorrow: check(local(1)) }));
`;

describe('서버의 오늘 날짜', () => {
  it.each(['Pacific/Kiritimati', 'Asia/Seoul', 'UTC', 'Pacific/Pago_Pago'])(
    '%s: 오늘은 받고 내일은 거부한다',
    (zone) => {
      // vite-node 는 프로젝트 안의 파일이라야 상대 임포트를 풀어 준다
      fs.mkdirSync('test-results', { recursive: true });
      const dir = fs.mkdtempSync(path.resolve('test-results/tz-'));
      const file = path.join(dir, 'check.ts');
      fs.writeFileSync(file, SCRIPT);

      const out = execFileSync('node_modules/.bin/vite-node', [file], {
        env: { ...process.env, TZ: zone },
        encoding: 'utf-8',
      });

      fs.rmSync(dir, { recursive: true, force: true });
      expect(JSON.parse(out)).toEqual({ today: [true, true], tomorrow: [false, false] });
    },
    30000,
  );
});
