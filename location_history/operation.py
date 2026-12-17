"""Cooperative cancellation shared by the workers and Qt-independent data code."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock

_current = ContextVar("operation", default=None)


class Cancelled(Exception):
    """The worker stopped before publishing its result."""


class Operation:
    def __init__(self, progress=None):
        self.progress = progress
        self.cancelled = Event()
        self._lock = Lock()
        self._sealed = False

    def cancel(self):
        with self._lock:
            if self._sealed:
                return False
            self.cancelled.set()
            return True

    def finish(self):
        """Close the cancellation window just before an irreversible commit."""
        with self._lock:
            if self.cancelled.is_set():
                raise Cancelled
            self._sealed = True

    @contextmanager
    def active(self):
        token = _current.set(self)
        try:
            checkpoint()
            yield
        finally:
            _current.reset(token)


def current():
    return _current.get()


def checkpoint(message=None):
    operation = current()
    if operation is not None:
        if operation.cancelled.is_set():
            raise Cancelled
        if message and operation.progress:
            operation.progress(message)


def finish():
    if operation := current():
        operation.finish()
