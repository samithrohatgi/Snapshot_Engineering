"""Fetch booth branding and cache it so receipts also work offline."""

import io
import json
import logging
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image

from .constants import EVENT_DIR
from .photo_processing import prepare_logo

MAX_LOGO_BYTES = 10 * 1024 * 1024
MAX_EVENT_BYTES = 64 * 1024


def _error_summary(error):
    """Describe failures without exposing URLs, headers, or server responses."""
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        return f"network error ({type(error.reason).__name__})"
    if isinstance(error, ValueError) and str(error) in (
        "Event response exceeds size limit", "Invalid event response",
        "Logo link must belong to the configured API",
    ):
        return str(error)
    if isinstance(error, OSError) and error.errno is not None:
        return f"{type(error).__name__} (errno {error.errno})"
    return type(error).__name__


class _LogoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            # The API key authenticates the permanent API link, not S3.
            redirected.remove_header("X-api-key")
        return redirected


class CurrentEvent:
    def __init__(self, directory=EVENT_DIR, api_url=None, api_key=None):
        self.directory = Path(directory)
        self.json_path = self.directory / "current.json"
        self.logo_path = self.directory / "logo.png"
        self.api_url = (api_url if api_url is not None else os.getenv("SNAPSHOT_API_URL", "")).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("UPLOAD_API_KEY", "")
        self.logs = logging.getLogger(__name__)
        self.opener = build_opener(_LogoRedirectHandler())

    def _get(self, url, limit, timeout):
        request = Request(url, headers={"x-api-key": self.api_key})
        with self.opener.open(request, timeout=timeout) as response:
            content = response.read(limit + 1)
        if len(content) > limit:
            raise ValueError("Event response exceeds size limit")
        return content

    @staticmethod
    def _valid_event(event):
        return (
            isinstance(event, dict)
            and isinstance(event.get("eventId"), str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", event["eventId"]) is not None
            and all(event.get(key) is None or isinstance(event[key], str)
                    for key in ("name", "date", "location", "room", "message", "logoUrl"))
        )

    def fetch_current_event(self):
        """Return the whole event, or None if unconfigured or unavailable."""
        if not self.api_url:
            return None
        try:
            event = json.loads(self._get(f"{self.api_url}/booth/current-event", MAX_EVENT_BYTES, 5))
            if not self._valid_event(event):
                raise ValueError("Invalid event response")
            return event
        except Exception as error:
            # Do not log request URLs or headers, which may contain credentials.
            self.logs.warning("Could not fetch current event: %s; using cached branding", _error_summary(error))
            return None

    def fetch_current_event_id(self):
        event = self.fetch_current_event()
        return event and event["eventId"]

    def load_event(self):
        try:
            event = json.loads(self.json_path.read_text(encoding="utf-8"))
            return event if self._valid_event(event) else None
        except (OSError, ValueError):
            return None

    def refresh_event(self):
        """Commit a changed event only after its logo is downloaded and prepared."""
        event = self.fetch_current_event()
        if event is None:
            return
        saved = self.load_event()
        if saved and saved["eventId"] == event["eventId"]:
            return
        step = "creating event cache directory"
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            logo = None
            if event.get("logoUrl"):
                step = "validating logo URL"
                logo_url = urljoin(self.api_url + "/", event["logoUrl"])
                # Only send the API key to the configured API's origin.
                if urlsplit(logo_url)[:2] != urlsplit(self.api_url)[:2]:
                    raise ValueError("Logo link must belong to the configured API")
                step = "downloading logo"
                content = self._get(logo_url, MAX_LOGO_BYTES, 30)
                step = "preparing logo image"
                with Image.open(io.BytesIO(content)) as source:
                    logo = prepare_logo(source)
            step = "writing event metadata"
            json_tmp = self.json_path.with_suffix(".json.tmp")
            json_tmp.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
            if logo is not None:
                step = "saving prepared logo"
                logo_tmp = self.logo_path.with_suffix(".png.tmp")
                logo.save(logo_tmp, format="PNG")
                os.replace(logo_tmp, self.logo_path)
            else:
                step = "removing previous logo"
                self.logo_path.unlink(missing_ok=True)
            step = "committing event metadata"
            os.replace(json_tmp, self.json_path)
            self.logs.info("Cached branding for event %s", event["eventId"])
        except Exception as error:
            self.logs.warning(
                "Could not refresh event branding while %s: %s; will retry next time online",
                step, _error_summary(error),
            )
