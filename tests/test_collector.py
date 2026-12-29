from datetime import date

from collector import applyhome, build, schedule, sh
from collector.common import gu_in_text, is_seoul, seoul_gu, to_iso, to_month

SH_LIST = """<html><body>
<div class="topTxt"><p>총 <strong>95</strong> 건</p></div>
<div id="listTb" class="listTable"><table><tbody>
<tr><td>95</td><td class="txtL"><a href="#" onclick="javascript:getDetailView('304371');return false;"><span class="icoNew">NEW</span> 2026년 2차 행복주택 입주자 모집공고(2026.10.02.)</a></td><td>공공주택공급부</td><td class="num">2026-10-02</td><td class="num">872</td></tr>
<tr><td>94</td><td class="txtL"><a href="#" onclick="javascript:getDetailView('304346');return false;">행복주택 예비당첨자 게시</a></td><td>공공주택공급부</td><td class="num">2026-09-30</td><td class="num">1,210</td></tr>
<tr><td>93</td><td class="txtL"><a href="#" onclick="javascript:getDetailView('304300');return false;">강동구 고덕강일 청년 매입임대주택 입주자 모집 공고</a></td><td>매입임대부</td><td class="num">2026-09-28</td><td class="num">300</td></tr>
</tbody></table></div></body></html>"""

SH_DETAIL = """<html><body><div class="detailTable firgs0401Table"><table><tbody>
<tr><th scope="row">첨부</th><td>
<a href="#" class="btnAttach v1" onclick="existFile('0'); return false;">2026년 2차 행복주택 공고문.pdf</a>
</td></tr>
<tr><td colspan="2" class="cont">
<p>■ 공급규모 : 총 1,234호</p>
<p>■ 신청자격 : 공고일(2026.10.02) 현재 무주택세대구성원</p>
<p>■ 청약접수 기간 : 2026.10.14.(화) 10:00 ~ 10.16.(목) 17:00</p>
<p>■ 서류심사대상자 발표 : 2026.10.24.(금)</p>
<p>■ 당첨자 발표 : 2027. 2. 6.(금)</p>
<p>■ 입주예정 : 2027년 5월</p>
</td></tr></tbody></table></div></body></html>"""


def test_dates_and_addresses():
    assert to_iso("2026-10-01") == to_iso("20261001") == to_iso("2026.10.01") == "2026-10-01"
    assert to_iso("공고문 참조") is None
    assert to_month("202812") == "2028-12"
    assert is_seoul("서울", None) and is_seoul(None, "서울특별시 강동구") and not is_seoul("경기", "경기도 하남시")
    assert seoul_gu("서울특별시 강동구 고덕동 123") == "강동구"
    assert gu_in_text("중구 신당동 행복주택") == "중구"
    assert gu_in_text("강서구 마곡") == "강서구"
    assert gu_in_text("중랑구 면목동") == "중랑구"


def test_sh_list_and_filter():
    rows = sh.parse_list(SH_LIST)
    assert [r["seq"] for r in rows] == ["304371", "304346", "304300"]
    assert rows[0]["title"].startswith("2026년 2차 행복주택")
    assert rows[0]["date"] == "2026-10-02"
    picked = [r for r in rows if sh.is_recruitment(r["title"])]
    assert [r["seq"] for r in picked] == ["304371", "304300"]


def test_sh_classify():
    assert sh.classify("2026년 2차 행복주택 입주자 모집공고", "임대") == ("행복주택", "임대")
    assert sh.classify("장기전세주택(미리내집) 입주자 모집", "임대")[0] == "미리내집"
    assert sh.classify("제9차 장기전세주택Ⅱ 입주자 모집공고", "임대")[0] == "미리내집"
    assert sh.classify("제52차 장기전세주택 입주자 모집공고", "임대")[0] == "장기전세"      # 일반 장기전세는 신혼 전용이 아니다
    assert sh.classify("2026년 도전숙 입주자 모집공고", "임대")[0] == "도전숙(창업인)"
    assert sh.classify("수요자맞춤형 청년주택 입주자 모집", "임대")[0] == "매입임대"
    assert sh.targets_of("신내의료안심주택 예비입주자 모집") == ["고령자"]
    assert sh.classify("마곡 토지임대부 분양주택 입주자 모집", "분양") == ("토지임대부 분양", "특수형")
    assert sh.classify("청년 매입임대주택 모집", "임대")[0] == "매입임대"
    assert sh.targets_of("청년·신혼부부 매입임대") == ["청년", "신혼·신생아"]


def test_sh_detail_schedule():
    detail = sh.parse_detail(SH_DETAIL)
    assert detail["files"] == [{"name": "2026년 2차 행복주택 공고문.pdf"}]
    with_preview = sh.parse_detail(SH_DETAIL.replace("</td></tr>\n<tr><td colspan=\"2\" class=\"cont\">",
        '<a href="/app/com/util/htmlConverter.do?brd_id=GS0401&amp;seq=1&amp;file_seq=1">미리보기</a></td></tr>\n<tr><td colspan="2" class="cont">', 1))
    assert with_preview["files"] == [{"name": "2026년 2차 행복주택 공고문.pdf",
                                      "url": "https://www.i-sh.co.kr/app/com/util/htmlConverter.do?brd_id=GS0401&seq=1&file_seq=1"}]
    sched = schedule.read(detail["text"], "2026-10-02")
    assert sched == {"start": "2026-10-14", "end": "2026-10-16", "winner": "2027-02-06", "moveIn": "2027-05"}
    assert sh.units_of(detail["text"]) == 1234


def test_sh_schedule_month_rollover_and_missing():
    assert schedule.read("신청기간: 2026.10.30 ~ 11.2", "2026-10-20") == {"start": "2026-10-30", "end": "2026-11-02"}
    assert schedule.read("세부 일정은 첨부 공고문을 확인하세요", "2026-10-20") == {}


def test_sh_to_notice():
    row = sh.parse_list(SH_LIST)[0]
    board = sh.BOARDS[1]
    n = sh.to_notice(row, board, sh.parse_detail(SH_DETAIL), "https://example/view")
    assert n["id"] == "sh:rent:304371"
    assert n["kind"] == "행복주택" and n["cat"] == "임대"
    assert n["name"] == "2026년 2차 행복주택 입주자 모집공고"
    assert n["dates"] == {"notice": "2026-10-02", "start": "2026-10-14", "end": "2026-10-16", "winner": "2027-02-06"}
    assert n["dateBasis"] == "본문"


APT_ROW = {
    "HOUSE_MANAGE_NO": "2026000512", "PBLANC_NO": "2026000512", "HOUSE_NM": "고덕강일 3단지",
    "HOUSE_DTL_SECD_NM": "국민", "RENT_SECD_NM": "분양주택", "SUBSCRPT_AREA_CODE_NM": "서울",
    "HSSPLY_ADRES": "서울특별시 강동구 강일동 123", "TOT_SUPLY_HSHLDCO": 590,
    "RCRIT_PBLANC_DE": "2026-10-02", "RCEPT_BGNDE": "2026-10-13", "RCEPT_ENDDE": "2026-10-16",
    "SPSPLY_RCEPT_BGNDE": "2026-10-13", "SPSPLY_RCEPT_ENDDE": "2026-10-13",
    "GNRL_RNK1_CRSPAREA_RCPTDE": "2026-10-14", "GNRL_RNK1_CRSPAREA_ENDDE": "2026-10-14",
    "PRZWNER_PRESNATN_DE": "2026-10-22", "MVN_PREARNGE_YM": "202812",
    "PARCPRC_ULS_AT": "Y", "SPECLT_RDN_EARTH_AT": "N", "PBLANC_URL": "https://www.applyhome.co.kr/x",
}
MODEL_ROWS = [
    {"HOUSE_MANAGE_NO": "2026000512", "HOUSE_TY": "059.9700A", "SUPLY_AR": "84.12", "SUPLY_HSHLDCO": "100", "SPSPLY_HSHLDCO": "150", "LTTOT_TOP_AMOUNT": "52,300"},
    {"HOUSE_MANAGE_NO": "2026000512", "HOUSE_TY": "084.9800", "SUPLY_AR": "112.5", "SUPLY_HSHLDCO": "140", "SPSPLY_HSHLDCO": "200", "LTTOT_TOP_AMOUNT": "71000"},
]


def test_applyhome_normalize():
    models = [applyhome.normalize_model(m) for m in MODEL_ROWS]
    assert models[0] == {"type": "59A", "area": 84.12, "excl": 59.97, "units": 100, "special": 150, "price": 52300}
    n = applyhome.normalize(APT_ROW, applyhome.SOURCES[0], models)
    assert n["cat"] == "분양" and n["kind"] == "아파트" and n["gu"] == "강동구"
    assert n["tags"] == ["분양가상한제"] and n["sector"] == "공공"
    assert n["priceMin"] == 52300 and n["priceMax"] == 71000
    assert n["dates"]["start"] == "2026-10-13" and n["dates"]["rank1_start"] == "2026-10-14"
    assert n["moveIn"] == "2028-12"


def test_merge_keeps_failed_source_and_first_seen():
    today = date(2026, 10, 11)
    previous = [
        {"id": "sh:rent:1", "source": "SH", "cat": "임대", "name": "a", "dates": {"notice": "2026-10-01"}, "firstSeen": "2026-10-01"},
        {"id": "ah:apt:9:9", "source": "청약홈", "cat": "분양", "name": "b", "dates": {"end": "2026-10-20"}, "firstSeen": "2026-10-05"},
    ]
    fresh_ah = [{"id": "ah:apt:9:9", "source": "청약홈", "cat": "분양", "name": "b", "dates": {"end": "2026-10-20"}},
                {"id": "ah:apt:8:8", "source": "청약홈", "cat": "분양", "name": "c", "dates": {"end": "2026-10-25"}}]
    results = {"청약홈": fresh_ah, "LH": []}
    status = {"청약홈": {"ok": True}, "SH": {"ok": False}, "LH": {"ok": True}}
    out = {n["id"]: n for n in build.merge(previous, results, status, today)}
    assert out["sh:rent:1"]["stale"] is True             # SH 실패 → 지난 데이터 유지
    assert out["ah:apt:9:9"]["firstSeen"] == "2026-10-05"  # 이미 본 공고
    assert out["ah:apt:8:8"]["firstSeen"] == "2026-10-11"  # 신규


def test_merge_drops_old_and_dedupes():
    today = date(2026, 10, 11)
    results = {
        "청약홈": [{"id": "ah:apt:1:1", "source": "청약홈", "cat": "분양", "name": "고덕강일 3단지", "dates": {"end": "2026-10-16"}}],
        "SH": [
            {"id": "sh:sale:5", "source": "SH", "cat": "분양", "name": "2026년 고덕강일 3단지 입주자 모집공고", "url": "u", "dates": {"notice": "2026-10-02"}},
            {"id": "sh:rent:6", "source": "SH", "cat": "임대", "name": "옛 공고", "dates": {"notice": "2026-01-02", "end": "2026-01-10"}},
        ],
        "LH": [],
    }
    status = {k: {"ok": True} for k in results}
    out = build.merge([], results, status, today)
    assert [n["id"] for n in out] == ["ah:apt:1:1"]
    assert out[0]["links"] == [{"label": "SH 공고", "url": "u"}]


def test_redact_hides_service_key():
    from collector.common import redact
    msg = "url: /x?serviceKey=abc%2Bdef%3D%3D&PG_SZ=100 (Caused by ProxyError('x'))"
    assert redact(msg) == "url: /x?serviceKey=***&PG_SZ=100 (Caused by ProxyError('x'))"


def test_sh_real_world_titles():
    assert sh.classify("[토지임대부 사회주택] 옥류서원 입주자 모집 공고문", "분양") == ("사회주택", "임대")
    assert not sh.is_recruitment("제51차 장기전세주택(2026.08.31.공고) 최종 청약접수 결과")
    assert not sh.is_recruitment("행복주택 청약접수 현황")
    row = {"seq": "1", "title": "2026년 신정도시마을 잔여세대 입주자모집공고(26. 9. 23.)", "date": "2026-10-08"}
    assert sh.to_notice(row, sh.BOARDS[1], None, "u")["name"] == "2026년 신정도시마을 잔여세대 입주자모집공고"


def test_sh_prefers_range_over_single_date():
    text = "신청자격: 공고일 현재 무주택 / 신청일 2026.09.30 기준 소득 / 청약 신청기간: 2026.10.13 ~ 10.15"
    assert schedule.read(text, "2026-09-30") == {"start": "2026-10-13", "end": "2026-10-15"}


def test_sh_drop_reposts_keeps_latest():
    a = {"name": "옥류서원 입주자 모집 공고문", "dates": {"notice": "2026-09-22"}}
    b = {"name": "옥류서원 입주자 모집 공고문", "dates": {"notice": "2026-10-07"}}
    c = {"name": "(수정) 옥류서원 입주자 모집 공고문", "dates": {"notice": "2026-10-01"}}
    from collector.common import drop_reposts
    assert drop_reposts([a, b, c]) == [b]


def test_keep_uses_latest_schedule_date():
    item = {"dates": {"end": "2026-09-01", "contract_end": "2026-10-20"}}
    assert build.keep(item, date(2026, 10, 11))


def test_special_kinds():
    from collector.common import special_kind
    assert special_kind("마곡 토지임대부 분양주택") == "토지임대부 분양"
    assert special_kind("[토지임대부 사회주택] 옥류서원") is None
    assert special_kind("서울형 지분적립형 분양주택 입주자 모집") == "지분적립형 분양"
    assert special_kind("뉴홈 나눔형 사전청약") == "나눔형(이익공유)"
    assert special_kind("분양전환 가능임대") == "분양전환 임대"
    assert special_kind("10년 공공임대주택 입주자 모집") == "분양전환 임대"
    assert special_kind("공공임대(10년)") == "분양전환 임대"
    assert special_kind("분양전환 불가임대") is None
    assert special_kind("행복주택 입주자 모집") is None
    assert sh.classify("[토지임대부 사회주택] 옥류서원 입주자 모집 공고문", "분양") == ("사회주택", "임대")
    assert sh.classify("10년 공공임대주택 입주자 모집공고", "임대") == ("분양전환 임대", "특수형")
    assert not sh.is_recruitment("○○단지 분양전환 가격 안내")


def test_applyhome_conversion_rental_is_special():
    row = dict(APT_ROW, RENT_SECD_NM="분양전환 가능임대", HOUSE_DTL_SECD_NM="국민")
    n = applyhome.normalize(row, applyhome.SOURCES[0], [])
    assert (n["cat"], n["kind"]) == ("특수형", "분양전환 임대")
    row = dict(APT_ROW, RENT_SECD_NM="분양전환 불가임대")
    assert applyhome.normalize(row, applyhome.SOURCES[0], [])["cat"] == "임대"


def test_lh_detail_fills_schedule_and_address():
    from collector import lh
    item = lh.normalize({"PAN_ID": "2026000123", "PAN_NM": "서울강남 행복주택 입주자 모집", "AIS_TP_CD_NM": "행복주택",
                         "PAN_NT_ST_DT": "2026.10.01", "CLSG_DT": "2026.10.17", "PAN_SS": "공고중", "DTL_URL": "https://apply.lh.or.kr/x"}, "임대")
    assert (item["cat"], item["kind"], item["gu"]) == ("임대", "행복주택", "강남구")
    body = [
        {"resHeader": [{"SS_CODE": "Y"}]},
        {"dsSbd": [{"LCT_ARA_ADR": "서울특별시 강남구 세곡동 100", "LCT_ARA_DTL_ADR": "A1블록", "MVIN_XPC_YM": "202803", "SUM_TOT_HSH_CNT": "350"}]},
        {"dsSplScdl": [
            {"HS_SBSC_ACP_TRG_CD_NM": "청년", "ACP_DTTM": "2026.10.14 10:00 ~ 2026.10.16 17:00", "PZWR_ANC_DT": "20261224", "CTRT_ST_DT": "20270210", "CTRT_ED_DT": "20270212"},
            {"HS_SBSC_ACP_TRG_CD_NM": "고령자", "ACP_DTTM": "2026.10.15 10:00 ~ 2026.10.17 17:00", "PZWR_ANC_DT": "20261224"},
        ]},
        {"dsAhflInfo": [{"CMN_AHFL_NM": "공고문.pdf", "AHFL_URL": "https://apply.lh.or.kr/f"}, {"CMN_AHFL_NM": "다운로드", "AHFL_URL": "x"}]},
    ]
    lh.apply_detail(item, body)
    assert item["address"] == "서울특별시 강남구 세곡동 100 A1블록" and item["gu"] == "강남구"
    assert item["dates"] == {"notice": "2026-10-01", "start": "2026-10-14", "end": "2026-10-17", "winner": "2026-12-24",
                             "contract_start": "2027-02-10", "contract_end": "2027-02-12"}
    assert item["moveIn"] == "2028-03" and item["units"] == 350
    assert item["files"] == [{"name": "공고문.pdf", "url": "https://apply.lh.or.kr/f"}]
    assert "statusHint" not in item


def test_lh_preorder_slot_is_skipped_until_configured():
    import pytest
    from collector import lh
    from collector.common import SourceError
    with pytest.raises(SourceError, match="요청주소"):
        lh._collect(None, "key", list_url="", dtl_url="", spl_url="", pre=True)


def test_lh_preorder_list_filters_capital_region():
    from collector import lh

    class Resp:
        status_code = 200
        def __init__(self, body): self._b = body
        def json(self): return self._b

    class Session:
        def __init__(self): self.params = []
        def get(self, url, params=None, timeout=None):
            self.params.append(params)
            return Resp([{"resHeader": [{"SS_CODE": "Y"}]}, {"dsList": [
                {"PAN_ID": "A1", "PAN_NM": "서울대방 신혼희망타운 사전청약", "CNP_CD_NM": "서울특별시", "UPP_AIS_TP_NM": "신혼희망타운", "PAN_NT_ST_DT": "2026.09.01"},
                {"PAN_ID": "A2", "PAN_NM": "남양주왕숙 공공분양 사전청약", "CNP_CD_NM": "경기도", "UPP_AIS_TP_NM": "분양주택"},
                {"PAN_ID": "A3", "PAN_NM": "부산에코델타 공공분양 사전청약", "CNP_CD_NM": "부산광역시", "UPP_AIS_TP_NM": "분양주택"},
            ]}])

    sess = Session()
    items, failed = lh._collect(sess, "key", list_url="u", dtl_url="", spl_url="", pre=True)
    assert [(i["id"], i["cat"], i["tags"], i["region"]) for i in items] == [
        ("lhp:A1", "분양", ["사전청약"], "서울"), ("lhp:A2", "분양", ["사전청약"], "경기")]
    assert items[1]["gu"] == "남양주시"
    assert set(sess.params[0]) == {"serviceKey", "PG_SZ", "PAGE", "PAN_ST_DT", "PAN_ED_DT"}
    assert len(sess.params[0]["PAN_ST_DT"]) == 8


def test_lh_real_world_cleanup():
    from collector import lh
    from collector.common import drop_reposts, gu_in_text, special_kind
    a = lh.normalize({"PAN_ID": "1", "PAN_NM": "강서염창 통합공공임대주택 최초 입주자 모집공고", "AIS_TP_CD_NM": "통합공공임대",
                      "PAN_NT_ST_DT": "2026.09.17", "ALL_CNT": "4"}, "임대")
    b = lh.normalize({"PAN_ID": "2", "PAN_NM": "[정정공고][정정공고] 강서염창 통합공공임대주택 최초 입주자 모집공고", "AIS_TP_CD_NM": "통합공공임대",
                      "PAN_NT_ST_DT": "2026.09.21", "ALL_CNT": "4"}, "임대")
    assert a["units"] is None and a["gu"] == "강서구"
    assert b["name"] == a["name"] and b["tags"] == ["정정공고"]
    assert [i["id"] for i in drop_reposts([a, b])] == ["lh:2"]
    c = lh.normalize({"PAN_ID": "3", "PAN_NM": "[서울지역본부] 26년 2차 비분양전환형 든든전세주택 입주자 모집공고", "AIS_TP_CD_NM": "매입임대",
                      "PAN_NT_ST_DT": "2026.10.01"}, "임대")
    assert c["name"] == "26년 2차 비분양전환형 든든전세주택 입주자 모집공고" and c["cat"] == "임대"
    assert special_kind("비분양전환형 든든전세주택 공공임대") is None
    assert gu_in_text("서울번동3 행복주택") is None
    assert gu_in_text("서울강남 행복주택") == "강남구"
    assert gu_in_text("입구로 이동") is None


def test_lh_detail_hides_past_move_in():
    from collector import lh
    item = lh.normalize({"PAN_ID": "9", "PAN_NM": "서울번동3 행복주택 예비입주자 모집", "AIS_TP_CD_NM": "행복주택", "PAN_NT_ST_DT": "2026.08.19"}, "임대")
    lh.apply_detail(item, [{"dsSbd": [{"LGDN_ADR": "서울특별시 강북구 번동 1", "MVIN_XPC_YM": "202304"}]}])
    assert item["moveIn"] is None and item["gu"] == "강북구"


def test_sector():
    from collector.common import sector_of
    assert sector_of("국민", None) == "공공"
    assert sector_of("민영", "서울주택도시공사") == "민간"
    assert sector_of(None, "서울주택도시개발공사") == "공공"
    assert sector_of(None, "(주)○○개발") == "민간"


def test_lh_supply_and_floor_plans():
    from collector import lh
    item = lh.normalize({"PAN_ID": "5", "PAN_NM": "강서염창 통합공공임대주택 모집", "AIS_TP_CD_NM": "통합공공임대", "PAN_NT_ST_DT": "2026.09.17"}, "임대")
    lh.apply_detail(item, [{"dsSbdAhfl": [
        {"SL_PAN_AHFL_DS_CD_NM": "평면도", "CMN_AHFL_NM": "26A형 평면도.jpg", "AHFL_URL": "https://apply.lh.or.kr/p26a"},
        {"SL_PAN_AHFL_DS_CD_NM": "평면도", "CMN_AHFL_NM": "36㎡.png", "AHFL_URL": "https://apply.lh.or.kr/p36"},
        {"SL_PAN_AHFL_DS_CD_NM": "조감도", "CMN_AHFL_NM": "조감도.jpg", "AHFL_URL": "https://apply.lh.or.kr/bird"},
        {"SL_PAN_AHFL_DS_CD_NM": "기타", "CMN_AHFL_NM": "다운로드", "AHFL_URL": "x"},
    ]}])
    lh.apply_supply(item, [{"dsList01": [
        {"HTY_NNA": "26A", "SPL_AR": "45.1", "HSH_CNT": "120"},
        {"HTY_NNA": "36", "SPL_AR": "60.2", "HSH_CNT": "80"},
        {"HTY_NNA": "46B", "SPL_AR": "70.0", "HSH_CNT": "10"},
    ]}])
    from collector import plans
    plans.from_images(item)
    plans.finish(item)
    assert item["units"] == 210
    assert [im["label"] for im in item["images"]] == ["평면도", "평면도", "조감도"]
    plans = {m["type"]: m.get("plan") for m in item["models"]}
    assert plans == {"26A": "https://apply.lh.or.kr/p26a", "36": "https://apply.lh.or.kr/p36", "46B": None}


def test_geocoder_queries_and_fallback(tmp_path, monkeypatch):
    from collector.geo import Geocoder, queries_for

    assert queries_for("서울특별시 강남구 세곡동 100 A1블록") == [
        ("서울특별시 강남구 세곡동 100 A1블록", "주소"), ("서울특별시 강남구 세곡동 100", "주소"), ("서울특별시 강남구 세곡동", "동")]

    class Resp:
        def __init__(self, rows): self.status_code, self._rows = 200, rows
        def json(self): return self._rows

    class Session:
        def __init__(self): self.calls = []
        def get(self, url, params=None, headers=None, timeout=None):
            self.calls.append(params["q"])
            return Resp([{"lat": "37.47", "lon": "127.10"}] if params["q"].endswith("세곡동") else [])

    import collector.geo as geo
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    g = Geocoder(Session(), tmp_path / "geo.json")
    a = {"address": "서울특별시 강남구 세곡동 100 A1블록", "gu": "강남구"}
    g.locate(a)
    assert a["geo"] == {"lat": 37.47, "lng": 127.1, "precision": "동"}
    b = {"address": None, "gu": "중랑구"}
    g.locate(b)
    assert b["geo"]["precision"] == "구"
    g.save()
    g2 = Geocoder(Session(), tmp_path / "geo.json")   # 캐시가 있으면 다시 묻지 않는다
    c = {"address": "서울특별시 강남구 세곡동 100 A1블록", "gu": "강남구"}
    g2.locate(c)
    assert g2.session.calls == [] and c["geo"]["precision"] == "동"


def test_lh_detail_units_from_complex_rows():
    from collector import lh
    item = lh.normalize({"PAN_ID": "7", "PAN_NM": "강서염창 통합공공임대주택 모집", "AIS_TP_CD_NM": "통합공공임대", "PAN_NT_ST_DT": "2026.09.17"}, "임대")
    lh.apply_detail(item, [{"dsSbd": [{"LGDN_ADR": "서울특별시 강서구 공항대로81길 14(염창동)", "HSH_CNT": "14",
                                        "HTN_FMLA_DESC": "개별난방", "DDO_AR": "59.95~59.95", "MVIN_XPC_YM": "2027.02"}]}])
    assert item["units"] == 14 and item["area"] == "59.95㎡" and "개별난방" in item["tags"]
    assert item["address"].startswith("서울특별시 강서구") and item["gu"] == "강서구" and item["moveIn"] == "2027-02"


def test_sh_single_address():
    assert sh.single_address("소재지: 서울특별시 관악구 신림동 1422-5 (에어스페이스)") == "서울특별시 관악구 신림동 1422-5"
    assert sh.single_address("서울특별시 강동구 고덕동 1 / 서울특별시 송파구 거여동 2") is None
    assert sh.single_address("공급 위치는 첨부 참조") is None


def test_applyhome_notice_files():
    html = """<a href="https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?houseManageNo=1&amp;pblancNo=1&amp;atchmnflSeqNo=9&amp;atchmnflSn=4"
      class="btn">모집공고문 보기</a> <a href="/x">기타</a>"""
    assert applyhome.notice_files(html) == [{"name": "모집공고문 보기 (PDF)",
        "url": "https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?houseManageNo=1&pblancNo=1&atchmnflSeqNo=9&atchmnflSn=4"}]


def test_lh_pictures_open_directly_and_know_their_complex():
    """LH 는 그림을 띄우는 쪽(lhImageView) 주소를 준다. 같은 번호의 파일 주소는 <img> 로 바로 열린다."""
    from collector import lh, plans
    item = lh.normalize({"PAN_ID": "6", "PAN_NM": "부천시 행복주택 예비입주자 모집공고", "AIS_TP_CD_NM": "행복주택", "PAN_NT_ST_DT": "2026.12.07"}, "임대")
    view = "https://apply.lh.or.kr/lhapply/lhImageView2.do?fileid="
    lh.apply_detail(item, [
        {"dsSbd": [{"LCC_NT_NM": "부천상동", "LCT_ARA_ADR": "경기도 부천시 상동 1", "SUM_TOT_HSH_CNT": "400"},
                   {"LCC_NT_NM": "부천도당", "LCT_ARA_ADR": "경기도 부천시 도당동 2", "SUM_TOT_HSH_CNT": "136"}]},
        {"dsSbdAhfl": [{"LCC_NT_NM": "부천상동", "CMN_AHFL_NM": "단지조감도.JPG", "AHFL_URL": view + "1"},
                       {"LCC_NT_NM": "부천도당", "CMN_AHFL_NM": "44평면.jpg", "AHFL_URL": view + "2"},
                       {"CMN_AHFL_NM": "36평면.jpg", "AHFL_URL": view + "3"}]}])
    assert [(im["url"].rsplit("/", 1)[1], im.get("site")) for im in item["images"]] == [
        ("lhFile.do?fileid=1", "부천상동"), ("lhFile.do?fileid=2", "부천도당"), ("lhFile.do?fileid=3", None)]
    item["models"] = [{"type": "44", "site": "부천상동"}, {"type": "36", "site": "부천상동"}, {"type": "44", "site": "부천도당"}, {"type": "36", "site": "부천도당"}]
    plans.from_images(item)
    plans.finish(item)
    # 44평면은 부천도당 것. 36평면은 어느 단지 것인지 몰라서 타입에 붙이지 않는다
    assert [bool(m.get("plan")) for m in item["models"]] == [False, False, True, False]
    assert [(p["types"], p.get("site"), p.get("label")) for p in item["plans"]] == [(["44"], "부천도당", None), ([], None, "36평면")]


def _plan_pdf() -> bytes:
    """작은 팸플릿: 표지 / 목차 / 49A 평면 / 49C1 평면(면적으로만 알 수 있음) / 글이 많은 쪽 / 낱말만 있는 쪽."""
    import pymupdf
    doc = pymupdf.open()

    def page(lines, drawing=False):
        p = doc.new_page()
        for i, line in enumerate(lines):
            p.insert_text((50, 60 + i * 14), line, fontname="korea", fontsize=9)
        for k in range(500 if drawing else 0):
            p.draw_line((60 + k % 50 * 8, 300 + k // 50 * 40), (66 + k % 50 * 8, 304 + k // 50 * 40))  # 문 여닫는 자리 같은 빗금
    page(["고덕강일 3단지 분양 안내"])
    page(["목차", "단위세대 평면도 ... 15", "침실 거실 주방"], True)
    page(["49A", "전용 49.96 주거공용 22.58", "침실1 침실2 거실 주방 욕실 현관"], True)
    page(["49C1", "전용 49.97 주거공용 22.22", "침실1 침실2 거실 주방 욕실"], True)
    page(["분양가와 유의사항이 아주 길게 이어지는 글입니다 침실 거실 주방 욕실 49A"] * 45, True)
    page(["단위세대 평면도는 견본주택에서 확인하세요 49A 전용면적"])
    return doc.tobytes()


PLAN_MODELS = [{"type": "49A", "excl": 49.96, "area": 72.54}, {"type": "49B", "excl": 49.97, "area": 72.56},
               {"type": "49C", "excl": 49.97, "area": 72.19}]


def test_pdf_plan_page_detection():
    import pymupdf
    from collector import pdfplans
    doc = pymupdf.open(stream=_plan_pdf(), filetype="pdf")
    hits = pdfplans.scan(doc, "입주자모집공고문.pdf", PLAN_MODELS)
    assert [(h["index"] + 1, pdfplans.types_of(h, PLAN_MODELS)) for h in hits] == [(3, ["49A"]), (4, ["49C"])]
    files = [{"name": n, "url": f"https://x/{i}"} for i, n in enumerate(
        ["신청서 양식.pdf", "입주자모집공고문.pdf", "팸플릿.pdf", "공고문.hwp", "단위세대 평면도.pdf"])]
    assert [f["name"] for f in pdfplans.pdf_files({"files": files})] == ["단위세대 평면도.pdf", "팸플릿.pdf", "입주자모집공고문.pdf"]


def test_pdf_plans_attach_and_cleanup(tmp_path, monkeypatch):
    """PDF 는 한 번만 열고(두 번째 실행은 저장된 결과), 다른 단지 팸플릿과는 섞지 않고, 안 쓰는 옛 그림은 지운다."""
    import json as _json
    from collector import pdfplans, plans
    opened = []

    def fake_jobs(module, jobs, **_):
        for job in jobs:
            opened.append(job["name"])
            yield job, {"pages": [{"page": 12, "url": f"plans/{job['name'][:4]}.webp", "text": "26A 침실 거실 주방"}], "note": "20쪽"}, ""
    monkeypatch.setattr(plans, "run_jobs", fake_jobs)
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "ah_old-p4.jpg").write_bytes(b"x")

    def item():
        return {"source": "LH", "dates": {"end": "2099-01-01"}, "models": [{"type": "26A", "site": "서울공릉"}, {"type": "26B", "site": "서울양원"}],
                "files": [{"name": "서울공릉 팸플릿.pdf", "url": "https://x/1"}, {"name": "서울양원 팸플릿.pdf", "url": "https://x/2"}]}
    n = item()
    pdfplans.attach([n], tmp_path)
    plans.finish(n)
    assert [(p["url"], p["types"], p["src"], p["page"]) for p in n["plans"]] == [("plans/서울공릉.webp", ["26A"], "팸플릿", 12), ("plans/서울양원.webp", [], "팸플릿", 12)]
    assert [m.get("plan") for m in n["models"]] == ["plans/서울공릉.webp", None]
    assert not (tmp_path / "plans" / "ah_old-p4.jpg").exists()
    pdfplans.attach([item()], tmp_path)
    assert opened == ["서울공릉 팸플릿.pdf", "서울양원 팸플릿.pdf"]
    assert set(_json.loads((tmp_path / "plans" / "index.json").read_text())) == {"https://x/1", "https://x/2"}


def test_plan_type_matching():
    """평면도는 숫자가 비슷하다고 붙이지 않는다: 실제 분양 홈페이지에서 틀렸던 경우들."""
    from collector import plans
    arc = ["15", "59", "75A", "75B", "84A", "84B", "104"]
    assert plans.types_in_url("https://arc-thehue.com/img/sub/sup_p15.jpg?v=3", arc) == []            # 15쪽이지 15㎡가 아니다
    assert plans.types_in("84B㎡ 평면 : 총 40세대", arc) == ["84B"]
    assert plans.types_in("15㎡ 평면 : 총 4세대 중 일반분양 1세대, 주거전용면적 15.990", arc) == ["15"]
    assert plans.types_in_url("https://www.arkone-prugio.com/data/cyber/84A/unit_plan.jpg?v=.v100", ["84A", "103A"]) == ["84A"]
    assert plans.types_in_url("https://x.com/masterplan/01.v100.jpg", ["84A", "100"]) == []
    assert plans.types_in_url("https://x.com/plan_59A_ext.png", ["59", "59A"]) == ["59A"]
    assert plans.types_in("84OA·84OA1 타입 평면도", ["84OA", "84OA1", "84OB", "84OPA"]) == ["84OA", "84OA1"]
    assert plans.types_in_url("https://x.com/%ED%8F%89%EB%A9%B4_84B.jpg", ["84B", "89"]) == ["84B"]
    assert plans.types_in("26A형 평면도.jpg", ["26A", "36"]) == ["26A"] and plans.types_in("36㎡.png", ["26A", "36"]) == ["36"]
    assert plans.types_in("2059년 입주", ["59"]) == []
    assert plans.split_type("16형(대학생/청년)") == ("16", "") and plans.split_type("46A-s(주거약자용)") == ("46", "AS")
    # 이름이 달라도 면적이 맞으면 짝짓고(49C1 → 49C), 이름만 같고 면적이 다르면 면적을 따른다
    assert plans.types_for_page("49C1 전용 49.97 주거공용 22.22", PLAN_MODELS) == ["49C"]
    assert plans.types_for_page("49A 침실 거실", PLAN_MODELS) == ["49A"]
    # 그림에서 읽은 글자는 잡음이 많아 더 엄격하게
    assert plans.types_in_ocr("ff 84 A TYPE 3,275 2,065", ["84A", "84B"]) == ["84A"]
    assert plans.types_in_ocr("84 a eee 59", ["84A", "59"]) == []


def test_homepage_image_scoring():
    from collector import homeplans as hp

    def img(url, alt="", w=900, h=700, **extra):
        return {"url": url, "alt": alt, "w": w, "h": h, "near": "", **extra}
    good = [img("https://x.com/img/unit_84a.jpg"), img("https://x.com/iso/iso_59A.png", "59㎡ A 아이소메트릭"), img("https://x.com/a/s02.jpg", tab="59A")]
    bad = [img("https://x.com/img/unit_tit.png"), img("https://x.com/img/unit_key01.png"), img("https://x.com/img/siteplan.jpg"),
           img("https://x.com/img/unit_84a.jpg", w=120, h=80), img("https://x.com/img/community_01.jpg"), img("https://x.com/img/84a_kitchen.jpg")]
    types = ["59A", "84A"]
    assert all(hp.score(i, types, plan_page=True) >= 4 or i.get("tab") for i in good)
    assert not any(hp.score(i, types, plan_page=True) >= 4 for i in bad)
    # 도메인에 '3d'가 들어 있다고 입체 그림이 아니다
    assert not hp.is_solid(img("https://www.xn--3d5b.com/unit/73D.webp")) and hp.is_solid(img("https://x.com/unit/iso_59A.png"))
    assert hp._same_picture_key("https://x.com/sub/m/unit01.jpg") == hp._same_picture_key("https://x.com/sub/unit01.jpg")
    assert hp.home_of({"source": "청약홈", "homepage": "https://apply.lh.or.kr"}) is None
    assert hp.home_of({"source": "청약홈", "homepage": "a-homes.com"}) == "http://a-homes.com"


def test_homepage_plans_attach_from_cache(tmp_path):
    import json as _json
    from collector import homeplans as hp, plans
    (tmp_path / "plans").mkdir()
    today = hp.kst_today().isoformat()
    cached = [{"url": "https://a.com/iso-81a.webp", "types": ["81A"], "kind": "입체"}, {"url": "https://a.com/plan-81a.webp", "types": ["81A"], "kind": "평면"},
              {"url": "https://a.com/plan-76.webp", "types": ["76"], "kind": "평면"}, {"url": "https://a.com/plan-59.webp", "types": ["59"], "kind": "평면"}]
    shared = [{"url": "https://b.com/a14_84a.jpg", "types": ["84A"], "kind": "평면", "file": "a14_84a.jpg"},
              {"url": "https://b.com/84a.jpg", "types": ["84A"], "kind": "평면", "file": "84a.jpg"}]
    (tmp_path / "plans" / "homepages.json").write_text(_json.dumps({
        "http://a.com": {"v": hp.VERSION, "checked": today, "plans": cached}, "http://b.com": {"v": hp.VERSION, "checked": today, "plans": shared}}), encoding="utf-8")
    n = {"source": "청약홈", "name": "단지", "homepage": "a.com", "dates": {"end": today}, "models": [{"type": "81A"}, {"type": "81B"}, {"type": "76"}]}
    twins = [{"source": "청약홈", "name": f"남양주왕숙 {b}블록", "homepage": "b.com", "dates": {"end": today}, "models": [{"type": "84A"}]} for b in ("A-14", "A-20")]
    assert hp.names_other({"url": "https://a.com/unit03.png", "alt": "52㎡ A TYPE"}, ["39", "59B"]) and hp.names_other({"url": "https://a.com/84a.jpg"}, ["49"])
    assert not hp.names_other({"url": "https://a.com/72a.jpg"}, ["72", "81"]) and not hp.names_other({"url": "https://a.com/img_unit022.jpg"}, ["84A"])
    hp.attach([n, *twins], tmp_path)
    for x in (n, *twins):
        plans.finish(x)
    assert [m.get("plan") for m in n["models"]] == ["https://a.com/plan-81a.webp", None, "https://a.com/plan-76.webp"]
    assert len(n["plans"]) == 3  # 이 공고에 없는 59 타입은 뺀다
    # 두 블록이 한 홈페이지를 쓰면 블록 이름이 적힌 그림만 그 블록에 짝짓는다
    assert [t["models"][0].get("plan") for t in twins] == ["https://b.com/a14_84a.jpg", None]


def test_homepage_crawl_end_to_end(tmp_path):
    """가짜 분양 홈페이지: 메뉴를 따라가고, 탭을 눌러 타입을 알아내고, 장식 그림은 거른다."""
    import functools
    import http.server
    import os
    import threading
    import pytest
    from PIL import Image
    from collector import homeplans as hp
    sync_api = pytest.importorskip("playwright.sync_api")
    site = tmp_path / "site"
    site.mkdir()
    for i, name in enumerate(["unit_84a.jpg", "unit_84b.jpg", "unit_tit.png", "siteplan.jpg", "s01.jpg", "s02.jpg"]):
        Image.new("RGB", (900, 700), (200, 200, 30 * i)).save(site / name)
    Image.new("RGB", (900, 700), (90, 90, 90)).save(site / "unit_101c.jpg")            # 이 공고에 없는 타입
    Image.linear_gradient("L").resize((900, 700)).convert("RGB").save(site / "unit_84a_photo.jpg")  # 사진: 바탕이라고 할 색이 없다
    (site / "index.html").write_text("<a href='/site.html'>단지배치도</a><a href='/unit.html'>평면안내</a><a href='/type.html'>타입안내</a>", encoding="utf-8")
    (site / "unit.html").write_text("<img src=unit_tit.png><img src=unit_84a.jpg><img src=siteplan.jpg><img data-src=unit_84b.jpg><img src=unit_101c.jpg><img src=unit_84a_photo.jpg>", encoding="utf-8")
    # 두 블록이 함께 쓰는 홈페이지: 블록 탭을 누르면 그 블록의 타입 탭이 나온다
    for i, name in enumerate(["a31.jpg", "b31.jpg", "a34.jpg", "b34.jpg"]):
        Image.new("RGB", (900, 700), (40 * i, 200, 220)).save(site / name)
    (site / "blocks.html").write_text("""<button onclick="b('31')">A31BL</button><button onclick="b('34')">A34BL</button><div id=t></div><div id=v></div>
      <script>function b(k){t.innerHTML=['a','b'].map(x=>`<button onclick="v.innerHTML='<img src=${x}${k}.jpg>'">84${x.toUpperCase()}</button>`).join('');v.innerHTML=''} b('31')</script>""", encoding="utf-8")
    (site / "type.html").write_text("""<style>.t{display:none}.on{display:block}</style><a href=# onclick="s(1);return false">59A</a><a href=# onclick="s(2);return false">59B</a>
      <div class='t on' id=p1><img src=s01.jpg></div><div class=t id=p2><img src=s02.jpg></div>
      <script>function s(i){document.querySelectorAll('.t').forEach(e=>e.classList.remove('on'));document.getElementById('p'+i).classList.add('on')}</script>""", encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
            except Exception:
                pytest.skip("브라우저가 설치돼 있지 않음")
            got = hp.crawl(browser, f"http://127.0.0.1:{server.server_port}/index.html", [{"type": t} for t in ("84A", "84B", "59A", "59B")], tmp_path / "plans")
            shared = hp.crawl(browser, f"http://127.0.0.1:{server.server_port}/blocks.html", [{"type": "84A"}, {"type": "84B"}], tmp_path / "shared", ["A31", "A34"])
            browser.close()
    finally:
        server.shutdown()
    assert sorted((f["file"], f["types"]) for f in got["plans"]) == [("s01.jpg", ["59A"]), ("s02.jpg", ["59B"]), ("unit_84a.jpg", ["84A"]), ("unit_84b.jpg", ["84B"])]
    assert all(f["url"].startswith("plans/home-") for f in got["plans"])  # 줄인 사본을 둔다
    assert sorted((f["file"], f["types"][0], f["block"]) for f in shared["plans"]) == [("a31.jpg", "84A", "A31"), ("a34.jpg", "84A", "A34"), ("b31.jpg", "84B", "A31"), ("b34.jpg", "84B", "A34")]
    assert len(list((tmp_path / "plans").glob("home-*.webp"))) == 4


def test_only_recruitment_notices():
    keep = [
        "2026년 2차 행복주택 입주자 모집공고",
        "2026년 2차 청년안심주택(공공임대) 입주자 모집공고(정정)",
        "(수정) 2026년 2차 장기미임대 매입임대주택 입주자모집공고",
        "26년 3차 청년 매입임대주택 예비입주자 모집공고",
        "서울번동3 행복주택 예비입주자 모집",
        "2026년 재개발임대주택 일반모집 공고",
        "[토지임대부 사회주택] 옥류서원 입주자 모집 공고문",
    ]
    drop = [
        "2026년 재개발임대주택 입주자 모집 일정 연기 안내",
        "2026년 빈집활용 건설약정방식 매입임대주택 사전공고(수정)",
        "2026년 1차 일반주택형 미리내집(신혼신생아매입임대주택Ⅱ) 입주자 모집공고(2026.08.14.) 주택정보 추가",
        "행복주택 입주자 모집 접수 기간 변경 안내",
        "2026년 국민임대 입주자 모집 취소 공고",
        "행복주택 예비당첨자 게시",
    ]
    assert [t for t in keep if not sh.is_recruitment(t)] == []
    assert [t for t in drop if sh.is_recruitment(t)] == []


def test_capital_region_helpers():
    from collector.common import place_in_text, region_of, sigungu
    assert region_of("경기") == "경기" and region_of(None, "인천광역시 연수구") == "인천" and region_of("부산") is None
    assert sigungu("경기도 성남시 분당구 정자동 1") == "성남시" and sigungu("인천광역시 연수구 송도동") == "연수구"
    assert place_in_text("남양주왕숙 A-1블록 신혼희망타운", "경기") == "남양주시"
    assert place_in_text("하남교산 A2 행복주택", "경기") == "하남시"
    assert place_in_text("인천 미추홀구 매입임대", "인천") == "미추홀구"
    assert place_in_text("광주 송정 행복주택", "경기") is None   # '광주'는 광주광역시와 헷갈려서 줄임말로 안 찾음


def test_applyhome_address_typo():
    """청약홈에는 '장안동 330.-6,10번지' 처럼 잘못 찍힌 주소가 있다 → 지도 검색이 되게 고친다."""
    item = applyhome.normalize(dict(APT_ROW, HSSPLY_ADRES="서울특별시 동대문구 장안동 330.-6,10번지"), applyhome.SOURCES[0], [])
    assert item["address"] == "서울특별시 동대문구 장안동 330-6,10번지" and item["gu"] == "동대문구"


def test_applyhome_keeps_capital_region():
    row = dict(APT_ROW, SUBSCRPT_AREA_CODE_NM="경기", HSSPLY_ADRES="경기도 하남시 교산동 1")
    n = applyhome.normalize(row, applyhome.SOURCES[0], [])
    assert (n["region"], n["gu"]) == ("경기", "하남시")


GH_LIST = """<table><tbody>
<tr> <td>1</td> <td> 행복주택 </td> <td> <a class="text_cut" data-biztynm="행복주택" data-pbanckndcd="01" data-pbancno="811" href="#a"> 연천BIX 경기행복주택 기업체 기숙사 추가모집 공고 </a> </td> <td> 연천군 <td> <img alt="pdf파일" src="/images/sub/pdf.png"/> </td> <td> 2026-10-01 </td> <td> 2026-10-20 <td> 접수중 <td> <button class="btn_normal" data-biztycd="01" data-pbancno="811" type="button">확인</button> </td> <td>22606</td></td></td></td></tr>
<tr> <td>2</td> <td> 장기전세 </td> <td> <a class="text_cut" data-pbancno="790" href="#a"> 경기리츠1호 다산진건데시앙 장기전세주택 예비입주자 모집공고 </a> </td> <td> 남양주시 <td></td> <td> 2026-08-13 </td> <td> 2026-08-24 <td> 접수마감 <td></td> <td>73390</td></td></td></td></tr>
<tr> <td>3</td> <td> 국민임대 </td> <td> <a data-pbancno="780" href="#a"> 다산센트럴파크6단지 국민임대 당첨자 발표 </a> </td> <td> 남양주시 <td></td> <td> 2026-08-01 </td> <td> - <td> - <td></td> <td>1</td></td></td></td></tr>
</tbody></table>"""


def test_gh_list_and_notice():
    from collector import gh
    rows = gh.parse_list(GH_LIST)
    assert [(r["no"], r["kind"], r["place"], r["notice"], r["end"], r["state"]) for r in rows[:2]] == [
        ("811", "행복주택", "연천군", "2026-10-01", "2026-10-20", "접수중"),
        ("790", "장기전세", "남양주시", "2026-08-13", "2026-08-24", "접수마감")]
    n = gh.to_notice(rows[0], gh.BOARDS[0])
    assert (n["region"], n["gu"], n["cat"], n["kind"], n["source"]) == ("경기", "연천군", "임대", "행복주택", "GH")
    assert n["dates"] == {"notice": "2026-10-01", "end": "2026-10-20"} and n["statusHint"] == "접수중"
    assert not sh.is_recruitment(rows[2]["title"])


IH_LIST = """<ul class="nav"><li><a href="/main/bbs/bbsMsgDetail.do?msg_seq=72&bcd=com_regul">안전보건관리규정</a></li></ul>
<ul class="board_list">
<li><a href="/main/bbs/bbsMsgDetail.do?msg_seq=177&cate1=a&bcd=sale_lease&pgno=1">검암역 푸르지오 프라베뉴(검암B-1BL) 입주자모집공고[정정공고]</a> <span>2026.08.25</span> <span>마케팅처</span></li>
<li><a href="/main/bbs/bbsMsgDetail.do?msg_seq=176&cate1=a&bcd=sale_lease&pgno=1">e편한세상 검단 웰카운티(검단AA10-1BL) 소유권이전등기 안내</a> <span>2026.08.24</span></li>
</ul>"""

IH_DETAIL = """<div class="board_view"><p>■ 공급위치 : 인천광역시 서구 검암동 100-1 일원</p>
<p>■ 청약접수 : 2026.09.01 ~ 09.03</p><p>■ 당첨자 발표 : 2026.09.10</p>
<a href="/main/bbs/bbsMsgFileDown.do?bcd=sale_lease&msg_seq=177&fileno=1">입주자모집공고문.pdf [1,024KByte]</a> <a href="/x">미리보기</a></div>"""


def test_ih_list_detail_notice():
    from collector import ih
    rows = ih.parse_list(IH_LIST, "sale_lease")
    assert [(r["seq"], r["date"]) for r in rows] == [("177", "2026-08-25"), ("176", "2026-08-24")]
    assert sh.is_recruitment(rows[0]["title"]) and not sh.is_recruitment(rows[1]["title"])
    d = ih.parse_detail(IH_DETAIL)
    assert d["files"] == [{"name": "입주자모집공고문.pdf", "url": "https://www.ih.co.kr/main/bbs/bbsMsgFileDown.do?bcd=sale_lease&msg_seq=177&fileno=1"}]
    n = ih.to_notice(rows[0], ih.BOARDS[0], d)
    assert (n["region"], n["gu"], n["cat"], n["address"]) == ("인천", "서해구", "분양", "인천광역시 서해구 검암동 100-1")
    assert n["dates"] == {"notice": "2026-08-25", "start": "2026-09-01", "end": "2026-09-03", "winner": "2026-09-10"}
    assert "정정공고" in n["tags"]


def test_still_relevant_and_lh_sale_supply():
    from collector import lh
    from collector.common import kst_today, still_relevant
    from datetime import timedelta
    today = kst_today()
    assert still_relevant({"notice": "2020-01-01"})                                   # 끝나는 날 모르면 살림
    assert not still_relevant({"end": (today - timedelta(days=30)).isoformat()})
    assert still_relevant({"end": (today - timedelta(days=30)).isoformat(), "contract_end": today.isoformat()})
    item = lh.normalize({"PAN_ID": "61183", "PAN_NM": "양주회천 A26 공공분양 입주자 모집공고", "AIS_TP_CD_NM": "공공분양",
                         "CNP_CD_NM": "경기도", "PAN_NT_ST_DT": "2026.10.01"}, "분양")
    lh.apply_supply(item, [{"dsList01": [
        {"HTY_NM": "59.7400A", "RSDN_DDO_AR": "59.74", "SPL_AR": "82.6719", "TOT_HSH_CNT": "262", "SIL_AMT": "353694000"},
        {"HTY_NM": "84.8600A", "RSDN_DDO_AR": "84.86", "SPL_AR": "114.1", "TOT_HSH_CNT": "530", "SIL_AMT": "462100000"}]}])
    assert [(m["type"], m["excl"], m["units"], m["price"]) for m in item["models"]] == [("59A", 59.74, 262, 35369), ("84A", 84.86, 530, 46210)]
    assert (item["units"], item["priceMin"], item["priceMax"], item["region"], item["gu"]) == (792, 35369, 46210, "경기", "양주시")


def test_capital_landmarks_and_exclusions():
    from collector import gh, ih
    from collector.common import place_in_text
    assert place_in_text("장기전세주택 예비입주자 모집공고 (청학아파트)", "인천") == "연수구"
    assert place_in_text("더샵부평센트럴시티 10년 분양전환 공공임대", "인천") == "부평구"
    assert place_in_text("동탄2 A-12블록 행복주택", "경기") == "화성시"
    assert place_in_text("고덕강일 3단지", "서울") == "강동구"
    assert not sh.is_recruitment("2026년 임대아파트 단지 내 상가 입점자 모집 공고(청학)")
    row = {"seq": "1", "title": "장기전세주택 예비입주자 모집공고 (청학아파트)", "date": "2026-07-23", "href": "u"}
    n = ih.to_notice(row, ih.BOARDS[1], None)
    assert (n["kind"], n["gu"]) == ("장기전세", "연수구")


def test_newlywed_town_rental_is_not_sale_and_dedupe_by_block():
    from collector import lh
    rent = lh.normalize({"PAN_ID": "1", "PAN_NM": "하남시 신혼희망타운 행복주택 예비입주자 모집공고(2026.10.01)",
                         "AIS_TP_CD_NM": "행복주택(신혼희망)", "UPP_AIS_TP_NM": "신혼희망타운", "CNP_CD_NM": "경기도"}, "분양")
    sale = lh.normalize({"PAN_ID": "2", "PAN_NM": "시흥하중 A-4블록 신혼희망타운(공공분양) 잔여세대 추가입주자모집공고",
                         "AIS_TP_CD_NM": "공공분양(신혼희망)", "UPP_AIS_TP_NM": "신혼희망타운", "CNP_CD_NM": "경기도"}, "분양")
    assert (rent["cat"], sale["cat"]) == ("임대", "분양")
    ah = applyhome.normalize(dict(APT_ROW, HOUSE_NM="시흥하중지구 A-4블록 신혼희망타운(공공분양) 추가입주자모집",
                                  SUBSCRPT_AREA_CODE_NM="경기", HSSPLY_ADRES="경기도 시흥시 하중동 1"), applyhome.SOURCES[0], [])
    assert ah["kind"] == "신혼희망타운"
    out = build.dedupe([ah, sale, rent])
    assert [i["id"] for i in out] == [ah["id"], rent["id"]] and ah["links"][0]["label"] == "LH 공고"
    assert build._block_key("역곡지구 하우스토리(부천역곡지구 A-2BL) 신혼희망타운") == ("부천역곡", "A2")
    assert not build._same_block(build._block_key("수원당수 A-3블록"), build._block_key("수원당수지구 A5블록"))


def test_seen_registry_keeps_first_seen_after_gap():
    today = date(2026, 11, 2)
    seen = {"ah:apt:1:1": "2026-07-10"}
    fresh = {"청약홈": [{"id": "ah:apt:1:1", "source": "청약홈", "cat": "분양", "name": "a", "dates": {"end": "2026-11-20"}},
                       {"id": "ah:apt:2:2", "source": "청약홈", "cat": "분양", "name": "b", "dates": {"end": "2026-11-20"}}]}
    out = {n["id"]: n for n in build.merge([], fresh, {"청약홈": {"ok": True}}, today, seen)}
    assert out["ah:apt:1:1"]["firstSeen"] == "2026-07-10"     # 전날 목록에 없었어도 예전에 본 공고
    assert out["ah:apt:2:2"]["firstSeen"] == "2026-11-02" and seen["ah:apt:2:2"] == "2026-11-02"


def test_applyhome_empty_list_counts_as_failure(monkeypatch):
    import pytest
    from collector.common import SourceError
    monkeypatch.setattr(applyhome, "_fetch_details", lambda *a, **k: [])
    monkeypatch.setattr(applyhome.time, "sleep", lambda s: None)
    with pytest.raises(SourceError, match="하나도"):   # 모든 종류가 빈 응답이면 출처 전체 실패 → 지난 데이터 유지
        applyhome.collect(None, "key")


def test_job_postings_excluded():
    assert not sh.is_recruitment("2027년 강남주거안심종합센터 희망돌보미(사무지원) 모집공고")
    assert not sh.is_recruitment("주거복지 기간제 근로자 채용 공고")
    assert sh.is_recruitment("2026년 3차 희망하우징(공공기숙사) 잔여세대 입주자 모집공고")


def test_block_key_with_district_number_and_non_housing():
    from collector.common import is_recruitment_title
    assert build._same_block(build._block_key("안산신길2 B-1블록 공공분양주택 입주자 모집공고"),
                             build._block_key("안산신길2지구 B-1블록 공공분양주택(본청약)"))
    assert not build._same_block(build._block_key("안산신길2 B-1블록"), build._block_key("안산신길2 A-6블록"))
    assert not is_recruitment_title("인천계양 A3블록 가정어린이집 운영예정자 모집공고(1회차)")
    assert is_recruitment_title("[청년형] 특화형 매입임대주택 입주자 모집 공고(운영기관 : 한지붕 협동조합)")


MYHOME_ROWS = [
    {"pblancId": "18001", "houseSn": "1", "pblancNm": "2026년 하반기 경기행복주택 예비입주자 추가모집 공고", "suplyInsttNm": "경기주택도시공사",
     "suplyTyNm": "행복주택", "houseTyNm": "아파트", "rcritPblancDe": "20261016", "beginDe": "20261105", "endDe": "20261107",
     "przwnerPresnatnDe": "20261228", "brtcNm": "경기도", "signguNm": "수원시 권선구", "fullAdres": "경기도 수원시 권선구 호매실동 1",
     "hsmpNm": "수원호매실 A1", "sumSuplyCo": "30", "rentGtn": "15200000", "mtRntchrg": "182000", "url": "https://apply.gh.or.kr/x"},
    {"pblancId": "18001", "houseSn": "2", "pblancNm": "2026년 하반기 경기행복주택 예비입주자 추가모집 공고", "suplyInsttNm": "경기주택도시공사",
     "suplyTyNm": "행복주택", "rcritPblancDe": "20261016", "beginDe": "20261105", "endDe": "20261108", "brtcNm": "경기도",
     "signguNm": "화성시", "hsmpNm": "화성동탄 A2", "sumSuplyCo": "20", "rentGtn": "12000000", "mtRntchrg": "150000"},
    {"pblancId": "18002", "pblancNm": "하남교산 A1 행복주택 입주자 모집", "suplyInsttNm": "LH", "brtcNm": "경기도", "rcritPblancDe": "20261016"},
    {"pblancId": "18003", "pblancNm": "용인 기흥 행복주택 입주자 모집공고", "suplyInsttNm": "용인도시공사", "suplyTyNm": "행복주택",
     "brtcNm": "경기도", "signguNm": "용인시 기흥구", "rcritPblancDe": "20261020", "endDe": "20261120"},
]


def test_myhome_grouping_and_board_merge():
    from collector import myhome
    items = {i["id"]: i for i in myhome.group_notices(MYHOME_ROWS, "임대")}
    assert set(items) == {"mh:18001", "mh:18003"}                    # LH 공고는 뺀다
    gh = items["mh:18001"]
    assert (gh["source"], gh["region"], gh["gu"], gh["kind"], gh["units"]) == ("GH", "경기", "수원시", "행복주택", 50)
    assert gh["dates"] == {"notice": "2026-10-16", "start": "2026-11-05", "end": "2026-11-08", "winner": "2026-12-28"}
    assert gh["rent"] == {"deposit": 1200, "monthly": 150000} and gh["complexes"] == ["수원호매실 A1", "화성동탄 A2"]
    assert items["mh:18003"]["source"] == "용인도시공사"
    board = {"id": "gh:rent:811", "source": "GH", "cat": "임대", "name": "26년 하반기 경기행복주택 예비입주자 추가모집 공고",
             "url": "https://apply.gh.or.kr/b", "dates": {"notice": "2026-10-16"}}
    out = build.merge_board_into_myhome([gh, board])
    assert [i["id"] for i in out] == ["mh:18001"] and gh["links"] == [{"label": "GH 공고", "url": "https://apply.gh.or.kr/b"}]


def test_ih_api_rows_keep_board_ids():
    from collector import ih
    rows = ih.api_rows([
        {"tyNm": "임대", "seNm": "임대", "crtYmd": "2026-11-03", "sj": "2026년 행복주택 예비입주자 모집 공고(구월7단지)",
         "link": "https://www.ih.co.kr/main/bbs/bbsMsgDetail.do?msg_seq=4501&cate1=general&bcd=notice&pgdiv=general"},
        {"tyNm": "분양", "seNm": "분양", "crtYmd": "20261101", "sj": "검단 AA21 입주자모집공고",
         "link": "/main/bbs/bbsMsgDetail.do?msg_seq=180&cate1=a&bcd=sale_lease"},
    ])
    assert [(r["seq"], r["date"]) for r in rows["rent"]] == [("4501", "2026-11-03")]
    assert rows["sale"][0]["href"].startswith("https://www.ih.co.kr/main/bbs/bbsMsgDetail.do?msg_seq=180")
    n = ih.to_notice(rows["rent"][0], ih.BOARDS[1], None)
    assert n["id"] == "ih:rent:4501" and n["gu"] == "남동구"


def test_ih_api_empty_response_is_failure():
    import pytest
    from collector import ih
    from collector.common import SourceError

    class Resp:
        status_code = 200
        text = '{"response":{"header":{"resultCode":"00"},"body":{"posts":[]}}}'
        def json(self): return {"response": {"header": {"resultCode": "00"}, "body": {"posts": []}}}

    class Session:
        def get(self, url, params=None, timeout=None): return Resp()

    with pytest.raises(SourceError, match="받지 못했습니다"):
        ih._collect_api(Session(), "key", "2026-07-01")


def test_ih_relay_fresh_stale_missing(tmp_path):
    import json
    from datetime import datetime, timedelta
    from collector import ih
    from collector.common import KST
    now = datetime(2026, 12, 11, 12, 0, tzinfo=KST)
    assert ih.from_relay(tmp_path, now) is None  # 파일 없음
    item = {"id": "ih:rent:1", "name": "영구임대 예비입주자 모집"}
    path = tmp_path / ih.RELAY_FILE
    path.write_text(json.dumps({"fetchedAt": (now - timedelta(hours=5)).isoformat(), "notices": [item], "failed": []}))
    notices, failed, fetched = ih.from_relay(tmp_path, now)
    assert notices == [item] and failed == []
    path.write_text(json.dumps({"fetchedAt": (now - timedelta(days=4)).isoformat(), "notices": [item]}))
    assert ih.from_relay(tmp_path, now) is None  # 오래됨 → 직접 접속 시도
    path.write_text("{broken")
    assert ih.from_relay(tmp_path, now) is None


def test_build_uses_ih_relay(tmp_path, monkeypatch):
    import json
    from collector import ih
    from collector.common import kst_now
    item = {"id": "ih:rent:7", "name": "x"}
    (tmp_path / ih.RELAY_FILE).write_text(json.dumps({"fetchedAt": kst_now().isoformat(), "notices": [item], "failed": ["sale"]}))
    monkeypatch.setattr(ih, "collect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("직접 접속하면 안 됨")))
    extra = {}
    assert build._ih(None, None, tmp_path, extra) == ([item], ["sale"])
    assert extra["via"].startswith("서울 서버")


def test_seoul_gu_from_neighborhood_names():
    from collector.common import seoul_gus
    cases = {"서울공릉, 서울양원S1BL 행복주택": ["노원구", "중랑구"], "창동 도전숙": ["도봉구"], "마곡지구 9단지": ["강서구"], "신정도시마을 장기전세": ["양천구"],
             "고덕강일 3단지": ["강동구"], "모집공고 오류 정정": [], "강서구 마곡 / 송파구 위례": ["강서구", "송파구"], "서울대방 신혼희망타운": ["동작구"], None: []}
    assert {k: seoul_gus(k) for k in cases} == cases


def test_incheon_new_districts():
    """2026-07 개편으로 바뀐 인천 구 이름."""
    from collector.common import current_address, place_in_text, sigungu
    assert sigungu("인천광역시 서구 검암동 1") == "서해구" and sigungu("인천광역시 서구 원당동 1") == "검단구"
    assert sigungu("인천광역시 중구 운서동 1") == "영종구" and sigungu("인천광역시 동구 송림동 1") == "제물포구"
    assert sigungu("서울특별시 중구 신당동 1") == "중구"
    assert current_address("인천광역시 서구 검암동 100-1") == "인천광역시 서해구 검암동 100-1"
    assert place_in_text("검단신도시 AA32블록", "인천") == "검단구"


def test_sh_home_address_skips_offices():
    head = "접수처: 서울특별시 강남구 개포로 621 서울주택도시개발공사 "
    assert sh.home_addresses(head) == []
    assert sh.single_address(head + "■ 주택 위치: 서울특별시 중랑구 신내동 645") == "서울특별시 중랑구 신내동 645"
    assert sh.single_address("방문접수 장소 : 서울특별시 동작구 장승배기로 70 동작구청") is None
    row = {"seq": "1", "title": "신내의료안심주택 예비입주자 모집공고", "dept": None, "date": "2026-12-01"}
    n = sh.to_notice(row, sh.BOARDS[1], {"text": head, "files": []}, "u")
    assert (n["gu"], n["address"], n["kind"], n["targets"]) == ("중랑구", None, "의료안심주택", ["고령자"])


def test_lh_many_sites_and_rent():
    from collector import lh
    item = lh.normalize({"PAN_ID": "8", "PAN_NM": "서울공릉, 서울양원 행복주택 예비입주자 모집", "AIS_TP_CD_NM": "행복주택", "PAN_NT_ST_DT": "2026.12.01"}, "임대")
    lh.apply_detail(item, [{"dsSbd": [
        {"LCC_NT_NM": "서울공릉", "LGDN_ADR": "서울특별시 노원구 공릉동 1", "HSH_CNT": "280"},
        {"LCC_NT_NM": "서울양원", "LGDN_ADR": "서울특별시 중랑구 망우동 2", "HSH_CNT": "120"}]}])
    assert item["gus"] == ["노원구", "중랑구"] and [x["name"] for x in item["sites"]] == ["서울공릉", "서울양원"]
    assert (item["units"], item["unitsBasis"]) == (400, "단지")  # 예비입주자 모집: 단지 전체 세대수
    lh.apply_supply(item, [{"dsList01": [
        {"HTY_NNA": "16형(대학생/청년)", "SBD_LGO_NM": "서울공릉", "DDO_AR": "16.9", "NOW_HSH_CNT": "10", "LS_GMY": "31,000,000", "RFE": "120,000"},
        {"HTY_NNA": "36A", "SBD_LGO_NM": "서울양원", "DDO_AR": "36.8", "NOW_HSH_CNT": "5", "LS_GMY": "62,000,000", "RFE": "250,000"}]}])
    assert [(m["type"], m["site"], m["units"], m["deposit"], m["monthly"]) for m in item["models"]] == [
        ("16형(대학생/청년)", "서울공릉", 10, 3100, 120000), ("36A", "서울양원", 5, 6200, 250000)]
    assert item["rent"] == {"deposit": 3100, "monthly": 120000} and {"청년", "대학생"} <= set(item["targets"])


def test_lh_schedule_before_notice_is_dropped():
    from collector import lh
    item = lh.normalize({"PAN_ID": "3", "PAN_NM": "[정정공고] 하남풍산3단지 국민임대 예비입주자 모집", "AIS_TP_CD_NM": "국민임대", "CNP_CD_NM": "경기도",
                         "PAN_NT_ST_DT": "2026.12.24", "PAN_SS": "공고중"}, "임대")
    lh.apply_detail(item, [{"dsSplScdl": [{"ACP_DTTM": "2026.12.15 ~ 2026.12.15", "PZWR_ANC_DT": "2027.05.07"}]}])
    assert item["dates"] == {"notice": "2026-12-24", "winner": "2027-05-07"} and item["dateBasis"] == "없음"


def test_last_day_caps_long_contract_periods():
    from collector.common import last_day
    assert last_day({"end": "2026-12-10", "contract_start": "2027-01-05", "contract_end": "2029-01-04"}) == "2027-03-06"
    assert last_day({"notice": "2026-12-10"}) is None


def test_absorb_and_carry_over_lh_attachments():
    """청약홈 단지에 LH 공고의 팸플릿을 붙이고, LH 목록에서 먼저 내려가도 이어받는다."""
    def apt():
        return {"id": "ah:apt:1:1", "source": "청약홈", "cat": "분양", "name": "시흥하중 A-4블록 신혼희망타운", "dates": {"notice": "2026-12-01"}}
    ah = apt()
    lh_item = {"id": "lh:9", "source": "LH", "cat": "분양", "name": "시흥하중지구 A-4블록 공공분양 입주자모집공고", "dates": {"notice": "2026-12-01"},
               "url": "https://apply.lh.or.kr/9", "moveIn": "2028-05",
               "files": [{"name": "팸플릿.pdf", "url": "https://apply.lh.or.kr/p"}]}
    first = build.dedupe([ah, lh_item])
    assert [i["id"] for i in first] == ["ah:apt:1:1"] and first[0]["files"][0]["name"] == "팸플릿.pdf" and first[0]["moveIn"] == "2028-05"
    again = build.dedupe([first[0], lh_item])[0]
    assert len(again["links"]) == 1 and len(again["files"]) == 1  # 매일 다시 합쳐도 늘어나지 않는다
    fresh = apt()
    build.carry_over([fresh], {"ah:apt:1:1": first[0]})
    assert fresh["links"][0]["label"] == "LH 공고" and fresh["files"][0]["url"] == "https://apply.lh.or.kr/p"


def test_undated_repost_series_keeps_latest():
    from collector.common import drop_reposts
    rows = [{"id": i, "name": n, "dates": d} for i, n, d in [
        ("1", "창업특화주택 입주자 모집 공고", {"notice": "2026-10-01"}), ("2", "창업특화주택 추가 모집 공고", {"notice": "2026-11-01"}),
        ("3", "창업특화주택 추가(2차) 모집 공고", {"notice": "2026-12-01"}), ("4", "청년 매입임대 1차 모집 공고", {"notice": "2026-10-01", "end": "2026-10-20"}),
        ("5", "청년 매입임대 2차 모집 공고", {"notice": "2026-12-01", "end": "2026-12-20"})]]
    assert {r["id"] for r in drop_reposts(rows)} == {"3", "4", "5"}
