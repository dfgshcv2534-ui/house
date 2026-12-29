"""평면도 한 쪽 읽기: 큰 글씨 타입 이름표('59A'), 면적, 방 이름으로 어느 주택형의 평면도인지 알아낸다.

LH·SH 팸플릿은 평면도 쪽마다 타입 이름표가 아주 크게 적혀 있다. 이 이름표와 쪽에 적힌 면적이 맞아떨어지면 확실하다.
글자가 그림으로만 들어 있는 팸플릿은 그림에서 글자를 읽는다.
"""
from __future__ import annotations

import re

from . import plans

READ_DPI = 170  # 글자를 읽을 그림

_LABEL = re.compile(r"(\d{2,3})(?:\.\d{1,4})?\s*(?:㎡|m²|m2)?\s*([A-Z]{0,3}\d?[A-Z]?(?:-\d)?)\s*(?:㎡|m²)?\s*(?:타입|형|TYPE|Type)?")
_AREA = re.compile(r"전\s*용\s*면\D{0,14}?(\d{2,3}\.\d{1,4})")
WEAK = re.compile(r"주\s*거\s*약\s*자|고\s*령\s*자\s*형")  # 주거약자용 (욕실·문턱 등이 다른 집)


def sides(page) -> list:
    """두 쪽을 펼친 판면이면 왼쪽·오른쪽으로 나눈다 (한 쪽에 타입 하나씩 있다)."""
    import pymupdf
    r = page.rect
    if r.width < r.height * 1.4:
        return [r]
    mid = (r.x0 + r.x1) / 2
    return [pymupdf.Rect(r.x0, r.y0, mid, r.y1), pymupdf.Rect(mid, r.y0, r.x1, r.y1)]


def words_of(page, clip) -> list[tuple[float, str, tuple]]:
    """가로로 쓴 글자 조각 [(크기, 글, 자리)]. 세로로 쓴 옆단 색인에는 다른 단지 이름도 있어서 뺀다."""
    out = []
    for block in page.get_text("dict", clip=clip)["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][1]) < 0.1:
                out += [(s["size"], s["text"].strip(), s["bbox"]) for s in line["spans"] if s["text"].strip()]
    return out


def label_of(words: list[tuple[float, str, tuple]]) -> tuple[str, str] | None:
    """가장 큰 글씨로 적힌 타입 이름표 → ('59', 'A'). '59' 와 작은 'A' 가 따로 떨어져 있어도 붙인다."""
    for size, text, box in sorted(words, key=lambda w: -w[0]):
        m = _LABEL.fullmatch(text)
        if not m:
            continue
        number, suffix = m.groups()
        if not suffix:
            near = [t for s, t, b in words if s >= size * 0.4 and re.fullmatch(r"[A-Z]{1,3}\d?", t)
                    and -size * 0.3 <= b[0] - box[2] <= size * 0.5 and b[1] < box[3] and b[3] > box[1]]
            suffix = near[0] if near else ""
        return number, suffix
    return None


def judge(label: tuple[str, str] | None, text: str) -> dict | None:
    """이 쪽이 한 타입의 평면도면 {'type': '59', 'label': '59A 확장형', 'weak': 주거약자용인지}. 아니면 None."""
    if len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)}) < 2:
        return None
    area = _AREA.search(text)
    size = float(area.group(1)) if area else None
    if label and size is not None and abs(int(label[0]) - size) > 3:
        if not any(int(v) == int(label[0]) for v in plans.numbers_in(text)):
            return None  # 이름표와 면적이 서로 다른 것을 가리킨다
        number, name = str(int(size)), f"{int(size)} ({''.join(label)})"  # 옛 팸플릿은 공급면적으로 부른다: '80㎡ A' = 전용 65.76㎡
    elif label:
        number, name = label[0], "".join(label)
    elif size is not None:
        number = name = str(int(size))
    else:
        return None
    shape = set(re.findall(r"비확장형|기본형|확장형", re.sub(r"\s", "", text)))
    return {"type": number, "label": name + (f" {shape.pop()}" if len(shape) == 1 else ""),
            "weak": bool(label and label[1].endswith("S") or WEAK.search(text))}


def render(page, dpi: int, clip=None):
    from PIL import Image
    pix = page.get_pixmap(dpi=dpi, alpha=False, clip=clip)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def letters_after(image, digits: int) -> str:
    """타입 이름표 그림에서 숫자(digits 자리) 뒤의 영문자만 읽는다. 이어진 획을 한 글자로 보고 왼쪽부터 센다."""
    from PIL import Image, ImageOps
    gray = ImageOps.autocontrast(image.convert("L"))
    gray.thumbnail((260, 160))
    w, h = gray.size
    if sorted(gray.tobytes())[w * h // 2] < 128:
        gray = ImageOps.invert(gray)  # 어두운 바탕에 밝은 글자
    ink = {(i % w, i // w) for i, v in enumerate(gray.tobytes()) if v < 110}
    shapes = []
    while ink:
        seed = ink.pop()
        shape, edge = {seed}, [seed]
        while edge:
            x, y = edge.pop()
            for spot in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if spot in ink:
                    ink.remove(spot)
                    shape.add(spot)
                    edge.append(spot)
        ys = [y for _, y in shape]
        if max(ys) - min(ys) >= h * 0.2 and 0 < min(x for x, _ in shape) and max(x for x, _ in shape) < w - 1:
            shapes.append(shape)
    out = ""
    for shape in sorted(shapes, key=lambda s: min(x for x, _ in s))[digits:digits + 3]:
        left, top = min(x for x, _ in shape), min(y for _, y in shape)
        one = Image.new("L", (max(x for x, _ in shape) - left + 31, max(y for _, y in shape) - top + 31), 255)
        for x, y in shape:
            one.putpixel((x - left + 15, y - top + 15), 0)
        out += plans.ocr(one, psm=8, allow="ABCDEFGHJKLST")[:1] or "?"
    return "" if "?" in out else out


def read_dpi(clip) -> int:
    """글자를 읽을 해상도. 손바닥만 한 판면(고척마젤란 전단은 한 변이 11cm)은 글자도 작아서 더 크게 그린다."""
    return 300 if max(clip.width, clip.height) < 360 else READ_DPI


def seen_label(page, clip, image, seen: list[dict], text: str) -> tuple[str, str] | None:
    """그림뿐인 쪽의 타입 이름표. 글자가 아주 커서 한 번에는 자주 놓친다 → 그림을 줄여 가며 다시 읽고, 면적과 맞거나 두 번 이상 같게 읽힌 것만 믿는다."""
    area = _AREA.search(text)
    size, numbers = float(area.group(1)) if area else None, plans.numbers_in(text)
    votes, spots, full = {}, {}, read_dpi(clip)

    def sure(n: str) -> bool:  # 이름표 59 는 전용면적 58.9~59.99㎡ 를 가리킨다
        return int(n) in (int(size), round(size)) if size is not None else any(int(v) == int(n) for v in numbers)

    for dpi in (full, 96, 72, 50):
        k = full / dpi
        for w in seen if dpi == full else plans.ocr_words(render(page, dpi, clip)):
            m = re.fullmatch(r"(\d{2,3})[A-Za-z0-9]{0,2}", w["text"])  # 뒤의 영문자는 숫자로 잘못 읽히기도 한다 ('594')
            for n in {m.group(1)[:2], m.group(1)} if m and w["h"] >= dpi * 0.4 else ():
                if len(n) == 2 or 100 <= int(n) < 150:
                    votes[n] = votes.get(n, 0) + 1
                    spots.setdefault(n, tuple(round(v * k) for v in (w["x"], w["y"], w["x"] + w["w"], w["y"] + w["h"])))
        if any(sure(n) for n in votes):
            break
    good = [n for n in votes if sure(n)] or [n for n, c in votes.items() if c >= 2]
    if not good:
        return None
    number = min(good, key=lambda n: (abs(int(n) + 0.5 - size) if size is not None else 0, -votes[n], -len(n)))
    x0, y0, x1, y1 = spots[number]
    pad = (y1 - y0) // 4
    return number, letters_after(image.crop((max(0, x0 - pad), max(0, y0 - pad), min(image.width, x1 + pad), min(image.height, y1 + pad))), len(number))


def read_view(page, clip, may_read: bool) -> tuple[dict | None, str, bool]:
    """(판정, 이름을 찾을 글, 그림에서 읽었는지)."""
    words = words_of(page, clip)
    text = " ".join(t for _, t, _ in words)
    if len(re.findall(r"[가-힣]", text)) >= 25:
        return judge(label_of(words), text), text, False
    if not may_read:
        return None, "", False
    image = render(page, read_dpi(clip), clip)
    seen = plans.ocr_words(image, lang="kor+eng")
    text = " ".join(w["text"] for w in seen)
    if len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)}) < 2:
        return None, text, True
    return judge(seen_label(page, clip, image, seen, text) or top_label(page, clip, text), text), text, True


def top_label(page, clip, text: str) -> tuple[str, str] | None:
    """색 상자에 적힌 가장 큰 이름표 → ('84', 'A')."""
    labels, _ = big_labels(page, clip, lambda: text)
    best = max(labels, key=lambda x: x["size"], default=None)
    return (best["number"], best["suffix"]) if best else None


# ---- 이름표가 여럿인 쪽 (LH 팸플릿) --------------------------------------------
# LH 팸플릿은 두 쪽을 펼친 판면에 한 타입을 크게 싣기도 하고, 왼쪽·오른쪽에 하나씩, 한 자리에 '46A'·'46AS'(주거약자용)를 겹쳐 싣기도 한다.

def _backed(number: str, text: str) -> bool:
    """이름표 숫자를 뒷받침하는 면적이 쪽에 적혀 있는지: 59 ↔ 59.98㎡, 26 ↔ 25.98㎡, 14 ↔ '1496000'(그림에서 읽다 점이 빠지고 ㎡ 가 0 으로 읽힌 14.9600㎡)."""
    n = int(number)
    return any(n - 0.5 <= v < n + 1 for v in plans.numbers_in(text)) or bool(re.search(rf"(?<![\d.,]){n}[.,\s]?\d{{4,5}}(?!\d)", text))


def _text_labels(words: list[tuple[float, str, tuple]], text: str) -> list[dict]:
    """글자로 적힌 이름표들 [{number, suffix, box}]. 본문보다 훨씬 큰 글씨이고, 같은 숫자의 면적이 쪽에 있는 것만."""
    if not words:
        return []
    sizes = sorted(size for size, _, _ in words)
    usual, found = sizes[len(sizes) // 2], []
    for size, raw, box in words:
        m = _LABEL.fullmatch(re.sub(r"\s+", " ", raw))
        if not m or "." in raw or size < usual * 1.6 or not _backed(m.group(1), text):  # '28.79㎡' 는 이름표가 아니라 면적
            continue
        suffix = m.group(2) or next((t for s, t, b in words if s >= size * 0.4 and re.fullmatch(r"[A-Z]{1,3}\d?", t)
                                     and -size * 0.3 <= b[0] - box[2] <= size * 0.5 and b[1] < box[3] and b[3] > box[1]), "")
        found.append({"number": m.group(1), "suffix": suffix, "box": box, "size": size})
    top = max((f["size"] for f in found), default=0)
    big = [f for f in found if f["size"] >= top * 0.7]
    return big + [f for f in found if f not in big and f["suffix"] and f["size"] >= top * 0.2 and any(_under(f, b) for b in big)]


def _under(small: dict, big: dict) -> bool:
    """작은 이름표가 큰 이름표 바로 아래, 같은 자리에 있는지: '40A' 밑의 '40B', '40C(주거약자용)'."""
    (x0, y0, x1, y1), (sx0, sy0, sx1, _) = big["box"], small["box"]
    tall = y1 - y0
    return small["number"] == big["number"] and sx0 < x1 + tall and sx1 > x0 - tall and 0 <= sy0 - y0 < tall * 5


def _meets(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


# ---- 그림 속 큰 이름표 ---------------------------------------------------------
# 글자가 그림으로만 든 팸플릿은 색 상자에 흰 글씨로 이름표를 적어서, 쪽을 통째로 읽으면 자주 놓친다.
# 그래서 바탕과 뚜렷이 다른 큰 글자 덩어리만 찾아, 흰 종이에 같은 크기의 검은 글씨로 모아 놓고 읽는다.

FIND_DPI = 100
LOOKS_LIKE = {"8": "B", "4": "A", "0": "D", "6": "G", "5": "S", "1": "I"}  # 영문자를 숫자로 잘못 읽은 것: '59A' → '594', '84B' → '848'


def _blobs(mask) -> list[tuple]:
    """이어진 획 덩어리들의 자리 [(x0, y0, x1, y1)]. 줄마다 이어진 점들을 묶고, 윗줄 것과 닿으면 한 덩어리로 본다."""
    w, h = mask.size
    data, parent, box, above = mask.tobytes(), [], [], []

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for y in range(h):
        row, k = [], 0
        for run in re.finditer(rb"\xff+", data[y * w:(y + 1) * w]):
            x0, x1 = run.span()
            while k < len(above) and above[k][1] <= x0:
                k += 1
            j, mine = k, None
            while j < len(above) and above[j][0] < x1:
                other = root(above[j][2])
                if mine is None:
                    mine = other
                elif other != mine:
                    parent[other], p, q = mine, box[mine], box[other]
                    box[mine] = min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3])
                j += 1
            if mine is None:
                mine = len(parent)
                parent.append(mine)
                box.append((x0, y, x1, y + 1))
            else:
                p = box[mine]
                box[mine] = min(p[0], x0), p[1], max(p[2], x1), y + 1
            row.append((x0, x1, mine))
        above = row
    return [box[i] for i in range(len(parent)) if parent[i] == i]


def _lines(blobs: list[tuple], low: float, high: float) -> list[list[tuple]]:
    """한 줄로 나란한 큰 글자들. '63A' 는 세 덩어리이고, 글자끼리 붙어 있으면 한두 덩어리다."""
    blobs = sorted(b for b in blobs if low <= b[3] - b[1] <= high and b[2] - b[0] <= 3.2 * (b[3] - b[1]))
    used, out = set(), []
    for i, first in enumerate(blobs):
        if i in used:
            continue
        line, tall = [first], first[3] - first[1]
        for j in range(i + 1, len(blobs)):
            b = blobs[j]
            if b[0] > line[-1][2] + tall * 0.7:
                break
            # 밑줄은 맞고 높이는 조금 달라도 된다: 숫자보다 작게 적은 'A'
            if j not in used and b[0] >= line[-1][2] - tall * 0.15 and abs(b[3] - first[3]) <= tall * 0.2 and tall * 0.45 <= b[3] - b[1] <= tall * 1.25:
                line.append(b)
                used.add(j)
        if len(line) <= 6 and tall * 0.9 <= line[-1][2] - line[0][0] <= tall * 5:
            out.append(line)
    return out


def _cuttings(image) -> list[dict]:
    """큰 글자로 보이는 자리들을 흰 바탕의 검은 글씨로 오려 낸 것 [{box, line, image}]."""
    from PIL import ImageChops, ImageFilter, ImageOps
    r, g, b = image.convert("RGB").split()
    gray = ImageChops.darker(ImageChops.darker(r, g), b)  # 색 바탕의 흰 글씨도, 흰 바탕의 색 글씨도 뚜렷해진다
    around, out = gray.filter(ImageFilter.GaussianBlur(FIND_DPI / 6)), []
    for light, gap in ((False, ImageChops.subtract(around, gray)), (True, ImageChops.subtract(gray, around))):
        for line in _lines(_blobs(gap.point(lambda v: 255 if v > 28 else 0)), gray.height * 0.014, gray.height * 0.09):
            box = min(b[0] for b in line), min(b[1] for b in line), line[-1][2], max(b[3] for b in line)
            pad = (box[3] - box[1]) * 0.14
            cut = gray.crop((max(0, round(box[0] - pad)), max(0, round(box[1] - pad)), min(gray.width, round(box[2] + pad)), min(gray.height, round(box[3] + pad))))
            out.append({"box": box, "line": line, "image": ImageOps.invert(cut) if light else cut})
    return out


def _read_cuttings(cuts: list[dict], tall: int) -> list[tuple[str, float]]:
    """오려 낸 것들을 높이 tall 로 맞춰 한 장에 늘어놓고 한 번에 읽는다 → [(글, 확신도)]."""
    from PIL import Image, ImageOps
    rows = []
    for cut in cuts:
        image, k = cut["image"], tall / (cut["box"][3] - cut["box"][1])
        rows.append(ImageOps.autocontrast(image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.LANCZOS), cutoff=1))
    sheet, tops, y = Image.new("L", (max(r.width for r in rows) + 60, sum(r.height + 30 for r in rows) + 30), 255), [], 30
    for row in rows:
        sheet.paste(row, (30, y))
        tops.append(y)
        y += row.height + 30
    got = [[] for _ in rows]
    for w in plans.ocr_words(sheet, psm=6):
        mid = w["y"] + w["h"] / 2
        k = next((k for k, top in enumerate(tops) if top - 15 <= mid < top + rows[k].height + 15), None)
        if k is not None:
            got[k].append(w)
    return [("".join(w["text"] for w in words), min((w["conf"] for w in words), default=0)) for words in got]


def _as_label(text: str, line: list[tuple], sure) -> tuple[str, str, float] | None:
    """읽은 글 → (숫자, 영문자, 믿음의 정도). sure(숫자): 그 숫자를 뒷받침하는 면적이 쪽에 있는지."""
    m = re.fullmatch(r"(\d{2,3})([A-Za-z]{0,3}(?:-?[1-9])?)", re.sub(r"[^0-9A-Za-z-]", "", text))
    if not m:
        return None
    number, suffix, trust = m.group(1), m.group(2).upper(), 1.0
    last = line[-1]
    if len(number) == 3 and not sure(number):
        if number[2] not in LOOKS_LIKE or not 13 <= int(number[:2]):
            return None
        number, suffix, trust = number[:2], LOOKS_LIKE[number[2]] + suffix, 0.6
    if len(line) == len(number) + 1 and suffix in ("", "I", "L", "1") and last[2] - last[0] < (last[3] - last[1]) * 0.36:
        suffix = "I"  # '84I' 의 가는 I 는 'l'·'1' 로 읽히거나 빠진다
    return number, suffix, trust


def big_labels(page, clip, find_text) -> tuple[list[dict], str]:
    """그림에서 찾은 큰 이름표들 [{number, suffix, box, size}] 과 쪽의 글. find_text(): 쪽의 글 (이름표로 보이는 것이 있을 때만 부른다)."""
    image = render(page, FIND_DPI, clip)
    cuts = _cuttings(image)
    reads = [_read_cuttings(cuts, tall) for tall in (44, 30)] if cuts else []
    maybe = [k for k in range(len(cuts)) if any(conf >= 25 and _as_label(text, cuts[k]["line"], lambda n: True) for text, conf in (r[k] for r in reads))]
    if not maybe:
        return [], ""
    text = find_text()

    def sure(number: str) -> bool:
        return _backed(number, text)

    spots: list[dict] = []
    for k in maybe:  # 같은 글자가 '어두운 글씨'와 '밝은 글씨' 양쪽에서 걸리면 표를 합친다
        same = next((s for s in spots if _meets(s["box"], cuts[k]["box"])), None)
        if not same:
            same = {"box": cuts[k]["box"], "cuts": [], "votes": {}}
            spots.append(same)
        elif len(cuts[k]["line"]) > max(len(cuts[c]["line"]) for c in same["cuts"]):
            same["box"] = cuts[k]["box"]
        same["cuts"].append(k)

    def vote(spot: dict, k: int, read: tuple[str, float]) -> None:
        if (label := _as_label(read[0], cuts[k]["line"], sure)) and read[1] > 0:
            spot["votes"][label[:2]] = spot["votes"].get(label[:2], 0) + read[1] * label[2]

    for spot in spots:
        for k in spot["cuts"]:
            for read in reads:
                vote(spot, k, read[k])
    shaky = [(s, k) for s in spots if max(s["votes"].values(), default=0) < 150 for k in s["cuts"]]
    if shaky:  # 한 번에 또렷하지 않은 것은 다른 크기로도 읽어 본다
        for tall in (60, 36, 24):
            for (spot, k), read in zip(shaky, _read_cuttings([cuts[k] for _, k in shaky], tall)):
                vote(spot, k, read)
    out, scale = [], 72 / FIND_DPI
    for spot in spots:
        ranked = sorted(spot["votes"].items(), key=lambda v: -v[1])
        if not ranked:
            continue
        (number, suffix), score = ranked[0]
        rival = next((v for (n, x), v in ranked[1:] if x or not suffix), 0)  # 영문자를 빠뜨리고 읽은 것은 맞수가 아니다
        if score < rival * 1.3 or score < (60 if sure(number) else 130 if suffix else 1000):
            continue
        x0, y0, x1, y1 = spot["box"]
        out.append({"number": number, "suffix": suffix, "size": (y1 - y0) * scale, "clear": all(spot is not s for s, _ in shaky),
                    "box": (clip.x0 + x0 * scale, clip.y0 + y0 * scale, clip.x0 + x1 * scale, clip.y0 + y1 * scale)})
    for x in out:  # 주거약자용 이름표('55DS')는 같은 쪽의 이름표('55D')에 S 를 붙인 것이다 → 'D' 를 흐릿하게 읽었으면 그쪽을 따른다
        base = {o["suffix"] for o in out if o["number"] == x["number"] and len(o["suffix"]) == 1 and o["clear"]}
        if not x["clear"] and re.fullmatch(r"[A-Z]S", x["suffix"]) and len(base) == 1 and x["suffix"][0] not in base:
            x["suffix"] = base.pop() + "S"
    top = max((x["size"] for x in out), default=0)
    big = [x for x in out if x["size"] >= top * 0.6]
    return big + [x for x in out if x not in big and x["suffix"] and any(_under(x, b) for b in big)], text


AREA_WORD = re.compile(r"면\s*적|(?:주\s*거|기\s*타)\s*[전공]\s*용")  # 평면도 쪽에는 면적표가 있고, 타입 이름만 적힌 실내 사진·가구 쪽에는 없다


def views(page, may_read: bool, whole: bool = False) -> tuple[list[dict], str, bool]:
    """이 쪽에 실린 평면도들 [{clip, side, labels: ['46A', '46AS']}], 쪽의 글, 그림에서 읽었는지. 이름표를 못 찾으면 빈 목록.

    글자가 그림으로만 든 쪽은 이름표부터 찾고(1초), 있을 때만 쪽의 글을 읽는다(5~10초). whole 이면 이름표가 없어도 읽는다.
    """
    import pymupdf
    r = page.rect
    words = words_of(page, r)
    text = " ".join(t for _, t, _ in words)
    hangul = len(re.findall(r"[가-힣]", text))
    read, labels = hangul < 25, []

    def read_all() -> str:
        return " ".join(w["text"] for w in plans.ocr_words(render(page, READ_DPI, r), lang="kor+eng"))

    if read:
        if not may_read:
            return [], text, False
        labels, text = big_labels(page, r, read_all)
        text = text or (read_all() if whole else "")
    rooms = len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)})
    if rooms < (1 if read else 3) or not AREA_WORD.search(text):  # 그림에서는 작은 방 이름을 자주 놓친다
        return [], text, read
    if not read:
        labels = _text_labels(words, text)
        if not labels and may_read and hangul < 1300:  # 글자가 있는 쪽도 이름표만 그림일 때가 있다
            labels, _ = big_labels(page, r, lambda: text)
    elif len(re.findall(r"[가-힣]", text)) > 1300:  # 글이 아주 많은 쪽은 마감재·가구 안내다
        labels = []
    if not labels:
        return [], text, read
    mid = (r.x0 + r.x1) / 2
    left = [x for x in labels if (x["box"][0] + x["box"][2]) / 2 < mid]
    right = [x for x in labels if x not in left]
    parts = [("", r, labels)]
    if left and right:
        a, b = (max(side, key=lambda x: x["size"]) for side in (left, right))
        if r.width > r.height * 1.3 and min(a["size"], b["size"]) >= max(a["size"], b["size"]) * 0.8 and abs(a["box"][1] - b["box"][1]) < a["size"] * 2:
            # 왼쪽·오른쪽에 다른 타입이 하나씩
            parts = [("a", pymupdf.Rect(r.x0, r.y0, mid, r.y1), left), ("b", pymupdf.Rect(mid, r.y0, r.x1, r.y1), right)]
        else:  # 한쪽은 그림 설명에 적힌 작은 글씨
            parts = [("", r, left if a["size"] >= b["size"] else right)]
    return [{"side": side, "clip": clip, "labels": list(dict.fromkeys(x["number"] + x["suffix"] for x in sorted(mine, key=lambda x: (-round(x["size"]), x["box"][1]))))}
            for side, clip, mine in parts], text, read
