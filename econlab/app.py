"""EconLab: four local research interfaces backed by three linked libraries."""
from contextlib import asynccontextmanager
from pathlib import Path
import asyncio,json,os,webbrowser
from fastapi import FastAPI,Request,UploadFile,File,Form,HTTPException
from fastapi.responses import FileResponse,JSONResponse,Response
from fastapi.staticfiles import StaticFiles
import catalog,engine,runner,store
from provider_bridge import bridge

@asynccontextmanager
async def lifespan(app):
    catalog.init()
    import process_analysis
    process_analysis.init()
    if store.get_setting('process_framework',None) is None:store.set_setting('process_framework','on')
    engine.recover()
    yield
    bridge.close()
app=FastAPI(title='EconLab 经济学复现工作台',lifespan=lifespan)

LOCAL_HOSTS=('127.0.0.1','localhost','testserver','[::1]')
# Extra hostnames for a deployment behind an authenticating reverse proxy,
# e.g. ECONLAB_ALLOWED_HOSTS=203.0.113.5,econlab.example.org
ALLOWED_HOSTS=LOCAL_HOSTS+tuple(h.strip().lower() for h in os.environ.get('ECONLAB_ALLOWED_HOSTS','').split(',') if h.strip())

@app.middleware('http')
async def local_guard(request,call_next):
    host=request.headers.get('host','').split(':')[0].lower()
    if host not in ALLOWED_HOSTS:return JSONResponse({'detail':'Local access only'},403)
    if request.method not in ('GET','HEAD','OPTIONS'):
        origin=request.headers.get('origin')
        if origin and origin not in ('http://'+request.headers.get('host',''),'https://'+request.headers.get('host','')):return JSONResponse({'detail':'Cross-origin writes blocked'},403)
        if request.headers.get('x-econlab')!='1':return JSONResponse({'detail':'Missing local application header'},403)
    try:return await call_next(request)
    except ValueError as e:return JSONResponse({'detail':str(e)},409 if 'conflict' in str(e).lower() else 400)

@app.exception_handler(ValueError)
async def bad(request,error):return JSONResponse({'detail':str(error)},409 if 'conflict' in str(error).lower() else 400)

@app.exception_handler(RuntimeError)
async def unavailable(request,error):return JSONResponse({'detail':str(error)},503)

@app.get('/api/bootstrap')
def bootstrap():return {'version':store.VERSION,'data_path':str(store.DATA),'stats':catalog.stats(),'provider':'codex','ocr':False,'model':store.get_setting('model'),'light_model':store.get_setting('light_model'),'review_provider':store.get_setting('review_provider','codex'),'review_model':store.get_setting('review_model'),'reproduction_mode':store.get_setting('reproduction_mode','automatic'),**{k:store.get_setting(k,'on') for k in GATE_SETTINGS}}

@app.get('/api/papers/{pid}/profile')
def paper_profile(pid:str):
    import paper_workspace
    return paper_workspace.profile(pid)

@app.put('/api/papers/{pid}/profile')
def paper_profile_save(pid:str,body:dict):
    import paper_workspace
    if set(body)-{'document','revision'}:raise ValueError('Unknown profile option')
    return paper_workspace.save_profile(pid,body.get('document',{}),body.get('revision'))

@app.get('/api/papers/{pid}/activity')
def paper_activity(pid:str):
    import paper_workspace
    return paper_workspace.activity(pid)

@app.post('/api/papers/{pid}/process/run')
def paper_process(pid:str):
    import paper_workspace
    catalog.get('paper',pid)
    return engine.submit('reproduction',pid,paper_workspace.process_job)

@app.get('/api/connection')
def connection():return bridge.status()
@app.get('/api/models')
def models():return bridge.models()

@app.get('/api/scoring-standards')
def scoring_standards():
    import repair_policy
    return repair_policy.standards()

@app.put('/api/repair-policy')
def repair_policy_save(body:dict):
    import repair_policy
    return repair_policy.save(body)
@app.post('/api/connection/test')
def test_connection():return bridge.test_connection()
@app.post('/api/login')
def login():
    result=bridge.rpc('account/login/start',{'type':'chatgpt'})
    if result.get('authUrl'):webbrowser.open(result['authUrl'])
    return result
@app.get('/api/gemini')
def gemini(refresh:bool=False):
    """State of the official Antigravity CLI. EconLab never sees its credentials."""
    import gemini_cli,review_models
    status=gemini_cli.status(force=refresh);models=[]
    if status['connected']:
        try:models=gemini_cli.models()
        except gemini_cli.GeminiError as exc:status={**status,'error':str(exc)}
    return {**status,'models':models,'default_model':review_models.GEMINI_MODEL}

@app.post('/api/gemini/login')
def gemini_login():
    import gemini_cli
    gemini_cli.open_login();return {'ok':True}

@app.post('/api/gemini/test')
def gemini_test():
    import review_models
    return review_models.test_connection()

@app.get('/api/papers/{pid}/ai-budget')
def paper_ai_budget(pid:str):
    import ai_budget,derivation,import_reference_calculations as drafts,process_analysis
    catalog.get('paper',pid);record=derivation.get(pid);companion=process_analysis.get(pid,record)
    path=drafts.bundle_for(pid) if companion and companion['current'] else None
    return {**ai_budget.overview(pid),'drafts_available':len(drafts.fillable(record,companion,path)) if path else 0}

@app.post('/api/papers/{pid}/process-analysis/import-drafts')
def process_import_drafts(pid:str):
    import import_reference_calculations as drafts
    catalog.get('paper',pid);path=drafts.bundle_for(pid)
    if not path:raise ValueError('没有与这篇论文原件对应的讲解草稿')
    return drafts.import_bundle(pid,path,drafts_only=True)

# Process-oriented replication switches (docs/evaluation-p2.md): all on by default.
GATE_SETTINGS=('derivation_gate','derivation_prereview','process_framework','evaluation_gate','result_allow_new_model')
@app.post('/api/settings')
def settings(body:dict):
    mode=body.get('reproduction_mode')
    if mode is not None:
        if mode not in ('automatic','manual'):raise ValueError('Unknown reproduction mode')
    model=body.get('model')
    if model and model not in {m['model'] for m in bridge.models()}:raise ValueError('Unknown Codex model')
    light=body.get('light_model')
    if light and light not in {m['model'] for m in bridge.models()}:raise ValueError('Unknown Codex model')
    import review_models
    reviewer=review_models.configure(body)
    with store.db() as c:
        for key,value in reviewer.items():c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,store.encode(value)))
        for key,value in [('reproduction_mode',mode),('model',model),('light_model',light)]:
            if key in body:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,store.encode(value)))
        for key in GATE_SETTINGS:
            if key in body:
                if body[key] not in ('on','off'):raise ValueError('Unknown value for '+key)
                c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,store.encode(body[key])))
    return {'ok':True}

@app.get('/api/papers')
def papers(q:str=''):return catalog.listing('paper',q)
@app.post('/api/papers')
async def import_paper(file:UploadFile=File(...),analyze:bool=Form(True),complete:bool=Form(False)):
    data=await file.read(store.MAX_FILE+1);paper,duplicate=await asyncio.to_thread(catalog.import_paper,file.filename or '',data)
    job=engine.submit('analysis',paper['id'],engine.import_workflow,False,complete) if analyze and not duplicate else None
    return {'paper':paper,'duplicate':duplicate,'job':job}
@app.delete('/api/papers/{pid}')
def delete_paper(pid:str):return engine.delete_paper(pid)
@app.post('/api/papers/{pid}/assets')
async def asset_upload(pid:str,file:UploadFile|None=File(None),files:list[UploadFile]|None=File(None),role:str=Form('other')):
    if role=='original':raise ValueError('Original PDF is immutable; import a separate version')
    incoming=([file] if file else [])+(files or [])
    if not 1<=len(incoming)<=20:raise ValueError('Upload 1–20 attachments in one batch')
    payloads=[]
    for item in incoming:
        content=await item.read(store.MAX_FILE+1)
        if len(content)>store.MAX_FILE:raise ValueError('Single file exceeds 50 MB')
        payloads.append((item.filename or '',content))
    if role=='appendix' and any(Path(name).suffix.lower()!='.pdf' for name,_ in payloads):
        raise ValueError('附录需要 PDF；MAT、CSV 等请选择输入数据')
    assets=[catalog.add_asset(pid,name,content,role) for name,content in payloads]
    return {'asset':assets[0],'assets':assets,'job':None}

@app.get('/api/research-projects')
def research_projects_list():
    import research_projects
    return research_projects.listing()

@app.get('/api/research-projects/candidates')
def research_project_candidates():
    import research_projects
    return research_projects.candidates()

@app.post('/api/research-projects')
def research_project_create(body:dict):
    import research_projects
    return research_projects.create(body.get('paper_id',''),body.get('model_key',''),body.get('question',''),body.get('name',''),body.get('model_revision'))

@app.get('/api/research-projects/{project_id}')
def research_project_get(project_id:str):
    import research_projects
    return research_projects.get(project_id)

@app.put('/api/research-projects/{project_id}')
def research_project_save(project_id:str,body:dict):
    import research_projects
    return research_projects.save(project_id,body.get('document',{}),body.get('revision'))

@app.get('/api/research-projects/{project_id}/export')
def research_project_export(project_id:str):
    import research_projects
    return JSONResponse(research_projects.get(project_id),headers={'Content-Disposition':'attachment; filename="EconLab-project-'+project_id+'.json"'})
@app.get('/api/assets/{aid}/file')
def asset_file(aid:str):
    a=catalog.asset(aid);path=catalog.asset_path(aid)
    return FileResponse(path,filename=a['name'],content_disposition_type='inline' if path.suffix=='.pdf' else 'attachment')
@app.get('/api/papers/{pid}/pages/{number}')
def page(pid:str,number:int):return catalog.page(pid,number)
@app.get('/api/papers/{pid}/messages')
def messages(pid:str):
    catalog.get('paper',pid);s=catalog.session('paper',pid)
    with store.db() as c:
        rows=c.execute("SELECT * FROM messages WHERE session_id=? AND (kind='display' OR (kind='chat' AND role='user')) ORDER BY rowid DESC LIMIT 100",(s['id'],)).fetchall()
        total=c.execute('SELECT count(*) FROM messages WHERE session_id=?',(s['id'],)).fetchone()[0]
    recent=[catalog._decode(r) for r in reversed(rows)]
    for m in recent:
        if m['role']=='user':m['text']=m['text'].split('\n当前三个库')[0]
    execution=catalog.session('paper_agent',pid)
    return {'session':s,'messages':recent,'total_count':total,'agent_session':execution}
@app.get('/api/papers/{pid}/transcript')
def transcript(pid:str):
    catalog.get('paper',pid);s=catalog.session('paper',pid)
    execution=catalog.session('paper_agent',pid)
    return JSONResponse({'session':s,'messages':catalog.messages(s['id']),'agent_session':execution,'agent_messages':catalog.messages(execution['id'])},headers={'Content-Disposition':'attachment; filename="EconLab-conversation-'+pid+'.json"'})
@app.post('/api/papers/{pid}/analyze')
def analyze(pid:str,body:dict|None=None):return engine.submit('analysis',pid,engine.import_workflow,bool((body or {}).get('resume',False)),bool((body or {}).get('complete',False)))

@app.get('/api/papers/{pid}/reproduction')
def reproduction_state(pid:str):
    import materials
    catalog.get('paper',pid);return materials.state(pid)

@app.get('/api/papers/{pid}/report')
def paper_report(pid:str):
    import reproduction_report
    return reproduction_report.collect(pid)

@app.put('/api/papers/{pid}/report')
def save_paper_report(pid:str,body:dict):
    import reproduction_report
    return reproduction_report.save(pid,body['document'],body['revision'],body['basis'],body.get('actor',''),body.get('reason',''))

@app.post('/api/papers/{pid}/report/generate')
def generate_paper_report(pid:str,body:dict):
    import reproduction_report
    catalog.get('paper',pid)
    return engine.submit('reproduction_report',pid,reproduction_report.generate,body['revision'],body['basis'])

@app.post('/api/papers/{pid}/report/review')
def review_paper_report(pid:str,body:dict):
    import reproduction_report
    return reproduction_report.review(pid,body['revision'],body['basis'],body['status'],body.get('reviewer',''),body.get('opinion',''))

@app.get('/api/papers/{pid}/report/results')
def paper_report_results(pid:str,experiment_id:str,field:str,offset:int=0,limit:int=100):
    import reproduction_report
    return reproduction_report.result_rows(pid,experiment_id,field,offset,limit)

@app.get('/api/papers/{pid}/report/results.csv')
def paper_report_csv(pid:str,experiment_id:str,field:str):
    import reproduction_report
    return Response(reproduction_report.result_csv(pid,experiment_id,field),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="EconLab-comparison.csv"'})

@app.get('/api/papers/{pid}/report/export')
def paper_report_export(pid:str):
    import reproduction_report
    return JSONResponse(reproduction_report.export_document(pid),headers={'Content-Disposition':'attachment; filename="EconLab-reproduction-'+pid+'.json"'})

@app.get('/api/papers/{pid}/report/runs/{rid}/package')
def paper_report_package(pid:str,rid:str):
    import reproduction_report
    return Response(reproduction_report.replay_package(pid,rid),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="EconLab-run-'+rid+'.zip"'})

@app.post('/api/papers/{pid}/reproduction')
def complete_materials(pid:str,body:dict|None=None):
    import reproduction
    body=body or {}
    if set(body)-{'urls','refresh_search','retry_failed','repair','phase','tool_id','experiment_request'}:raise ValueError('Unknown material workflow option')
    if not isinstance(body.get('experiment_request',''),str) or len(body.get('experiment_request',''))>4000:raise ValueError('实验与输出目标最多4000字')
    urls=body.get('urls',[])
    if not isinstance(urls,list) or any(not isinstance(u,str) for u in urls) or len(urls)>10:raise ValueError('请提供至多10个网址')
    for key in ('refresh_search','retry_failed','repair'):
        if key in body and type(body[key]) is not bool:raise ValueError('Invalid workflow option')
    if body.get('phase','prepare') not in ('prepare','verify'):raise ValueError('Unknown workflow phase')
    return engine.submit('reproduction',pid,__import__('paper_workspace').process_job,body)
@app.post('/api/papers/{pid}/stop')
def stop_paper(pid:str):return engine.stop_paper(pid)

@app.get('/api/papers/{pid}/experiments')
def experiment_inventory(pid:str):
    import experiments,workflow
    catalog.get('paper',pid)
    return {'inventory':experiments.public_summary(pid),'controller':workflow.state(pid),'memory':experiments.memory(pid)}

@app.put('/api/papers/{pid}/experiments')
def edit_experiments(pid:str,body:dict):
    import experiments
    experiments.save(pid,body['document'],body['revision'],body.get('actor',''),body.get('reason',''))
    return experiment_inventory(pid)

@app.post('/api/papers/{pid}/experiments/review')
def review_experiments(pid:str,body:dict):
    import experiments
    return experiments.review(pid,body['revision'],body.get('reviewer',''),body.get('opinion',''))
@app.post('/api/papers/{pid}/experiments/exclusions/review')
def review_exclusions(pid:str,body:dict):
    import experiments
    return experiments.review_exclusions(pid,body['revision'],body.get('reviewer',''),body.get('opinion',''))

@app.get('/api/papers/{pid}/derivation')
def derivation_chain(pid:str):
    import derivation,derivation_agent,process_analysis
    from derivation_structure import missing_dependencies
    catalog.get('paper',pid)
    record=derivation.get(pid)
    return {'record':record,'summary':derivation_agent.summary(pid),'lemmas':derivation.lemma_list(),'prereview':derivation_agent.prereview_get(pid),
            'missing_dependencies':missing_dependencies(record['document']) if record else [],'analysis':process_analysis.get(pid,record)}

@app.post('/api/papers/{pid}/process-analysis/run')
def process_analysis_run(pid:str):
    import process_agent
    catalog.get('paper',pid)
    return engine.submit('process_analysis',pid,process_agent.run_job)

@app.get('/api/papers/{pid}/derivation/export.md')
def derivation_export(pid:str):
    import derivation
    record=derivation.get(pid)
    if not record:raise ValueError('尚未建立推导链')
    import process_analysis
    text=derivation.render_markdown(record)
    return Response(text,media_type='text/markdown; charset=utf-8',headers={'Content-Disposition':'attachment; filename="EconLab-derivation-'+pid+'.md"'})

@app.post('/api/papers/{pid}/derivation/steps/{sid}/review')
def derivation_review(pid:str,sid:str,body:dict):
    import derivation
    derivation.review_step(pid,sid,body['revision'],body.get('reviewer',''),body.get('decision',''),body.get('opinion',''))
    return derivation_chain(pid)

@app.post('/api/papers/{pid}/derivation/scope')
def derivation_scope(pid:str,body:dict):
    import derivation_agent
    catalog.get('paper',pid)
    return derivation_agent.set_scope(pid,body.get('sections'),body.get('notes',''))

@app.post('/api/papers/{pid}/derivation/run')
def derivation_run(pid:str,body:dict|None=None):
    import derivation_agent
    body=body or {}
    if set(body)-{'restart'} or ('restart' in body and type(body['restart']) is not bool):raise ValueError('Unknown derivation option')
    return engine.submit('derivation',pid,derivation_agent.run_job,body)

@app.post('/api/papers/{pid}/derivation/repair-global')
def derivation_repair_global(pid:str):
    import derivation_agent
    catalog.get('paper',pid)
    return engine.submit('derivation_global',pid,derivation_agent.global_repair_job)

@app.get('/api/lemmas')
def lemma_library():
    import derivation
    return derivation.lemma_list()

@app.post('/api/lemmas/{lid}/approve')
def lemma_approve(lid:str,body:dict):
    import derivation
    return derivation.lemma_approve(lid,body['revision'],body.get('reviewer',''),body.get('opinion',''))

## Evaluation (P2): basis, host evidence, independent review, scores. docs/evaluation-p2.md
def _evaluation_options(body,allowed):
    body=body or {}
    if set(body)-set(allowed):raise ValueError('Unknown evaluation option')
    return body

@app.get('/api/papers/{pid}/evaluation')
def evaluation_overview(pid:str):
    import evaluation_agent
    catalog.get('paper',pid)
    return evaluation_agent.overview(pid)

@app.post('/api/papers/{pid}/evaluation/basis')
def evaluation_basis_save(pid:str,body:dict):
    import evaluation
    catalog.get('paper',pid);body=_evaluation_options(body,{'document','revision','reason'})
    return evaluation.basis_save(pid,body.get('document'),body.get('revision'),'研究员',body.get('reason') or '研究员修改评价依据')

@app.post('/api/papers/{pid}/evaluation/basis/confirm')
def evaluation_basis_confirm(pid:str,body:dict):
    import evaluation
    catalog.get('paper',pid);body=_evaluation_options(body,{'revision','reviewer','opinion'})
    evaluation.basis_confirm(pid,body.get('revision'),body.get('reviewer',''),body.get('opinion',''))
    return evaluation_overview(pid)

@app.post('/api/papers/{pid}/evaluation/basis/propose')
def evaluation_basis_propose(pid:str,body:dict|None=None):
    import evaluation_agent
    return engine.submit('evaluation_basis',pid,evaluation_agent.propose_basis,_evaluation_options(body,set()))

@app.post('/api/papers/{pid}/evaluation/evidence')
def evaluation_evidence(pid:str,body:dict|None=None):
    import evaluation_agent
    return engine.submit('evaluation_evidence',pid,evaluation_agent.evidence_job,_evaluation_options(body,set()))

@app.post('/api/papers/{pid}/evaluation/submissions/internal')
def evaluation_snapshot(pid:str,body:dict|None=None):
    import evaluation_agent
    catalog.get('paper',pid);body=_evaluation_options(body,{'label'})
    sub=evaluation_agent.snapshot_internal(pid,str(body.get('label') or 'EconLab 复现成果')[:120])
    return {k:sub[k] for k in ('id','kind','label','created')}|{'item_count':len(sub['items'])}

@app.post('/api/papers/{pid}/evaluation/submissions/docx')
async def evaluation_docx(pid:str,file:UploadFile=File(...)):
    import evaluation_agent
    catalog.get('paper',pid)
    content=await file.read(store.MAX_FILE+1)
    if len(content)>store.MAX_FILE:raise ValueError('Single file exceeds 50 MB')
    if not (file.filename or '').lower().endswith('.docx'):raise ValueError('请上传 .docx 格式的复现报告')
    sub=await asyncio.to_thread(evaluation_agent.import_docx,pid,file.filename,content)
    return {k:sub[k] for k in ('id','kind','label','created','meta')}|{'item_count':len(sub['items'])}

@app.post('/api/papers/{pid}/evaluation/submissions/{sid}/reference')
def evaluation_reference(pid:str,sid:str,body:dict):
    import evaluation
    sub=evaluation.submission_get(sid)
    if not sub or sub['paper_id']!=pid:raise ValueError('提交材料不属于本论文')
    body=_evaluation_options(body,{'scorer','dimensions','note'})
    return evaluation.reference_save(sid,body.get('scorer',''),body.get('dimensions') or {},body.get('note',''))

@app.post('/api/papers/{pid}/evaluation/review')
def evaluation_review(pid:str,body:dict):
    import evaluation_agent
    body=_evaluation_options(body,{'submission_id','basis'})
    if body.get('basis') not in (None,'paper','single'):raise ValueError('评价依据须为 paper 或 single')
    return engine.submit('evaluation_review',pid,evaluation_agent.run_review,body)

@app.get('/api/papers/{pid}/evaluation/reviews/{rid}')
def evaluation_review_detail(pid:str,rid:str):
    import evaluation_agent
    return evaluation_agent.review_detail(pid,rid)

@app.post('/api/papers/{pid}/evaluation/reviews/{rid}/adjudicate')
def evaluation_adjudicate(pid:str,rid:str,body:dict):
    import evaluation,evaluation_agent
    evaluation_agent.review_detail(pid,rid)
    body=_evaluation_options(body,{'checkpoint_id','scope','tier','reviewer','opinion','severity'})
    evaluation.adjudicate(rid,body.get('checkpoint_id'),body.get('scope'),body.get('tier'),body.get('reviewer',''),body.get('opinion',''),severity=body.get('severity') or None)
    return evaluation_agent.review_detail(pid,rid)

@app.post('/api/papers/{pid}/evaluation/reviews/{rid}/conclusions/adjudicate')
def evaluation_adjudicate_conclusion(pid:str,rid:str,body:dict):
    import evaluation,evaluation_agent
    evaluation_agent.review_detail(pid,rid)
    body=_evaluation_options(body,{'conclusion_id','direction','ranking','magnitude','reviewer','opinion'})
    evaluation.adjudicate_conclusion(rid,body.get('conclusion_id'),body.get('direction'),body.get('ranking'),body.get('magnitude'),body.get('reviewer',''),body.get('opinion',''))
    return evaluation_agent.review_detail(pid,rid)

@app.post('/api/papers/{pid}/evaluation/reviews/{rid}/scope/adjudicate')
def evaluation_adjudicate_scope(pid:str,rid:str,body:dict):
    import evaluation,evaluation_agent
    evaluation_agent.review_detail(pid,rid)
    body=_evaluation_options(body,{'scope','status','reviewer','opinion'})
    evaluation.adjudicate_scope(rid,body.get('scope'),body.get('status'),body.get('reviewer',''),body.get('opinion',''))
    return evaluation_agent.review_detail(pid,rid)

@app.post('/api/papers/{pid}/evaluation/reviews/{rid}/signoff')
def evaluation_signoff(pid:str,rid:str,body:dict):
    import evaluation_agent
    body=_evaluation_options(body,{'decision','reviewer','opinion'})
    return evaluation_agent.signoff(pid,rid,body.get('decision'),body.get('reviewer',''),body.get('opinion',''))

@app.get('/api/papers/{pid}/todo')
def researcher_todo(pid:str):
    import evaluation_agent
    catalog.get('paper',pid)
    return evaluation_agent.todo(pid)

@app.get('/api/papers/{pid}/evaluation/reviews/{rid}/report.md')
def evaluation_report(pid:str,rid:str):
    import evaluation,evaluation_agent
    detail=evaluation_agent.review_detail(pid,rid)
    return Response(evaluation.render_markdown(rid,gates=detail['gates'],companion=detail['companion']),media_type='text/markdown; charset=utf-8',headers={'Content-Disposition':'attachment; filename="EconLab-evaluation-'+rid+'.md"'})

@app.post('/api/papers/{pid}/evaluation/reviews/{rid}/repair')
def evaluation_repair(pid:str,rid:str):
    import evaluation_agent
    if evaluation_agent.review_detail(pid,rid)['track']=='result':raise ValueError('结果导向审稿请在“结果复现”页返修')
    return engine.submit('derivation',pid,evaluation_agent.repair_from_review,{'review_id':rid})

## Result-oriented replication (P4): another model for the same questions. docs/result-p4.md
def _study(pid,sid):
    import result_agent
    return result_agent._study(pid,sid)

@app.get('/api/papers/{pid}/results')
def results_overview(pid:str):
    import result_agent
    catalog.get('paper',pid)
    return result_agent.overview(pid)

@app.post('/api/papers/{pid}/results')
def results_create(pid:str,body:dict):
    import result_study
    catalog.get('paper',pid);body=_evaluation_options(body,{'title'})
    title=str(body.get('title') or '').strip()[:120]
    if not title:raise ValueError('请填写研究名称')
    return result_study.create(pid,title,'研究员')

@app.get('/api/papers/{pid}/results/{sid}')
def results_detail(pid:str,sid:str):
    import result_agent
    return result_agent.detail(pid,sid)

@app.delete('/api/papers/{pid}/results/{sid}')
def results_delete(pid:str,sid:str):
    import result_study
    _study(pid,sid);result_study.delete(sid);return {'ok':True}

@app.post('/api/papers/{pid}/results/{sid}/document')
def results_save(pid:str,sid:str,body:dict):
    import result_study
    _study(pid,sid);body=_evaluation_options(body,{'document','revision','reason'})
    return result_study.save(sid,body.get('document'),body.get('revision'),'研究员',body.get('reason') or '研究员修改结果导向研究方案')

@app.post('/api/papers/{pid}/results/{sid}/confirm')
def results_confirm(pid:str,sid:str,body:dict):
    import result_study
    _study(pid,sid);body=_evaluation_options(body,{'revision','reviewer','opinion'})
    if not str(body.get('reviewer') or '').strip():raise ValueError('请填写确认人')
    return result_study.confirm(sid,body.get('revision'),body.get('reviewer','').strip(),body.get('opinion',''))

@app.post('/api/papers/{pid}/results/{sid}/run')
def results_run(pid:str,sid:str,body:dict|None=None):
    import result_agent
    _study(pid,sid);body=_evaluation_options(body,{'instructions','method_id','origin','repropose'})
    return engine.submit('result_study',pid,result_agent.run_job,sid,body)

@app.post('/api/papers/{pid}/results/{sid}/evidence')
def results_evidence(pid:str,sid:str):
    import result_agent
    _study(pid,sid)
    return engine.submit('result_study',pid,result_agent.evidence_job,sid)

@app.post('/api/papers/{pid}/results/{sid}/reviews/{rid}/repair')
def results_repair(pid:str,sid:str,rid:str):
    import result_agent
    _study(pid,sid)
    return engine.submit('result_study',pid,result_agent.repair_job,sid,rid)

@app.get('/api/papers/{pid}/experiments/history')
def experiment_history(pid:str):
    catalog.get('paper',pid)
    import automation
    with store.db() as c:
        return {'revisions':[dict(r)|{'document':store.decode(r['document'])} for r in c.execute('SELECT * FROM experiment_plan_history WHERE paper_id=? ORDER BY revision DESC',(pid,))],
                'approvals':[dict(r) for r in c.execute('SELECT * FROM experiment_approvals WHERE paper_id=? ORDER BY created DESC',(pid,))],
                'exclusion_approvals':[dict(r)|{'excluded':store.decode(r['excluded'])} for r in c.execute('SELECT * FROM exclusion_approvals WHERE paper_id=? ORDER BY created DESC',(pid,))],
                'qualitative_checks':[dict(r) for r in c.execute('SELECT * FROM qualitative_checks WHERE paper_id=? ORDER BY created DESC',(pid,))],
                'automatic_checks':automation.history(pid)}

@app.post('/api/papers/{pid}/experiments/qualitative')
def qualitative_check(pid:str,body:dict):
    import experiments
    return experiments.check_qualitative(pid,body['experiment_id'],body['revision'],body.get('reviewer',''),body.get('opinion',''))

@app.get('/api/papers/{pid}/agent')
def agent_task(pid:str):
    import execution_agent
    catalog.get('paper',pid);return execution_agent.latest(pid)
@app.post('/api/papers/{pid}/chat')
def chat(pid:str,body:dict):
    text=body.get('text','').strip()
    if not text or len(text)>20000:raise ValueError('请输入 1—20000 字的追问')
    return engine.submit('chat',pid,engine.chat,text,bool(body.get('auto_apply',True)))

@app.get('/api/methods')
def methods(q:str=''):return catalog.listing('method',q)
@app.get('/api/tools')
def tools(q:str=''):return catalog.listing('tool',q)
@app.post('/api/papers/{pid}/methods')
def create_method(pid:str,body:dict):
    spec=body.get('spec',{})
    spec['evidence']=catalog.check_evidence(pid,spec.get('evidence',[]),bool(body.get('visual_review',False)))
    record=catalog.create_method(pid,body.get('name',''),spec,'manual:'+body.get('actor','researcher'))
    if not catalog.get('method',record['id'])['tools']:catalog.create_tool(pid,record['id'],record['name']+' · 工具候选',{},actor='manual')
    return catalog.get('method',record['id'])
@app.post('/api/methods/{mid}/tools')
def create_tool(mid:str,body:dict):
    return catalog.create_tool(body.get('paper_id',''),mid,body.get('name',''),body.get('spec',{}),body.get('code',''),body.get('language','python'),'manual:'+body.get('actor','researcher'))
@app.post('/api/tools/{tid}/validate')
def validate(tid:str,body:dict):
    tool=catalog.get('tool',tid)
    return engine.submit('validation',tool['sources'][0]['id'],engine.validate_tool,tid,body.get('inputs',{}))

@app.get('/api/tools/{tid}/environment')
def environment_status(tid:str):
    import environments
    return environments.status(catalog.get('tool',tid))

@app.post('/api/tools/{tid}/environment')
def environment_prepare(tid:str):
    import environments
    tool=catalog.get('tool',tid)
    return engine.submit('environment',tool['sources'][0]['id'],lambda jid,pid:environments.prepare(tid,lambda:engine.gate(jid,pid)))
@app.post('/api/tools/{tid}/run')
def run(tid:str,body:dict):
    tool=catalog.get('tool',tid)
    return engine.submit('calculation',tool['sources'][0]['id'],lambda jid,pid:runner.execute(tid,body.get('inputs',{}),False,pid))

@app.get('/api/records/{kind}/{identifier}')
def record(kind:str,identifier:str):
    result=catalog.get(kind,identifier)
    import experiments,workflow
    if kind=='paper':
        result['reproduction_mode']=store.get_setting('reproduction_mode','automatic')
        result['experiment_inventory']=experiments.public_summary(identifier)
        import derivation_agent
        result['derivation']=derivation_agent.summary(identifier)
        result['controller']=workflow.state(identifier)
        for asset in result['assets']:asset.pop('text',None)
        for url in result.get('reproduction',{}).get('urls',[]):url.get('result',{}).pop('text',None)
    elif kind=='method':result['paper_experiments']=[{'paper_id':p['id'],'title':p['title'],'inventory':experiments.public_summary(p['id'])} for p in result['sources']]
    elif kind=='tool':
        try:
            eligibility=experiments.require_eligible(result)
            result['execution_eligible']=True;result['paper_coverage']=eligibility['counts']
        except ValueError as exc:result['execution_eligible']=False;result['eligibility_gap']=str(exc)
    if kind in ('method','tool'):
        import automation
        try:result['automatic_check_current']=automation.checked(kind,identifier,automation.binding(kind,result))
        except (ValueError,OSError):result['automatic_check_current']=False
    return result
@app.put('/api/records/{kind}/{identifier}')
def edit(kind:str,identifier:str,body:dict):
    result=catalog.update(kind,identifier,body['patch'],body['revision'],body.get('actor',''),body.get('reason',''),bool(body.get('visual_review',False)))
    record_decision(kind,result,{'kind':'manual_edit','actor':body.get('actor',''),'reason':body.get('reason',''),'revision':result['revision']})
    return result
@app.post('/api/records/{kind}/{identifier}/review')
def review(kind:str,identifier:str,body:dict):
    result=catalog.review(kind,identifier,body['status'],body.get('reviewer',''),body.get('opinion',''),body['revision'])
    record_decision(kind,result,{'kind':'human_review','reviewer':body.get('reviewer',''),'opinion':body.get('opinion',''),'status':body['status'],'revision':result['revision']})
    return result

def record_decision(kind,result,event):
    import experiments
    pids=[result['id']] if kind=='paper' else [p['id'] for p in result['sources']]
    for pid in pids:experiments.remember(pid,event={**event,'entity_type':kind,'entity_id':result['id']})
@app.post('/api/records/{kind}/{identifier}/restore')
def restore(kind:str,identifier:str,body:dict):return catalog.restore(kind,identifier,body['restore_revision'],body['revision'],body.get('actor',''))
@app.get('/api/jobs')
def jobs(paper_id:str|None=None):return catalog.jobs(paper_id)
@app.get('/api/jobs/{jid}')
def job(jid:str):return catalog.job_get(jid)
@app.get('/api/runs/{rid}')
def run_get(rid:str):
    with store.db() as c:return catalog._decode(catalog._row(c,'runs',rid))
@app.get('/api/runs/{rid}/report')
def report(rid:str):
    run_get(rid);return FileResponse(store.file_path('runs/'+rid+'/report.json'),filename='EconLab-'+rid+'.json')
@app.post('/api/solve')
def solve(body:dict):
    question=body.get('question','').strip()
    if not question or len(question)>20000:raise ValueError('请输入研究问题')
    return engine.submit('solve',None,engine.solve_plan,question,body.get('conditions',{}))
@app.get('/api/solve/{sid}')
def solve_get(sid:str):
    with store.db() as c:return catalog._decode(catalog._row(c,'solve_tasks',sid))
@app.get('/api/solve/{sid}/report')
def solve_report(sid:str):
    task=solve_get(sid)
    return JSONResponse(task,headers={'Content-Disposition':'attachment; filename="EconLab-solve-'+sid+'.json"'})
@app.post('/api/solve/{sid}/execute')
def solve_execute(sid:str,body:dict):return engine.submit('solve_execute',None,engine.solve_execute,sid,body.get('inputs',{}),body.get('confirmed',False))

app.mount('/static',StaticFiles(directory=store.ROOT/'static'),name='static')
@app.get('/')
def index():return FileResponse(store.ROOT/'static'/'index.html')
