import subprocess
from unittest.mock import Mock

from src import main as app


def setup_app(monkeypatch):
    objects = {}
    for name in ("CurrentEvent", "PhotoStore", "NetworkChecker", "BatchUploader", "PhotoTaker", "ReceiptPrinter"):
        instance = Mock()
        monkeypatch.setattr(app, name, Mock(return_value=instance))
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
    app.main()
    assert events.refresh_event.call_count == 2
    objects["ReceiptPrinter"].print_receipt.assert_called_once_with("photo.jpg", event, events.logo_path)
    objects["BatchUploader"].upload.assert_called_once()


def test_event_and_network_failures_do_not_prevent_printing(monkeypatch):
    objects = setup_app(monkeypatch)
    objects["CurrentEvent"].refresh_event.side_effect = OSError("offline")
    objects["CurrentEvent"].load_event.return_value = None
    objects["PhotoTaker"].take_photo.return_value = "photo.jpg"
    objects["NetworkChecker"].poll.side_effect = subprocess.TimeoutExpired("nmcli", 5)
    app.main()
    objects["ReceiptPrinter"].print_receipt.assert_called_once()
    objects["BatchUploader"].upload.assert_not_called()
