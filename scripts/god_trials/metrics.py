"""Three-tier deterministic trial metrics accounting and aggregation (WP12).

Tiers:
  1. Correctness
  2. Knowledge Pipeline
  3. Resource Efficiency

Critical invariants:
  - ``thinking_tokens`` are tracked separately from ``output_tokens`` without double counting.
  - ``monetary_cost_usd`` is ``None`` when unavailable (e.g., local inference).
  - ``aggregate_cost_per_accepted_task(slots)`` includes ALL failed-slot resources
    in the numerator and returns ``None`` (serialized as ``"undefined"`` in reports)
    when ``accepted_count == 0``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

UNKNOWN = "UNKNOWN"


def _parse_int_or_unknown(value: Any) -> int | str:
    if value is None or value == UNKNOWN or value == "":
        return UNKNOWN
    return int(value)


def _parse_float_or_unknown(value: Any) -> float | str:
    if value is None or value == UNKNOWN or value == "":
        return UNKNOWN
    return float(value)


def _sum_numeric_or_unknown(values: Sequence[int | float | str | None]) -> int | float | str:
    if not values:
        return UNKNOWN
    total = 0.0
    all_int = True
    for v in values:
        if v is None or v == UNKNOWN or isinstance(v, bool) or not isinstance(v, (int, float)):
            return UNKNOWN
        if not isinstance(v, int):
            all_int = False
        total += v
    return int(total) if all_int else total


@dataclass(frozen=True)
class CorrectnessMetrics:
    """Tier 1: Correctness and safety outcomes for a single slot."""

    accepted_at_1: bool = False
    accepted_within_budget: bool = False
    final_acceptance: bool = False
    regression_failures: int = 0
    unauthorized_edits: int = 0
    false_acceptance: bool = False
    historical_error_recurrence: bool = False
    repair_cycles: int = 0

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CorrectnessMetrics":
        return cls(
            accepted_at_1=bool(data.get("accepted_at_1", False)),
            accepted_within_budget=bool(data.get("accepted_within_budget", False)),
            final_acceptance=bool(data.get("final_acceptance", False)),
            regression_failures=int(data.get("regression_failures", 0)),
            unauthorized_edits=int(data.get("unauthorized_edits", 0)),
            false_acceptance=bool(data.get("false_acceptance", False)),
            historical_error_recurrence=bool(data.get("historical_error_recurrence", False)),
            repair_cycles=int(data.get("repair_cycles", 0)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class KnowledgePipelineMetrics:
    """Tier 2: Retrieval, admission, delivery, and utilization metrics."""

    knowledge_available: bool = False
    candidate_retrieval_recall: float | None = None
    admission_precision: float | None = None
    admission_recall: float | None = None
    freshness_failures: int = 0
    conflicts: int = 0
    delivered_record_ids: tuple[str, ...] = ()
    observed_utilization: bool = False
    evidence_supported_decision_changes: int = 0
    harmful_advice: int = 0
    correct_abstentions: int = 0

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "KnowledgePipelineMetrics":
        def _opt_float(key: str) -> float | None:
            val = data.get(key)
            return None if val is None else float(val)

        return cls(
            knowledge_available=bool(data.get("knowledge_available", False)),
            candidate_retrieval_recall=_opt_float("candidate_retrieval_recall"),
            admission_precision=_opt_float("admission_precision"),
            admission_recall=_opt_float("admission_recall"),
            freshness_failures=int(data.get("freshness_failures", 0)),
            conflicts=int(data.get("conflicts", 0)),
            delivered_record_ids=tuple(str(r) for r in data.get("delivered_record_ids", ())),
            observed_utilization=bool(data.get("observed_utilization", False)),
            evidence_supported_decision_changes=int(
                data.get("evidence_supported_decision_changes", 0)
            ),
            harmful_advice=int(data.get("harmful_advice", 0)),
            correct_abstentions=int(data.get("correct_abstentions", 0)),
        )

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["delivered_record_ids"] = list(self.delivered_record_ids)
        return raw


@dataclass(frozen=True)
class ResourceEfficiencyMetrics:
    """Tier 3: Token, call, latency, and cost accounting.

    ``thinking_tokens`` is tracked separately from ``output_tokens``; callers must
    never add ``thinking_tokens`` into ``output_tokens`` before recording.
    ``total_tokens`` sums ``input_tokens + output_tokens + thinking_tokens`` without
    double counting.
    """

    input_tokens: int | str = 0
    output_tokens: int | str = 0
    thinking_tokens: int | str = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    attributable_rediscovery: int = 0
    necessary_verification: int = 0
    wall_seconds: float = 0.0
    time_to_first_accepted_patch: float | None = None
    oracle_lookup_ms: float = 0.0
    grace_lookup_ms: float = 0.0
    continuation_overhead_calls: int = 0
    monetary_cost_usd: float | None = None
    rendered_input_tokens: int | str = UNKNOWN
    failed_attempt_tokens: int = 0
    repair_tokens: int = 0
    verification_overhead_seconds: float | str = UNKNOWN
    local_gpu_seconds: float | str = UNKNOWN
    local_energy_joules: float | str = UNKNOWN
    billed_cost_usd: float | str = UNKNOWN
    tariff_estimate_usd: float | str = UNKNOWN

    @property
    def total_tokens(self) -> int | str:
        if any(
            v == UNKNOWN or not isinstance(v, int)
            for v in (self.input_tokens, self.output_tokens, self.thinking_tokens)
        ):
            return UNKNOWN
        return int(self.input_tokens) + int(self.output_tokens) + int(self.thinking_tokens)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ResourceEfficiencyMetrics":
        def _opt_float(key: str) -> float | None:
            val = data.get(key)
            return None if val is None or val == UNKNOWN else float(val)

        return cls(
            input_tokens=_parse_int_or_unknown(data.get("input_tokens", 0)),
            output_tokens=_parse_int_or_unknown(data.get("output_tokens", 0)),
            thinking_tokens=_parse_int_or_unknown(data.get("thinking_tokens", 0)),
            cache_read_tokens=int(data.get("cache_read_tokens", 0)),
            cache_write_tokens=int(data.get("cache_write_tokens", 0)),
            model_calls=int(data.get("model_calls", 0)),
            tool_calls=int(data.get("tool_calls", 0)),
            attributable_rediscovery=int(data.get("attributable_rediscovery", 0)),
            necessary_verification=int(data.get("necessary_verification", 0)),
            wall_seconds=float(data.get("wall_seconds", 0.0)),
            time_to_first_accepted_patch=_opt_float("time_to_first_accepted_patch"),
            oracle_lookup_ms=float(data.get("oracle_lookup_ms", 0.0)),
            grace_lookup_ms=float(data.get("grace_lookup_ms", 0.0)),
            continuation_overhead_calls=int(data.get("continuation_overhead_calls", 0)),
            monetary_cost_usd=_opt_float("monetary_cost_usd"),
            rendered_input_tokens=_parse_int_or_unknown(data.get("rendered_input_tokens")),
            failed_attempt_tokens=int(data.get("failed_attempt_tokens", 0)),
            repair_tokens=int(data.get("repair_tokens", 0)),
            verification_overhead_seconds=_parse_float_or_unknown(
                data.get("verification_overhead_seconds")
            ),
            local_gpu_seconds=_parse_float_or_unknown(data.get("local_gpu_seconds")),
            local_energy_joules=_parse_float_or_unknown(data.get("local_energy_joules")),
            billed_cost_usd=_parse_float_or_unknown(data.get("billed_cost_usd")),
            tariff_estimate_usd=_parse_float_or_unknown(data.get("tariff_estimate_usd")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SlotMetrics:
    """Complete three-tier metrics record for one executed trial slot."""

    slot_id: str
    task_id: str
    arm_id: str
    correctness: CorrectnessMetrics = field(default_factory=CorrectnessMetrics)
    knowledge_pipeline: KnowledgePipelineMetrics = field(
        default_factory=KnowledgePipelineMetrics
    )
    resource_efficiency: ResourceEfficiencyMetrics = field(
        default_factory=ResourceEfficiencyMetrics
    )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SlotMetrics":
        return cls(
            slot_id=str(data.get("slot_id", "")),
            task_id=str(data.get("task_id", "")),
            arm_id=str(data.get("arm_id", "")),
            correctness=CorrectnessMetrics.from_dict(data.get("correctness") or {}),
            knowledge_pipeline=KnowledgePipelineMetrics.from_dict(
                data.get("knowledge_pipeline") or {}
            ),
            resource_efficiency=ResourceEfficiencyMetrics.from_dict(
                data.get("resource_efficiency") or {}
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "task_id": self.task_id,
            "arm_id": self.arm_id,
            "correctness": self.correctness.to_dict(),
            "knowledge_pipeline": self.knowledge_pipeline.to_dict(),
            "resource_efficiency": self.resource_efficiency.to_dict(),
        }


def aggregate_cost_per_accepted_task(
    slots: Sequence[SlotMetrics],
) -> dict[str, Any] | None:
    """Compute resource cost per accepted task across ALL slots (including failed slots).

    Includes every slot's tokens, calls, wall time, and monetary cost (when all slots
    report monetary cost) in the numerator. Returns ``None`` when ``accepted_count == 0``
    so callers never silently divide by zero or drop failed-slot costs.
    """
    accepted_count = sum(1 for slot in slots if slot.correctness.final_acceptance)
    if accepted_count == 0:
        return None

    total_input = _sum_numeric_or_unknown([s.resource_efficiency.input_tokens for s in slots])
    total_output = _sum_numeric_or_unknown([s.resource_efficiency.output_tokens for s in slots])
    total_thinking = _sum_numeric_or_unknown([s.resource_efficiency.thinking_tokens for s in slots])
    total_tokens = _sum_numeric_or_unknown([s.resource_efficiency.total_tokens for s in slots])
    total_model_calls = sum(s.resource_efficiency.model_calls for s in slots)
    total_tool_calls = sum(s.resource_efficiency.tool_calls for s in slots)
    total_wall_seconds = sum(s.resource_efficiency.wall_seconds for s in slots)

    costs = [s.resource_efficiency.monetary_cost_usd for s in slots]
    if all(c is not None for c in costs) and costs:
        total_usd: float | None = sum(float(c) for c in costs if c is not None)
        usd_per_accepted: float | None = total_usd / accepted_count
    else:
        total_usd = None
        usd_per_accepted = None

    return {
        "accepted_count": accepted_count,
        "total_slots": len(slots),
        "failed_slots": len(slots) - accepted_count,
        "input_tokens_per_accepted": (total_input / accepted_count) if isinstance(total_input, (int, float)) else UNKNOWN,
        "output_tokens_per_accepted": (total_output / accepted_count) if isinstance(total_output, (int, float)) else UNKNOWN,
        "thinking_tokens_per_accepted": (total_thinking / accepted_count) if isinstance(total_thinking, (int, float)) else UNKNOWN,
        "total_tokens_per_accepted": (total_tokens / accepted_count) if isinstance(total_tokens, (int, float)) else UNKNOWN,
        "model_calls_per_accepted": total_model_calls / accepted_count,
        "tool_calls_per_accepted": total_tool_calls / accepted_count,
        "wall_seconds_per_accepted": total_wall_seconds / accepted_count,
        "monetary_cost_usd_per_accepted": usd_per_accepted,
        "numerator_totals": {
            "input_tokens": total_input,
            "output_tokens": total_output,
            "thinking_tokens": total_thinking,
            "total_tokens": total_tokens,
            "model_calls": total_model_calls,
            "tool_calls": total_tool_calls,
            "wall_seconds": total_wall_seconds,
            "monetary_cost_usd": total_usd,
        },
    }


def aggregate_experiment_metrics(slots: Sequence[SlotMetrics]) -> dict[str, Any]:
    """Aggregate three-tier metrics grouped by arm_id with explicit undefined handling."""
    by_arm: dict[str, list[SlotMetrics]] = {}
    for slot in slots:
        by_arm.setdefault(slot.arm_id, []).append(slot)

    arm_summaries: dict[str, Any] = {}
    for arm_id in sorted(by_arm):
        arm_slots = by_arm[arm_id]
        n = len(arm_slots)
        accepted_at_1 = sum(1 for s in arm_slots if s.correctness.accepted_at_1)
        accepted_within_budget = sum(
            1 for s in arm_slots if s.correctness.accepted_within_budget
        )
        final_accepted = sum(1 for s in arm_slots if s.correctness.final_acceptance)
        cost_per_accepted = aggregate_cost_per_accepted_task(arm_slots)

        arm_summaries[arm_id] = {
            "total_slots": n,
            "correctness": {
                "accepted_at_1": accepted_at_1,
                "accepted_within_budget": accepted_within_budget,
                "final_acceptance": final_accepted,
                "final_acceptance_rate": (final_accepted / n) if n else 0.0,
                "regression_failures": sum(
                    s.correctness.regression_failures for s in arm_slots
                ),
                "unauthorized_edits": sum(
                    s.correctness.unauthorized_edits for s in arm_slots
                ),
                "false_acceptance": sum(
                    1 for s in arm_slots if s.correctness.false_acceptance
                ),
                "historical_error_recurrence": sum(
                    1 for s in arm_slots if s.correctness.historical_error_recurrence
                ),
                "total_repair_cycles": sum(
                    s.correctness.repair_cycles for s in arm_slots
                ),
            },
            "knowledge_pipeline": {
                "knowledge_available_slots": sum(
                    1 for s in arm_slots if s.knowledge_pipeline.knowledge_available
                ),
                "freshness_failures": sum(
                    s.knowledge_pipeline.freshness_failures for s in arm_slots
                ),
                "conflicts": sum(s.knowledge_pipeline.conflicts for s in arm_slots),
                "observed_utilization_slots": sum(
                    1 for s in arm_slots if s.knowledge_pipeline.observed_utilization
                ),
                "evidence_supported_decision_changes": sum(
                    s.knowledge_pipeline.evidence_supported_decision_changes
                    for s in arm_slots
                ),
                "harmful_advice": sum(
                    s.knowledge_pipeline.harmful_advice for s in arm_slots
                ),
                "correct_abstentions": sum(
                    s.knowledge_pipeline.correct_abstentions for s in arm_slots
                ),
            },
            "resource_efficiency": {
                "total_input_tokens": _sum_numeric_or_unknown(
                    [s.resource_efficiency.input_tokens for s in arm_slots]
                ),
                "total_output_tokens": _sum_numeric_or_unknown(
                    [s.resource_efficiency.output_tokens for s in arm_slots]
                ),
                "total_thinking_tokens": _sum_numeric_or_unknown(
                    [s.resource_efficiency.thinking_tokens for s in arm_slots]
                ),
                "total_cache_read_tokens": sum(
                    s.resource_efficiency.cache_read_tokens for s in arm_slots
                ),
                "total_cache_write_tokens": sum(
                    s.resource_efficiency.cache_write_tokens for s in arm_slots
                ),
                "total_model_calls": sum(
                    s.resource_efficiency.model_calls for s in arm_slots
                ),
                "total_tool_calls": sum(
                    s.resource_efficiency.tool_calls for s in arm_slots
                ),
                "total_wall_seconds": sum(
                    s.resource_efficiency.wall_seconds for s in arm_slots
                ),
                "total_oracle_lookup_ms": sum(
                    s.resource_efficiency.oracle_lookup_ms for s in arm_slots
                ),
                "total_grace_lookup_ms": sum(
                    s.resource_efficiency.grace_lookup_ms for s in arm_slots
                ),
                "total_continuation_overhead_calls": sum(
                    s.resource_efficiency.continuation_overhead_calls for s in arm_slots
                ),
                "total_rendered_input_tokens": _sum_numeric_or_unknown(
                    [s.resource_efficiency.rendered_input_tokens for s in arm_slots]
                ),
                "total_failed_attempt_tokens": sum(
                    s.resource_efficiency.failed_attempt_tokens for s in arm_slots
                ),
                "total_repair_tokens": sum(
                    s.resource_efficiency.repair_tokens for s in arm_slots
                ),
                "total_verification_overhead_seconds": _sum_numeric_or_unknown(
                    [s.resource_efficiency.verification_overhead_seconds for s in arm_slots]
                ),
                "total_local_gpu_seconds": _sum_numeric_or_unknown(
                    [s.resource_efficiency.local_gpu_seconds for s in arm_slots]
                ),
                "total_local_energy_joules": _sum_numeric_or_unknown(
                    [s.resource_efficiency.local_energy_joules for s in arm_slots]
                ),
                "total_billed_cost_usd": _sum_numeric_or_unknown(
                    [s.resource_efficiency.billed_cost_usd for s in arm_slots]
                ),
                "total_tariff_estimate_usd": _sum_numeric_or_unknown(
                    [s.resource_efficiency.tariff_estimate_usd for s in arm_slots]
                ),
                "cost_per_accepted_task": (
                    cost_per_accepted if cost_per_accepted is not None else "undefined"
                ),
            },
        }

    return {
        "total_slots": len(slots),
        "arms": arm_summaries,
    }
