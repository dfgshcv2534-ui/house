"""공고 글(게시판 본문·공고문 PDF)에서 일정 읽기: 접수, 순위별 접수일, 당첨자 발표, 계약, 입주 시기.

날짜마다 '바로 앞에 적힌 이름표'가 무엇인지 보고 분류한다. 접수라는 말 근처의 아무 날짜나 쓰면
공고일·서류 제출일·발표일을 접수일로 잘못 읽는다. 이름표를 알 수 없는 날짜는 버린다.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

# ---- 글 다듬기 --------------------------------------------------------------

_CLOCK = r"(?:오전|오후|낮|밤)?\s*(?<!\d)\d{1,2}\s*(?::\s*\d{2}(?:\s*시(?!\s*간))?|시(?!\s*간)(?:\s*\d{1,2}\s*분)?)"


def _tidy(text: str) -> str:
    """요일·시각·연도 앞 작은따옴표를 지우고 물결표·쌍점 모양을 하나로 맞춘다."""
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\ufeff\ue000-\uf8ff]", " ", text or "")  # PDF 글자에 섞이는 보이지 않는 문자
    text = re.sub(r"[∼～〜∽]", "~", text).replace("：", ":").replace("．", ".")
    text = re.sub(r"['‘’`´′]\s*(?=\d{2}\s*[.\-/년])", " ", text)
    text = re.sub(r"\(\s*[월화수목금토일]\s*(?:요일)?\s*\)|[월화수목금토일]요일", " ", text)
    text = re.sub(rf"{_CLOCK}\s*[~\-–]\s*{_CLOCK}", " ", text)
    text = re.sub(_CLOCK, " ", text)
    text = re.sub(r"부터\s*(?=(?:20)?\d{1,2}\s*(?:[.\-/]|년|월)\s*\d)", " ~ ", text)  # '1.4 부터 1.6 까지'
    return re.sub(r"\s+", " ", text)


# ---- 날짜 모양 --------------------------------------------------------------

_Y = r"(20[2-3]\d|[2-3]\d)"
_M = r"(1[0-2]|0?[1-9])"
_D = r"(3[01]|[12]\d|0?[1-9])(?!\d)"
_FULL = rf"(?<![\d.,]){_Y}\s*(?:[.\-/]|년)\s*{_M}\s*(?:[.\-/]|월)\s*{_D}\s*(?:일(?!반|정))?\s*\.?"
_NOT_DAY = r"(?!\s*(?:순위|차|호|명|세대|배|인|회|년|개|%|페이지|쪽|p|층|단지|㎡|천|만|원|월))"
_END = (rf"(?:{_Y}\s*(?:[.\-/]|년)\s*)?{_M}\s*(?:[.\-/]|월)\s*{_D}\s*일?{_NOT_DAY}"  # 2026.10.27 / 10.27
        rf"|{_D}\s*(?:일(?!반|정))?{_NOT_DAY}")                                       # 27
# 한 번에 훑기: 기간(끝 있음) → 시작만 있는 기간('~') → 하루
_WHEN = re.compile(rf"{_FULL}\s*(?:부터)?\s*(?:[~–]\s*(?:{_END})|(~))?")
_SHORT = re.compile(rf"(?<![\d.,]){_M}\s*(?:[./]|월)\s*{_D}\s*일?\s*\.?\s*(?:~\s*(?:{_M}\s*(?:[./]|월)\s*)?{_D}\s*일?)?{_NOT_DAY}")


def _mk(y, m, d) -> date | None:
    try:
        y = int(y)
        return date(y + 2000 if y < 100 else y, int(m), int(d))
    except (TypeError, ValueError):
        return None


def _span(m: re.Match) -> tuple[date | None, date | None, bool]:
    """(시작, 끝, 끝이 열려 있는지)."""
    y, mo, d, y2, m2, d2, only, open_end = m.groups()
    start = _mk(y, mo, d)
    if not start:
        return None, None, False
    if d2:
        end = _mk(y2 or start.year, m2, d2)
        if end and end < start:  # 해가 바뀌었거나('12.28 ~ 1.4'), 연도를 잘못 적은 공고('2026.11.30 ~ 2025.12.4')
            end = _mk(start.year, m2, d2) if y2 and (_mk(start.year, m2, d2) or start) > start else _mk(start.year + 1, m2, d2)
    elif only:
        end = _mk(start.year, start.month, only)
        if end and end < start:
            end = _mk(start.year + (start.month == 12), start.month % 12 + 1, only)
    else:
        return start, None if open_end else start, bool(open_end)
    return start, end or start, False


# ---- 이름표 -----------------------------------------------------------------
# '접 수 기 간'처럼 띄어 쓴 이름표도 알아보도록 글자 사이의 빈칸을 허용한다.

def _loose(words: str) -> str:
    """'접수기간|신청기간' → 글자 사이에 빈칸이 있어도 맞는 정규식."""
    return "|".join(r"\s*".join(map(re.escape, w)) for w in words.split("|"))


_LABELS = [
    ("notice", _loose("모집공고일|모집공고|공고일|공고|게시일|기준일") + "|현재"),
    ("skip", rf"(?:{_loose('서류심사대상자|심사대상자|서류제출대상자|서류제출자|서류심사합격자|서류합격자|제출대상자')})\s*(?:{_loose('발표|선정|공지')})?\s*(?:{_loose('일시|일정|일자|일')})?|" + _loose(
        "서류제출기간|서류제출기한|서류제출일|서류제출|서류심사|증빙서류|신청가능여부|접수결과|신청결과|청약결과|접수현황|경쟁률|주택개방|주택공개|주택열람|사전점검|사전방문|소명기간|소명|추첨|"
        "동호지정|동호배정|발급|자격심사|자격검증|면접심사|면접|출생|출산|혼인|문의|상담|설명회|견본주택|입금|납부|포기신청|취소신청|변경신청|이의신청|"
        "전환신청|환불|도착|소인|유효|가입|취득|개정|시행|만료|게시글|게시|임대개시일|준공|사용승인|사용검사|취소마감") + r"|(?:접수|신청)\s*(?:을|를)?\s*받지|\d+\s*일\s*(?:전|이내|이후)"),
    ("apply", rf"(?:{_loose('청약|인터넷|온라인|모바일|방문|현장|우편|등기|이메일|모집|입주')})?\s*(?:{_loose('접수|신청')})(?!서|\s*(?:자격|방법|자(?![가-힣])|자[는가의에를]|장소|대상|유의|안내|문|시\s|하|을|를|결과|받|인|이|완료|취소|처))"
              rf"\s*(?:{_loose('접수|신청')})?\s*(?:{_loose('기간|일정|일시|기한|일자|마감일|마감|일')})?"
              rf"|{_loose('청약기간|청약일정|청약일자|청약일시|모집기간|접수기간|인터넷청약|방문청약|온라인청약|모바일청약')}"),
    ("papers", _loose("서류접수기간|서류접수일|서류접수")),
    ("winner", rf"(?:{_loose('당첨자|당첨|입주예정자|입주대상자|입주자|예비입주자|예비자|계약대상자|대상자|합격자|최종합격자|최종선정|선정자|선정결과|선정')})"
               rf"\s*(?:및\s*\S{{1,10}}\s*)?(?:{_loose('선정|결과|순번')})?\s*(?:{_loose('발표|공지|통보')})\s*(?:{_loose('일시|일정|일')})?|{_loose('발표일')}"),
    ("contract", _loose("계약체결기간|계약체결일|계약체결|계약기간|계약일정|계약일")),
    ("movein", _loose("입주예정|입주시기|입주가능|입주지정기간|입주기간|입주일")),
]
_LABEL_RE = [(kind, re.compile(p)) for kind, p in _LABELS]
_GROUP = re.compile(
    r"\[?\s*(?P<rank>제?\s*[1-4](?:\s*[·,~]\s*[1-4])*\s*순위)|(?P<group>사전\s*청약\s*당첨자|특별\s*공급|우선\s*공급|일반\s*공급|신혼부부|생애\s*최초|신생아|다자녀|노부모|기관\s*추천|청년)"
    r"|(?P<half>선순위|후순위)")
_WAY = re.compile(r"(?P<side>방문|현장|우편|등기)\s*(?:청약|접수|신청)|(?P<main>인터넷|온라인|모바일)")
_MAJOR = re.compile(r"[■□▷▶◆◇●Ⅰ-Ⅻ]|(?<![\d.])\d{1,2}\s*\.\s(?=[가-힣])")


def _kind_of(lead: str) -> str | None:
    """이 글 조각에서 가장 뒤에 나오는 이름표의 종류. 끝나는 자리가 같으면 긴 쪽('서류심사대상자 발표' > '대상자 발표')."""
    best, kind = (-1, 0), None
    for name, pattern in _LABEL_RE:
        for m in pattern.finditer(lead):
            size = len(m.group(0).rstrip())
            rank = (m.start() + size, size)
            if size and rank > best:
                best, kind = rank, name
    return kind


def _step_name(lead: str, before: str) -> str:
    """'1순위'·'특별공급'처럼 접수를 나눈 이름 ('- 일반공급 선순위(…), 우선공급(…): 날짜' → '일반공급 선순위·우선공급'). 없으면 빈 글."""
    line = re.split(r"[○●■□▷▶※•*]|\s-\s", lead)[-1]
    found = list(_GROUP.finditer(line)) or list(_GROUP.finditer(lead))[-1:]
    names: list[str] = []
    for i, m in enumerate(found):
        name = re.sub(r"\s+", "", m.group("rank") or m.group("group") or m.group("half"))
        near = i > 0 and m.start() - found[i - 1].end() < 6
        if m.group("half") and near and found[i - 1].group("rank"):
            continue  # '1순위(선순위)'
        if near and not m.group("group") and found[i - 1].group("group"):
            names[-1] += f" {name}"
        elif name not in names:
            names.append(name)
    return "·".join(names[:3]) or before


_ARROW = "⇨→➡⇒▶►▷➤➔➜➞➨➩➪➭➯➱⟶⟹⮕"
_FLOW_SIGN = rf"\s*[{_ARROW}]+(?:\s*[{_ARROW}]+)*\s*"
_FLOW_NAME = r"[가-힣·]{2,9}(?:\s[가-힣·]{2,6}){0,2}(?:\s*\([^()]{1,16}\))?"
_FLOW = re.compile(rf"(?:{_loose('모집공고')})(?:일)?((?:{_FLOW_SIGN}{_FLOW_NAME}){{2,9}})")
_FLOW_WORD = re.compile(r"(?<!\d)(?:20)?\d{2}\s*[.년]\s*\d{1,2}\s*월(?!\s*\d+\s*[일.])(?:\s*~\s*\d{1,2}\s*월)?(?:\s*중)?|개별\s*(?:안내|연락|통보)|추후\s*\S{2,4}|별도\s*\S{2,4}|미\s*정|\d+\s*~?\s*\d*\s*주\s*이상\s*소요")


def _flow(text: str, base: date | None = None) -> list[tuple[str, date | None, date | None]]:
    """'모집공고 ⇨ 서류접수 ⇨ 자격심사 …  26.12.14  26.12.14~26.12.15  26.12.16~ …' 처럼 이름과 날짜가 따로 놓인 일정표."""
    for m in _FLOW.finditer(text):
        names = [re.sub(r"\s*\(.*", "", s).strip() for s in re.split(_FLOW_SIGN, m.group(1)) if s.strip()]
        body = re.sub(r"\[[^\]]*\]", " ", text[m.end():m.end() + 500])  # '[서류심사합격자 개별통보]' 같은 설명은 뺀다
        pos, values, last = 0, [], base
        for _ in ["모집공고", *names]:
            hits = [h for h in (_WHEN.search(body, pos, pos + 70), base and _SHORT.search(body, pos, pos + 70), _FLOW_WORD.search(body, pos, pos + 70)) if h]
            if not hits:
                break
            hit = min(hits, key=lambda h: (h.start(), -h.end()))
            pos = hit.end()
            if hit.re is _FLOW_WORD:
                values.append((None, None))
                continue
            start, end = _span(hit)[:2] if hit.re is _WHEN else _short_span(hit, last)
            values.append((start, end))
            last = start or last
        if len(values) >= 2 and values[0][0]:
            return [(name, *value) for name, value in zip(names, values[1:])]
    return []


# ---- 읽기 -------------------------------------------------------------------

def _is_apply_step(name: str) -> bool:
    return bool(re.search(r"접\s*수|신\s*청", name))


def _is_winner_step(name: str) -> bool:
    return bool(re.search(r"발\s*표", name)) and not re.search(r"서\s*류|심\s*사", name)


def dates_of(found: dict) -> dict:
    """읽은 결과에서 공고 항목의 dates 에 들어갈 것."""
    return {k: found[k] for k in ("start", "end", "winner", "contract_start", "contract_end") if found.get(k)}


def extras_of(found: dict) -> dict:
    """공고 항목에 그대로 붙일 것: 순위별 접수일(steps), 상시 접수(rolling)."""
    return {k: found[k] for k in ("steps", "rolling") if found.get(k)}


BEFORE, AFTER, LONGEST = 14, 200, 400  # 공고일 기준 접수일로 볼 수 있는 범위(일), 가장 긴 접수 기간


def read(text: str | None, notice: str | None = None) -> dict:
    """{'start','end','winner','contract_start','contract_end','moveIn','steps','rolling'} 가운데 읽은 것만."""
    text = _tidy(text or "")
    if not text:
        return {}
    base = date.fromisoformat(notice) if notice else None

    def plausible(d: date | None) -> bool:
        return bool(d) and (base is None or base - timedelta(days=BEFORE) <= d <= base + timedelta(days=AFTER))

    applies, papers, winners, contracts = [], [], [], []
    for name, start, end in _flow(text, base):
        if _is_apply_step(name) and plausible(start):
            papers.append({"start": start, "end": end or start, "name": "", "side": False})
        elif _is_winner_step(name) and start:
            winners.append(start)

    pos, group = 0, ""
    for m in _WHEN.finditer(text):
        start, end, open_end = _span(m)
        lead = text[max(pos, m.start() - 110):m.start()]
        pos = m.end()
        if not start:
            continue
        if re.match(r"\s*\)?\s*(?:기준|현재)", text[m.end():m.end() + 8]):
            continue  # '신청일 2026.09.30 기준 소득' 은 자격을 따지는 날
        kind = _kind_of(lead)
        head = max((h.start() for h in _MAJOR.finditer(text, max(0, m.start() - 700), m.start())), default=None)
        if any(h for h in _MAJOR.finditer(lead)):
            group = ""
        if kind is None and head is not None and _GROUP.search(lead):  # '- 특별공급: 날짜' → 그 묶음의 제목('■ 접수일')을 따른다
            kind = _kind_of(text[head:head + 40].split(":")[0])
            kind = kind if kind in ("apply", "winner", "contract") else None
        if kind in ("apply", "papers") and plausible(start) and (end or start) >= start and ((end or start) - start).days <= LONGEST:
            if start == end and re.search(r"마감\s*일?\s*[(:]?\s*$", lead):
                continue  # '접수마감일 (2026.11.27)' 은 앞의 기간을 되풀이한 것
            ways, groups = list(_WAY.finditer(lead)), list(_GROUP.finditer(lead))
            # '… 방문청약 (2층 강당) 2순위 날짜 인터넷청약' 처럼 표에서 방법이 날짜 뒤에 오면, 앞의 방법은 윗줄 것이다
            way = ways[-1] if ways and not (groups and groups[-1].start() > ways[-1].start()) else None
            group = _step_name(lead, group if way else "")
            (applies if kind == "apply" else papers).append(
                {"start": start, "end": None if open_end else end, "name": group, "side": bool(way and way.group("side"))})
        elif kind == "winner":
            winners.append(start)
        elif kind == "contract":
            contracts.append((start, end or start))

    out: dict = {}
    found = applies or papers
    main = [a for a in found if not a["side"]] or found  # 방문·우편 접수는 일부 신청자만 → 인터넷 접수 기간을 대표로
    if not main:
        main = found = _short_dates(text, base)
    if main:
        start, ends = min(a["start"] for a in main), [a["end"] for a in main]
        out["start"] = start.isoformat()
        if None not in ends:
            out["end"] = max(ends).isoformat()
        steps = _steps(main)
        if len(steps) > 1:
            out["steps"] = steps
    last_apply = max((a["end"] or a["start"] for a in main), default=base)
    after = sorted(w for w in winners if last_apply is None or last_apply <= w <= last_apply + timedelta(days=500))
    if after:
        out["winner"] = after[0].isoformat()
    for start, end in contracts:
        if (last_apply or start) <= start <= (last_apply or start) + timedelta(days=500):
            out["contract_start"], out["contract_end"] = start.isoformat(), end.isoformat()
            break
    if "start" not in out and base and _ROLLING.search(text):
        out["start"], out["rolling"] = base.isoformat(), True
    if move := move_in(text):
        out["moveIn"] = move
    return out


_TIGHT = re.compile(
    rf"(?:{_loose('접수|신청|청약|모집')})\s*(?:{_loose('접수|신청')})?\s*(?:{_loose('기간|일정|일시|기한|일자|일')})\s*(?:은|는)?\s*(?:접수\s*시작\s*일)?(?:\s*[-:]?\s*(?:인터넷|온라인|방문|현장|모바일)\s*(?:접수|신청|청약)?)?"
    rf"[\s\-:]*(?:제?\s*1\s*순위)?[\s:\[\]()'‘’`´\-]*$|(?P<soft>{_loose('서류접수')}\s*:?\s*$)")
_TIGHT_WINNER = re.compile(rf"(?:{_loose('당첨자|예비입주자|예비자|입주자|합격자|당첨')})\s*(?:\S{{1,6}}\s*)?(?:{_loose('발표|공지')})\s*(?:{_loose('일시|일정|일')})?[\s:\[\]()'‘’`´\-]*$")
_BETWEEN = re.compile(r"(?:[\s.,:~()\[\]'‘’`´\-·•*※]|별도|개별|안내|통보|연락|이후|까지|부터|예정|추후|공지|월|화|수|목|금|토|일)*")


def _table_row(text: str, base: date | None) -> tuple[tuple[date, date] | None, date | None]:
    """표의 이름줄('신청접수 · 서류제출대상자 발표 · … · 당첨자 발표') 바로 뒤에 날짜가 줄지어 나오는 일정표: (접수, 당첨자 발표)."""
    whens = list(_WHEN.finditer(text))
    i = 0
    while i < len(whens):
        j = i
        while j + 1 < len(whens) and _BETWEEN.fullmatch(text[whens[j].end():whens[j + 1].start()]):
            j += 1
        spans = [_span(m) for m in whens[i:j + 1]]
        head = re.split(r"다\s*\.|[■□※]", text[max(0, whens[i].start() - 230):whens[i].start()])[-1]
        if base and spans[0][0] == base == (spans[0][1] or base):
            spans = spans[1:]  # 첫 칸이 '모집공고'
        kinds = [(m.end(), name) for name, p in _LABEL_RE for m in p.finditer(head)]
        names = {k for _, k in kinds}
        starts = [s for s, _, _ in spans if s]
        if len(spans) >= 3 and {"apply", "skip", "winner"} <= names and starts == sorted(starts) and spans[0][0]:
            last = _kind_of(head[-60:])
            winner = starts[-1] if last == "winner" else starts[-2] if last == "contract" and len(starts) >= 4 else None
            return (spans[0][0], spans[0][1] or spans[0][0]), winner
        i = j + 1
    return None, None


def read_file(text: str | None, notice: str | None = None) -> dict:
    """공고문 파일(PDF)에서 접수 기간과 발표일 읽기.

    PDF 는 표의 이름과 날짜가 떨어져 나와서 본문용 read() 로는 자주 틀린다. 확실한 모양 세 가지만 쓴다:
    ① 화살표 일정표 ② '접수기간 : 날짜 ~ 날짜' (여러 번 나오면 가장 자주 나온 것) ③ 이름줄 바로 뒤에 날짜가 줄지어 있는 표.
    """
    text = _tidy(text or "")
    base = date.fromisoformat(notice) if notice else None

    def plausible(d: date) -> bool:
        return base is None or base - timedelta(days=45) <= d <= base + timedelta(days=AFTER)

    periods: Counter = Counter()
    soft: Counter = Counter()
    winners: Counter = Counter()
    for name, start, end in _flow(text, base):
        if start and _is_apply_step(name) and plausible(start):
            periods[(start, end or start)] += 100  # 가장 확실한 모양
        elif start and _is_winner_step(name):
            winners[start] += 100
    pos = 0
    for m in _WHEN.finditer(text):
        start, end, open_end = _span(m)
        lead = re.sub(r"\([^()]*\)", " ", text[max(pos, m.start() - 60):m.start()])  # '(우편접수는 받지 않음) 접수일정 :'
        pos = m.end()
        if not start or not plausible(start):
            continue
        if (hit := _TIGHT.search(lead)) and not open_end:
            if hit.group("soft") or re.search(r"방\s*문|현\s*장", lead[-30:]):  # 방문 접수는 일부 신청자만 → 인터넷 접수가 없을 때만 쓴다
                soft[(start, end)] += 1
            elif not re.search(r"서\s*류|소\s*명|우\s*편|계\s*약", lead[-30:]):
                periods[(start, end)] += 1 + (end > start)
        elif _TIGHT_WINNER.search(lead) and _kind_of(lead) == "winner":
            winners[start] += 1

    out: dict = {}
    row, row_winner = _table_row(text, base)
    short = _short_dates(text, base) if not (periods or soft or row) else []
    pick = periods or soft or (Counter([row]) if row and plausible(row[0]) else None) or Counter((a["start"], a["end"]) for a in short)
    if not pick:
        return out
    top = max(pick.values())
    start, end = min(p for p, n in pick.items() if n == top)
    out["start"], out["end"] = start.isoformat(), end.isoformat()
    late = {d: n for d, n in winners.items() if d > end}
    if late:
        out["winner"] = min(late, key=lambda d: (-late[d], d)).isoformat()
    elif row_winner and row_winner >= end:
        out["winner"] = row_winner.isoformat()
    if move := move_in(text):
        out["moveIn"] = move
    return out


_ROLLING = re.compile(rf"(?:{_loose('접수|신청|모집')})\s*(?:{_loose('기간|일정')})?\s*:?[^■□○●▷▶]{{0,24}}{_loose('상시')}\s*(?:{_loose('모집|접수|신청')})")


def _steps(applies: list[dict]) -> list[dict]:
    """순위·공급유형별 접수일. 이름을 모르는 접수가 섞여 있으면 (잘못 보여주지 않게) 쓰지 않는다."""
    out: list[dict] = []
    prefix = ""
    for a in applies:
        name = a["name"]
        if " " in name and "·" not in name:
            prefix = name.split(" ")[0]
        elif re.fullmatch(r"\d순위|선순위|후순위", name) and prefix:  # '일반공급 1순위 …, 2순위 …' → 뒤의 2순위도 일반공급
            name = f"{prefix} {name}"
        elif not re.search(r"순위", name):
            prefix = ""
        step = {"label": name, "start": a["start"].isoformat(), "end": (a["end"] or a["start"]).isoformat()}
        same = next((s for s in out if s["label"] == name), None)
        if not same:
            out.append(step)
        else:  # '1순위(서울 2년 이상) 11.4 / 1순위(그 밖) 11.5' → 1순위 11.4 ~ 11.5
            same["start"], same["end"] = min(same["start"], step["start"]), max(same["end"], step["end"])
    return [] if any(not s["label"] for s in out) else sorted(out, key=lambda s: s["start"])


def _short_span(m: re.Match, base: date) -> tuple[date | None, date | None]:
    """연도 없는 '12.21 ~ 12.24' → 날짜 (base 보다 반년 넘게 앞선 달이면 이듬해)."""
    mo, d, m2, d2 = m.groups()
    year = base.year + (int(mo) < base.month - 6)
    start = _mk(year, mo, d)
    end = _mk(year, m2 or mo, d2) if d2 else start
    if start and end and end < start:
        end = _mk(year + 1, m2 or mo, d2)
    return start, end


def _short_dates(text: str, base: date | None) -> list[dict]:
    """연도 없이 적은 접수 기간 ('접수기간: 12.21(월) ~ 12.24(목)'). 접수 이름표 바로 뒤에 있을 때만."""
    if not base:
        return []
    for label in dict(_LABEL_RE)["apply"].finditer(text):
        m = _SHORT.search(text, label.end(), label.end() + 30)
        if not m or not re.fullmatch(r"[\s:()\[\]\-'‘’]*", text[label.end():m.start()]):
            continue
        start, end = _short_span(m, base)
        if start and end and base - timedelta(days=BEFORE) <= start <= base + timedelta(days=AFTER) and 0 <= (end - start).days <= 60:
            return [{"start": start, "end": end, "name": "", "side": False}]
    return []


_MOVE_IN = re.compile(rf"(?:{_loose('입주예정|입주시기|입주가능|입주개시')})\s*(?:{_loose('시기|일자|일|월')})?")
_MONTH = re.compile(rf"(?<![\d.,]){_Y}\s*(?:[.\-/]|년)\s*{_M}(?!\d)")


def move_in(text: str) -> str | None:
    """'입주예정: 2027년 3월' → '2027-03'."""
    for m in _MOVE_IN.finditer(text):
        month = _MONTH.search(text, m.end(), m.end() + 40)
        if month:
            y = int(month.group(1))
            return f"{y + 2000 if y < 100 else y}-{int(month.group(2)):02d}"
    return None
