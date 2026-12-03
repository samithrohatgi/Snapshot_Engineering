from unittest.mock import Mock

import pytest

from src import main_once as app


@pytest.mark.parametrize("online", [True, False])
def test_main_runs_one_full_cycle_without_button_configuration(monkeypatch, online):
    monkeypatch.setattr(app, "configure_logging", Mock())
    objects = {}
    for name in ("CurrentEvent", "PhotoStore", "NetworkChecker", "BatchUploader", "PhotoTaker", "ReceiptPrinter"):
        instance = Mock()
        monkeypatch.setattr(app, name, Mock(return_value=instance))
        objects[name] = instance
    monkeypatch.setenv("BUTTON_GPIO", "invalid")
    monkeypatch.setattr(app, "load_dotenv", Mock())
    objects["CurrentEvent"].refresh_event.side_effect = lambda: app.load_dotenv.assert_called_once()
    objects["PhotoTaker"].take_photo.return_value = "photo.jpg"
    objects["NetworkChecker"].poll.return_value = online
    event = objects["CurrentEvent"].load_event.return_value

    app.main()

    objects["PhotoTaker"].take_photo.assert_called_once()
    objects["ReceiptPrinter"].print_receipt.assert_called_once_with(
        "photo.jpg", event, objects["CurrentEvent"].logo_path
    )
    objects["NetworkChecker"].poll.assert_called_once()
    assert objects["BatchUploader"].upload.call_count == int(online)
