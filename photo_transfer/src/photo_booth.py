"""Coordinate photo booth devices, capture cycles, and shutdown."""

from contextlib import nullcontext
import logging
import signal
import subprocess
import threading
import time

from PIL import Image

from .background_sync import BackgroundSync
from .batch_uploader import BatchUploader
from .constants import (
    BUCKET,
    BUTTON_GPIO,
    BUTTON_PULL_UP,
    CAMERA_CAPTURE_ESTIMATE_SECONDS,
    CAPTURE_TARGET_SECONDS,
    NETWORK,
    PHOTO_DIRECTORY,
    PRINTER_PRODUCT_ID,
    PRINTER_VENDOR_ID,
    SYSTEM,
    SYNC_INTERVAL_SECONDS,
    SHUTDOWN_GPIO,
    SHUTDOWN_PULL_UP,
)
from .current_event import CurrentEvent
from .network_checker import NetworkChecker
from .photo_store import PhotoStore
from .photo_taker import PhotoTaker
from .receipt_printer import ReceiptPrinter
from .triggers import ButtonTrigger, listen_keyboard
from .shutdown_button import ShutdownButton


logs = logging.getLogger(__name__)


class PhotoBooth:
    """Initialize shared devices once and run the selected photo trigger."""

    def __init__(self, trigger="once"):
        if trigger not in ("once", "keyboard", "gpio"):
            raise ValueError(f"Unknown trigger: {trigger}")
        self.trigger = trigger
        self.button = ButtonTrigger(BUTTON_GPIO, BUTTON_PULL_UP) if trigger == "gpio" else None
        if self.button is not None and BUTTON_GPIO == SHUTDOWN_GPIO:
            raise ValueError("BUTTON_GPIO and SHUTDOWN_GPIO must use different pins")
        self.shutdown_button = ShutdownButton(SHUTDOWN_GPIO, SHUTDOWN_PULL_UP) if trigger == "gpio" else None
        self._photo_lock = threading.Lock()
        self._branding = (None, None)
        self._camera_seconds = CAMERA_CAPTURE_ESTIMATE_SECONDS

    def run(self):
        logs.info("Starting photo booth (trigger=%s)", self.trigger)
        previous = signal.signal(signal.SIGTERM, self._stop)
        try:
            # Open GPIO first so wiring/backend errors precede device or network work.
            with (
                self.button if self.button is not None else nullcontext(),
                self.shutdown_button if self.shutdown_button is not None else nullcontext(),
            ):
                self._initialize_devices()
                if self.trigger == "once":
                    self._refresh_event()
                    self.capture()
                else:
                    self._cache_branding()
                    with BackgroundSync(self._sync, SYNC_INTERVAL_SECONDS) as self.sync:
                        if self.button is not None:
                            self.button.run(self.capture)
                        else:
                            listen_keyboard(self.capture)
        except KeyboardInterrupt:
            logs.info("Photo booth stopped")
        finally:
            signal.signal(signal.SIGTERM, previous)

    def _initialize_devices(self):
        self.events = CurrentEvent()
        logs.info("Event cache initialized")
        self.photos = PhotoStore(PHOTO_DIRECTORY)
        logs.info("Photo store initialized")
        self.poller = NetworkChecker(NETWORK, SYSTEM)
        logs.info("Wi-Fi checker initialized")
        self.uploader = None
        self.camera = PhotoTaker(PHOTO_DIRECTORY)
        logs.info("Camera initialized")
        self.printer = ReceiptPrinter(PRINTER_VENDOR_ID, PRINTER_PRODUCT_ID)
        logs.info("Receipt printer initialized")

    def capture(self):
        """Capture and print locally; continuous modes sync on a separate thread."""
        triggered_at = time.monotonic()
        try:
            # The worker only holds this lock to list files, never during network I/O.
            # A new JPEG cannot be selected for deletion until printing finishes.
            with self._photo_lock:
                self._wait_for_capture(triggered_at)
                started = time.monotonic()
                logs.info("Taking photo")
                photo = self.camera.take_photo()
                finished = time.monotonic()
                camera_seconds = finished - started
                logs.info("Camera finished in %.2f seconds", camera_seconds)
                if photo is not None:
                    self._camera_seconds = camera_seconds
                    total_seconds = finished - triggered_at
                    logs.info("Trigger-to-saved-photo time: %.2f seconds", total_seconds)
                    if self.trigger != "once" and total_seconds > CAPTURE_TARGET_SECONDS:
                        logs.info("Capture exceeded %.2f-second target by %.2f seconds",
                                  CAPTURE_TARGET_SECONDS, total_seconds - CAPTURE_TARGET_SECONDS)
                    logs.info("Photo saved: %s", photo)
                    if self.trigger == "once":
                        event, logo = self.events.load_event(), self.events.logo_path
                    else:
                        event, logo = self._branding
                    started = time.monotonic()
                    logs.info("Printing receipt for %s", photo)
                    printed = self.printer.print_receipt(photo, event, logo)
                    if printed is False:
                        logs.warning("Receipt printing failed after %.2f seconds", time.monotonic() - started)
                    else:
                        logs.info("Receipt sent in %.2f seconds", time.monotonic() - started)
                else:
                    logs.warning("No photo captured; skipping receipt")
        finally:
            if self.trigger != "once":
                self.sync.request()
                logs.info("Background sync requested")
            logs.info("Capture/print cycle ended")
        if self.trigger == "once":
            self._sync()

    def _wait_for_capture(self, triggered_at):
        """Budget the remaining countdown using the previous successful capture time."""
        if self.trigger == "once":
            return
        remaining = CAPTURE_TARGET_SECONDS - (time.monotonic() - triggered_at) - self._camera_seconds
        if remaining > 0:
            logs.info("Waiting %.2f seconds for %.2f-second capture target (camera estimate %.2f seconds)",
                      remaining, CAPTURE_TARGET_SECONDS, self._camera_seconds)
            time.sleep(remaining)

    def _sync(self):
        started = time.monotonic()
        logs.info("Checking Wi-Fi")
        try:
            online = self.poller.poll()
        except (OSError, subprocess.SubprocessError):
            logs.warning("Wi-Fi check failed; keeping local photos for retry")
            online = False
        logs.info("Wi-Fi check finished in %.2f seconds: %s", time.monotonic() - started,
                  "configured network connected" if online else "offline; uploads skipped")
        if online:
            self._refresh_event()
            if self.trigger != "once":
                self._cache_branding()
            if self.uploader is None:
                logs.info("Initializing S3 uploader")
                self.uploader = BatchUploader(self.photos, BUCKET)
                logs.info("S3 uploader initialized")
            with self._photo_lock:
                pending = self.photos.get_pending_photos()
            self.uploader.upload(pending)

    def _cache_branding(self):
        """Publish local branding as one snapshot without locking network requests."""
        event = self.events.load_event()
        logo = None
        if event:
            try:
                with Image.open(self.events.logo_path) as source:
                    logo = source.copy()
            except (OSError, TypeError):
                logs.debug("No readable cached logo")
        self._branding = (event, logo)
        logs.info("Receipt branding snapshot updated (event=%s, logo=%s)", bool(event), logo is not None)

    def _refresh_event(self):
        started = time.monotonic()
        logs.info("Refreshing event branding")
        try:
            self.events.refresh_event()
            logs.info("Event refresh attempt finished in %.2f seconds", time.monotonic() - started)
        except Exception:
            logs.warning("Event refresh unavailable; continuing with cached branding")

    @staticmethod
    def _stop(signum, frame):
        raise KeyboardInterrupt
