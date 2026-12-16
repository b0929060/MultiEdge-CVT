"""Read-only dashboard projection of actual selection/handoff logs (stdlib)."""
import re
from pathlib import Path
from collections import Counter, defaultdict, deque

DEFAULT_MODEL = 'S02_train_000_130_official'
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}')
TARGETS = ('c006', 'c009')


def model_path(root, model_id):
    if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
        raise ValueError('Invalid camera model ID')
    folder = Path(root) / 'results' / 'spatiotemporal'
    parent = folder / model_id
    path = parent / 'camera_model.json'
    if folder.is_symlink() or parent.is_symlink() or path.is_symlink() or not path.is_file() or path.resolve().parent.parent != folder.resolve():
        raise ValueError('Camera model not found or unsafe path: ' + model_id)
    return path.resolve()


def model_catalog(root):
    folder = Path(root) / 'results' / 'spatiotemporal'
    models = []
    if folder.is_dir() and not folder.is_symlink():
        for p in sorted(folder.iterdir()):
            try: model_path(root, p.name)
            except (ValueError, OSError): continue
            models.append(p.name)
    return {'default': DEFAULT_MODEL, 'models': models}


def selection_options(root, data):
    mode = data.get('camera_selection', 'broadcast')
    if mode not in ('broadcast', 'shadow', 'active'):
        raise ValueError('Invalid camera selection mode')
    model_id = data.get('camera_model', DEFAULT_MODEL)
    if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
        raise ValueError('Invalid camera model ID')
    argv = ['--camera-selection', mode]
    if mode != 'broadcast':
        path = model_path(root, model_id)
        argv += ['--camera-model', str(path)]
    return mode, model_id if mode != 'broadcast' else None, argv


def _targets(value):
    if not isinstance(value, list) or any(c not in TARGETS for c in value) or len(set(value)) != len(value):
        raise ValueError('invalid targets')
    return value


class SelectionView:
    """Collect complete decision groups; a handoff can precede its decision row."""
    def __init__(self):
        self.meta = {}
        self.context = {}
        self.pending = defaultdict(dict)
        self.counts = Counter()
        self.by = {c: Counter() for c in TARGETS}
        self.fallback = Counter()
        self.recommendations = Counter()
        self.recent = deque(maxlen=20)
        self.recent_narrowed = deque(maxlen=20)
        self.recent_fallback = deque(maxlen=20)
        self.invalid = 0
        self.seen = set()
        self.legacy = True

    def add(self, row):
        kind = row.get('kind')
        if kind == 'run_start':
            self.meta = row.get('camera_selection') if isinstance(row.get('camera_selection'),dict) else {}
            self.context = row.get('camera_context') if isinstance(row.get('camera_context'),dict) else {}
            self.legacy = 'camera_selection' not in row
            return
        mode = self.meta.get('mode')
        if kind not in ('handoff', 'camera_selection'): return
        try:
            self._add(row, mode)
        except (KeyError, TypeError, ValueError):
            self.invalid += 1

    def _add(self, row, mode):
        key = (row['frame_id'], row['local_id'])
        if any(type(x) is not int for x in key): raise ValueError('invalid group key')
        if row['kind'] == 'handoff':
            c = row['target']; result = row['result']
            if c not in self.by or not isinstance(result, dict): raise ValueError('invalid handoff')
            tx = result.get('transmission')
            if tx is not None and not isinstance(tx,dict): raise ValueError('invalid transmission')
            size = None if tx is None else tx['payload_bytes']
            if size is not None and (type(size) is not int or size < 0): raise ValueError('invalid bytes')
            for ct in (self.counts, self.by[c]):
                ct['attempts'] += 1
                ct['transmissions'] += tx is not None
                ct['http_body_bytes'] += size or 0
                ct['accepted'] += result.get('outcome') == 'accepted'
            if mode in ('shadow', 'active'):
                if key in self.seen or c in self.pending[key]: raise ValueError('duplicate handoff')
                self.pending[key][c] = (size, result.get('outcome'))
            return
        if mode not in ('shadow', 'active') or key in self.seen: raise ValueError('unexpected decision')
        candidates, rec, actual, attempted, transmitted, accepted = [_targets(row[k]) for k in ('candidate_targets','recommended_targets','actual_targets','attempted_targets','transmitted_targets','accepted_targets')]
        excluded = _targets(row['excluded_targets'])
        rows = self.pending.get(key, {})
        if not candidates or not rec or not set(rec) <= set(candidates) or set(excluded) != set(candidates)-set(rec): raise ValueError('invalid recommendation')
        if actual != (rec if mode == 'active' else candidates) or actual != attempted or set(rows) != set(attempted): raise ValueError('dispatch mismatch')
        if set(transmitted) != {c for c,(size,_) in rows.items() if size is not None} or set(accepted) != {c for c,(_,outcome) in rows.items() if outcome == 'accepted'}: raise ValueError('outcome mismatch')
        fallback = row.get('fallback_reason')
        if fallback and (not isinstance(fallback,str) or excluded): raise ValueError('invalid fallback')
        reason = row.get('reason')
        self.pending.pop(key, None); self.seen.add(key)
        self.counts['decisions'] += 1
        self.counts['candidate_attempts'] += len(candidates)
        self.counts['narrowed_decisions'] += bool(excluded)
        self.counts['filtered_attempts'] += len(candidates)-len(actual)
        if fallback: self.fallback[fallback] += 1
        self.recommendations['+'.join(rec)] += 1
        for c in candidates:
            self.by[c]['candidate_attempts'] += 1
            self.by[c]['filtered_attempts'] += c not in actual
        if mode == 'shadow':
            self.counts['potential_skips'] += len(excluded)
            for c in excluded:
                size = rows[c][0]
                self.counts['potential_body_bytes'] += size or 0
                self.by[c]['potential_skips'] += 1
                self.by[c]['potential_body_bytes'] += size or 0
        item = {k: row.get(k) for k in ('global_time','frame_id','local_id','candidate_targets','recommended_targets','actual_targets','attempted_targets','transmitted_targets','accepted_targets','excluded_targets','reason','fallback_reason','current_zone','tail_zone_proxy','direction','exit_proxy','evidence')}
        self.recent.append(item)
        if excluded: self.recent_narrowed.append(item)
        if fallback: self.recent_fallback.append(item)

    def finish(self, summary=None, log_available=True, malformed=0):
        summary = summary or {}
        meta = self.meta or summary.get('camera_selection') or {}
        context = self.context or summary.get('camera_context') or {}
        mode = meta.get('mode', 'legacy/unknown')
        warnings = []
        if not log_available: warnings.append('Log unavailable or exceeds scan limit; counters unavailable.')
        if self.invalid or malformed: warnings.append(f'{self.invalid + malformed} invalid records; counters may be incomplete.')
        if self.pending: warnings.append(f'{len(self.pending)} groups awaiting complete decision records.')
        if summary and log_available and summary.get('handoff_attempts') != self.counts['attempts']: warnings.append('Summary/log attempt mismatch.')
        c = {k: self.counts[k] for k in ('attempts','transmissions','accepted','http_body_bytes','decisions','candidate_attempts','narrowed_decisions','filtered_attempts','potential_skips','potential_body_bytes')}
        if not log_available: c = {k:None for k in c}
        elif mode not in ('shadow','active'):
            for k in ('decisions','candidate_attempts','narrowed_decisions','filtered_attempts','potential_skips','potential_body_bytes'): c[k]=None
        elif mode == 'active':
            c['potential_skips']=c['potential_body_bytes']=None
        return {'mode':mode,'model':meta,'context':context,'counts':c,
                'per_target':{k:dict(v) for k,v in self.by.items()} if log_available else {},
                'fallback_reasons':dict(self.fallback),'recommendations':dict(self.recommendations),
                'recent':list(reversed(self.recent)),
                'recent_narrowed':list(reversed(self.recent_narrowed)),
                'recent_fallback':list(reversed(self.recent_fallback)),'warnings':warnings,'log_available':log_available,
                'complete_groups': not self.pending and not self.invalid and not malformed and log_available}
