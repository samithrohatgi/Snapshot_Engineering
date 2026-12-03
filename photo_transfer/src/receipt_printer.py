"""Print photos and text on a USB ESC/POS thermal receipt printer."""

import functools
import logging
import sys
from datetime import date
from pathlib import Path
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import qrcode
import usb.core
import usb.util
from PIL import Image
from escpos.exceptions import Error as EscposError
from escpos.printer import Usb

from .constants import (
  LOGO_TOP_LINES,
  PRINT_WIDTH_PX,
  PRINTER_PRODUCT_ID,
  PRINTER_TIMEOUT_MS,
  PRINTER_VENDOR_ID,
  SPACER_LINES,
  WATERMARK_PATH,
)
from .photo_processing import prepare_watermark, process_photo

if sys.platform == "win32":
  import libusb_package

USB_CLASS_PRINTER = 0x07


class ReceiptPrinter:
  """Print receipts on one USB printer, cutting the paper after each one.

  Every receipt opens a fresh USB connection and closes it afterward, so the
  printer can be unplugged or power cycled between prints.
  """

  def __init__(self, vendor_id: int, product_id: int):
    self.vendor_id = vendor_id
    self.product_id = product_id
    self.logs = logging.getLogger(__name__)
    # Windows can't find libusb on its own, so use the copy bundled with
    # libusb-package. Elsewhere None lets PyUSB pick the system libusb.
    self.backend = libusb_package.get_libusb1_backend() if sys.platform == "win32" else None

  def print_image(self, image) -> bool:
    """Print a photo, given as a file path or PIL image.

    The photo is scaled to the paper width, exposure corrected and dithered
    to black and white first. Returns True once the receipt is sent.
    """
    try:
      bitmap = process_photo(image)
    except OSError:
      self.logs.exception("Could not read image %s", image)
      return False

    return self._print(lambda printer: printer.image(bitmap))

  def print_text(self, text: str) -> bool:
    """Print plain text. Returns True once the receipt is sent."""
    if not text.endswith("\n"):
      text += "\n"
    return self._print(lambda printer: printer.text(text))

  def print_receipt(self, photo, event=None, logo_path=None) -> bool:
    """Print cached event branding and a photo in one USB job with one cut."""
    try:
      bitmap = process_photo(photo)
    except OSError:
      self.logs.exception("Could not read image %s", photo)
      return False
    logo = None
    if event and isinstance(logo_path, Image.Image):
      logo = logo_path.copy()
    elif event and logo_path and Path(logo_path).is_file():
      try:
        with Image.open(logo_path) as source:
          logo = source.copy()
      except OSError:
        self.logs.warning("Could not read cached logo; printing event text and photo")

    def clean(value):
      ascii_text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
      # Drop printer control characters as well as unsupported characters.
      return "".join(char for char in ascii_text if char.isprintable() or char == "\n").strip()

    watermark = load_watermark()
    if watermark is None:
      self.logs.warning("Could not read %s; printing without the Snapshot logo", WATERMARK_PATH)

    event = event or {}
    qr_url = None
    if isinstance(photo, (str, Path)):
      qr_url = photo_gallery_url(event.get("galleryUrl"), Path(photo).stem)

    # Upside-down text (ESC {) turns each line in place but keeps line order, so send the
    # lines last first, pre-split where the printer would wrap them (Font A is 12 dots wide).
    def flipped(text, char_width=12):
      columns = PRINT_WIDTH_PX // char_width
      lines = [line[i:i + columns] for line in text.split("\n") for i in range(0, max(len(line), 1), columns)]
      return "".join(line + "\n" for line in reversed(lines))

    def rotated(image):
      return image.transpose(Image.Transpose.ROTATE_180)

    # The receipt prints rotated 180 degrees, last element first, so it reads as before once
    # turned around. Each element is followed by a spacer: a gap between elements, and after
    # the last one (the event logo) so the cut (feed=False) doesn't land flush on it.
    # Flip is only on around text, so it can't affect the pre-rotated images.
    def job(printer):
      printer.set(align="center")
      if watermark is not None:
        printer.image(rotated(watermark))
        printer.ln(SPACER_LINES)
      if qr_url:
        # Same image as printer.qr(ec=M, size=5, native=False); a 165-char URL is 275 of 576 dots (~34 mm) wide.
        code = qrcode.QRCode(box_size=5, border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
        code.add_data(qr_url)
        code.make(fit=True)
        # qr() adds one line above the code and two below; reversed so the gaps match.
        printer.text("\n\n")
        printer.image(rotated(code.make_image().get_image().convert("RGB")), center=True)
        printer.text("\n")
        printer.ln(SPACER_LINES)
      message = clean(event.get("message"))
      if message:
        printer.set(flip=True)
        printer.text(flipped(message))
        printer.set(flip=False)
        printer.ln(SPACER_LINES)
      printer.image(rotated(bitmap))
      printer.ln(SPACER_LINES)
      name = clean(event.get("name"))
      event_date = format_date(clean(event.get("date")))
      if name or event_date:
        printer.set(flip=True)
        if event_date:
          # Normal size, half the title's, directly under it (printed before it) with no gap.
          printer.text(flipped(event_date))
        if name:
          printer.set(align="center", bold=True, double_width=True, double_height=True)
          printer.text(flipped(name, char_width=24))
        printer.set(align="center", bold=False, normal_textsize=True, flip=False)
        # One gap beyond the title block; after the size reset, so it's one normal-height line.
        printer.ln(SPACER_LINES)
      if logo is not None:
        printer.image(rotated(logo))
        printer.ln(LOGO_TOP_LINES)

    return self._print(job)

  def _print(self, job) -> bool:
    """Connect to the printer, run job(printer), then cut the paper."""
    try:
      device = usb.core.find(
        idVendor=self.vendor_id, idProduct=self.product_id, backend=self.backend
      )
      if device is None:
        self.logs.error(
          "Printer %04x:%04x not found. Is it plugged in and powered on?",
          self.vendor_id, self.product_id,
        )
        return False

      out_ep, in_ep = _find_endpoints(device)
      # Finding endpoints opens a USB handle. Release it before python-escpos
      # opens its own, because WinUSB allows only one connection at a time.
      usb.util.dispose_resources(device)

      printer = Usb(
        self.vendor_id,
        self.product_id,
        usb_args={"backend": self.backend},
        timeout=PRINTER_TIMEOUT_MS,
        out_ep=out_ep,
        in_ep=in_ep,
      )
      # The default profile doesn't know the paper width; without it, image() warns.
      printer.profile.profile_data["media"]["width"]["pixels"] = PRINT_WIDTH_PX
      try:
        job(printer)
        # Feed only as far as the cutter (GS V 66 0), not the library's default 6 lines.
        printer.cut(feed=False)
      finally:
        printer.close()

    except usb.core.NoBackendError:
      self.logs.exception("No USB library found. Install libusb for this system.")
      return False

    except (usb.core.USBError, EscposError):
      self.logs.exception("Printing failed")
      return False

    return True


@functools.cache
def load_watermark(path=WATERMARK_PATH):
  """The Snapshot logo, ready to print, or None if it can't be read. Prepared once per run."""
  try:
    with Image.open(path) as source:
      return prepare_watermark(source)
  except OSError:
    return None


def format_date(value):
  """"2026-12-05" -> "Dec 5, 2026"; anything that isn't an ISO date is returned as is."""
  try:
    parsed = date.fromisoformat(value)
  except (TypeError, ValueError):
    return value
  return f"{parsed:%b} {parsed.day}, {parsed.year}"


def photo_gallery_url(gallery_url, image_id):
  """Return gallery_url with i=image_id (the photo, short to keep the QR small) added, or None if unusable."""
  if not isinstance(gallery_url, str) or not image_id:
    return None
  parts = urlsplit(gallery_url)
  if parts.scheme not in ("http", "https") or not parts.netloc:
    return None
  query = urlencode(parse_qsl(parts.query, keep_blank_values=True) + [("i", image_id)])
  return urlunsplit(parts._replace(query=query))


def _find_endpoints(device):
  """Return the printer's (OUT, IN) endpoint addresses.

  Uses the printer class interface, or interface 0 if the printer doesn't
  advertise one. Write-only printers get 0x82 for IN, since python-escpos
  still expects an address.
  """
  interface = None
  for config in device:
    for candidate in config:
      if candidate.bInterfaceClass == USB_CLASS_PRINTER:
        interface = candidate
        break
    if interface is not None:
      break
  if interface is None:
    interface = device.get_active_configuration()[(0, 0)]

  def endpoint(direction):
    return usb.util.find_descriptor(
      interface,
      custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == direction,
    )

  out_ep = endpoint(usb.util.ENDPOINT_OUT)
  in_ep = endpoint(usb.util.ENDPOINT_IN)
  if out_ep is None:
    raise usb.core.USBError("Printer has no OUT endpoint to send data to")
  return out_ep.bEndpointAddress, (in_ep.bEndpointAddress if in_ep else 0x82)


if __name__ == "__main__":
  # From photo_transfer/: python -m src.receipt_printer [PHOTO]
  # Prints PHOTO if given, otherwise a line of test text.
  printer = ReceiptPrinter(PRINTER_VENDOR_ID, PRINTER_PRODUCT_ID)
  if len(sys.argv) > 1:
    sent = printer.print_image(sys.argv[1])
  else:
    sent = printer.print_text("Snapshot printer test")
  sys.exit(0 if sent else 1)
