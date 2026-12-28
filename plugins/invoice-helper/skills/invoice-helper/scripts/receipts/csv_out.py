"""MoneyForward 仕訳帳 CSV（CP932、LF、全項目を引用符で囲む）。"""
import csv
import io

from .rules import csv_text

_SIDE = ("勘定科目", "補助科目", "部門", "取引先", "税区分", "インボイス", "金額(円)")
HEADER = ["取引No", "取引日", *(f"借方{c}" for c in _SIDE), *(f"貸方{c}" for c in _SIDE), "摘要", "タグ", "メモ"]
CREDIT_ACCOUNT = "短期借入金"
CREDIT_SUB_ACCOUNT = "●●の経費"
BLANKS = [""] * 4


def _row(e):
    return [e.no, f"{e.date:%Y/%m/%d}", csv_text(e.account), "", *BLANKS, e.amount,
            CREDIT_ACCOUNT, CREDIT_SUB_ACCOUNT, *BLANKS, e.amount, e.summary, "", ""]


def write(path, entries):
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(_row(e) for e in entries)
    path.write_bytes(buf.getvalue().encode("cp932"))


def read_back(path):
    """(No., 日付, 科目, 金額) の一覧。貸借が合わない行は金額を None にする。"""
    rows = list(csv.reader(io.StringIO(path.read_bytes().decode("cp932"))))[1:]
    return [(int(r[0]), r[1].replace("/", ""), r[2], int(r[8]) if r[8] == r[15] else None) for r in rows]
