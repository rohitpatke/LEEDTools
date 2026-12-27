"""Limits heavy work, so many visitors at once cannot use up the server."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class Busy(Exception):
    pass


class Turns:
    """At most `at_once` run together. A few more may wait; the rest are refused right away."""

    def __init__(self, at_once: int, waiting: int, wait_s: float):
        self.wait_s = wait_s
        self._run = threading.BoundedSemaphore(at_once)
        self._queue = threading.BoundedSemaphore(at_once + waiting)

    @contextmanager
    def turn(self) -> Iterator[None]:
        if not self._queue.acquire(blocking=False):
            raise Busy
        try:
            if not self._run.acquire(timeout=self.wait_s):
                raise Busy
            try:
                yield
            finally:
                self._run.release()
        finally:
            self._queue.release()
