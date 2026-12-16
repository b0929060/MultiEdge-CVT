"""Request-group scoped lazy source embedding reuse. Caller serializes access.
No policy changes, no cross-group cache, no delivery retries.
"""
from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
import hashlib
import re
import time
import numpy as np

PROTOCOL = 'source-group-v1'
ENV = 'MULTIEDGE_SOURCE_REUSE'


class GroupEmbedding:
    def __init__(self, clock=time.monotonic, max_age_s=30.0):
        self.clock = clock
        self.max_age_s = max_age_s
        self.clear()

    def clear(self):
        self.key = None
        self.seen = set()
        self.blocked = False
        self.vector = None
        self.model = None
        self.saved_at = None

    @edge_timed('reuse_prepare')
    def prepare(self, group, global_id, event_time, png_b64, target, model):
        """Return lazy provider(image, actual_extract) -> (vector, hit).
        model is a getter for the current worker model object, not its name.
        Call under the same lock as policy and delivery; never expose externally.
        """
        if group is None:
            self.clear()
            return None
        if not isinstance(group, str) or re.fullmatch(r'[0-9a-f]{32}', group) is None:
            self.clear()
            raise ValueError('invalid reuse group')
        key = (group, global_id, event_time, hashlib.sha256(png_b64.encode('ascii')).digest())
        if self.key is not None and self.key[0] == group and self.key != key:
            self.clear()
            raise ValueError('same reuse group with different identity, time or crop')
        if self.key != key:
            self.clear()
            self.key = key
        if target in self.seen:
            # Duplicate/retry is not eligible. No deduplication of delivery.
            self.blocked = True
            self.vector = None
        self.seen.add(target)

        @edge_timed('reuse_provider')
        def provide(image, actual_extract):
            if (not self.blocked and self.vector is not None and self.model is not None
                    and model() is self.model and 0 <= self.clock()-self.saved_at <= self.max_age_s):
                return self.vector.copy(), True
            self.vector = None
            try:
                result = actual_extract(image)
                a = np.asarray(result)
                if a.shape != (512,) or not np.isfinite(a).all():
                    raise ValueError('invalid source embedding')
                if not self.blocked and model() is not None:
                    self.vector = a.copy()
                    self.model = model()
                    self.saved_at = self.clock()
                return result, False
            except BaseException:
                self.clear()
                raise
        return provide


def validate_accounting(row, enabled, group=None):
    """Legacy off replies allowed. Enabled replies must attest exact group and counts."""
    if type(enabled) is not bool:
        raise ValueError('invalid enabled state')
    mode, outcome = row['decision']['mode'], row['outcome']
    calls = row['source_reid_calls']
    hits = row.get('source_embedding_reuse_hits', 0)
    if type(calls) is not int or calls not in (0,1) or type(hits) is not int or hits not in (0,1) or calls+hits > 1:
        raise ValueError('invalid source extraction/reuse count')
    if row.get('source_reuse_enabled', False) is not enabled or row.get('source_reuse_group') != group or (hits and not enabled):
        raise ValueError('source reuse protocol mismatch; do not retry')
    if mode not in ('float32','int8','jpeg','defer') or (mode in ('jpeg','defer') and calls+hits):
        raise ValueError('unexpected source work for mode')
    if outcome == 'accepted' and (mode == 'defer' or calls+hits != int(mode in ('float32','int8'))):
        raise ValueError('unexpected accepted decision')
    return calls, hits
