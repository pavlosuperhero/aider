# Zero-Inference Preflight Report (`PREFLIGHT_REPORT.md`)

- **Branch**: `feat/grace-context-provider`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **Live Inference Calls Executed**: `0`
- **Dispatched Experimental Worker Sessions**: `0`

## 1. Static Configuration & Profile Validation (`0` LLM calls)

Command:
```bash
python3 -m scripts.god_trials validate
python3 -m scripts.god_trials preflight --profile scripts/god_trials/profiles/track_a_factorial.json
python3 -m scripts.god_trials dry-run --profile scripts/god_trials/profiles/track_a_factorial.json
```

Results:
- **Tracks A–H declarative profiles**: 8/8 `valid: true`, 0 errors, 0 arm-confounding violations.
- **Historical registry (`EXPERIMENT_REGISTRY.jsonl`)**: 10/10 entries `valid: true`.
- **Track A dry-run**: `planned_slots: 16`, `arms: ["BASELINE", "ORACLE", "GRACE", "GOD"]`, `seatbelt_profile_sha256: 8145854d81d8e4ae36ec432e4947d186522f28f8b9d99a07a6a42af077020b01`, `live_inference_calls: 0`, `dispatched_experimental_worker_sessions: 0`.

## 2. GRACE `v0.2.0` Runtime Contract Preflight (`0` LLM calls)

- **Pinned GRACE `v0.2.0` repo**: `/Users/Pavlo_Fabuliak/Documents/Personal/reasoning-bank-skill` (`v0.2.0` = `1e3dd9a63a8f5e45c056219710f1855f447afbd9`; `main` = `d767a084e30d3ac536d3ba9aeb541be28ac0655a`).
- **Real subprocess contract suite (`tests/basic/test_grace_cli_contract.py`)**: **6/6 PASSED** (`load_store.py`, `verify-cache`, `query --response-schema 3`, `get` single & batch, one-shot stale rebuild, incompatible CLI fail-closed).
- **Environment Note**: The global skill copy at `~/.gemini/config/skills/reasoning-bank/scripts/memory_core_cli.py` is pre-v0.2.0 (supports `--response-schema {1,2}` only). Pass `--grace-cli /Users/Pavlo_Fabuliak/Documents/Personal/reasoning-bank-skill` (or upgrade the installed skill to `v0.2.0`) when running with schema v3.

## 3. Oracle Catalog Preflight (`0` coding inference calls)

- **Local Oracle repository**: `/Users/Pavlo_Fabuliak/Documents/Personal/oracle-rag` (`main` = `832d503e5e59eb0d325eaf06ac3c37fe65b703d5`; active branch `feature/evidence-assembly` = `fdb69ed034754ba781a3d3491333a2ed6a69845d`).
- **Non-generative catalog check (`oracle sources`)**: **REACHABLE** (`276` indexed documents).
- **Live Oracle coding smoke**: `DEFERRED_OWNER_APPROVAL` (offline contract tests in `test_oracle.py`, `test_oracle_integration.py`, and `test_grace_composition.py` all PASS).

## 4. Local-Qwen Provenance & Live Inference Readiness

- **Config Digest (`QWEN_BASELINE.json`)**: `abf6c9fcba1e6ab68a8e92db370a419c3d42cc2d53e6d0420d989f6a55f116c9`
- **Static Provenance Validation**: `valid: true` (`concurrency: 1`, `cloud_fallback_allowed: false`, local endpoint schema frozen).
- **Live Local-Qwen Inference Preflight**: **`DEFERRED_OWNER_APPROVAL`** (zero inference requests sent; live endpoint verification requires explicit owner authorization after PR merge).
