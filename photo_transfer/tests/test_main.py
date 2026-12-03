import subprocess
import signal
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from PIL import Image

from src import main as app
from src import photo_booth
from src.background_sync import BackgroundSync


def setup_app(monkeypatch):
    monkeypatch.setattr(photo_booth, "ShutdownButton", Mock(return_value=MagicMock()))
    monkeypatch.setattr(photo_booth, "CAPTURE_TARGET_SECONDS", 0)
    monkeypatch.setattr(app, "configure_logging", Mock())
    monkeypatch.setattr(photo_booth, "BUTTON_GPIO", 17)
    monkeypatch.setattr(photo_booth, "BUTTON_PULL_UP", True)
    objects = {}
    for name in ("CurrentEvent", "PhotoStore", "NetworkChecker", "BatchUploader", "PhotoTaker", "ReceiptPrinter"):
        instance = Mock()
        monkeypatch.setattr(photo_booth, name, Mock(return_value=instance))
        objects[name] = instance
    monkeypatch.setattr(app, "load_dotenv", Mock())
    return objects


def test_env_loaded_before_fetch_and_receipt_uses_cache(monkeypatch):
    objects = setup_app(monkeypatch)
    events = objects["CurrentEvent"]
    event = {"eventId": "7", "name": "Party"}
    events.load_event.return_value = event
    objects["PhotoTaker"].take_photo.return_value = "photo.jpg"
    objects["NetworkChecker"].poll.return_value = True
    events.refresh_event.side_effect = lambda: app.load_dotenv.assert_called_once()
    app.main(["--trigger", "once"])
    assert events.refresh_event.call_count == 2
    objects["ReceiptPrinter"].print_receipt.assert_called_once_with("photo.jpg", event, events.logo_path)
    objects["BatchUploader"].upload.assert_called_once()


def test_event_and_network_failures_do_not_prevent_printing(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["CurrentEvent"].refresh_event.side_effect = OSError("offline")
    objects["CurrentEvent"].load_event.return_value = None
    objects["PhotoTaker"].take_photo.return_value = "photo.jpg"
    objects["NetworkChecker"].poll.side_effect = subprocess.TimeoutExpired("nmcli", 5)
    app.main(["--trigger", "once"])
    objects["ReceiptPrinter"].print_receipt.assert_called_once()
    objects["BatchUploader"].upload.assert_not_called()


@pytest.mark.parametrize("pin", [None, "unknown", -1, 28, True])
def test_gpio_requires_valid_pin_before_initialization(monkeypatch, pin):
    objects = setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "BUTTON_GPIO", pin)
    with pytest.raises(SystemExit) as error:
        app.main(["--trigger", "gpio"])
    assert error.value.code == 2
    objects["PhotoTaker"].take_photo.assert_not_called()
    photo_booth.CurrentEvent.assert_not_called()


def test_invalid_pull_is_rejected(monkeypatch):
    setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "BUTTON_PULL_UP", "invalid")
    with pytest.raises(SystemExit):
        app.main(["--trigger", "gpio"])
    photo_booth.CurrentEvent.assert_not_called()


def test_keyboard_initializes_once_and_recovers_after_failed_cycle(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["PhotoTaker"].take_photo.side_effect = [OSError("camera"), "photo.jpg"]
    monkeypatch.setattr("builtins.input", Mock(side_effect=["", "", EOFError]))
    app.main(["--trigger", "keyboard"])
    photo_booth.PhotoTaker.assert_called_once()
    assert objects["PhotoTaker"].take_photo.call_count == 2
    objects["ReceiptPrinter"].print_receipt.assert_called_once()


@pytest.mark.parametrize("pull", [True, False])
@pytest.mark.parametrize("shutdown", ["interrupt", "sigterm"])
def test_gpio_cleanup_and_signal_restoration(monkeypatch, pull, shutdown):
    setup_app(monkeypatch)
    # Legacy environment settings must not override the hardware constants.
    monkeypatch.setenv("BUTTON_GPIO", "invalid")
    monkeypatch.setenv("BUTTON_PULL", "invalid")
    monkeypatch.setattr(photo_booth, "BUTTON_PULL_UP", pull)
    resource = Mock()
    opener = Mock(return_value=resource)
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=opener))
    previous = signal.getsignal(signal.SIGTERM)

    def press():
        if shutdown == "sigterm":
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        raise KeyboardInterrupt

    resource.wait_for_press.side_effect = press
    app.main([])
    opener.assert_called_once_with(17, pull_up=pull, bounce_time=0.05)
    resource.close.assert_called_once()
    photo_booth.ShutdownButton.assert_called_once_with(photo_booth.SHUTDOWN_GPIO, photo_booth.SHUTDOWN_PULL_UP)
    photo_booth.ShutdownButton.return_value.__exit__.assert_called_once()
    assert signal.getsignal(signal.SIGTERM) == previous


def test_shutdown_gpio_failure_closes_photo_button_before_initialization(monkeypatch):
    setup_app(monkeypatch)
    button = Mock()
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=Mock(return_value=button)))
    photo_booth.ShutdownButton.return_value.__enter__.side_effect = OSError("shutdown pin busy")
    with pytest.raises(OSError, match="shutdown pin busy"):
        app.main([])
    button.close.assert_called_once()
    photo_booth.CurrentEvent.assert_not_called()


def test_gpio_open_failure_prevents_device_initialization_and_restores_signal(monkeypatch):
    setup_app(monkeypatch)
    factory = Mock(side_effect=OSError("GPIO unavailable"))
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=factory))
    previous = signal.getsignal(signal.SIGTERM)

    with pytest.raises(OSError, match="GPIO unavailable"):
        app.main(["--trigger", "gpio"])

    photo_booth.CurrentEvent.assert_not_called()
    assert signal.getsignal(signal.SIGTERM) == previous


def test_device_initialization_failure_closes_gpio_and_restores_signal(monkeypatch):
    setup_app(monkeypatch)
    button = Mock()
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=Mock(return_value=button)))
    photo_booth.PhotoTaker.side_effect = OSError("camera unavailable")
    previous = signal.getsignal(signal.SIGTERM)

    with pytest.raises(OSError, match="camera unavailable"):
        app.main(["--trigger", "gpio"])

    button.close.assert_called_once()
    button.wait_for_press.assert_not_called()
    assert signal.getsignal(signal.SIGTERM) == previous


def test_once_capture_failure_propagates_and_restores_signal(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["PhotoTaker"].take_photo.side_effect = OSError("capture failed")
    previous = signal.getsignal(signal.SIGTERM)

    with pytest.raises(OSError, match="capture failed"):
        app.main(["--trigger", "once"])

    objects["ReceiptPrinter"].print_receipt.assert_not_called()
    objects["BatchUploader"].upload.assert_not_called()
    assert signal.getsignal(signal.SIGTERM) == previous


@pytest.mark.parametrize("blocked_step", ["poll", "upload", "refresh"])
def test_capture_does_not_wait_for_network_work(monkeypatch, blocked_step):
    objects = setup_app(monkeypatch)
    objects["CurrentEvent"].load_event.return_value = None
    objects["NetworkChecker"].poll.return_value = True
    objects["PhotoTaker"].take_photo.return_value = "new.jpg"
    entered = threading.Event()
    release = threading.Event()
    captured = threading.Event()
    network_threads = []

    def block(*args):
        network_threads.append(threading.current_thread().name)
        entered.set()
        assert release.wait(3)
        return True

    steps = {
        "poll": objects["NetworkChecker"].poll,
        "upload": objects["BatchUploader"].upload,
        "refresh": objects["CurrentEvent"].refresh_event,
    }
    steps[blocked_step].side_effect = block
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()

    def capture():
        try:
            booth.capture()
        finally:
            captured.set()

    with BackgroundSync(booth._sync, 3600) as booth.sync:
        assert entered.wait(1)
        capture_thread = threading.Thread(target=capture)
        capture_thread.start()
        try:
            assert captured.wait(1), "Capture was blocked by network work"
            objects["PhotoTaker"].take_photo.assert_called_once()
            objects["ReceiptPrinter"].print_receipt.assert_called_once()
        finally:
            release.set()
            capture_thread.join(3)

    assert set(network_threads) == {"photo-sync"}


def test_worker_cannot_select_new_photo_until_printing_finishes(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["CurrentEvent"].load_event.return_value = None
    objects["NetworkChecker"].poll.return_value = True
    objects["PhotoTaker"].take_photo.return_value = "new.jpg"
    objects["PhotoStore"].get_pending_photos.return_value = ["new.jpg"]
    printing = threading.Event()
    finish_printing = threading.Event()
    syncing = threading.Event()
    uploaded = threading.Event()

    def print_receipt(*args):
        printing.set()
        assert finish_printing.wait(3)

    objects["ReceiptPrinter"].print_receipt.side_effect = print_receipt
    objects["CurrentEvent"].refresh_event.side_effect = lambda: syncing.set()
    objects["BatchUploader"].upload.side_effect = lambda pending: uploaded.set()
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()
    booth.sync = Mock()
    capture_thread = threading.Thread(target=booth.capture)
    capture_thread.start()
    try:
        assert printing.wait(1)
        with BackgroundSync(booth._sync, 3600):
            try:
                assert syncing.wait(1)
                assert not uploaded.wait(0.05)
                objects["PhotoStore"].get_pending_photos.assert_not_called()
            finally:
                finish_printing.set()
            assert uploaded.wait(1)
    finally:
        finish_printing.set()
        capture_thread.join(3)


def test_capture_uses_branding_snapshot_even_if_cache_file_is_removed(monkeypatch, tmp_path):
    objects = setup_app(monkeypatch)
    event = {"eventId": "7", "name": "Party"}
    objects["CurrentEvent"].load_event.return_value = event
    logo_path = tmp_path / "logo.png"
    Image.new("1", (576, 20), 1).save(logo_path)
    objects["CurrentEvent"].logo_path = logo_path
    objects["PhotoTaker"].take_photo.return_value = "new.jpg"
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()
    booth._cache_branding()
    booth.sync = Mock()
    logo_path.unlink()

    booth.capture()

    photo, printed_event, logo = objects["ReceiptPrinter"].print_receipt.call_args.args
    assert photo == "new.jpg"
    assert printed_event == event
    assert logo.size == (576, 20)
    assert logo.getpixel((0, 0)) == 255
    booth.sync.request.assert_called_once()


class CaptureClock:
    def __init__(self):
        self.now = 0.0
        self.waits = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


@pytest.mark.parametrize("camera_seconds,expected_total", [(1, 3), (2, 4), (5, 7)])
def test_capture_target_includes_camera_time(monkeypatch, camera_seconds, expected_total):
    objects = setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "CAPTURE_TARGET_SECONDS", 4)
    monkeypatch.setattr(photo_booth, "CAMERA_CAPTURE_ESTIMATE_SECONDS", 2)
    clock = CaptureClock()
    monkeypatch.setattr(photo_booth, "time", clock)
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()
    booth.sync = Mock()
    printing_at = []

    def take_photo():
        clock.now += camera_seconds
        return "photo.jpg"

    objects["PhotoTaker"].take_photo.side_effect = take_photo
    objects["ReceiptPrinter"].print_receipt.side_effect = lambda *args: printing_at.append(clock.now)

    booth.capture()

    assert clock.waits == [2]
    assert printing_at == [expected_total]
    assert booth._camera_seconds == camera_seconds


def test_capture_target_adapts_and_excludes_printing_time(monkeypatch):
    objects = setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "CAPTURE_TARGET_SECONDS", 4)
    monkeypatch.setattr(photo_booth, "CAMERA_CAPTURE_ESTIMATE_SECONDS", 2)
    clock = CaptureClock()
    monkeypatch.setattr(photo_booth, "time", clock)
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()
    booth.sync = Mock()
    durations = iter([1, 1])
    printing_at = []

    def take_photo():
        clock.now += next(durations)
        return "photo.jpg"

    def print_receipt(*args):
        printing_at.append(clock.now)
        clock.now += 10  # Slow printing must not become the camera estimate.

    objects["PhotoTaker"].take_photo.side_effect = take_photo
    objects["ReceiptPrinter"].print_receipt.side_effect = print_receipt

    booth.capture()
    second_trigger = clock.now
    booth.capture()

    assert clock.waits == [2, 3]
    assert printing_at[1] - second_trigger == 4


def test_slow_camera_removes_wait_and_failures_do_not_change_estimate(monkeypatch):
    objects = setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "CAPTURE_TARGET_SECONDS", 4)
    clock = CaptureClock()
    monkeypatch.setattr(photo_booth, "time", clock)
    booth = photo_booth.PhotoBooth("keyboard")
    booth._initialize_devices()
    booth.sync = Mock()
    booth._camera_seconds = 5
    objects["PhotoTaker"].take_photo.return_value = None

    booth.capture()

    assert clock.waits == []
    assert booth._camera_seconds == 5
    objects["ReceiptPrinter"].print_receipt.assert_not_called()


def test_countdown_accounts_for_elapsed_time_and_can_be_interrupted(monkeypatch):
    setup_app(monkeypatch)
    monkeypatch.setattr(photo_booth, "CAPTURE_TARGET_SECONDS", 4)
    monkeypatch.setattr(photo_booth, "CAMERA_CAPTURE_ESTIMATE_SECONDS", 2)
    clock = CaptureClock()
    monkeypatch.setattr(photo_booth, "time", clock)
    booth = photo_booth.PhotoBooth("keyboard")
    clock.now = 1
    booth._wait_for_capture(triggered_at=0)
    assert clock.waits == [1]

    clock.sleep = Mock(side_effect=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        booth._wait_for_capture(triggered_at=clock.now)
