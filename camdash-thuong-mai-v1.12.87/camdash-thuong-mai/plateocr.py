"""Đọc lại biển số thật của xe tập lái.

Camera AI đọc nhầm biển phụ "TẬP LÁI" (nền xanh dương, chữ trắng) thay cho biển số thật.
Các bước:
  1. Tìm biển nền xanh chữ trắng (biển TẬP LÁI) trong ảnh và loại nó ra.
  2. Tìm biển số thật (nền trắng hoặc vàng, chữ tối) gần biển xanh đó.
  3. Cắt biển thật, làm rõ ảnh, đọc bằng OCR (Tesseract) và sửa lỗi theo khuôn biển số Việt Nam.
Thư viện: OpenCV (Apache 2.0), NumPy (BSD), Tesseract OCR (Apache 2.0). Thiếu thư viện nào thì tính năng tự tắt.
"""
import re
import shutil
import subprocess
import tempfile
import os

try:
    import cv2
    import numpy as np
except Exception:  # chưa cài OpenCV: tắt tính năng
    cv2 = None
    np = None

TESS = shutil.which("tesseract")
OK = cv2 is not None and TESS is not None
RAPID = None  # RapidOCR (mô hình PP-OCR, ONNX, chạy offline): nhận dạng chữ đã huấn luyện, đọc tốt hơn hẳn so khớp mẫu / Tesseract
RAPID_ERR = ""
if cv2 is not None and os.environ.get("OCR_ENGINE", "rapid") != "tmpl":
    try:
        from rapidocr_onnxruntime import RapidOCR
        RAPID = RapidOCR()
    except Exception as e:  # chưa cài: dùng so khớp mẫu + Tesseract
        RAPID_ERR = repr(e)[:200]
PLATE_RE = re.compile(r"\d{2}[A-Z][A-Z0-9]?\d{4,5}")
WL = "0123456789ABCDEFGHKLMNPRSTUVXYZ"
TO_DIG = {"O": "0", "D": "0", "Q": "0", "U": "0", "I": "1", "L": "1", "T": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "A": "4", "E": "8"}
TO_LET = {"0": "D", "8": "B", "4": "A", "6": "G", "1": "T", "5": "S", "2": "Z", "7": "T", "3": "B"}


def status():
    return {"ok": OK, "opencv": cv2 is not None, "tesseract": TESS or "", "rapidocr": RAPID is not None, "rapidErr": RAPID_ERR}


def rapid_read(img):
    """Đọc ảnh biển (BGR) bằng RapidOCR: tự tìm các dòng chữ (biển vuông 2 dòng), ghép từ trên xuống.
    Trả về (chuỗi chữ-số, độ tin cậy 0..1)."""
    if RAPID is None or img is None or img.size == 0:
        return "", 0.0
    h, w = img.shape[:2]
    if h < 96:  # phóng to ảnh nhỏ cho mô hình đọc rõ
        k = 96.0 / h
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    img = cv2.copyMakeBorder(img, 12, 12, 12, 12, cv2.BORDER_REPLICATE)
    try:
        res, _ = RAPID(img)
    except Exception:
        return "", 0.0
    if not res:
        return "", 0.0
    items = []
    for it in res:
        try:
            box, txt, sc = it[0], str(it[1]), float(it[2])
        except Exception:
            continue
        t = re.sub(r"[^0-9A-Z]", "", unicodedata_ascii(txt).upper())
        if not t or "TAPLAI" in t or t in ("TAP", "LAI"):
            continue  # chữ trên biển TẬP LÁI lọt vào ảnh
        ys = [p[1] for p in box]; xs = [p[0] for p in box]
        items.append((sum(ys) / len(ys), min(xs), t, sc, max(ys) - min(ys)))
    if not items:
        return "", 0.0
    hmax = max(i[4] for i in items)
    items = [i for i in items if i[4] >= hmax * 0.45]  # bỏ chữ nhỏ (logo, chữ phụ)
    lines = []
    for it in sorted(items):
        if lines and abs(lines[-1][0][0] - it[0]) < hmax * 0.5:
            lines[-1].append(it)
        else:
            lines.append([it])
    txt = "".join(t for ln in lines for (_, _, t, _, _) in sorted(ln, key=lambda i: i[1]))
    return txt, float(np.mean([i[3] for i in items]))


def unicodedata_ascii(s):
    import unicodedata
    s = s.replace("Đ", "D").replace("đ", "d")
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode()


# ---------------------------------------------------------------- 1. biển TẬP LÁI (nền xanh, chữ trắng)
def find_signs(img):
    """Biển nền xanh dương có chữ trắng (TẬP LÁI): chữ nhật nằm ngang, bên trong có 4–14 nét chữ trắng xếp thành một hàng.
    Dùng được cho cả ảnh cận biển (nhỏ) lẫn ảnh toàn cảnh (lớn). Trả về [(x, y, w, h)], biển giống nhất đứng đầu."""
    H, W = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    blue = cv2.inRange(hsv, (92, 90, 60), (128, 255, 255))
    k = max(3, min(W, H) // 120)
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    white = cv2.inRange(hsv, (0, 0, 140), (180, 90, 255))
    out = []
    n, lab, st, _ = cv2.connectedComponentsWithStats(blue)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a < max(250, W * H * 0.00015) or w < 24 or h < 8 or w > W * 0.6:
            continue
        ar = w / h
        if not 1.4 <= ar <= 6.5 or a < 0.45 * w * h:
            continue
        inner = white[y:y + h, x:x + w]
        txt = cv2.countNonZero(inner) / float(w * h)
        if not 0.04 <= txt <= 0.6:
            continue
        # đếm nét chữ trắng cỡ chữ (cao 25–90% biển), nằm cùng một hàng
        m, _, s2, _ = cv2.connectedComponentsWithStats(inner)
        let = [s2[j] for j in range(1, m) if h * 0.22 <= s2[j][3] <= h * 0.92 and s2[j][2] < w * 0.3 and s2[j][4] >= 6]
        if not 3 <= len(let) <= 16:
            continue
        cy = [l[1] + l[3] / 2 for l in let]
        if np.std(cy) > h * 0.18:
            continue  # chữ không thẳng hàng: không phải biển
        sc = min(len(let), 7) - abs(ar - 3.2) * 0.6 - abs(txt - 0.25) * 4
        out.append((sc, (int(x), int(y), int(w), int(h))))
    out.sort(key=lambda t: -t[0])
    return [b for _, b in out]


# ---------------------------------------------------------------- 2. biển số thật (nền trắng/vàng, chữ tối)
def _plate_cands(img, signs):
    H, W = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    unit = signs[0][3] if signs else max(12, H // 8)  # cỡ biển ước lượng theo chiều cao biển TẬP LÁI
    loc = cv2.blur(gray, (max(15, W // 12) | 1, max(15, H // 6) | 1))
    bright = ((gray.astype(np.int16) - loc) > 8).astype(np.uint8) * 255
    tint = cv2.inRange(hsv, (0, 0, 0), (180, 75, 255)) | cv2.inRange(hsv, (12, 70, 0), (38, 255, 255))  # trắng/xám hoặc vàng
    masks = [cv2.bitwise_and(tint, cv2.bitwise_and(bright, cv2.inRange(gray, 110, 255)))]
    for t in (150, 180, 205):
        masks.append(cv2.bitwise_and(tint, cv2.inRange(gray, t, 255)))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(3, unit // 6)))  # bỏ nẹp crôm/viền mảnh nằm ngang
    ck = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, unit // 8), max(3, unit // 8)))  # nối nền bị chữ cắt rời
    out = []
    for m in masks:
        for (x, y, w, h) in signs:  # bỏ hẳn vùng biển TẬP LÁI
            m[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2] = 0
        m = cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, ck), cv2.MORPH_OPEN, vk)
        n, lab, st, _ = cv2.connectedComponentsWithStats(m)
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if w < 20 or h < 10 or a < W * H * 0.0015:
                continue
            ar = w / h
            if not 0.9 <= ar <= 6.0 or a < 0.45 * w * h:
                continue
            g = gray[y:y + h, x:x + w]
            thr = max(0, int(np.median(g)) - 45)
            dark = float((g < thr).mean())  # tỉ lệ nét chữ tối
            if not 0.04 <= dark <= 0.55:
                continue
            b = (int(x), int(y), int(w), int(h))
            if any(_iou(b, o["box"]) > 0.6 for o in out):
                continue
            out.append({"box": b, "ar": ar, "dark": dark})
    return out


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    return i / float(a[2] * a[3] + b[2] * b[3] - i or 1)


def _unline(b, mh):
    """Xóa các nét thẳng dài (viền biển, nẹp xe) để ký tự chạm viền tách ra được."""
    L = max(5, int(mh * 1.6))
    hl = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1)))
    vl = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(L * 1.3))))
    return cv2.subtract(b, cv2.bitwise_or(hl, vl))


def _chars(gray, box):
    """Các nét ký tự tối bên trong hộp: [(x, y, w, h)] theo tọa độ ảnh."""
    x, y, w, h = box
    g = gray[y:y + h, x:x + w]
    _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, lab, st, _ = cv2.connectedComponentsWithStats(b)
    out = []
    for i in range(1, n):
        cx, cy, cw, ch, a = st[i]
        if ch < h * 0.22 or ch > h * 0.92 or cw > w * 0.3 or cw < 1 or not 0.9 <= ch / float(cw) <= 6 or a < 8:
            continue
        if cx == 0 or cy == 0 or cx + cw >= w or cy + ch >= h:
            continue  # chạm mép: viền biển hoặc nền xe
        out.append((x + int(cx), y + int(cy), int(cw), int(ch)))
    if not out:
        return out
    # giữ các nét cùng cỡ chữ (bỏ logo, ốc vít)
    med = float(np.median([c[3] for c in out]))
    return [c for c in out if 0.65 * med <= c[3] <= 1.4 * med]


def _split(b, x, y, mh):
    """Tách một mảng nét rộng thành các ký tự theo cột ít nét nhất."""
    h, w = b.shape
    k = max(2, int(round(w / (0.7 * mh))))
    prof = (b > 0).sum(axis=0).astype(np.float32)
    cuts, last = [0], 0
    for j in range(1, k):
        e = int(w * j / k)
        a, z = max(last + 2, e - int(w / k * 0.35)), min(w - 2, e + int(w / k * 0.35))
        cut = a + int(np.argmin(prof[a:z])) if z > a else e
        cuts.append(cut)
        last = cut
    cuts.append(w)
    out = []
    for a, z in zip(cuts, cuts[1:]):
        col = b[:, a:z]
        ys = np.nonzero(col.any(axis=1))[0]
        if z - a >= 2 and len(ys):
            out.append((x + a, y + int(ys[0]), z - a, int(ys[-1] - ys[0] + 1)))
    return out


def _ovl(a, b):
    """Phần chồng lấn so với hộp nhỏ hơn."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return max(0, x1 - x0) * max(0, y1 - y0) / float(min(a[2] * a[3], b[2] * b[3]) or 1)


def _contrast(gray, c):
    """Ký tự thật: nét tối trên nền sáng của biển (chênh lệch rõ), không phải mép xe / bóng tối."""
    x, y, w, h = c
    p = max(1, h // 5)
    g = gray[max(0, y - p):y + h + p, max(0, x - p):x + w + p].astype(np.float32)
    if g.size < 10:
        return False
    lo, hi = np.percentile(g, 15), np.percentile(g, 85)
    return hi - lo >= 45 and hi >= 110


def _grow(gray, ch, signs):
    """Mở rộng sang các ký tự lân cận (dòng trên/dưới của biển vuông, phần biển bị tách) cùng cỡ chữ."""
    H, W = gray.shape
    mh = float(np.median([a[3] for a in ch]))
    g = gray.copy()
    for (x, y, w, h) in signs:
        g[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2] = 255
    for _ in range(3):
        x0 = min(a[0] for a in ch); y0 = min(a[1] for a in ch)
        x1 = max(a[0] + a[2] for a in ch); y1 = max(a[1] + a[3] for a in ch)
        R = (max(0, int(x0 - 3 * mh)), max(0, int(y0 - 1.8 * mh)))
        R = R + (min(W, int(x1 + 3 * mh)) - R[0], min(H, int(y1 + 1.8 * mh)) - R[1])
        reg = g[R[1]:R[1] + R[3], R[0]:R[0] + R[2]]
        if reg.size == 0:
            break
        loc = _unline(cv2.adaptiveThreshold(reg, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, (int(mh * 1.5) | 1) + 2, 10), mh)
        n, lab, st, _ = cv2.connectedComponentsWithStats(loc)
        new = list(ch)
        found = []
        for i in range(1, n):
            cx, cy, cw, chh, ar = st[i]
            if not 0.7 * mh <= chh <= 1.35 * mh or ar < 8:
                continue
            if 1.15 * mh < cw <= 2.9 * mh:  # 2–3 ký tự dính nhau (vd "7K"): tách theo chỗ ít nét nhất
                found += _split(loc[cy:cy + chh, cx:cx + cw], R[0] + int(cx), R[1] + int(cy), mh)
            elif cw <= 1.15 * mh and 0.9 <= chh / float(max(cw, 1)) <= 6:
                found.append((R[0] + int(cx), R[1] + int(cy), int(cw), int(chh)))
        for c in found:
            if any(_ovl(c, o) > 0.35 for o in new) or not _contrast(gray, c):
                continue
            # chỉ nhận ký tự sát vùng hiện có: cùng hàng (cách ngang < 1,2 chữ) hoặc hàng kề (cách dọc < 0,7 chữ)
            dx = max(x0 - (c[0] + c[2]), c[0] - x1, 0)
            dy = max(y0 - (c[1] + c[3]), c[1] - y1, 0)
            if (dy == 0 and dx < 1.2 * mh) or (dx == 0 and dy < 0.7 * mh):
                new.append(c)
        if len(new) == len(ch):
            break
        ch = new
    return ch


def _in_sign(c, signs):
    """Ký tự nằm trong biển TẬP LÁI (kể cả viền trắng quanh biển)."""
    cx, cy = c[0] + c[2] / 2, c[1] + c[3] / 2
    for (x, y, w, h) in signs:
        mx, my = w * 0.1 + 2, h * 0.2 + 2
        if x - mx <= cx <= x + w + mx and y - my <= cy <= y + h + my:
            return True
    return False


def _plate_rect(gray, ch):
    """Tấm biển: mảng nền sáng (đã lấp nét chữ) phủ tâm các ký tự. Trả về (x, y, w, h) hoặc None."""
    H, W = gray.shape
    mh = float(np.median([c[3] for c in ch]))
    x0 = min(c[0] for c in ch); y0 = min(c[1] for c in ch)
    x1 = max(c[0] + c[2] for c in ch); y1 = max(c[1] + c[3] for c in ch)
    R = (max(0, int(x0 - 1.2 * mh)), max(0, int(y0 - 0.9 * mh)), min(W, int(x1 + 1.2 * mh)), min(H, int(y1 + 0.9 * mh)))
    reg = gray[R[1]:R[3], R[0]:R[2]]
    if reg.size < 50:
        return None
    best = None
    for off in (0, 15, -15):  # vài ngưỡng quanh Otsu: nền biển xám/ngả vàng
        t, _ = cv2.threshold(reg, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        _, br = cv2.threshold(reg, max(40, t + off), 255, cv2.THRESH_BINARY)
        k = max(3, int(mh * 0.7)) | 1
        br = cv2.morphologyEx(br, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        n, lab, st, _ = cv2.connectedComponentsWithStats(br)
        cnt = {}
        for c in ch:
            cx, cy = int(c[0] + c[2] / 2 - R[0]), int(c[1] + c[3] / 2 - R[1])
            if 0 <= cy < lab.shape[0] and 0 <= cx < lab.shape[1] and lab[cy, cx]:
                cnt[lab[cy, cx]] = cnt.get(lab[cy, cx], 0) + 1
        if not cnt:
            continue
        l = max(cnt, key=cnt.get)
        px, py, pw, ph, pa = st[l]
        if pw < 2 * mh or ph < 1.05 * mh or pa < 0.6 * pw * ph or not 1.0 <= pw / float(ph) <= 6.5:
            continue
        if pw > (x1 - x0) * 1.6 + 2 * mh or ph > (y1 - y0) * 1.6 + 2 * mh:
            continue  # tràn ra thân xe sáng màu
        sc = cnt[l] - abs(pa / float(pw * ph) - 0.9)
        if best is None or sc > best[0]:
            best = (sc, (R[0] + int(px), R[1] + int(py), int(pw), int(ph)))
    return best[1] if best else None


def _runs(prof, thr):
    out, a = [], None
    for i, v in enumerate(prof):
        if v > thr and a is None:
            a = i
        elif v <= thr and a is not None:
            out.append((a, i)); a = None
    if a is not None:
        out.append((a, len(prof)))
    return out


def _seg_line(b, ox, oy):
    """Tách ký tự trong một dòng chữ đã nhị phân (1 = nét) bằng chiếu cột, bỏ gạch ngang / dấu chấm, tách chữ dính."""
    h, w = b.shape
    band = b[int(h * 0.25):int(h * 0.75)]  # dải giữa: không dính viền trên/dưới
    prof = band.sum(axis=0)
    runs = _runs(prof, max(1, band.shape[0] * 0.06))
    out = []
    for a, z in runs:
        col = b[:, a:z]
        ys = np.nonzero(col.sum(axis=1) > 0)[0]
        if not len(ys):
            continue
        top, bot = int(ys[0]), int(ys[-1]) + 1
        ch_h = bot - top
        if ch_h < h * 0.5:
            continue  # gạch ngang, dấu chấm
        cw = z - a
        k = int(round(cw / (0.58 * ch_h))) if cw > 0.8 * ch_h else 1
        if k > 1:  # dính nhau: cắt ở cột ít nét nhất quanh vị trí chia đều
            p2 = col.sum(axis=0).astype(np.float32)
            cuts, last = [0], 0
            for j in range(1, k):
                e = int(cw * j / k)
                lo, hi = max(last + 2, e - int(cw / k * 0.3)), min(cw - 2, e + int(cw / k * 0.3))
                cut = lo + int(np.argmin(p2[lo:hi])) if hi > lo else e
                cuts.append(cut); last = cut
            cuts.append(cw)
            for u, v in zip(cuts, cuts[1:]):
                sub = col[:, u:v]
                yy = np.nonzero(sub.sum(axis=1) > 0)[0]
                if v - u >= 2 and len(yy) and yy[-1] - yy[0] + 1 >= h * 0.5:
                    out.append((ox + a + u, oy + int(yy[0]), v - u, int(yy[-1] - yy[0] + 1)))
        elif cw >= max(2, ch_h * 0.12):
            out.append((ox + a, oy + top, cw, ch_h))
    return out


def _segment(gray, ch):
    """Tách lại ký tự chính xác trong phạm vi tấm biển (bỏ mọi thứ bên ngoài, xóa viền, tách chữ dính).
    Biển dài: 1 dòng; biển vuông (rộng/cao < 2,2): 2 dòng, cắt ở hàng ít nét nhất."""
    pr = _plate_rect(gray, ch)
    if not pr:
        return ch, None
    x, y, w, h = pr
    P = gray[y:y + h, x:x + w]
    two = w / float(h) < 2.2
    lines = []
    if two:
        _, bb = cv2.threshold(P, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        prof = bb[:, int(w * 0.1):int(w * 0.9)].sum(axis=1)
        a, z = int(h * 0.35), int(h * 0.65)
        cut = a + int(np.argmin(prof[a:z])) if z > a else h // 2
        lines = [(0, cut), (cut, h)]
    else:
        lines = [(0, h)]
    out = []
    for (a, z) in lines:
        L = P[a:z]
        if L.size < 20:
            continue
        mh = max(6, z - a)
        bl = cv2.adaptiveThreshold(L, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, (int(mh * 0.9) | 1) + 2, 6)
        bl = _unline(bl * 255, mh * 0.6) // 255
        # viền tấm biển: bỏ dải sát mép trái/phải và trên/dưới
        e = max(1, int(mh * 0.06))
        bl[:, :e] = 0; bl[:, -e:] = 0; bl[:e] = 0; bl[-e:] = 0
        out += _seg_line(bl, x, y + a)
    if len(out) < 6:
        return ch, pr
    return out, pr


def find_plate(img, signs=None):
    """(hộp biển số thật (x, y, w, h) đã thu sát theo nét chữ, danh sách hộp ký tự, điểm), hoặc (None, [], -1e9)."""
    if signs is None:
        signs = find_signs(img)
    H, W = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    best, bs, bch = None, -1e9, []
    for c in _plate_cands(img, signs):
        x, y, w, h = c["box"]
        ch = _chars(gray, c["box"])
        if len(ch) < 2:
            continue
        if len(ch) < 4:  # nền biển bị gạch ngang / ký tự chia đôi: nối tiếp ký tự lân cận rồi mới xét
            ch = _grow(gray, ch, signs)
            if len(ch) < 4:
                continue
        sc = min(len(ch), 9) / 9.0 * 2 - max(0, len(ch) - 11) * 0.3
        if signs:
            sx, sy, sw, sh = signs[0]
            cx, cy, scx, scy = x + w / 2, y + h / 2, sx + sw / 2, sy + sh / 2
            d = ((cx - scx) / max(sw, 1)) ** 2 + ((cy - scy) / max(sh, 1) / 2.5) ** 2
            sc -= d ** 0.5 * 0.6  # biển thật nằm sát biển TẬP LÁI (bên cạnh, trên hoặc dưới)
            rel = (w * h) / float(sw * sh)
            if not 0.2 <= rel <= 4:
                sc -= 2
        if sc > bs:
            ch = _grow(gray, ch, signs)
            ch = [c for c in ch if not _in_sign(c, signs)]
            x0 = min(a[0] for a in ch); y0 = min(a[1] for a in ch)
            x1 = max(a[0] + a[2] for a in ch); y1 = max(a[1] + a[3] for a in ch)
            mh = float(np.median([a[3] for a in ch]))
            px, py = int(mh * 0.35), int(mh * 0.25)
            best = (max(0, x0 - px), max(0, y0 - py), min(W, x1 + px) - max(0, x0 - px), min(H, y1 + py) - max(0, y0 - py))
            bs, bch = sc, ch
    return (best, bch, bs) if best else (None, [], -1e9)


def _roi(sign, W, H):
    """Vùng tìm biển thật quanh biển TẬP LÁI: biển thật thường ở ngay bên cạnh, phía trên hoặc phía dưới."""
    x, y, w, h = sign
    x0, x1 = max(0, int(x - 1.6 * w)), min(W, int(x + w + 1.6 * w))
    y0, y1 = max(0, int(y - 3.2 * h)), min(H, int(y + h + 2.6 * h))
    return x0, y0, x1 - x0, y1 - y0


def _skew(ch):
    """Góc nghiêng (độ) của dòng chữ dài nhất."""
    row = max(_rows(ch), key=len)
    if len(row) < 4:
        return 0.0
    pts = np.array([[c[0] + c[2] / 2, c[1] + c[3]] for c in row], np.float32)
    vx, vy = cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01)[:2, 0]
    return float(np.degrees(np.arctan2(vy, vx)))


def locate(img, whole=True):
    """Tìm biển thật: (hộp (x, y, w, h), ký tự, biển TẬP LÁI, ảnh đã xoay thẳng).
    Ảnh toàn cảnh (whole=False): chỉ tìm quanh biển xanh chữ trắng, không có biển xanh thì bỏ qua (tránh cắt nhầm xe khác)."""
    H, W = img.shape[:2]
    signs = find_signs(img)
    best = (None, [], -1e9, None)
    for sg in signs[:4]:
        rx, ry, rw, rh = _roi(sg, W, H)
        sub = img[ry:ry + rh, rx:rx + rw]
        loc = [(a - rx, b - ry, c, d) for (a, b, c, d) in signs if rx <= a + c / 2 <= rx + rw and ry <= b + d / 2 <= ry + rh]
        loc.sort(key=lambda t: 0 if (t[0] + rx, t[1] + ry) == sg[:2] else 1)  # biển đang xét đứng đầu
        box, ch, sc = find_plate(sub, loc)
        if box and sc > best[2]:
            best = ((box[0] + rx, box[1] + ry, box[2], box[3]), [(c[0] + rx, c[1] + ry, c[2], c[3]) for c in ch], sc, sg)
    if not best[0] and whole and (not signs or min(W, H) < 400):  # ảnh cận biển nhỏ: tìm cả ảnh
        box, ch, sc = find_plate(img, signs)
        best = (box, ch, sc, signs[0] if signs else None)
    box, ch, _, sg = best
    if not box:
        return None, [], sg, img
    ang = _skew(ch)
    if 1.5 <= abs(ang) <= 25:  # biển nghiêng: xoay thẳng quanh tâm biển rồi tách ký tự lại
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        M = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)
        rot = cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        px, py = int(box[2] * 0.4), int(box[3] * 0.8)
        rx, ry = max(0, box[0] - px), max(0, box[1] - py)
        sub = rot[ry:min(H, box[1] + box[3] + py), rx:min(W, box[0] + box[2] + px)]
        b2, ch2, _ = find_plate(sub, [])
        if b2 and len(ch2) >= len(ch) - 1:
            return (b2[0] + rx, b2[1] + ry, b2[2], b2[3]), [(c[0] + rx, c[1] + ry, c[2], c[3]) for c in ch2], sg, rot
    return box, ch, sg, img


# ---------------------------------------------------------------- 3. OCR
def _tess(img, psm, wl=WL):
    fd, p = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        cv2.imwrite(p, img)
        r = subprocess.run([TESS, p, "stdout", "--psm", str(psm), "-l", "eng", "-c", "tessedit_char_whitelist=" + wl],
                           capture_output=True, timeout=15)
        return re.sub(r"[^0-9A-Z\n]", "", r.stdout.decode("utf-8", "ignore").upper())
    except Exception:
        return ""
    finally:
        os.unlink(p)


def _prep(g):
    """Phóng to, làm nét, nhị phân hóa (chữ đen trên nền trắng) và thêm viền trắng."""
    k = 90.0 / max(g.shape[0], 1)
    g = cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    g = cv2.GaussianBlur(g, (3, 3), 0)
    _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if (b < 128).mean() > 0.5:
        b = 255 - b
    # bỏ khung viền biển: các mảng đen chạm mép
    n, lab, st, _ = cv2.connectedComponentsWithStats(255 - b)
    H, W = b.shape
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if x == 0 or y == 0 or x + w >= W or y + h >= H or h < H * 0.3 or h > H * 0.95 or a < 25:
            b[lab == i] = 255
    return cv2.copyMakeBorder(b, 20, 20, 30, 30, cv2.BORDER_CONSTANT, value=255)


def _lines(g):
    """Biển vuông (2 dòng) tách thành 2 dòng theo hàng ít nét chữ nhất ở khoảng giữa."""
    h, w = g.shape
    if w / float(h) >= 2.3:
        return [g]
    _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    prof = (b > 0).mean(axis=1)
    a, z = int(h * 0.3), int(h * 0.7)
    cut = a + int(np.argmin(prof[a:z]))
    return [g[:cut], g[cut:]]


def fix_plate(s, n=0):
    """Sửa lỗi OCR theo vị trí ký tự của biển số Việt Nam: 2 số tỉnh + seri + 4–5 số.
    Ưu tiên khuôn ô tô phổ biến: 1 chữ + 5 số, rồi 2 ký tự seri + 5 số, 1 chữ + 4 số, 2 ký tự + 4 số."""
    s = re.sub(r"[^0-9A-Z]", "", s.upper())
    if len(s) < 7:
        return ""
    forms = [(1, 5), (2, 5), (1, 4), (2, 4)]
    if n:  # biết số ký tự đã tách: ưu tiên khuôn có đúng chừng ấy ký tự
        forms.sort(key=lambda f: abs(2 + f[0] + f[1] - n))
    for n_ser, n_num in forms:
        L = 2 + n_ser + n_num
        for off in range(0, len(s) - L + 1):
            t = s[off:off + L]
            p = "".join(TO_DIG.get(ch, ch) for ch in t[:2])
            ser = TO_LET.get(t[2], t[2]) + (t[3] if n_ser == 2 else "")
            num = "".join(TO_DIG.get(ch, ch) for ch in t[2 + n_ser:])
            cand = p + ser + num
            if PLATE_RE.fullmatch(cand) and p.isdigit() and 11 <= int(p) <= 99:
                return cand
    return ""


def _rows(ch):
    """Xếp ký tự theo dòng (biển vuông 2 dòng) rồi theo thứ tự trái sang phải."""
    mh = float(np.median([c[3] for c in ch]))
    rows = []
    for c in sorted(ch, key=lambda c: c[1] + c[3] / 2):
        cy = c[1] + c[3] / 2
        for r in rows:
            if abs(r[0] - cy) < mh * 0.5:
                r[1].append(c)
                break
        else:
            rows.append([cy, [c]])
    return [sorted(r[1], key=lambda c: c[0]) for r in rows]


def _tile(gray, c):
    x, y, w, h = c
    p = max(1, h // 8)
    g = gray[max(0, y - p):y + h + p, max(0, x - p):x + w + p]
    _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    k = 48.0 / b.shape[0]
    b = cv2.resize(b, (max(6, int(b.shape[1] * k)), 48), interpolation=cv2.INTER_CUBIC)
    _, b = cv2.threshold(b, 127, 255, cv2.THRESH_BINARY)
    return b


def _canvas(gray, ch):
    """Dựng lại một dòng chữ sạch: từng ký tự (đã bỏ gạch ngang, dấu chấm, ốc vít, viền) đặt cách đều trên nền trắng."""
    tiles = []
    for c in ch:
        tiles += [_tile(gray, c), np.full((48, 8), 255, np.uint8)]
    return cv2.copyMakeBorder(np.hstack(tiles), 24, 24, 30, 30, cv2.BORDER_CONSTANT, value=255)


TESS_W = 0.04  # trọng số một phiếu Tesseract so với điểm so khớp mẫu
PRIOR_W = 0.5  # trọng số thống kê mã tỉnh / seri hay gặp tại chỗ
DIG = "0123456789"
LET = "ABCDEFGHKLMNPRSTUVXYZ"


def _ocr(gray, ch, wl):
    """OCR một nhóm ký tự liền nhau với bảng chữ cho phép; đúng số ký tự thì trả về, sai thì đọc từng ký tự."""
    t = _tess(_canvas(gray, ch), 7, wl).replace("\n", "")
    if len(t) == len(ch):
        return t
    out = ""
    for c in ch:
        r = _tess(cv2.copyMakeBorder(_tile(gray, c), 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255), 10, wl).replace("\n", "")
        if not r:  # bảng chữ hẹp không ra: thử bảng đầy đủ
            r = _tess(cv2.copyMakeBorder(_tile(gray, c), 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255), 10).replace("\n", "")
        out += r[:1] if r else "?"
    return out


# ---- nhận dạng ký tự bằng so khớp mẫu (mẫu dựng sẵn từ font chữ dạng biển số, file plateglyphs.npz) ----
GLYPHS = None


def _norm(b):
    """Ảnh nhị phân ký tự (1 = nét) -> (vector 16x32 đã chuẩn hóa, tỉ lệ rộng/cao) để so khớp."""
    ys, xs = np.nonzero(b)
    if len(xs) < 4:
        return None
    b = b[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    a = b.shape[1] / float(b.shape[0])
    v = cv2.resize(b, (16, 32), interpolation=cv2.INTER_AREA).ravel()
    v = v - v.mean()
    n = float(np.linalg.norm(v))
    return (v / n, a) if n > 0 else None


def _glyphs():
    global GLYPHS
    if GLYPHS is None:
        try:
            d = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "plateglyphs.npz"))
            GLYPHS = (d["x"], d["a"], d["y"])
        except Exception:
            GLYPHS = False
    return GLYPHS


def _ink(gray, c):
    """Nét chữ của một ký tự (1 = nét tối), chỉ giữ mảng nét lớn nhất và các mảng sát nó (bỏ viền, ốc vít)."""
    x, y, w, h = c
    p = max(1, h // 10)
    g = gray[max(0, y - p):y + h + p, max(0, x - p):x + w + p]
    g = cv2.resize(g, None, fx=64.0 / g.shape[0], fy=64.0 / g.shape[0], interpolation=cv2.INTER_CUBIC)
    _, b = cv2.threshold(g, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, lab, st, _ = cv2.connectedComponentsWithStats(b)
    if n <= 1:
        return b
    big = 1 + int(np.argmax(st[1:, 4]))
    keep = np.zeros_like(b)
    for i in range(1, n):
        if i == big or (st[i, 4] > st[big, 4] * 0.08 and st[i, 3] > 10):
            keep[lab == i] = 1
    return keep


def _classify(gray, c, allowed):
    """[(ký tự, điểm)] tốt nhất trong bảng cho phép, điểm 0..1."""
    G = _glyphs()
    if not G:
        return []
    v = _norm(_ink(gray, c))
    if v is None:
        return []
    X, A, Y = G
    sc = X @ v[0] - np.abs(np.log(np.maximum(A, 1e-3) / max(v[1], 1e-3))) * 0.25
    best = {}
    for i in np.argsort(-sc):
        ch = str(Y[i])
        if ch in allowed and ch not in best:
            best[ch] = float(sc[i])
            if len(best) == len(allowed):
                break
    return sorted(best.items(), key=lambda t: -t[1])  # mọi ký tự cho phép, điểm cao nhất của từng ký tự


def _groups(ch):
    """Ký tự theo thứ tự đọc và bảng chữ cho phép từng vị trí: 2 số tỉnh, 1 chữ seri, còn lại là số."""
    rows = _rows(ch)
    seq = [c for r in rows for c in r]
    return seq, [DIG, DIG, LET] + [DIG] * max(0, len(seq) - 3)


def _top_runs(b, frac=0.2):
    """Số đoạn nét và độ phủ ngang ở dải trên cùng của ký tự."""
    ys, xs = np.nonzero(b)
    if not len(xs):
        return 0, 0.0
    b = b[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = b.shape
    top = b[:max(1, int(h * frac))].any(axis=0).astype(np.int8)
    runs = int(((np.diff(np.concatenate([[0], top, [0]])) == 1)).sum())
    return runs, float(top.mean())


def _kxa(b):
    """Nhận dạng riêng nhóm chữ hay nhầm K / X / A theo cấu trúc nét (không phụ thuộc font):
    - K: nét đứng thẳng bên trái suốt thân chữ, giữa thân bên phải trống, không đối xứng trái-phải;
    - X: hai nét chéo cắt nhau, giữa thân hai bên đều trống, đối xứng trái-phải;
    - A: đỉnh nhọn một cụm, hai chân tách ở đáy, đối xứng.
    Trả về (chữ, độ chắc 0..1) hoặc (None, 0)."""
    ys, xs = np.nonzero(b)
    if len(xs) < 10:
        return None, 0.0
    r = b[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(bool)
    h, w = r.shape
    if h < 8 or w < 4:
        return None, 0.0
    lw = max(1, int(round(w * 0.25)))
    a, z = int(h * 0.3), max(int(h * 0.3) + 1, int(h * 0.7))
    left = r[a:z, :lw].any(axis=1).mean()
    right = r[a:z, w - lw:].any(axis=1).mean()
    sym = (r == r[:, ::-1]).mean()

    def runs(v):
        v = v.astype(np.int8)
        return int((np.diff(np.concatenate([[0], v, [0]])) == 1).sum())
    tr = r[:max(1, int(h * 0.15))].any(axis=0)
    top, tcov = runs(tr), float(tr.mean())
    if left >= 0.8 and right <= 0.12 and sym < 0.7:  # K: giữa thân bên phải hoàn toàn trống
        return "K", min(1.0, (left - right) * 1.1)
    if top == 1 and tcov <= 0.5 and sym >= 0.6 and right >= 0.2:  # A: đỉnh hẹp ở giữa
        return "A", min(1.0, sym)
    if left <= 0.65 and right <= 0.65 and abs(left - right) <= 0.3 and sym >= 0.7 and top >= 2:
        return "X", min(1.0, sym)
    return None, 0.0


def _disamb(gray, c, cand):
    """Cặp hay nhầm: A/K (A đỉnh nhọn một cụm ở giữa; K có nét đứng trái + nét chéo phải: 2 cụm ở đỉnh)
    và 1/7 (7 có gạch ngang trên phủ gần hết bề rộng; 1 hẹp, đỉnh ngắn). Trả về điểm cộng thêm cho từng ký tự."""
    b = _ink(gray, c)
    runs, cov = _top_runs(b)
    ys, xs = np.nonzero(b)
    ar = (xs.max() - xs.min() + 1) / float(ys.max() - ys.min() + 1) if len(xs) else 0.5
    bonus = {}
    if len({"A", "K", "X"} & set(cand)) >= 2:
        L, conf = _kxa(b)
        if L in cand:
            bonus[L] = 0.15 + 0.15 * conf
    if "1" in cand and "7" in cand:
        if ar < 0.38 or cov < 0.4:
            bonus["1"] = 0.12
        elif cov >= 0.6 and ar >= 0.42:
            bonus["7"] = 0.12
    return bonus


def read_tmpl(gray, ch):
    """Đọc biển chỉ bằng so khớp mẫu theo vị trí. Trả về (chuỗi, điểm tin cậy trung bình)."""
    seq, allow = _groups(ch)
    if len(seq) < 6:
        return "", 0.0
    out, conf = "", []
    for c, al in zip(seq, allow):
        r = _classify(gray, c, al)
        out += r[0][0] if r else "?"
        conf.append(r[0][1] if r else 0)
    return out, float(np.mean(conf))


def read_chars(gray, ch, prior=None):
    """Đọc biển bằng nhiều cách rồi gộp theo từng vị trí ký tự:
    so khớp mẫu (điểm 0..1) + phiếu của Tesseract (đọc cả dòng, đọc theo nhóm) + mã tỉnh / seri hay gặp tại chỗ (prior).
    Trả về (biển đã chuẩn hóa hoặc "", chuỗi thô các cách đọc, độ tin cậy 0..100)."""
    seq, allow = _groups(ch)
    if len(seq) < 6:
        return "", "", 0
    n = len(seq)
    tm = [dict(_classify(gray, c, al)) for c, al in zip(seq, allow)]
    for i, c in enumerate(seq):  # A/K, 1/7: xét thêm cấu trúc nét khi hai ứng viên sát điểm nhau
        top = sorted(tm[i].items(), key=lambda t: -t[1])[:2]
        pair = {top[0][0], top[1][0]} if len(top) == 2 else set()
        if len(top) == 2 and top[0][1] - top[1][1] < 0.2 and (len(pair & {"A", "K", "X"}) == 2 or pair == {"1", "7"}):
            for k, v in _disamb(gray, c, set(tm[i])).items():
                tm[i][k] = tm[i].get(k, 0) + v
    raws = [_tess(_canvas(gray, seq), 13).replace("\n", ""), _tess(_canvas(gray, seq), 7).replace("\n", "")]
    raws.append(_ocr(gray, seq[:2], DIG) + _ocr(gray, seq[2:3], LET) + _ocr(gray, seq[3:], DIG))
    tv = [{} for _ in range(n)]
    for r in raws:
        if len(r) != n:
            continue
        for i, c in enumerate(r):
            c = TO_DIG.get(c, c) if allow[i] == DIG else TO_LET.get(c, c)
            if c in allow[i]:
                tv[i][c] = tv[i].get(c, 0) + 1
    prior = prior or {}
    pv, ps = prior.get("prov", {}), prior.get("ser", {})

    def score(i, c):
        base = (min(tm[i].values()) - 0.05) if tm[i] else 0.3
        v = tm[i].get(c, base) + TESS_W * tv[i].get(c, 0)
        if i == 2 and ps:
            v += PRIOR_W * 0.12 * ps.get(c, 0) if c in ps else -0.08  # seri chưa từng gặp ở hệ thống này: ít khả năng
        return v

    out, conf = [], []
    for i in range(n):
        cand = set(tm[i]) | set(tv[i])
        if not cand:
            out.append("?"); conf.append(0.0); continue
        best = max(cand, key=lambda c: score(i, c))
        out.append(best); conf.append(score(i, best))
    if pv and out[0] != "?" and out[1] != "?":  # mã tỉnh: xét các cặp ứng viên, cộng điểm theo tần suất tại chỗ
        c0, c1 = set(tm[0]) | set(tv[0]), set(tm[1]) | set(tv[1])
        a, b = max(((a, b) for a in c0 for b in c1), key=lambda t: score(0, t[0]) + score(1, t[1]) + PRIOR_W * pv.get(t[0] + t[1], 0))
        out[0], out[1] = a, b
    raw = "".join(out)
    tmpl = "".join(max(d, key=d.get) if d else "?" for d in tm)
    plate = fix_plate(raw, n) if "?" not in raw else ""
    return plate, "|".join([raw, tmpl] + raws), int(round(100 * float(np.mean(conf))))


def read_crop(img):
    """OCR một ảnh đã cắt quanh biển số (dùng khi không tách được ký tự)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    raws = []
    parts = _lines(g)
    if len(parts) == 2:
        raws.append(_tess(_prep(parts[0]), 7) + _tess(_prep(parts[1]), 7))
    raws.append(_tess(_prep(g), 7 if len(parts) == 1 else 6).replace("\n", ""))
    for raw in raws:
        p = fix_plate(raw)
        if p:
            return p, raw
    return "", (raws[0] if raws else "")


def analyse(jpeg, scene=False, prior=None):
    """Ảnh (bytes) -> {"sign": hộp biển TẬP LÁI, "box": hộp biển thật (tỉ lệ 0..1), "plate", "raw", "votes", "crop": JPEG ảnh biển thật}.
    scene=True: ảnh toàn cảnh, chỉ tìm biển thật quanh biển TẬP LÁI."""
    if not OK or not jpeg:
        return None
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    H, W = img.shape[:2]
    box, ch, sg, im2 = locate(img, whole=not scene)
    res = {"votes": 0, "conf": 0, "tail": "", "sign": [round(v, 4) for v in _rel(sg, W, H)] if sg else None, "box": None, "plate": "", "raw": "", "crop": None, "size": [W, H]}
    if not box:
        return res
    x, y, w, h = box
    gray = cv2.cvtColor(im2, cv2.COLOR_BGR2GRAY)
    res["plate"], res["raw"], res["conf"] = read_chars(gray, ch, prior)
    res["votes"] = res["conf"]
    rows = _rows(ch) if ch else []
    if rows and len(rows[-1]) >= 4:  # dãy số cuối (dòng dưới hoặc phần sau seri): dùng ghép với lượt camera đọc khi không đọc đủ biển
        last = rows[-1][-5:] if len(rows) >= 2 else rows[-1][3:] if len(rows[-1]) >= 7 else rows[-1]
        res["tail"] = "".join((_classify(gray, c, DIG) or [("?", 0)])[0][0] for c in last)
    if res["plate"]:
        res["tail"] = res["plate"][3:] if len(res["plate"]) - 3 in (4, 5) else res["plate"][-4:]
    if not res["plate"]:
        p2, r2 = read_crop(im2[y:y + h, x:x + w])
        if p2:
            res["plate"], res["raw"] = p2, r2
    px, py = max(2, int(w * 0.12)), max(2, int(h * 0.45))  # ảnh hiển thị: nới rộng để thấy cả viền và dòng trên của biển vuông
    x0, y0, x1, y1 = max(0, x - px), max(0, y - py), min(W, x + w + px), min(H, y + h + py)
    if sg:  # không để lẹm biển TẬP LÁI vào ảnh biển thật
        sx, sy, sw, sh = sg
        mx, my = int(sw * 0.08) + 2, int(sh * 0.15) + 2  # cả viền trắng quanh biển xanh
        cx, cy, scx, scy = x + w / 2, y + h / 2, sx + sw / 2, sy + sh / 2
        side = abs(scx - cx) / (w + sw) > abs(scy - cy) / (h + sh)  # biển TẬP LÁI nằm bên cạnh (không phải trên/dưới)
        if side and scx > cx: x1 = max(x + w, min(x1, sx - mx))
        if side and scx < cx: x0 = min(x, max(x0, sx + sw + mx))
        if not side and scy > cy: y1 = max(y + h, min(y1, sy - my))
        if not side and scy < cy: y0 = min(y, max(y0, sy + sh + my))
    crop = im2[y0:y1, x0:x1]
    rt, rs = rapid_read(crop)  # mô hình đã huấn luyện đọc ảnh biển vừa cắt (không còn biển TẬP LÁI)
    rp = fix_plate(rt, len(rt)) if rt else ""
    rp = fix_series(rp, gray, ch, res)
    res["rapid"] = {"text": rt, "score": round(rs, 3), "plate": rp}
    if rp:
        tconf = res["conf"]
        if res["plate"] == rp:
            res["conf"] = min(99, int(round(rs * 100)) + 10)  # hai cách đọc khớp nhau
        elif not res["plate"] or rs >= 0.8 or rs * 100 >= tconf:
            res["conf"] = int(round(rs * 100)) - (8 if res["plate"] else 0)
        else:
            rp = ""
        if rp:
            res["plate"], res["raw"] = rp, "rapid:" + rt + "|" + res["raw"]
            res["tail"] = rp[3:] if len(rp) - 3 in (4, 5) else rp[-4:]
    res["box"] = [round(v, 4) for v in _rel((x0, y0, x1 - x0, y1 - y0), W, H)]
    res["chars"] = len(ch)
    res["charH"] = int(np.median([c[3] for c in ch])) if ch else 0
    if crop.shape[1] < 480:
        k = 480.0 / crop.shape[1]
        crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    res["crop"] = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()
    return res


def fix_series(plate, gray, ch, res=None):
    """Hậu kiểm chữ seri (ký tự thứ 3) khi là K / X / A: các mô hình đọc hay nhầm nhóm này ở ảnh mờ.
    Nét chữ được tách lại đúng vị trí đó và nhận dạng theo cấu trúc; chắc chắn mới sửa."""
    if not plate or len(plate) < 3 or plate[2] not in "KXA" or not ch:
        return plate
    seq, _ = _groups(ch)
    if len(seq) < 3:
        return plate
    L, conf = _kxa(_ink(gray, seq[2]))
    if L and L != plate[2] and conf >= 0.6:
        if res is not None:
            res["fixSeries"] = plate[2] + "->" + L
        return plate[:2] + L + plate[3:]
    return plate


def read_jpeg(jpeg, prior=None):
    """OCR một ảnh biển số đã cắt (người dùng tự khoanh)."""
    if not OK or not jpeg:
        return "", ""
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return "", ""
    rt, rs = rapid_read(img)
    rp = fix_plate(rt, len(rt)) if rt else ""
    if rp and rs >= 0.6:
        return rp, "rapid:" + rt
    box, ch, sg, img = locate(img)
    if box:
        p, raw, _ = read_chars(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), ch, prior)
        if p:
            return p, raw
        x, y, w, h = box
        img = img[y:y + h, x:x + w]
    return read_crop(img)


def _rel(b, W, H):
    x, y, w, h = b
    return x / W, y / H, w / W, h / H


def similar(a, b):
    """Hai biển gần giống nhau (OCR sai tối đa 2 ký tự, hoặc trùng hẳn 4 số cuối)."""
    a, b = re.sub(r"[^0-9A-Z]", "", a.upper()), re.sub(r"[^0-9A-Z]", "", b.upper())
    if not a or not b:
        return False
    if len(a) >= 4 and len(b) >= 4 and a[-4:] == b[-4:] and a[:2] == b[:2]:
        return True
    # khoảng cách sửa chữ (Levenshtein)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 2
