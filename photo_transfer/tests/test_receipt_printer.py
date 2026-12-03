import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import usb.core
from escpos.constants import QR_ECLEVEL_M
from escpos.exceptions import DeviceNotFoundError
from escpos.printer import Dummy
from PIL import Image
from src.constants import LOGO_TOP_LINES, PRINT_WIDTH_PX, PRINTER_TIMEOUT_MS, SPACER_LINES
from src.photo_processing import process_photo
from src.receipt_printer import ReceiptPrinter, load_watermark, _find_endpoints, format_date, photo_gallery_url


class FakeInterface(list):
  """A USB interface: a list of endpoints with the given addresses."""

  def __init__(self, interface_class, *addresses):
    super().__init__(SimpleNamespace(bEndpointAddress=address) for address in addresses)
    self.bInterfaceClass = interface_class


class FakeDevice(list):
  """A USB device with one configuration holding the given interfaces."""

  def __init__(self, *interfaces):
    super().__init__([list(interfaces)])

  def get_active_configuration(self):
    return {(0, 0): self[0][0]}


@pytest.fixture
def device():
  # Printer class interface with OUT endpoint 0x03 and IN endpoint 0x81.
  return FakeDevice(FakeInterface(0x07, 0x03, 0x81))


@pytest.fixture
def mock_usb(monkeypatch, device):
  find = Mock(return_value=device)
  dispose = Mock()
  printer = MagicMock()
  usb_class = Mock(return_value=printer)

  monkeypatch.setattr("src.receipt_printer.usb.core.find", find)
  monkeypatch.setattr("src.receipt_printer.usb.util.dispose_resources", dispose)
  monkeypatch.setattr("src.receipt_printer.Usb", usb_class)

  return SimpleNamespace(find=find, dispose=dispose, usb_class=usb_class, printer=printer)


@pytest.fixture
def receipt_printer():
  return ReceiptPrinter(0x0416, 0x5011)


@pytest.fixture
def photo(tmp_path):
  path = tmp_path / "photo.jpg"
  Image.radial_gradient("L").resize((800, 600)).convert("RGB").save(path)
  return path


def test_print_image(receipt_printer, mock_usb, device, photo):
  assert receipt_printer.print_image(photo) is True

  mock_usb.find.assert_called_once_with(idVendor=0x0416, idProduct=0x5011, backend=receipt_printer.backend)
  mock_usb.dispose.assert_called_once_with(device)
  mock_usb.usb_class.assert_called_once_with(
    0x0416, 0x5011,
    usb_args={"backend": receipt_printer.backend},
    timeout=PRINTER_TIMEOUT_MS,
    out_ep=0x03,
    in_ep=0x81,
  )

  printed = mock_usb.printer.image.call_args.args[0]
  assert printed.mode == "1"
  assert printed.width == PRINT_WIDTH_PX
  assert printed.height == 432  # 600 * 576 / 800

  mock_usb.printer.cut.assert_called_once_with(feed=False)
  mock_usb.printer.close.assert_called_once()


def test_print_image_accepts_pil_image(receipt_printer, mock_usb, photo):
  assert receipt_printer.print_image(Image.open(photo)) is True
  mock_usb.printer.image.assert_called_once()


def test_receipt_accepts_branding_snapshot(receipt_printer, mock_usb, photo):
  logo = Image.new("1", (576, 20), 1)
  logo.putpixel((0, 0), 0)

  assert receipt_printer.print_receipt(photo, {"name": "Party"}, logo)

  printed = mock_usb.printer.image.call_args.args[0]
  assert printed.tobytes() == logo.transpose(Image.Transpose.ROTATE_180).tobytes()
  assert logo.getpixel((0, 0)) == 0


def test_print_text(receipt_printer, mock_usb):
  assert receipt_printer.print_text("hello") is True

  mock_usb.printer.text.assert_called_once_with("hello\n")
  mock_usb.printer.cut.assert_called_once_with(feed=False)
  mock_usb.printer.close.assert_called_once()


def test_print_text_keeps_existing_newline(receipt_printer, mock_usb):
  receipt_printer.print_text("hello\n")

  mock_usb.printer.text.assert_called_once_with("hello\n")


def test_printer_not_found(receipt_printer, mock_usb, photo, caplog):
  mock_usb.find.return_value = None

  with caplog.at_level(logging.ERROR):
    assert receipt_printer.print_image(photo) is False

  mock_usb.usb_class.assert_not_called()
  assert "0416:5011 not found" in caplog.text


@pytest.mark.parametrize(
  "error",
  [
    usb.core.USBError("Resource busy"),
    usb.core.USBTimeoutError("Operation timed out"),
    DeviceNotFoundError("Unable to open USB printer"),
  ],
)
def test_print_error_closes_connection(receipt_printer, mock_usb, photo, caplog, error):
  mock_usb.printer.image.side_effect = error

  with caplog.at_level(logging.ERROR):
    assert receipt_printer.print_image(photo) is False

  mock_usb.printer.cut.assert_not_called()
  mock_usb.printer.close.assert_called_once()
  assert "Printing failed" in caplog.text


def test_no_usb_backend(receipt_printer, mock_usb, caplog):
  mock_usb.find.side_effect = usb.core.NoBackendError("No backend available")

  with caplog.at_level(logging.ERROR):
    assert receipt_printer.print_text("hello") is False

  assert "No USB library" in caplog.text


@pytest.mark.parametrize("contents", [None, b"not a jpeg"])
def test_unreadable_image(receipt_printer, mock_usb, tmp_path, caplog, contents):
  path = tmp_path / "photo.jpg"
  if contents is not None:
    path.write_bytes(contents)

  with caplog.at_level(logging.ERROR):
    assert receipt_printer.print_image(path) is False

  mock_usb.find.assert_not_called()
  assert "Could not read image" in caplog.text


def test_endpoints_fall_back_to_first_interface():
  device = FakeDevice(FakeInterface(0xFF, 0x02))

  assert _find_endpoints(device) == (0x02, 0x82)


def test_endpoints_require_out_endpoint():
  device = FakeDevice(FakeInterface(0x07, 0x81))

  with pytest.raises(usb.core.USBError):
    _find_endpoints(device)


GALLERY = "https://site/?e=7#Xk3_9aQ-m2Zb"


def printed_actions(printer, last_gap=SPACER_LINES):
  """Printed elements, spacers and cuts in order; also checks every spacer's size."""
  calls = [call for call in printer.method_calls if call[0] in ("image", "text", "qr", "ln", "cut")]
  gaps = [call.args[0] for call in calls if call[0] == "ln"]
  assert gaps == [SPACER_LINES] * (len(gaps) - 1) + [last_gap]
  return [call[0] for call in calls]


def test_event_receipt_order_and_single_cut(receipt_printer, mock_usb, photo, tmp_path):
  logo_path = tmp_path / "logo.png"
  Image.new("1", (576, 20), 1).save(logo_path)
  event = dict(name="Caf\u00e9 \U0001f389", date="2026-12-05", location="Pauley",
               room="Room 1", message="Thanks!\x1b\x00", galleryUrl=GALLERY)
  assert receipt_printer.print_receipt(photo, event, logo_path)
  # Printed upside down, last element first: watermark, QR (padded like qr()), message, photo, date, title, logo.
  assert printed_actions(mock_usb.printer, last_gap=LOGO_TOP_LINES) == [
    "image", "ln", "text", "image", "text", "ln", "text", "ln", "image", "ln", "text", "text", "ln", "image", "ln", "cut"]
  text = [call.args[0] for call in mock_usb.printer.text.call_args_list]
  assert text == ["\n\n", "\n", "Thanks!\n", "Dec 5, 2026\n", "Cafe\n"]
  # The date comes before the double-size name, then the size reset, then one spacer.
  calls = [call[0] for call in mock_usb.printer.method_calls]
  date_index = [call.args for call in mock_usb.printer.method_calls].index(("Dec 5, 2026\n",))
  assert calls[date_index + 1:date_index + 5] == ["set", "text", "set", "ln"]
  assert mock_usb.printer.method_calls[date_index + 3].kwargs["normal_textsize"] is True
  images = [call.args[0] for call in mock_usb.printer.image.call_args_list]
  assert images[2].height == 432
  assert images[3].height == 20
  # The Snapshot watermark comes out first: 576 wide (centered) with the logo itself 192 dots wide.
  assert images[0].width == 576
  left, _, right, _ = images[0].convert("L").point(lambda value: 255 - value).getbbox()
  assert right - left <= 192
  mock_usb.printer.qr.assert_not_called()
  assert mock_usb.printer.image.call_args_list[1].kwargs == {"center": True}
  mock_usb.printer.cut.assert_called_once_with(feed=False)
  mock_usb.printer.close.assert_called_once()


def test_receipt_skips_qr_without_gallery_url(receipt_printer, mock_usb, photo):
  assert receipt_printer.print_receipt(photo, {"name": "Party", "galleryUrl": None})
  assert mock_usb.printer.image.call_count == 2
  assert printed_actions(mock_usb.printer) == ["image", "ln", "image", "ln", "text", "ln", "cut"]


@pytest.mark.parametrize("gallery, expected", [
  (GALLERY, "https://site/?e=7&i=ab12#Xk3_9aQ-m2Zb"),
  ("https://site/gallery.html?eventId=7#token=abc", "https://site/gallery.html?eventId=7&i=ab12#token=abc"),
  ("http://site/g", "http://site/g?i=ab12"),
  ("javascript:alert(1)", None),
  ("/gallery.html?eventId=7", None),
  (None, None),
  (7, None),
])
def test_photo_gallery_url(gallery, expected):
  assert photo_gallery_url(gallery, "ab12") == expected


def test_receipt_without_event_is_photo_only(receipt_printer, mock_usb, photo, tmp_path):
  # An orphaned old logo must not be printed without a saved event.
  logo_path = tmp_path / "logo.png"
  Image.new("1", (576, 20), 1).save(logo_path)
  assert receipt_printer.print_receipt(photo, None, logo_path)
  mock_usb.printer.text.assert_not_called()
  mock_usb.printer.cut.assert_called_once_with(feed=False)
  assert printed_actions(mock_usb.printer) == ["image", "ln", "image", "ln", "cut"]


def test_receipt_with_missing_logo_still_prints_text(receipt_printer, mock_usb, photo, tmp_path):
  assert receipt_printer.print_receipt(photo, {"name": "Party"}, tmp_path / "missing.png")
  mock_usb.printer.text.assert_called_once_with("Party\n")
  assert printed_actions(mock_usb.printer) == ["image", "ln", "image", "ln", "text", "ln", "cut"]


def test_receipt_without_logo_or_message_has_no_double_spacer(receipt_printer, mock_usb, photo):
  assert receipt_printer.print_receipt(photo, {"name": "Party", "galleryUrl": GALLERY})
  assert printed_actions(mock_usb.printer) == [
    "image", "ln", "text", "image", "text", "ln", "image", "ln", "text", "ln", "cut"]


def test_receipt_date_without_name_gets_one_spacer(receipt_printer, mock_usb, photo):
  assert receipt_printer.print_receipt(photo, {"date": "2026-12-05"})
  mock_usb.printer.text.assert_called_once_with("Dec 5, 2026\n")
  assert printed_actions(mock_usb.printer) == ["image", "ln", "image", "ln", "text", "ln", "cut"]


@pytest.mark.parametrize("value, expected", [
  ("2026-12-05", "Dec 5, 2026"),
  ("1967-06-09", "Jun 9, 1967"),
  ("next Friday", "next Friday"),
  ("", ""),
])
def test_format_date(value, expected):
  assert format_date(value) == expected


def test_receipt_without_watermark_file_still_prints(receipt_printer, mock_usb, photo, monkeypatch):
  monkeypatch.setattr("src.receipt_printer.load_watermark", lambda: None)
  assert receipt_printer.print_receipt(photo, {"name": "Party"})
  assert printed_actions(mock_usb.printer) == ["image", "ln", "text", "ln", "cut"]


def test_receipt_is_rotated_180(receipt_printer, mock_usb, photo, tmp_path):
  logo_path = tmp_path / "logo.png"
  logo = Image.radial_gradient("L").resize((300, 40)).convert("1")
  logo.save(logo_path)
  event = dict(name="Party " * 6, date="2026-12-05", message="line one\n\nline two", galleryUrl=GALLERY)
  assert receipt_printer.print_receipt(photo, event, logo_path)

  # The QR must match what python-escpos's own qr() would have printed, rotated.
  library = Dummy()
  library.image = Mock()
  library.qr("https://site/?e=7&i=photo#Xk3_9aQ-m2Zb", ec=QR_ECLEVEL_M, size=5,
             native=False, center=True)
  sources = [load_watermark(), library.image.call_args.args[0], process_photo(photo), logo]
  images = [call.args[0] for call in mock_usb.printer.image.call_args_list]
  assert len(images) == len(sources)
  for printed, source in zip(images, sources):
    assert printed.tobytes() == source.transpose(Image.Transpose.ROTATE_180).tobytes()

  # Lines go out last first; the 35-char title is split where the double-width printer wraps (24).
  text = [call.args[0] for call in mock_usb.printer.text.call_args_list if call.args[0].strip()]
  assert text == ["line two\n\nline one\n", "Dec 5, 2026\n", "Party Party\n" + "Party " * 4 + "\n"]
  # Flip is on for every text element and off before each image and at the end.
  flip = None
  for call in mock_usb.printer.method_calls:
    flip = call.kwargs.get("flip", flip)
    if call[0] == "text" and call.args[0].strip():
      assert flip is True
    if call[0] == "image":
      assert not flip
  assert flip is False
