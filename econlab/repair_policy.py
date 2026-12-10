"""Shared limits for review -> repair -> re-review cycles, separate from local solver retries."""
import store

DEFAULT=2
MAXIMUM=3
NO_PROGRESS=2

def get():
    value=store.get_setting('review_repair_policy',{})
    configured=value.get('max_review_repairs') if isinstance(value,dict) else None
    return {'max_review_repairs':configured if type(configured) is int and 0<=configured<=MAXIMUM else DEFAULT,
            'maximum':MAXIMUM,'no_progress_limit':NO_PROGRESS,
            'definition':'一轮指根据一批审核意见修改后重新审核；首次生成与首次审核不计入返修轮数。',
            'scope':'过程计算审核、过程导向评分和结果导向评分的自动返修；局部语法纠错与求解器重试另有限制。'}

def save(document):
    if not isinstance(document,dict) or set(document)!={'max_review_repairs'}:raise ValueError('请只设置审核后的自动返修轮数')
    count=document['max_review_repairs']
    if type(count) is not int or not 0<=count<=MAXIMUM:raise ValueError('自动返修轮数必须为0至3的整数')
    store.set_setting('review_repair_policy',document)
    return get()

def limit(fallback=DEFAULT):
    value=store.get_setting('review_repair_policy',None)
    return get()['max_review_repairs'] if value is not None else fallback

def stalled(state,items):
    """Ignore phrasing changes: progress means a strict reduction of outstanding criteria."""
    keys=set()
    for item in items:
        target=item.get('target') or (item.get('scope','')+':'+item.get('checkpoint_id',''))
        criteria=[k for k in ('calculation_complete','math_valid','notation_clear','conditions_explicit','economic_explained') if item.get(k) is False]
        if not criteria:criteria=[item.get('tier') or item.get('verdict') or 'issue']
        keys.update(target+'|'+key for key in criteria)
    previous=state.get('outstanding')
    state['no_progress']=0 if previous is None or keys<set(previous) else state.get('no_progress',0)+1
    state['outstanding']=sorted(keys)
    return state['no_progress']>=NO_PROGRESS

def standards():
    import evaluation
    return {'process':evaluation.rubric_get('process_v2'),'result':evaluation.rubric_get('result_v1'),'repair_policy':get()}
