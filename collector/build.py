"""모든 출처를 모아 docs/data/notices.json 과 meta.json 을 만든다.

- 한 출처가 실패하면 그 출처의 지난 데이터를 그대로 유지한다 (사이트가 갑자기 비지 않게).
- 처음 보는 공고에는 firstSeen 을 오늘로 찍어 '신규' 표시에 쓴다.
- 청약홈과 SH·LH에 같은 분양 공고가 있으면 청약홈 쪽만 남긴다.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from . import applyhome, gh, homeplans, ih, lh, myhome, pdfplans, plans, sh, shhouse, shpamphlet
from .geo import Geocoder
from .common import SPECIAL, SourceError, api_key, get, kst_now, kst_today, last_day, log, make_session, tidy_contract, tidy_units

DATA_DIR = Path(__file__).resolve().parent.parent / "docs" / "data"
KEEP_AFTER_END_DAYS = 14
KEEP_UNDATED_DAYS = 90
KEEP_ROLLING_DAYS = 200  # 다 찰 때까지 받는 모집은 오래 열려 있다
ID_PREFIX = {"청약홈": "ah:", "SH": "sh:", "GH": "gh:", "iH": "ih:", "LH": "lh:", "LH 사전청약": "lhp:", "마이홈": "mh:"}


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _norm_name(text: str | None) -> str:
    text = re.sub(r"\(.*?\)|\[.*?\]", "", text or "")
    text = re.sub(r"\d{4}년|제?\d+차|입주자|모집|공고|분양|정정|변경|주택|아파트|\s", "", text)
    return text


_BLOCK = re.compile(r"([가-힣]{2,}?\d{0,2})(?:택지개발지구|공공주택지구|지구|택지)?\s*\(?\s*([A-Za-z]{1,2})\s*-?\s*(\d{1,2}(?:-\d)?)\s*(?:블록|BL)", re.I)


def _block_key(text: str | None) -> tuple[str, str] | None:
    """'시흥하중지구 A-4블록' / '시흥하중 A-4블록' → ('시흥하중', 'A4'). 같은 단지를 이름이 조금 달라도 알아본다."""
    m = _BLOCK.search(text or "")
    return (m.group(1), f"{m.group(2).upper()}{m.group(3)}") if m else None


def _same_block(a, b) -> bool:
    return bool(a and b) and a[1] == b[1] and (a[0].endswith(b[0]) or b[0].endswith(a[0]))


def merge_board_into_myhome(items: list[dict]) -> list[dict]:
    """GH·iH 게시판에서 받은 공고와 마이홈에서 받은 같은 공고가 둘 다 있으면, 일정·주소·보증금이 있는 마이홈 쪽을 남긴다."""
    mh = [(i, _norm_name(i["name"])) for i in items if i["id"].startswith("mh:")]
    out = []
    for item in items:
        if item["id"].startswith(("gh:", "ih:")):
            mine = _norm_name(item["name"])
            match = next((m for m, k in mh if m["source"] == item["source"] and min(len(k), len(mine)) >= 6
                          and (k in mine or mine in k)), None)
            if match:
                absorb(match, item)
                continue
        out.append(item)
    return out


def _merge_by_url(a: list, b: list) -> list:
    out, urls = list(a), {x.get("url") for x in a if isinstance(x, dict)}
    for x in b:
        if isinstance(x, dict) and x.get("url") in urls:
            continue
        out.append(x)
        urls.add(x.get("url") if isinstance(x, dict) else None)
    return out


def absorb(match: dict, item: dict) -> None:
    """같은 단지의 LH·SH 공고를 청약홈 항목에 합친다: 링크뿐 아니라 첨부(팸플릿)·단지 이미지·입주 예정월까지."""
    link = {"label": f"{item['source']} 공고", "url": item.get("url")}
    match["links"] = _merge_by_url(match.get("links") or [], [link])
    for key in ("files", "images"):
        if item.get(key):
            match[key] = _merge_by_url(match.get(key) or [], item[key])
    if item.get("moveIn") and not match.get("moveIn"):
        match["moveIn"] = item["moveIn"]
    for tag in item.get("tags") or []:
        if tag not in ("정정공고",) and tag not in match.setdefault("tags", []):
            match["tags"].append(tag)


def dedupe(items: list[dict]) -> list[dict]:
    """SH·LH 분양 공고 중 청약홈 단지와 같은 것은 청약홈 항목 하나로 합친다."""
    ah = [i for i in items if i["source"] == "청약홈"]
    keys = [(i, _norm_name(i["name"]), _block_key(i["name"])) for i in ah]
    out = []
    for item in items:
        if item["source"] != "청약홈" and item["cat"] in ("분양", SPECIAL):
            mine, block = _norm_name(item["name"]), _block_key(item["name"])
            match = next((a for a, k, b in keys if (len(k) >= 4 and k in mine) or _same_block(b, block)), None)
            if match:
                absorb(match, item)
                continue
        out.append(item)
    return out


def carry_over(items: list[dict], prev_by_id: dict[str, dict]) -> None:
    """LH·SH 목록에서 먼저 내려간 공고의 링크·첨부·이미지를 지난 데이터에서 이어받는다."""
    for item in items:
        old = prev_by_id.get(item["id"])
        if item["source"] != "청약홈" or not old or not old.get("links") or item.get("links"):
            continue
        for key in ("links", "files", "images"):
            if old.get(key):
                item[key] = _merge_by_url(item.get(key) or [], old[key])


def keep(item: dict, today: date) -> bool:
    end = last_day(item.get("dates", {}))
    if end:
        return end >= (today - timedelta(days=KEEP_AFTER_END_DAYS)).isoformat()
    notice = item.get("dates", {}).get("notice")
    days = KEEP_ROLLING_DAYS if item.get("rolling") and "마감" not in (item.get("statusHint") or "") else KEEP_UNDATED_DAYS
    return bool(notice) and notice >= (today - timedelta(days=days)).isoformat()


def _ih(session, key, data_dir: Path, status_extra: dict):
    relay = ih.from_relay(data_dir, kst_now())
    if relay is None:
        return ih.collect(session, key)
    notices, failed, fetched = relay
    status_extra["via"] = f"서울 서버 ({fetched})"
    return notices, failed


def run_sources(session, key, data_dir: Path = DATA_DIR) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    results: dict[str, list[dict]] = {}
    status: dict[str, dict] = {}
    extra: dict[str, dict] = {}
    jobs = {
        "청약홈": lambda: applyhome.collect(session, key),
        "SH": lambda: sh.collect(session),
        "GH": lambda: gh.collect(session),
        "iH": lambda: _ih(session, key, data_dir, extra.setdefault("iH", {})),
        "LH": lambda: lh.collect(session, key),
        "LH 사전청약": lambda: lh.collect_pre(session, key),
        "마이홈": lambda: myhome.collect(session, key),
    }
    for name, job in jobs.items():
        try:
            items, failed_parts = job()
            results[name] = items
            status[name] = {"ok": not failed_parts, "count": len(items), "failedParts": failed_parts, **extra.get(name, {})}
        except SourceError as e:
            log.error("%s 건너뜀: %s", name, e)
            status[name] = {"ok": False, "count": 0, "message": str(e)}
        except Exception as e:  # 예상 못 한 오류도 다른 출처는 살린다
            log.exception("%s 수집 중 오류", name)
            status[name] = {"ok": False, "count": 0, "message": f"{type(e).__name__}: {e}"}
    return results, status


def _part_of(item_id: str) -> str:
    parts = item_id.split(":")
    return parts[1] if len(parts) > 2 else parts[-1]


def merge(previous: list[dict], results: dict[str, list[dict]], status: dict[str, dict], today: date,
          seen: dict[str, str] | None = None) -> list[dict]:
    prev_by_id = {p["id"]: p for p in previous}
    merged: list[dict] = []
    for name, prefix in ID_PREFIX.items():
        fresh = results.get(name)
        old = [p for p in previous if p["id"].startswith(prefix)]
        if fresh is None:  # 출처 전체 실패 → 지난 데이터 유지
            merged.extend(dict(p, stale=True) for p in old)
            continue
        merged.extend(fresh)
        failed_parts = set(status.get(name, {}).get("failedParts") or [])
        fresh_ids = {f["id"] for f in fresh}
        merged.extend(dict(p, stale=True) for p in old if p["id"] not in fresh_ids and _part_of(p["id"]) in failed_parts)
    for item in merged:
        # 잠깐 목록에서 빠졌다 돌아온 공고가 '새 공고'로 다시 잡히지 않게 처음 본 날을 따로 기억한다
        item["firstSeen"] = min(filter(None, [prev_by_id.get(item["id"], {}).get("firstSeen"),
                                              (seen or {}).get(item["id"])]), default=today.isoformat())
        if seen is not None:
            seen.setdefault(item["id"], item["firstSeen"])
    merged = dedupe(merge_board_into_myhome(merged))
    carry_over(merged, prev_by_id)
    merged = [i for i in merged if keep(i, today)]
    merged.sort(key=lambda i: (i.get("dates", {}).get("notice") or "", i["id"]), reverse=True)
    return merged


def attempt(name: str, job):
    """덧붙이는 단계(평면도·위치)는 실패해도 공고 목록은 그대로 나가게 한다."""
    try:
        return job()
    except Exception:
        log.exception("%s 단계 실패", name)
        print(f"::warning::{name} 단계에서 오류가 나 건너뛰었습니다")
        return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="서울 공공주택 공고 수집")
    parser.add_argument("--out", type=Path, default=DATA_DIR)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")

    today = kst_today()
    notices_path = args.out / "notices.json"
    previous = load_json(notices_path, [])
    session = make_session()
    results, status = run_sources(session, api_key(), args.out)

    if not results:
        log.error("모든 출처 수집 실패 — 기존 데이터를 그대로 둡니다")
        for name, st in status.items():
            print(f"::error::{name}: {st.get('message', '실패')}")
        return 1

    seen_path = args.out / "seen.json"
    seen = load_json(seen_path, {})
    notices = merge(previous, results, status, today, seen)
    cutoff = (today - timedelta(days=400)).isoformat()
    write_json(seen_path, {k: v for k, v in seen.items() if v >= cutoff})
    for n in notices:
        plans.reset(n)
        plans.from_images(n)
    # 공고문에서 빠진 일정·주소·공급표도 채운다 → 아래의 단지 찾기·지도보다 먼저
    attempt("공고문 PDF", lambda: pdfplans.attach(notices, args.out.parent))
    missing = attempt("SH주택정보", lambda: shhouse.attach(notices, session, args.out)) or []
    attempt("SH 전자팸플릿", lambda: shpamphlet.attach(missing, args.out.parent))
    for n in notices:
        tidy_contract(n)
        tidy_units(n)
    notices = [n for n in notices if keep(n, today)]  # 접수일을 이제야 알게 된 지난 공고
    geocoder = Geocoder(session, args.out / "geocode.json")
    for n in notices:
        geocoder.locate(n)
    geocoder.save()
    attempt("분양 홈페이지", lambda: homeplans.attach(notices, args.out.parent))
    attempt("그림 사본", lambda: plans.keep_copies(notices, args.out.parent, lambda url: get(session, url, attempts=2).content))
    for n in notices:
        plans.finish(n)
    log.info("평면도: 공고 %d건 중 %d건, 주택형 %d개 중 %d개", len(notices), sum(1 for n in notices if n.get("plans")),
             sum(len(n.get("models") or []) for n in notices), sum(1 for n in notices for m in n.get("models") or [] if m.get("plan")))
    new_count = sum(1 for n in notices if n["firstSeen"] == today.isoformat())
    meta = {
        "updatedAt": kst_now().isoformat(timespec="minutes"),
        "baseDate": today.isoformat(),
        "sources": status,
        "total": len(notices),
        "newToday": new_count,
    }
    write_json(notices_path, notices)
    write_json(args.out / "meta.json", meta)

    for name, st in status.items():
        if not st["ok"]:
            print(f"::warning::{name} 수집 문제: {st.get('message') or '일부 실패 ' + str(st.get('failedParts'))}")
    log.info("저장 완료: %d건 (신규 %d) → %s", len(notices), new_count, notices_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
