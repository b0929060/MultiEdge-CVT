"""Dispatch guard. The statistical selector and its thresholds are unchanged."""

def active_dispatch(decision, targets):
    candidates=list(targets)
    rec=decision.get('recommended_targets')
    excluded=decision.get('excluded_targets')
    valid=(decision.get('candidate_targets')==candidates and isinstance(rec,list)
           and bool(rec) and all(isinstance(c,str) for c in rec)
           and len(set(rec))==len(rec) and set(rec)<=set(candidates)
           and isinstance(excluded,list) and excluded==[c for c in candidates if c not in rec])
    if (not valid or (decision.get('fallback_reason') and rec!=candidates)
        or (rec!=candidates and (not decision.get('exit_proxy') or
              decision.get('reason')!='consistent_conditional_contrast_shadow_only'))):
        decision.update(recommended_targets=candidates.copy(), excluded_targets=[],
                        reason='broadcast_fallback',fallback_reason='invalid_active_recommendation')
        return candidates
    if decision.get('fallback_reason'): return candidates
    if rec!=candidates: decision['reason']='consistent_conditional_contrast_active'
    return [c for c in candidates if c in rec]
