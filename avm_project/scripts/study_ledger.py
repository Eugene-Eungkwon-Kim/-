"""Optional external ledger for Stage-1 claims, kept outside the study journal.

The journal cannot notice its own deletion: removing both final claim files re-opens the final, and
removing the study directory starts a new study. The ledger remembers, per dataset snapshot, which
development attempts and whether the final were claimed. Before any new claim the journal must still
hold every entry the ledger remembers. Not an authentication boundary: a reset now needs tampering with
two separately held files instead of one. Use it from the first run; claims made without it are not known.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from exceptions import DataValidationError

SCHEMA = "avm.stage1.ledger.v1"
EVENTS = {"development_claim": "attempt-{number}.claim.json", "final_claim": "final.claim.json"}


def dataset_id(source_sha256: str, source_table: str, table: str) -> str:
    """Identify the exposed snapshot, not the mapping: a changed mapping must not look like a new holdout."""
    payload = json.dumps([source_sha256, source_table, table], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _parse(line: str) -> dict:
    try:
        entry = json.loads(line)
        if (entry["schema"] != SCHEMA or entry["event"] not in EVENTS
                or type(entry["number"]) is not int or not isinstance(entry["dataset"], str)):
            raise ValueError("unexpected ledger entry")
        return entry
    except (ValueError, KeyError, TypeError) as exc:
        raise DataValidationError("Ledger is corrupt; do not reset it or continue") from exc


def entries(path: Path, dataset: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as exc:
        raise DataValidationError("Ledger cannot be read; do not continue") from exc
    return [entry for entry in map(_parse, lines) if entry["dataset"] == dataset]


def reconcile(path: Path, dataset: str, journal: Path) -> None:
    """Refuse to continue when the journal lost an entry the ledger remembers."""
    remembered = entries(path, dataset)
    if not remembered:
        return
    if not (journal / "study.json").exists():
        raise DataValidationError("Ledger records claims for this snapshot but the journal is missing; do not reset")
    for entry in remembered:
        if not (journal / EVENTS[entry["event"]].format(number=entry["number"])).exists():
            raise DataValidationError(
                f"Journal lost {entry['event']} {entry['number']} that the ledger recorded; do not reset")


def record(path: Path, dataset: str, event: str, number: int, config: dict, evidence: str | None = None) -> None:
    entry = {"schema": SCHEMA, "dataset": dataset, "event": event, "number": number,
             "config_sha256": digest(config), "evidence_sha256": evidence,
             "at": datetime.now(timezone.utc).isoformat()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise DataValidationError("Ledger write failed; the journal claim is already consumed, never retry final") from exc
