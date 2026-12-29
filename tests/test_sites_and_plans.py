"""단지별 정보와 평면도: 일정 읽기, SH 공급표·SH주택정보·전자팸플릿, GH 상세, 평면도 쪽 판별.

보기로 쓴 글·이름은 실제 공고와 게시판에서 틀리기 쉬웠던 것들이다.
"""
import json
import re
from datetime import date

import pytest

from collector import build, common, gh, pdfplans, planpage, plans, schedule, sh, shhouse, shpamphlet, shpdf


# ---- 일정 읽기 --------------------------------------------------------------

def test_schedule_steps_and_side_ways():
    """순위별 접수일은 나눠서 보여 주고, 방문접수(일부만 해당)는 대표 기간에 넣지 않는다."""
    text = "■ 청약접수 - 1순위 : 2026.12.14.(월) 10:00 ~ 12.16.(수) 17:00 - 2순위 : 2026.12.17.(목) 10:00 ~ 12.18.(금) 17:00 ■ 당첨자 발표 : 2027.03.05.(금)"
    got = schedule.read(text, "2026-12-01")
    assert (got["start"], got["end"], got["winner"]) == ("2026-12-14", "2026-12-18", "2027-03-05")
    assert [(s["label"], s["start"], s["end"]) for s in got["steps"]] == [("1순위", "2026-12-14", "2026-12-16"), ("2순위", "2026-12-17", "2026-12-18")]
    assert "steps" not in schedule.dates_of(got) and schedule.extras_of(got) == {"steps": got["steps"]}

    got = schedule.read("인터넷 청약접수 : 2026.12.14 ~ 12.16 방문접수 : 2026.12.21 ~ 12.22", "2026-12-01")
    assert (got["start"], got["end"]) == ("2026-12-14", "2026-12-16")


def test_schedule_ignores_dates_that_are_not_application():
    """서류심사 발표·서류제출·기준일은 접수일도 당첨 발표일도 아니다."""
    got = schedule.read("신청기간 : 2026.12.10 ~ 12.12 / 서류심사대상자 발표 : 2026.12.24 / 서류제출 : 2026.12.28 ~ 12.30 / 당첨자 발표 : 2027.04.09", "2026-12-01")
    assert (got["start"], got["end"], got["winner"]) == ("2026-12-10", "2026-12-12", "2027-04-09")
    assert schedule.read("신청일 2026.12.01 현재 만 19세 이상인 자", "2026-12-01") == {}


def test_schedule_flow_year_end_and_rolling():
    flow = "모집공고 ⇨ 서류접수 ⇨ 자격심사 ⇨ 당첨자 발표 26.12.14 26.12.21 ~ 26.12.23 27.1월 중 27.02.19"
    got = schedule.read(flow, "2026-12-14")
    assert (got["start"], got["end"], got["winner"]) == ("2026-12-21", "2026-12-23", "2027-02-19")
    got = schedule.read("접수기간 : 2026.12.28 ~ 1.4", "2026-12-20")
    assert (got["start"], got["end"]) == ("2026-12-28", "2027-01-04")
    got = schedule.read("■ 접수기간 : 공고일부터 잔여세대 소진 시까지 상시 접수", "2026-12-20")
    assert got.get("rolling") is True and got["start"] == "2026-12-20" and "end" not in got


# ---- 주소 -------------------------------------------------------------------

def test_addresses():
    text = "강남개포시영 서울특별시 강남구 개포로109길 5 / 신내 서울시 중랑구 신내로 211"
    assert [a for _, _, a in common.addresses_in(text)] == ["서울특별시 강남구 개포로109길 5", "서울특별시 중랑구 신내로 211"]
    assert common.road_address("헌릉로590길 10", "강남구") == "서울특별시 강남구 헌릉로590길 10"
    assert common.address_key("서울특별시 강남구 개포로109길 5") == common.address_key("서울시 강남구 개포로 109길 5")
    assert common.address_key("서울특별시 강남구 개포로109길 5") != common.address_key("서울특별시 강남구 개포로109길 15")
    assert common.seoul_gus("서울공릉, 서울양원") == ["노원구", "중랑구"]


# ---- SH 공고문 공급표 ---------------------------------------------------------

SUPPLY = [
    ["자치구", "단지명", "공급유형", "공급구분", "공급호수", "", "임대가격(천원)", "월임대료(원)"],
    ["", "", "", "", "계", "예비", "보증금", ""],
    ["강 남 구", "디에이치 포레센트", "59", "신혼부부", "12", "24", "251,000", "864,000"],
    ["", "", "", "고령자", "3", "6", "238,000", "820,100"],
    ["양천", "신정 파크샤인", "26", "청 년 소득있음", "5", "10", "61,200", "214,500"],
    ["", "", "26S", "주거약자", "1", "2", "57,800", "202,000"],
    ["합계", "", "", "", "21", "42", "", ""],
]


def test_sh_supply_table():
    rows = shpdf._read_supply(SUPPLY)
    assert [(r["gu"], r["site"], r["type"], r.get("target"), r["units"]) for r in rows] == [
        ("강남구", "디에이치 포레센트", "59", "신혼부부", 12), ("강남구", "디에이치 포레센트", "59", "고령자", 3),
        ("양천구", "신정 파크샤인", "26", "청년(소득있음)", 5), ("양천구", "신정 파크샤인", "26S", "주거약자용", 1)]
    assert (rows[0]["deposit"], rows[0]["monthly"], rows[0]["reserve"]) == (25100, 864000, 24)
    # 가점표처럼 보증금·호수가 없는 표는 공급표가 아니다
    assert shpdf._read_supply([["구분", "단지명", "배점"], ["1", "신정 파크샤인", "3"], ["2", "숲에리움", "2"]]) == []


def test_sh_supply_with_rent_grades():
    """청년안심주택: 같은 집이라도 순위·소득에 따라 임대료가 다르고, 단지 이름 칸에 주소를 함께 적는다."""
    grades = shpdf._read_grades([["임대료 구분", "임대료 수준", "청년계층", "신혼부부 계층"], ["A", "시중시세 30%", "1순위", "소득50%이내, 수급계층 (수급자 포함)"],
                                 ["B", "시중시세 50%", "2,3순위", "소득 70%이내 (배우자 소득있는 경우 90% 이하)"], ["C", "시중시세 60%", "-", "소득 80%이내, 수급계층"]])
    assert grades == {"A": {"청년": "1순위", "신혼": "소득 50% 이내"}, "B": {"청년": "2·3순위", "신혼": "소득 70% 이내"}, "C": {"신혼": "소득 80% 이내"}}
    head = [["단지명", "공급 유형 (㎡)", "평면 유형 (㎡)", "신청 자격", "공급 호수 (실)", "임 대 료 구 분", "임대조건", "", "", ""],
            ["", "", "", "", "", "", "임대보증금(천원)", "", "", "월임대료 (원)"], ["", "", "", "", "", "", "계", "계약금 (20%)", "잔금 (80%)", ""]]
    rows = head + [["강변스카이타워 광진구 구의동 587-6", "18A", "18.95", "청년", "78", "A", "32,850", "6,570", "26,280", "145,000"], ["", "", "", "", "", "B", "54,750", "10,950", "43,800", "242,000"],
                   ["더원역삼 (강남구 역삼동 738-29)", "30.19", "30.19", "신혼I", "1", "A", "72,270", "14,454", "57,816", "252,000"], ["", "30.4", "30.40A 30.40B", "신혼II", "1", "C", "72,720", "14,544", "58,176", "254,000"]]
    out = shpdf._read_supply(rows, grades)
    assert [(r["type"], r["target"], r.get("units"), r["excl"], r["deposit"], r["monthly"]) for r in out] == [
        ("18A", "청년 1순위", 78, 18.95, 3285, 145000), ("18A", "청년 2·3순위", None, 18.95, 5475, 242000),
        ("30.19", "신혼부부Ⅰ 소득 50% 이내", 1, 30.19, 7227, 252000), ("30.4", "신혼부부Ⅱ 소득 80% 이내", 1, 30.4, 7272, 254000)]
    item = {"targets": []}
    shhouse.apply_supply(item, {"rows": out})
    assert [(s["name"], s["gu"], s["address"], s["units"]) for s in item["sites"]] == [
        ("강변스카이타워", "광진구", "서울특별시 광진구 구의동 587-6", 78), ("더원역삼", "강남구", "서울특별시 강남구 역삼동 738-29", 2)]
    assert item["units"] == 80 and item["targets"] == ["청년", "신혼·신생아"]
    assert common.road_address("용산구 한강로 2가 2-350") == "서울특별시 용산구 한강로2가 2-350" and common.road_address("서대문구 충정로3가 72-1") == "서울특별시 서대문구 충정로3가 72-1"
    assert shhouse._gu_of("동대문구 장안동 418-1 (동대문구 장안동 418-1)")[0] == "동대문구 장안동 418-1" and shhouse._gu_of("세곡2지구3단지(래미안포레)") == ("세곡2지구3단지(래미안포레)", None, None)


def test_youth_housing_pamphlets():
    """청년안심주택: 제목에는 이름을 줄여 적고, 쪽에는 지번이 첫 쪽에만 확실히 적혀 있다."""
    rows = [["9", "1", "2026-12-28", "2026년 3차 청년안심주택(공공임대)_E.SEO(이.서)(이서)"], ["8", "1", "2026-01-06", "해링턴플레이스 노원 센트럴"],
            ["7", "1", "2025-04-09", "2025년 1차 청년안심주택(공공임대) 신규공급 단지(도곡 더써밋타워, 광운대역 다움하우스)"], ["6", "1", "2025-04-08", "청년안심주택(공공임대) 하트리움"],
            ["5", "1", "2024-07-26", "2024년 2차 청년안심주택(공공임대) 공급 단지(Lumino, 이니티움, 옥산, 마에스트로, 사당동 1044-1)"],
            ["4", "1", "2023-03-31", "2023년 1차 역세권청년주택(공공임대) 전자팸플릿"], ["3", "1", "2024-08-29", "제45차 장기전세주택 (호반써밋 개봉)"]]
    files = lambda key, place, gu: [(row[0], single) for row, single in shpamphlet.youth_files(rows, key, place, gu)]  # noqa: E731
    assert files("이서", "마포구염리동172-10", "마포구") == [("9", True), ("7", False), ("5", False), ("4", False)]
    assert files("태릉입구역이니티움", "노원구공릉동684-41", "노원구") == files("사당역코브", "동작구사당동1044-1", "동작구") == [("5", False), ("7", False), ("4", False)]
    assert files("해링턴플레이스노원센트럴", "노원구상계동690", "노원구")[0] == ("8", True) and files("하트리움", "", None)[0] == ("6", True)
    assert files("광운대역현대프라힐스", "노원구월계동410-3", "노원구") == [("7", False), ("5", False), ("4", False)]   # 이름이 바뀌었을 수 있다 → 묶음들을 열어 지번으로 찾는다
    assert files("더써밋타워", "동작구노량진동54-1", "동작구")[0] == ("7", False) and not shpamphlet.is_alias("도곡더써밋타워", "더써밋타워", "동작구")
    assert shpamphlet.places_in("용산구 한강로 2가 426 용산베르디움, 은평구 불광동 302-13 / 전용 17.65㎡") == {"용산구한강로2가426", "은평구불광동302-13"}

    page = lambda n, text, view=False, keys=(): {"page": n, "text": text, "keys": list(keys), "view": {"type": "17", "keys": list(keys)} if view else None}  # noqa: E731
    flow = [page(1, "청년안심주택 Lumino816 이니티움"), page(2, "지역조감도 은평구 불광동 302-13", keys=["lumino816"]), page(3, "17A", True), page(4, "17D", True),
            page(5, "지역조감도 중랑구 묵동 165 세이지움"), page(6, "18A 은평구 불광동 302-13", True, ["lumino816"]),   # 머리글에 앞 단지의 지번이 잘못 남은 쪽
            page(7, "상기 단지조감도는 개략도", keys=["태릉입구역이니티움"]), page(8, "19A", True),
            page(9, "지역조감도 강남구 도곡동 954-17 도곡 더써밋타워", keys=["더써밋타워"]), page(10, "18", True),                 # 이름이 들어 있어도 다른 동
            page(11, "지역조감도 동작구 대방동 403-14 골든노블레스", keys=["골든노블레스"]), page(12, "18", True)]               # 번지만 다른 같은 단지
    shpamphlet.by_place(flow, {"lumino816": "은평구불광동302-13", "태릉입구역이니티움": "노원구공릉동684-41", "더써밋타워": "동작구노량진동54-1", "골든노블레스": "동작구대방동403-16"})
    assert [x["view"]["keys"] for x in flow if x["view"]] == [["lumino816"], ["lumino816"], [], ["태릉입구역이니티움"], [], ["골든노블레스"]]
    book = lambda: [page(1, "단지조감도"), page(2, "BONUM HAUS 15.91A", True), page(3, "BONUM HAUS 화곡(강서구 화곡동 401-1)")]  # noqa: E731
    for alone, keys in ((True, ["보눔하우스화곡"]), (False, [])):   # 이름은 영어로만, 지번은 맨 뒤에만 적힌 팸플릿
        shpamphlet.by_place(flow := book(), {"보눔하우스화곡": "강서구화곡동401-1"}, alone)
        assert flow[1]["view"]["keys"] == keys


def test_one_pamphlet_per_type():
    """같은 집이 여러 팸플릿에 있으면 하나만: 전용면적까지 같은 그림이 있는 것, 그다음 앞 차례의 것."""
    view = lambda url, area: {"page": 1, "type": "17", "label": "17", "weak": False, "keys": ["하트리움"], "areas": [area], "url": url}  # noqa: E731
    shown = {"a": [view("plans/a.webp", 17.2)], "b": [view("plans/b.webp", 17.51)], "c": [view("plans/c.webp", 17.51)]}
    reader = type("R", (), {"views": lambda self, url, names: shown[url]})()
    m = {"names": ["하트리움"], "site": "하트리움", "lacking": [("17", False, "17.51")], "pages": {"c": (2, {"하트리움"}), "a": (0, {"하트리움"}), "b": (1, {"하트리움"})}}
    shots, sure = shpamphlet._shots(m, reader)
    assert [(s["url"], s["types"]) for s in shots] == [("plans/b.webp", ["17"])] and sure
    m["lacking"] = [("17", False, "17.99")]
    assert [s["url"] for s in shpamphlet._shots(m, reader)[0]] == ["plans/a.webp"] and not shpamphlet._shots(m, reader)[1]
    named = [{"label": x} for x in ("23A 확장형", "23B 확장형")]
    assert shpamphlet._named(named, "23B") == shpamphlet._named(named, "23B-2") == named[1:] and shpamphlet._named(named, "23") == named


def test_sh_house_pictures_match_type():
    shots = [("집", "14A", "https://x/1_2_14A.jpg"), ("집", "", "https://x/20221019_168_16.27%ED%83%80%EC%9E%85.JPG"), ("집", "", "https://x/20221019_171_16.48.JPG")]
    assert shhouse.exact_shots({"type": "14B", "excl": 14.1}, shots[:1]) == [] and shhouse.exact_shots({"type": "14", "excl": 14.1}, shots[:1]) == shots[:1]
    assert shhouse.exact_shots({"type": "16", "excl": 16.27}, shots[1:]) == shots[1:2] and shhouse.exact_shots({"type": "16", "excl": 16.9}, shots[1:]) == shots[1:]
    assert shhouse.supply_types({"type": "32", "excl": 32.34}, ["16.32", "32.34", "32.93"]) == ["32.34"]
    houses = [{"name": "더써밋타워", "address": "서울특별시 동작구 장승배기로 174"}, {"name": "서해그랑블", "aka": "구산주택(은평구 구산동 198-3)", "address": "서울특별시 은평구 서오릉로 165"}]
    store = type("S", (), {"find": lambda self, address: []})()
    match = lambda name, gu: [h["name"] for h in shhouse.match_houses({"name": name, "gu": gu, "address": f"서울특별시 {gu} 가나동 1-2"}, houses, store)]  # noqa: E731
    assert match("도곡 더써밋타워", "강남구") == [] and match("더써밋 타워", "동작구") == ["더써밋타워"] and match("구산주택", "은평구") == ["서해그랑블"]


def test_sh_sizes_from_supply_table():
    """임대 조건 표의 면적 오타(25형 23.35㎡)는 앞쪽 공급 현황 표의 값으로 바로잡는다."""
    head = [["단지명", "공급 유형 (㎡)", "공급 호수 (실)", "면적(㎡)", "", "", "", "난방 방식"], ["", "", "", "공급면적", "", "기타 공용", "합계", ""], ["", "", "", "주거전용", "주거공용", "", "", ""]]
    sizes = shpdf._read_sizes(head + [["리마크빌 마포 마포구 염리동 85-2", "25", "54", "25.35", "12.99", "18.13", "56.48", "개별"], ["", "45", "20", "45.09", "21.98", "32.25", "99.33", ""],
                                      ["미아 헤리츠타워 성북구 하월곡동 80-55", "19", "73", "19.86", "14.02", "12.83", "46.72", ""], ["리스트강남 (강남구 논현동 202-7)", "14 (14A-1)", "2", "14.29", "1", "2", "3", ""]])
    assert [(s["type"], s["excl"]) for s in sizes] == [("25", 25.35), ("45", 45.09), ("19", 19.86), ("14", 14.29), ("14A", 14.29), ("14A-1", 14.29)]
    assert shpdf._detail("14A-1 14A-2") == "14A" and shpdf._detail("14B-1") == "14B-1" and shpdf._detail("18.24") is None and shpdf._detail("22.65, 22.65B") is None
    row = lambda site, typ, excl: {"site": site, "type": typ, "excl": excl, "units": 1, "deposit": 100}  # noqa: E731
    item = {}
    shhouse.apply_supply(item, {"sizes": sizes, "rows": [row("리마크빌 마포 마포구 염리동 85-2", "25", 23.35), row("하월곡동역세권청년주택 성북구 하월곡동 80-55", "19", 19.8),
                                                         row("리스트강남 (강남구 논현동 202-7)", "14", 14.0), row("옥산 그린타워 (광진구 구의동 587-64)", "32M", 15.96)]})
    assert [m["excl"] for m in item["models"]] == [25.35, 19.86, 14.29, 15.96]


def test_sh_places_and_site_info():
    places = shpdf._read_places([["단지명", "자치구", "소재지"], ["디에이치 포레센트", "강남구", "개포로109길 69"], ["신정 파크샤인", "양천구", "신정중앙로 86"]])
    assert places == [{"name": "디에이치 포레센트", "address": "서울특별시 강남구 개포로109길 69"}, {"name": "신정 파크샤인", "address": "서울특별시 양천구 신정중앙로 86"}]
    item = {"id": "sh:rent:1", "source": "SH", "targets": []}
    shhouse.apply_supply(item, {"rows": shpdf._read_supply(SUPPLY), "places": places})
    assert item["gu"] == "강남구" and item["gus"] == ["강남구", "양천구"] and item["address"] is None
    assert item["units"] == 21 and item["unitsBasis"] == "모집" and item["area"] == "26~59㎡"
    assert item["rent"] == {"deposit": 5780, "monthly": 202000}
    assert [(s["name"], s["units"], s["address"]) for s in item["sites"]] == [
        ("디에이치 포레센트", 15, "서울특별시 강남구 개포로109길 69"), ("신정 파크샤인", 6, "서울특별시 양천구 신정중앙로 86")]


# ---- SH주택정보 ---------------------------------------------------------------

def test_sh_site_names():
    assert shhouse.name_key("초행지붕-미아-2(미아동 791-1614)") == "초행지붕미아2"
    assert shhouse.name_key("이편한세상 화랑대 아파트") == shhouse.name_key("e편한세상화랑대")
    assert shhouse.members("강일2지구 - 고덕리엔파크1~3단지") == ["고덕리엔파크1단지", "고덕리엔파크2단지", "고덕리엔파크3단지"]
    assert shhouse.members("마곡지구 - 마곡엠밸리 2,14단지") == ["마곡엠밸리2단지", "마곡엠밸리14단지"]
    assert shhouse.same_name("천왕 이펜하우스 7단지", "천왕이펜하우스7")
    assert not shhouse.same_name("마곡엠밸리 1단지", "마곡엠밸리 11단지")


def test_sh_picture_labels():
    url = "https://www.i-sh.co.kr/houseinfo/upload/123_1_{}.jpg"
    assert shhouse.picture_label("도면(59A)", url.format("a"), "59") == "59A"
    assert shhouse.picture_label("84C확장형", url.format("a"), "84") == "84C 확장형"
    assert shhouse.picture_label("평면", url.format("84B1"), "59") is None         # 59 칸에 잘못 올라온 84B1
    assert shhouse.picture_label("조감도", url.format("a"), "59") is None
    assert shhouse.supply_types({"type": "26S"}, ["26", "26S", "41"]) == ["26S"]   # 주거약자용은 섞지 않는다
    assert shhouse.supply_types({"type": "114"}, ["114A", "114B", "84"]) == ["114A", "114B"]


class FakeHouseInfo:
    """SH주택정보 흉내: 공고 1번은 두 단지를 모집하고, 그중 한 곳만 세대 도면이 있다."""
    calls: list = []

    def post(self, url, data=None, **_):
        self.calls.append(url.rsplit("/", 1)[-1])
        homes = {"100": {"biznsCd": "100", "biznsViewNm": "디에이치포레센트", "addr": "서울특별시 강남구 개포로109길 69", "hsTyLst": "59A|59B", "posX": "37.4951", "posY": "127.0783", "cocwDt": "2021-01"},
                 "200": {"biznsCd": "200", "biznsViewNm": "신정파크샤인", "addr": "서울특별시 양천구 신정중앙로 86", "hsTyLst": "26|26S", "posX": "37.5205", "posY": "126.8569", "cocwDt": "2020-11"}}
        if url.endswith("selectNoticeInProgressList.do"):
            result = [{"seq": 1, "biznsCd": "100,200"}]
        elif url.endswith("selectHouseRentWithFilter.do"):
            result = [homes[c] for c in (data.get("biznsCds") or "").split(",") if c in homes]
        elif url.endswith("selectSplyTyImgInfo.do"):
            result = [{"imgNm": f"도면({data['splyTy']})", "imgPath": "/upload/", "imgNewFileNm": f"{data['splyTy']}.jpg"}] if data["biznsCd"] == "100" else []
        else:
            result = []

        class Resp:
            status_code, headers = 200, {"content-type": "application/json"}

            @staticmethod
            def json():
                return {"result": result}
        return Resp()


def test_sh_houses_attach(tmp_path, monkeypatch):
    monkeypatch.setattr(shhouse, "PAUSE", 0)
    places = [{"name": "디에이치 포레센트", "address": "서울특별시 강남구 개포로109길 69"}, {"name": "신정 파크샤인", "address": "서울특별시 양천구 신정중앙로 86"}]

    def item():
        one = {"id": "sh:rent:1", "source": "SH", "targets": []}
        shhouse.apply_supply(one, {"rows": shpdf._read_supply(SUPPLY), "places": places})
        return one
    n, session = item(), FakeHouseInfo()
    missing = shhouse.attach([n], session, tmp_path)
    first, second = n["sites"]
    assert first["geo"] == [37.4951, 127.0783] and first["built"] == "2021-01" and second["geo"] == [37.5205, 126.8569]
    assert [(p["site"], p["types"], p["label"], p["src"]) for p in n["plans"]] == [
        ("디에이치 포레센트", ["59"], "59A", "SH주택정보"), ("디에이치 포레센트", ["59"], "59B", "SH주택정보")]
    assert [(m["site"], m["types"]) for m in missing] == [("신정 파크샤인", ["26", "26S"])]  # 팸플릿에서 이어서 찾는다
    assert "_near" not in first
    # 두 번째 실행은 저장해 둔 것을 쓴다: 진행 중인 공고 목록만 다시 묻는다
    session.calls.clear()
    shhouse.attach([item()], session, tmp_path)
    assert session.calls == ["selectNoticeInProgressList.do"]


# ---- SH 전자팸플릿 -------------------------------------------------------------

BOARD = """<script>initParam.downList = [{"seq":"282732","fileSeq":"1"},{"seq":"217510","fileSeq":"2"}];</script>
<table id="listTb"><tbody>
<tr><td class="num">2</td><td><a class="ellipsis" onclick="existFile('0')">제46차 장기전세주택(청계SK뷰)</a></td><td class="num">2025-06-30</td></tr>
<tr><td class="num">1</td><td><a class="ellipsis" onclick="existFile('1')">2020년 1차 행복주택 신규 공급 단지(숲에리움, 신정파크샤인)</a></td><td class="num">2020-03-30</td></tr>
<tr><td class="num">0</td><td><a class="ellipsis">파일 없는 글</a></td><td class="num">2020-01-01</td></tr>
</tbody></table>"""
COMBINED = "2020년 1차 행복주택 신규 공급 단지(숲에리움, 강동리엔파크11, 신정파크샤인, 동소문동7가2-26, 미아동791-1614, 미아동15-29)"


def test_pamphlet_board():
    assert shpamphlet.parse_board(BOARD) == [["282732", "1", "2025-06-30", "제46차 장기전세주택(청계SK뷰)"],
                                             ["217510", "2", "2020-03-30", "2020년 1차 행복주택 신규 공급 단지(숲에리움, 신정파크샤인)"]]


@pytest.mark.parametrize("title,key,gu,score,alone", [
    ("재건축 시프트(래미안 그레이튼(장기전세))", "래미안그레이튼", "강남구", 3, True),
    ("재건축 시프트(래미안 그레이튼 2차)", "래미안그레이튼", "강남구", 0, False),                      # 2차는 다른 단지
    ("재건축 시프트(서초두산위브트레지움)", "두산위브트레지움", "동작구", 0, False),                    # 서초구 단지다
    ("신반포자이(제5차 장기전세주택2)", "반포자이", "서초구", 0, False),
    ("제34차 장기전세주택(묵동 이편한세상화랑대, 고덕숲아이파크)", "e편한세상화랑대", "중랑구", 3, False),
    ("개봉푸르지오 중계한화꿈에그린 방배롯데캐슬아르떼(장기전세)", "방배롯데캐슬아르떼", "서초구", 3, False),  # 쉼표 없이 세 단지
    ("신내2지구(신내데시앙(장기전세))", "신내데시앙", "중랑구", 3, True),
    (COMBINED, "미아동15929", "강북구", 2, False),                                                    # 제목에 숫자 하나를 빠뜨렸다
])
def test_pamphlet_title_matching(title, key, gu, score, alone):
    assert shpamphlet.place_in(title, key, gu) == (score, alone)


def test_pamphlet_names_to_look_for():
    def names(site, title, gu):
        return shpamphlet._wish({"keys": shpamphlet.site_keys([site]), "sizes": {"26"}}, title, gu)
    assert names("신정 파크샤인", COMBINED, "양천구")["names"] == {"신정파크샤인", "신정동행복주택"}      # 쪽에는 '신정동 행복주택' 으로만 적혀 있다
    assert names("초행지붕-미아(미아동 159-29)", COMBINED, "강북구")["names"] == {"미아동15929"}
    lone = names("신내데시앙", "신내2지구(신내데시앙(장기전세))", "중랑구")
    assert lone["single"] and lone["names"] == {"신내2지구", "신내데시앙"}
    assert "신길역봉주르" in shpamphlet.site_keys(["신길역봉주르오피스텔(영등포동 1가 31-3)"])


def test_pamphlet_body_names():
    has = lambda text, key: shpamphlet.Body(text).has(key)  # noqa: E731
    assert has("힐 스테이 트 장승 트 장승 배 기 역 ] _ 2", "힐스테이트장승배기역")     # 그림에서 거듭 읽힌 토막
    assert has("청 계 아 뷰 39", "청계sk뷰") and has("서초교대 6편한세상의 앞선", "서초교대e편한세상")
    assert not has("신월동 행복주택", "신정동행복주택")
    assert not has("신내데시앙 2단지", "신내데시앙") and not has("마곡엠밸리 11단지", "마곡엠밸리1")
    assert has("마곡엠밸리 1단지 59A", "마곡엠밸리1")


def test_pamphlet_file_under_next_post():
    """2015년에 한꺼번에 올린 옛 글들은 파일이 한 칸 밀려 있다 → 다음 글의 파일도 열어 보되, 적힌 이름으로 정한다."""
    rows = [["54", "1", "2015-02-27", "재건축 시프트(온수 힐스테이트)"], ["53", "1", "2015-02-27", "재건축 시프트(래미안 그레이튼)"], ["300", "1", "2026-01-02", "잠실르엘"]]
    assert shpamphlet.next_post(rows, rows[1])[0] == "54"
    assert shpamphlet.next_post(rows, rows[2]) is None
    bodies = [shpamphlet.Body(t) for t in ("래미안 그레이튼", "래미안 그레이튼 단지배치도", "평면도 59", "온수역")]
    groups = [["온수힐스테이트"], ["래미안그레이튼"]]
    assert shpamphlet.owner(bodies, groups, ["래미안그레이튼", "온수힐스테이트"]) == ["래미안그레이튼"]
    assert shpamphlet.owner([shpamphlet.Body("평면도 59")], groups, []) == []


def test_pamphlet_sections():
    """이름이 안 적힌 평면도 쪽은 같은 묶음·바로 앞 쪽의 이름을 물려받되, 앞 단지 이름이 다음 단지로 넘어가면 안 된다."""
    title = "행복주택 (강일리버파크(강일11단지), 천왕이펜하우스(천왕7단지), 서초선포레(내곡도시형생활주택))"
    page = lambda n, text="", keys=(), kind=None: {"page": n, "text": text, "keys": list(keys),  # noqa: E731
                                                   "view": {"type": kind, "keys": list(keys)} if kind else None}
    flow = [page(9, "19㎡A 4세대 20㎡A 6세대 29㎡ 20세대"), page(10, kind="19", keys=["내곡도시형생활주택"]), page(13, kind="29"), page(13, kind="41"),
            page(14, "내곡 도시형 생활주택 29㎡", ["내곡도시형생활주택"]), page(18, "천왕지구 단지배치도 29㎡"), page(19, kind="29")]
    shpamphlet.by_section(flow, title)
    assert [x["view"]["keys"] for x in flow if x["view"]] == [["내곡도시형생활주택"], ["내곡도시형생활주택"], [], []]


@pytest.mark.parametrize("name,lot", [
    ("마곡엠밸리 2단지", "마곡지구2"), ("마곡엠밸리10단지", "마곡지구10"), ("서초더샵포레", "내곡지구1"), ("세곡2-4", "세곡2지구4"),
    ("세곡2지구3단지(래미안포레)", "세곡2지구3"), ("신내데시앙포레", "신내3지구2"), ("박석고개 1-1단지", "은평2지구12"), ("신내데시앙", None), ("역삼자이", None)])
def test_old_district_names(name, lot):
    assert shpamphlet.lot_of(name) == lot


@pytest.mark.parametrize("title,lots", [
    ("마곡지구1.2.3단지(장기전세)", {"마곡지구": {"1", "2", "3"}}),
    ("마곡지구 8, 10-1, 11, 12단지 장기전세주택", {"마곡지구": {"8", "10", "11", "12"}}),
    ("마곡지구 1~7.14.15단지", {"마곡지구": {"1", "2", "3", "4", "5", "6", "7", "14", "15"}}),
    ("내곡지구 1단지,세곡2지구 1단지", {"내곡지구": {"1"}, "세곡2지구": {"1"}}),
    ("신내3-1단지(국민임대)2013.09.16 입주자 모집공고용", {"신내3지구": {"1"}}),
    ("천왕2지구 (장기전세)", {"천왕2지구": set()}),                                             # 번호가 없으면 지구 전체
    ("은평뉴타운 마고정(2지구 3단지 동부센트레빌)3단지(2_11BL)", {"은평2지구": {"11"}}),
    ("마곡엠밸리 17단지(제5차 장기전세주택2)", {}), ("신내3지구 1단지 상가", {}), ("신내2지구(신내데시앙(장기전세))", {})])
def test_districts_in_pamphlet_titles(title, lots):
    assert shpamphlet.lots_in(title) == lots


def test_which_complex_a_page_belongs_to():
    """번호는 한 번 나오면 다음 번호가 나올 때까지 이어진다. 머리글에 늘어놓은 번호('마곡지구 4,5,6단지')는 팸플릿 전체를 가리킨다."""
    assert shpamphlet.lot_on("마곡지구 4,5,6,7,15단지 ● 9") == ("마곡지구", None)
    assert shpamphlet.lot_on("13 내곡지구 2·6단지 2단지 공공분양주택") == ("내곡지구", "2") and shpamphlet.lot_on("1단지 2단지") == (None, "?")
    page = lambda n, text, plan=False: {"page": n, "text": text, "view": {"type": "59"} if plan else None}  # noqa: E731
    flow = [page(1, "마곡지구 4,5단지"), page(2, "4단지 단지배치도"), page(3, "59A", True), page(4, "마곡지구 4,5단지 84B", True),
            page(5, "", True), page(5, "5단지 59A", True), page(6, "4단지 5단지 청약 안내"), page(7, "59A", True)]
    assert shpamphlet.by_lot(flow, "마곡지구4.5단지(장기전세)") == [None, "마곡지구4", "마곡지구4", "마곡지구4", "마곡지구5", "마곡지구5", None, None]
    assert shpamphlet.by_lot([page(1, "단위세대 평면도 59A", True)], "마곡지구14단지(장기전세)") == ["마곡지구14"]


def test_exact_area_wins():
    """같은 59㎡ 라도 59.79㎡ 를 모집하면 59.79㎡ 의 평면도만. 여러 단지를 한 줄로 모집하면 면적이 같은 것만 믿는다."""
    view = lambda label, *areas, **more: {"type": label[:2], "label": label, "areas": list(areas), **more}  # noqa: E731
    views = [view("59A", 59.7922), view("59B3", 59.83), view("84C", 84.92), view("84", 84.5, guess=84.5)]
    pick = lambda size: [v["label"] for v in shpamphlet.closest(views, size)]  # noqa: E731
    assert pick("59.79") == ["59A"] and pick("59") == ["59A", "59B3"] and pick("59.60") == ["59A", "59B3"] and pick("59.60!") == []
    assert pick("84.50") == ["84"] and pick("84") == ["84C"]
    assert shpamphlet.same_size(59.9876, 59.98) and shpamphlet.same_size(59.9876, 59.99) and not shpamphlet.same_size(59.9876, 59.97)


def test_pages_without_a_readable_label():
    """이름표나 방 이름이 그림이라 안 읽혀도, 찾는 전용면적의 면적표가 있으면 그 집의 평면도다. 여러 집을 늘어놓은 표는 아니다."""
    assert shpamphlet.one_home("80 65.7595 용 14.8331 적 80.5926 기타 27.2443 계약 107.8369", 65.76)          # 전용 + 공용 = 공급
    assert shpamphlet.one_home("전 용 면적 84,9907 공용면적 109.747", 84.99)                                      # 점이 쉼표로 읽혔다
    assert shpamphlet.one_home("주 거 전 음 면 적 4499 ㅠ 15.91 39.90 계약면적 100.80", 44.99)                    # 점이 안 읽혔고 공급면적이 없다
    assert not shpamphlet.one_home("65.7595 14.8331 80.5926", 65.70) and not shpamphlet.one_home("침실 주방 59.98", 59.98)
    table = " ".join(f"{59 + i / 10:.2f} {20 + i / 10:.2f} {79 + i / 5:.2f}" for i in range(9))
    assert not shpamphlet.one_home(table, 59.10)


# ---- 평면도 쪽 판별 -------------------------------------------------------------

def test_plan_page_label():
    words = [(40.0, "59", (100, 100, 150, 140)), (22.0, "A", (155, 105, 170, 135)), (9.0, "84B", (10, 10, 30, 20))]
    assert planpage.label_of(words) == ("59", "A")
    rooms = "침실 거실 주방 욕실 현관 "
    assert planpage.judge(("59", "A"), rooms + "확장형 전용면적 59.98㎡") == {"type": "59", "label": "59A 확장형", "weak": False}
    assert planpage.judge(("59", "B"), rooms + "비확장형 전용면적 59.86㎡")["label"] == "59B 비확장형"
    assert planpage.judge(("29", "AS"), rooms)["weak"] is True
    assert planpage.judge(("80", "A"), rooms + "전용면적 65.76㎡ 공급면적 80.12㎡")["type"] == "65"   # 옛 팸플릿은 공급면적으로 부른다
    assert planpage.judge(("59", "A"), rooms + "전용면적 84.97㎡") is None
    assert planpage.judge(("59", "A"), "단지배치도 59㎡ 120세대") is None


def test_plans_need_same_site_and_type():
    item = {"models": [{"type": "59", "site": "가"}, {"type": "59", "site": "나"}, {"type": "84A", "site": "가"}]}
    plans.add(item, [{"url": "u1", "types": ["59"], "site": "가", "src": "SH 팸플릿"}, {"url": "u1", "types": ["59"], "site": "가", "src": "SH 팸플릿"},
                     {"url": "u2", "types": ["84A"], "site": "가", "src": "SH 팸플릿", "kind": "입체"}, {"url": "u3", "types": ["84A"], "site": "가", "src": "SH 팸플릿"}])
    plans.finish(item)
    assert [m.get("plan") for m in item["models"]] == ["u1", None, "u3"] and len(item["plans"]) == 3
    assert plans.types_by_label(["46A", "46AS"], [{"type": "46A"}, {"type": "46A-s(주거약자용)"}, {"type": "46B"}]) == ["46A", "46A-s(주거약자용)"]
    assert plans.types_by_label(["16A"], [{"type": "16형(대학생/청년)"}, {"type": "26A"}]) == ["16형(대학생/청년)"]


def test_sub_type_labels():
    """공고의 49C 가 평면도에서는 49C1·49C2 로 나뉜다. 49D 의 이름표가 없는 문서라면 49C2 가 49D 일 수도 있어서 붙이지 않는다."""
    models = [{"type": t} for t in ("49A", "49C", "49D")]
    assert plans.types_by_label(["49C2"], models, ["49A", "49C1", "49C2", "49D"]) == ["49C"]
    assert plans.types_by_label(["49C2"], models, ["49A", "49C1", "49C2"]) == []


def _page_pdf(draw):
    import pymupdf
    page = pymupdf.open().new_page()
    draw(page, {"fontname": "korea"})
    return page.parent


def test_tables_are_not_plans():
    """단지별 공급표에는 줄이 수천 개 있고 주택형·전용면적·방 이름까지 나오지만, 가로·세로 줄뿐이라 평면도가 아니다."""
    def table(page, font):
        for i in range(60):
            page.draw_line((40, 60 + i * 12), (560, 60 + i * 12))
            page.draw_line((40 + i * 8, 60), (40 + i * 8, 768))
        page.insert_text((60, 50), "전용면적 주거전용 49 59 84 거실 주방 욕실 현관", **font)

    def drawing(page, font):
        for i in range(60):
            page.draw_circle((100 + i * 5, 300), 20)
        page.insert_text((60, 50), "전용면적 59 거실 주방 욕실 현관", **font)
    models = [{"type": "49"}, {"type": "59"}, {"type": "84"}]
    assert pdfplans.scan(_page_pdf(table), "모집공고문.pdf", models) == []
    assert [h["index"] for h in pdfplans.scan(_page_pdf(drawing), "모집공고문.pdf", models)] == [0]


def test_corrected_notice_wins():
    """청약홈의 처음 공고문과 SH 의 정정 공고문에 같은 타입이 있으면 나중에 만든 쪽의 평면도를 쓴다."""
    item = {"source": "청약홈", "models": [{"type": "49A"}, {"type": "49B"}],
            "files": [{"name": "모집공고문 보기 (PDF)", "url": "https://a"}, {"name": "입주자모집공고문.pdf", "url": "https://b"}, {"name": "팸플릿.pdf", "url": "https://c"}]}
    index = {"https://a": {"made": "20261015160020", "pages": [{"page": 15, "url": "a15", "labels": ["49A"]}, {"page": 16, "url": "a16", "labels": ["49B"]}]},
             "https://b": {"made": "20261023125538", "pages": [{"page": 15, "url": "b15", "labels": ["49A"]}]},
             "https://c": {"made": "20260101000000", "pages": [{"page": 3, "url": "c3", "labels": ["49A"]}]}}
    assert [f["url"][-1] for f in pdfplans.newest_first(pdfplans.pdf_files(item), index)] == ["c", "b", "a"]
    pdfplans.show(item, index)
    assert [p["url"] for p in item["plans"]] == ["c3", "b15", "a16"]


def test_pages_that_fit_several_sites_are_dropped():
    """단지마다 26A 가 있는데 어느 단지 그림인지 모르면 붙이지 않는다. 파일 이름에 단지가 적혀 있으면 그 단지에만."""
    models = [{"type": "26A", "site": "서울공릉"}, {"type": "26A", "site": "서울양원S1BL"}, {"type": "16A", "site": "서울공릉"}]
    entry = {"pages": [{"page": 1, "url": "u1", "labels": ["26A"]}, {"page": 2, "url": "u2", "labels": ["16A"]}]}
    assert [p["url"] for p in pdfplans.shots_of(entry, "모집공고문.pdf", "https://a", models)] == ["u2"]
    assert [(p["url"], p.get("site")) for p in pdfplans.shots_of(entry, "서울공릉 팸플릿.pdf", "https://a", models)] == [("u1", "서울공릉"), ("u2", "서울공릉")]


# ---- GH 상세 ------------------------------------------------------------------

def _tab(n, name, address, units, houses, pictures, period):
    buttons = "".join(f'<button data-show="img{i}tab{n}">{label}</button>' for i, label in enumerate(pictures))
    shots = "".join(f'<div id="img{i}tab{n}"><img src="https://apply-cdn.gh.or.kr/x?sn={n}{i}"></div>' for i, _ in enumerate(pictures))
    rows = "".join(f'<tr class="tb_house_con"><td><button data-housetycd="{c}">{c} {who}</button></td><td>{a}</td><td>{u}</td><td>{d}</td><td>{m}</td><td></td></tr>' for c, who, a, u, d, m in houses)
    return f"""<div id="tab{n}"><table><tbody><tr><th>지구명</th><td>{name}</td><th>소재지</th><td><span>{address}</span> 지도보기</td></tr>
<tr><th>전용면적(m²)</th><td>16.98 ~ 36.59</td><th>모집호수</th><td>{units}</td></tr><tr><th>난방방식</th><td>지역난방</td><th>입주예정월</th><td>2027.06</td></tr></tbody></table>
{buttons}{shots}<table><tbody class="tb_house">{rows}</tbody></table><ul><li><b>온라인접수기간 :</b> {period}</li><li><b>당첨자발표일 :</b> 2027.03.10</li></ul></div>"""


def _gh(*tabs):
    html = f'<div class="sub_content">{"".join(tabs)}<table><tbody class="tb_infofc"><tr><th>전화번호</th><td>1588-0466</td></tr></tbody></table></div>'
    row = {"no": "811", "kind": "행복주택", "title": "안양 외 1개 지구 행복주택 예비입주자 모집", "place": "경기도", "notice": "2026-12-01", "end": None, "state": None}
    return gh.to_notice(row, gh.BOARDS[0], gh.parse_detail(html))


def test_gh_detail_sites_types_and_pictures():
    n = _gh(_tab(1, "안양어반포레", "경기도 안양시 만안구 안양동 708-238 안양어반포레 201동", 30,
                 [("16A", "청년", "16.98", "20", "32,000,000", "128,000"), ("36A", "신혼부부", "36.59", "10", "69,000,000", "276,000")],
                 ["조감도", "16A 평면도", "36A 평면도", "44A 평면도"], "2026.12.14 10:00 ~ 2026.12.18 17:00"),
            _tab(2, "연천BIX", "경기도 연천군 연천읍 통현리 1073", 6, [("16A", "", "16.52", "6", "공고문 확인", "공고문 확인")], ["16A 평면도"], "2026.12.14 10:00 ~ 2026.12.21 17:00"))
    assert n["gu"] == "안양시" and n["gus"] == ["안양시", "연천군"] and n["units"] == 36 and n["unitsBasis"] == "모집"
    assert n["address"] == "경기도 안양시 만안구 안양동 708-238"
    assert (n["dates"]["start"], n["dates"]["end"], n["dates"]["winner"], n["dateBasis"]) == ("2026-12-14", "2026-12-21", "2027-03-10", "api")
    assert [(m["site"], m["type"], m.get("deposit"), m.get("monthly")) for m in n["models"]] == [
        ("안양어반포레", "16A(청년)", 3200, 128000), ("안양어반포레", "36A(신혼부부)", 6900, 276000), ("연천BIX", "16A", None, None)]
    plans.from_images(n)
    plans.finish(n)
    assert [m["plan"][-2:] for m in n["models"]] == ["11", "12", "20"]              # 단지마다 제 그림
    assert not any("13" in p["url"] for p in n["plans"])                            # 이번에 모집하지 않는 44A 그림은 버린다


def test_gh_rolling_and_picture_names():
    n = _gh(_tab(1, "연천BIX", "경기도 연천군 연천읍 통현리 1073", 6, [("16A", "", "16.52", "6", "1", "1")], [], "2026.12.01 09:00 ~"))
    assert n["rolling"] is True and n["dates"]["start"] == "2026-12-01" and "end" not in n["dates"]
    pics = [{"label": x, "url": x} for x in ("36A1 평면도", "49A 평면도", "49B 평면도", "24타입", "세대평면도[44ABC1_청년]")]
    got = {tuple(sorted(codes)): p["label"] for p, codes in gh.match_pictures(pics, ["36A1", "24A", "44A"])}
    assert got == {("36A1",): "36A1 평면도", ("24A",): "24타입"}
    assert [p["label"] for p, codes in gh.match_pictures(pics, ["49"])] == ["49A 평면도", "49B 평면도"]
    assert gh.cities_in("모집 지역 [광명, 수원, 시흥]") == ["광명시", "수원시", "시흥시"]


# ---- 전체 흐름 ------------------------------------------------------------------

def test_contract_dates_that_are_not_a_schedule():
    """예비입주자의 '계약 기간'(몇 년)과 정정 전 계약일은 일정에서 뺀다."""
    def tidy(name, **dates):
        item = {"name": name, "dates": dates}
        common.tidy_contract(item)
        return item
    got = tidy("국민임대 예비입주자 모집", winner="2027-05-21", contract_start="2027-05-08", contract_end="2028-05-07")
    assert got["onCall"] is True and got["dates"] == {"winner": "2027-05-21"}
    got = tidy("공공분양", winner="2027-05-21", contract_start="2027-05-08", contract_end="2027-05-10")
    assert "onCall" not in got and got["dates"] == {"winner": "2027-05-21"}
    dates = {"winner": "2027-05-21", "contract_start": "2027-06-08", "contract_end": "2027-06-12"}
    assert tidy("공공분양", **dates)["dates"] == dates and tidy("기타", winner="2027-01-01")["dates"] == {"winner": "2027-01-01"}


def test_rolling_notices_stay_longer():
    today = date(2026, 12, 28)
    item = {"dates": {"notice": "2026-08-01"}, "rolling": True}
    assert build.keep(item, today) and not build.keep({**item, "rolling": False}, today)
    assert not build.keep({**item, "statusHint": "접수마감"}, today)


def test_attempt_keeps_going():
    """평면도 단계가 깨져도 공고 목록은 나간다."""
    def boom():
        raise RuntimeError("사이트 구조가 바뀜")
    assert build.attempt("평면도", boom) is None and build.attempt("평면도", lambda: 3) == 3


def test_sh_home_addresses_and_cheapest_rent():
    text = "공급대상 주택 : 서울특별시 관악구 신림동 1467-10 / 서류제출처 : 서울특별시 강남구 개포로 621 SH공사"
    assert "서울특별시 강남구 개포로 621" not in [a for a in sh.home_addresses(text)]


def test_pamphlet_reader_saves_only_used(tmp_path):
    """이번에 쓰지 않은 팸플릿의 기록과 그림은 지우고, 이미 읽은 것은 다시 열지 않는다."""
    rows = [["1", "1", "2026-01-02", "잠실르엘"]]
    url, gone = shpamphlet.FILE.format("1", "1"), shpamphlet.FILE.format("2", "1")
    view = {"page": 3, "side": 0, "type": "59", "label": "59A", "weak": False, "keys": ["잠실르엘"], "url": "plans/sh-a-p3.webp"}
    old = {url: {"v": shpamphlet.VERSION, "title": "잠실르엘", "checked": "2026-12-01", "asked": {"잠실르엘": ["59"]}, "views": [view]},
           gone: {"v": shpamphlet.VERSION, "title": "옛 글", "checked": "2026-12-01", "asked": {}, "views": [{**view, "url": "plans/sh-b-p1.webp"}]}}
    (tmp_path / "sh_index.json").write_text(json.dumps(old), encoding="utf-8")
    for name in ("sh-a-p3.webp", "sh-b-p1.webp", "lh-keep.webp"):
        (tmp_path / name).write_bytes(b"x")
    reader = shpamphlet.Reader(tmp_path, rows)
    assert reader.ask(rows[0], {"title_names": ["잠실르엘"], "names": {"잠실르엘"}, "sizes": {"59"}, "single": True}) == url
    reader.run()  # 새로 물을 것이 없으니 파일을 열지 않는다
    assert [v["label"] for v in reader.views(url, {"잠실르엘"})] == ["59A"] and reader.views(url, {"반포르엘"}) == []
    reader.save()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["lh-keep.webp", "sh-a-p3.webp", "sh_index.json"]
    assert date.fromisoformat(reader.index[url]["checked"])


def test_combined_type_shows_every_member_plan():
    """LH 잔여세대 공고의 '55O' 는 55A·55B·55C 를 묶은 이름이다. 실제로 있는 '74O' 타입과는 구별한다."""
    book = ["55A", "55AL", "55B", "46A"]
    assert plans.types_by_label(["55A", "55AL"], [{"type": "46O"}, {"type": "55O"}], book) == ["55O"]
    assert plans.types_by_label(["74A"], [{"type": "74O"}], ["74A", "74O"]) == []
    assert plans.types_by_label(["74A"], [{"type": "74A"}, {"type": "74O"}], ["74A"]) == ["74A"]
    n = {"models": [{"type": "55O"}], "plans": [{"url": "plans/a.webp", "types": ["55O"], "src": "팸플릿", "label": "55A·55AL"}, {"url": "plans/b.webp", "types": ["55O"], "src": "팸플릿", "label": "55B"}]}
    plans.finish(n)
    assert n["models"][0] == {"type": "55O", "plan": "plans/a.webp", "covers": ["55A", "55AL", "55B"]}


def test_big_pictures_get_copies(tmp_path):
    """GH·LH 그림: 평면도는 줄인 사본, 단지 이미지는 작은 썸네일(누르면 원본). 못 받은 것은 원본 주소 그대로."""
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (3000, 2000), (90, 120, 90)).save(buf, "PNG")
    ok, gone, other = "https://apply-cdn.gh.or.kr/a.png", "https://apply-cdn.gh.or.kr/b.png", "https://www.i-sh.co.kr/c.jpg"
    bird = "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=7"
    n = {"plans": [{"url": u, "types": []} for u in (ok, gone, other)],
         "images": [{"label": "평면도", "url": ok}, {"label": "조감도", "url": bird}, {"label": "위치도", "url": gone.replace("b.png", "c.png")}]}
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "pic-old.webp").write_bytes(b"x")
    asked = []
    fetch = lambda url: asked.append(url) or (buf.getvalue() if url in (ok, bird) else b"<html>")
    plans.keep_copies([n], tmp_path, fetch)
    urls = [p["url"] for p in n["plans"]]
    assert re.fullmatch(r"plans/pic-\w{14}\.webp", urls[0]) and urls[1:] == [gone, other]
    assert [(im["label"], im.get("moved"), im["url"]) for im in n["images"][:2]] == [("평면도", True, ok), ("조감도", None, bird)] and "thumb" not in n["images"][2]
    assert Image.open(tmp_path / n["images"][1]["thumb"]).size == (480, 320) and Image.open(tmp_path / urls[0]).size == (1500, 1000)
    assert sorted(f"plans/{f.name}" for f in (tmp_path / "plans").iterdir()) == sorted([urls[0], n["images"][1]["thumb"]])
    n["images"][1].pop("thumb"), asked.clear()
    plans.reset(n)  # 출처가 응답하지 않는 날에는 지난 데이터로 다시 붙인다 → 평면도로 옮겼던 그림도 돌아와야 한다
    plans.from_images(n)
    plans.keep_copies([n], tmp_path, fetch)
    assert [p["url"] for p in n["plans"]] == urls[:1] and bird not in asked and n["images"][1]["thumb"]  # 받아 둔 사본은 다시 받지 않는다


def test_silent_server_is_asked_briefly(monkeypatch):
    """연결조차 안 되는 서버를 세 번씩 30초 기다리다 보면 실행 시간이 모자란다."""
    import pytest
    import requests
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    monkeypatch.setattr(common, "_SILENT", {})
    asked = []

    class Session:
        def get(self, url, params=None, timeout=None):
            asked.append(timeout)
            if "silent" in url:
                raise requests.ConnectTimeout("no answer")
            if "loop" in url:
                raise requests.TooManyRedirects("again")
            return type("R", (), {"status_code": 200})()
    for _ in range(3):
        with pytest.raises(RuntimeError):
            common.get(Session(), "https://silent.example/a")
    assert asked == [30] * 6 + [10]
    asked.clear()
    for _ in range(3):  # 연결은 되는데 돌려보내는 서버(SH)는 늘 쉬었다 다시 한다
        with pytest.raises(RuntimeError):
            common.get(Session(), "https://loop.example/a")
    assert asked == [30] * 9 and common.get(Session(), "https://ok.example/").status_code == 200


def test_big_labels_on_scanned_pages():
    """글자가 그림으로만 든 팸플릿: 색 상자 속 흰 글씨 이름표도 읽고, 면적표가 없는 실내 사진 쪽은 평면도로 보지 않는다."""
    import shutil
    import subprocess
    import pymupdf
    import pytest
    from PIL import Image, ImageDraw, ImageFont
    from collector import planpage
    korean = subprocess.run(["fc-match", "-f", "%{file}", ":lang=ko"], capture_output=True, text=True).stdout if shutil.which("fc-match") else ""
    if not shutil.which("tesseract") or not korean or "kor" not in subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout:
        pytest.skip("글자 읽기 도구나 한글 글꼴이 없음")

    def page_of(label: str, lines: list[str]):
        im = Image.new("RGB", (2700, 1800), "white")
        d = ImageDraw.Draw(im)
        d.rectangle([110, 190, 370, 360], fill=(135, 205, 185))
        d.text((165, 215), label, fill="white", font=ImageFont.truetype(korean, 90))
        for i, line in enumerate(lines):
            d.text((120, 480 + 60 * i), line, fill="black", font=ImageFont.truetype(korean, 34))
        doc = pymupdf.open()
        page = doc.new_page(width=1361, height=907)
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, im.width, im.height, im.tobytes(), False))
        return doc, page
    doc, page = page_of("63A", ["주거전용면적 63.8300", "주거공용면적 24.6152", "침실 거실 주방 욕실 현관 발코니"])
    shown, _, read = planpage.views(page, True)
    assert read and [v["labels"] for v in shown] == [["63A"]]
    doc, page = page_of("63A", ["침실 거실 주방 욕실 현관", "편안하고 여유로운 공간"])
    assert planpage.views(page, True)[0] == []


def test_block_names():
    assert pdfplans.blocks_in("(201229-최초공고)고양장항A-4,A-5블록신혼희망타운(공공분양)_팜플렛.pdf") == ["A4", "A5"]
    assert pdfplans.blocks_in("서울양원S1BL행복주택팸플릿.pdf") == ["S1"] and pdfplans.blocks_in("인천가정2A-2블록") == ["A2"]
    assert pdfplans.blocks_in("서울공릉행복주택팸플릿.pdf") == [] and pdfplans.blocks_in(None) == []
    texts = ["A-4블록 A-5블록 소개", "GOYANG A-4BL", "단위세대 59A-1 평면도", "고양장항 A-5 블록", "평면도", "A-4 · A-5 오시는 길"]
    assert pdfplans.block_of_pages(texts, ["A4", "A5"]) == [None, "A4", "A4", "A5", "A5", None]
    # 두 블록에 같은 이름의 타입이 있으면 쪽에 적어 둔 블록으로 가른다
    models = [{"type": "56A", "site": "고양장항 A-4"}, {"type": "56A", "site": "고양장항 A-5"}, {"type": "55A", "site": "고양장항 A-2"}]
    entry = {"pages": [{"page": 11, "url": "plans/a.webp", "labels": ["56A"], "block": "A4"}, {"page": 19, "url": "plans/b.webp", "labels": ["56A"], "block": "A5"}]}
    shots = pdfplans.shots_of(entry, "고양장항A-4,A-5블록_팜플렛.pdf", "u", models)
    assert [(s["url"], s["site"]) for s in shots] == [("plans/a.webp", "고양장항 A-4"), ("plans/b.webp", "고양장항 A-5")]


def test_units_mean_homes_offered_now():
    """단지 전체 세대수가 아니라 이번에 모집하는 수를 보여 준다."""
    left = {"units": 801, "models": [{"type": "55O", "units": 9}]}  # 801세대 단지의 잔여세대 9세대
    common.tidy_units(left)
    assert (left["units"], left["unitsAll"], left["unitsBasis"]) == (9, 801, "모집")
    common.tidy_units(left)  # 저장해 둔 공고를 다시 다듬어도 그대로
    assert (left["units"], left["unitsAll"]) == (9, 801)
    late = {"units": 301, "models": [{"type": "51A", "units": 3, "special": 14}, {"type": "59A", "units": 12, "special": 36}]}  # 사전청약 몫이 빠진 본청약
    common.tidy_units(late)
    assert (late["units"], late["unitsAll"]) == (65, 301)
    many = {"units": 2240, "unitsBasis": "단지", "sites": [{"name": "가야", "units": 900}, {"name": "매화", "units": 1340}],
            "models": [{"type": "42", "site": "가야", "units": 60}, {"type": "51", "site": "가야", "units": 20}, {"type": "41", "site": "매화", "units": 90}]}
    common.tidy_units(many)
    assert many["units"] == 170 and many["sites"] == [{"name": "가야", "units": 80, "unitsAll": 900}, {"name": "매화", "units": 90, "unitsAll": 1340}]
    for same in ({"units": 100, "models": [{"type": "59A", "units": 60, "special": 40}]}, {"units": 1422, "unitsBasis": "단지"},
                 {"units": 50, "models": [{"type": "59A", "units": 10}, {"type": "84A"}]}):  # 84A 가 몇 세대인지 모르면 손대지 않는다
        before = json.loads(json.dumps(same))
        common.tidy_units(same)
        assert same == before
