import argparse
import logging
from pathlib import Path

from dotenv import load_dotenv

from .photo_booth import PhotoBooth


def main(argv=None):
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Capture, print, and upload booth photos")
    parser.add_argument("--trigger", choices=("once", "keyboard", "gpio"), default="once")
    args = parser.parse_args(argv)

    try:
        booth = PhotoBooth(trigger=args.trigger)
    except ValueError as error:
        parser.error(str(error))
    booth.run()


if __name__ == "__main__":
    main()
