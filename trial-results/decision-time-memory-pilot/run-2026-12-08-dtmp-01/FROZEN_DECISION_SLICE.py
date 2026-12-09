"""Decision slice interface for edit-scope caller evidence classification."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Sequence

from aider.local_callers import (
    CallerEvidenceReport,
    CallerEvidenceResult,
    CallerExcerpt,
    CallerFinder,
    CompositeCallerFinder,
    _dedupe_str,
    _norm_rel_path,
    discover_related_callers,
    is_test_path,
)

ScopeStatus = Literal["NO_EVIDENCE", "INCOMPLETE", "COMPLETE_WITHIN_SCOPE"]


@dataclass(frozen=True)
class ScopeDecision:
    """Immutable decision slice output for edit-scope caller evidence."""

    status: ScopeStatus
    edit: tuple[str, ...]
    reference: tuple[str, ...] = ()
    test: tuple[str, ...] = ()
    ambiguity: tuple[str, ...] = ()
    truncation: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    allow_edit: bool = True

    def __post_init__(self) -> None:
        if self.status not in ("NO_EVIDENCE", "INCOMPLETE", "COMPLETE_WITHIN_SCOPE"):
            raise ValueError(f"Unknown scope status: {self.status!r}")
        object.__setattr__(
            self,
            "edit",
            tuple(dict.fromkeys(_norm_rel_path(p) for p in self.edit if str(p).strip())),
        )
        object.__setattr__(
            self,
            "reference",
            tuple(dict.fromkeys(_norm_rel_path(p) for p in self.reference if str(p).strip())),
        )
        object.__setattr__(
            self,
            "test",
            tuple(dict.fromkeys(_norm_rel_path(p) for p in self.test if str(p).strip())),
        )
        object.__setattr__(self, "ambiguity", _dedupe_str(self.ambiguity))
        object.__setattr__(self, "truncation", _dedupe_str(self.truncation))
        object.__setattr__(self, "limitations", _dedupe_str(self.limitations))


def resolve_scope_slice(
    root: Path,
    message: str,
    editable: Sequence[str],
    candidates: Sequence[str],
    finder: CallerFinder | None = None,
) -> ScopeDecision:
    """Implement this function to resolve caller evidence and classify scope status."""
    raise NotImplementedError
