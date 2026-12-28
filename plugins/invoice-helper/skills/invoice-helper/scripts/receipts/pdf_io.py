"""PDF の読み込み、ページ画像の取り出し、分割。画像は再圧縮しない。"""
import logging
import sys
from pathlib import Path

from . import InvoiceError

_WHEEL = Path(__file__).resolve().parent.parent / "vendor/pypdf-7.4.2-py3-none-any.whl"
sys.path.insert(0, str(_WHEEL))

from pypdf import PdfReader, PdfWriter  # noqa: E402

logging.getLogger("pypdf").setLevel(logging.ERROR)


# 文字、図形、埋め込み画像を描く命令
_VISIBLE_OPERATORS = {b"Tj", b"TJ", b"'", b'"', b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*",
                      b"sh", b"INLINE IMAGE"}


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


def _page_jpegs(page):
    """{名前: 画像}。JPEG 以外の画像が1つでもあれば None。"""
    resources = page.get("/Resources")
    xobjects = resources.get_object().get("/XObject") if resources else None
    found = {}
    for name, ref in (xobjects.get_object().items() if xobjects else ()):
        obj = ref.get_object()
        if obj.get("/Subtype") == "/Form":
            return None
        if obj.get("/Subtype") != "/Image":
            continue
        filters = obj.get("/Filter")
        if filters not in ("/DCTDecode", ["/DCTDecode"]):
            return None
        found[name] = bytes(obj._data)
    return found


def single_jpeg(page):
    """ページの見た目がスキャン画像1枚だけなら、その JPEG を返す。

    そうでないか判断できないときは None。呼び出し側は、ページごと PDF で見せる。
    """
    try:
        jpegs = _page_jpegs(page)
        if not jpegs or len(jpegs) != 1 or page.get("/Annots"):
            return None
        contents = page.get_contents()
        operations = contents.operations if contents is not None else []
        drawn = [args[0] for args, op in operations if op == b"Do"]
        others = {op for _, op in operations} & _VISIBLE_OPERATORS
        return None if others or drawn != list(jpegs) else next(iter(jpegs.values()))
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
