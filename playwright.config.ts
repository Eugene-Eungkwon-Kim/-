import { defineConfig } from '@playwright/test';

// 접근성 테스트는 로그인 전 첫 화면만 보므로 API 서버와 DB 없이 화면 서버만 띄운다
export default defineConfig({
  testDir: './e2e',
  forbidOnly: Boolean(process.env.CI),
  use: { baseURL: 'http://localhost:5173' },
  webServer: {
    command: 'npx vite --port 5173 --strictPort',
    url: 'http://localhost:5173',
    reuseExistingServer: !process.env.CI,
  },
});
