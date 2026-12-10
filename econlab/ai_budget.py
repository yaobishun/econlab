"""What is left of each subscription and what the next expensive stage will use. Reading this never calls a model."""
from __future__ import annotations
from datetime import datetime,timezone
import store

LOW_PERCENT=20


def codex_limits():
    """[{id,name,window,remaining_percent,reset_time}] from the official app-server; [] when it cannot be read."""
    from provider_bridge import bridge
    try:limits=(bridge.rpc('account/rateLimits/read',{}) or {}).get('rateLimits') or {}
    except Exception:return []
    out=[]
    for key in ('primary','secondary'):
        item=limits.get(key) or {}
        if item.get('usedPercent') is None:continue
        minutes=item.get('windowDurationMins') or 0
        window='weekly' if minutes>=7*24*60 else f'{round(minutes/60)}h' if minutes else key
        reset=item.get('resetsAt')
        out.append({'id':'codex-'+key,'name':'每周额度' if window=='weekly' else window+' 额度','window':window,'remaining_percent':round(100-float(item['usedPercent']),1),
                    'reset_time':datetime.fromtimestamp(reset,timezone.utc).isoformat() if reset else None})
    return out


def _lowest(limits):return min((x['remaining_percent'] for x in limits),default=None)


def overview(pid=None):
    import review_models
    reviewer=review_models.provider();codex=codex_limits();gemini=[]
    if reviewer=='gemini':
        import gemini_cli
        gemini=gemini_cli.status().get('limits') or []
    out={'codex':codex,'gemini':gemini,'review_provider':reviewer,'review_model':review_models.model(),'low_percent':LOW_PERCENT,
         'low':[name for name,limits in (('Codex',codex),('Gemini',gemini)) if (_lowest(limits) if limits else 100)<LOW_PERCENT]}
    if pid:
        import process_agent,process_analysis
        out['process']=process_agent.estimate(pid) if process_analysis.enabled() else None
    return out
