"""科目の判定、採番、摘要とファイル名の組み立て、入力の検査。"""
import datetime
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace

MEAL = "飲食"
MEETING, ENTERTAINMENT = "会議費", "接待交際費"
KIND_ACCOUNTS = {"交通": "旅費交通費", "通信": "通信費", "健診": "福利厚生費", "物品": "消耗品費"}
KINDS = (MEAL, *KIND_ACCOUNTS, "その他")
MAX_MEETING_YEN_PER_HEAD = 10_000
ESTIMATE_YEN_PER_HEAD = 5_000
MIN_ESTIMATED_HEADCOUNT = 2
ASSET_CHECK_YEN = 100_000
MAX_FILENAME_BYTES = 240
MAX_ACCOUNT_CHARS = 20
MAX_NUMBER = 999_999_999  # 金額と人数の上限。読み取りの間違いを止めるため
UNDECIDED = "未定"
FORMULA_STARTS = tuple("=+-@＝＋－＠")

# 見た目が同じで、CP932 にある文字へ寄せる
CP932_MAP = str.maketrans({"〜": "～", "−": "－", "—": "―", "‖": "∥", "·": "・", "\u00a0": " "})


@dataclass(frozen=True)
class Entry:
    no: int
    source: str
    pages: tuple
    date: datetime.date | None
    payee: str
    amount: int | None
    account: str
    headcount: int | None
    attendees: str
    summary: str
    registration_number: str
    headcount_estimated: bool = False
    filename: str = ""

    @property
    def where(self):
        return f"{self.source} p.{','.join(map(str, self.pages))}"


@dataclass(frozen=True)
class Result:
    entries: tuple
    blockers: tuple
    warnings: tuple

    @property
    def total(self):
        return sum(e.amount or 0 for e in self.entries)


def _text(value):
    """空白をまとめ、ほかの制御文字を除く。先頭に残ると、数式と見なされる記号の検査をすり抜けるため。"""
    if value is None:
        return ""
    return " ".join("".join(c for c in str(value) if c.isspace() or unicodedata.category(c) != "Cc").split())


def _positive_int(value):
    return value if type(value) is int and 0 < value <= MAX_NUMBER else None


def _pages(value):
    """ページ番号の組。整数以外が混ざっていれば空にして、要確認にする。"""
    ok = isinstance(value, list) and all(type(p) is int for p in value)
    return tuple(value) if ok else ()


def _date(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def csv_text(value):
    return _text(value).translate(CP932_MAP)


def unencodable(text):
    bad = []
    for ch in text:
        try:
            ch.encode("cp932")
        except UnicodeEncodeError:
            bad.append(ch)
    return "".join(dict.fromkeys(bad))


def file_payee(payee):
    keep = {"（": "\ue000", "）": "\ue001"}
    s = payee
    for ch, mark in keep.items():
        s = s.replace(ch, mark)
    s = unicodedata.normalize("NFKC", s).replace("·", "・")
    # 見えない文字や、表示の向きを変える文字を除く（Zs の空白はこの後で扱う）
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Cs") or c in "\t\n")
    for ch, mark in keep.items():
        s = s.replace(mark, ch)
    s = re.sub(r"(?<=[0-9A-Za-z])\s+(?=[0-9A-Za-z])", "_", s.strip())
    s = re.sub(r'[\s\\/:*?"<>|\x00-\x1f\x7f]', "", s)
    return s.strip(".")


def build_filename(no, date, account, payee, amount):
    head = f"No{no}_{date:%Y%m%d}_{file_payee(account)}_"
    tail = f"_{amount}円.pdf"
    room = MAX_FILENAME_BYTES - len((head + tail).encode())
    name = file_payee(payee).encode()[:room].decode(errors="ignore")
    return head + name + tail


def estimate_headcount(amount):
    """人数が分からない飲食の推定人数。端数は切り上げる。"""
    return max(MIN_ESTIMATED_HEADCOUNT, -(-amount // ESTIMATE_YEN_PER_HEAD))


def decide_account(rec, amount, headcount):
    override = _text(rec.get("account"))
    if override:
        return override
    if rec.get("kind") != MEAL:
        return KIND_ACCOUNTS.get(rec.get("kind"), UNDECIDED)
    if rec.get("client") is True:
        return ENTERTAINMENT
    if amount and headcount:
        return ENTERTAINMENT if amount > headcount * MAX_MEETING_YEN_PER_HEAD else MEETING
    return UNDECIDED


def build_summary(rec, payee, headcount):
    if _text(rec.get("summary")):
        return csv_text(rec["summary"])
    if rec.get("kind") != MEAL or not headcount:
        return ""
    who = "顧客対応・" if rec.get("client") is True else ""
    return csv_text(f"{payee} 飲食代（{who}{headcount}名）")


def _to_entry(rec):
    amount, headcount = _positive_int(rec.get("amount")), _positive_int(rec.get("headcount"))
    estimated = rec.get("kind") == MEAL and rec.get("headcount") is None and amount is not None
    if estimated:
        headcount = estimate_headcount(amount)
    payee = _text(rec.get("payee"))
    return Entry(
        no=0,
        source=str(rec.get("source")),
        pages=_pages(rec.get("pages")),
        date=_date(rec.get("date")),
        payee=payee,
        amount=amount,
        account=decide_account(rec, amount, headcount),
        headcount=headcount if rec.get("kind") == MEAL else None,
        attendees=_text(rec.get("attendees")),
        summary=build_summary(rec, payee, headcount),
        registration_number=re.sub(r"[\s-]", "", str(rec.get("registration_number") or "")),
        headcount_estimated=estimated,
    )


def _record_blockers(rec, e):
    kind, override = rec.get("kind"), _text(rec.get("account"))
    if not e.pages:
        yield "ページの指定がないか、整数ではありません"
    if e.date is None:
        yield "日付がないか、YYYY-MM-DD の形ではありません"
    if e.amount is None:
        yield f"金額がないか、1から{MAX_NUMBER:,}までの整数ではありません"
    if not file_payee(e.payee):
        yield "支払先がありません"
    if kind not in KINDS:
        yield f"種類（kind）は {' / '.join(KINDS)} のどれかにしてください"
    if kind == MEAL:
        if e.headcount is None and rec.get("headcount") is not None:
            yield f"人数が1から{MAX_NUMBER:,}までの整数ではありません"
        if not isinstance(rec.get("client"), bool):
            yield "顧客対応かどうかを確認してください"
        if e.headcount == 1 and not override:
            yield "1名の飲食です。科目を確認してください"
    elif not e.summary:
        yield "摘要がありません"
    if kind == "その他" and not override:
        yield "科目を確認してください"
    if kind == "物品" and not override and (e.amount or 0) >= ASSET_CHECK_YEN:
        yield "10万円以上の物品です。科目を確認してください"
    if any(t.startswith(FORMULA_STARTS) for t in (e.summary, csv_text(e.account))):
        yield "摘要か科目が、数式と見なされる記号（= + - @）で始まっています。表記を確認してください"
    if any("\ud800" <= c <= "\udfff" for c in e.payee + e.attendees):
        yield "支払先か参加者に、使えない文字があります"
    if len(e.account) > MAX_ACCOUNT_CHARS:
        yield f"科目が長すぎます（{MAX_ACCOUNT_CHARS}文字まで）"
    bad = unencodable(e.summary + csv_text(e.account))
    if bad:
        yield f"「{bad}」は CP932 で表せません。摘要の表記を確認してください"
    yield from (_text(c) for c in rec.get("confirm") or () if _text(c))


def _record_warnings(rec, e, today):
    if e.date and e.date > today:
        yield "日付が未来です"
    if e.date and (today - e.date).days > 365:
        yield "日付が1年以上前です"
    if e.registration_number and not re.fullmatch(r"T\d{13}", e.registration_number):
        yield "登録番号が T と13桁の数字ではありません"
    yield from (_text(n) for n in rec.get("notes") or () if _text(n))


def _page_findings(entries, skipped, pages):
    known = [(p["source"], p["page"]) for p in pages]
    used = Counter((e.source, p) for e in entries for p in e.pages)
    skips = {(s.get("source"), s.get("page")): _text(s.get("reason")) for s in skipped}
    blockers = [f"{s} p.{p}: どの領収書にも入っていません" for s, p in known
                if (s, p) not in used and (s, p) not in skips]
    blockers += [f"{s} p.{p}: 入力にないページです" for s, p in [*used, *skips] if (s, p) not in known]
    blockers += [f"{s} p.{p}: 除外の理由がありません" for (s, p), why in skips.items() if not why]
    blockers += [f"{s} p.{p}: 除外したのに領収書にも使われています" for s, p in skips if (s, p) in used]
    warnings = [f"{s} p.{p}: 同じページを{n}件で使っています" for (s, p), n in used.items() if n > 1]
    return blockers, warnings


def _duplicates(entries):
    groups = {}
    for e in entries:
        if e.date and e.amount:
            key = (e.date, e.amount, file_payee(e.payee))
            groups[key] = [*groups.get(key, []), f"No.{e.no}"]
    return [f"{' と '.join(nos)}: 日付、支払先、金額が同じです。重複していませんか"
            for nos in groups.values() if len(nos) > 1]


def evaluate(data, pages, today):
    """記録を検査し、日付順に採番する。data は書き換えない。"""
    order = {(p["source"], p["page"]): i for i, p in enumerate(pages)}

    def sort_key(pair):
        e = pair[1]
        first = min((order.get((e.source, p), len(order)) for p in e.pages), default=len(order))
        return (e.date or datetime.date.max, first)

    pairs = sorted(((r, _to_entry(r)) for r in data.get("records") or ()), key=sort_key)
    entries, blockers, warnings = [], [], []
    for no, (rec, draft) in enumerate(pairs, 1):
        name = (build_filename(no, draft.date, draft.account, draft.payee, draft.amount)
                if draft.date and draft.amount else "")
        entry = replace(draft, no=no, filename=name)
        label = f"No.{no} {entry.payee or '（支払先不明）'}（{entry.where}）"
        entries.append(entry)
        blockers += [f"{label}: {m}" for m in _record_blockers(rec, entry)]
        warnings += [f"{label}: {m}" for m in _record_warnings(rec, entry, today)]
    if not entries:
        blockers.append("領収書が1件もありません")
    page_blockers, page_warnings = _page_findings(entries, data.get("skipped") or (), pages)
    return Result(tuple(entries), tuple(blockers + page_blockers),
                  tuple(warnings + page_warnings + _duplicates(entries)))
