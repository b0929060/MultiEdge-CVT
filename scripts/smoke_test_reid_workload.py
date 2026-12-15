"""Deterministic concurrency test using an isolated test engine, not Re-ID accuracy."""
import sys
import threading
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.reid_workload import TrackedReID


def require(ok, label):
    if not ok:
        raise AssertionError(label)
    print('[PASS]', label)


def main():
    entered, release = threading.Event(), threading.Event()
    class Model:
        def extract(self, image):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test barrier')
            if image == 'fail':
                raise ValueError('test failure')
            return image
    builds = []
    def factory():
        builds.append(1)
        return Model()
    engine = TrackedReID(factory, lambda x: x)
    require(engine.snapshot()['model_ready'] is False, 'cold model is not ready')
    results, errors = [], []
    def run(value):
        try:
            results.append(engine.extract(value))
        except Exception as exc:
            errors.append(exc)
    a = threading.Thread(target=run, args=('a',))
    b = threading.Thread(target=run, args=('b',))
    a.start()
    try:
        assert entered.wait(2)
        b.start()
        end = time.monotonic() + 2
        while engine.snapshot()['queue_depth'] != 1 and time.monotonic() < end:
            time.sleep(.01)
        s = engine.snapshot()
        require(s['active_inference'] == 1 and s['queue_depth'] == 1, 'one active and one genuinely waiting')
    finally:
        release.set()
        a.join(6)
        if b.ident is not None:
            b.join(6)
    s = engine.snapshot()
    require(not errors and sorted(results) == ['a','b'] and s['completed'] == 2 and s['active_inference'] == s['queue_depth'] == 0, 'both jobs complete; queue drains')
    require(len(builds) == 1 and s['model_ready'] and s['last_inference_ms'] >= 0, 'one lazy model; valid timing and readiness')
    try:
        engine.extract('fail')
    except ValueError:
        pass
    else:
        raise AssertionError('failure not propagated')
    s = engine.snapshot()
    require(s['failed'] == 1 and not s['model_ready'] and s['active_inference'] == s['queue_depth'] == 0, 'failure counted and readiness cleared')
    engine.extract('recover')
    require(engine.snapshot()['model_ready'] and engine.snapshot()['completed'] == 3, 'successful retry restores readiness')
    broken = TrackedReID(lambda: (_ for _ in ()).throw(OSError('model missing')), lambda x: x)
    try:
        broken.extract('a')
    except OSError:
        pass
    s = broken.snapshot()
    require(not s['model_ready'] and s['failed'] == 1 and s['active_inference'] == s['queue_depth'] == 0, 'model loading failure accounted for')
    print('[OK] Re-ID workload unit test passed')

if __name__ == '__main__':
    main()
