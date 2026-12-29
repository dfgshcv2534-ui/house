"""SH 전자팸플릿에서 단지별·타입별 평면도 떼어 오기 (SH주택정보에 세대 도면이 없는 단지용).

SH 누리집의 '전자팸플릿' 게시판에는 새 단지마다, 또는 한 차수의 여러 단지를 묶은 PDF 가 올라온다.
게시판 제목과 파일 내용이 다른 글도 있어서 제목만 믿지 않는다. 파일 안에서
① 단지 이름 ② 타입 이름표(큰 글씨 '59A') ③ 전용면적(59.98㎡)이 맞아떨어져야 그 단지의 평면도로 쓴다.

옛 팸플릿은 지금 이름('마곡엠밸리2단지') 대신 지구 이름과 번호('마곡지구 2단지')로 올라가 있다 → LOTS 로 이어 준다.
공고의 전용면적과 소수 둘째 자리까지 같은 평면도가 있으면 그것만 쓴다 (같은 59㎡ 라도 59A 는 59.79㎡, 59B3 은 59.83㎡).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path

from bs4 import BeautifulSoup

from . import planpage, plans
from .common import SourceError, clean, get, kst_today, log, make_session
from .shhouse import is_weak, name_key

BOARD = "https://www.i-sh.co.kr/app/lay2/program/S48T582C583/www/brd/m_134/list.do"
FILE = "https://www.i-sh.co.kr/app/com/file/innoFD.do?brdId=JI1901&seq={}&fileTp=&fileSeq={}"
VERSION = 4
LIST_SECONDS = 150      # 게시판 목록을 훑는 최대 시간 (못 본 쪽은 다음 실행에서)
RUN_SECONDS = 12 * 60   # 한 번 실행에서 팸플릿 전체에 쓰는 최대 시간
HARD_SECONDS = 400      # 팸플릿 하나에 쓰는 최대 시간 (글자를 모두 그림에서 읽어야 하는 100쪽짜리가 2~3분)
WORKERS = 2             # SH 서버에 부담을 주지 않게 둘씩만
MAX_PDFS = 3            # 단지 하나에 열어 볼 팸플릿 수 (앞의 것에서 다 찾으면 뒤의 것은 열지 않는다)
MAX_SHOTS = 14          # 여러 단지를 한 줄로 모집하는 공고에서 주택형 하나에 붙이는 평면도 수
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
            out.append([str(file["seq"]), str(file["fileSeq"]), day, bare_title(a.get_text(" "))])
    return out


def bare_title(text: str) -> str:
    """새 글 제목 앞에는 'NEW' 표시가 붙어 있다."""
    return re.sub(r"^NEW\s+", "", clean(text) or "")


def refresh_board(session, path: Path) -> list[list[str]]:
    """팸플릿 목록. 처음 한 번만 끝까지 읽고, 그다음부터는 새 글이 있는 앞쪽만 읽는다."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        known, full = {r[0]: [*r[:3], bare_title(r[3])] for r in saved["rows"]}, bool(saved.get("full"))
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
        out += [k for k in [name_key(name), *lots, *([bare] if len(bare) >= 4 else []), OLD_NAMES.get(name_key(name), "")] if len(k) >= 3 and k not in out]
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


# ---- 지금 이름 ↔ 옛 이름 --------------------------------------------------------

LOTS = [  # 지금 이름 → 지구. 단지 번호는 그대로다
    (r"마곡엠밸리(\d+)", "마곡"), (r"서초포레스타(\d)", "내곡"), (r"신내우디안([12])", "신내3"), (r"천왕연지타운(\d)", "천왕2"),
    (r"세곡2(?:지구)?(\d)", "세곡2"), (r"송파파크데일(\d)", "마천")]
LOT_NAMES = {  # 번호 없이 새 이름이 붙은 단지. 은평뉴타운은 블록 번호로 올라가 있다 (SH주택정보의 '마고정3-1단지 (은평2-11)')
    "서초더샵포레": ("내곡", "1"), "신내데시앙포레": ("신내3", "2"), "래미안포레": ("세곡2", "3"), "강남한양수자인": ("세곡2", "4"),
    "마고정31": ("은평2", "11"), "마고정32": ("은평2", "3"), "마고정33": ("은평2", "2"), "박석고개11": ("은평2", "12"), "박석고개13": ("은평2", "1"),
    "우물골21": ("은평2", "4"), "우물골22": ("은평2", "5"), "폭포동41": ("은평3", "10")}
OLD_NAMES = {  # 재건축 장기전세 팸플릿에는 예전 아파트 이름이 적혀 있다
    "래미안대치팰리스": "대치청실", "역삼자이": "개나리6", "래미안도곡카운티": "도곡진달래", "정릉라온유": "정통라온유"}
_NO = r"\d{1,2}(?:\s?-\s?\d)?"
_LIST = rf"{_NO}(?:\s*[,.~·ㆍ•&]\s*{_NO})+"  # '1.2.3', '8, 10-1, 11', '1~7.14.15'
_LOT_TITLE = re.compile(rf"(마곡|내곡|세곡2|신내3|천왕2|마천)(?:지구|-(?=\d)|(?=\d))\s*\(?\s*({_LIST}|{_NO})?")
_ON_PAGE = {d: re.compile(r"\s*".join(d) + r"\s*지\s*구") for d in ("마곡", "내곡", "세곡2", "신내3", "천왕2", "마천")}


def lot_of(name: str) -> str | None:
    """단지의 지금 이름 → 팸플릿의 지구·번호: '마곡엠밸리 2단지' → '마곡지구2'."""
    key = name_key(name)
    if key in LOT_NAMES:
        return "{}지구{}".format(*LOT_NAMES[key])
    return next((f"{district}지구{m.group(1)}" for pattern, district in LOTS if (m := re.fullmatch(pattern, key))), None)


def _numbers(text: str) -> set[str]:
    """'1~7.14.15' → 1…7, 14, 15. '10-1' 은 10단지의 1블록이라 10 으로 본다."""
    out = set()
    for piece in re.split(r"[,.·ㆍ•&]", re.sub(r"\s", "", text)):
        ends = [x.split("-")[0] for x in piece.split("~") if x]
        out |= {str(n) for n in range(int(ends[0]), int(ends[-1]) + 1)} if ends and int(ends[-1]) - int(ends[0]) < 20 else set()
    return out


def lots_in(title: str) -> dict[str, set[str]]:
    """제목에 적힌 지구와 단지 번호: '마곡지구1.2.3단지(장기전세)' → {'마곡지구': {'1', '2', '3'}}. 번호가 없으면 빈 집합(모든 단지)."""
    if re.search(r"상가|업무시설|비주거|도시형", title):
        return {}
    if "은평" in title:  # '은평뉴타운 마고정(2지구 3단지 동부센트레빌)3단지(2_11BL)' 은 2지구 11블록
        m = re.search(r"\((\d)\s*[-_]\s*(\d+)\s*BL\)", title) or re.search(r"뉴타운\s*(\d)\s*지구\s*(\d+)\s*단지", title)
        return {f"은평{m.group(1)}지구": {m.group(2)}} if m else {}
    out: dict[str, set[str]] = {}
    for m in _LOT_TITLE.finditer(title):
        out.setdefault(f"{m.group(1)}지구", set()).update(_numbers(m.group(2)) if m.group(2) else ())
    return out


def lot_on(text: str) -> tuple[str | None, str | None]:
    """쪽에 적힌 (지구, 단지 번호). '마곡지구 4,5,6,7,15단지' 처럼 늘어놓은 것은 팸플릿 전체를 가리키는 머리글이라 뺀다. 번호가 여럿이면 '?'."""
    alone = re.sub(rf"{_LIST}\s*단\s*지", " ", text)
    numbers = {re.sub(r"\s", "", n).split("-")[0] for n in re.findall(rf"(?<![\d.,~·-])({_NO})\s*단\s*지", alone)}
    places = [d for d, pattern in _ON_PAGE.items() if pattern.search(text)]
    return f"{places[0]}지구" if len(places) == 1 else None, numbers.pop() if len(numbers) == 1 else "?" if numbers else None


def by_lot(flow: list[dict], title: str) -> list[str | None]:
    """쪽(면)마다 어느 단지의 것인지 ['마곡지구2', …]. 번호는 '2단지 조감도 → 2단지 평면도 몇 쪽 → 3단지 조감도 …' 처럼 한 번 나오면 다음 번호가 나올 때까지 이어진다.

    flow: 면 차례대로 {page, text, view(평면도 면이면)}.
    """
    titled = lots_in(title)
    only = next(iter(titled)) if len(titled) == 1 else None
    seen, out, place, number = [lot_on(x["text"]) for x in flow], [], only, None
    if only and len(titled[only]) == 1:  # 한 단지만 실린 팸플릿
        number = next(iter(titled[only]))
        return [f"{only}{number}" if d in (None, only) else None for d, _ in seen]
    for i, (d, n) in enumerate(seen):
        if n is None and i + 1 < len(flow) and flow[i + 1]["page"] == flow[i]["page"] and flow[i + 1]["view"] and seen[i + 1][1] not in (None, "?"):
            d, n = d or seen[i + 1][0], seen[i + 1][1]  # 펼친 두 쪽은 오른쪽에만 이름을 적기도 한다
        place, number = d or place, n or number
        out.append(f"{place}{number}" if place and number not in (None, "?") else None)
    return out


# ---- 청년안심주택: 지번으로 찾기 ----------------------------------------------------

_YOUTH = re.compile(r"청년\s*안심\s*주택|역세권\s*청년\s*주택")
_PLACE = re.compile(r"([가-힣]+구)\s*([가-힣]+\s?\d*(?:동|가))\s*(\d+(?:-\d+)?)(?![\d,.㎡])")
_COVER = re.compile(r"(?:지역|단지)\s*조\s*감\s*도")


def places_in(text: str | None) -> set[str]:
    """글에 적힌 서울 지번들: '은평구 불광동 302-13' → {'은평구불광동302-13'}."""
    return {re.sub(r"\s", "", "".join(m)) for m in _PLACE.findall(text or "")}


def youth_names(title: str) -> list[str] | None:
    """청년안심주택 팸플릿 제목에 적힌 단지들: '2024년 1차 청년안심주택(공공임대) 재공급 단지 (BX201, 구산)' → ['bx201', '구산']. 청년안심주택이 아니면 None."""
    if not _YOUTH.search(title) or "민간임대" in title:
        return None
    return [k for p in re.split(r"[()\[\],]", _YOUTH.sub(" ", title)) if len(k := name_key(p)) >= 2 and not _GENERIC.fullmatch(k)]


def youth_files(rows: list[list[str]], key: str, place: str, gu: str | None) -> list[tuple[list[str], bool]]:
    """이 단지를 찾아볼 청년안심주택 팸플릿 [(글, 이 단지만 실렸는지)]. 묶음의 제목에는 이름을 줄여 적거나('이니티움', '옥산', '사당동 1044-1') 바뀌기 전 이름을 적는다
    → 제목에 이 단지가 있는 것, 다른 이름으로 실렸을지 모르는 최근 묶음들('해링턴플레이스 노원 센트럴' = '노원역 해링턴타워'), 끝으로 단지 이름을 안 적은 옛 묶음들."""
    named, bundles, plain = [], [], []
    for row in sorted(rows, key=lambda r: (r[2], int(r[0])), reverse=True):
        names, spots = youth_names(row[3]), [re.sub(r"\s", "", p) for p in re.split(r"[()\[\],]", row[3]) if re.search(r"(?:동|가)\s*\d", p)]
        if names is None:
            if place_in(row[3], key, gu)[0]:  # '해링턴플레이스 노원 센트럴' 처럼 단지 이름만 적은 글
                named.append((row, "," not in row[3]))
        elif any(n in key or is_alias(n, key, gu) for n in names) or place and any(place.endswith(s) for s in spots):
            named.append((row, "," not in row[3]))
        elif not names:
            plain.append((row, False))
        elif "," in row[3]:
            bundles.append((row, False))
    return named[:MAX_PDFS] + bundles[:5] + plain[:MAX_PDFS]


def by_place(flow: list[dict], places: dict[str, str], alone: bool = False) -> None:
    """청년안심주택 팸플릿은 단지마다 '조감도 → 교통망도 → 배치도 → 평면도 몇 쪽 → 유의사항' 이 되풀이되고, 단지 이름과 지번은 첫 쪽에만 확실히 적혀 있다
    (평면도 쪽에는 안 적혀 있거나 앞 단지의 지번이 잘못 남아 있기도 하다) → 조감도 쪽에서 다음 조감도 쪽 앞까지를 한 단지로 보고, 지번으로 먼저, 안 되면 이름으로 짝짓는다.

    flow: 쪽 차례대로 {page, text, keys, view}. places: {단지 이름: 지번}. view["keys"] 를 채우거나, 다른 단지의 쪽이면 비운다.
    alone: 제목에 한 단지만 있는 팸플릿 → 적힌 지번이 이 단지 것뿐이면 모든 쪽이 이 단지 것이다 (이름은 'BONUM HAUS 화곡' 처럼 영어로만, 지번은 맨 뒤에만 적기도 한다).
    """
    dong = lambda place: re.sub(r"\d+(?:-\d+)?$", "", place)  # noqa: E731
    sections: list[list[dict]] = [[]]
    for x in flow:
        x["places"] = places_in(x["text"])
    if alone and len(spots := {p for x in flow for p in x["places"]}) == 1 and (mine := [k for k, place in places.items() if place in spots]):
        for x in flow:
            if x["view"]:
                x["view"]["keys"] = mine[:]
        return
    for x in flow:
        now = sections[-1]
        if not x["view"] and (len(x["text"]) < 700 and _COVER.search(x["text"]) or any(y["view"] for y in now) and x["places"] - {p for y in now for p in y["places"]}):
            sections.append(now := [])
        now.append(x)
    for section in sections:
        intro = section[:next((i for i, x in enumerate(section) if x["view"]), 0)]
        spots = {p for x in intro for p in x["places"]}
        mine = {k for k, place in places.items() if place in spots}
        for pages in (intro, [] if spots else section):  # 첫 쪽에 다른 지번이 있으면, 평면도 쪽 머리글의 이름은 앞 단지의 것이 잘못 남은 것이다
            named = {k for x in pages for k in x["keys"] if k in places and (not spots or not places[k] or dong(places[k]) in map(dong, spots))}  # 번지는 달라도 같은 동
            mine = mine or {k for k in named if not any(k != o and k in o for o in named)}
        for x in section:
            if x["view"] and (len(mine) == 1 or intro):
                x["view"]["keys"] = sorted(mine) if len(mine) == 1 else []


# ---- 면적 ---------------------------------------------------------------------

def sizes_in(text: str) -> list[float]:
    """쪽에 적힌 면적들. 그림에서 읽은 글은 점이 쉼표로, ㎡ 가 숫자로 읽히기도 한다: '84,9907' (84.99㎡)."""
    return [float(f"{a}.{b}") for a, b in re.findall(r"(?<![\d.,])(\d{2,3})[.,](\d{2,6})(?!\d)", text)]


def same_size(seen: float, excl: float | None) -> bool:
    """공고의 전용면적(소수 둘째 자리까지)과 같은지. 팸플릿의 59.9876㎡ 를 공고는 59.98 이나 59.99 로 적는다."""
    return excl is not None and any(abs(v - excl) < 0.001 for v in (round(seen, 2), math.floor(seen * 100 + 1e-6) / 100))


_EXCL = re.compile(r"전\s*용(?:\s*면\s*적)?\D{0,14}?(\d{2,3})[.,](\d{2,4})")


def one_home(text: str, excl: float) -> bool:
    """이름표를 못 읽은 쪽이 전용면적 excl 인 집 하나의 평면도인지: 그 집의 면적표가 있고(전용면적이라고 적혔거나, 전용 + 주거공용 = 공급),
    방 이름이 있거나 적힌 면적이 몇 개뿐이다 (여러 집의 면적을 늘어놓은 표가 아니다)."""
    sizes = sizes_in(text)
    if not any(same_size(v, excl) for v in sizes) and not re.search(rf"(?<![\d.,]){round(excl * 100)}(?![\d.,])", text):  # '4499': 점이 안 읽힌 44.99
        return False
    rooms = {re.sub(r"\s", "", m) for m in plans.ROOMS.findall(text)}
    extra = sizes if len(sizes) <= 10 else []  # 공급면적은 안 적고 전용 + 주거공용 + 기타공용 = 계약면적만 적은 표
    told = any(same_size(float(f"{a}.{b}"), excl) for a, b in _EXCL.findall(text)) or any(abs(excl + a + c - b) < 0.02 for a in sizes for c in [0, *extra] for b in sizes)
    return told and len(sizes) <= (45 if len(rooms) >= 2 else 14)


def home_clip(page, side: int, text: str, excl: float):
    """이름표를 못 읽은 평면도 쪽에서 그림으로 남길 자리. 펼친 두 쪽에 걸쳐 그린 집은 쪽을 통째로, 한 쪽에 두 집이 나란하면 그 집의 반쪽만."""
    import pymupdf
    halves, r = planpage.sides(page), page.rect
    if len(halves) > 1:
        other = planpage.read_view(page, halves[1 - side], True)[1]
        return halves[side] if sizes_in(other) else r
    if len({(a, b[:2]) for a, b in _EXCL.findall(text)}) > 1:
        image, mid = planpage.render(page, planpage.read_dpi(r)), (r.x0 + r.x1) / 2
        spot = next((w for w in plans.ocr_words(image, lang="kor+eng") if re.sub(r"\D", "", w["text"]).startswith(str(round(excl * 100)))), None)
        if spot:
            return pymupdf.Rect(r.x0, r.y0, mid, r.y1) if spot["x"] < image.width / 2 else pymupdf.Rect(mid, r.y0, r.x1, r.y1)
    return r


_KIND = {"미리내집": re.compile(r"장기전세주택\s*2|미리내"), "장기전세": re.compile(r"장기전세(?!주택\s*2)|시프트"), "행복주택": re.compile(r"행복주택")}


SHIFTED = "2015-03-01"  # 이날까지 한꺼번에 올린 옛 글들은 파일이 한 칸씩 밀려 있다: '래미안 그레이튼' 의 파일이 다음 글(온수 힐스테이트)에 있다
SEEN_RIGHT = {"28", "29"}  # 단지 이름이 그림으로만 있어 읽히지 않지만, 제목과 같은 단지의 파일임을 눈으로 확인한 옛 글 (정릉라온유, 구로경남아너스빌)


def next_post(rows: list[list[str]], row: list[str]) -> list[str] | None:
    """옛 글이면 바로 다음 글 (제목의 파일이 거기 올라가 있을 수 있다)."""
    later = [r for r in rows if r[2] <= SHIFTED and int(r[0]) > int(row[0])] if row[2] <= SHIFTED else []
    return min(later, key=lambda r: int(r[0]), default=None)


def pick_files(rows: list[list[str]], score, kind: str | None) -> list[list[str]]:
    """이 단지가 실린 팸플릿을 믿을 만한 차례로. 같은 공급유형, 그다음 최근 것. score(제목): 이 단지가 있는 정도 (0 이면 없음)."""
    ranked = []
    for row in rows:
        if points := score(row[3]):
            same = bool(_KIND.get(kind or "") and _KIND[kind].search(row[3]))
            ranked.append(((points, same, row[2]), row))
    return [row for _, row in sorted(ranked, key=lambda x: x[0], reverse=True)][:MAX_PDFS]


def lot_score(title: str, lot: str) -> int:
    """제목의 지구·번호에 이 단지('마곡지구2')가 있는지: 2 번호까지 적힘 · 1 지구만 적힘 · 0 없음."""
    district, number = re.fullmatch(r"(.+지구)(\d+)", lot).groups()
    numbers = lots_in(title).get(district)
    return 0 if numbers is None or numbers and number not in numbers else 2 if numbers else 1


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
    그 바로 앞 쪽, 앞 소개의 조감도·위치도 쪽에 제목의 단지가 하나만 나오고 앞 소개 쪽의 세대수 표에 그 타입이 있을 때만 그 단지로 본다.

    flow: 쪽 차례대로 {page, text, keys, view(평면도 쪽이면)}. view["keys"] 를 채운다.
    """
    sites = [set(title_keys(part)) for part in title.split(",")]
    sites = [names | {new for new, old in OLD_NAMES.items() if old in names} for names in sites]
    i = 0
    while i < len(flow):
        intro, drawn = [], []
        while i < len(flow) and not flow[i]["view"]:
            intro.append(flow[i])
            i += 1
        while i < len(flow) and flow[i]["view"]:
            drawn.append(flow[i])
            i += 1
        near = [x for x in intro if drawn and (x["page"] >= drawn[0]["page"] - 1 or re.search(r"조\s*감\s*도|위\s*치\s*도", x["text"]))]
        keys = {k for x in near + drawn for k in x["keys"]}
        if sum(bool(keys & names) for names in sites) != 1:
            continue
        table = set(re.findall(r"(?<![\d.,])(\d{2,3})\s*[A-Z]{0,2}\d?\s*(?:㎡|m²|m2|\d+\s*세대)", " ".join(x["text"] for x in intro)))
        for x in drawn:
            if not x["view"]["keys"] and x["view"]["type"] in table:
                x["view"]["keys"] = sorted(keys)


def _job(job: dict) -> dict:
    """팸플릿 하나를 열어 [{page, side, type, label, weak, keys, areas, url?}] 를 만든다. 원하는 단지·주택형의 쪽만 그림으로 저장한다.

    job["want"]: {단지 이름: ['84' 또는 전용면적까지 아는 '84.92', …]}
    """
    import pymupdf
    resp = get(make_session(), job["url"], attempts=3, timeout=90)
    if len(resp.content) > MAX_BYTES or not resp.content[:1024].lstrip().startswith(b"%PDF"):
        return {"views": [], "note": "PDF 가 아니거나 너무 큼"}
    doc, stem = pymupdf.open(stream=resp.content, filetype="pdf"), hashlib.sha1(job["url"].encode()).hexdigest()[:12]
    sizes = sorted({float(x.rstrip("!")) for want in job["want"].values() for x in want if "." in x})
    found, bodies, named, flow, reads = [], [], {}, [], 0
    for page in doc:
        for side, clip in enumerate(planpage.sides(page)):
            hit, text, read = planpage.read_view(page, clip, reads < MAX_OCR_VIEWS)
            reads += read
            bodies.append(Body(text))
            keys = [k for k in job["keys"] if bodies[-1].has(k)]
            # '반포르엘' 은 '신반포르엘' 쪽에도 들어 있다 → 더 긴 이름이 맞으면 그쪽
            named[page.number + 1, side] = [k for k in keys if not any(k != o and k in o for o in keys)]
            hits = [(hit, clip)] if hit else []
            guess = next((v for v in sizes if (not hit or hit["type"] != str(int(v))) and one_home(text, v)), None)
            if guess:  # 이름표를 못 읽었어도 찾는 집의 면적표가 있는 쪽
                name = planpage.top_label(page, clip, text) if read else None
                hits.append(({"type": str(int(guess)), "label": "".join(name) if name and name[0] == str(int(guess)) else str(int(guess)),
                              "weak": bool(planpage.WEAK.search(text)), "guess": guess}, home_clip(page, side, text, guess)))
            for hit, clip in hits:
                titled = bool(re.search(r"장기전세주택|행복주택|국민임대주택", bodies[-1].text))
                areas = sorted({round(v, 4) for v in [*sizes_in(text), hit.get("guess", 0)] if abs(v - 0.5 - int(hit["type"])) <= 1})
                found.append({"page": page.number + 1, "side": side, **hit, "keys": named[page.number + 1, side], "areas": areas[:6], "clip": tuple(clip), "titled": titled})
                flow.append({"page": page.number + 1, "text": text, "keys": named[page.number + 1, side], "view": found[-1]})
            if not hits:
                flow.append({"page": page.number + 1, "text": text, "keys": named[page.number + 1, side], "view": None})
    for x, lot in zip(flow, by_lot(flow, job["title"])):
        if x["view"] and lot in job["want"]:
            x["view"]["keys"] = [*x["view"]["keys"], lot]
    for v in found:  # 펼친 두 쪽은 한쪽에만 단지 이름을 적는다. 이 쪽에 다른 제목이 있으면 이어받지 않는다
        if not v["keys"] and not v.pop("titled"):
            v["keys"] = named.get((v["page"], 1 - v["side"]), [])
        v.pop("titled", None)
    if job["places"]:
        by_place(flow, job["places"], bool(job["sole"]))
    if not job["sole"]:
        by_section(flow, job["title"])
    # 한 단지만 실린 팸플릿이면 이름이 안 읽힌 쪽도 그 단지. 파일을 잘못 올린 글이 있어서 제목이 아니라 파일에 적힌 이름으로 정한다
    seen = {k for v in found for k in v["keys"]}
    sole = next((names for names in job["sole"] if seen & set(names)), None) if seen else owner(bodies, job["sole"], job["others"])
    own = next((names for names in job["sole"] if set(names) & set(title_keys(job["title"])) or job["places"]), [])
    if not seen and not sole and job["trust"] and (job["trust"] > 1 or all(sum(o in b.text for b in bodies) < 2 for o in job["others"] if o not in job["keys"])):
        # 이름이 하나도 안 읽혔다 → 제목의 단지가 찾는 전용면적과 소수 둘째 자리까지 같은 쪽만 그 단지로 본다
        wanted = {x for name in own for x in job["want"].get(name, ())}
        for v in found:
            v["keys"] = [k for k in own if any(is_exact(v, x) for x in wanted)]
    for v in found:
        v["keys"] = v["keys"] or list(sole or [])
    shown = {id(v) for name, want in job["want"].items() for x in want for v in closest([v for v in found if name in v["keys"]], x)}
    for v in found:
        clip = v.pop("clip")
        if id(v) in shown:
            half = "ab"[v["side"]] if len(planpage.sides(doc[v["page"] - 1])) > 1 else ""
            path = Path(job["dir"]) / f"sh-{stem}-p{v['page']}{half}{'-' + v['type'] if 'guess' in v else ''}.webp"
            clip = pymupdf.Rect(clip)
            plans.save_webp(planpage.render(doc[v["page"] - 1], DPI if max(clip.width, clip.height) >= 360 else 2 * DPI, clip), path)  # 손바닥만 한 판면은 더 크게
            v["url"] = f"plans/{path.name}"
    return {"views": found, "note": f"{doc.page_count}쪽" + (f", 글자 읽기 {reads}쪽" if reads else "")}


def closest(views: list[dict], size: str) -> list[dict]:
    """한 단지의 평면도 가운데 이 주택형('84' 또는 '84.92')의 것: 전용면적이 똑같은 쪽이 있으면 그것만, 없으면 숫자가 같은 쪽.

    '84.92!' 는 똑같은 것만: '마곡엠밸리 1~8, 10~12단지' 처럼 여러 단지를 한 줄로 모집하면 어느 단지의 집인지 면적으로만 알 수 있다.
    """
    same = [v for v in views if v["type"] == size.split(".")[0]]
    exact = [v for v in same if is_exact(v, size)]
    if exact or size.endswith("!"):
        return exact
    same = [v for v in same if "guess" not in v]
    return [v for v in same if "." in size and any(abs(a - float(size)) < 0.015 for a in v["areas"])] or same  # 59.91㎡ 를 59.92㎡ 로 적은 팸플릿도 있다


def is_exact(view: dict, size: str) -> bool:
    return "." in size and any(same_size(a, float(size.rstrip("!"))) for a in view["areas"])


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
        """이 글의 파일에서 찾을 것: wish = {title_names, names, sizes, single, places?: {단지 이름: 지번}}. 파일 주소를 돌려준다."""
        url = FILE.format(post[0], post[1])
        job = self.todo.setdefault(url, {"url": url, "title": post[3], "want": {}, "keys": set(title_keys(post[3])), "sole": {}, "places": {}, "dir": str(self.dir.resolve()),
                                         "trust": 2 if post[0] in SEEN_RIGHT else int(post[2] > SHIFTED)})  # 제목과 파일이 같은 단지라고 믿는 정도
        for name in wish["names"]:
            job["want"].setdefault(name, set()).update(wish["sizes"])
        job["keys"].update(wish["names"])
        job["places"].update(wish.get("places") or {})
        if wish["single"]:
            job["sole"].setdefault(tuple(wish["title_names"]), set()).update(wish["names"])
        return url

    def run(self) -> None:
        jobs = []
        for url, job in self.todo.items():
            asked = self.index.get(url, {}).get("asked") or {}
            if any(set(sizes) - set(asked.get(name) or []) for name, sizes in job["want"].items()):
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
    return {"title_names": title_names, "names": names, "sizes": m["sizes"], "single": single}


def _ways(m: dict, rows: list[list[str]], site: dict) -> list[list[tuple[list[str], dict]]]:
    """이 단지(m)를 찾아볼 길들: 이름으로 하나, 옛 지구·번호마다 하나. 길마다 [(글, wish)] 을 믿을 만한 차례로."""
    kind, gu, by_name = m["item"].get("kind"), site.get("gu"), []
    if kind == "청년안심주택":
        place, key = next(iter(places_in(site.get("address"))), ""), name_key(site["name"])
        wish = {"title_names": [key], "names": {key}, "sizes": m["sizes"], "places": {key: place}}
        return [[(row, {**wish, "single": single}) for row, single in youth_files(rows, key, place, gu)]]
    for row in pick_files(rows, lambda title: max((place_in(title, k, gu)[0] for k in m["keys"]), default=0), kind):
        wish = _wish(m, row[3], gu)
        for _ in range(3 if wish["single"] else 1):  # 옛 글은 제목의 파일이 한두 글 뒤에 올라가 있기도 하다
            by_name.append((row, wish))
            if not (row := next_post(rows, row)):
                break
    lots = dict.fromkeys(filter(None, map(lot_of, m["names"])))
    by_lots = [[(row, {"title_names": [], "names": {lot}, "sizes": m["sizes"], "single": False}) for row in pick_files(rows, lambda title: lot_score(title, lot), kind)]
               for lot in lots]
    return [way for way in [by_name, *by_lots] if way]


def _named(views: list[dict], kind: str) -> list[dict]:
    """면적이 같은 그림이 여럿이면(23A·23B·23C 모두 23.20㎡) 이름까지 같은 것만. '14B-2' 는 '14B'."""
    return [v for v in views if v["label"].split(" ")[0] in (kind, re.sub(r"-\d+$", "", kind))] or views


def _shots(m: dict, reader: "Reader") -> tuple[list[dict], bool]:
    """지금까지 열어 본 팸플릿에서 이 단지에 붙일 평면도들과, 주택형마다 전용면적까지 똑같은 것을 찾았는지."""
    whose = {k: name for name in m["names"] for k in [*site_keys([name]), lot_of(name)] if k} if len(m["names"]) > 1 else {}  # 묶음이면 어느 단지의 것인지도 적는다
    out, sure = {}, True
    for kind, weak, size in m["lacking"]:
        best: dict[str, tuple] = {}  # 단지마다 팸플릿 하나에서만 고른다: 전용면적이 똑같은 그림이 있는 것, 그다음 믿을 만한 것
        for url, (_, names) in sorted(m["pages"].items(), key=lambda x: x[1][0]):
            for v in closest([v for v in reader.views(url, names) if v.get("url") and v["weak"] == weak], size):
                name, exact = next((whose[k] for k in v["keys"] if k in whose), ""), is_exact(v, size)
                if name not in best or exact and not best[name][0]:
                    best[name] = (exact, url, [])
                if best[name][:2] == (exact, url):
                    best[name][2].append(v)
        sure = sure and any(exact or "." not in size for exact, _, _ in best.values())
        for name, v, url in [(name, v, url) for name, (_, url, views) in best.items() for v in _named(views, kind)][:MAX_SHOTS]:
            shot = out.setdefault((url, v["url"]), {"url": v["url"], "types": [], "site": m["site"], "label": f"{name} {v['label']}".strip(),
                                                    "src": "SH 팸플릿", "page": v["page"], "from": url})
            shot["types"] = sorted({*shot["types"], kind})
    return list(out.values()), sure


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
    reader = Reader(plans_dir, rows)
    for m in missing:
        models = [x for x in m["item"].get("models") or [] if x.get("site") == m["site"] and x["type"] in m["types"]]
        m["lacking"] = sorted({(x["type"], is_weak(x), _size(x, len(m["names"]) > 1)) for x in models})
        m["keys"], m["sizes"], m["pages"] = site_keys(m["names"]), {size for _, _, size in m["lacking"]}, {}  # pages: 팸플릿 주소 → (차례, 이 단지의 쪽에 적혀 있을 이름들)
        m["ways"] = _ways(m, rows, next((s for s in m["item"].get("sites") or [] if s["name"] == m["site"]), {"name": m["site"]}))
    waiting = [m for m in missing if m["lacking"]]
    for turn in range(max((len(way) for m in waiting for way in m["ways"]), default=0)):  # 앞의 팸플릿에서 다 찾은 단지는 다음 것을 열지 않는다
        opening = {way[turn][0][0] for m in waiting for way in m["ways"] if turn < len(way)}
        for m in waiting:
            for i, (row, wish) in [step for way in m["ways"] for step in enumerate(way)]:
                if i == turn or i > turn and row[0] in opening:  # 다음에 볼 팸플릿을 다른 단지 때문에 지금 연다면 함께 물어본다 (두 번 열지 않게)
                    first, names = m["pages"].get(url := reader.ask(row, wish), (i, set()))
                    m["pages"][url] = (min(first, i), names | wish["names"])
        reader.run()
        waiting = [m for m in waiting if not _shots(m, reader)[1]]

    found = 0
    for m in missing:
        shots, _ = _shots(m, reader)
        plans.add(m["item"], shots)
        found += len({t for s in shots for t in s["types"]})
    log.info("SH 팸플릿: 평면도 못 찾은 단지 %d곳 가운데 주택형 %d개를 채움", len(missing), found)
    reader.save()


def _size(model: dict, grouped: bool) -> str:
    """팸플릿에서 찾을 크기: 전용면적을 소수 둘째 자리까지 알면 '84.92'(여러 단지 묶음이면 '84.92!'), 모르면 '84'."""
    number, excl = re.match(r"\d+", model["type"]).group(0), model.get("excl")
    return f"{excl:.2f}{'!' * grouped}" if excl and not float(excl).is_integer() and int(excl) == int(number) else number


if __name__ == "__main__":
    plans.serve(_job)
