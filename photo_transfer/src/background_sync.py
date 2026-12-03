"""Run network work on one thread, coalescing requests while it is busy."""

import logging
import threading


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
        return self

    def request(self):
        self._requested.set()

    def __exit__(self, exc_type, exc_value, traceback):
        self._stopped.set()
        self._requested.set()
        # Finish any active transfer before closing the application.
        self._thread.join()

    def _run(self):
        while not self._stopped.is_set():
            self._requested.wait(self._interval)
            self._requested.clear()
            if self._stopped.is_set():
                return
            try:
                self._sync()
            except Exception:
                logging.getLogger(__name__).exception("Background sync failed; will retry")
