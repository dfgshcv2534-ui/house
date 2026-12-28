"""SH 서울주택도시개발공사 공고 게시판 (www.i-sh.co.kr, 공개 HTML).

공식 API가 없어 게시판 목록을 읽고, 모집공고로 보이는 글만 상세 본문을 열어
접수기간·당첨자 발표·입주 시기를 최대한 뽑아낸다. 본문에 일정이 없으면 공고문 링크만 남긴다.
"""
from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from . import schedule
from .common import (
    SPECIAL, SourceError, addresses_in, clean, drop_reposts, get, is_recruitment_title, kst_today, log, seoul_gu, seoul_gus,
    special_kind, targets_of, to_iso,
)

BASE = "https://www.i-sh.co.kr"
PREFIXES = ["/app", "/main"]  # 같은 게시판이 두 경로로 열린다. 앞의 것이 실패하면 뒤의 것으로
LOOKBACK_DAYS = 120
MAX_PAGES = 20  # 게시판은 한 페이지 10건 고정

BOARDS = [
    {"key": "sale", "name": "주택분양", "path": "/lay2/program/S1T294C296/www/brd/m_244", "seq": "1", "cat": "분양"},
    {"key": "rent", "name": "주택임대", "path": "/lay2/program/S1T294C297/www/brd/m_247", "seq": "2", "cat": "임대"},
    {"key": "purchase", "name": "주택매입", "path": "/lay2/program/S1T294C3379/www/brd/m_247", "seq": "512", "cat": "임대"},
]

# 모집공고가 아닌 글 (결과·발표·안내)
EXCLUDE = re.compile(
    r"당첨자|당첨\s*결과|발표|계약\s*결과|결과\s*(?:알림|안내|공고)|서류\s*(?:심사|제출)\s*대상|순번|명단|동\s*·?\s*호|"
    r"추첨\s*결과|합격|선정\s*결과|입주\s*안내|하자|설명회|사전\s*점검|추가\s*서류|개인정보|만족도|채용|입찰|용역|"
    r"상가|입점자|점포|근린생활|돌보미|사무\s*지원|직원|기간제|근로자|인력|봉사자|서포터즈|활동가|위원|강사|"
    r"(?:접수|청약|신청)\s*(?:현황|결과)|결과\s*$|경쟁률|분양\s*전환\s*(?:신청\s*)?(?:안내|가격|대상|감정)"
)

# (정규식, 유형 이름, 분류) — 위에서부터 먼저 맞는 것
KIND_RULES = [
    (r"사회주택", "사회주택", "임대"),
    (r"행복주택", "행복주택", "임대"),
    (r"미리내집|장기전세주택\s*(?:2|Ⅱ|II)", "미리내집", "임대"),  # 신혼부부용 장기전세. 일반 장기전세와 자격이 다르다
    (r"장기전세", "장기전세", "임대"),
    (r"청년\s*안심주택", "청년안심주택", "임대"),
    (r"장기안심", "장기안심주택(보증금 지원)", "임대"),
    (r"의료안심", "의료안심주택", "임대"),
    (r"도전숙", "도전숙(창업인)", "임대"),
    (r"희망하우징", "희망하우징(대학생)", "임대"),
    (r"신혼희망타운", "신혼희망타운", "분양"),
    (r"국민임대", "국민임대", "임대"),
    (r"영구임대", "영구임대", "임대"),
    (r"재개발\s*임대", "재개발임대", "임대"),
    (r"전세\s*임대", "전세임대", "임대"),
    (r"매입\s*임대|매입형|청년\s*매입|신혼.*매입|다가구|기존주택|수요자\s*맞춤형", "매입임대", "임대"),
    (r"공공\s*임대|임대주택|임대", "공공임대", "임대"),
    (r"공공\s*분양|분양", "공공분양", "분양"),
]


def classify(title: str, board_cat: str) -> tuple[str, str]:
    if not re.search(r"사회주택", title) and (kind := special_kind(title)):
        return kind, SPECIAL
    for pattern, kind, cat in KIND_RULES:
        if re.search(pattern, title):
            return kind, cat
    return ("공공분양" if board_cat == "분양" else "공공임대"), board_cat


def is_recruitment(title: str) -> bool:
    return is_recruitment_title(title) and not EXCLUDE.search(title)


def parse_list(html: str) -> list[dict]:
    """게시판 목록 HTML → [{seq, title, dept, date}]."""
    soup = BeautifulSoup(html, "html.parser")
    area = soup.select_one("#listTb tbody") or soup.select_one("tbody")
    if area is None:
        return []
    rows = []
    for tr in area.find_all("tr"):
        link = tr.find("a", onclick=re.compile(r"getDetailView"))
        if link is None:
            continue
        seq = re.search(r"getDetailView\(\s*['\"]?(\d+)", link["onclick"])
        tds = tr.find_all("td")
        if not seq or len(tds) < 4:
            continue
        for new in link.select(".icoNew"):
            new.decompose()
        title = clean(re.sub(r"^NEW\s*", "", link.get_text(" ")))
        rows.append({
            "seq": seq.group(1),
            "title": title,
            "dept": clean(tds[2].get_text(" ")),
            "date": to_iso(tds[3].get_text()),
        })
    return rows


_DOWN_LIST = re.compile(r"initParam\.downList\s*=\s*(\[.*?\]);", re.S)


def download_files(html: str) -> list[dict]:
    """첨부 목록. 내려받기 단추가 쓰는 스크립트 속 목록(downList)에서 이름과 실제 파일 주소를 만든다."""
    m = _DOWN_LIST.search(html)
    try:
        rows = json.loads(m.group(1)) if m else []
    except ValueError:
        rows = []
    return [{"name": clean(r["oriFileNm"]), "url": f"{BASE}/app/com/file/innoFD.do?" + urlencode(
        {"brdId": r["brdId"], "seq": r["seq"], "fileTp": r.get("fileTp") or "A", "fileSeq": r["fileSeq"]})}
        for r in rows if isinstance(r, dict) and all(r.get(k) for k in ("oriFileNm", "brdId", "seq", "fileSeq"))]


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cont = soup.select_one("td.cont")
    text = clean(cont.get_text(" ")) if cont else ""
    if ready := download_files(html):
        return {"text": text or "", "files": ready}
    # 첨부: 파일 이름 링크(existFile) 뒤에 '미리보기'(htmlConverter) 링크가 짝으로 붙는다
    files: list[dict] = []
    for a in soup.select("a"):
        onclick, href = a.get("onclick") or "", a.get("href") or ""
        name = clean(a.get_text(" "))
        if "btnAttach" in (a.get("class") or []) and "existFile" in onclick:
            if name and not re.fullmatch(r"\.\w{2,5}", name):
                files.append({"name": name})
        elif "htmlConverter.do" in href and files and "url" not in files[-1]:
            files[-1]["url"] = urljoin(BASE, href)
    return {"text": text or "", "files": files}


# ---- 본문에서 주소·세대수 뽑기 ----------------------------------------------

SH_OFFICE = re.compile(r"개포로\s*621")  # SH 본사 (접수·문의처로 모든 공고에 나온다)
# 주소 바로 앞에 이런 말이 있으면 집 주소가 아니라 접수·문의 장소
OFFICE_BEFORE = re.compile(
    r"(?:접수|방문|우편|등기|제출|보내|문의|본사|공사|구청|시청|주민센터|사무실|발표|상담|계약|견본|오시는|관리자|운영기관)[^■○●▶※◆□]{0,40}$")
OFFICE_AFTER = re.compile(r"^[^■○●▶※◆□]{0,25}(?:구청|시청|주민센터|본사|공사|사무실|접수처|우편번호)")
# 주소 바로 앞에 이런 이름표가 붙어 있으면 집 주소가 확실하다 ('■ 주 소 : …', '소 재 지 …', 'Ⅱ. 공급주택 장안파크빌1 (장안동 장학관) …')
HOME_LABEL = re.compile(r"(?:공급\s*주택\s*[:：]?[^.:：※▶■○□\d]{0,20}\d?[^.:：※▶■○□\d]{0,20}|(?:주택\s*주소|주택\s*위치|소\s*재\s*지|(?<!처 )(?<!처)주\s*소)\s*[:：]?\s*)$")


def home_addresses(text: str, *, sure_only: bool = False) -> list[str]:
    """글에 나오는 서울 주소 가운데 집이 있는 곳만 (SH 본사·구청 같은 접수처 주소는 뺀다).

    sure_only: 이름표가 붙은 주소만. 글이 길고 온갖 주소가 나오는 공고문 PDF 에 쓴다.
    """
    text = text or ""
    sure, maybe, last = [], [], None
    for start, end, address in addresses_in(text):
        before = text[max(0, start - 60):start]
        if not address.startswith("서울") or SH_OFFICE.search(address):
            continue
        # 'A 주소, B 주소'처럼 바로 이어 적은 것도 같은 이름표에 딸린 집이다
        if HOME_LABEL.search(before) or last is not None and re.fullmatch(r"[^.:：※▶■○□\d]{0,30}", text[last:start]):
            sure.append(address)
            last = end
        elif not OFFICE_BEFORE.search(before) and not OFFICE_AFTER.search(text[end:end + 40]):
            maybe.append(address)
    return list(dict.fromkeys(sure or ([] if sure_only else maybe)))


_RENT_PAIR = re.compile(r"(?<![\d,])(\d{1,3}(?:,\d{3}){2})(?:\s*원)?\s+(\d{2,3},\d{3}|\d,\d{3},\d{3})(?![\d,])")


def cheapest_rent(text: str) -> dict | None:
    """임대조건 표의 (보증금, 월 임대료) 짝 가운데 가장 싼 것. '보증금 … 임대료' 머리글 바로 뒤의 숫자만 본다."""
    found = []
    for head in re.finditer(r"보증금[^\d]{0,60}(?:월\s*)?임대료", text or ""):
        for m in _RENT_PAIR.finditer(text, head.end(), head.end() + 700):
            deposit, monthly = (int(v.replace(",", "")) for v in m.groups())
            if 10_000 <= monthly < deposit * 0.5 and deposit <= 500_000_000:  # 소득·자산 표의 숫자는 이 틀에 안 맞는다
                found.append((deposit, monthly))
    return {"deposit": round(min(found)[0] / 10000), "monthly": min(found)[1]} if found else None


def read_file(text: str) -> dict:
    """공고문 PDF 글에서 집 주소와 임대조건 (특화형 매입임대·사회주택처럼 집 한두 채를 모집하는 공고)."""
    text = re.sub(r"[\x00-\x1f\ue000-\uf8ff\s]+", " ", text)
    homes = home_addresses(text, sure_only=True)
    rent = cheapest_rent(text) if homes else None
    return {**({"homes": homes} if homes else {}), **({"rent": rent} if rent else {})}


def single_address(text: str) -> str | None:
    """집 주소가 한 자치구에만 있으면 첫 주소를 쓴다 (여러 곳 공고는 위치를 정하지 않음)."""
    found = home_addresses(text)
    return found[0] if found and len({seoul_gu(a) for a in found}) == 1 else None


def units_of(text: str) -> int | None:
    m = re.search(r"(?:총|공급\s*(?:호수|세대수|규모)?|모집\s*(?:호수|세대)?)\s*:?\s*([\d,]{1,6})\s*(?:호|세대|가구)", text or "")
    if not m:
        return None
    n = int(m.group(1).replace(",", ""))
    return n if 0 < n < 100000 else None


# ---- 수집 -----------------------------------------------------------------

def _board_url(prefix: str, board: dict, page_kind: str) -> str:
    return f"{BASE}{prefix}{board['path']}/{page_kind}.do"


def _fetch_board(session, board: dict, since: str) -> tuple[str, list[dict]]:
    last_error = None
    for prefix in PREFIXES:
        try:
            items: list[dict] = []
            for page in range(1, MAX_PAGES + 1):
                resp = get(session, _board_url(prefix, board, "list"), params={"multi_itm_seq": board["seq"], "page": page})
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                rows = parse_list(resp.text)
                if not rows:
                    if page == 1:
                        raise RuntimeError("목록 표를 찾지 못함 (사이트 구조 변경 또는 차단)")
                    break
                items.extend(rows)
                if all((r["date"] or "9999") < since for r in rows):
                    break
                time.sleep(0.5)
            return prefix, [r for r in items if (r["date"] or "9999") >= since]
        except Exception as e:
            last_error = e
            log.warning("SH %s (%s) 실패: %s", board["name"], prefix, e)
    raise RuntimeError(f"SH {board['name']} 게시판 읽기 실패: {last_error}")


def to_notice(row: dict, board: dict, detail: dict | None, url: str) -> dict:
    title = row["title"]
    kind, cat = classify(title, board["cat"])
    text = (detail or {}).get("text", "")
    sched = schedule.read(text, row["date"])
    name = re.sub(r"\s*\(\s*(?:\d{4}|\d{2})\s*[.\-]\s*\d{1,2}\s*[.\-]\s*\d{1,2}\s*\.?\s*(?:공고)?\s*\)\s*$", "", title)
    address = single_address(text)
    # 구: 집 주소 → 제목('신내의료안심주택' → 중랑구) → 본문에 나온 집 주소들
    gus = seoul_gus(title) or list(dict.fromkeys(filter(None, (seoul_gu(a) for a in home_addresses(text)))))
    gu = (seoul_gu(address) if address else None) or (gus[0] if gus else None)
    return {
        "id": f"sh:{board['key']}:{row['seq']}",
        "source": "SH",
        "sector": "공공",
        "region": "서울",
        "cat": cat,
        "kind": kind,
        "name": name,
        "address": address,
        "gu": gu,
        **({"gus": gus} if len(gus) > 1 else {}),
        "units": units_of(title) or units_of(text[:1500]),
        "dates": {k: v for k, v in {"notice": row["date"], **schedule.dates_of(sched)}.items() if v},
        "dateBasis": "본문" if sched.get("start") else "없음",
        **schedule.extras_of(sched),
        "moveIn": sched.get("moveIn"),
        "models": [],
        "priceMin": None,
        "priceMax": None,
        "tags": ["정정공고"] if re.search(r"정정|변경", title) else [],
        "targets": targets_of(title),
        "builder": None,
        "supplier": "SH공사" + (f" {row['dept']}" if row.get("dept") else ""),
        "tel": None,
        "url": url,
        "homepage": None,
        "files": (detail or {}).get("files", []),
    }


def collect(session) -> tuple[list[dict], list[str]]:
    since = (kst_today() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    out: list[dict] = []
    failed: list[str] = []
    for board in BOARDS:
        try:
            prefix, rows = _fetch_board(session, board, since)
        except Exception as e:
            log.error("%s", e)
            failed.append(board["key"])
            continue
        picked = [r for r in rows if is_recruitment(r["title"])]
        log.info("SH %s: 최근 %d건 중 모집공고 %d건", board["name"], len(rows), len(picked))
        for row in picked:
            url = f"{_board_url(prefix, board, 'view')}?multi_itm_seq={board['seq']}&seq={row['seq']}"
            detail = None
            try:
                resp = get(session, url)
                if resp.status_code == 200:
                    detail = parse_detail(resp.text)
            except Exception as e:
                log.warning("SH 상세 실패(%s): %s", row["seq"], e)
            out.append(to_notice(row, board, detail, url))
            time.sleep(0.5)
    if len(failed) == len(BOARDS):
        raise SourceError("SH 게시판을 하나도 읽지 못했습니다")
    return drop_reposts(out), failed

