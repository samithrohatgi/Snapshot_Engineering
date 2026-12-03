PHOTO_DIRECTORY = "photos/"
EVENT_DIR = "event/"
EVENT_JSON = EVENT_DIR + "current.json"
LOGO_PATH = EVENT_DIR + "logo.png"
LOGO_MAX_WIDTH = 384
WATERMARK_PATH = "assets/snapshot_logo.png"
WATERMARK_WIDTH = 192        # dots (~24 mm) for the Snapshot logo at the end of each receipt
NETWORK = "samith’s iphone"
SYSTEM = "Pi"
BUCKET = "snapshot-photo"

BUTTON_GPIO = 22          # Set to the wired BCM GPIO number (0-27), not a header pin
BUTTON_PULL_UP = True       # True: button to GND; False: button to 3.3V
SHUTDOWN_GPIO = 18          # Physical pin 12; button to GND
SHUTDOWN_PULL_UP = True
CAPTURE_TARGET_SECONDS = 4.0       # Approximate trigger-to-saved-photo time, including capture
CAMERA_CAPTURE_ESTIMATE_SECONDS = 2.0  # Initial estimate; updated after each successful capture
SYNC_INTERVAL_SECONDS = 30  # Retry pending uploads in the background while idle

LED_COUNT  = 35
LED_PIN    = 21          # Physical pin 40; GPIO18 is reserved for shutdown
BRIGHTNESS = 60          # 0-255, keep low while testing

FLASH_COUNT = 3
FLASH_ON    = 0.15       # seconds white is on
FLASH_OFF   = 0.15       # seconds between flashes
FRAME_DELAY = 0.02

PRINTER_VENDOR_ID  = 0x0416   # tested POS80 thermal printer
PRINTER_PRODUCT_ID = 0x5011
PRINTER_TIMEOUT_MS = 10000    # longest one USB write may block, e.g. out of paper
PRINT_WIDTH_PX     = 576      # printable dots: 576 for 80mm paper, 384 for 58mm
SPACER_LINES       = 1        # blank lines after each receipt element
LOGO_TOP_LINES     = 3        # blank lines above the event logo, before the cut
