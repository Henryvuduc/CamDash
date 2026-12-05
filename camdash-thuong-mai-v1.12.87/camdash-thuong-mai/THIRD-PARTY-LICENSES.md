# THIRD-PARTY LICENSES — CamDash

CamDash sử dụng các thành phần mã nguồn mở dưới đây. Mỗi thành phần thuộc bản quyền của tác giả tương ứng và được phân phối theo giấy phép ghi bên cạnh.
CamDash uses the open-source components listed below. Each component is copyright of its respective authors and distributed under the license shown.

> Ghi chú nội bộ (xóa trước khi phát hành): Với giấy phép MIT / BSD / ISC, cần chép nguyên văn dòng bản quyền và nội dung giấy phép của từng gói vào mục "Full license texts" ở cuối file. Lấy từ file LICENSE trong gói đã cài (`pip show -f <gói>` hoặc thư mục `site-packages/<gói>-*.dist-info/`) và trong thư mục `node_modules`/file tải về của từng thư viện giao diện. Kiểm tra lại phiên bản khớp với bản phát hành.

---

## 1. Backend (Python, chạy trong Docker)

| Thành phần | Giấy phép | Trang dự án |
|---|---|---|
| FastAPI | MIT | https://github.com/fastapi/fastapi |
| Starlette | BSD-3-Clause | https://github.com/encode/starlette |
| Uvicorn | BSD-3-Clause | https://github.com/encode/uvicorn |
| Pydantic | MIT | https://github.com/pydantic/pydantic |
| AnyIO | MIT | https://github.com/agronholm/anyio |
| h11 | MIT | https://github.com/python-hyper/h11 |
| psutil | BSD-3-Clause | https://github.com/giampaolo/psutil |
| Pillow | MIT-CMU | https://github.com/python-pillow/Pillow |
| uvloop | MIT hoặc Apache-2.0 (tùy chọn) | https://github.com/MagicStack/uvloop |
| httptools | MIT | https://github.com/MagicStack/httptools |
| watchfiles | MIT | https://github.com/samuelcolvin/watchfiles |
| websockets | BSD-3-Clause | https://github.com/python-websockets/websockets |
| PyYAML | MIT | https://github.com/yaml/pyyaml |
| python-dotenv | BSD-3-Clause | https://github.com/theskumar/python-dotenv |
| NumPy | BSD-3-Clause | https://github.com/numpy/numpy |
| OpenCV (opencv-python) | Apache-2.0 | https://github.com/opencv/opencv-python |
| RapidOCR (rapidocr_onnxruntime) kèm mô hình PP-OCR | Apache-2.0 | https://github.com/RapidAI/RapidOCR — mô hình gốc: https://github.com/PaddlePaddle/PaddleOCR |
| ONNX Runtime | MIT | https://github.com/microsoft/onnxruntime |
| Shapely | BSD-3-Clause | https://github.com/shapely/shapely |
| pyclipper | MIT | https://github.com/fonttools/pyclipper |
| Tesseract OCR (gói Debian tesseract-ocr, dữ liệu eng) | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| Bộ mẫu ký tự plateglyphs.npz (ảnh bitmap dựng từ font DejaVu Sans Condensed; Anton, Fira Sans, Roboto, Open Sans) | Bitstream Vera/DejaVu License; SIL OFL 1.1 | Chỉ chứa ảnh ký tự 0–9, A–Z dùng để so khớp; tạo lại bằng tools/build_glyphs.py |

### Ảnh nền Docker
| Thành phần | Giấy phép | Ghi chú |
|---|---|---|
| python:3.12-slim (Debian) | Nhiều giấy phép (GPL, LGPL, PSF, MIT, BSD…) | Dùng nguyên trạng làm môi trường chạy. Mã nguồn các gói Debian có tại https://sources.debian.org. Python: Python Software Foundation License. |

---

## 2. Giao diện (Frontend)

| Thành phần | Phiên bản | Giấy phép | Trang dự án |
|---|---|---|---|
| Leaflet | 1.9.4 | BSD-2-Clause | https://github.com/Leaflet/Leaflet |
| protomaps-leaflet | (ghi phiên bản) | BSD-3-Clause | https://github.com/protomaps/protomaps-leaflet |
| Lucide Icons | (ghi phiên bản — không dùng @latest) | ISC | https://github.com/lucide-icons/lucide |
| Tailwind CSS | (ghi phiên bản) | MIT | https://github.com/tailwindlabs/tailwindcss |

### Phông chữ
| Thành phần | Giấy phép | Trang dự án |
|---|---|---|
| Inter | SIL Open Font License 1.1 | https://github.com/rsms/inter |
| JetBrains Mono | SIL Open Font License 1.1 | https://github.com/JetBrains/JetBrainsMono |

Phông chữ được nhúng để hiển thị giao diện, không bán riêng.
Fonts are embedded for display only and are not sold separately.

---

## 3. Dữ liệu bản đồ

| Nguồn | Giấy phép | Yêu cầu |
|---|---|---|
| OpenStreetMap (dữ liệu trong file .pmtiles) | Open Database License (ODbL) 1.0 | Luôn hiển thị dòng ghi nguồn **"© OpenStreetMap contributors"** trên bản đồ. https://www.openstreetmap.org/copyright |

> Ghi chú nội bộ: Nếu bản phát hành vẫn dùng ô nền tile.openstreetmap.org, ảnh vệ tinh Esri hoặc nominatim.openstreetmap.org, cần thay hoặc có giấy phép riêng trước khi bán (xem Checklist thương mại hóa).

---

## 4. Tích hợp bên thứ ba

CamDash kết nối với Milestone XProtect qua API của Milestone. "Milestone" và "XProtect" là nhãn hiệu của Milestone Systems A/S. CamDash là sản phẩm độc lập, không do Milestone Systems sản xuất hay bảo trợ. Khách hàng cần có giấy phép Milestone XProtect hợp lệ.
CamDash integrates with Milestone XProtect via Milestone's API. "Milestone" and "XProtect" are trademarks of Milestone Systems A/S. CamDash is an independent product, not made or endorsed by Milestone Systems.

---

## 5. Full license texts

<!-- Dán nguyên văn nội dung LICENSE của từng thành phần ở đây, mỗi thành phần một mục. -->

### MIT License (mẫu)
```
Copyright (c) <năm> <chủ sở hữu>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
