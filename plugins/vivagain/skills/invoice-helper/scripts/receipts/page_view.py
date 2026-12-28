"""ページの描画命令をたどり、画像がページにそのまま見えているか確かめる。

領収書として読む画像と、分割 PDF で人が見るページが食い違わないようにするため。
スキャンで使われる書き方だけを通し、ほかはすべて「見えていない」とする。
"""
import re

MIN_IMAGE_SHOWN = 0.98  # 画像のうち、ページに見えている割合
MIN_PAGE_COVERED = 0.5  # ページのうち、画像が占める割合
MAX_TOKENS = 300
MAX_TOKEN_LENGTH = 64  # 長い数や名前は、ビューアが途中で切る
# 値が大きすぎたり小さすぎたりすると、単精度で計算するビューアと結果が食い違う
MAX_VALUE = 100_000
MIN_SCALE = 1e-6
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

_SPACE = re.compile(rb"[\x00\t\n\x0c\r ]+")
_NUMBER = re.compile(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_NAME = re.compile(rb"/[A-Za-z0-9_.+-]+")
# 読み上げ用の目印。引数だけを除き、命令の BDC は残す（前の引数が次の命令に渡らないように）
_TAG = re.compile(rb"/[A-Za-z0-9]{1,32}[\x00\t\n\x0c\r ]*<<[\x00\t\n\x0c\r ]*/MCID[\x00\t\n\x0c\r ]+[0-9]{1,9}"
                  rb"[\x00\t\n\x0c\r ]*>>[\x00\t\n\x0c\r ]*BDC(?![^\x00\t\n\x0c\r ])")
# 命令と引数の数。後半は、画像の見え方を変えない命令（線と色の設定、目印）
_ARITY = {b"q": 0, b"Q": 0, b"cm": 6, b"re": 4, b"W": 0, b"W*": 0, b"n": 0, b"gs": 1, b"Do": 1,
          b"ri": 1, b"i": 1, b"w": 1, b"J": 1, b"j": 1, b"M": 1, b"g": 1, b"G": 1, b"rg": 3, b"RG": 3,
          b"k": 4, b"K": 4, b"BMC": 1, b"BDC": 0, b"EMC": 0}
_NAME_ARGUMENT = {b"gs", b"Do", b"ri", b"BMC"}
# 透明度などの設定のうち、知っている項目だけを通す
_STATE_KEYS = {"/Type", "/ca", "/CA", "/BM", "/SMask", "/AIS", "/SA", "/SM", "/OP", "/op", "/OPM",
               "/LW", "/LC", "/LJ", "/ML", "/D", "/RI", "/FL", "/TK"}


def _operations(content):
    """(命令, 引数) の一覧。知らない書き方が1つでもあれば None。"""
    tokens = [t for t in _SPACE.split(_TAG.sub(b" BDC ", content)) if t]
    if len(tokens) > MAX_TOKENS or any(len(t) > MAX_TOKEN_LENGTH for t in tokens):
        return None
    found, args = [], []
    for token in tokens:
        if token not in _ARITY:
            args.append(token)
            continue
        pattern = _NAME if token in _NAME_ARGUMENT else _NUMBER
        if len(args) != _ARITY[token] or not all(pattern.fullmatch(a) for a in args):
            return None
        found.append((token, [a.decode() if pattern is _NAME else float(a) for a in args]))
        args = []
    return None if args else found


def _multiply(m, n):
    """行列 m の後に n を適用する行列。"""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s, e * p + f * r + t, e * q + f * s + u)


def _is_safe(matrix):
    a, b, c, d, _, _ = matrix
    return max(map(abs, matrix)) <= MAX_VALUE and abs(a * d - b * c) >= MIN_SCALE


def _place(x, y, w, h, matrix):
    """長方形を行列で動かした (左, 下, 右, 上)。軸に平行でなくなるときは None。"""
    a, b, c, d, e, f = matrix
    if not (b == c == 0 or a == d == 0):
        return None
    xs = [a * px + c * py + e for px in (x, x + w) for py in (y, y + h)]
    ys = [b * px + d * py + f for px in (x, x + w) for py in (y, y + h)]
    return min(xs), min(ys), max(xs), max(ys)


def _intersect(r, s):
    return max(r[0], s[0]), max(r[1], s[1]), min(r[2], s[2]), min(r[3], s[3])


def _area(r):
    return max(r[2] - r[0], 0) * max(r[3] - r[1], 0)


def _is_opaque(state):
    return (set(state) <= _STATE_KEYS and state.get("/ca", 1) == 1
            and state.get("/SMask", "/None") == "/None" and state.get("/BM", "/Normal") == "/Normal")


def _drawn_image(operations, page_box, states):
    """(画像の名前, 画像の範囲, 切り抜きの範囲)。1枚の画像を描くだけのページでなければ None。"""
    matrix, clip, stack = IDENTITY, page_box, []
    frame, expected, drawn = None, None, None
    for op, args in operations:
        # 長方形は「re W n」の形で、切り抜きに使うときだけ認める
        if op not in (expected or _ARITY.keys() - {b"W", b"W*", b"n"}):
            return None
        expected = None
        if op == b"q":
            stack.append((matrix, clip))
        elif op == b"Q":
            if not stack:
                return None
            matrix, clip = stack.pop()
        elif op == b"cm":
            matrix = _multiply(args, matrix)
            if not _is_safe(args) or not _is_safe(matrix):
                return None
        elif op == b"re":
            frame, expected = _place(*args, matrix), (b"W", b"W*")
            if frame is None or max(map(abs, args)) > MAX_VALUE:
                return None
        elif op in (b"W", b"W*"):
            expected = (b"n",)
        elif op == b"n":
            clip = _intersect(clip, frame)
        elif op == b"gs" and not _is_opaque(states[args[0]].get_object()):
            return None
        elif op == b"Do":
            box = _place(0, 0, 1, 1, matrix)
            if drawn or box is None:
                return None
            drawn = args[0], box, clip
    return None if expected else drawn


def shown_image(content, page_box, states):
    """ページに1枚だけ、隠れずに大きく描かれている画像の名前。なければ None。"""
    operations = _operations(content)
    drawn = _drawn_image(operations, page_box, states) if operations else None
    if drawn is None:
        return None
    name, box, clip = drawn
    visible = _area(_intersect(box, clip))
    shown = visible > 0 and visible >= _area(box) * MIN_IMAGE_SHOWN and visible >= _area(page_box) * MIN_PAGE_COVERED
    return name if shown else None
