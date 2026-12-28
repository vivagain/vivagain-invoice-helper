import datetime
import unittest

import helpers
from helpers import goods, meal
from receipts import rules

TODAY = datetime.date(2026, 12, 28)


def ev(records, pages=None, skipped=()):
    pages = pages if pages is not None else [
        {"source": r["source"], "page": p} for r in records for p in r["pages"]]
    return rules.evaluate({"records": records, "skipped": list(skipped)}, pages, TODAY)


class Account(unittest.TestCase):
    def acct(self, rec):
        return ev([rec]).entries[0].account

    def test_internal_meal_is_kaigihi(self):
        self.assertEqual(self.acct(meal()), "会議費")

    def test_client_meal_is_settai_even_when_cheap(self):
        self.assertEqual(self.acct(meal(amount=1000, client=True)), "接待交際費")

    def test_exactly_10000_per_head_is_kaigihi(self):
        self.assertEqual(self.acct(meal(amount=50000, headcount=5)), "会議費")

    def test_over_10000_per_head_is_settai(self):
        self.assertEqual(self.acct(meal(amount=50001, headcount=5)), "接待交際費")

    def test_other_kinds(self):
        for kind, want in {"交通": "旅費交通費", "通信": "通信費", "健診": "福利厚生費", "物品": "消耗品費"}.items():
            self.assertEqual(self.acct(goods(kind=kind)), want)

    def test_user_override_wins(self):
        self.assertEqual(self.acct(meal(account="福利厚生費")), "福利厚生費")


class Headcount(unittest.TestCase):
    def test_estimated_at_5000_yen_per_head_rounded_up_with_minimum_two(self):
        for amount, want in {1: 2, 5000: 2, 10000: 2, 10001: 3, 15000: 3, 15001: 4, 100000: 20}.items():
            with self.subTest(amount=amount):
                r = ev([meal(amount=amount, headcount=None)])
                self.assertEqual(r.entries[0].headcount, want)
                self.assertTrue(r.entries[0].headcount_estimated)
                self.assertEqual(r.entries[0].account, "会議費")
                self.assertFalse(r.blockers)

    def test_given_headcount_is_kept(self):
        e = ev([meal(amount=30000, headcount=3)]).entries[0]
        self.assertEqual((e.headcount, e.headcount_estimated), (3, False))

    def test_estimate_is_used_in_summary(self):
        self.assertEqual(ev([meal(amount=12000, headcount=None, client=True)]).entries[0].summary,
                         "見本食堂 中央店 飲食代（顧客対応・3名）")

    def test_not_estimated_for_other_kinds_or_without_amount(self):
        for rec in (goods(), meal(amount=None, headcount=None)):
            e = ev([rec]).entries[0]
            self.assertEqual((e.headcount, e.headcount_estimated), (None, False))


class Blockers(unittest.TestCase):
    def assertBlocks(self, rec, text):
        r = ev([rec])
        self.assertTrue(any(text in b for b in r.blockers), r.blockers)

    def test_missing_values(self):
        for bad in ("3", 0, -1, True, 2.5):
            self.assertBlocks(meal(headcount=bad), "人数")
        self.assertBlocks(meal(client=None), "顧客対応")
        self.assertBlocks(meal(date=None), "日付")
        self.assertBlocks(meal(date="2026-13-01"), "日付")
        self.assertBlocks(meal(amount=None), "金額")
        self.assertBlocks(meal(amount="5,000"), "金額")
        self.assertBlocks(meal(amount=True), "金額")
        self.assertBlocks(meal(payee=" "), "支払先")
        self.assertBlocks(goods(summary=None), "摘要")

    def test_needs_human_account(self):
        self.assertBlocks(goods(kind="その他"), "科目")
        self.assertBlocks(goods(amount=100000), "10万円")
        self.assertBlocks(meal(headcount=1), "1名")
        self.assertFalse(ev([meal(headcount=1, account="会議費")]).blockers)

    def test_open_confirm_item(self):
        self.assertBlocks(meal(confirm=["金額の3桁目が不鮮明"]), "不鮮明")

    def test_unencodable_character(self):
        self.assertBlocks(meal(payee="见本饭店"), "CP932")

    def test_formula_like_text(self):
        for bad in ("=1+1", "@SUM(1)", "+1", "-1", "＝1"):
            self.assertBlocks(meal(payee=bad), "記号")
            self.assertBlocks(goods(summary=bad), "記号")

    def test_formula_behind_control_character(self):
        for bad in ("\x00=1", "\x01=1", "\x00 =1", "\x7f@SUM(1)", "\x85+1"):
            with self.subTest(bad=bad):
                self.assertBlocks(goods(summary=bad), "記号")
                self.assertBlocks(goods(account=bad), "記号")

    def test_control_characters_are_removed_from_csv_text(self):
        self.assertEqual(rules.csv_text("見本\x00商店\t マウス\x1b"), "見本商店 マウス")

    def test_values_of_only_control_characters_are_blank(self):
        self.assertEqual(ev([meal(account="\x00")]).entries[0].account, "会議費")
        self.assertIn("飲食代", ev([meal(summary="\x00")]).entries[0].summary)
        self.assertBlocks(goods(summary="\x00"), "摘要")

    def test_absurdly_large_numbers(self):
        self.assertFalse(ev([meal(amount=rules.MAX_NUMBER, headcount=100_000)]).blockers)
        for big in (rules.MAX_NUMBER + 1, 10 ** 400):
            self.assertBlocks(meal(amount=big), "金額")
            self.assertBlocks(meal(headcount=big), "人数")

    def test_malformed_values_do_not_crash(self):
        self.assertBlocks(meal(payee="店\ud800"), "CP932")
        self.assertBlocks(goods(payee="店\ud800"), "使えない文字")
        self.assertBlocks(meal(pages=[1.0]), "ページ")
        self.assertBlocks(meal(account="科" * 100), "長すぎ")

    def test_uncovered_page(self):
        r = ev([meal()], [{"source": "a.pdf", "page": 1}, {"source": "a.pdf", "page": 2}])
        self.assertTrue(any("a.pdf p.2" in b for b in r.blockers))

    def test_skipped_page_needs_reason(self):
        pages = [{"source": "a.pdf", "page": 1}, {"source": "a.pdf", "page": 2}]
        self.assertTrue(ev([meal()], pages, [{"source": "a.pdf", "page": 2, "reason": ""}]).blockers)
        self.assertFalse(ev([meal()], pages, [{"source": "a.pdf", "page": 2, "reason": "白紙"}]).blockers)

    def test_unknown_page(self):
        r = ev([meal(pages=[9])], [{"source": "a.pdf", "page": 1}])
        self.assertTrue(any("p.9" in b for b in r.blockers))

    def test_no_records(self):
        self.assertTrue(ev([]).blockers)


class Warnings(unittest.TestCase):
    def test_duplicate_and_future(self):
        w = "\n".join(ev([meal(), meal(pages=[2]), meal(pages=[3], date="2027-01-05", client=True)]).warnings)
        self.assertIn("重複", w)
        self.assertIn("未来", w)

    def test_blank_attendees_are_accepted(self):
        r = ev([meal(client=True, attendees=None)])
        self.assertEqual((r.blockers, r.warnings), ((), ()))

    def test_shared_page(self):
        self.assertIn("同じページ", "\n".join(ev([meal(), meal(amount=1)]).warnings))

    def test_bad_registration_number(self):
        self.assertIn("登録番号", "\n".join(ev([meal(registration_number="T123")]).warnings))
        self.assertFalse(ev([meal(registration_number="T1-2345-6789-0123")]).warnings)


class Numbering(unittest.TestCase):
    def test_sorted_by_date_then_scan_order_from_one(self):
        recs = [meal(source="b.pdf", pages=[1], date="2026-11-03"),
                meal(source="a.pdf", pages=[2], date="2026-11-03"),
                meal(source="a.pdf", pages=[1], date="2026-12-01")]
        pages = [{"source": "a.pdf", "page": 1}, {"source": "a.pdf", "page": 2}, {"source": "b.pdf", "page": 1}]
        got = [(e.no, e.source, e.pages) for e in ev(recs, pages).entries]
        self.assertEqual(got, [(1, "a.pdf", (2,)), (2, "b.pdf", (1,)), (3, "a.pdf", (1,))])


class Text(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(ev([meal()]).entries[0].summary, "見本食堂 中央店 飲食代（2名）")
        self.assertEqual(ev([meal(client=True, headcount=3)]).entries[0].summary,
                         "見本食堂 中央店 飲食代（顧客対応・3名）")

    def test_file_payee(self):
        for src, want in {
            "見本食堂 中央店": "見本食堂中央店",
            "SAMPLE CAFE 1": "SAMPLE_CAFE_1",
            "みほんsample ab-cd店": "みほんsample_ab-cd店",
            "座·見本": "座・見本",
            "ﾐﾎﾝ商店": "ミホン商店",
            "A/B:C*?店": "ABC店",
            "焼肉見本（お台場）": "焼肉見本（お台場）",
            "見本　食堂": "見本食堂",
            "../../x": "x",
            "見本\u202e\u200b店": "見本店",
        }.items():
            self.assertEqual(rules.file_payee(src), want)

    def test_filename(self):
        self.assertEqual(ev([meal()]).entries[0].filename, "No1_20261103_会議費_見本食堂中央店_5000円.pdf")

    def test_filename_fits_filesystem_limit(self):
        self.assertLessEqual(len(ev([meal(payee="店" * 300)]).entries[0].filename.encode()), 255)


if __name__ == "__main__":
    unittest.main()
