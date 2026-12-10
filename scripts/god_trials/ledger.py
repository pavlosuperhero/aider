"""Preassigned durable slot ledger, resume reconciliation, and SHA-256 manifests (WP13).

Guarantees:
  - Every experimental slot is pre-assigned before execution with pinned digests.
  - Append-only JSONL persistence with fsync for crash durability.
  - Strict non-redispatch guard: ``can_dispatch(slot_id)`` returns ``False`` if a
    slot has already transitioned to ``LAUNCHED`` or ``COMPLETED``.
  - Deterministic SHA-256 artifact manifest generation and verification.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SLOT_STATES = ("PENDING", "LAUNCHED", "COMPLETED", "FAILED", "UNSCORABLE")
NON_REDISPATCHABLE_STATES = frozenset({"LAUNCHED", "COMPLETED"})


@dataclass(frozen=True)
class SlotRecord:
    """Single durable state record for a preassigned trial slot."""

    experiment_id: str
    slot_id: str
    task_id: str
    arm_id: str
    replicate_block: int
    source_snapshot_digest: str
    input_digest: str
    memory_packet_digest: str
    model_config_digest: str
    expected_evaluator: str
    state: str = "PENDING"
    updated_at: str = ""
    notes: str = ""
    metrics: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SlotRecord":
        state = str(data.get("state", "PENDING"))
        if state not in SLOT_STATES:
            raise ValueError(f"Invalid slot state '{state}'; expected one of {SLOT_STATES}")
        return cls(
            experiment_id=str(data["experiment_id"]),
            slot_id=str(data["slot_id"]),
            task_id=str(data["task_id"]),
            arm_id=str(data["arm_id"]),
            replicate_block=int(data["replicate_block"]),
            source_snapshot_digest=str(data["source_snapshot_digest"]),
            input_digest=str(data["input_digest"]),
            memory_packet_digest=str(data["memory_packet_digest"]),
            model_config_digest=str(data["model_config_digest"]),
            expected_evaluator=str(data["expected_evaluator"]),
            state=state,
            updated_at=str(data.get("updated_at", "")),
            notes=str(data.get("notes", "")),
            metrics=dict(data["metrics"]) if isinstance(data.get("metrics"), Mapping) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sync_directory(path: Path) -> None:
    if os.name == "posix" and path.is_dir():
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class SlotLedger:
    """Append-only JSONL durable slot ledger with non-redispatch guard."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._slots: dict[str, SlotRecord] = {}
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        """Load and reconcile append-only JSONL records, ignoring truncated tail lines."""
        self._slots.clear()
        with self.path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    # Partial trailing line from an interrupted write; skip safely.
                    break
                text = line.decode("utf-8").strip()
                if not text:
                    continue
                record = SlotRecord.from_dict(json.loads(text))
                self._slots[record.slot_id] = record

    def _append_record(self, record: SlotRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.path.exists()
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record.to_dict(), sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if is_new:
            _sync_directory(self.path.parent)
        self._slots[record.slot_id] = record

    def preassign(self, slots: Sequence[SlotRecord]) -> list[SlotRecord]:
        """Pre-assign PENDING slots idempotently (never overwrites existing slots)."""
        added: list[SlotRecord] = []
        for slot in slots:
            if slot.slot_id in self._slots:
                continue
            stamped = SlotRecord(
                experiment_id=slot.experiment_id,
                slot_id=slot.slot_id,
                task_id=slot.task_id,
                arm_id=slot.arm_id,
                replicate_block=slot.replicate_block,
                source_snapshot_digest=slot.source_snapshot_digest,
                input_digest=slot.input_digest,
                memory_packet_digest=slot.memory_packet_digest,
                model_config_digest=slot.model_config_digest,
                expected_evaluator=slot.expected_evaluator,
                state="PENDING",
                updated_at=slot.updated_at or _utc_now(),
                notes=slot.notes,
                metrics=slot.metrics,
            )
            self._append_record(stamped)
            added.append(stamped)
        return added

    def get(self, slot_id: str) -> SlotRecord | None:
        return self._slots.get(slot_id)

    def all_slots(self) -> list[SlotRecord]:
        return [self._slots[k] for k in sorted(self._slots)]

    def can_dispatch(self, slot_id: str) -> bool:
        """Non-redispatch guard: returns False if already LAUNCHED or COMPLETED."""
        record = self._slots.get(slot_id)
        if record is None:
            return False
        return record.state not in NON_REDISPATCHABLE_STATES and record.state == "PENDING"

    def transition(
        self,
        slot_id: str,
        new_state: str,
        *,
        notes: str = "",
        metrics: Mapping[str, Any] | None = None,
    ) -> SlotRecord:
        """Record a durable state transition for ``slot_id``."""
        if new_state not in SLOT_STATES:
            raise ValueError(f"Invalid slot state: {new_state!r}")
        current = self._slots.get(slot_id)
        if current is None:
            raise KeyError(f"Unknown slot_id: {slot_id!r}")
        if new_state == "LAUNCHED" and not self.can_dispatch(slot_id):
            raise RuntimeError(
                f"Refusing to re-dispatch slot '{slot_id}' in state '{current.state}'"
            )

        updated = SlotRecord(
            experiment_id=current.experiment_id,
            slot_id=current.slot_id,
            task_id=current.task_id,
            arm_id=current.arm_id,
            replicate_block=current.replicate_block,
            source_snapshot_digest=current.source_snapshot_digest,
            input_digest=current.input_digest,
            memory_packet_digest=current.memory_packet_digest,
            model_config_digest=current.model_config_digest,
            expected_evaluator=current.expected_evaluator,
            state=new_state,
            updated_at=_utc_now(),
            notes=notes or current.notes,
            metrics=dict(metrics) if metrics is not None else current.metrics,
        )
        self._append_record(updated)
        return updated

    def reconcile_for_resume(self) -> dict[str, list[str]]:
        """Categorize slots for safe resume without re-dispatching LAUNCHED/COMPLETED."""
        summary: dict[str, list[str]] = {
            "dispatchable_pending": [],
            "blocked_launched_in_flight": [],
            "completed": [],
            "failed": [],
            "unscorable": [],
        }
        for slot in self.all_slots():
            if slot.state == "PENDING":
                summary["dispatchable_pending"].append(slot.slot_id)
            elif slot.state == "LAUNCHED":
                summary["blocked_launched_in_flight"].append(slot.slot_id)
            elif slot.state == "COMPLETED":
                summary["completed"].append(slot.slot_id)
            elif slot.state == "FAILED":
                summary["failed"].append(slot.slot_id)
            elif slot.state == "UNSCORABLE":
                summary["unscorable"].append(slot.slot_id)
        return summary


def generate_sha256_manifest(
    paths: Iterable[Path | str],
    *,
    base_dir: Path | str | None = None,
) -> dict[str, str]:
    """Compute a deterministic mapping of relative/normalized path -> SHA-256 hex digest."""
    base = Path(base_dir).resolve() if base_dir is not None else None
    manifest: dict[str, str] = {}
    resolved_paths = sorted(Path(p).resolve() for p in paths)
    for file_path in resolved_paths:
        if not file_path.is_file():
            raise FileNotFoundError(f"Cannot hash non-file path: {file_path}")
        key = (
            file_path.relative_to(base).as_posix()
            if base is not None and file_path.is_relative_to(base)
            else file_path.as_posix()
        )
        hasher = hashlib.sha256()
        with file_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                hasher.update(chunk)
        manifest[key] = hasher.hexdigest()
    return dict(sorted(manifest.items()))


def verify_sha256_manifest(
    manifest: Mapping[str, str],
    *,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Verify every file listed in ``manifest`` against its recorded SHA-256 digest."""
    base = Path(base_dir).resolve() if base_dir is not None else None
    mismatches: list[dict[str, str]] = []
    missing: list[str] = []
    verified: list[str] = []

    for key in sorted(manifest):
        expected = manifest[key]
        target = (base / key) if (base is not None and not Path(key).is_absolute()) else Path(key)
        if not target.is_file():
            missing.append(key)
            continue
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected:
            mismatches.append({"path": key, "expected": expected, "actual": actual})
        else:
            verified.append(key)

    return {
        "valid": not missing and not mismatches,
        "verified_count": len(verified),
        "missing": missing,
        "mismatches": mismatches,
    }
