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


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    logs = logging.getLogger(__name__)
    events = CurrentEvent()

    def refresh_event():
        try:
            events.refresh_event()
        except Exception:
            logs.warning("Event refresh unavailable; continuing with cached branding")

    refresh_event()
    photos = PhotoStore(PHOTO_DIRECTORY)
    poller = NetworkChecker(NETWORK, SYSTEM)
    uploader = BatchUploader(photos, BUCKET)
    camera = PhotoTaker(PHOTO_DIRECTORY)
    printer = ReceiptPrinter(PRINTER_VENDOR_ID, PRINTER_PRODUCT_ID)

    photo = camera.take_photo()

    if photo is not None:
        printer.print_receipt(photo, events.load_event(), events.logo_path)

    try:
        online = poller.poll()
    except (OSError, subprocess.SubprocessError):
        logs.warning("Wi-Fi check failed; keeping local photos for retry")
        online = False
    if online:
        refresh_event()
        uploader.upload()


if __name__ == "__main__":
    main()

