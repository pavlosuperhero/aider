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


def _run_preflight_checks(
    profile: ExperimentProfile,
    qwen_baseline_path: Path,
) -> dict[str, Any]:
    """Static preflight validation with zero LLM/network calls."""
    prof_validation = validate_profile(profile)
    if not qwen_baseline_path.is_file():
        return {
            "status": STATUS_BLOCKED_LOCAL_QWEN,
            "ready_for_authorized_run": False,
            "live_inference_calls": 0,
            "profile_validation": prof_validation.to_dict(),
            "qwen_provenance": {
                "status": STATUS_BLOCKED_LOCAL_QWEN,
                "valid": False,
                "errors": [f"Qwen baseline file not found: {qwen_baseline_path}"],
            },
        }

    qwen_profile = load_qwen_baseline(qwen_baseline_path)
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


def run_experiment(
    profile: ExperimentProfile,
    *,
    ledger_path: Path | str,
    qwen_baseline_path: Path | str = DEFAULT_QWEN_BASELINE_PATH,
    authorize_live_inference: bool = False,
    worker_adapter: WorkerAdapter | None = None,
    qualification_report: EvaluatorQualificationReport | None = None,
    require_qualification: bool = False,
    verification_ledger: CandidateVerificationLedger | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute a trial profile ONLY when live inference is explicitly authorized, preflight passes, and evaluator qualification succeeds."""
    preflight = _run_preflight_checks(profile, Path(qwen_baseline_path))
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
    if require_qualification and qualification_report is None:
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
    for slot in ledger.all_slots():
        if not ledger.can_dispatch(slot.slot_id):
            continue
        ledger.transition(slot.slot_id, "LAUNCHED")
        dispatched.append(slot.slot_id)
        try:
            outcome = worker_adapter(slot, profile)
            state = str(outcome.get("state", "COMPLETED"))
            metrics = outcome.get("metrics")
            notes = str(outcome.get("notes", ""))
            if _record_outcome_receipt(v_ledger, outcome):
                receipts_recorded += 1
            ledger.transition(slot.slot_id, state, notes=notes, metrics=metrics)
        except Exception as exc:
            ledger.transition(slot.slot_id, "FAILED", notes=f"worker_error: {exc}")

    return (
        0,
        {
            "status": "COMPLETED",
            "experiment_id": profile.experiment_id,
            "dispatched_slots": len(dispatched),
            "verification_receipts_recorded": receipts_recorded,
            "reconciliation": ledger.reconcile_for_resume(),
        },
    )


def resume_experiment(
    profile: ExperimentProfile,
    *,
    ledger_path: Path | str,
    qwen_baseline_path: Path | str = DEFAULT_QWEN_BASELINE_PATH,
    authorize_live_inference: bool = False,
    worker_adapter: WorkerAdapter | None = None,
    qualification_report: EvaluatorQualificationReport | None = None,
    require_qualification: bool = False,
    verification_ledger: CandidateVerificationLedger | None = None,
) -> tuple[int, dict[str, Any]]:
    """Resume an existing SlotLedger without ever re-dispatching LAUNCHED or COMPLETED slots."""
    preflight = _run_preflight_checks(profile, Path(qwen_baseline_path))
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
    if require_qualification and qualification_report is None:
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
            metrics = outcome.get("metrics")
            notes = str(outcome.get("notes", ""))
            if _record_outcome_receipt(v_ledger, outcome):
                receipts_recorded += 1
            ledger.transition(slot_id, state, notes=notes, metrics=metrics)
        except Exception as exc:
            ledger.transition(slot_id, "FAILED", notes=f"worker_error: {exc}")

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
            "reconciliation": ledger.reconcile_for_resume(),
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
    report = _run_preflight_checks(profile, Path(args.qwen_baseline))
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
    p_pre.add_argument("--qwen-baseline", default=str(DEFAULT_QWEN_BASELINE_PATH))

    p_run = sub.add_parser("run", help="Guarded live trial execution (requires --authorize-live-inference)")
    p_run.add_argument("--profile", required=True)
    p_run.add_argument("--ledger", required=True)
    p_run.add_argument("--qwen-baseline", default=str(DEFAULT_QWEN_BASELINE_PATH))
    p_run.add_argument("--authorize-live-inference", action="store_true", default=False)

    p_res = sub.add_parser("resume", help="Guarded live resume (requires --authorize-live-inference)")
    p_res.add_argument("--profile", required=True)
    p_res.add_argument("--ledger", required=True)
    p_res.add_argument("--qwen-baseline", default=str(DEFAULT_QWEN_BASELINE_PATH))
    p_res.add_argument("--authorize-live-inference", action="store_true", default=False)

    p_score = sub.add_parser("score", help="Deterministically score a SlotLedger (0 LLM calls)")
    p_score.add_argument("--ledger", required=True)

    p_rep = sub.add_parser("report", help="Generate offline JSON/Markdown summary report (0 LLM calls)")
    p_rep.add_argument("--ledger", required=True)
    p_rep.add_argument("--profile", default=None)
    p_rep.add_argument("--format", choices=("json", "markdown"), default="json")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    worker_adapter: WorkerAdapter | None = None,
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
    elif args.command == "run":
        profile = load_profile(args.profile)
        code, payload = run_experiment(
            profile,
            ledger_path=args.ledger,
            qwen_baseline_path=args.qwen_baseline,
            authorize_live_inference=args.authorize_live_inference,
            worker_adapter=worker_adapter,
        )
    elif args.command == "resume":
        profile = load_profile(args.profile)
        code, payload = resume_experiment(
            profile,
            ledger_path=args.ledger,
            qwen_baseline_path=args.qwen_baseline,
            authorize_live_inference=args.authorize_live_inference,
            worker_adapter=worker_adapter,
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
