"""CI 계획 판정, 결과 확인 작업, 비밀값 검사가 항상 도는지."""

import re
import sys

import pytest

from workflow_steps import WORKFLOWS, bash, needs_bash, step_script

sys.path.insert(0, str(WORKFLOWS.parent / "scripts"))

import ci_plan  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return ci_plan.git("-c", "user.email=a@example.invalid", "-c", "user.name=t", *args)

    def commit(*paths):
        for path in paths:
            target = tmp_path / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"{target.read_text() if target.exists() else ''}x\n")
        git("add", "-A")
        git("commit", "-qm", "c")
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    base = commit("README.md", "src/a.ts")
    git("update-ref", "refs/remotes/origin/main", base)
    git("checkout", "-qb", "work")
    return commit, base


def push(sha, ref="work"):
    return {"EVENT_NAME": "push", "REF_NAME": ref, "DEFAULT_BRANCH": "main", "SHA": sha}


@pytest.mark.parametrize("paths, wanted", [
    (["docs/a.md", "README.md"], False),
    (["avm_project/scripts/x.py"], False),
    (["src/a.ts"], True),
    (["cleanup.py"], True),
    (["docs/a.md", ".github/workflows/test.yml"], True),
])
def test_branch_push_is_judged_by_changed_paths(repo, paths, wanted):
    commit, _ = repo

    plan, _ = ci_plan.decide(push(commit(*paths)))

    assert (plan["maars"], plan["python"]) == (wanted, wanted)


def test_a_docs_push_after_code_still_runs(repo):
    commit, _ = repo
    commit("src/a.ts")

    plan, _ = ci_plan.decide(push(commit("docs/a.md")))

    assert plan["maars"]


def test_default_branch_and_its_head(repo):
    commit, base = repo

    assert ci_plan.decide(push(base, ref="main"))[0] == ci_plan.RUN_ALL
    assert ci_plan.decide(push(base))[0] == ci_plan.SKIP_ALL


def test_pull_request_uses_the_whole_change(repo):
    commit, base = repo
    env = {"EVENT_NAME": "pull_request", "DEFAULT_BRANCH": "main", "PR_BASE": base}

    assert ci_plan.decide({**env, "PR_HEAD": commit("docs/a.md")})[0] == ci_plan.SKIP_ALL
    assert ci_plan.decide({**env, "PR_HEAD": commit("src/a.ts")})[0] == {"maars": True, "python": True, "avm": False, "frontend": False}


def test_anything_uncertain_runs_everything(repo, tmp_path):
    out = tmp_path / "out"

    ci_plan.main({**push("0" * 40), "GITHUB_OUTPUT": str(out)})

    assert out.read_text().split() == ["maars=true", "python=true", "avm=true", "frontend=true"]


@needs_bash
@pytest.mark.parametrize("workflow", ["test.yml", "e2e.yml", "tests.yml", "avm_tests.yml", "frontend_ci.yml"])
@pytest.mark.parametrize("plan, wanted, result, passes", [
    ("success", "true", "success", True),
    ("success", "false", "skipped", True),
    ("success", "true", "skipped", False),
    ("success", "true", "failure", False),
    ("success", "false", "cancelled", False),
    ("failure", "", "success", False),
])
def test_gate_separates_failure_from_a_planned_skip(tmp_path, workflow, plan, wanted, result, passes):
    script = step_script(workflow, "결과 확인")

    done = bash(script, tmp_path, PLAN=plan, WANTED=wanted, RESULTS=result)

    assert (done.returncode == 0) == passes, done.stdout


def test_security_scan_is_never_skipped_or_cancelled():
    text = (WORKFLOWS / "secret_scan.yml").read_text(encoding="utf-8")

    assert not re.search(r"concurrency|paths|ci_plan|\bif:", text.split("steps:")[0])
    assert "pull_request:" in text and "push:" in text


def test_korean_file_names_are_judged_like_any_other(repo):
    commit, _ = repo

    plan, _ = ci_plan.decide(push(commit("docs/계획.md", "avm_project/docs/WBS_프로젝트.md")))

    # avm_project 안의 문서는 옛 경로 필터와 같이 AVM 을 실행한다
    assert plan == {"maars": False, "python": False, "avm": True, "frontend": False}


@pytest.mark.parametrize("paths, wanted", [
    (["avm_project/scripts/x.py"], True),
    (["setup_db_simple.py"], True),
    ([".github/workflows/avm_tests.yml"], True),
    ([".github/scripts/ci_plan.py"], True),
    (["docs/a.md", "README.md"], False),
    (["src/a.ts", "cleanup.py"], False),
    ([".github/workflows/test.yml"], False),
])
def test_avm_runs_for_what_it_depends_on(repo, paths, wanted):
    commit, _ = repo

    assert ci_plan.decide(push(commit(*paths)))[0]["avm"] == wanted


def test_a_docs_push_after_avm_code_still_runs_avm_on_the_new_head(repo):
    commit, _ = repo
    commit("avm_project/scripts/x.py")

    plan, _ = ci_plan.decide(push(commit("docs/a.md")))

    assert plan == {"maars": False, "python": False, "avm": True, "frontend": False}


def test_a_later_unrelated_push_keeps_checking_earlier_avm_code(repo):
    commit, _ = repo
    commit("avm_project/scripts/x.py")

    plan, _ = ci_plan.decide(push(commit("src/a.ts")))

    assert plan == {"maars": True, "python": True, "avm": True, "frontend": False}


def test_avm_workflow_has_no_path_filter_and_reports_a_result():
    text = (WORKFLOWS / "avm_tests.yml").read_text(encoding="utf-8")

    assert "paths:" not in text.split("jobs:")[0]
    assert "\n  avm-tests-result:\n" in text
    assert text.count("needs.plan.outputs.run != 'false'") == 2


@pytest.mark.parametrize("workflow", ["test.yml", "e2e.yml", "tests.yml", "avm_tests.yml", "frontend_ci.yml"])
def test_the_result_job_reads_every_job_it_waits_for(workflow):
    """needs 에 있는데 RESULTS 에 빠진 작업은 실패해도 통과된다."""
    gate = (WORKFLOWS / workflow).read_text(encoding="utf-8").split("-result:\n")[-1]
    waited = re.search(r"needs: \[(.*?)\]", gate).group(1).split(", ")
    read = re.findall(r"needs\.([\w-]+)\.result", re.search(r"RESULTS: (.*)", gate).group(1))

    assert read == [job for job in waited if job != "plan"]


@pytest.mark.parametrize("paths, wanted", [
    (["avm_project/frontend/app/page.tsx"], True),
    ([".github/workflows/frontend_ci.yml"], True),
    ([".github/scripts/ci_plan.py"], True),
    (["avm_project/scripts/x.py"], False),
    (["src/a.ts", "docs/a.md"], False),
])
def test_frontend_runs_for_what_it_depends_on(repo, paths, wanted):
    commit, _ = repo

    assert ci_plan.decide(push(commit(*paths)))[0]["frontend"] == wanted


def test_a_docs_push_after_frontend_code_still_checks_the_frontend(repo):
    commit, _ = repo
    commit("avm_project/frontend/app/page.tsx")

    assert ci_plan.decide(push(commit("docs/a.md")))[0]["frontend"]


def test_a_head_equal_to_default_skips_only_because_default_runs_everything(repo):
    commit, base = repo

    assert not any(ci_plan.decide(push(base))[0].values())
    assert all(ci_plan.decide(push(base, ref="main"))[0].values())


def test_a_pull_request_from_the_default_head_into_an_older_base_is_tested(repo):
    commit, base = repo
    newer = commit("src/a.ts", "avm_project/frontend/app/page.tsx")
    ci_plan.git("update-ref", "refs/remotes/origin/main", newer)

    plan, _ = ci_plan.decide({"EVENT_NAME": "pull_request", "DEFAULT_BRANCH": "main",
                              "PR_BASE": base, "PR_HEAD": newer})

    assert plan["maars"] and plan["avm"] and plan["frontend"]


def test_frontend_workflow_covers_pull_requests_and_keeps_its_folder_inside_the_job():
    text = (WORKFLOWS / "frontend_ci.yml").read_text(encoding="utf-8")
    head = text.split("jobs:")[0]

    assert "pull_request:" in head and "paths:" not in head
    # checkout 이 없는 결과 작업은 폴더가 없으면 시작도 못 한다
    assert "working-directory" not in head
    assert "\n  frontend-ci-result:\n" in text


def test_every_test_folder_is_run_by_some_workflow():
    root = WORKFLOWS.parents[1]
    flows = "".join(p.read_text(encoding="utf-8") for p in WORKFLOWS.glob("*.yml"))

    assert (root / "evaluation-report-analysis" / "tests").is_dir()
    assert "working-directory: evaluation-report-analysis" in flows
    assert "evaluation-report-tests" in (WORKFLOWS / "tests.yml").read_text(encoding="utf-8").split("-result:\n")[-1]
