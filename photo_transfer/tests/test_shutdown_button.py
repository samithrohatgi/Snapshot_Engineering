import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import shutdown_button


@pytest.fixture
def hardware(monkeypatch):
    button = Mock()
    factory = Mock(return_value=button)
    command = Mock()
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=factory))
    monkeypatch.setattr(shutdown_button.subprocess, "run", command)
    return button, factory, command


def test_press_requests_shutdown_once_and_cleanup_releases_pin(hardware):
    button, factory, command = hardware
    with shutdown_button.ShutdownButton(18):
        factory.assert_called_once_with(18, pull_up=True, bounce_time=0.05)
        command.assert_not_called()
        button.when_pressed()
        button.when_pressed()
    command.assert_called_once_with(
        ["sudo", "-n", "/usr/sbin/shutdown", "now"],
        check=True, capture_output=True, text=True, timeout=10,
    )
    button.close.assert_called_once()


@pytest.mark.parametrize("error", [
    subprocess.CalledProcessError(1, ["sudo"]),
    subprocess.TimeoutExpired(["sudo"], 10),
    FileNotFoundError("sudo"),
])
def test_shutdown_failure_is_logged_and_next_press_retries(hardware, caplog, error):
    button, _, command = hardware
    command.side_effect = [error, None]
    with shutdown_button.ShutdownButton(18):
        button.when_pressed()
        button.when_pressed()
    assert command.call_count == 2
    assert "Shutdown failed" in caplog.text


def test_interrupt_releases_shutdown_gpio(hardware):
    button, _, command = hardware
    with pytest.raises(KeyboardInterrupt):
        with shutdown_button.ShutdownButton(18):
            raise KeyboardInterrupt
    button.close.assert_called_once()
    command.assert_not_called()


def test_real_gpiozero_edge_triggers_shutdown_callback(monkeypatch):
    gpiozero = pytest.importorskip("gpiozero")
    from gpiozero.pins.mock import MockFactory

    factory = MockFactory()
    monkeypatch.setattr(gpiozero.Device, "pin_factory", factory)
    command = Mock()
    monkeypatch.setattr(shutdown_button.subprocess, "run", command)
    with shutdown_button.ShutdownButton(19):
        pin = factory.pin(19)
        assert pin.state is True
        command.assert_not_called()
        pin.drive_low()  # Real GPIO Zero event dispatch; do not invoke the callback directly.
        command.assert_called_once()
    factory.close()
