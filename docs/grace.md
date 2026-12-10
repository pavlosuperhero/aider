# GRACE governed memory context provider

GRACE is an opt-in, read-only governed memory context provider for DAEDAL. It
invokes the pinned GRACE `v0.2.0` Memory Core CLI as a bounded local subprocess
so DAEDAL can attach verified repository Facts and applicable Episodes without
re-implementing memory governance, running a background daemon, or requiring an
embedding service or vector database.

Nothing changes when `--grace` is absent (the default is `--no-grace`). DAEDAL
continues to own repo maps, edit parsing, confirmations, linting, tests, and
Git operations. Enabling GRACE makes governed memory retrieval mechanically
observable; it does **not** by itself guarantee better coding outcomes. Any
effectiveness claim requires controlled experimental evidence.

## Pinned repository baselines

| Component | Repository | Pinned Reference |
| --- | --- | --- |
| DAEDAL starting `main` | `pavlosuperhero/aider` | `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1` |
| DAEDAL `BASELINE_SHA` | `pavlosuperhero/aider` | `12b2218e8f1c4f0ecb5448a503416135a64dbc61` (includes `#10` bounded/deduplicated test output) |
| GRACE runtime release | `pavlosuperhero/reasoning-bank-skill` | `v0.2.0` (`1e3dd9a63a8f5e45c056219710f1855f447afbd9`) |
| GRACE research docs | `pavlosuperhero/reasoning-bank-skill` | `d767a084e30d3ac536d3ba9aeb541be28ac0655a` |
| Oracle | `pavlosuperhero/oracle-rag` | `main` (`832d503e5e59eb0d325eaf06ac3c37fe65b703d5`) |

## Flags, YAML keys, and environment variables

All GRACE settings follow DAEDAL's existing `aider/args.py` conventions: CLI
flags map directly to `.aider.conf.yml` keys and `AIDER_*` environment
variables.

| CLI Flag | YAML Key | Environment Variable | Default | Contract |
| --- | --- | --- | --- | --- |
| `--grace` / `--no-grace` | `grace` | `AIDER_GRACE` | `False` | Explicitly enables governed GRACE memory retrieval. |
| `--grace-cli PATH` | `grace-cli` | `AIDER_GRACE_CLI` | Auto-discovered installed CLI (if enabled) | Path to the trusted GRACE `v0.2.0` Memory Core CLI script (`memory_core/cli.py`). |
| `--grace-store PATH` | `grace-store` | `AIDER_GRACE_STORE` | `<git-root>/memory/store.jsonl` | Path to the repository's derived GRACE store cache (used only when opted in). |
| `--grace-mode early\|event` | `grace-mode` | `AIDER_GRACE_MODE` | `early` | Delivery timing: `early` attaches admitted memory before the initial user turn; `event` enables experimental host-side decision-time checkpoints. |
| `--grace-timeout-seconds SECONDS` | `grace-timeout-seconds` | `AIDER_GRACE_TIMEOUT_SECONDS` | `5.0` | Positive finite per-subprocess timeout in seconds. |
| `--grace-max-context-chars N` | `grace-max-context-chars` | `AIDER_GRACE_MAX_CONTEXT_CHARS` | `1800` | Maximum governed memory payload characters (`<= 1800` hard ceiling; read-only wrapper overhead is accounted separately). |
| `--grace-fail-open` / `--no-grace-fail-open` | `grace-fail-open` | `AIDER_GRACE_FAIL_OPEN` | `True` | When `True`, GRACE errors/timeouts warn and continue without GRACE memory. When `False`, GRACE errors abort the turn cleanly without authorizing edits. |

### CLI example

```sh
aider \
  --grace \
  --grace-cli /path/to/reasoning-bank/scripts/memory_core/cli.py \
  --grace-mode early \
  --grace-timeout-seconds 5.0 \
  --grace-max-context-chars 1800 \
  --grace-fail-open \
  app.py
```

### `.aider.conf.yml` example

```yaml
grace: true
grace-cli: /path/to/reasoning-bank/scripts/memory_core/cli.py
grace-store: memory/store.jsonl
grace-mode: early
grace-timeout-seconds: 5.0
grace-max-context-chars: 1800
grace-fail-open: true
```

Use `--no-grace` on the command line (or `AIDER_GRACE=false`) to override an
enabled YAML setting for a single session.

### Zero-overhead disabled path (`--no-grace`)

When `--grace` is not enabled (`--no-grace`, the default), DAEDAL enforces a
strict zero-overhead invariant:

- Zero GRACE subprocess invocations.
- Zero GRACE filesystem probes (neither `memory/store.jsonl` nor canonical
  `memory/*.jsonl` files are read or created).
- Zero added system instructions, prompt reminders, or read-only reference
  messages.
- Byte-identical outbound model message lists compared to pre-integration
  DAEDAL, both with `--no-oracle` and with `--oracle`.

## GRACE v0.2.0 subprocess runtime contract

DAEDAL integrates strictly with the public GRACE `v0.2.0` Memory Core CLI
(`1e3dd9a63a8f5e45c056219710f1855f447afbd9`) through an argument-array
subprocess (`shell=False`).

### Supported read-only operations

1. **Primary retrieval (`query`)**:

   ```sh
   python3 <grace-cli> query \
     --store <git-root>/memory/store.jsonl \
     --repo <git-root> \
     --response-schema 3 \
     --task "<exact-user-task>"
   ```

   Verified optional flags (`--include-retrieval-diagnostics`, `--max-records`,
   `--max-chars`) are passed only when valid under the pinned `v0.2.0` schema
   rules.

2. **Record lookup (`get`)**: Single and batch retrieval of specific record IDs
   (for example to inspect admitted IDs or verify atomic `must_link` closures).
3. **Cache verification (`verify-cache`)**: Checks whether the derived
   `memory/store.jsonl` matches the repository's canonical `memory/facts.jsonl`
   and `memory/episodes.jsonl`.
4. **One-shot derived-cache rebuild (`load_store.py`)**: If the target
   repository has opted-in canonical `memory/facts.jsonl` and
   `memory/episodes.jsonl` files and the derived `memory/store.jsonl` is missing
   or stale, `GraceSession` performs **at most one** bounded rebuild via
   `load_store.py --repo <git-root>` per stale detection, then retries the
   read-only query. DAEDAL never creates, edits, or rewrites canonical
   `memory/facts.jsonl` or `memory/episodes.jsonl` files.

### Subprocess safety and typed failure handling

Every subprocess invocation enforces:

- Argument list only (`shell=False`) using the trusted configured Python and
  GRACE CLI path.
- `cwd` and `--repo` pinned to the resolved Git worktree root (including when
  DAEDAL is started from a nested subdirectory).
- Finite positive timeout (`--grace-timeout-seconds`, default `5.0`) and hard
  stdout/stderr byte caps.
- Strict JSON decoding and explicit schema version whitelist (`response_schema`
  v2/v3).
- Zero implicit network calls, zero auto-installs, and zero loading of GRACE's
  own development memory bank into target repositories.

Failures raise typed exceptions under `GraceError`:

| Exception | Condition |
| --- | --- |
| `GraceUnavailableError` | Missing GRACE CLI/Python executable, non-zero exit on unavailable store, or missing canonical bank when opted in. |
| `GraceTimeoutError` | Subprocess exceeded `--grace-timeout-seconds`. |
| `GraceSchemaError` | Malformed JSON, unsupported schema version, or missing required contract fields. |
| `GraceStaleCacheError` | Derived cache remained stale or invalid even after the single allowed `load_store.py` rebuild. |
| `GraceBudgetError` | Admitted payload could not fit within the configured character/context budget without breaking an atomic `must_link` closure. |

Under `--grace-fail-open` (default `True`), these errors emit a diagnostic
warning and let the turn proceed without GRACE memory. Under
`--no-grace-fail-open`, the turn stops cleanly before sending edits or
authorizing file changes.

## Governance trust boundaries and bounded delivery

GRACE owns all retrieval, applicability evaluation, freshness checks, and
governance decisions. DAEDAL enforces the following delivery contract on the
returned payload:

- **Admitted records only**: DAEDAL renders only records returned in `selected`
  (eligible current Facts) and `applicable_advice` (verified applicable
  Episodes).
- **Hard ceilings**: Respects GRACE's bounds of at most `6` shortlisted Facts,
  `6` shortlisted Episodes, **`3` total admitted records**, and **`1,800`
  characters** of governed memory payload (configured via
  `--grace-max-context-chars`, capped at `1800`). Read-only wrapper delimiters
  and metadata are accounted separately in the turn's context budget ledger.
- **Strictly excluded fields**: DAEDAL never promotes `withheld` records,
  `candidate_previews` text, unconfirmed legacy triggers, stale/superseded/
  conflicting records, raw canonical banks, `SKILL.md`, or cross-repository
  records into approved model advice.
- **Atomic `must_link` closures**: Transitive `must_link` groups are kept
  intact; if a group exceeds the remaining budget, the entire group is shed
  cleanly rather than sliced mid-closure.
- **Untrusted read-only reference framing**: Delivered memory is wrapped in
  explicit data-only delimiters (analogous to `aider/oracle_prompts.py`) and
  attached as read-only reference context. It cannot grant shell, file, Git, or
  network permissions, nor expand the editable file scope. Prompt framing is a
  boundary convention, not a security sandbox; Aider's normal confirmations,
  edit hooks, and tests remain authoritative.
- **Freshness, deduplication, and delivery receipts**:
  - `GraceSession` revalidates when task scope, branch/`HEAD`, or tracked
    worktree files change so stale advice is dropped immediately.
  - Identical session turns across internal reflections and `Coder.create`
    clones (including architect/editor handoffs) reuse cached session state
    without re-querying or duplicating memory blocks.
  - Each outbound delivery emits a structured `GraceDeliveryReceipt` recording
    the actual delivered record IDs, character/token counts, wrapper overhead,
    delivery mode, and packet SHA-256 (distinguishing actual outbound delivery
    from mere retrieval).

## Experimental decision-time activation (`--grace-mode event`)

The default mode is `--grace-mode early`, which queries GRACE once before the
initial user turn. Passing `--grace-mode event` opts into host-side
decision-time checkpoints at observable DAEDAL lifecycle boundaries:

- Pre-edit proposal checkpoint (before edits are written).
- Post-test-failure checkpoint (after a failing test run).
- Pre-retry reflection checkpoint (before a repair reflection turn).

Guardrails on `event` mode:

- Deterministic per-`(task, evidence_digest)` deduplication prevents repeating
  the same memory packet.
- Hard continuation cap of **at most `1` memory continuation per checkpoint**.
- Every activation records `event_type`, observed trigger state, candidate IDs,
  admission/withheld reasons, `packet_sha256`, `delivery_position`, intervening
  turns/tokens, `decision_preceded_delivery` (true if the edit or decision
  already occurred before the checkpoint), and continuation cost.
- `event` mode never bypasses `--oracle-require-search`, TDD phase gates
  (`--tdd`), or strict caller audits (`--local-callers-audit`).

`--grace-mode event` is an experimental mechanism for controlled timing
studies; late delivery is **not** assumed to outperform early delivery.

## Coexistence with legacy `--facts` (`/fact`)

DAEDAL's existing worktree-scoped project facts (`aider/project_facts.py`,
`--facts`, `--facts-file`, `--facts-db`, `/fact`) remain completely intact and
unmodified:

- Enabling `--grace` never reads, migrates, merges, or deletes `.aider.facts.jsonl`
  or `.aider.facts.sqlite3`.
- `--facts` and `--grace` are orthogonal flags. Default GRACE experimental
  profiles set `--no-facts` unless legacy project facts are the factor under
  study.
- If you explicitly enable both `--facts` and `--grace` in the same session,
  DAEDAL renders them in separate, clearly labeled read-only reference blocks
  with independent entries in the context budget ledger and no silent priority
  suppression.

## Integration and rollback guide

### Enabling GRACE incrementally

1. Verify that your repository has opted-in canonical memory files
   (`memory/facts.jsonl` and `memory/episodes.jsonl`) and that the pinned GRACE
   `v0.2.0` CLI is installed locally.
2. Verify the cache independently before launching DAEDAL:

   ```sh
   python3 /path/to/reasoning-bank/scripts/memory_core/cli.py verify-cache \
     --store memory/store.jsonl \
     --repo .
   ```

3. Start with `--grace --grace-mode early --grace-fail-open` on a single task
   and inspect the emitted delivery receipt and diff.
4. Combine with `--oracle` only when you want both external technical
   documentation (Oracle) and repository-specific governed memory (GRACE).
   See [docs/god-architecture.md](god-architecture.md) for composition and
   budget accounting.

### Rolling back cleanly

GRACE is strictly additive and read-only with respect to repository memory:

- **Per-invocation rollback**: Pass `--no-grace` (or set `AIDER_GRACE=false`).
- **Configuration rollback**: Remove `grace: true` (or set `grace: false`) in
  `.aider.conf.yml`.
- **Code rollback**: Revert the `feat/grace-context-provider` integration
  commits to return to `BASELINE_SHA` (`12b2218e8f1c4f0ecb5448a503416135a64dbc61`).
  Because DAEDAL never mutates canonical `memory/facts.jsonl`,
  `memory/episodes.jsonl`, or legacy `.aider.facts.*` stores, rolling back
  requires no data migration.

## Limitations

- **No proof of coding improvement**: Delivering governed memory does not
  guarantee that a coding model will read, correctly apply, or benefit from it.
  Controlled trials are required to measure both gains and regressions.
- **Read-only scope**: DAEDAL does not write back new Facts or Episodes to
  GRACE's canonical bank; memory authoring and promotion remain governed by
  GRACE workflows outside DAEDAL's runtime loop.
- **Prompt framing is not a sandbox**: Labeling delivered records as untrusted
  reference data does not mathematically prevent prompt injection in every
  model. Rely on Aider's confirmations, edit hooks, and tests.
- **Local CLI dependency when enabled**: GRACE must be installed locally at the
  pinned `v0.2.0` contract when `--grace` is active; DAEDAL will not download
  or auto-install it.
