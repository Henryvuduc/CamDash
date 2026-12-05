# CamDash 1.12.87 – bản vá bảo mật thành phần

Bản này chỉ nâng các gói cài đặt con để vá lỗ hổng đã công bố. Giao diện, tính năng và cấu trúc dữ liệu giữ nguyên như 1.12.86, nên có thể quay lại bản cũ mà không cần khôi phục dữ liệu.

## Thay đổi

| Gói | 1.12.86 | 1.12.87 | Lỗ hổng được vá |
|---|---|---|---|
| starlette (qua fastapi) | 0.41.x | 1.7.0 | CVE-2025-62727 (DoS header Range, CVSS 7.5), CVE-2026-48710 BadHost (Host header, CVSS 6.5), CVE-2026-54282, CVE-2026-54283, CVE-2026-48817, CVE-2026-48818 (StaticFiles trên Windows) |
| fastapi | 0.115.6 | 0.163.2 | Bắt buộc nâng để dùng được Starlette 1.x |
| uvicorn[standard] | 0.34.0 | 0.54.0 | Cập nhật kèm Starlette; h11 khóa 0.16.0 |
| Pillow | 11.1.0 | 13.0.0 | CVE-2026-59205 và các lỗi giải mã JPEG/GIF/TIFF/EXIF trước 13.0.0 (ảnh từ VMS đi qua Pillow) |
| numpy | trôi (<3) | 2.5.3 | Khóa phiên bản |
| opencv-python | trôi (<5) | 5.0.0.93 | Khóa phiên bản |
| cryptography | trôi (≥42) | 50.0.1 | Khóa phiên bản |
| psutil | 6.1.1 | 7.2.2 | Cập nhật |
| onnxruntime | trôi | 1.29.0 | Khóa phiên bản |
| Image nền | python:3.12-slim, node:22-slim | python:3.12-slim-trixie, node:22-trixie-slim + `apt-get upgrade` | Cố định nhánh Debian, nhận bản vá hệ điều hành lúc build |
| npm | | `--ignore-scripts --save-exact` | Không chạy script cài đặt của gói npm |

Mã nguồn:
- `server.py`: thay `@app.on_event("startup")` bằng `lifespan` (cách khởi động mà Starlette 1.x hỗ trợ); hằng số thu nhỏ ảnh dùng `Image.Resampling.*`.
- `milestone.py`: hằng số thu nhỏ ảnh dùng `Image.Resampling.*`.
- Thêm `tools/smoke_test.py`: kiểm thử nhanh sau khi cập nhật.

python-multipart không có trong image (CamDash nhận upload dạng raw body), nên các CVE của gói này năm 2026 không ảnh hưởng.

## Cập nhật (Windows hoặc Linux, trong thư mục CamDash)

```bash
# 1. Sao lưu: Cài đặt hệ thống > Sao lưu > Sao lưu ngay, rồi Tải về
# 2. Giữ image cũ để quay lại khi cần
docker tag camdash-tm:latest camdash-tm:1.12.86

# 3. Chép đè mã nguồn mới, giữ nguyên file .env và docker-compose.yml đang dùng
# 4. Build mới hoàn toàn (cần Internet lúc build)
docker compose build --no-cache
docker compose up -d

# 5. Kiểm thử nhanh (đợi khoảng 30 giây cho container khởi động)
docker exec camdash-tm python tools/smoke_test.py --user admin --password 'MAT_KHAU_ADMIN'
```

Kết quả phải là `0 ca bắt buộc trượt`. Sau đó kiểm tra bằng mắt trên trình duyệt (bấm Ctrl+F5):
bản đồ, xem trực tiếp lưới camera, xem lại sự kiện, tra cứu biển số, báo cáo, cài đặt.

## Quay lại bản 1.12.86 (khoảng 1 phút)

```bash
docker tag camdash-tm:1.12.86 camdash-tm:latest
docker compose up -d --no-build
```

Không cần khôi phục dữ liệu vì bản 1.12.87 không đổi cấu trúc CSDL.
