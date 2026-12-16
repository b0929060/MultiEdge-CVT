"""Sequential loopback HTTP transport. No retry after an ambiguous request."""
import http.client
import json
import os
import select
import time
from urllib.request import Request, build_opener, ProxyHandler, HTTPHandler
from urllib.error import HTTPError

ENV = 'MULTIEDGE_RPC_KEEPALIVE'
DIAG = 'MULTIEDGE_RPC_DIAGNOSTICS'
IDLE_LIMIT_S = 1.0
STATS_PATH = '/__rpc/stats'  # relay-local command, never sent over HTTP


def flag(name):
    value = os.environ.get(name, '0')
    if value not in ('0', '1'):
        raise ValueError(f'{name} must be 0 or 1')
    return value == '1'


class RPCClient:
    def __init__(self, enabled=None, diagnostics=None, *, port=8000, timeout=150):
        self.enabled = flag(ENV) if enabled is None else enabled
        self.diagnostics = flag(DIAG) if diagnostics is None else diagnostics
        self.port = port
        self.timeout = timeout
        self.conn = None
        self.last_done = None
        self.connects = 0
        self.rows = []
        self.reset_count = 0
        owner = self

        class CountedConnection(http.client.HTTPConnection):
            def connect(self):
                super().connect()
                if owner.diagnostics:
                    owner.connects += 1

        class CountedHandler(HTTPHandler):
            def http_open(self, req):
                # Same urllib do_open implementation, including Connection: close.
                return self.do_open(CountedConnection, req)

        self.connection_class = CountedConnection if self.diagnostics else http.client.HTTPConnection
        self.opener = (build_opener(ProxyHandler({}), CountedHandler()) if self.diagnostics
                       else build_opener(ProxyHandler({})))

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        self.last_done = None

    def _request(self, path, method, data):
        if not self.enabled:
            req = Request(f'http://127.0.0.1:{self.port}' + path, data=data, method=method,
                          headers={'Content-Type': 'application/json'})
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    return json.load(resp)
            except HTTPError as exc:
                try:
                    raise RuntimeError(f'HTTP {exc.code}: {exc.read(1500).decode(errors="replace")}') from exc
                finally:
                    exc.close()
        if self.conn is not None and self.conn.sock is not None:
            # Proactively retire idle or readable sockets BEFORE sending anything.
            # A readable idle HTTP socket is closed or contains unexpected bytes.
            if (self.last_done is None or time.monotonic() - self.last_done >= IDLE_LIMIT_S
                    or select.select([self.conn.sock], [], [], 0)[0]):
                self.close()
        if self.conn is None:
            self.conn = self.connection_class('127.0.0.1', self.port, timeout=self.timeout)
        try:
            self.conn.request(method, path, body=data, headers={
                'Content-Type': 'application/json', 'User-Agent': self.opener.addheaders[0][1],
                'Connection': 'keep-alive'})
            with self.conn.getresponse() as resp:
                if not 200 <= resp.status < 300:
                    raise RuntimeError(f'HTTP {resp.status}: {resp.read(1500).decode(errors="replace")}')
                result = json.load(resp)  # consume entire framed response before next request
                if resp.will_close:
                    self.close()
                else:
                    self.last_done = time.monotonic()
                return result
        except BaseException:
            self.close()
            # Never reconnect and replay the current request. It may have committed.
            raise

    def request(self, path, method, data):
        if not self.diagnostics:
            return self._request(path, method, data)
        before = self.connects
        had_socket = self.conn is not None and self.conn.sock is not None
        start = time.perf_counter_ns()
        ok = False
        try:
            result = self._request(path, method, data)
            ok = True
            return result
        finally:
            elapsed = (time.perf_counter_ns() - start) / 1e6
            new = self.connects - before
            if path == '/reset' and ok:
                # Dedicated measured scope begins AFTER successful reset, with a cold socket.
                self.reset_count += 1
                self.close()
                self.rows.clear()
            elif self.reset_count:
                self.rows.append(dict(path=path, method=method, ok=ok, connects=new,
                                      reused=bool(ok and self.enabled and had_socket and new == 0),
                                      elapsed_ms=elapsed))

    def report(self):
        if not self.diagnostics:
            raise ValueError('RPC diagnostics disabled')
        return dict(schema=1, enabled=self.enabled, pid=os.getpid(), reset_count=self.reset_count,
                    scope='after_reset_including_final_identities', rows=list(self.rows))
