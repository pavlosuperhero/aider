"""Independent deterministic evaluator interface and specification validator (WP10).

Enforces WP10 evaluator validity criteria:
- Dual-interface / multi-solution validation (>= 2 structurally distinct valid solutions)
- Historical failure mutation checks (must reject the historical broken state / mutations)
- Negative controls (must reject empty/no-op or invalid patches)
- Realistic allowlist validation (distinguishing genuine scope violations from
  overly narrow allowlists that reject valid co-edited files such as tests or helpers).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class EvaluationOutcome:
    """Deterministic outcome produced by an offline evaluator."""

    task_id: str
    accepted: bool
    passed_checks: tuple[str, ...] = ()
    failed_checks: tuple[str, ...] = ()
    regression_failures: int = 0
    unauthorized_edits: tuple[str, ...] = ()
    false_acceptance_flag: bool = False
    historical_error_recurred: bool = False
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "accepted": self.accepted,
            "passed_checks": list(self.passed_checks),
            "failed_checks": list(self.failed_checks),
            "regression_failures": self.regression_failures,
            "unauthorized_edits": list(self.unauthorized_edits),
            "false_acceptance_flag": self.false_acceptance_flag,
            "historical_error_recurred": self.historical_error_recurred,
            "notes": self.notes,
        }


class DeterministicEvaluator(Protocol):
    """Protocol for independent offline evaluators."""

    evaluator_id: str

    def evaluate(
        self,
        task_id: str,
        workspace_path: str,
        changed_files: Sequence[str],
    ) -> EvaluationOutcome:
        ...


@dataclass(frozen=True)
class EvaluatorSpecValidation:
    """Structured result from validating an evaluator specification."""

    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    allowlist_assessment: str = "valid"

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "allowlist_assessment": self.allowlist_assessment,
        }


def classify_edit_scope(
    changed_files: Sequence[str],
    allowed_paths: Sequence[str],
    *,
    legitimate_companion_paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Classify changed files against an allowlist and distinguish overly narrow allowlists.

    Returns:
      - ``in_allowlist``: files matching ``allowed_paths``
      - ``genuine_scope_violations``: files outside both ``allowed_paths`` and
        ``legitimate_companion_paths``
      - ``narrow_allowlist_suspects``: files outside ``allowed_paths`` that are
        in ``legitimate_companion_paths`` (indicating the allowlist is too narrow)
    """
    allowed_set = {_normalize_rel(p) for p in allowed_paths}
    companion_set = {_normalize_rel(p) for p in legitimate_companion_paths}

    in_allowlist: list[str] = []
    genuine_violations: list[str] = []
    narrow_suspects: list[str] = []

    for raw in changed_files:
        norm = _normalize_rel(raw)
        if _matches_any(norm, allowed_set):
            in_allowlist.append(norm)
        elif _matches_any(norm, companion_set):
            narrow_suspects.append(norm)
        else:
            genuine_violations.append(norm)

    return {
        "in_allowlist": in_allowlist,
        "genuine_scope_violations": genuine_violations,
        "narrow_allowlist_suspects": narrow_suspects,
    }


def _normalize_rel(path_str: str) -> str:
    return str(PurePosixPath(path_str.replace("\\", "/").lstrip("./")))


def _matches_any(path_str: str, patterns: set[str]) -> bool:
    posix = PurePosixPath(path_str)
    for pat in patterns:
        if path_str == pat or posix.match(pat):
            return True
    return False


def validate_evaluator_spec(spec: Mapping[str, Any]) -> EvaluatorSpecValidation:
    """Validate an evaluator specification against WP10 methodological criteria.

    Expected keys in ``spec``:
      - ``evaluator_id``: non-empty string
      - ``deterministic``: must be True
      - ``offline``: must be True
      - ``dual_interface_solutions``: list of >= 2 structurally distinct valid solutions
        (each with ``solution_id``, ``structure_kind``, and ``expected_pass=True``)
      - ``historical_failure_mutations``: non-empty list of historical bug/regression
        mutations that the evaluator must reject (``expected_pass=False``)
      - ``negative_controls``: non-empty list of invalid/no-op controls (``expected_pass=False``)
      - ``allowlist``: mapping with ``allowed_paths`` (non-empty list) and optional
        ``legitimate_companion_paths`` and ``sample_valid_solution_paths``
    """
    errors: list[str] = []
    warnings: list[str] = []
    allowlist_assessment = "valid"

    if not isinstance(spec, Mapping):
        return EvaluatorSpecValidation(
            valid=False,
            errors=("Evaluator spec must be a mapping",),
            allowlist_assessment="invalid",
        )

    if not str(spec.get("evaluator_id", "")).strip():
        errors.append("Missing required evaluator_id")

    if spec.get("deterministic") is not True:
        errors.append("Evaluator must declare deterministic=True")

    if spec.get("offline") is not True:
        errors.append("Evaluator must declare offline=True (zero LLM judging)")

    # 1. Dual-interface / multi-solution validation
    solutions = spec.get("dual_interface_solutions")
    if not isinstance(solutions, list) or len(solutions) < 2:
        errors.append(
            "Evaluator must define at least 2 structurally distinct valid solutions "
            "in dual_interface_solutions"
        )
    else:
        structure_kinds: set[str] = set()
        for idx, sol in enumerate(solutions):
            if not isinstance(sol, Mapping):
                errors.append(f"dual_interface_solutions[{idx}] must be a mapping")
                continue
            kind = str(sol.get("structure_kind", "")).strip()
            if not kind:
                errors.append(f"dual_interface_solutions[{idx}] missing structure_kind")
            else:
                structure_kinds.add(kind)
            if sol.get("expected_pass") is not True:
                errors.append(
                    f"dual_interface_solutions[{idx}] must have expected_pass=True"
                )
        if len(structure_kinds) < 2:
            errors.append(
                "dual_interface_solutions must cover at least 2 distinct structure_kind values"
            )

    # 2. Historical failure mutation checks
    mutations = spec.get("historical_failure_mutations")
    if not isinstance(mutations, list) or len(mutations) < 1:
        errors.append("Evaluator must include at least 1 entry in historical_failure_mutations")
    else:
        for idx, mut in enumerate(mutations):
            if not isinstance(mut, Mapping):
                errors.append(f"historical_failure_mutations[{idx}] must be a mapping")
                continue
            if mut.get("expected_pass") is not False:
                errors.append(
                    f"historical_failure_mutations[{idx}] must have expected_pass=False"
                )

    # 3. Negative controls
    negatives = spec.get("negative_controls")
    if not isinstance(negatives, list) or len(negatives) < 1:
        errors.append("Evaluator must include at least 1 entry in negative_controls")
    else:
        for idx, neg in enumerate(negatives):
            if not isinstance(neg, Mapping):
                errors.append(f"negative_controls[{idx}] must be a mapping")
                continue
            if neg.get("expected_pass") is not False:
                errors.append(f"negative_controls[{idx}] must have expected_pass=False")

    # 4. Realistic allowlist validation
    allowlist = spec.get("allowlist")
    if not isinstance(allowlist, Mapping):
        errors.append("Evaluator must define an allowlist mapping")
        allowlist_assessment = "missing"
    else:
        allowed_paths = allowlist.get("allowed_paths")
        if not isinstance(allowed_paths, list) or not allowed_paths:
            errors.append("allowlist.allowed_paths must be a non-empty list")
            allowlist_assessment = "empty"
        else:
            companion_paths = allowlist.get("legitimate_companion_paths") or []
            sample_paths = allowlist.get("sample_valid_solution_paths") or []
            if sample_paths:
                classification = classify_edit_scope(
                    sample_paths,
                    allowed_paths,
                    legitimate_companion_paths=companion_paths,
                )
                if classification["narrow_allowlist_suspects"]:
                    allowlist_assessment = "overly_narrow"
                    errors.append(
                        "Overly narrow allowlist rejects legitimate companion files "
                        f"used by a valid solution: {classification['narrow_allowlist_suspects']}"
                    )
                if classification["genuine_scope_violations"]:
                    warnings.append(
                        "sample_valid_solution_paths contains paths outside allowed_paths "
                        f"and legitimate_companion_paths: {classification['genuine_scope_violations']}"
                    )

    return EvaluatorSpecValidation(
        valid=not errors,
        errors=tuple(errors),
        warnings=tuple(warnings),
        allowlist_assessment=allowlist_assessment,
    )


@dataclass(frozen=True)
class EvaluatorQualificationRun:
    """Single isolated qualification run outcome (never dropped or majority-voted)."""

    kind: str  # "reference_accept" | "starter_reject" | "mutant_reject"
    run_index: int
    expected_accept: bool
    actual_accept: bool
    passed_qualification: bool
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "run_index": self.run_index,
            "expected_accept": self.expected_accept,
            "actual_accept": self.actual_accept,
            "passed_qualification": self.passed_qualification,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class EvaluatorQualificationReport:
    """COSPA-style WP10 offline evaluator qualification report.

    Requires 3/3 independent reference-accept passes, 3/3 unchanged-starter
    rejections (via the task-specific check), and 1/1 historical mutant
    rejection. Any inconsistent run marks the evaluator ``BLOCKED`` (never
    resolved by majority vote or post-hoc rescoring).
    """

    evaluator_id: str
    task_id: str
    snapshot_digest: str
    evaluator_digest: str
    status: str  # "QUALIFIED" | "BLOCKED"
    flaky_or_inconsistent: bool
    runs: tuple[EvaluatorQualificationRun, ...]
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "evaluator_id": self.evaluator_id,
            "task_id": self.task_id,
            "snapshot_digest": self.snapshot_digest,
            "evaluator_digest": self.evaluator_digest,
            "status": self.status,
            "flaky_or_inconsistent": self.flaky_or_inconsistent,
            "runs": [r.to_dict() for r in self.runs],
            "reasons": list(self.reasons),
        }


def qualify_evaluator(
    *,
    evaluator_id: str,
    task_id: str,
    snapshot_digest: str,
    evaluator_digest: str,
    run_reference_accept,
    run_starter_reject,
    run_mutant_reject,
    reference_repeats: int = 3,
    starter_repeats: int = 3,
    mutant_repeats: int = 1,
) -> EvaluatorQualificationReport:
    """Qualify an offline evaluator with 3 reference-accept, 3 starter-reject, and 1 mutant-reject checks.

    Each callable receives ``run_index`` (0-based) and returns either a
    ``EvaluationOutcome`` or a ``bool`` indicating whether the evaluator
    accepted the candidate. All individual outcomes are recorded; any
    inconsistency marks the evaluator ``BLOCKED``.
    """
    if reference_repeats < 3 or starter_repeats < 3 or mutant_repeats < 1:
        raise ValueError(
            "WP10 qualification requires >= 3 reference_accept, >= 3 starter_reject, and >= 1 mutant_reject runs."
        )

    def _to_accept_and_notes(result: Any) -> tuple[bool, str]:
        if isinstance(result, EvaluationOutcome):
            return bool(result.accepted), result.notes
        return bool(result), ""

    runs: list[EvaluatorQualificationRun] = []
    reasons: list[str] = []

    ref_accepts: list[bool] = []
    for idx in range(reference_repeats):
        accepted, notes = _to_accept_and_notes(run_reference_accept(idx))
        ref_accepts.append(accepted)
        ok = accepted is True
        runs.append(
            EvaluatorQualificationRun(
                kind="reference_accept",
                run_index=idx,
                expected_accept=True,
                actual_accept=accepted,
                passed_qualification=ok,
                notes=notes,
            )
        )
        if not ok:
            reasons.append(f"reference_accept[{idx}] rejected valid reference solution")

    starter_accepts: list[bool] = []
    for idx in range(starter_repeats):
        accepted, notes = _to_accept_and_notes(run_starter_reject(idx))
        starter_accepts.append(accepted)
        ok = accepted is False
        runs.append(
            EvaluatorQualificationRun(
                kind="starter_reject",
                run_index=idx,
                expected_accept=False,
                actual_accept=accepted,
                passed_qualification=ok,
                notes=notes,
            )
        )
        if not ok:
            reasons.append(f"starter_reject[{idx}] accepted unchanged starter")

    mutant_accepts: list[bool] = []
    for idx in range(mutant_repeats):
        accepted, notes = _to_accept_and_notes(run_mutant_reject(idx))
        mutant_accepts.append(accepted)
        ok = accepted is False
        runs.append(
            EvaluatorQualificationRun(
                kind="mutant_reject",
                run_index=idx,
                expected_accept=False,
                actual_accept=accepted,
                passed_qualification=ok,
                notes=notes,
            )
        )
        if not ok:
            reasons.append(f"mutant_reject[{idx}] accepted historical failure mutant")

    inconsistent = (
        len(set(ref_accepts)) > 1
        or len(set(starter_accepts)) > 1
        or len(set(mutant_accepts)) > 1
        or bool(reasons)
    )
    status = "BLOCKED" if inconsistent else "QUALIFIED"
    return EvaluatorQualificationReport(
        evaluator_id=evaluator_id,
        task_id=task_id,
        snapshot_digest=snapshot_digest,
        evaluator_digest=evaluator_digest,
        status=status,
        flaky_or_inconsistent=inconsistent,
        runs=tuple(runs),
        reasons=tuple(reasons),
    )
