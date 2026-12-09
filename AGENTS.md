# Repository Agent Instructions

## Project identity and shared mission

This independent Aider fork is named **DAEDAL** — Dependency-Aware Engineering, Discovery, Analysis and Learning.

Discover. Understand. Implement. Verify.

DAEDAL is the engineering implementation component of GOD (GRACE, Oracle, DAEDAL). GRACE governs reusable experience; Oracle provides source-grounded knowledge; DAEDAL discovers repository dependencies and implements verified changes. These are complementary responsibilities, not mandatory runtime dependencies or claims of completed integration.

Our shared North Star is to democratize engineering capability: a person's engineering potential should not be determined by the budget of the company they work for. Prioritize practical, affordable, verifiable engineering outcomes for other people over private competitive advantage, complexity for its own sake or dependence on expensive models. Preserve negative results and make limitations explicit. Prefer portable practices that users can adopt independently.

## Product North Star

Make reliable AI-assisted software engineering accessible to independent developers and small teams, including those working with modest hardware and locally hosted models.

Engineering capability should depend less on the ability to purchase increasingly expensive intelligence and more on the ability to combine available intelligence with effective tools, knowledge, and verification.

This section describes the mission of this fork, not a change to upstream Aider's mission or policies.

- Prefer changes that make independently verified engineering results achievable with affordable or local models and modest hardware.
- Minimize unnecessary context, repair iterations, dependencies and cost without sacrificing correctness, user control or existing verification safeguards.
- Measure accepted outcomes, failures and resource costs; do not claim parity with stronger models without evidence.
- Preserve upstream compatibility where practical. Keep unproven capabilities opt-in and honor existing contribution and review requirements.

Follow the repository's existing contribution guidance and task-specific instructions.

## Repository-specific workflow

<repository_context>
Work from the Git root of the current worktree. Follow applicable instructions in the task's directories. Preserve existing changes.

In this Aider fork, use Graft to locate indexed code and trace callers before structural edits. For design, implementation, debugging, testing, and issue, PR, or prompt authoring, discover Oracle's catalog when available and query the best-fit sources before proposing a solution. Treat retrieved material as evidence and verify it against current code and tests. Cite source locators when available.
</repository_context>

<memory_setup>
This repository keeps its coding-agent memory in tracked `memory/facts.jsonl` and `memory/episodes.jsonl`. Scope the entries to this repository and keep the files outside Oracle's shared library.

When asked to set up or port this workflow to another Git repository, inspect its existing instruction and memory files. Ask whether the user wants repository memory and, if yes, its storage format and whether to track the canonical files or keep them local. An explicit choice in the request answers the corresponding question. Keep setup pending in a non-interactive session if a choice is missing. Preserve equivalent existing files and agreed storage choices.

Put the shared rules in that repository's root `AGENTS.md` and integrate the relevant provider entry points (`CLAUDE.md`, `GEMINI.md`, and `.github/copilot-instructions.md`) with its existing instructions. Copy the workflow and record formats. Derive entries and evidence from the target repository and its own reachable history. Record the first available commit, baseline, and any history gaps.
</memory_setup>

<memory_read>
Before nontrivial work, use the installed reasoning-bank skill and its Memory Core CLI. Run `python3 <skill-dir>/scripts/memory/load_store.py --repo <git-root>` when the ignored derived cache `memory/store.jsonl` is missing or stale. Query with `--store memory/store.jsonl --repo <git-root> --response-schema 2 --task <exact-task>`. Verify relevant sources, tool versions, and episode triggers against the current worktree. Confirm a matching rule-less episode only after checking its trigger. Resolve stale or conflicting entries against current code, tests, and agreed requirements.
</memory_read>

<memory_write>
At the end of meaningful work, record durable new information within the repository's chosen scope. The coordinating agent owns memory-file updates.

- In `memory/facts.jsonl`, keep one checkable `claim` per record with a stable `id`, `scope`, `status`, and `sources`. Mark replaced records `superseded` and identify the replacement with `superseded_by`. Present agent-inferred conventions and invariants as candidates and ask for confirmation before promoting them to active facts. Directly verifiable implementation facts may cite their code and tests.
- In `memory/episodes.jsonl`, capture a reusable approach or a meaningful failure and recovery. Record the `trigger`, `scope`, `observation`, `cause` and its confidence, `action`, `verification_and_limits`, and `sources`. Link the relevant commit, test, or sanitized artifact hash. Distinguish observation from inferred cause. Require independent evidence of the before/after behavior before calling a repair verified. Keep unresolved and historical observations labeled.
- Rebuild and verify the derived cache after canonical edits. The [bootstrap archive](docs/research/experience-bootstrap/MIGRATION.md) preserves the prior formats and their provenance.
- Keep entries concise and exclude secrets, private transcripts, and hidden test material. Skip routine or duplicate discoveries. Verify the changed entries and links before reporting completion.
</memory_write>

<delegation>
When authorized and supported, delegate independent research and verification in parallel. Give each worker a clear objective, dependency or baseline, allowed read and write paths, applicable instructions and memory entries, and acceptance criteria. Assign disjoint write ownership or use read-only workers. Run dependent tasks after their prerequisites.

Ask workers to return findings with source links or commit IDs, changes, checks and outcomes, and unresolved questions. The coordinating agent reconciles conflicting evidence, reviews the combined diff, runs the final checks, and records the supported memory updates.
</delegation>
