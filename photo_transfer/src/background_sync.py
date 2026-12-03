"""Run network work on one thread, coalescing requests while it is busy."""

import logging
import threading
import time


logs = logging.getLogger(__name__)


class BackgroundSync:
    def __init__(self, sync, interval):
        self._sync = sync
        self._interval = interval
        self._requested = threading.Event()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name="photo-sync")

    def __enter__(self):
        self._requested.set()
        self._thread.start()
        logs.info("Background sync worker started (idle interval=%s seconds)", self._interval)
        return self

    def request(self):
        self._requested.set()

    def __exit__(self, exc_type, exc_value, traceback):
        self._stopped.set()
        self._requested.set()
        # Finish any active transfer before closing the application.
        logs.info("Stopping background sync; waiting for active work to finish")
        self._thread.join()
        logs.info("Background sync worker stopped")

    def _run(self):
        while not self._stopped.is_set():
            self._requested.wait(self._interval)
            self._requested.clear()
            if self._stopped.is_set():
                return
            try:
                started = time.monotonic()
                logs.info("Background sync started")
                self._sync()
                logs.info("Background sync finished in %.2f seconds", time.monotonic() - started)
            except Exception:
                logs.exception("Background sync failed; will retry")
