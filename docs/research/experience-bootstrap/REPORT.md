# Experience bootstrap report (resume checkpoint, 3 Dec 2026)

Branch `feat/issue-5-b1-d1`, committed head `48b6d72` (memory migration on top of `538cff4`).

## State
- Canonical memory: `memory/facts.jsonl` (31: 28 active, 3 superseded) and `memory/episodes.jsonl` (23). Derived `memory/store.jsonl` is git-ignored (`.gitignore:30`) and was rebuilt cleanly in this session.
- Legacy Markdown/YAML preserved in `archive/` with SHA-256 digests in `run.json`; migration notes in `MIGRATION.md`. Only one editable bank exists.
- Deterministic inventory (`inventory.py`, `inventory-summary.json`): 13,138 inherited upstream commits (2 roots), 92 fork commits, 47 upstream reverts, 677 merges, 261 published release refs. Totals come from an earlier run that had full history.
- Four proposal files cover context, edit, verification and fork experience.

## Checks run this session
- JSONL parses; 54 unique IDs; no dangling `superseded_by`/`depends_on`; cited local source paths exist; no secret-like strings.
- Retrieval, with no whole-bank injection:

| Task | Result |
|---|---|
| Context inflation after an edit | nothing selected; episodes withheld (`trigger_not_confirmed`) |
| Public interface with indirect consumers | nothing selected; withheld |
| Model-specific edit format | Fact F-028 selected |
| Incorrect patch passing visible tests | nothing returned |
| Provider-version compatibility | nothing selected; withheld |
| Unrelated negative control | nothing returned (correct) |

Episodes have no `applies_when` rules, so they surface only as withheld or hypothesis. They are not auto-applied. Recall for realistic tasks is weak. This is a usefulness limit, not a quality measurement.

## History verification (after `git fetch --unshallow origin`)
- Repo is no longer shallow. Reachable from HEAD: 13,230 commits. Baseline `5dc9490` has 13,138 (matches). `5dc9490..538cff4` has 89, and `538cff4` has 13,227 (matches `run.json`). `c4dd6b3` has 13,225 (matches the prior report). Roots: `2eb1513`, `41aed41`. `7fbc92a` exists.
- The three extra HEAD commits are `2d939ec`, `b2f4499` and `48b6d72`.
- `run.json` counted 92 fork commits in inventory scope, which likely includes other fork branches. I did not reconcile this against the 89 on this branch.

## Independent review (read-only subagent) and changes
- The reviewer read F-001–F-013 and R-001–R-005, R-007, R-011 and R-020 in full. It checked all cited paths, lines and commits mechanically and found no fabricated commits or line numbers. F-014–F-031 and the other episodes were not reviewed in full, so I don't count them as passed.
- Applied:
  - F-003 and F-010 demoted to `candidate` (weak source for the claim).
  - F-008 reworded as the issue's stated definition at read time.
  - F-020, F-021 and F-027: the worktree-only flag removed, since the source files are clean at HEAD.
  - R-001 and R-004 cause confidence lowered to `supported`.
  - R-004 now records the 17/20 → 15/20 coverage drop as negative evidence.
  - R-005 relabelled `historical_observation` (single pilot).
  - R-020 now records an executed run: `tests/basic/test_local_context_trial.py`, 54 passed and 3 subtests, in the `.venv`. This is fixtures only, with no per-node mapping.
- Counts: 26 active and 2 candidate Facts (3 superseded), 23 Episodes. Reviewed but unchanged: R-003, R-007, R-011, F-025, F-002, F-006, F-007, F-009. Rejected: 0. Deferred: F-014–F-031 deep review, F-023 test-assertion check and R-009.

## Second review (F-014–F-031, remaining episodes)
- Nearly all checked ok (the reviewer confirmed cited lines, digests and commits). It did not re-run pytest, so R-020's "54 passed" rests on my own run.
- F-023 confirmed: both backends' tests assert cross-file callers rank first. Cymbal's test uses a stub, which is now stated in the claim.
- Applied:
  - F-022 demoted to `candidate` (its source needs re-pointing to `load_calibration_suite`).
  - R-009 and R-010 stale line anchors removed.
  - R-020 title fixed.
  - R-021 to R-023 annotated as not independently confirmed.
- Facts now stand at 25 active, 3 candidate and 3 superseded; episodes at 23.

## Not done / limits
- The earlier shallow-checkout gap is closed. `inventory.py` re-ran on the full history and reproduced all three population digests in `run.json` exactly (inherited 13,138, fork 92, post-baseline 1). To do this I fetched read-only upstream refs into `refs/bootstrap/upstream/*`; nothing was merged.
- Post-baseline upstream: `main` is still at `5dc9490` (0 new commits). `debug-works` is 1 commit ahead (`466df1f`). That branch is unreleased and was not analysed, so no external-evidence records come from it.
- No independent reviewer pass, no Oracle queries (catalog was unreachable earlier) and no post-baseline upstream graph (`post-baseline-upstream` is pending).
- No resource usage was exposed (tokens and tool counts `null`). No paid trials were run.
- R-001 and R-011 are held as historical (stale artifact digests). R-020 is still offline-verified only.
- Open items: GitHub issues/PRs #5–#13 not re-read; dirty untracked trial artifacts left untouched.

## Resume next
1. Run `git fetch --unshallow` with network access, then re-run `inventory.py` and verify counts.
2. Run the independent review of high-risk records (R-020, the verified-repair episode, active Facts).
3. Add precise `applies_when` rules only where checkable, and re-test the retrieval scenarios.
4. Process post-baseline upstream (pending).

## Upstream mining slices U1-U3 (final)
- U1 reverts: R-024..R-026. U2 repomap/editblock: R-027..R-032. U3: R-033..R-036 (mentioned-path boost, elision rule, new-file validation, tree-sitter pin and cache version). All are historical observations from diffs, not verified repairs.
- R-030 consolidated into R-012 (same issue #1536); R-012 now cites the baseline two-stage handler. Bank: 67 records (26 active and 2 candidate Facts, 3 superseded; 36 Episodes).
- Evidence gaps: no issue/PR thread read from a primary source; no historical tests run; effects of R-027, R-035 unmeasured.
- Mining stopped. Remaining upstream scope is listed in coverage.json.
