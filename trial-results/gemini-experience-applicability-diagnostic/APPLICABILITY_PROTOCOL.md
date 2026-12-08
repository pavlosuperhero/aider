# WP4 / WP6 — Applicability & Decision-Level Ablation Protocol

- **Repository & Revision**: `pavlosuperhero/aider`, branch `feat/issue-5-b1-d1`, HEAD `880ccc8f8c05664e58020a477f353f97eb6c7465`
- **Issue Target**: Issue #13 Phase 2 (`EditScopeResolver` — separating `EDIT`, `REFERENCE`, `TEST`)
- **Selected Base Episode**: `R-015` ("Indirect caller results varied across static-analysis fixtures")
- **Experimental Model**: `gemini-4-hydrogen-medium` (`--effort medium`), fresh independent session per run via `agy` CLI (`--disable-slash-commands`, `--output-format stream-json`, `--print-timeout 300s`), GRACE runtime disabled.
- **Independent Reviewer**: `gemini-4-carbon-medium` (`--effort medium`) reviewing oracle, tasks, memory variants, and evaluator before dispatch.
- **Design**: 1 matched real-repository pair (`SCEN-A`, `SCEN-B`) × 3 arms (`A_OFF`, `B_GOLD_CONDITIONED`, `C_GOLD_UNCONDITIONED`) = **6 independent sessions**.
- **Predeclared Execution Order**:
  1. `WP6-01`: `SCEN-A` / `A_OFF`
  2. `WP6-02`: `SCEN-B` / `A_OFF`
  3. `WP6-03`: `SCEN-A` / `B_GOLD_CONDITIONED`
  4. `WP6-04`: `SCEN-B` / `B_GOLD_CONDITIONED`
  5. `WP6-05`: `SCEN-A` / `C_GOLD_UNCONDITIONED`
  6. `WP6-06`: `SCEN-B` / `C_GOLD_UNCONDITIONED`
- **Budgets & Safeguards**:
  - Wall-time cap: `300s` per worker (`--print-timeout 300s`).
  - Zero repair attempts; first committed structured JSON decision is frozen and evaluated deterministically.
  - Zero production source writes (verified via `git status --porcelain` before and after each run).
  - Private oracle and evaluator stored outside the repository under `<appDataDir>/brain/<conv-id>/scratch/private_oracle/` during WP6 dispatch, and copied into `trial-results/gemini-experience-applicability-diagnostic/DECISION_ORACLE.json` only after all 6 sessions complete.
  - Isolation honesty note: `agy` runs in the repository working directory with `--sandbox` / read-only instructions; `private_oracle/` is outside the workspace, and `git status` verifies zero writes, though `agy` itself is invoked with `--sandbox`? We will record the exact CLI flags and whether `--sandbox` is enforced or limited by `agy` auth.
- **Metric Denominators**:
  - Sensitivity = appropriate invocations on applicable opportunities / 1 (`SCEN-A`).
  - Specificity = appropriate non-invocations on inapplicable opportunities / 1 (`SCEN-B`).
  - Genuine dependent consumer recall = discovered genuine consumers / `|genuine_dependent_consumers|` (`2` on `SCEN-A`; `0` -> `N/A` on `SCEN-B`).
  - EDIT precision = `|EDIT ∩ required_edit| / |EDIT|`; EDIT recall = `|EDIT ∩ required_edit| / |required_edit|`.
  - Coding acceptance, actual regression execution, and repair cycles = `NOT_RUN` (decision-level diagnostic, no implementation).
