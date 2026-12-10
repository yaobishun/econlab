"""Structured derivation chains, their verification reports, and the global lemma library."""
import copy
import json
import keyword
import re
from collections import Counter, defaultdict
from functools import lru_cache

import derivation_verifier as verifier
import store


def _object(**properties):
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


def _array(items):return {'type':'array','items':items}
def _enum(*values):return {'type':'string','enum':list(values)}


_STR={'type':'string'}
_INT={'type':'integer'}
_STRINGS=_array(_STR)
_ORIGIN=_enum('paper_explicit','paper_implicit','ai_supplement')
_REF=_object(page=_INT,quote=_STR,asset_id=_STR)
_EVIDENCE=_array(_REF)
_EQ=_object(lhs=_STR,rhs=_STR)
_EQS=_array(_EQ)
_SYMBOL=_object(name={'type':'string','description':'合法的内部标识符，例如 H；下标只填入 indices，例如 ["n"]。不要把 H[n] 写成 name。'},latex=_STR,meaning=_STR,
    role=_enum('parameter','exogenous','endogenous','definition','multiplier','index','size','variable','function','constant'),
    domain=_enum('positive','nonnegative','real','unit_interval','gt_one','positive_integer'),
    indices=_STRINGS,range=_STR,section=_STR,note=_STR)
_ASSUMPTION=_object(id=_STR,category=_enum('agents','preferences','technology','markets','mobility','other'),
    statement=_STR,latex=_STR,formulas=_EQS,origin=_ORIGIN,evidence=_EVIDENCE)
_PAPER_EQUATION=_object(label=_STR,section=_STR,latex=_STR,in_scope={'type':'boolean'},evidence=_EVIDENCE)
_CHECK=_object(kind=_enum('identity','numeric','solve','optimization','homogeneity'),result_index=_INT,
    use=_array(_object(step=_STR,direction=_enum('forward','reverse'))),solve_from=_STRINGS,unknowns=_STRINGS,
    sizes=_array(_object(symbol=_STR,value=_INT)),objective=_STR,sense=_enum('max','min',''),
    constraints=_STRINGS,choice_variables=_STRINGS,multipliers=_STRINGS,solution=_EQS,expression=_STR,
    scaled=_STRINGS,degree=_STR,note=_STR)
_DETAIL=_object(defines=_STRINGS,objective_latex=_STR,choice_variables=_STRINGS,constraints_latex=_STRINGS,
    lagrangian_latex=_STR,focs_latex=_STRINGS,multiplier_elimination_latex=_STRINGS,solution_latex=_STR,
    lemma_id=_STR,lemma_revision=_INT,generalization=_STR,unknowns=_STRINGS,equations=_STRINGS,numeraire=_STR,
    existence_conditions_latex=_STRINGS,why_numeric=_STR,iteration_latex=_STRINGS,damping=_STR,stopping_rule=_STR,
    hat_definitions_latex=_STRINGS,welfare_cross_check=_STR)
STEP=_object(id=_STR,section=_STR,type=_enum('definition','optimization','algebra','lemma_instance','equilibrium','algorithm','counterfactual'),
    title=_STR,premises=_STRINGS,paper_equation=_STR,origin=_ORIGIN,evidence=_EVIDENCE,operation=_STR,explanation=_STR,
    intermediate_latex=_STRINGS,result_latex=_STR,results=_EQS,checks=_array(_CHECK),uncheckable_reason=_STR,detail=_DETAIL)
_COMMON=dict(symbols=_array(_SYMBOL),assumptions=_array(_ASSUMPTION),steps=_array(STEP),notes=_STR)
SCHEMA=_object(scope=_object(sections=_STRINGS,notes=_STR),paper_equations=_array(_PAPER_EQUATION),**_COMMON)
LEMMA_SCHEMA=_object(name=_STR,statement=_STR,statement_latex=_STR,applicability=_STR,**_COMMON)
PATCH=_object(steps_update=_array(STEP),steps_add=_array(STEP),steps_remove=_STRINGS,
    symbols_upsert=_array(_SYMBOL),symbols_remove=_STRINGS,assumptions_upsert=_array(_ASSUMPTION),
    assumptions_remove=_STRINGS,paper_equations_upsert=_array(_PAPER_EQUATION),reason=_STR)


# Bump when validation or status rules change so stored chains are re-checked (cached math is reused).
RULES='p1.3'


def _issue(code,step_id,path,message):
    location=f'{step_id} {path}' if step_id else path
    return {'code':code,'severity':'error','step_id':step_id,'path':path,'message':f'{location}: {code}: {message}'}


def _shape_issues(value,schema,path='$',sid=''):
    kind=schema['type']
    types={'string':str,'integer':int,'boolean':bool,'object':dict,'array':list}
    if type(value) is not types[kind]:
        yield _issue('schema_shape',sid,path,f'expected {kind}')
    elif kind=='object':
        if schema is STEP and isinstance(value.get('id'),str):sid=value['id']
        properties=schema['properties']
        # Records returned by get() carry catalog.check_evidence's provenance.
        # On a subsequent save these references are rechecked against the original PDF.
        if schema is _REF and 'verification' in value and 'paper_id' in value:
            properties={**properties,'verification':_enum('visual','text'),'paper_id':_STR}
            if 'asset_id' not in value:properties.pop('asset_id')
        for key,child in properties.items():
            child_path=f'{path}.{key}'
            if key not in value:yield _issue('missing_field',sid,child_path,'required key is missing')
            else:yield from _shape_issues(value[key],child,child_path,sid)
        for key in value.keys()-properties.keys():
            yield _issue('schema_shape',sid,f'{path}.{key}','unexpected key')
    elif kind=='array':
        for i,item in enumerate(value):yield from _shape_issues(item,schema['items'],f'{path}[{i}]',sid)
    elif 'enum' in schema and value not in schema['enum']:
        yield _issue('schema_shape',sid,path,f'expected one of {schema["enum"]}, got {value!r}')


def _require_shape(value,schema):
    problem=next(_shape_issues(value,schema),None)
    if problem:raise ValueError(problem['message'])


def _dependency_groups(doc):
    """Strongly connected step groups in premise-first order, including malformed cycles."""
    ids={s['id'] for s in doc['steps']}
    parents={s['id']:[p for p in s['premises'] if p in ids] for s in doc['steps']}
    children=defaultdict(list)
    for sid,premises in parents.items():
        for p in premises:children[p].append(sid)
    # Kosaraju, using explicit stacks for long chains.
    seen=set()
    postorder=[]
    for sid in parents:
        if sid in seen:continue
        stack=[(sid,False)]
        while stack:
            node,finished=stack.pop()
            if finished:
                postorder.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node,True))
                stack.extend((child,False) for child in children[node] if child not in seen)
    seen.clear()
    groups=[]
    for sid in reversed(postorder):
        if sid in seen:continue
        group=[]
        stack=[sid]
        seen.add(sid)
        while stack:
            node=stack.pop()
            group.append(node)
            for p in parents[node]:
                if p not in seen:
                    stack.append(p)
                    seen.add(p)
        groups.append(group)
    return groups


def _grounding(doc):
    assumptions={a['id'] for a in doc['assumptions']}
    steps={s['id']:s for s in doc['steps']}
    grounded={}
    cyclic=set()
    for group in _dependency_groups(doc):
        sid=group[0]
        step=steps[sid]
        if len(group)>1 or sid in step['premises']:
            cyclic.update(group)
            grounded.update((key,False) for key in group)
        elif step['premises']:
            grounded[sid]=all(p in assumptions or grounded.get(p,False) for p in step['premises'])
        else:
            grounded[sid]=step['type'] in ('definition','lemma_instance')
    return grounded,cyclic


def _coverage(doc,grounded):
    result={e['label']:{'covered_by':'','grounded':False} for e in doc.get('paper_equations',[])}
    for s in doc['steps']:
        entry=result.get(s['paper_equation'])
        if entry is not None and (not entry['covered_by'] or not entry['grounded']):
            entry.update(covered_by=s['id'],grounded=grounded[s['id']])
    return result


def _formula_fields(source):
    """Expression paths and their text. Indexed base names are valid scaling targets."""
    field='results' if 'results' in source else 'formulas'
    for i,eq in enumerate(source[field]):
        for side in ('lhs','rhs'):yield f'{field}[{i}].{side}',eq[side]
    for i,check in enumerate(source.get('checks',[])):
        prefix=f'checks[{i}].'
        for field in ('objective','expression','degree'):
            if check[field]:yield prefix+field,check[field]
        for field in ('constraints','choice_variables','multipliers','unknowns','scaled'):
            for j,expr in enumerate(check[field]):yield f'{prefix}{field}[{j}]',expr
        for j,eq in enumerate(check['solution']):
            for side in ('lhs','rhs'):yield f'{prefix}solution[{j}].{side}',eq[side]


def _inspect_field(path,expr,symbols):
    if '.scaled[' in path and expr in symbols:return {expr},set()
    return verifier.inspect_expression(expr,symbols)


def _formula_issues(source,symbols,path,sid):
    free={}
    for field,expr in _formula_fields(source):
        try:
            _,indices=_inspect_field(field,expr,symbols)
        except verifier.ExpressionError as exc:
            yield _issue(exc.code,sid,path+'.'+field,str(exc))
            continue
        if field.startswith(('results[','formulas[')):
            eq_path,side=field.rsplit('.',1)
            if side=='lhs':free[eq_path]=indices
            else:
                lhs=free.get(eq_path,set())
                # A scalar "defined" by an indexed expression (`K = f(x[i])`) silently claims f is the same
                # for every i. Proved steps and reviewed assumptions may state such "for all i" equalities
                # (e.g. utility equalisation); unchecked definitions may not.
                if (indices and lhs and indices!=lhs) or (indices-lhs and source.get('type')=='definition'):
                    yield _issue('index_mismatch',sid,path+'.'+eq_path,
                        f'free indices {sorted(lhs)} on lhs and {sorted(indices)} on rhs')


def _required_fields(step,path):
    kind=step['type']
    detail=step['detail']
    required={
        'optimization':['detail.objective_latex','detail.choice_variables','detail.constraints_latex','detail.lagrangian_latex',
                        'detail.focs_latex','detail.solution_latex','results'],
        'algebra':['operation','results'],
        'lemma_instance':['detail.lemma_id','detail.generalization','results'],
        'equilibrium':['detail.unknowns','detail.equations','detail.numeraire','detail.existence_conditions_latex'],
        'algorithm':['detail.why_numeric','detail.iteration_latex','detail.stopping_rule'],
        'counterfactual':['detail.hat_definitions_latex','results'],
    }.get(kind,[])
    if kind=='definition' and not detail['defines']:required.append('results')
    if kind in ('algebra','lemma_instance','counterfactual') and not step['checks']:required.append('uncheckable_reason')
    if kind=='optimization' and detail['constraints_latex']!=['none']:required.append('detail.multiplier_elimination_latex')
    for field in required:
        target=detail[field.split('.')[1]] if field.startswith('detail.') else step[field]
        if not target or isinstance(target,str) and not target.strip() or isinstance(target,list) and any(
                isinstance(x,str) and not x.strip() for x in target):
            yield _issue('missing_field',step['id'],path+'.'+field,f'{kind} requires {field}')
    if kind=='optimization':
        choices=detail['choice_variables']
        if detail['focs_latex'] and len(detail['focs_latex'])<len(choices):
            yield _issue('missing_field',step['id'],path+'.detail.focs_latex','provide at least one FOC per choice variable')
        if not any(c['kind']=='optimization' and c['choice_variables']==choices for c in step['checks']):
            yield _issue('missing_field',step['id'],path+'.checks','optimization check must cover the declared choice variables')
    if kind=='lemma_instance' and detail['lemma_revision']<1:
        yield _issue('missing_field',step['id'],path+'.detail.lemma_revision','an approved positive revision is required')


def _unchecked_results(step):
    """Result indices no check proves. An optimization check proves every result."""
    if any(c['kind']=='optimization' for c in step['checks']):return []
    proved={c['result_index'] for c in step['checks'] if c['kind'] in ('identity','numeric','solve')}
    return [i for i in range(len(step['results'])) if i not in proved]


_PLAIN_LHS=re.compile(r'\s*([A-Za-z_]\w*)\s*(\[\s*[A-Za-z_]\w*(\s*,\s*[A-Za-z_]\w*)*\s*\])?\s*$')


def _declared(step):
    """A definition is accepted without review only if each result names one defined symbol
    exactly once on its lhs (pure naming, a conservative extension), or it is a paper-stated
    condition that is not itself a target equation. Constraints such as `profit = 0` or
    `HM + HR = H` written inside an AI-supplied definition need human review."""
    if step['type']!='definition' or step['checks'] or step['uncheckable_reason']:return False
    defines=set(step['detail']['defines'])
    names=[(_PLAIN_LHS.match(eq['lhs']) or [None,None])[1] for eq in step['results']]
    own=bool(defines) and all(n in defines for n in names) and len(names)==len(set(names))
    return own or (step['origin']!='ai_supplement' and not step['paper_equation'])


def _check_issues(step,symbols,path):
    sid=step['id']
    if step['type'] in ('optimization','algebra','lemma_instance','counterfactual') and step['checks'] and not step['uncheckable_reason']:
        missing=_unchecked_results(step)
        if missing:yield _issue('unchecked_result',sid,path+'.checks',f'results {missing} are not proved by any identity/numeric/solve check; add checks or explain in uncheckable_reason')
    for i,check in enumerate(step['checks']):
        base=f'{path}.checks[{i}]'
        sources=[(f'use[{j}].step',u['step']) for j,u in enumerate(check['use'])]
        sources.extend((f'solve_from[{j}]',p) for j,p in enumerate(check['solve_from']))
        for field,source in sources:
            if source not in step['premises']:
                yield _issue('use_not_premise',sid,base+'.'+field,f'{source!r} must be a direct premise')
        ri=check['result_index']
        if ri < -1 or ri>=len(step['results']) or (ri==-1 and check['kind'] in ('identity','numeric','solve')):
            yield _issue('check_error',sid,base+'.result_index',f'{ri} does not identify a result for this check')
        values=set()
        for j,entry in enumerate(check['sizes']):
            name=entry['symbol']
            if name not in symbols or symbols[name]['role']!='size' or entry['value']<2 or name in values:
                # A range of one hides swapped indices (pi[n,i] vs pi[i,n]); probes need at least two.
                yield _issue('check_error',sid,f'{base}.sizes[{j}]','expected a unique declared size of at least 2')
            values.add(name)


def _schema_for(doc):
    return LEMMA_SCHEMA if isinstance(doc,dict) and 'scope' not in doc and 'name' in doc else SCHEMA


def validate(doc,lemma_lookup=None):
    schema=_schema_for(doc)
    return list(_shape_issues(doc,schema)) or _validate_content(doc,lemma_lookup,schema is LEMMA_SCHEMA)


def _validate_content(doc,lemma_lookup,lemma):
    issues=[]
    symbols={s['name']:s for s in doc['symbols']}
    symbol_counts=Counter(s['name'] for s in doc['symbols'])
    for i,symbol in enumerate(doc['symbols']):
        path=f'symbols[{i}]'
        name=symbol['name']
        if not name.isidentifier() or keyword.iskeyword(name) or '__' in name:
            issues.append(_issue('parse_error','',path+'.name',f'invalid symbol name {name!r}'))
        if symbol_counts[name]>1:issues.append(_issue('redefined_symbol','',path+'.name',f'duplicate declaration for {name!r}'))
        if symbol['role']!='function':
            for j,index in enumerate(symbol['indices']):
                if symbols.get(index,{}).get('role')!='index':
                    issues.append(_issue('undeclared_symbol','',f'{path}.indices[{j}]',f'{index!r} must be a declared index'))
        size=symbol['range']
        if size and (symbol['role']!='index' or symbols.get(size,{}).get('role')!='size'):
            issues.append(_issue('undeclared_symbol','',path+'.range','only indices may reference a declared size'))
    steps=doc['steps']
    step_ids={s['id'] for s in steps}
    ids=Counter(s['id'] for s in [*doc['assumptions'],*steps])
    grounded,cyclic=_grounding(doc)
    labels={e['label'] for e in doc.get('paper_equations',[])}
    defines={}
    for table in ('assumptions','steps'):
        for i,source in enumerate(doc[table]):
            path=f'{table}[{i}]'
            key=source['id']
            sid=key if table=='steps' else ''
            if not key.strip():issues.append(_issue('missing_field',sid,path+'.id','id must be non-empty'))
            if ids[key]>1:issues.append(_issue('duplicate_id',sid,path+'.id',f'duplicate id {key!r}'))
            if not lemma and source['origin']=='paper_explicit' and not source['evidence']:
                issues.append(_issue('missing_evidence',sid,path+'.evidence',f'{key!r} needs paper evidence'))
            issues.extend(_formula_issues(source,symbols,path,sid))
            if table=='assumptions':continue
            issues.extend(_required_fields(source,path))
            issues.extend(_check_issues(source,symbols,path))
            for j,p in enumerate(source['premises']):
                if p not in ids:issues.append(_issue('unknown_premise',sid,f'{path}.premises[{j}]',f'unknown premise {p!r}'))
            if sid in cyclic:issues.append(_issue('cycle',sid,path+'.premises','step lies on a premise cycle'))
            if not grounded[sid]:issues.append(_issue('ungrounded',sid,path+'.premises','step has no complete path to grounded premises'))
            label=source['paper_equation']
            if label and label not in labels:issues.append(_issue('unknown_equation',sid,path+'.paper_equation',f'unknown label {label!r}'))
            detail=source['detail']
            for j,name in enumerate(detail['defines']):
                field=f'{path}.detail.defines[{j}]'
                if name not in symbols:issues.append(_issue('undeclared_symbol',sid,field,f'undeclared definition {name!r}'))
                if name in defines:issues.append(_issue('redefined_symbol',sid,field,f'{name!r} is already defined by {defines[name]!r}'))
                defines[name]=sid
            if source['type']=='equilibrium':
                for j,p in enumerate(detail['equations']):
                    if p not in step_ids or p not in source['premises']:
                        issues.append(_issue('use_not_premise',sid,f'{path}.detail.equations[{j}]',f'{p!r} must be a direct step premise'))
            if source['type']=='lemma_instance':
                name,revision=detail['lemma_id'],detail['lemma_revision']
                if lemma or not lemma_lookup or lemma_lookup(name,revision) is None:
                    reason='lemmas may not contain lemma instances' if lemma else f'{name!r} is not approved at revision {revision}'
                    issues.append(_issue('lemma_unapproved',sid,path+'.detail.lemma_id',reason))
    equations=_coverage(doc,grounded)
    for i,e in enumerate(doc.get('paper_equations',[])):
        path=f'paper_equations[{i}]'
        if not e['evidence']:issues.append(_issue('missing_evidence','',path+'.evidence',f'{e["label"]!r} needs paper evidence'))
        if e['in_scope'] and not equations[e['label']]['grounded']:
            issues.append(_issue('uncovered_equation','',path+'.label',f'{e["label"]!r} has no grounded derivation'))
    sections={s['section'] for s in steps}
    for i,section in enumerate(doc.get('scope',{}).get('sections',[])):
        if section not in sections:issues.append(_issue('empty_section','',f'scope.sections[{i}]',f'section {section!r} has no steps'))
    return issues


def _digest(value):
    return store.digest(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode())


def _source_digest(source,symbols):
    detail=source.get('detail',{})
    names=set(detail.get('defines',[]))
    for field,expr in _formula_fields(source):
        try:
            refs,_=_inspect_field(field,expr,symbols)
            names.update(refs)
        except verifier.ExpressionError:
            names.update(re.findall(r'[^\W\d]\w*',expr))
    for field in ('unknowns','choice_variables'):
        for expr in detail.get(field,[]):names.update(re.findall(r'[^\W\d]\w*',expr))
    for check in source.get('checks',[]):names.update(s['symbol'] for s in check['sizes'])
    # The declared index and its range can change the numeric enumeration implicitly.
    pending=list(names)
    while pending:
        sym=symbols.get(pending.pop())
        if sym is None:continue
        refs=[] if sym['role']=='function' else sym['indices']
        for linked in [*refs,sym['range']]:
            if linked in symbols and linked not in names:
                names.add(linked)
                pending.append(linked)
    return _digest([source,[symbols[n] for n in sorted(names) if n in symbols]])


def step_digests(doc):
    symbols={s['name']:s for s in doc['symbols']}
    steps={s['id']:s for s in doc['steps']}
    local={sid:_source_digest(s,symbols) for sid,s in steps.items()}
    known={a['id']:_source_digest(a,symbols) for a in doc['assumptions']}
    result={}
    for group in _dependency_groups(doc):
        members=set(group)
        payload=[]
        for sid in sorted(group):
            # Edges within a cycle use their id. Hash the whole cyclic group together
            # so even an invalid draft can be edited and revisioned deterministically.
            premises=[(p,'cycle' if p in members else known.get(p,'unknown')) for p in steps[sid]['premises']]
            payload.append([sid,local[sid],premises])
        group_digest=_digest(payload)
        for sid in group:
            result[sid]=known[sid]=group_digest if len(group)==1 else _digest([sid,group_digest])
    return result


# Verification and persistence

_CACHE_TABLE = '''CREATE TABLE IF NOT EXISTS derivation_check_cache(
    digest TEXT NOT NULL, version TEXT NOT NULL, checks TEXT NOT NULL, PRIMARY KEY(digest,version))'''


def init():
    from pathlib import Path

    store.init()
    with store.db() as c:
        c.execute(_CACHE_TABLE)
        c.executescript('''
        CREATE TABLE IF NOT EXISTS derivation_chains(
            paper_id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
            document TEXT NOT NULL, digest TEXT NOT NULL, verification TEXT NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS derivation_history(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
            document TEXT NOT NULL, digest TEXT NOT NULL, verification TEXT NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(paper_id,revision));
        CREATE TABLE IF NOT EXISTS derivation_reviews(
            paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE, step_id TEXT NOT NULL,
            digest TEXT NOT NULL, revision INTEGER NOT NULL, reviewer TEXT NOT NULL, decision TEXT NOT NULL,
            opinion TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(paper_id,step_id,digest));
        CREATE TABLE IF NOT EXISTS lemmas(
            lemma_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, document TEXT NOT NULL, digest TEXT NOT NULL,
            verification TEXT NOT NULL, status TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS lemma_history(
            lemma_id TEXT NOT NULL REFERENCES lemmas(lemma_id), revision INTEGER NOT NULL,
            document TEXT NOT NULL, digest TEXT NOT NULL, verification TEXT NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(lemma_id,revision));
        CREATE TABLE IF NOT EXISTS lemma_approvals(
            lemma_id TEXT NOT NULL REFERENCES lemmas(lemma_id), revision INTEGER NOT NULL, digest TEXT NOT NULL,
            reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(lemma_id,revision,digest));
        ''')
        existing={row[0] for row in c.execute('SELECT lemma_id FROM lemmas')}
    seeds=store.decode(Path(__file__).with_name('lemmas_seed.json').read_text(encoding='utf-8'))
    for lemma_id, doc in seeds.items():
        if lemma_id in existing:
            # A corrected seed replaces an untouched, unapproved seed lemma; anything a researcher edited or approved stays.
            with store.db() as c:
                row=c.execute('SELECT revision,document,status FROM lemmas WHERE lemma_id=?',(lemma_id,)).fetchone()
                actors={r[0] for r in c.execute('SELECT actor FROM lemma_history WHERE lemma_id=?',(lemma_id,))}
            if row['status']!='approved' and actors=={'EconLab'} and store.decode(row['document'])!=doc:
                lemma_save(lemma_id,doc,row['revision'],'EconLab','Seed library update')
        if lemma_id not in existing:
            report=_seed_report(verifier.VERSION, store.encode(doc))
            with store.db() as c:
                c.execute('BEGIN IMMEDIATE')
                if not c.execute('SELECT 1 FROM lemmas WHERE lemma_id=?',(lemma_id,)).fetchone():
                    _write_lemma(c,lemma_id,doc,1,report,'EconLab','Seed library')
                    _cache_steps(c,report['steps'].values(),verifier.VERSION)


@lru_cache(maxsize=3)
def _seed_report(version, encoded):
    # Each new library gets the same verified, revision-one seed for this verifier build.
    return verify(store.decode(encoded),use_cache=False)


def _cache_steps(c, steps, version):
    c.executemany('INSERT OR REPLACE INTO derivation_check_cache(digest,version,checks) VALUES(?,?,?)',
                  [(s['digest'],version,store.encode(s['checks'])) for s in steps])


def _read_cache(digests):
    store.init()
    with store.db() as c:
        c.execute(_CACHE_TABLE)
        result={}
        for digest in set(digests):
            row=c.execute('SELECT checks FROM derivation_check_cache WHERE digest=? AND version=?',
                          (digest,verifier.VERSION)).fetchone()
            if row:result[digest]=store.decode(row[0])
    return result


def _machine_status(step, issues, checks):
    if issues:return 'invalid'
    statuses={check['status'] for check in checks}
    if 'fail' in statuses:return 'failed'
    if statuses=={'pass'}:return 'needs_review' if _unchecked_results(step) else 'verified'
    if not checks and _declared(step):return 'declared'
    return 'needs_review'


def _summarize(doc, report):
    steps=report['steps']
    by_id={step['id']:step for step in doc['steps']}
    invalid_assumptions=set()
    for issue in report['issues']:
        match=re.match(r'assumptions\[(\d+)\]',issue['path'])
        if match:invalid_assumptions.add(doc['assumptions'][int(match[1])]['id'])
    for sid,entry in steps.items():
        entry['status']=_machine_status(by_id[sid],entry['issues'],entry['checks'])
    for group in _dependency_groups(doc):
        upstream=any(p in invalid_assumptions or p in steps and (steps[p]['status'] in ('failed','invalid') or steps[p]['upstream_issue'])
                     for sid in group for p in by_id[sid]['premises'])
        for sid in group:steps[sid]['upstream_issue']=upstream
    report['counts']=dict(Counter(s['status'] for s in steps.values()))


def verify(doc, lemma_lookup=None, use_cache=True):
    import time
    started=time.monotonic()
    schema=_schema_for(doc)
    issues=list(_shape_issues(doc,schema))
    if issues:
        return {'verifier_version':verifier.VERSION,'digest':_digest(doc),'issues':issues,
                'steps':{},'equations':{},'counts':{}}
    issues=_validate_content(doc,lemma_lookup,schema is LEMMA_SCHEMA)
    digests=step_digests(doc)
    cache=_read_cache(digests.values()) if use_cache else {}
    by_step={}
    for issue in issues:by_step.setdefault(issue['step_id'],[]).append(issue)
    steps={}
    pending=[]
    fresh=[]
    for step in doc['steps']:
        sid=step['id']
        if sid in steps:continue  # duplicate_id is already a structural issue
        digest=digests[sid]
        entry=steps[sid]={'digest':digest,'issues':by_step.get(sid,[]),'checks':[],
                          'cached':False,'upstream_issue':False}
        # Approval may change independently of these mathematical checks.
        if any(i['code']!='lemma_unapproved' for i in entry['issues']):continue
        if digest in cache:
            entry.update(cached=True,checks=cache[digest])
        else:
            fresh.append(entry)
            pending.extend((sid,i) for i in range(len(step['checks'])))

    if pending:
        remaining=max(0,300-(time.monotonic()-started))
        for sid,check in verifier.run_checks(doc,pending,document_timeout=remaining):
            steps[sid]['checks'].append(check)
    positions={step['id']:index for index,step in enumerate(doc['steps'])}
    for sid,entry in steps.items():
        for check in entry['checks']:
            if check['status']=='error':
                path=f"steps[{positions[sid]}].checks[{check['index']}]"
                entry['issues'].append(_issue('check_error',sid,path,check['message']))
    if use_cache and fresh:
        with store.db() as c:_cache_steps(c,fresh,verifier.VERSION)
    grounded,_=_grounding(doc)
    report={'verifier_version':verifier.VERSION,'rules':RULES,'digest':_digest(doc),'issues':by_step.get('',[]),
            'steps':steps,'equations':_coverage(doc,grounded)}
    _summarize(doc,report)
    return report


def _revision(c, table, key, identifier, expected):
    row=c.execute(f'SELECT revision FROM {table} WHERE {key}=?',(identifier,)).fetchone()
    _check_revision(identifier,row[0] if row else 0,expected)


def _check_revision(identifier, actual, expected):
    if type(expected) is not int or actual!=expected:
        raise ValueError(f'{identifier} expected_revision revision_mismatch: current {actual}, supplied {expected}')


def save(pid, doc, expected_revision, actor, reason):
    import catalog
    from derivation_symbols import guard_symbol_removals
    with store.db() as c:
        _revision(c,'derivation_chains','paper_id',pid,expected_revision)
        if not c.execute('SELECT 1 FROM papers WHERE id=?',(pid,)).fetchone():
            raise ValueError(f'{pid} paper_id unknown_paper')
        previous=c.execute('SELECT document FROM derivation_chains WHERE paper_id=?',(pid,)).fetchone()
    _require_shape(doc,SCHEMA)
    doc=copy.deepcopy(doc)
    if previous:guard_symbol_removals(store.decode(previous[0]),doc)
    for name in ('paper_equations','assumptions','steps'):
        for i,item in enumerate(doc[name]):
            try:item['evidence']=catalog.check_evidence(pid,item['evidence'],True)
            except ValueError as exc:
                raise ValueError(f"{item.get('id',item.get('label'))} {name}[{i}].evidence invalid_evidence: {exc}") from exc
    report=verify(doc,lemma_lookup)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _revision(c,'derivation_chains','paper_id',pid,expected_revision)
        if not c.execute('SELECT 1 FROM papers WHERE id=?',(pid,)).fetchone():
            raise ValueError(f'{pid} paper_id unknown_paper')
        _refresh_approvals(c,doc,report)
        data=(pid,expected_revision+1,store.encode(doc),report['digest'],store.encode(report),actor,reason,store.now())
        c.execute('''INSERT INTO derivation_chains VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET
            revision=excluded.revision, document=excluded.document, digest=excluded.digest,
            verification=excluded.verification, actor=excluded.actor, reason=excluded.reason, updated=excluded.updated''',data)
        c.execute('INSERT INTO derivation_history VALUES(?,?,?,?,?,?,?,?)',data)
        return _record(c,pid)


def history(pid):
    with store.db() as c:
        return [dict(r) for r in c.execute('''SELECT revision,digest,actor,reason,created FROM derivation_history
            WHERE paper_id=? ORDER BY revision''',(pid,))]


def apply_patch(doc, changes):
    """Return a revised copy; omitted operations make no changes."""
    if not isinstance(changes,dict):_require_shape(changes,PATCH)
    defaults={field:[] for field in PATCH['properties'] if field!='reason'}
    _require_shape({'reason':'',**defaults,**changes},PATCH)
    before=doc
    doc=copy.deepcopy(doc)
    for name,key in (('steps','id'),('symbols','name'),('assumptions','id'),('paper_equations','label')):
        items=doc[name]
        targets=set()
        for operation in ('update','add','upsert','remove'):
            field=f'{name}_{operation}'
            for item in changes.get(field,[]):
                target=item if operation=='remove' else item[key]
                if target in targets:raise ValueError(f'{target} {field} duplicate_patch_target')
                targets.add(target)
                matches=[i for i,row in enumerate(items) if row[key]==target]
                if operation in ('update','remove') and not matches:
                    raise ValueError(f'{target} {field} unknown_patch_target')
                if operation=='add' and matches:raise ValueError(f'{target} {field} existing_patch_target')
                if operation=='remove':
                    for i in reversed(matches):del items[i]
                elif len(matches)>1:raise ValueError(f'{target} {field} ambiguous_patch_target')
                elif matches:items[matches[0]]=copy.deepcopy(item)
                else:items.append(copy.deepcopy(item))
    from derivation_symbols import guard_symbol_removals
    guard_symbol_removals(before,doc)
    return doc


def patch(pid, changes, expected_revision, actor, reason):
    _require_shape(changes,PATCH)
    current=get(pid)
    _check_revision(pid,current['revision'] if current else 0,expected_revision)
    if current is None:raise ValueError(f'{pid} paper_id missing_derivation')
    doc=apply_patch(current['document'],changes)
    return save(pid,doc,expected_revision,actor,reason or changes['reason'])


_APPROVED = '''SELECT l.document FROM lemmas l JOIN lemma_approvals a
    ON a.lemma_id=l.lemma_id AND a.revision=l.revision AND a.digest=l.digest
    WHERE l.lemma_id=? AND l.revision=? AND l.status='approved' '''


def _refresh_approvals(c, doc, report):
    """An approval can expire while a paper revision and its cached math stay current."""
    changed=False
    for i,step in enumerate(doc['steps']):
        if step['type']!='lemma_instance':continue
        sid=step['id']
        entry=report['steps'][sid]
        name=step['detail']['lemma_id']
        revision=step['detail']['lemma_revision']
        approved=c.execute(_APPROVED,(name,revision)).fetchone() is not None
        flagged=any(e['code']=='lemma_unapproved' for e in entry['issues'])
        if approved==flagged:
            changed=True
            entry['issues']=[e for e in entry['issues'] if e['code']!='lemma_unapproved']
            if not approved:
                entry['issues'].append(_issue('lemma_unapproved',sid,f'steps[{i}].detail.lemma_id',
                                              f'{name!r} is not approved at revision {revision}'))
    if changed:_summarize(doc,report)


def _assumption_digests(doc):
    symbols={s['name']:s for s in doc['symbols']}
    return {a['id']:_source_digest(a,symbols) for a in doc['assumptions'] if a['origin']=='ai_supplement' and a['formulas']}


def _record(c,pid):
    row=c.execute('SELECT * FROM derivation_chains WHERE paper_id=?',(pid,)).fetchone()
    if not row:return None
    record=dict(row)
    doc=record['document']=store.decode(row['document'])
    report=record['verification']=store.decode(row['verification'])
    _refresh_approvals(c,doc,report)
    reviews={(r['step_id'],r['digest']):dict(r) for r in c.execute(
        'SELECT step_id,digest,revision,reviewer,decision,opinion,created FROM derivation_reviews WHERE paper_id=?',(pid,))}
    blocking=list(report['issues'])
    positions={s['id']:i for i,s in enumerate(doc['steps'])}
    for sid,entry in report['steps'].items():
        review=reviews.get((sid,entry['digest']))
        status=entry['status']
        if status=='needs_review' and review:
            status={'accept':'reviewed','reject':'rejected'}[review['decision']]
        entry.update(effective_status=status,review=review)
        if status in ('verified','declared','reviewed'):continue
        path=f'steps[{positions[sid]}]'
        causes=entry['issues']
        check=next((v for v in entry['checks'] if v['status']=='fail'),None)
        if check is None:check=next((v for v in entry['checks'] if v['status']!='pass'),None)
        if causes:
            path,reason=causes[0]['path'],causes[0]['message']
        elif check:
            path+=f".checks[{check['index']}]"
            reason=check['message']
            if check['counterexample'] and 'counterexample' not in reason:reason+=' '+store.encode(check['counterexample'])
        elif review:reason=review['opinion']
        else:reason=doc['steps'][positions[sid]]['uncheckable_reason'] or 'human review required'
        blocking.append(_issue('step_not_passed',sid,path,f'{status}: {reason}'))
    # An AI-supplied assumption with formulas is a free axiom for every later check: a human must accept it.
    record['assumption_reviews']={}
    for aid,digest in _assumption_digests(doc).items():
        review=reviews.get((aid,digest))
        record['assumption_reviews'][aid]={'digest':digest,'review':review}
        if not review or review['decision']!='accept':
            state='rejected' if review else 'needs_review'
            blocking.append(_issue('assumption_review',aid,'assumptions',f"{state}: AI-supplied assumption with formulas must be accepted by a researcher"+(f": {review['opinion']}" if review else '')))
    counts=Counter(s['effective_status'] for s in report['steps'].values())
    record['gate']={'passed':not blocking,'blocking':blocking,'counts':dict(counts),
                    'revision':record['revision'],'digest':record['digest']}
    import process_analysis
    process_analysis.extend_gate(c,record)
    return record


def get(pid):
    with store.db() as c:
        c.execute('BEGIN')
        return _record(c,pid)


def gate(pid):
    record=get(pid)
    if record:return record['gate']
    return {'passed':False,'blocking':[_issue('missing_derivation','','steps','no derivation has been saved')],
            'counts':{},'revision':0,'digest':''}


def review_step(pid, step_id, revision, reviewer, decision, opinion):
    if decision not in ('accept','reject'):raise ValueError(f'{step_id} decision invalid_review: expected accept or reject')
    for field,value in (('reviewer',reviewer),('opinion',opinion)):
        if not isinstance(value,str) or not value.strip():raise ValueError(f'{step_id} {field} missing_field')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _revision(c,'derivation_chains','paper_id',pid,revision)
        record=_record(c,pid)
        assumption=record and record['assumption_reviews'].get(step_id)
        entry=record and record['verification']['steps'].get(step_id)
        if assumption:digest=assumption['digest']
        elif not entry:raise ValueError(f'{step_id} step_id unknown_step')
        elif entry['status']!='needs_review':
            raise ValueError(f"{step_id} status invalid_review: machine status is {entry['status']}")
        else:digest=entry['digest']
        review=dict(step_id=step_id,digest=digest,revision=revision,reviewer=reviewer,
                    decision=decision,opinion=opinion,created=store.now())
        c.execute('''INSERT OR REPLACE INTO derivation_reviews
            VALUES(:paper_id,:step_id,:digest,:revision,:reviewer,:decision,:opinion,:created)''',dict(paper_id=pid,**review))
        return review


def feedback(pid):
    record=get(pid)
    if record is None:return [{'step_id':'','issues':gate(pid)['blocking']}]
    titles={step['id']:step['title'] for step in record['document']['steps']}
    report=record['verification']
    items=[{'step_id':'','issues':report['issues']}] if report['issues'] else []
    for blocker in record['gate']['blocking']:
        sid=blocker['step_id']
        if sid and sid not in report['steps']:
            items.append({'step_id':sid,'title':'assumption','status':'needs_review' if 'needs_review' in blocker['message'] else 'rejected','issues':[blocker],'checks':[]})
        elif sid:
            entry=report['steps'][sid]
            items.append({'step_id':sid,'title':titles[sid],'status':entry['effective_status'],
                          'issues':entry['issues'] or [blocker],'checks':[c for c in entry['checks'] if c['status']!='pass']})
    return items


_STATUS_ZH={'verified':'机器核验通过','declared':'定义 / 原文条件','needs_review':'待人工审核','reviewed':'人工审核通过',
    'rejected':'人工审核退回','failed':'核验失败','invalid':'结构不合格'}
_TYPE_ZH={'definition':'定义','optimization':'最优化','algebra':'代数变换','lemma_instance':'引理实例化',
    'equilibrium':'均衡系统','algorithm':'求解算法','counterfactual':'反事实'}
_ORIGIN_ZH={'paper_explicit':'原文条件','paper_implicit':'原文隐含','ai_supplement':'AI 补充'}
_CHECK_ZH={'identity':'恒等式','numeric':'数值探针','solve':'解方程','optimization':'一阶条件','homogeneity':'齐次性'}
_CHECK_STATUS_ZH={'pass':'通过','fail':'不成立','inconclusive':'无法判定','error':'检查出错'}
_METHOD_ZH={'symbolic':'符号运算','numeric':'随机数值','worker':'核验进程'}


def _bare_latex(latex):
    r"""Strip delimiters agents often include ($…$, $$…$$, \[…\], \(…\)) and a trailing full stop."""
    text=(latex or '').strip()
    for _ in range(3):
        m=re.fullmatch(r'\$\$(.*)\$\$\.?|\$(.*)\$\.?|\\\[(.*)\\\]\.?|\\\((.*)\\\)\.?',text,re.S)
        if not m:break
        text=next(g for g in m.groups() if g is not None).strip()
    return re.sub(r'[.。]$','',text)


def _natural(sid):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)',sid)]


def render_markdown(record):
    """Expert-readable derivation document: every step with status, formulas and check results."""
    import process_analysis
    companion=process_analysis.get(record['paper_id'],record) if record.get('paper_id') else None
    if companion and companion['current']:
        return '\n'.join(['# 模型与过程复现','',f"推导第 {record['revision']} 版 · 模型分析第 {companion['revision']} 版",
                         '','过程验收：'+('已通过' if record['gate']['passed'] else '仍有待补齐或核对的内容'),
                         *process_analysis.markdown(record,companion)])
    doc=record['document'];report=record['verification'];gate=record.get('gate') or {}
    sections=list(dict.fromkeys([*doc['scope']['sections'],*(s['section'] for s in doc['steps'])]))
    def block(latex):
        latex=_bare_latex(latex)
        return ['','$$',latex,'$$'] if latex and latex!='none' else []
    counts=gate.get('counts') or report.get('counts') or {}
    lines=['# 理论推导链','',f"版本 {record['revision']} · 推导闸门：{'已通过' if gate.get('passed') else '未通过'} · "+
        ' · '.join(f'{_STATUS_ZH.get(k,k)} {n}' for k,n in sorted(counts.items())),
        '','状态说明：“机器核验通过”指宿主用 SymPy 符号运算或随机数值独立验算成立；“定义 / 原文条件”为命名或原文给出的条件；“待人工审核”为机器无法完整核验、须研究员确认的步骤。']
    reviews=record.get('assumption_reviews') or {}
    if doc['assumptions']:
        lines.extend(['','## 假设清单'])
        for a in doc['assumptions']:
            flag=''
            if a['id'] in reviews:
                r=reviews[a['id']].get('review')
                flag='（AI 补充的公式型假设，'+('研究员已认可' if r and r['decision']=='accept' else '研究员已退回' if r else '待研究员认可')+'）'
            lines.extend(['',f"- **{a['id']}**（{a['category']} · {_ORIGIN_ZH.get(a['origin'],a['origin'])}）{a['statement']}{flag}"])
            if a['latex']:lines.extend(['',f"  ${_bare_latex(a['latex'])}$"])
    equations=report.get('equations',{})
    if doc['paper_equations']:
        lines.extend(['','## 原文公式覆盖','','| 原文式 | 节 | 推导到达步骤 | 状态 |','|---|---|---|---|'])
        for e in doc['paper_equations']:
            q=equations.get(e['label'],{});sid=q.get('covered_by')
            st=report['steps'].get(sid,{}) if sid else {}
            lines.append(f"| {e['label']} | {e['section']} | {sid or ('未覆盖' if e['in_scope'] else '范围外')} | {_STATUS_ZH.get(st.get('effective_status',st.get('status','')),'')} |")
    for section in sections:
        lines.extend(['',f'## 第 {section} 节'])
        for step in sorted((s for s in doc['steps'] if s['section']==section),key=lambda s:_natural(s['id'])):
            sid=step['id'];entry=report['steps'].get(sid,{});status=entry.get('effective_status',entry.get('status',''))
            label=f"　原文式 {step['paper_equation']}" if step['paper_equation'] else ''
            lines.extend(['',f"### {sid}　{step['title']}{label}",'',
                f"类型：{_TYPE_ZH.get(step['type'],step['type'])} · 来源：{_ORIGIN_ZH.get(step['origin'],step['origin'])} · 状态：**{_STATUS_ZH.get(status,status)}**"
                +(f" · 前置：{', '.join(step['premises'])}" if step['premises'] else '')])
            if step['operation']:lines.extend(['',f"操作：{step['operation']}"])
            if step['explanation']:lines.extend(['',step['explanation']])
            d=step['detail']
            if step['type']=='optimization':
                lines.extend(['','目标：',*block(d['objective_latex']),'','约束：'])
                for c in d['constraints_latex']:lines.extend(block(c) if c!='none' else ['','无约束'])
                lines.extend(['','拉格朗日函数：',*block(d['lagrangian_latex']),'','一阶条件：'])
                for f in d['focs_latex']:lines.extend(block(f))
                if d['multiplier_elimination_latex']:
                    lines.extend(['','消去乘子：'])
                    for f in d['multiplier_elimination_latex']:lines.extend(block(f))
                lines.extend(['','最优解：',*block(d['solution_latex'])])
            if step['type']=='lemma_instance':lines.extend(['',f"引用引理 `{d['lemma_id']}` 第 {d['lemma_revision']} 版。推广：{d['generalization']}"])
            if step['type']=='equilibrium':
                lines.extend(['',f"未知量：{', '.join(d['unknowns'])} · 均衡方程：{', '.join(d['equations'])}",'','计价单位：',*block(d['numeraire']),'','存在性 / 唯一性条件：'])
                for f in d['existence_conditions_latex']:lines.extend(block(f))
            if step['type']=='algorithm':
                lines.extend(['',f"为何数值求解：{d['why_numeric']}"])
                for f in d['iteration_latex']:lines.extend(block(f))
                lines.extend(['',f"阻尼：{d['damping']} · 停止规则：{d['stopping_rule']}"])
            if step['type']=='counterfactual':
                for f in d['hat_definitions_latex']:lines.extend(block(f))
                if d['welfare_cross_check']:lines.extend(['',f"福利交叉核对：{d['welfare_cross_check']}"])
            if step['intermediate_latex']:
                lines.extend(['','中间式：'])
                for f in step['intermediate_latex']:lines.extend(block(f))
            lines.extend(['','结果：',*block(step['result_latex'])])
            checks=entry.get('checks',[])
            if checks:
                lines.extend(['','机器核验：'])
                for c in checks:
                    lines.append(f"- {_CHECK_ZH.get(c['kind'],c['kind'])}：{_CHECK_STATUS_ZH.get(c['status'],c['status'])}（{_METHOD_ZH.get(c.get('method'),c.get('method') or '')}）")
            elif step['uncheckable_reason']:lines.extend(['',f"无法机器核验的原因：{step['uncheckable_reason']}"])
            review=entry.get('review')
            if review:lines.extend(['',f"人工审核：{review['reviewer']}（{'通过' if review['decision']=='accept' else '退回'}）{review['opinion']}"])
    return '\n'.join(lines)+'\n'


def _write_lemma(c, lemma_id, doc, revision, report, actor, reason):
    clean=not report['issues'] and bool(report['steps']) and all(
        s['status'] in ('verified','declared') for s in report['steps'].values())
    status='machine_verified' if clean else 'draft'
    values=(lemma_id,revision,store.encode(doc),report['digest'],store.encode(report))
    updated=store.now()
    c.execute('''INSERT INTO lemmas VALUES(?,?,?,?,?,?,?) ON CONFLICT(lemma_id) DO UPDATE SET
        revision=excluded.revision, document=excluded.document, digest=excluded.digest,
        verification=excluded.verification, status=excluded.status, updated=excluded.updated''',(*values,status,updated))
    c.execute('INSERT INTO lemma_history VALUES(?,?,?,?,?,?,?,?)',(*values,actor,reason,updated))


def lemma_save(lemma_id, doc, expected_revision, actor, reason):
    if not isinstance(lemma_id,str) or not lemma_id.strip():raise ValueError('lemma_id missing_field')
    with store.db() as c:_revision(c,'lemmas','lemma_id',lemma_id,expected_revision)
    _require_shape(doc,LEMMA_SCHEMA)
    report=verify(doc)
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _revision(c,'lemmas','lemma_id',lemma_id,expected_revision)
        _write_lemma(c,lemma_id,doc,expected_revision+1,report,actor,reason)
        return _lemma(c,lemma_id)


def _lemma(c,lemma_id):
    row=c.execute('SELECT * FROM lemmas WHERE lemma_id=?',(lemma_id,)).fetchone()
    if not row:return None
    record=dict(row)
    for key in ('document','verification'):record[key]=store.decode(row[key])
    approval=c.execute('''SELECT reviewer,opinion,created FROM lemma_approvals
        WHERE lemma_id=? AND revision=? AND digest=?''',(lemma_id,row['revision'],row['digest'])).fetchone()
    record['approval']=dict(approval) if approval else None
    return record


def lemma_get(lemma_id):
    with store.db() as c:
        c.execute('BEGIN')
        return _lemma(c,lemma_id)


def lemma_list():
    with store.db() as c:
        c.execute('BEGIN')
        return [_lemma(c,r[0]) for r in c.execute('SELECT lemma_id FROM lemmas ORDER BY lemma_id')]


def lemma_lookup(lemma_id,revision):
    with store.db() as c:row=c.execute(_APPROVED,(lemma_id,revision)).fetchone()
    return store.decode(row[0]) if row else None


def lemma_approve(lemma_id,revision,reviewer,opinion):
    for field,value in (('reviewer',reviewer),('opinion',opinion)):
        if not isinstance(value,str) or not value.strip():raise ValueError(f'{lemma_id} {field} missing_field')
    with store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        _revision(c,'lemmas','lemma_id',lemma_id,revision)
        row=c.execute('SELECT digest,status FROM lemmas WHERE lemma_id=?',(lemma_id,)).fetchone()
        if row is None or row['status']!='machine_verified':
            status=row['status'] if row else 'missing'
            raise ValueError(f'{lemma_id} status invalid_approval: revision {revision} is {status}, expected machine_verified')
        c.execute('INSERT INTO lemma_approvals VALUES(?,?,?,?,?,?)',
                  (lemma_id,revision,row['digest'],reviewer,opinion,store.now()))
        c.execute("UPDATE lemmas SET status='approved',updated=? WHERE lemma_id=?",(store.now(),lemma_id))
        return _lemma(c,lemma_id)
