"""Turn a photo into a black and white image for the thermal printer.

Pipeline: photo -> resize -> grayscale -> exposure correction -> dither -> result

Copied from printer_test/photo_processing.py so the Pi app can use it.
Keep the two in sync.

Usage (from photo_transfer/):
  python -m src.photo_processing INPUT OUTPUT [METHOD] [--pixel-size N]
  METHOD: floyd-steinberg (Pillow, default), floyd-steinberg-python, atkinson, or random.
"""

import argparse
from math import ceil

import numpy as np
from PIL import Image, ImageOps

from .constants import LOGO_MAX_WIDTH, PRINT_WIDTH_PX, WATERMARK_WIDTH

# Exposure targets on the 0-255 scale. Every photo is shifted and scaled so
# its center brightness and contrast (standard deviation) approach these
# targets before clipping to the printable range.
# The mean sits well above mid-gray (128) because printed dots spread and
# come out darker than the file: 128 gave ~50% black dots but printed ~70% dark.
# 180 gives ~31% black dots. Raise it to print lighter, lower it for darker.
TARGET_MEAN = 220
TARGET_STD = 80
# Caps the contrast boost, so a near-black or flat photo comes out dim
# instead of turning into amplified sensor noise.
MAX_GAIN = 2.0

# Measure exposure in the central 50% of the width and height.
# Use 1.0 to restore whole-image metering; smaller values focus on the subject.
EXPOSURE_CENTER_FRACTION = 0.5

# Dither grid size: each dithered pixel prints as an N x N block of dots.
DITHER_PIXEL_SIZE = 1

# Error diffusion kernels as (dx, dy, weight) offsets from the current pixel.
# Each pixel's rounding error is pushed onto neighbors not yet visited.
KERNELS = {
  # Spreads all of the error: smooth gradients, the standard choice.
  "floyd-steinberg-python": [
    (1, 0, 7 / 16),
    (-1, 1, 3 / 16), (0, 1, 5 / 16), (1, 1, 1 / 16),
  ],
  # Spreads only 6/8 of the error: punchier contrast and cleaner highlights,
  # which tends to suit thermal paper.
  "atkinson": [
    (1, 0, 1 / 8), (2, 0, 1 / 8),
    (-1, 1, 1 / 8), (0, 1, 1 / 8), (1, 1, 1 / 8),
    (0, 2, 1 / 8),
  ],
}

# Every dither method: the error diffusion kernels above, plus "random", where
# each pixel is black with a probability set by how dark it is. Random gives a
# film-grain look with no patterns, but loses more fine detail.
METHODS = ["floyd-steinberg", *KERNELS, "random"]


def prepare_logo(source, max_width=LOGO_MAX_WIDTH, width=PRINT_WIDTH_PX):
  """Flatten transparency, shrink only, dither, and center on white paper."""
  img = ImageOps.exif_transpose(source).convert("RGBA")
  img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img).convert("L")
  img = ImageOps.autocontrast(img, cutoff=1)
  limit = min(max_width, width)
  if img.width > limit:
    img = img.resize((limit, max(1, round(img.height * limit / img.width))), Image.LANCZOS)
  img = img.convert("1")
  canvas = Image.new("1", (width, img.height), 1)
  canvas.paste(img, ((width - img.width) // 2, 0))
  return canvas


def prepare_watermark(source, target_width=WATERMARK_WIDTH, width=PRINT_WIDTH_PX):
  """Solid black logo with no background: crop to the drawing, scale, threshold, center."""
  img = source.convert("RGBA")
  img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img).convert("L")
  # Every non-white color (black ink and the blue accents) prints solid black.
  ink = img.point(lambda value: 255 if value < 200 else 0)
  img = img.crop(ink.getbbox() or (0, 0, *img.size))
  img = img.resize((target_width, max(1, round(img.height * target_width / img.width))), Image.LANCZOS)
  img = img.point(lambda value: 0 if value < 200 else 255).convert("1", dither=Image.Dither.NONE)
  canvas = Image.new("1", (width, img.height), 1)
  canvas.paste(img, ((width - img.width) // 2, 0))
  return canvas


def resize_to_width(photo, width=PRINT_WIDTH_PX):
  """Load a photo (file path or PIL image) and scale it to the print width.

  The EXIF rotation is applied first so the width is measured on the photo as
  it should be viewed. The aspect ratio is kept, and small photos are scaled
  up so every print fills the paper.
  """
  img = photo if isinstance(photo, Image.Image) else Image.open(photo)
  img = ImageOps.exif_transpose(img)
  height = max(1, round(img.height * width / img.width))
  return img.resize((width, height), Image.LANCZOS)


def to_grayscale(img):
  """Convert an image to grayscale (mode "L")."""
  return img.convert("L")


def correct_exposure(
  gray, target_mean=TARGET_MEAN, target_std=TARGET_STD,
  center_fraction=EXPOSURE_CENTER_FRACTION,
):
  """Meter the center of the photo, then correct exposure across the full image.

  center_fraction is the fraction of both width and height used for metering.
  The central region sets the mean and contrast, reducing the influence of
  background around the edges. No pixels are cropped from the output.
  Values pushed past black or white are clipped, and MAX_GAIN limits contrast.
  """
  if not 0 < center_fraction <= 1:
    raise ValueError("center_fraction must be greater than 0 and at most 1")
  pixels = np.asarray(gray, dtype=np.float32)
  height, width = pixels.shape
  meter_width = max(1, round(width * center_fraction))
  meter_height = max(1, round(height * center_fraction))
  left = (width - meter_width) // 2
  top = (height - meter_height) // 2
  center = pixels[top:top + meter_height, left:left + meter_width]
  mean, std = center.mean(), center.std()
  gain = min(target_std / std, MAX_GAIN) if std > 0 else 1.0
  corrected = (pixels - mean) * gain + target_mean
  return Image.fromarray(np.clip(corrected, 0, 255).round().astype(np.uint8))


def dither(gray, method="floyd-steinberg", pixel_size=DITHER_PIXEL_SIZE):
  """Return a black and white (mode "1") dithered copy of a grayscale image.

  Floyd-Steinberg uses Pillow by default; "floyd-steinberg-python" selects
  the original implementation.
  pixel_size sets the dither grid: each dithered pixel prints as a
  pixel_size x pixel_size block of dots. 1 dithers every dot; larger values
  give a coarser, bolder pattern. The output is the same size as the input.
  """
  if pixel_size < 1:
    raise ValueError("pixel_size must be at least 1")
  # Average each block down to a single pixel; it gets scaled back up below.
  small = gray
  if pixel_size > 1:
    small = gray.resize(
      (ceil(gray.width / pixel_size), ceil(gray.height / pixel_size)), Image.BOX
    )
  if method == "floyd-steinberg":
    bitmap = small.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
  else:
    pixels = np.asarray(small, dtype=np.float32)
    if method == "random":
      out = random_threshold(pixels)
    else:
      out = error_diffusion(pixels, KERNELS[method])
    bitmap = Image.fromarray(out)

  # Blow each dithered pixel up into a solid block, trimmed to the input size.
  if pixel_size == 1:
    return bitmap
  blocks = bitmap.resize((small.width * pixel_size, small.height * pixel_size), Image.Resampling.NEAREST)
  return blocks.crop((0, 0, gray.width, gray.height))


def random_threshold(pixels):
  """Make each pixel black with probability 1 - brightness / 255. Returns True for white.

  A pixel at brightness 64 comes out black 75% of the time, so every area
  keeps its average tone, but as random grain instead of an even pattern.
  """
  return pixels > np.random.default_rng().uniform(0, 255, pixels.shape)


def error_diffusion(pixels, kernel):
  """Round each pixel to black or white, pushing the rounding error onto its
  neighbors as weighted by kernel. Returns True for white.
  """
  same_row = [(dx, w) for dx, dy, w in kernel if dy == 0]
  later_rows = [(dx, dy, w) for dx, dy, w in kernel if dy > 0]

  # Pad the sides and bottom so error pushed off the edge lands in unused cells.
  height, width = pixels.shape
  pad = max(abs(dx) for dx, _, _ in kernel)
  extra_rows = max(dy for _, dy, _ in kernel)
  buf = np.zeros((height + extra_rows, width + 2 * pad), dtype=np.float32)
  buf[:height, pad:pad + width] = pixels
  out = np.empty((height, width), dtype=bool)

  for y in range(height):
    # The left-to-right pass is inherently sequential, so it runs on a plain
    # list (much faster than indexing numpy one element at a time).
    row = buf[y].tolist()
    errors = [0.0] * len(row)
    for x in range(pad, pad + width):
      old = row[x]
      new = 255.0 if old >= 128 else 0.0
      row[x] = new
      error = errors[x] = old - new
      for dx, w in same_row:
        row[x + dx] += error * w
    out[y] = np.array(row[pad:pad + width]) > 0
    # Error for the rows below can be added for the whole row at once.
    errors = np.array(errors, dtype=np.float32)
    for dx, dy, w in later_rows:
      buf[y + dy] += np.roll(errors, dx) * w
  return out


def process_photo(
  photo, method="floyd-steinberg", width=PRINT_WIDTH_PX, pixel_size=DITHER_PIXEL_SIZE
):
  """Run the full pipeline: photo -> resize -> grayscale -> exposure correction -> dither."""
  resized = resize_to_width(photo, width)
  gray = to_grayscale(resized)
  exposed = correct_exposure(gray)
  return dither(exposed, method, pixel_size)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description="Turn a photo into a print-ready black and white image.")
  parser.add_argument("input", help="photo to process")
  parser.add_argument("output", help="where to save the result, e.g. out.png")
  parser.add_argument("method", nargs="?", default="floyd-steinberg", choices=METHODS)
  parser.add_argument(
    "--pixel-size", type=int, default=DITHER_PIXEL_SIZE,
    help=f"dither grid size in dots, e.g. 2 for 2x2 blocks (default {DITHER_PIXEL_SIZE})",
  )
  args = parser.parse_args()
  process_photo(args.input, args.method, pixel_size=args.pixel_size).save(args.output)
