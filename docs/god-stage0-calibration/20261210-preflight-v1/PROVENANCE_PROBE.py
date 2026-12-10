import datetime,json,subprocess,urllib.request
from pathlib import Path
out=Path('/Users/Pavlo_Fabuliak/Documents/Personal/aider/trial-results/god-stage0-calibration-20261210-preflight-v1')
observed={'observed_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'live_inference_calls_executed':0}
for name,url in [('LMSTUDIO_MODELS','http://127.0.0.1:1234/api/v1/models'),('OPENAI_MODEL_IDS','http://127.0.0.1:1234/v1/models')]:
 try:
  with urllib.request.urlopen(url,timeout=5) as r: data=json.load(r)
  (out/(name+'.json')).write_text(json.dumps(data,indent=2)+'\n'); observed[name]={'ok':True,'url':url}
 except Exception as e: observed[name]={'ok':False,'error':str(e)}
for name,cmd in [('LMS_PS',['/Users/Pavlo_Fabuliak/.lmstudio/bin/lms','ps','--json']),('LMS_RUNTIME',['/Users/Pavlo_Fabuliak/.lmstudio/bin/lms','runtime','ls','--json']),('PYTHON_VERSION',['/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/python','--version'])]:
 r=subprocess.run(cmd,capture_output=True,text=True,timeout=15)
 (out/(name+'.txt')).write_text(r.stdout+r.stderr); observed[name]={'returncode':r.returncode,'command':cmd}
(out/'RUNTIME_PROBE.json').write_text(json.dumps(observed,indent=2)+'\n')
print(json.dumps(observed,indent=2))
