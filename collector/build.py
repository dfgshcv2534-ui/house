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

from . import applyhome, gh, homeplans, ih, lh, myhome, pdfplans, sh
from .geo import Geocoder
from .common import SPECIAL, SourceError, api_key, kst_now, kst_today, log, make_session

DATA_DIR = Path(__file__).resolve().parent.parent / "docs" / "data"
KEEP_AFTER_END_DAYS = 14
KEEP_UNDATED_DAYS = 90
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
                match.setdefault("links", []).append({"label": f"{item['source']} 공고", "url": item.get("url")})
                if item.get("files") and not match.get("files"):
                    match["files"] = item["files"]
                continue
        out.append(item)
    return out


def dedupe(items: list[dict]) -> list[dict]:
    """SH·LH 분양 공고 중 청약홈 단지명과 겹치는 것은 청약홈 항목의 '다른 공고 링크'로 합친다."""
    ah = [i for i in items if i["source"] == "청약홈"]
    keys = [(i, _norm_name(i["name"]), _block_key(i["name"])) for i in ah]
    out = []
    for item in items:
        if item["source"] != "청약홈" and item["cat"] in ("분양", SPECIAL):
            mine, block = _norm_name(item["name"]), _block_key(item["name"])
            match = next((a for a, k, b in keys if (len(k) >= 4 and k in mine) or _same_block(b, block)), None)
            if match:
                match.setdefault("links", []).append({"label": f"{item['source']} 공고", "url": item.get("url")})
                continue
        out.append(item)
    return out


def keep(item: dict, today: date) -> bool:
    d = item.get("dates", {})
    end = max((d[k] for k in ("end", "winner", "contract_end") if d.get(k)), default=None)
    if end:
        return end >= (today - timedelta(days=KEEP_AFTER_END_DAYS)).isoformat()
    notice = d.get("notice")
    return bool(notice) and notice >= (today - timedelta(days=KEEP_UNDATED_DAYS)).isoformat()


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
    merged = [i for i in dedupe(merge_board_into_myhome(merged)) if keep(i, today)]
    merged.sort(key=lambda i: (i.get("dates", {}).get("notice") or "", i["id"]), reverse=True)
    return merged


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
    geocoder = Geocoder(session, args.out / "geocode.json")
    for n in notices:
        geocoder.locate(n)
    geocoder.save()
    pdfplans.attach(session, notices, args.out.parent)
    homeplans.attach(notices, args.out.parent)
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
