#!/bin/sh
# Chạy trong bước build Docker (cần Internet lúc build). Kết quả nằm ở /static, đóng vào image để chạy offline.
set -eu
OUT=/static
mkdir -p $OUT/leaflet $OUT/fonts/inter $OUT/fonts/jetbrains-mono
N=node_modules

# Tailwind: chỉ sinh các lớp CSS thật sự có trong dashboard.html
npx tailwindcss -c tailwind.config.js -i tailwind.in.css -o $OUT/tailwind.css --minify

# Leaflet (kèm thư mục images mà leaflet.css tham chiếu)
cp -r $N/leaflet/dist/. $OUT/leaflet/
# protomaps-leaflet, Lucide
cp $N/protomaps-leaflet/dist/protomaps-leaflet.js $OUT/protomaps-leaflet.js
cp $N/lucide/dist/umd/lucide.min.js $OUT/lucide.min.js

# Font: gộp CSS các độ đậm đang dùng, trỏ đường dẫn về /static/fonts
cp -r $N/@fontsource/inter/files $OUT/fonts/inter/
cp -r $N/@fontsource/jetbrains-mono/files $OUT/fonts/jetbrains-mono/
: > $OUT/fonts.css
for w in 400 500 600 700 800; do sed 's#\./files/#/static/fonts/inter/files/#g' $N/@fontsource/inter/$w.css >> $OUT/fonts.css; done
for w in 400 500 600 700; do sed 's#\./files/#/static/fonts/jetbrains-mono/files/#g' $N/@fontsource/jetbrains-mono/$w.css >> $OUT/fonts.css; done

# Giấy phép các thành phần đóng gói
mkdir -p $OUT/licenses
for p in tailwindcss leaflet protomaps-leaflet lucide @fontsource/inter @fontsource/jetbrains-mono; do
  f=$(ls $N/$p/LICENSE* 2>/dev/null | head -1 || true)
  [ -n "$f" ] && cp "$f" "$OUT/licenses/$(echo $p | tr '/@' '__').txt"
done
echo "Đã đóng gói giao diện offline:"; ls -la $OUT
