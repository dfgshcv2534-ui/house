#!/usr/bin/env bash
# iH 게시판을 읽어 docs/data/ih_relay.json 이 바뀌었으면 올린다. (cron 이 3시간마다 실행)
set -euo pipefail
cd "$(dirname "$0")/../.."
echo "--- $(TZ=Asia/Seoul date '+%F %T')"
git pull -q --rebase origin main
"$HOME/house-venv/bin/python" -m collector.ih_relay
git add docs/data/ih_relay.json
if git diff --cached --quiet; then echo "올릴 변경 없음"; exit 0; fi
git commit -qm "iH 공고 (서울 서버) $(TZ=Asia/Seoul date '+%F %H:%M')"
for i in 1 2 3; do
  git pull -q --rebase origin main && git push -q origin main && { echo "올림"; exit 0; }
  sleep 15
done
echo "올리기 실패"; exit 1
