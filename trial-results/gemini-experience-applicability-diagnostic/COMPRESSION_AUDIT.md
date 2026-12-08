# WP3 (T08) — Memory Representation & Compression Audit

Evaluated three existing compact Episodes (`R-004`, `R-005`, `R-015`) against their cited primary evidence (`docs/tasks/issue-5-tracker.md`, `tests/basic/test_local_callers.py#L1115-L1165`, `docs/tasks/reasoningbank-trials-2026-11-26.md`, `docs/tasks/issue-5-retrieval-benchmark.md`). Brevity itself is not treated as a defect; only **decision-critical omissions** are flagged.

---

## 1. Per-Episode Preservation Audit

### R-004 — "Caller target fallback injected noise" (`verified_on_fixtures`)
- **Primary evidence checked**: `docs/tasks/issue-5-tracker.md`, `tests/basic/test_local_callers.py#L1115-L1165`.
- **Preserved well**:
  - Problem & environment (`c4dd6b3`, static target seeding before an edit diff, C++ `FMT_ENABLE_IF` macro).
  - Supported cause (zero-overlap fallback seeding + unfiltered macro names).
  - Quantitative trade-off (`6/20 -> 17/20 -> 15/20` caller-dependent coverage; control excerpt tokens `664 -> 426`; explicit negative evidence that `82a0021` lowered coverage `17/20 -> 15/20`).
  - Verification limits (retrieval-only on frozen corpus, no isolating ablation, denominator difference).
- **Decision-critical omissions**:
  1. **Exact boundary / acceptance criteria from `test_phase2a1_precision_gate_unrelated_prompts_and_cpp_macros`**: The test distinguishes three concrete cases — (a) unrelated prompt -> `NO_EVIDENCE` with `definitions == ()`, (b) vague prompt with domain sub-token (`"fix tax calculation rounding"` -> `compute_tax`, NOT `render_invoice`), and (c) C++ `ALL_CAPS` macro filtering (`FMT_ENABLE_IF`). The compact Episode says "Require exact or sub-token overlap" without stating the sub-token matching rule or that `ALL_CAPS` macros specifically (not all C++ identifiers) are filtered.
  2. **Applicability boundary**: Does not state when fallback *should* still be considered (e.g., when a task refers to a file/module without naming any symbol, or when a target is a legitimate constant vs a macro).
  3. **Counterexample**: The 2/20 caller-dependent cases lost between `c4dd6b3` (17/20) and `82a0021` (15/20) are counted numerically, but *which* failure mode those 2 lost cases represent is omitted — a worker cannot tell whether their current task resembles the 2 lost cases!

### R-005 — "Read-only file mention expanded the prompt" (`historical_observation`)
- **Primary evidence checked**: `docs/tasks/reasoningbank-trials-2026-11-26.md` (lines 18–20, 46–49).
- **Preserved well**:
  - Quantitative before/after (`3/3` hidden passes preserved; cumulative input `98,181 -> 5,183` tokens; editor calls `2 -> 1`; first-call input already `5,183`).
  - Supported causal hypothesis (read-only evidence re-attached as full file on a subsequent turn).
  - Explicit epistemic downgrade (reviewer withdrew "verified repair" label; single pilot; does not isolate which change in `7d6af8d` caused the drop).
- **Decision-critical omissions**:
  1. **Concrete mechanism / code path**: Does not identify *which* component performed the reattachment (file-mention extraction in edit parsing / `Coder` chat-file promotion) or what metadata/provenance flag prevents re-promotion.
  2. **Control comparison & non-transfer to C2**: The primary report (`reasoningbank-trials-2026-11-26.md#L20`) notes that on the 30-task C2 real-repo replay, Cymbal scored `12/30` and ReadRange `17/30` vs passive `20/30` (0 wins / 8 losses for Cymbal). Omitting this broader negative context risks over-generalizing the `3/3` large-file pilot win.
  3. **Failure / regression threshold**: Does not specify what file-size threshold triggered the `>128 KiB` builtin failure (`0/3` builtin vs `3/3` Cymbal).

### R-015 — "Indirect caller results varied across static-analysis fixtures" (`historical_observation`)
- **Primary evidence checked**: `docs/tasks/issue-5-retrieval-benchmark.md` (lines 51–88).
- **Preserved well**:
  - Core directional trade-off (`transitive`: Cymbal `1.00` vs builtin `0.50`, still `INCOMPLETE`; `aliases`: Cymbal `0.50` vs builtin `1.00`).
  - Actionable guidance (trace intermediates, aliases, registries, dispatch boundaries; preserve completeness status).
  - Scope & limits (one fixture per category, one Cymbal version `0.18.0`, discovery-only without edit acceptance).
- **Decision-critical omissions**:
  1. **Homonym / `same_name` collision asymmetry (`issue-5-retrieval-benchmark.md#L86`)**: The benchmark explicitly showed `builtin` stayed at `1.000` precision (`0.000` wrong target) on `same_name`, whereas `cymbal v0.18.0` suffered a **same-name collision (`0.500` precision / `0.500` wrong target)** while setting `Ambiguous = 1.000` (`INCOMPLETE`). Although R-015's trigger mentions "homonyms", its observation and action omit this exact failure mode (wrong-target promotion on same-name collisions!).
  2. **Large-file `>128 KiB` cap & latency trade-off (`#L80, #L87`)**: Builtin scored `0.000` (`NO_EVIDENCE`) on `large_file` due to the 128 KiB cap, while Cymbal's warm query p50 latency was `69.38–98.80 ms` vs builtin's `0.73–23.98 ms`.
  3. **Explicit applicability condition**: R-015's trigger ("Changing a public interface with indirect consumers, aliases, wrappers, or homonyms") is broad enough to match both genuine transitive consumers and unrelated homonyms, without stating a crisp rule for *when* to expand edit scope versus *when* to reject a same-name match as a false positive.

---

## 2. Conceptual Comparison of Three Experience Representations

| Dimension | 1. Compact Episode (current GRACE) | 2. Episode + Targeted Verification Evidence | 3. Historical Evidence Artifacts (actions, failed attempts, verified outcomes) |
|---|---|---|---|
| **Token / char footprint** | Small (~600–900 chars/record); fits 1800-char budget for 2 records. | Moderate (~1.2k–2.5k chars on demand); requires lazy inspection or higher char cap. | Large (multi-KB diffs/logs/reports); cannot be injected wholesale without crowding context. |
| **Preserves applicability boundaries & counterexamples** | Weak: counterexample specifics (e.g., R-004's 2 lost cases, R-015's `same_name` wrong-target collision) are compressed out. | Strong: attaching the key failing/passing test assertion or benchmark row preserves exact edge cases and counterexamples. | Complete, but noisy; small models struggle to extract the boundary from raw logs without structured indexing. |
| **Distinguishes observation vs hypothesis** | Good (explicit `cause.confidence` and `verification_and_limits`). | Better: worker can verify the claim directly against the attached test/benchmark snippet. | Best for auditability, worst for direct injection into small-model prompts. |
| **Cross-repo portability** | Low under current GRACE (coupled to origin-repo file hashes). | Medium: self-contained test/benchmark excerpts travel better if provenance is decoupled from target-repo freshness. | Low directly (tied to origin repo layout/commits), useful as read-only reference store. |
| **Primary risk for small models** | Over-generalization on near-miss tasks due to missing counterexamples and broad triggers. | Extra tool/inspection turn if fetched lazily; char-budget eviction if injected eagerly (as seen in WP2 T06-C5). | Context bloat and distraction (cf. WP1 B-04 115.5 KB truncation). |

*Note: Conceptual audit only; no new representation-ablation experiment or canonical memory edits were performed.*
