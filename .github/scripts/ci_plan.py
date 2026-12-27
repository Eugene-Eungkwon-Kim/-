"""이번 이벤트에서 MAARS·파이썬 테스트를 돌려야 하는지 정한다.

판단할 수 없으면 항상 돌린다. 비밀값 검사와 avm-tests 는 이 판정과 무관하다.
"""

import os
import subprocess
import sys

RUN_ALL = {"maars": True, "python": True}
SKIP_ALL = {"maars": False, "python": False}


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], check=True, capture_output=True, encoding="utf-8")
    return done.stdout.strip()


def is_unrelated(path: str) -> bool:
    """문서와 AVM 은 루트 테스트(MAARS·파일정리)가 읽지 않는다. AVM 은 avm-tests 가 본다."""
    return path.endswith(".md") or path.startswith(("docs/", "avm_project/"))


def decide(env: dict[str, str]) -> tuple[dict[str, bool], str]:
    event, default = env["EVENT_NAME"], f"origin/{env['DEFAULT_BRANCH']}"
    if event == "push":
        if env["REF_NAME"] == env["DEFAULT_BRANCH"]:
            return RUN_ALL, "기본 브랜치는 항상 전부 실행"
        head = env["SHA"]
        if head == git("rev-parse", default):
            return SKIP_ALL, "기본 브랜치 머리와 같은 커밋 — 기본 브랜치 실행이 검사"
        base = git("merge-base", default, head)
    elif event == "pull_request":
        head = env["PR_HEAD"]
        base = git("merge-base", env["PR_BASE"], head)
    else:
        return RUN_ALL, f"{event} 이벤트는 전부 실행"
    # 마지막 푸시가 아니라 누적 변경을 본다. 앞선 코드 커밋의 결과가 건너뜀에 가려지지 않게.
    # -z: 한글 등 비ASCII 경로가 따옴표·8진수로 바뀌지 않게 한다
    listed = git("diff", "--name-only", "--no-renames", "-z", base, head)
    changed = [path for path in listed.split("\0") if path]
    if changed and all(is_unrelated(path) for path in changed):
        return SKIP_ALL, f"문서·AVM 변경만 있음 ({len(changed)}개 파일)"
    return RUN_ALL, f"관련 파일 변경 ({len(changed)}개 중 일부)"


def main(env: dict[str, str]) -> int:
    try:
        plan, reason = decide(env)
    except (subprocess.CalledProcessError, KeyError, OSError, ValueError) as error:
        plan, reason = RUN_ALL, f"판정 실패({type(error).__name__}) — 전부 실행"
    lines = [f"{name}={str(run).lower()}" for name, run in plan.items()]
    verdict = "실행" if any(plan.values()) else "건너뜀(테스트하지 않음)"
    for path, text in ((env.get("GITHUB_OUTPUT"), "\n".join(lines)),
                       (env.get("GITHUB_STEP_SUMMARY"), f"**CI 계획: {verdict}** — {reason}")):
        if path:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
    print(" ".join(lines), "|", reason)
    return 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
