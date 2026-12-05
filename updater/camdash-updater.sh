#!/usr/bin/env bash
# Tiến trình cập nhật CamDash — CHẠY TRÊN MÁY CHỦ (ngoài container).
# Gọi mỗi phút bằng cron hoặc systemd timer. Khi dashboard bấm "Cập nhật ngay",
# CamDash ghi state/request.json; script này đọc, tự git pull + build + up -d + kiểm thử,
# lỗi thì quay lại bản cũ. Container KHÔNG tự dựng lại chính nó.
#
# Cài (ví dụ): thêm vào crontab -e
#   * * * * * CAMDASH_DIR=/opt/camdash /opt/camdash/updater/camdash-updater.sh >> /opt/camdash/state/cron.log 2>&1
set -u

PROJECT_DIR="${CAMDASH_DIR:-/opt/camdash}"     # thư mục chứa repo + docker-compose.yml
BRANCH="${CAMDASH_BRANCH:-main}"               # nhánh git khi không có tag
SERVICE="${CAMDASH_SERVICE:-camdash-tm}"       # tên service trong docker compose
IMAGE="${CAMDASH_IMAGE:-camdash-tm:latest}"
STATE_DIR="$PROJECT_DIR/state"
REQ="$STATE_DIR/request.json"
STA="$STATE_DIR/status.json"
LOG="$STATE_DIR/updater.log"

cd "$PROJECT_DIR" 2>/dev/null || exit 1
[ -f "$REQ" ] || exit 0                         # không có yêu cầu -> thoát im lặng
mkdir -p "$STATE_DIR"

# chỉ cho một tiến trình chạy
exec 9>"$STATE_DIR/.lock"; flock -n 9 || exit 0

TARGET="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$REQ")"
rm -f "$REQ"
OLD_REF="$(git rev-parse HEAD 2>/dev/null)"

status(){ printf '{"state":"%s","msg":"%s","ts":%s,"version":"%s"}\n' "$1" "$2" "$(date +%s)" "$TARGET" > "$STA"; }
rollback(){
  status rolledback "$1"
  echo "[rollback] $1" >> "$LOG"
  [ -n "$OLD_REF" ] && git checkout -f "$OLD_REF" >> "$LOG" 2>&1
  docker tag "${IMAGE%:*}:backup" "$IMAGE" >> "$LOG" 2>&1
  docker compose up -d >> "$LOG" 2>&1
  exit 1
}

echo "==== $(date) cập nhật lên '${TARGET:-nhánh $BRANCH}' ====" >> "$LOG"
docker tag "$IMAGE" "${IMAGE%:*}:backup" >> "$LOG" 2>&1   # giữ image cũ để quay lại

status pulling "Tải mã nguồn mới"
git fetch --all --tags --prune >> "$LOG" 2>&1 || { status failed "git fetch lỗi"; exit 1; }
if [ -n "$TARGET" ] && git rev-parse "v$TARGET" >/dev/null 2>&1; then
  git checkout -f "v$TARGET" >> "$LOG" 2>&1 || { status failed "git checkout v$TARGET lỗi"; exit 1; }
else
  git checkout -f "$BRANCH" >> "$LOG" 2>&1 && git pull --ff-only origin "$BRANCH" >> "$LOG" 2>&1 \
    || { status failed "git pull lỗi"; exit 1; }
fi

status building "Dựng image mới"
docker compose build >> "$LOG" 2>&1 || rollback "build lỗi"

status starting "Khởi động bản mới"
docker compose up -d >> "$LOG" 2>&1 || rollback "up -d lỗi"

sleep 25
status testing "Kiểm thử"
if docker exec "$SERVICE" python tools/smoke_test.py ${TARGET:+--expect-version "$TARGET"} >> "$LOG" 2>&1; then
  status done "Cập nhật thành công"
  echo "[done] $(date)" >> "$LOG"
else
  rollback "kiểm thử không đạt"
fi
