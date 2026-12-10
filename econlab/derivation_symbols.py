"""Symbol reference integrity and reviewable recovery from a known historical document."""
from __future__ import annotations
import copy
import io
import keyword
import re
import tokenize
from collections import defaultdict


def base_name(value):
    match=re.fullmatch(r'\s*([A-Za-z_]\w*)(?:\s*\[[^\[\]]+\])?\s*',value)
    return match[1] if match else value


def names(expression):
    result=set()
    try:
        for token in tokenize.generate_tokens(io.StringIO(expression).readline):
            if token.type==tokenize.NAME:result.add(token.string)
    except (tokenize.TokenError,IndentationError,SyntaxError):pass
    return result


def expression_slots(source):
    """Mutable string locations consumed by the math verifier, excluding display prose/LaTeX."""
    for equation in source.get('results',source.get('formulas',[])):
        for side in ('lhs','rhs'):yield equation,side
    for check in source.get('checks',[]):
        for key in ('objective','expression','degree'):
            yield check,key
        for key in ('constraints','choice_variables','multipliers','unknowns','scaled'):
            for index in range(len(check[key])):yield check[key],index
        for equation in check['solution']:
            for side in ('lhs','rhs'):yield equation,side
    detail=source.get('detail',{})
    for key in ('defines','choice_variables','unknowns'):
        for index in range(len(detail.get(key,[]))):yield detail[key],index


def referenced_names(document):
    refs=set()
    for source in document['assumptions']+document['steps']:
        for container,key in expression_slots(source):refs.update(names(container[key]))
    for symbol in document['symbols']:
        if symbol['role']!='function':refs.update(symbol['indices'])
        refs.update(names(symbol['range']))
    return refs


def guard_symbol_removals(before,after):
    removed={s['name'] for s in before['symbols']}-{s['name'] for s in after['symbols']}
    if not removed:return
    declared={s['name'] for s in after['symbols'] if s['name'].isidentifier() and not keyword.iskeyword(s['name'])}
    referenced=referenced_names(after)
    broken=sorted({base_name(name) for name in removed if base_name(name) in referenced and base_name(name) not in declared})
    if broken:
        raise ValueError('symbol_still_referenced: 不能删除公式仍在使用的符号 '+', '.join(broken)+
                         '；请同时补回规范声明（变量名与下标分开），或一致修改全部引用。')


def propose_history_recovery(document,historical,revision,index_aliases=None,name_aliases=None):
    """Recover only exact historical base names used in the same model scope.

    Alias choices are supplied explicitly by the caller. Ambiguous meanings and
    missing source definitions remain in the report, never invented here.
    """
    from derivation_structure import canonical_section
    result=copy.deepcopy(document);sections=result['scope']['sections']
    index_aliases=index_aliases or {};name_aliases=name_aliases or {}
    used=defaultdict(set);indexed=defaultdict(set)
    for step in result['steps']:
        for container,key in expression_slots(step):
            used[step['section']].update(names(container[key]))
            indexed[step['section']].update(re.findall(r'\b([A-Za-z_]\w*)\s*\[',container[key]))
    historical_by_name=defaultdict(list)
    for symbol in historical['symbols']:
        scope=canonical_section(symbol['section'],sections)
        historical_by_name[(scope,base_name(symbol['name']))].append(symbol)
    existing={s['name']:s for s in result['symbols']}
    recovered=[];ambiguous=[];missing=[]
    for scope,refs in indexed.items():
        for original in sorted(refs):
            target=name_aliases.get(original,original)
            if target in existing and existing[target]['indices']:continue
            candidates=historical_by_name.get((scope,original),[])
            if not candidates:
                if target not in existing:missing.append({'name':original,'section':scope})
                continue
            if len(candidates)!=1:
                ambiguous.append({'name':original,'section':scope,'count':len(candidates)});continue
            candidate=candidates[0]
            if not candidate['indices']:continue
            if target in existing and existing[target]['section']!=scope:
                ambiguous.append({'name':original,'section':scope,'reason':'跨模型同名，需明确命名'});continue
            entry=copy.deepcopy(candidate)
            entry.update(name=target,section=scope,indices=[index_aliases.get(scope,{}).get(i,i) for i in candidate['indices']])
            if not target.isidentifier() or keyword.iskeyword(target):
                ambiguous.append({'name':original,'section':scope,'reason':'需要明确安全内部名称'});continue
            # range is the discrete index-size reference field, not a parameter domain.
            source_range=entry['range']
            entry['range']=''
            provenance=f'恢复自推导历史第 {revision} 版 {candidate["name"]}；变量名与下标分开登记。'
            entry['note']='；'.join(filter(None,[entry['note'],('原登记取值范围：'+source_range) if source_range else '',provenance]))
            if target in existing:
                result['symbols'][result['symbols'].index(existing[target])]=entry
            else:result['symbols'].append(entry)
            existing[target]=entry;recovered.append({'name':target,'source_name':candidate['name'],'section':scope,'meaning':entry['meaning']})
    # An explicit alias is a notation change only. Display equations remain intact.
    for source in result['assumptions']+result['steps']:
        aliases={**index_aliases.get(source.get('section',''),{}),**name_aliases}
        for container,key in expression_slots(source):
            value=container[key]
            for original,target in aliases.items():value=re.sub(r'\b'+re.escape(original)+r'\b',target,value)
            container[key]=value
    normalized_definitions=[]
    for step in result['steps']:
        values=step['detail']['defines']
        for index,value in enumerate(values):
            base=base_name(value)
            if base!=value and base in existing:
                values[index]=base;normalized_definitions.append({'step':step['id'],'from':value,'to':base})
    # Restoring an indexed M must not leave it referenced as a discrete size.
    for symbol in result['symbols']:
        if symbol['range'] and existing.get(symbol['range'],{}).get('indices'):
            symbol['note']+='；原上界登记 '+symbol['range']+' 的具体下标与界限以各公式为准。'
            symbol['range']=''
    return result,{'source_revision':revision,'recovered':recovered,'ambiguous':ambiguous,'no_history':missing,
                   'normalized_definitions':normalized_definitions,'name_aliases':name_aliases}
