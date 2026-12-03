import logging
from pathlib import Path
import subprocess

from dotenv import load_dotenv

from .batch_uploader import BatchUploader
from .constants import (
    BUCKET,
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
from .logging_setup import configure_logging


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    configure_logging()
    logs = logging.getLogger(__name__)
    logs.info("Starting one-photo test")
    events = CurrentEvent()

    def refresh_event():
        logs.info("Refreshing event branding")
        try:
            events.refresh_event()
            logs.info("Event refresh attempt finished")
        except Exception:
            logs.warning("Event refresh unavailable; continuing with cached branding")

    refresh_event()
    photos = PhotoStore(PHOTO_DIRECTORY)
    poller = NetworkChecker(NETWORK, SYSTEM)
    uploader = BatchUploader(photos, BUCKET)
    camera = PhotoTaker(PHOTO_DIRECTORY)
    printer = ReceiptPrinter(PRINTER_VENDOR_ID, PRINTER_PRODUCT_ID)
    logs.info("Devices initialized")

    logs.info("Taking photo")
    photo = camera.take_photo()

    if photo is not None:
        logs.info("Photo saved: %s", photo)
        logs.info("Printing receipt")
        printed = printer.print_receipt(photo, events.load_event(), events.logo_path)
        if printed is False:
            logs.warning("Receipt printing failed")
        else:
            logs.info("Receipt sent")
    else:
        logs.warning("No photo captured; skipping receipt")

    logs.info("Checking Wi-Fi")
    try:
        online = poller.poll()
    except (OSError, subprocess.SubprocessError):
        logs.warning("Wi-Fi check failed; keeping local photos for retry")
        online = False
    logs.info("Wi-Fi check finished: %s", "configured network connected" if online else "offline; uploads skipped")
    if online:
        refresh_event()
        uploader.upload()
    logs.info("One-photo test finished")


if __name__ == "__main__":
    main()
