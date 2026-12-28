"""テスト用の合成データ。実在の領収書は使わない。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins/invoice-helper/skills/invoice-helper"
sys.path.insert(0, str(SKILL / "scripts"))

FAKE_JPEG = b"\xff\xd8\xff\xe0fake-jpeg-%d\xff\xd9"


def make_pdf(path, pages=1, seed=0, with_image=True):
    """各ページに JPEG 画像を1枚だけ持つ、スキャン風の PDF を作る。"""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>".encode()]
    kids = " ".join(f"{3 + i * 3} 0 R" for i in range(pages))
    objs.append(f"<< /Type /Pages /Count {pages} /Kids [{kids}] >>".encode())
    for i in range(pages):
        n = 3 + i * 3
        res = f"<< /XObject << /Im1 {n + 2} 0 R >> >>" if with_image else "<< >>"
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 200] "
            f"/Resources {res} /Contents {n + 1} 0 R >>".encode()
        )
        content = b"q 100 0 0 200 0 0 cm /Im1 Do Q" if with_image else b""
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        jpg = FAKE_JPEG % (seed * 100 + i)
        objs.append(
            b"<< /Type /XObject /Subtype /Image /Width 10 /Height 20 /ColorSpace /DeviceRGB "
            b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n%s\nendstream"
            % (len(jpg), jpg)
        )
    out, offsets = b"%PDF-1.3\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    Path(path).write_bytes(out)


def meal(**kw):
    base = dict(source="a.pdf", pages=[1], date="2026-11-03", payee="見本食堂 中央店", amount=5000,
                kind="飲食", headcount=2, client=False, attendees=None, summary=None, account=None,
                registration_number=None, confirm=[], notes=[])
    return {**base, **kw}


def goods(**kw):
    return meal(**{**dict(kind="物品", headcount=None, client=None, payee="見本商店",
                          summary="見本商店 マウス（X1）"), **kw})
