import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import triggers


def open_trigger(monkeypatch, button):
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=Mock(return_value=button)))
    return triggers.ButtonTrigger(17)


def test_gpio_waits_before_capture_and_requires_release_after_each_cycle(monkeypatch):
    button = Mock()
    cycle = Mock()
    order = []

    def release():
        order.append("release")
        # A held button blocks here; it cannot cause a second capture.
        if cycle.call_count == 2:
            raise KeyboardInterrupt

    def press():
        order.append("press")
        assert cycle.call_count == order.count("press") - 1

    def capture():
        order.append("cycle")

    button.wait_for_release.side_effect = release
    button.wait_for_press.side_effect = press
    cycle.side_effect = capture
    with pytest.raises(KeyboardInterrupt):
        with open_trigger(monkeypatch, button) as trigger:
            trigger.run(cycle)
    assert order == ["release", "press", "cycle", "release", "press", "cycle", "release"]


def test_busy_presses_are_discarded_and_busy_held_button_requires_release(monkeypatch):
    # Model the same level-based waits as gpiozero, with state transitions
    # occurring during the busy cycle and later while waiting for a new press.
    state = {"pressed": True}  # Held at startup: ignore until released.
    captures = []

    def release():
        assert state["pressed"]
        if len(captures) == 2:
            raise KeyboardInterrupt
        state["pressed"] = False

    def press():
        assert not state["pressed"]
        state["pressed"] = True

    def cycle():
        captures.append("photo")
        # Extra complete presses while busy must never enqueue more work.
        for _ in range(3):
            state["pressed"] = False
            state["pressed"] = True

    button = SimpleNamespace(wait_for_release=release, wait_for_press=press, close=Mock())
    with pytest.raises(KeyboardInterrupt):
        with open_trigger(monkeypatch, button) as trigger:
            trigger.run(cycle)
    assert captures == ["photo", "photo"]


def test_gpio_failure_returns_to_waiting(monkeypatch, caplog):
    button = Mock()
    button.wait_for_press.side_effect = [None, None, KeyboardInterrupt]
    cycle = Mock(side_effect=[OSError("printer unavailable"), None])
    with pytest.raises(KeyboardInterrupt):
        with open_trigger(monkeypatch, button) as trigger:
            trigger.run(cycle)
    assert cycle.call_count == 2
    assert "Photo cycle failed" in caplog.text


def test_keyboard_eof_does_not_capture(monkeypatch):
    monkeypatch.setattr("builtins.input", Mock(side_effect=EOFError))
    cycle = Mock()
    triggers.listen_keyboard(cycle)
    cycle.assert_not_called()


def test_button_configuration_and_debounce(monkeypatch):
    factory = Mock()
    monkeypatch.setitem(sys.modules, "gpiozero", SimpleNamespace(Button=factory))
    with triggers.ButtonTrigger(17, False):
        factory.assert_called_once_with(17, pull_up=False, bounce_time=0.05)
    factory.return_value.close.assert_called_once()


def test_run_requires_open_button():
    with pytest.raises(RuntimeError, match="with statement"):
        triggers.ButtonTrigger(17).run(Mock())


def test_button_closes_if_initialization_fails(monkeypatch):
    button = Mock()
    with pytest.raises(OSError):
        with open_trigger(monkeypatch, button):
            raise OSError("camera unavailable")
    button.close.assert_called_once()
