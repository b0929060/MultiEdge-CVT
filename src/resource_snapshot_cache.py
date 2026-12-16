"""Opt-in, single-caller, same-sharing-group source resource snapshot cache.

Never caches receiver requests or decisions. No stale-on-error or retries.
"""
from copy import deepcopy
from datetime import datetime, timezone
from functools import wraps
import math
import os
import re
import time
from collections import Counter
from src.sharing_policy import _fresh
from src.edge_timing import span

ENV = 'MULTIEDGE_RESOURCE_CACHE'
VERSION = 'source-group-resource-v1'
TTL_MS = 100.0


def enabled_from_env():
    value = os.getenv(ENV, '0')
    if value not in ('0', '1'):
        raise ValueError(f'{ENV} must be 0 or 1')
    return value == '1'


def token_ok(token):
    return isinstance(token, str) and re.fullmatch('[0-9a-f]{32}', token) is not None


class SourceResourceCache:
    def __init__(self, enabled=None, *, clock=time.monotonic,
                 utc_clock=lambda: datetime.now(timezone.utc)):
        self.enabled = enabled_from_env() if enabled is None else enabled
        if type(self.enabled) is not bool:
            raise ValueError('enabled must be bool')
        self.clock, self.utc_clock = clock, utc_clock
        self.group = None
        self.targets = []
        self.entry = None
        self.audit_row = None

    def begin(self, group, global_id, event_time, target, *, eligible):
        key = (group, global_id, event_time) if token_ok(group) else None
        if key is None or key != self.group:
            self.group, self.targets, self.entry = key, [], None
        prior = list(self.targets)
        self.targets.append(target)
        # Retain only a bounded history even for invalid duplicate requests.
        self.targets = self.targets[:3]
        self.target = target
        self.eligible = bool(self.enabled and eligible and key is not None and
                             len(prior) < 2 and target not in prior)
        if not self.eligible:
            self.entry = None
        self.first = not prior
        self.audit_row = dict(version=VERSION, enabled=self.enabled, eligible=self.eligible,
                              ttl_ms=TTL_MS, source_status='unattempted', reason='not_fetched',
                              source_fetch_calls=0, receiver_fetch_calls=0,
                              source_age_ms=None, donor_target=None)

    def valid(self, data, camera, target, max_age_s):
        if not isinstance(data, dict) or data.get('camera') != camera or data.get('stale') is not False:
            return False
        p, r, peers = data.get('process'), data.get('reid'), data.get('peers')
        if not isinstance(p, dict) or p.get('camera') != camera or not isinstance(r, dict) or r.get('model_ready') is not True or not isinstance(peers, dict):
            return False
        link = peers.get(target)
        now = self.utc_clock()
        return (isinstance(link, dict) and link.get('camera') == target and
                link.get('stale') is False and link.get('http_healthy') is True and
                _fresh(p, now, max_age_s) and _fresh(link, now, max_age_s))

    def fetch_source(self, fetch, url, camera, target, max_age_s):
        a = self.audit_row
        reason = 'disabled' if not self.enabled else 'ineligible' if not self.eligible else 'first_or_no_donor'
        if self.eligible:
            with span('resource_cache_lookup'):
                if self.entry is not None:
                    start, source_url, source_camera, donor, data = self.entry
                    age = (self.clock() - start) * 1000
                    if not 0 <= age <= min(TTL_MS, max_age_s*1000):
                        reason = 'expired'
                    elif (url, camera) != (source_url, source_camera) or donor == target:
                        reason = 'scope_mismatch'
                    elif not self.valid(data, camera, target, max_age_s):
                        reason = 'snapshot_not_fresh_or_ready'
                    else:
                        # Consume at most once; preserve original sampled_at_utc.
                        result = deepcopy(data)
                        self.entry = None
                        a.update(source_status='hit', reason='same_group_fresh_source',
                                 source_age_ms=age, donor_target=donor)
                        return result
                    self.entry = None
        a.update(source_status='miss' if self.eligible else 'bypass', reason=reason,
                 source_fetch_calls=1)
        start = self.clock()
        result = fetch(url, camera)
        if self.eligible and self.first:
            with span('resource_cache_store'):
                if self.valid(result, camera, target, max_age_s):
                    self.entry = (start, url, camera, target, deepcopy(result))
        return result

    def fetch_receiver(self, fetch, url, camera):
        self.audit_row['receiver_fetch_calls'] += 1
        return fetch(url, camera)

    def audit(self):
        return dict(self.audit_row)

    def finish(self, row):
        if (not self.eligible or not self.first or row.get('outcome') != 'accepted' or
                row.get('monitoring_errors') != [] or row.get('decision', {}).get('mode') != 'float32'):
            self.entry = None


def resource_handoff(fn):
    """Existing AdaptiveRuntime API serializes callers under its own lock."""
    @wraps(fn)
    def wrapped(self, target_camera, global_id, event_time, **kwargs):
        cache = self.resource_cache
        cache.begin(kwargs.get('reuse_group'), global_id, event_time, target_camera,
                    eligible=(kwargs.get('live_readiness') is True and
                              kwargs.get('bandwidth_mbps') is None and
                              kwargs.get('reuse_embedding') is not None and
                              kwargs.get('cached_embedding') is None and
                              not kwargs.get('require_float32', False)))
        try:
            row = fn(self, target_camera, global_id, event_time, **kwargs)
            cache.finish(row)
            return row
        except BaseException:
            cache.entry = None
            raise
    return wrapped


def summarize_handoffs(rows, *, expected_enabled=None, allow_legacy=False):
    """Host log audit: validate every attempted fetch and each hit's immediate donor.

    Legacy records may be read by the old edge-timing analysis, but never by the
    new OFF/ON comparator. This is observed accounting, not proof of live health.
    """
    def check(test, message):
        if not test:
            raise ValueError('resource cache: '+message)
    handoffs = [x for x in rows if x.get('kind') == 'handoff']
    if not handoffs and allow_legacy and expected_enabled is None:
        return dict(legacy=True, handoffs=0, hits=0, source_fetch_calls=0, receiver_fetch_calls=0, total_fetch_calls=0)
    check(bool(handoffs), 'no handoff rows')
    present = ['resource_cache' in x['result'] for x in handoffs]
    if not any(present) and allow_legacy and expected_enabled is None:
        return dict(legacy=True, handoffs=len(handoffs), hits=0, source_fetch_calls=len(handoffs), receiver_fetch_calls=len(handoffs), total_fetch_calls=2*len(handoffs))
    check(all(present), 'missing or mixed metadata')
    modes = set(); counts = Counter(); reasons = Counter(); ages=[]; previous = None; groups={}; hit_groups=set()
    for x in handoffs:
        r=x['result'];a=r['resource_cache'];target=x['target']; group=r.get('source_reuse_group')
        check(a['version']==VERSION and a['ttl_ms']==TTL_MS, 'version/TTL mismatch')
        check(type(a['enabled']) is bool and type(a['eligible']) is bool, 'invalid flags')
        modes.add(a['enabled']); check(not a['eligible'] or a['enabled'], 'disabled but eligible')
        check(r['target_camera']==target, 'target mismatch')
        check(type(a['source_fetch_calls']) is int and type(a['receiver_fetch_calls']) is int and a['receiver_fetch_calls']==1, 'receiver fetch must remain live')
        status=a['source_status'];check(status in ('hit','miss','bypass'), 'invalid source status')
        check(a['source_fetch_calls']==(0 if status=='hit' else 1), 'source fetch mismatch')
        check(a['eligible']==(status!='bypass'), 'status/eligibility mismatch')
        key=(x['frame_id'],x['local_id']);
        if token_ok(group):
            check(groups.setdefault(group,key)==key, 'group reused across source frames/identities')
        if a['eligible']:
            check(token_ok(group) and r.get('source_reuse_enabled') is True and r.get('bandwidth_source')=='unknown', 'invalid eligible scope')
        if status=='hit':
            check(a['reason']=='same_group_fresh_source', 'invalid hit reason')
            age=a['source_age_ms'];check(type(age) in (float,int) and math.isfinite(age) and 0<=age<=TTL_MS, 'invalid hit age')
            check(group not in hit_groups and previous is not None,'duplicate or missing donor')
            px, pr, pa=previous
            check(pr.get('source_reuse_group')==group and (px['frame_id'],px['local_id'])==key and px['target']!=target and a['donor_target']==px['target'], 'donor scope mismatch')
            check(pa['eligible'] and pa['source_status']=='miss' and pr['outcome']=='accepted' and pr.get('monitoring_errors')==[] and pr['decision']['mode']=='float32', 'unconfirmed donor')
            hit_groups.add(group);ages.append(age)
        else:
            check(a['source_age_ms'] is None and a['donor_target'] is None,'unexpected donor on fetch')
        check(isinstance(a['reason'],str) and bool(a['reason']), 'missing reason')
        counts[status]+=1;reasons[a['reason']]+=1;previous=(x,r,a)
    check(len(modes)==1,'cache setting changed during run');enabled=modes.pop()
    if expected_enabled is not None:
        check(enabled is expected_enabled,'unexpected cache setting')
    n=len(handoffs);hits=counts['hit']
    return dict(legacy=False, enabled=enabled, handoffs=n, hits=hits,
                source_fetch_calls=n-hits, receiver_fetch_calls=n,total_fetch_calls=2*n-hits,
                statuses=dict(counts), reasons=dict(reasons), hit_age_ms=ages,
                max_hit_age_ms=max(ages) if ages else None)
