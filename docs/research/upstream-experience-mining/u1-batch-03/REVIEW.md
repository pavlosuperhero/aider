# UEM Batch 03: causal postmortems, 2026-12-14

**PARTIAL corpus coverage; five source-grounded causal episodes staged.** Six candidate Facts, five candidate Episodes. The sixth Fact (UEM-F-019) adds historical provenance to F-032/R-018 rather than repeating an existing Episode. These records are review material, not canonical or loadable GRACE memory. All are reference-solution-bearing; exclude corresponding incident lineages from evaluation. Batch 02 and its evidence remain unchanged.

| Causal episode | Precedent → trigger → symptom → correction | DAEDAL |
|---|---|---|
| R-015 / F-015 | Intentional format-change summarization (May 2024) → semantic code/ask exception → January 2025 generic dispatch loses semantic intent → 2026 issue reports silent history replacement and +1 stubbed summarizer invocation → open PR #5892 | Direct source match, [#37](https://github.com/pavlosuperhero/aider/issues/37) |
| R-016 / F-016 | Persistent cache (2023) → 2024 crash report → membership fix still retrieves twice → proposed 2026 one-read correction #6021 (closed unmerged) | Direct source match, [#36](https://github.com/pavlosuperhero/aider/issues/36) |
| R-017 / F-017 | February hashline conversion mixes raw and serialized coordinates → July ReadRange/ReadFile lineage → November EOF failure caches an undelivered range → clamp suppresses failure but does not restore all lines → merged #751 restores exact coordinates | Test-design lesson only, [#5](https://github.com/pavlosuperhero/aider/issues/5) |
| R-018 / F-018 | May per-path reader state → November /foreach --clear resets conversation but not tool caches → follow-up clears four stores and checks them in unit tests | Isolation-design lesson only, [#8](https://github.com/pavlosuperhero/aider/issues/8) |
| R-019 / F-020 | Tree-sitter supported through two backends → Feb 2026 compatibility adapter 94bd7ab misplaces last-node handling in the flattening loop → August #5580 demonstrates dropped or duplicated tags → unmerged #5605 checks both branches | Direct source match, [#38](https://github.com/pavlosuperhero/aider/issues/38) |

## Negative evidence worth keeping

- UEM-R-017: removing the error is not equivalent to restoring the evidence. The first clamp fix moves from a visibly broken result toward silent loss; keep the rejected option and test exact EOF bytes/line counts. The February diff establishes an architectural antecedent, not the first affected release.
- UEM-R-018: confirming reset methods were called is not evidence that the worker's next outbound prompt is equivalent to a fresh worker. The downstream effect was not measured.
- UEM-R-019: the 2025 dual-backend commit was investigated and ruled out as the exact introduction of the defective loop. The later Feb 2026 migration diff establishes that change.
- UEM-R-016: #1308 did not establish why the key disappeared. Do not equate that race symptom with unrelated SQLite corruption. Warm map time and double-read reduction do not show coding benefit, and speed tests should not substitute for exact symbols.
- F-019: Aider's March 2025 auto-fix change continued appending failure output to conversation and also returned it for reflection. DAEDAL fixed the automatic shell path in 12b2218 and already records this in F-032/R-018. The observed historical million-token Bedrock request is not reconstructed. The older 2023 /run implementation is historical context, not demonstrated as the same injection mechanism. Keep callable tests (#30) separate.

## Coverage and continuation

- Review scope: Aider upstream and Cecli upstream; DAEDAL main f4a73c7 and Batch 02 evidence 5f40d00 used for overlap/routing. A metadata/title scan is not a diff audit. No total coverage percentage established.
- Aider metadata scanned: `commits?sha=main&path=aider/commands.py` pages 1–7 (700 list entries; last observed 8b2fdd4b92cdd5d0a85500efa1b6a30006686319), plus 100 tagged v0.86.2 `aider/repomap.py` history entries (last 3ba6e95d224c41939698c8ea93789e24fd6387fd). Subsequent file-history work: pin the same starting revision and continue past those boundary SHAs. Selected mode, cache, parser and test-output diffs are cited in the records; pages alone were not exhaustively audited.
- Cecli metadata scanned: 100 latest commit entries and 28 ReadFile / 6 ShowNumberedContext file-history entries, with overlap not summed as unique coverage. ReadFile begins at its July filename boundary 1ec76ee; follow `read_range.py` and earlier ShowNumberedContext commits before that rename for exhaustive history. Targeted searches and primary PR/issue bodies were used to reconstruct the two incidents, not to infer corpus completeness.
- Next bounded pass: inspect Cecli ReadFile repeat-read dedup change 7e601aa and cache bust on edit 5575d33 against #746 follow-up behavior; then Aider RepoMap cache schema/rebuild history behind the capture change. Continue incident from one exact entry point, record usable and discarded explanations. Do not count open/unmerged patches as releases.
- Duplicate screen: titles of all DAEDAL tracker issues at start (35 issues/PRs by listing), prior Batch 02 proposal IDs, and pinned DAEDAL memory Facts/Episodes for matching features. No upstream writes. No test executions, coding runs, live Qwen, new runtime changes, canonical admissions, or Workbench changes. Test results are author-reported where given.
