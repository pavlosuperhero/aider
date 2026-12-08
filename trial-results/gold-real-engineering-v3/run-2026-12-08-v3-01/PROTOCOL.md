# DAEDAL — Real Engineering Experience Utility Trial V3 Protocol

- **Run ID**: `run-2026-12-08-v3-01`
- **Pinned Development Base**: `feat/issue-5-b1-d1` @ `880ccc8f8c05664e58020a477f353f97eb6c7465`
- **Snapshot Tree SHA-256**: `9be36495a465a921d7f277ac106926118901b533352d7322d7929e004b3744aa` (`347` files; excludes `benchmark/`, `aider/website/`, `memory/`, `trial-results/`, `docs/research/experience-bootstrap/`, `docs/tasks/`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`)
- **Research Artifact Branch**: `research/gold-real-engineering-v3`

## 1. Fixed Roles, Models, and Billing Route

- **Orchestrator**: Gemini 4 Neon Medium (`gemini-4-neon-medium`, effort `medium`)
- **Coding Workers**: Gemini 4 Hydrogen Medium (`gemini-4-hydrogen-medium`, effort `medium`)
- **Independent Reviewer**: Gemini 4 Carbon Medium (`gemini-4-carbon-medium`, effort `medium`)
- **Acceptance Evaluator**: Deterministic Python + `.venv/bin/pytest` + AST/scope checks
- **Inference Route**: Antigravity CLI (`agy`) under authenticated Google AI Pro entitlement (verified via `agy models` and `agy usage`; zero paid API calls; no nested delegation; no model escalation).

## 2. Isolation & Budget Enforcement

- Every worker receives a fresh, byte-identical snapshot of the pinned base (initialized as a standalone 1-commit local git repo with no remote, no production history, and no `memory/` or `trial-results/`).
- Every worker runs under macOS Seatbelt (`sandbox-exec`) with kernel-enforced `deny file-read*` and `deny file-write*` on:
  - The private evaluator / oracle / reference directory (including private sentinel)
  - All sibling worker snapshot directories (including sibling sentinel)
  - The main repository `/Users/Pavlo_Fabuliak/Documents/Personal/aider` (except read-only `.venv/` for running pytest)
- Hard execution limits per worker:
  - Wall-clock timeout: `900s` (15 minutes) via `agy --print-timeout 900s` + runner kill at `920s`
  - Tool-call cap: `50` completed tool calls monitored live on `agy --output-format stream-json`, terminating the process group if exceeded
- Maximum concurrency: `3` coding workers.
- GRACE runtime is disabled in all arms. No evaluator feedback or repair loops are permitted.

## 3. Experimental Design

- **Stage A — OFF Calibration** (max 4 sessions):
  - Two fresh independent Arm A (`A_OFF`) Hydrogen Medium runs on T1 (`CAL-T1-01`, `CAL-T1-02`) and two on T2 (`CAL-T2-01`, `CAL-T2-02`).
  - Qualification gate: at least 1 of 2 OFF runs fails independent acceptance for an engineering reason relevant to the study, task remains feasible within budget, and pre-dispatch review established packet relevance.
  - Predeclared selection tie-breaker: T1 > T2. Stage A runs are excluded from Stage B effectiveness estimates.
  - If neither qualifies, stop with `CEILING_OR_UNSUITABLE`.
- **Stage B — Experience Representation Ablation** (6 sessions on the selected task):
  - Arms: `A_OFF`, `B_GOLD_EPISODES` (<= 1,800 chars), `C_GOLD_EVIDENCE` (<= 4,000 chars, containing byte-identical Arm B + verified historical evidence).
  - Two fresh independent replicates per arm (`REP-1`, `REP-2`), predeclared interleaved order:
    - Batch 1: `STGB-01` (`A_OFF`, Rep 1), `STGB-02` (`B_GOLD_EPISODES`, Rep 1), `STGB-03` (`C_GOLD_EVIDENCE`, Rep 1)
    - Batch 2: `STGB-04` (`C_GOLD_EVIDENCE`, Rep 2), `STGB-05` (`B_GOLD_EPISODES`, Rep 2), `STGB-06` (`A_OFF`, Rep 2)
  - Predeclared replicate pairing: `(Rep 1 OFF vs Rep 1 B/C)` and `(Rep 2 OFF vs Rep 2 B/C)`.
  - Paired labels (`RESCUE`, `HARM`, `PRESERVATION`, `UNRESOLVED`, or `UNSCORED`) apply only when both runs have valid pass/fail verdicts.

## 4. Freeze & Stop Conditions

- Tasks, memory packets, private evaluators, and reference/mutation tests are reviewed by Gemini 4 Carbon Medium and frozen before any worker dispatch.
- Live trials stop immediately (BLOCKED) if any isolation probe, model identity check, digest check, or evaluator self-test fails.
- No product GO/NO-GO decision or statistical significance claim will be issued from this bounded pilot.
