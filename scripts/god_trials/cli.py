"""CLI for the unified offline GOD trial harness.

Subcommands:
  - inventory : Deterministic offline listing of profiles and historical registry (0 LLM calls).
  - validate  : Deterministic offline validation of profiles, Qwen baseline, and registry (0 LLM calls).
  - plan      : Deterministic offline pre-assignment of trial slots (0 LLM calls).
  - dry-run   : Deterministic offline end-to-end simulation without LLM calls (0 LLM calls).
  - preflight : Static configuration & local-Qwen provenance check (0 LLM calls).
  - run       : Guarded live runner; refuses execution unless --authorize-live-inference AND preflight pass.
  - resume    : Guarded live resume; refuses execution unless --authorize-live-inference AND preflight pass.
  - score     : Deterministic offline three-tier scoring of a SlotLedger (0 LLM calls).
  - report    : Deterministic offline JSON/Markdown summary report (0 LLM calls).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Callable, Mapping, Sequence

from .evaluators import EvaluatorQualificationReport
from .evaluators_track_a_smoke import (
    evaluate_workspace as evaluate_track_a_smoke_workspace,
    evaluator_file_digest as track_a_smoke_evaluator_digest,
    run_track_a_smoke_qualification,
)
from .isolation import generate_seatbelt_profile
from .ledger import SlotLedger, SlotRecord
from .metrics import SlotMetrics, aggregate_experiment_metrics
from .qwen_profile import (
    STATUS_BLOCKED_LOCAL_QWEN,
    STATUS_DEFERRED_OWNER_APPROVAL,
    load_qwen_baseline,
    validate_qwen_provenance,
)
from .qwen_worker import (
    LocalQwenWorkerAdapter,
    LocalQwenWorkerConfig,
    SubprocessRunner,
    probe_local_qwen_environment,
)
from .registry import load_registry, summarize_registry, validate_registry
from .schema import (
    ExperimentProfile,
    find_unfrozen_pins,
    list_profile_paths,
    load_profile,
    validate_profile,
)
from .verification import CandidateVerificationLedger, TestVerificationReceipt

WorkerAdapter = Callable[[SlotRecord, ExperimentProfile], Mapping[str, Any]]

DEFAULT_PROFILES_DIR = Path(__file__).parent / "profiles"
DEFAULT_DOCS_DIR = Path(__file__).resolve().parents[2] / "docs" / "grace-integration"
DEFAULT_REGISTRY_PATH = DEFAULT_DOCS_DIR / "EXPERIMENT_REGISTRY.jsonl"
DEFAULT_QWEN_BASELINE_PATH = DEFAULT_DOCS_DIR / "QWEN_BASELINE.json"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_planned_slots(
    profile: ExperimentProfile,
    *,
    model_config_digest: str = "",
) -> list[SlotRecord]:
    """Deterministically pre-assign trial slots for a declarative profile."""
    raw_tasks = profile.task_corpus.get("task_ids")
    if isinstance(raw_tasks, list) and raw_tasks:
        task_ids = [str(t) for t in raw_tasks]
    else:
        count = int(profile.task_corpus.get("planned_task_count", 1))
        task_ids = [f"{profile.experiment_id}-task-{i:02d}" for i in range(1, max(count, 1) + 1)]

    evaluator_id = str(profile.evaluator.get("evaluator_id", "unassigned-evaluator"))
    model_digest = model_config_digest or _sha256_text(profile.model_profile)
    slots: list[SlotRecord] = []

    for block in range(1, profile.replicate_blocks + 1):
        for task_id in task_ids:
            for arm in profile.arms:
                slot_id = f"{profile.experiment_id}__b{block:02d}__{task_id}__{arm.arm_id}"
                input_payload = json.dumps(
                    {
                        "experiment_id": profile.experiment_id,
                        "task_id": task_id,
                        "arm": arm.to_dict(),
                        "seed": profile.seed,
                        "replicate_block": block,
                    },
                    sort_keys=True,
                )
                memory_payload = json.dumps(
                    {
                        "grace": arm.grace,
                        "grace_mode": arm.grace_mode,
                        "grace_bank_digest": profile.grace_bank_digest,
                        "oracle": arm.oracle,
                        "oracle_index": profile.oracle_index,
                    },
                    sort_keys=True,
                )
                slots.append(
                    SlotRecord(
                        experiment_id=profile.experiment_id,
                        slot_id=slot_id,
                        task_id=task_id,
                        arm_id=arm.arm_id,
                        replicate_block=block,
                        source_snapshot_digest=_sha256_text(
                            f"{profile.worker_task_snapshot_rev or profile.daedal_revision}:{task_id}"
                        ),
                        input_digest=_sha256_text(input_payload),
                        memory_packet_digest=_sha256_text(memory_payload),
                        model_config_digest=model_digest,
                        expected_evaluator=evaluator_id,
                        state="PENDING",
                    )
                )
    return slots


def _resolve_profiles(profile_arg: str | None, profiles_dir: Path) -> list[Path]:
    if profile_arg:
        candidate = Path(profile_arg)
        if not candidate.is_file():
            raise FileNotFoundError(f"Profile not found: {candidate}")
        return [candidate]
    return list_profile_paths(profiles_dir)


def _resolve_qwen_profile_path(
    profile: ExperimentProfile,
    qwen_baseline_path: Path | str | None,
    source_repo_root: Path | str | None = None,
) -> Path:
    """Resolve the effective Qwen provenance profile path.

    Prefers the profile's declared ``model_profile`` when ``--qwen-baseline`` is not
    explicitly passed, so observed provenance profiles are used instead of silently
    falling back to the old ``QWEN_BASELINE.json`` template.
    """
    if qwen_baseline_path is not None and str(qwen_baseline_path).strip():
        return Path(qwen_baseline_path)
    repo_root = (
        Path(source_repo_root).resolve()
        if source_repo_root is not None
        else Path(__file__).resolve().parents[2]
    )
    if profile.model_profile:
        candidate = Path(profile.model_profile)
        if not candidate.is_absolute():
            candidate = repo_root / candidate
        return candidate
    return DEFAULT_QWEN_BASELINE_PATH


def _run_preflight_checks(
    profile: ExperimentProfile,
    qwen_baseline_path: Path | str | None,
    *,
    source_repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Static preflight validation with zero LLM/network calls."""
    resolved_qwen_path = _resolve_qwen_profile_path(
        profile, qwen_baseline_path, source_repo_root=source_repo_root
    )
    prof_validation = validate_profile(profile)
    if not resolved_qwen_path.is_file():
        return {
            "status": STATUS_BLOCKED_LOCAL_QWEN,
            "ready_for_authorized_run": False,
            "live_inference_calls": 0,
            "qwen_profile_path": str(resolved_qwen_path),
            "profile_validation": prof_validation.to_dict(),
            "qwen_provenance": {
                "status": STATUS_BLOCKED_LOCAL_QWEN,
                "valid": False,
                "errors": [f"Qwen baseline file not found: {resolved_qwen_path}"],
            },
        }

    # Prevent silently falling back to the old template when profile declares an observed profile.
    expected_name = Path(profile.model_profile).name if profile.model_profile else ""
    if (
        expected_name
        and expected_name != DEFAULT_QWEN_BASELINE_PATH.name
        and resolved_qwen_path.name == DEFAULT_QWEN_BASELINE_PATH.name
    ):
        return {
            "status": "OBSERVED_QWEN_PROFILE_REQUIRED",
            "ready_for_authorized_run": False,
            "live_inference_calls": 0,
            "qwen_profile_path": str(resolved_qwen_path),
            "profile_validation": prof_validation.to_dict(),
            "qwen_provenance": {
                "status": "OBSERVED_QWEN_PROFILE_REQUIRED",
                "valid": False,
                "errors": [
                    f"Profile declares observed model_profile {profile.model_profile!r}, "
                    f"refusing fallback to template {resolved_qwen_path.name!r}."
                ],
            },
        }

    qwen_profile = load_qwen_baseline(resolved_qwen_path)
    qwen_report = validate_qwen_provenance(qwen_profile)
    unfrozen_pins = find_unfrozen_pins(profile)
    blockers = list(profile.blockers)
    has_blockers = bool(unfrozen_pins or blockers)
    passed = prof_validation.valid and qwen_report.valid and not has_blockers
    if not prof_validation.valid or not qwen_report.valid:
        status = STATUS_BLOCKED_LOCAL_QWEN
    elif has_blockers:
        status = "BLOCKED_UNFROZEN_PINS"
    else:
        status = STATUS_DEFERRED_OWNER_APPROVAL
    return {
        "status": status,
        "ready_for_authorized_run": passed,
        "live_inference_calls": 0,
        "qwen_profile_path": str(resolved_qwen_path),
        "daedal_runner_revision": profile.daedal_runner_revision or profile.daedal_revision,
        "worker_task_snapshot_rev": profile.worker_task_snapshot_rev or profile.daedal_revision,
        "unfrozen_pins": list(unfrozen_pins),
        "blockers": blockers,
        "profile_validation": prof_validation.to_dict(),
        "qwen_provenance": qwen_report.to_dict(),
    }


def _record_outcome_receipt(
    verification_ledger: CandidateVerificationLedger,
    outcome: Mapping[str, Any],
) -> bool:
    raw = outcome.get("verification_receipt")
    if isinstance(raw, TestVerificationReceipt):
        verification_ledger.record_receipt(raw)
        return True
    if isinstance(raw, Mapping):
        verification_ledger.record_receipt(
            TestVerificationReceipt(
                receipt_id=str(raw["receipt_id"]),
                candidate_digest=str(raw["candidate_digest"]),
                source_snapshot_digest=str(raw.get("source_snapshot_digest", "")),
                evaluator_id=str(raw.get("evaluator_id", "")),
                evaluator_version=str(raw.get("evaluator_version", "")),
                command=str(raw.get("command", "")),
                exit_status=int(raw.get("exit_status", 1)),
                passed=bool(raw.get("passed", False)),
                verification_kind=str(raw.get("verification_kind", "independent_check")),
                artifact_pointer=str(raw.get("artifact_pointer", "")),
            )
        )
        return True
    return False


def _enforce_receipt_gate_on_metrics(
    outcome: Mapping[str, Any],
    v_ledger: CandidateVerificationLedger,
    profile: ExperimentProfile,
) -> tuple[dict[str, Any] | None, bool]:
    """Ensure no slot can be marked accepted without a matching independent PASS receipt."""
    recorded = _record_outcome_receipt(v_ledger, outcome)
    metrics_raw = outcome.get("metrics")
    if not isinstance(metrics_raw, Mapping):
        return None, recorded

    metrics = json.loads(json.dumps(dict(metrics_raw)))
    correctness = metrics.get("correctness")
    if not isinstance(correctness, dict):
        return metrics, recorded

    evaluator_id = str(profile.evaluator.get("evaluator_id", ""))
    workspace_dir = outcome.get("workspace_dir")
    verified_ok = False
    if workspace_dir and Path(str(workspace_dir)).is_dir():
        st = v_ledger.current_status(str(workspace_dir), evaluator_id=evaluator_id or None)
        verified_ok = bool(st.get("is_currently_verified", False))
    elif recorded:
        raw_rcpt = outcome.get("verification_receipt")
        if isinstance(raw_rcpt, Mapping):
            verified_ok = bool(
                raw_rcpt.get("passed")
                and raw_rcpt.get("verification_kind") == "independent_check"
                and (not evaluator_id or raw_rcpt.get("evaluator_id") == evaluator_id)
            )
        elif isinstance(raw_rcpt, TestVerificationReceipt):
            verified_ok = bool(
                raw_rcpt.passed
                and raw_rcpt.verification_kind == "independent_check"
                and (not evaluator_id or raw_rcpt.evaluator_id == evaluator_id)
            )

    if not verified_ok:
        correctness["final_acceptance"] = False
        correctness["accepted_at_1"] = False
        correctness["accepted_within_budget"] = False
    return metrics, recorded


def _auto_qualify_if_configured(
    profile: ExperimentProfile,
    *,
    source_repo_root: Path | str | None = None,
) -> tuple[EvaluatorQualificationReport | None, str | None]:
    """Automatically qualify the configured offline evaluator against the frozen snapshot."""
    exec_path = str(profile.evaluator.get("executable_path", "")).strip()
    if exec_path != "scripts/god_trials/evaluators_track_a_smoke.py":
        return None, None

    expected_digest = str(profile.evaluator.get("evaluator_digest", "")).strip()
    actual_digest = f"sha256:{track_a_smoke_evaluator_digest()}"
    if expected_digest and expected_digest != actual_digest:
        return (
            None,
            f"EVALUATOR_DIGEST_MISMATCH: expected {expected_digest}, observed {actual_digest}",
        )

    snap_rev = profile.worker_task_snapshot_rev or profile.daedal_revision or "HEAD"
    report = run_track_a_smoke_qualification(
        snapshot_digest=snap_rev,
        source_repo_root=source_repo_root,
    )
    return report, None


def run_experiment(
    profile: ExperimentProfile,
    *,
    ledger_path: Path | str,
    qwen_baseline_path: Path | str | None = None,
    authorize_live_inference: bool = False,
    worker_adapter: WorkerAdapter | None = None,
    qualification_report: EvaluatorQualificationReport | None = None,
    require_qualification: bool = False,
    verification_ledger: CandidateVerificationLedger | None = None,
    source_repo_root: Path | str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute a trial profile ONLY when live inference is explicitly authorized, preflight passes, and evaluator qualification succeeds."""
    preflight = _run_preflight_checks(
        profile, qwen_baseline_path, source_repo_root=source_repo_root
    )
    if not authorize_live_inference:
        return (
            2,
            {
                "status": "REFUSED_LIVE_INFERENCE_NOT_AUTHORIZED",
                "error": (
                    "Refusing to run experiment without explicit --authorize-live-inference flag. "
                    "Use 'plan' or 'dry-run' for offline verification (0 LLM calls)."
                ),
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if not preflight["ready_for_authorized_run"]:
        return (
            2,
            {
                "status": preflight["status"],
                "error": "Preflight failed; refusing to dispatch any experimental slots.",
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if qualification_report is None:
        auto_report, digest_err = _auto_qualify_if_configured(
            profile, source_repo_root=source_repo_root
        )
        if digest_err is not None:
            return (
                2,
                {
                    "status": "EVALUATOR_DIGEST_MISMATCH",
                    "error": digest_err,
                    "dispatched_slots": 0,
                    "preflight": preflight,
                },
            )
        qualification_report = auto_report
    if qualification_report is not None and qualification_report.status != "QUALIFIED":
        return (
            2,
            {
                "status": "EVALUATOR_QUALIFICATION_BLOCKED",
                "error": "Evaluator qualification is BLOCKED; refusing to dispatch any slots.",
                "dispatched_slots": 0,
                "qualification": qualification_report.to_dict(),
                "preflight": preflight,
            },
        )
    if (
        (require_qualification or profile.evaluator.get("require_qualification"))
        and qualification_report is None
    ):
        return (
            2,
            {
                "status": "EVALUATOR_QUALIFICATION_REQUIRED",
                "error": "Mandatory WP10 evaluator qualification report missing; refusing dispatch.",
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if worker_adapter is None:
        return (
            2,
            {
                "status": "NO_WORKER_ADAPTER_CONFIGURED",
                "error": (
                    "No worker_adapter configured. Pass --use-local-qwen-adapter for an authorized "
                    "local-Qwen run or inject a test double via worker_adapter."
                ),
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )

    v_ledger = verification_ledger if verification_ledger is not None else CandidateVerificationLedger()
    qwen_digest = str(preflight["qwen_provenance"].get("config_digest", ""))
    ledger = SlotLedger(ledger_path)
    planned = build_planned_slots(profile, model_config_digest=qwen_digest)
    ledger.preassign(planned)

    dispatched: list[str] = []
    receipts_recorded = 0
    infra_abort_error: str | None = None
    failed_slot_id: str | None = None
    for slot in ledger.all_slots():
        if not ledger.can_dispatch(slot.slot_id):
            continue
        ledger.transition(slot.slot_id, "LAUNCHED")
        dispatched.append(slot.slot_id)
        try:
            outcome = worker_adapter(slot, profile)
            state = str(outcome.get("state", "COMPLETED"))
            is_infra = bool(outcome.get("infra_failure")) or state == "FAILED"
            metrics, rec_ok = _enforce_receipt_gate_on_metrics(outcome, v_ledger, profile)
            if rec_ok:
                receipts_recorded += 1
            notes = str(outcome.get("notes", ""))
            ledger.transition(slot.slot_id, "FAILED" if is_infra else state, notes=notes, metrics=metrics)
            if is_infra:
                failed_slot_id = slot.slot_id
                infra_abort_error = str(outcome.get("infra_error") or notes or "infrastructure failure")
                break
        except Exception as exc:
            ledger.transition(slot.slot_id, "FAILED", notes=f"worker_error: {exc}")
            failed_slot_id = slot.slot_id
            infra_abort_error = f"worker_error: {exc}"
            break

    reconciliation = ledger.reconcile_for_resume()
    if infra_abort_error is not None:
        return (
            2,
            {
                "status": "ABORTED_INFRA_FAILURE",
                "experiment_id": profile.experiment_id,
                "failed_slot_id": failed_slot_id,
                "error": infra_abort_error,
                "dispatched_slots": len(dispatched),
                "aborted_remaining_slots": len(reconciliation["dispatchable_pending"]),
                "verification_receipts_recorded": receipts_recorded,
                "qualification_status": (
                    qualification_report.status if qualification_report is not None else "NOT_RUN"
                ),
                "reconciliation": reconciliation,
            },
        )

    return (
        0,
        {
            "status": "COMPLETED",
            "experiment_id": profile.experiment_id,
            "dispatched_slots": len(dispatched),
            "verification_receipts_recorded": receipts_recorded,
            "qualification_status": (
                qualification_report.status if qualification_report is not None else "NOT_RUN"
            ),
            "reconciliation": reconciliation,
        },
    )


def resume_experiment(
    profile: ExperimentProfile,
    *,
    ledger_path: Path | str,
    qwen_baseline_path: Path | str | None = None,
    authorize_live_inference: bool = False,
    worker_adapter: WorkerAdapter | None = None,
    qualification_report: EvaluatorQualificationReport | None = None,
    require_qualification: bool = False,
    verification_ledger: CandidateVerificationLedger | None = None,
    source_repo_root: Path | str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Resume an existing SlotLedger without ever re-dispatching LAUNCHED or COMPLETED slots."""
    preflight = _run_preflight_checks(
        profile, qwen_baseline_path, source_repo_root=source_repo_root
    )
    if not authorize_live_inference:
        return (
            2,
            {
                "status": "REFUSED_LIVE_INFERENCE_NOT_AUTHORIZED",
                "error": (
                    "Refusing to resume experiment without explicit --authorize-live-inference flag."
                ),
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if not preflight["ready_for_authorized_run"]:
        return (
            2,
            {
                "status": preflight["status"],
                "error": "Preflight failed; refusing to resume.",
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if qualification_report is None:
        auto_report, digest_err = _auto_qualify_if_configured(
            profile, source_repo_root=source_repo_root
        )
        if digest_err is not None:
            return (
                2,
                {
                    "status": "EVALUATOR_DIGEST_MISMATCH",
                    "error": digest_err,
                    "dispatched_slots": 0,
                    "preflight": preflight,
                },
            )
        qualification_report = auto_report
    if qualification_report is not None and qualification_report.status != "QUALIFIED":
        return (
            2,
            {
                "status": "EVALUATOR_QUALIFICATION_BLOCKED",
                "error": "Evaluator qualification is BLOCKED; refusing to resume.",
                "dispatched_slots": 0,
                "qualification": qualification_report.to_dict(),
                "preflight": preflight,
            },
        )
    if (
        (require_qualification or profile.evaluator.get("require_qualification"))
        and qualification_report is None
    ):
        return (
            2,
            {
                "status": "EVALUATOR_QUALIFICATION_REQUIRED",
                "error": "Mandatory WP10 evaluator qualification report missing; refusing resume.",
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )
    if worker_adapter is None:
        return (
            2,
            {
                "status": "NO_WORKER_ADAPTER_CONFIGURED",
                "error": "No worker_adapter configured for resume execution.",
                "dispatched_slots": 0,
                "preflight": preflight,
            },
        )

    v_ledger = verification_ledger if verification_ledger is not None else CandidateVerificationLedger()
    ledger = SlotLedger(ledger_path)
    before = ledger.reconcile_for_resume()
    dispatched: list[str] = []
    receipts_recorded = 0
    infra_abort_error: str | None = None
    failed_slot_id: str | None = None
    for slot_id in before["dispatchable_pending"]:
        if not ledger.can_dispatch(slot_id):
            continue
        slot = ledger.get(slot_id)
        if slot is None:
            continue
        ledger.transition(slot_id, "LAUNCHED")
        dispatched.append(slot_id)
        try:
            outcome = worker_adapter(slot, profile)
            state = str(outcome.get("state", "COMPLETED"))
            is_infra = bool(outcome.get("infra_failure")) or state == "FAILED"
            metrics, rec_ok = _enforce_receipt_gate_on_metrics(outcome, v_ledger, profile)
            if rec_ok:
                receipts_recorded += 1
            notes = str(outcome.get("notes", ""))
            ledger.transition(slot_id, "FAILED" if is_infra else state, notes=notes, metrics=metrics)
            if is_infra:
                failed_slot_id = slot_id
                infra_abort_error = str(outcome.get("infra_error") or notes or "infrastructure failure")
                break
        except Exception as exc:
            ledger.transition(slot_id, "FAILED", notes=f"worker_error: {exc}")
            failed_slot_id = slot_id
            infra_abort_error = f"worker_error: {exc}"
            break

    reconciliation = ledger.reconcile_for_resume()
    if infra_abort_error is not None:
        return (
            2,
            {
                "status": "ABORTED_INFRA_FAILURE",
                "experiment_id": profile.experiment_id,
                "failed_slot_id": failed_slot_id,
                "error": infra_abort_error,
                "dispatched_slots": len(dispatched),
                "aborted_remaining_slots": len(reconciliation["dispatchable_pending"]),
                "verification_receipts_recorded": receipts_recorded,
                "skipped_launched_or_completed": (
                    len(before["blocked_launched_in_flight"]) + len(before["completed"])
                ),
                "reconciliation": reconciliation,
            },
        )

    return (
        0,
        {
            "status": "RESUMED",
            "experiment_id": profile.experiment_id,
            "dispatched_slots": len(dispatched),
            "verification_receipts_recorded": receipts_recorded,
            "skipped_launched_or_completed": (
                len(before["blocked_launched_in_flight"]) + len(before["completed"])
            ),
            "reconciliation": reconciliation,
        },
    )


def _cmd_inventory(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    profile_paths = list_profile_paths(Path(args.profiles_dir))
    profiles_summary: list[dict[str, Any]] = []
    for p in profile_paths:
        prof = load_profile(p)
        profiles_summary.append(
            {
                "path": p.name,
                "experiment_id": prof.experiment_id,
                "track": prof.track,
                "status": prof.status,
                "arms": [a.arm_id for a in prof.arms],
                "replicate_blocks": prof.replicate_blocks,
            }
        )

    registry_summary: dict[str, Any] = {}
    registry_path = Path(args.registry)
    if registry_path.is_file():
        registry_summary = summarize_registry(load_registry(registry_path))

    return (
        0,
        {
            "live_inference_calls": 0,
            "profiles_count": len(profiles_summary),
            "profiles": profiles_summary,
            "historical_registry": registry_summary,
        },
    )


def _cmd_validate(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    paths = _resolve_profiles(args.profile, Path(args.profiles_dir))
    results: list[dict[str, Any]] = []
    all_valid = True

    for p in paths:
        prof = load_profile(p)
        res = validate_profile(prof)
        if not res.valid:
            all_valid = False
        results.append(
            {
                "path": str(p),
                "experiment_id": prof.experiment_id,
                "track": prof.track,
                **res.to_dict(),
            }
        )

    qwen_result: dict[str, Any] | None = None
    qwen_path = Path(args.qwen_baseline)
    if qwen_path.is_file():
        qwen_report = validate_qwen_provenance(load_qwen_baseline(qwen_path))
        qwen_result = qwen_report.to_dict()
        if not qwen_report.valid:
            all_valid = False

    registry_result: dict[str, Any] | None = None
    reg_path = Path(args.registry)
    if reg_path.is_file():
        registry_result = validate_registry(load_registry(reg_path))
        if not registry_result["valid"]:
            all_valid = False

    return (
        0 if all_valid else 1,
        {
            "valid": all_valid,
            "live_inference_calls": 0,
            "profiles": results,
            "qwen_baseline": qwen_result,
            "historical_registry": registry_result,
        },
    )


def _cmd_plan(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    profile = load_profile(args.profile)
    validation = validate_profile(profile)
    if not validation.valid:
        return (1, {"valid": False, "errors": list(validation.errors), "live_inference_calls": 0})

    slots = build_planned_slots(profile)
    if args.ledger:
        ledger = SlotLedger(args.ledger)
        ledger.preassign(slots)

    return (
        0,
        {
            "experiment_id": profile.experiment_id,
            "track": profile.track,
            "status": profile.status,
            "config_digest": profile.config_digest(),
            "planned_slots": len(slots),
            "slots": [s.to_dict() for s in slots],
            "live_inference_calls": 0,
        },
    )


def _cmd_dry_run(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    profile = load_profile(args.profile)
    validation = validate_profile(profile)
    if not validation.valid:
        return (1, {"valid": False, "errors": list(validation.errors), "live_inference_calls": 0})

    slots = build_planned_slots(profile)
    seatbelt_preview = generate_seatbelt_profile(
        workspace_dir=Path(profile.output_dir) / "dry_run_workspace",
    )
    return (
        0,
        {
            "mode": "dry-run",
            "experiment_id": profile.experiment_id,
            "track": profile.track,
            "status": profile.status,
            "planned_slots": len(slots),
            "arms": [a.arm_id for a in profile.arms],
            "seatbelt_profile_sha256": _sha256_text(seatbelt_preview),
            "dispatched_experimental_worker_sessions": 0,
            "live_inference_calls": 0,
        },
    )


def _cmd_preflight(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    profile = load_profile(args.profile)
    report = _run_preflight_checks(profile, args.qwen_baseline)
    code = 0 if report["ready_for_authorized_run"] else 1
    return (code, report)


def _cmd_score(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    ledger = SlotLedger(args.ledger)
    slot_metrics: list[SlotMetrics] = []
    for slot in ledger.all_slots():
        if slot.metrics is not None:
            payload = dict(slot.metrics)
            payload.setdefault("slot_id", slot.slot_id)
            payload.setdefault("task_id", slot.task_id)
            payload.setdefault("arm_id", slot.arm_id)
            slot_metrics.append(SlotMetrics.from_dict(payload))
    summary = aggregate_experiment_metrics(slot_metrics)
    return (
        0,
        {
            "ledger_path": str(args.ledger),
            "scored_slots": len(slot_metrics),
            "total_ledger_slots": len(ledger.all_slots()),
            "metrics": summary,
            "live_inference_calls": 0,
        },
    )


def _cmd_report(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    score_rc, score_payload = _cmd_score(args)
    if score_rc != 0:
        return (score_rc, score_payload)

    report_payload: dict[str, Any] = {
        "report_format": args.format,
        "live_inference_calls": 0,
        **score_payload,
    }
    if args.profile:
        prof = load_profile(args.profile)
        report_payload["experiment_id"] = prof.experiment_id
        report_payload["track"] = prof.track
        report_payload["status"] = prof.status

    return (0, report_payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m scripts.god_trials",
        description=(
            "Unified offline GOD (GRACE + Oracle + DAEDAL) trial harness. "
            "Offline subcommands make 0 LLM calls; run/resume require --authorize-live-inference."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_inv = sub.add_parser("inventory", help="List declarative trial profiles and historical registry (0 LLM calls)")
    p_inv.add_argument("--profiles-dir", default=str(DEFAULT_PROFILES_DIR))
    p_inv.add_argument("--registry", default=str(DEFAULT_REGISTRY_PATH))

    p_val = sub.add_parser("validate", help="Validate experiment profiles, Qwen baseline, and registry (0 LLM calls)")
    p_val.add_argument("--profile", default=None, help="Single profile JSON to validate (default: all)")
    p_val.add_argument("--profiles-dir", default=str(DEFAULT_PROFILES_DIR))
    p_val.add_argument("--qwen-baseline", default=str(DEFAULT_QWEN_BASELINE_PATH))
    p_val.add_argument("--registry", default=str(DEFAULT_REGISTRY_PATH))

    p_plan = sub.add_parser("plan", help="Deterministically pre-assign trial slots (0 LLM calls)")
    p_plan.add_argument("--profile", required=True)
    p_plan.add_argument("--ledger", default=None, help="Optional SlotLedger JSONL output path")

    p_dry = sub.add_parser("dry-run", help="Run deterministic offline simulation with 0 LLM calls")
    p_dry.add_argument("--profile", required=True)

    p_pre = sub.add_parser("preflight", help="Static config and local-Qwen provenance preflight (0 LLM calls)")
    p_pre.add_argument("--profile", required=True)
    p_pre.add_argument("--qwen-baseline", default=None)

    p_run = sub.add_parser("run", help="Guarded live trial execution (requires --authorize-live-inference)")
    p_run.add_argument("--profile", required=True)
    p_run.add_argument("--ledger", required=True)
    p_run.add_argument("--qwen-baseline", default=None)
    p_run.add_argument("--authorize-live-inference", action="store_true", default=False)
    p_run.add_argument("--use-local-qwen-adapter", action="store_true", default=False)
    p_run.add_argument("--workspace-dir", default=None)
    p_run.add_argument("--grace-cli", default=None)
    p_run.add_argument("--oracle-base-url", default="http://127.0.0.1:8742")

    p_res = sub.add_parser("resume", help="Guarded live resume (requires --authorize-live-inference)")
    p_res.add_argument("--profile", required=True)
    p_res.add_argument("--ledger", required=True)
    p_res.add_argument("--qwen-baseline", default=None)
    p_res.add_argument("--authorize-live-inference", action="store_true", default=False)
    p_res.add_argument("--use-local-qwen-adapter", action="store_true", default=False)
    p_res.add_argument("--workspace-dir", default=None)
    p_res.add_argument("--grace-cli", default=None)
    p_res.add_argument("--oracle-base-url", default="http://127.0.0.1:8742")

    p_score = sub.add_parser("score", help="Deterministically score a SlotLedger (0 LLM calls)")
    p_score.add_argument("--ledger", required=True)

    p_rep = sub.add_parser("report", help="Generate offline JSON/Markdown summary report (0 LLM calls)")
    p_rep.add_argument("--ledger", required=True)
    p_rep.add_argument("--profile", default=None)
    p_rep.add_argument("--format", choices=("json", "markdown"), default="json")

    return parser


def _build_cli_qwen_adapter(
    profile: ExperimentProfile,
    args: argparse.Namespace,
    *,
    subprocess_runner: SubprocessRunner | None = None,
    source_repo_root: Path | str | None = None,
) -> LocalQwenWorkerAdapter:
    resolved_qwen = _resolve_qwen_profile_path(
        profile, args.qwen_baseline, source_repo_root=source_repo_root
    )
    qwen_prof = load_qwen_baseline(resolved_qwen)
    repo_root = (
        Path(source_repo_root).resolve()
        if source_repo_root is not None
        else Path(__file__).resolve().parents[2]
    )
    ws_dir = (
        Path(args.workspace_dir).resolve()
        if args.workspace_dir
        else Path(args.ledger).resolve().parent / f"{profile.experiment_id}_workspaces"
    )
    cfg = LocalQwenWorkerConfig(
        endpoint_base_url=qwen_prof.effective_endpoint,
        model_id=qwen_prof.model_artifact,
        source_repo_root=str(repo_root),
        runner_repo_root=str(repo_root),
        workspace_base_dir=str(ws_dir),
        timeout_seconds=float(profile.resource_budget.get("max_wall_seconds_per_slot", 300.0)),
        concurrency=qwen_prof.concurrency,
        grace_cli_path=args.grace_cli,
        oracle_base_url=args.oracle_base_url,
        cloud_fallback_allowed=qwen_prof.cloud_fallback_allowed,
        use_seatbelt=bool(profile.isolation_policy.get("seatbelt_profile_required", True)),
        context_limit=qwen_prof.context_length,
    )
    exec_path = str(profile.evaluator.get("executable_path", "")).strip()
    evaluator = (
        (lambda slot, ws, prof: evaluate_track_a_smoke_workspace(ws, task_id=slot.task_id))
        if exec_path == "scripts/god_trials/evaluators_track_a_smoke.py"
        else None
    )
    return LocalQwenWorkerAdapter(
        cfg,
        subprocess_runner=subprocess_runner,
        evaluator=evaluator,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    worker_adapter: WorkerAdapter | None = None,
    subprocess_runner: SubprocessRunner | None = None,
    source_repo_root: Path | str | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "inventory":
        code, payload = _cmd_inventory(args)
    elif args.command == "validate":
        code, payload = _cmd_validate(args)
    elif args.command == "plan":
        code, payload = _cmd_plan(args)
    elif args.command == "dry-run":
        code, payload = _cmd_dry_run(args)
    elif args.command == "preflight":
        code, payload = _cmd_preflight(args)
    elif args.command in ("run", "resume"):
        profile = load_profile(args.profile)
        effective_adapter = worker_adapter
        if effective_adapter is None and args.authorize_live_inference and (
            args.use_local_qwen_adapter
            or subprocess_runner is not None
            or str(profile.evaluator.get("executable_path", "")).strip()
            == "scripts/god_trials/evaluators_track_a_smoke.py"
        ):
            effective_adapter = _build_cli_qwen_adapter(
                profile,
                args,
                subprocess_runner=subprocess_runner,
                source_repo_root=source_repo_root,
            )
        fn = run_experiment if args.command == "run" else resume_experiment
        code, payload = fn(
            profile,
            ledger_path=args.ledger,
            qwen_baseline_path=args.qwen_baseline,
            authorize_live_inference=args.authorize_live_inference,
            worker_adapter=effective_adapter,
            source_repo_root=source_repo_root,
        )
    elif args.command == "score":
        code, payload = _cmd_score(args)
    elif args.command == "report":
        code, payload = _cmd_report(args)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    if args.command == "report" and args.format == "markdown":
        print(f"# GOD Trial Report\n\n```json\n{json.dumps(payload, indent=2, sort_keys=True)}\n```")
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))
    return code
