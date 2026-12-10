"""Paper profiles and isolated entry points for the four paper workspaces."""
from __future__ import annotations

import re
import sqlite3
import catalog
import store

CATEGORIES = ('trade', 'spatial')
PROFILE_FIELDS = ('categories', 'features', 'journal', 'model_sources', 'data_sources', 'data_usage')
CARD_FIELDS = ('research_question', 'model_sources', 'data_sources', 'data_usage', 'findings', 'limitations')


def init():
    with store.db() as connection:
        connection.executescript('''
        CREATE TABLE IF NOT EXISTS paper_profiles(
            paper_id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
            document TEXT NOT NULL, revision INTEGER NOT NULL, updated TEXT);
        CREATE TABLE IF NOT EXISTS task_output(
            job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
            text TEXT NOT NULL, updated TEXT);
        ''')
    import research_projects
    research_projects.init()


def profile(paper_id):
    with store.db() as connection:
        catalog._row(connection, 'papers', paper_id)
        row = connection.execute('SELECT * FROM paper_profiles WHERE paper_id=?', (paper_id,)).fetchone()
    document = {key: [] if key in ('categories', 'features') else '' for key in PROFILE_FIELDS}
    if row:
        document.update(store.decode(row['document'], {}))
    return {**document, 'revision': row['revision'] if row else 0, 'updated': row['updated'] if row else None}


def save_profile(paper_id, values, revision):
    if set(values) - set(PROFILE_FIELDS):
        raise ValueError('文献信息包含未知字段')
    old = profile(paper_id)
    document = {key: old[key] for key in PROFILE_FIELDS}
    document.update(values)
    for key in ('categories', 'features'):
        items = document[key]
        if not isinstance(items, list) or len(items) > 30 or any(not isinstance(v, str) or not v.strip() or len(v) > 100 for v in items):
            raise ValueError('分类和研究特征需要填写有效的文字列表')
        document[key] = list(dict.fromkeys(v.strip() for v in items))
    if set(document['categories']) - set(CATEGORIES):
        raise ValueError('请选择贸易文献或量化空间文献，可同时选择')
    for key in set(PROFILE_FIELDS) - {'categories', 'features'}:
        if not isinstance(document[key], str) or len(document[key]) > 12000:
            raise ValueError('文献信息过长或格式错误')
    with store.db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        current = connection.execute('SELECT revision FROM paper_profiles WHERE paper_id=?', (paper_id,)).fetchone()
        if (current['revision'] if current else 0) != revision:
            raise ValueError('Version conflict: 文献信息已变化，请刷新后重试')
        connection.execute('INSERT OR REPLACE INTO paper_profiles VALUES(?,?,?,?)',
                           (paper_id, store.encode(document), revision + 1, store.now()))
    return profile(paper_id)


def save_knowledge(paper_id, paper_revision, answer, coverage, profile_revision):
    """Save reading output without generating any methods or executable candidates."""
    card = answer['card']
    if set(card) != set(CARD_FIELDS):
        raise ValueError('知识卡字段不完整')
    for value in card.values():
        if not str(value.get('text','')).strip():value['text']='原文未明确说明，待核对。'
        value['evidence'] = catalog.check_evidence(paper_id, value.get('evidence', []), True)
    values = {key: answer[key] for key in ('title', 'authors', 'year')}
    doi=str(answer.get('doi','')).strip()
    if doi:
        if not re.fullmatch(r'10\.\d{4,9}/\S+',doi):raise ValueError('DOI格式不正确，请依据原文核对')
        values['doi']=doi
    values.update(card=card, coverage=coverage, pipeline_status='ready')
    with store.db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        old = catalog._decode(catalog._row(connection, 'papers', paper_id))
        if old['revision'] != paper_revision:
            raise ValueError('Version conflict: 阅读期间论文已修改，请保留修改并重试')
        after = {**old, **values, 'revision': paper_revision + 1,
                 'review_status': 'draft', 'updated': store.now()}
        connection.execute('''UPDATE papers SET title=?,authors=?,year=?,doi=?,card=?,coverage=?,
            pipeline_status=?,review_status=?,revision=?,updated=? WHERE id=?''',
            (after['title'], store.encode(after['authors']), after['year'],after['doi'], store.encode(card),
             store.encode(coverage), 'ready', 'draft', after['revision'], after['updated'], paper_id))
        catalog._audit(connection, 'paper', paper_id, old, after, 'Codex', '完整阅读后生成文献知识卡')
    paper = catalog.get('paper', paper_id)
    # A researcher may edit the profile while the model reads. Keep their edits.
    if profile(paper_id)['revision'] == profile_revision:
        metadata = dict(answer['profile'])
        current_profile = profile(paper_id)
        for key in PROFILE_FIELDS:
            if current_profile[key]:
                metadata[key] = current_profile[key]
        save_profile(paper_id, metadata, profile_revision)
    return paper


def ensure_models(job_id, paper_id):
    """Internal model records are created only when process replication is requested."""
    import engine
    paper = catalog.get('paper', paper_id)
    if paper['methods']:
        return paper
    if not paper['coverage'].get('completed'):
        raise ValueError('请先在文献知识卡中完成论文阅读')
    with store.db() as connection:
        rows = connection.execute('SELECT page,visual_notes FROM pages WHERE paper_id=? ORDER BY page', (paper_id,)).fetchall()
    notes = [{'page': row['page'], 'notes': row['visual_notes']} for row in rows]
    schema = engine.obj({'models': engine.arr(engine.obj({
        'name': engine.STR, 'spec': engine.SPEC, 'tool_requirements': engine.arr(engine.STR)}))})
    prompt = ('研究员已启动过程复现。登记本文实际构建的核心模型，供推导和求解使用。'
              '第2节等基础模块与后续模型需要建立依赖关系。只列实际使用的模型，保留原文证据。'
              '不得声称已经运行。论文知识卡和逐页阅读记录如下。\n' + store.encode({'paper': paper, 'notes': notes}))
    answer = engine.ask(job_id, paper_id, prompt, schema, kind='process_models', session=('process', paper_id))
    records = [{'existing_method_id': '', **model} for model in answer['models']]
    if not records:
        raise ValueError('没有识别到需要推导的模型，请核对论文和复现范围')
    return catalog.reconcile_extraction(paper_id, paper['revision'], paper['card'], paper['coverage'], records, {})


def process_job(job_id, paper_id, options=None):
    import reproduction
    import engine
    with engine.paper_lock(paper_id):
        ensure_models(job_id, paper_id)
        return reproduction.complete(job_id, paper_id, options or {})


def activity(paper_id):
    catalog.get('paper', paper_id)
    # Polled every few seconds: job progress can embed whole review results, so send status fields only.
    jobs = [{k: job[k] for k in ('id', 'kind', 'status', 'stage', 'error', 'created', 'updated')} for job in catalog.jobs(paper_id)[:20]]
    with store.db() as connection:
        rows = connection.execute('''SELECT m.role,m.kind,substr(m.text,1,20000) AS text,m.created FROM messages m
            JOIN sessions s ON s.id=m.session_id
            WHERE (s.scope_id=? OR s.scope_id LIKE ? OR s.scope_id IN (SELECT id FROM result_studies WHERE paper_id=?))
            AND m.role='assistant' ORDER BY m.rowid DESC LIMIT 4''', (paper_id, paper_id+':%', paper_id)).fetchall()
        live = connection.execute('''SELECT o.text,o.updated,j.stage FROM task_output o JOIN jobs j ON j.id=o.job_id
            WHERE j.paper_id=? AND j.status='running' ORDER BY o.updated DESC LIMIT 1''', (paper_id,)).fetchone()
    return {'jobs': jobs, 'messages': [dict(row) for row in reversed(rows)], 'live_reply': dict(live) if live else None}


def save_live_output(job_id, text):
    """Only normal assistant replies are exposed, never private reasoning events.

    This is a progress display: a locked database or a job deleted meanwhile must not abort the paid agent turn."""
    try:
        with store.db() as connection:
            connection.execute('INSERT OR REPLACE INTO task_output VALUES(?,?,?)', (job_id, text[-60000:], store.now()))
    except sqlite3.Error:
        pass
