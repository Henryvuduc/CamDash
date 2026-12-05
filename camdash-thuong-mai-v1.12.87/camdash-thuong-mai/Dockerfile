# ---- Bước 1: tải và đóng gói thư viện giao diện (chỉ cần Internet lúc build) ----
# Bản 1.12.87: cố định nhánh Debian (trixie) để biết rõ nguồn bản vá hệ điều hành
FROM node:22-trixie-slim AS assets
WORKDIR /b
RUN npm init -y >/dev/null \
 && npm install --no-audit --no-fund --ignore-scripts --save-exact \
      tailwindcss@3.4.17 \
      leaflet@1.9.4 \
      protomaps-leaflet@5.0.0 \
      lucide@0.460.0 \
      @fontsource/inter@5 \
      @fontsource/jetbrains-mono@5
COPY assets/tailwind.config.js assets/tailwind.in.css assets/build-assets.sh ./
COPY dashboard.html ./
RUN sh build-assets.sh

# ---- Bước 2: ứng dụng ----
FROM python:3.12-slim-trixie

ENV IN_DOCKER=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DASH_DB=/data/dashboard.db

WORKDIR /app
# Tesseract OCR (Apache 2.0) và thư viện hệ thống cho OpenCV/RapidOCR: đọc lại biển thật của xe tập lái
# apt-get upgrade: nhận các bản vá bảo mật Debian mới nhất tại thời điểm build
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install -r requirements.txt \
 && pip check

COPY server.py milestone.py nvr.py mobile.py plateocr.py plateglyphs.npz dashboard.html ./
COPY tools/smoke_test.py ./tools/
COPY --from=assets /static ./static

# Chạy bằng user thường, dữ liệu (tài khoản, cấu hình) nằm ở /data
RUN useradd -r -u 10001 app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3)"

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
