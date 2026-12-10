"""Which model reviews. Review turns go to the reviewer chosen in settings (docs/multi-model-review.md §C).

Two rules hold everywhere: a reviewer never shares a conversation with the author, and when the
chosen reviewer is not usable the task pauses with the reason; it never falls back to another model.
"""
from __future__ import annotations
import hashlib,tempfile,time
from pathlib import Path
import store

PROVIDERS={'codex':'Codex','gemini':'Gemini'}
GEMINI_MODEL='gemini-4-neon-high'
MAX_PAGES=24
KIND_ZH={'missing':'本机没有安装 Antigravity 命令行（agy）','login':'尚未登录','quota':'额度已用完','timeout':'审核超时',
         'isolation':'审核会话访问了不允许的内容，结果已作废','protocol':'返回内容无法识别','failed':'调用失败'}


class ReviewerUnavailable(RuntimeError):
    """The chosen reviewer cannot answer now. The task is paused and can be continued later."""
    def __init__(self,kind,detail,provider='gemini'):
        name=PROVIDERS[provider]
        super().__init__(f'审核模型 {name} 暂时不可用：{KIND_ZH.get(kind,kind)}。已完成的审核批次已保存，恢复后点“继续”即可；没有改用其他模型代审。（{detail}）')
        self.kind=kind


def init():
    with store.db() as c:c.execute('''CREATE TABLE IF NOT EXISTS review_batches(
        key TEXT PRIMARY KEY,paper_id TEXT,kind TEXT,reviewer TEXT,answer TEXT,created TEXT)''')


def provider():
    value=store.get_setting('review_provider','codex')
    return value if value in PROVIDERS else 'codex'


def model():return (store.get_setting('review_model',None) or GEMINI_MODEL) if provider()=='gemini' else store.get_setting('model')


def label(name,model_id):return PROVIDERS[name]+' · '+(model_id or '默认模型')


def author(pid):
    """The model that last wrote in this paper's authoring conversation."""
    with store.db() as c:row=c.execute("SELECT model FROM sessions WHERE scope='paper' AND scope_id=? AND model<>''",(pid,)).fetchone()
    return label('codex',row[0] if row else store.get_setting('model'))


def record(pid,reviewer):return {'author_model':author(pid),'reviewer_model':reviewer,'independent':not reviewer.startswith(PROVIDERS['codex'])}


def evidence_pages(pid,value):
    """Absolute PDF pages of the paper cited anywhere in a review packet (references into other files are skipped)."""
    import catalog
    original=catalog.get('paper',pid)['original_asset'];pages=[];stack=[value]
    while stack:
        item=stack.pop()
        if isinstance(item,dict):
            if type(item.get('page')) is int and 'quote' in item and item.get('asset_id') in (None,'',original):pages.append(item['page'])
            stack.extend(item.values())
        elif isinstance(item,list):stack.extend(item)
    return sorted(set(pages))


def _deny_roots():
    """Everything the reviewer has no business reading: the app's data (other sessions, expert scores) and its source tree."""
    temp=Path(tempfile.gettempdir()).resolve();root=Path(__file__).resolve().parents[1]
    return [str(p) for p in dict.fromkeys([Path(store.DATA).resolve(),root,root.parent]) if p!=temp and p not in temp.parents]


def _gemini(jid,pid,prompt,schema,images,kind,session):
    import catalog,engine,gemini_cli,paper_workspace
    engine.gate(jid,pid)
    chosen=model();row=catalog.session(session[0]+':gemini',session[1]);saved=[0.0]
    catalog.message(row['id'],'user',prompt,kind,{'provider':'gemini','pages':[i['page'] for i in images or []]})
    paper_workspace.save_live_output(jid,'')
    def show(text):
        if time.monotonic()-saved[0]>=1:saved[0]=time.monotonic();paper_workspace.save_live_output(jid,text)
    for attempt in range(2):
        try:
            result=gemini_cli.ask(prompt,schema,images=images,model=chosen,check=lambda:engine.gate(jid,pid),on_text=show,deny_roots=_deny_roots());break
        except gemini_cli.GeminiError as exc:
            # A malformed or rejected answer is worth one fresh attempt; account problems are not.
            if attempt or exc.kind not in ('protocol','isolation'):raise ReviewerUnavailable(exc.kind,str(exc)) from exc
    engine.gate(jid,pid)
    catalog.save_session(row['id'],None,model=result['model'])
    catalog.message(row['id'],'assistant',store.encode(result['answer']),kind,{'provider':'gemini','model':result['model'],'usage':result.get('usage'),'seconds':result.get('seconds'),'tools':result.get('tools')})
    return result['answer'],label('gemini',result['model'])


def ask(jid,pid,prompt,schema,kind,session,images=None,pages=(),validate=None):
    """One independent review turn -> (answer, reviewer label).

    `images` go to either reviewer; `pages` are extra original pages that only Gemini receives (Codex keeps
    its previous input). A valid answer is kept until finish(), so a paused review resumes at the first open batch."""
    import catalog,engine
    name=provider()
    if name=='gemini' and pages:
        import derivation_agent
        shown={i['page'] for i in images or []};extra=[p for p in dict.fromkeys(pages) if p not in shown][:max(0,MAX_PAGES-len(shown))]
        images=[*(images or []),*derivation_agent._images(pid,extra)]
    key=store.digest({'paper':pid,'kind':kind,'reviewer':[name,model()],'prompt':prompt,'schema':schema,
                      'images':[[i['page'],hashlib.sha256(i['url'].encode()).hexdigest()] for i in images or []]})
    init()
    with store.db() as c:row=c.execute('SELECT answer,reviewer FROM review_batches WHERE key=?',(key,)).fetchone()
    if row:return store.decode(row[0]),row[1]
    if name=='gemini':answer,who=_gemini(jid,pid,prompt,schema,images or None,kind,session)
    else:
        answer=engine.ask(jid,pid,prompt,schema,kind=kind,session=session,**({'images':images} if images else {}))
        who=label('codex',catalog.session(*session).get('model') or model())
    if validate:validate(answer)
    with store.db() as c:c.execute('INSERT OR REPLACE INTO review_batches VALUES(?,?,?,?,?,?)',(key,pid,kind,who,store.encode(answer),store.now()))
    return answer,who


def finish(pid,*kinds):
    """The whole review is stored: the next one starts fresh instead of repeating these answers."""
    init()
    with store.db() as c:c.executemany('DELETE FROM review_batches WHERE paper_id=? AND kind=?',[(pid,k) for k in kinds])


def configure(body):
    """Validate and return the settings to store from an /api/settings body."""
    values={}
    if 'review_provider' in body:
        if body['review_provider'] not in PROVIDERS:raise ValueError('未知的审核模型')
        if body['review_provider']=='gemini':
            import gemini_cli
            try:gemini_cli.executable()
            except gemini_cli.GeminiError as exc:raise ValueError(str(exc)) from exc
        values['review_provider']=body['review_provider']
    if 'review_model' in body:
        chosen=body['review_model'] or None
        if chosen:
            import gemini_cli
            if chosen not in {m['model'] for m in gemini_cli.models()}:raise ValueError('未知的 Gemini 模型')
        values['review_model']=chosen
    return values


def test_connection():
    import gemini_cli
    schema={'type':'object','properties':{'reply':{'type':'string'}},'required':['reply'],'additionalProperties':False}
    try:r=gemini_cli.ask('连接测试：只回复 ECONLAB_OK。',schema,model=store.get_setting('review_model',None) or GEMINI_MODEL,timeout=120,deny_roots=_deny_roots())
    except gemini_cli.GeminiError as exc:raise ReviewerUnavailable(exc.kind,str(exc)) from exc
    if 'ECONLAB_OK' not in str(r['answer'].get('reply')):raise ValueError('Gemini 没有返回预期的测试回复')
    return {'ok':True,'provider':'gemini','model':r['model'],'paper_content_sent':False}
