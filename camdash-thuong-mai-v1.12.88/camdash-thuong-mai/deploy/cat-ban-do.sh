#!/usr/bin/env bash
# cat-ban-do.sh - Cắt bản đồ OpenStreetMap (vector .pmtiles) cho MỘT TỈNH để dùng offline trong CamDash.
#
# Cách dùng (máy có Internet, khoảng 1 đến 2 phút, file kết quả khoảng 20 đến 80 MB):
#   ./cat-ban-do.sh "Nghệ An"                 # cắt, lưu vào ./ban-do/nghe-an.pmtiles
#   ./cat-ban-do.sh "Hà Tĩnh" 15              # chọn mức zoom tối đa (mặc định 15)
#   ./cat-ban-do.sh --bbox 103.6,18.4,106.5,20.2 "Nghệ An"   # tự nhập khung (minLon,minLat,maxLon,maxLat), bỏ qua tra cứu
#
# Tự tải thẳng lên Dashboard (không bắt buộc), đặt các biến môi trường:
#   DASH_URL=http://127.0.0.1:8080 DASH_USER=admin DASH_PASS='mật khẩu' ./cat-ban-do.sh "Nghệ An"
#   (mật khẩu chỉ nằm trong biến môi trường của lệnh này, không ghi ra file)
#
# Yêu cầu: bash, curl, python3. Công cụ `pmtiles` sẽ được tải về nếu máy chưa có (cần quyền truy cập GitHub).
# Khung bao = ranh giới tỉnh (tra từ OpenStreetMap Nominatim) mở rộng thêm 10% để camera sát tỉnh bên vẫn có nền.
set -euo pipefail

OUT_DIR="${OUT_DIR:-./ban-do}"
UA="CamDash-cat-ban-do/1.0 (offline map cutter)"
BBOX=""
if [[ "${1:-}" == "--bbox" ]]; then BBOX="${2:?thiếu giá trị --bbox}"; shift 2; fi
NAME="${1:-}"
MAXZ="${2:-15}"
[[ -n "$NAME" ]] || { sed -n '2,13p' "$0"; exit 1; }
for c in curl python3; do command -v "$c" >/dev/null || { echo "Thiếu công cụ: $c" >&2; exit 1; }; done
mkdir -p "$OUT_DIR"

# 1. Mã bản đồ (không dấu, gạch ngang)
CODE="$(python3 - "$NAME" <<'PY'
import sys, re, unicodedata
s = sys.argv[1].replace("đ", "d").replace("Đ", "D")
s = unicodedata.normalize("NFD", s)
s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
print(re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40])
PY
)"
[[ ${#CODE} -ge 2 ]] || { echo "Không tạo được mã bản đồ từ tên: $NAME" >&2; exit 1; }

# 2. Khung bao của tỉnh (+10%)
if [[ -z "$BBOX" ]]; then
  echo "[1/4] Tra ranh giới '$NAME' trên OpenStreetMap..."
  BBOX="$(curl -fsS -A "$UA" -G "https://nominatim.openstreetmap.org/search" \
      --data-urlencode "q=$NAME, Việt Nam" -d "format=json&limit=1&accept-language=vi" | python3 -c '
import sys, json
r = json.load(sys.stdin)
if not r: sys.exit("Không tìm thấy địa danh. Thử tên đầy đủ hơn hoặc dùng --bbox.")
s, n, w, e = map(float, r[0]["boundingbox"])  # Nominatim: south, north, west, east
dy, dx = (n - s) * 0.10, (e - w) * 0.10
print(f"{w - dx:.4f},{s - dy:.4f},{e + dx:.4f},{n + dy:.4f}")
')"
else
  echo "[1/4] Dùng khung nhập tay."
fi
echo "      Khung bao: $BBOX"

# 3. Công cụ pmtiles
PM="$(command -v pmtiles || true)"
if [[ -z "$PM" ]]; then
  PM="$OUT_DIR/pmtiles"
  if [[ ! -x "$PM" ]]; then
    echo "[2/4] Tải công cụ pmtiles từ GitHub..."
    case "$(uname -s)-$(uname -m)" in
      Linux-x86_64) PAT="Linux_x86_64.tar.gz";; Linux-aarch64|Linux-arm64) PAT="Linux_arm64.tar.gz";;
      Darwin-arm64) PAT="Darwin_arm64.tar.gz";; Darwin-x86_64) PAT="Darwin_x86_64.tar.gz";;
      *) echo "Hệ điều hành chưa hỗ trợ tự tải. Tải pmtiles tại https://github.com/protomaps/go-pmtiles/releases rồi đặt vào PATH." >&2; exit 1;;
    esac
    URL="$(curl -fsS -A "$UA" https://api.github.com/repos/protomaps/go-pmtiles/releases/latest | python3 -c '
import sys, json
pat = sys.argv[1]
for a in json.load(sys.stdin)["assets"]:
    if a["name"].endswith(pat): print(a["browser_download_url"]); break
' "$PAT")"
    [[ -n "$URL" ]] || { echo "Không tìm thấy bản pmtiles phù hợp trên GitHub." >&2; exit 1; }
    curl -fsSL "$URL" | tar -xz -C "$OUT_DIR" pmtiles
    chmod +x "$PM"
  fi
else
  echo "[2/4] Dùng pmtiles có sẵn: $PM"
fi

# 4. Tìm bản dựng Protomaps mới nhất (mỗi ngày một bản), thử lùi dần tối đa 10 ngày
echo "[3/4] Tìm bản dựng Protomaps mới nhất..."
SRC=""; VER=""
for i in $(seq 0 10); do
  D="$(python3 -c 'import sys,datetime;print((datetime.date.today()-datetime.timedelta(days=int(sys.argv[1]))).strftime("%Y%m%d"))' "$i")"
  if curl -fsI -A "$UA" "https://build.protomaps.com/$D.pmtiles" >/dev/null 2>&1; then SRC="https://build.protomaps.com/$D.pmtiles"; VER="$D"; break; fi
done
[[ -n "$SRC" ]] || { echo "Không truy cập được build.protomaps.com. Kiểm tra Internet hoặc proxy." >&2; exit 1; }
echo "      Dùng $SRC"

echo "[4/4] Cắt bản đồ (zoom tối đa $MAXZ), vui lòng chờ 1 đến 2 phút..."
OUT="$OUT_DIR/$CODE.pmtiles"
"$PM" extract "$SRC" "$OUT.tmp" --bbox="$BBOX" --maxzoom="$MAXZ"
mv -f "$OUT.tmp" "$OUT"
echo "Xong: $OUT ($(du -h "$OUT" | cut -f1))  | mã: $CODE | phiên bản: $VER"

# 5. Tải thẳng lên Dashboard nếu có thông tin đăng nhập
if [[ -n "${DASH_URL:-}" && -n "${DASH_USER:-}" && -n "${DASH_PASS:-}" ]]; then
  echo "Tải lên Dashboard $DASH_URL ..."
  JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT
  BODY="$(python3 -c 'import json,sys;print(json.dumps({"username":sys.argv[1],"password":sys.argv[2]}))' "$DASH_USER" "$DASH_PASS")"
  curl -fsS -c "$JAR" -H "Content-Type: application/json" -d "$BODY" "$DASH_URL/api/login" >/dev/null || { echo "Đăng nhập Dashboard thất bại." >&2; exit 1; }
  ENAME="$(python3 -c 'import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1]))' "$NAME")"
  curl -fS -b "$JAR" -X PUT --data-binary @"$OUT" "$DASH_URL/api/maps/$CODE?name=$ENAME&version=$VER" >/dev/null \
    && echo "Đã tải lên. Vào Cài đặt > Bản đồ, chọn bản đồ rồi bấm 'Lưu bản đồ hiển thị'."
else
  echo "Bước tiếp theo: vào Cài đặt > Bản đồ > Tải file bản đồ lên, chọn $OUT (mã: $CODE, phiên bản: $VER)."
fi
