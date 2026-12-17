# ExMine: Aider and Cecli experience handoff

Tracker: [DAEDAL #31](https://github.com/pavlosuperhero/aider/issues/31). This review packet is research data, not a runtime memory bank or a list of active DAEDAL bugs.

## Coverage and limits

- 20,236 unique SHAs inventoried; 1,831 screened candidates adjudicated. Of those, 1,320 had supported cause, 273 no distinct case, 131 remained unresolved, and 107 were duplicates. These are candidate dispositions, not unique bugs or production incident counts.
- 345 staged Fact/Episode pairs are preserved verbatim. `candidate` is not canonical admission or independent runtime reproduction. The archive is not a training or evaluation split.
- Source pins: [Aider](https://github.com/Aider-AI/aider/commit/5dc9490bb35f9729ef2c95d00a19ccd30c26339c), [Cecli](https://github.com/cecli-dev/cecli/commit/f88131a28c133e2bd108e7023187a6faacfda985).

## Files

- [GRACE admission checklist](METHODS.md): the three-case candidate queue and its review gate.
- [Git experience-mining methodology in GRACE](https://github.com/pavlosuperhero/reasoning-bank-skill/blob/8c78b171a627606508500ae43b237f8c614ffaa1/docs/EXPERIENCE_MINING.md): source mining, causal reconstruction and tracking.
- [Fact candidates](facts.candidates.jsonl): observed claims, scope, pinned sources, and tracking.
- [Episode candidates](episodes.candidates.jsonl): trigger, observation, causal mechanism, action, verification limits, and exclusions.
- [SHA-256 checksums](SHA256SUMS): verify byte identity of both source-backed exports.

## Selected causal chains and DAEDAL follow-ups

| Chain | Fact | Episode | DAEDAL |
| --- | --- | --- | --- |
| Cecli: translate human positions before queue access | [L1](facts.candidates.jsonl#L1) | [L1](episodes.candidates.jsonl#L1) | [#31](https://github.com/pavlosuperhero/aider/issues/31), [#8](https://github.com/pavlosuperhero/aider/issues/8) |
| Cecli: saving ownership vs retaining a usable prior generation | [L2](facts.candidates.jsonl#L2) | [L2](episodes.candidates.jsonl#L2) | [#8](https://github.com/pavlosuperhero/aider/issues/8) |
| Aider: nonzero child exit lost when diagnostic text is empty | [L324](facts.candidates.jsonl#L324) | [L324](episodes.candidates.jsonl#L324) | [#41](https://github.com/pavlosuperhero/aider/issues/41) |
| Aider: separate file-mode regression after a semantic fix | [L325](facts.candidates.jsonl#L325) | [L325](episodes.candidates.jsonl#L325) | [#41](https://github.com/pavlosuperhero/aider/issues/41) (separate follow-up, not recurrence) |
| Aider: valid tool-only reply breaks text-only readers | [L341](facts.candidates.jsonl#L341) | [L341](episodes.candidates.jsonl#L341) | [#43](https://github.com/pavlosuperhero/aider/issues/43) |
| Aider: empty replacement is not a miss | [L343](facts.candidates.jsonl#L343) | [L343](episodes.candidates.jsonl#L343) | [#42](https://github.com/pavlosuperhero/aider/issues/42) |

Existing DAEDAL findings stay in [#32](https://github.com/pavlosuperhero/aider/issues/32)–[#38](https://github.com/pavlosuperhero/aider/issues/38); #35 is an exposure question, not an observed incident. [#40](https://github.com/pavlosuperhero/aider/issues/40) owns independent evaluation qualification.

## Review gate before any use

Group by causal lineage before splitting. Exclude target fixes, equivalent patches, later comments and any future evidence at the decision cutoff. Records marked `reference_solution_bearing` are not eligible for same-lineage injection. Validate present-day caller behavior separately. Keep negative controls where the old lesson no longer applies. Do not move this packet into canonical `memory/*.jsonl` without an admission review.