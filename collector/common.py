"""수집기 공통 도구: HTTP 세션, 날짜 처리, 서울 주소 판별."""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote, urlparse

import requests

log = logging.getLogger("collector")

KST = timezone(timedelta(hours=9))
USER_AGENT = "Mozilla/5.0 (compatible; seoul-house-board/1.0; +https://github.com)"


class SourceError(Exception):
    """한 출처 전체를 포기해야 하는 오류 (인증 실패, 차단 등)."""


def kst_now() -> datetime:
    return datetime.now(KST)


def kst_today() -> date:
    return kst_now().date()


def api_key() -> str | None:
    """공공데이터포털 서비스키. 인코딩 키를 넣어도 동작하도록 한 번 디코딩한다."""
    key = (os.environ.get("DATA_GO_KR_KEY") or "").strip()
    if not key:
        return None
    return unquote(key) if "%" in key else key


def make_session() -> requests.Session:
    s = requests.Session()
    s.max_redirects = 6  # 빠르게 요청하면 제자리로 계속 돌려보내는 사이트(SH)가 있다 → 빨리 끊고 get() 이 쉬었다 다시 한다
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"})
    return s


def redact(text) -> str:
    """로그에 서비스키가 찍히지 않도록 가린다 (공개 레포의 Actions 로그는 누구나 볼 수 있다)."""
    return re.sub(r"(serviceKey=)[^&\s'\")]+", r"\1***", str(text))


_SILENT: dict[str, int] = {}  # 연결조차 안 되는 서버: 이어서 실패한 요청 수


def get(session: requests.Session, url: str, *, params=None, attempts: int = 3, timeout: int = 30) -> requests.Response:
    """일시 오류(네트워크, 5xx)는 재시도하고 4xx는 바로 돌려준다. 두 번 이어서 연결되지 않은 서버는 짧게 한 번씩만 두드려 본다."""
    last: Exception | None = None
    host = urlparse(url).hostname or ""
    if _SILENT.get(host, 0) >= 2:
        attempts, timeout = 1, min(timeout, 10)
    for i in range(attempts):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            _SILENT.pop(host, None)
            if resp.status_code < 500:
                return resp
            last = RuntimeError(f"HTTP {resp.status_code}")
        except requests.RequestException as e:
            last = e
        if i < attempts - 1:
            time.sleep(2 * (i + 1))
    if isinstance(last, requests.ConnectTimeout):
        _SILENT[host] = _SILENT.get(host, 0) + 1
    raise RuntimeError(f"{url} 요청 실패: {redact(last)}")


def to_iso(value) -> str | None:
    """'2026-10-01', '20261001', '2026.10.01' → '2026-10-01'. 날짜가 아니면 None."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) != 8:
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:])).isoformat()
    except ValueError:
        return None


def to_month(value) -> str | None:
    """'202812' 또는 '2028.12' → '2028-12'."""
    if value is None:
        return None
    m = re.search(r"(20\d{2})\D*(\d{1,2})", str(value))
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}"


def to_int(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = re.sub(r"[,\s]", "", str(value))
    if not re.fullmatch(r"-?\d+(\.\d+)?", text):
        return None
    return int(float(text))


def to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def clean(value) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def first(row: dict, *keys):
    for k in keys:
        v = row.get(k)
        if v not in (None, "", " "):
            return v
    return None


def is_seoul(*texts) -> bool:
    for t in texts:
        if t and re.match(r"\s*서울", str(t)):
            return True
    return False


def seoul_gu(address: str | None) -> str | None:
    """'서울특별시 강동구 고덕동 …' → '강동구'."""
    if not address:
        return None
    m = re.search(r"서울\S*\s+(\S+?구)(?:\s|$|,)", address)
    return m.group(1) if m else None


SEOUL_GU = [
    "강남구", "강동구", "강북구", "강서구", "관악구", "광진구", "구로구", "금천구", "노원구",
    "도봉구", "동대문구", "동작구", "마포구", "서대문구", "서초구", "성동구", "성북구", "송파구",
    "양천구", "영등포구", "용산구", "은평구", "종로구", "중구", "중랑구",
]


def gu_in_text(text: str | None) -> str | None:
    """공고 제목처럼 주소가 아닌 글에서 자치구 이름을 찾는다 ('강동구 고덕' → '강동구')."""
    if not text:
        return None
    for gu in sorted(SEOUL_GU, key=len, reverse=True):
        if gu == "중구":
            if re.search(r"(?<![가-힣])중구", text):
                return gu
        elif gu in text:
            return gu
    # '강서염창', '서울강남'처럼 '구'를 뺀 이름이 단어 앞에 붙은 경우 ('중구'는 '중'이 흔해서 제외)
    for gu in sorted(SEOUL_GU, key=len, reverse=True):
        short = gu[:-1]
        if len(short) >= 2 and re.search(rf"(?:^|[^가-힣]|서울){short}", text):
            return gu
    return None


# 공고 제목에 구 이름 없이 나오는 동네·지구 이름 (서울 공고에서만 쓴다).
# 다른 뜻이나 회사 이름으로도 흔히 쓰이는 것(삼성·대림·신사·광장·시흥 등)은 빼거나, '오류동'처럼 '동'까지 붙여야 알아본다.
SEOUL_SPOTS = {
    "강남구": "개포 논현 대치 도곡 세곡 수서 압구정 역삼 율현 자곡 청담 일원동",
    "강동구": "강일 고덕 길동 둔촌 명일 상일 성내 암사 천호",
    "강북구": "미아 번동 삼양 수유 우이",
    "강서구": "가양 등촌 마곡 발산 방화 염창 화곡",
    "관악구": "남현 봉천 신림",
    "광진구": "구의 군자 자양 중곡 화양",
    "구로구": "가리봉 개봉 고척 신도림 천왕 항동 오류동",
    "금천구": "독산 가산동",
    "노원구": "공릉 상계 월계 중계 태릉 하계",
    "도봉구": "방학 쌍문 창동",
    "동대문구": "답십리 이문 장안 전농 제기 청량리 회기 휘경",
    "동작구": "노량진 사당 상도 신대방 흑석 대방동",
    "마포구": "공덕 망원 상암 서교 성산 신수 아현 연남 염리 합정",
    "서대문구": "남가좌 북가좌 북아현 신촌 연희 홍은 홍제",
    "서초구": "내곡 반포 방배 양재 우면 잠원",
    "성동구": "금호동 마장 성수 옥수 왕십리 용답 응봉 행당",
    "성북구": "길음 돈암 보문 상월곡 석관 안암 월곡 장위 정릉 종암 하월곡",
    "송파구": "가락 거여 마천 문정 방이동 삼전 석촌 오금 위례 잠실 장지 풍납",
    "양천구": "목동 신월 신정",
    "영등포구": "당산 도림 문래 신길 여의도",
    "용산구": "보광 서빙고 이촌 이태원 청파 한남 효창 후암",
    "은평구": "갈현 녹번 불광 수색 역촌 응암 증산 진관",
    "종로구": "명륜 무악 부암 숭인 옥인 창신 혜화",
    "중구": "신당 중림 황학",
    "중랑구": "망우 면목 묵동 상봉 신내 양원 중화",
}
_SPOT_GU = {spot: gu for gu, spots in SEOUL_SPOTS.items() for spot in spots.split()}
_SPOT_GU.update({"대방": "동작구", "금호": "성동구", "일원": "강남구"})  # 아래 정규식에서 '서울대방'처럼 앞에 서울이 붙을 때만
_SPOT_RE = re.compile(r"(?:^|[^가-힣]|서울)(" + "|".join(sorted(set(_SPOT_GU) - {"대방", "금호", "일원"}, key=len, reverse=True))
                      + r")|서울(대방|금호|일원)")


def seoul_gus(text: str | None) -> list[str]:
    """글에 나오는 서울 자치구를 나온 순서대로 모두 ('서울공릉, 서울양원' → ['노원구', '중랑구'])."""
    if not text:
        return []
    found: list[tuple[int, str]] = []
    for gu in SEOUL_GU:
        pattern = r"(?<![가-힣])중구" if gu == "중구" else gu
        found += [(m.start(), gu) for m in re.finditer(pattern, text)]
    if not found:
        found = [(m.start(), _SPOT_GU[m.group(1) or m.group(2)]) for m in _SPOT_RE.finditer(text)]
    return list(dict.fromkeys(gu for _, gu in sorted(found)))


_REPOST_MARK = re.compile(r"[\[(]\s*(?:정정\s*공고|정정|수정|재공고)\s*[\])]")


def clean_title(title: str | None) -> str | None:
    """'[서울지역본부]', '[정정공고]' 같은 머리말을 뗀 제목."""
    if not title:
        return title
    text = _REPOST_MARK.sub(" ", title)
    text = re.sub(r"^\s*\[[^\]]*(?:지역본부|본부|센터)\]\s*", "", text)
    text = re.sub(r"^\s*\(?(?:20)?\d{6}\)?\s*[_\-]\s*", "", text)  # '20261207_부천시 …' 처럼 파일 이름식 날짜
    return re.sub(r"\s+", " ", text).strip()


def is_correction(title: str | None) -> bool:
    return bool(title and _REPOST_MARK.search(title))


def _series(title: str) -> str:
    """'… 추가(2차) 모집 공고' / '… 추가 모집 공고' / '… 모집 공고' 를 같은 묶음으로 보는 이름."""
    return re.sub(r"추가|재모집|재공고|입주자|모집|공고|\d+\s*차|\W", "", clean_title(title) or "")


def drop_reposts(items: list[dict]) -> list[dict]:
    """같은 공고를 정정·재게시한 경우 가장 최근 글 하나만 남긴다.

    마감일을 모르는 공고는 '추가 모집'이 새로 올라오면 앞 회차가 끝난 것이라, 가장 최근 회차만 남긴다.
    """
    seen: set[str] = set()
    series: set[str] = set()
    out = []
    for item in sorted(items, key=lambda i: i["dates"].get("notice") or "", reverse=True):
        key, group = re.sub(r"\W", "", clean_title(item["name"]) or ""), _series(item["name"])
        if key in seen or (group in series and not item["dates"].get("end")):
            continue
        seen.add(key)
        series.add(group)
        out.append(item)
    return out


TARGET_RULES = [
    (r"청년", "청년"), (r"대학생|희망하우징", "대학생"), (r"신혼|신생아|미리내집|장기전세주택\s*(?:2|Ⅱ|II)", "신혼·신생아"),
    (r"고령자|어르신|65세|의료안심", "고령자"), (r"다자녀", "다자녀"), (r"한부모", "한부모"),
    (r"장애인", "장애인"), (r"예술인|연극인", "예술인"), (r"창업|도전숙", "창업인"), (r"주거급여", "주거급여"),
]


def targets_of(text: str | None) -> list[str]:
    """제목·주택형 이름에 나오는 모집 대상."""
    return [label for pattern, label in TARGET_RULES if re.search(pattern, text or "")]


SPECIAL = "특수형"
# 분양과 임대 사이에 있는 방식: 소유 구조나 전환 조건이 달라 따로 본다. (정규식, 유형 이름)
SPECIAL_RULES = [
    (r"토지\s*임대부(?!\s*사회주택)", "토지임대부 분양"),
    (r"지분\s*적립형", "지분적립형 분양"),
    (r"나눔형|이익\s*공유형", "나눔형(이익공유)"),
    (r"분양\s*전환\s*(?:가능|형)?\s*(?:공공)?\s*임대|분납\s*임대|(?:5|10)\s*년\s*(?:공공)?\s*임대|공공\s*임대\s*\(\s*(?:5|10)\s*년|분양\s*전환\s*가능", "분양전환 임대"),
]


def special_kind(*texts) -> str | None:
    """토지임대부·지분적립형·나눔형·분양전환 임대면 그 유형 이름, 아니면 None."""
    text = " ".join(t for t in texts if t)
    text = re.sub(r"비\s*분양\s*전환\S*|분양\s*전환\s*불가\S*", "", text)
    for pattern, kind in SPECIAL_RULES:
        if re.search(pattern, text):
            return kind
    return None


PUBLIC_SUPPLIER = re.compile(r"주택도시공사|토지주택공사|도시개발공사|도시공사|개발공사|공단|LH|SH|서울특별시|구청")


def sector_of(detail_kind: str | None, supplier: str | None) -> str:
    """공공/민간. 청약홈의 국민/민영 구분을 먼저 보고, 없으면 사업주체 이름으로 판단한다."""
    if detail_kind == "국민":
        return "공공"
    if detail_kind == "민영":
        return "민간"
    return "공공" if supplier and PUBLIC_SUPPLIER.search(supplier) else "민간"


# 입주자 모집공고만 남기기: '모집' 공고여야 하고, 연기·변경 안내·취소·사전공고·보충 글은 뺀다 ([정정]·(수정) 공고는 남김)
RECRUIT = re.compile(r"모집|공급\s*공고|분양\s*공고|청약\s*공고|사전\s*청약")
NOT_RECRUIT = re.compile(
    r"연기|일정\s*(?:변경|조정|안내)|변경\s*(?:안내|알림|공지)|취소|중단|철회|보류|사전\s*공고|사전\s*안내|"
    r"(?:정보|서류|내용)\s*추가|추가\s*(?:안내|공지)|안내\s*$|안내문|알림\s*$|공지\s*$|Q\s*&\s*A|FAQ|질의|응답"
)


# 주택이 아닌 모집: 상가·어린이집 운영자·직원 채용 등 (모든 출처 공통)
NON_HOUSING = re.compile(
    r"상가|입점자|점포|근린생활|어린이집|보육|운영\s*예정자|운영자\s*(?:모집|선정)|사업자\s*(?:모집|선정)|"
    r"돌보미|사무\s*지원|직원|기간제|근로자|채용|봉사자|서포터즈|활동가|강사"
)


def is_recruitment_title(title: str | None) -> bool:
    return bool(title) and bool(RECRUIT.search(title)) and not NOT_RECRUIT.search(title) and not NON_HOUSING.search(title)


# ---- 수도권(서울·경기·인천) 지역·시군구 -----------------------------------------

REGIONS = ("서울", "경기", "인천")
REGION_FULL = {"서울": "서울특별시", "경기": "경기도", "인천": "인천광역시"}
GYEONGGI = [
    "수원시", "성남시", "의정부시", "안양시", "부천시", "광명시", "평택시", "동두천시", "안산시", "고양시", "과천시",
    "구리시", "남양주시", "오산시", "시흥시", "군포시", "의왕시", "하남시", "용인시", "파주시", "이천시", "안성시",
    "김포시", "화성시", "광주시", "양주시", "포천시", "여주시", "연천군", "가평군", "양평군",
]
# 2026.7.1 개편: 중구·동구 → 제물포구·영종구, 서구 → 서해구·검단구
INCHEON = ["제물포구", "영종구", "미추홀구", "연수구", "남동구", "부평구", "계양구", "서해구", "검단구", "강화군", "옹진군"]
_YEONGJONG = re.compile(r"영종|운서|운남|운북|중산|을왕|남북동|덕교|무의|용유")
_GEOMDAN = re.compile(r"검단|불로|대곡|원당|당하|오류|왕길|마전|금곡|아라")


def current_gu(region: str | None, gu: str | None, text: str | None = None) -> str | None:
    """인천의 옛 구 이름(중구·동구·서구)을 지금 이름으로 바꾼다. 그 밖에는 그대로."""
    if region != "인천" or gu not in ("중구", "동구", "서구"):
        return gu
    if gu == "서구":
        return "검단구" if _GEOMDAN.search(text or "") else "서해구"
    return "영종구" if gu == "중구" and _YEONGJONG.search(text or "") else "제물포구"


def current_address(address: str | None) -> str | None:
    """인천 옛 구 이름이 든 주소를 지금 구 이름으로 ('인천광역시 서구 검암동' → '인천광역시 서해구 검암동')."""
    m = re.match(r"(\s*인천\S*\s+)(중구|동구|서구)(?=\s)", address or "")
    return f"{m.group(1)}{current_gu('인천', m.group(2), address)}{address[m.end():]}" if m else address


def region_of(*texts) -> str | None:
    """'서울특별시 …', '경기', '인천광역시' 같은 글에서 수도권 지역 이름. 수도권이 아니면 None."""
    for t in texts:
        if not t:
            continue
        m = re.match(r"\s*(서울|경기|인천)", str(t))
        if m:
            return m.group(1)
    return None


def sigungu(address: str | None) -> str | None:
    """주소의 시·군·구: 서울·인천은 '강동구'·'연수구', 경기는 '성남시'·'가평군'."""
    if not address:
        return None
    m = re.search(r"(?:서울|경기|인천)\S*\s+(\S+?[시군구])(?:\s|$|,|\()", address)
    return current_gu(region_of(address), m.group(1), address) if m else None


# ---- 글에서 주소 찾기 ---------------------------------------------------------

# 도로명('강남대로2길 79', '개포로 109길5', '노해로 281', '진관3로 67') 또는 지번('강일동 174', '동소문동7가 2-26', '한강로 2가 2-350')
_STREET = (r"[가-힣]+(?:로|동)\s?\d가\s*\d+(?:-\d+)?"
           r"|[가-힣]+\d*(?:대로|로)\s*\d+\s*[가-힣]{0,2}길\s*\d+(?:-\d+)?"
           r"|[가-힣]+\d*(?:대로|로|길)\s*\d+(?:-\d+)?(?![\d-]|\s*[가-힣]{0,2}길)"
           r"|[가-힣]+\d*(?:동|가|리)(?![가-힣])(?:\s*산?\s*\d+(?:-\d+)?)?")
_AREA = r"(?!서울|인천|경기도)[가-힣]{1,5}(?:시|군|구)(?:\s*[가-힣]{1,4}구)?\s+(?:[가-힣]+(?:읍|면)\s+)?"
_ADDRESS = re.compile(rf"(서울|경기|인천)(?:특별시|광역시|시|도)?\s+({_AREA})({_STREET})")
_LOCAL = re.compile(rf"\s*({_AREA})?({_STREET})")


def _street(text: str) -> str:
    """'개포로 109길5' → '개포로109길 5', '월계로372' → '월계로 372'."""
    text = re.sub(r"\s+", "", text)
    m = (re.fullmatch(r"([가-힣]+\d*로\d+[가-힣]{0,2}길)(\d+(?:-\d+)?)", text)
         or re.fullmatch(r"([가-힣]+\d*(?:로|길|동|가|리))(산?\d+(?:-\d+)?)", text))
    return f"{m.group(1)} {m.group(2)}" if m else text


def addresses_in(text: str | None) -> list[tuple[int, int, str]]:
    """글에 나오는 수도권 주소를 [(시작, 끝, '서울특별시 강남구 개포로109길 5')] 로."""
    out = []
    for m in _ADDRESS.finditer(text or ""):
        area = re.sub(r"\s+", " ", m.group(2)).strip()
        out.append((m.start(), m.end(), f"{REGION_FULL[m.group(1)]} {area} {_street(m.group(3))}"))
    return out


def road_address(text: str | None, gu: str | None = None) -> str | None:
    """주소만 적힌 칸을 온전한 주소로: ('강남구 헌릉로590길 10') → '서울특별시 강남구 헌릉로590길 10'."""
    found = addresses_in(text)
    if found:
        return found[0][2]
    m = _LOCAL.match(text or "")
    if not m:
        return None
    area = re.sub(r"\s+", " ", m.group(1) or gu or "").strip()
    region = "서울" if area in SEOUL_GU else "경기" if area.split(" ")[0] in GYEONGGI else None
    return f"{REGION_FULL[region]} {area} {_street(m.group(2))}" if region else None


def address_key(address: str | None) -> str | None:
    """같은 주소인지 견줄 때 쓰는 열쇠: 시·도 이름과 띄어쓰기 차이를 없앤다. 번호가 없으면 None."""
    found = addresses_in(address)
    m = re.match(r"\S+\s+(.+)", found[0][2]) if found else None
    return re.sub(r"\s+", "", m.group(1)) if m and re.search(r"\d$", m.group(1)) else None


# 공고 제목에 자주 나오는 동네·지구 이름 → 시·군·구 (헷갈리는 이름(위례·고덕 등)은 넣지 않음)
LANDMARKS = {
    "인천": {"청학": "연수구", "송도": "연수구", "연수": "연수구", "구월": "남동구", "논현": "남동구", "만수": "남동구",
             "검암": "서해구", "검단": "검단구", "청라": "서해구", "가정": "서해구", "루원": "서해구", "영종": "영종구", "운서": "영종구",
             "화수": "제물포구", "만석": "제물포구", "송림": "제물포구", "동인천": "제물포구", "인현": "제물포구",
             "주안": "미추홀구", "용현": "미추홀구",
             "학익": "미추홀구", "도화": "미추홀구", "부평": "부평구", "산곡": "부평구", "십정": "부평구", "삼산": "부평구",
             "계양": "계양구", "작전": "계양구", "효성": "계양구", "강화": "강화군"},
    "경기": {"동탄": "화성시", "봉담": "화성시", "향남": "화성시", "광교": "수원시", "호매실": "수원시", "당수": "수원시",
             "판교": "성남시", "분당": "성남시", "다산": "남양주시", "별내": "남양주시", "왕숙": "남양주시", "진접": "남양주시",
             "운정": "파주시", "교산": "하남시", "미사": "하남시", "감일": "하남시", "창릉": "고양시", "삼송": "고양시",
             "일산": "고양시", "지축": "고양시", "향동": "고양시", "덕은": "고양시", "장현": "시흥시", "목감": "시흥시",
             "배곧": "시흥시", "하중": "시흥시", "거모": "시흥시", "회천": "양주시", "옥정": "양주시", "고덕국제": "평택시",
             "한강신도시": "김포시", "풍무": "김포시", "고촌": "김포시", "양감": "화성시", "태전": "광주시", "고산": "의정부시",
             "평촌": "안양시", "냉천": "안양시", "과천": "과천시", "광명": "광명시", "의왕": "의왕시", "부천": "부천시",
             "대장": "부천시", "역곡": "부천시", "기흥": "용인시", "수지": "용인시", "처인": "용인시", "연천": "연천군"},
}


def place_in_text(text: str | None, region: str | None) -> str | None:
    """공고 제목 같은 글에서 시·군·구 찾기 ('남양주왕숙' → '남양주시', '고덕강일' 없음)."""
    if not text:
        return None
    if region in (None, "서울"):
        found = gu_in_text(text)
        if region == "서울":
            return found or next(iter(seoul_gus(text)), None)
        if found:
            return found
    names = GYEONGGI if region == "경기" else INCHEON if region == "인천" else GYEONGGI + INCHEON
    for name in sorted(names, key=len, reverse=True):
        if len(name) > 2 and name in text:
            return name
    for name in sorted(names, key=len, reverse=True):
        short = name[:-1]
        if len(short) >= 2 and short != "광주" and re.search(rf"(?:^|[^가-힣]|경기|인천){short}", text):
            return name
    for r in ([region] if region in LANDMARKS else list(LANDMARKS)):
        for spot, place in sorted(LANDMARKS[r].items(), key=lambda kv: len(kv[0]), reverse=True):
            if spot in text:
                return place
    return None


def tidy_contract(item: dict) -> None:
    """일정이 아닌 계약일을 뺀다.

    - 예비입주자 모집의 '계약 기간'은 빈집이 나와 순번이 오면 계약할 수 있는 기간이라 1~4년씩 잡혀 있다 → onCall 로만 남긴다.
    - 발표일보다 앞선 계약일은 일정을 정정하기 전의 값이다.
    """
    d = item["dates"]
    start, end = d.get("contract_start"), d.get("contract_end")
    if not start:
        return
    long = bool(end) and (date.fromisoformat(end) - date.fromisoformat(start)).days > 60
    if long or d.get("winner") and start < d["winner"]:
        d.pop("contract_start"), d.pop("contract_end", None)
        if long and "예비" in (item.get("name") or ""):
            item["onCall"] = True


def tidy_units(item: dict) -> None:
    """세대수를 '이번에 모집하는 수'로 맞춘다. 단지 전체 수는 unitsAll 로 따로 둔다.

    예비입주자·잔여세대 모집이나, 사전청약 몫이 빠진 본청약에서는 출처가 단지 전체 세대수를 준다 (801세대 단지에서 9세대 모집).
    """
    models, whole = item.get("models") or [], item.get("units")
    known = {(m.get("site"), m["type"]) for m in models if m.get("type") and m.get("units") is not None}
    if not whole or item.get("unitsBasis") == "모집" or any((m.get("site"), m.get("type")) not in known for m in models):
        return

    def count(rows: list[dict]) -> int:
        return sum((m.get("units") or 0) + (m.get("special") or 0) for m in rows)
    now = count(models)
    if not 0 < now < whole:
        return
    item.update(units=now, unitsAll=whole, unitsBasis="모집")
    for s in item.get("sites") or []:
        total, mine = s.pop("units", None), count([m for m in models if m.get("site") == s["name"]])
        s.update({k: v for k, v in (("units", mine), ("unitsAll", total)) if v})


def last_day(dates: dict) -> str | None:
    """공고가 실제로 끝나는 날: 접수 마감·발표·계약 중 가장 늦은 날.

    예비입주자 모집은 '순번이 오면 계약'이라 계약 기간이 몇 년씩 잡혀 있다 → 계약은 시작 후 60일까지만 센다.
    """
    ends = [dates[k] for k in ("end", "winner") if dates.get(k)]
    start, end = dates.get("contract_start"), dates.get("contract_end")
    if start and end:
        end = min(end, (date.fromisoformat(start) + timedelta(days=60)).isoformat())
    if end or start:
        ends.append(end or start)
    return max(ends, default=None)


def still_relevant(dates: dict, days: int = 14) -> bool:
    """마지막 일정(last_day)이 오늘-days 이후면 True. 끝나는 날이 없으면 True (판단 불가는 살려 둔다).

    build.keep 과 같은 기준이라, 여기서 False 인 공고는 어차피 화면에서 빠진다 → 상세 조회를 아낀다.
    """
    end = last_day(dates)
    return end is None or end >= (kst_today() - timedelta(days=days)).isoformat()
