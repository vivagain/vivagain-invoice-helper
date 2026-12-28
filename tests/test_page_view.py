import tempfile
import unittest
from pathlib import Path

from helpers import FAKE_JPEG, make_pdf
from receipts import pdf_io

FULL = b"100 0 0 200 0 0 cm /Im1 Do"


class SingleJpeg(unittest.TestCase):
    """画像だけを見せるのは、その画像がページにそのまま見えているときに限る。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "a.pdf"

    def image(self, draw=FULL, **kw):
        make_pdf(self.pdf, draw=draw, **kw)
        return pdf_io.page_images(self.pdf)[0]

    def assertShown(self, draw=FULL, **kw):
        self.assertEqual(self.image(draw, **kw), FAKE_JPEG % 0)

    def assertHidden(self, draw=FULL, **kw):
        self.assertIsNone(self.image(draw, **kw))

    def test_ordinary_scans(self):
        for draw in (
            FULL,
            b"q Q q 0 0 100 200 re W n /Perceptual ri q 100 0 0 200 0 0 cm /Im1 Do Q Q",  # 実物のスキャンの形
            b"0 200 -100 0 100 0 cm /Im1 Do",  # 90度回転
            b"-100 0 0 -200 100 200 cm /Im1 Do",  # 180度回転
            b"0.5 0 0 0.5 0 0 cm 200 0 0 400 0 0 cm /Im1 Do",  # 変換を重ねる
            b"90 0 0 180 5 10 cm /Im1 Do",  # 余白がある
            b"101 0 0 201 0 0 cm /Im1 Do",  # わずかにはみ出す
            b"1 g 0 0 0 RG 2 w /P << /MCID 0 >> BDC " + FULL + b" EMC",  # 色と線の設定、目印
        ):
            with self.subTest(draw=draw):
                self.assertShown(draw)
        self.assertShown(b"/G0 gs " + FULL, resources="/ExtGState << /G0 << /Type /ExtGState /ca 1 /BM /Normal >> >>")

    def test_image_that_is_hard_to_see_on_the_page(self):
        for name, draw in {
            "ページの外": b"100 0 0 200 500 0 cm /Im1 Do",
            "大きさ0": b"0 0 0 0 0 0 cm /Im1 Do",
            "1pt": b"1 0 0 1 0 0 cm /Im1 Do",
            "半分以上がはみ出す": b"300 0 0 600 0 0 cm /Im1 Do",
            "小さな枠で切り抜き": b"0 0 1 1 re W n " + FULL,
            "枠を重ねて切り抜き": b"0 0 50 200 re W n 50 0 50 200 re W* n " + FULL,
            "変換した後の枠": b"q 0.01 0 0 0.01 0 0 cm 0 0 100 200 re W n 100 0 0 100 0 0 cm " + FULL + b" Q",
            "図形で切り抜き": b"0 0 m 1 0 l 1 1 l h W n " + FULL,
            "斜め": b"70 70 -70 70 50 0 cm /Im1 Do",
            "2回描く": FULL + b" /Im1 Do",
            "文字を重ねる": FULL + b" BT (x) Tj ET",
            "桁あふれ": b"1" + b"0" * 400 + b" 0 0 0 0 0 cm " + FULL,
            "非表示にできる層": b"/OC /L1 BDC " + FULL + b" EMC",
            "長方形と切り抜きの間に変換": b"0 0 100 200 re .001 0 0 .001 0 0 cm W n 1000 0 0 1000 0 0 cm " + FULL,
            "長方形を2つ": b"0 0 100 200 re 0 0 1 1 re W n " + FULL,
            "切り抜きが終わらない": FULL + b" 0 0 1 1 re W",
            "引数が多い Do": b"100 0 0 200 0 0 cm /Im1 /Nothing Do",
            "引数が多い gs": b"/G1 /G0 gs " + FULL,
            "壊れた数 500-0": b"100 0 0 200 500-0 0 cm /Im1 Do",
            "壊れた数 --500": b"100 0 0 200 --500 0 cm /Im1 Do",
            "大きな値の往復": b"100000 0 0 1 0 0 cm " * 9 + b"0.00001 0 0 1 0 0 cm " * 9 + FULL,
            "小さな値の往復": b"0.00001 0 0 1 0 0 cm " * 9 + b"100000 0 0 1 0 0 cm " * 9 + FULL,
            "命令が多い": b"q Q " * 200 + FULL,
            "Do の引数の後に目印": b"100 0 0 200 0 0 cm /Im1 /P <</MCID 0>> BDC Do",
            "cm の引数の後に目印": b"100 0 0 200 0 0 /P <</MCID 0>> BDC cm /Im1 Do",
            "re の引数の後に目印": b"0 0 100 200 /P <</MCID 0>> BDC re W n " + FULL,
            "目印に続く文字": b"/P <</MCID 0>> BDC+100 0 0 200 0 0 cm /Im1 Do",
            "長い整数": b"0" * 300 + FULL,
            "長い小数": b"100." + b"0" * 300 + b" 0 0 200 0 0 cm /Im1 Do",
            "コメント": b"% x\n" + FULL,
            "Q が多い": b"Q " + FULL,
        }.items():
            with self.subTest(name):
                self.assertHidden(draw)

    def test_clip_is_undone_by_restore(self):
        self.assertShown(b"q 0 0 1 1 re W n Q " + FULL)

    def test_transparency_and_masks(self):
        for state in ("/TR /Identity", "/TR2 /Default", "/ca 0", "/SMask << /S /Alpha >>", "/BM /Multiply"):
            with self.subTest(state):
                self.assertHidden(b"/G0 gs " + FULL, resources=f"/ExtGState << /G0 << {state} >> >>")
        self.assertHidden(b"/G9 gs " + FULL)
        for key in ("/SMask 1 0 R", "/Mask [0 255 0 255 0 255]", "/Decode [1 1 1 1 1 1]", "/OC << /Type /OCG >>"):
            with self.subTest(key):
                self.assertHidden(image_keys=key)

    def test_colors_and_size_must_match_the_jpeg(self):
        for space in ("[/Indexed /DeviceRGB 0 <ffffff>]", "[/Separation /X /DeviceRGB 1 0 R]", "/DeviceGray"):
            with self.subTest(space):
                self.assertHidden(space=space)
        self.assertHidden(height=10)
        self.assertHidden(bits=12)
        self.assertHidden(space="/DeviceCMYK")
        self.assertHidden(resources="/ColorSpace << /DefaultRGB [/CalRGB << >>] >>")

    def test_crop_box_hides_the_image(self):
        self.assertHidden(page_keys="/CropBox [0 0 10 10]")


if __name__ == "__main__":
    unittest.main()
