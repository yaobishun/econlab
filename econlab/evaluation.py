"""Versioned evaluation bases, independent evidence-backed reviews and reproduction scores."""
import json
import math
import re
from fractions import Fraction
from pathlib import Path

import store


NARRATIVE = ('text', 'equation', 'table', 'figure')
KINDS = (*NARRATIVE, 'assumption', 'derivation_step', 'coverage', 'experiment', 'run',
         'result_file', 'comparison', 'code', 'residual', 'trace', 'conclusion_check', 'code_map',
         'provenance', 'indicator_compare', 'robustness')
_EVIDENCE_KINDS = ('residual', 'trace', 'conclusion', 'code_map')


def _object(value, path):
    if not isinstance(value, dict):
        raise ValueError(f'{path} 必须是对象')
    return value


def _list(value, path):
    if not isinstance(value, list):
        raise ValueError(f'{path} 必须是列表')
    return value


def _text(value, path, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ValueError(f'{path} 必须是{"非空" if nonempty else ""}文本')
    return value


def _choice(value, choices, path):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f'{path} 的值 {value!r} 无效，请使用 {", ".join(choices)}')
    return value


def _number(value, path):
    if type(value) not in (float, int) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f'{path} 必须是有限数值')
    return value


def _unique_id(record, seen, path):
    identifier = _text(_object(record, path).get('id'), path + '.id', nonempty=True)
    if identifier in seen:
        raise ValueError(f'{path}.id 重复：{identifier}')
    seen.add(identifier)
    return identifier


def _digest(value):
    # Match derivation's content digest: JSON object key order has no significance.
    try:
        canonical = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'无法生成 JSON 摘要：{exc}') from exc
    return store.digest(canonical.encode('utf-8'))


def _json(value, path):
    try:
        return store.encode(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{path} 必须是有效的 JSON：{exc}') from exc


def _decoded(row, *fields):
    result = dict(row)
    for field in fields:
        result[field] = store.decode(row[field])
    return result


def _paper(c, pid):
    if not c.execute('SELECT 1 FROM papers WHERE id=?', (pid,)).fetchone():
        raise ValueError(f'未知论文：{pid}')


def _migrate_review_source(c):
    if 'basis_source' not in {r['name'] for r in c.execute('PRAGMA table_info(evaluation_reviews)')}:
        c.execute('ALTER TABLE evaluation_reviews ADD COLUMN basis_source TEXT')


def init():
    store.init()
    with store.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS evaluation_rubrics(
            id TEXT NOT NULL, version INTEGER NOT NULL, document TEXT NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(id,version));
        CREATE TABLE IF NOT EXISTS evaluation_basis_history(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
            document TEXT NOT NULL, digest TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
            created TEXT NOT NULL, PRIMARY KEY(paper_id,revision));
        CREATE TABLE IF NOT EXISTS evaluation_confirmations(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
            digest TEXT NOT NULL, reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_confirmation_paper ON evaluation_confirmations(paper_id);
        CREATE TABLE IF NOT EXISTS evaluation_submissions(
            id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, label TEXT NOT NULL, items TEXT NOT NULL, meta TEXT NOT NULL,
            item_count INTEGER NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_submission_paper ON evaluation_submissions(paper_id,created);
        CREATE TABLE IF NOT EXISTS evaluation_reviews(
            id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            submission_id TEXT NOT NULL, submission_digest TEXT NOT NULL, submission_label TEXT NOT NULL,
            submission_kind TEXT NOT NULL, basis TEXT NOT NULL, basis_revision INTEGER NOT NULL,
            basis_digest TEXT NOT NULL, basis_confirmed INTEGER NOT NULL, rubric_id TEXT NOT NULL,
            rubric_version INTEGER NOT NULL, reviewer TEXT NOT NULL, verdicts TEXT NOT NULL,
            conclusions TEXT NOT NULL, scope_status TEXT NOT NULL, raw TEXT NOT NULL, created TEXT NOT NULL,
            FOREIGN KEY(rubric_id,rubric_version) REFERENCES evaluation_rubrics(id,version));
        CREATE INDEX IF NOT EXISTS evaluation_review_paper ON evaluation_reviews(paper_id,created);
        CREATE INDEX IF NOT EXISTS evaluation_review_submission ON evaluation_reviews(submission_id);
        CREATE TABLE IF NOT EXISTS evaluation_adjudications(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
            checkpoint_id TEXT NOT NULL, scope TEXT NOT NULL, tier TEXT NOT NULL,
            reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL, severity TEXT);
        CREATE INDEX IF NOT EXISTS evaluation_adjudication_review ON evaluation_adjudications(review_id);
        CREATE TABLE IF NOT EXISTS evaluation_conclusion_adjudications(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
            conclusion_id TEXT NOT NULL, direction TEXT NOT NULL, ranking TEXT NOT NULL, magnitude TEXT NOT NULL,
            reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_conclusion_review ON evaluation_conclusion_adjudications(review_id);
        CREATE TABLE IF NOT EXISTS evaluation_scope_adjudications(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
            scope TEXT NOT NULL, status TEXT NOT NULL, reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_scope_review ON evaluation_scope_adjudications(review_id);
        CREATE TABLE IF NOT EXISTS evaluation_signoffs(
            review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
            decision TEXT NOT NULL, reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL, digest TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_signoff_review ON evaluation_signoffs(review_id);
        CREATE TABLE IF NOT EXISTS evaluation_repair_log(
            id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, summary TEXT NOT NULL, targets TEXT NOT NULL, outcome TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_repair_paper ON evaluation_repair_log(paper_id,created);
        CREATE INDEX IF NOT EXISTS evaluation_repair_review ON evaluation_repair_log(review_id,created);
        CREATE TABLE IF NOT EXISTS evaluation_references(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            submission_id TEXT NOT NULL REFERENCES evaluation_submissions(id) ON DELETE CASCADE,
            scorer TEXT NOT NULL, dimensions TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL,
            PRIMARY KEY(submission_id,scorer));
        CREATE TABLE IF NOT EXISTS evaluation_evidence(
            id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, label TEXT NOT NULL, payload TEXT NOT NULL, inputs_digest TEXT NOT NULL,
            created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_evidence_paper ON evaluation_evidence(paper_id,created);
        ''')
        c.execute('BEGIN IMMEDIATE')
        if 'severity' not in {r['name'] for r in c.execute('PRAGMA table_info(evaluation_adjudications)')}:
            c.execute('ALTER TABLE evaluation_adjudications ADD COLUMN severity TEXT')
        # Empty tables can still receive positional P2 imports. Migrate populated
        # databases here and new databases on their first review_record.
        if c.execute('SELECT 1 FROM evaluation_reviews LIMIT 1').fetchone():
            _migrate_review_source(c)
        for path in sorted(Path(__file__).with_name('rubrics').glob('*.json')):
            try:
                doc = store.decode(path.read_text(encoding='utf-8'))
                rubric_validate(doc)
            except ValueError as exc:
                raise ValueError(f'{path.name}：{exc}') from exc
            c.execute('''INSERT INTO evaluation_rubrics VALUES(?,?,?,?,?,?)
                         ON CONFLICT(id,version) DO NOTHING''',
                      (doc['id'], doc['version'], store.encode(doc), 'EconLab', path.name, store.now()))


def _rubric_policy(doc):
    rubric_kind = _choice(doc.get('kind'), ('process', 'result'), 'rubric.kind')
    conclusion_blocks = doc.get('conclusion_blocks', rubric_kind == 'process')
    if type(conclusion_blocks) is not bool:
        raise ValueError('rubric.conclusion_blocks 必须为布尔值')
    return rubric_kind, conclusion_blocks


def rubric_validate(doc):
    _object(doc, 'rubric')
    _text(doc.get('id'), 'rubric.id', True)
    if type(doc.get('version')) is not int or doc['version'] < 1:
        raise ValueError('rubric.version 必须是正整数')
    _text(doc.get('title'), 'rubric.title')
    rubric_kind, _ = _rubric_policy(doc)
    if not 0 <= _number(doc.get('threshold'), 'threshold') <= 100:
        raise ValueError('threshold 应在 0 至 100 分之间')
    ids, total = set(), 0
    for dim in _list(doc.get('dimensions'), 'dimensions'):
        did = _unique_id(dim, ids, 'dimension')
        _text(dim.get('title'), did + '.title')
        subtotal = 0
        for cp in _list(dim.get('checkpoints'), did + '.checkpoints'):
            cid = _unique_id(cp, ids, 'checkpoint')
            for field in ('title', 'criteria', 'full', 'half', 'zero'):
                _text(cp.get(field), f'{cid}.{field}')
            points = _number(cp.get('points'), cid + '.points')
            if points <= 0 or points > 100 or (points * 2) % 1:
                raise ValueError(f'{cid}.points 必须是 0.5 的正整数倍且不超过 100')
            scopes = _list(cp.get('scopes'), cid + '.scopes')
            if not scopes:
                raise ValueError(f'{cid}.scopes 不能为空')
            if rubric_kind == 'result':
                if scopes not in (['question'], ['conclusion']):
                    raise ValueError(f'{cid}.scopes 必须只含 question 或只含 conclusion')
            else:
                for scope in scopes:
                    _choice(scope, ('common', 'question'), cid + '.scopes')
            for kind in _list(cp.get('full_requires'), cid + '.full_requires'):
                _choice(kind, KINDS, cid + '.full_requires')
            subtotal += points
        if subtotal != _number(dim.get('points'), did + '.points'):
            raise ValueError(f'{did} 检查点共 {subtotal} 分，与维度分值 {dim["points"]} 不符')
        total += subtotal
    if total != 100:
        raise ValueError(f'维度总分必须为 100，当前为 {total}')
    return doc


def _rubric(c, rubric_id, version=None):
    _text(rubric_id, 'rubric.id', True)
    if version is None:
        row = c.execute('SELECT document FROM evaluation_rubrics WHERE id=? ORDER BY version DESC LIMIT 1',
                        (rubric_id,)).fetchone()
    else:
        if type(version) is not int or version < 1:
            raise ValueError('rubric.version 必须是正整数')
        row = c.execute('SELECT document FROM evaluation_rubrics WHERE id=? AND version=?',
                        (rubric_id, version)).fetchone()
    if not row:
        raise ValueError(f'未知评分标准：{rubric_id} 版本 {version}')
    return store.decode(row['document'])


def rubric_get(rubric_id, version=None):
    with store.db() as c:
        return _rubric(c, rubric_id, version)


def rubric_list():
    with store.db() as c:
        rows = c.execute('''SELECT document FROM evaluation_rubrics JOIN
            (SELECT id,MAX(version) AS version FROM evaluation_rubrics GROUP BY id) USING(id,version) ORDER BY id''')
        return [store.decode(r[0]) for r in rows]


def rubric_save(doc, actor, reason):
    rid = _text(_object(doc, 'rubric').get('id'), 'rubric.id', True)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        version = c.execute('SELECT COALESCE(MAX(version),0)+1 FROM evaluation_rubrics WHERE id=?', (rid,)).fetchone()[0]
        saved = rubric_validate({**doc, 'version': version})
        c.execute('INSERT INTO evaluation_rubrics VALUES(?,?,?,?,?,?)',
                  (rid, version, _json(saved, 'rubric'), _text(actor, 'actor'), _text(reason, 'reason'), store.now()))
        return saved


def _default_basis():
    return {'rubric': {'id': 'process_v2', 'version': 1}, 'mode': 'single', 'common': {'description': ''},
            'questions': [], 'residual_cases': [], 'traces': [], 'conclusion_checks': [], 'notes': ''}


def _basis_forms(doc):
    """An omitted empty check list and its read-time default identify the same basis."""
    current = {'conclusion_checks': [], **doc}
    forms = {_digest(current): current}
    if not current['conclusion_checks']:
        legacy = {k: v for k, v in doc.items() if k != 'conclusion_checks'}
        forms[_digest(legacy)] = legacy
    return forms


def _weight(record, identifier):
    value = _number(record.get('weight'), identifier + '.weight')
    if not 0 <= value <= 100:
        raise ValueError(f'{identifier}.weight 应在 0 至 100 之间')
    return Fraction(str(value))


def _validate_conclusion_check(check, cids):
    path = check['id']
    cid = _text(check.get('conclusion_id'), path + '.conclusion_id', True)
    if cid not in cids:
        raise ValueError(f'{path}.conclusion_id 引用了未知结论：{cid}')
    _text(check.get('label'), path + '.label')
    sources = _list(check.get('sources'), path + '.sources')
    if not sources:
        raise ValueError(f'{path}.sources 至少需要一个数据来源')
    for i, source in enumerate(sources):
        loc = f'{path}.sources[{i}]'
        _object(source, loc)
        _text(source.get('alias', ''), loc + '.alias')
        ref = _text(source.get('ref'), loc + '.ref')
        if not ref.startswith(('asset:', 'run:')):
            raise ValueError(f'{loc}.ref 须以 asset: 或 run: 开头：{ref}')
    for i, definition in enumerate(_list(check.get('define', []), path + '.define')):
        loc = f'{path}.define[{i}]'
        name = _text(_object(definition, loc).get('name'), loc + '.name')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
            raise ValueError(f'{loc}.name 不是有效的变量名：{name}')
        _text(definition.get('expr'), loc + '.expr', True)
    claims = _list(check.get('claims'), path + '.claims')
    if not claims:
        raise ValueError(f'{path}.claims 至少需要一项判断')
    seen = set()
    for claim in claims:
        claim_id = _unique_id(claim, seen, path + '.claims')
        loc = f'{path}.claims[{claim_id}]'
        _text(claim.get('label'), loc + '.label')
        _text(claim.get('expr'), loc + '.expr', True)
        _text(claim.get('mask', ''), loc + '.mask')
        _choice(claim.get('expect'), ('positive','negative','nonnegative','nonpositive'), loc + '.expect')
        reduction = _choice(claim.get('reduce'), ('all', 'share'), loc + '.reduce')
        if reduction == 'share' or 'min_share' in claim:
            if not 0 < _number(claim.get('min_share'), loc + '.min_share') <= 1:
                raise ValueError(f'{loc}.min_share 必须大于 0 且不超过 1')
        if _number(claim.get('tolerance', 0), loc + '.tolerance') < 0:
            raise ValueError(f'{loc}.tolerance 不能为负数')


def _basis_rubric(c, doc):
    ref = _object(_object(doc, 'basis').get('rubric'), 'basis.rubric')
    if ref.get('version') is None:
        raise ValueError('basis.rubric.version 必须指定版本')
    rubric = _rubric(c, ref.get('id'), ref['version'])
    dims = [d['id'] for d in rubric['dimensions']]
    mode = _choice(doc.get('mode'), ('single', 'questions'), 'basis.mode')
    _text(_object(doc.get('common'), 'common').get('description'), 'common.description')
    _text(doc.get('notes'), 'basis.notes')
    questions = _list(doc.get('questions'), 'questions')
    if mode == 'single' and questions:
        raise ValueError('single 模式的 questions 必须为空')
    qids, cids, total = {'common'}, set(), 0
    for q in questions:
        qid = _unique_id(q, qids, 'question')
        for field in ('title', 'description'):
            _text(q.get(field), f'{qid}.{field}')
        if type(q.get('core')) is not bool:
            raise ValueError(f'{qid}.core 必须为布尔值')
        total += _weight(q, qid)
        for did in _list(q.get('dimensions'), qid + '.dimensions'):
            _choice(did, dims, qid + '.dimensions')
        claims = _list(q.get('conclusions'), qid + '.conclusions')
        subtotal = 0
        for claim in claims:
            cid = _unique_id(claim, cids, 'conclusion')
            subtotal += _weight(claim, cid)
            _choice(claim.get('target'), ('direction', 'direction_rank', 'value'), cid + '.target')
            for field in ('statement', 'paper_ref'):
                _text(claim.get(field), f'{cid}.{field}')
        if claims and subtotal != 100:
            raise ValueError(f'{qid} 的结论权重总和必须为 100')
    if mode == 'questions' and total != 100:
        raise ValueError('questions 模式需要至少一个问题，且问题权重总和必须为 100')
    ids = set()
    for field in ('residual_cases', 'traces', 'conclusion_checks'):
        specs = doc.get(field, []) if field == 'conclusion_checks' else doc.get(field)
        specs = _list(specs, field)
        if rubric['kind'] == 'result' and specs:
            raise ValueError(f'结果导向评价依据的 {field} 必须为空')
        for spec in specs:
            identifier = _unique_id(spec, ids, field)
            if field != 'traces' and not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', identifier):
                raise ValueError(f'{field} 编号无效：{identifier}')
            if field == 'conclusion_checks':
                _validate_conclusion_check(spec, cids)
    return rubric


def _basis(c, pid):
    _paper(c, pid)
    row = c.execute('''SELECT revision,document,digest FROM evaluation_basis_history
                       WHERE paper_id=? ORDER BY revision DESC LIMIT 1''', (pid,)).fetchone()
    if row:
        result = _decoded(row, 'document')
        result['document'].setdefault('conclusion_checks', [])
    else:
        doc = _default_basis()
        result = {'revision': 0, 'document': doc, 'digest': _digest(doc)}
    confirmation = c.execute('''SELECT reviewer,opinion,created,digest FROM evaluation_confirmations
        WHERE paper_id=? ORDER BY (digest=?) DESC,rowid DESC LIMIT 1''', (pid, result['digest'])).fetchone()
    info = dict(confirmation) if confirmation else None
    if info is not None:
        info['current'] = info.pop('digest') == result['digest']
    return {**result, 'paper_id': pid, 'confirmation': info}


def basis_get(pid):
    with store.db() as c:
        c.execute('BEGIN')
        return _basis(c, pid)


def _check_revision(pid, actual, expected):
    if type(expected) is not int or actual != expected:
        raise ValueError(f'{pid} expected_revision revision_mismatch: current {actual}, supplied {expected}')


def basis_save(pid, doc, expected_revision, actor, reason):
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        previous = _basis(c, pid)
        _check_revision(pid, previous['revision'], expected_revision)
        _basis_rubric(c, doc)
        forms = _basis_forms(doc)
        digest = previous['digest'] if previous['digest'] in forms else next(iter(forms))
        c.execute('INSERT INTO evaluation_basis_history VALUES(?,?,?,?,?,?,?)',
                  (pid, expected_revision+1, _json(forms[digest], 'basis'), digest, _text(actor, 'actor'),
                   _text(reason, 'reason'), store.now()))
        return _basis(c, pid)


def basis_history(pid):
    with store.db() as c:
        return [dict(r) for r in c.execute('''SELECT revision,digest,actor,reason,created
            FROM evaluation_basis_history WHERE paper_id=? ORDER BY revision''', (pid,))]


def basis_confirm(pid, revision, reviewer, opinion):
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        basis = _basis(c, pid)
        _check_revision(pid, basis['revision'], revision)
        c.execute('INSERT INTO evaluation_confirmations VALUES(?,?,?,?,?,?)',
                  (pid, revision, basis['digest'], _text(reviewer, 'reviewer', True), _text(opinion, 'opinion'), store.now()))
        return _basis(c, pid)


def submission_save(pid, kind, label, items, meta=None):
    _choice(kind, ('internal', 'external'), 'submission.kind')
    _text(label, 'submission.label')
    meta = {} if meta is None else _object(meta, 'submission.meta')
    if not _list(items, 'submission.items'):
        raise ValueError('提交至少需要一项证据')
    cleaned, ids = [], set()
    for item in items:
        iid = _unique_id(item, ids, 'item')
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}', iid):
            raise ValueError(f'无效证据编号：{iid}')
        item_kind = _choice(item.get('kind'), KINDS, iid + '.kind')
        verified = item.get('host_verified', False)
        if type(verified) is not bool:
            raise ValueError(f'{iid}.host_verified 必须是布尔值')
        fields = {k: _text(item.get(k, ''), f'{iid}.{k}') for k in ('title', 'text', 'latex', 'section')}
        cleaned.append({**item, **fields, 'ref': _object(item.get('ref', {}), iid + '.ref'),
                        'host_verified': kind == 'internal' and item_kind not in NARRATIVE and verified})
    sid, created = store.uid(), store.now()
    digest = _digest({'items': cleaned, 'meta': meta})
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _paper(c, pid)
        c.execute('INSERT INTO evaluation_submissions VALUES(?,?,?,?,?,?,?,?,?)',
                  (sid, pid, kind, label, store.encode(cleaned), store.encode(meta), len(cleaned), digest, created))
        return _submission(c, sid)


def _submission(c, sid):
    row = c.execute('SELECT id,paper_id,kind,label,items,meta,digest,created FROM evaluation_submissions WHERE id=?',
                    (sid,)).fetchone()
    if not row:
        raise ValueError(f'未知提交：{sid}')
    return _decoded(row, 'items', 'meta')


def submission_get(sid):
    with store.db() as c:
        return _submission(c, sid)


def submission_list(pid):
    with store.db() as c:
        rows = c.execute('''SELECT id,paper_id,kind,label,meta,item_count,digest,created
                            FROM evaluation_submissions WHERE paper_id=? ORDER BY created DESC,rowid DESC''', (pid,))
        return [_decoded(r, 'meta') for r in rows]


_GATE_ZH = {'derivation': '推导闸门', 'residuals': '均衡残差核验', 'non_original': '非原文模型核验',
            'alt_derivation': '替代模型推导核验', 'alt_residuals': '替代模型自身均衡残差', 'runs': '全部情景运行'}
TIERS = {'full': 1, 'half': Fraction(1, 2), 'zero': 0, 'pending': 0}
_SEVERITIES = ('blocking', 'major', 'minor', 'none')
_CLAIM_AXES = ('direction', 'ranking', 'magnitude')
_CLAIM_STATES = ('consistent', 'inconsistent', 'pending', 'na')
_QUESTION_STATES = ('complete', 'partial', 'not_started')


def _scope_plan(rubric, basis):
    """Group verdicts by scoring scope and dimension, retaining their conclusion if any."""
    single = basis['mode'] == 'single'
    scopes = []
    if single or rubric['kind'] == 'process':
        scopes.append(('all' if single else 'common', None))
    scopes.extend((q['id'], q) for q in basis['questions'])
    for scope, question in scopes:
        dimensions = []
        roles = ('common',) if question is None else ('question', 'conclusion')
        for dim in rubric['dimensions']:
            if question is not None and (question['weight'] == 0 or dim['id'] not in question['dimensions']):
                continue
            checks = []
            for check in dim['checkpoints']:
                if not single and not any(role in check['scopes'] for role in roles):
                    continue
                if question and question['conclusions'] and 'conclusion' in check['scopes']:
                    checks.extend((check, f"{scope}:{claim['id']}", claim) for claim in question['conclusions'])
                else:
                    checks.append((check, scope, None))
            if checks:
                dimensions.append((dim, checks))
        yield scope, question, dimensions


def _review_index(rows, *fields):
    label = '/'.join(fields)
    index = {}
    for row in _list(rows, label):
        _object(row, label)
        key = tuple(_text(row.get(f), f, nonempty=True) for f in fields)
        if key in index:
            raise ValueError(f'重复的 {label}：{"/".join(key)}')
        index[key] = row
    return index


def _review_links(row, field, items, adjustments):
    ids = _list(row.get(field, []), field)
    prefix = 'unknown_target' if field == 'targets' else 'unknown_evidence'
    retained = []
    for item_id in ids:
        _text(item_id, field)
        if item_id in items:
            retained.append(item_id)
        else:
            adjustments.append(f'{prefix}:{item_id}')
    return retained


def _normal_verdict(scope, check, row, items):
    cid = check['id']
    changes = []
    if row is None:
        changes.append('missing')
        row = {'tier': 'pending', 'finding': '审稿未给出判断'}
    tier = _choice(row.get('tier'), TIERS, f'{scope}/{cid} tier')
    severity = _choice(row.get('severity', 'none'), _SEVERITIES, f'{scope}/{cid} severity')
    evidence = _review_links(row, 'evidence', items, changes)
    required = check.get('full_requires', [])
    if tier != 'pending' and not evidence:
        tier = 'pending'
        changes.append('uncited')
    if tier == 'full' and required and not any(items[i]['host_verified'] and items[i]['kind'] in required for i in evidence):
        tier = 'half'
        changes.append('full_requires:' + ','.join(required))
    targets = _review_links(row, 'targets', items, changes)
    return {'scope': scope, 'checkpoint_id': cid, 'tier': tier, 'severity': severity,
            'evidence': evidence, 'finding': _text(row.get('finding', ''), 'finding'),
            'repair': _text(row.get('repair', ''), 'repair'), 'targets': targets, 'adjustments': changes}


def _normalize(rubric, basis, items, verdicts, conclusions, scope_status):
    by_item = {i['id']: i for i in items}
    supplied = _review_index(verdicts, 'scope', 'checkpoint_id')
    normal = []
    for _, _, dimensions in _scope_plan(rubric, basis):
        for _, checks in dimensions:
            for check, scope, _ in checks:
                row = supplied.pop((scope, check['id']), None)
                normal.append(_normal_verdict(scope, check, row, by_item))
    if supplied:
        raise ValueError(f'不适用的评分项：{"/".join(next(iter(supplied)))}')

    by_conclusion = _review_index(conclusions, 'conclusion_id')
    by_question = _review_index(scope_status, 'scope')
    checked, statuses = [], []
    for q in basis['questions']:
        qid = q['id']
        row = by_question.pop((qid,), None)
        if row is None:
            state = {'scope': qid, 'status': 'partial', 'note': '', 'adjustments': ['missing']}
        else:
            state = {'scope': qid, 'status': _choice(row.get('status'), _QUESTION_STATES, f'{qid} status'),
                     'note': _text(row.get('note', ''), 'note')}
        statuses.append(state)
        for claim in q['conclusions']:
            cid = claim['id']
            row = by_conclusion.pop((cid,), None)
            changes = []
            if row is None:
                row = dict.fromkeys(_CLAIM_AXES, 'pending')
                changes.append('missing')
            result = {'conclusion_id': cid, 'note': _text(row.get('note', ''), 'note'),
                      'evidence': _review_links(row, 'evidence', by_item, changes)}
            for axis in _CLAIM_AXES:
                result[axis] = _choice(row.get(axis), _CLAIM_STATES, f'{cid} {axis}')
            if changes:
                result['adjustments'] = changes
            checked.append(result)
    if by_conclusion:
        raise ValueError(f'未知结论：{next(iter(by_conclusion))[0]}')
    if by_question:
        raise ValueError(f'未知问题范围：{next(iter(by_question))[0]}')
    return normal, checked, statuses


def _scope_points(dimensions, claims, by_verdict, pending, blocking, started):
    earned = possible = unresolved = Fraction(0)
    rows = []
    claim_rows = {claim['id']: {'conclusion_id': claim['id'], 'weight': claim['weight'],
                                'earned': 0, 'applicable': 0, 'pending_points': 0} for claim in claims}
    has_pending = False
    for dim, checks in dimensions:
        dim_earned = dim_possible = dim_pending = Fraction(0)
        for check, scope, claim in checks:
            cid = check['id']
            points = Fraction(check['points'])
            verdict = by_verdict.pop((scope, cid), {'tier': 'pending'})
            tier = _choice(verdict.get('tier'), TIERS, f'{scope}/{cid} tier')
            earned_points = points * TIERS[tier] if started else 0
            is_pending = started and tier == 'pending'
            share = 1
            if claim is not None:
                claim_row = claim_rows[claim['id']]
                claim_row['applicable'] += points
                claim_row['earned'] += earned_points
                if is_pending:
                    claim_row['pending_points'] += points
                share = Fraction(str(claim['weight'])) / 100
            weighted_points = points * share
            dim_possible += weighted_points
            dim_earned += earned_points * share
            if is_pending:
                has_pending = True
                dim_pending += weighted_points
                pending.append({'scope': scope, 'checkpoint_id': cid,
                                'points': check['points'] if claim is None else float(weighted_points)})
            if verdict.get('severity') == 'blocking':
                blocking.append({'scope': scope, 'checkpoint_id': cid, 'finding': verdict.get('finding', '')})
        earned += dim_earned
        possible += dim_possible
        unresolved += dim_pending
        rows.append({'id': dim['id'], 'title': dim['title'], 'earned': float(dim_earned),
                     'applicable': float(dim_possible), 'pending_points': float(dim_pending)})
    factor = Fraction(100, possible) if possible else 0
    for claim_row in claim_rows.values():
        for field in ('earned', 'applicable', 'pending_points'):
            claim_row[field] = float(claim_row[field])
    claim_scores = list(claim_rows.values()) or None
    return earned * factor, (earned + unresolved) * factor, has_pending, rows, claim_scores


def _conclusion_points(question, by_conclusion, blocking, conclusion_blocks):
    agreement = judged = Fraction(0)
    for claim in question['conclusions']:
        cid = claim['id']
        conclusion = by_conclusion.pop((cid,), {})
        if question['weight'] == 0:
            continue
        weight = Fraction(str(claim['weight']))
        direction = conclusion.get('direction', 'pending')
        if direction != 'pending':
            judged += weight
        if direction == 'consistent' and (claim['target'] != 'direction_rank' or conclusion.get('ranking') == 'consistent'):
            agreement += weight
        if conclusion_blocks and direction == 'inconsistent':
            blocking.append({'scope': question['id'], 'conclusion_id': cid,
                             'finding': conclusion.get('note') or '结论方向不一致'})
    if question['weight'] and question['conclusions']:
        return {'agreement': float(agreement), 'judged': float(judged)}
    return None


def score(rubric, basis_doc, verdicts, conclusions, scope_status, gates):
    """Score a review snapshot without reading the database or changing its inputs."""
    by_verdict = _review_index(verdicts, 'scope', 'checkpoint_id')
    by_status = _review_index(scope_status, 'scope')
    by_conclusion = _review_index(conclusions, 'conclusion_id')
    single = basis_doc['mode'] == 'single'
    kind, conclusion_blocks = _rubric_policy(rubric)
    result = kind == 'result'
    threshold = rubric['threshold']
    reasons, scopes, pending, blocking = [], [], [], []
    total = upper = Fraction(0)
    completed_weight = started_weight = Fraction(0)
    background = {q['id'] for q in basis_doc['questions'] if q['weight'] == 0}
    for scope, q, dimensions in _scope_plan(rubric, basis_doc):
        declared = 'complete'
        if q is not None:
            declared = by_status.pop((scope,), {}).get('status', 'partial')
            _choice(declared, _QUESTION_STATES, f'{scope} status')
        claims = q['conclusions'] if result and q is not None else []
        earned, bound, unresolved, rows, claim_scores = _scope_points(
            dimensions, claims, by_verdict, pending, blocking, started=declared != 'not_started')
        weight = None
        summary = None
        if q is None:
            share = 1 if single else Fraction(3, 10)
            title = '全文' if single else '共用部分'
            status = 'partial' if unresolved else 'complete'
        else:
            weight, title = q['weight'], q['title']
            exact_weight = Fraction(str(weight))
            share = exact_weight / 100
            if not result:
                share *= Fraction(7, 10)
            status = 'pending_verification' if unresolved else declared
            if scope in background:
                status = 'background'
            if status == 'complete':
                completed_weight += exact_weight
            if status not in ('not_started', 'background'):
                started_weight += exact_weight
            if q['core'] and weight > 0 and status != 'complete':
                label = {'partial': '部分完成', 'not_started': '未开始', 'pending_verification': '待核实'}[status]
                reasons.append(f'核心问题 {scope}（{title}）尚未完成，状态为{label}')
            summary = _conclusion_points(q, by_conclusion, blocking, conclusion_blocks)
        total += earned * share
        upper += bound * share
        scopes.append({'scope': scope, 'title': title, 'weight': weight, 'status': status,
                       'score': None if status == 'background' else float(earned),
                       'dimensions': rows, 'conclusions': summary, 'conclusion_scores': claim_scores})
    # Stored P2 reviews can retain verdicts for what are now background questions.
    for scope, cid in by_verdict:
        if result or scope not in background:
            raise ValueError(f'不适用的评分项：{scope}/{cid}')
    if by_status:
        raise ValueError(f'未知问题范围：{next(iter(by_status))[0]}')
    if by_conclusion:
        raise ValueError(f'未知结论：{next(iter(by_conclusion))[0]}')
    if total < Fraction(str(threshold)):
        reasons.insert(0, f'总分未达到通过阈值 {threshold} 分')
    for entry in blocking:
        if 'conclusion_id' in entry:
            reasons.append(f'{entry["scope"]} 的结论 {entry["conclusion_id"]} 方向不一致')
        else:
            reasons.append(f'{entry["scope"]} 的评分项 {entry["checkpoint_id"]} 存在阻断问题')
    gates = {} if gates is None else _object(gates, 'gates')
    for name, value in gates.items():
        if value is False:
            reasons.append(f'{_GATE_ZH.get(name, "门槛检查 " + name)}未通过')
        elif value is not None and value is not True:
            raise ValueError(f'门槛检查 {name} 必须为布尔值或 null')
    coverage = None if single else {'completed_weight': float(completed_weight),
                                    'started_weight': float(started_weight), 'total_weight': 100}
    return {'kind': kind, 'total': float(total), 'upper_bound': float(upper), 'threshold': threshold,
            'passed': not reasons, 'mode': basis_doc['mode'], 'scopes': scopes, 'pending': pending,
            'blocking': blocking, 'gates': dict(gates), 'reasons': reasons,
            'coverage': coverage, 'result_total': None}


def _review_basis(c, pid, basis_doc, basis_revision, basis_source):
    if basis_source is not None:
        prefix, _, study_id = _text(basis_source, 'basis_source').partition(':')
        if prefix != 'study' or not study_id.strip():
            raise ValueError('basis_source 必须为空或 study:<研究编号>')
        if basis_revision < 1:
            raise ValueError('研究评价依据的版本必须为正整数')
        import result_study
        study = result_study.review_basis(study_id, basis_revision)
        if study['paper_id'] != pid:
            raise ValueError('研究与提交不属于同一篇论文')
        if not study['confirmed'] or _digest(basis_doc) != _digest(study['basis']):
            raise ValueError('研究评价依据与已确认的版本不符')
        return basis_doc, study['digest'], True

    forms = _basis_forms(basis_doc)
    if basis_revision:
        # Authenticate the original paper snapshot, even after a later edit.
        query = '''SELECT 1 FROM evaluation_basis_history h
            JOIN evaluation_confirmations a ON a.paper_id=h.paper_id AND a.digest=h.digest
            WHERE h.paper_id=? AND h.revision=? AND h.digest=? LIMIT 1'''
    else:
        # An ad-hoc review can use the explicitly confirmed default basis.
        query = '''SELECT 1 FROM evaluation_confirmations
            WHERE paper_id=? AND revision=? AND digest=? LIMIT 1'''
    confirmed = next((d for d in forms if c.execute(query, (pid, basis_revision, d)).fetchone()), None)
    if basis_revision and not confirmed:
        raise ValueError(f'{pid} 第 {basis_revision} 版评价依据与已确认的内容不符')
    digest = confirmed or next(iter(forms))
    return forms[digest], digest, bool(confirmed)


def review_record(sid, basis_doc, basis_revision, verdicts, conclusions, scope_status, reviewer, raw='', basis_source=None):
    if type(basis_revision) is not int or basis_revision < 0:
        raise ValueError('basis_revision 必须是非负整数')
    _object(reviewer, 'reviewer')
    author = {k: _text(reviewer.get(k), 'reviewer.' + k) for k in ('actor', 'model', 'session')}
    if reviewer.get('author_model'):
        author['author_model'] = _text(reviewer['author_model'], 'reviewer.author_model')
    _text(raw, 'raw')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        sub = _submission(c, sid)
        pid = sub['paper_id']
        rubric = _basis_rubric(c, basis_doc)
        basis_doc, digest, confirmed = _review_basis(c, pid, basis_doc, basis_revision, basis_source)
        normal, claims, statuses = _normalize(rubric, basis_doc, sub['items'], verdicts, conclusions, scope_status)
        _migrate_review_source(c)
        review_id = store.uid()
        c.execute('''INSERT INTO evaluation_reviews(
            id,paper_id,submission_id,submission_digest,submission_label,submission_kind,
            basis,basis_revision,basis_digest,basis_confirmed,rubric_id,rubric_version,
            reviewer,verdicts,conclusions,scope_status,raw,created,basis_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (review_id, pid, sid, sub['digest'], sub['label'], sub['kind'],
             store.encode(basis_doc), basis_revision, digest, int(confirmed), rubric['id'], rubric['version'],
             store.encode(author), store.encode(normal), store.encode(claims), store.encode(statuses), raw, store.now(),
             basis_source))
        return _review_get(c, review_id)


# Only these internal identifiers are used to construct adjudication queries.
_RULINGS = {
    'verdicts': ('evaluation_adjudications', ('scope', 'checkpoint_id'), ('tier', 'severity')),
    'conclusions': ('evaluation_conclusion_adjudications', ('conclusion_id',), _CLAIM_AXES),
    'scope_status': ('evaluation_scope_adjudications', ('scope',), ('status',)),
}


def _final_rows(c, review_id, field, rows):
    table, keys, columns = _RULINGS[field]
    rulings = c.execute(f'SELECT * FROM {table} WHERE review_id=? ORDER BY rowid', (review_id,))
    latest = {tuple(r[k] for k in keys): r for r in rulings}
    final = []
    for row in rows:
        adjusted = {**row, 'adjudicated': None}
        ruling = latest.get(tuple(row[k] for k in keys))
        if ruling is not None:
            adjusted.update((k, ruling[k]) for k in columns)
            if field == 'verdicts' and ruling['severity'] is None:
                adjusted['severity'] = 'none' if ruling['tier'] == 'full' else row['severity']
            adjusted['adjudicated'] = {k: ruling[k] for k in ('reviewer', 'opinion', 'created')}
        final.append(adjusted)
    return final


def _signoff_digest(review):
    return _digest({
        'verdicts': [[v[k] for k in ('scope', 'checkpoint_id', 'tier', 'severity')] for v in review['final_verdicts']],
        'conclusions': review['final_conclusions'], 'scope_status': review['final_scope_status'],
        'gates': review['final_score']['gates'], 'stale': review['stale'],
    })


def _review_get(c, review_id, gates=None):
    row = c.execute('SELECT * FROM evaluation_reviews WHERE id=?', (review_id,)).fetchone()
    if not row:
        raise ValueError(f'未知评审记录：{review_id}')
    return _read_review(c, row, gates)


def _read_review(c, row, gates=None):
    review_id = row['id']
    review = _decoded(row, 'basis', 'reviewer', 'verdicts', 'conclusions', 'scope_status')
    source = review.setdefault('basis_source', None)
    review['basis'].setdefault('conclusion_checks', [])
    review['basis_confirmed'] = bool(row['basis_confirmed'])
    submission_exists = c.execute('SELECT 1 FROM evaluation_submissions WHERE id=? AND digest=?',
                                  (row['submission_id'], row['submission_digest'])).fetchone()
    stale = not submission_exists
    if submission_exists and source is not None:
        import result_study
        stale = result_study.current_digest(source.removeprefix('study:')) != row['basis_digest']
    elif submission_exists and row['basis_confirmed']:
        current = c.execute('''SELECT digest FROM evaluation_basis_history WHERE paper_id=?
                               ORDER BY revision DESC LIMIT 1''', (row['paper_id'],)).fetchone()
        current_digest = current[0] if current else _digest(_default_basis())
        stale = current_digest != row['basis_digest']
    review['stale'] = stale
    rubric = _rubric(c, row['rubric_id'], row['rubric_version'])
    review['rubric_kind'] = rubric['kind']
    for field in _RULINGS:
        review['final_' + field] = _final_rows(c, review_id, field, review[field])
    review['score'] = score(rubric, review['basis'], review['verdicts'], review['conclusions'], review['scope_status'], gates)
    review['final_score'] = score(rubric, review['basis'], review['final_verdicts'], review['final_conclusions'],
                                  review['final_scope_status'], gates)
    signed = c.execute('''SELECT decision,reviewer,opinion,created,digest FROM evaluation_signoffs
                          WHERE review_id=? ORDER BY rowid DESC LIMIT 1''', (review_id,)).fetchone()
    review['signoff'] = None
    if signed:
        info = dict(signed)
        info['current'] = info.pop('digest') == _signoff_digest(review)
        review['signoff'] = info
    return review


def review_get(review_id, gates=None):
    with store.db() as c:
        c.execute('BEGIN')
        return _review_get(c, review_id, gates)


def _review_summary(review):
    summary = {k: review[k] for k in ('id', 'submission_label', 'submission_kind', 'rubric_kind', 'basis_source', 'created')}
    signed = review['signoff']
    return {**summary, 'total': review['score']['total'], 'final_total': review['final_score']['total'],
            'passed': review['final_score']['passed'],
            'signoff': {k: signed[k] for k in ('decision', 'current')} if signed else None}


def _review_candidates(c, pid, kind, basis_source, accepted=False):
    query = '''SELECT r.* FROM evaluation_reviews r JOIN evaluation_rubrics u
               ON u.id=r.rubric_id AND u.version=r.rubric_version WHERE r.paper_id=?'''
    args = [pid]
    if accepted or kind is not None:
        query += " AND json_extract(u.document,'$.kind')=?"
        args.append(kind)
    if accepted:
        query += """ AND r.submission_kind='internal' AND (SELECT decision FROM evaluation_signoffs
                     WHERE review_id=r.id ORDER BY rowid DESC LIMIT 1)='accept'"""
    for row in c.execute(query + ' ORDER BY r.created DESC,r.rowid DESC', args):
        if basis_source is None or ('basis_source' in row.keys() and row['basis_source'] == basis_source):
            yield row


def review_list(pid, kind=None, basis_source=None):
    with store.db() as c:
        c.execute('BEGIN')
        return [_review_summary(_read_review(c, row)) for row in _review_candidates(c, pid, kind, basis_source)]


def _save_ruling(review_id, field, key, values, reviewer, opinion):
    table, keys, columns = _RULINGS[field]
    _text(reviewer, 'reviewer', True)
    _text(opinion, 'opinion')
    for name, value in zip(keys, key):
        _text(value, name, True)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute(f'SELECT paper_id,{field} FROM evaluation_reviews WHERE id=?', (review_id,)).fetchone()
        if not row:
            raise ValueError(f'未知评审记录：{review_id}')
        if not any(tuple(r[k] for k in keys) == key for r in store.decode(row[field])):
            label = {'verdicts': '检查点', 'conclusions': '结论', 'scope_status': '问题范围'}[field]
            raise ValueError(f'该评审没有{label}：{"/".join(key)}')
        names = ('paper_id', 'review_id', *keys, *columns, 'reviewer', 'opinion', 'created')
        c.execute(f'INSERT INTO {table} ({",".join(names)}) VALUES ({",".join("?" for _ in names)})',
                  (row['paper_id'], review_id, *key, *values, reviewer, opinion, store.now()))
        return _review_get(c, review_id)


def adjudicate(review_id, checkpoint_id, scope, tier, reviewer, opinion, severity=None):
    _choice(tier, TIERS, 'tier')
    if severity is not None:
        _choice(severity, _SEVERITIES, 'severity')
    return _save_ruling(review_id, 'verdicts', (scope, checkpoint_id), (tier, severity), reviewer, opinion)


def adjudicate_conclusion(review_id, conclusion_id, direction, ranking, magnitude, reviewer, opinion):
    axes = (direction, ranking, magnitude)
    for name, value in zip(_CLAIM_AXES, axes):
        _choice(value, _CLAIM_STATES, name)
    return _save_ruling(review_id, 'conclusions', (conclusion_id,), axes, reviewer, opinion)


def adjudicate_scope(review_id, scope, status, reviewer, opinion):
    _choice(status, _QUESTION_STATES, 'status')
    return _save_ruling(review_id, 'scope_status', (scope,), (status,), reviewer, opinion)


def signoff(review_id, decision, reviewer, opinion, gates=None):
    _choice(decision, ('accept', 'return'), 'signoff.decision')
    _text(reviewer, 'signoff.reviewer', True)
    _text(opinion, 'signoff.opinion')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        review = _review_get(c, review_id, gates)
        if decision == 'accept':
            reasons = list(review['final_score']['reasons'])
            if review['stale']:
                reasons.append('评价依据或提交记录已过期')
            if reasons:
                raise ValueError('无法通过终审：' + '；'.join(reasons))
        created = store.now()
        c.execute('''INSERT INTO evaluation_signoffs(review_id,decision,reviewer,opinion,created,digest)
                     VALUES(?,?,?,?,?,?)''', (review_id, decision, reviewer, opinion, created, _signoff_digest(review)))
        return {'decision': decision, 'reviewer': reviewer, 'opinion': opinion, 'created': created, 'current': True}


def signoff_get(review_id, gates=None):
    return review_get(review_id, gates)['signoff']


def accepted_review(pid, gates=None, kind='process', basis_source=None):
    with store.db() as c:
        c.execute('BEGIN')
        for row in _review_candidates(c, pid, kind, basis_source, accepted=True):
            review = _read_review(c, row, gates)
            if review['signoff']['current']:
                return _review_summary(review)
        return None


def repair_log_save(pid, review_id, kind, summary, targets, outcome):
    _choice(kind, ('derivation', 'execution', 'report', 'other', 'model', 'solver', 'mapping'), 'repair.kind')
    _text(summary, 'repair.summary')
    _text(outcome, 'repair.outcome')
    for target in _list(targets, 'repair.targets'):
        _text(target, 'repair.targets')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM evaluation_reviews WHERE id=? AND paper_id=?', (review_id, pid)).fetchone():
            raise ValueError(f'论文 {pid} 没有评审记录 {review_id}')
        rid = store.uid()
        c.execute('INSERT INTO evaluation_repair_log VALUES(?,?,?,?,?,?,?,?)',
                  (rid, pid, review_id, kind, summary, store.encode(targets), outcome, store.now()))
        return rid


def _repair_log_list(c, pid, review_id=None):
    query = 'SELECT * FROM evaluation_repair_log WHERE paper_id=?'
    args = [pid]
    if review_id is not None:
        query += ' AND review_id=?'
        args.append(review_id)
    return [_decoded(r, 'targets') for r in c.execute(query + ' ORDER BY created DESC,rowid DESC', args)]


def repair_log_list(pid, review_id=None):
    with store.db() as c:
        return _repair_log_list(c, pid, review_id)


def reference_save(sid, scorer, dimensions, note):
    """Store this expert's latest dimension scores for the immutable submission."""
    _text(scorer, 'reference.scorer', True)
    _object(dimensions, 'reference.dimensions')
    _text(note, 'reference.note')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        submission = c.execute('SELECT paper_id FROM evaluation_submissions WHERE id=?', (sid,)).fetchone()
        if not submission:
            raise ValueError(f'未知提交：{sid}')
        pid = submission['paper_id']
        row = c.execute('''SELECT rubric_id,rubric_version FROM evaluation_reviews
                           WHERE submission_id=? AND json_extract(basis,'$.mode')='single'
                           ORDER BY created DESC,rowid DESC LIMIT 1''', (sid,)).fetchone()
        if row:
            rubric = _rubric(c, row['rubric_id'], row['rubric_version'])
        else:
            ref = _basis(c, pid)['document']['rubric']
            rubric = _rubric(c, ref['id'], ref['version'])
        limits = {d['id']:d['points'] for d in rubric['dimensions']}
        for dimension, points in dimensions.items():
            if dimension not in limits:
                raise ValueError(f'专家评分含有未知维度：{dimension}')
            if not 0 <= _number(points, dimension + '.points') <= limits[dimension]:
                raise ValueError(f'{dimension} 的专家评分应在 0 至 {limits[dimension]} 之间')
        created = store.now()
        c.execute('''INSERT INTO evaluation_references(paper_id,submission_id,scorer,dimensions,note,created)
                     VALUES(?,?,?,?,?,?) ON CONFLICT(submission_id,scorer) DO UPDATE SET
                     dimensions=excluded.dimensions,note=excluded.note,created=excluded.created''',
                  (pid, sid, scorer, store.encode(dimensions), note, created))
        return {'submission_id':sid, 'paper_id':pid, 'scorer':scorer, 'dimensions':dict(dimensions),
                'note':note, 'created':created}


def _calibration(c, review):
    if review['score']['mode'] != 'single':
        return []
    initial = review['score']['scopes'][0]['dimensions']
    final = {d['id']:d['earned'] for d in review['final_score']['scopes'][0]['dimensions']}
    refs = c.execute('SELECT scorer,dimensions FROM evaluation_references WHERE submission_id=? ORDER BY scorer',
                     (review['submission_id'],))
    comparisons = []
    for ref in refs:
        reference = store.decode(ref['dimensions'])
        rows = []
        totals = {'reference':0, 'review':0, 'final':0, 'delta_review':0, 'delta_final':0}
        for d in initial:
            did = d['id']
            if did not in reference:
                continue
            expert = Fraction(str(reference[did]))
            earned, adjudicated = Fraction(d['earned']), Fraction(final[did])
            values = {'reference':expert, 'review':earned, 'final':adjudicated,
                      'delta_review':earned-expert, 'delta_final':adjudicated-expert}
            for key, value in values.items():
                totals[key] += value
            rows.append({'dimension':did, **{k:float(v) for k,v in values.items()}})
        comparisons.append({'scorer':ref['scorer'], 'rows':rows, 'total':{k:float(v) for k,v in totals.items()},
                            'max_abs_delta':max((abs(r['delta_review']) for r in rows), default=0)})
    return comparisons


def calibration(review_id):
    with store.db() as c:
        c.execute('BEGIN')
        return _calibration(c, _review_get(c, review_id))


def evidence_save(pid, kind, label, payload, inputs_digest):
    _choice(kind, _EVIDENCE_KINDS, 'evidence.kind')
    _text(label, 'evidence.label')
    _text(inputs_digest, 'evidence.inputs_digest')
    content = _json(payload, 'evidence.payload')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _paper(c, pid)
        eid = store.uid()
        c.execute('''INSERT INTO evaluation_evidence(id,paper_id,kind,label,payload,inputs_digest,created)
                     VALUES(?,?,?,?,?,?,?)''', (eid, pid, kind, label, content, inputs_digest, store.now()))
        return eid


def evidence_get(id):
    with store.db() as c:
        row = c.execute('SELECT * FROM evaluation_evidence WHERE id=?', (id,)).fetchone()
        if not row:
            raise ValueError(f'未知主机证据：{id}')
        return _decoded(row, 'payload')


def evidence_list(pid, kind=None):
    query = 'SELECT * FROM evaluation_evidence WHERE paper_id=?'
    args = [pid]
    if kind is not None:
        args.append(_choice(kind, _EVIDENCE_KINDS, 'evidence.kind'))
        query += ' AND kind=?'
    with store.db() as c:
        rows = c.execute(query + ' ORDER BY created DESC,rowid DESC', args)
        return [_decoded(row, 'payload') for row in rows]


_TIER_ZH = {'full':'满分', 'half':'一半', 'zero':'零分', 'pending':'待核实'}
_STATUS_ZH = {'complete':'已完成', 'partial':'部分完成', 'not_started':'未开始',
              'pending_verification':'待核实', 'background':'背景（不计分）'}
_MATCH_ZH = {'consistent':'一致', 'inconsistent':'不一致', 'pending':'待核实', 'na':'不适用'}


def _md_cell(value):
    from html import escape
    if value is None:
        return '—'
    if isinstance(value, float):
        value = f'{value:.2f}'.rstrip('0').rstrip('.')
    if isinstance(value, (tuple, list)):
        value = '、'.join(map(str, value))
    # Preserve identifiers while keeping submitted Markdown and HTML inside the cell.
    value = escape(' '.join(str(value).splitlines()))
    value = re.sub(r'([\\|\x60*\[\]~])|(?<!\w)_|_(?!\w)', lambda m: '\\' + m[0], value)
    return value or '—'


def _companion_line(result_rubric, companion):
    track = '过程导向评分：' if result_rubric else '结果导向评分：'
    if companion is None:
        return track + ('尚无有效评审' if result_rubric else '未开展')
    label = companion.get('label') or companion.get('submission_label') or companion['id']
    signoff = companion.get('signoff')
    state = '尚未终审'
    if signoff:
        if not signoff['current']:
            state = '终审已失效'
        elif signoff['decision'] == 'accept':
            state = '已终审'
    outcome = '达标' if companion['passed'] else '未达标'
    return (f"{track}{_md_cell(label)}，审稿 {_md_cell(companion['total'])} 分，"
            f"最终 {_md_cell(companion['final_total'])} 分，{outcome}，{state}")


def render_markdown(review_id, gates=None, companion=None):
    """Chinese evaluation report from one consistent read of the review and its history."""
    with store.db() as c:
        c.execute('BEGIN')
        review = _review_get(c, review_id, gates)
        rubric = _rubric(c, review['rubric_id'], review['rubric_version'])
        paper = c.execute('SELECT title FROM papers WHERE id=?', (review['paper_id'],)).fetchone()
        references = _calibration(c, review)
        repairs = _repair_log_list(c, review['paper_id'], review_id)

    result_rubric = rubric['kind'] == 'result'
    lines = ['# 结果导向复现评价报告' if result_rubric else '# 复现评价报告', '']

    def row(*values):
        lines.append('| ' + ' | '.join(_md_cell(v) for v in values) + ' |')

    def header(*titles):
        row(*titles)
        row(*('---' for _ in titles))

    def section(title):
        lines.extend(['', '## ' + title, ''])

    def ruling(adj):
        return f"{adj['reviewer']}（{adj['created']}）{adj['opinion']}" if adj else ''

    reviewer = review['reviewer']
    kinds = {'internal':'内部提交', 'external':'外部提交'}
    label = review['submission_label'] or review['submission_id']
    kind = kinds.get(review['submission_kind'], '原提交缺失')
    header('论文', '提交', '评分标准', '审稿人', '日期')
    row(paper['title'], f'{label}（{kind}）', f"{rubric['title']}（{rubric['id']} v{rubric['version']}）",
        ' / '.join(reviewer[k] for k in ('actor','model','session') if reviewer.get(k)), review['created'])
    if review['stale']:
        lines.extend(['', '> 此评价已过期，请核对当前评价依据和提交记录。'])

    final = review['final_score']
    section('评分结果')
    header('评分', '总分', '上限', '通过线', '结果', '未通过原因')
    for title, result in (('审稿', review['score']), ('最终', final)):
        row(title, result['total'], result['upper_bound'], result['threshold'],
            '通过' if result['passed'] else '未通过', result['reasons'])
    signoff = review['signoff']
    if signoff:
        decision = '接受' if signoff['decision'] == 'accept' else '退回'
        validity = '' if signoff['current'] else '（终审后评审状态已变更）'
        lines.extend(['', f"研究者终审：{decision}{validity}，{_md_cell(ruling(signoff))}"])
    else:
        lines.extend(['', '尚未终审'])
    lines.extend(['', _companion_line(result_rubric, companion)])

    section('各范围与维度')
    dims = {d['id']:d['title'] for d in rubric['dimensions']}
    scopes = {s['scope']:s['title'] if s['scope'] in ('all','common') else f"{s['scope']} {s['title']}"
              for s in final['scopes']}
    questions = final['mode'] == 'questions'
    if questions:
        weighting = ('结果总分为各问题结果分按权重的加权平均（无公共部分）；结论证据维度先逐条结论评价，再按结论权重汇总。未开展的问题按 0 分计入。'
                     if result_rubric else '共用部分占总分的 30%，各问题按权重合计占 70%。未开始的问题按 0 分计入。')
        lines.extend([weighting, ''])
        coverage = final['coverage']
        lines.extend([f"已完成问题权重 {_md_cell(coverage['completed_weight'])}%，已开展 {_md_cell(coverage['started_weight'])}%", ''])
    header('范围', *(['问题权重'] if questions else []), '状态', '最终范围分',
           *(['结论权重（一致 / 已判断）'] if questions else []), *(title+'（得分/适用分）' for title in dims.values()))
    for scope in final['scopes']:
        values = {d['id']:f"{d['earned']:g}/{d['applicable']:g}" for d in scope['dimensions']}
        weight = [f"{scope['weight']:g}%" if scope['weight'] is not None else '—'] if questions else []
        summary = scope['conclusions']
        agreement = f"{_md_cell(summary['agreement'])}% / {_md_cell(summary['judged'])}%" if summary else '—'
        row(scopes[scope['scope']], *weight, _STATUS_ZH[scope['status']], scope['score'],
            *([agreement] if questions else []), *(values.get(d, '—') for d in dims))

    statements = {c['id']:c['statement'] for q in review['basis']['questions'] for c in q['conclusions']}
    subscopes = {}
    if result_rubric:
        section('逐条结论得分')
        header('问题', '结论', '权重', '得分/适用分')
        if not any(s['conclusion_scores'] for s in final['scopes']):
            row('无', '—', '—', '—')
        for scope in final['scopes']:
            qid = scope['scope']
            for entry in scope['conclusion_scores'] or []:
                cid = entry['conclusion_id']
                row(scopes[qid], f'{cid} {statements[cid]}', f"{entry['weight']:g}%",
                    f"{entry['earned']:g}/{entry['applicable']:g}")
        for qid, _, dimensions in _scope_plan(rubric, review['basis']):
            for _, checks in dimensions:
                for check, scope, claim in checks:
                    if claim is not None:
                        subscopes[scope, check['id']] = (qid, f"{qid} · 结论 {claim['id']}")

    section('检查点评价')
    header('范围', '检查点', '最终得分/分值', '审稿', '最终', '判断依据', '证据', '修订建议', '主机调整', '研究者裁决')
    checkpoints = {cp['id']:cp for d in rubric['dimensions'] for cp in d['checkpoints']}
    initial_tiers = {(v['scope'],v['checkpoint_id']):v['tier'] for v in review['verdicts']}
    scope_states = {s['scope']:s['status'] for s in final['scopes']}
    for v in review['final_verdicts']:
        scope, cid = v['scope'], v['checkpoint_id']
        parent = scope
        if (scope, cid) in subscopes:
            parent, scope_label = subscopes[scope, cid]
        else:
            scope_label = scopes[scope]
        if scope_states[parent] == 'background':
            continue
        cp = checkpoints[cid]
        points = 0 if scope_states[parent] == 'not_started' else float(cp['points'] * TIERS[v['tier']])
        row(scope_label, f"{cid} {cp['title']}", f"{points:g}/{cp['points']:g}", _TIER_ZH[initial_tiers[scope,cid]],
            _TIER_ZH[v['tier']], v['finding'], v['evidence'], v['repair'], v['adjustments'], ruling(v['adjudicated']))

    section('结论对照')
    if result_rubric and not rubric.get('conclusion_blocks', False):
        lines.extend(['跨模型方向不一致不自动否决，由审稿与研究员据证据判断', ''])
    header('结论', '方向', '排序', '数值', '证据', '审稿说明', '研究者裁决')
    for conclusion in review['final_conclusions']:
        cid = conclusion['conclusion_id']
        row(f'{cid} {statements[cid]}', *(_MATCH_ZH[conclusion[k]] for k in ('direction','ranking','magnitude')),
            conclusion['evidence'], conclusion['note'], ruling(conclusion['adjudicated']))
    if not review['final_conclusions']:
        row('无', '—', '—', '—', '—', '—', '—')

    section('待核实项目')
    pending = [f"{p['scope']} / {p['checkpoint_id']}（{p['points']:g} 分）" for p in final['pending']]
    lines.append(_md_cell(pending) if pending else '无。')
    section('返修记录')
    if repairs:
        repair_kinds = {'derivation':'推导', 'execution':'执行', 'report':'报告', 'other':'其他',
                        'model':'模型', 'solver':'求解器', 'mapping':'映射'}
        header('日期', '类型', '返修内容', '对象', '结果')
        for entry in repairs:
            row(entry['created'], repair_kinds[entry['kind']], entry['summary'], entry['targets'], entry['outcome'])
    else:
        lines.append('无。')
    if references:
        section('专家评分校准')
        header('专家', '维度', '参考分', '审稿分', '最终分', '审稿差值', '最终差值')
        columns = ('reference','review','final','delta_review','delta_final')
        for ref in references:
            for r in ref['rows']:
                row(ref['scorer'], dims[r['dimension']], *(r[k] for k in columns))
            row(ref['scorer'], '合计', *(ref['total'][k] for k in columns))
    return '\n'.join(lines) + '\n'
