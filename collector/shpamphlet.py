"""SH 전자팸플릿에서 단지별·타입별 평면도 떼어 오기 (SH주택정보에 세대 도면이 없는 단지용).

SH 누리집의 '전자팸플릿' 게시판에는 새 단지마다, 또는 한 차수의 여러 단지를 묶은 PDF 가 올라온다.
게시판 제목과 파일 내용이 다른 글도 있어서 제목만 믿지 않는다. 파일 안에서
① 단지 이름 ② 타입 이름표(큰 글씨 '59A') ③ 전용면적(59.98㎡)이 맞아떨어져야 그 단지의 평면도로 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from bs4 import BeautifulSoup

from . import planpage, plans
from .common import SourceError, clean, get, kst_today, log, make_session
from .shhouse import is_weak, name_key

BOARD = "https://www.i-sh.co.kr/app/lay2/program/S48T582C583/www/brd/m_134/list.do"
FILE = "https://www.i-sh.co.kr/app/com/file/innoFD.do?brdId=JI1901&seq={}&fileTp=&fileSeq={}"
VERSION = 3
LIST_SECONDS = 150      # 게시판 목록을 훑는 최대 시간 (못 본 쪽은 다음 실행에서)
RUN_SECONDS = 12 * 60   # 한 번 실행에서 팸플릿 전체에 쓰는 최대 시간
HARD_SECONDS = 400      # 팸플릿 하나에 쓰는 최대 시간 (글자를 모두 그림에서 읽어야 하는 100쪽짜리가 2~3분)
WORKERS = 2             # SH 서버에 부담을 주지 않게 둘씩만
MAX_PDFS = 3            # 단지 하나에 열어 볼 팸플릿 수
MAX_OCR_VIEWS = 110
MAX_BYTES = 150_000_000
DPI = 140               # 저장할 그림


# ---- 게시판 목록 --------------------------------------------------------------

_DOWN_LIST = re.compile(r"initParam\.downList\s*=\s*(\[.*?\]);", re.S)


def parse_board(html: str) -> list[list[str]]:
    """[[글번호, 파일번호, 날짜, 제목]] (파일이 있는 글만)."""
    m = _DOWN_LIST.search(html)
    try:
        files = json.loads(m.group(1)) if m else []
    except ValueError:
        files = []
    out = []
    for tr in BeautifulSoup(html, "html.parser").select("#listTb tbody tr"):
        a = tr.select_one("a.ellipsis")
        n = re.search(r"existFile\('(\d+)'\)", (a.get("onclick") if a else "") or "")
        file = files[int(n.group(1))] if n and int(n.group(1)) < len(files) else None
        if file and file.get("seq") and file.get("fileSeq"):
            day = next((d.group(0) for td in tr.select("td.num") if (d := re.search(r"20\d\d-\d\d-\d\d", td.get_text()))), "")
            out.append([str(file["seq"]), str(file["fileSeq"]), day, clean(a.get_text(" "))])
    return out


def refresh_board(session, path: Path) -> list[list[str]]:
    """팸플릿 목록. 처음 한 번만 끝까지 읽고, 그다음부터는 새 글이 있는 앞쪽만 읽는다."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        known, full = {r[0]: r for r in saved["rows"]}, bool(saved.get("full"))
    except (OSError, ValueError, KeyError):
        known, full = {}, False
    until, page = time.monotonic() + LIST_SECONDS, 1
    while time.monotonic() < until and page <= 90:
        try:
            rows = parse_board(get(session, f"{BOARD}?page={page}&multi_itm_seq=0", attempts=3, timeout=30).text)
        except SourceError as e:
            log.info("SH 전자팸플릿 목록 %d쪽을 못 읽음: %s", page, str(e)[:100])
            break
        fresh = [r for r in rows if r[0] not in known]
        known.update({r[0]: r for r in rows})
        if not rows:
            full = page > 1
            break
        if full and not fresh:
            break
        page += 1
        time.sleep(0.4)
    rows = sorted(known.values(), key=lambda r: (r[2], int(r[0])), reverse=True)
    if rows:
        path.write_text(json.dumps({"full": full, "rows": rows}, ensure_ascii=False, indent=0), encoding="utf-8")
    return rows


# ---- 단지 ↔ 팸플릿 제목 -------------------------------------------------------

def title_keys(title: str) -> list[str]:
    """제목에 적힌 단지 이름들: '신내2지구(신내데시앙(장기전세))' → ['신내2지구', '신내데시앙']."""
    parts = re.split(r"[()\[\],]", title)
    parts += [f"{m.group(1)}{m.group(2)}" for p in parts if (m := re.match(r"\s*(\S+지구)\s+\S.*?(\d+)\s*단지", p))]  # 쪽에는 '신정3지구 1단지'로만 적힌다
    keys = [k for p in parts if len(k := name_key(p)) >= 3 and not _GENERIC.fullmatch(k)]
    return list(dict.fromkeys(keys))


def site_keys(names: list[str]) -> list[str]:
    """단지 하나(또는 묶음)의 이름들. 지번이 이름인 단지는 괄호 속 지번도: '초행지붕-미아-2(미아동 791-1614)'."""
    out = []
    for name in names:
        lots = [name_key(x) for x in re.findall(r"\(([^)]*\d-?\d*)\)", name) if re.search(r"[가-힣]\d*가?동?\S*\s+\d+-?\d*$", x)]
        bare = re.sub(r"(?:오피스텔|도시형생활주택|아파트)$", "", name_key(name))
        out += [k for k in [name_key(name), *lots, *([bare] if len(bare) >= 4 else [])] if len(k) >= 3 and k not in out]
    return out


# 서울 법정동. 이름 앞에 붙은 동네('상도 두산위브트레지움')가 그 단지의 구와 맞는지 볼 때 쓴다
_DONGS = {gu: set(names.split()) for gu, names in {
    "강남구": "역삼 개포 청담 삼성 대치 신사 논현 압구정 세곡 자곡 율현 일원 수서 도곡",
    "강동구": "명일 고덕 상일 길 둔촌 암사 성내 천호 강일", "강북구": "미아 번 수유 우이",
    "강서구": "염창 등촌 화곡 가양 마곡 내발산 외발산 발산 공항 방화 개화", "관악구": "봉천 신림 남현",
    "광진구": "중곡 능 구의 광장 자양 화양 군자", "구로구": "신도림 구로 가리봉 고척 개봉 오류 궁 온수 천왕 항",
    "금천구": "가산 독산 시흥", "노원구": "월계 공릉 하계 상계 중계", "도봉구": "쌍문 방학 창 도봉",
    "동대문구": "신설 용두 제기 전농 답십리 장안 청량리 회기 휘경 이문", "동작구": "노량진 상도 본 흑석 동작 사당 대방 신대방",
    "마포구": "아현 공덕 신공덕 도화 용강 마포 대흥 염리 노고산 신수 현석 창전 상수 하중 신정 서교 동교 합정 망원 연남 성산 중 상암",
    "서대문구": "충정로 합 미근 냉천 천연 영천 현저 북아현 홍제 대현 대신 신촌 봉원 창천 연희 홍은 북가좌 남가좌 가좌",
    "서초구": "방배 양재 우면 원지 잠원 반포 서초 내곡 염곡 신원", "성동구": "왕십리 상왕십리 하왕십리 홍익 도선 마장 사근 행당 응봉 금호 옥수 성수 송정 용답",
    "성북구": "성북 돈암 동소문 삼선 동선 안암 보문 정릉 길음 종암 월곡 하월곡 상월곡 장위 석관",
    "송파구": "잠실 신천 풍납 송파 석촌 삼전 가락 문정 장지 방이 오금 거여 마천 위례", "양천구": "신정 목 신월",
    "영등포구": "영등포 여의도 당산 도림 문래 양평 신길 대림", "용산구": "후암 용산 갈월 남영 동자 서계 청파 원효로 효창 용문 한강로 이촌 이태원 한남 서빙고 동빙고 보광",
    "은평구": "수색 녹번 불광 갈현 구산 대조 응암 역촌 신사 증산 진관", "종로구": "종로 사직 신문로 창신 숭인 평창 부암 홍지 신영 무악 교남 명륜 혜화 동숭 이화",
    "중구": "신당 흥인 무학 황학 중림 만리 을지로 남대문로 충무로 장충 묵정 필", "중랑구": "면목 상봉 중화 묵 망우 신내"}.items()}
_GENERIC = re.compile(r"(?:제?\d+(?:-\d+)?차|\d{4}년|상반기|하반기|장기전세(?:주택)?2?|시프트|행복주택|국민임대(?:주택)?|공공임대|미리내집|서울리츠(?:\d호)?|서울시|재건축|재개발|매입형?|신규|공급|주택|단지|전자|팸플릿|팜플렛|합본|아파트|및|\d{1,2})+")


def _area_word(word: str, gu: str | None) -> bool | None:
    """이름 앞뒤에 붙은 말이 동네·지구 이름인지: 이 단지의 구와 맞으면 True, 다른 구의 동네면 False, 동네 이름이 아니면 None."""
    if re.fullmatch(r"\S*(?:지구|구역|블록|BL)\d*", word, re.I):
        return True
    bare = re.sub(r"\d*(?:동|구|역)?\d*가?$", "", word) or word
    owners = {g for g, names in _DONGS.items() if bare in names or len(g) > 2 and bare == g[:-1]}
    return None if not owners else gu is None or gu in owners


def is_alias(name: str, key: str, gu: str | None) -> bool:
    """같은 구의 동네 이름이 앞에 붙었을 뿐 같은 단지인지: '묵동e편한세상화랑대' = 중랑구의 'e편한세상화랑대'."""
    return name == key or len(key) >= 4 and name.endswith(key) and _area_word(name[:-len(key)], gu) is True


def _lot_typo(name: str, key: str) -> bool:
    """제목에 지번 숫자 하나를 빠뜨린 것: '미아동15-29' = '미아동 159-29'. 쪽에 맞는 지번이 적혀 있는지는 따로 본다."""
    a, b = re.fullmatch(r"([가-힣]+동)(\d{3,})", name), re.fullmatch(r"([가-힣]+동)(\d{4,})", key)
    return bool(a and b and a.group(1) == b.group(1)) and a.group(2) in {b.group(2)[:i] + b.group(2)[i + 1:] for i in range(len(b.group(2)))}


def place_in(title: str, key: str, gu: str | None) -> tuple[int, bool]:
    """(제목에 이 단지가 있는지: 3 이름 그대로 · 2 앞에 같은 구의 동네 이름이 붙음 · 0 없음, 이 단지만 실린 팸플릿인지).

    '개봉푸르지오 중계한화꿈에그린 방배롯데캐슬아르떼(장기전세)' 처럼 쉼표 없이 여러 단지를 적은 제목이 있다 → 남는 말이 있으면 한 단지로 보지 않는다.
    """
    best = (0, False)
    for part in re.split(r"[()\[\],]", title):
        words = part.split()
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                token = name_key("".join(words[i:j]))
                if not token.endswith(key) and not _lot_typo(token, key):
                    continue
                if j < len(words) and re.match(r"제?\d+(?:-\d+)?(?:차|단지)", words[j]):
                    continue  # '래미안 그레이튼 2차' 는 '래미안 그레이튼' 이 아니다
                score = 3 if token == key else 2 if is_alias(token, key, gu) or _lot_typo(token, key) else 0
                rest = [w for w in words[:i] + words[j:] if not _GENERIC.fullmatch(w)]
                areas = [_area_word(w, gu) for w in rest]
                if not score or False in areas:  # '서초두산위브트레지움' 은 동작구 단지가, '신반포자이' 는 반포자이가 아니다
                    continue
                best = max(best, (score, "," not in title and None not in areas))
    return best


_KIND = {"미리내집": re.compile(r"장기전세주택\s*2|미리내"), "장기전세": re.compile(r"장기전세(?!주택\s*2)|시프트"), "행복주택": re.compile(r"행복주택")}


SHIFTED = "2015-03-01"  # 이날까지 한꺼번에 올린 옛 글들은 파일이 한 칸씩 밀려 있다: '래미안 그레이튼' 의 파일이 다음 글(온수 힐스테이트)에 있다


def next_post(rows: list[list[str]], row: list[str]) -> list[str] | None:
    """옛 글이면 바로 다음 글 (제목의 파일이 거기 올라가 있을 수 있다)."""
    later = [r for r in rows if r[2] <= SHIFTED and int(r[0]) > int(row[0])] if row[2] <= SHIFTED else []
    return min(later, key=lambda r: int(r[0]), default=None)


def pick_files(rows: list[list[str]], keys: list[str], gu: str | None, kind: str | None) -> list[list[str]]:
    """이 단지가 실린 팸플릿을 믿을 만한 차례로. 같은 공급유형, 그다음 최근 것."""
    ranked = []
    for row in rows:
        score = max((place_in(row[3], k, gu)[0] for k in keys), default=0)
        if score:
            same = bool(_KIND.get(kind or "") and _KIND[kind].search(row[3]))
            ranked.append(((score, same, row[2]), row))
    return [row for _, row in sorted(ranked, key=lambda x: x[0], reverse=True)][:MAX_PDFS]


# ---- 팸플릿에서 단지 이름 찾기 -------------------------------------------------

class Body:
    """쪽에 적힌 글을 빈칸 없이 이어 붙인 것. 낱말이 끊기는 자리(gaps)는 따로 기억한다."""

    def __init__(self, text: str):
        text = re.sub(r"[0-9a-z이]\s*(?=편\s*한\s*세\s*상)", "e", text.lower())  # 그림에서는 'e' 가 '6' 으로도 읽힌다
        text = text.replace("에스케이뷰", "sk뷰").replace("레미안", "래미안")
        words = self._once([w for w in re.split(r"[\W_]+", text) if w])
        self.text, self.gaps, at = "".join(words), set(), 0
        for w in words:
            at += len(w)
            self.gaps.add(at)

    @staticmethod
    def _once(words: list[str]) -> list[str]:
        """그림에서 읽다가 거듭 읽힌 토막을 하나로: '힐스테이 트 장승 트 장승 배기역' → '힐스테이 트 장승 배기역'."""
        out: list[str] = []
        for w in words:
            out.append(w)
            for n in (1, 2, 3):
                if out[-n:] == out[-2 * n:-n] and re.fullmatch(r"[가-힣]{3,}", "".join(out[-n:])):
                    del out[-n:]
                    break
        return out

    def has(self, key: str) -> bool:
        """이 단지 이름이 적혀 있는지. 긴 이름은 한두 글자 오타·오독을 봐주되 숫자는 똑같아야 하고, 'N차'·'N단지'가 더 붙으면 다른 단지다."""
        if key.endswith("동행복주택"):  # '신정동 행복주택' 과 '신월동 행복주택' 은 한 글자 차이
            return key in self.text
        if (m := re.fullmatch(r"([가-힣]{2,})[a-z]{2,}([가-힣]+)", key)) and re.search(rf"{m.group(1)}\D{{1,2}}{m.group(2)}", self.text):
            return True  # 한글 사이의 영문자는 자주 한글로 잘못 읽힌다: '청계SK뷰' → '청계아뷰'
        n, wrong = len(key), 2 if len(key) >= 9 else 1 if len(key) >= 5 else 0
        for i in range(len(self.text) - n + 1):
            part = self.text[i:i + n]
            if part != key and (sum(x != y for x, y in zip(part, key)) > wrong or re.findall(r"\d", part) != re.findall(r"\d", key)):
                continue
            rest, cut = self.text[i + n:i + n + 4], i + n in self.gaps
            if key[-1].isdigit() and rest[:1].isdigit() and not cut or re.match(r"\d{1,2}(?:차|단지)|s(?![a-z])", rest):
                continue
            return True
        return False


def owner(bodies: list[Body], groups: list[list[str]], others: list[str]) -> list[str]:
    """평면도 쪽에 단지 이름이 없는 팸플릿은 어느 단지의 것인지: 이름이 가장 여러 쪽에 나오는 단지. 다른 단지와 비기면 모르는 것으로 한다."""
    counts = [sum(any(b.has(k) for k in names) for b in bodies) for names in groups]
    if not counts or not max(counts) or counts.count(max(counts)) > 1:
        return []
    mine = groups[counts.index(max(counts))]
    rival = max((sum(o in b.text for b in bodies) for o in others if not any(o in k or k in o for k in mine)), default=0)
    return list(mine) if max(counts) > rival else []


def by_section(flow: list[dict], title: str) -> None:
    """여러 단지를 묶은 팸플릿은 '단지 소개 몇 쪽 → 평면도 몇 쪽'이 되풀이된다. 이름이 안 적힌 평면도 쪽은, 이어진 평면도 쪽들과
    그 바로 앞 쪽에 제목의 단지가 하나만 나오고 앞 소개 쪽의 세대수 표에 그 타입이 있을 때만 그 단지로 본다.

    flow: 쪽 차례대로 {page, text, keys, view(평면도 쪽이면)}. view["keys"] 를 채운다.
    """
    sites = [set(title_keys(part)) for part in title.split(",")]
    i = 0
    while i < len(flow):
        intro, drawn = [], []
        while i < len(flow) and not flow[i]["view"]:
            intro.append(flow[i])
            i += 1
        while i < len(flow) and flow[i]["view"]:
            drawn.append(flow[i])
            i += 1
        near = [x for x in intro if drawn and x["page"] >= drawn[0]["page"] - 1]
        keys = {k for x in near + drawn for k in x["keys"]}
        if sum(bool(keys & names) for names in sites) != 1:
            continue
        table = set(re.findall(r"(?<![\d.,])(\d{2,3})\s*[A-Z]{0,2}\d?\s*(?:㎡|m²|m2)", " ".join(x["text"] for x in intro)))
        for x in drawn:
            if not x["view"]["keys"] and x["view"]["type"] in table:
                x["view"]["keys"] = sorted(keys)


def _job(job: dict) -> dict:
    """팸플릿 하나를 열어 [{page, side, type, label, weak, keys, url?}] 를 만든다. 원하는 단지·타입의 쪽만 그림으로 저장한다."""
    import pymupdf
    resp = get(make_session(), job["url"], attempts=3, timeout=90)
    if len(resp.content) > MAX_BYTES or not resp.content[:1024].lstrip().startswith(b"%PDF"):
        return {"views": [], "note": "PDF 가 아니거나 너무 큼"}
    doc, stem = pymupdf.open(stream=resp.content, filetype="pdf"), hashlib.sha1(job["url"].encode()).hexdigest()[:12]
    found, bodies, named, flow, reads = [], [], {}, [], 0
    for page in doc:
        for side, clip in enumerate(planpage.sides(page)):
            hit, text, read = planpage.read_view(page, clip, reads < MAX_OCR_VIEWS)
            reads += read
            bodies.append(Body(text))
            keys = [k for k in job["keys"] if bodies[-1].has(k)]
            # '반포르엘' 은 '신반포르엘' 쪽에도 들어 있다 → 더 긴 이름이 맞으면 그쪽
            named[page.number + 1, side] = [k for k in keys if not any(k != o and k in o for o in keys)]
            if hit:
                titled = bool(re.search(r"장기전세주택|행복주택|국민임대주택", bodies[-1].text))
                found.append({"page": page.number + 1, "side": side, **hit, "keys": named[page.number + 1, side], "clip": tuple(clip), "titled": titled})
            flow.append({"page": page.number + 1, "text": text, "keys": named[page.number + 1, side], "view": found[-1] if hit else None})
    for v in found:  # 펼친 두 쪽은 한쪽에만 단지 이름을 적는다. 이 쪽에 다른 제목이 있으면 이어받지 않는다
        if not v["keys"] and not v.pop("titled"):
            v["keys"] = named.get((v["page"], 1 - v["side"]), [])
        v.pop("titled", None)
    if not job["sole"]:
        by_section(flow, job["title"])
    # 한 단지만 실린 팸플릿이면 이름이 안 읽힌 쪽도 그 단지. 파일을 잘못 올린 글이 있어서 제목이 아니라 파일에 적힌 이름으로 정한다
    seen = {k for v in found for k in v["keys"]}
    sole = next((names for names in job["sole"] if seen & set(names)), None) if seen else owner(bodies, job["sole"], job["others"])
    for v in found:
        v["keys"] = v["keys"] or list(sole or [])
    for v in found:
        clip = v.pop("clip")
        if any(k in v["keys"] and v["type"] in numbers for k, numbers in job["want"].items()):
            path = Path(job["dir"]) / f"sh-{stem}-p{v['page']}{'ab'[v['side']] if v['side'] or len(planpage.sides(doc[v['page'] - 1])) > 1 else ''}.webp"
            plans.save_webp(planpage.render(doc[v["page"] - 1], DPI, pymupdf.Rect(clip)), path)
            v["url"] = f"plans/{path.name}"
    return {"views": found, "note": f"{doc.page_count}쪽" + (f", 글자 읽기 {reads}쪽" if reads else "")}


# ---- 공고에 붙이기 -------------------------------------------------------------

class Reader:
    """팸플릿을 열어 본 결과(index)와 이번에 물어볼 것(todo). 한 번 읽은 팸플릿은 새 단지·주택형을 물을 때만 다시 연다."""

    def __init__(self, plans_dir: Path, rows: list[list[str]]):
        self.dir, self.path = plans_dir, plans_dir / "sh_index.json"
        self.known = sorted({k for r in rows for k in title_keys(r[3]) if len(k) >= 5})
        self.until = time.monotonic() + RUN_SECONDS
        self.todo: dict[str, dict] = {}
        try:
            self.index = {u: e for u, e in json.loads(self.path.read_text(encoding="utf-8")).items() if e.get("v") == VERSION}
        except (OSError, ValueError):
            self.index = {}

    def ask(self, post: list[str], wish: dict) -> str:
        """이 글의 파일에서 찾을 것: wish = {title_names, names, numbers, single}. 파일 주소를 돌려준다."""
        url = FILE.format(post[0], post[1])
        job = self.todo.setdefault(url, {"url": url, "title": post[3], "want": {}, "keys": set(title_keys(post[3])), "sole": {}, "dir": str(self.dir.resolve())})
        for name in wish["names"]:
            job["want"].setdefault(name, set()).update(wish["numbers"])
        job["keys"].update(wish["names"])
        if wish["single"]:
            job["sole"].setdefault(tuple(wish["title_names"]), set()).update(wish["names"])
        return url

    def run(self) -> None:
        jobs = []
        for url, job in self.todo.items():
            asked = self.index.get(url, {}).get("asked") or {}
            if any(set(numbers) - set(asked.get(name) or []) for name, numbers in job["want"].items()):
                want = {k: sorted(set(n) | set(asked.get(k) or [])) for k, n in job["want"].items()}
                jobs.append({**job, "want": want, "keys": sorted(job["keys"]), "sole": [sorted(names) for names in job["sole"].values()], "others": self.known})
        jobs.sort(key=lambda j: -len(j["want"]))  # 여러 단지가 기다리는 팸플릿부터
        today, left = kst_today().isoformat(), 0
        for job, got, error in plans.run_jobs("collector.shpamphlet", jobs, workers=WORKERS, each=HARD_SECONDS, total=max(0, self.until - time.monotonic())):
            if got is None:
                left += not error
                if error:
                    log.warning("SH 팸플릿 읽기 실패(%s): %s", job["title"][:40], error)
                continue
            self.index[job["url"]] = {"v": VERSION, "title": job["title"], "checked": today, "asked": job["want"], "views": got["views"]}
            log.info("SH 팸플릿: %s (%s) → %s", job["title"][:50], got["note"], [f"{v['label']}{'*' if v.get('url') else ''}" for v in got["views"]][:24])
        if left:
            log.info("SH 팸플릿 %d개는 다음 실행에서 봅니다", left)

    def views(self, url: str, names: set[str]) -> list[dict]:
        return [v for v in (self.index.get(url) or {}).get("views") or [] if names & set(v["keys"])]

    def save(self) -> None:
        """이번에 쓰이지 않은 팸플릿의 기록과 그림은 지운다."""
        self.index = {u: e for u, e in self.index.items() if u in self.todo}
        used = {Path(v["url"]).name for e in self.index.values() for v in e["views"] if v.get("url")}
        for path in self.dir.glob("sh-*.webp"):
            if path.name not in used:
                path.unlink()
        self.path.write_text(json.dumps(self.index, ensure_ascii=False, indent=0), encoding="utf-8")


def _wish(m: dict, title: str, gu: str | None) -> dict:
    """이 단지(m)를 이 제목의 팸플릿에서 찾을 때 볼 이름들과 주택형 숫자."""
    title_names = title_keys(title)
    hits = {k: place_in(title, k, gu) for k in m["keys"]}
    single = any(score and alone for score, alone in hits.values())
    names = {k for k, (score, _) in hits.items() if score}
    # 쪽에는 제목에 함께 적힌 다른 이름만 있기도 하다: '신내2지구(신내데시앙)', '…, 서초선포레(내곡도시형생활주택), …'
    for part in [title] if single else title.split(","):
        part_names = title_keys(part)
        if single or any(is_alias(n, k, gu) for n in part_names for k in m["keys"]):
            names.update(part_names)
    # 묶음 팸플릿의 쪽에는 '신정동 행복주택' 으로만 적히기도 한다 (제목의 '신정파크샤인')
    names |= {f"{dong}동행복주택" for dong in _DONGS.get(gu or "", ()) if sum(n.startswith(dong) for n in title_names) == 1 and any(n.startswith(dong) for n in names)}
    return {"title_names": title_names, "names": names, "numbers": {re.match(r"\d+", t).group(0) for t in m["types"]}, "single": single}


def attach(missing: list[dict], docs_dir: Path) -> None:
    """missing: [{item, site, names, types}] — SH주택정보에서 평면도를 못 찾은 단지·주택형."""
    if not missing:  # 앞 단계가 실패했을 때 모아 둔 그림을 지우지 않는다
        return
    try:
        import pymupdf  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as e:
        log.warning("%s 가 없어 SH 전자팸플릿을 건너뜁니다", e.name)
        return
    plans_dir = docs_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    rows = refresh_board(make_session(), docs_dir / "data" / "sh_pamphlets.json")
    reader, old = Reader(plans_dir, rows), []
    for m in missing:
        m["keys"], m["pages"] = site_keys(m["names"]), {}  # pages: 팸플릿 주소 → 이 단지의 쪽에 적혀 있을 이름들
        gu = next((s.get("gu") for s in m["item"].get("sites") or [] if s["name"] == m["site"]), None)
        for row in pick_files(rows, m["keys"], gu, m["item"].get("kind")):
            wish = _wish(m, row[3], gu)
            url = reader.ask(row, wish)
            m["pages"][url] = wish["names"]
            if wish["single"] and (after := next_post(rows, row)):
                old.append((m, url, after, wish))
    reader.run()
    again = [(m, after, wish) for m, url, after, wish in old if url in reader.index and not reader.views(url, wish["names"])]
    for m, after, wish in again:  # 제목과 다른 단지의 파일이었다 → 밀려 올라간 다음 글에서
        m["pages"].setdefault(reader.ask(after, wish), set()).update(wish["names"])
    if again:
        reader.run()

    found = 0
    for m in missing:
        models = [x for x in m["item"].get("models") or [] if x.get("site") == m["site"] and x["type"] in m["types"]]
        lacking = {(x["type"], is_weak(x)) for x in models}
        for url, names in m["pages"].items():
            shots = []
            for v in reader.views(url, names):
                fits = [t for t, weak in lacking if v.get("url") and weak == v["weak"] and re.match(r"\d+", t).group(0) == v["type"]]
                if fits:
                    shots.append({"url": v["url"], "types": sorted(set(fits)), "site": m["site"], "label": v["label"], "src": "SH 팸플릿", "page": v["page"], "from": url})
            plans.add(m["item"], shots)
            done = {t for s in shots for t in s["types"]}
            found += len(done)
            lacking = {(t, w) for t, w in lacking if t not in done}
            if not lacking:
                break
    log.info("SH 팸플릿: 평면도 못 찾은 단지 %d곳 가운데 주택형 %d개를 채움", len(missing), found)
    reader.save()


if __name__ == "__main__":
    plans.serve(_job)
