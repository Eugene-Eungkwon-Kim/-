"""비밀값 검사 규칙이 이 저장소의 키 형식을 잡는지 확인한다.

가짜 키를 실행할 때 만들어 임시 git 저장소에 커밋하므로 저장소에는 키 모양의 값이 남지 않는다.
하나라도 놓치면 종료 코드 1. 병합 커밋에서만 들어온 값도 확인한다(`git log -p` 는 병합 차이를 싣지 않는다).
사용: python secret_scan_selftest.py <gitleaks 실행 파일>
"""
import base64
import json
import secrets
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG_OPTS = "--full-history --diff-merges=remerge HEAD"


def fake_lines() -> list[str]:
    u = str(uuid.uuid4()).upper()
    h = secrets.token_hex(32)
    b = base64.b64encode(secrets.token_bytes(64)).decode()
    j = "devU01TX0FVVEg" + secrets.token_hex(13)
    bok = secrets.token_hex(10).upper()
    return [
        f"VWORLD_KEY={u}",
        f"VWORLD_NED_KEY = \"{u}\"",
        f"- grep 결과: `api_key={u}` (VWorld)",
        f"https://api.vworld.kr/req/search?service=search&key={u}&q=1",
        f"MOLIT_API_KEY={h}",
        f"DATA_GO_KR_KEY={b}",
        f"https://apis.data.go.kr/x?serviceKey={h}",
        f"JUSO_CONFM_KEY={j}",
        f"BOK_API_KEY={bok}",
        f"OPINET_KEY={bok}",
        f"DATA_GO_KR_KEY={u}",
        f"JUSO_KEY = \"{secrets.token_hex(20)}\"",
    ]


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@example.invalid",
                    "-c", "user.name=selftest", *args], check=True, capture_output=True)


def commit(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)


def found(gitleaks: str, repo: Path, report: Path) -> set[tuple[str, int]]:
    subprocess.run([gitleaks, "git", str(repo), "--config", str(ROOT / ".gitleaks.toml"),
                    "--log-opts", LOG_OPTS, "--no-banner", "--redact",
                    "--report-format", "json", "--report-path", str(report)],
                   capture_output=True)
    return {(x["File"], x["StartLine"]) for x in json.loads(report.read_text(encoding="utf-8"))}


def main(gitleaks: str) -> int:
    lines = fake_lines()
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit(repo, "keys.txt", "\n".join(lines) + "\n")
        commit(repo, "base.txt", "1\n")
        git(repo, "checkout", "-qb", "side")
        commit(repo, "side.txt", "2\n")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        commit(repo, "merged.txt", lines[0] + "\n")
        hits = found(gitleaks, repo, Path(tmp) / "report.json")
    missed = [f"keys.txt {i + 1}번째 줄" for i in range(len(lines))
              if ("keys.txt", i + 1) not in hits]
    if ("merged.txt", 1) not in hits:
        missed.append("병합 커밋에서 들어온 값")
    if missed:
        print("놓친 형식:")
        for item in missed:
            print(" -", item)
        return 1
    print(f"가짜 키 {len(lines)}줄과 병합 커밋의 값을 모두 찾았습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
