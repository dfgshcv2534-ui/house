"""GH 경기주택도시공사 주택청약·임대센터 (apply.gh.or.kr) 임대 공고.

API가 없어 공개 목록과 상세 페이지를 읽는다. (분양은 청약홈으로 접수해서 청약홈 쪽에서 들어온다)
- 임대주택 게시판: 상세에 단지별 주소·면적·모집호수·주택형·일정이 표로 있고, '36A 평면도'처럼 이름 붙은 그림도 있다.
- 매입임대 게시판: 표가 없어서 안내 글의 접수기간이나 접수처 운영기간을 쓴다.
"""
from __future__ import annotations

import re
import time
from datetime import timedelta

from bs4 import BeautifulSoup

from . import schedule
from .common import (
    GYEONGGI, SPECIAL, SourceError, clean, clean_title, drop_reposts, get, is_correction, is_recruitment_title, kst_today, log,
    place_in_text, sigungu, special_kind, targets_of, to_float, to_int, to_iso, to_month,
)
from .sh import EXCLUDE, classify

BASE = "https://apply.gh.or.kr"
BOARDS = [
    {"key": "rent", "name": "임대주택", "path": "/sb/sr/sr7150"},
    {"key": "buy", "name": "매입임대", "path": "/sb/sr/sr7155"},
]
LOOKBACK_DAYS = 120
MAX_PAGES = 6


def parse_list(html: str) -> list[dict]:
    """목록 표 → [{no, kind, title, place, notice, end, state}]. 셀: 번호·유형·제목·지역·첨부·공고일·마감일·상태…"""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.select("tbody tr"):
        a = tr.find("a", attrs={"data-pbancno": True})
        if a is None:
            continue
        tds = [clean(td.get_text(" ")) or "" for td in tr.find_all("td", recursive=False)]
        texts = [clean(t) for t in tr.stripped_strings]
        dates = [d for d in (to_iso(t) for t in texts) if d]
        state = next((t for t in texts if re.search(r"접수\s*(?:중|마감|예정)|공고중|모집중|마감", t or "")), None)
        out.append({
            "no": a["data-pbancno"],
            "kind": clean(tds[1]) if len(tds) > 1 else None,
            "title": clean(a.get_text(" ")),
            "place": next((t for t in texts if t in GYEONGGI or t == "경기도"), None),
            "notice": dates[0] if dates else None,
            "end": dates[1] if len(dates) > 1 else None,
            "state": state,
        })
    return out


# ---- 상세 페이지 ------------------------------------------------------------

def _cells(table) -> dict[str, str]:
    """표의 이름칸(th) → 바로 옆 칸(td)의 글."""
    out: dict[str, str] = {}
    for th in table.find_all("th") if table else []:
        td = th.find_next_sibling("td")
        if td is not None:
            out.setdefault(re.sub(r"\s", "", th.get_text()), clean(td.get_text(" ")) or "")
    return out


def home_address(text: str | None) -> str | None:
    """'경기도 안양시 만안구 안양동 708-238 안양어반포레… 201동 지도보기' → 번지까지만 (지도에서 찾을 수 있게)."""
    text = clean(re.sub(r"지도보기", " ", text or ""))
    m = re.match(r"(경기\S*\s.*?\d+(?:-\d+)?(?:번길\s*\d+(?:-\d+)?)?)(?=[\s,(]|$)", text or "")
    return m.group(1) if m else text


def _periods(tab) -> dict[str, tuple[str, str | None]]:
    """'공급일정' 목록 → {'온라인접수기간': (시작, 끝), '당첨자발표일': (날, 날), …}. '2026.09.01 ~' 처럼 끝이 없으면 끝은 None."""
    out = {}
    for li in tab.select("li"):
        label, text = li.find("b"), clean(li.get_text(" ")) or ""
        days = [d for d in map(to_iso, re.findall(r"20\d{2}\.\d{2}\.\d{2}", text)) if d]
        if label and days:
            out[re.sub(r"[\s:]", "", label.get_text())] = (days[0], days[-1] if len(days) > 1 or "~" not in text else None)
    return out


def _site(tab) -> dict:
    """단지 하나(탭 하나)의 공급정보."""
    info = _cells(tab.find("table"))
    pictures = []
    for button in tab.select("button[data-show]"):
        img = tab.select_one(f"[id='{button['data-show']}'] img[src]")
        if img and str(img["src"]).startswith("http"):
            pictures.append({"label": clean(button.get_text(" ")) or "", "url": img["src"]})
    houses = []
    for tr in tab.select("tr.tb_house_con"):
        button = tr.find("button")
        cells = [clean(td.get_text(" ")) or "" for td in tr.find_all("td", recursive=False)]
        if button is None or len(cells) < 5:
            continue
        code = clean(button.get("data-housetycd")) or cells[0].split(" ")[0]
        who = re.sub(r"\s*[,(]\s*", "·", cells[0].removeprefix(code).strip()).replace(")", "")  # '고령자(주거약자)' → '고령자·주거약자'
        houses.append({"code": code, "who": who, "excl": to_float(cells[1]), "units": to_int(cells[2]),
                       "deposit": to_int(cells[3]), "monthly": to_int(cells[4])})
    return {"name": info.get("지구명"), "address": home_address(info.get("소재지")), "area": info.get("전용면적(m²)"),
            "units": to_int(info.get("모집호수")), "heating": info.get("난방방식"), "moveIn": to_month(info.get("입주예정월")),
            "houses": houses, "pictures": pictures, "periods": _periods(tab)}


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for x in soup(["script", "style"]):
        x.decompose()
    box = soup.select_one(".sub_content") or soup
    files: list[dict] = []
    for a in box.select("a[href*='selectFileDown.do']"):
        name = re.sub(r"\s*\(\s*[\d,]+\s*Byte\s*\)\s*$", "", clean(a.get_text(" ")) or "")
        if name and a["href"].startswith("http") and a["href"] not in [f["url"] for f in files]:
            files.append({"name": name, "url": a["href"]})
    office = _cells(getattr(box.select_one("tbody.tb_infofc"), "parent", None))
    tabs = [t for t in box.select("div[id^='tab']") if re.fullmatch(r"tab\d+", t["id"])]
    sites = [_site(t) for t in tabs]
    for t in tabs:
        t.decompose()
    for table in box.find_all("table"):  # 남는 글은 안내사항뿐이게
        table.decompose()
    return {"files": files, "sites": sites, "office": office, "text": clean(box.get_text(" ")) or ""}


def _code(text: str) -> tuple[str, set[str], str] | None:
    """'36A' → ('36', {'A'}, 'A'), '세대평면도[44ABC1_청년]' → ('44', {'A','B','C'}, 'ABC1'), '24타입' → ('24', set(), '')."""
    m = re.search(r"(?<!\d)(\d{2,3})\s*(?:타입|형)?\s*([A-Z][A-Z0-9]*(?:\s*[,\-]\s*(?:[A-Z]\d*|\d+))*)?", text or "")
    if not m:
        return None
    suffix = re.sub(r"[^A-Z0-9]", "", m.group(2) or "")
    return m.group(1), set(re.findall(r"[A-Z]", suffix)), suffix


def match_pictures(pictures: list[dict], codes: list[str]) -> list[tuple[dict, list[str]]]:
    """평면도 그림 ↔ 이 단지의 주택형. 이름이 똑같은 그림 → 글자만 같은 그림('36A1' ↔ '36A') → 숫자만 적힌 그림('24타입') 순으로 맞춘다.

    공고에 없는 주택형의 그림(지난 모집 때 쓴 것)은 버린다.
    """
    drawings = [(p, _code(p["label"])) for p in pictures if re.search(r"평면|^\d{2,3}\s*(?:타입|형)", p["label"])]
    wanted = {c: _code(c) for c in codes}
    numbers = {w[0] for w in wanted.values() if w}
    out: dict[str, tuple[dict, list[str]]] = {}
    for code, want in wanted.items():
        if not want:
            continue
        same = [(p, k) for p, k in drawings if k and k[0] == want[0]]
        tiers = [
            [p for p, k in same if k[2] == want[2]],
            [p for p, k in same if k[1] and want[1] and want[1] <= k[1] and not re.search(r"\d", k[2])],
            [p for p, k in same if k[1] and k[1] <= want[1] and not re.search(r"\d", k[2])],  # '35A,B' ↔ 35A 그림과 35B 그림
            [p for p, k in same if not k[2]],
            [p for p, k in same if not want[2]],                          # 공고는 '49형'으로 합쳐 모집, 그림은 49A·49B·49C
            [p for p, k in drawings if k is None] if len(numbers) == 1 else [],  # 이름이 그냥 '평면도'
        ]
        for p in next((t for t in tiers if t), []):
            out.setdefault(p["url"], (p, []))[1].append(code)
    return list(out.values())


def cities_in(text: str) -> list[str]:
    """안내 글에 적힌 모집 지역: '고양시 원흥동', '[광명, 수원, 시흥]' → 시·군 이름들."""
    found = [(m.start(), m.group(0)) for m in re.finditer("|".join(GYEONGGI), text)]
    for box in re.finditer(r"\[([가-힣]{2,4}(?:\s*,\s*[가-힣]{2,4})*)\]", text):
        for name in re.split(r"\s*,\s*", box.group(1)):
            found += [(box.start(), g) for g in GYEONGGI if g[:-1] == name]
    return list(dict.fromkeys(g for _, g in sorted(found)))


def _dates(row: dict, detail: dict) -> tuple[dict, dict, str]:
    """(dates, 덧붙일 것, 일정을 어디서 읽었는지)."""
    dates = {k: v for k, v in {"notice": row.get("notice"), "end": row.get("end")}.items() if v}
    told = schedule.read(detail.get("text"), row.get("notice"))  # 안내사항 글에 적힌 일정
    extra = schedule.extras_of(told)
    periods = [s["periods"] for s in detail.get("sites") or [] if s["periods"]]

    def every(label: str) -> list[tuple[str, str | None]]:
        return [p[label] for p in periods if label in p]

    apply = every("온라인접수기간") or every("현장접수기간")
    if apply:
        dates["start"] = min(a for a, _ in apply)
        ends = [b for _, b in apply]
        if None in ends:  # '2026.09.01 ~' : 다 찰 때까지 받는 모집
            dates.pop("end", None)
            extra["rolling"] = True
        else:
            dates["end"] = max(ends)
            # 표에는 1순위 날만 적고, 안내 글에 전체 기간(후순위까지)을 적는 공고가 있다
            if told.get("start") == dates["start"] and told.get("end", "") > dates["end"]:
                dates["end"] = told["end"]
        for key, label in (("winner", "당첨자발표일"), ("contract", "계약기간")):
            if days := every(label):
                first, last = min(a for a, _ in days), max(b or a for a, b in days)
                dates.update({"winner": first} if key == "winner" else {"contract_start": first, "contract_end": last})
        if (extra.get("steps") or [{}])[0].get("start") != dates["start"]:
            extra.pop("steps", None)
        return dates, extra, "api"
    if told.get("start"):
        return {**dates, **schedule.dates_of(told)}, extra, "본문"
    office = re.findall(r"20\d{2}\.\d{2}\.\d{2}", (detail.get("office") or {}).get("접수처운영기간", ""))
    if len(office) == 2:
        return {**dates, "start": to_iso(office[0]), "end": to_iso(office[1])}, {}, "본문"
    return dates, extra, "api" if dates.get("end") else "없음"


def to_notice(row: dict, board: dict, detail: dict | None = None) -> dict:
    detail = detail or {}
    title = clean_title(row["title"]) or ""
    kind = row.get("kind") or ""
    cat = "임대"
    special = special_kind(kind, title)
    if special:
        kind, cat = special, SPECIAL
    elif not kind:
        kind, cat = classify(title, "임대")
    dates, extra, basis = _dates(row, detail)
    item = {
        "id": f"gh:{board['key']}:{row['no']}",
        "source": "GH",
        "sector": "공공",
        "region": "경기",
        "cat": cat,
        "kind": kind,
        "name": title,
        "address": None,
        "gu": row["place"] if row.get("place") in GYEONGGI else None,
        "units": None,
        "dates": dates,
        "dateBasis": basis,
        **extra,
        "statusHint": row.get("state"),
        "moveIn": None,
        "models": [],
        "priceMin": None,
        "priceMax": None,
        "tags": ["정정공고"] if is_correction(row["title"]) or re.search(r"정정|변경", title) else [],
        "targets": targets_of(title),
        "builder": None,
        "supplier": "GH",
        "tel": clean((detail.get("office") or {}).get("전화번호")),
        "url": f"{BASE}{board['path']}/selectPbancDetailView.do?pbancNo={row['no']}",
        "homepage": None,
        "files": detail.get("files") or [],
    }
    sites = [s for s in detail.get("sites") or [] if s["name"] or s["address"]]
    if sites:
        _apply_sites(item, sites)
    elif not item["gu"]:  # 매입임대: 지역이 '경기도'로만 적혀 있다 → 제목·파일 이름, 안내 글에서 찾는다
        item["gu"] = next(filter(None, (place_in_text(t, "경기") for t in [title, *(f["name"] for f in item["files"])])), None)
        cities = [] if item["gu"] else cities_in(detail.get("text") or "")
        if cities:
            item["gu"] = cities[0]
            if len(cities) > 1:
                item["gus"] = cities
    return item


def _apply_sites(item: dict, sites: list[dict]) -> None:
    """단지별 공급정보를 공고에 옮긴다: 주소·지역·호수·주택형·입주 예정·평면도 그림."""
    many = len(sites) > 1
    item["address"] = sites[0]["address"]
    gus = list(dict.fromkeys(filter(None, (sigungu(s["address"]) for s in sites))))
    item["gu"] = gus[0] if gus else item["gu"]
    if len(gus) > 1:
        item["gus"] = gus
    if many:
        item["sites"] = [{k: v for k, v in {"name": s["name"], "address": s["address"], "gu": sigungu(s["address"]),
                                            "units": s["units"]}.items() if v} for s in sites]
    item["units"] = sum(s["units"] or 0 for s in sites) or None
    if item["units"] and "예비" in item["name"]:
        item["unitsBasis"] = "모집"
    moves = [s["moveIn"] for s in sites if s["moveIn"] and s["moveIn"] >= (item["dates"].get("notice") or "")[:7]]
    item["moveIn"] = min(moves, default=None)
    images = []
    for s in sites:
        names = {}
        for h in s["houses"]:
            name = f"{h['code']}({h['who']})" if h["who"] else h["code"]
            names.setdefault(h["code"], []).append(name)
            model = {"type": name, "site": s["name"] if many else None, "excl": h["excl"], "units": h["units"],
                     "deposit": round(h["deposit"] / 10000) if h["deposit"] else None, "monthly": h["monthly"]}
            item["models"].append({k: v for k, v in model.items() if v is not None})
            item["targets"] += [t for t in targets_of(h["who"]) if t not in item["targets"]]
        drawings = match_pictures(s["pictures"], list(names))
        for p, codes in drawings:
            images.append({"label": p["label"], "name": p["label"], "url": p["url"], "types": [n for c in codes for n in names[c]],
                           **({"site": s["name"]} if many else {})})
        if not many:
            images += [{"label": p["label"], "name": p["label"], "url": p["url"]} for p in s["pictures"]
                       if re.search(r"조감도|배치도|투시도|위치도|입면도|동호", p["label"])]
    if images:
        item["images"] = images
    heats = {s["heating"] for s in sites if s["heating"]}
    if len(heats) == 1:
        item["tags"].append(heats.pop())
    areas = sorted(x for s in sites for x in map(float, re.findall(r"\d+(?:\.\d+)?", s["area"] or "")) if x)
    if areas:
        lo, hi = f"{areas[0]:g}", f"{areas[-1]:g}"
        item["area"] = f"{lo}㎡" if lo == hi else f"{lo}~{hi}㎡"


def collect(session) -> tuple[list[dict], list[str]]:
    since = (kst_today() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    out, failed = [], []
    for board in BOARDS:
        try:
            rows = []
            for page in range(1, MAX_PAGES + 1):
                resp = get(session, f"{BASE}{board['path']}/selectPbancRentHouseList.do", params={"pageIndex": page})
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                page_rows = parse_list(resp.text)
                if not page_rows:
                    if page == 1:
                        raise RuntimeError("목록 표를 찾지 못함 (사이트 구조 변경 또는 차단)")
                    break
                new = [r for r in page_rows if r["no"] not in {x["no"] for x in rows}]
                rows.extend(new)
                if not new or all((r["notice"] or "9999") < since for r in page_rows):
                    break
                time.sleep(0.5)
        except Exception as e:
            log.error("GH %s 실패: %s", board["name"], e)
            failed.append(board["key"])
            continue
        recent = [r for r in rows if (r["notice"] or "9999") >= since]
        picked = [r for r in recent if is_recruitment_title(r["title"]) and not EXCLUDE.search(r["title"])]
        log.info("GH %s: 최근 %d건 중 모집공고 %d건", board["name"], len(recent), len(picked))
        for row in picked:
            detail = None
            try:
                resp = get(session, f"{BASE}{board['path']}/selectPbancDetailView.do", params={"pbancNo": row["no"]})
                if resp.status_code == 200:
                    detail = parse_detail(resp.text)
            except Exception as e:
                log.warning("GH 상세 실패(%s): %s", row["no"], e)
            out.append(to_notice(row, board, detail))
            time.sleep(0.4)
    if len(failed) == len(BOARDS):
        raise SourceError("GH 게시판을 하나도 읽지 못했습니다")
    return drop_reposts(out), failed
