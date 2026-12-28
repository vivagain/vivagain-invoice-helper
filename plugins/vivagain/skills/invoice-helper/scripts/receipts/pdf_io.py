"""PDF の読み込み、ページ画像の取り出し、分割。画像は再圧縮しない。"""
import logging
import sys
from pathlib import Path

from . import InvoiceError, page_view

_WHEEL = Path(__file__).resolve().parent.parent / "vendor/pypdf-7.4.2-py3-none-any.whl"
sys.path.insert(0, str(_WHEEL))

from pypdf import PdfReader, PdfWriter  # noqa: E402

logging.getLogger("pypdf").setLevel(logging.ERROR)


# 画像の一部や全部を隠したり、色を変えたりする指定
_MASK_KEYS = ("/SMask", "/Mask", "/ImageMask", "/Decode", "/OC")
_DEVICE_SPACES = {"/DeviceGray": 1, "/DeviceRGB": 3}
_COLOR_COUNTS = (1, 3)  # 4色の JPEG は、PDF と単体で色の扱いが違う
_JPEG_FRAMES = (0xC0, 0xC1, 0xC2)  # 画像の大きさが書かれた区画


def open_pdf(path):
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise InvoiceError(f"パスワード付きの PDF は読めません: {path}")
        if not len(reader.pages):
            raise InvoiceError(f"ページのない PDF です: {path}")
        return reader
    except InvoiceError:
        raise
    except Exception as err:  # 壊れた PDF では pypdf からさまざまな例外が出る
        raise InvoiceError(f"PDF を読めません: {path}（{err}）") from err


def _color_count(space):
    """色の数。ふつうのスキャンで使わない色の指定なら None。"""
    space = space.get_object()
    if isinstance(space, list):
        return space[1].get_object().get("/N") if len(space) == 2 and space[0] == "/ICCBased" else None
    return _DEVICE_SPACES.get(space)


def _jpeg_shape(data):
    """(幅, 高さ, 色の数)。読めなければ None。"""
    at = 2
    while at + 9 < len(data) and data[at] == 0xFF:
        if data[at + 1] in _JPEG_FRAMES:
            return int.from_bytes(data[at + 7:at + 9], "big"), int.from_bytes(data[at + 5:at + 7], "big"), data[at + 9]
        at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
    return None


def _is_plain_jpeg(image):
    """PDF での見た目が、取り出した JPEG と同じになる画像か。"""
    if image.get("/Filter") not in ("/DCTDecode", ["/DCTDecode"]) or any(k in image for k in _MASK_KEYS):
        return False
    colors = _color_count(image["/ColorSpace"])
    if colors not in _COLOR_COUNTS or image["/BitsPerComponent"] != 8:
        return False
    return _jpeg_shape(image._data) == (image["/Width"], image["/Height"], colors)


def _page_jpegs(page):
    """{名前: 画像}。そのまま取り出せない画像が1つでもあれば None。"""
    resources = page.get("/Resources")
    xobjects = resources.get_object().get("/XObject") if resources else None
    found = {}
    for name, ref in (xobjects.get_object().items() if xobjects else ()):
        obj = ref.get_object()
        if obj.get("/Subtype") == "/Form":
            return None
        if obj.get("/Subtype") != "/Image":
            continue
        if not _is_plain_jpeg(obj):
            return None
        found[name] = bytes(obj._data)
    return found


def _entries(resources, key):
    found = resources.get(key)
    return found.get_object() if found is not None else {}


def _visible_box(page):
    media, crop = page.mediabox, page.cropbox
    return (float(max(media.left, crop.left)), float(max(media.bottom, crop.bottom)),
            float(min(media.right, crop.right)), float(min(media.top, crop.top)))


def single_jpeg(page):
    """ページの見た目がスキャン画像1枚だけなら、その JPEG を返す。

    そうでないか判断できないときは None。呼び出し側は、ページごと PDF で見せる。
    """
    try:
        jpegs = _page_jpegs(page)
        if not jpegs or len(jpegs) != 1 or page.get("/Annots"):
            return None
        contents = page.get_contents()
        resources = page["/Resources"].get_object()
        if contents is None or any(k.startswith("/Default") for k in _entries(resources, "/ColorSpace")):
            return None
        states = _entries(resources, "/ExtGState")
        return jpegs.get(page_view.shown_image(contents.get_data(), _visible_box(page), states))
    except Exception:  # 壊れたページでは pypdf からさまざまな例外が出る
        return None


def page_images(path):
    return [single_jpeg(p) for p in open_pdf(path).pages]


def write_pages(reader, numbers, path):
    try:
        writer = PdfWriter()
        for n in numbers:
            writer.add_page(reader.pages[n - 1])
        with open(path, "wb") as f:
            writer.write(f)
    except OSError:
        raise
    except Exception as err:
        raise InvoiceError(f"PDF のページを取り出せません: {path.name}（{err}）") from err
