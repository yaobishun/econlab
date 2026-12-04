"""Versioned alternative-model replication studies and their host-computed evidence."""

import ast
import builtins
import hashlib
import json
import math
import ntpath
import os
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import PureWindowsPath

import numpy as np

import derivation
import equilibrium_check
import evaluation
import runner
import sandbox_runtime
import store


def init():
    store.init()
    with store.db() as c:
        c.executescript('''
            CREATE TABLE IF NOT EXISTS result_studies(
                id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
                title TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS result_studies_paper ON result_studies(paper_id, created);
            CREATE TABLE IF NOT EXISTS result_study_history(
                study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, document TEXT NOT NULL, digest TEXT NOT NULL,
                actor TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL,
                PRIMARY KEY(study_id, revision));
            CREATE TABLE IF NOT EXISTS result_confirmations(
                study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, digest TEXT NOT NULL, reviewer TEXT NOT NULL,
                opinion TEXT NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS result_confirmations_digest ON result_confirmations(study_id, digest);
            CREATE TABLE IF NOT EXISTS result_derivations(
                study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, document TEXT NOT NULL, digest TEXT NOT NULL,
                verification TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
                created TEXT NOT NULL, PRIMARY KEY(study_id, revision));
            CREATE TABLE IF NOT EXISTS result_solvers(
                study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, code TEXT NOT NULL, digest TEXT NOT NULL,
                actor TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL,
                PRIMARY KEY(study_id, revision));
            CREATE TABLE IF NOT EXISTS result_runs(
                id TEXT PRIMARY KEY, study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                scenario TEXT NOT NULL, variant TEXT NOT NULL, solver_revision INTEGER NOT NULL,
                solver_digest TEXT NOT NULL, request_digest TEXT NOT NULL, request TEXT NOT NULL,
                status TEXT NOT NULL, result TEXT NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS result_runs_pair
                ON result_runs(study_id, solver_revision, scenario, variant, request_digest);
            CREATE TABLE IF NOT EXISTS result_evidence(
                id TEXT PRIMARY KEY, study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                kind TEXT NOT NULL, label TEXT NOT NULL, payload TEXT NOT NULL,
                inputs_digest TEXT NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS result_evidence_inputs ON result_evidence(study_id, kind, inputs_digest);
            CREATE TABLE IF NOT EXISTS result_knowledge(
                id TEXT PRIMARY KEY, study_id TEXT NOT NULL REFERENCES result_studies(id) ON DELETE CASCADE,
                paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE, method_id TEXT NOT NULL,
                review_id TEXT NOT NULL, applicability TEXT NOT NULL, boundary TEXT NOT NULL,
                summary TEXT NOT NULL, reviewer TEXT NOT NULL, created TEXT NOT NULL);
        ''')
        _migrate_run_outputs(c)


def _output_names(outputs):
    names = {}
    for key, value in outputs.items():
        try:
            names[key] = builtins.list(np.shape(np.asarray(value, dtype=float)))
        except (TypeError, ValueError, OverflowError):
            names[key] = None
    return names


_OUTPUT_CACHE = {}


def _run_outputs(rid):
    """Outputs of a passed run, read from its run directory (cached; runs are immutable)."""
    if rid not in _OUTPUT_CACHE:
        path = store.DATA / 'runs' / rid / 'result.json'
        try:
            outputs = runner.jsonable(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError) as exc:
            raise ValueError(f'运行 {rid} 的结果文件不可读：{exc}') from exc
        if len(_OUTPUT_CACHE) > 64:
            _OUTPUT_CACHE.clear()
        _OUTPUT_CACHE[rid] = outputs if isinstance(outputs, dict) else {}
    return _OUTPUT_CACHE[rid]


def _migrate_run_outputs(c):
    """Older rows kept full outputs in the database; move them out so listing runs stays cheap."""
    for row in c.execute("SELECT id,result FROM result_runs WHERE length(result)>200000").fetchall():
        result = store.decode(row['result'])
        outputs = result.pop('outputs', None)
        if outputs is None:
            continue
        path = store.DATA / 'runs' / row['id'] / 'result.json'
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(store.encode(outputs), encoding='utf-8')
        result['output_names'] = _output_names(outputs)
        c.execute('UPDATE result_runs SET result=? WHERE id=?', (store.encode(result), row['id']))


def _text(value, label, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ValueError(f'{label}必须是{"非空" if nonempty else ""}文本')
    return value


def _canonical_json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f'无法生成 JSON 摘要：{exc}') from exc


def _digest(value):
    return store.digest(_canonical_json(value).encode('utf-8'))


def _has_study_tables(c):
    # Process-only libraries can be opened by the reporting API before their first study.
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_studies'").fetchone() is not None


def _study(c, sid):
    row = c.execute('SELECT * FROM result_studies WHERE id=?', (sid,)).fetchone()
    if row is None:
        raise ValueError(f'未知研究：{sid}')
    return row


def _head(c, sid):
    return c.execute('''SELECT revision, document, digest FROM result_study_history
                        WHERE study_id=? ORDER BY revision DESC LIMIT 1''', (sid,)).fetchone()


def _check_revision(actual, expected):
    if type(expected) is not int or actual != expected:
        raise ValueError(f'研究版本冲突：当前版本为 {actual}，提交的版本为 {expected}')


def _confirmation(c, sid, digest):
    row = c.execute('''SELECT reviewer, opinion, created, digest FROM result_confirmations
                       WHERE study_id=? ORDER BY (digest=?) DESC, rowid DESC LIMIT 1''',
                    (sid, digest)).fetchone()
    if row is None:
        return None
    info = dict(row)
    info['current'] = info.pop('digest') == digest
    return info


def _view(c, sid):
    study = _study(c, sid)
    head = _head(c, sid)
    doc = store.decode(head['document']) if head else None
    digest = head['digest'] if head else None
    solver = _solver(c, sid)
    runs = _current_runs(c, sid, doc, solver, summaries=True) if doc and solver else {}
    return {**dict(study), 'revision': head['revision'] if head else 0, 'document': doc, 'digest': digest,
            'confirmation': _confirmation(c, sid, digest), 'derivation': _derivation_record(c, sid),
            'solver': solver, 'runs': [*runs.values()]}


def create(pid, title, actor):
    _text(title, '研究标题', True)
    _text(actor, '创建者')
    sid, now = store.uid(), store.now()
    with store.db() as c:
        if not _has_study_tables(c):
            init()
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM papers WHERE id=?', (pid,)).fetchone():
            raise ValueError(f'未知论文：{pid}')
        c.execute('INSERT INTO result_studies VALUES(?,?,?,?,?)', (sid, pid, title, now, now))
        return _view(c, sid)


def get(sid):
    with store.db() as c:
        c.execute('BEGIN')
        return _view(c, sid)


def list(pid):
    with store.db() as c:
        if not _has_study_tables(c):
            return []
        rows = c.execute('''
            SELECT s.id, s.title, s.updated, COALESCE(h.revision, 0) AS revision,
                EXISTS(SELECT 1 FROM result_confirmations f WHERE f.study_id=s.id AND f.digest=h.digest)
                    AS confirmed,
                COALESCE(json_extract(h.document, '$.model.name'), '') AS model_name,
                COALESCE(json_extract(h.document, '$.model.origin'), '') AS origin
            FROM result_studies s LEFT JOIN result_study_history h ON h.study_id=s.id
                AND h.revision=(SELECT MAX(revision) FROM result_study_history WHERE study_id=s.id)
            WHERE s.paper_id=? ORDER BY s.created DESC, s.rowid DESC''', (pid,))
        return [{**dict(row), 'confirmed': bool(row['confirmed'])} for row in rows]


def save(sid, doc, expected_revision, actor, reason):
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        study = _study(c, sid)
        head = _head(c, sid)
        _check_revision(head['revision'] if head else 0, expected_revision)
        _validate_study(c, study['paper_id'], doc)
        digest = _digest(doc)
        now = store.now()
        c.execute('INSERT INTO result_study_history VALUES(?,?,?,?,?,?,?)',
                  (sid, expected_revision + 1, store.encode(doc), digest,
                   _text(actor, '编辑者'), _text(reason, '修订原因'), now))
        c.execute('UPDATE result_studies SET updated=? WHERE id=?', (now, sid))
        return _view(c, sid)


def history(sid):
    with store.db() as c:
        return [dict(r) for r in c.execute('''SELECT revision, digest, actor, reason, created
                    FROM result_study_history WHERE study_id=? ORDER BY revision''', (sid,))]


def confirm(sid, revision, reviewer, opinion):
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _study(c, sid)
        head = _head(c, sid)
        if head is None:
            raise ValueError('请先保存研究文档')
        _check_revision(head['revision'], revision)
        c.execute('INSERT INTO result_confirmations VALUES(?,?,?,?,?,?)',
                  (sid, revision, head['digest'], _text(reviewer, '审核人', True),
                   _text(opinion, '确认意见'), store.now()))
        return _view(c, sid)


def delete(sid):
    with store.db() as c:
        if not c.execute('DELETE FROM result_studies WHERE id=?', (sid,)).rowcount:
            raise ValueError(f'未知研究：{sid}')


def current_digest(sid):
    with store.db() as c:
        if not _has_study_tables(c):
            return None
        row = c.execute('''SELECT digest FROM result_study_history WHERE study_id=?
                           ORDER BY revision DESC LIMIT 1''', (sid,)).fetchone()
        return row['digest'] if row else None


def evaluation_basis(doc, dimension_ids):
    """Project question cards onto the evaluation rubric, excluding study-only checks."""
    dimensions = [*dimension_ids]
    questions = []
    for card in doc['cards']:
        conclusions = [{k: item[k] for k in ('id', 'statement', 'weight', 'target', 'paper_ref')}
                       for item in card['conclusions']]
        questions.append({'id': card['question_id'], 'title': card['title'], 'core': card['core'],
                          'weight': card['weight'], 'dimensions': dimensions.copy(),
                          'description': f"研究对象：{card['object']}\n政策冲击：{card['shock']}",
                          'conclusions': conclusions})
    model = doc['model']
    return {'rubric': dict(doc['rubric']), 'mode': 'questions',
            'common': {'description': f"{model['name']}：{model['summary']}"},
            'questions': questions, 'residual_cases': [], 'traces': [], 'conclusion_checks': [],
            'notes': doc['notes']}


def review_basis(sid, revision):
    with store.db() as c:
        c.execute('BEGIN')
        if not _has_study_tables(c):
            raise ValueError(f'未知研究：{sid}')
        study = _study(c, sid)
        if type(revision) is not int or revision < 1:
            raise ValueError('研究版本必须是正整数')
        row = c.execute('''SELECT document, digest FROM result_study_history
                           WHERE study_id=? AND revision=?''', (sid, str(revision))).fetchone()
        if row is None:
            raise ValueError(f'未知研究版本：{revision}')
        doc = store.decode(row['document'])
        spec = doc['rubric']
        rubric = evaluation.rubric_get(spec['id'], spec['version'])
        confirmed = c.execute('SELECT 1 FROM result_confirmations WHERE study_id=? AND digest=? LIMIT 1',
                              (sid, row['digest'])).fetchone()
        return {'paper_id': study['paper_id'], 'basis': evaluation_basis(doc, [d['id'] for d in rubric['dimensions']]),
                'digest': row['digest'], 'confirmed': confirmed is not None}


_STUDY_ID = re.compile(r'[A-Za-z0-9_.-]{1,64}')
_INDICATOR_ID = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
_DATA_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_DATA_FUNCTIONS = {'exp', 'log', 'sqrt', 'abs', 'T', 'diag', 'sum', 'geomean'}


def _fields(record, path, *, texts=(), arrays=(), objects=()):
    if not isinstance(record, dict):
        raise ValueError(f'{path} 必须是对象')
    for key in texts:
        _text(record.get(key), f'{path}.{key}')
    for key in arrays:
        if not isinstance(record.get(key), builtins.list):
            raise ValueError(f'{path}.{key} 必须是列表')
    for key in objects:
        if not isinstance(record.get(key), dict):
            raise ValueError(f'{path}.{key} 必须是对象')


def _unique_name(value, seen, path, pattern=_STUDY_ID):
    _text(value, path, True)
    if pattern is not None and not pattern.fullmatch(value):
        raise ValueError(f'{path} 编号格式无效：{value}')
    if value in seen:
        raise ValueError(f'{path} 编号重复：{value}')
    seen.add(value)
    return value


def _finite_number(value, path):
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise ValueError(f'{path} 必须是有限数值')
    return value


def _weight_of(record, path):
    value = _finite_number(record.get('weight'), f'{path}.weight')
    if not 0 <= value <= 100:
        raise ValueError(f'{path}.weight 必须在 0 至 100 之间')
    return Fraction(str(value))


def _validate_input_asset(c, aid, pid, source_pid):
    _text(aid, 'input_assets', True)
    row = c.execute('SELECT * FROM assets WHERE id=?', (aid,)).fetchone()
    if not row or row['paper_id'] not in (pid, source_pid):
        raise ValueError(f'输入附件不存在或不属于本研究的论文：{aid}')
    if row['role'] == 'reference':
        raise ValueError('参考答案不能进入替代模型的运行目录')
    if row['role'] not in ('data', 'code'):
        raise ValueError(f'输入附件须为数据或代码：{aid}')
    return row


def _validate_model(c, pid, model):
    _fields(model, 'model', texts=('origin', 'name', 'summary', 'method_id', 'source_paper_id',
                                   'comparability_note'), arrays=('changes', 'input_assets'))
    _text(model['name'], 'model.name', True)
    mid, source_pid = model['method_id'], model['source_paper_id']
    if model['origin'] == 'library':
        if not c.execute('SELECT 1 FROM methods WHERE id=?', (mid,)).fetchone():
            raise ValueError(f'未知的库中方法：{mid}')
        if source_pid and not c.execute(
                'SELECT 1 FROM method_sources WHERE method_id=? AND paper_id=?', (mid, source_pid)).fetchone():
            raise ValueError(f'该论文不是所选方法的来源：{source_pid}')
    elif model['origin'] == 'new':
        if mid or source_pid:
            raise ValueError('新模型的 method_id 和 source_paper_id 必须为空')
    else:
        raise ValueError('模型来源须为 library 或 new')
    if not model['changes']:
        raise ValueError('至少需要一项模型变更')
    for change in model['changes']:
        _fields(change, 'changes', texts=('aspect', 'original', 'alternative', 'why'))
        if change['aspect'] not in ('preferences', 'technology', 'market', 'mobility', 'geography', 'trade', 'other'):
            raise ValueError(f'未知的模型变更类型：{change["aspect"]}')
        _text(change['alternative'], 'changes.alternative', True)
    for aid in model['input_assets']:
        _validate_input_asset(c, aid, pid, source_pid)


def _validate_sources(sources, kind, scenario_ids, variant_ids=()):
    if not sources and kind != 'residual':
        raise ValueError(f'{kind}.sources 至少需要一个来源')
    aliases = set()
    for source in sources:
        _fields(source, f'{kind}.sources')
        alias = _text(source.get('alias'), f'{kind}.alias')
        if alias or kind != 'residual':
            _unique_name(alias, aliases, f'{kind}.alias', _DATA_NAME)
        if kind == 'original':
            ref = _text(source.get('ref'), 'original.ref')
            if not ref.startswith(('asset:', 'run:')):
                raise ValueError('original.ref 须以 asset: 或 run: 开头')
        else:
            scene = _text(source.get('scenario'), f'{kind}.scenario')
            if scene not in scenario_ids:
                raise ValueError(f'{kind} 引用了未知情景：{scene}')
            if kind == 'residual':
                variant = _text(source.get('variant'), 'residual.variant')
                if variant and variant not in variant_ids:
                    raise ValueError(f'均衡检验引用了未知变体：{variant}')


def _validate_indicators(indicators, scenario_ids):
    ids = set()
    for row in indicators:
        _fields(row, 'indicators', texts=('id', 'label', 'unit', 'definition', 'comparability', 'note'))
        iid = _unique_name(row['id'], ids, 'indicators.id', _INDICATOR_ID)
        if row['comparability'] not in ('same', 'proxy', 'unavailable'):
            raise ValueError(f'{iid} 的可比性无效')
        for side in ('alt', 'original', 'paper_value'):
            if side not in row:
                raise ValueError(f'{iid} 缺少字段 {side}')
        if (row['alt'] is None) != (row['comparability'] == 'unavailable'):
            raise ValueError(f'{iid} 的 alt 仅在不可比时必须为空')
        for side in ('alt', 'original'):
            mapping = row[side]
            if mapping is None:
                continue
            _fields(mapping, f'{iid}.{side}', arrays=('sources',))
            _text(mapping.get('expr'), f'{iid}.{side}.expr', True)
            _validate_sources(mapping['sources'], side, scenario_ids)
            if side == 'original':
                _fields(mapping, f'{iid}.original', arrays=('define',))
                for definition in mapping['define']:
                    _fields(definition, 'define', texts=('name', 'expr'))
                    if not _DATA_NAME.fullmatch(definition['name']):
                        raise ValueError(f'{iid} 的变量名无效：{definition["name"]}')
                    _text(definition['expr'], f'{iid}.define.expr', True)
        if row['paper_value'] is not None:
            _fields(row['paper_value'], f'{iid}.paper_value', texts=('ref',))
            _finite_number(row['paper_value'].get('value'), f'{iid}.paper_value.value')
    return ids


def _validate_claims(claims, indicator_ids, cid):
    if not claims:
        raise ValueError(f'结论 {cid} 至少需要一项判断')
    names = set()
    for claim in claims:
        _fields(claim, 'claims', texts=('id', 'label', 'expr', 'expect', 'reduce'))
        key = _unique_name(claim['id'], names, f'{cid}.claims.id')
        if claim['expect'] not in ('positive', 'negative', 'nonnegative', 'nonpositive'):
            raise ValueError(f'{cid}.{key} 的预期方向无效')
        if claim['reduce'] not in ('all', 'share'):
            raise ValueError(f'{cid}.{key} 的判断方式无效')
        if claim['reduce'] == 'share' or 'min_share' in claim:
            if not 0 < _finite_number(claim.get('min_share'), 'min_share') <= 1:
                raise ValueError('min_share 必须大于 0 且不超过 1')
        if _finite_number(claim.get('tolerance', 0), 'tolerance') < 0:
            raise ValueError('tolerance 不能为负数')
        _text(claim.get('mask', ''), 'claims.mask')
        expr = _text(claim['expr'], f'{cid}.{key}.expr', True)
        try:
            tree = ast.parse(expr.strip(), mode='eval')
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f'{cid}.{key} 判断表达式无效：{exc}') from exc
        unknown = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} - indicator_ids - _DATA_FUNCTIONS
        if unknown:
            raise ValueError(f'{cid}.{key} 引用了未知指标：{", ".join(sorted(unknown))}')


def _validate_cards(cards, scenario_ids, indicator_ids):
    qids, cids = set(), set()
    total = 0
    for card in cards:
        _fields(card, 'cards', texts=('question_id', 'title', 'object', 'shock'),
                arrays=('scenarios', 'indicators', 'conclusions'))
        qid = _unique_name(card['question_id'], qids, 'cards.question_id', None)
        if type(card.get('core')) is not bool:
            raise ValueError(f'{qid}.core 必须为布尔值')
        total += _weight_of(card, qid)
        for field, ids in (('scenarios', scenario_ids), ('indicators', indicator_ids)):
            for item in card[field]:
                if _text(item, f'{qid}.{field}') not in ids:
                    raise ValueError(f'{qid}.{field} 引用了未知编号：{item}')
        subtotal = 0
        for conclusion in card['conclusions']:
            _fields(conclusion, 'conclusions', texts=('id', 'statement', 'target', 'paper_ref'), arrays=('claims',))
            cid = _unique_name(conclusion['id'], cids, 'conclusions.id')
            subtotal += _weight_of(conclusion, cid)
            if conclusion['target'] not in ('direction', 'direction_rank', 'value'):
                raise ValueError(f'{cid} 的判断目标无效')
            _validate_claims(conclusion['claims'], indicator_ids, cid)
        if card['conclusions'] and subtotal != 100:
            raise ValueError(f'{qid} 的结论权重总和必须为 100')
    if total != 100:
        raise ValueError('问题权重总和必须为 100')


def _validate_cases(cases, scenario_ids, variant_ids):
    case_ids = set()
    for case in cases:
        _fields(case, 'residual_cases', texts=('id', 'label'), arrays=('steps', 'bindings', 'masks', 'sources'),
                objects=('scalars', 'tolerance'))
        if 'results' in case:
            _fields(case, 'residual_cases', arrays=('results',))
        cid = _unique_name(case['id'], case_ids, 'residual_cases.id')
        for step_id in case['steps']:
            _text(step_id, f'{cid}.steps', True)
        for result in case.get('results', []):
            _fields(result, f'{cid}.results', texts=('step_id',))
            if type(result.get('result_index')) is not int or result['result_index'] < 0:
                raise ValueError(f'{cid}.result_index 必须为非负整数')
        for binding in case['bindings']:
            _fields(binding, f'{cid}.bindings', texts=('symbol', 'expr'))
            if 'axes' in binding:
                _fields(binding, f'{cid}.bindings', arrays=('axes',))
                for axis in binding['axes']:
                    _text(axis, f'{cid}.axes', True)
        for symbol, value in case['scalars'].items():
            _text(symbol, f'{cid}.scalars', True)
            _finite_number(value, f'{cid}.scalars.{symbol}')
        for mask in case['masks']:
            _fields(mask, f'{cid}.masks', texts=('index', 'expr'))
        if _finite_number(case['tolerance'].get('relative', 1e-6), f'{cid}.tolerance.relative') < 0:
            raise ValueError(f'{cid} 的相对误差容限不能为负数')
        _validate_sources(case['sources'], 'residual', scenario_ids, variant_ids)


def _validate_study(c, paper_id, doc):
    _fields(doc, '研究文档', texts=('notes',), arrays=('scenarios', 'variants', 'indicators', 'cards', 'residual_cases'),
            objects=('rubric', 'source', 'model'))
    rubric = doc['rubric']
    _fields(rubric, 'rubric', texts=('id',))
    if type(rubric.get('version')) is not int or rubric['version'] < 1:
        raise ValueError('rubric.version 必须为正整数')
    if not c.execute('SELECT 1 FROM evaluation_rubrics WHERE id=? AND version=?',
                     (rubric['id'], str(rubric['version']))).fetchone():
        raise ValueError(f'未知评分标准：{rubric["id"]} 版本 {rubric["version"]}')
    _fields(doc['source'], 'source', texts=('basis_digest',))
    revision = doc['source'].get('basis_revision')
    if type(revision) is not int or revision < 0:
        raise ValueError('source.basis_revision 必须为非负整数')
    _validate_model(c, paper_id, doc['model'])
    if not doc['scenarios']:
        raise ValueError('至少需要一个基准情景')
    all_ids = set()
    for key in ('scenarios', 'variants'):
        for item in doc[key]:
            _fields(item, key, texts=('id', 'label'), objects=('parameters',))
            _unique_name(item['id'], all_ids, f'{key}.id')
    scenario_ids = {row['id'] for row in doc['scenarios']}
    indicator_ids = _validate_indicators(doc['indicators'], scenario_ids)
    _validate_cards(doc['cards'], scenario_ids, indicator_ids)
    _validate_cases(doc['residual_cases'], scenario_ids, all_ids - scenario_ids)


def _alternative_gate(doc, report):
    blocking = [{field: issue[field] for field in ('code', 'step_id', 'message')}
                for issue in report['issues']]
    unreviewed = []
    for step_id, row in report['steps'].items():
        status = row['status']
        if status == 'needs_review':
            unreviewed.append(step_id)
        if status in ('invalid', 'failed'):
            blocking.append({'code': 'step_not_passed', 'step_id': step_id,
                             'message': f'{step_id} 未通过推导验证（{status}）'})
        if row['upstream_issue']:
            blocking.append({'code': 'upstream_issue', 'step_id': step_id,
                             'message': f'{step_id} 的上游推导有误'})
    if not any(step['type'] == 'equilibrium' for step in doc['steps']):
        blocking.append({'code': 'missing_equilibrium', 'step_id': '', 'message': '缺少均衡步骤'})
    uncovered = {issue['path'] for issue in report['issues'] if issue['code'] == 'uncovered_equation'}
    for i, eq in enumerate(doc['paper_equations']):
        label = eq['label']
        if (eq['in_scope'] and not report['equations'].get(label, {}).get('covered_by')
                and f'paper_equations[{i}].label' not in uncovered):
            blocking.append({'code': 'uncovered_equation', 'step_id': '', 'message': f'模型方程 {label} 未覆盖'})
    return {'passed': not blocking, 'blocking': blocking, 'unreviewed': unreviewed, 'counts': report['counts']}


def _derivation_record(c, sid):
    row = c.execute('''SELECT revision,document,digest,verification,actor,reason,created FROM result_derivations
                       WHERE study_id=? ORDER BY revision DESC LIMIT 1''', (sid,)).fetchone()
    if not row:
        return None
    record = dict(row)
    for key in ('document', 'verification'):
        record[key] = store.decode(record[key])
    record['gate'] = _alternative_gate(record['document'], record['verification'])
    return record


def derivation_get(sid):
    with store.db() as c:
        return _derivation_record(c, sid)


def _check_derivation_revision(c, sid, expected):
    _study(c, sid)
    actual = c.execute('SELECT COALESCE(MAX(revision),0) FROM result_derivations WHERE study_id=?',
                       (sid,)).fetchone()[0]
    _check_revision(actual, expected)


def derivation_save(sid, doc, expected_revision, actor, reason):
    _text(actor, 'actor')
    _text(reason, 'reason')
    with store.db() as c:
        _check_derivation_revision(c, sid, expected_revision)
    try:
        derivation._require_shape(doc, derivation.SCHEMA)
    except ValueError as exc:
        raise ValueError(f'推导文档格式错误：{exc}') from exc
    report = derivation.verify(doc, derivation.lemma_lookup)
    report['ignored_issues'] = [issue for issue in report['issues'] if issue['code'] == 'missing_evidence']
    if report['ignored_issues']:
        report['issues'] = [issue for issue in report['issues'] if issue['code'] != 'missing_evidence']
        # An ignored document-level assumption issue must not mark its descendants as invalid.
        derivation._summarize(doc, report)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _check_derivation_revision(c, sid, expected_revision)
        now = store.now()
        c.execute('''INSERT INTO result_derivations
                     (study_id,revision,document,digest,verification,actor,reason,created)
                     VALUES(?,?,?,?,?,?,?,?)''',
                  (sid, expected_revision + 1, store.encode(doc), report['digest'], store.encode(report), actor, reason, now))
        c.execute('UPDATE result_studies SET updated=? WHERE id=?', (now, sid))
        return _derivation_record(c, sid)


def derivation_patch(sid, changes, expected_revision, actor, reason):
    try:
        derivation._require_shape(changes, derivation.PATCH)
    except ValueError as exc:
        raise ValueError(f'推导修订格式错误：{exc}') from exc
    with store.db() as c:
        c.execute('BEGIN')
        _check_derivation_revision(c, sid, expected_revision)
        record = _derivation_record(c, sid)
    if record is None:
        raise ValueError('尚未保存替代模型推导')
    try:
        updated = derivation.apply_patch(record['document'], changes)
    except ValueError as exc:
        raise ValueError(f'推导修订无效：{exc}') from exc
    return derivation_save(sid, updated, expected_revision, actor, reason or changes['reason'])


# Solver versions and isolated runs

def _solver(c, sid):
    row = c.execute(
        'SELECT revision,code,digest,actor,reason,created FROM result_solvers '
        'WHERE study_id=? ORDER BY revision DESC LIMIT 1', (sid,)
    ).fetchone()
    return dict(row) if row else None


def solver_save(sid, code, actor, reason):
    _text(code, '求解器代码', nonempty=True)
    _text(actor, '操作者')
    _text(reason, '原因')
    try:
        module = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError(f'求解器 Python 语法无效：{exc}') from exc
    functions = [node for node in module.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == 'run']
    if not functions or not isinstance(functions[-1], ast.FunctionDef):
        raise ValueError('求解器须定义顶层函数 def run(request, workdir)')
    args = functions[-1].args
    if ([a.arg for a in (*args.posonlyargs, *args.args)] != ['request', 'workdir']
            or args.kwonlyargs or args.vararg or args.kwarg):
        raise ValueError('求解器的入口参数须为 run(request, workdir)')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _study(c, sid)
        last = _solver(c, sid)
        revision = last['revision'] + 1 if last else 1
        digest = store.digest(code.encode('utf-8'))
        now = store.now()
        c.execute('INSERT INTO result_solvers(study_id,revision,code,digest,actor,reason,created) '
                  'VALUES(?,?,?,?,?,?,?)', (sid, revision, code, digest, actor, reason, now))
        c.execute('UPDATE result_studies SET updated=? WHERE id=?', (now, sid))
        return _solver(c, sid)


def _requests(doc):
    requests = {}
    if doc:
        variants = [{'id': '', 'parameters': {}}, *doc['variants']]
        for scenario in doc['scenarios']:
            for variant in variants:
                pair = (scenario['id'], variant['id'])
                requests[pair] = {'scenario': pair[0], 'variant': pair[1],
                                  'parameters': {**scenario['parameters'], **variant['parameters']}}
    return requests


def _current_runs(c, sid, doc, solver, summaries=False):
    current = {}
    fields = ("json_extract(result, '$.error') AS error, json_extract(result, '$.output_names') AS output_names"
              if summaries else "result")
    if solver:
        for pair, request in _requests(doc).items():
            row = c.execute(
                f'SELECT id,scenario,variant,status,solver_revision,created,{fields} FROM result_runs '
                'WHERE study_id=? AND solver_revision=? AND scenario=? AND variant=? AND request_digest=? '
                'ORDER BY rowid DESC LIMIT 1',
                (sid, solver['revision'], *pair, _digest(request))
            ).fetchone()
            if row:
                record = dict(row)
                if summaries:
                    record['output_names'] = store.decode(record['output_names'], {}) or {}
                else:
                    result = store.decode(record.pop('result'))
                    record['error'] = result['error']
                    record['output_names'] = result.get('output_names', {})
                    if record['status'] == 'passed':
                        record['outputs'] = result['outputs'] if 'outputs' in result else _run_outputs(record['id'])
                current[pair] = record
    return current


def _run_context(c, sid):
    study = _study(c, sid)
    head = _head(c, sid)
    return study['paper_id'], store.decode(head['document']) if head else None, _solver(c, sid)


def current_runs(sid):
    with store.db() as c:
        c.execute('BEGIN')
        _, doc, solver = _run_context(c, sid)
        return _current_runs(c, sid, doc, solver)


def missing_runs(sid):
    with store.db() as c:
        c.execute('BEGIN')
        _, doc, solver = _run_context(c, sid)
        current = _current_runs(c, sid, doc, solver, summaries=True)
    return [pair for pair in _requests(doc) if current.get(pair, {}).get('status') != 'passed']


def _run_basename(name):
    # Interpret both path separators regardless of the host operating system.
    filename = PureWindowsPath(name).name
    reserved = (ntpath.isreserved(filename) if hasattr(ntpath, 'isreserved')
                else PureWindowsPath(filename).is_reserved())
    if (not filename or filename in ('.', '..') or filename.rstrip(' .') != filename
            or reserved
            or any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in filename)):
        raise ValueError(f'运行输入文件名无效：{name}')
    return filename


def _copy_inputs(root, pid, model):
    data_dir = root / 'data'
    data_dir.mkdir()
    with store.db() as c:
        # Keep asset ownership and roles stable until the admitted bytes have been staged.
        c.execute('BEGIN IMMEDIATE')
        assets = [_validate_input_asset(c, aid, pid, model['source_paper_id'])
                  for aid in dict.fromkeys(model['input_assets'])]
        names = {asset['id']: _run_basename(asset['name']) for asset in assets}
        counts = Counter(name.casefold() for name in names.values())
        used = {name.casefold() for name in names.values() if counts[name.casefold()] == 1}
        for asset in assets:
            aid = asset['id']
            filename = names[aid]
            if counts[filename.casefold()] > 1:
                filename = f'{aid}_{filename}'
                while filename.casefold() in used:
                    filename = f'{aid}_{filename}'
                used.add(filename.casefold())
            destination = (data_dir / filename).resolve()
            if destination.parent != data_dir.resolve():
                raise ValueError('运行输入文件必须位于数据目录')
            with store.file_path(asset['path']).open('rb') as source:
                content = source.read(store.MAX_FILE + 1)
            if len(content) > store.MAX_FILE or store.digest(content) != asset['sha256']:
                raise ValueError(f'附件内容与登记摘要不符：{asset["name"]}')
            destination.write_bytes(content)


def _default_executor(root, command, env, timeout):
    return sandbox_runtime.Command(root).execute(command, env, timeout)


# This entry point is sent to the executor. Only the isolated process imports the solver.
_RUN_HOST = (
    "import sys,json;from pathlib import Path;sys.path.insert(0,str(Path.cwd()));"
    "from tool import run;v=run(json.loads(Path('request.json').read_text(encoding='utf-8')),Path.cwd());"
    "Path('result.json').write_text(json.dumps(v,allow_nan=False),encoding='utf-8')"
)


def _execute_run(root, pid, model, solver, request, executor, timeout):
    result = {'error': '', 'stdout': '', 'stderr': ''}
    try:
        root.mkdir(parents=True)
        _copy_inputs(root, pid, model)
        (root / 'tool.py').write_text(solver['code'], encoding='utf-8')
        (root / 'request.json').write_text(_canonical_json(request), encoding='utf-8')
        env = {name: value for name, value in os.environ.items()
               if not any(s in name.upper() for s in ('API_KEY', 'TOKEN', 'SECRET', 'PASSWORD'))}
        response = executor(root, [sys.executable, '-I', '-c', _RUN_HOST], env, timeout)
        result['stdout'] = (response.get('stdout') or '')[-4000:]
        result['stderr'] = (response.get('stderr') or '')[-4000:]
        if response['exitCode'] != 0:
            raise ValueError(f"求解器退出码 {response['exitCode']}：{result['stderr'] or result['stdout']}")
        output = root / 'result.json'
        if output.resolve() != output or not output.is_file():
            raise ValueError('运行目录中缺少有效的 result.json')
        outputs = runner.jsonable(json.loads(output.read_text(encoding='utf-8')))
        if not isinstance(outputs, dict):
            raise ValueError('求解器的结果必须是 JSON 对象')
        # Outputs can be large (n×n matrices); they stay in the run directory, the database keeps names and shapes.
        result['output_names'] = _output_names(outputs)
        return 'passed', dict(result, outputs=outputs)
    except Exception as exc:
        result['error'] = f'求解器运行失败：{exc}'
        return 'failed', result


def run(sid, pairs=None, executor=None, timeout=900, progress=None):
    with store.db() as c:
        c.execute('BEGIN')
        pid, doc, solver = _run_context(c, sid)
    if not doc or not solver:
        raise ValueError('请先保存研究文档和求解器')
    requests = _requests(doc)
    if pairs is None:
        selected = requests.keys()
    else:
        if not isinstance(pairs, builtins.list):
            raise ValueError('运行组合必须是场景和变体组成的列表')
        selected = []
        for pair in pairs:
            if (not isinstance(pair, (builtins.list, tuple)) or len(pair) != 2
                    or not all(isinstance(part, str) for part in pair) or tuple(pair) not in requests):
                raise ValueError(f'未知的场景或变体组合：{pair}')
            selected.append(tuple(pair))
    executor = _default_executor if executor is None else executor
    records = []
    for scenario, variant in selected:
        if progress:
            progress(f'运行替代模型：{scenario}（{variant or "基准参数"}）')
        request = requests[scenario, variant]
        rid = store.uid()
        root = store.DATA / 'runs' / rid
        status, result = _execute_run(root, pid, doc['model'], solver, request, executor, timeout)
        now = store.now()
        with store.db() as c:
            c.execute('BEGIN IMMEDIATE')
            _study(c, sid)
            stored = {k: v for k, v in result.items() if k != 'outputs'}
            c.execute('INSERT INTO result_runs(id,study_id,scenario,variant,solver_revision,solver_digest,'
                      'request_digest,request,status,result,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                      (rid, sid, scenario, variant, solver['revision'], solver['digest'], _digest(request),
                       _canonical_json(request), status, store.encode(stored), now))
        record = {'id': rid, 'scenario': scenario, 'variant': variant, 'status': status,
                  'solver_revision': solver['revision'], 'created': now, 'error': result['error']}
        if status == 'passed':
            record['outputs'] = result['outputs']
        records.append(record)
    return records



_EVIDENCE_KINDS = ('provenance', 'residual', 'indicator_compare', 'robustness', 'code_map')


def _evidence_kind(kind):
    if kind not in _EVIDENCE_KINDS:
        raise ValueError(f'无效的研究证据类型：{kind}')


def _plain(value):
    """NumPy scalars/arrays → plain JSON values (newer NumPy returns np.int64 where older returned int)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (builtins.list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, np.ndarray):
        return _plain(value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    return value


def _insert_evidence(c, sid, kind, label, content, inputs_digest):
    eid = store.uid()
    c.execute('''INSERT INTO result_evidence(id,study_id,kind,label,payload,inputs_digest,created)
                 VALUES(?,?,?,?,?,?,?)''', (eid, sid, kind, label, content, inputs_digest, store.now()))
    return eid


def evidence_save(sid, kind, label, payload, inputs_digest):
    _evidence_kind(kind)
    _text(label, '证据标签')
    _text(inputs_digest, '输入摘要')
    try:
        content = store.encode(_plain(payload))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f'证据内容必须是有效的 JSON：{exc}') from exc
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _study(c, sid)
        return _insert_evidence(c, sid, kind, label, content, inputs_digest)


def _evidence_rows(c, sid, kind=None):
    query = 'SELECT id,kind,label,payload,inputs_digest,created FROM result_evidence WHERE study_id=?'
    args = [sid]
    if kind is not None:
        _evidence_kind(kind)
        query += ' AND kind=?'
        args.append(kind)
    return [{**dict(row), 'payload': store.decode(row['payload'])}
            for row in c.execute(query + ' ORDER BY created DESC,rowid DESC', args)]


def evidence_list(sid, kind=None):
    with store.db() as c:
        return _evidence_rows(c, sid, kind)


def _code_map_inputs(chain, solver):
    steps = {}
    if chain:
        doc = chain['document']
        digests = derivation.step_digests(doc)
        steps = {step['id']: digests[step['id']] for step in doc['steps']
                 if step['type'] in ('equilibrium', 'algorithm', 'counterfactual')}
    return _digest({'steps': steps, 'solver': solver['digest'] if solver else None})


def code_map_digest(sid):
    with store.db() as c:
        c.execute('BEGIN')
        _study(c, sid)
        return _code_map_inputs(_derivation_record(c, sid), _solver(c, sid))


def _provenance(c, pid, model, solver):
    checks = []
    def check(key, label, status, detail):
        checks.append(dict(id=key, label=label, status=status, detail=detail))

    mid = model['method_id']
    if model['origin'] == 'library':
        method = c.execute('SELECT identity FROM methods WHERE id=?', (mid,)).fetchone()
        linked = c.execute('''SELECT m.id,m.identity FROM methods m JOIN method_sources s
                              ON s.method_id=m.id WHERE s.paper_id=?''', (pid,)).fetchall()
        check('not_source_method', '方法来源', 'pass' if method and all(r['id'] != mid for r in linked) else 'fail',
              '核对方法是否存在并独立于本论文的方法')
        check('distinct_identity', '模型身份', 'pass' if method and all(r['identity'] != method[0] for r in linked) else 'fail',
              '与本论文全部方法的身份摘要比较')
    else:
        check('not_source_method', '方法来源', 'na', '新建模型')
        check('distinct_identity', '模型身份', 'na', '新建模型')

    source_pid = model['source_paper_id']
    if source_pid and model['origin'] == 'library':
        passed = derivation.gate(source_pid)['passed']
        check('source_gate', '来源论文推导门槛', 'pass' if passed else 'warn', source_pid)
    else:
        check('source_gate', '来源论文推导门槛', 'na', '没有指定来源论文')
    aspects = [change['aspect'] for change in model['changes'] if change['aspect'] != 'other']
    check('structural_change', '结构变更', 'pass' if aspects else 'fail', '、'.join(aspects) or '缺少明确的结构变更')

    invalid = []
    for aid in model['input_assets']:
        row = c.execute('SELECT paper_id,role FROM assets WHERE id=?', (aid,)).fetchone()
        if not row or row['paper_id'] not in (pid, source_pid) or row['role'] not in ('data', 'code'):
            invalid.append(aid)
    check('inputs', '运行输入', 'fail' if invalid else 'pass', '、'.join(invalid) or '全部输入均为允许的附件')
    code = solver['code'] if solver else ''
    names = [r['name'] for r in c.execute("SELECT name FROM assets WHERE paper_id=? AND role='reference' ORDER BY id", (pid,))
             if r['name'] in code]
    check('no_reference_names', '参考答案文件名', 'warn' if names else 'pass', '、'.join(names) or '未发现参考答案文件名')
    return {'status': 'fail' if any(ch['status'] == 'fail' for ch in checks) else 'pass',
            'origin': model['origin'], 'method_id': mid, 'checks': checks}


def _original_source(c, pid, ref, load_data):
    """Fingerprint and read the same source, with run decoding as in evaluation_agent._source_data."""
    if ref.startswith('run:'):
        row = c.execute('SELECT result,fingerprint,updated FROM runs WHERE id=? AND paper_id=?',
                        (ref[4:], pid)).fetchone()
        if not row:
            return None, ValueError(f'找不到本论文的运行：{ref}')
        digest = [row['fingerprint'], row['updated'], _digest(row['result'])]
        if not load_data:
            return digest, None
        try:
            outputs = store.decode(row['result']).get('outputs') or {}
            data = {}
            for key, value in outputs.items():
                try:
                    array = np.asarray(value, dtype=float)
                except (ValueError, TypeError, OverflowError):
                    continue
                if array.size:
                    data[key] = np.squeeze(array)
            return digest, data
        except (AttributeError, ValueError, TypeError) as exc:
            return digest, ValueError(f'无法读取原模型运行 {ref}：{exc}')

    row = c.execute('SELECT path,sha256 FROM assets WHERE id=? AND paper_id=?', (ref[6:], pid)).fetchone()
    if not row:
        return None, ValueError(f'找不到本论文的数据附件：{ref}')
    signature = [row['path'], row['sha256'], None]
    try:
        path = store.file_path(row['path'])
        with path.open('rb') as stream:
            signature[2] = hashlib.file_digest(stream, 'sha256').hexdigest()
        if signature[2] != row['sha256']:
            raise ValueError('附件内容与登记的摘要不一致')
        return signature, equilibrium_check.load(path) if load_data else None
    except (OSError, ValueError) as exc:
        return signature, ValueError(f'无法读取原模型附件 {ref}：{exc}')


class _EvidenceInputs:
    """Read the saved model, solver and matching runs in one SQLite read transaction."""
    def __init__(self, c, sid, load_data=False):
        self.pid = _study(c, sid)['paper_id']
        head = _head(c, sid)
        self.doc = store.decode(head['document']) if head else None
        self.chain = _derivation_record(c, sid)
        self.solver = _solver(c, sid)
        self.runs = _current_runs(c, sid, self.doc, self.solver, summaries=not load_data) if head and self.solver else {}
        self.base = [head['digest'] if head else None, self.chain['digest'] if self.chain else None,
                     self.solver['digest'] if self.solver else None]
        self.digests = {'code_map': _code_map_inputs(self.chain, self.solver)}
        self.residual_digests = {}
        if not head:
            return
        self.provenance = _provenance(c, self.pid, self.doc['model'], self.solver)
        self.digests['provenance'] = _digest([self.base, self.provenance])
        for case in self.doc['residual_cases']:
            pairs = {(s['scenario'], s['variant']) for s in case['sources']}
            self.residual_digests[case['id']] = _digest([self.base, case['id'], self.run_keys(pairs)])
        scenarios = {s['scenario'] for i in self.doc['indicators'] if i['alt'] for s in i['alt']['sources']}
        refs = {s['ref'] for i in self.doc['indicators'] if i['original'] for s in i['original']['sources']}
        sources, self.original_data = {}, {}
        for ref in refs:
            sources[ref], self.original_data[ref] = _original_source(c, self.pid, ref, load_data)
        baseline = self.run_keys((scenario, '') for scenario in scenarios)
        self.digests['indicator_compare'] = _digest([self.base, baseline, sources])
        if self.doc['variants']:
            variants = self.run_keys((scenario, v['id']) for scenario in scenarios for v in self.doc['variants'])
            self.digests['robustness'] = _digest([self.base, baseline, variants])

    def run_keys(self, pairs):
        keys = []
        for pair in sorted(pairs):
            record = self.runs.get(pair)
            keys.append([*pair, record['id'] if record else None, record['status'] if record else None])
        return keys

    def run_data(self, sources, variant=''):
        data = {}
        for source in sources:
            pair = (source['scenario'], source['variant'] if variant is None else variant)
            record = self.runs.get(pair)
            if not record or record['status'] != 'passed':
                raise ValueError(f'缺少运行：{pair[0]}（{pair[1] or "基准参数"}）')
            prefix = source['alias'] + '.' if source['alias'] else ''
            for key, value in record['outputs'].items():
                name = prefix + key
                if name in data:
                    raise ValueError(f'运行数据名称重复：{name}')
                data[name] = value
        return data


def _residual(inputs, case):
    try:
        data = inputs.run_data(case['sources'], variant=None)
        if not inputs.chain:
            raise ValueError('尚无替代模型推导链，无法代入方程')
        spec = {k: v for k, v in case.items() if k != 'sources'}
        return equilibrium_check.evaluate(inputs.chain['document'], spec, data)
    except (ValueError, OSError) as exc:
        return {'case_id': case['id'], 'label': case['label'], 'status': 'error',
                'errors': [str(exc)], 'results': [], 'counts': {}}


def _indicator_side(side, source_data, original=False):
    if side is None:
        return None, None
    summary = dict(value=None, size=0, min=None, max=None, error='')
    try:
        data = source_data(side['sources'])
        if original:
            for definition in side.get('define', []):
                data[definition['name']] = equilibrium_check.data_eval(definition['expr'], data)
        value = equilibrium_check.data_eval(side['expr'], data)
        summary['size'] = int(value.size)
        if not np.isfinite(value).all():
            summary['error'] = '指标包含非有限数值'
            # The claim's mask determines which entries require a finite value.
            return summary, value
        if value.size:
            summary.update(min=float(value.min()), max=float(value.max()))
        if value.ndim == 0:
            summary['value'] = float(value)
        return summary, value
    except (ValueError, OSError, OverflowError) as exc:
        summary['error'] = f'指标计算失败：{exc}'
        return summary, None


def _claim_indicators(claims):
    names = set()
    for claim in claims:
        for expr in (claim['expr'], claim.get('mask')):
            if not expr:
                continue
            try:
                tree = ast.parse(expr.strip(), mode='eval')
            except (SyntaxError, ValueError, RecursionError):
                continue  # conclusion_check reports the malformed expression.
            functions = {n.func for n in ast.walk(tree) if isinstance(n, ast.Call)}
            names.update(n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n not in functions)
    return names


def _check_conclusions(doc, values, original=False):
    configured = {i['id'] for i in doc['indicators'] if i['original'] is not None}
    reports = {}
    for card in doc['cards']:
        for conclusion in card['conclusions']:
            cid = conclusion['id']
            claims = conclusion['claims']
            if original and not _claim_indicators(claims) <= configured:
                reports[cid] = None
                continue
            spec = {'id': cid, 'conclusion_id': cid, 'label': conclusion['statement'], 'define': [], 'claims': claims}
            reports[cid] = equilibrium_check.conclusion_check(spec, values)
    return reports


def _indicator_reports(inputs):
    doc = inputs.doc
    def original_data(sources):
        data = {}
        for source in sources:
            values = inputs.original_data[source['ref']]
            if isinstance(values, ValueError):
                raise values
            data.update({source['alias'] + '.' + key: value for key, value in values.items()})
        return data

    rows, alt_values, original_values = [], {}, {}
    for indicator in doc['indicators']:
        iid = indicator['id']
        alt, value = _indicator_side(indicator['alt'], inputs.run_data)
        if value is not None:
            alt_values[iid] = value
        original, value = _indicator_side(indicator['original'], original_data, original=True)
        if value is not None:
            original_values[iid] = value
        ratio = sign_agree = None
        if alt and original and alt['value'] is not None and original['value'] is not None:
            a, b = alt['value'], original['value']
            sign_agree = bool(np.sign(a) == np.sign(b))
            if b:
                quotient = a / b
                ratio = quotient if math.isfinite(quotient) else None
        row = {k: indicator[k] for k in ('id', 'label', 'unit', 'comparability', 'paper_value')}
        rows.append(dict(row, alt=alt, original=original, ratio=ratio, sign_agree=sign_agree))

    baseline = _check_conclusions(doc, alt_values)
    originals = _check_conclusions(doc, original_values, original=True)
    conclusions = []
    for card in doc['cards']:
        for conclusion in card['conclusions']:
            cid = conclusion['id']
            alt, original = baseline[cid], originals[cid]
            agree = None if original is None else (alt['status'] != 'error' and original['status'] == alt['status'])
            conclusions.append(dict(conclusion_id=cid, question_id=card['question_id'], alt=alt,
                                    original=original, agree=agree))
    return {'indicators': rows, 'conclusions': conclusions}, {cid: r['status'] for cid, r in baseline.items()}


def _robustness(inputs, baseline):
    variants = []
    for variant in inputs.doc['variants']:
        values = {}
        def data(sources):
            return inputs.run_data(sources, variant['id'])
        for indicator in inputs.doc['indicators']:
            _, value = _indicator_side(indicator['alt'], data)
            if value is not None:
                values[indicator['id']] = value
        statuses = {cid: r['status'] for cid, r in _check_conclusions(inputs.doc, values).items()}
        variants.append(dict(id=variant['id'], label=variant['label'], conclusions=statuses))
    rows = []
    for cid in baseline:
        holds = sum(v['conclusions'][cid] == 'consistent' for v in variants)
        rows.append(dict(conclusion_id=cid, holds=holds, total=len(variants), share=holds / len(variants)))
    return dict(baseline=baseline, variants=variants, conclusions=rows)


def compute_evidence(sid, progress=None):
    with store.db() as c:
        c.execute('BEGIN')
        inputs = _EvidenceInputs(c, sid, load_data=True)
    if not inputs.doc:
        raise ValueError('请先保存研究文档')
    records = [('provenance', '模型来源与结构变更', inputs.provenance, inputs.digests['provenance'])]
    for case in inputs.doc['residual_cases']:
        if progress:
            progress('均衡残差：' + case['label'])
        records.append(('residual', case['label'], _residual(inputs, case), inputs.residual_digests[case['id']]))
    if progress:
        progress('计算模型间指标与结论')
    comparison, baseline = _indicator_reports(inputs)
    records.append(('indicator_compare', '跨模型指标与结论', comparison, inputs.digests['indicator_compare']))
    if inputs.doc['variants']:
        if progress:
            progress('计算敏感性变体的结论')
        records.append(('robustness', '敏感性检验', _robustness(inputs, baseline), inputs.digests['robustness']))
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _study(c, sid)
        return [_insert_evidence(c, sid, kind, label, store.encode(_plain(payload)), digest)
                for kind, label, payload, digest in records]


def _current_evidence(inputs, rows):
    out = {'provenance': None, 'residual': [], 'indicator_compare': None, 'robustness': None, 'code_map': None}
    cases = {case['id']: dict(spec_id=case['id'], label=case['label'], evidence=None, stale=False)
             for case in inputs.doc['residual_cases']} if inputs.doc else {}
    for row in rows:
        kind = row['kind']
        if kind == 'residual':
            cid = row['payload'].get('case_id') if isinstance(row['payload'], dict) else None
            entry = cases.get(cid) if isinstance(cid, str) else None
            if entry and entry['evidence'] is None:
                if row['inputs_digest'] == inputs.residual_digests[cid]:
                    entry.update(evidence=row, stale=False)
                else:
                    entry['stale'] = True
        elif kind in inputs.digests and not out[kind] and row['inputs_digest'] == inputs.digests[kind]:
            out[kind] = row
    out['residual'] = [*cases.values()]
    return out


def current_evidence(sid):
    with store.db() as c:
        c.execute('BEGIN')
        return _current_evidence(_EvidenceInputs(c, sid), _evidence_rows(c, sid))


def gates(sid):
    with store.db() as c:
        c.execute('BEGIN')
        inputs = _EvidenceInputs(c, sid)
        evidence = _current_evidence(inputs, _evidence_rows(c, sid))

    def residual_passes(entry):
        row = entry['evidence']
        if row is None:
            return False
        payload = row['payload']
        results = payload.get('results')
        return payload.get('status') == 'pass' or (payload.get('status') == 'partial'
            and isinstance(results, builtins.list)
            and any(isinstance(r, dict) and r.get('status') == 'pass' for r in results))

    provenance = evidence['provenance']
    cases = evidence['residual']
    return {'non_original': bool(provenance and isinstance(provenance['payload'], dict)
                                 and provenance['payload'].get('status') == 'pass'),
            'alt_derivation': bool(inputs.chain and inputs.chain['gate']['passed']),
            'alt_residuals': all(residual_passes(entry) for entry in cases) if cases else None,
            'runs': bool(inputs.doc and all(inputs.runs.get((s['id'], ''), {}).get('status') == 'passed'
                                            for s in inputs.doc['scenarios']))}


def state_digest(sid):
    with store.db() as c:
        c.execute('BEGIN')
        _study(c, sid)
        head = _head(c, sid)
        chain = c.execute('SELECT digest FROM result_derivations WHERE study_id=? ORDER BY revision DESC LIMIT 1',
                          (sid,)).fetchone()
        solver = c.execute('SELECT digest,revision FROM result_solvers WHERE study_id=? ORDER BY revision DESC LIMIT 1',
                           (sid,)).fetchone()
        base = [head['digest'] if head else None, chain['digest'] if chain else None, solver['digest'] if solver else None]
        runs = _current_runs(c, sid, store.decode(head['document']), solver, summaries=True) if head and solver else {}
        run_keys = [[*pair, row['id'], row['status']] for pair, row in sorted(runs.items())]
        ids = [r[0] for r in c.execute('SELECT id FROM result_evidence WHERE study_id=? ORDER BY id', (sid,))]
        return _digest([base, run_keys, ids])


def knowledge_save(sid, review_id, applicability, boundary, summary, reviewer):
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        study = _study(c, sid)
        head = _head(c, sid)
        method_id = store.decode(head['document'])['model']['method_id'] if head else ''
        kid = store.uid()
        c.execute('INSERT INTO result_knowledge VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (kid, sid, study['paper_id'], method_id, _text(review_id, '评审编号'),
                   _text(applicability, '适用范围'), _text(boundary, '适用边界'),
                   _text(summary, '结论摘要'), _text(reviewer, '审核人', True), store.now()))
        return kid


def knowledge_list(paper_id=None, method_id=None):
    filters = {k: v for k, v in [('paper_id', paper_id), ('method_id', method_id)] if v is not None}
    where = ' WHERE ' + ' AND '.join(k + '=?' for k in filters) if filters else ''
    with store.db() as c:
        if not _has_study_tables(c):
            return []
        rows = c.execute('SELECT * FROM result_knowledge' + where + ' ORDER BY created DESC, rowid DESC',
                         tuple(filters.values()))
        return [dict(row) for row in rows]
