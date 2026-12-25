import { test, expect } from '@playwright/test';
import { injectAxe, checkA11y } from 'axe-playwright';

// D22, D23, D21 접근성 회귀 방지 테스트
// 주요 검증:
// - D21: viewport 확대 제한 제거 (user-scalable=no 미검출)
// - D22: 빈 버튼/aria-label 수정
// - D23: 의미론적 HTML (header, nav, button 등)

test.describe('접근성 스모크 (D21, D22, D23)', () => {
  test.beforeEach(async ({ page }) => {
    // 모든 페이지 로드 전 axe-core 주입
    await page.goto('/');
    await injectAxe(page);
  });

  test('D21: viewport 확대/축소 차단 없음', async ({ page }) => {
    const viewport = await page.locator('meta[name="viewport"]').getAttribute('content');

    // user-scalable=no, maximum-scale, minimum-scale 모두 제거되어야 함
    expect(viewport).not.toContain('user-scalable=no');
    expect(viewport).not.toContain('maximum-scale');
    expect(viewport).not.toContain('minimum-scale');

    // 모바일 환경에서 확대/축소 가능 확인
    await page.evaluate(() => {
      const viewport = document.querySelector('meta[name="viewport"]');
      if (!viewport) throw new Error('Viewport meta tag missing');
      return viewport.getAttribute('content');
    });
  });

  test('D22: 아이콘 버튼에 aria-label 존재', async ({ page }) => {
    // 검색버튼, 메뉴버튼 등 아이콘만 있는 버튼들
    const buttons = page.locator('button');
    const count = await buttons.count();

    for (let i = 0; i < count; i++) {
      const button = buttons.nth(i);
      const text = await button.textContent();
      const ariaLabel = await button.getAttribute('aria-label');
      const ariaLabelledby = await button.getAttribute('aria-labelledby');

      // 텍스트가 없으면 aria-label 또는 aria-labelledby 필수
      if (!text || text.trim() === '') {
        expect(ariaLabel || ariaLabelledby).toBeTruthy(
          `Button without text must have aria-label or aria-labelledby: ${await button.innerHTML()}`,
        );
      }
    }
  });

  test('D23: 의미론적 HTML 구조', async ({ page }) => {
    // 헤더는 <header> 태그 사용
    const header = page.locator('header, [role="banner"]');
    expect(await header.count()).toBeGreaterThan(0);

    // 네비게이션은 <nav> 또는 role="navigation"
    const nav = page.locator('nav, [role="navigation"]');
    expect(await nav.count()).toBeGreaterThan(0);

    // 메인 콘텐츠는 <main>
    const main = page.locator('main, [role="main"]');
    expect(await main.count()).toBeGreaterThan(0);

    // 클릭 가능한 요소는 <button> 또는 <a> (role="button" 아님)
    const clickables = page.locator('[onclick]');
    const count = await clickables.count();

    if (count > 0) {
      // onclick이 있으면 <button>이어야 함
      for (let i = 0; i < Math.min(count, 5); i++) {
        const element = clickables.nth(i);
        const tag = await element.evaluate((el) => el.tagName);

        expect(['BUTTON', 'A']).toContain(tag);
      }
    }
  });

  test('axe-core 자동 스캔 (전체 페이지, WCAG A·AA)', async ({ page }) => {
    const violations = await page.evaluate(async () => {
      const results = await (window as any).axe.run({
        runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
      });
      return results.violations
        .filter((v: any) => v.impact === 'critical' || v.impact === 'serious')
        .map((v: any) => `${v.id}:${v.impact}`);
    });

    // 배열을 그대로 비교해야 실패할 때 어떤 규칙인지 보인다
    expect(violations).toEqual([]);
  });

  test('페이지 내 이동 링크는 존재하는 영역을 가리킨다', async ({ page }) => {
    const links = page.locator('nav a[href^="#"]');
    const targets = await links.evaluateAll((els) => els.map((el) => el.getAttribute('href')!));

    expect(targets.length).toBeGreaterThan(0);
    for (const target of targets) {
      await expect(page.locator(target)).toHaveCount(1);
    }
  });

  test('포커스 관리 (키보드 네비게이션)', async ({ page }) => {
    // 첫 번째 포커스 가능 요소로 이동
    await page.keyboard.press('Tab');
    const firstFocused = await page.evaluate(() => document.activeElement?.tagName);

    expect(['BUTTON', 'A', 'INPUT', 'SELECT']).toContain(firstFocused);

    // Tab 연속 입력으로 모든 포커스 가능 요소 순회
    for (let i = 0; i < 10; i++) {
      await page.keyboard.press('Tab');
      const focused = await page.evaluate(() => document.activeElement?.tagName);

      if (focused === 'BODY') {
        // 마지막에 body로 돌아옴 = 정상
        break;
      }
      expect(['BUTTON', 'A', 'INPUT', 'SELECT']).toContain(focused);
    }
  });

  test('이미지 alt text 검증', async ({ page }) => {
    const images = page.locator('img');
    const count = await images.count();

    for (let i = 0; i < count; i++) {
      const img = images.nth(i);
      const alt = await img.getAttribute('alt');
      const ariaLabel = await img.getAttribute('aria-label');
      const role = await img.getAttribute('role');

      // role="presentation"이면 alt 불필요
      if (role === 'presentation') {
        continue;
      }

      // 그 외에는 alt 또는 aria-label 필수
      expect(alt !== null || ariaLabel !== null).toBeTruthy(
        `Image must have alt text or aria-label: ${await img.getAttribute('src')}`,
      );
    }
  });

  test('색상 대비 (최소 4.5:1)', async ({ page }) => {
    const result = await page.evaluate(async () => {
      const results = await (window as any).axe.run({
        runOnly: { type: 'rule', values: ['color-contrast'] },
      });
      return {
        checked: results.passes.flatMap((r: any) => r.nodes).length,
        failed: results.violations.flatMap((r: any) => r.nodes.map((n: any) => n.target.join(' '))),
      };
    });

    // 검사한 요소가 없으면 "위반 0건"은 아무것도 보장하지 않는다
    expect(result.checked).toBeGreaterThan(0);
    expect(result.failed).toEqual([]);
  });

  test('양식 필드 라벨 검증', async ({ page }) => {
    const inputs = page.locator('input[type="text"], textarea, select');
    const count = await inputs.count();

    for (let i = 0; i < count; i++) {
      const input = inputs.nth(i);
      const ariaLabel = await input.getAttribute('aria-label');
      const ariaLabelledby = await input.getAttribute('aria-labelledby');
      // labels 는 label[for] 연결과 <label> 로 감싼 경우를 모두 포함한다
      const labelCount = await input.evaluate((el) => (el as HTMLInputElement).labels?.length ?? 0);

      expect(labelCount > 0 || Boolean(ariaLabel || ariaLabelledby)).toBe(true);
    }
  });

  test('언어 속성 설정 (html lang)', async ({ page }) => {
    const lang = await page.locator('html').getAttribute('lang');
    expect(lang).toBe('ko'); // 한국어 사이트
  });
});

// 추가: 데스크톱 + 모바일 테스트
test.describe('Cross-device 접근성', () => {
  const devices = [
    { name: 'Desktop', width: 1920, height: 1080 },
    { name: 'Tablet', width: 768, height: 1024 },
    { name: 'Mobile', width: 375, height: 667 },
  ];

  devices.forEach((device) => {
    test(`${device.name} 접근성 검증`, async ({ page }) => {
      await page.setViewportSize({ width: device.width, height: device.height });
      await page.goto('/');
      await injectAxe(page);

      const results = await page.evaluate(async () => {
        return await (window as any).axe.run();
      });

      interface AxeResults {
        violations: Array<{ impact: string }>;
      }
      const axeResults = results as AxeResults;
      const violations = axeResults.violations.filter((v) => v.impact === 'critical');

      expect(violations).toHaveLength(0);
    });
  });
});
