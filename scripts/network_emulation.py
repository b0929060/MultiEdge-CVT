"""Host-side CLI for opt-in egress netem on the three test containers."""
from __future__ import annotations

import argparse
import math
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ['docker', 'compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.netem.yml']
EDGES = ('c007', 'c006', 'c009')
DEV = 'eth0'
HANDLE = '10:'


def invoke(args, capture=False):
    return subprocess.run(COMPOSE + args, cwd=ROOT, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def tc(edge, *args, capture=False):
    return invoke(['exec', '-T', '-u', '0', 'edge-' + edge, 'tc', *args], capture)


def root_qdisc(edge):
    result = tc(edge, 'qdisc', 'show', 'dev', DEV, capture=True)
    return next((line for line in result.splitlines() if ' root ' in line), '')


def ours(line):
    return line.startswith('qdisc netem ' + HANDLE + ' ')


def set_qdisc(edge, delay, rate, loss):
    if not all(math.isfinite(x) for x in (delay, rate, loss)) or not (0 <= delay <= 2000 and 0 < rate <= 10000 and 0 <= loss <= 100):
        raise ValueError('Require delay 0..2000 ms, rate >0..10000 Mbps, loss 0..100%.')
    # Never replace a third-party shaping discipline. Docker veth defaults to noqueue.
    line = root_qdisc(edge)
    if line and not (ours(line) or line.startswith('qdisc noqueue ')):
        raise RuntimeError(f'Refusing to replace existing root qdisc: {line}')
    tc(edge, 'qdisc', 'replace', 'dev', DEV, 'root', 'handle', HANDLE,
       'netem', 'delay', f'{delay:g}ms', 'loss', f'{loss:g}%',
       'rate', f'{rate:g}mbit', 'limit', '1000')
    show(edge)


def clear(edge):
    line = root_qdisc(edge)
    if ours(line):
        tc(edge, 'qdisc', 'del', 'dev', DEV, 'root', 'handle', HANDLE)
    elif line and not line.startswith('qdisc noqueue '):
        raise RuntimeError(f'Refusing to delete unrelated root qdisc: {line}')
    show(edge)


def show(edge):
    print(f'=== edge-{edge} ({DEV} egress) ===', flush=True)
    tc(edge, '-s', 'qdisc', 'show', 'dev', DEV)


PROBE = '''import sys, time, statistics
from urllib.request import build_opener, ProxyHandler
opener = build_opener(ProxyHandler({}))
count = int(sys.argv[1])
for peer in sys.argv[2:]:
    samples = []
    failures = 0
    for _ in range(count):
        start = time.perf_counter()
        try:
            with opener.open('http://edge-' + peer + ':8000/health', timeout=5) as response:
                response.read()
                if response.status != 200: raise RuntimeError(response.status)
            samples.append((time.perf_counter()-start)*1000)
        except Exception as exc:
            failures += 1
            print(peer, 'probe failed:', str(exc), flush=True)
    print(f'{peer}: success={len(samples)}/{count}, failures={failures}', flush=True)
    if samples:
        print(f'  HTTP RTT median={statistics.median(samples):.2f} ms; min={min(samples):.2f}; max={max(samples):.2f}', flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    set_parser = commands.add_parser('set', help='Set per-container egress conditions')
    set_parser.add_argument('--edge', choices=EDGES, required=True)
    set_parser.add_argument('--delay-ms', type=float, required=True)
    set_parser.add_argument('--rate-mbps', type=float, required=True)
    set_parser.add_argument('--loss-pct', type=float, default=0)
    for command in ('show', 'clear'):
        p = commands.add_parser(command)
        p.add_argument('--edge', choices=(*EDGES, 'all'), default='all')
    p = commands.add_parser('probe', help='Measure HTTP health RTT from a container')
    p.add_argument('--source', choices=EDGES, default='c007')
    p.add_argument('--count', type=int, default=10)
    args = parser.parse_args()
    try:
        if args.command == 'set':
            set_qdisc(args.edge, args.delay_ms, args.rate_mbps, args.loss_pct)
        elif args.command == 'probe':
            if not 1 <= args.count <= 100:
                raise ValueError('count must be 1..100')
            invoke(['exec', '-T', 'edge-' + args.source, 'python', '-c', PROBE,
                    str(args.count), *(e for e in EDGES if e != args.source)])
        else:
            for edge in EDGES if args.edge == 'all' else (args.edge,):
                (show if args.command == 'show' else clear)(edge)
    except (subprocess.CalledProcessError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f'[ERROR] {exc}\n')


if __name__ == '__main__':
    main()
