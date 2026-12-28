"""민간 분양 홈페이지의 타입별 평면도 이미지 찾기 (청약홈 공고).

분양 홈페이지는 화면을 스크립트로 그리기 때문에 실제 브라우저(Playwright)로 연다.
1. 첫 화면에서 '평면안내·타입안내' 같은 메뉴를 찾아 들어간다 (스크립트로만 움직이는 메뉴는 눌러 본다).
2. 끝까지 스크롤해서 늦게 뜨는 그림까지 모으고, '84A' 같은 타입 탭을 하나씩 눌러 그때 보이는 그림을 그 타입으로 적는다.
3. 그래도 타입을 모르는 그림은 그림 속 글자(면적·타입)를 읽는다. 끝내 확인이 안 되면 평면도로 보이는 것만 '타입 미확인'으로 남긴다.
4. 파일 이름이나 설명이 이 공고에 없는 타입을 가리키는 그림, 사진·배너·배치도는 뺀다.
5. 찾은 그림은 줄인 사본을 docs/plans/home-*.webp 로 둔다 (원본은 한 장에 몇 MB 이고, 외부 링크를 막거나 http 로만 여는 곳이 많다).
같은 홈페이지는 일주일에 한 번만 다시 연다 (docs/plans/homepages.json). 서로 다른 홈페이지라 몇 곳씩 나란히 연다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote, urldefrag, urlparse

from . import plans
from .common import kst_today, last_day, log

VERSION = 3
RECHECK_DAYS = 7
MAX_MENU_PAGES = 5
MAX_PLANS = 40            # 홈페이지 하나에서 남길 그림 수
MAX_PER_TYPE = 5          # 그중 한 타입에 남길 그림 수
MAX_READ = 16             # 홈페이지 하나에서 글자를 읽어 볼 그림 수
SITE_SECONDS = 150        # 홈페이지 하나를 돌아다니는 최대 시간
READ_SECONDS = 120        # 그다음 그림을 받아 확인하는 최대 시간
HARD_SECONDS = 420        # 이만큼 지나도 안 끝나면 강제로 끊는다
RUN_SECONDS = 18 * 60     # 한 번 실행에서 홈페이지 전체에 쓰는 최대 시간
WORKERS = 3               # 나란히 여는 홈페이지 수

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"

MENU_STRONG = re.compile(r"평면|주택형|타입\s*(?:안내|별|소개)|유닛|unit\s*(?:plan|type|info)|floor\s*plan", re.I)
MENU_WEAK = re.compile(r"세대\s*(?:안내|정보|소개)|타입|\bunit\b|\btype\b|상품\s*안내", re.I)
MENU_PATH = re.compile(r"평면|unit|floor|plane|house_?type|type(?!kit|script)|(?<![a-z])plan(?!ning|et|t)", re.I)
MENU_SKIP = re.compile(r"배치|site_?plan|master_?plan|조경|커뮤니티|인테리어|interior|옵션|option|분양가|공고|일정|서류|오시는|location|갤러리|gallery|\.(?:pdf|hwpx?|zip)(?:\?|$)", re.I)

PLAN_NAME = re.compile(r"평면|floor|(?<![a-z])plan(?!et|t)|unit|type|타입", re.I)
PLAN_SURE = re.compile(r"평면|floor_?plan|unit_?plan|(?<![a-z])plan(?!et|t|ning)", re.I)
IMG_SKIP = re.compile(
    r"site[_\-]?plan|master[_\-]?plan|com[_\-]plan|배치도|조감|투시|커뮤니티|logo|icon|ico_|btn|button|bullet|arrow|banner|popup|location|community|"
    r"poster|(?<![a-z])vr[_\-]?\d|maxresdefault|hqdefault|"
    r"premium|map|sns|kakao|qr|key_?(?:plan|map|g)?_?\d|keyg|_key|thumb_?nav|(?<![a-z])bg|_bg|_tit|title|_txt|_more|slide_?btn", re.I)
SOLID = re.compile(r"(?<![a-z])iso(?![a-z])|(?<![0-9a-z])3d(?![a-z0-9])|입체|아이소|isometric|투시", re.I)
EXTRA = re.compile(r"option|옵션|kitchen|주방|storage|수납|interior|마감|거실|furniture|가구|magam|마감임박|soldout", re.I)

COLLECT = r"""
() => {
  const abs = (u) => { try { return new URL(u, document.baseURI).href; } catch { return ""; } };
  const tidy = (s) => (s || "").replace(/\s+/g, " ").trim();
  const out = new Map();
  const around = (el) => {  // 그림 가까이의 짧은 글과, 감싼 요소들의 id·class
    let words = ""; const marks = [];
    for (let e = el, i = 0; e && i < 6; e = e.parentElement, i++) {
      marks.push(e.id || "", typeof e.className === "string" ? e.className : "");
      if (!words) { const t = tidy(e.innerText); if (t && t.length <= 120) words = t; }
    }
    return [words, tidy(marks.join(" ")).slice(0, 200)];
  };
  const add = (u, el, w, h, alt) => {
    u = abs(u);
    if (!/^https?:/.test(u)) return;
    const r = el.getBoundingClientRect();
    const vis = r.width > 120 && r.height > 120 && getComputedStyle(el).visibility !== "hidden" && el.getClientRects().length > 0;
    const old = out.get(u);
    if (old) { old.vis = old.vis || vis; old.w = Math.max(old.w, w); old.h = Math.max(old.h, h); old.alt = old.alt || tidy(alt).slice(0, 120); return; }
    const [near, marks] = around(el);
    out.set(u, { url: u, alt: tidy(alt).slice(0, 120), w, h, vis, near, marks });
  };
  for (const e of document.querySelectorAll("img")) {
    const alt = e.alt || e.title;
    add(e.currentSrc || e.src, e, e.naturalWidth || 0, e.naturalHeight || 0, alt);
    for (const k of ["data-src", "data-original", "data-lazy", "data-lazy-src", "data-pc", "data-image"]) if (e.getAttribute(k)) add(e.getAttribute(k), e, 0, 0, alt);
  }
  for (const e of document.querySelectorAll("a[href]")) if (/\.(jpe?g|png|webp)(\?|$)/i.test(e.href)) add(e.href, e, 0, 0, e.title || e.innerText);
  for (const e of document.querySelectorAll("div, section, li, a, figure, span, p")) {
    const m = /url\(["']?(.+?)["']?\)/.exec(getComputedStyle(e).backgroundImage || "");
    if (m) { const r = e.getBoundingClientRect(); add(m[1], e, Math.round(r.width), Math.round(r.height), e.title || e.getAttribute("aria-label")); }
  }
  return [...out.values()];
}
"""

LINKS = r"""
() => [...document.querySelectorAll("a, area, button, [onclick]")].map((e, i) => {
  e.setAttribute("data-hp", i);
  const img = e.querySelector && e.querySelector("img[alt]");
  return { i, text: ((e.innerText || e.textContent || e.title || (img && img.alt) || "").replace(/\s+/g, " ").trim()).slice(0, 40),
           href: e.href && typeof e.href === "string" ? e.href : "", raw: e.getAttribute("href") || "" };
})
"""

# 주택형 이름만 적힌 탭·버튼 (글자가 짧은 가장 안쪽 요소)
TABS = r"""
() => [...document.querySelectorAll("a, button, li, span, label, p, div, dt, td, option, [onclick]")].map((e, i) => {
  if (e.querySelector("a, button, li, p, div")) return null;
  const img = e.querySelector("img[alt]");
  const text = ((e.innerText || e.textContent || (img && img.alt) || "").replace(/\s+/g, " ").trim());
  if (!text || text.length > 24 || !/\d{2}/.test(text)) return null;
  e.setAttribute("data-hptab", i);
  return { i, text, option: e.tagName === "OPTION" };
}).filter(Boolean)
"""

CLICK_TAB = r"""
(i) => {
  const e = document.querySelector(`[data-hptab="${i}"]`);
  if (!e) return false;
  if (e.tagName === "OPTION") { e.selected = true; e.parentElement.dispatchEvent(new Event("change", { bubbles: true })); return true; }
  (e.closest("a, button, li, [onclick], label") || e).click();
  return true;
}
"""

SCROLL = r"""
async () => {
  const step = Math.max(500, innerHeight * 0.8);
  for (let y = 0, n = 0; y < document.body.scrollHeight && n < 24; y += step, n++) { scrollTo(0, y); await new Promise((r) => setTimeout(r, 120)); }
  scrollTo(0, 0);
}
"""


def _path(url: str) -> str:
    """주소에서 도메인을 뺀 뒷부분. 도메인 글자('…3d…')에 속지 않으려고 항상 이것만 본다."""
    return unquote(urlparse(url).path)


def _file(url: str) -> str:
    return _path(url).rstrip("/").rsplit("/", 1)[-1]


# 파일 이름·설명에 적힌 주택형: 'unit_plan_105oa', '84a', '52㎡ A TYPE'. 앞뒤가 끊긴 것만 본다 ('img_unit012' 의 012 는 순번이다)
_NAMED = re.compile(r"(?:^|[\s_\-(/]|type|unit|plan|타입|평면)(\d{2,3})\s?(㎡|m²|m2|형|타입|type)?(?:([a-z]{1,3}\d?)|[\s_\-]+([a-h]\d?))?(?=$|[\s_\-.)/,]|type|타입|형)", re.I)


def names_other(img: dict, types: list[str]) -> bool:
    """이 그림의 이름이 이 공고에 없는 주택형을 가리키는지. 홈페이지에는 단지의 모든 타입이 있고, 공고에는 그중 일부만 나오는 일이 많다."""
    have = [k for k in map(plans.split_type, types) if k]
    for text in (img.get("alt") or "", re.sub(r"\.\w{3,4}$", "", _file(img["url"]))):
        if plans.types_in(text, types):
            return False
        named = {(m.group(1).lstrip("0"), (m.group(3) or m.group(4) or "").upper()) for m in _NAMED.finditer(text)
                 if 20 <= int(m.group(1)) <= 300 and (m.group(2) or m.group(3) or m.group(4))}
        named = {(n, x) for n, x in named if x not in ("PC", "MO", "M", "ON", "OFF", "BIG", "IMG", "X", "X2")}
        if named:  # '59㎡' 로만 적혔으면 59A 일 수도 있다. 공고가 '72' 로만 부르면 72a 도, '84A' 면 84a1(첫째 그림)도 그 타입이다
            return not any(n == number and (not x or not suffix or x.rstrip("0123456789") == suffix) for n, x in named for number, suffix in have)
    return False


def is_solid(img: dict) -> bool:
    return bool(SOLID.search(_file(img["url"])) or SOLID.search(img.get("alt") or "") or re.search(r"/(?:iso|3d)/", _path(img["url"]), re.I)
                and not re.search(r"plan|평면", _file(img["url"]), re.I))


def score(img: dict, types: list[str], *, plan_page: bool) -> int:
    """평면도일 가능성. 4점 이상이면 후보로 둔다."""
    file, path, alt = _file(img["url"]), _path(img["url"]), img.get("alt") or ""
    w, h = img.get("w") or 0, img.get("h") or 0
    if IMG_SKIP.search(file) or IMG_SKIP.search(alt) or (w and h and (w < 260 or h < 200 or w / h > 3.2 or h / w > 6)):
        return 0
    point = 0
    if PLAN_SURE.search(file) or PLAN_SURE.search(alt):
        point += 4
    elif PLAN_NAME.search(path) or PLAN_NAME.search(alt):
        point += 3
    if plans.types_in_url(img["url"], types) or plans.types_in(alt, types):
        point += 3
    elif img.get("tab") or len(plans.types_in(img.get("near"), types)) == 1:
        point += 2
    if plan_page:
        point += 1
    if w >= 500 and h >= 350:
        point += 1
    if EXTRA.search(file) or EXTRA.search(alt):
        point -= 3
    return point


def types_of(img: dict, types: list[str], models: list[dict] = ()) -> list[str]:
    """그림의 주택형: 파일 이름 → 설명(alt) → 눌렀던 탭 → 바로 옆 글(한 타입만 적히거나 전용면적이 맞는 경우) → 읽은 글자."""
    for found in (plans.types_in_url(img["url"], types), plans.types_in(img.get("alt"), types)):
        if found:
            return found[:4]
    if img.get("tab") in types:
        return [img["tab"]]
    near = plans.types_in(img.get("near"), types)
    if len(near) == 1:
        return near
    return plans.types_by_excl(img.get("near") or "", models) or [t for t in img.get("readTypes") or [] if t in types]


def _menu(page, homepage: str) -> tuple[list[str], list[int]]:
    """(열어 볼 주소들, 눌러 볼 메뉴 번호들)."""
    here = urldefrag(page.url)[0]
    scored: dict[str, int] = {}
    clicks: list[tuple[int, int]] = []
    for link in page.evaluate(LINKS):
        text, href, raw = link["text"], link["href"], link["raw"]
        if MENU_SKIP.search(text) or MENU_SKIP.search(_path(href)):
            continue
        point = (4 if MENU_STRONG.search(text) else 1 if MENU_WEAK.search(text) else 0)
        real = href.startswith("http") and not raw.startswith("#") or "#/" in raw or "#!" in raw
        if real:
            tail = _path(href) + "?" + urlparse(href).query + "#" + urlparse(href).fragment
            point += 2 if MENU_PATH.search(tail) else 0
            same_site = urlparse(href).netloc.split(":")[0].removeprefix("www.") == urlparse(here).netloc.split(":")[0].removeprefix("www.")
            if point >= 2 and (same_site or point >= 4) and href.rstrip("/") != here.rstrip("/"):
                scored[href] = max(point, scored.get(href, 0))
        elif point >= 4:
            clicks.append((point, link["i"]))
    urls = [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])][:MAX_MENU_PAGES]
    return urls, [i for _, i in clicks[:2]]


class Crawl:
    """홈페이지 하나를 여는 동안의 상태."""

    def __init__(self, ctx, types: list[str], blocks: list[str] = ()):
        self.ctx, self.types, self.blocks = ctx, types, list(blocks)
        self.page = ctx.new_page()
        self.found: dict[str, dict] = {}
        self.visited: list[str] = []
        self.seen_menu: list[str] = []  # 못 찾았을 때 기록에 남길 메뉴 이름과 타입 탭
        self.seen_tabs: list[str] = []
        self.until = time.monotonic() + SITE_SECONDS

    def late(self) -> bool:
        return time.monotonic() > self.until

    def open(self, url: str) -> bool:
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            if "Timeout" not in str(e):  # 시간 초과면 그려진 데까지라도 본다
                raise
        if url not in self.visited:
            self.visited.append(url)
        self.settle()
        return True

    def settle(self) -> None:
        self.page.wait_for_timeout(1800)
        try:
            self.page.evaluate(SCROLL)
            self.page.wait_for_load_state("networkidle", timeout=4000)
        except Exception:
            pass

    def images(self) -> list[dict]:
        out = []
        for frame in self.page.frames[:6]:
            try:
                out += frame.evaluate(COLLECT)
            except Exception:
                continue
        return out

    def take(self, plan_page: bool, tab: str | None = None, before: set[str] | None = None) -> None:
        for img in self.images():
            if tab and img["vis"] and img["url"] not in (before or set()):
                img["tab"] = tab
            old = self.found.get(img["url"])
            if old:
                if img.get("tab") and not old.get("tab"):
                    old["tab"] = img["tab"]
                old["w"], old["h"] = max(old["w"], img["w"]), max(old["h"], img["h"])
                old["plan_page"] = old["plan_page"] or plan_page
            else:
                self.found[img["url"]] = {**img, "plan_page": plan_page}

    def tabs(self) -> None:
        """타입 탭을 누른다. 여러 블록이 함께 쓰는 홈페이지면 'A31BL' 탭을 먼저 누르고 그 안의 타입 탭을 누른다."""
        for block in self.blocks if len(self.blocks) > 1 else []:
            try:
                hit = next((x for x in self.page.evaluate(TABS) if block in re.sub(r"[\s_\-]", "", x["text"]).upper()), None)
                if not hit or self.late():
                    continue
                self.page.evaluate(CLICK_TAB, hit["i"])
                self.page.wait_for_timeout(1200)
                self.type_tabs(block)
            except Exception as e:
                log.debug("블록 탭 누르기 실패(%s): %s", block, e)
        self.type_tabs()

    def type_tabs(self, block: str | None = None) -> None:
        """'84A' 탭을 하나씩 눌러 그때 새로 보이는 그림을 그 타입으로 적는다."""
        self.seen_tabs += [x["text"] for x in self.page.evaluate(TABS)][:12] if len(self.seen_tabs) < 24 else []
        seen_by_tab: dict[str, set[str]] = {}
        for t in self.types[:14]:
            if self.late():
                break
            try:
                hits = [x for x in self.page.evaluate(TABS) if plans.types_in(x["text"], self.types) == [t]]
                if not hits:
                    continue
                start = self.page.url
                self.page.evaluate(CLICK_TAB, hits[0]["i"])
                self.page.wait_for_timeout(900)
                if self.page.url != start:
                    self.settle()
                self.take(True)
                seen_by_tab[t] = {im["url"] for im in self.images() if im["vis"]}
                if urldefrag(self.page.url)[0] != urldefrag(start)[0]:
                    self.open(start)
            except Exception as e:
                log.debug("탭 누르기 실패(%s): %s", t, e)
        for t, urls in seen_by_tab.items():  # 어느 탭에서나 보이는 그림(배경·배너)은 빼고, 한 탭에서만 보인 그림만
            others = set().union(*[u for k, u in seen_by_tab.items() if k != t]) if len(seen_by_tab) > 1 else set()
            for url in urls - others:
                if url in self.found and len(seen_by_tab) > 1:
                    self.found[url].setdefault("tab", t)
                    if block:
                        self.found[url].setdefault("blocks", set()).add(block)

    def run(self, homepage: str) -> None:
        self.open(homepage)
        urls, clicks = _menu(self.page, homepage)
        self.seen_menu = list(dict.fromkeys(x["text"] for x in self.page.evaluate(LINKS) if 2 <= len(x["text"]) <= 12))[:30]
        self.take(bool(MENU_PATH.search(_path(homepage))))
        self.tabs()
        for url in urls:
            if self.late():
                return
            try:
                self.open(url)
                self.take(True)
                self.tabs()
            except Exception as e:
                log.info("  메뉴 페이지 실패(%s): %s", url, str(e)[:100])
        if clicks and not any(score(i, self.types, plan_page=i["plan_page"]) >= 6 for i in self.found.values()):
            for index in clicks:
                if self.late():
                    return
                try:
                    self.open(homepage)
                    self.page.evaluate(LINKS)
                    self.page.evaluate("(i) => document.querySelector(`[data-hp=\"${i}\"]`)?.click()", index)
                    self.settle()
                    self.take(True)
                    self.tabs()
                except Exception as e:
                    log.info("  메뉴 누르기 실패: %s", str(e)[:100])


def _fetch(ctx, url: str, referer: str | None = None) -> bytes | None:
    try:
        resp = ctx.request.get(url, timeout=20000, headers={"Referer": referer} if referer else {})
        return resp.body() if resp.ok and "image" in (resp.headers.get("content-type") or "image") else None
    except Exception:
        return None


def _read(image) -> str:
    """그림 속 글자."""
    if image.width < 1100:
        image = image.resize((image.width * 2, image.height * 2))
    image.thumbnail((2600, 5000))
    return plans.ocr(image, lang="kor+eng")


def _keep(url: str, image, plans_dir: Path) -> str:
    """줄인 사본을 저장하고 우리 사이트에서의 주소를 준다."""
    name = f"home-{hashlib.sha1(url.encode()).hexdigest()[:14]}.webp"
    plans.save_webp(image, plans_dir / name)
    return f"plans/{name}"


def _same_picture_key(url: str) -> str:
    """모바일용·PC용으로 두 벌 있는 그림을 하나로 보려는 열쇠 ('/img/m/unit01.jpg' = '/img/unit01.jpg')."""
    return re.sub(r"(?:^|[_\-/])(?:m|mo|mobile)(?=[_\-/])|[_\-](?:m|mo|mobile)(?=\.)", "", _path(url).lower())


def pick(ctx, homepage: str, found: list[dict], models: list[dict], plans_dir: Path, blocks: list[str] = ()) -> list[dict]:
    """모은 그림에서 평면도만 고르고 주택형을 붙인다."""
    types = list(dict.fromkeys(m["type"] for m in models if m.get("type")))
    ranked = []
    for img in found:
        img["score"] = score(img, types, plan_page=img["plan_page"])
        if img["score"] >= 4 and not names_other(img, types):
            ranked.append(img)
    ranked.sort(key=lambda i: (is_solid(i), -i["score"], -i["w"] * i["h"]))
    until, picked, reads, seen = time.monotonic() + READ_SECONDS, [], 0, set()
    for img in ranked:
        if len(picked) >= MAX_PLANS or time.monotonic() > until:
            break
        key = _same_picture_key(img["url"])
        if key in seen:
            continue
        image = plans.open_picture(_fetch(ctx, img["url"]) or _fetch(ctx, img["url"], homepage))
        if image is None or image.width < 260 or image.height < 200:
            continue
        mine, text = types_of(img, types, models), ""
        if mine and all(sum(t in r["types"] for _, _, r in picked) >= MAX_PER_TYPE for t in mine):
            continue
        photo = plans.background_share(image) < 0.2  # 도면은 바탕이 넓고 한 가지 색이다. 사진이나 사진 위에 타입 이름만 적은 배너는 아니다
        unsure = not mine or photo
        if unsure and reads >= MAX_READ:
            continue
        if (unsure or len(blocks) > 1) and reads < MAX_READ:  # 여러 블록이 쓰는 홈페이지는 그림에 적힌 블록 이름도 본다
            reads, text = reads + 1, _read(image)
        if unsure:
            rooms = len({re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)})
            if photo and rooms < 3:
                continue
            img["readTypes"] = plans.types_for_page(text, models, read=True)
            mine = mine or types_of(img, types, models)
            if not mine and rooms < 2 and not (PLAN_SURE.search(_file(img["url"])) or "평면" in (img.get("alt") or "")):
                continue  # 타입도 방 이름도 없으면 평면도가 아니다 (소파 사진, 배경 등)
        seen.add(key)
        flat = re.sub(r"[\s_\-]", "", text).upper()
        written = [b for b in blocks if re.search(rf"{b}(?!\d)", flat)] or sorted(img.get("blocks") or [])
        row = {"types": mine, "kind": "입체" if is_solid(img) else "평면", "block": written[0] if len(written) == 1 else None,
               "alt": img.get("alt"), "file": _file(img["url"])[-60:], "near": (img.get("near") or "")[:80], "score": img["score"], "read": bool(text) or None}
        picked.append((img["url"], image, {k: v for k, v in row.items() if v not in (None, "")}))
    if all(any(t in r["types"] for _, _, r in picked) for t in types):  # 모든 타입을 찾았으면 타입을 모르는 그림은 필요 없다
        picked = [x for x in picked if x[2]["types"]]
    return [{"url": _keep(url, image, plans_dir), **row, "from": url} for url, image, row in picked]


def crawl(browser, homepage: str, models: list[dict], plans_dir: Path, blocks: list[str] = ()) -> dict:
    """{plans: [{url, types, kind, alt, file, near}] 좋은 것부터, trail: 어디를 봤는지 한 줄, failed: 열다가 오류가 났는지}."""
    types = list(dict.fromkeys(m["type"] for m in models if m.get("type")))
    ctx = browser.new_context(ignore_https_errors=True, locale="ko-KR", viewport={"width": 1440, "height": 1000}, user_agent=BROWSER_UA)
    ctx.set_default_timeout(15000)
    try:
        job, error = Crawl(ctx, types, blocks), ""
        try:
            job.run(homepage)
        except Exception as e:
            error = " 오류: " + str(e).splitlines()[0][:140]
        out = pick(ctx, homepage, list(job.found.values()), models, plans_dir, blocks)
        near_miss = sorted((i for i in job.found.values() if i.get("score", 0) >= 2), key=lambda i: -i["score"])
        trail = f"본 곳 {[_path(u) + ('#' + urlparse(u).fragment if urlparse(u).fragment else '') for u in job.visited][:7]}, 그림 {len(job.found)}장" \
                f", 후보 {[_file(i['url'])[-28:] for i in near_miss[:6]]}, 메뉴 {job.seen_menu}, 탭 {list(dict.fromkeys(job.seen_tabs))[:12]}{error}"
        return {"plans": out, "trail": trail, "failed": bool(error)}
    finally:
        ctx.close()


def home_of(notice: dict) -> str | None:
    """공고의 분양 홈페이지 주소. LH·SH 홈페이지나 블로그는 평면도가 없어서(팸플릿 PDF 로 받는다) 뺀다."""
    h = (notice.get("homepage") or "").strip()
    if not h or notice.get("source") != "청약홈":
        return None
    h = h if h.startswith("http") else "http://" + h
    host = urlparse(h).netloc.lower()
    return None if re.search(r"(?:^|\.)(?:lh\.or\.kr|i-sh\.co\.kr|gh\.or\.kr|ih\.co\.kr|applyhome\.co\.kr)$", host) else h


def _blocks(notices: list[dict]) -> set[str]:
    """한 홈페이지를 여러 단지(블록)가 함께 쓰는지 보려고 이름에서 블록 표시를 뽑는다."""
    out = set()
    for n in notices:
        m = re.search(r"([A-Z]{1,2}-?\d{1,2}(?:-\d)?)\s*(?:BL|블록|블럭)", n.get("name") or "", re.I)
        if m:
            out.add(m.group(1).upper().replace("-", ""))
    return out


def attach(notices: list[dict], docs_dir: Path) -> None:
    by_home: dict[str, list[dict]] = {}
    for n in notices:
        if home := home_of(n):
            by_home.setdefault(home, []).append(n)
    if not by_home:
        return
    plans_dir = docs_dir / "plans"
    index_path = plans_dir / "homepages.json"
    try:
        index: dict = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    today = kst_today()
    recent = (today - timedelta(days=14)).isoformat()

    def due(home: str) -> bool:
        if max((last_day(n.get("dates", {})) or "9999" for n in by_home[home])) < recent:
            return False
        entry = index.get(home)
        return not entry or entry.get("v") != VERSION or date.fromisoformat(entry["checked"]) < today - timedelta(days=RECHECK_DAYS)

    # 접수가 아직 안 끝난 공고의 홈페이지부터
    todo = sorted((h for h in by_home if due(h)),
                  key=lambda h: max(n.get("dates", {}).get("end") or "" for n in by_home[h]) < today.isoformat())
    if todo:
        _crawl_all(todo, by_home, index, plans_dir, today)

    for home in [u for u in index if u not in by_home]:
        index.pop(home)
    used = {Path(p["url"]).name for e in index.values() for p in e.get("plans") or [] if p["url"].startswith("plans/")}
    plans_dir.mkdir(parents=True, exist_ok=True)
    for path in plans_dir.glob("home-*.webp"):
        if path.name not in used:
            path.unlink()
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")

    for home, group in by_home.items():
        entry = index.get(home) or {}  # 옛 방식으로 찾아 둔 것은 다시 열어 볼 때까지 그대로 쓴다
        shared = len(_blocks(group)) > 1
        for n in group:
            mine = {m.get("type") for m in n.get("models") or []}
            block = next(iter(_blocks([n])), None)
            rows = []
            for p in entry.get("plans") or []:
                types = [t for t in p.get("types") or [] if t in mine]
                if p.get("types") and not types:
                    continue  # 이 공고에는 없는 타입
                if shared and block and types:  # 블록마다 84A 평면이 다르다 → 블록 이름이 적힌 그림만 짝짓는다
                    words = re.sub(r"[\s_\-]", "", f"{p.get('file', '')} {p.get('alt', '')} {p.get('near', '')}").upper()
                    if p.get("block") and p["block"] != block:
                        continue  # 다른 블록의 평면도
                    if not p.get("block") and block not in words:
                        types = []
                rows.append({"url": p["url"], "types": types, "src": "분양 홈페이지", **({"kind": "입체"} if p.get("kind") == "입체" else {})})
            plans.add(n, rows)


def _crawl_all(todo: list[str], by_home: dict, index: dict, plans_dir: Path, today: date) -> None:
    jobs = [{"home": home, "models": [m for x in by_home[home] for m in x.get("models") or []], "blocks": sorted(_blocks(by_home[home])),
             "dir": str(plans_dir.resolve())} for home in todo]
    left = 0
    for job, got, error in plans.run_jobs("collector.homeplans", jobs, workers=WORKERS, each=HARD_SECONDS, total=RUN_SECONDS):
        home = job["home"]
        if got is None:
            left += not error
            if error:
                log.warning("분양 홈페이지를 열지 못함: %s — %s", home, error)
            continue
        found, old = got["plans"], index.get(home) or {}
        if not found and old.get("plans") and (got["failed"] or old.get("v") == VERSION):
            found = old["plans"]  # 잠깐 안 열린 것일 수 있으니 전에 찾은 것을 지우지 않는다
        # 열다가 오류가 난 곳은 일주일이 아니라 이틀 뒤에 다시
        checked = today - timedelta(days=RECHECK_DAYS - 2) if got["failed"] else today
        index[home] = {"v": VERSION, "checked": checked.isoformat(), "plans": found}
        types = list(dict.fromkeys(m["type"] for m in job["models"] if m.get("type")))
        missed = [t for t in types if not any(t in (f.get("types") or []) for f in found)]
        log.info("분양 홈페이지 평면도: %s → 그림 %d장, 타입 %d/%d%s", home, len(found), len(types) - len(missed), len(types),
                 f" (못 찾음 {missed[:8]}; {got['trail']})" if missed else "")
    if left:
        log.info("분양 홈페이지 %d곳은 다음 실행에서 봅니다", left)


def _job(job: dict) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        try:
            return crawl(browser, job["home"], job["models"], Path(job["dir"]), job.get("blocks") or [])
        finally:
            browser.close()


if __name__ == "__main__":
    plans.serve(_job)
