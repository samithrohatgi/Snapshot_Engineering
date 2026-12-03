# Raspberry Pi S3 Photo Uploader

A Python-based photo uploading system designed for a Raspberry Pi Zero W. The application monitors network connectivity and automatically uploads locally stored photos to Amazon S3 when an internet connection is available.

The project is being developed with mock components so that functionality can be implemented and tested without access to the physical Raspberry Pi or AWS infrastructure.

## Project Overview

This application is part of a larger Raspberry Pi photo booth system. Its main
entry point captures photos through a camera module, prints receipts, and uploads
saved photos. It supports single-run, keyboard, and GPIO button triggers.

This project is responsible for managing those photos after capture, ensuring they are reliably uploaded to Amazon S3.

### Intended Workflow

1. The Raspberry Pi boots and starts the GPIO listener when the service is installed.
2. A button press captures a photo locally and prints its receipt.
3. Each cycle checks whether the configured Wi-Fi SSID is connected.
4. When connectivity is available, the uploader identifies pending photos.
5. Pending photos are uploaded to an Amazon S3 bucket over HTTPS.
6. Each local photo is deleted only after its upload is confirmed successful.
7. Failed uploads remain stored locally and are retried during subsequent upload cycles.

## Architecture

The application is divided into four main components:

| Component | Responsibility |
|---|---|
| `PhotoStore` | Discover, manage, and delete locally stored photos |
| `NetworkChecker` | Monitor network connectivity and internet availability |
| `S3Uploader` | Upload photos to Amazon S3 over HTTPS |
| `SyncManager` | Coordinate connectivity checks, batch uploads, retries, and cleanup |

Each component will have mock implementations for local development and testing.

The project is designed to separate hardware-specific functionality from application logic, allowing mock adapters to be replaced with real implementations during deployment.

## Tech Stack

- **Language:** Python 3
- **Hardware:** Raspberry Pi Zero W
- **Network:** UCLA_WEB Wi-Fi
- **Cloud Storage:** Amazon S3
- **Communication:** HTTPS
- **Testing:** pytest
- **Dependency Management:** pip and Python virtual environments

## Repository Structure

```text
pi-s3-uploader/
├── src/                   # Application source code
├── tests/                 # Unit tests and mocks
├── requirements.txt       # Production dependencies
├── requirements-dev.txt   # Development/testing dependencies
├── .gitignore
└── README.md
```

## Getting Started

### Prerequisites

- Python 3
- pip
- Git

### 1. Clone the Repository

```bash
git clone <repository-url>
cd pi-s3-uploader
```

### 2. Create a Virtual Environment

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

### 3. Install Dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

### 4. Configure AWS and test an upload

Copy `.env.example` to `.env` in this directory and fill in your AWS access key
ID and secret access key. If you have temporary credentials, also add
`AWS_SESSION_TOKEN`. Do not commit `.env`; it is ignored by Git.
The main script loads this file before fetching events or creating its S3 client. Existing environment
variables take precedence over values in `.env`.

Confirm that the `snapshot-photo` bucket is in `us-east-2`, or update the region
in `src/batch_uploader.py`. The credentials need `s3:PutObject` permission for
`arn:aws:s3:::snapshot-photo/images/inbox/*`.

To test without Raspberry Pi camera or Wi-Fi dependencies, place a disposable
`.jpg` file in `photos/` and run this from the `photo_transfer` directory:

```bash
python -c "import logging; from dotenv import load_dotenv; load_dotenv(); logging.basicConfig(level=logging.INFO); from src.batch_uploader import BatchUploader; from src.photo_store import PhotoStore; from src.constants import BUCKET; BatchUploader(PhotoStore('photos'), BUCKET).upload()"
```

Check the S3 console under `snapshot-photo/images/inbox/` to confirm the upload.
No files are uploaded if `photos/` is empty or contains no `.jpg` files.
Local photos are deleted only after their upload succeeds. Failed uploads remain
on the SD card for retry. If local deletion fails, the error is logged and the
file may be uploaded again on the next run.

`python -m src.main` runs the full Raspberry Pi workflow and requires its camera,
printer dependencies, and configured Wi-Fi network.

### Event branding on the Pi

Set these in the Pi's own `photo_transfer/.env`:

```dotenv
SNAPSHOT_API_URL=https://your-api-host
UPLOAD_API_KEY=your-booth-api-key
```

Use the API base URL (including its stage prefix, if any), without
`/booth/current-event`. The key is sent in the `x-api-key` header; it is never
printed. Keep the AWS credentials above while uploads still use direct S3 access.

Run `python -m src.main` from `photo_transfer/`. A background worker checks Wi-Fi
at startup, after each capture/print cycle, and every 30 seconds while idle.
When connected, `CurrentEvent` fetches `/booth/current-event`. On an event
change it downloads the permanent `logoUrl`, follows its redirect to S3 without
forwarding the API key, and caches `event/current.json` and `event/logo.png`.
Logo downloads have a 30-second timeout and a 10 MB limit. The logo is flattened
onto white, shrunk to at most 384 dots without enlarging small images, dithered,
and centered on a 576-dot canvas.

Each receipt prints the logo, event name, date, photo, message, and a QR code
linking to the photo in the event gallery, followed by one cut. Unsupported text characters and printer control
characters are removed. Network or logo download failures retain the previous
cached event for offline printing; without a cache the receipt is photo-only.
Receipts use an in-memory snapshot of cached branding, so network refreshes
do not delay capture or change a receipt midway through printing. A first
receipt can be photo-only while the initial branding fetch is still running.
An event without a logo removes the previous logo. Unchanged event IDs do not
trigger another logo download.

To verify on hardware, create an event with a transparent PNG logo, run the
script, and check both cache files and the printed receipt. Disconnect Wi-Fi
and run again to check cached printing. Reconnect and switch the current event
to check that the branding updates.

### Button and keyboard triggers

Run from `photo_transfer/`:

```bash
python3 -m src.main                    # wait for physical button presses (default)
python3 -m src.main_once               # take one photo, print, and try uploads
python3 -m src.main --trigger keyboard  # Enter for each cycle; Ctrl+C to stop
python3 -m src.main --trigger gpio      # wait for physical button presses
```

Keyboard mode still uses the real camera, printer, and uploader. The automated
tests mock these devices so no Pi or AWS access is needed for tests.
A button cycle captures a photo and prints its receipt on the main thread.
Wi-Fi polling, event refreshes, S3 client initialization, and pending uploads
run on one background worker. Capture never waits for network requests.
The worker runs at startup, after each cycle, and every `SYNC_INTERVAL_SECONDS`
(default 30) while idle. Requests while busy are coalesced into a later pass.
This SSID check does not prove internet or DNS availability. Failed uploads
remain on disk for retry. Photos are only selected for upload after printing
finishes, and deleted only after confirmed upload success.
`src.main_once` and `src.main --trigger once` retain synchronous one-shot behavior.

Button and keyboard modes target approximately four seconds from trigger to the
saved photo, then start printing immediately. `CAPTURE_TARGET_SECONDS` in
`src/constants.py` sets the total budget, including camera time. The countdown
subtracts the previous successful camera duration, initially estimated by
`CAMERA_CAPTURE_ESTIMATE_SECONDS` (two seconds). Actual startup, exposure, and
JPEG saving times vary, so the first shot or a sudden timing change can finish
early or late. No extra wait is added after capture, and a camera slower than
the target runs without a countdown. Logs report the actual trigger-to-photo
duration. One-shot testing keeps its immediate-capture behavior.

Terminal logs include local date/time to milliseconds, severity, thread, and
module. Button/keyboard triggers, device initialization, capture, printing,
Wi-Fi checks, branding refreshes, each upload/deletion, and shutdown are logged.
Camera, printing, network checks, and uploads also report elapsed time. The
`photo-sync` thread label distinguishes background network work from `MainThread`.
`src.main_once` uses the same timestamp format.

On the Pi, install the updated requirements into its virtual environment:

```bash
python3 -m pip install -r requirements.txt
```

Set `BUTTON_GPIO` in `src/constants.py` only after confirming the wiring. This must be a
**BCM GPIO number**, not a physical header pin number. The configured pin is `BUTTON_GPIO = 17`;
invalid settings fail before camera/network initialization.
Set `BUTTON_PULL_UP = True` in `src/constants.py` for a normally open button between GPIO and GND (default),
or `BUTTON_PULL_UP = False` for a normally open button between GPIO and 3.3V.
Never apply 5V to a GPIO input. Confirm whether any external board already
provides pull resistors before using these internal-pull configurations.
The old `button_integration/photo_button.py` uses BOARD numbering and a pull-down;
do not copy its pin number directly into `BUTTON_GPIO` or run both listeners.
See the [GPIO Zero button documentation](https://gpiozero.readthedocs.io/en/stable/api_input.html).

GPIO mode uses 50 ms software debounce. It waits for release before accepting
each new press, including at startup. Holding the button does not repeat.
Presses during capture or printing are discarded; background uploads do not block presses; a button still held
when the cycle finishes must be released and pressed again. Cycles run on the
main thread without a press queue. Recoverable cycle failures are logged and
the listener waits for the next press. Ctrl+C and SIGTERM unwind the GPIO context
and release the pin after the worker finishes its active sync. Shutdown can wait
for an active network request or SDK retry; it does not cancel transfers.
A forced kill or power loss cannot perform cleanup.

Before enabling boot startup, verify on hardware: idle without capture, one
capture per press, long holds, rapid presses, ignored presses during printing,
captures during uploads, offline capture/printing, retained failed uploads,
automatic retries after reconnection, and
clean exit with Ctrl+C. Check that the configured GPIO backend is supported by
the Pi OS and that the `snapshot` user can access GPIO, camera, and USB printer.

### Start the GPIO listener at boot

The Python GPIO booth also listens for shutdown presses on `SHUTDOWN_GPIO = 18`
(physical pin 12). Connect that button to GND. A press requests
`sudo -n /usr/sbin/shutdown now` from a GPIO callback, including while the camera,
printer, or uploader is busy. The booth must be running for this button to work.
Presses and command failures appear in timestamped terminal logs. Repeated
presses after an accepted request do not submit more shutdown commands.

Remove any earlier `dtoverlay=gpio-shutdown,...` line from
`/boot/firmware/config.txt`, then reboot, so Python can claim the pin.
The LED data pin has moved to GPIO 21 (physical pin 40); move its data wire there
and stop older LED scripts that still use GPIO 18.

For the `snapshot` account, grant only the required command permission:

```bash
command -v shutdown  # Confirm /usr/sbin/shutdown; adjust command/rule if different
sudo visudo -f /etc/sudoers.d/snapshot-shutdown
```

Add the rule from `deploy/snapshot-shutdown.sudoers`:

```sudoers
snapshot ALL=(root) NOPASSWD: /usr/sbin/shutdown now
```

Save, then run `sudo visudo -c` to validate the configuration. A successful
request starts OS shutdown; wait for shutdown to finish before removing power.
An SSH disconnect or the Python acceptance message alone does not confirm that
shutdown is complete. A button whose signal never changes still needs its
wiring corrected; Python does not fix missing electrical contact.

`deploy/snapshot-booth.service` is prepared for user `snapshot` and the checkout
at `/home/snapshot/Snapshot_Engineering`. Adjust its user and absolute paths if
needed. The service uses the virtual environment directly and the application
loads `.env`; shell activation is unnecessary. Confirm the GPIO settings and
manual hardware checks first, then install it on the Pi:

```bash
sudo cp deploy/snapshot-booth.service /etc/systemd/system/snapshot-booth.service
sudo systemctl daemon-reload
sudo systemctl enable --now snapshot-booth.service
systemctl status snapshot-booth.service
journalctl -u snapshot-booth.service -f
```

To stop the listener before running manual tests:

```bash
sudo systemctl stop snapshot-booth.service
```

Disable boot startup with `sudo systemctl disable --now snapshot-booth.service`.
The service restarts after an unexpected process failure; recovered cycle errors
leave the existing listener running. It can start offline, using cached branding.
See [systemd service documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html).

### 5. Run Tests

Once tests have been implemented:

```bash
python -m pytest
```

## Development Strategy

Development will proceed in stages:

### Phase 1: Local Photo Management
- Identify pending photos in a specified directory.
- Delete photos after confirmed successful uploads.
- Prevent accidental deletion of photos that have not been uploaded.

### Phase 2: Mock Network Connectivity
- Implement a network adapter that reports connectivity status.
- Simulate Wi-Fi disconnections and reconnections.
- Test periodic connectivity checks.

### Phase 3: Mock S3 Uploading
- Simulate HTTP uploads to an S3 bucket.
- Handle successful and failed uploads.
- Test batch uploading and retry behavior.

### Phase 4: Integration
- Combine the components into a continuous synchronization loop.
- Ensure failed uploads remain queued.
- Test recovery after application restarts and interrupted connections.

### Phase 5: Raspberry Pi and AWS Deployment
- Replace mock components with production implementations.
- Integrate with UCLA_WEB connectivity.
- Configure secure S3 uploads.
- Configure automatic application startup on Raspberry Pi boot.
- Validate the complete system using actual photographs.

## Reliability and Security

The uploader is intended to follow these principles:

- **Offline operation:** Photos remain stored locally when internet access is unavailable.
- **Upload confirmation:** Local photos are deleted only after successful upload confirmation.
- **Failure recovery:** Failed uploads are retained for subsequent attempts.
- **Batch processing:** Multiple pending photos are uploaded when connectivity becomes available.
- **Secure transmission:** AWS uploads use HTTPS.
- **Credential protection:** AWS credentials and secrets must never be committed to Git.
- **Modularity:** Hardware and cloud dependencies are isolated behind replaceable interfaces.

## Project Status

**In development — initial environment setup and architecture design.**

The current focus
