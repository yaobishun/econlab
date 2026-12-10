"""Explicit, source-bound import of readable calculations. Never grants approval.

This maintenance command does not call an LLM or execute a numerical solver.
Only equation labels already present in the paper's derivation are imported.
The numbered originals are corrected separately from the machine expressions;
any affected machine representation remains explicitly pending reconciliation.
"""
from __future__ import annotations
import argparse,copy,json,re
from pathlib import Path
import store,catalog,derivation,process_analysis


def normalize(value):return re.sub(r'\s+','',value).replace('\\\\','\\').replace('\\left','').replace('\\right','')


def prepare(record,companion,bundle,drafts_only=False):
    """drafts_only fills steps that have no calculation yet and leaves the transcribed originals alone: the bundle's
    text differs mostly in typesetting, so the reviewer decides against the page whether a formula really differs."""
    core=copy.deepcopy(record['document']);document=copy.deepcopy(companion['document'])
    originals={e['label']:e for e in bundle['equations']}
    changed=[];imported=[]
    for equation in core['paper_equations']:
        source=originals.get(equation['label'])
        if not drafts_only and source and normalize(equation['latex'])!=normalize(source['original_latex']):
            equation['latex']=source['original_latex'];changed.append(equation['label'])
    calculations={c['step_id']:c for c in document['calculations']}
    for step in core['steps']:
        source=originals.get(step['paper_equation'])
        if not source or (drafts_only and step['id'] in calculations):continue
        calc={k:copy.deepcopy(source[k]) for k in ('starting_point','lines','conditions','economic_explanation','symbols','gaps')}
        calc['step_id']=step['id']
        model=next((m for m in document['models'] if step['id'] in m['step_ids']),None)
        text=' '.join(r['latex'] for r in calc['lines'])+' '+source['original_latex']
        if model:
            calc['symbols']=[{'latex':s['latex'],'meaning':s['meaning']}
                for s in core['symbols'] if s['name'] in model['symbol_names'] and s['section']==step['section']
                and s['latex'] and s['latex'] in text]
        if step['paper_equation'] in changed:
            calc['gaps'].append('原文转写已按PDF更正；旧机器表达式及其依赖尚需逐项对齐，不能沿用旧审核结论。')
        calculations[step['id']]=calc;imported.append(step['id'])
    document['calculations']=[calculations[s['id']] for s in core['steps'] if s['id'] in calculations]
    document['notes']+='\n已按原始PDF绑定补入逐式计算草稿；未执行求解，未给予审核通过。'
    process_analysis.validate(document,{'document':core})
    return core,document,{'steps':len(imported),'equations':len({s['paper_equation'] for s in core['steps'] if s['id'] in imported}),
      'corrected_originals':changed,'outside_scope':[e['label'] for e in bundle['equations'] if e['label'] not in {s['paper_equation'] for s in core['steps']}]}


def bundle_for(pid):
    """The draft calculations shipped for exactly this PDF, if any."""
    with store.db() as c:row=c.execute('SELECT a.sha256 FROM papers p JOIN assets a ON a.id=p.original_asset WHERE p.id=?',(pid,)).fetchone()
    for path in sorted(Path(__file__).with_name('reference_calculations').glob('*.json')):
        if row and json.loads(path.read_text(encoding='utf-8')).get('source_sha256')==row[0]:return path
    return None


def fillable(record,companion,path):
    """Steps without a calculation that the draft file could fill."""
    labels={e['label'] for e in json.loads(Path(path).read_text(encoding='utf-8'))['equations']};done={c['step_id'] for c in companion['document']['calculations']}
    return [s['id'] for s in record['document']['steps'] if s['paper_equation'] in labels and s['id'] not in done]


def import_bundle(pid,bundle_path,drafts_only=False):
    bundle=json.loads(Path(bundle_path).read_text(encoding='utf-8'))
    paper=catalog.get('paper',pid)
    with store.db() as c:
        asset=c.execute('SELECT sha256 FROM assets WHERE id=?',(paper['original_asset'],)).fetchone()
        active=c.execute("SELECT id FROM jobs WHERE paper_id=? AND status IN ('queued','running')",(pid,)).fetchone()
    if not asset or asset[0]!=bundle['source_sha256']:raise ValueError('原始PDF内容不匹配，拒绝把其他论文的计算导入本篇')
    if active:raise ValueError('该论文仍有活动任务，需等其结束后再导入')
    record=derivation.get(pid);companion=process_analysis.get(pid,record)
    if not record or not companion or not companion['current']:raise ValueError('需要与当前推导版本一致的模型目录')
    core,document,summary=prepare(record,companion,bundle,drafts_only)
    if drafts_only and not summary['steps']:raise ValueError('没有需要补入草稿的步骤')
    # Existing persistence functions retain history, invalidate approval by digest,
    # and reject concurrent revisions. Never update reviews or verification flags.
    if summary['corrected_originals']:
        record=derivation.save(pid,core,record['revision'],'Codex','按原始PDF核对公式转写；详细计算另存为待审核草稿')
    saved=process_analysis.save(pid,document,record['digest'],companion['revision'],'Codex','补入来源绑定的逐式中间计算，保留独立审核要求')
    return {**summary,'derivation_revision':record['revision'],'analysis_revision':saved['revision'],
      'review_current':bool((saved.get('review') or {}).get('current'))}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('paper_id');parser.add_argument('bundle')
    args=parser.parse_args();print(json.dumps(import_bundle(args.paper_id,args.bundle),ensure_ascii=False))
