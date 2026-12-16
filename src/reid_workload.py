"""One serialized inference engine with observable waiting/active work.
Counters cover calls admitted to this engine, not the HTTP thread pool or YOLO.
"""
from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
import threading
import time


class TrackedReID:
    def __init__(self, factory, validate):
        self.factory = factory
        self.validate = validate
        self.model = None
        self.lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.waiting = self.active = self.completed = self.failed = 0
        self.ready = False
        self.last_inference_ms = None
        self.last_queue_wait_ms = None
        self.last_error = None

    def snapshot(self):
        with self.state_lock:
            return dict(model_ready=self.ready, queue_depth=self.waiting,
                        active_inference=self.active, completed=self.completed,
                        failed=self.failed, last_inference_ms=self.last_inference_ms,
                        last_queue_wait_ms=self.last_queue_wait_ms,
                        last_error=self.last_error, scope='serialized_reid_engine')

    @edge_timed('worker_extract')
    def extract(self, image):
        queued_at = time.perf_counter()
        with self.state_lock:
            self.waiting += 1
        with self.lock:
            with self.state_lock:
                self.waiting -= 1
                self.active += 1
                self.last_queue_wait_ms = (time.perf_counter() - queued_at) * 1000
                edge_note_ms('worker_queue_wait', self.last_queue_wait_ms)
            try:
                if self.model is None:
                    with edge_span('model_load'):
                        self.model = self.factory()
                started = time.perf_counter()
                with edge_span('worker_model_and_validation'):
                    result = self.validate(self.model.extract(image))
                elapsed = (time.perf_counter() - started) * 1000
            except Exception as exc:
                with self.state_lock:
                    self.failed += 1
                    self.ready = False
                    self.last_error = type(exc).__name__
                    self.active -= 1
                raise
            else:
                with self.state_lock:
                    self.completed += 1
                    self.ready = True
                    self.last_error = None
                    self.last_inference_ms = elapsed
                    self.active -= 1
                return result
