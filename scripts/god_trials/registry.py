"""Historical experiment registry loader, validator, and pooling guard.

Indexes prior DAEDAL and GRACE experimental runs in ``EXPERIMENT_REGISTRY.jsonl``,
preserving original frozen verdicts separately from any post-hoc rescores and
emitting explicit warnings against pooling incompatible runs.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

REQUIRED_REGISTRY_FIELDS = (
    "run_id",
    "title",
    "system",
    "research_question",
    "model",
    "pinned_revisions",
    "arms",
    "distinct_tasks",
    "attempts",
    "evaluator",
    "delivery_verified",
    "artifact_availability",
    "known_limits",
    "original_frozen_verdict",
    "post_hoc_rescore",
    "pooling_group",
)


@dataclass(frozen=True)
class PoolingCheckResult:
    """Result of checking whether two or more historical runs can be pooled."""

    compatible: bool
    warnings: tuple[str, ...] = ()


def load_registry(path: Path | str) -> list[dict[str, Any]]:
    """Load all JSONL entries from an EXPERIMENT_REGISTRY.jsonl file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Registry file not found: {file_path}")
    entries: list[dict[str, Any]] = []
    for lineno, raw_line in enumerate(file_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parsed = json.loads(line)
        if not isinstance(parsed, dict):
            raise ValueError(f"Registry line {lineno} must be a JSON object")
        entries.append(parsed)
    return entries


def validate_registry(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate registry entries for schema completeness and verdict separation."""
    errors: list[str] = []
    seen_ids: set[str] = set()

    for idx, entry in enumerate(entries):
        run_id = str(entry.get("run_id", "")).strip()
        if not run_id:
            errors.append(f"Entry {idx} missing run_id")
        elif run_id in seen_ids:
            errors.append(f"Duplicate run_id '{run_id}'")
        else:
            seen_ids.add(run_id)

        for field_name in REQUIRED_REGISTRY_FIELDS:
            if field_name not in entry:
                errors.append(f"Run '{run_id or idx}' missing required field '{field_name}'")

        if not isinstance(entry.get("original_frozen_verdict"), Mapping):
            errors.append(
                f"Run '{run_id or idx}' original_frozen_verdict must be a mapping"
            )
        if entry.get("post_hoc_rescore") is not None and not isinstance(
            entry.get("post_hoc_rescore"), Mapping
        ):
            errors.append(
                f"Run '{run_id or idx}' post_hoc_rescore must be a mapping or null"
            )

    return {
        "valid": not errors,
        "count": len(entries),
        "errors": errors,
    }


def check_pooling_compatibility(
    entries: Sequence[Mapping[str, Any]],
) -> PoolingCheckResult:
    """Warn whenever selected historical runs differ in model, evaluator, corpus, or pooling_group."""
    if len(entries) <= 1:
        return PoolingCheckResult(compatible=True, warnings=())

    warnings: list[str] = []
    models = sorted({str(e.get("model", "")) for e in entries})
    evaluators = sorted({str(e.get("evaluator", "")) for e in entries})
    groups = sorted({str(e.get("pooling_group", "")) for e in entries})

    if len(groups) > 1:
        warnings.append(
            f"DO NOT POOL: runs belong to distinct pooling_groups: {groups}"
        )
    if len(models) > 1:
        warnings.append(
            f"DO NOT POOL: runs used different models: {models}"
        )
    if len(evaluators) > 1:
        warnings.append(
            f"DO NOT POOL: runs used different evaluators: {evaluators}"
        )

    return PoolingCheckResult(compatible=not warnings, warnings=tuple(warnings))


def summarize_registry(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Produce a deterministic inventory summary of historical runs."""
    pooling = check_pooling_compatibility(entries)
    return {
        "total_runs": len(entries),
        "run_ids": [str(e.get("run_id", "")) for e in entries],
        "systems": sorted({str(e.get("system", "")) for e in entries}),
        "pooling_warnings": list(pooling.warnings),
    }
