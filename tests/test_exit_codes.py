#!/usr/bin/env python3
"""종료 코드 계약 고정 — CLAUDE.md "오류 분류와 종료 코드 규약".

자동화는 이 값으로 "사람이 봐야 하는가"를 가른다. 바뀌면 조용히 거짓 경보가
나거나(정상인데 실패로 보고) 실패가 묻힌다(실패인데 성공으로 보고). 실제로
두 증상이 모두 있었다:

  - fetch_realestate.py 는 조회가 전부 성공하고 거래가 0건인 정상 상황에서도
    exit 1 을 냈다 — 반복 실행하면 매번 거짓 경보
  - run.py 는 subprocess.run() 의 반환값을 버려서 하위 스크립트가 무엇으로
    끝나든 0 을 냈다 — 인증 오류가 성공으로 보고됨
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import fetch_realestate as fr


def run_script(script: str, *args: str, cwd: Path | None = None) -> int:
    """스크립트를 하위 프로세스로 돌려 종료 코드만 돌려준다."""
    proc = subprocess.run(
        [sys.executable, str(REPO / script), *args],
        capture_output=True, text=True, cwd=str(cwd or REPO),
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/tmp"},
    )
    return proc.returncode


class MonthRangeTests(unittest.TestCase):
    """month_range 는 순수 함수 — 인자 검증을 여기서 고정한다."""

    def test_single_month(self):
        self.assertEqual(list(fr.month_range("202401", "202401")), ["202401"])

    def test_spans_year_boundary(self):
        self.assertEqual(
            list(fr.month_range("202311", "202402")),
            ["202311", "202312", "202401", "202402"],
        )

    def test_rejects_bad_format(self):
        for bad in ("2024", "2024-01", "엉터리", "202413", "20240a"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(fr.month_range(bad, "202401"))

    def test_rejects_reversed_range(self):
        with self.assertRaises(ValueError):
            list(fr.month_range("202406", "202401"))


class FetchRealestateExitCodeTests(unittest.TestCase):
    """CLAUDE.md 규약: 일시적 0 · 인증 2 · 스키마 3."""

    def test_constants_match_convention(self):
        self.assertEqual((fr.EXIT_OK, fr.EXIT_AUTH, fr.EXIT_SCHEMA), (0, 2, 3))

    def test_missing_key_is_auth_not_generic_failure(self):
        """인증키 누락은 2 — test_api_collection.py 와 같아야 한다."""
        code = run_script("fetch_realestate.py",
                          "--lawd", "11680", "--start", "202401", "--end", "202401")
        self.assertEqual(code, fr.EXIT_AUTH)

    def test_bad_period_is_usage_error(self):
        code = run_script("fetch_realestate.py", "--key", "dummy",
                          "--lawd", "11680", "--start", "엉터리", "--end", "202401")
        self.assertEqual(code, fr.EXIT_USAGE)

    def _main_exit(self, fetch_stub) -> int:
        """fetch_month 를 갈아끼우고 main() 을 돌려 종료 코드를 잡는다."""
        argv = ["fetch_realestate.py", "--key", "dummy", "--lawd", "11680",
                "--start", "202401", "--end", "202401", "--delay", "0"]
        real_fetch, real_argv, real_sleep = fr.fetch_month, sys.argv, fr.time.sleep
        fr.fetch_month, sys.argv, fr.time.sleep = fetch_stub, argv, lambda _s: None
        try:
            with self.assertRaises(SystemExit) as cm:
                fr.main()
            return cm.exception.code or 0
        finally:
            fr.fetch_month, sys.argv, fr.time.sleep = real_fetch, real_argv, real_sleep

    def test_successful_but_empty_result_is_not_a_failure(self):
        """조회 성공 + 거래 0건은 정상이다.

        작은 법정동의 한 달이면 실거래 0건은 흔하다. 여기서 실패 코드를 내면
        반복 실행마다 거짓 경보가 난다 — 실제로 있던 버그다.
        """
        self.assertEqual(self._main_exit(lambda *a, **k: []), fr.EXIT_OK)

    def test_auth_error_stops_immediately(self):
        def boom(*a, **k):
            raise fr.AuthFetchError("서비스키 오류")
        self.assertEqual(self._main_exit(boom), fr.EXIT_AUTH)

    def test_schema_error_is_reported_for_review(self):
        def boom(*a, **k):
            raise fr.SchemaFetchError("알 수 없는 응답 구조")
        self.assertEqual(self._main_exit(boom), fr.EXIT_SCHEMA)

    def test_transient_exhaustion_does_not_look_like_success(self):
        """전 구간이 일시적 오류로 건너뛰어지면 0 을 내면 안 된다.

        규약상 일시적 오류 자체는 0 이지만, 수집된 행이 하나도 없으면 다음
        단계가 빈 입력으로 돌아가므로 알려야 한다.
        """
        def boom(*a, **k):
            raise fr.TransientFetchError("timeout")
        self.assertNotEqual(self._main_exit(boom), fr.EXIT_OK)


class RunPyPropagationTests(unittest.TestCase):
    """run.py 는 하위 스크립트의 종료 코드를 삼키면 안 된다."""

    def test_no_subcommand_is_usage_error(self):
        self.assertEqual(run_script("run.py"), 1)

    def test_propagates_auth_exit_from_realestate(self):
        """전에는 0 이었다 — subprocess.run() 의 반환값을 버렸기 때문이다."""
        code = run_script("run.py", "realestate",
                          "--lawd", "11680", "--start", "202401", "--end", "202401")
        self.assertEqual(code, fr.EXIT_AUTH)

    def test_propagates_failure_from_organize(self):
        code = run_script("run.py", "organize", "/nonexistent-source", "/tmp/out")
        self.assertNotEqual(code, 0, "원본 폴더가 없는데 성공으로 보고했다")

    def test_runs_from_any_directory(self):
        """스크립트 경로가 cwd 에 의존하면 안 된다."""
        code = run_script("run.py", "organize", "/nonexistent-source", "/tmp/out",
                          cwd=Path("/tmp"))
        self.assertNotEqual(code, 0)
        self.assertNotEqual(code, 2, "python 이 스크립트 파일을 못 찾았다")


if __name__ == "__main__":
    unittest.main(verbosity=2)
