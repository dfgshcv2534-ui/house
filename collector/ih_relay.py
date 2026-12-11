"""한국 서버에서 iH 게시판을 읽어 docs/data/ih_relay.json 으로 저장한다 (requests·beautifulsoup4 만 필요).

    python -m collector.ih_relay            # 바뀐 게 있으면 파일을 다시 쓴다
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import ih
from .common import kst_now, log, make_session

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "docs" / "data" / ih.RELAY_FILE
REFRESH = timedelta(hours=20)  # 공고가 그대로여도 이 간격으로는 다시 써서 '살아 있음'을 알린다


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="iH 게시판 → 중계 파일")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    session = make_session()
    if not ih._board_reachable(session):
        log.error("iH 홈페이지에 접속되지 않습니다 — 파일을 그대로 둡니다")
        return 2
    notices, failed = ih.collect(session)  # 키 없이 게시판 경로만
    now = kst_now()
    try:
        old = json.loads(args.out.read_text(encoding="utf-8"))
        unchanged = old.get("notices") == notices and old.get("failed") == failed
        fresh = now - datetime.fromisoformat(old["fetchedAt"]) < REFRESH
    except (OSError, ValueError, KeyError):
        unchanged = fresh = False
    if unchanged and fresh:
        log.info("iH 공고 %d건, 바뀐 것 없음", len(notices))
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"fetchedAt": now.isoformat(timespec="minutes"), "notices": notices, "failed": failed}
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("iH 공고 %d건 저장 → %s", len(notices), args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
