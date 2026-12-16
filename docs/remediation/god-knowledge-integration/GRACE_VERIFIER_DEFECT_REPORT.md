# Cross-Repository Defect Report: GRACE v0.2.0 `applies_when` Verifier

**Target Repository:** `pavlosuperhero/reasoning-bank-skill` (`main` `d767a084e30d3ac536d3ba9aeb541be28ac0655a`)  
**Affected File:** `memory_core/applies_when.py` (`verify_applicability`, profile `deterministic_v2`)  
**Status:** Reported only — **GRACE repository was NOT modified** (requires separate owner approval).

## Summary

Independently of DAEDAL, `memory_core.applies_when.verify_applicability()` returns `applicability_verdict="verified"` (`primary_reason="ok"`) for declarative observed-system-behavior and historical statements whose `ACTION_FORM` and `TARGET_FORM` appear at the beginning of a clause, because `CONTRACT_v2_applies_when.md` §2.3.2 leaves `trailing` text after `TARGET_FORM` unexamined for binding (outside negation and Stage 4b) and Stage 3 does not reject `historical_inquiry` or observed-behavior predicates when `applies_when.require` is omitted.

## Minimal Zero-DAEDAL Executable Reproduction

```python
from memory_core.applies_when import verify_applicability

record = {
    "id": "R-REPRO-1",
    "applies_when": {
        "schema_version": 1,
        "lexicon": {
            "actions": {"modify": {"en": ["change", "modify", "update"]}},
            "targets": {"proposal_scoring": {"en": ["proposal scoring"]}},
        },
        "any": [{"action": "modify", "target": "proposal_scoring"}],
    },
}

for task in [
    "Update proposal scoring failed with KeyError in CI.",
    "Update proposal scoring previously returned stale values.",
    "Update proposal scoring throws ValueError on empty input.",
    "Update proposal scoring miscalculates totals.",
]:
    claim = {
        "action": "modify",
        "target": "proposal_scoring",
        "polarity": "affirmed",
        "intent": "change_request",
        "temporal_scope": "current_task",
        "witness": {"text": "Update proposal scoring", "start": 0, "end": 23},
    }
    res = verify_applicability(record, task, claims=[claim])
    print(task, "->", res.applicability_verdict, res.primary_reason)
```

## Observed Output (GRACE `d767a084`)

All four observed-behavior statements return:
- `verified / ok`

### Related Upstream Contract Limitation (`without` Compatibility Constraints)

For `"Update proposal scoring for empty lists without changing the public API."`, submitting the same direct claim directly to GRACE `verify_applicability()` returns `excluded / negated` because `"without"` is in GRACE's §2.3.3 global negation list and §2.3.2 rule 4 forbids any negation form anywhere in the clause. Distinguishing trailing compatibility constraints from action negation requires a GRACE v0.3 contract revision; DAEDAL cannot override GRACE Step B.

## Boundary Note

DAEDAL's Step A conservative grammar in `aider/grace.py` (`build_grounded_applies_when_claims()`) now abstains on these constructions before calling GRACE, preventing DAEDAL from triggering the defect. This DAEDAL-side guard is **not** a global fix to the GRACE verifier itself; any other Step A producer submitting claims to `verify_applicability()` can still trigger it until addressed in `reasoning-bank-skill`.
