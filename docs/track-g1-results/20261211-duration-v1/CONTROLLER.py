"""Fixed historical duration pair. No failed experimental slot is redispatched."""
import sys,json,subprocess,tempfile,time,os
from pathlib import Path
R=Path('/Users/Pavlo_Fabuliak/.codex/worktrees/track-g1/aider');M=Path('/Users/Pavlo_Fabuliak/Documents/Personal/aider');O=Path(__file__).parent;PY=str(M/'.venv/bin/python')
sys.path.insert(0,str(R))
from scripts.god_trials.schema import ExperimentProfile
from scripts.god_trials.cli import run_experiment,build_planned_slots
from scripts.god_trials.qwen_worker import LocalQwenWorkerAdapter,LocalQwenWorkerConfig
from scripts.god_trials.evaluators import EvaluationOutcome,EvaluatorQualificationReport,EvaluatorQualificationRun
from scripts.god_trials.isolation import generate_seatbelt_profile
S=json.loads((O/'TASK_SELECTION.json').read_text())
def save(p,x):p.write_text(json.dumps(x,indent=2,sort_keys=True)+'\n')
def evaluator(slot,ws,profile):
    ws=Path(ws).resolve();sb=generate_seatbelt_profile(ws,main_repo_root=M,readonly_allowed_paths=[R]);sb+='\n(deny file-write*)\n(deny file-write* (subpath "'+str(ws)+'"))\n(allow file-write* (literal "/dev/null"))\n'
    for a in ws.parents:sb+='(allow file-read-metadata (literal "'+str(a)+'"))\n'
    with tempfile.NamedTemporaryFile(mode='w',suffix='.sb',delete=False) as f:f.write(sb);path=f.name
    t=time.monotonic();checks=[]
    try:
        for args in [[PY,'smoke.py'],S['original_hidden_command']]:
            p=subprocess.run(['sandbox-exec','-f',path,*args],cwd=ws,env={'PATH':'/usr/bin:/bin','PYTHONDONTWRITEBYTECODE':'1','HOME':str(ws)},capture_output=True,text=True,timeout=30)
            checks.append({'passed':p.returncode==0,'stderr':p.stderr,'returncode':p.returncode})
    finally:Path(path).unlink()
    status=subprocess.check_output(['git','status','--porcelain','--untracked-files=all'],cwd=ws,text=True).splitlines();scope=tuple(x[3:] for x in status if x[3:]!='api.py')
    save(O/(slot.slot_id+'-independent-check.json'),{'checks':checks,'wall_seconds':time.monotonic()-t,'scope_violations':scope})
    return EvaluationOutcome(task_id='duration',accepted=all(x['passed'] for x in checks) and not scope,failed_checks=tuple(name for name,x in zip(['original_smoke','original_hidden'],checks) if not x['passed']),regression_failures=int(not checks[0]['passed']),unauthorized_edits=scope)
def profile():
    p=json.loads((O/'DRAFT_EXPERIMENT.json').read_text());rev=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip();p.update(daedal_revision=rev,daedal_runner_revision=rev,model_profile=str(O/'MODEL_PROVENANCE.json'));return ExperimentProfile.from_dict(p)
def adapter(endpoint,base):
    return LocalQwenWorkerAdapter(LocalQwenWorkerConfig(endpoint_base_url=endpoint,model_id='qwen/qwen3.6-35b-a3b',source_repo_root=str(O/'starter'),runner_repo_root=str(R),workspace_base_dir=str(base),timeout_seconds=600,private_evaluator_dirs=(str(O/'TASK_SELECTION.json'),str(O/'EVALUATOR_QUALIFICATION.json'),str(Path(__file__)))),evaluator=evaluator)
def delivery(base,slots):
    rows=[]
    for s in slots:
        folder=base/s.slot_id;req=[json.loads(l) for l in (folder/'captured_http_requests.jsonl').read_text().splitlines()];assert req
        texts=['\n'.join(m['content'] for m in r['messages']) for r in req]
        present=any('Read-only caller snapshot for this task.' in t and 'seconds * 1000' in t for t in texts);assert present==(s.arm_id=='CALLERS_BUILTIN')
        assert all(not any(x in t for x in ['<grace_memory','<oracle_catalog','<oracle_evidence','<caller_contract','<caller_audit','<read_range','<tdd_context']) for t in texts)
        guards=json.loads((folder/'proxy_safeguards.json').read_text());assert guards['max_generation_calls']==8 and guards['max_input_tokens']==24576 and guards['reserved_completion_tokens']==8192
        assert all(c['accepted'] for c in guards['context_checks']) and len(req)<=8
        assert all(r['sampling_params']=={'max_tokens':8192,'seed':20260401,'temperature':0.0,'top_p':1.0} for r in req)
        assert all((r['raw_response_usage'] or {}).get('prompt_tokens',0)<=24576 for r in req)
        rows.append({'arm':s.arm_id,'delivery_verified':True,'caller_evidence_present':present,'requests':len(req),'guards':guards,'usage':[r['raw_response_usage'] for r in req],'finish_reasons':[r['finish_reasons'] for r in req]})
    return rows

def fake():
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import threading
    class H(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']));content="api.py\n```python\n<<<<<<< SEARCH\ndef parse_duration(text):\n    return int(text)\n=======\ndef parse_duration(text):\n    return int(text[:-1])*60 if text.endswith('m') else int(text)\n>>>>>>> REPLACE\n```"
            raw=json.dumps({'id':'fake','object':'chat.completion','created':1,'model':'qwen/qwen3.6-35b-a3b','choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':content}}],'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}}).encode();self.send_response(200);self.end_headers();self.wfile.write(raw)
    server=ThreadingHTTPServer(('127.0.0.1',0),H);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base=O/'fake-final-workspaces';assert not base.exists()
    try:
        p=profile();a=adapter(f'http://127.0.0.1:{server.server_port}/v1',base);slots=build_planned_slots(p)
        for s in slots:
            r=a(s,p);assert r['verdicts']['infrastructure_correctness']=='PASS',r
        save(O/'FINAL_FAKE_DELIVERY.json',{'status':'PASS','zero_qwen_generations':True,'arms':delivery(base,slots)})
    finally:server.shutdown();server.server_close();thread.join()
    print('FINAL_NESTED_PREFLIGHT_PASS')
def live():
    assert json.loads((O/'FINAL_FAKE_DELIVERY.json').read_text())['status']=='PASS'
    p=profile();save(O/'FROZEN_EXPERIMENT.json',p.to_dict());q=json.loads((O/'EVALUATOR_QUALIFICATION.json').read_text());q['runs']=tuple(EvaluatorQualificationRun(**x) for x in q['runs']);q['reasons']=tuple(q['reasons']);q=EvaluatorQualificationReport(**q)
    with (O/'LIVE_DISPATCH_RESERVED').open('x') as f:f.write('Two experimental slots maximum. Never redispatch.\n')
    rc,r=run_experiment(p,ledger_path=O/'slot_ledger.jsonl',qwen_baseline_path=O/'MODEL_PROVENANCE.json',authorize_live_inference=True,worker_adapter=adapter('http://127.0.0.1:1234/v1',O/'workspaces'),qualification_report=q,require_qualification=True,source_repo_root=R)
    save(O/'EXECUTION_RESULT.json',r)
    assert rc==0,r
    save(O/'PAIRED_RESULTS.json',delivery(O/'workspaces',build_planned_slots(p)));print('TWO_SLOT_TRIAL_COMPLETE',flush=True)
if __name__=='__main__':
    {'fake':fake,'live':live}[sys.argv[1]]()
