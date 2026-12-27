"""Local fail-closed Stage-1 attempt journal. Not an authentication boundary.

One custodian-controlled state directory per nominated immutable dataset.
A final claim is consumed before evaluation, even on abort or a failed gate.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator

from exceptions import DataValidationError

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MAX_DEVELOPMENT_ATTEMPTS = 3
SCHEMA = "avm.stage1.study.v1"
LOCK_MARKER = b"avm.study.lock.v2\n"
# Windows 잠금은 읽기까지 막으므로, 표식이 있는 앞부분을 피해 파일 끝 너머 한 바이트를 잠근다.
LOCK_OFFSET = 1 << 20


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise DataValidationError("Unable to fingerprint immutable input") from exc
    return digest.hexdigest()


def _load(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected object")
        return value
    except (OSError, ValueError) as exc:
        raise DataValidationError("Missing/corrupt study evidence; do not reset the journal") from exc


def _write_once(path: Path, value: dict) -> None:
    # Exclusive creation prevents overwrite. Partial writes fail closed.
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise DataValidationError("Cannot create immutable study evidence") from exc


def _try_lock(fd: int) -> None:
    """프로세스가 죽으면 운영체제가 풀어 주는 잠금. 이미 잡혀 있으면 OSError."""
    if os.name == "nt":
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(fd: int) -> None:
    """Windows 는 닫기 전에 명시적으로 풀지 않으면 해제 시점이 보장되지 않는다."""
    if os.name == "nt":
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _open_lock(path: Path) -> int:
    """잠금을 잡은 파일 기술자. 표식 없는 기존 파일은 이전 버전의 것이라 자동 복구하지 않는다."""
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0)
    try:
        fd, created = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600), True
    except FileExistsError:
        fd, created = os.open(path, flags), False
    try:
        _try_lock(fd)
        if created:
            os.lseek(fd, 0, os.SEEK_SET)  # Windows 잠금이 위치를 옮겨 놓는다.
            os.write(fd, LOCK_MARKER)
            os.fsync(fd)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.read(fd, len(LOCK_MARKER)) != LOCK_MARKER:
                raise DataValidationError("Study locked by an earlier version; stale lock requires custodian review")
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def study_lock(directory: Path) -> Iterator[None]:
    """잠금 파일은 지우지 않는다. 지우면 먼저 연 프로세스와 새 파일을 만든 프로세스가 함께 잠글 수 있다."""
    directory.mkdir(parents=True, exist_ok=True)
    try:
        fd = _open_lock(directory / "study.lock")
    except OSError as exc:
        raise DataValidationError("Study locked or unavailable") from exc
    try:
        yield
    finally:
        _unlock(fd)
        os.close(fd)


class Study:
    """Caller holds study_lock during the complete evaluation."""
    def __init__(self, directory: Path, identity: dict, *, final: bool) -> None:
        self.directory = directory
        path = directory / "study.json"
        expected = {"schema": SCHEMA, "identity": identity}
        if not path.exists():
            if final or any(directory.glob("attempt-*")) or (directory / "final.claim.json").exists():
                raise DataValidationError("Study not initialized or evidence incomplete")
            _write_once(path, expected)
        if _load(path) != expected:
            raise DataValidationError("Study identity changed; holdout must not be reselected")
        self._mark_orphans()
        if (directory / "final.claim.json").exists() or (directory / "final.report.json").exists():
            raise DataValidationError("Final holdout already consumed; no further evaluation")

    def _mark_orphans(self) -> None:
        """잠금을 잡았는데 보고서도 흔적도 없는 청구는 프로세스가 죽은 것이다. 소진 상태는 그대로 둔다."""
        for claim in sorted(self.directory.glob("*.claim.json")):
            label = claim.name.removesuffix(".claim.json")
            if not any((self.directory / f"{label}.{kind}.json").exists() for kind in ("report", "abort")):
                self.record_abort(label, "ProcessEnded", "claimed run ended without a report")

    def claim_development(self, config: dict) -> int:
        claims = sorted(self.directory.glob("attempt-*.claim.json"))
        if [path.name for path in claims] != [f"attempt-{n}.claim.json" for n in range(1, len(claims) + 1)]:
            raise DataValidationError("Noncontinuous attempt journal")
        if len(claims) >= MAX_DEVELOPMENT_ATTEMPTS:
            raise DataValidationError("Development attempt limit reached (3 + 1 final)")
        number = len(claims) + 1
        _write_once(self.directory / f"attempt-{number}.claim.json", {"config": config})
        return number

    def record_development(self, number: int, report: dict) -> None:
        _write_once(self.directory / f"attempt-{number}.report.json", report)

    def approved_development(self, number: int, config: dict) -> dict[str, Any]:
        """Verify, without consuming anything, that this attempt may be approved for the final."""
        if not 1 <= number <= MAX_DEVELOPMENT_ATTEMPTS:
            raise DataValidationError("Select an existing development attempt 1..3")
        claim = _load(self.directory / f"attempt-{number}.claim.json")
        report = _load(self.directory / f"attempt-{number}.report.json")
        if (claim.get("config") != config or report.get("configuration") != config
                or report.get("phase") != "development" or report.get("attempt") != number
                or report.get("gate", {}).get("test_opened") is not False
                or report.get("leakage", {}).get("flags") != []
                or not report.get("models")):
            raise DataValidationError("Final requires a completed, audit-clear development attempt and identical configuration")
        if any("test" in item or "validation" not in item for item in report["models"].values()):
            raise DataValidationError("Invalid development evidence")
        return report

    def claim_final(self, number: int, config: dict) -> dict[str, Any]:
        report = self.approved_development(number, config)
        _write_once(self.directory / "final.claim.json", {
            "approved_attempt": number, "config": config,
            "development_report_sha256": file_digest(self.directory / f"attempt-{number}.report.json"),
        })
        return report

    def record_abort(self, label: str, error_type: str, message: str) -> None:
        """Diagnostic marker for a claimed run that ended without a report; never reopens the claim."""
        _write_once(self.directory / f"{label}.abort.json", {"error_type": error_type, "message": message})

    def record_final(self, report: dict) -> None:
        _write_once(self.directory / "final.report.json", report)
