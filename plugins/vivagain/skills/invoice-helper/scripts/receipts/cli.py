"""コマンドライン: scan → review → build"""
import argparse
import ctypes
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

from . import InvoiceError, csv_out, pdf_io, rules, xlsx_out

TEMPLATE = Path(__file__).resolve().parents[2] / "assets/経費精算_tpl.xlsx"
PAGES, RECORDS, REVIEW = "pages.json", "records.json", "review.md"
WINDOWS_MAX_PATH = 259
STAGING_PREFIX = ".invoice-"
MAX_PAGES = 500


def _escaped(value):
    """UTF-8 で表せない文字を、\\udcff のような表記にする。"""
    return str(value).encode("utf-8", "backslashreplace").decode("utf-8")


def _one_line(value):
    """改行、端末の制御、表示の向きを変える文字を除く。"""
    return "".join(c for c in str(value) if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))


def _natural(path):
    return [int(s) if s.isdecimal() else s.lower() for s in re.split(r"(\d+)", path.name)]


def _find_pdfs(inputs):
    found = []
    for p in map(Path, inputs):
        if p.is_dir():
            found += sorted((c for c in p.iterdir() if c.suffix.lower() == ".pdf"), key=_natural)
        elif p.is_file():
            found.append(p)
        else:
            raise InvoiceError(f"ファイルがありません: {p}")
    if not found:
        raise InvoiceError("PDF がありません")
    pdfs = sorted((p.resolve() for p in dict.fromkeys(found)), key=_natural)
    for p in pdfs:
        if any("\ud800" <= c <= "\udfff" for c in str(p)):
            raise InvoiceError(f"ファイルかフォルダの名前が文字化けしています。名前を変えてください: {p}")
    return pdfs


def _path_limit():
    """パスの長さの上限。制限がなければ None。"""
    if os.name != "nt" or ctypes.WinDLL("ntdll").RtlAreLongPathsEnabled() & 0xFF:
        return None
    return WINDOWS_MAX_PATH


def _check_path_lengths(paths):
    limit = _path_limit()
    if limit is None:
        return
    over = max(len(str(p.resolve()).encode("utf-16-le")) // 2 for p in paths) - limit
    if over > 0:
        raise InvoiceError(f"パスが長すぎて、Windows では保存できません。{over}文字短い場所を指定してください")


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as err:
        raise InvoiceError(f"{path} を読めません（{err}）") from err
    if not isinstance(data, dict):
        raise InvoiceError(f"{path} の形が正しくありません")
    return data


def _blank_record(page):
    return {"source": page["source"], "pages": [page["page"]], "date": None, "payee": None, "amount": None,
            "kind": None, "headcount": None, "client": None, "attendees": None, "summary": None,
            "account": None, "registration_number": None, "confirm": [], "notes": []}


def scan(args):
    work = Path(args.work)
    if (work / RECORDS).exists():
        raise InvoiceError(f"{work / RECORDS} がすでにあります。別の作業フォルダを指定してください")
    pdfs, inputs, pages = _find_pdfs(args.inputs), [], []
    for pdf in pdfs:
        digest = _sha256(pdf)
        same = next((i for i in inputs if i["sha256"] == digest), None)
        if same:
            raise InvoiceError(f"{pdf.name} は {same['source']} と同じ内容です。どちらかを外してください")
        if any(i["source"] == pdf.name for i in inputs):
            raise InvoiceError(f"同じ名前の PDF が2つあります: {pdf.name}")
        inputs.append({"source": pdf.name, "path": str(pdf), "sha256": digest})
    view_dir = work / "pages"
    _check_path_lengths([view_dir / "00_p000.jpg", work / RECORDS])
    view_dir.mkdir(parents=True, exist_ok=True)
    for i, item in enumerate(inputs, 1):
        reader = pdf_io.open_pdf(item["path"])
        if len(pages) + len(reader.pages) > MAX_PAGES:
            raise InvoiceError(f"ページが多すぎます（全部で{MAX_PAGES}ページまで）。PDF を分けて実行してください")
        for n, page in enumerate(reader.pages, 1):
            jpeg = pdf_io.single_jpeg(page)
            view = view_dir / f"{i:02}_p{n:03}{'.jpg' if jpeg else '.pdf'}"
            if jpeg:
                view.write_bytes(jpeg)
            else:
                pdf_io.write_pages(reader, [n], view)
            pages.append({"source": item["source"], "page": n, "view": view.relative_to(work).as_posix()})
    _write_json(work / PAGES, {"inputs": inputs, "pages": pages})
    _write_json(work / RECORDS, {"records": [_blank_record(p) for p in pages], "skipped": []})
    print(f"PDF {len(inputs)}件、{len(pages)}ページ")
    for p in pages:
        print(f"- {_one_line(p['source'])} p.{p['page']}: {(work / p['view']).resolve()}")
    print(f"記録先: {(work / RECORDS).resolve()}")
    return 0


def _load(work):
    index, data = _read_json(work / PAGES), _read_json(work / RECORDS)
    try:
        return index, rules.evaluate(data, index["pages"], datetime.date.today())
    except (KeyError, TypeError, AttributeError) as err:
        raise InvoiceError(f"{work / RECORDS} の形が正しくありません（{err!r}）") from err


def _plain(value):
    """領収書から読んだ文字列を、Markdown のリンクや装飾、端末の制御として働かない形にする。"""
    text = re.sub(r"([\\|\[\]!<>`&*~])", r"\\\1", _one_line(value))
    return re.sub(r"(?i)(:)(?=//)|(\bwww)(?=\.)", lambda m: f"{m[0]}\\", text)


def _cell(value):
    return _plain(value) if value not in (None, "") else "―"


def _bullets(title, items):
    return [f"\n### {title}（{len(items)}件）", *(f"- {_plain(i)}" for i in items)] if items else []


def review(args):
    _, result = _load(Path(args.work))
    skipped = _read_json(Path(args.work) / RECORDS).get("skipped") or []
    lines = ["| No. | 日付 | 支払先 | 科目 | 人数 | 1人あたり | 金額 | 摘要 | 登録番号 | 元のページ |",
             "|--:|---|---|---|--:|--:|--:|---|---|---|"]
    for e in result.entries:
        per_head = f"{e.amount / e.headcount:,.0f}円" if e.amount and e.headcount else None
        headcount = f"{e.headcount}（推定）" if e.headcount_estimated else e.headcount
        cells = [e.no, e.date, e.payee, e.account, headcount, per_head,
                 f"{e.amount:,}円" if e.amount else None, e.summary, e.registration_number, e.where]
        lines.append(f"| {' | '.join(map(_cell, cells))} |")
    lines.append(f"\n{len(result.entries)}件、合計 {result.total:,}円")
    if any(e.headcount_estimated for e in result.entries):
        lines.append(f"\n（推定）の人数は、1人{rules.ESTIMATE_YEN_PER_HEAD:,}円、"
                     f"最小{rules.MIN_ESTIMATED_HEADCOUNT}名で計算しています。実際と違うときは直してください")
    lines += _bullets("要確認: 決まるまで出力できません", result.blockers)
    lines += _bullets("注意", result.warnings)
    lines += _bullets("除外したページ", [f"{s.get('source')} p.{s.get('page')}: {s.get('reason')}" for s in skipped])
    text = "\n".join(lines)
    saved = Path(args.work) / REVIEW
    saved.write_text(text + "\n", encoding="utf-8")
    print(f"{text}\n\n{REVIEW}: {saved.resolve()}")
    return 0


def _verify(folder, stamp, entries):
    """書き出したファイルを読み直し、3つの出力が一致するか確かめる。"""
    want = [(e.no, f"{e.date:%Y%m%d}", e.account, e.amount) for e in entries]
    details, total = xlsx_out.read_back(folder / f"経費精算_{stamp}.xlsx")
    pdfs = {p.name: len(pdf_io.open_pdf(p).pages) for p in (folder / "領収書").iterdir()}
    checks = {
        "経費精算の明細": details == [(e.no, e.amount) for e in entries],
        "経費精算の合計": total == sum(e.amount for e in entries),
        "仕訳帳": csv_out.read_back(folder / f"仕訳帳_{stamp}.csv") == [
            (no, day, rules.csv_text(account), amount) for no, day, account, amount in want],
        "分割 PDF": pdfs == {e.filename: len(e.pages) for e in entries},
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise InvoiceError(f"出力の検証に失敗しました: {'、'.join(failed)}")


def _check_inputs(index):
    for item in index["inputs"]:
        path = Path(item["path"])
        if not path.is_file():
            raise InvoiceError(f"元の PDF がありません: {path}")
        if _sha256(path) != item["sha256"]:
            raise InvoiceError(f"元の PDF の内容が、読み取ったときと変わっています: {path}")


def build(args):
    work, out = Path(args.work), Path(args.out)
    index, result = _load(work)
    if result.blockers:
        print("\n".join(["要確認の項目が残っているため、出力しません。", *(f"- {_plain(b)}" for b in result.blockers)]),
              file=sys.stderr)
        return 1
    if out.exists():
        raise InvoiceError(f"出力先がすでにあります: {out}")
    _check_inputs(index)
    staged = out.parent / f"{STAGING_PREFIX}{'x' * 8}" / "result" / "領収書"
    _check_path_lengths([d / e.filename for d in (staged, out / "領収書") for e in result.entries])
    out.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.datetime.now():%Y%m%d_%H%M}"
    staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=out.parent))
    try:
        folder = staging / "result"
        (folder / "領収書").mkdir(parents=True)
        xlsx_out.write(folder / f"経費精算_{stamp}.xlsx", Path(args.template), result.entries, args.apply_date)
        csv_out.write(folder / f"仕訳帳_{stamp}.csv", result.entries)
        readers = {i["source"]: pdf_io.open_pdf(i["path"]) for i in index["inputs"]}
        for e in result.entries:
            pdf_io.write_pages(readers[e.source], e.pages, folder / "領収書" / e.filename)
        _verify(folder, stamp, result.entries)
        os.rename(folder, out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    print(f"{len(result.entries)}件、合計 {result.total:,}円。3つの出力の件数、No.、金額が一致しました。")
    for p in sorted(out.iterdir()):
        print(f"- {p.resolve()}")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        super().error(_one_line(_escaped(message)))


def _parser():
    parser = _Parser(description="領収書 PDF から、経費精算、仕訳帳 CSV、分割 PDF を作る")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("scan", help="PDF をページに分け、記録用の雛形を作る")
    p.add_argument("inputs", nargs="+", help="PDF またはフォルダ")
    p.set_defaults(func=scan)
    p = sub.add_parser("review", help="採番と科目の判定結果、要確認の項目を表示する")
    p.set_defaults(func=review)
    p = sub.add_parser("build", help="3つの出力を作り、一致を検証する")
    p.add_argument("--out", required=True, help="出力フォルダ（まだないもの）")
    p.add_argument("--apply-date", type=datetime.date.fromisoformat, default=datetime.date.today(),
                   help="申請日 YYYY-MM-DD（省略時は今日）")
    p.add_argument("--template", default=str(TEMPLATE), help="経費精算のテンプレート")
    p.set_defaults(func=build)
    for child in sub.choices.values():
        child.add_argument("--work", required=True, help="作業フォルダ")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parser().parse_args(argv)
    try:
        return args.func(args)
    except (InvoiceError, OSError) as err:
        print(f"エラー: {_one_line(_escaped(err))}", file=sys.stderr)
        return 2
