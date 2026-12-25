import { defineConfig } from '@playwright/test';

// 기본은 화면 서버만 띄운다. E2E_API=1 이면 API 서버도 띄워 로그인 뒤 화면까지 검사한다
// (PostgreSQL·Redis 필요, 먼저 npm run db:migrate).
const web = {
  command: 'npx vite --port 5173 --strictPort',
  url: 'http://localhost:5173',
  reuseExistingServer: !process.env.CI,
};
const api = {
  command: 'npm run server',
  port: 3001,
  reuseExistingServer: !process.env.CI,
};

export default defineConfig({
  testDir: './e2e',
  forbidOnly: Boolean(process.env.CI),
  use: { baseURL: 'http://localhost:5173' },
  webServer: process.env.E2E_API ? [api, web] : web,
});
