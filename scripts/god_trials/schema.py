"""Typed experiment profile schema, validation, and arm-isolation checks.

Covers WP8-WP9 declarative experiment profiles for Tracks A through H.
All operations are 100% deterministic and offline.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

VALID_TRACKS = ("A", "B", "C", "D", "E", "F", "G", "H")
VALID_STATUSES = ("PLAN_ONLY", "DEFERRED_OWNER_APPROVAL")
VALID_GRACE_MODES = ("off", "early", "event", "governed_event", "gold")
VALID_LOCAL_CALLERS_BACKENDS = ("none", "builtin", "cymbal")
VALID_LOCAL_CALLERS_MODES = ("passive", "contract")

# Tracks where each non-baseline arm must isolate a single intended factor
# relative to its reference arm unless explicitly declared as a factorial cell.
CONFOUND_CHECKED_TRACKS = ("A", "E", "G")

ARM_TOGGLE_FIELDS = (
    "oracle",
    "grace",
    "grace_mode",
    "legacy_facts",
    "local_callers",
    "local_callers_backend",
    "local_callers_mode",
    "read_range",
    "tdd",
    "caller_audit",
)


@dataclass(frozen=True)
class ArmConfig:
    """Explicit module toggles for a single experimental arm."""

    arm_id: str
    description: str
    oracle: bool = False
    grace: bool = False
    grace_mode: str = "off"
    legacy_facts: bool = False
    local_callers: bool = False
    local_callers_backend: str = "none"
    local_callers_mode: str = "passive"
    read_range: bool = False
    tdd: bool = False
    caller_audit: bool = False
    is_baseline: bool = False
    is_factorial_combination: bool = False
    research_only: bool = False
    extra_flags: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ArmConfig":
        if not isinstance(data, Mapping):
            raise ValueError("ArmConfig must be a mapping")
        return cls(
            arm_id=str(data.get("arm_id", "")).strip(),
            description=str(data.get("description", "")).strip(),
            oracle=bool(data.get("oracle", False)),
            grace=bool(data.get("grace", False)),
            grace_mode=str(data.get("grace_mode", "off")),
            legacy_facts=bool(data.get("legacy_facts", False)),
            local_callers=bool(data.get("local_callers", False)),
            local_callers_backend=str(data.get("local_callers_backend", "none")),
            local_callers_mode=str(data.get("local_callers_mode", "passive")),
            read_range=bool(data.get("read_range", False)),
            tdd=bool(data.get("tdd", False)),
            caller_audit=bool(data.get("caller_audit", False)),
            is_baseline=bool(data.get("is_baseline", False)),
            is_factorial_combination=bool(data.get("is_factorial_combination", False)),
            research_only=bool(data.get("research_only", False)),
            extra_flags=tuple(str(flag) for flag in data.get("extra_flags", ())),
        )

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["extra_flags"] = list(self.extra_flags)
        return raw

    def toggle_vector(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in ARM_TOGGLE_FIELDS}


@dataclass(frozen=True)
class ExperimentProfile:
    """Declarative, reproducible GOD trial experiment profile."""

    experiment_id: str
    track: str
    status: str
    model_profile: str
    daedal_revision: str
    oracle_revision: str
    oracle_index: str
    grace_revision: str
    grace_bank_digest: str
    task_corpus: dict[str, Any]
    arms: tuple[ArmConfig, ...]
    evaluator: dict[str, Any]
    seed: int
    sampling: dict[str, Any]
    resource_budget: dict[str, Any]
    isolation_policy: dict[str, Any]
    replicate_blocks: int
    resume_policy: dict[str, Any]
    output_dir: str
    title: str = ""
    research_question: str = ""
    strata: tuple[str, ...] = ()
    notes: str = ""
    daedal_runner_revision: str = ""
    worker_task_snapshot_rev: str = ""
    blockers: tuple[str, ...] = ()
    runtime_config: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ExperimentProfile":
        if not isinstance(data, Mapping):
            raise ValueError("ExperimentProfile must be a JSON object")
        raw_arms = data.get("arms")
        if not isinstance(raw_arms, list):
            raise ValueError("ExperimentProfile.arms must be a list")
        arms = tuple(ArmConfig.from_dict(arm) for arm in raw_arms)
        return cls(
            experiment_id=str(data.get("experiment_id", "")).strip(),
            track=str(data.get("track", "")).strip().upper(),
            status=str(data.get("status", "")).strip(),
            model_profile=str(data.get("model_profile", "")).strip(),
            daedal_revision=str(data.get("daedal_revision", "")).strip(),
            oracle_revision=str(data.get("oracle_revision", "")).strip(),
            oracle_index=str(data.get("oracle_index", "")).strip(),
            grace_revision=str(data.get("grace_revision", "")).strip(),
            grace_bank_digest=str(data.get("grace_bank_digest", "")).strip(),
            task_corpus=dict(data.get("task_corpus") or {}),
            arms=arms,
            evaluator=dict(data.get("evaluator") or {}),
            seed=int(data.get("seed", 0)),
            sampling=dict(data.get("sampling") or {}),
            resource_budget=dict(data.get("resource_budget") or {}),
            isolation_policy=dict(data.get("isolation_policy") or {}),
            replicate_blocks=int(data.get("replicate_blocks", 0)),
            resume_policy=dict(data.get("resume_policy") or {}),
            output_dir=str(data.get("output_dir", "")).strip(),
            title=str(data.get("title", "")).strip(),
            research_question=str(data.get("research_question", "")).strip(),
            strata=tuple(str(s) for s in data.get("strata", ())),
            notes=str(data.get("notes", "")).strip(),
            daedal_runner_revision=str(data.get("daedal_runner_revision", "")).strip(),
            worker_task_snapshot_rev=str(data.get("worker_task_snapshot_rev", "")).strip(),
            blockers=tuple(str(b).strip() for b in data.get("blockers", ()) if str(b).strip()),
            runtime_config=dict(data.get("runtime_config") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        out = {
            "experiment_id": self.experiment_id,
            "track": self.track,
            "status": self.status,
            "title": self.title,
            "research_question": self.research_question,
            "model_profile": self.model_profile,
            "daedal_revision": self.daedal_revision,
            "oracle_revision": self.oracle_revision,
            "oracle_index": self.oracle_index,
            "grace_revision": self.grace_revision,
            "grace_bank_digest": self.grace_bank_digest,
            "task_corpus": self.task_corpus,
            "strata": list(self.strata),
            "arms": [arm.to_dict() for arm in self.arms],
            "evaluator": self.evaluator,
            "seed": self.seed,
            "sampling": self.sampling,
            "resource_budget": self.resource_budget,
            "isolation_policy": self.isolation_policy,
            "replicate_blocks": self.replicate_blocks,
            "resume_policy": self.resume_policy,
            "output_dir": self.output_dir,
            "notes": self.notes,
        }
        if self.daedal_runner_revision:
            out["daedal_runner_revision"] = self.daedal_runner_revision
        if self.worker_task_snapshot_rev:
            out["worker_task_snapshot_rev"] = self.worker_task_snapshot_rev
        if self.blockers:
            out["blockers"] = list(self.blockers)
        if self.runtime_config:
            out["runtime_config"] = dict(self.runtime_config)
        return out

    def config_digest(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating an ExperimentProfile."""

    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def _arm_diff_factors(reference: ArmConfig, candidate: ArmConfig) -> list[str]:
    """Return logical factors that differ between two arms.

    Coupled toggle pairs (e.g., `grace` + `grace_mode`, or `local_callers` +
    `local_callers_backend`) are counted as a single logical factor so that
    turning GRACE on with mode='governed_event' is 1 factor, not 2.
    """
    factors: list[str] = []
    if reference.oracle != candidate.oracle:
        factors.append("oracle")
    if (reference.grace != candidate.grace) or (reference.grace_mode != candidate.grace_mode):
        factors.append("grace")
    if reference.legacy_facts != candidate.legacy_facts:
        factors.append("legacy_facts")
    if (reference.local_callers != candidate.local_callers) or (
        reference.local_callers_backend != candidate.local_callers_backend
    ):
        factors.append("local_callers")
    if reference.local_callers_mode != candidate.local_callers_mode:
        factors.append("caller_contract")
    if reference.read_range != candidate.read_range:
        factors.append("read_range")
    if reference.tdd != candidate.tdd:
        factors.append("tdd")
    if reference.caller_audit != candidate.caller_audit:
        factors.append("caller_audit")
    return factors


def detect_arm_confounding(profile: ExperimentProfile) -> list[str]:
    """Detect confounded arms where multiple factors vary unintentionally.

    Applies strict factor-isolation checks for Tracks A, E, and G:
    - Track A (2x2 factorial): only `oracle` and `grace` may vary across arms;
      `legacy_facts` must remain False (or identical across all arms), and all
      local-context/verification toggles must be held constant.
    - Track E (EVENT vs GOVERNED_EVENT): arms must differ ONLY in `grace_mode`
      (between `event` and `governed_event`), with all other toggles identical.
    - Track G (local context & verification factors): each non-baseline arm must
      vary at most 1 logical factor relative to the baseline arm unless marked
      `is_factorial_combination=True`.
    """
    errors: list[str] = []
    if profile.track not in CONFOUND_CHECKED_TRACKS or len(profile.arms) < 2:
        return errors

    baseline_arms = [a for a in profile.arms if a.is_baseline]
    ref = baseline_arms[0] if baseline_arms else profile.arms[0]

    if profile.track == "A":
        allowed_factors = {"oracle", "grace"}
        for arm in profile.arms:
            if arm.legacy_facts:
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables legacy_facts=True; "
                    "Track A requires --no-facts to avoid confounding GRACE with legacy facts."
                )
            if arm.local_callers or arm.local_callers_backend != "none":
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables local_callers; "
                    "Track A requires --no-local-callers in every arm."
                )
            if arm.local_callers_mode != "passive":
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables local_callers_mode='{arm.local_callers_mode}'; "
                    "Track A requires --local-callers-mode passive (no Caller Contract)."
                )
            if arm.read_range:
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables read_range=True; "
                    "Track A requires --no-local-callers-read-range in every arm."
                )
            if arm.caller_audit:
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables caller_audit=True; "
                    "Track A requires --no-local-callers-audit in every arm."
                )
            if arm.tdd:
                errors.append(
                    f"Track A arm '{arm.arm_id}' enables tdd=True; "
                    "Track A requires --no-tdd in every arm."
                )
            diff = set(_arm_diff_factors(ref, arm))
            unexpected = sorted(diff - allowed_factors)
            if unexpected:
                errors.append(
                    f"Track A arm '{arm.arm_id}' confounds non-factorial factors "
                    f"relative to '{ref.arm_id}': {unexpected}"
                )
            if len(diff) > 1 and not arm.is_factorial_combination:
                errors.append(
                    f"Track A arm '{arm.arm_id}' varies multiple factors {sorted(diff)} "
                    "without is_factorial_combination=True."
                )

    elif profile.track == "E":
        for arm in profile.arms:
            if arm.arm_id == ref.arm_id:
                continue
            diff = _arm_diff_factors(ref, arm)
            if diff != ["grace"]:
                errors.append(
                    f"Track E arm '{arm.arm_id}' confounds factors {diff} relative to "
                    f"'{ref.arm_id}'; Track E may vary only grace/grace_mode."
                )

    elif profile.track == "G":
        for arm in profile.arms:
            if arm.arm_id == ref.arm_id:
                continue
            diff = _arm_diff_factors(ref, arm)
            if len(diff) > 1 and not arm.is_factorial_combination:
                errors.append(
                    f"Track G arm '{arm.arm_id}' varies multiple factors {diff} "
                    f"relative to baseline '{ref.arm_id}' (confounded)."
                )
            if len(diff) == 0:
                errors.append(
                    f"Track G arm '{arm.arm_id}' has identical toggles to baseline '{ref.arm_id}'."
                )

    return errors


def validate_profile(profile: ExperimentProfile) -> ValidationResult:
    """Validate an ExperimentProfile for completeness, consistency, and arm isolation."""
    errors: list[str] = []
    warnings: list[str] = []

    required_strings = {
        "experiment_id": profile.experiment_id,
        "model_profile": profile.model_profile,
        "daedal_revision": profile.daedal_revision,
        "oracle_revision": profile.oracle_revision,
        "oracle_index": profile.oracle_index,
        "grace_revision": profile.grace_revision,
        "grace_bank_digest": profile.grace_bank_digest,
        "output_dir": profile.output_dir,
    }
    for field_name, value in required_strings.items():
        if not value:
            errors.append(f"Missing required field: {field_name}")

    if profile.track not in VALID_TRACKS:
        errors.append(f"Invalid track '{profile.track}'; expected one of {VALID_TRACKS}")

    if profile.status not in VALID_STATUSES:
        errors.append(f"Invalid status '{profile.status}'; expected one of {VALID_STATUSES}")

    if profile.replicate_blocks < 1:
        errors.append("replicate_blocks must be >= 1")

    if not profile.task_corpus:
        errors.append("task_corpus must be a non-empty mapping")

    if not profile.evaluator:
        errors.append("evaluator must be a non-empty mapping")

    if not profile.resource_budget:
        errors.append("resource_budget must be a non-empty mapping")

    if not profile.isolation_policy:
        errors.append("isolation_policy must be a non-empty mapping")

    if not profile.resume_policy:
        errors.append("resume_policy must be a non-empty mapping")

    if not profile.arms:
        errors.append("Profile must define at least one arm")
    else:
        seen_ids: set[str] = set()
        for arm in profile.arms:
            if not arm.arm_id:
                errors.append("Encountered arm with empty arm_id")
            elif arm.arm_id in seen_ids:
                errors.append(f"Duplicate arm_id '{arm.arm_id}'")
            else:
                seen_ids.add(arm.arm_id)

            if arm.grace_mode not in VALID_GRACE_MODES:
                errors.append(
                    f"Arm '{arm.arm_id}' has invalid grace_mode '{arm.grace_mode}'; "
                    f"expected one of {VALID_GRACE_MODES}"
                )
            if not arm.grace and arm.grace_mode != "off":
                errors.append(
                    f"Arm '{arm.arm_id}' has grace=False but grace_mode='{arm.grace_mode}'"
                )
            if arm.grace and arm.grace_mode == "off":
                errors.append(
                    f"Arm '{arm.arm_id}' has grace=True but grace_mode='off'"
                )
            if arm.local_callers_backend not in VALID_LOCAL_CALLERS_BACKENDS:
                errors.append(
                    f"Arm '{arm.arm_id}' has invalid local_callers_backend "
                    f"'{arm.local_callers_backend}'"
                )
            if not arm.local_callers and arm.local_callers_backend != "none":
                errors.append(
                    f"Arm '{arm.arm_id}' has local_callers=False but "
                    f"local_callers_backend='{arm.local_callers_backend}'"
                )
            if arm.local_callers and arm.local_callers_backend == "none":
                errors.append(
                    f"Arm '{arm.arm_id}' has local_callers=True but "
                    "local_callers_backend='none'"
                )

    errors.extend(detect_arm_confounding(profile))

    if profile.isolation_policy.get("cloud_fallback_allowed", False):
        errors.append("isolation_policy.cloud_fallback_allowed must be False")

    if not profile.sampling:
        warnings.append("sampling parameters are empty; defaults will be assumed")

    return ValidationResult(valid=not errors, errors=tuple(errors), warnings=tuple(warnings))


def load_profile(path: Path | str) -> ExperimentProfile:
    """Load an ExperimentProfile from a JSON file."""
    file_path = Path(path)
    data = json.loads(file_path.read_text(encoding="utf-8"))
    return ExperimentProfile.from_dict(data)


def list_profile_paths(profiles_dir: Path | str | None = None) -> list[Path]:
    """Return sorted declarative profile JSON paths."""
    base = Path(profiles_dir) if profiles_dir is not None else Path(__file__).parent / "profiles"
    if not base.is_dir():
        return []
    return sorted(p for p in base.glob("*.json") if p.is_file())


def find_unfrozen_pins(profile: ExperimentProfile) -> tuple[str, ...]:
    """Return field names whose values are explicitly marked UNFROZEN."""
    unfrozen: list[str] = []
    checks = (
        ("daedal_revision", profile.daedal_revision),
        ("daedal_runner_revision", profile.daedal_runner_revision),
        ("worker_task_snapshot_rev", profile.worker_task_snapshot_rev),
        ("oracle_revision", profile.oracle_revision),
        ("oracle_index", profile.oracle_index),
        ("grace_revision", profile.grace_revision),
        ("grace_bank_digest", profile.grace_bank_digest),
        ("evaluator.executable_path", str(profile.evaluator.get("executable_path", ""))),
    )
    for field_name, value in checks:
        if value and value.strip().upper().startswith("UNFROZEN"):
            unfrozen.append(field_name)
    return tuple(unfrozen)
