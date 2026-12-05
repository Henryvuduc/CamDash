#!/usr/bin/env python3
"""Kiểm thử nhanh sau khi build / cập nhật CamDash (chỉ dùng thư viện chuẩn + các gói đã có trong image).

Chạy bên trong container đang hoạt động:
    docker exec camdash-tm python tools/smoke_test.py
    docker exec camdash-tm python tools/smoke_test.py --user admin --password 'MatKhau'

Có tài khoản thì kiểm tra thêm các API cần đăng nhập. Không ghi, không sửa dữ liệu.
Kết thúc bằng mã 0 nếu mọi ca bắt buộc đạt, mã 1 nếu có ca trượt.
"""
import argparse
import http.cookiejar
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(code, name, fn, required=True):
    t0 = time.time()
    try:
        info = fn() or ""
        ok = True
    except Exception as e:  # ghi lại lỗi, chạy tiếp các ca khác
        info, ok = f"{type(e).__name__}: {e}", False
    RESULTS.append((code, name, ok, required, round(time.time() - t0, 2), str(info)[:160]))


def ver(s):
    out = []
    for p in s.split("."):
        n = "".join(ch for ch in p if ch.isdigit())
        out.append(int(n) if n else 0)
    return tuple(out)


# ---------- K1/K3: thư viện trong image ----------
def libs_web():
    import fastapi, starlette, uvicorn, pydantic
    assert ver(starlette.__version__) >= (1, 3, 1), f"starlette {starlette.__version__} < 1.3.1 (còn lỗ hổng)"
    return f"fastapi {fastapi.__version__}, starlette {starlette.__version__}, uvicorn {uvicorn.__version__}, pydantic {pydantic.__version__}"


def libs_image():
    import PIL, numpy, cv2
    assert ver(PIL.__version__) >= (13, 0, 0), f"Pillow {PIL.__version__} < 13.0.0 (còn lỗ hổng)"
    return f"Pillow {PIL.__version__}, numpy {numpy.__version__}, opencv {cv2.__version__}"


def pillow_roundtrip():
    from PIL import Image
    im = Image.new("RGB", (1920, 1080), (40, 90, 160))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    with Image.open(io.BytesIO(buf.getvalue())) as j:
        t = j.convert("RGB").resize((320, 180), Image.Resampling.LANCZOS)
        t2 = j.resize((160, 90), Image.Resampling.BILINEAR)
    assert t.size == (320, 180) and t2.size == (160, 90)
    return f"JPEG {len(buf.getvalue()) // 1024} KB, thu nhỏ OK"


def opencv_numpy():
    import cv2, numpy as np
    img = np.full((240, 640, 3), 255, np.uint8)
    cv2.putText(img, "37A-123.45", (30, 150), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 8)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n = cv2.connectedComponents(th)[0]
    ok, jpg = cv2.imencode(".jpg", img)
    assert ok and n > 5
    return f"{n - 1} vùng ký tự, mã hóa JPEG OK"


def plate_pipeline():
    import cv2, numpy as np
    import plateocr
    img = np.full((480, 800, 3), 90, np.uint8)
    cv2.rectangle(img, (250, 300), (550, 380), (245, 245, 245), -1)
    cv2.putText(img, "37A12345", (262, 362), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (10, 10, 10), 4)
    ok, jpg = cv2.imencode(".jpg", img)
    r = plateocr.read_jpeg(jpg.tobytes())
    return f"read_jpeg chạy xong: {str(r)[:80]}"


def rapidocr_engine():
    try:
        import rapidocr_onnxruntime  # noqa: F401
        import onnxruntime
    except ImportError as e:
        raise RuntimeError(f"thiếu RapidOCR ({e}); CamDash vẫn chạy nhưng đọc biển kém hơn")
    return f"onnxruntime {onnxruntime.__version__}"


def crypto_aes():
    import cryptography
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key, iv = os.urandom(32), os.urandom(16)
    p = padding.PKCS7(128).padder()
    data = p.update(b"camdash-mobile-relay") + p.finalize()
    e = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ct = e.update(data) + e.finalize()
    d = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    u = padding.PKCS7(128).unpadder()
    assert u.update(d.update(ct) + d.finalize()) + u.finalize() == b"camdash-mobile-relay"
    return f"cryptography {cryptography.__version__}, AES-CBC OK"


def psutil_metrics():
    import psutil
    c = psutil.cpu_percent(0.2)
    m = psutil.virtual_memory().percent
    d = psutil.disk_usage("/").percent
    return f"psutil {psutil.__version__}: CPU {c}%, RAM {m}%, đĩa {d}%"


def tesseract_bin():
    import shutil, subprocess
    exe = shutil.which("tesseract")
    assert exe, "không thấy tesseract"
    v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
    return (v.stdout or v.stderr).splitlines()[0]


# ---------- K0/K2/K5: máy chủ đang chạy ----------
class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def req(self, path, data=None, headers=None, method=None, timeout=10):
        h = {"Accept": "application/json", **(headers or {})}
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        try:
            with self.op.open(r, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()


def main():
    ap = argparse.ArgumentParser(description="Kiểm thử nhanh CamDash")
    ap.add_argument("--url", default=os.getenv("SMOKE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--user", default=os.getenv("SMOKE_USER", ""))
    ap.add_argument("--password", default=os.getenv("SMOKE_PASSWORD", ""))
    ap.add_argument("--expect-version", default="")  # để trống: chỉ báo phiên bản, không bắt khớp
    a = ap.parse_args()
    c = Client(a.url)

    check("K3.0", "Thư viện web (FastAPI/Starlette)", libs_web)
    check("K3.0", "Thư viện ảnh (Pillow/numpy/OpenCV)", libs_image)
    check("K3.2", "Pillow: giải mã JPEG, thu nhỏ", pillow_roundtrip)
    check("K3.2", "OpenCV + numpy: xử lý ảnh", opencv_numpy)
    check("K3.1", "Chuỗi đọc biển số (plateocr)", plate_pipeline)
    check("K3.1", "RapidOCR / ONNX Runtime", rapidocr_engine, required=False)
    check("K1.1", "Tesseract trong image", tesseract_bin, required=False)
    check("K2.x", "cryptography (relay video Mobile Server)", crypto_aes)
    check("K1.x", "psutil (chỉ số máy chủ)", psutil_metrics)

    def healthz():
        s, h, b = c.req("/healthz")
        assert s == 200, f"HTTP {s}"
        v = json.loads(b).get("version")
        assert v, "không đọc được phiên bản"
        if a.expect_version:
            assert v == a.expect_version, f"phiên bản {v}, mong đợi {a.expect_version}"
        return f"version {v}"
    check("K0.3", "/healthz và phiên bản", healthz)

    def index_page():
        s, h, b = c.req("/", headers={"Accept-Encoding": "gzip", "Accept": "text/html"})
        assert s == 200 and h.get("Content-Encoding") == "gzip", f"HTTP {s}, nén {h.get('Content-Encoding')}"
        return f"{len(b) // 1024} KB đã nén"
    check("K4.2", "Trang chính (gzip)", index_page)

    def public_api():
        s, h, b = c.req("/api/public")
        assert s == 200 and "brand" in json.loads(b), f"HTTP {s}"
        return "OK"
    check("K2.1", "API công khai /api/public", public_api)

    def unauth():
        s, _, _ = c.req("/api/version")
        assert s in (401, 403), f"API cần đăng nhập trả HTTP {s}"
        return f"bị chặn đúng (HTTP {s})"
    check("K2.1", "Chặn API khi chưa đăng nhập", unauth)

    def static_range():
        s, h, b = c.req("/static/leaflet/leaflet.js", headers={"Range": "bytes=0-99", "Accept": "*/*"})
        assert s == 206 and len(b) == 100, f"HTTP {s}, {len(b)} byte"
        return "HTTP 206, 100 byte"
    check("K2.3", "Thư viện giao diện /static + Range hợp lệ", static_range)

    def range_attack():
        evil = "bytes=" + ",".join(f"{i}-{i}" for i in range(0, 2400, 2))
        t0 = time.time()
        s, _, _ = c.req("/static/leaflet/leaflet.js", headers={"Range": evil, "Accept": "*/*"}, timeout=30)
        dt = time.time() - t0
        assert dt < 3, f"mất {dt:.1f} giây (còn lỗi CVE-2025-62727)"
        s2, _, _ = c.req("/healthz")
        assert s2 == 200, "máy chủ không còn phản hồi"
        return f"HTTP {s} sau {dt:.2f} giây, máy chủ vẫn phản hồi"
    check("K2.3", "Header Range độc hại (CVE-2025-62727)", range_attack)

    def bad_host():
        s, _, _ = c.req("/healthz", headers={"Host": "evil.example/../x"})
        return f"HTTP {s} (không treo, không lỗi 500)" if s != 500 else (_ for _ in ()).throw(AssertionError("HTTP 500"))
    check("K2.3", "Header Host bất thường (CVE-2026-48710)", bad_host)

    if a.user and a.password:
        def login():
            s, h, b = c.req("/api/login", {"username": a.user, "password": a.password})
            assert s == 200, f"HTTP {s}: {b[:120]!r}"
            return "đăng nhập OK"
        check("K2.1", "Đăng nhập", login)

        def me():
            s, _, b = c.req("/api/me")
            assert s == 200, f"HTTP {s}"
            d = json.loads(b)
            return f"{d.get('username')} ({d.get('role')})" + (" – CẢNH BÁO: vẫn dùng mật khẩu mặc định" if d.get("weak") else "")
        check("K2.1", "Thông tin tài khoản /api/me", me)

        for code, name, path in (("K5.1", "Kết nối VMS /api/version", "/api/version"),
                                 ("K5.1", "Danh sách camera /api/cams", "/api/cams"),
                                 ("K5.2", "Sự kiện /api/events", "/api/events?limit=5")):
            def api(path=path):
                s, h, b = c.req(path, headers={"Accept-Encoding": "gzip"}, timeout=20)
                assert s == 200, f"HTTP {s}"
                return f"{len(b)} byte" + (", gzip" if h.get("Content-Encoding") == "gzip" else "")
            check(code, name, api)

        check("K2.1", "Đăng xuất", lambda: (c.req("/api/logout", {})[0] == 200 or (_ for _ in ()).throw(AssertionError("lỗi"))) and "OK")
    else:
        RESULTS.append(("K2.1", "Các API cần đăng nhập", True, False, 0, "bỏ qua (chưa truyền --user/--password)"))

    w = max(len(r[1]) for r in RESULTS)
    fail = 0
    print(f"\nKiểm thử nhanh CamDash – {a.url}\n")
    for code, name, ok, req, dt, info in RESULTS:
        mark = "ĐẠT " if ok else ("TRƯỢT" if req else "CẢNH BÁO")
        fail += (not ok) and req
        print(f"[{mark:^8}] {code:5} {name:<{w}}  {info}")
    print(f"\nKết quả: {sum(r[2] for r in RESULTS)}/{len(RESULTS)} ca đạt, {fail} ca bắt buộc trượt.")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
