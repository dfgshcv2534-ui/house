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
            "weak": bool(label and label[1].endswith("S") or re.search(r"주\s*거\s*약\s*자|고\s*령\s*자\s*형", text))}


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


def seen_label(page, clip, image, seen: list[dict], text: str) -> tuple[str, str] | None:
    """그림뿐인 쪽의 타입 이름표. 글자가 아주 커서 한 번에는 자주 놓친다 → 그림을 줄여 가며 다시 읽고, 면적과 맞거나 두 번 이상 같게 읽힌 것만 믿는다."""
    area = _AREA.search(text)
    size, numbers = float(area.group(1)) if area else None, plans.numbers_in(text)
    votes, spots = {}, {}

    def sure(n: str) -> bool:  # 이름표 59 는 전용면적 58.9~59.99㎡ 를 가리킨다
        return int(n) in (int(size), round(size)) if size is not None else any(int(v) == int(n) for v in numbers)

    for dpi in (READ_DPI, 96, 72, 50):
        k = READ_DPI / dpi
        for w in seen if dpi == READ_DPI else plans.ocr_words(render(page, dpi, clip)):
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
    image = render(page, READ_DPI, clip)
    seen = plans.ocr_words(image, lang="kor+eng")
    text = " ".join(w["text"] for w in seen)
    rooms = len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)})
    return judge(seen_label(page, clip, image, seen, text), text) if rooms >= 2 else None, text, True


# ---- 이름표가 여럿인 쪽 (LH 팸플릿) --------------------------------------------
# LH 팸플릿은 두 쪽을 펼친 판면에 한 타입을 크게 싣기도 하고, 왼쪽·오른쪽에 하나씩, 한 자리에 '46A'·'46AS'(주거약자용)를 겹쳐 싣기도 한다.

def _backed(number: str, text: str) -> bool:
    """이름표 숫자를 뒷받침하는 면적이 쪽에 적혀 있는지: 59 ↔ 59.98㎡, 26 ↔ 25.98㎡, 14 ↔ '1496000'(그림에서 읽다 점이 빠진 14.96000)."""
    n = int(number)
    return any(n - 0.5 <= v < n + 1 for v in plans.numbers_in(text)) or bool(re.search(rf"(?<!\d){n}\s?\d{{4,5}}(?!\d)", text))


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


def _image_labels(page, clip, text: str) -> list[dict]:
    """그림에서 이름표 찾기. 글씨가 커서 줄인 그림에서 더 잘 읽히고, 크기마다 놓치는 것이 달라서 두세 번 읽는다."""
    image, spots, clear_reads = render(page, READ_DPI, clip), [], []

    def note(words: list[dict], scale: float, dx: float, dy: float, tall: float) -> None:
        for w in words:
            m = re.fullmatch(r"(\d{2,3})([A-Za-z0-9]{0,4})", w["text"])
            if not m or w["h"] * scale < tall:
                continue
            box = tuple(v * scale + o for v, o in ((w["x"], dx), (w["y"], dy), (w["x"] + w["w"], dx), (w["y"] + w["h"], dy)))
            digits = m.group(1)
            number = digits if _backed(digits, text) else None
            if not number and len(digits) == 3 and digits[2] in "4865" and _backed(digits[:2], text):
                number = digits[:2]  # '59A' 를 '594', '84B' 를 '848' 로 잘못 읽은 것
            clear = w["conf"] >= 80 and re.fullmatch(r"(\d{2,3})([A-HJ-LSTa-hj-lst]{1,3}\d?)?", w["text"])  # 또렷하게 읽힌 것은 그대로 믿는다
            if not number and clear and w["conf"] >= 88:  # 면적을 못 읽은 쪽: 크기를 바꿔 읽어도 똑같이 또렷하면 이름표로 본다
                if any(t == w["text"] and _meets(box, b) for t, b in clear_reads):
                    number = clear.group(1)
                clear_reads.append((w["text"], box))
            if not number:
                continue
            tail = w["text"][len(number):].upper() if clear else None
            same = next((s for s in spots if _meets(box, s["box"])), None)
            if not same:
                spots.append({"number": number, "suffix": tail, "box": box, "tall": box[3] - box[1]})
            elif same["suffix"] is None and tail:
                same.update(number=number, suffix=tail)

    for dpi in (96, 72, 120, 150):
        note(plans.ocr_words(render(page, dpi, clip)), READ_DPI / dpi, 0, 0, READ_DPI * 0.24)
        if spots and dpi != 96:
            break
    tallest = max((s["tall"] for s in spots), default=0)
    big = [s for s in spots if s["tall"] >= tallest * 0.6]
    if len(big) == 1 and len(spots) == 1:  # 바로 아래에 겹쳐 적힌 이름표를 놓치지 않게 그 자리만 다시 읽는다
        x0, y0, x1, y1 = big[0]["box"]
        w, h = x1 - x0, y1 - y0
        area = tuple(round(v) for v in (max(0, x0 - w * 0.5), y1 + h * 0.05, min(image.width, x1 + w), min(image.height, y1 + h * 2.6)))
        if area[3] - area[1] > h * 0.8:
            note(plans.ocr_words(image.crop(area).resize(((area[2] - area[0]) // 2, (area[3] - area[1]) // 2)), psm=6), 2, area[0], area[1], h * 0.3)
    out, k = [], 72 / READ_DPI
    for s in spots:
        if s not in big and not (s["suffix"] and any(_under(s, b) for b in big)):
            continue
        x0, y0, x1, y1 = s["box"]
        if s["suffix"] is None:
            pad = s["tall"] / 4
            s["suffix"] = letters_after(image.crop(tuple(round(v) for v in (max(0, x0 - pad), max(0, y0 - pad / 2), min(image.width, x1 + pad), min(image.height, y1 + pad / 2)))),
                                        len(s["number"]))
        out.append({"number": s["number"], "suffix": s["suffix"], "size": s["tall"] * k,
                    "box": (clip.x0 + x0 * k, clip.y0 + y0 * k, clip.x0 + x1 * k, clip.y0 + y1 * k)})
    return out


def views(page, may_read: bool) -> tuple[list[dict], str, bool]:
    """이 쪽에 실린 평면도들 [{clip, side, labels: ['46A', '46AS']}], 쪽의 글, 그림에서 읽었는지. 이름표를 못 찾으면 빈 목록."""
    import pymupdf
    r = page.rect
    words = words_of(page, r)
    text, read = " ".join(t for _, t, _ in words), False
    if len(re.findall(r"[가-힣]", text)) < 25:
        if not may_read:
            return [], text, False
        text, read = " ".join(w["text"] for w in plans.ocr_words(render(page, READ_DPI, r), lang="kor+eng")), True
    rooms = len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)})
    if rooms < (1 if read and re.search(r"전\s*용", text) else 3):  # 그림에서는 작은 방 이름을 자주 놓친다
        return [], text, read
    labels = [] if read else _text_labels(words, text)
    if not labels and may_read and len(re.findall(r"[가-힣]", text)) < 1300:  # 글자가 있는 쪽도 이름표만 그림일 때가 있다
        labels = _image_labels(page, r, text)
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
