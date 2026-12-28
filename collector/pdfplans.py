"""공고에 첨부된 PDF(팸플릿·도면·모집공고문) 읽기: 평면도 쪽은 그림으로 떼고, 공고문에서는 빠진 정보를 채운다.

- LH·SH 는 팸플릿(카탈로그)에 주택형별 평면도가 들어 있고, 청약홈 공고문에는 드물게만 있다.
- 누리집 글이나 API 에 없는 접수일·집 주소·임대조건·단지별 공급표는 공고문 PDF 에서 읽는다 (fill).
- '평면도'라는 낱말만 보면 목차나 안내문도 걸린다. 그래서 글자가 적고, 그림이 크고,
  방 이름(침실·거실·주방…)이나 주택형·면적이 적힌 쪽만 평면도로 본다.
- 같은 PDF 는 한 번만 열도록 docs/plans/index.json 에 결과를 남긴다 (PDF 주소가 열쇠).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import planpage, plans, schedule, sh, shhouse, shpdf
from .common import get, kst_today, log, make_session, seoul_gu

VERSION = 6
PAMPHLET = re.compile(r"팸플릿|팜플릿|팜플렛|팸플렛|카다로그|카탈로그|카달로그|브로슈어|브로셔|리플릿|리플렛|책자")
DRAWING = re.compile(r"평면|도면|단위\s*세대|타입별|주택형별|주택\s*사진")
NOTICE = re.compile(r"공고")
PAPERWORK = re.compile(r"신청서|동의서|위임장|양식|서식|서류|Q\s*&?\s*n?\s*A|유의사항|체크리스트|목록|확인서|요구서|명단", re.I)

PLAN_WORD = re.compile(r"평\s*면\s*도|단위\s*세대|세대\s*평면|(?:형|타입)별\s*평면|평면\s*안내|평면\s*형태|UNIT\s*PLAN", re.I)
HEADING = re.compile(r"[【\[<〈]\s*(\d{2,3}\s?[A-Z]{0,3}\d?)\s*(?:㎡|m²)?\s*(?:형|타입)?\s*[】\]>〉]")  # 공고문 속 평면도 제목 '【39T형】'
# 매입임대·사회주택처럼 집 한두 채를 모집하는 공고: 주택형 이름 없이 도면과 사진만 실려 있다
SHEET = re.compile(r"평\s*면\s*도|도\s*면|층\s*별\s*배\s*치\s*도|타입별\s*상세\s*사진")
SHEET_LINK = re.compile(r"평면도\s*및\s*사진\s*확인|도면\s*및\s*사진\s*(?:확인|보기)")
FLOOR = re.compile(r"모집\s+(\S.{0,18}?\S)\s+0\d{1,2}\s+층별\s*도면\s*안내\s*((?:지상|지하)?\s*[\d~]+층)")  # '… 입주자모집 백년빌 04 층별 도면안내 지상 2~3층'
CONTENTS = re.compile(r"목\s*차|CONTENTS", re.I)
NOT_PLAN = re.compile(r"조감도|투시도|단지\s*배치도|토지\s*이용\s*계획|교통망|위치도|마감자?재\s*(?:목록|리스트|설치\s*내역)|동\s*·?\s*호\s*수?\s*배\s*치\s*도|커뮤니티\s*시설|분양\s*일정", re.I)
MAX_HANGUL = 750        # 평면도 쪽에는 방 이름·면적표·짧은 주의 문구만 있다
MAX_PDFS = 5            # 공고 하나에서 열어 볼 PDF 수
MAX_PAGES = 40          # PDF 하나에서 떼어 낼 평면도 쪽수
MAX_SHEETS = 14         # 주택형 이름이 없는 도면·사진 쪽수
MAX_BYTES = 120_000_000
MAX_OCR_PAGES = 45      # 글자가 그림으로만 들어 있는 팸플릿에서 글자 읽기를 해 볼 쪽수
DPI = 140
WORKERS = 3             # 나란히 여는 PDF 수
HARD_SECONDS = 300      # PDF 하나에 쓰는 최대 시간
RUN_SECONDS = 14 * 60   # 한 번 실행에서 PDF 전체에 쓰는 최대 시간 (못 본 것은 다음 실행에서)


def pdf_files(item: dict) -> list[dict]:
    """열어 볼 PDF: 도면·팸플릿 먼저, 그다음 공고문. 신청 서류는 뺀다."""
    ranked = []
    for f in item.get("files") or []:
        if not isinstance(f, dict) or not str(f.get("url", "")).startswith("http"):
            continue
        name = f.get("name") or ""
        if not re.search(r"pdf", name, re.I):
            continue
        rank = 0 if DRAWING.search(name) else 1 if PAMPHLET.search(name) else 2 if NOTICE.search(name) else 3
        if rank >= 2 and PAPERWORK.search(name):
            continue
        ranked.append((rank, f))
    return [f for _, f in sorted(ranked, key=lambda x: x[0])][:MAX_PDFS]


def label_of(name: str) -> str:
    return "팸플릿" if PAMPHLET.search(name) else "도면" if DRAWING.search(name) else "공고문"


def _image_share(page) -> float:
    area = abs(page.rect.width * page.rect.height) or 1
    total = 0.0
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        w, h = min(x1, page.rect.x1) - max(x0, page.rect.x0), min(y1, page.rect.y1) - max(y0, page.rect.y0)
        if w > 0 and h > 0:
            total = max(total, w * h / area)
    return total


def _photo_share(page) -> float:
    """쪽에서 그림들이 차지하는 넓이를 모두 더한 것."""
    r = page.rect
    boxes = [i["bbox"] for i in page.get_image_info()]
    return sum(max(0, min(x1, r.x1) - max(x0, r.x0)) * max(0, min(y1, r.y1) - max(y0, r.y0)) for x0, y0, x1, y1 in boxes) / (abs(r.width * r.height) or 1)


def _strokes(page) -> int:
    """쪽에 그려진 곡선·빗금의 수. 도면은 문 여닫는 자리·변기·빗금으로 수백~수천 개이고, 표는 가로·세로 줄뿐이라 거의 없다."""
    count = 0
    for path in page.get_cdrawings():
        for kind, *points in path["items"]:
            if kind == "c":
                count += 1
            elif kind == "l":
                (x0, y0), (x1, y1) = points
                count += min(abs(x1 - x0), abs(y1 - y0)) > 0.8
    return count


def is_plan_page(text: str, image_share: float, strokes: int, *, names: bool = False) -> bool:
    """평면도 쪽인지. strokes: 곡선·빗금의 수, names: 이 쪽에서 공고의 주택형 이름이나 면적을 찾았는지."""
    hangul = len(re.findall(r"[가-힣]", text))
    if hangul > MAX_HANGUL or CONTENTS.search(text):
        return False
    rooms = {re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)}
    picture = image_share >= 0.08 or strokes >= 150
    if NOT_PLAN.search(text) and not (rooms and PLAN_WORD.search(text)):
        return False
    if len(rooms) >= 3 and picture:
        return True
    return names and bool(PLAN_WORD.search(text) or re.search(r"전용\s*면적|주거\s*전용", text)) and (image_share >= 0.1 or strokes >= 400)


_BLOCK = r"([A-Z]{1,2})(?:\s?-\s?(\d{1,2})(?![\d-])|(\d{1,2})(?=\s?(?:BL|블록|블럭|,\s?[A-Z]{1,2}\d)))"


def blocks_in(text: str | None) -> list[str]:
    """이름에 적힌 블록: '고양장항A-4,A-5블록' → ['A4', 'A5']."""
    return list(dict.fromkeys(a.upper() + (b or c) for a, b, c in re.findall(r"(?<![A-Za-z])" + _BLOCK, text or "", re.I)))


def block_of_pages(texts: list[str], blocks: list[str]) -> list[str | None]:
    """여러 블록을 묶은 팸플릿에서 쪽마다 어느 블록인지. 블록 소개 쪽 다음에 그 블록의 평면도 쪽들이 이어진다."""
    out, now = [], None
    for text in texts:
        here = {a + (b or c) for a, b, c in re.findall(r"(?<![A-Za-z0-9])" + _BLOCK, text)} & set(blocks)  # '59A-1' 은 블록이 아니라 타입
        now = here.pop() if len(here) == 1 else None if here else now
        out.append(now)
    return out


def _models_for(name: str, models: list[dict]) -> list[dict]:
    """단지가 여러 개인 공고에서 '서울공릉 팸플릿'은 공릉, 'A-2블록 팸플릿'은 A-2 주택형하고만 짝짓는다."""
    blocks = set(blocks_in(name))
    if mine := [m for m in models if blocks & set(blocks_in(m.get("site")))]:
        return mine

    def words(site: str) -> list[str]:
        return [w for w in re.findall(r"[가-힣]{2,}", re.sub(r"서울|경기|인천|행복주택|국민임대|아파트|신혼희망타운|블록|단지", " ", site)) if len(w) >= 2]
    mine = [m for m in models if m.get("site") and any(w in name for w in words(m["site"]))]
    return mine or models


def _title(text: str) -> str:
    """도면 쪽의 이름: '백년빌 지상 2~3층', 글이 거의 없는 쪽이면 적힌 글 그대로('심쿵1호 202호 심쿵1호 401호')."""
    text = re.sub(r"\s+", " ", text).strip()
    if m := FLOOR.search(text):
        return f"{m.group(1)} {m.group(2)}"
    rest = re.sub(r"평\s*면\s*도|^\d+\s|[*※■□]", " ", text)
    return re.sub(r"\s+", " ", rest).strip() if len(rest) <= 40 and re.search(r"\d+\s*(?:호|동|층)", rest) else ""


def scan(doc, name: str, models: list[dict], *, small: bool = False) -> list[dict]:
    """평면도로 보이는 쪽들 [{index, side, clip?, labels?, title?, text?, seen?}].

    큰 이름표가 있는 쪽은 labels 만으로 어느 타입인지 확실하다. 이름표가 없으면 쪽에 적힌 글(text)이나 그림에서 읽은 글(seen)을 남겨 두고 짝짓는다.
    small: 주택형이 없는 작은 공고(매입임대·사회주택) → 도면·사진 쪽도 담는다.
    """
    names = [m["type"] for m in models if m.get("type")]
    drawing = bool(DRAWING.search(name))
    rich = drawing or bool(PAMPHLET.search(name))
    out, reads = [], 0
    for i, page in enumerate(doc):
        text = page.get_text()
        share, lines = _image_share(page), 0
        hangul = len(re.findall(r"[가-힣]", text))
        if share < 0.08 and hangul <= MAX_HANGUL:
            lines = _strokes(page)  # 그림 대신 선으로 그린 도면
        picture = share >= 0.08 or lines >= 150
        # 이름표가 없는 쪽의 글까지 그림에서 읽는 것은 도면 파일뿐 (팸플릿은 평면도마다 이름표가 있다)
        shown, seen, read = planpage.views(page, rich and picture and reads < MAX_OCR_PAGES, whole=drawing or small) if rich or picture else ([], "", False)
        reads += read
        if shown:
            out += [{"index": i, "side": v["side"], "clip": tuple(v["clip"]), "labels": v["labels"]} for v in shown]
            continue
        if share >= 0.1 and hangul <= 300 and PLAN_WORD.search(text) and (heads := HEADING.findall(text)):
            out.append({"index": i, "side": "", "labels": list(dict.fromkeys(re.sub(r"\s", "", h) for h in heads))})
            continue
        seen = seen if read else ""
        found = plans.types_for_page(text, models) or (plans.types_for_page(seen, models, read=True) if seen else []) if names else []
        plan = is_plan_page(text, share, lines, names=bool(found)) or bool(seen) and is_plan_page(seen, share, lines, names=bool(found))
        # 도면 PDF 는 쪽 전체가 도면이라 조건을 느슨하게 본다
        plan = plan or drawing and bool(found) and not NOT_PLAN.search(text + seen) and (share >= 0.1 or lines >= 300)
        if small:
            more = bool(out) and out[-1]["index"] == i - 1 and hangul <= 20  # 앞쪽에서 이어지는 도면·사진
            hint = hangul <= 400 and (more or SHEET.search(SHEET_LINK.sub(" ", text)))
            if len(out) < MAX_SHEETS and (plan or hint and (_photo_share(page) >= 0.15 or _strokes(page) >= 300)):
                out.append({"index": i, "side": "", "title": _title(text)})
        elif plan:
            tidy = {k: re.sub(r"\s+", " ", v).strip()[:900] for k, v in (("text", text), ("seen", seen)) if v.strip()}
            out.append({"index": i, "side": "", "text": "", **tidy})
    if sum(1 for h in out if h.get("labels")) >= 2:  # 이름표가 있는 팸플릿이면 이름표 없는 쪽은 마감재·설비 안내다
        out = [h for h in out if h.get("labels")]
    if sum(1 for h in out if h.get("title")) >= 3:  # '백년빌 지상 2~3층' 처럼 도면마다 이름이 있는 책자면 이름 없는 쪽은 실내 사진이다
        out = [h for h in out if h.get("title")]
    return out[:MAX_PAGES]


def types_of(page: dict, models: list[dict], book: list[str] = ()) -> list[str]:
    """저장해 둔 이름표·글자로 주택형 짝짓기 (공고의 주택형 정보가 나중에 채워져도 다시 맞춰 볼 수 있다)."""
    if page.get("labels"):
        return plans.types_by_label(page["labels"], models, book)
    return plans.types_for_page(page.get("text") or "", models) or plans.types_for_page(page.get("seen") or "", models, read=True)


def shots_of(entry: dict, name: str, url: str, models: list[dict]) -> list[dict]:
    """PDF 하나에서 떼어 둔 평면도 가운데 이 공고에 보여 줄 것."""
    named = _models_for(name, models)
    out, book = [], [label for p in entry.get("pages") or [] for label in p.get("labels") or []]
    for p in entry.get("pages") or []:
        mine = [m for m in named if p.get("block") and p["block"] in blocks_in(m.get("site"))] or named
        sites = {m.get("site") for m in mine}
        site = sites.pop() if len(sites) == 1 and len(mine) < len(models) else None  # '서울공릉 팸플릿'은 공릉 단지의 것
        types = types_of(p, mine, book)
        if p.get("labels") and not types and any(m.get("type") for m in mine):
            continue  # 이번에 모집하지 않는 타입
        if not site and len({m.get("site") for m in mine if m.get("type") in types}) > 1:
            continue  # 같은 이름의 주택형이 여러 단지에 있는데 어느 단지 그림인지 알 수 없다
        label = "·".join(p.get("labels") or []) or p.get("title")
        out.append({"url": p["url"], "types": types, "src": label_of(name), "page": p["page"], "from": url,
                    **({"label": label} if label else {}), **({"kind": "도면"} if "title" in p else {}), **({"site": site} if site else {})})
    return out


def newest_first(files: list[dict], index: dict) -> list[dict]:
    """공고문이 여러 개면 나중에 만든 것부터: 청약홈에는 처음 공고문이, SH 에는 평면도를 고친 정정 공고문이 올라와 있는 일이 있다."""
    notices = [f for f in files if label_of(f.get("name") or "") == "공고문"]
    notices.sort(key=lambda f: (index.get(f["url"]) or {}).get("made") or "", reverse=True)
    return [f for f in files if f not in notices] + notices


def show(item: dict, index: dict) -> None:
    """공고에 딸린 PDF 들의 평면도를 붙인다. 공고문 두 개에 같은 타입이 있으면 나중에 만든 공고문의 것만."""
    owner: dict[tuple, str] = {}
    for file in newest_first(pdf_files(item), index):
        shots = shots_of(index.get(file["url"]) or {}, file.get("name") or "", file["url"], item.get("models") or [])
        plans.add(item, [s for s in shots if s["src"] != "공고문" or not s.get("label")
                         or owner.setdefault((s["label"], s.get("site")), file["url"]) == file["url"]])


def _download(session, url: str) -> bytes | None:
    resp = get(session, url, attempts=2, timeout=90)
    if resp.status_code != 200 or len(resp.content) > MAX_BYTES or not resp.content[:1024].lstrip().startswith(b"%PDF"):
        return None
    return resp.content


# ---- 공고문에서 빠진 정보 채우기 ----------------------------------------------

def read_info(doc, source: str, notice: str | None) -> dict:
    """공고문 PDF 에서 {dates: {start, end, winner, moveIn}, supply: SH 공급표, homes: [주소], rent: {…}} 가운데 읽은 것."""
    text = "\n".join(page.get_text() for page in doc)
    info = {"dates": schedule.read_file(text, notice)}
    if source == "SH":
        info["supply"] = shpdf.read(doc)
        if not info["supply"]:
            info.update(sh.read_file(text))
    return {k: v for k, v in info.items() if v}


# 여러 단지를 모집하는 공고는 글 속 주소가 집 주소라는 보장이 없다 (공급표나 SH주택정보로만 위치를 정한다)
NOT_HOMES = ("재개발임대", "국민임대", "영구임대", "행복주택", "장기전세", "미리내집", "전세임대", "장기안심주택(보증금 지원)")


def fill(item: dict, info: dict) -> None:
    """누리집 글·API 에 없던 정보만 공고문 내용으로 채운다. 이미 있는 값과 어긋나면 공고문에서 읽은 날짜를 쓰지 않는다."""
    found, dates = info.get("dates") or {}, item["dates"]
    start, end = found.get("start"), found.get("end")
    if start and not dates.get("start"):
        if not dates.get("end") or dates["end"] == end:
            dates.update({k: found[k] for k in ("start", "end", "winner") if found.get(k)})
            item["dateBasis"] = "공고문"
            item.pop("rolling", None)
    elif start and start == dates["start"] and not item.get("steps"):
        if "정정공고" in (item.get("tags") or []) and end and end != dates.get("end"):  # 정정한 일정이 API 에는 반영되지 않는 일이 있다
            dates.update({k: found[k] for k in ("end", "winner") if found.get(k)})
            item["dateBasis"] = "공고문"
        elif found.get("winner") and not dates.get("winner") and end == dates.get("end"):
            dates["winner"] = found["winner"]
    if found.get("moveIn") and not item.get("moveIn"):
        item["moveIn"] = found["moveIn"]

    if info.get("supply"):
        shhouse.apply_supply(item, info["supply"])
        return
    homes = (info.get("homes") or []) if item.get("kind") not in NOT_HOMES else []
    if homes and not item.get("sites"):
        gus = list(dict.fromkeys(filter(None, map(seoul_gu, homes))))
        if len(homes) == 1:
            item["address"] = homes[0]
        elif not item.get("address"):
            item["sites"] = [{"name": " ".join(a.split(" ")[1:]), "address": a, "gu": seoul_gu(a)} for a in homes]
        if gus:
            item["gu"] = gus[0]
            item.pop("gus", None)
            item.update({"gus": gus} if len(gus) > 1 else {})
    if info.get("rent") and not item.get("rent"):
        item["rent"] = info["rent"]


def _job(job: dict) -> dict:
    """PDF 하나를 열어 평면도 쪽을 그림으로 저장하고, 쪽마다 적힌 글자와 공고문에서 읽은 정보를 돌려준다."""
    import pymupdf
    url, name, plans_dir = job["url"], job["name"], Path(job["dir"])
    data = _download(make_session(), url)
    if data is None:
        return {"pages": [], "note": "PDF 가 아니거나 너무 큼"}
    doc = pymupdf.open(stream=data, filetype="pdf")
    info, models = {}, job["models"]
    if job.get("read"):
        info = read_info(doc, job["source"], job.get("notice"))
        if info.get("supply"):  # 주택형 이름을 이제야 안 공고
            models = [{"type": t} for t in dict.fromkeys(r["type"] for r in info["supply"]["rows"])]
    stem, pages, blocks = hashlib.sha1(url.encode()).hexdigest()[:12], [], blocks_in(name)
    owner = block_of_pages([page.get_text() for page in doc], blocks) if len(blocks) > 1 else [None] * doc.page_count
    for hit in scan(doc, name, models, small=job["source"] == "SH" and not models):
        path = plans_dir / f"{stem}-p{hit['index'] + 1}{hit['side']}.webp"
        plans.save_webp(planpage.render(doc[hit["index"]], DPI, pymupdf.Rect(hit["clip"]) if hit["side"] else None), path)
        pages.append({"page": hit["index"] + 1, "url": f"plans/{path.name}", **{k: hit[k] for k in ("labels", "title", "text", "seen") if k in hit and (hit[k] or k == "title")},
                      **({"block": owner[hit["index"]]} if owner[hit["index"]] else {})})
    made = re.sub(r"\D", "", (doc.metadata or {}).get("modDate") or (doc.metadata or {}).get("creationDate") or "")[:14]
    return {"pages": pages, "info": info, "made": made, "note": f"{doc.page_count}쪽"}


def attach(notices: list[dict], docs_dir: Path) -> None:
    try:
        import pymupdf  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as e:
        log.warning("%s 가 없어 PDF 평면도를 건너뜁니다", e.name)
        return
    plans_dir = docs_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    index_path = plans_dir / "index.json"
    try:
        index: dict = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}

    # 아직 안 열어 본 PDF: 평면도가 있을 만한 것(도면·팸플릿)부터, 그중에서도 마감이 안 지난 공고부터
    today = kst_today().isoformat()
    todo, live = {}, set()
    for item in notices:
        for file in pdf_files(item):
            url = file["url"]
            live.add(url)
            if (index.get(url) or {}).get("v") == VERSION or url in todo:  # 옛 방식으로 읽어 둔 것은 다시 읽을 때까지 그대로 쓴다
                continue
            name = file.get("name") or ""
            todo[url] = ((label_of(name) == "공고문", (item["dates"].get("end") or "9999") < today),
                         {"url": url, "name": name, "models": _models_for(name, item.get("models") or []), "dir": str(plans_dir.resolve()),
                          # 청약홈은 API 가 일정·주택형을 모두 준다
                          "read": item["source"] != "청약홈" and label_of(name) == "공고문", "source": item["source"], "notice": item["dates"].get("notice")})
    jobs = [job for _, job in sorted(todo.values(), key=lambda x: x[0])]
    left = 0
    for job, got, error in plans.run_jobs("collector.pdfplans", jobs, workers=WORKERS, each=HARD_SECONDS, total=RUN_SECONDS):
        if got is None:  # 접속 오류·시간 부족이면 기록하지 않고 다음 실행에서 다시
            left += not error
            if error:
                log.warning("PDF 읽기 실패(%s): %s", job["name"], error)
            continue
        info = got.get("info") or {}
        index[job["url"]] = {"v": VERSION, "name": job["name"], "checked": today, "pages": got["pages"], **{k: v for k, v in (("made", got.get("made")), ("info", info)) if v}}
        told = {**{k: v for k, v in info.items() if k != "supply"}, **({"supply": f"{len(info['supply']['rows'])}줄"} if info.get("supply") else {})}
        log.info("PDF: %s (%s) → 평면도 %d쪽 %s%s", job["name"], got["note"], len(got["pages"]), [p["page"] for p in got["pages"]], f" · 읽은 정보 {told}" if told else "")
    if left:
        log.info("PDF %d개는 다음 실행에서 봅니다", left)

    for item in notices:
        for file in newest_first(pdf_files(item), index):  # 빈칸만 채우므로 앞의 것이 이긴다
            if info := (index.get(file["url"]) or {}).get("info"):
                fill(item, info)
        show(item, index)

    # 목록에서 사라진 PDF 의 그림과, 어디에도 쓰이지 않는 옛 그림은 지운다 (레포가 계속 커지지 않게)
    index = {url: e for url, e in index.items() if url in live}
    used = {Path(p["url"]).name for e in index.values() for p in e["pages"]}
    for path in plans_dir.iterdir():
        if path.suffix in (".jpg", ".webp") and path.name not in used and not path.name.startswith(("home-", "sh-", "pic-")):
            path.unlink()
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    plans.serve(_job)
