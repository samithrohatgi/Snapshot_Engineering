import logging
import secrets
import string
import subprocess
from pathlib import Path

from .constants import PHOTO_DIRECTORY

# Photo IDs go in each receipt's QR link, so they're short: 7 random letters/digits
# (62^7 = 3.5 trillion), a ~1 in 280,000 chance of a repeat in a 5,000-photo event.
PHOTO_ID_LENGTH = 7
PHOTO_ID_CHARS = string.ascii_letters + string.digits


def new_photo_id():
    return "".join(secrets.choice(PHOTO_ID_CHARS) for _ in range(PHOTO_ID_LENGTH))


class PhotoTaker:
    def __init__(self, storage_path):
        self.storage_path = storage_path
        Path(self.storage_path).mkdir(parents=True, exist_ok=True)
        self.logs = logging.getLogger(__name__);

    def take_photo(self):
        """Capture a photo. Returns its path, or None if the capture failed."""
        try:
            temporary_path = self._new_temporary_path()
            subprocess.run(
                ["rpicam-still", "-n", "-t", "500", "--encoding", "jpg", "-o", str(temporary_path)],
                capture_output=True, 
                text=True,
                check=True,
                timeout=15,
            )
            photo_path = temporary_path.rename(temporary_path.with_suffix(".jpg"))

        except subprocess.CalledProcessError as error:
            self.logs.error("Camera capture failed: %s", error.stderr)
            return self._fail(temporary_path)

        except subprocess.TimeoutExpired as error:
            diagnostics = error.stderr or error.stdout or "No camera output captured"
            if isinstance(diagnostics, bytes):
                diagnostics = diagnostics.decode("utf-8", errors="replace")
            self.logs.error("Camera capture timed out after %s seconds: %s", error.timeout, diagnostics.strip())
            return self._fail(temporary_path)

        except FileNotFoundError:
            self.logs.exception("Camera command not found")
            return self._fail(temporary_path)

        except OSError:
            self.logs.exception("Operating system error during capture")
            return self._fail(temporary_path)

        return photo_path


    def _new_temporary_path(self) -> Path:
        """A <photo id>.tmp path whose ID no photo still waiting on this Pi uses."""
        while True:
            temporary_path = Path(self.storage_path) / f"{new_photo_id()}.tmp"
            # exists() also catches IDs differing only in case on case-insensitive disks.
            if not temporary_path.exists() and not temporary_path.with_suffix(".jpg").exists():
                return temporary_path

    def _fail(self, temp_path: Path):
        temp_path.unlink(missing_ok = True)
        return None
        

if __name__ == "__main__":
    camera = PhotoTaker(PHOTO_DIRECTORY)
    camera.take_photo()
