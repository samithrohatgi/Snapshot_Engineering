"""Sequential photo triggers; hardware imports are only needed in GPIO mode."""

import logging


class ButtonTrigger:
    """Own a GPIO button and run one photo cycle per fresh press.

    Use as a context manager to release the GPIO pin on shutdown.
    """

    def __init__(self, pin: int, pull_up: bool = True):
        if type(pin) is not int or not 0 <= pin <= 27:
            raise ValueError("Set BUTTON_GPIO in constants.py to a BCM GPIO number (0-27), not a physical header number")
        if type(pull_up) is not bool:
            raise ValueError("BUTTON_PULL_UP in constants.py must be True or False")
        self.pin = pin
        self.pull_up = pull_up
        self._button = None

    def __enter__(self):
        if self._button is not None:
            raise RuntimeError("ButtonTrigger is already open")
        try:
            from gpiozero import Button
        except ImportError as error:
            raise RuntimeError("GPIO mode requires gpiozero; install requirements.txt on the Pi") from error
        self._button = Button(self.pin, pull_up=self.pull_up, bounce_time=0.05)
        logging.getLogger(__name__).info("Button opened on BCM GPIO %s (pull_up=%s)", self.pin, self.pull_up)
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            self._button.close()
            logging.getLogger(__name__).info("Button GPIO released")
        finally:
            self._button = None

    def run(self, cycle):
        """Wait for presses sequentially, discarding presses during a busy cycle."""
        if self._button is None:
            raise RuntimeError("Open ButtonTrigger with a with statement before running it")
        while True:
            # Ignore a button held during startup or during a busy cycle.
            self._button.wait_for_release()
            logging.getLogger(__name__).info("Ready for button press")
            self._button.wait_for_press()
            logging.getLogger(__name__).info("Button press detected")
            run_safely(cycle)


def run_safely(cycle):
    try:
        cycle()
    except Exception:
        # KeyboardInterrupt and SystemExit intentionally propagate to cleanup.
        logging.getLogger(__name__).exception("Photo cycle failed; waiting for another press")


def listen_keyboard(cycle):
    while True:
        logging.getLogger(__name__).info("Ready: press Enter to take a photo (Ctrl+C to stop)")
        try:
            input()
        except EOFError:
            logging.getLogger(__name__).info("Keyboard input closed")
            return
        logging.getLogger(__name__).info("Keyboard trigger received")
        run_safely(cycle)


