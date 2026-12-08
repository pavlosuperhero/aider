# Offline audit v2 — run before another experiment

Historical artifacts and scripts from 215f18b7 are intentionally unchanged; their manifest remains valid. The old wp6_run.py is a historical executable, not a safe rerun entry point. It can dispatch live inference, overwrite traces, append duplicate results, and expose the oracle in the current checkout. Do not execute it.

From repository root:
```sh
python3 trial-results/gemini-experience-applicability-diagnostic/scripts/test_audit_v2.py
python3 trial-results/gemini-experience-applicability-diagnostic/scripts/audit_v2.py --output /tmp/grace-wp6-audit-v2.json
```

Choose a fresh output path. This only reads Git objects and historical receipts, checks the original manifest and source/packet digests, and emits a new report. It never invokes agy. If a receipt or source digest differs it stops. The new gate checks schema, scope membership/disjointness, exact reviewed relationship anchors, and evidence locator bounds. It deliberately does not certify free-text evidence semantics or comprehensive dependency completeness. REDISCOVER is NOT_MEASURED, not zero. Filesystem isolation remains NOT_ENFORCED for the historical runs.

The five original false-PASS examples are regression vectors, along with invalid boolean/line checks. These are structural tests using a fixture snapshot; the offline audit separately checks real source bytes. This is a post-hoc rescore, not a replacement for the frozen original oracle. No inference is authorized by this patch.

WP2 retrieval attribution remains PARTIAL: rerun on a verified pinned GRACE revision with the actual candidate generation instrumentation, independently varying relative cutoff and candidate cap. Do not run the old wp2_replay.py in place: it uses machine-specific paths and overwrites the original replay artifact.

For future live trials, require a new run directory, immutable packet and source digests, separate worker source snapshot (no .git or research artifacts), externally enforced read-only filesystem and no access to sibling results or evaluator, actual model/effort and billing preflight, and hard timeout/call budget. No live runner is enabled by v2. Keep production DAEDAL and GRACE untouched.
