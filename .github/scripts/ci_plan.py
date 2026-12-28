"""이번 이벤트에서 MAARS·파이썬·AVM·프런트엔드 테스트를 돌려야 하는지 정한다.

판단할 수 없으면 항상 돌린다. 비밀값 검사는 이 판정과 무관하다.
"""

import os
import subprocess
import sys

RUN_ALL = {"maars": True, "python": True, "avm": True, "frontend": True}
SKIP_ALL = {name: False for name in RUN_ALL}
# avm_project/ 밖에서 AVM 테스트 결과를 바꿀 수 있는 파일
AVM_DEPENDENCIES = ("setup_db_simple.py", ".github/workflows/avm_tests.yml", ".github/scripts/ci_plan.py")
FRONTEND_DEPENDENCIES = (".github/workflows/frontend_ci.yml", ".github/scripts/ci_plan.py")


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], check=True, capture_output=True, encoding="utf-8")
    return done.stdout.strip()


def is_unrelated(path: str) -> bool:
    """문서와 AVM 은 루트 테스트(MAARS·파일정리)가 읽지 않는다. AVM 은 avm-tests 가 본다."""
    return path.endswith(".md") or path.startswith(("docs/", "avm_project/"))


def judge(changed: list[str]) -> tuple[dict[str, bool], str]:
    if not changed:
        return RUN_ALL, "변경 파일 없음 — 전부 실행"
    root = not all(is_unrelated(path) for path in changed)
    avm = any(path.startswith("avm_project/") or path in AVM_DEPENDENCIES for path in changed)
    frontend = any(path.startswith("avm_project/frontend/") or path in FRONTEND_DEPENDENCIES for path in changed)
    plan = {"maars": root, "python": root, "avm": avm, "frontend": frontend}
    wanted = ", ".join(name for name, run in plan.items() if run) or "없음"
    return plan, f"변경 {len(changed)}개 파일 — 실행 대상: {wanted}"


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
    return judge(changed)


def main(env: dict[str, str]) -> int:
    try:
        plan, reason = decide(env)
    except (subprocess.CalledProcessError, KeyError, OSError, ValueError) as error:
        plan, reason = RUN_ALL, f"판정 실패({type(error).__name__}) — 전부 실행"
    lines = [f"{name}={str(run).lower()}" for name, run in plan.items()]
    verdict = ", ".join(f"{name} {'실행' if run else '건너뜀(테스트하지 않음)'}" for name, run in plan.items())
    for path, text in ((env.get("GITHUB_OUTPUT"), "\n".join(lines)),
                       (env.get("GITHUB_STEP_SUMMARY"), f"**CI 계획: {verdict}** — {reason}")):
        if path:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
    print(" ".join(lines), "|", reason)
    return 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
