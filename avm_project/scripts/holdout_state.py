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

MAX_DEVELOPMENT_ATTEMPTS = 3
SCHEMA = "avm.stage1.study.v1"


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


@contextmanager
def study_lock(directory: Path) -> Iterator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "study.lock"
    try:
        with lock.open("x", encoding="utf-8") as handle:
            handle.write("Evaluation in progress; stale lock requires custodian review.\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise DataValidationError("Study locked or unavailable") from exc
    try:
        yield
    finally:
        lock.unlink()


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
        if (directory / "final.claim.json").exists() or (directory / "final.report.json").exists():
            raise DataValidationError("Final holdout already consumed; no further evaluation")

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
