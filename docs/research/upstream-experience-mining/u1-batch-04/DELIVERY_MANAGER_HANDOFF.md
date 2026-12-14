# GOD — Upstream Experience Mining Delivery Manager handoff
Date: 2026-12-14. Prior evidence: Batch 02 `5f40d00`; Batch 03 `d592155`.

## What is complete
First corpus-wide deterministic pass and delivery, scoped to refs exposed by the upstream mirrors and records exposed by GitHub REST. This is not a sample. Git: Aider main `5dc9490bb35f9729ef2c95d00a19ccd30c26339c`, Cecli main `f88131a28c133e2bd108e7023187a6faacfda985`; all observed heads/tags/PR refs, shared history deduplicated by SHA. For every reachable commit, read the textual patch (first-parent diff on merges) and record path/topic/failure signals. Count independently reconciled against rev-list. Binary markers counted; binary contents not analyzed. The screen is heuristic, so negative matches are not proof of no incident.

| Corpus | Aider | Cecli |
| --- | ---: | ---: |
| Reachable commits, inclusive of PR refs | 19,575 | 16,645 |
| Commits reachable from pinned main | 13,138 | 16,293 |
| Separate issues (excluding PRs) | 4,660 | 364 |
| Listed PRs, review listings all paginated | 1,370 | 414 |
| Issue/PR conversation comments | 14,485 | 786 |
| Inline review comments | 308 | 32 |
| Submitted review records | 194 | 27 |

20,236 unique commit SHAs across both repositories, including 15,984 shared. PR collection reconciled with issue collection and Git refs: five Aider PRs absent from the issues collection but present in the PR collection and verified individually; 20 Aider PR IDs visible in Git refs returned 404 for issue, PR and review metadata. Their reachable commits were still screened. Cecli PR IDs reconcile. Both repositories advertise GitHub Discussions disabled. No private/deleted metadata, other forks, inaccessible heads, or forums claimed.

## What was delivered
Batch 04: six staged Facts (F-021 to F-026), six staged Episodes (R-020 to R-025): five source-grounded postmortems and one source-confirmed timing hazard with unresolved observed effects. Batch 03 plus Batch 04: 12 Facts, 11 Episodes, three DAEDAL issues (#36–#38), plus notes on existing issues. No changes to canonical memory, main, runtime, GRACE, Oracle or Workbench.

- R-020 → DAEDAL #28: Aider coupled trace encoding to source encoding; generated prompt punctuation broke pre-inference logging months later. Merged correction inherited. Published CP1251 Git regression is not a trace regression.
- R-021 → #2: name-based exception discovery became wrong when an external SSE data model ended in Error. Merged upstream recovery; separate configured-entry validation seam in DAEDAL is not a reproduced current crash.
- R-022 → #5: introducing wildcard search wrongly switched first lookup to process cwd; a root-scoped correction initially brought Python-version and implicit-recursion problems. Pinned DAEDAL uses the final literal-first/root-relative approach.
- R-023 → #28: Cecli accepted and recorded timeout while one adapter discarded it. A Chat-only patch could not repair the missing forwarding and other API families. Check effective transport client options, not just receipts.
- R-024 → #8: Aider's May 2024 factory-only clone precondition broke under a legitimate alternate Cecli subagent constructor in 2026. Merged correction makes initialization universal, not all config equivalent.
- R-025 → #33: when Cecli added exit-event/reaper ownership after constructor-started reader threads, quick child exit could outrun registration. Start after publication; source ordering established; no independent runtime regression or DAEDAL reproduction.

For each Batch 04 episode, local Git independently checked source/fix/landing ancestry, terminal reachability, and the changed path; inspect `LINEAGE_RECEIPTS.json`. This is not a rerun of upstream test suites. Where a test exists, read its actual assertions and evaluate the gap. All staged records carry reference-solution pointers and are excluded from matching historical replay. Do not auto-admit.

## Open work and exact next entry point
The full population was inventoried and screened, **not all incidents semantically adjudicated**. The first-pass commit rules flagged 1,831 distinct SHAs across both repos; these are triage leads, not 1,831 proven bugs. PR/issue/comment hits are a separate stream and may describe the same incident; deduplicate by causal lineage. The archived ledger has one row per scanned commit or GitHub record with selection disposition, pinned endpoints and ref boundaries. Do not repeat crawl or substitute another generic summary. First unresolved family: Cecli `7e601aafa458e2737d48d7d88b81cd8a63561828` (ReadFile repeat-read dedup), `5575d3301026886433978c5438db76e897987533` (cache bust on edit) and #746. Trace old/new payload and fresh-worker/repeat-run controls before accepting another episode. In a separate family, take DAEDAL #38's exact-cardinality assertion before scoring warm RepoMap gains in #36. Leave implementation, live tests and canonical admission to the owner.

Coverage is COMPLETE for this observed public-source screening pass; semantic closure remains PARTIAL. Zero inference, no project-runtime changes, no upstream writes.
