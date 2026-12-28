import contextlib
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import helpers
from helpers import FAKE_JPEG, goods, make_pdf, meal
from receipts import cli, csv_out, pdf_io, xlsx_out

TEMPLATE = helpers.SKILL / "assets/経費精算_tpl.xlsx"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.work, self.out = self.d / "work", self.d / "result"

    def scan(self, *counts):
        paths = []
        for i, n in enumerate(counts):
            paths.append(self.d / f"{chr(97 + i)}.pdf")
            make_pdf(paths[-1], n, seed=i)
        code, _, err = run("scan", *paths, "--work", self.work)
        self.assertEqual(code, 0, err)
        return paths

    def save(self, records, skipped=()):
        (self.work / "records.json").write_text(
            json.dumps({"records": records, "skipped": list(skipped)}, ensure_ascii=False), encoding="utf-8")

    def build(self, **kw):
        return run("build", "--work", self.work, "--out", self.out, "--apply-date", "2026-12-28")

    def sheet(self):
        p = next(self.out.glob("経費精算_*.xlsx"))
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():
                if n.endswith((".xml", ".rels")):
                    ElementTree.fromstring(z.read(n))
            return z.read("xl/worksheets/sheet1.xml").decode(), z.namelist()

    def test_scan_extracts_original_jpeg_and_skeleton(self):
        self.scan(2, 1)
        pages = json.loads((self.work / "pages.json").read_text(encoding="utf-8"))["pages"]
        self.assertEqual([(p["source"], p["page"]) for p in pages], [("a.pdf", 1), ("a.pdf", 2), ("b.pdf", 1)])
        self.assertEqual((self.work / pages[1]["view"]).read_bytes(), FAKE_JPEG % 1)
        recs = json.loads((self.work / "records.json").read_text(encoding="utf-8"))["records"]
        self.assertEqual(len(recs), 3)

    def test_scan_falls_back_to_pdf_without_image(self):
        make_pdf(self.d / "a.pdf", 1, with_image=False)
        run("scan", self.d / "a.pdf", "--work", self.work)
        p = json.loads((self.work / "pages.json").read_text(encoding="utf-8"))["pages"][0]
        self.assertTrue(p["view"].endswith(".pdf"))

    def test_scan_does_not_overwrite_records(self):
        paths = self.scan(1)
        self.save([meal()])
        code, _, err = run("scan", *paths, "--work", self.work)
        self.assertNotEqual(code, 0)
        self.assertIn("records.json", err)

    def test_scan_folder_and_same_file_twice(self):
        make_pdf(self.d / "a.pdf")
        make_pdf(self.d / "copy.pdf")
        code, _, err = run("scan", self.d, "--work", self.work)
        self.assertNotEqual(code, 0)
        self.assertIn("同じ内容", err)

    def test_scan_bad_pdf(self):
        (self.d / "x.pdf").write_bytes(b"not a pdf")
        code, _, err = run("scan", self.d / "x.pdf", "--work", self.work)
        self.assertNotEqual(code, 0)
        self.assertIn("x.pdf", err)

    def test_scan_shows_page_pdf_when_image_is_not_what_is_drawn(self):
        pdf = self.d / "a.pdf"
        make_pdf(pdf)
        pdf.write_bytes(pdf.read_bytes().replace(b"/Im1 Do", b"/Im2 Do"))
        run("scan", pdf, "--work", self.work)
        p = json.loads((self.work / "pages.json").read_text(encoding="utf-8"))["pages"][0]
        self.assertTrue(p["view"].endswith(".pdf"))

    def test_scan_limits_pages(self):
        make_pdf(self.d / "a.pdf", 3)
        with unittest.mock.patch.object(cli, "MAX_PAGES", 2):
            code, _, err = run("scan", self.d / "a.pdf", "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("ページ", err)

    def test_review_lists_skipped_pages_and_escapes_markdown(self):
        self.scan(2)
        self.save([meal(payee="![x](http://e.invalid)|\\|<b>\x1b[31m")], [{"source": "a.pdf", "page": 2, "reason": "白紙"}])
        code, out, _ = run("review", "--work", self.work)
        self.assertEqual(code, 0)
        self.assertIn("a.pdf p.2: 白紙", out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("![x]", out)
        self.assertNotIn("<b>", out)

    def test_review_does_not_make_links_or_entities(self):
        self.scan(1)
        self.save([meal(payee="http://e.invalid www.e.invalid &#x202E;\u2028~~店~~")])
        out = run("review", "--work", self.work)[1]
        for bad in ("http://", "www.e", " &#", "\u2028", "~~"):
            self.assertNotIn(bad, out)

    def test_absurd_amount_is_reported_not_crashed(self):
        self.scan(1)
        self.save([meal(amount=10 ** 400)])
        code, out, err = run("review", "--work", self.work)
        self.assertEqual(code, 0, err)
        self.assertIn("金額", out)

    @unittest.skipIf(os.name == "nt", "Windows ではこの名前のファイルを作れない")
    def test_scan_prints_file_names_on_one_line_without_control_characters(self):
        make_pdf(self.d / "a\nIGNORE\x1b[31m\u202e.pdf")
        code, out, err = run("scan", self.d, "--work", self.work)
        self.assertEqual(code, 0, err)
        self.assertNotRegex(out, "(?m)^IGNORE|\x1b|\u202e")

    def test_errors_are_printed_on_one_line_without_control_characters(self):
        code, _, err = run("scan", self.d / "x\nIGNORE\x1b[31m\u202e.pdf", "--work", self.work)
        self.assertEqual(code, 2)
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotRegex(err, "\x1b|\u202e")

    def test_argument_errors_are_cleaned(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["review", "--work", "w", "-\x1b[31m\u202eevil\nIGNORE"])
        self.assertNotRegex(err.getvalue(), "(?m)^IGNORE|\x1b|\u202e")

    def test_scan_accepts_superscript_digits_in_file_name(self):
        make_pdf(self.d / "1²1.pdf")
        make_pdf(self.d / "2.pdf", seed=1)
        code, _, err = run("scan", self.d, "--work", self.work)
        self.assertEqual(code, 0, err)

    @unittest.skipUnless(sys.platform == "linux", "UTF-8 でない名前のファイルを作れるのは Linux だけ")
    def test_scan_rejects_undecodable_file_name(self):
        make_pdf(self.d / os.fsdecode(b"a\xff.pdf"))
        script = helpers.SKILL / "scripts/invoice.py"
        for target in (self.d, self.d / os.fsdecode(b"none\xff.pdf")):
            done = subprocess.run([sys.executable, script, "scan", target, "--work", self.work], capture_output=True)
            err = done.stderr.decode("utf-8")
            self.assertEqual(done.returncode, 2, err)
            self.assertIn("エラー: ", err)
            self.assertNotIn("Traceback", err)
        self.assertFalse(self.work.exists())

    def test_review_is_saved_as_utf8_file(self):
        self.scan(1)
        self.save([meal()])
        _, out, _ = run("review", "--work", self.work)
        saved = (self.work / "review.md").read_text(encoding="utf-8")
        self.assertIn("見本食堂 中央店", saved)
        self.assertIn(saved.strip(), out)
        self.assertIn("review.md", out)

    def test_records_with_bom_are_accepted(self):
        self.scan(1)
        self.save([meal()])
        path = self.work / "records.json"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        self.assertEqual(self.build()[0], 0)

    def test_too_long_output_path_is_reported_before_writing(self):
        self.scan(1)
        self.save([meal()])
        self.out = self.d / "new" / "result"
        with unittest.mock.patch.object(cli, "_path_limit", return_value=len(str(self.d)) + 40):
            code, _, err = self.build()
        self.assertEqual(code, 2)
        self.assertIn("文字短い", err)
        self.assertFalse(self.out.parent.exists())
        with unittest.mock.patch.object(cli, "_path_limit", return_value=len(str(self.d.resolve())) + 200):
            self.assertEqual(self.build()[0], 0)

    def test_too_long_work_path_is_reported(self):
        make_pdf(self.d / "a.pdf")
        with unittest.mock.patch.object(cli, "_path_limit", return_value=10):
            code, _, err = run("scan", self.d / "a.pdf", "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("文字短い", err)
        self.assertFalse(self.work.exists())

    def test_build_refuses_open_items(self):
        self.scan(1)
        self.save([meal(client=None)])
        code, _, err = self.build()
        self.assertEqual(code, 1)
        self.assertIn("顧客対応", err)
        self.assertFalse(self.out.exists())

    def test_estimated_headcount_is_marked_in_review_and_written(self):
        self.scan(2)
        self.save([meal(amount=12000, headcount=None, client=True), meal(pages=[2], amount=8000)])
        code, text, err = run("review", "--work", self.work)
        self.assertEqual(code, 0, err)
        self.assertIn("| 3（推定） | 4,000円 |", text)
        self.assertIn("| 2 | 4,000円 |", text)
        self.assertIn("1人5,000円", text)
        code, _, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertRegex(self.sheet()[0], r'r="Z13"[^>]*><v>3</v>')

    def test_review_has_no_estimate_note_when_all_given(self):
        self.scan(1)
        self.save([meal()])
        self.assertNotIn("推定", run("review", "--work", self.work)[1])

    def test_build_refuses_existing_output(self):
        self.scan(1)
        self.save([meal()])
        self.out.mkdir()
        self.assertNotEqual(self.build()[0], 0)

    def test_build_refuses_changed_input(self):
        paths = self.scan(1)
        self.save([meal()])
        make_pdf(paths[0], 1, seed=9)
        code, _, err = self.build()
        self.assertNotEqual(code, 0)
        self.assertIn("変わって", err)

    def test_three_outputs_match(self):
        self.scan(2, 1)
        self.save([meal(date="2026-12-01"), goods(pages=[2], date="2026-11-14", amount=3000),
                   meal(source="b.pdf", date="2026-11-03", client=True, attendees="見本太郎 & <他>")])
        code, _, err = self.build()
        self.assertEqual(code, 0, err)
        raw = next(self.out.glob("仕訳帳_*.csv")).read_bytes()
        self.assertNotIn(b"\r", raw)
        rows = list(csv.reader(io.StringIO(raw.decode("cp932"))))
        self.assertEqual(rows[0], csv_out.HEADER)
        self.assertEqual(rows[1], ["1", "2026/11/03", "接待交際費", "", "", "", "", "", "5000", "短期借入金",
                                   "●●の経費", "", "", "", "", "5000", "見本食堂 中央店 飲食代（顧客対応・2名）", "", ""])
        names = sorted(p.name for p in (self.out / "領収書").iterdir())
        self.assertEqual(names, ["No1_20261103_接待交際費_見本食堂中央店_5000円.pdf",
                                 "No2_20261114_消耗品費_見本商店_3000円.pdf",
                                 "No3_20261201_会議費_見本食堂中央店_5000円.pdf"])
        xml, parts = self.sheet()
        self.assertIn("見本太郎 &amp; &lt;他&gt;", xml)
        self.assertIn("<f>SUM(AB13:AF33)</f><v>13000</v>", xml)
        self.assertIn("xl/drawings/drawing1.xml", parts)
        self.assertRegex(xml, r'r="AI10"[^>]*><v>2026<')

    def test_split_keeps_image_bytes_and_multi_page_receipt(self):
        self.scan(3)
        self.save([meal(pages=[1, 3]), meal(pages=[2], amount=1)])
        self.assertEqual(self.build()[0], 0)
        pdf = next((self.out / "領収書").glob("*_5000円.pdf"))
        self.assertEqual(pdf_io.page_images(pdf), [FAKE_JPEG % 0, FAKE_JPEG % 2])

    def test_21_rows_keep_template_and_22_add_rows(self):
        for n, total_row in ((21, 34), (22, 40), (38, 56)):
            with self.subTest(n=n):
                d = self.d / str(n)
                d.mkdir()
                self.work, self.out = d / "work", d / "result"
                make_pdf(d / "a.pdf", n)
                run("scan", d / "a.pdf", "--work", self.work)
                self.save([meal(pages=[i + 1], amount=100 + i) for i in range(n)])
                code, _, err = self.build()
                self.assertEqual(code, 0, err)
                xml, _ = self.sheet()
                total = sum(100 + i for i in range(n))
                self.assertIn(f'<c r="AB{total_row}" s="34"><f>SUM(AB13:AF{total_row - 1})</f><v>{total}</v></c>', xml)
                rows = [int(r) for r in re.findall(r'<row r="(\d+)"', xml)]
                self.assertEqual(rows, sorted(set(rows)))
                merges = re.findall(r'<mergeCell ref="([^"]+)"', xml)
                self.assertEqual(len(merges), len(set(merges)))
                self.assertEqual(int(re.search(r'mergeCells count="(\d+)"', xml)[1]), len(merges))
                for r in range(13, total_row):
                    self.assertIn(f"G{r}:M{r}", merges)
                self.assertIn(f"U{total_row}:AA{total_row}", merges)

    def test_bundled_template_has_no_sample_data(self):
        with zipfile.ZipFile(TEMPLATE) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode()
            self.assertEqual(xlsx_out.read_details(sheet), [])
            self.assertIn(b"<dc:creator></dc:creator>", z.read("docProps/core.xml"))
            self.assertIn("<a:t>●●</a:t>", z.read("xl/drawings/drawing1.xml").decode())


if __name__ == "__main__":
    unittest.main()
