import io
import json
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from PIL import Image

from src.current_event import CurrentEvent, MAX_LOGO_BYTES, _LogoRedirectHandler


@pytest.fixture
def event():
    return dict(eventId="7", name="Party", date="2026-12-05", location="Pauley",
                room="Room 1", message="Thanks!", logoUrl="https://api.example/events/7/logo")


def png():
    data = io.BytesIO()
    image = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    image.putpixel((20, 10), (0, 0, 0, 255))
    image.save(data, format="PNG")
    return data.getvalue()


def respond(manager, contents):
    responses = []
    for content in contents:
        if isinstance(content, Exception):
            responses.append(content)
            continue
        response = Mock()
        response.read.return_value = content
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock(return_value=False)
        responses.append(context)
    manager.opener.open = Mock(side_effect=responses)


def test_refresh_and_offline_cache(tmp_path, event):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(event).encode(), png(), json.dumps(event).encode()])
    manager.refresh_event()
    assert manager.load_event() == event
    with Image.open(manager.logo_path) as logo:
        assert logo.mode == "1" and logo.size == (576, 20)
    first, second = manager.opener.open.call_args_list
    assert first.args[0].full_url.endswith("/booth/current-event")
    assert second.args[0].get_header("X-api-key") == "secret"
    assert second.kwargs["timeout"] == 30
    manager.refresh_event()
    assert manager.opener.open.call_count == 3  # same ID: metadata only
    manager.opener.open.side_effect = OSError("offline")
    manager.refresh_event()
    assert CurrentEvent(tmp_path).load_event() == event
    assert manager.logo_path.exists()


def test_failed_logo_keeps_old_event_and_logo(tmp_path, event):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(event).encode(), png()])
    manager.refresh_event()
    old_logo = manager.logo_path.read_bytes()
    changed = dict(event, eventId="8", logoUrl="https://api.example/events/8/logo")
    respond(manager, [json.dumps(changed).encode(), OSError("download failed")])
    manager.refresh_event()
    assert manager.load_event() == event
    assert manager.logo_path.read_bytes() == old_logo
    respond(manager, [json.dumps(changed).encode(), png()])
    manager.refresh_event()
    assert manager.load_event() == changed


def test_new_event_without_logo_removes_old_logo(tmp_path, event):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(event).encode(), png()])
    manager.refresh_event()
    changed = dict(event, eventId="8", logoUrl=None)
    respond(manager, [json.dumps(changed).encode()])
    manager.refresh_event()
    assert manager.load_event() == changed
    assert not manager.logo_path.exists()


@pytest.mark.parametrize("event_id", ["../bad", "", "x" * 129, 7])
def test_invalid_event_id(tmp_path, event, event_id):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(dict(event, eventId=event_id)).encode()])
    assert manager.fetch_current_event() is None


def test_oversized_logo_not_committed(tmp_path, event):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(event).encode(), b"x" * (MAX_LOGO_BYTES + 1)])
    manager.refresh_event()
    assert not manager.json_path.exists()


def test_redirect_does_not_send_api_key_to_s3():
    request = Request("https://api.example/events/7/logo", headers={"x-api-key": "secret"})
    redirected = _LogoRedirectHandler().redirect_request(
        request, None, 302, "Found", {}, "https://bucket.s3.amazonaws.com/logo?signature=test")
    assert redirected.get_header("X-api-key") is None


def test_foreign_logo_url_never_receives_key(tmp_path, event):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(dict(event, logoUrl="https://other.example/logo")).encode()])
    manager.refresh_event()
    assert manager.opener.open.call_count == 1
    assert not manager.json_path.exists()


def test_missing_configuration_and_corrupt_cache(tmp_path):
    manager = CurrentEvent(tmp_path, api_url="")
    manager.json_path.write_text("broken json")
    assert manager.load_event() is None
    assert manager.fetch_current_event() is None


def test_logo_http_error_reports_step_without_secrets(tmp_path, event, caplog):
    manager = CurrentEvent(tmp_path, "https://api.example", "private-api-key")
    error = HTTPError("https://bucket.example/logo?signature=private-signature", 403,
                      "private-server-response", {}, None)
    respond(manager, [json.dumps(event).encode(), error])
    manager.refresh_event()
    assert "while downloading logo: HTTP 403" in caplog.text
    assert "private" not in caplog.text
    assert "bucket.example" not in caplog.text


def test_foreign_logo_error_explains_configuration(tmp_path, event, caplog):
    manager = CurrentEvent(tmp_path, "https://api.example", "secret")
    respond(manager, [json.dumps(dict(event, logoUrl="https://other.example/logo")).encode()])
    manager.refresh_event()
    assert "while validating logo URL: Logo link must belong to the configured API" in caplog.text
