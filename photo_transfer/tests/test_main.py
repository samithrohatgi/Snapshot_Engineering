import subprocess
import signal
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import main as app
from src import photo_booth


def setup_app(monkeypatch):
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
    app.main([])
    assert events.refresh_event.call_count == 2
    objects["ReceiptPrinter"].print_receipt.assert_called_once_with("photo.jpg", event, events.logo_path)
    objects["BatchUploader"].upload.assert_called_once()


def test_event_and_network_failures_do_not_prevent_printing(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["CurrentEvent"].refresh_event.side_effect = OSError("offline")
    objects["CurrentEvent"].load_event.return_value = None
    objects["PhotoTaker"].take_photo.return_value = "photo.jpg"
    objects["NetworkChecker"].poll.side_effect = subprocess.TimeoutExpired("nmcli", 5)
    app.main([])
    objects["ReceiptPrinter"].print_receipt.assert_called_once()
    objects["BatchUploader"].upload.assert_not_called()


@pytest.mark.parametrize("pin", ["", "unknown", "-1", "28"])
def test_gpio_requires_valid_pin_before_initialization(monkeypatch, pin):
    objects = setup_app(monkeypatch)
    monkeypatch.setenv("BUTTON_GPIO", pin)
    with pytest.raises(SystemExit) as error:
        app.main(["--trigger", "gpio"])
    assert error.value.code == 2
    objects["PhotoTaker"].take_photo.assert_not_called()
    photo_booth.CurrentEvent.assert_not_called()


def test_invalid_pull_is_rejected(monkeypatch):
    setup_app(monkeypatch)
    monkeypatch.setenv("BUTTON_GPIO", "17")
    monkeypatch.setenv("BUTTON_PULL", "invalid")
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


@pytest.mark.parametrize("pull,expected", [("up", True), ("down", False)])
@pytest.mark.parametrize("shutdown", ["interrupt", "sigterm"])
def test_gpio_cleanup_and_signal_restoration(monkeypatch, pull, expected, shutdown):
    setup_app(monkeypatch)
    monkeypatch.setenv("BUTTON_GPIO", "17")
    monkeypatch.setenv("BUTTON_PULL", pull)
    resource = Mock()
    opener = Mock(return_value=resource)
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=opener))
    previous = signal.getsignal(signal.SIGTERM)

    def press():
        if shutdown == "sigterm":
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        raise KeyboardInterrupt

    resource.wait_for_press.side_effect = press
    app.main(["--trigger", "gpio"])
    opener.assert_called_once_with(17, pull_up=expected, bounce_time=0.05)
    resource.close.assert_called_once()
    assert signal.getsignal(signal.SIGTERM) == previous


def test_gpio_open_failure_prevents_device_initialization_and_restores_signal(monkeypatch):
    setup_app(monkeypatch)
    monkeypatch.setenv("BUTTON_GPIO", "17")
    monkeypatch.setenv("BUTTON_PULL", "up")
    factory = Mock(side_effect=OSError("GPIO unavailable"))
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=factory))
    previous = signal.getsignal(signal.SIGTERM)

    with pytest.raises(OSError, match="GPIO unavailable"):
        app.main(["--trigger", "gpio"])

    photo_booth.CurrentEvent.assert_not_called()
    assert signal.getsignal(signal.SIGTERM) == previous


def test_device_initialization_failure_closes_gpio_and_restores_signal(monkeypatch):
    setup_app(monkeypatch)
    monkeypatch.setenv("BUTTON_GPIO", "17")
    monkeypatch.setenv("BUTTON_PULL", "up")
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
        app.main([])

    objects["ReceiptPrinter"].print_receipt.assert_not_called()
    objects["BatchUploader"].upload.assert_not_called()
    assert signal.getsignal(signal.SIGTERM) == previous
