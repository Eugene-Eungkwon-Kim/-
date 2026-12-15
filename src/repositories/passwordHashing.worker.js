// bcryptjs는 순수 JS 구현이라 메인 스레드에서 async API를 써도 CPU 작업이
// libuv 워커풀로 안 넘어간다(PERFORMANCE.md 2026-12-14 참고). 이 파일을
// 별도 worker_threads 스레드에서 돌려 진짜 병렬화한다 — 동기 호출을 써도
// 여기서 블로킹되는 건 이 워커 스레드 하나뿐, 메인 스레드나 다른 워커는
// 영향받지 않는다.
//
// 순수 JS(.js, TypeScript 아님): worker_threads의 Worker는 엔트리 파일을
// 그대로 실행하므로, vite-node 트랜스폼을 거치지 않는 .ts는 쓸 수 없다.

import { parentPort } from 'node:worker_threads';
import bcrypt from 'bcryptjs';

parentPort.on('message', (msg) => {
  const { id, action, password, saltRoundsOrHash } = msg;
  try {
    let result;
    if (action === 'hash') {
      result = bcrypt.hashSync(password, saltRoundsOrHash);
    } else if (action === 'compare') {
      result = bcrypt.compareSync(password, saltRoundsOrHash);
    } else {
      throw new Error(`알 수 없는 action: ${action}`);
    }
    parentPort.postMessage({ id, result });
  } catch (error) {
    parentPort.postMessage({ id, error: error instanceof Error ? error.message : String(error) });
  }
});
