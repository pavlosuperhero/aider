import json,hashlib,subprocess
from pathlib import Path
O=Path(__file__).parent;M=O.parents[1];R=Path('/Users/Pavlo_Fabuliak/.codex/worktrees/track-g1/aider')
latest={};launch=[]
for line in (O/'slot_ledger.jsonl').read_text().splitlines():
    row=json.loads(line);latest[row['slot_id']]=row
    if row['state']=='LAUNCHED':launch.append(row['arm_id'])
assert len(latest)==2 and len(launch)==2
rows=[]
for slot,record in sorted(latest.items()):
    folder=O/'workspaces'/slot;captured=[json.loads(l) for l in (folder/'captured_http_requests.jsonl').read_text().splitlines()];assert len(captured)==1
    req=captured[0];usage=req['raw_response_usage'];evaluation=json.loads((folder/'eval_receipt.json').read_text());checks=json.loads((O/(slot+'-independent-check.json')).read_text());metric=record['metrics']['resource_efficiency'];guards=json.loads((folder/'proxy_safeguards.json').read_text())
    assert usage['prompt_tokens']==guards['context_checks'][0]['input_tokens']<=24576
    assert req['sampling_params']=={'max_tokens':8192,'seed':20260401,'temperature':0.0,'top_p':1.0}
    (folder/'ACTUAL_REQUEST.json').write_text(req['raw_request_body']);(folder/'ACTUAL_RESPONSE.json').write_text(req['raw_response_body'])
    (folder/'GENERATED_GITIGNORE.txt').write_bytes((folder/'workspace/.gitignore').read_bytes())
    (folder/'CANDIDATE_STATUS.txt').write_text(subprocess.check_output(['git','status','--porcelain','--untracked-files=all'],cwd=folder/'workspace',text=True))
    rows.append({'arm':record['arm_id'],'slot_state':record['state'],'infrastructure':'PASS','treatment_delivery':'VERIFIED','caller_evidence_present':record['arm_id']=='CALLERS_BUILTIN','original_smoke_pass':checks['checks'][0]['passed'],'original_hidden_pass':checks['checks'][1]['passed'],'strict_first_attempt_accepted':'UNKNOWN','strict_final_accepted':evaluation['outcome']['accepted'],'strict_scope_violations':checks['scope_violations'],'scope_attribution':'Aider bootstrap generated .gitignore before model request; not a model edit','server_input_tokens':usage['prompt_tokens'],'server_completion_tokens':usage['completion_tokens'],'server_reasoning_tokens':usage['completion_tokens_details']['reasoning_tokens'],'non_reasoning_completion_tokens':usage['completion_tokens']-usage['completion_tokens_details']['reasoning_tokens'],'finish_reason':req['finish_reasons'][0],'actual_generation_calls':len(captured),'repairs':0,'worker_wall_seconds':metric['wall_seconds'],'evaluation_overhead_seconds':metric['verification_overhead_seconds'],'candidate_digest':evaluation['receipt']['candidate_digest'],'cached_tokens':'UNKNOWN','runtime_caller_discovery_overhead':'UNKNOWN','framework_reported_model_calls':metric['model_calls'],'request_sha256':req['request_sha256']})
(O/'TRACK_G1_RESULTS.jsonl').write_text(''.join(json.dumps(r,sort_keys=True)+'\n' for r in rows))
expected=[a['arm_id'] for a in json.loads((O/'FROZEN_EXPERIMENT.json').read_text())['arms']]
decision={'verdict':'G1_INCONCLUSIVE','experimental_worker_sessions':2,'actual_generation_calls':2,'slot_retries':0,'repairs':0,'cloud_generation_calls':0,'caller_delivery_verified':True,'strict_acceptance_favors':'neither','observed_functional_checks_favor':'CALLERS_BUILTIN','intended_seeded_order':expected,'actual_order':launch,'protocol_deviations':['Ledger sorted slot identifiers instead of frozen seeded order','Historical task bootstrap .gitignore initialization omitted; runtime generated untracked file and strict scope rejected both'],'limitations':['Single pair cannot establish general effectiveness','Missing cache and runtime discovery overhead measurements remain UNKNOWN','Framework model_calls telemetry says0 while actual capture proves1 perarm; raw server/capture data are authoritative'],'next_step_proposed_only':'Offline reproduce original fixture bootstrap (including committed ignore policy) and test actual seeded dispatch ordering, then seek owner authorization for any new matched pair. No additional inference now.'}
(O/'TRACK_G1_DECISION.json').write_text(json.dumps(decision,indent=2)+'\n')
# Preserve original starter objects for reproducibility without publishing a full worktree.
subprocess.run(['git','bundle','create',str(O/'STARTER.bundle'),'HEAD'],cwd=O/'starter',check=True,capture_output=True)
history=[]
for name in ['god-track-a-smoke-v1-live-309baa7f','god-track-a-smoke-v1-remediation-d2563d4d','god-output-budget-diagnostic-20261210-v1']:
    base=M/'trial-results'/name;manifest=json.loads((base/'SHA256_MANIFEST.json').read_text());files=manifest.get('artifacts',manifest.get('files'))
    for rel,value in files.items():
        expected_hash=value['sha256'] if isinstance(value,dict) else value
        assert hashlib.sha256((base/rel).read_bytes()).hexdigest()==expected_hash.removeprefix('sha256:'),(name,rel)
    history.append({'run':name,'verified_artifacts':len(files),'mismatches':0})
for rel,value in json.loads((O/'PRESERVATION_BASELINE.json').read_text()).items():assert hashlib.sha256((M/rel).read_bytes()).hexdigest()==value
(O/'PRESERVATION_VERIFICATION.json').write_text(json.dumps({'canonical_memory_unchanged':True,'historical_evidence':history},indent=2)+'\n')
table='\n'.join(f"| {r['arm']} | {'PASS' if r['original_smoke_pass'] else 'FAIL'} | {'PASS' if r['original_hidden_pass'] else 'FAIL'} | REJECTED | {r['server_input_tokens']} | {r['server_completion_tokens']} | {r['server_reasoning_tokens']} | {r['worker_wall_seconds']:.2f} | {r['evaluation_overhead_seconds']:.3f} |" for r in rows)
report='''# Track G.1 — builtin passive local callers

**Verdict: G1_INCONCLUSIVE.** Two experimental worker sessions completed with one local generation each; no retries, repairs, cloud generation or additional trials. Expected caller evidence was eligible and delivered only to CALLERS_BUILTIN. Its original smoke/hidden checks passed; BASELINE passed smoke but failed the hidden caller check. Both original strict acceptance receipts remain REJECTED because startup generated an out-of-scope `.gitignore`. Actual dispatch also departed from the frozen randomized order. No post-hoc acceptance promotion is made.

## Integration, review and preflight

[PR #28](https://github.com/pavlosuperhero/aider/pull/28) merged normally as `f4a73c79995a48e135e3f43a79e8deddb9eb2af5`, with the existing branch retained. Independent read-only agent review approved after all required findings were fixed; no owner approval was impersonated or protection bypassed. Final affected suite18/18passed87.32s. Real Coder.send and normal adapter/CLI tests under actual Seatbelt proved eight forwards including failed upstream, ninth blocked, direct upstream denied, and oversized initial/repair rejection. The final nested paired fake-server preflight passed with zero Qwen generation; references, bytecode, canonical/sibling copies and Git-history paths were denied. Final active workspace/config allowances solved earlier nested import failures; failed preflight evidence remains preserved. See merged `docs/issue-27-gates/FINAL_PREFLIGHT.md` and this bundle's final preflight logs.

## Frozen task and configuration

Original `duration` task from `scripts/local_context_trial/heldout.py`, selected as the first caller-dependent fixture in corpus order for its consumer-unit contract, not prior arm success. Original prompt and smoke/hidden assertions are unchanged. Existing evaluator qualification protocol passed7/7 against two distinct valid implementations, unchanged starters and wrong-unit mutant. Exact original fixture bytes and starter commit are in TASK_SELECTION.json and STARTER.bundle. Hidden tests/reference solutions stayed outside worker-visible workspaces and runtime private paths.

Builtin eligibility retrieved `consumer.py` using parse_duration's result as seconds and multiplying by1000. Actual captured messages verify the read-only caller snapshot and this consumer line in treatment and its absence in baseline. No Oracle/GRACE/Facts/ReadRange/Contract/Audit/TDD context was activated. Both received the same task and editable scope (`api.py`), snapshots, evaluator and runtime settings; local callers were the intended single factor.

Local Qwen3.6-35B-A3B Q4_K_M; temperature0, top_p1, seed20260401; unchanged thinking-enabled template verified without generation. Qwen had unloaded overnight and was restored using original serving context262144/parallel4. Experiment concurrency1; per-slot600-second deadline, eight-generation cap, three reflections;8192 completion is owner-selected provisional headroom, not a calibrated optimum. Every actual request reserved8192 within32768, with real template/tokenizer input maximum24576. Server input counts matched proxy token counts exactly. No silent proxy truncation, budget violation or infrastructure failure occurred. PRE_DISPATCH_FREEZE.json, FROZEN_EXPERIMENT.json, MODEL_PROVENANCE.json and SERVING_PROVENANCE.json retain settings and identities.

## Observed pair

| Arm | Original smoke | Original hidden | Original strict acceptance | Server input | Completion | Reasoning (included) | Worker seconds | Eval overhead seconds |
|---|---|---|---|---:|---:|---:|---:|---:|
'''+table+'''

Both finish reasons were `stop`; each made one actual generation and zero repairs. Receipts bind each candidate digest. Reasoning is included in completion, not added twice. Actual requests/responses, raw usage, patches, effective settings, isolation profiles, guard receipts, generated ignore files and independent checks are preserved under `workspaces/<slot_id>/`. Original slot_ledger.jsonl and evaluator receipts are immutable. TRACK_G1_RESULTS.jsonl derives call/usage counts from capture rather than Aider estimates.

## Interpretation and observed failures

**Delivery:** verified, relevant caller evidence in treatment only. **Functional correctness:** observed smoke+hidden results favor CALLERS_BUILTIN in this case. **Strict acceptance:** favors neither (both rejected). **Resources:** treatment used2155+1796=3951 server-reported tokens versus baseline2104+2274=4378; worker time25.04s versus32.46s. These are descriptive observations for one order-confounded pair, not evidence of general savings or effectiveness.

Two protocol deviations prevent a clean calibrated comparison:

1. Frozen intended order was CALLERS_BUILTIN→BASELINE, but actual LAUNCHED timestamps show BASELINE→CALLERS_BUILTIN. `SlotLedger.all_slots()` sorts slot identifiers, overriding profile arm order. The earlier issue progress comment claiming seeded execution was corrected; the intended order is not represented as the actual order.
2. The historical runner initializes `.gitignore` before committing a fixture (`scripts/local_context_trial/run.py`, setup around line1670). This fixture export copied CaseSpec files but omitted that bootstrap policy. Both actual workers auto-created `.gitignore` containing `.aider*`, before model output (stdout records it). The frozen strict scope rejected that extra file. The model-generated edits target only api.py, but the complete candidate includes the startup artifact. Preserve the original scope failures; do not silently exclude the file, rescore acceptance, or claim a verified repair.

The functional difference remains observable: baseline's patch fails the original hidden caller assertion even apart from scope; treatment's passes it. This single result cannot establish general component effectiveness, and the deviations prohibit an accepted-patch success claim.

The ledger's legacy telemetry reports model_calls=0 despite one real capture/guard forward per arm. Raw capture/server usage are authoritative; this discrepancy is preserved. Cache usage is not reported and remains UNKNOWN, rather than copying legacy zero defaults. Fresh isolated worker processes do not force server KV-cache flushing. Runtime caller-discovery overhead is UNKNOWN; the separate eligibility lookup measured about1.34ms, not a runtime overhead comparison. First-attempt independent acceptance is UNKNOWN because independent checks ran on final candidates rather than immediately at first application; the original strict final verdicts remain rejected. Functional checks are reported separately. Energy/cost measurements remain UNKNOWN.

## Preservation and next proposed step

Canonical GRACE memory is unchanged. Historical original smoke39/39, remediation22/22 and output-budget diagnostic79/79 manifest entries verify unchanged. Earlier failed preflight evidence is retained. The SHA-256 manifest seals this report and all selected evidence; disposable worktree/history/cache directories are excluded, with original starter Git objects preserved in STARTER.bundle.

Proposed next step, **not executed**: correct the offline fixture bootstrap to mirror its original committed ignore policy; test that actual dispatch honors the frozen seeded order; validate accounting against HTTP capture. Only then seek owner authorization for a fresh matched pair on the same task/configuration. Do not expand the corpus, run another component or change permanent feature defaults based on this pair.

**Hard stop reached: two experimental sessions, two local generation calls, no slot retries.** No further inference, runtime selection, component enablement/removal, architecture redesign or canonical-memory modification occurred. Dedicated tracking issue: [#27](https://github.com/pavlosuperhero/aider/issues/27); provenance issue: [#26](https://github.com/pavlosuperhero/aider/issues/26).
'''
(O/'TRACK_G1_REPORT.md').write_text(report)
print(json.dumps({'decision':decision,'rows':rows},indent=2))
