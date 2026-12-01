from PIL import Image, ImageDraw

from src.photo_processing import prepare_logo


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
