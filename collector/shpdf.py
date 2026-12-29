"""SH 공고문 PDF 의 공급표 읽기: 단지·타입·대상·호수·보증금·월세와 단지 주소.

행복주택·장기전세처럼 수십 개 단지를 한꺼번에 모집하는 공고는 집 정보가 PDF 표에만 있다.
표마다 칸 순서가 달라서, 머리글 이름으로 칸을 찾는다. 단지·타입·호수·보증금 칸이 모두 있는 표만 공급표로 본다
(가점표·우선공급 배분표·전환 예시표에는 이 네 가지가 다 있지 않다).
"""
from __future__ import annotations

import re

from .common import GYEONGGI, SEOUL_GU, road_address, to_float, to_int

_JUNK = re.compile(r"[\x00-\x1f\s\ue000-\uf8ff]+")
_SITE = re.compile(r"단지\s*이름|단지\s*명|주택\s*명|공급\s*단지|건물\s*명")
_PRICE = re.compile(r"보증금|전세\s*금액|임대\s*가격")
_TYPE = re.compile(r"공급\s*유형|전용\s*면적|주택\s*형|평형|공급형")
_PLACE = re.compile(r"소재지|주소")
_TYPE_CELL = re.compile(r"(\d{2,3})(?:\.\d+)?\s*([A-Z]{0,2})")
_GRADE = re.compile(r"임\s*대\s*료\s*구\s*분")
MAX_ROWS = 400


def _cell(value) -> str:
    return re.sub(r"오\s+피스텔", "오피스텔", _JUNK.sub(" ", value or "")).strip()  # 칸이 좁아 줄이 바뀐 낱말


def _tight(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _gu(value: str) -> str | None:
    """'강 남 구' → '강남구', '노원' → '노원구', '의정부시' → '의정부시'."""
    text = _tight(value)
    return next((g for g in (*SEOUL_GU, *GYEONGGI) if text and text in (g, g[:-1])), None)


def _split_head(rows: list[list[str]]) -> int:
    """머리글이 몇 줄인지: 타입(숫자)과 호수가 나오는 첫 줄 또는 '계' 줄 앞까지."""
    for i, row in enumerate(rows[:6]):
        numbers = sum(1 for c in row if re.fullmatch(r"[\d,.\-]+", c))
        if numbers >= 3 or any(_tight(c) == "계" for c in row[:3]) and numbers:
            return i
    return 0


def _columns(head: list[list[str]]) -> list[str]:
    """칸마다 머리글을 위에서 아래로 이어 붙인다. 합쳐진 칸('보증금' 아래 '계·계약금·잔금')은 오른쪽 빈칸에도 물려준다."""
    width = max(len(r) for r in head)
    names = [""] * width
    for level, row in enumerate(head):
        last = ""
        for i in range(width):
            text = row[i] if i < len(row) else ""
            if text:
                last = text
            elif level and any(r[i] for r in head[:level] if i < len(r)):
                last = ""  # 윗줄에 제 이름이 따로 있는 칸은 옆 칸 이름을 물려받지 않는다
            names[i] += " " + (text or (last if level == 0 or not _own(head, level, i) else ""))
    return [re.sub(r"\s+", " ", n).strip() for n in names]


def _own(head: list[list[str]], level: int, i: int) -> bool:
    return any(i < len(r) and r[i] for r in head[:level])


def _find(names: list[str], pattern: re.Pattern, *, skip: str = r"(?!)") -> int | None:
    return next((i for i, n in enumerate(names) if pattern.search(n) and not re.search(skip, n)), None)


def _scale(name: str) -> float:
    """머리글에 적힌 단위로 '만원'에 맞추는 배수."""
    unit = _tight(name)
    return 0.1 if "천원" in unit else 1.0 if "만원" in unit else 0.0001


def _target(text: str) -> str:
    """'청 년 소득있음' → '청년(소득있음)', '일반'은 구분이 아니라서 비운다."""
    text = _tight(text)
    m = re.fullmatch(r"(.+?)(소득(?:있음|없음))", text)
    if m:
        return f"{m.group(1)}({m.group(2)})"
    return "" if text in ("일반", "-") else "주거약자용" if text in ("주거약자", "주거약자용") else text


def _detail(text: str) -> str | None:
    """세부 타입 이름들의 묶음 이름: '14A-1 14A-2' → '14A', '14B-1' → '14B-1'. 이름이 아니거나 여러 묶음이면 None."""
    names = text.upper().split()
    if not names or not all(re.fullmatch(r"\d{2,3}[A-Z]\d*(?:-\d+)?", n) for n in names):
        return None
    groups = {re.sub(r"-\d+$", "", n) for n in names}
    return names[0] if len(names) == 1 else groups.pop() if len(groups) == 1 else None


def _read_grades(rows: list[list[str]]) -> dict[str, dict[str, str]]:
    """청년안심주택의 '공급대상 및 임대금액' 표: 임대료 구분마다 누가 내는 값인지 → {'A': {'청년': '1순위', '신혼': '소득 50% 이내'}, …}"""
    names = _columns(rows[:1])
    grade, level = _find(names, _GRADE), _find(names, re.compile(r"임대료\s*수준"))
    if grade is None or level is None:
        return {}
    out = {}
    for row in rows[1:]:
        for i, name in enumerate(names):
            who = re.search(r"청년|신혼", name)
            text = re.sub(r"소득\s*(?=\d)", "소득 ", re.sub(r"%\s*", "% ", re.split(r"\(|,(?!\d)", row[i])[0])).strip() if who and i < len(row) else ""
            if text and text != "-" and re.fullmatch(r"[A-Z]", row[grade]):
                out.setdefault(row[grade], {})[who.group(0)] = text.replace(",", "·")
    return out


def _read_supply(rows: list[list[str]], grades: dict[str, dict[str, str]] | None = None) -> list[dict]:
    k = _split_head(rows)
    if not k:
        return []
    names = _columns(rows[:k])
    price = r"보증금|전세\s*금액|임대\s*가격|임대료|면적\s*\("
    site, typ = _find(names, _SITE), _find(names, _TYPE, skip=r"계약\s*면적")
    deposit = _find(names, _PRICE, skip=r"월\s*임대료")
    units = _find(names, re.compile(r"합계|호\s*수|세대\s*수|(?:^|\s)계(?:\s|$)"), skip=price + r"|규모|면적")
    if None in (site, typ, deposit, units):
        return []
    monthly = _find(names, re.compile(r"월\s*임대료"))
    prices = [(deposit, monthly, "")]
    if monthly is not None and re.search(r"수급자", names[deposit]):  # 영구임대: '수급자 등 / 일반 등' 으로 값이 두 벌
        found = [i for i, n in enumerate(names) if re.search(r"보증금", n)]
        prices = [(i, i + 1, "생계·의료급여 수급자" if "수급자" in names[i] else "일반") for i in found if i + 1 < len(names)]
    reserve = _find(names, re.compile(r"예비"), skip=price)
    gu = _find(names, re.compile(r"자\s*치\s*구|구\s*별"))
    excl = _find(names, re.compile(r"주거\s*전용|평면\s*유형"))
    place = _find(names, _PLACE)
    grade = _find(names, _GRADE)
    who = [i for i, n in enumerate(names) if re.search(r"공급\s*(?:구분|대상)|^유형$|계층|신청\s*자격", n)]
    out, now = [], {}
    for row in rows[k:]:
        get = lambda i: row[i] if i is not None and i < len(row) else ""  # noqa: E731
        name, code = get(site), _TYPE_CELL.fullmatch(_tight(get(typ)).upper())
        if _tight(name) in ("계", "합계", "소계") or not (name or code or to_int(get(deposit))):
            continue
        if get(gu) and _gu(get(gu)):
            now = {"gu": _gu(get(gu))}
        if name:
            now = {"gu": now.get("gu"), "site": re.sub(r"\s*\*+$", "", name)}
        if place is not None and get(place):
            now["place"] = get(place)
        if code:
            now.update(type=code.group(1) + code.group(2), raw=code.group(0), units=None, target="", excl=None)
        if get(excl):  # '16.25A 16.25B' 처럼 세부 타입을 함께 적거나, 면적 대신 세부 타입 이름만('14A-1 14A-2') 적기도 한다
            now["excl"] = to_float(size.group(0)) if (size := re.match(r"\d{2,3}\.\d+", get(excl))) else None
            now["raw"] = _detail(get(excl)) or now.get("raw")
        kinds = [get(i) for i in who if get(i)]
        if kinds:
            text = " ".join(kinds)
            if re.fullmatch(r"소득(?:있음|없음)", _tight(text)):  # '청년' 칸이 두 줄에 걸쳐 합쳐진 경우
                text = re.sub(r"\(.*", "", now.get("target") or "") + text
            now["target"] = _target(text)
        amount = to_float(get(deposit))
        if not now.get("site") or not now.get("type") or amount is None:
            continue
        for n, (dep, mon, group) in enumerate(prices):
            amount, rent = to_float(get(dep)), to_float(get(mon))
            target = now.get("target") or group
            if grade is not None:  # 같은 집이라도 순위·소득에 따라 임대료가 다르다: '청년' + A → '청년 1순위'
                told = (grades or {}).get(get(grade), {}).get("신혼" if target.startswith("신혼") else "청년")
                target = re.sub(r"^신혼(?!부부)", "신혼부부", target).replace("II", "Ⅱ").replace("I", "Ⅰ")
                target = f"{target} {told or get(grade)}".strip()
            one = {"gu": now["gu"], "site": now["site"], "type": now["type"], "raw": now["raw"], "units": None if n else to_int(get(units)),
                   "reserve": None if n else to_int(get(reserve)),
                   "deposit": round(amount * _scale(names[dep])) if amount is not None else None,
                   "monthly": round(rent * _scale(names[mon]) * 10000) if rent else None,
                   "excl": now.get("excl"), "target": target, "place": now.get("place")}
            out.append({key: value for key, value in one.items() if value not in (None, "")})
    called = {}
    for one in out:
        called.setdefault((one["site"], one["type"]), set()).add(one["raw"])
    for one in out:  # 한 단지에 '30.19' 와 '30.4', '14A' 와 '14B-1' 이 따로 있으면 모두 '30', '14' 로 부르지 않는다
        raw = one.pop("raw")
        if len(called[one["site"], one["type"]]) > 1:
            one["type"] = raw
    return out


def _read_sizes(rows: list[list[str]]) -> list[dict]:
    """임대 조건과 따로 실린 '공급 현황' 표(단지·유형·주거전용 면적) → [{site, type, excl}]. 임대 조건 표의 면적에는 오타가 있기도 하다."""
    k = _split_head(rows)
    if not k:
        return []
    names = _columns(rows[:k])
    site, typ, excl = _find(names, _SITE), _find(names, _TYPE, skip=r"주거\s*전용|계약\s*면적"), _find(names, re.compile(r"주거\s*전용"))
    if None in (site, typ, excl) or _find(names, _PRICE) is not None:
        return []
    out, name = [], ""
    for row in rows[k:]:
        name = row[site] or name
        text, size = _tight(row[typ]).upper(), to_float(row[excl])
        code, detail = _TYPE_CELL.match(text), re.search(r"\((\d{2,3}[A-Z]\d*)(-\d+)?\)", text)  # '14 (14A-1)'
        if name and code and size:
            kinds = [code.group(1) + code.group(2), code.group(0), *([detail.group(1), detail.group(1) + (detail.group(2) or "")] if detail else [])]
            out += [{"site": name, "type": t, "excl": size} for t in dict.fromkeys(kinds)]
    return out


def _read_places(rows: list[list[str]]) -> list[dict]:
    """단지별 주소표 → [{name, gu, address}]."""
    names = _columns(rows[:1])
    site, place, gu = _find(names, _SITE), _find(names, _PLACE), _find(names, re.compile(r"자\s*치\s*구"))
    if site is None or place is None or site == place:
        return []
    out, last = [], None
    for row in rows[1:]:
        last = _gu(row[gu]) or last if gu is not None and gu < len(row) else last
        if max(site, place) >= len(row) or not row[site]:
            continue
        address = road_address(row[place], last)
        if address:
            out.append({"name": row[site], "address": address})
    return out


def read(doc) -> dict:
    """{"rows": 공급표 줄들, "places": 단지별 주소, "sizes"?: 공급 현황 표의 면적}. 공급표가 없으면 빈 dict."""
    supply, places, sizes, grades = [], [], [], {}
    for page in doc:
        text = _tight(page.get_text())
        if not re.search(r"단지이름|단지명|주택명|공급단지|건물명", text) or not re.search(r"보증금|전세금액|소재지|주소|주거전용", text):
            continue
        for table in page.find_tables().tables:
            rows = [[_cell(c) for c in row] for row in table.extract()]
            if len(rows) < 2:
                continue
            grades.update(_read_grades(rows))
            found = _read_supply(rows, grades)
            supply += found
            if not found:
                places += _read_places(rows)
                sizes += _read_sizes(rows)
        if len(supply) >= MAX_ROWS:
            break
    if not supply:
        return {}
    return {"rows": supply[:MAX_ROWS], "places": places, **({"sizes": sizes} if sizes else {})}
