import { test, expect, type Page } from '@playwright/test';
import { injectAxe } from 'axe-playwright';

// 로그인 뒤에만 그려지는 영역(프로필, 대출 목록, 거래 목록, 알림)의 접근성

test.skip(!process.env.E2E_API, 'API 서버가 필요합니다 (E2E_API=1)');

async function seriousViolations(page: Page): Promise<string[]> {
  await injectAxe(page);
  return page.evaluate(async () => {
    const results = await (window as any).axe.run({
      runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
    });
    return results.violations
      .filter((v: any) => v.impact === 'critical' || v.impact === 'serious')
      .map(
        (v: any) => `${v.id}:${v.impact} ${v.nodes.map((n: any) => n.target.join(' ')).join(', ')}`,
      );
  });
}

async function signUp(page: Page, reload = true): Promise<void> {
  if (reload) await page.goto('/');
  await page
    .getByLabel('이메일')
    .fill(`a11y-${Date.now()}-${Math.random().toString(36).slice(2)}@example.invalid`);
  await page.getByLabel('비밀번호').fill('e2e-Password-123!');
  await page.getByLabel('이름').fill('접근성');
  await page.getByRole('button', { name: '회원가입 (자동 로그인)' }).click();
  await expect(page.getByText('로그인됨')).toBeVisible();
}

test('로그인 뒤 화면에 심각한 접근성 위반이 없다 (WCAG A·AA)', async ({ page }) => {
  await signUp(page);
  await page.locator('#loan').getByRole('button', { name: '신청' }).click();
  await expect(page.locator('#portfolio li')).toHaveCount(1);
  await page.locator('#transactions').getByRole('button', { name: '기록' }).click();
  await expect(page.locator('#transactions li')).toHaveCount(1);
  await expect(page.getByRole('heading', { name: /알림/ })).toBeVisible();
  await expect(page.getByText('실시간 연결됨')).toBeVisible();

  expect(await seriousViolations(page)).toEqual([]);
});

test('로그아웃하면 다음 계정에 이전 거래가 남지 않는다', async ({ page }) => {
  await signUp(page);
  await page.locator('#transactions').getByRole('button', { name: '기록' }).click();
  await expect(page.locator('#transactions li')).toHaveCount(1);
  await page.getByRole('button', { name: '로그아웃' }).click();

  await signUp(page, false);

  await expect(page.locator('#transactions li')).toHaveCount(0);
});
