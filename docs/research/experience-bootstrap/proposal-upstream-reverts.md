# Upstream revert mining (worker: coordinator, slice U1)

Range: inherited upstream, 47 commits whose subject starts with "Revert" (from `inventory` JSONL). About 25 are docs, CI or dependency noise and were excluded.

Inspected (diffs read, none executed):
- Prompt text: 29150bc/cb55165 and their reverts → R-024.
- Retry/provider errors: 1e232d4 and its revert 1ecc780 → R-025.
- Read-only path identity: 9297ee9/c3d4fdb and their reverts → R-026.

Sampled, not analysed: 5311a84 and b7f6b84 (dependency pin reverts), 47fc6a6 (decoding errors), ed262b8 (repo-map KeyboardInterrupt), d8a5bc3 (issue2283 merge), 7c13182 (/read non-repo files), 444d17d (prompt revert).

Evidence strength: observed source change only. No revert gave a reason, so no cause above "supported" and nothing is a verified repair.

Open: why each revert happened (issues and PR threads were not read; network discussion lookup is pending). Fix-like commit counts per file for later follow-up chains: repomap.py 55, editblock_coder.py 44, linter.py 25, udiff_coder.py 5, base_coder.py 230.

Status: partial. Resume with the sampled reverts, then repomap.py fix chains.

# Slice U2: repomap.py and editblock_coder.py clusters
Ranking: git-log filtering by mechanism keywords (token/budget/cache/sqlite/refresh; ellipsis/fuzzy/filename/fence/similar). Fix-like commits counted 104 (repomap) and 49 (editblock) under a broader keyword set than the earlier 55/44. Clusters accepted: R-027 to R-032, all historical observations (diffs read; nothing executed; no issue/PR threads read).
Rejected: editblock shell-command block chain 2024-08-20 (feature churn, repetitive), 2023-05 tags-cache json/shelve churn (superseded by later SQLite work), 'aider:'-authored refactors without a failure signal.
Gaps: causes inferred from diffs only; no test outcomes; no measured speedup for R-027.
Next: repomap mentioned-ident ranking (4ac945d, 2025-03), tree-sitter parser failures, editblock ellipsis handling, then issue threads for R-028 and R-031.
