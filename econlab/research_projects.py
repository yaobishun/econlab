"""Durable project drafts with immutable baseline snapshots, never implied executions."""
from __future__ import annotations

import catalog
import store

FIELDS=('name','question','assumptions','equations','parameters','policy','data_needs','notes')


def init():
    with store.db() as connection:
        connection.executescript('''
        CREATE TABLE IF NOT EXISTS research_projects(
          id TEXT PRIMARY KEY, baseline TEXT NOT NULL, document TEXT NOT NULL,
          revision INTEGER NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS research_project_history(
          project_id TEXT NOT NULL REFERENCES research_projects(id) ON DELETE CASCADE,
          revision INTEGER NOT NULL, document TEXT NOT NULL, created TEXT NOT NULL,
          PRIMARY KEY(project_id,revision));
        ''')


def candidates():
    import derivation
    import paper_workspace
    import result_study
    import result_agent
    out=[]
    for paper in catalog.listing('paper'):
        pid=paper['id']
        profile=paper_workspace.profile(pid)
        chain=derivation.get(pid)
        models=[]
        if chain:
            import process_analysis
            companion=process_analysis.get(pid,chain)
            if companion and companion['current']:
                models.extend({'key':'process:'+m['id'],'title':m['title']+' · 推导第 '+str(chain['revision'])+' 版',
                               'revision':chain['revision'],'checked':bool(chain['gate']['passed'])}
                              for m in companion['document']['models'] if m['kind']!='reference')
            else:
                models.append({'key':'process','title':'原文模型 · 推导第 '+str(chain['revision'])+' 版',
                               'revision':chain['revision'],'checked':bool(chain['gate']['passed'])})
        for study in result_study.list(pid):
            record=result_study.derivation_get(study['id'])
            if record:
                models.append({'key':'result:'+study['id'],'title':study['title']+' · 推导第 '+str(record['revision'])+' 版',
                               'revision':record['revision'],'checked':bool(record['gate']['passed'])})
        out.append({'paper':{'id':pid,'title':paper['title'],'authors':paper['authors'],'year':paper['year']},
                    'profile':profile,'models':models,'scorecard':result_agent.scorecard(pid)})
    return out


def _snapshot(paper_id,model_key,model_revision):
    import derivation
    import result_study
    import result_agent
    import paper_workspace
    paper=catalog.get('paper',paper_id)
    baseline={'paper':{key:paper[key] for key in ('id','title','authors','year','doi','revision')},
              'profile':paper_workspace.profile(paper_id),'scorecard':result_agent.scorecard(paper_id),
              'model_key':model_key,'captured_at':store.now(),
              'assets':[{key:a[key] for key in ('id','name','role','sha256')} for a in paper['assets']]}
    if model_key=='process' or model_key.startswith('process:'):
        record=derivation.get(paper_id)
        if not record:raise ValueError('请先完成基础论文的模型推导，再选择该模型版本')
        baseline.update(derivation=record,implementations=[{key:tool[key] for key in ('id','name','revision','language','spec','code','validation_status')}
                                                        for t in paper['tools'] for tool in [catalog.get('tool',t['id'])]])
        import process_analysis
        companion=process_analysis.get(paper_id,record)
        if model_key.startswith('process:'):
            selected=model_key.partition(':')[2]
            if not companion or not companion['current'] or not any(m['id']==selected and m['kind']!='reference' for m in companion['document']['models']):raise ValueError('所选基础模型已变化，请刷新模型目录')
            baseline['selected_model_id']=selected
        if companion:baseline['process_analysis']=companion
    elif model_key.startswith('result:'):
        sid=model_key.partition(':')[2]
        study=result_study.get(sid)
        if study['paper_id']!=paper_id:raise ValueError('所选模型不属于基础论文')
        record=result_study.derivation_get(sid)
        if not record:raise ValueError('所选模型尚无推导记录')
        baseline.update(derivation=record,study={key:study[key] for key in ('id','title','revision','document','solver')})
    else:raise ValueError('请选择一个已保存的基础模型版本')
    if record['revision']!=model_revision:
        raise ValueError('Version conflict: 基础模型版本已变化，请刷新后重新选择')
    baseline['digest']=store.digest(baseline)
    return baseline


def create(paper_id,model_key,question,name='',model_revision=None):
    if not isinstance(question,str) or not question.strip() or len(question)>12000:raise ValueError('请填写研究问题（不超过12000字）')
    if not isinstance(name,str) or len(name)>200:raise ValueError('项目名称不超过200字')
    if not isinstance(model_key,str) or type(model_revision) is not int:raise ValueError('请选择明确的基础模型版本')
    baseline=_snapshot(paper_id,model_key,model_revision)
    identifier=store.uid();now=store.now()
    document={key:'' for key in FIELDS}
    document.update(name=name.strip() or question.strip()[:50],question=question.strip())
    with store.db() as connection:
        connection.execute('INSERT INTO research_projects VALUES(?,?,?,?,?,?)',
                           (identifier,store.encode(baseline),store.encode(document),1,now,now))
        connection.execute('INSERT INTO research_project_history VALUES(?,?,?,?)',(identifier,1,store.encode(document),now))
    return get(identifier)


def get(identifier):
    with store.db() as connection:
        row=catalog._row(connection,'research_projects',identifier)
        history=[dict(r) for r in connection.execute('SELECT revision,created FROM research_project_history WHERE project_id=? ORDER BY revision DESC',(identifier,))]
    return {**dict(row),'baseline':store.decode(row['baseline'],{}),'document':store.decode(row['document'],{}),
            'status':'draft','execution_status':'not_started','history':history}


def listing():
    with store.db() as connection:
        rows=connection.execute('SELECT id,document,revision,created,updated,json_extract(baseline,\'$.paper\') AS paper FROM research_projects ORDER BY updated DESC').fetchall()
    # Baselines hold whole derivations and code; a list only needs the source paper.
    return [{**{k:r[k] for k in ('id','revision','created','updated')},'document':store.decode(r['document'],{}),
             'baseline':{'paper':store.decode(r['paper'],{})},'status':'draft','execution_status':'not_started'} for r in rows]


def save(identifier,values,revision):
    if not isinstance(values,dict) or set(values)!=set(FIELDS):raise ValueError('项目修改计划字段不完整')
    if any(not isinstance(v,str) or len(v)>30000 for v in values.values()):raise ValueError('项目内容格式错误或过长')
    if not values['name'].strip() or not values['question'].strip():raise ValueError('项目名称和研究问题不能为空')
    if len(values['name'])>200:raise ValueError('项目名称不超过200字')
    now=store.now()
    with store.db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row=catalog._row(connection,'research_projects',identifier)
        if row['revision']!=revision:raise ValueError('Version conflict: 项目已修改，请刷新后重试')
        connection.execute('UPDATE research_projects SET document=?,revision=?,updated=? WHERE id=?',
                           (store.encode(values),revision+1,now,identifier))
        connection.execute('INSERT INTO research_project_history VALUES(?,?,?,?)',(identifier,revision+1,store.encode(values),now))
    return get(identifier)
