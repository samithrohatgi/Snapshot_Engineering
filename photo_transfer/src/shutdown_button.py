"""Request an OS shutdown from a separate GPIO button."""

import logging
import subprocess
import threading

from .triggers import ButtonTrigger


logs = logging.getLogger(__name__)


class ShutdownButton(ButtonTrigger):
    def __init__(self, pin, pull_up=True):
        super().__init__(pin, pull_up)
        self._requested = False
        self._lock = threading.Lock()

    def __enter__(self):
        super().__enter__()
        try:
            self._requested = False
            self._button.when_pressed = self._shutdown
        except BaseException:
            self._button.close()
            self._button = None
            raise
        logs.info("Shutdown button ready on BCM GPIO %s", self.pin)
        return self

    def _shutdown(self):
        logs.info("Shutdown button pressed on BCM GPIO %s", self.pin)
        with self._lock:
            if self._requested:
                return
            self._requested = True
        try:
            logs.warning("Requesting Pi shutdown now")
            subprocess.run(
                ["sudo", "-n", "/usr/sbin/shutdown", "now"],
                check=True, capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            logs.exception("Shutdown failed; check sudo permissions. Release and press to retry")
            with self._lock:
                self._requested = False
        else:
            logs.info("Shutdown request accepted; wait for the OS to finish before unplugging")
