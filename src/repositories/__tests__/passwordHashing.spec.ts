import { describe, it, expect } from 'vitest';
import { comparePassword, hashPassword } from '../passwordHashing';

describe('passwordHashing (worker_threads 풀)', () => {
  it('해시한 비밀번호를 compare로 검증할 수 있다', async () => {
    const hash = await hashPassword('correct horse battery staple', 10);
    expect(hash).not.toBe('correct horse battery staple');
    await expect(comparePassword('correct horse battery staple', hash)).resolves.toBe(true);
  });

  it('틀린 비밀번호는 false를 반환한다', async () => {
    const hash = await hashPassword('right-password', 10);
    await expect(comparePassword('wrong-password', hash)).resolves.toBe(false);
  });

  it('여러 해싱 요청을 동시에 보내도 각자 올바른 결과를 받는다', async () => {
    const passwords = ['alpha-pw', 'bravo-pw', 'charlie-pw', 'delta-pw', 'echo-pw', 'foxtrot-pw'];
    const hashes = await Promise.all(passwords.map((pw) => hashPassword(pw, 10)));

    // 섞인 순서로 비교해도 각자 자기 비밀번호에만 맞아야 한다(워커 간 결과
    // 뒤바뀜이 없는지 확인 — 풀이 요청을 여러 워커에 분산하기 때문에
    // id로 올바르게 매칭되는지가 핵심이다).
    const results = await Promise.all(
      passwords.map((pw, i) => comparePassword(pw, hashes[i]))
    );
    expect(results).toEqual(passwords.map(() => true));

    const crossChecks = await Promise.all(
      passwords.map((pw, i) => comparePassword(pw, hashes[(i + 1) % hashes.length]))
    );
    expect(crossChecks).toEqual(passwords.map(() => false));
  });
});
