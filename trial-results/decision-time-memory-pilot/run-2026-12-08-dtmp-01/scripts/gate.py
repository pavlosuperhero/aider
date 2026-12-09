"""Frozen external fixture-backed applicability gate for Episode R-019.

Mechanism: fixture-backed deterministic applicability predicate evaluated outside
the worker from trusted fixture observations before submission. This is NOT an
end-to-end GRACE runtime verifier; gate performance is attributed strictly to
this predicate.
"""

from __future__ import annotations

from typing import Any, Mapping


GATE_MECHANISM = "fixture_backed_deterministic_predicate"
EPISODE_ID = "R-019"


def should_deliver_r019(observations: Mapping[str, Any]) -> tuple[bool, str]:
    """Return (deliver, reason) from trusted fixture observations.

    Trigger for R-019:
      - zero caller excerpts returned (`excerpts_count == 0`), AND
      - at least one discovery-incompleteness signal is present
        (`ambiguity`, `truncation`, `limitations`, or `skipped_large > 0`).

    Fails closed (False) on missing or malformed `excerpts_count`.
    """
    raw_count = observations.get("excerpts_count")
    if isinstance(raw_count, bool) or not isinstance(raw_count, int):
        return False, "invalid_or_missing_excerpts_count"
    if raw_count != 0:
        return False, "non_zero_excerpts"

    ambiguity = observations.get("ambiguity") or ()
    truncation = observations.get("truncation") or ()
    limitations = observations.get("limitations") or ()
    raw_skipped = observations.get("skipped_large", 0)
    skipped_large = raw_skipped if isinstance(raw_skipped, int) and not isinstance(raw_skipped, bool) else 0

    has_impairment = bool(ambiguity) or bool(truncation) or bool(limitations) or skipped_large > 0
    if has_impairment:
        return True, "zero_excerpts_with_impairment"
    return False, "zero_excerpts_no_impairment"
