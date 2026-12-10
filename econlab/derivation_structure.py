"""Unambiguous representation fixes; never add equations or approve mathematical steps."""
from __future__ import annotations
import copy
import re


def section_number(label):
    label=label.strip()
    if re.fullmatch(r'\d+(?:\.\d+)*',label):return label
    match=re.match(r'^(?:第\s*(\d+(?:\.\d+)*)\s*[章节]|section\s+(\d+(?:\.\d+)*))(?=$|[\s:：])',label,re.I)
    return next((v for v in match.groups() if v),None) if match else None


def section_aliases(sections):
    candidates={}
    for label in sections:
        number=section_number(label)
        if number:candidates.setdefault(number,[]).append(label)
    return {number:labels[0] for number,labels in candidates.items() if len(labels)==1}


def canonical_section(label,sections):
    if label in sections:return label
    return section_aliases(sections).get(section_number(label),label)


def missing_dependencies(document):
    """Report root references before blaming every downstream formula; never infer a replacement."""
    ids={item['id'] for item in document['steps']+document['assumptions']}
    result=[]
    for step in document['steps']:
        for premise in step['premises']:
            if premise in ids:continue
            suffix=re.search(r'_(\d+)$',premise)
            candidates=[{k:item[k] for k in ('id','title','section')}
                        for item in document['steps']
                        if suffix and item['id'].endswith('_'+suffix[1]) and item['section']==step['section']]
            result.append({'step_id':step['id'],'missing_premise':premise,'candidates':candidates})
    return result


def normalize(document):
    doc=copy.deepcopy(document);changes=[]
    sections=doc['scope']['sections']
    for table in ('symbols','paper_equations','steps'):
        for item in doc[table]:
            label=item.get('section','');target=canonical_section(label,sections)
            if target!=label:
                item['section']=target
                changes.append(f"{table}:{item.get('id',item.get('name',item.get('label','')))} 章节 {label} → {target}")
    equivalent={'unit_interval':{'(0,1)'},'gt_one':{'(1,\\infty)','(1,infinity)','(1,inf)','(1,∞)'}}
    for symbol in doc['symbols']:
        value=symbol['range'];compact=value.replace(' ','')
        redundant=(symbol['role']=='size' and value==symbol['name'])
        duplicate_domain=(symbol['role']!='index' and compact in equivalent.get(symbol['domain'],set()))
        if not (redundant or duplicate_domain):continue
        symbol['range']=''
        if duplicate_domain and value not in symbol['meaning']:
            symbol['meaning']+='；取值范围 '+value
        changes.append(f"符号 {symbol['name']} 的范围与 domain 重复，保留 domain 和原范围说明")
    return doc,changes
