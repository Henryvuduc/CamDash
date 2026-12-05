"""Tạo bộ mẫu ký tự (plateglyphs.npz) cho bước nhận dạng biển số bằng so khớp mẫu.
Chạy một lần lúc phát triển; ứng dụng chỉ dùng file .npz (ảnh bitmap ký tự), không cần font lúc chạy.
Font nguồn: DejaVu Sans Condensed (giấy phép Bitstream Vera/DejaVu), Fira Sans, Anton, Roboto, Open Sans (SIL OFL 1.1)."""
import sys, numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont
CH = "0123456789ABCDEFGHKLMNPRSTUVXYZ"
F = "/usr/share/fonts/truetype/"
FONTS = [(F + "dejavu/DejaVuSansCondensed-Bold.ttf", None), (F + "dejavu/DejaVuSansCondensed.ttf", None),
         (F + "google-fonts/ofl/anton/Anton-Regular.ttf", None),
         (F + "google-fonts/ofl/roboto/Roboto[wdth,wght].ttf", {"Width": 75, "Weight": 500}),
         (F + "google-fonts/ofl/roboto/Roboto[wdth,wght].ttf", {"Width": 75, "Weight": 700}),
         (F + "google-fonts/ofl/opensans/OpenSans[wdth,wght].ttf", {"Width": 75, "Weight": 600})]
import glob
FONTS += [(F + "google-fonts/ofl/firasans/FiraSans-" + w + ".ttf", None) for w in ("Medium", "SemiBold", "Bold")]
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
from plateocr import _norm
X, Y, A = [], [], []
for path, var in FONTS:
    try:
        f = ImageFont.truetype(path, 96)
        if var:
            axes = f.get_variation_axes()
            nm = lambda ax: (ax.get("name") or b"").decode() if isinstance(ax.get("name"), bytes) else str(ax.get("name"))
            f.set_variation_by_axes([var.get(nm(ax), ax.get("default")) for ax in axes])
    except Exception as e:
        print("bỏ", path, e); continue
    for c in CH:
        im = Image.new("L", (160, 160), 255)
        ImageDraw.Draw(im).text((30, 10), c, font=f, fill=0)
        b = (np.array(im) < 128).astype(np.uint8)
        for k in (-2, 0, 3, 6):  # nét mảnh / đậm khác nhau
            bb = cv2.erode(b, np.ones((-k, -k), np.uint8)) if k < 0 else (cv2.dilate(b, np.ones((k, k), np.uint8)) if k > 0 else b)
            v = _norm(bb)
            if v is None: continue
            X.append(v[0]); A.append(v[1]); Y.append(c)
print(len(Y), "mẫu từ", len(FONTS), "font")
np.savez_compressed(sys.argv[2] if len(sys.argv) > 2 else "plateglyphs.npz", x=np.array(X, np.float32), a=np.array(A, np.float32), y=np.array(Y))
