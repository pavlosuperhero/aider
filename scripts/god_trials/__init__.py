"""Unified offline GOD (GRACE + Oracle + DAEDAL) trial harness."""

from .cli import main, run_experiment, resume_experiment
from .evaluators import (
    DeterministicEvaluator,
    EvaluationOutcome,
    EvaluatorSpecValidation,
    classify_edit_scope,
    validate_evaluator_spec,
)
from .isolation import (
    ScrubbedSnapshotResult,
    build_scrubbed_snapshot,
    compute_directory_tree_digest,
    generate_seatbelt_profile,
    write_seatbelt_profile,
)
from .ledger import (
    SLOT_STATES,
    SlotLedger,
    SlotRecord,
    generate_sha256_manifest,
    verify_sha256_manifest,
)
from .metrics import (
    CorrectnessMetrics,
    KnowledgePipelineMetrics,
    ResourceEfficiencyMetrics,
    SlotMetrics,
    aggregate_cost_per_accepted_task,
    aggregate_experiment_metrics,
)
from .qwen_profile import (
    STATUS_BLOCKED_LOCAL_QWEN,
    STATUS_DEFERRED_OWNER_APPROVAL,
    QwenBaselineProfile,
    QwenPreflightReport,
    load_qwen_baseline,
    validate_qwen_provenance,
)
from .registry import (
    PoolingCheckResult,
    check_pooling_compatibility,
    load_registry,
    summarize_registry,
    validate_registry,
)
from .replay_transport import (
    FixedPacketReplayTransport,
    ParityCheckResult,
    ReplayPacket,
    verify_early_event_parity,
)
from .schema import (
    ArmConfig,
    ExperimentProfile,
    ValidationResult,
    detect_arm_confounding,
    list_profile_paths,
    load_profile,
    validate_profile,
)

__all__ = [
    "ArmConfig",
    "CorrectnessMetrics",
    "DeterministicEvaluator",
    "EvaluationOutcome",
    "EvaluatorSpecValidation",
    "ExperimentProfile",
    "FixedPacketReplayTransport",
    "KnowledgePipelineMetrics",
    "ParityCheckResult",
    "PoolingCheckResult",
    "QwenBaselineProfile",
    "QwenPreflightReport",
    "ReplayPacket",
    "ResourceEfficiencyMetrics",
    "SLOT_STATES",
    "STATUS_BLOCKED_LOCAL_QWEN",
    "STATUS_DEFERRED_OWNER_APPROVAL",
    "ScrubbedSnapshotResult",
    "SlotLedger",
    "SlotMetrics",
    "SlotRecord",
    "ValidationResult",
    "aggregate_cost_per_accepted_task",
    "aggregate_experiment_metrics",
    "build_scrubbed_snapshot",
    "check_pooling_compatibility",
    "classify_edit_scope",
    "compute_directory_tree_digest",
    "detect_arm_confounding",
    "generate_seatbelt_profile",
    "generate_sha256_manifest",
    "list_profile_paths",
    "load_profile",
    "load_qwen_baseline",
    "load_registry",
    "main",
    "resume_experiment",
    "run_experiment",
    "summarize_registry",
    "validate_evaluator_spec",
    "validate_profile",
    "validate_qwen_provenance",
    "validate_registry",
    "verify_early_event_parity",
    "verify_sha256_manifest",
    "write_seatbelt_profile",
]
