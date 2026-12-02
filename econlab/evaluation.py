"""Versioned evaluation bases, independent evidence-backed reviews and reproduction scores."""
import json
import math
import re
from fractions import Fraction
from pathlib import Path

import store


NARRATIVE = ('text', 'equation', 'table', 'figure')
KINDS = (*NARRATIVE, 'assumption', 'derivation_step', 'coverage', 'experiment', 'run',
         'result_file', 'comparison', 'code', 'residual', 'trace')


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
            reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS evaluation_adjudication_review ON evaluation_adjudications(review_id);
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
        for path in sorted(Path(__file__).with_name('rubrics').glob('*.json')):
            try:
                doc = store.decode(path.read_text(encoding='utf-8'))
                rubric_validate(doc)
            except ValueError as exc:
                raise ValueError(f'{path.name}：{exc}') from exc
            c.execute('''INSERT INTO evaluation_rubrics VALUES(?,?,?,?,?,?)
                         ON CONFLICT(id,version) DO NOTHING''',
                      (doc['id'], doc['version'], store.encode(doc), 'EconLab', path.name, store.now()))


def rubric_validate(doc):
    _object(doc, 'rubric')
    _text(doc.get('id'), 'rubric.id', True)
    if type(doc.get('version')) is not int or doc['version'] < 1:
        raise ValueError('rubric.version 必须是正整数')
    for field in ('title', 'kind'):
        _text(doc.get(field), 'rubric.' + field)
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
    return {'rubric': {'id': 'process_v1', 'version': 1}, 'mode': 'single', 'common': {'description': ''},
            'questions': [], 'residual_cases': [], 'traces': [], 'notes': ''}


def _weight(record, identifier):
    value = _number(record.get('weight'), identifier + '.weight')
    if not 0 <= value <= 100:
        raise ValueError(f'{identifier}.weight 应在 0 至 100 之间')
    return Fraction(str(value))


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
    for field in ('residual_cases', 'traces'):
        for spec in _list(doc.get(field), field):
            identifier = _unique_id(spec, ids, field)
            if field == 'residual_cases' and not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', identifier):
                raise ValueError(f'无效的残差案例编号：{identifier}')
    return rubric


def _basis(c, pid):
    _paper(c, pid)
    row = c.execute('''SELECT revision,document,digest FROM evaluation_basis_history
                       WHERE paper_id=? ORDER BY revision DESC LIMIT 1''', (pid,)).fetchone()
    if row:
        result = _decoded(row, 'document')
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
        _check_revision(pid, _basis(c, pid)['revision'], expected_revision)
        _basis_rubric(c, doc)
        c.execute('INSERT INTO evaluation_basis_history VALUES(?,?,?,?,?,?,?)',
                  (pid, expected_revision+1, _json(doc, 'basis'), _digest(doc), _text(actor, 'actor'),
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


_GATE_ZH = {'derivation': '推导闸门', 'residuals': '均衡残差核验'}
TIERS = {'full': 1, 'half': Fraction(1, 2), 'zero': 0, 'pending': 0}
_CLAIM_AXES = ('direction', 'ranking', 'magnitude')
_QUESTION_STATES = ('complete', 'partial', 'not_started')


def _scope_plan(rubric, basis):
    """Yield scopes and their applicable dimensions and checkpoints in document order."""
    single = basis['mode'] == 'single'
    scopes = [('all' if single else 'common', None)]
    scopes.extend((q['id'], q) for q in basis['questions'])
    for scope, question in scopes:
        dimensions = []
        role = 'common' if question is None else 'question'
        for dim in rubric['dimensions']:
            if question is not None and dim['id'] not in question['dimensions']:
                continue
            checks = [c for c in dim['checkpoints'] if single or role in c['scopes']]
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
    severity = _choice(row.get('severity', 'none'), ('blocking','major','minor','none'), f'{scope}/{cid} severity')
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
    for scope, _, dimensions in _scope_plan(rubric, basis):
        for _, checks in dimensions:
            for check in checks:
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
                result[axis] = _choice(row.get(axis), ('consistent','inconsistent','pending','na'), f'{cid} {axis}')
            if changes:
                result['adjustments'] = changes
            checked.append(result)
    if by_conclusion:
        raise ValueError(f'未知结论：{next(iter(by_conclusion))[0]}')
    if by_question:
        raise ValueError(f'未知问题范围：{next(iter(by_question))[0]}')
    return normal, checked, statuses


def _scope_points(scope, dimensions, by_verdict, pending, blocking):
    earned = possible = unresolved = Fraction(0)
    rows = []
    for dim, checks in dimensions:
        dim_earned = dim_possible = dim_pending = Fraction(0)
        for check in checks:
            cid = check['id']
            points = Fraction(check['points'])
            verdict = by_verdict.pop((scope, cid), {'tier': 'pending'})
            tier = _choice(verdict.get('tier'), TIERS, f'{scope}/{cid} tier')
            dim_possible += points
            dim_earned += points * TIERS[tier]
            if tier == 'pending':
                dim_pending += points
                pending.append({'scope': scope, 'checkpoint_id': cid, 'points': check['points']})
            if verdict.get('severity') == 'blocking':
                blocking.append({'scope': scope, 'checkpoint_id': cid, 'finding': verdict.get('finding', '')})
        earned += dim_earned
        possible += dim_possible
        unresolved += dim_pending
        rows.append({'id': dim['id'], 'title': dim['title'], 'earned': float(dim_earned),
                     'applicable': float(dim_possible), 'pending_points': float(dim_pending)})
    factor = Fraction(100, possible) if possible else 0
    return earned * factor, (earned + unresolved) * factor, bool(unresolved), rows


def score(rubric, basis_doc, verdicts, conclusions, scope_status, gates):
    """Score a review snapshot without reading the database or changing its inputs."""
    by_verdict = _review_index(verdicts, 'scope', 'checkpoint_id')
    by_status = _review_index(scope_status, 'scope')
    by_conclusion = _review_index(conclusions, 'conclusion_id')
    single = basis_doc['mode'] == 'single'
    threshold = rubric['threshold']
    reasons, scopes, pending, blocking = [], [], [], []
    total = upper = Fraction(0)
    for scope, q, dimensions in _scope_plan(rubric, basis_doc):
        earned, bound, unresolved, rows = _scope_points(scope, dimensions, by_verdict, pending, blocking)
        weight = None
        if q is None:
            share = 1 if single else Fraction(3, 10)
            title = '全文' if single else '共用部分'
            status = 'partial' if unresolved else 'complete'
        else:
            weight, title = q['weight'], q['title']
            share = Fraction(7, 1000) * Fraction(str(weight))
            declared = by_status.pop((scope,), {}).get('status', 'partial')
            _choice(declared, _QUESTION_STATES, f'{scope} status')
            if declared == 'not_started':
                earned = bound = 0
            status = 'pending_verification' if unresolved else declared
            if q['core'] and weight > 0 and status != 'complete':
                label = {'partial': '部分完成', 'not_started': '未开始', 'pending_verification': '待核实'}[status]
                reasons.append(f'核心问题 {scope}（{title}）尚未完成，状态为{label}')
            for claim in q['conclusions']:
                conclusion = by_conclusion.pop((claim['id'],), {})
                if conclusion.get('direction') == 'inconsistent':
                    blocking.append({'scope': scope, 'conclusion_id': claim['id'],
                                     'finding': conclusion.get('note') or '结论方向不一致'})
        total += earned * share
        upper += bound * share
        scopes.append({'scope': scope, 'title': title, 'weight': weight, 'status': status,
                       'score': float(earned), 'dimensions': rows})
    if by_verdict:
        raise ValueError(f'不适用的评分项：{"/".join(next(iter(by_verdict)))}')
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
    return {'total': float(total), 'upper_bound': float(upper), 'threshold': threshold,
            'passed': not reasons, 'mode': basis_doc['mode'], 'scopes': scopes, 'pending': pending,
            'blocking': blocking, 'gates': dict(gates), 'reasons': reasons}


def review_record(sid, basis_doc, basis_revision, verdicts, conclusions, scope_status, reviewer, raw=''):
    if type(basis_revision) is not int or basis_revision < 0:
        raise ValueError('basis_revision 必须是非负整数')
    _object(reviewer, 'reviewer')
    author = {k: _text(reviewer.get(k), 'reviewer.' + k) for k in ('actor', 'model', 'session')}
    _text(raw, 'raw')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        sub = _submission(c, sid)
        pid = sub['paper_id']
        rubric = _basis_rubric(c, basis_doc)
        digest = _digest(basis_doc)
        if basis_revision:
            # A review may finish after a later edit. Authenticate its original snapshot,
            # then compute staleness separately against the paper's current digest.
            confirmed = c.execute('''SELECT 1 FROM evaluation_basis_history h
                JOIN evaluation_confirmations a ON a.paper_id=h.paper_id AND a.digest=h.digest
                WHERE h.paper_id=? AND h.revision=? AND h.digest=? LIMIT 1''', (pid, basis_revision, digest)).fetchone()
            if not confirmed:
                raise ValueError(f'{pid} 第 {basis_revision} 版评价依据与已确认的内容不符')
        else:
            # Zero usually denotes an ad-hoc review. The default basis can itself
            # be explicitly confirmed before the paper's first saved revision.
            confirmed = c.execute('''SELECT 1 FROM evaluation_confirmations
                WHERE paper_id=? AND revision=0 AND digest=? LIMIT 1''', (pid, digest)).fetchone()
        normal, claims, statuses = _normalize(rubric, basis_doc, sub['items'], verdicts, conclusions, scope_status)
        review_id = store.uid()
        c.execute('''INSERT INTO evaluation_reviews(
            id,paper_id,submission_id,submission_digest,submission_label,submission_kind,
            basis,basis_revision,basis_digest,basis_confirmed,rubric_id,rubric_version,
            reviewer,verdicts,conclusions,scope_status,raw,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (review_id, pid, sid, sub['digest'], sub['label'], sub['kind'],
             store.encode(basis_doc), basis_revision, digest, int(bool(confirmed)), rubric['id'], rubric['version'],
             store.encode(author), store.encode(normal), store.encode(claims), store.encode(statuses), raw, store.now()))
        return _review_get(c, review_id)


def _review_get(c, review_id, gates=None):
    row = c.execute('SELECT * FROM evaluation_reviews WHERE id=?', (review_id,)).fetchone()
    if not row:
        raise ValueError(f'未知评审记录：{review_id}')
    review = _decoded(row, 'basis', 'reviewer', 'verdicts', 'conclusions', 'scope_status')
    review['basis_confirmed'] = bool(row['basis_confirmed'])
    submission_exists = c.execute('SELECT 1 FROM evaluation_submissions WHERE id=? AND digest=?',
                                  (row['submission_id'], row['submission_digest'])).fetchone()
    stale = not submission_exists
    if row['basis_confirmed']:
        current = c.execute('''SELECT digest FROM evaluation_basis_history WHERE paper_id=?
                               ORDER BY revision DESC LIMIT 1''', (row['paper_id'],)).fetchone()
        current_digest = current[0] if current else _digest(_default_basis())
        stale = stale or current_digest != row['basis_digest']
    review['stale'] = stale
    rulings = {(r['scope'], r['checkpoint_id']): r for r in c.execute('''SELECT * FROM evaluation_adjudications
        WHERE review_id=? ORDER BY rowid''', (review_id,))}
    final = []
    for verdict in review['verdicts']:
        ruling = rulings.get((verdict['scope'], verdict['checkpoint_id']))
        adjusted = {**verdict, 'adjudicated': None}
        if ruling:
            adjusted['tier'] = ruling['tier']
            adjusted['adjudicated'] = {k: ruling[k] for k in ('reviewer', 'opinion', 'created')}
        final.append(adjusted)
    review['final_verdicts'] = final
    rubric = _rubric(c, row['rubric_id'], row['rubric_version'])
    for field, verdicts in (('score', review['verdicts']), ('final_score', final)):
        review[field] = score(rubric, review['basis'], verdicts, review['conclusions'], review['scope_status'], gates)
    return review


def review_get(review_id, gates=None):
    with store.db() as c:
        c.execute('BEGIN')
        return _review_get(c, review_id, gates)


def review_list(pid):
    with store.db() as c:
        c.execute('BEGIN')
        summaries = []
        for row in c.execute('SELECT id FROM evaluation_reviews WHERE paper_id=? ORDER BY created DESC,rowid DESC', (pid,)):
            review = _review_get(c, row['id'])
            summary = {k: review[k] for k in ('id', 'submission_label', 'submission_kind', 'created')}
            summaries.append({**summary, 'total': review['score']['total'], 'final_total': review['final_score']['total'],
                              'passed': review['final_score']['passed']})
        return summaries


def adjudicate(review_id, checkpoint_id, scope, tier, reviewer, opinion):
    _choice(tier, TIERS, 'tier')
    _text(reviewer, 'reviewer', True)
    _text(opinion, 'opinion')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT paper_id,verdicts FROM evaluation_reviews WHERE id=?', (review_id,)).fetchone()
        if not row:
            raise ValueError(f'未知评审记录：{review_id}')
        if not any(v['checkpoint_id'] == checkpoint_id and v['scope'] == scope for v in store.decode(row['verdicts'])):
            raise ValueError(f'该评审没有检查点 {scope}/{checkpoint_id}')
        c.execute('INSERT INTO evaluation_adjudications VALUES(?,?,?,?,?,?,?,?)',
                  (row['paper_id'], review_id, checkpoint_id, scope, tier, reviewer, opinion, store.now()))
        return _review_get(c, review_id)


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
    _choice(kind, ('residual','trace'), 'evidence.kind')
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
        args.append(_choice(kind, ('residual','trace'), 'evidence.kind'))
        query += ' AND kind=?'
    with store.db() as c:
        rows = c.execute(query + ' ORDER BY created DESC,rowid DESC', args)
        return [_decoded(row, 'payload') for row in rows]


_TIER_ZH = {'full':'满分', 'half':'一半', 'zero':'零分', 'pending':'待核实'}
_STATUS_ZH = {'complete':'已完成', 'partial':'部分完成', 'not_started':'未开始',
              'pending_verification':'待核实'}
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


def render_markdown(review_id, gates=None):
    """Chinese evaluation report from one consistent read of the review and its history."""
    with store.db() as c:
        c.execute('BEGIN')
        review = _review_get(c, review_id, gates)
        rubric = _rubric(c, review['rubric_id'], review['rubric_version'])
        paper = c.execute('SELECT title FROM papers WHERE id=?', (review['paper_id'],)).fetchone()
        references = _calibration(c, review)

    lines = ['# 复现评价报告', '']

    def row(*values):
        lines.append('| ' + ' | '.join(_md_cell(v) for v in values) + ' |')

    def header(*titles):
        row(*titles)
        row(*('---' for _ in titles))

    def section(title):
        lines.extend(['', '## ' + title, ''])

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

    section('各范围与维度')
    dims = {d['id']:d['title'] for d in rubric['dimensions']}
    scopes = {s['scope']:s['title'] if s['scope'] in ('all','common') else f"{s['scope']} {s['title']}"
              for s in final['scopes']}
    questions = final['mode'] == 'questions'
    if questions:
        lines.extend(['共用部分占总分的 30%，各问题按权重合计占 70%。未开始的问题按 0 分计入。', ''])
    header('范围', *(['问题权重'] if questions else []), '状态', '最终范围分', *(title+'（得分/适用分）' for title in dims.values()))
    for scope in final['scopes']:
        values = {d['id']:f"{d['earned']:g}/{d['applicable']:g}" for d in scope['dimensions']}
        weight = [f"{scope['weight']:g}%" if scope['weight'] is not None else '—'] if questions else []
        row(scopes[scope['scope']], *weight, _STATUS_ZH[scope['status']], scope['score'],
            *(values.get(d, '—') for d in dims))

    section('检查点评价')
    header('范围', '检查点', '最终得分/分值', '审稿', '最终', '判断依据', '证据', '修订建议', '主机调整', '研究者裁决')
    checkpoints = {cp['id']:cp for d in rubric['dimensions'] for cp in d['checkpoints']}
    initial_tiers = {(v['scope'],v['checkpoint_id']):v['tier'] for v in review['verdicts']}
    for v in review['final_verdicts']:
        scope, cid = v['scope'], v['checkpoint_id']
        cp, adj = checkpoints[cid], v['adjudicated']
        ruling = f"{adj['reviewer']}（{adj['created']}）{adj['opinion']}" if adj else ''
        points = float(cp['points'] * TIERS[v['tier']])
        row(scopes[scope], f"{cid} {cp['title']}", f"{points:g}/{cp['points']:g}", _TIER_ZH[initial_tiers[scope,cid]],
            _TIER_ZH[v['tier']], v['finding'], v['evidence'], v['repair'], v['adjustments'], ruling)

    section('结论对照')
    header('结论', '方向', '排序', '数值', '证据', '说明')
    statements = {c['id']:c['statement'] for q in review['basis']['questions'] for c in q['conclusions']}
    for conclusion in review['conclusions']:
        cid = conclusion['conclusion_id']
        row(f'{cid} {statements[cid]}', *(_MATCH_ZH[conclusion[k]] for k in ('direction','ranking','magnitude')),
            conclusion['evidence'], conclusion['note'])
    if not review['conclusions']:
        row('无', '—', '—', '—', '—', '—')

    section('待核实项目')
    pending = [f"{p['scope']} / {p['checkpoint_id']}（{p['points']:g} 分）" for p in final['pending']]
    lines.append(_md_cell(pending) if pending else '无。')
    if references:
        section('专家评分校准')
        header('专家', '维度', '参考分', '审稿分', '最终分', '审稿差值', '最终差值')
        columns = ('reference','review','final','delta_review','delta_final')
        for ref in references:
            for r in ref['rows']:
                row(ref['scorer'], dims[r['dimension']], *(r[k] for k in columns))
            row(ref['scorer'], '合计', *(ref['total'][k] for k in columns))
    return '\n'.join(lines) + '\n'
