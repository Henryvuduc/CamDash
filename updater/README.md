# Cập nhật CamDash từ GitHub cá nhân (nút trong panel)

Cho phép bấm **Cài đặt hệ thống > Phiên bản và cập nhật > Kiểm tra bản mới / Cập nhật ngay** để máy chủ tự tải code mới từ GitHub của bạn, dựng lại, kiểm thử, lỗi thì tự quay lại bản cũ.

## Luồng hoạt động

```
Bạn (máy phát triển)                Máy chủ cập nhật của bạn        Máy chủ CamDash
  push code + tag lên GitHub  ----> (tùy chọn) cập nhật              git pull từ GitHub
  sửa version.json            ----> version.json (HTTPS :8443)  <--  nút "Kiểm tra" đọc file này
                                                                     nút "Cập nhật" -> script updater
                                                                       git pull + build + up -d + kiểm thử
                                                                       lỗi -> tự rollback
```

- **version.json** đặt trên máy chủ cập nhật của bạn, tại `https://<domain>:<port>/camdash/version.json`. Chỉ để **báo** có bản mới (so sánh số phiên bản). Nội dung: xem file `version.json` mẫu.
- **Code thật** máy chủ CamDash lấy trực tiếp từ **GitHub** của bạn bằng `git pull` (remote `origin`).
- Container **không tự dựng lại chính nó**. Nút chỉ ghi một file yêu cầu; một **script chạy trên máy chủ** (updater) mới thực sự cập nhật. Đây là cách an toàn duy nhất.

## Cài đặt một lần

1. **Đưa repo lên máy chủ** (thư mục chứa `docker-compose.yml`):
   ```bash
   git clone https://github.com/<ban>/<repo>.git /opt/camdash   # Linux
   # hoặc  C:\camdash  trên Windows
   ```
   Repo phải có remote `origin` trỏ về GitHub của bạn để `git pull` chạy được. Repo riêng tư thì cấu hình sẵn thông tin đăng nhập git (SSH key hoặc token).

2. **Chạy CamDash bằng compose** trong thư mục đó. File compose đã gắn sẵn `./state:/data/update` để script và container trao đổi qua thư mục `state/`.

3. **Bật script updater chạy định kỳ mỗi phút:**

   - **Linux (cron):** `crontab -e`
     ```
     * * * * * CAMDASH_DIR=/opt/camdash /opt/camdash/updater/camdash-updater.sh >> /opt/camdash/state/cron.log 2>&1
     ```
   - **Windows (Task Scheduler):** xem hướng dẫn ở đầu file `camdash-updater.ps1`.

4. **Khai báo máy chủ cập nhật** trong Dashboard: Cài đặt > Phiên bản và cập nhật, nhập domain và cổng của bạn, bấm **Lưu cấu hình**.

## Mỗi lần ra bản mới

1. Trên máy phát triển: sửa `VERSION` trong `server.py`, commit, push, rồi gắn tag:
   ```bash
   git tag v1.12.88 && git push origin main --tags
   ```
2. Cập nhật `version.json` trên máy chủ cập nhật của bạn cho khớp số mới.
3. Trên Dashboard: **Kiểm tra bản mới** → thấy "có bản mới" → **Cập nhật ngay**. Theo dõi tiến trình ngay trong panel.

Nếu bỏ tag, script sẽ `git pull` nhánh `main` mới nhất thay vì checkout theo tag.

## Biến cấu hình của script

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `CAMDASH_DIR` | `/opt/camdash` (Linux), `C:\camdash` (Windows) | Thư mục repo + compose |
| `CAMDASH_BRANCH` | `main` | Nhánh git khi không có tag |
| `CAMDASH_SERVICE` | `camdash-tm` | Tên service trong compose |
| `CAMDASH_IMAGE` | `camdash-tm:latest` | Tên image (để tạo bản `:backup`) |

## An toàn — đọc kỹ

- **Chỉ tài khoản Quản trị** trong CamDash mới gọi được `/api/update/*`.
- Nút chỉ *ghi file yêu cầu*; chỉ **script trên máy chủ** có quyền Docker. Hãy giới hạn quyền ghi thư mục `state/` cho đúng người, vì ai ghi được `state/request.json` là kích hoạt được cập nhật.
- `git pull` kéo code từ remote bạn đã cấu hình — **chỉ trỏ về GitHub của chính bạn**, không để người khác đổi remote.
- Nếu máy chủ cập nhật dùng chứng chỉ tự ký, đặt biến môi trường `UPDATE_INSECURE=1` cho container (trong `.env`) để `Kiểm tra bản mới` bỏ qua kiểm tra chứng chỉ. Nên dùng chứng chỉ thật nếu được.
- Mỗi lần cập nhật đều giữ image cũ ở tag `:backup` và ghi log vào `state/updater.log`. Lỗi build / up / kiểm thử đều tự quay lại bản cũ.
- Dữ liệu (CSDL, cấu hình, bản đồ, logo) nằm ở volume `camdash-tm-data`, không bị ảnh hưởng khi dựng lại image.
