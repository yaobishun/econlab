"""Versioned model maps and readable calculations, bound to the actual derivation.

The companion never replaces mathematical results/checks or approves old work.
Every edit invalidates the independent process review, including prose-only edits.
"""
from __future__ import annotations
import copy
import store

CONTRACT='model-process-review-2-transitions'
S={'type':'string'}
def obj(**p):return {'type':'object','properties':p,'required':list(p),'additionalProperties':False}
def arr(x):return {'type':'array','items':x}
STRINGS=arr(S)
MODEL=obj(id=S,title=S,kind={'type':'string','enum':['core','extension','reference']},parent_id=S,
    plain_intro=S,purpose=S,sources=STRINGS,sections=STRINGS,foundation_sections=STRINGS,
    actors=STRINGS,space_time=S,assumptions=arr(obj(statement=S,reason=S,reason_source={'type':'string','enum':['paper','interpretation','unspecified']})),
    mechanisms=S,exogenous=STRINGS,endogenous=STRINGS,construction=S,equilibrium=S,
    changes=S,experiments=arr(obj(title=S,description=S)),step_ids=STRINGS,assumption_ids=STRINGS,
    symbol_names=STRINGS,source_pages=arr({'type':'integer'}))
CALCULATION=obj(step_id=S,starting_point=S,lines=arr(obj(latex=S,reason=S)),conditions=STRINGS,
    economic_explanation=S,symbols=arr(obj(latex=S,meaning=S)),gaps=STRINGS)
INVENTORY=obj(models=arr(MODEL),notes=S)
EXPANSION=obj(calculations=arr(CALCULATION))
SCHEMA=obj(models=arr(MODEL),calculations=arr(CALCULATION),notes=S)
CRITERIA=('calculation_complete','math_valid','notation_clear','conditions_explicit','economic_explained')
REVIEW_ITEM=obj(target=S,verdict={'type':'string','enum':['ok','issue','uncertain']},
    **{k:{'type':'boolean'} for k in CRITERIA},
    checked_lines=arr({'type':'integer'}),recomputed_latex=STRINGS,
    severity={'type':'string','enum':['none','minor','major','blocking']},finding=S,repair=S)
REVIEW=obj(summary=S,items=arr(REVIEW_ITEM))

def init():
    with store.db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS process_analyses(
            paper_id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,source_digest TEXT NOT NULL,document TEXT NOT NULL,
            actor TEXT NOT NULL,reason TEXT NOT NULL,updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS process_analysis_history(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,source_digest TEXT NOT NULL,document TEXT NOT NULL,
            actor TEXT NOT NULL,reason TEXT NOT NULL,updated TEXT NOT NULL,
            PRIMARY KEY(paper_id,revision));
            CREATE TABLE IF NOT EXISTS process_calculation_sources(
            paper_id TEXT NOT NULL,revision INTEGER NOT NULL,step_id TEXT NOT NULL,digest TEXT NOT NULL,
            PRIMARY KEY(paper_id,revision,step_id),
            FOREIGN KEY(paper_id,revision) REFERENCES process_analysis_history(paper_id,revision) ON DELETE CASCADE);''')

def enabled():return store.get_setting('process_framework','off')=='on'

def _exists(c):return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='process_analyses'").fetchone() is not None

def _raw(c,pid):
    if not _exists(c):return None
    row=c.execute('SELECT * FROM process_analyses WHERE paper_id=?',(pid,)).fetchone()
    if not row:return None
    value=dict(row);value['document']=store.decode(value['document'])
    has_sources=c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='process_calculation_sources'").fetchone()
    value['step_sources']={r[0]:r[1] for r in c.execute('SELECT step_id,digest FROM process_calculation_sources WHERE paper_id=? AND revision=?',(pid,value['revision']))} if has_sources else {}
    return value

def step_sources(record):
    import derivation
    doc=record['document'];digests=derivation.step_digests(doc);equations={e['label']:e for e in doc['paper_equations']}
    return {s['id']:store.digest({'step':digests[s['id']],'original':equations.get(s['paper_equation'])}) for s in doc['steps']}

def reusable_calculations(record,previous):
    if not previous:return []
    current=step_sources(record)
    return [copy.deepcopy(c) for c in previous['document']['calculations'] if previous.get('step_sources',{}).get(c['step_id'])==current.get(c['step_id'])]

def fingerprint(record,analysis):
    return store.digest({'derivation':record['digest'],'analysis':analysis['document'],'contract':CONTRACT})

def targets(record,analysis):
    return ['model:'+m['id'] for m in analysis['document']['models'] if m['kind']!='reference']+['step:'+s['id'] for s in record['document']['steps']]

def _setting(c,key,default=None):
    row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
    return store.decode(row[0]) if row else default

def _review(c,pid,record,analysis):
    review=_setting(c,'derivation_prereview:'+pid)
    if not review:return None
    current=bool(analysis and analysis['source_digest']==record['digest'] and review.get('contract')==CONTRACT
                 and review.get('process_digest')==fingerprint(record,analysis))
    return {**review,'current':current}

def get(pid,record=None):
    if record is None:
        import derivation
        record=derivation.get(pid)
    with store.db() as c:
        value=_raw(c,pid)
        if value:
            value['current']=bool(record and value['source_digest']==record['digest'])
            value['review']=_review(c,pid,record,value) if record else None
        return value

def validate(document,record):
    import derivation
    derivation._require_shape(document,SCHEMA)
    core=record['document'];models=document['models']
    if not models:raise ValueError('必须识别模型；无法确认时保留明确的模型识别缺口')
    ids=[m['id'] for m in models]
    if any(not i.strip() for i in ids) or len(set(ids))!=len(ids):raise ValueError('模型编号为空或重复')
    parents={m['id']:m['parent_id'] for m in models}
    steps={s['id'] for s in core['steps']};asms={a['id'] for a in core['assumptions']};symbols={s['name'] for s in core['symbols']}
    owners={}
    for m in models:
        if not m['title'].strip():raise ValueError('模型名称不能为空')
        if m['kind']=='extension' and not m['parent_id']:raise ValueError('扩展模型必须指出基础模型')
        if m['parent_id'] and m['parent_id'] not in parents:raise ValueError('基础模型编号不存在')
        seen=set();p=m['id']
        while p:
            if p in seen:raise ValueError('模型继承关系成环')
            seen.add(p);p=parents.get(p,'')
        if m['kind']=='reference' and m['step_ids']:raise ValueError('仅引用的模型不能冒充本文推导')
        for key,known in [('step_ids',steps),('assumption_ids',asms),('symbol_names',symbols)]:
            if set(m[key])-known:raise ValueError(f'{m["title"]} 包含不存在的 {key}')
        for sid in m['step_ids']:
            if sid in owners:raise ValueError('每个推导步骤必须有唯一归属；扩展通过基础模型继承共用步骤')
            owners[sid]=m['id']
        if any(p<1 for p in m['source_pages']):raise ValueError('原文页码必须为正整数')
    if set(owners)!=steps:raise ValueError('模型目录遗漏了已有推导步骤，不得删除或隐藏旧步骤')
    calc_ids=[c['step_id'] for c in document['calculations']]
    if len(set(calc_ids))!=len(calc_ids) or set(calc_ids)-steps:raise ValueError('计算过程的步骤编号重复或不存在')
    for calc in document['calculations']:
        for line in calc['lines']:
            if not line['latex'].strip() or not line['reason'].strip():raise ValueError('每一行计算都必须有公式和对应解释')

def save(pid,document,source_digest,expected_revision,actor,reason):
    import derivation
    init();record=derivation.get(pid)
    if not record or record['digest']!=source_digest:raise ValueError('推导已变化，不能把旧计算过程绑定到新版本（conflict）')
    validate(document,record)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        actual=c.execute('SELECT digest FROM derivation_chains WHERE paper_id=?',(pid,)).fetchone()
        if not actual or actual[0]!=source_digest:raise ValueError('推导版本 conflict')
        previous=_raw(c,pid)
        if (previous['revision'] if previous else 0)!=expected_revision:raise ValueError('模型分析版本 conflict')
        data=(pid,expected_revision+1,source_digest,store.encode(document),actor,reason,store.now())
        c.execute('''INSERT INTO process_analyses VALUES(?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET
            revision=excluded.revision,source_digest=excluded.source_digest,document=excluded.document,
            actor=excluded.actor,reason=excluded.reason,updated=excluded.updated''',data)
        c.execute('INSERT INTO process_analysis_history VALUES(?,?,?,?,?,?,?)',data)
        digests=step_sources(record)
        c.executemany('INSERT INTO process_calculation_sources VALUES(?,?,?,?)',[(pid,expected_revision+1,item['step_id'],digests[item['step_id']]) for item in document['calculations']])
    return get(pid,record)

def gaps(record,analysis):
    if not analysis or analysis['source_digest']!=record['digest']:return [('','模型说明和计算过程尚未按当前推导版本整理。')]
    doc=analysis['document'];out=[];byid={c['step_id']:c for c in doc['calculations']}
    for m in doc['models']:
        if m['kind']=='reference':continue
        if not all(str(m[k]).strip() for k in ('plain_intro','purpose','space_time','mechanisms','construction','equilibrium')):
            out.append(('model:'+m['id'],m['title']+' 的通俗说明、建模逻辑或均衡说明尚未补齐。'))
    for step in record['document']['steps']:
        calc=byid.get(step['id'])
        if not calc:out.append((step['id'],'尚缺逐步计算与经济解释。'));continue
        if not calc['starting_point'].strip() or not calc['economic_explanation'].strip():out.append((step['id'],'推导起点或经济解释尚未补齐。'))
        if step['type'] not in ('definition','algorithm') and not calc['lines']:out.append((step['id'],'尚未展示具体运算过程。'))
        if result_only(step,calc):out.append((step['id'],'目前只有最终方程，尚缺从起点到结论的中间运算；重复或拆分目标式不构成推导。'))
        if calc['gaps']:out.append((step['id'],'；'.join(calc['gaps'])))
    return out


def result_only(step,calc):
    """Catch the narrow, deterministic case; completeness still needs independent review.

    Definitions are exempt, not counted as proven derivations. We deliberately do
    not impose an arbitrary minimum line count on all kinds of economic reasoning.
    """
    if step['type'] in ('definition','algorithm') or not calc['lines']:return False
    normalize=lambda value:''.join(value.split()).replace('\\left','').replace('\\right','')
    target=normalize(step['result_latex'])
    return bool(target and all(normalize(row['latex'])==target for row in calc['lines']))

def validate_review(answer,expected,line_counts=None):
    import derivation
    derivation._require_shape(answer,REVIEW)
    ids=[i['target'] for i in answer['items']]
    if len(ids)!=len(set(ids)) or set(ids)!=set(expected):raise ValueError('审核必须逐项覆盖本批全部模型/步骤，不能用空意见代替审核')
    for i in answer['items']:
        if not i['finding'].strip():raise ValueError('每项审核必须说明核对依据')
        if line_counts is not None and i['target'].startswith('step:'):
            count=line_counts.get(i['target'],0)
            if len(i['checked_lines'])!=len(set(i['checked_lines'])) or set(i['checked_lines'])!=set(range(1,count+1)):raise ValueError('审核必须逐行核对本步全部已提交计算，checked_lines使用从1开始的行号')
            if count and i['verdict']=='ok' and not any(x.strip() for x in i['recomputed_latex']):raise ValueError('通过的计算应附简要复算公式，不能只声明已核对')
        if i['verdict']=='ok' and (not all(i[k] for k in CRITERIA) or i['severity']!='none'):raise ValueError('缺少计算、条件或解释时不能给出通过')
        if i['verdict']!='ok' and (not i['repair'].strip() or i['severity']=='none'):raise ValueError('未通过必须提供具体缺口与修改要求')

def review_status(pid,record=None):
    if record is None:
        import derivation
        record=derivation.get(pid)
    with store.db() as c:return _review(c,pid,record,_raw(c,pid)) if record else None

def state_digest(pid,record=None):
    if record is None:
        import derivation
        record=derivation.get(pid)
    companion=get(pid,record)
    if not companion:return None
    review=companion.get('review') or {}
    return store.digest({'source':record['digest'],'analysis':companion['document'],'contract':CONTRACT,
                         'review':{k:review.get(k) for k in ('contract','process_digest','items')}})

def store_review(pid,answer,record,analysis,round_number,origin=None):
    line_counts={'step:'+c['step_id']:len(c['lines']) for c in analysis['document']['calculations']}
    validate_review(answer,targets(record,analysis),line_counts)
    # Re-read both documents before publishing; a fresh source/prose edit invalidates the review.
    latest=get(pid)
    if not latest or not latest['current'] or latest['revision']!=analysis['revision']:raise ValueError('审核材料已经变化（conflict）')
    value={**answer,'contract':CONTRACT,'process_digest':fingerprint(record,analysis),'digest':record['digest'],
           'revision':record['revision'],'analysis_revision':analysis['revision'],'created':store.now(),'round':round_number,**(origin or {})}
    store.set_setting('derivation_prereview:'+pid,value)
    return {**value,'current':True}

def extend_gate(c,record):
    """Called with the derivation transaction: no nested writes or agent calls on read."""
    if _setting(c,'process_framework','off')!='on':return
    import derivation
    gate=record['gate'];gate['math_passed']=gate['passed'];analysis=_raw(c,record['paper_id'])
    for target,message in gaps(record,analysis):
        gate['blocking'].append(derivation._issue('process_incomplete',target if not target.startswith('model:') else '', 'process',message))
    review=_review(c,record['paper_id'],record,analysis)
    if not review or not review['current']:
        gate['blocking'].append(derivation._issue('process_review_pending','','process','审核 Agent1 尚未对当前模型说明及完整计算逐项验收。'))
    else:
        try:validate_review({k:review[k] for k in ('summary','items')},{*targets(record,analysis)},
                            {'step:'+item['step_id']:len(item['lines']) for item in analysis['document']['calculations']})
        except ValueError as exc:gate['blocking'].append(derivation._issue('process_review_incomplete','','process',str(exc)))
        else:
            for i in review['items']:
                if i['verdict']!='ok':
                    gate['blocking'].append(derivation._issue('process_review_issue',i['target'][5:] if i['target'].startswith('step:') else '', 'process',i['finding']+' '+i['repair']))
    gate['passed']=not gate['blocking'];gate['process_review_current']=bool(review and review['current'])

def markdown(record,analysis):
    """The readable export contains the same model explanations and uncropped calculations."""
    if not analysis:return []
    doc=analysis['document'];lines=['','## 模型目录与详细计算','']
    calculations={c['step_id']:c for c in doc['calculations']};steps={s['id']:s for s in record['document']['steps']}
    originals={e['label']:e for e in record['document']['paper_equations']}
    for m in doc['models']:
        lines+=['','### '+m['title'],'',m['plain_intro'],'']
        for key,title in [('purpose','研究目的'),('sources','模型来源'),('actors','经济主体'),('space_time','空间与时间范围'),('mechanisms','经济机制'),('exogenous','给定量'),('endogenous','待求量'),('construction','方程如何构建'),('equilibrium','均衡含义'),('changes','扩展与改动')]:
            v=m[key];lines+=['',f'**{title}**：'+('；'.join(v) if isinstance(v,list) else v)]
        for a in m['assumptions']:lines+=['',a['statement']+' 理由：'+a['reason']]
        symbols=[s for s in record['document']['symbols'] if s['name'] in m['symbol_names']]
        if symbols:
            lines+=['','#### 符号与下标','','| 记号 | 含义 | 下标 |','|---|---|---|']
            for s in symbols:lines+=['| $'+s['latex']+'$ | '+s['meaning'].replace('|','\\|')+' | '+', '.join(s['indices'])+' |']
        for a in record['document']['assumptions']:
            if a['id'] in m['assumption_ids']:
                lines+=['',a['statement']]
                if a['latex']:lines+=['','$$',a['latex'],'$$']
        for sid in m['step_ids']:
            if sid not in steps:continue
            s=steps[sid];calc=calculations.get(sid)
            original=originals.get(s['paper_equation'])
            lines+=['','#### '+s['title']+(' · 原文式 '+s['paper_equation'].split('::')[-1] if s['paper_equation'] else ''),'','$$',original['latex'] if original else s['result_latex'],'$$']
            if not calc:
                lines+=['','逐步计算待补齐。',s['operation'],s['explanation']]
                for latex in s['intermediate_latex']:lines+=['','$$',latex,'$$']
                continue
            lines+=['',calc['starting_point']]
            for row in calc['lines']:lines+=['','$$',row['latex'],'$$','',row['reason']]
            lines+=['','成立条件：'+'；'.join(calc['conditions']),'',calc['economic_explanation']]
            if calc['gaps']:lines+=['','待补齐：'+'；'.join(calc['gaps'])]
        for experiment in m['experiments']:lines+=['','#### '+experiment['title'],'',experiment['description']]
    return lines
