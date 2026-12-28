"""経費精算テンプレートへの書き込み。

書式や図形を失わないよう、シートの XML のうち必要なセルだけを書き換える。
"""
import re
import zipfile
from xml.sax.saxutils import escape

from . import InvoiceError

SHEET = "xl/worksheets/sheet1.xml"
CALC_CHAIN = "xl/calcChain.xml"
FIRST_ROW, LAST_ROW = 13, 33
TEMPLATE_ROWS = LAST_ROW - FIRST_ROW + 1
SPARE_ROWS = 5
MODEL_ROW = LAST_ROW - 1  # 行を増やすときに複製する行
_ROW = re.compile(r'<row r="(\d+)".*?</row>', re.S)
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _shift_refs(text, extra, start=LAST_ROW):
    """start 行以降を指すセル番地を extra 行ずらす。"""
    return re.sub(r"\b([A-Z]{1,3})(\d+)\b",
                  lambda m: f"{m[1]}{int(m[2]) + extra}" if int(m[2]) >= start else m[0], text)


def _renumber(row_xml, old, new):
    row_xml = row_xml.replace(f'<row r="{old}"', f'<row r="{new}"', 1)
    return re.sub(rf'(<c r="[A-Z]+){old}"', rf'\g<1>{new}"', row_xml)


def _add_rows(xml, extra):
    rows = {int(m[1]): m[0] for m in _ROW.finditer(xml)}
    model = re.sub(r"<v>.*?</v>", "", rows[MODEL_ROW])
    clones = "".join(_renumber(model, MODEL_ROW, LAST_ROW + i) for i in range(extra))

    def move(m):
        n = int(m[1])
        if n < LAST_ROW:
            return m[0]
        return (clones if n == LAST_ROW else "") + _renumber(m[0], n, n + extra)

    xml = _ROW.sub(move, xml)
    xml = re.sub(r"<f>(.*?)</f>", lambda m: f"<f>{_shift_refs(m[1], extra)}</f>", xml)
    xml = re.sub(r'((?:<dimension ref|sqref)=")([^"]+)"',
                 lambda m: f'{m[1]}{_shift_refs(m[2], extra)}"', xml)

    refs = re.findall(r'<mergeCell ref="([^"]+)"/>', xml)
    model_refs = [r for r in refs if re.fullmatch(rf"[A-Z]+{MODEL_ROW}:[A-Z]+{MODEL_ROW}", r)]
    merged = [_shift_refs(r, extra) for r in refs]
    merged += [re.sub(rf"{MODEL_ROW}\b", str(LAST_ROW + i), r) for i in range(extra) for r in model_refs]
    block = "".join(f'<mergeCell ref="{r}"/>' for r in merged)
    return re.sub(r"<mergeCells .*?</mergeCells>",
                  f'<mergeCells count="{len(merged)}">{block}</mergeCells>', xml, flags=re.S)


def _set(xml, ref, value):
    if value is None or value == "":
        return xml
    pattern = re.compile(rf'<c r="{ref}"( s="\d+")?[^>]*?(?:/>|>.*?</c>)', re.S)
    if isinstance(value, int):
        body = lambda m: f'<c r="{ref}"{m[1] or ""}><v>{value}</v></c>'
    else:
        text = escape(_ILLEGAL_XML.sub("", value))
        body = lambda m: (f'<c r="{ref}"{m[1] or ""} t="inlineStr">'
                          f'<is><t xml:space="preserve">{text}</t></is></c>')
    xml, n = pattern.subn(body, xml, count=1)
    if n != 1:
        raise InvoiceError(f"テンプレートにセル {ref} がありません")
    return xml


def _fill(xml, entries, apply_date):
    extra = 0 if len(entries) <= TEMPLATE_ROWS else len(entries) + SPARE_ROWS - TEMPLATE_ROWS
    if extra:
        xml = _add_rows(xml, extra)
    for ref, value in (("AI10", apply_date.year), ("AN10", apply_date.month), ("AQ10", apply_date.day)):
        xml = _set(xml, ref, value)
    for row, e in enumerate(entries, FIRST_ROW):
        cells = {"B": e.no, "C": f"{e.date.month}/{e.date.day}", "G": e.payee, "N": e.account,
                 "Z": e.headcount, "AB": e.amount, "AG": e.attendees}
        for col, value in cells.items():
            xml = _set(xml, f"{col}{row}", value)
    # 再計算しないビューアでも合計が見えるよう、計算済みの値も入れる
    total = sum(e.amount for e in entries)
    xml, n = re.subn(r"(<f>SUM\(AB13:AF\d+\)</f>)<v>[^<]*</v>", rf"\g<1><v>{total}</v>", xml)
    if n != 1:
        raise InvoiceError("テンプレートの合計式が見つかりません")
    return xml


def write(path, template, entries, apply_date):
    try:
        with zipfile.ZipFile(template) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        sheet = parts[SHEET].decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile) as err:
        raise InvoiceError(f"テンプレートを読めません: {template}（{err}）") from err
    if read_details(sheet):
        raise InvoiceError(f"テンプレートの明細行が空ではありません: {template}")
    parts = {**parts, SHEET: _fill(sheet, entries, apply_date).encode("utf-8")}
    # 計算順のキャッシュは Excel が作り直すので、行のずれを避けるため外す
    if parts.pop(CALC_CHAIN, None) is not None:
        for name, pattern in (("[Content_Types].xml", rb"<Override [^>]*calcChain[^>]*/>"),
                              ("xl/_rels/workbook.xml.rels", rb"<Relationship [^>]*calcChain[^>]*/>")):
            parts[name] = re.sub(pattern, b"", parts[name])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            z.writestr(name, body)


def read_details(sheet):
    """No. と金額が入った明細行の一覧。"""
    found = []
    for m in _ROW.finditer(sheet):
        if int(m[1]) < FIRST_ROW:
            continue
        no = re.search(r'<c r="B\d+"[^>]*><v>(\d+)</v>', m[0])
        amount = re.search(r'<c r="AB\d+"[^>]*><v>(\d+)</v>', m[0])
        if no and amount:
            found.append((int(no[1]), int(amount[1])))
    return found


def read_back(path):
    """(明細の一覧, 合計セルの値)"""
    with zipfile.ZipFile(path) as z:
        sheet = z.read(SHEET).decode("utf-8")
    return read_details(sheet), int(re.search(r"<f>SUM\([^)]*\)</f><v>(\d+)</v>", sheet)[1])
