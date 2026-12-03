import subprocess
from pathlib import Path

import pytest
import re

from src.photo_taker import PhotoTaker


@pytest.fixture
def camera(tmp_path):
  return PhotoTaker(tmp_path)


def fake_rpicam(error=None):
  """Stand-in for subprocess.run that writes a file where rpicam-still would."""
  def run(command, **kwargs):
    Path(command[command.index("-o") + 1]).write_bytes(b"fake jpeg")
    if error is not None:
      raise error
    return subprocess.CompletedProcess(command, 0, "", "")
  return run


def test_take_photo_returns_path(camera, tmp_path, monkeypatch):
  monkeypatch.setattr("src.photo_taker.subprocess.run", fake_rpicam())

  photo = camera.take_photo()

  assert photo.suffix == ".jpg"
  assert re.fullmatch(r"[A-Za-z0-9]{7}", photo.stem)
  assert photo.read_bytes() == b"fake jpeg"
  # The temporary file was renamed, not left behind.
  assert list(tmp_path.iterdir()) == [photo]


@pytest.mark.parametrize(
  "error",
  [
    subprocess.CalledProcessError(1, ["rpicam-still"], stderr="no cameras available"),
    subprocess.TimeoutExpired(["rpicam-still"], 15),
    FileNotFoundError("rpicam-still"),
  ],
)
def test_failed_capture_returns_none(camera, tmp_path, monkeypatch, error):
  monkeypatch.setattr("src.photo_taker.subprocess.run", fake_rpicam(error))

  assert camera.take_photo() is None
  # The partial capture was cleaned up.
  assert list(tmp_path.iterdir()) == []


def test_photo_id_skips_ids_still_on_the_pi(camera, tmp_path, monkeypatch):
  (tmp_path / "aaaaaaa.jpg").write_bytes(b"waiting to upload")
  ids = iter(["aaaaaaa", "bbbbbbb"])
  monkeypatch.setattr("src.photo_taker.new_photo_id", lambda: next(ids))
  monkeypatch.setattr("src.photo_taker.subprocess.run", fake_rpicam())

  assert camera.take_photo() == tmp_path / "bbbbbbb.jpg"
  assert (tmp_path / "aaaaaaa.jpg").read_bytes() == b"waiting to upload"


@pytest.mark.parametrize("stderr", [b"camera frontend timed out", "camera frontend timed out"])
def test_timeout_logs_camera_diagnostics(camera, tmp_path, monkeypatch, caplog, stderr):
  error = subprocess.TimeoutExpired(["rpicam-still"], 15, stderr=stderr)
  monkeypatch.setattr("src.photo_taker.subprocess.run", fake_rpicam(error))

  assert camera.take_photo() is None

  assert "timed out after 15 seconds" in caplog.text
  assert "camera frontend timed out" in caplog.text
  assert caplog.records[-1].exc_info is None
  assert list(tmp_path.iterdir()) == []
