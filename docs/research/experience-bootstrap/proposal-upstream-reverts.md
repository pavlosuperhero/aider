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
