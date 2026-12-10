"""Candidate-digest verification receipts and invalidation tracking (GRACE #13 check).

Binds each test verification receipt to the tested candidate digest (including
uncommitted changes in the working tree), source snapshot, evaluator/version,
and command/result pointer. A later edit invalidates current verification while
preserving all earlier receipts verbatim as immutable history.

Research/harness verification module only; production DAEDAL architecture and
GRACE v0.2.0 schemas remain unchanged.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import subprocess
from typing import Any


def compute_candidate_digest(repo_root: Path | str) -> str:
    """Compute a deterministic SHA-256 digest of HEAD plus all uncommitted changes.

    Includes:
    - Git HEAD commit SHA (if a Git repo)
    - Porcelain status (preserving leading status characters)
    - Exact file bytes (or missing marker) of every tracked modified/staged file
      and every untracked non-ignored file.
    """
    root = Path(repo_root).resolve()
    hasher = hashlib.sha256()

    head_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(root),
        capture_output=True,
        check=False,
    )
    head = (
        head_proc.stdout.decode("utf-8", errors="replace").rstrip("\r\n")
        if head_proc.returncode == 0
        else "NO_GIT_HEAD"
    )
    status_proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=str(root),
        capture_output=True,
        check=False,
    )
    porcelain = (
        status_proc.stdout.decode("utf-8", errors="replace").rstrip("\r\n")
        if status_proc.returncode == 0
        else ""
    )
    hasher.update(f"head:{head}\nporcelain:{porcelain}\n".encode("utf-8"))

    changed_paths: list[str] = []
    for line in porcelain.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
            raw = raw[1:-1]
        if raw and raw not in changed_paths:
            changed_paths.append(raw)

    for rel in sorted(changed_paths):
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            hasher.update(f"file:{rel}:outside_repo\n".encode("utf-8"))
            continue
        if target.is_file():
            data = target.read_bytes()
            hasher.update(
                f"file:{rel}:{len(data)}:{hashlib.sha256(data).hexdigest()}\n".encode("utf-8")
            )
        else:
            hasher.update(f"file:{rel}:missing\n".encode("utf-8"))

    return hasher.hexdigest()


@dataclass(frozen=True)
class TestVerificationReceipt:
    """Immutable receipt binding one test run to a concrete candidate digest."""

    __test__ = False

    receipt_id: str
    candidate_digest: str
    source_snapshot_digest: str
    evaluator_id: str
    evaluator_version: str
    command: str
    exit_status: int
    passed: bool
    verification_kind: str = "independent_check"  # "independent_check" | "reported_pass"
    artifact_pointer: str = ""

    def __post_init__(self) -> None:
        if self.verification_kind not in ("independent_check", "reported_pass"):
            raise ValueError(
                f"verification_kind must be 'independent_check' or 'reported_pass', got {self.verification_kind!r}"
            )
        if not self.candidate_digest.strip():
            raise ValueError("candidate_digest must be nonempty")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CandidateVerificationLedger:
    """Append-only ledger of test receipts; never infers lineage from timestamps alone."""

    def __init__(self) -> None:
        self._receipts: list[TestVerificationReceipt] = []

    @property
    def receipts(self) -> tuple[TestVerificationReceipt, ...]:
        return tuple(self._receipts)

    def record_receipt(self, receipt: TestVerificationReceipt) -> None:
        self._receipts.append(receipt)

    def current_status(
        self,
        repo_root: Path | str,
        *,
        evaluator_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate whether the live working tree has a matching independent PASS receipt.

        Enforces two strict invariants:
        1. Evaluator identity scoping: when ``evaluator_id`` is provided, a PASS
           from evaluator A can NEVER satisfy evaluator B.
        2. Later independent FAIL supersession: a later independent FAIL receipt
           supersedes an earlier PASS for the same ``(candidate_digest, evaluator_id)``
           while preserving BOTH receipts verbatim in append-only ``history``.
        """
        current_digest = compute_candidate_digest(repo_root)
        digest_matching = [r for r in self._receipts if r.candidate_digest == current_digest]
        if evaluator_id is not None:
            matching = [r for r in digest_matching if r.evaluator_id == evaluator_id]
        else:
            matching = digest_matching

        independent_matching = [
            r for r in matching if r.verification_kind == "independent_check"
        ]
        reported_pass = [
            r for r in matching if r.verification_kind == "reported_pass" and r.passed
        ]
        superseded_pass_ids: list[str] = []

        if independent_matching:
            latest_indep = independent_matching[-1]
            if latest_indep.passed:
                status = "VERIFIED_INDEPENDENT"
                verified = True
            else:
                earlier_passes = [r.receipt_id for r in independent_matching[:-1] if r.passed]
                if earlier_passes:
                    superseded_pass_ids = earlier_passes
                    status = "UNVERIFIED_SUPERSEDED_BY_FAIL"
                else:
                    status = "UNVERIFIED_INDEPENDENT_FAIL"
                verified = False
        elif reported_pass:
            status = "UNVERIFIED_REPORTED_PASS_ONLY"
            verified = False
        elif evaluator_id is not None and digest_matching:
            status = "UNVERIFIED_EVALUATOR_MISMATCH"
            verified = False
        elif self._receipts:
            status = "UNVERIFIED_CANDIDATE_CHANGED"
            verified = False
        else:
            status = "UNVERIFIED_NO_RECEIPTS"
            verified = False

        return {
            "status": status,
            "is_currently_verified": verified,
            "evaluator_id": evaluator_id,
            "current_candidate_digest": current_digest,
            "matching_receipt_ids": [r.receipt_id for r in matching],
            "superseded_pass_receipt_ids": superseded_pass_ids,
            "history_count": len(self._receipts),
            "history": [r.to_dict() for r in self._receipts],
        }
