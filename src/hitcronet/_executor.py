"""One serial queue for native callbacks and request control operations."""

import logging
import queue
import threading
from concurrent.futures import Future

from ._callbacks import Execute
from .exceptions import InitializationError

logger = logging.getLogger(__name__)


class Executor:
    def __init__(self, native):
        self.native = native
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._closing = False
        self._execute_callback = Execute(self._execute)
        self.native_handle = native.Executor_CreateWith(self._execute_callback)
        if not self.native_handle:
            raise InitializationError("Cronet_Executor_CreateWith returned NULL")
        self._thread = threading.Thread(target=self._run, name="hitcronet-executor", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            native.Executor_Destroy(self.native_handle)
            self.native_handle = None
            raise

    @property
    def in_worker(self):
        return threading.current_thread() is self._thread

    def submit(self, function, *args):
        future = Future()
        with self._lock:
            if self._closing:
                raise RuntimeError("Cronet executor is closed")
            self._queue.put((function, args, future))
        return future

    def _execute(self, _executor, runnable):
        # Nothing can escape through a ctypes callback into C.
        try:
            with self._lock:
                if not self._closing:
                    self._queue.put((self._run_native, (runnable,), None))
                    return
            self.native.Runnable_Destroy(runnable)
        except BaseException:
            logger.exception("Failed to dispatch Cronet Runnable")

    def _run_native(self, runnable):
        try:
            self.native.Runnable_Run(runnable)
        finally:
            self.native.Runnable_Destroy(runnable)

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            function, args, future = item
            if future is not None and not future.set_running_or_notify_cancel():
                item = function = args = future = None
                continue
            try:
                result = function(*args)
            except BaseException as exc:
                if future is None:
                    logger.exception("Cronet executor task failed")
                else:
                    future.set_exception(exc)
            else:
                if future is not None:
                    future.set_result(result)
            finally:
                # Do not keep the last completed request/response alive while
                # blocking on an otherwise idle client's queue.
                item = function = args = future = result = None

    def close(self):
        if self.in_worker:
            raise RuntimeError("Cannot close Cronet executor from its own worker")
        with self._lock:
            if not self._closing:
                self._closing = True
                self._queue.put(None)
        self._thread.join()
        with self._lock:
            if self.native_handle:
                self.native.Executor_Destroy(self.native_handle)
                self.native_handle = None
