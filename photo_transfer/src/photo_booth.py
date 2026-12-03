"""Coordinate photo booth devices, capture cycles, and shutdown."""

from contextlib import nullcontext
import logging
import signal
import subprocess

from .batch_uploader import BatchUploader
from .constants import (
    BUCKET,
    BUTTON_GPIO,
    BUTTON_PULL_UP,
    NETWORK,
    PHOTO_DIRECTORY,
    PRINTER_PRODUCT_ID,
    PRINTER_VENDOR_ID,
    SYSTEM,
)
from .current_event import CurrentEvent
from .network_checker import NetworkChecker
from .photo_store import PhotoStore
from .photo_taker import PhotoTaker
from .receipt_printer import ReceiptPrinter
from .triggers import ButtonTrigger, listen_keyboard


logs = logging.getLogger(__name__)


class PhotoBooth:
    """Initialize shared devices once and run the selected photo trigger."""

    def __init__(self, trigger="once"):
        if trigger not in ("once", "keyboard", "gpio"):
            raise ValueError(f"Unknown trigger: {trigger}")
        self.trigger = trigger
        self.button = ButtonTrigger(BUTTON_GPIO, BUTTON_PULL_UP) if trigger == "gpio" else None

    def run(self):
        previous = signal.signal(signal.SIGTERM, self._stop)
        try:
            # Open GPIO first so wiring/backend errors precede device or network work.
            with self.button if self.button is not None else nullcontext():
                self._initialize_devices()
                if self.button is not None:
                    self.button.run(self.capture)
                elif self.trigger == "keyboard":
                    listen_keyboard(self.capture)
                else:
                    self.capture()
        except KeyboardInterrupt:
            logs.info("Photo booth stopped")
        finally:
            signal.signal(signal.SIGTERM, previous)

    def _initialize_devices(self):
        self.events = CurrentEvent()
        self._refresh_event()
        self.photos = PhotoStore(PHOTO_DIRECTORY)
        self.poller = NetworkChecker(NETWORK, SYSTEM)
        self.uploader = BatchUploader(self.photos, BUCKET)
        self.camera = PhotoTaker(PHOTO_DIRECTORY)
        self.printer = ReceiptPrinter(PRINTER_VENDOR_ID, PRINTER_PRODUCT_ID)

    def capture(self):
        """Capture and print locally, then attempt to upload pending photos."""
        photo = self.camera.take_photo()
        if photo is not None:
            self.printer.print_receipt(photo, self.events.load_event(), self.events.logo_path)

        try:
            online = self.poller.poll()
        except (OSError, subprocess.SubprocessError):
            logs.warning("Wi-Fi check failed; keeping local photos for retry")
            online = False
        if online:
            self._refresh_event()
            self.uploader.upload()

    def _refresh_event(self):
        try:
            self.events.refresh_event()
        except Exception:
            logs.warning("Event refresh unavailable; continuing with cached branding")

    @staticmethod
    def _stop(signum, frame):
        raise KeyboardInterrupt
