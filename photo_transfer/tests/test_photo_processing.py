from PIL import Image, ImageDraw

from src.photo_processing import prepare_logo, prepare_watermark


def test_transparent_small_logo_is_white_and_not_enlarged():
    image = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((10, 5, 29, 14), fill="black")
    logo = prepare_logo(image)
    assert logo.mode == "1" and logo.size == (576, 20)
    assert logo.convert("L").point(lambda value: 255 - value).getbbox() == (278, 5, 298, 15)
    assert logo.convert("L").histogram()[255] > 0.95 * 576 * 20


def test_large_logo_is_shrunk_and_centered():
    logo = prepare_logo(Image.new("RGB", (768, 200), "black"))
    assert logo.size == (576, 100)
    assert logo.convert("L").point(lambda value: 255 - value).getbbox() == (96, 0, 480, 100)


def test_watermark_is_solid_cropped_and_centered():
    # White background with black and blue marks: both colors print solid, the margin is cropped.
    image = Image.new("RGBA", (1000, 1000), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((200, 400, 499, 599), fill="black")
    draw.rectangle((500, 400, 799, 599), fill=(90, 122, 191))
    mark = prepare_watermark(image, target_width=192)
    assert mark.mode == "1" and mark.size == (576, 64)
    pixels = mark.convert("L")
    assert pixels.point(lambda value: 255 - value).getbbox() == (192, 0, 384, 64)
    assert pixels.crop((192, 0, 384, 64)).getextrema() == (0, 0)
