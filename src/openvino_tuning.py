"""Opt-in CPU configuration. The auto profile preserves the original compile call."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

PROFILES = {'auto': None, 't1': 1, 't2': 2, 't4': 4}
ENV = 'MULTIEDGE_OV_PROFILE'
REPORT_ENV = 'MULTIEDGE_OV_REPORT'
REPORT = '/tmp/multiedge_ov_compiled.json'
PROPERTIES = ('INFERENCE_NUM_THREADS', 'NUM_STREAMS', 'PERFORMANCE_HINT',
              'INFERENCE_PRECISION_HINT', 'EXECUTION_MODE_HINT', 'ENABLE_CPU_PINNING',
              'ENABLE_HYPER_THREADING', 'OPTIMAL_NUMBER_OF_INFER_REQUESTS', 'EXECUTION_DEVICES')

def configuration(profile):
    if profile not in PROFILES:
        raise ValueError(f'{ENV} must be one of {list(PROFILES)}')
    n = PROFILES[profile]
    return {} if n is None else {'INFERENCE_NUM_THREADS': n, 'NUM_STREAMS': 1}

def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()

def properties(compiled):
    values, errors = {}, {}
    for key in PROPERTIES:
        try:
            v = compiled.get_property(key)
            values[key] = v if type(v) in (str, int, float, bool) else str(v)
        except Exception as exc:
            errors[key] = str(exc)
    return values, errors

def validate_effective(profile, effective):
    for k, expected in configuration(profile).items():
        actual = effective.get(k)
        if type(actual) not in (int, str) or str(actual) != str(expected):
            raise ValueError(f'{profile}: effective {k}={actual!r}, expected {expected}')

def compile_cpu(core, model, model_path, version):
    profile = os.environ.get(ENV, 'auto')
    requested = configuration(profile)
    # No config argument at all in auto, exactly like the original implementation.
    compiled = core.compile_model(model, 'CPU', requested) if requested else core.compile_model(model, 'CPU')
    report = os.environ.get(REPORT_ENV)
    if report or requested:
        effective, errors = properties(compiled)
        validate_effective(profile, effective)
        if report:
            affinity = sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None
            cgroup = {}
            for name in ('/sys/fs/cgroup/cpu.max', '/sys/fs/cgroup/cpu/cpu.cfs_quota_us', '/sys/fs/cgroup/cpu/cpu.cfs_period_us', '/sys/fs/cgroup/cpuset.cpus.effective'):
                try: cgroup[name] = Path(name).read_text().strip()
                except OSError: pass
            data = dict(schema=1, profile=profile, requested=requested, effective=effective, property_errors=errors,
                        model_sha256=digest(model_path), openvino_version=str(version), pid=os.getpid(),
                        cpu_count=os.cpu_count(), affinity=affinity, cgroup=cgroup)
            path = Path(report)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
                temp = Path(f.name)
                try: json.dump(data, f, indent=2, allow_nan=False); f.write('\n')
                except BaseException: temp.unlink(missing_ok=True); raise
            try: os.replace(temp, path)
            finally: temp.unlink(missing_ok=True)
    return compiled
