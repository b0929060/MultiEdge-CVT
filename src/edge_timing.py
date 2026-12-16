"""Opt-in request-local Edge timing. No image, feature, identity or payload logging."""
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import argparse
import json
import os
import re
import time
import uuid

BASE = Path('/tmp/multiedge-edge-timing-v1')
ACTIVE = 'active'
PATHS = {'/reid/local', '/handoff/adaptive', '/handoff/multi', '/match'}
_current = ContextVar('edge_timing_request', default=None)


def token_ok(token):
    return isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token) is not None


def active_token():
    try:
        token = (BASE / ACTIVE).read_text(encoding='ascii').strip()
    except FileNotFoundError:
        return None
    if not token_ok(token):
        raise ValueError('invalid edge timing marker')
    return token


@contextmanager
def span(label):
    ctx = _current.get()
    if ctx is None:
        yield
        return
    stack = ctx['stack']; path = ' > '.join([x[0] for x in stack] + [label])
    node = [label, 0]; stack.append(node); start = time.perf_counter_ns(); error = False
    try:
        yield
    except BaseException:
        error = True
        raise
    finally:
        ns = time.perf_counter_ns() - start
        stack.pop()
        if stack: stack[-1][1] += ns
        ctx['spans'].append(dict(path=path, inclusive_ms=ns/1e6,
            exclusive_ms=max(0, ns-node[1])/1e6, error=error))


def timed(label):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if _current.get() is None:
                return fn(*args, **kwargs)
            with span(label):
                return fn(*args, **kwargs)
        return wrapped
    return decorate


def call_timed(label, fn):
    return timed(label)(fn)


def note_ms(label, ms):
    ctx = _current.get()
    if ctx is not None:
        stack = ctx['stack']
        if stack: stack[-1][1] += round(ms*1e6)
        ctx['spans'].append(dict(path=' > '.join([x[0] for x in stack]+[label]),
            inclusive_ms=ms, exclusive_ms=ms, error=False))


class EdgeTimingMiddleware:
    def __init__(self, app, camera):
        self.app, self.camera = app, camera

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('path') not in PATHS or scope.get('method') != 'POST':
            return await self.app(scope, receive, send)
        try:
            session = active_token()
        except (OSError, ValueError):
            # Instrumentation must not change the HTTP response. Missing rows fail offline validation.
            return await self.app(scope, receive, send)
        if session is None:
            return await self.app(scope, receive, send)
        ctx = {'spans': [], 'stack': []}; token = _current.set(ctx)
        start = time.perf_counter_ns(); status = None; response_start = None; error = False
        async def observed_send(message):
            nonlocal status, response_start
            if message['type'] == 'http.response.start':
                status = message['status']; response_start = (time.perf_counter_ns()-start)/1e6
            await send(message)
        try:
            return await self.app(scope, receive, observed_send)
        except BaseException:
            error = True; raise
        finally:
            elapsed = (time.perf_counter_ns()-start)/1e6
            _current.reset(token)
            row = dict(schema=1, session=session, camera=self.camera, endpoint=scope['path'],
                request_id=uuid.uuid4().hex, status=status, error=error, total_ms=elapsed,
                response_start_ms=response_start, spans=ctx['spans'], open_scopes=len(ctx['stack']))
            try:
                with (BASE / (session+'.jsonl')).open('a', encoding='utf-8') as f:
                    f.write(json.dumps(row, allow_nan=False, separators=(',', ':'))+'\n')
            except (OSError, ValueError):
                # Never turn successful delivery into a failed request due to profiling.
                import logging
                logging.getLogger(__name__).exception('edge timing record failed')


def control(action, token):
    if not token_ok(token): raise ValueError('invalid session token')
    BASE.mkdir(mode=0o700, exist_ok=True)
    marker = BASE / ACTIVE; log = BASE / (token+'.jsonl')
    if action == 'start':
        # Exclusive marker: do not take over an active experiment.
        if marker.exists() or log.exists(): raise ValueError('session or marker already exists')
        with log.open('x', encoding='utf-8'): pass
        try:
            with marker.open('x', encoding='ascii') as f: f.write(token)
        except BaseException:
            log.unlink(); raise
    elif action == 'stop':
        if active_token() != token: raise ValueError('not the active timing session')
        marker.unlink()
    elif action == 'read':
        if active_token() is not None: raise ValueError('stop timing before reading')
        print(log.read_text(encoding='utf-8'), end='')
    else: raise ValueError('invalid action')


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['start','stop','read']);p.add_argument('token');a=p.parse_args();control(a.action,a.token)
