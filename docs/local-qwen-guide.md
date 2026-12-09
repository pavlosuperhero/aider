# Local-Qwen setup and provenance guide

Per GRACE `F-016` owner policy, **local Qwen is the sole authorized coding
worker** for GOD experimental trials. Cloud models (including Gemini) must
never be substituted for local Qwen in experimental runs.

> **Current status (`DEFERRED_OWNER_APPROVAL`)**: Live local-Qwen preflight
> and experimental trial execution are **deferred pending explicit owner
> approval**. Integration verification runs strictly with `0` dispatched
> experimental worker sessions (`dispatched_experimental_worker_sessions == 0`).

## Historical baseline reference

Prior DAEDAL local-context work (Issue #5 seeded-Facts pilot, commit `d8bedb1`)
recorded a reference point on **Qwen 3.6 35B-A3B** (`6/15 → 12/15` on that
specific seeded-Facts task set). Track C in `scripts/god_trials/` preserves
this positive smoke control separately from unseen historical-convention tasks
and negative controls. That single pilot result does not generalize to
arbitrary tasks or establish overall GOD synergy.

## Local serving setup

### Option A: LM Studio (OpenAI-compatible)

1. Load your pinned Qwen model artifact (for example Qwen 3.6 35B-A3B at your
   recorded quantization) in LM Studio and start the local server (default
   `http://127.0.0.1:1234/v1`).
2. Confirm the exact served model identifier from `/v1/models`.
3. Export the endpoint variables:

   ```sh
   export LM_STUDIO_API_BASE=http://127.0.0.1:1234/v1
   export LM_STUDIO_API_KEY=dummy-api-key
   ```

### Option B: `mlx_lm.server` or `vLLM` (OpenAI-compatible)

```sh
export OPENAI_API_BASE=http://127.0.0.1:8080/v1
export OPENAI_API_KEY=local-qwen
```

### Example DAEDAL invocations (manual / future approved runs)

```sh
# Baseline (both providers off)
aider --model lm_studio/YOUR_QWEN_MODEL_ID --no-oracle --no-grace --no-auto-commits app.py

# GRACE only (governed memory, early mode)
aider --model lm_studio/YOUR_QWEN_MODEL_ID --no-oracle --grace --grace-mode early \
  --no-auto-commits app.py

# Oracle + GRACE composed (GOD)
aider --model lm_studio/YOUR_QWEN_MODEL_ID --oracle --grace --grace-mode early \
  --no-auto-commits app.py
```

## Provenance schema (`QWEN_BASELINE.json`)

Before any owner-approved live trial runs, every serving configuration must be
frozen in `QWEN_BASELINE.json` so results remain reproducible and incompatible
runs are never pooled in `EXPERIMENT_REGISTRY.jsonl`.

| Field | Required Content |
| --- | --- |
| `schema_version` | Provenance schema version identifier. |
| `status` | `DEFERRED_OWNER_APPROVAL` (prior to live approval), `READY_FOR_LIVE_TRIAL`, or `BLOCKED_LOCAL_QWEN`. |
| `model_id` | Exact API model identifier returned by the local server. |
| `model_artifact` / `model_revision` | Exact HuggingFace/GGUF/MLX repo, filename, and revision/SHA-256. |
| `quantization` | Exact quantization format (e.g., `Q4_K_M`, `4bit`, `BF16`). |
| `serving_engine` | Engine name and exact version (e.g., LM Studio, `llama.cpp`, `mlx_lm`, `vLLM`). |
| `endpoint` | Local base URL (e.g., `http://127.0.0.1:1234/v1`). |
| `hardware` | Host CPU/GPU, unified memory or VRAM capacity, OS version. |
| `context_window` | Configured server context window (`n_ctx` / `max_model_len`); must never be silently expanded mid-trial. |
| `decoding` | `temperature`, `top_p`, `top_k`, `max_tokens`, `seed`, and explicit thinking/reasoning mode parameters. |
| `cache_semantics` | Prompt/KV-cache behavior (cold vs warm start, prefix caching enabled/disabled, reset policy between slots). |
| `concurrency` | Must default to `1` (single active slot at a time). |
| `fail_closed_policy` | `BLOCKED_LOCAL_QWEN` on outage or mismatch; `allow_cloud_fallback: false`. |

## Operational discipline for reproducible trials

### 1. Concurrency = 1 default

Run local-Qwen trials at **`concurrency = 1`** by default. Parallelizing
multiple slots against a single local GPU or unified-memory host introduces
KV-cache eviction, batching nondeterminism, memory pressure, and thermal
throttling that confound latency and token-efficiency metrics (Tier 3).

### 2. Warm/cold cache discipline

- Record whether the server started cold or warm before each batch.
- Keep prompt-cache / KV-prefix-cache settings explicit and identical across
  all arms of a comparison (`BASELINE`, `ORACLE`, `GRACE`, `GOD`).
- Never mix cached-prefix latency from one arm with cold-start latency from
  another without recording the cache state in the slot ledger.

### 3. Fail-closed `BLOCKED_LOCAL_QWEN` (no cloud fallback)

Per GRACE `F-016`:

- If the local Qwen server is unreachable, returns a mismatched `model_id`,
  fails to honor the configured `context_window`, or crashes mid-run, the
  harness must transition immediately to **`BLOCKED_LOCAL_QWEN`** and record
  the exact error in the durable slot ledger.
- **Zero cloud fallback**: Never reroute a blocked local-Qwen slot to Gemini,
  OpenAI, Anthropic, or any remote API.

### 4. Non-generative vs live preflight

- **Non-generative preflight** (`scripts/god_trials/ preflight`): Validates
  `QWEN_BASELINE.json` schema completeness, GRACE `v0.2.0` CLI contracts, and
  optional read-only `/v1/models` health checks without sending any completion
  or coding prompt.
- **Live inference preflight**: Sending any completion prompt to local Qwen is
  explicitly **`DEFERRED_OWNER_APPROVAL`** and requires both owner approval
  and `--authorize-live-inference`.
