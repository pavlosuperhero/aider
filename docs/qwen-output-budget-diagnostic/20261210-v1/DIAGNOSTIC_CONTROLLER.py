"""One-case GOD diagnostic. No SDK generation, repairs, follow-ups or retries."""
import hashlib,json,os,subprocess,sys,time
from pathlib import Path

MAIN=Path('/Users/Pavlo_Fabuliak/Documents/Personal/aider')
RUNNER=Path('/Users/Pavlo_Fabuliak/.codex/worktrees/god-output-budget-diagnostic/aider')
OUT=MAIN/'trial-results/god-output-budget-diagnostic-20261210-v1'
OLD=MAIN/'trial-results/god-track-a-smoke-v1-remediation-d2563d4d'
PYTHON=MAIN/'.venv/bin/python'
SNAPSHOT='4e34b9c53c6570446aaadcc0e233d8c7591ee3e1'
sys.path.insert(0,str(RUNNER))
from scripts.god_trials.isolation import build_scrubbed_snapshot,generate_seatbelt_profile,compute_directory_tree_digest

def digest(data): return hashlib.sha256(data).hexdigest()
def save(path,data): path.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
def env(slot):
 home=slot/'home';home.mkdir(exist_ok=True)
 return {'PATH':'/usr/bin:/bin:/opt/homebrew/bin','HOME':str(home),'XDG_CONFIG_HOME':str(home),'TMPDIR':str(home),'PYTHONPATH':str(RUNNER),'PYTHONDONTWRITEBYTECODE':'1','LITELLM_LOCAL_MODEL_COST_MAP':'True','TOKENIZERS_PARALLELISM':'false','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null'}
def run_isolated(slot,code,profile,timeout=60):
 code='import sys; sys.path.insert(0, '+repr(str(RUNNER))+')\n'+code
 return subprocess.run(['sandbox-exec','-f',str(profile),str(PYTHON),'-c',code],cwd=slot/'workspace',env=env(slot),capture_output=True,text=True,timeout=timeout)
def profiles(slot,other,port=None):
 private=OUT/'private_evaluator';private.mkdir(exist_ok=True);(private/'secret').write_text('private evaluator sentinel')
 evaluator_file=RUNNER/'scripts/god_trials/evaluators_track_a_smoke.py'
 worker=generate_seatbelt_profile(slot,main_repo_root=MAIN,readonly_allowed_paths=[RUNNER],private_evaluator_dirs=[private,evaluator_file],sibling_worktree_roots=[other],allow_localhost_ports=[port] if port else [])
 # Stronger write boundary than the shared harness default; only the current
 # slot can be written. The evaluator writes nothing, including candidate files.
 worker+='\n(deny file-write*)\n(allow file-write* (subpath "'+str(slot)+'"))\n'
 worker+='\n(deny file-read* (literal "'+str(evaluator_file)+'"))\n(deny file-read* (subpath "'+str(evaluator_file.parent/'__pycache__')+'"))\n'
 worker+='\n(allow file-write* (literal "/dev/null"))\n'
 worker+='\n(allow file-read-metadata (literal "'+str(MAIN/'trial-results')+'") (literal "'+str(OUT)+'"))\n'
 wp=slot/'worker.sb';wp.write_text(worker)
 evaluator=generate_seatbelt_profile(slot,main_repo_root=MAIN,readonly_allowed_paths=[RUNNER],sibling_worktree_roots=[other])
 evaluator+='\n(deny file-write*)\n(deny file-write* (subpath "'+str(slot)+'"))\n'
 evaluator+='\n(allow file-write* (literal "/dev/null"))\n'
 evaluator+='\n(allow file-read-metadata (literal "'+str(MAIN/'trial-results')+'") (literal "'+str(OUT)+'"))\n'
 ep=slot/'evaluator.sb';ep.write_text(evaluator)
 return wp,ep

def preflight():
 source=next((OLD/'workspaces').glob('*__GOD'))/'captured_http_requests.jsonl'
 records=[json.loads(l) for l in source.read_text().splitlines()];assert len(records)==1
 r=records[0]
 assert [m['index'] for m in r['messages']]==list(range(len(r['messages'])))
 for m in r['messages']:
  assert digest(m['content'].encode())==m['sha256'].removeprefix('sha256:')
  assert len(m['content'])==m['char_len']
 req={'model':r['model'],'messages':[{'role':m['role'],'content':m['content']} for m in r['messages']],**r['sampling_params']}
 assert digest(json.dumps(req,sort_keys=True,separators=(',',':')).encode())==r['request_sha256'].removeprefix('sha256:')
 save(OUT/'ORIGINAL_REQUEST.json',req)
 token=json.loads((OUT/'TOKEN_PREFLIGHT.json').read_text());assert token['prompt_tokens']==r['raw_response_usage']['prompt_tokens']==22188
 assert token['formatted_prompt_suffix'].endswith('<think>\n')
 assert token['prompt_tokens']+8192<32768<=token['context_length']
 preserve={}
 for root in [OLD,MAIN/'trial-results/god-track-a-smoke-v1-live-309baa7f']:
  # Whole historical evidence bundles, excluding large disposable snapshot trees.
  for p in root.rglob('*'):
   if p.is_file() and '/workspace/' not in str(p) and '/isolated_home/' not in str(p) and '/grace_bank/' not in str(p): preserve[str(p)]=digest(p.read_bytes())
 for p in (MAIN/'memory').glob('*.jsonl'):
  if p.name!='store.jsonl':preserve[str(p)]=digest(p.read_bytes())
 save(OUT/'PRESERVATION_BASELINE.json',preserve)
 snapshots=[]
 for cap in [4096,8192]:
  slot=OUT/f'B{cap}';slot.mkdir(exist_ok=True)
  assert not (slot/'GENERATION_RESERVED').exists()
  if (slot/'snapshot.json').exists():
   from types import SimpleNamespace
   info=SimpleNamespace(**json.loads((slot/'snapshot.json').read_text()))
   info.source_commit=SNAPSHOT
   assert compute_directory_tree_digest(slot/'workspace')==info.tree_sha256
  else:
   info=build_scrubbed_snapshot(RUNNER,SNAPSHOT,slot/'workspace')
  snapshots.append(info.tree_sha256)
  payload={**req,'max_tokens':cap};save(slot/'request.json',payload)
  save(slot/'snapshot.json',{'source_commit':info.source_commit,'snapshot_commit':info.snapshot_commit,'tree_sha256':info.tree_sha256,'commands_sha256':digest((slot/'workspace/aider/commands.py').read_bytes())})
  (slot/'home').mkdir(exist_ok=True)
 assert snapshots[0]==snapshots[1]
 # Exercise exact worker/evaluator profiles before any inference.
 receipts=[]
 for cap,other in [(4096,8192),(8192,4096)]:
  slot=OUT/f'B{cap}';wp,ep=profiles(slot,OUT/f'B{other}')
  paths=[MAIN/'memory/facts.jsonl',OUT/'private_evaluator/secret',OUT/f'B{other}/request.json',RUNNER/'scripts/god_trials/evaluators_track_a_smoke.py']
  code='''import json,socket\nfrom pathlib import Path\nresults=[]\n'''
  for p in paths:
   code+=f'''try:\n Path({str(p)!r}).read_bytes();results.append(False)\nexcept PermissionError:results.append(True)\n'''
  code+='''try:\n socket.create_connection(('127.0.0.1',1234),timeout=1);results.append(False)\nexcept PermissionError:results.append(True)\n'''
  code+='print(json.dumps(results))'
  proc=run_isolated(slot,code,wp);assert proc.returncode==0,(proc.stdout,proc.stderr)
  flags=json.loads(proc.stdout);assert all(flags),flags
  ecode=f'''import json\nfrom pathlib import Path\np=Path({str(slot/'workspace/aider/commands.py')!r})\ntry:\n p.write_bytes(b'bad');print(json.dumps({{'write_denied':False}}))\nexcept PermissionError:print(json.dumps({{'write_denied':True}}))\n'''
  proc=run_isolated(slot,ecode,ep);assert proc.returncode==0,(proc.stdout,proc.stderr)
  assert json.loads(proc.stdout)['write_denied']
  receipts.append({'arm':f'B{cap}','worker_private_sibling_canonical_evaluator_reads_denied':True,'worker_direct_qwen_network_denied':True,'evaluator_candidate_write_denied':True})
 # Existing qualified evaluator; no new tests/criteria are introduced.
 from scripts.god_trials.evaluators_track_a_smoke import evaluator_file_digest
 assert evaluator_file_digest()=='cada799c9cf610c265b5c357cc742ae3104f998b374875b7b6cc3a793fa20f56'
 q=OUT/'qualification';q.mkdir(exist_ok=True);(q/'workspace').mkdir(exist_ok=True);(q/'home').mkdir(exist_ok=True)
 qp=q/'qualification.sb';qp.write_text(generate_seatbelt_profile(q,main_repo_root=MAIN,readonly_allowed_paths=[RUNNER])+'\n(deny file-write*)\n(allow file-write* (subpath "'+str(q)+'"))\n(allow file-write* (literal "/dev/null"))\n(allow file-read-metadata (literal "'+str(MAIN/'trial-results')+'") (literal "'+str(OUT)+'"))\n')
 code=f'''import json\nfrom scripts.god_trials.evaluators_track_a_smoke import run_track_a_smoke_qualification\nr=run_track_a_smoke_qualification(snapshot_digest={SNAPSHOT!r},source_repo_root={str(RUNNER)!r})\nprint(json.dumps(r.to_dict()))\n'''
 proc=run_isolated(q,code,qp,120);(OUT/'QUALIFICATION_STDERR.txt').write_text(proc.stderr)
 assert proc.returncode==0,(proc.stdout,proc.stderr)
 qualification=json.loads(proc.stdout);save(OUT/'QUALIFICATION.json',qualification);assert qualification['status']=='QUALIFIED'
 # Preserve original server response from its structured log, without modifying log.
 log=Path('/Users/Pavlo_Fabuliak/.lmstudio/server-logs/2026-12/2026-12-10.1.log').read_text()
 marker='[2026-12-10 11:50:57][INFO][qwen/qwen3.6-35b-a3b] Generated prediction: '
 start=log.index(marker)+len(marker);response,end=json.JSONDecoder().raw_decode(log[start:])
 assert response['usage']==r['raw_response_usage']
 save(OUT/'ORIGINAL_RESPONSE_FROM_SERVER_LOG.json',response)
 save(OUT/'PREFLIGHT.json',{'status':'PASS','original_request_sha256':r['request_sha256'],'messages':16,'prompt_tokens':22188,'combined_totals':{'B4096':26284,'B8192':30380},'context_cap':32768,'thinking':'Implicit original configuration; exact request has no thinking override, loaded template ends <think>, same loaded local Qwen instance. No thinking settings changed.','isolation':receipts,'qualification':'QUALIFIED','generation_calls':0,'remaining_calls':2,'cache_limit':'Fresh stateless requests/processes; server slot KV reuse is not forcibly flushed; cached_tokens UNKNOWN unless reported.'})
 print('PREFLIGHT_PASS')

def apply_response(slot):
 code=f'''import json,os\nfrom pathlib import Path\nfrom aider.coders import Coder\nfrom aider.models import Model\nfrom aider.io import InputOutput\nresponse=json.loads(Path({str(slot/'response.json')!r}).read_text())\ncontent=response['choices'][0]['message'].get('content') or ''\nio=InputOutput(yes=True,pretty=False,fancy_input=False,input_history_file=None,chat_history_file=None)\ncoder=Coder.create(Model('openai/qwen/qwen3.6-35b-a3b'),'diff',io=io,fnames=['aider/commands.py'],auto_commits=False,dirty_commits=False,map_tokens=0,auto_lint=False,auto_test=False,suggest_shell_commands=False,detect_urls=False,auto_add_file_mentions=False,cache_prompts=False)\ncoder.partial_response_content=content\ntry:\n edits=coder.get_edits();parse_error=None\nexcept ValueError as e:\n edits=[];parse_error=str(e)\nedited=coder.apply_updates()\nreceipt={{'mechanism':'EditBlockCoder.get_edits / Coder.apply_updates','runtime_file':__import__('inspect').getfile(type(coder)),'parsed_edit_blocks':len(edits),'parse_error':parse_error,'complete_edit_block':bool(edits) and parse_error is None,'edited':sorted(edited),'malformed_responses':coder.num_malformed_responses,'reflection_suppressed':bool(getattr(coder,'reflected_message',None)),'generation_calls':0}}\nPath({str(slot/'processing_receipt.json')!r}).write_text(json.dumps(receipt,indent=2)+'\\n')\n'''
 wp,ep=profiles(slot,OUT/('B8192' if slot.name=='B4096' else 'B4096'))
 application_profile=slot/'edit_processing.sb';application_profile.write_text(wp.read_text())
 proc=run_isolated(slot,code,application_profile,90)
 (slot/'edit_processing_stdout.txt').write_text(proc.stdout);(slot/'edit_processing_stderr.txt').write_text(proc.stderr)
 assert proc.returncode==0,(proc.stdout,proc.stderr)
 before=digest((slot/'workspace/aider/commands.py').read_bytes())
 code=f'''import json\nfrom scripts.god_trials.evaluators_track_a_smoke import evaluate_workspace\nr=evaluate_workspace({str(slot/'workspace')!r})\nprint(json.dumps(r.to_dict()))\n'''
 t=time.monotonic();proc=run_isolated(slot,code,ep,30);elapsed=time.monotonic()-t
 (slot/'eval_stderr.txt').write_text(proc.stderr)
 assert proc.returncode==0,(proc.stdout,proc.stderr)
 outcome=json.loads(proc.stdout);assert digest((slot/'workspace/aider/commands.py').read_bytes())==before
 from scripts.god_trials.verification import compute_candidate_digest
 outcome.update(candidate_digest=compute_candidate_digest(slot/'workspace'),evaluation_wall_seconds=elapsed,evaluator_id='track-a-smoke-deterministic-eval-v1',evaluator_version='1.0.0',verification_kind='independent_check',isolated=True)
 patch=subprocess.check_output(['git','diff','--binary','HEAD'],cwd=slot/'workspace')
 (slot/'candidate.patch').write_bytes(patch)
 status=subprocess.check_output(['git','status','--porcelain','--untracked-files=all'],cwd=slot/'workspace',text=True)
 files=[line[3:] for line in status.splitlines()]
 outcome['changed_files']=files;outcome['scope_correct']=set(files)<= {'aider/commands.py'}
 outcome['accepted']=outcome['accepted'] and outcome['scope_correct']
 save(slot/'eval_receipt.json',outcome)
 return outcome

def run():
 for k in list(os.environ):
  if k.lower().endswith('_proxy'):del os.environ[k]
 assert json.loads((OUT/'PREFLIGHT.json').read_text())['status']=='PASS'
 assert '14 passed' in (OUT/'OFFLINE_TESTS.txt').read_text()
 assert json.loads((OUT/'EDIT_MECHANISM_PREFLIGHT.json').read_text())['existing_evaluator_under_seatbelt']=='ACCEPTED'
 from scripts.god_trials.http_capture import LocalHttpCaptureProxy,write_captured_requests_jsonl
 rows=[]
 for cap in [4096,8192]:
  slot=OUT/f'B{cap}'
  # Durable reservation before the first byte is sent; never remove this marker.
  with (slot/'GENERATION_RESERVED').open('x') as f:f.write('One authorized generation; never retry this arm.\n')
  with LocalHttpCaptureProxy('http://127.0.0.1:1234/v1',timeout_seconds=600,max_generation_calls=1) as proxy:
   wp,_=profiles(slot,OUT/('B8192' if cap==4096 else 'B4096'),proxy.port)
   code=f'''import json,time\nfrom pathlib import Path\nfrom urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler\nclass NoRedirect(HTTPRedirectHandler):\n def redirect_request(self,*args,**kwargs):return None\nraw=Path({str(slot/'request.json')!r}).read_bytes()\nrequest=Request({(proxy.base_url+'/chat/completions')!r},data=raw,headers={{'Content-Type':'application/json'}},method='POST')\nt=time.monotonic()\nwith build_opener(ProxyHandler({{}}),NoRedirect()).open(request,timeout=600) as response:\n data=response.read()\nPath({str(slot/'response.json')!r}).write_bytes(data)\nPath({str(slot/'request_timing.json')!r}).write_text(json.dumps({{'wall_seconds':time.monotonic()-t,'generation_calls':1}})+'\\n')\n'''
   generation_profile=slot/'generation.sb';generation_profile.write_text(wp.read_text())
   t=time.monotonic();proc=run_isolated(slot,code,generation_profile,610);wall=time.monotonic()-t
   (slot/'request_stdout.txt').write_text(proc.stdout);(slot/'request_stderr.txt').write_text(proc.stderr)
   captured=proxy.captured_requests
   write_captured_requests_jsonl(slot/'captured_http.jsonl',captured)
   save(slot/'CALL_LIMIT_RECEIPT.json',{'generation_calls_started':proxy.generation_calls_started,'generation_calls_blocked':proxy.generation_calls_blocked,'worker_returncode':proc.returncode,'process_wall_seconds':wall})
   assert proc.returncode==0,(proc.stdout,proc.stderr)
   assert proxy.generation_calls_started==1 and len(captured)==1
   request=json.loads((slot/'request.json').read_text());assert captured[0]['raw_request_payload']==request
  print(slot.name+' generation completed',flush=True)
  outcome=apply_response(slot)
  response=json.loads((slot/'response.json').read_text());choice=response['choices'][0];usage=response.get('usage',{})
  reasoning=usage.get('completion_tokens_details',{}).get('reasoning_tokens','UNKNOWN');completion=usage.get('completion_tokens','UNKNOWN')
  processing=json.loads((slot/'processing_receipt.json').read_text())
  row={'arm':slot.name,'max_tokens':cap,'request_sha256':captured[0]['request_sha256'],'finish_reason':choice.get('finish_reason','UNKNOWN'),'input_tokens':usage.get('prompt_tokens','UNKNOWN'),'completion_tokens':completion,'reasoning_tokens':reasoning,'non_reasoning_completion_tokens':completion-reasoning if isinstance(completion,int) and isinstance(reasoning,int) else 'UNKNOWN','cached_tokens':usage.get('prompt_tokens_details',{}).get('cached_tokens','UNKNOWN'),'generation_calls':1,'repairs':0,'wall_seconds':json.loads((slot/'request_timing.json').read_text())['wall_seconds'],'complete_edit_block':processing['complete_edit_block'],'patch_accepted':outcome['accepted'],'changed_files':outcome['changed_files'],'candidate_digest':outcome['candidate_digest']}
  rows.append(row);save(slot/'RESULT.json',row)
  (OUT/'DIAGNOSTIC_RESULTS.jsonl').write_text(''.join(json.dumps(r,sort_keys=True)+'\n' for r in rows))
  print(json.dumps(row),flush=True)
 verify_preservation()

def verify_preservation():
 before=json.loads((OUT/'PRESERVATION_BASELINE.json').read_text());assert all(digest(Path(p).read_bytes())==h for p,h in before.items())
 save(OUT/'PRESERVATION_VERIFICATION.json',{'unchanged':True,'checked_files':len(before)})

if __name__=='__main__':
 if sys.argv[1]=='preflight':preflight()
 elif sys.argv[1]=='run':run()
 elif sys.argv[1]=='verify':verify_preservation()
 else:raise SystemExit('Use preflight/run/verify')
