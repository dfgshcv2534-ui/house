#!/usr/bin/env bash
# 오라클 클라우드 서울 VM(Ubuntu)에서 한 번만 실행:
#   curl -fsSL https://raw.githubusercontent.com/dfgshcv2534-ui/house/main/deploy/oracle/setup.sh | bash
# 하는 일: git·파이썬 설치 → 이 레포 전용 배포 키 만들기(등록 안내) → 레포 받기 → 시험 실행 → 3시간마다 자동 실행 등록
set -euo pipefail
REPO="dfgshcv2534-ui/house"
DIR="$HOME/house"
KEY="$HOME/.ssh/house_deploy"

echo "== 1/5 프로그램 설치"
sudo apt-get update -qq
sudo apt-get install -y -qq git python3-venv >/dev/null

echo "== 2/5 이 레포에만 쓸 수 있는 배포 키"
mkdir -p ~/.ssh && chmod 700 ~/.ssh
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N "" -f "$KEY" -C "house-ih-relay"
grep -q "Host github-house" ~/.ssh/config 2>/dev/null || cat >> ~/.ssh/config <<CFG
Host github-house
  HostName github.com
  User git
  IdentityFile $KEY
  IdentitiesOnly yes
CFG
chmod 600 ~/.ssh/config
ssh-keyscan -q github.com >> ~/.ssh/known_hosts 2>/dev/null
until ssh -T github-house 2>&1 | grep -q "successfully authenticated"; do
  echo
  echo "아래 한 줄(공개키)을 복사해서 GitHub에 등록해 주세요:"
  echo "  https://github.com/$REPO/settings/keys/new"
  echo "  Title: oracle-seoul   /   ✅ Allow write access 체크   →  Add key"
  echo
  cat "$KEY.pub"
  echo
  read -rp "등록했으면 Enter: " _ </dev/tty
done
echo "GitHub 연결 OK"

echo "== 3/5 레포 받기"
[ -d "$DIR/.git" ] || git clone -q --depth 30 "git@github-house:$REPO.git" "$DIR"
git -C "$DIR" config user.name "iH relay (Oracle Seoul)"
git -C "$DIR" config user.email "ih-relay@users.noreply.github.com"
python3 -m venv "$HOME/house-venv"
"$HOME/house-venv/bin/pip" install -q requests beautifulsoup4

echo "== 4/5 시험 실행"
bash "$DIR/deploy/oracle/run.sh"

echo "== 5/5 3시간마다 자동 실행 등록"
LINE="23 */3 * * * bash $DIR/deploy/oracle/run.sh >> $HOME/ih-relay.log 2>&1"
( crontab -l 2>/dev/null | grep -v "deploy/oracle/run.sh"; echo "$LINE" ) | crontab -
echo "완료! 기록은 ~/ih-relay.log 에 남아요."
