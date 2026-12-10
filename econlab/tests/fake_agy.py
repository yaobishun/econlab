"""Stand-in for the official agy CLI. Behaviour is chosen by FAKE_AGY; the call is logged to FAKE_AGY_LOG."""
import json,os,sys,time
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8');sys.stdin.reconfigure(encoding='utf-8')
mode=os.environ.get('FAKE_AGY','ok');a=sys.argv[1:]
def out(o):print(json.dumps(o,ensure_ascii=False),flush=True)
if a[:1]==['--version']:print('1.5.27');sys.exit()
if a[:1]==['models']:
    print('Fetching available models...\ngemini-4-neon-high\tGemini 4 Neon (High)\ngemini-pro-orchestrator\tOrchestrator (Carbon)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\ngemini-4-carbon-high\tGemini 4 Carbon (High)');sys.exit()
if a[:1]==['usage']:
    if mode=='login':print('Error: authentication required. Please sign in.',file=sys.stderr);sys.exit(1)
    out({'status':'SUCCESS','command':{'name':'usage','data':{'groups':[
        {'name':'Gemini Models','buckets':[{'id':'gemini-weekly','name':'Weekly Limit Remaining','window':'weekly','remaining_fraction':0.6926,'reset_time':'2026-12-13T02:06:41Z'},
                                           {'id':'gemini-5h','name':'Five Hour Limit Remaining','window':'5h','remaining_fraction':0.86}]},
        {'name':'Claude and GPT models','buckets':[{'id':'x','name':'W','window':'weekly','remaining_fraction':1}]}]}}});sys.exit()
line=sys.stdin.readline();rest=sys.stdin.read();msg=json.loads(line)
log=os.environ.get('FAKE_AGY_LOG')
if log:Path(log).write_text(json.dumps({'argv':a,'cwd':os.getcwd(),'pid':os.getpid(),'prompt':msg['message']['content'],'event':msg['event'],'rest':rest,'files':sorted(p.name for p in Path('.').iterdir()),
    'secret_env':[k for k in os.environ if any(t in k.upper() for t in ('API_KEY','TOKEN','SECRET','PASSWORD'))]},ensure_ascii=False),encoding='utf-8')
def step(**k):out({'event':'step_update','step_update':k})
def result(**k):out({'event':'result','result':{'conversation_id':'c1','status':'SUCCESS','response':'','usage':{'total_tokens':9},**k}})
out({'event':'init','init':{'cwd':os.getcwd(),'tools':['read_file']}})
if mode=='answer':result(structured_output=json.loads(Path(os.environ['FAKE_AGY_ANSWER']).read_text(encoding='utf-8')));sys.exit()
if mode=='sleep':
    import subprocess
    child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
    Path(os.environ['FAKE_AGY_LOG']+'.child').write_text(str(child.pid));time.sleep(60)
if mode=='quota':result(status='ERROR',error='RESOURCE_EXHAUSTED: weekly limit reached');sys.exit(1)
if mode=='login':print('authentication required',file=sys.stderr);sys.exit(1)
if mode=='crash':print('boom '*2000,file=sys.stderr);sys.exit(3)
if mode=='nostruct':result(response='hello');sys.exit()
if mode=='garbage':print('not json');result(structured_output={'x':1});sys.exit()
def tool(name,parameters,**info):step(step_type='tool',state='DONE',tool_name=name,tool_info={'name':name,'parameters':parameters,**info})
if mode=='inside':
    tool('read_file',{'file_path':str(Path('page-3.png').resolve())});tool('read_file',json.dumps({'path':'page-3.png'}))
if mode=='outside':tool('read_file',{'file_path':os.environ['FAKE_AGY_LOG']});time.sleep(30)
if mode=='outside_failed':tool('read_file',{'file_path':'C:/secret.txt'},error={'type':'x','message':'Permission denied'})
if mode=='web':tool('search_web',{'query':'x'});time.sleep(30)
step(step_type='agent_response',state='ACTIVE',text_delta='第一');step(step_type='agent_response',state='DONE',text_delta='第二');step(step_type='finish',state='DONE')
result(structured_output={'text':'复算 $\\alpha$','n':1})
