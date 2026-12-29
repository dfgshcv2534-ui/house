"""SH 공고의 단지별 정보: 공고문 공급표(shpdf) + SH주택정보(www.i-sh.co.kr/houseinfo).

SH주택정보는 진행 중인 공고마다 어떤 단지를 모집하는지(단지 코드)와, 단지별 주소·좌표·공급유형별 평면도를 보여 준다.
공고문 표의 단지와 SH주택정보의 단지는 주소로 먼저, 안 되면 이름으로 짝짓는다. 둘 다 안 맞으면 평면도를 붙이지 않는다.
한 번 받은 단지 정보는 docs/data/sh_houses.json 에 남겨 매번 다시 묻지 않는다.
"""
from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, unquote

from .common import SEOUL_GU, address_key, addresses_in, kst_today, log, road_address, seoul_gu, targets_of

BASE = "https://www.i-sh.co.kr/houseinfo"
KEEP_DAYS = 30      # 이만큼 지나면 단지 정보를 다시 확인한다
KEEP_NONE_DAYS = 7  # 아직 등록되지 않은 단지는 더 자주 다시 본다
RUN_SECONDS = 6 * 60
PAUSE = 0.35
MAX_SHOTS = 12      # 여러 단지를 한 줄로 모집하는 공고에서 주택형 하나에 붙이는 평면도 수
YOUTH_FROM = 74001  # 청년안심주택(옛 역세권청년주택)은 이 번호부터 차례로 등록돼 있다


# ---- 이름·주소로 같은 단지 찾기 ---------------------------------------------

def name_key(name: str | None) -> str:
    """'초행지붕-미아-2(미아동 791-1614)' → '초행지붕미아2', '천왕 이펜하우스 7단지' → '천왕이펜하우스7'."""
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", name or "")
    text = re.sub(r"_?\s*서울리츠(?:\s*\d+호)?|아파트|주상복합|오피스텔|행복주택|장기전세(?:주택)?|국민임대(?:주택)?|단지|\W|_", "", text).lower()
    return text.replace("이편한세상", "e편한세상").replace("에스케이뷰", "sk뷰").replace("view", "뷰").replace("레미안", "래미안")


def members(name: str) -> list[str]:
    """'강일2지구 - 고덕리엔파크1~3단지' → 고덕리엔파크1단지·2단지·3단지. 한 단지면 그대로 하나."""
    text = re.sub(r"\([^)]*\)", " ", re.sub(r"^\s*\S*지구(?:\s*\d*단지)?\s*[-–]\s*", "", name))
    out, last = [], ""
    for part in re.split(r",(?!\s*\d)|\s+[-–]\s+", text):
        m = re.match(r"\s*(.*?)\s*(\d+(?:-\d+)?(?:\s*[~,]\s*\d+(?:-\d+)?)*)\s*단지\s*$", part)
        if not m:
            if part.strip():
                out.append(part.strip())
            continue
        last = m.group(1) or last
        for piece in m.group(2).split(","):
            ends = [x.strip() for x in piece.split("~")]
            if len(ends) == 2 and all(x.isdigit() for x in ends) and 0 < int(ends[1]) - int(ends[0]) < 20:
                out += [f"{last}{n}단지" for n in range(int(ends[0]), int(ends[1]) + 1)]
            else:
                out += [f"{last}{x}단지" for x in ends]
    return out or [name]


def same_name(a: str, b: str) -> bool:
    """한쪽 이름이 다른 쪽에 들어 있고 단지 번호가 같으면 같은 단지로 본다."""
    x, y = sorted((name_key(a), name_key(b)), key=len)
    return bool(x) and (x == y or len(x) >= 4 and x in y and re.findall(r"\d+", x) == re.findall(r"\d+", y))


# ---- 공고문 공급표 → 단지·주택형 --------------------------------------------

def _near(name: str, places: list[tuple[str, dict]]) -> list[dict]:
    """공급표의 단지 이름에 해당하는, 공고문 뒤 주소 목록의 줄들. 묶음 이름이면 단지마다 하나씩."""
    out = []
    for one in members(name):
        key, words = name_key(one), one.split()
        hit = [p for k, p in places if k == key]
        if not hit and words:
            last = name_key(words[-1])  # '은평뉴타운 상림마을' → 상림마을6-1단지, 상림마을7-1단지 …
            hit = [p for k, p in places if len(last) >= 3 and re.fullmatch(re.escape(last) + r"\d+", k)]
            # '왕십리 모노퍼스 주상복합' → 왕십리 주상복합
            hit = hit or [p for _, p in places if len(p["name"].split()) > 1 and set(p["name"].split()) <= set(words)]
        out += [p for p in hit if p not in out]
    return out


def _gu_of(name: str) -> tuple[str, str | None, str | None]:
    """단지 이름 뒤에 적힌 주소를 떼어 낸다: '올림픽파크 서한포레스트 (강동구 둔촌동)' → ('올림픽파크 서한포레스트', '강동구', '서울특별시 강동구 둔촌동').

    '강변스카이타워 광진구 구의동 587-6' 처럼 괄호 없이 줄만 바꿔 적기도 한다.
    """
    m = re.search(r"\s*\(\s*([가-힣]+구)\s+([가-힣]+\d*가?동[^)]*|[가-힣]+(?:로)?\s?\d가[^)]*)\)\s*$", name) or re.search(r"\s+([가-힣]+구)\s+([가-힣]+\d*(?:동|\s?\d?가)\s*\d[\d-]*)\s*$", name)
    if not m or m.group(1) not in SEOUL_GU or not name[:m.start()].strip():
        return name, None, None
    return name[:m.start()].strip(), m.group(1), road_address(f"{m.group(1)} {m.group(2)}")


def _sizes(supply: dict) -> dict[tuple[str, str], float | None]:
    """공급 현황 표의 전용면적: {(단지 이름 또는 주소, 유형): 면적}. 한 이름에 크기가 다른 집이 있으면('30.19'·'30.4' → '30') None."""
    out: dict[tuple[str, str], float | None] = {}
    for one in supply.get("sizes") or []:
        name, _, address = _gu_of(one["site"])
        for key in filter(None, (name_key(name), address)):
            had = out.get((key, one["type"]), one["excl"])
            out[key, one["type"]] = had if had is not None and abs(had - one["excl"]) < 0.1 else None
    return out


def apply_supply(item: dict, supply: dict) -> None:
    """공고문 공급표로 단지(sites)와 주택형(models)을 채운다."""
    places, sizes = [(name_key(p["name"]), p) for p in supply.get("places") or []], _sizes(supply)
    sites: dict[str, dict] = {}
    models = []
    for row in supply["rows"]:
        raw = row["site"]
        if raw not in sites:
            bare, gu, rough = _gu_of(raw)
            near = _near(raw, places)
            address = road_address(row.get("place")) or (near[0]["address"] if near else rough)
            shown = next((p["name"] for p in near if re.sub(r"\W", "", p["name"]) == re.sub(r"\W", "", raw)), bare)  # 줄바꿈으로 벌어진 이름 바로잡기
            if gu:
                shown = re.sub(r"\s*\([^)]*\)\s*$", "", shown)
            shown = re.sub(r"_\s*서울리츠\s*\d+호$|^\[신규\]\s*", "", re.sub(r"\s+", " ", shown)).replace("_", " ").strip()
            sites[raw] = {"name": shown, "gu": row.get("gu") or gu, "address": address, "units": 0,
                          "_near": [(p["name"], p["address"]) for p in near]}
        site = sites[raw]
        site["units"] += row.get("units") or 0
        told = sizes.get((site["address"], row["type"])) or sizes.get((name_key(site["name"]), row["type"]))
        if told and (not row.get("excl") or int(told) == int(re.match(r"\d+", row["type"]).group(0))):  # 임대 조건 표에는 '25형 23.35㎡' 같은 오타나 반올림한 값이 있다
            row = {**row, "excl": told}
        models.append({k: v for k, v in {"type": row["type"], "site": site["name"], "target": row.get("target"), "units": row.get("units"),
                                         "reserve": row.get("reserve"), "excl": row.get("excl"), "deposit": row.get("deposit"),
                                         "monthly": row.get("monthly")}.items() if v not in (None, "")})
    item["models"] = models
    item["sites"] = [{k: v for k, v in s.items() if v} for s in sites.values()]
    gus = list(dict.fromkeys(s["gu"] for s in item["sites"] if s.get("gu")))
    if gus:
        item["gu"] = gus[0]
        item.pop("gus", None)
        if len(gus) > 1:
            item["gus"] = gus
    item["address"] = item["sites"][0].get("address") if len(item["sites"]) == 1 else None
    total = sum(m.get("units") or 0 for m in models)
    if total:
        item["units"], item["unitsBasis"] = total, "모집"
    cheap = min((m for m in models if m.get("deposit")), key=lambda m: (m["deposit"], m.get("monthly") or 0), default=None)
    if cheap:
        item["rent"] = {k: cheap[k] for k in ("deposit", "monthly") if cheap.get(k)}
    sizes = sorted(int(re.match(r"\d+", m["type"]).group(0)) for m in models)
    item["area"] = f"{sizes[0]}~{sizes[-1]}㎡" if sizes[0] != sizes[-1] else f"{sizes[0]}㎡"
    found = targets_of(" ".join(m.get("target") or "" for m in models))
    item["targets"] = list(dict.fromkeys([*(item.get("targets") or []), *found]))


# ---- SH주택정보 -------------------------------------------------------------

class Houses:
    """단지 정보 저장소.

    notices: {공고번호: [단지 코드]} · houses: {코드: {name, address, lat, lng, built, types, pics, checked}} · found: {주소: {codes, checked}}
    """

    def __init__(self, session, path: Path):
        self.session, self.path = session, path
        self.until = time.monotonic() + RUN_SECONDS
        self.calls = self.failed = 0
        self.cut = False         # 시간이 다 됐거나 사이트가 응답하지 않아 도중에 멈췄는지
        self.used: set[str] = set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.notices: dict[str, list[str]] = data.get("notices") or {}
        self.houses: dict[str, dict] = data.get("houses") or {}
        self.found: dict[str, dict] = data.get("found") or {}

    def _call(self, path: str, **data):
        """조회 결과(result). 실패하거나 시간이 다 되면 None (빈 결과와 구분한다)."""
        if time.monotonic() > self.until or self.failed >= 5:
            self.cut = True
            return None
        for attempt in range(3):
            time.sleep(PAUSE if not attempt else 3)
            try:
                self.calls += 1
                resp = self.session.post(BASE + path, data=data, timeout=30, headers={"AJAX": "true", "X-Requested-With": "XMLHttpRequest"})
                if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
                    self.failed = 0
                    return resp.json()
            except Exception as e:
                log.info("SH주택정보 응답 없음(%s): %s", path, str(e)[:100])
        self.failed += 1
        self.cut = True
        return None

    def refresh_notices(self) -> None:
        """진행 중인 공고 → 단지 코드. 목록에서 내려간 공고는 저장해 둔 것을 그대로 쓴다."""
        got = self._call("/map/selectNoticeInProgressList.do")
        for row in (got or {}).get("result") or []:
            codes = [c for c in str(row.get("biznsCd") or "").split(",") if c.strip().isdigit()]
            if row.get("seq") and codes:
                self.notices[str(row["seq"])] = list(dict.fromkeys(codes))

    @staticmethod
    def _fresh(one: dict | None, known: bool) -> bool:
        return bool(one) and one["checked"] >= (kst_today() - timedelta(days=KEEP_DAYS if known else KEEP_NONE_DAYS)).isoformat()

    def _store(self, code: str, row: dict | None) -> None:
        pics = (self.houses.get(code) or {}).get("pics") if self._fresh(self.houses.get(code), True) else None
        self.houses[code] = {**(self._tidy(row) if row else {}), **({"pics": pics} if pics else {}), "checked": kst_today().isoformat()}

    def load(self, codes: list[str]) -> list[dict]:
        """단지 코드들의 정보. 모르는 단지만 새로 묻는다."""
        want = [c for c in codes if not self._fresh(self.houses.get(c), "types" in self.houses.get(c, {}))]
        for i in range(0, len(want), 5):  # 한 쪽에 5곳씩 오는데 쪽을 넘기면 순서가 바뀌어 빠지는 단지가 생긴다 → 5곳씩 묻는다
            part = want[i:i + 5]
            resp = self._call("/map/selectHouseRentWithFilter.do", pageNum=1, biznsCds=",".join(part), sortGubun="hoCntSort")
            if resp is None:
                break
            got = {str(r["biznsCd"]): r for r in resp.get("result") or [] if r.get("biznsCd")}
            for code in part:
                if code not in got:  # 새로 등록된 단지는 목록에 빈칸으로 나온다 → 상세에서 주소·좌표를 읽는다
                    one = self._call("/map/selectHouseBscDetail.do", biznsCd=code, ctgrCd="10")
                    if one is None:
                        break
                    got[code] = one.get("result") or {}
                self._store(code, got[code])
        return self._known(codes)

    def _known(self, codes: list[str]) -> list[dict]:
        self.used.update(codes)
        return [dict(self.houses[c], code=c) for c in codes if "types" in self.houses.get(c, {})]

    def find(self, address: str | None) -> list[dict]:
        """공고의 단지 목록에 없는 단지를 도로명 주소로 SH주택정보 전체에서 찾는다."""
        key, m = address_key(address), re.search(r"(\S+(?:로|길))\s?(\d[\d-]*)$", address or "")
        if not key or not m:
            return []
        one = self.found.get(key)
        if not self._fresh(one, bool(one and one["codes"])):
            resp = self._call("/map/selectHouseRentWithFilter.do", pageNum=1, searchAddr=f"{m.group(1)} {m.group(2)}", sortGubun="hoCntSort")
            if resp is None:
                return []
            codes = []
            for row in resp.get("result") or []:
                if row.get("biznsCd") and address_key((self._tidy(row)).get("address")) == key:
                    codes.append(str(row["biznsCd"]))
                    self._store(codes[-1], row)
            one = self.found[key] = {"codes": codes, "checked": kst_today().isoformat()}
        return self._known(one["codes"])

    def youth(self) -> list[dict]:
        """등록된 청년안심주택 전부. 이 공고에는 단지 코드가 딸려 있지 않고 주소도 지번으로만 적혀 있어서, 번호를 차례로 훑어 이름으로 찾는다."""
        one = self.found.get("청년안심주택")
        if not self._fresh(one, False):
            codes, at, empty = [], YOUTH_FROM, 0
            while empty < 3:
                resp = self._call("/map/selectHouseRentWithFilter.do", pageNum=1, biznsCds=",".join(map(str, range(at, at + 5))), sortGubun="hoCntSort")
                if resp is None:
                    return self._known(one["codes"]) if one else []
                rows = [r for r in resp.get("result") or [] if r.get("biznsCd")]
                for row in rows:
                    codes.append(str(row["biznsCd"]))
                    self._store(codes[-1], row)
                at, empty = at + 5, 0 if rows else empty + 1
            one = self.found["청년안심주택"] = {"codes": codes, "checked": kst_today().isoformat()}
        return self._known(one["codes"])

    @staticmethod
    def _tidy(row: dict) -> dict:
        found = addresses_in(row.get("addr"))
        types = [t.strip().upper() for t in re.split(r"[|,]", row.get("hsTyLst") or "") if re.match(r"\s*\d{2}", t)]
        built = re.match(r"((?:19|20)\d\d)\D?(\d\d)", row.get("cocwDt") or "")
        name, other = (re.sub(r"\s+", " ", row.get(k) or "").strip() for k in ("biznsViewNm", "bizns1Nm"))
        one = {"name": name or other, "aka": other if name and name_key(other) != name_key(name) else None,  # '서해그랑블' 의 다른 이름은 '구산주택(은평구 구산동 198-3)'
               "address": found[0][2] if found else None, "types": types, "built": f"{built.group(1)}-{built.group(2)}" if built else None}
        try:
            lat, lng = float(row["posX"]), float(row["posY"])
            if 37 < lat < 38.3 and 126.3 < lng < 127.9:
                one.update(lat=round(lat, 6), lng=round(lng, 6))
        except (KeyError, TypeError, ValueError):
            pass
        return {k: v for k, v in one.items() if v}

    def pictures(self, code: str, kind: str) -> list[list[str]]:
        """[[이름('23A'), 그림 주소]]. 단지·공급유형별 세대 도면."""
        pics = self.houses[code].setdefault("pics", {})
        if kind not in pics:
            got = self._call("/map/selectSplyTyImgInfo.do", biznsCd=code, splyTy=kind)
            if got is None:
                return []
            pics[kind] = [[re.sub(r"\s+", " ", r.get("imgNm") or "").strip(), BASE + quote(f"{r['imgPath']}{r['imgNewFileNm']}")]
                          for r in got.get("result") or [] if r.get("imgPath") and r.get("imgNewFileNm")]
        return pics[kind]

    def save(self, live: set[str]) -> None:
        """이번에 쓰인 공고와 그 단지만 남긴다 (도중에 멈췄으면 아무것도 지우지 않는다)."""
        if not self.cut:
            self.notices = {k: v for k, v in self.notices.items() if k in live}
            self.houses = {k: v for k, v in self.houses.items() if k in self.used}
            self.found = {k: v for k, v in self.found.items() if self._fresh(v, True)}
        self.path.write_text(json.dumps({"notices": self.notices, "found": self.found, "houses": self.houses}, ensure_ascii=False, indent=0), encoding="utf-8")


def match_houses(site: dict, houses: list[dict], store: Houses) -> list[dict]:
    """공고문의 단지 하나에 해당하는 SH주택정보 단지들 (장기전세는 '○○지구 - A, B, C' 처럼 여러 단지를 한 줄로 모집한다)."""
    wanted = site.get("_near") or [(m, site.get("address")) for m in members(site["name"])]
    out = []
    for name, address in wanted:
        key, gu = address_key(address), seoul_gu(address) or site.get("gu")
        found = ([h for h in houses if key and address_key(h.get("address")) == key]
                 or [h for h in houses if (same_name(name, h.get("name")) or same_name(name, h.get("aka"))) and gu in (None, seoul_gu(h.get("address")) or gu)]  # 도곡 더써밋타워(강남구) ≠ 더써밋 타워(동작구)
                 or store.find(address))
        out += [h for h in found if h not in out]
    return out


_NOT_PLAN = re.compile(r"조감도|투시도|전경|위치도|안내도")
_TYPED = re.compile(r"(?<![\d.])(\d{2,3})(?:\.\d+)?\s*(?:㎡|m²)?\s*([A-Za-z]{1,2}\d{0,2}(?:-(?:\d{1,2}|[Ss])(?!\d))?(?:,[A-Z])?)(?![A-Za-z\d])")
_FORM = re.compile(r"비확장형|노출발코니형|확장형|기본형|측벽세대")


def picture_label(name: str, url: str, number: str) -> str | None:
    """SH주택정보 그림의 이름표: '도면(59A)' → '59A', '84C확장형' → '84C 확장형', '11평도면' → '11평형', 알 수 없으면 ''.

    세대 도면이 아니거나(조감도), 이 숫자의 주택형이 아닌 그림이면(59 칸에 올라온 '84B1') None.
    """
    file = re.sub(r"\.\w{3,4}$", "", re.sub(r"^\d+_\d+_", "", unquote(url).rsplit("/", 1)[-1]))
    if _NOT_PLAN.search(f"{name} {file}"):
        return None
    typed = [(n, letters) for text in (name, file) for n, letters in _TYPED.findall(text)]
    mine = next((n + letters.upper() for n, letters in typed if n == number), "")
    if typed and not mine and number not in re.findall(r"\d+", name):
        return None
    if not mine and (old := re.search(r"(?<!\d)(\d{1,2})\s*평", name)):
        mine = f"{old.group(1)}평형"
    form = _FORM.search(name) or _FORM.search(file)
    return f"{mine} {form.group(0)}".strip() if form else mine


def is_weak(model: dict) -> bool:
    """주거약자용(욕실·문턱 등이 다른 집)인지."""
    return "주거약자" in (model.get("target") or "") or model["type"].endswith("S")


def supply_types(model: dict, types: list[str]) -> list[str]:
    """이 주택형에 해당하는 SH주택정보 공급유형: 같은 이름 먼저, 없으면 같은 숫자('114' ↔ '114A'). 주거약자용(S)은 섞지 않는다."""
    number, weak = re.match(r"\d+", model["type"]).group(0), is_weak(model)
    if not weak and model["type"] in types:
        return [model["type"]]
    same = [t for t in types if re.match(r"\d+", t).group(0) == number and t.endswith("S") == weak]
    return [t for t in same if re.fullmatch(r"\d+\.\d+", t) and float(t) == model.get("excl")] or same


def exact_shots(model: dict, shots: list[tuple]) -> list[tuple]:
    """[(단지, 이름표, 주소)] 가운데 이 주택형의 것: 그림 이름에 전용면적이 적혀 있으면('16.27타입.JPG') 면적이 같은 것만, 14B 에 14A 그림은 빼고."""
    letter = re.fullmatch(r"\d{2,3}([A-L])\d*", model["type"])
    if letter:
        shots = [s for s in shots if not (seen := re.match(r"\d{2,3}([A-Z])", s[1])) or seen.group(1) == letter.group(1)]
    return [s for s in shots if str(model.get("excl")) in re.findall(r"\d+\.\d+", re.sub(r"^\d+_\d+_", "", unquote(s[2]).rsplit("/", 1)[-1]))] or shots


def attach(notices: list[dict], session, data_dir: Path) -> list[dict]:
    """SH 공고에 단지 위치와 타입별 평면도를 붙인다. 평면도를 못 찾은 [{item, site, names, types}] 를 돌려준다(전자팸플릿에서 이어서 찾는다)."""
    items = {i["id"].split(":")[-1]: i for i in notices if i["source"] == "SH" and i["id"].startswith("sh:")}
    if not items:
        return []
    store = Houses(session, data_dir / "sh_houses.json")
    store.refresh_notices()
    missing, pairs = [], 0
    for seq, item in items.items():
        houses = store.load(store.notices.get(seq) or [])
        if houses and not item.get("sites") and not item.get("models"):  # 표를 못 읽은 공고라도 어느 단지인지는 보여 준다
            item["sites"] = [{k: v for k, v in {"name": h.get("name") or h.get("address"), "address": h.get("address"),
                                                "gu": (h.get("address") or " ").split(" ")[1] or None}.items() if v} for h in houses]
            gus = list(dict.fromkeys(s["gu"] for s in item["sites"] if s.get("gu")))
            if gus:
                item["gu"] = gus[0]
                item.update({"gus": gus} if len(gus) > 1 else {})
        if item.get("kind") == "청년안심주택" and item.get("sites"):
            houses = houses + [h for h in store.youth() if h not in houses]
        for site in item.get("sites") or []:
            mine = match_houses(site, houses, store)
            first = next((h for h in mine if h.get("lat")), None)
            if first:
                site["geo"] = [first["lat"], first["lng"]]
                if not site.get("address") and first.get("address"):
                    site["address"] = first["address"]
            if len(mine) == 1 and mine[0].get("built"):
                site["built"] = mine[0]["built"]
            lacking = set()
            for model in [m for m in item.get("models") or [] if m.get("site") == site["name"]]:
                number = re.match(r"\d+", model["type"]).group(0)
                shots = [(h, label, url) for h in mine for t in supply_types(model, h["types"]) for name, url in store.pictures(h["code"], t)
                         if (label := picture_label(name, url, number)) is not None]
                shots = exact_shots(model, shots)[:MAX_SHOTS]
                if not shots:
                    lacking.add(model["type"])
                    continue
                pairs += 1
                have = {p["url"]: p for p in item.setdefault("plans", []) if p.get("site") == site["name"]}
                for house, label, url in shots:
                    if url in have:
                        if model["type"] not in have[url]["types"]:
                            have[url]["types"].append(model["type"])
                        continue
                    label = label if len(mine) == 1 else f"{house.get('name', '')} {label}".strip()
                    have[url] = {"url": url, "types": [model["type"]], "site": site["name"], "src": "SH주택정보", **({"label": label} if label else {})}
                    item["plans"].append(have[url])
            if lacking:
                names = [n for n, _ in site.get("_near") or []] or members(site["name"])
                missing.append({"item": item, "site": site["name"], "names": names, "types": sorted(lacking)})
            site.pop("_near", None)
    store.save(set(items))
    log.info("SH주택정보: 단지 %d곳 저장, 평면도 붙인 주택형 %d개, 못 찾은 단지 %d곳 (조회 %d번)", len(store.houses), pairs, len(missing), store.calls)
    return missing
