# Camdash: Dashboard giám sát camera (Milestone)

## Cài đặt
1. Cài Docker (Windows/Mac: Docker Desktop; Linux: Docker Engine + compose plugin).
2. Chép thư mục này lên máy chạy, rồi: `cp .env.example .env`
3. Chạy: `docker compose up -d --build`
4. Mở `http://địa-chỉ-máy:8000`, đăng nhập `admin / admin`, đổi mật khẩu ngay.
5. Vào ô **Cài đặt hệ thống** > **Kết nối Milestone**, nhập địa chỉ Gateway, tài khoản, bấm **Kiểm tra kết nối**.

## Vận hành
- Xem log:      `docker compose logs -f`
- Cập nhật:     thay `server.py`, `dashboard.html` rồi `docker compose up -d --build`
- Dừng:         `docker compose down` (dữ liệu vẫn giữ trong volume `camdash-data`)
- Đặt lại mật khẩu admin: đặt `RESET_ADMIN_PASSWORD=...` trong `.env`, `docker compose up -d`, đăng nhập xong thì xóa dòng đó.
- Sao lưu dữ liệu:
  `docker run --rm -v camdash_camdash-data:/data -v "$PWD":/b alpine tar czf /b/camdash-data.tgz -C /data .`
  (tên volume có thể là `<tên-thư-mục>_camdash-data`, xem bằng `docker volume ls`)

## Truy cập từ Internet
Không mở cổng 8000 thẳng ra ngoài. Dùng Cloudflare Tunnel hoặc Caddy/Nginx có HTTPS trỏ về `http://camdash:8000`,
rồi đặt `COOKIE_SECURE=1` và `FORWARDED_ALLOW_IPS` là IP của proxy.

## Lưu ý
- Giao diện là bản `dashboard.html` bạn chọn, đã nối với dữ liệu thật. Không còn dữ liệu mẫu: chưa kết nối Milestone thì danh sách camera, sự kiện trống.
- Container phải gọi được máy Milestone (ví dụ `http://100.122.33.20`). Kiểm tra bằng nút "Kiểm tra kết nối", lỗi thì bấm "Chẩn đoán".
- Giao diện chạy offline: Tailwind (biên dịch sẵn), Leaflet, protomaps-leaflet, Lucide và font Inter/JetBrains Mono được tải và đóng gói vào image ở bước `docker compose build` (bước build cần Internet, chạy thì không). Danh sách thư viện và phiên bản nằm trong `Dockerfile`, giấy phép đóng kèm ở `/static/licenses`. Chạy `server.py` trực tiếp ngoài Docker thì phải tự tạo thư mục `static/` bằng `assets/build-assets.sh`.
- Bản đồ nền lấy từ file offline `.pmtiles` tải lên trong Cài đặt > Bản đồ (dùng `deploy/cat-ban-do.sh` để cắt). Chưa có file thì bản đồ để trống.
- Dịch vụ bản đồ trực tuyến mặc định TẮT: ô nền dự phòng (`MAP_TILE_URL`), ảnh vệ tinh (`SATELLITE_TILE_URL`), tìm ranh giới theo tên (`GEOCODER_URL`). Chỉ bật khi có máy chủ riêng hoặc hợp đồng với nhà cung cấp; không trỏ vào máy chủ công cộng của OpenStreetMap hoặc Esri. Xem `.env.example`.
- Đăng nhập ghi nhớ 30 ngày (phù hợp màn hình TV). Muốn buộc đăng nhập lại: đổi mật khẩu tài khoản đó.

## Dữ liệu lấy từ Milestone (qua API Gateway)
- Camera, toạ độ GIS, hướng và góc nhìn: `/api/rest/v1/cameras` (đồng bộ mỗi 5 phút).
- Ảnh mới nhất: `POST /cameras/{id}?task=JpegGetLive` (cần XProtect 2025 R1 trở lên), chụp lại mỗi 30 giây.
- Sự kiện: `/api/rest/v1/alarms` (cần 2023 R2 trở lên, license Alarm Manager, và phải tạo Alarm Definition cho sự kiện AI/LPR).
- Camera "mất kết nối": suy ra từ việc chụp ảnh lỗi 2 lần liên tiếp.
- CPU/RAM/ổ đĩa ở khung trái là của máy chạy Dashboard. Milestone không có API đọc CPU/RAM của máy chủ VMS.
- Nút **Chẩn đoán** (Cài đặt hệ thống > Kết nối Milestone) in ra phản hồi thật của từng endpoint, dùng để chỉnh khi phiên bản khác.

## Cài trên Windows 11 Pro (Docker Desktop, Milestone cài cùng máy)
1. Cài Docker Desktop (WSL2). Bật "Start Docker Desktop when you sign in".
2. Giải nén thư mục, mở PowerShell tại đó: `Copy-Item .env.example .env` rồi `docker compose up -d --build`
3. Mở cổng 8000 cho máy khác trong mạng (PowerShell quản trị):
   `New-NetFirewallRule -DisplayName "Camdash 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow`
4. Mở `http://localhost:8000`, đăng nhập admin / admin.
5. Kết nối Milestone: nhập địa chỉ `http://127.0.0.1`. Trong Docker, 127.0.0.1 là chính container,
   nên app tự đổi thành `host.docker.internal` (máy Windows). Có thể nhập thẳng `http://host.docker.internal`.
6. Nếu Docker không gọi được Milestone: kiểm tra Windows Firewall cho phép cổng 80 (hoặc 443) từ mạng WSL/vEthernet,
   và bấm Chẩn đoán trong Cài đặt hệ thống.
7. Máy chủ không có người đăng nhập: Docker Desktop mặc định chỉ chạy sau khi đăng nhập Windows,
   nên cần bật tự đăng nhập Windows hoặc dùng cách khởi động Docker Desktop khi bật máy.

## Chức năng đã nối dữ liệu thật
- Đăng nhập tài khoản riêng của Dashboard (3 quyền Quản trị, Vận hành, Xem), đổi mật khẩu, quản lý tài khoản, giữ phiên khi tải lại trang.
- Camera, vị trí GIS, hướng, góc nhìn, trạng thái từ Milestone. Sửa vị trí, hướng, tầm xa, lớp bản đồ, khu vực, loại AI/thường trên bản đồ, lưu trên server. Camera chưa có vị trí hiện thành thẻ nét đứt phía dưới bản đồ, bấm để gán vị trí.
- Camera AI: tự nhận theo từ khóa trong tên (mặc định AI, LPR) hoặc camera đã từng sinh sự kiện biển số/xe; có thể chỉnh tay.
- Ảnh camera (dải hình mới nhất, lưới camera, xem trực tiếp): ảnh JPEG làm mới theo chu kỳ, không phải luồng video.
- Xem lại: ảnh JPEG tại đúng thời điểm từ bản ghi Milestone (cần XProtect 2025 R3 trở lên), tiến theo tốc độ chọn. Nút Ghi hình ghi lại khung đang xem thành file WebM tải về máy.
- Sự kiện realtime (SSE, server đọc Milestone mỗi 3 giây): ảnh tại thời điểm cảnh báo, biển số, loại xe, số đếm hôm nay theo camera.
- Tra cứu biển số theo khoảng thời gian, lộ trình vẽ trên bản đồ theo thứ tự thời gian, xuất CSV.
- Báo cáo thống kê (ngày, giờ, tuần, tháng, theo camera, giờ cao điểm, biển số nhiều nhất, xuất CSV, in) tính từ kho sự kiện 90 ngày.
- Lịch sử mất kết nối 90 ngày (Dashboard tự theo dõi).
- Thiết bị, bảo hành, bảo trì: đầu ghi và từng camera, ngày bảo hành, chu kỳ, nhật ký bảo trì, sao chép cho toàn bộ thiết bị.
- Cài đặt: thương hiệu, kết nối Milestone (kiểm tra, lưu, chẩn đoán), bản đồ offline `.pmtiles` (tải lên, chọn, kéo từ máy chủ bản đồ công ty), ranh giới (vùng bao camera, vẽ tay, hoặc tìm theo tên khi đã cấu hình `GEOCODER_URL`), ngưỡng cảnh báo, tự tải lại màn hình 24/7, sao lưu tự động và khôi phục, mật khẩu, tài khoản.

## Chưa có hoặc có giới hạn
- Màu xe, loại xe chi tiết (SUV, xe tải): Milestone chỉ cho phân biệt ô tô và xe máy, nên ô màu xe bị ẩn và biểu đồ loại xe chỉ có hai nhóm.
- Băng thông camera, tốc độ mạng, dung lượng đã ghi của từng camera: Milestone không cung cấp qua API nên hiện dấu —.
- CPU, RAM, ổ đĩa là của máy chạy Docker (trên Docker Desktop là máy ảo WSL2, RAM có thể nhỏ hơn RAM thật của máy Windows).
- Bản quyền và máy chủ cập nhật TECHINO: chỉ lưu mã, chưa xác thực với máy chủ TECHINO. Cập nhật phần mềm bằng `docker compose up -d --build`.
- Sao lưu gồm cơ sở dữ liệu (tài khoản, cấu hình, vị trí camera, bảo hành, kho sự kiện). Không gồm file bản đồ `.pmtiles` và ảnh sự kiện.


## Cập nhật 1.6.1: số liệu máy chủ, offline, phân loại xe

- **CPU/RAM/ổ đĩa/băng thông máy chủ Windows**: Docker chỉ thấy máy ảo WSL và Milestone không có API cho các số này. Vào Cài đặt, tải `host-agent.ps1`, chạy trên máy chủ Windows bằng PowerShell quản trị: `powershell -ExecutionPolicy Bypass -File host-agent.ps1 -Install`. Agent gửi số thật mỗi 10 giây; Dashboard dùng số này (ổ F:, G:... ghép với đường dẫn lưu trữ Milestone). Chưa có agent thì Dashboard cảnh báo số hiện là của container.
- **Camera offline**: ảnh chụp thử lại 1 lần mỗi vòng, mất kết nối sau 3 vòng lỗi liên tiếp; lý do lỗi hiện trong Danh sách camera và Cảnh báo hệ thống.
- **Ô tô / xe máy**: mở rộng từ khóa; alarm không rõ loại nhưng không có biển số được gọi là "Phương tiện" (gộp vào ô Phương tiện), không còn mặc định là ô tô. Nếu vẫn sai, bấm Chẩn đoán trong Cài đặt Milestone: kết quả có tên alarm thực tế và mẫu dữ liệu để chỉnh từ khóa.
- Bản đồ tự căn lại khung sau khi đăng nhập; trang chính cuộn được để xem dải ảnh camera.
- Xem trực tiếp là ảnh JPEG làm mới mỗi giây (không phải video thật); lỗi thì dùng ảnh chụp gần nhất.

- 1.6.2: bản đồ không tự trôi: chỉ căn khung một lần khi mở, tự về đúng khu vực Lam Thành khi đổi chế độ Bản đồ/Toàn bộ camera, đổi kích thước cửa sổ, hoặc khi bản đồ trôi ra ngoài vùng camera (trừ lúc bạn đang kéo/zoom).
- 1.6.3: danh sách Sự kiện gần đây là hộp cao cố định, cuộn bên trong, không kéo dài cột trái.

## 1.8.0

- **Hiệu năng**: chỉ hiện CPU, RAM, ổ đĩa, mạng của chính container Docker (đọc cgroup). Đã bỏ windows_exporter và agent PowerShell.
- **Kết nối Milestone**: nhập địa chỉ máy chủ (kể cả `http://IP:8081`, là cổng Web Client/Mobile, không phải API). Dashboard thử đúng địa chỉ đó trước, sau đó dò cùng máy ở các cổng 80, 443, 8080, 8443, 8081, 8082 (http và https) để tìm API Gateway, rồi ghi nhớ địa chỉ dùng được. Thông báo lỗi liệt kê từng địa chỉ đã thử. Lưu ý: cổng 8081 bản thân không có REST API, cần API Gateway chạy ở một cổng khác của cùng máy.
- **Ổ lưu trữ**: đọc từ `/recordingServers/{id}/storages`: tên, đường dẫn, dung lượng đã dùng/tổng, thời gian giữ. Mỗi camera hiện ổ lưu trữ ở mục "Đã ghi" của khung thông tin camera (nếu JSON camera không nói rõ thì lấy ổ mặc định và ghi chú "[mặc định, suy ra]"). Milestone REST không có số GB đã ghi riêng từng camera, nên Dashboard không bịa số này.
- **Đọc toàn bộ dữ liệu**: Cài đặt → Milestone → "Đọc toàn bộ dữ liệu Milestone" gọi mọi endpoint mà API Gateway có thể có (sites, recordingServers, hardware, cameras kèm chi tiết, microphones, speakers, metadata, inputEvents, outputs, nhóm thiết bị, storages, alarms toàn bộ, rules, users, roles…), phân trang đầy đủ, hiện mã trả về và số bản ghi, kèm nút tải JSON.
- 1.8.2: thêm dòng "Camera mất hình x/22 · xem" vào khối VMS Platform; ổ ghi hình hiện dạng "Ổ ghi hình F:" kèm dung lượng khi Milestone trả số liệu (nhận maxSize tính MB, usedSpace, freeSpace); Băng thông camera lấy từ bitrate cấu hình nếu Milestone trả.

## 1.9.0 (dựa trên dữ liệu thật từ Milestone của bạn)

- **Phân loại xe theo `VehicleTypeStr`** có sẵn trong alarm ANPR: TwoWheelVehicle/Scooter là xe máy; SUVMPV, Truck, PickupTruck, Van, LargeBus là ô tô; ThreeWheelVehicle, Buggy giữ riêng là "Phương tiện"; loại "Vehicle" chung chung thì đoán theo dạng biển số. Màu xe lấy từ `ColorStr`, hiện trong danh sách sự kiện.
- **Nạp lịch sử alarm** (tối đa 30.000 alarm mới nhất) khi khởi động, để số liệu hôm nay đủ và phân loại lại các sự kiện cũ.
- **Ổ lưu trữ**: Milestone chỉ trả giới hạn `maxSize` (MB) và `retainMinutes`, không trả dung lượng đã dùng. Dashboard hiện "tối đa 17,6 TB · giữ 30 ngày" cho từng ổ F:, G: và ổ mà mỗi camera ghi vào (theo `recordingStorage` trong chi tiết camera). Không có số liệu đã dùng nên không vẽ thanh phần trăm.
- **Băng thông camera**: API không có trường này, hiện "—".

## 1.10.0

- **Camera offline ổn định**: chỉ báo mất kết nối khi lỗi liên tiếp từ 3 vòng chụp trở lên và đã hơn 90 giây không có ảnh nào thành công; thành công một lần là online lại ngay. Mỗi lần chụp thử lại 2 lần, dùng 4 luồng để không làm nghẽn Recording Server. Số trên ô "Camera mất kết nối", dòng "Camera mất hình", danh sách và dải đỏ ở Sự kiện đều dùng cùng một nguồn.
- **Dung lượng ổ ghi hình thật**: `docker-compose.yml` gắn `F:/` và `G:/` (chỉ đọc) vào `/hostdrives`; Dashboard đọc đã dùng/tổng của từng ổ và hiện thanh phần trăm. Sửa chữ ổ cho đúng máy, rồi chạy `docker compose up -d` để tạo lại container.
- **Băng thông camera ≈**: ước tính từ tốc độ tăng dung lượng ổ ghi trong 15 phút gần nhất (cần ổ đã gắn, sau vài phút mới có số). Đây là số ước tính, không phải số đo từ Milestone.

## 1.11.0

- **Kiểm tra camera nhanh hơn**: chu kỳ chụp/kiểm tra mặc định 10 giây (chỉnh được từ 2 đến 600 giây ở Cài đặt → Milestone; cấu hình cũ 30 giây giữ nguyên cho tới khi bạn đổi). Mỗi lần chụp chờ tối đa 10 giây, camera đang mất chỉ thử 1 lần để vòng chụp không bị kéo dài.
- **Lưới "Toàn bộ camera"**: chọn 1 giây, 2 giây (mặc định) hoặc 5 giây mỗi hình. Khi lưới đang mở, máy chủ tự chụp nhanh theo tốc độ đã chọn (tối đa 40 giây sau lần báo cuối), đóng lưới thì trở về chu kỳ thường.
- **Xem trực tiếp**: ô chọn trong cửa sổ xem: 1 giây/hình (mặc định), 2 giây, 5 giây hoặc "Mượt" (~8 hình/giây).

## 1.12.0: trạng thái camera thật từ Milestone

- Dashboard mở kết nối **Events and State WebSocket API** (`/api/ws/events/v1`, cần XProtect 2023 R3 trở lên) bằng cùng token đăng nhập, đăng ký sự kiện camera và đọc trạng thái hiện tại (`getState`), cập nhật theo sự kiện.
- Tài liệu công khai không liệt kê mã GUID của loại trạng thái "mất kết nối", nên Dashboard **tự học**: loại trạng thái nào chỉ xuất hiện ở các camera đang lỗi ảnh liên tục (và không ở camera đang có ảnh), khớp 2 lần liên tiếp, thì được coi là "mất kết nối". Sau khi học xong, trạng thái do Milestone báo quyết định online/offline; lỗi chụp ảnh thoáng qua không làm camera bị báo offline nữa.
- Chưa học xong, hoặc WebSocket không kết nối được, Dashboard dùng cách cũ (kiểm tra chụp ảnh). Nút Chẩn đoán hiện tình trạng WebSocket, số camera có trạng thái, loại đã học và danh sách camera theo từng loại trạng thái.
- 1.12.1: Tra cứu phương tiện có thêm "Từ ngày / Tới ngày" (tính trọn ngày, giờ địa phương); các nút Hôm nay, 1, 5, 10 ngày tự điền hai ô này. Hiển thị tối đa 10.000 lượt mới nhất, tổng số lượt khớp vẫn được báo đủ.
- 1.12.2: **Co giãn màn hình**: Tự động vẽ trang ở khung ảo rộng 1600px rồi phóng/thu (0,7x đến 1,6x) cho vừa cửa sổ, nên màn hình hẹp không còn tràn (nút Đăng xuất) và màn hình 2K/4K không bị chữ nhỏ. Ô "Tự động theo màn hình" ở góc phải trên cho chọn Full HD, 2K, 4K, Ultrawide; lựa chọn được nhớ trên trình duyệt.
- 1.12.3: bỏ pop-up bên phải (sự kiện mới, đăng nhập thành công, cảnh báo mật khẩu mặc định, chưa kết nối Milestone; các cảnh báo này nằm ở nút Cảnh báo). Danh sách "Sự kiện gần đây" kéo dài hết chiều cao khối bên trái, cuộn bên trong, hiện tối đa 100 sự kiện gần nhất; camera mất kết nối (đỏ) ghim trên đầu.

- 1.12.4: chỉ bỏ pop-up sự kiện ANPR/xe; pop-up người, khói/cháy được giữ lại.

- 1.12.5: camera ON/OFFLINE chỉ dựa vào xem live qua máy chủ Milestone (ưu tiên cổng 8081, 127.0.0.1 → host.docker.internal); bỏ WebSocket khỏi quyết định (vẫn hiện trong Chẩn đoán). Offline khi lỗi ≥3 vòng và ≥60 giây.

- 1.12.6: xem trực tiếp thêm mức tối đa 20 và 25 hình/giây (ảnh gối đầu, tối đa 4 luồng khi >12 hình/giây).

- 1.12.7: Cài đặt > Bản đồ dựng lại theo mẫu: sửa tên bản đồ ngay trong bảng, cột khung bao, thanh cỡ biểu tượng camera thường (mặc định 0,7), ô phiên bản khi tải lên, Lưu máy chủ, chia sẻ bản đồ cho máy khác.

- 1.12.8: Ranh giới khu vực: vẽ bằng chuột, kéo/thêm/xóa điểm, bản đồ lớn hơn. Thêm deploy/cat-ban-do.sh (cắt bản đồ .pmtiles theo tỉnh, chạy bằng bash hoặc Git Bash/WSL trên Windows).

- 1.12.9: xem trực tiếp có các mức tối đa 20, 25, 30, 40, 50 hình/giây (trên 25: tối đa 2 luồng).

- 1.12.10: khi đang xem live có hình thì camera được tính online ngay; ngưỡng offline trở lại 90 giây.

- 1.12.11: bỏ ô Người và Khói/Cháy; 4 ô mới: Lượt phương tiện, Phương tiện (khử trùng lặp theo biển số), Ô tô, Xe máy (kèm số biển số khác nhau).

- 1.12.12: Lượt phương tiện bỏ ảnh trùng: cùng camera + cùng biển số cách nhau dưới 60 giây (biến PASS_GAP) tính một lượt; danh sách sự kiện cũng ẩn ảnh trùng.

- 1.12.13: viết lại đánh giá offline: cần đủ 3 bằng chứng (live lỗi >=4 vòng, >120 giây không ảnh, không có sự kiện AI trong 5 phút); timeout hàng loạt coi là máy chủ quá tải, không tính cho camera; camera lỗi được chờ 25 giây; khóa đăng nhập tránh lỗi đồng loạt khi token hết hạn; Chẩn đoán liệt kê ON/OFF kèm lý do từng camera.

- 1.12.14: bản đồ mượt hơn (zoom từng 1/4 mức, cuộn chuột êm, quán tính khi kéo) và giới hạn thu nhỏ tối đa khoảng 500 km theo bề ngang.

- 1.12.15: Cài đặt > Kết nối Milestone có mục "Kéo sự kiện lịch sử từ Milestone": chọn Từ ngày (mặc định 16/11/2026), kéo toàn bộ alarm từ ngày đó tới hiện tại rồi mở báo cáo đúng khoảng ngày.

- 1.12.16: xem trực tiếp chỉ còn một chế độ: luồng liên tục hiển thị thẳng bằng thẻ img, độ phân giải gốc (tối đa Full HD, nén chất lượng cao), tự bỏ khung trùng và tự giãn nhịp theo tốc độ camera; bỏ các ô chọn tốc độ cũ. Sửa lỗi hàm stopLive bị khai báo trùng làm hàm dọn phiên không chạy.

- 1.12.17: lưới toàn bộ camera xem mượt: một luồng duy nhất /api/grid/stream gửi ảnh liên tục cho cả lưới (ưu tiên camera có ảnh cũ nhất, tối đa 5 yêu cầu song song, camera lỗi thử lại sau 8 giây). Ô chọn còn 2 mức: Mượt (liên tục) và Tiết kiệm (2 giây/hình).

- 1.12.18: bỏ bản xem live độ phân giải gốc (1.12.16), trở lại ô chọn tốc độ cũ; nút "Mở Milestone Web Client" mở đúng địa chỉ Kết nối Milestone (:8081); kéo thanh ngăn để đổi kích thước 3 khung Dashboard (lưu trên trình duyệt, bấm đúp hoặc nút ↺ để đặt lại).

## 1.12.20 – Chỉnh kích thước khung bằng chuột (Quản trị)
- Nút ⇔ ở góc phải trên cùng (chỉ Quản trị thấy). Bấm để bật chế độ chỉnh: hiện thanh vàng giữa các khung, rê chuột kéo để đổi kích thước. Bấm "Mặc định" để đặt lại, "Xong" để thoát.
- Giá trị lưu theo từng trình duyệt.

## 1.12.22 – Bỏ WebRTC
- Gỡ hoàn toàn chế độ WebRTC và nút thử WebRTC. Khung xem camera trở lại luồng ảnh liên tục (mặc định "Mượt").

## 1.12.23 – Xem trực tiếp luôn có hình
- Mở camera: hiện ngay ảnh mới nhất trong lúc chờ luồng liên tục.
- Nếu luồng liên tục 7 giây không ra khung hình nào thì tự chuyển sang ảnh làm mới liên tục (không chờ 1 giây mỗi hình).
- Vẽ hình theo nhịp màn hình (requestAnimationFrame) thay cho đồng hồ 40 ms.

## 1.12.24 – Tự thu nhỏ chữ và biểu tượng theo cỡ cửa sổ
- Cỡ chữ và biểu tượng tự co theo bề rộng cửa sổ (chuẩn 1600 px, nhỏ nhất 70%), kể cả khi Windows phóng 125%/150%. Nút Đăng xuất không còn xuống dòng.

## 1.12.25 – Thông tin máy chủ Milestone ở góc lưới camera
- Chế độ "Toàn bộ camera": ô góc phải trên (Milestone, tên máy, camera x/y, băng thông, % ổ ghi) bấm được, mở bảng "Máy chủ Milestone": thông tin máy ghi hình, ổ ghi hình (đã dùng/còn trống/tổng) và luồng từng camera (codec, độ phân giải, hình/giây, bitrate, luồng ghi/live) đọc từ cấu hình trên Milestone.
- Chưa lấy được qua API: băng thông từng camera, dung lượng đã ghi từng camera, tài khoản chạy dịch vụ, CPU/RAM máy chủ.

## 1.12.26 – Giao diện điện thoại
- Màn hình hẹp (dưới 768 px, hoặc điện thoại xoay ngang) tự chuyển sang giao diện điện thoại: thanh điều hướng dưới đáy gồm Camera (lưới 2 cột), Bản đồ, Sự kiện, Chức năng; cửa sổ xem camera và các bảng mở toàn màn hình; không còn thu nhỏ cả trang.
- Cài lên màn hình chính như một ứng dụng (PWA): Android Chrome chọn "Cài đặt ứng dụng" hoặc "Thêm vào màn hình chính"; iPhone Safari chọn Chia sẻ > "Thêm vào MH chính". Cần địa chỉ HTTPS (Cloudflare Tunnel, Caddy...) hoặc truy cập qua mạng LAN bình thường (khi đó chỉ thêm lối tắt, không có chế độ ứng dụng đầy đủ trên Android).
- Từ điện thoại ngoài mạng nội bộ: dùng HTTPS qua Cloudflare Tunnel hoặc VPN, đặt COOKIE_SECURE=1.

## 1.12.27 – Tải ảnh nhanh hơn, ảnh biển số
- Ảnh sự kiện: máy chủ tạo ảnh thu nhỏ (160/320/640 px) một lần rồi dùng lại; danh sách và ô nhỏ chỉ tải ảnh nhỏ (khoảng 7 KB thay vì vài MB). Ảnh sự kiện được trình duyệt giữ lại 1 năm (không đổi nên không tải lại). Cần Pillow (đã thêm vào requirements.txt, build lại image: `docker compose up -d --build`).
- Trang chính nén gzip (khoảng 375 KB xuống 90 KB) và dùng ETag; JSON (sự kiện, camera, báo cáo) nén gzip; luồng hình, ảnh và tải về không nén.
- Tra cứu biển số: khung "ẢNH BIỂN SỐ" ngay dưới ảnh toàn cảnh. Milestone không gửi ảnh cận biển số kèm sự kiện (SnapshotNum:2 nằm trong camera), nên bấm "Chọn vùng biển số", khoanh vùng biển số trên ảnh toàn cảnh, máy chủ cắt, phóng lên và lưu cho sự kiện đó. Chỉ Vận hành/Quản trị được cắt hoặc xóa.

## 1.12.28 – Ảnh biển số lấy từ ảnh kèm cảnh báo ANPR của Milestone
- Theo tài liệu Alarms API của Milestone có `GET /alarms/{id}/snapshots` (ảnh kèm cảnh báo, nội dung base64 nếu Milestone lưu trong cơ sở dữ liệu cảnh báo). Tra cứu biển số thử gọi đường này: nếu có từ 2 ảnh trở lên và có ảnh nhỏ hơn hẳn (diện tích nhỏ hơn từ 3 lần) thì hiện ảnh đó làm ảnh biển số; luôn có nút chọn từng ảnh kèm theo.
- Thứ tự ưu tiên: ảnh cắt tay đã lưu, rồi ảnh kèm cảnh báo, rồi chọn vùng bằng chuột.
- Dòng ghi chú dưới khung cho biết Milestone trả gì (số ảnh, HTTP lỗi, hoặc chỉ có đường dẫn không có nội dung ảnh).

## 1.12.29 – Ảnh sự kiện cập nhật nhanh, giảm tải
- Sự kiện vừa xảy ra (dưới 20 giây): chụp trực tiếp ngay (khoảng 0,3 giây) thay vì chờ bản ghi (trước đây có thể chờ 8 đến 16 giây). Sự kiện cũ vẫn lấy đúng thời điểm từ bản ghi.
- Trình duyệt: tải ảnh sự kiện theo hàng đợi (6 ảnh cùng lúc, mới nhất trước); ảnh lấy từ bản ghi (nặng với Milestone) tối đa 2 ảnh cùng lúc; ảnh sự kiện mới chưa có thì tự thử lại sau 5 giây (tối đa 6 lần).
- Máy chủ: giới hạn 3 yêu cầu ảnh bản ghi và 2 tác vụ tạo ảnh thu nhỏ cùng lúc để không làm nghẽn Milestone và CPU; ô Milestone ở góc lưới không còn tự đọc cấu hình luồng (chỉ đọc khi mở bảng, 2 luồng thay vì 4).

## 1.12.30 – Lỗi 500 khi đăng nhập
- Ghi nhật ký đăng nhập lỗi không còn làm hỏng đăng nhập (CSDL cũ có bảng `log` khác cấu trúc).
- Mọi lỗi 500 giờ in đầy đủ nguyên nhân ra `docker compose logs` và trả về dòng "Lỗi máy chủ: <loại lỗi>" để hiện ngay trên màn hình.

## 1.12.31 – Giới hạn dung lượng ổ đĩa
- Ảnh sự kiện thu về tối đa 1600 px, JPEG chất lượng 78 (nhỏ hơn 3 đến 6 lần).
- Tự xóa ảnh quá `SHOT_KEEP_DAYS` ngày (mặc định 14, trước đây 30) và xóa ảnh cũ nhất khi tổng vượt `SHOT_MAX_MB` (mặc định 4096). Tính cả ảnh thu nhỏ, ảnh cắt biển số, ảnh alarm.
- Log của container giới hạn 3 file x 10 MB.
- Thu hồi dung lượng WSL: file ổ ảo của Docker chỉ phình ra, không tự co lại. Xem hướng dẫn trong phần trả lời.

## 1.12.32 – Ảnh sự kiện lấy từ alarm Milestone, lưu nhỏ gọn
- Với mỗi sự kiện, ưu tiên lấy ảnh đính kèm alarm (`GET /alarms/{id}/snapshots`): ảnh lớn nhất là toàn cảnh, ảnh nhỏ hơn một nửa là ảnh cận biển số và tự điền vào khối "ẢNH BIỂN SỐ". Không có ảnh đính kèm thì chụp trực tiếp (sự kiện dưới 20 giây) hoặc lấy từ bản ghi như trước.
- Ảnh lưu thu về 1280 px, JPEG chất lượng 72; ảnh alarm đọc theo yêu cầu cũng được thu nhỏ.

## 1.12.33 – Mọi alarm đều lấy ảnh từ Milestone
- Nguyên tắc: CamDash chỉ là Dashboard ANPR/alarm, dữ liệu và ảnh đều lấy từ Milestone. Mọi alarm (kể cả biển số "Unknown", Vehicle_Detected) đều đọc ảnh đính kèm alarm. Chỉ sự kiện có biển số hoặc xe mới có thêm phương án dự phòng chụp trực tiếp / lấy từ bản ghi.

## 1.12.34 – Không phình ổ đĩa: ảnh toàn cảnh lấy lại từ Milestone khi cần
- Lưu lâu dài chỉ ảnh thu nhỏ (160 và 320 px, khoảng 20 KB mỗi sự kiện) và ảnh biển số; ảnh toàn cảnh 1280 px chỉ giữ 3 ngày.
- Ảnh toàn cảnh đã bị dọn sẽ tự lấy lại từ ảnh đính kèm alarm trong Milestone khi bấm xem (ảnh alarm nằm trong CSDL Milestone, không phụ thuộc thời gian lưu bản ghi).
- Mỗi nhóm có hạn ngày và trần dung lượng riêng, vượt trần thì xóa ảnh cũ nhất: toàn cảnh 3 ngày / 1024 MB (`SHOT_KEEP_DAYS`, `SHOT_MAX_MB`), thu nhỏ 30 ngày / 1024 MB (`THUMB_KEEP_DAYS`, `THUMB_MAX_MB`), biển số 30 ngày / 256 MB (`PLATE_KEEP_DAYS`, `PLATE_MAX_MB`), ảnh alarm đọc theo yêu cầu 256 MB. Tổng tối đa khoảng 2,5 GB bất kể số sự kiện.

## 1.12.35 – Giữ ảnh 30 ngày
- Mặc định giữ ảnh toàn cảnh 30 ngày (`SHOT_KEEP_DAYS=30`) với trần an toàn 8192 MB (`SHOT_MAX_MB`). Tổng tối đa khoảng 10 GB. Ổ nhỏ thì hạ `SHOT_MAX_MB` trong `.env`.

## 1.12.36 – Chỉnh theo lưu lượng thực tế (khoảng 26 đến 32 nghìn lượt xe mỗi ngày)
- Chỉ sự kiện đọc được biển số (khoảng 13 nghìn mỗi ngày) mới lưu sẵn ảnh thu nhỏ 320 px (khoảng 10 KB) và ảnh biển số, giữ 30 ngày.
- Các sự kiện còn lại (Unknown, chỉ phát hiện xe): không lưu gì, khi có người xem mới lấy ảnh từ Milestone và lưu tạm.
- Ảnh toàn cảnh chỉ là bộ nhớ đệm khi xem (3 ngày, tối đa 2048 MB). Trần: thu nhỏ 4096 MB, biển số 1024 MB, ảnh alarm 256 MB. Tổng tối đa khoảng 7,5 GB.

## 1.12.38
- Thẻ đỏ "Camera mất tín hiệu" trong Sự kiện gần đây hiện thêm lý do máy chủ đưa ra.

## 1.12.39
- Thêm chỉ mục theo thời gian cho bảng sự kiện: số liệu "hôm nay" (lượt phương tiện, ô tô, xe máy) và việc dọn dữ liệu 90 ngày nhanh hơn nhiều khi bảng có hàng triệu dòng (thử 1,2 triệu dòng: 0,32 giây xuống 0,04 giây).

## 1.12.40 – Tự động đăng nhập
- Phiên đăng nhập luôn giữ 30 ngày (đổi bằng biến `SESSION_DAYS`), không còn phụ thuộc ô "ghi nhớ" (trước đây không tick chỉ giữ 12 giờ). Mỗi lần mở trang hoặc dùng, phiên và cookie được gia hạn thêm 30 ngày.

## 1.12.42
- Trang chẩn đoán trạng thái camera: `/api/diag/cams` (mở trong trình duyệt đang đăng nhập, từ Vận hành trở lên). Hiện từng camera: online hay offline, lý do, số lần lỗi, giây từ ảnh cuối, giây từ sự kiện cuối, trạng thái WebSocket, lỗi cuối; và vòng kiểm tra ảnh có đang chạy không.

## 1.12.43 – Nhập tọa độ camera trên Dashboard
- Bỏ chức năng lấy GPS từ Milestone và ghi GPS lên Milestone (các nút và API `/api/gps/*`).
- Khung sửa vị trí camera có hai ô nhập vĩ độ và kinh độ: gõ tay (chấp nhận dấu phẩy thập phân) hoặc dán cả cặp "vĩ độ, kinh độ" (copy từ Google Maps) vào ô vĩ độ. Camera chuyển ngay tới tọa độ trên bản đồ, kéo biểu tượng camera hoặc thanh trượt thì ô tự cập nhật theo, bấm Lưu để giữ lại. Tọa độ sai khoảng cho phép được báo đỏ và không áp dụng.

## 1.12.44 – Trả lại cách đánh giá camera offline như trước 1.12.37
- Bỏ đếm riêng lỗi hết thời gian chờ (12 lần) và bỏ việc coi camera là trực tuyến khi WebSocket báo kết nối. Mọi lỗi lấy ảnh lại tính như cũ: lỗi liên tiếp 4 vòng, quá 120 giây không có ảnh và không có sự kiện trong 5 phút thì báo mất kết nối.
- Giữ lại phần hiển thị lý do trong khung camera, thẻ đỏ sự kiện và trang chẩn đoán `/api/diag/cams`.

## 1.12.45 – Sửa "Phản hồi không chứa ảnh JPEG" làm camera bị báo mất
- Nguyên nhân (từ trang chẩn đoán): với một số camera, Milestone trả HTTP 200 nhưng không có ảnh khi yêu cầu cỡ 640x360. Nay thử lần lượt 640x360, 1280x720, rồi không đổi cỡ; nhớ kiểu nào chạy cho từng camera; ảnh lớn được thu nhỏ về 640 px. Camera lỗi hẳn chỉ thử đủ ba kiểu mỗi 60 giây.
- Lỗi hiện kèm kiểu yêu cầu, mã HTTP và vài byte đầu của phản hồi để biết Milestone trả gì.
- Sự kiện có giờ ở tương lai (đồng hồ camera lệch) không còn được tính là bằng chứng camera còn sống.

## 1.12.46 – Camera Hikvision ANPR "chưa có khung hình" (frameDateTime 0001-01-01)
- Từ trang chẩn đoán: với 7 camera, Milestone trả HTTP 200 nhưng `{"result":{"frameDateTime":"0001-01-01..."}}` (chưa có khung hình trực tiếp), không có ảnh.
- `grab` nay: (1) gặp phản hồi này thì chờ 0,8 giây rồi 1,6 giây và hỏi lại (tối đa 3 lần); (2) thử thêm cỡ 1280x720 và không đổi cỡ; (3) vẫn không có thì lấy khung hình vừa ghi (JpegGet lùi 3 giây, thu về 640 px). Camera đang ghi hình thì có ảnh và được coi là còn kết nối.
- Camera chỉ lấy được từ bản ghi: 30 giây mới hỏi lại luồng trực tiếp một lần; tối đa 2 yêu cầu bản ghi cùng lúc; ảnh bản ghi nhớ 4 giây.
- Trang `/api/diag/cams` có thêm `nguonAnh` (trực tiếp hoặc bản ghi).

## 1.12.47
- Camera chưa có khung hình trực tiếp: chờ 1, 2, 3 giây giữa các lần hỏi lại (tối đa 4 lần) vì luồng Hikvision cần thời gian khởi động khi chưa ai xem.
- Trình duyệt làm mới trạng thái camera mỗi 10 giây (trước đây 30 giây).

## 1.12.48 – Camera AI: đánh giá online/offline bằng thử cổng HTTP 82
- Camera AI (Hikvision gắn thẳng vào Milestone, có địa chỉ IP riêng) được thử kết nối TCP tới cổng HTTP (mặc định 82, đổi bằng biến `AI_PROBE_PORT`) mỗi 15 giây. Phản hồi là online; không phản hồi 3 lần liên tiếp (khoảng 45 giây) mới báo offline; nếu cổng không phản hồi nhưng vẫn có ảnh trong 90 giây gần nhất thì vẫn online.
- Camera trên đầu ghi (Dahua NVR) và các camera không có địa chỉ IP riêng giữ cách đánh giá theo Milestone (ảnh trực tiếp, ảnh bản ghi).
- `/api/diag/cams` thêm `ai`, `diaChi`, `thuCong` (kết quả thử cổng).
- Thử cổng bằng TCP; không dùng ping ICMP vì container không có lệnh ping.

## 1.12.49
- Các khung không còn phóng to/thu nhỏ khi rê chuột vào (bỏ hiệu ứng scale ở marker camera trên bản đồ và icon thẻ thống kê).
- Thanh kéo đổi kích thước khung chỉ xuất hiện/hoạt động sau khi bấm nút ⇔ (Quản trị); bấm "Xong" để tắt.

## 1.12.50
- Dọn dẹp ảnh (mỗi giờ) chạy luồng riêng, không còn chặn việc nhận cảnh báo/sự kiện mới từ Milestone.
- `/api/diag/cams` thêm: `giayTuLanDocSuKienCuoi`, `suKienMsg`, `canhBaoMoiSeq` để biết vòng đọc sự kiện còn chạy không.

## 1.12.51
- Camera lệch đồng hồ (giờ sự kiện ở tương lai, vd. 23:26 khi thực tế 21:18): hệ thống tự học độ lệch từng camera từ các sự kiện mới và trừ đi khi lưu/hiển thị; sự kiện đã lưu có mốc ở tương lai cũng được sửa lại. Nên chỉnh NTP trên camera để khắc phục tận gốc.

## 1.12.52
- Sau khi camera đã chỉnh đúng giờ, các sự kiện cũ có giờ ở tương lai được tự dời về giờ thật khi khởi động (độ lệch tính theo từng camera). Có thể chạy tay: `POST /api/events/fixtime` (quản trị).

## 1.12.53
- Sự kiện ANPR/alarm từ Milestone lên Dashboard ngay khi đọc được: vòng đọc sự kiện chạy luồng riêng (1 giây/lần), không chờ đồng bộ camera hay dọn dẹp; việc tải ảnh thu nhỏ/ảnh biển số chuyển xuống luồng nền (trước đây có thể chậm vài chục giây khi Milestone trả snapshot chậm).

## 1.12.54
- Xóa các sự kiện có giờ ở tương lai (camera từng sai đồng hồ) khi khởi động; có thể chạy tay `POST /api/events/fixtime` (quản trị). Danh sách sự kiện luôn ẩn mục có giờ > hiện tại + 2 phút.
- Sự kiện mới nếu camera vẫn gửi giờ tương lai thì được đóng dấu giờ nhận, không còn nằm trên cùng.

## 1.12.55
- Sửa sự kiện mới không lên: alarm của camera từng sai giờ (giờ tương lai) nằm đầu danh sách Milestone và đẩy sự kiện thật ra khỏi trang đầu. Nay đọc tiếp các trang sau cho tới khi đủ ~100 alarm hợp lệ, bỏ alarm có giờ tương lai (không lưu, không đóng dấu lại).
- Chỉ đẩy realtime sự kiện trong 15 phút gần nhất; tắt cơ chế tự học độ lệch giờ (camera đã chỉnh đúng giờ).
- `/api/ms/status` (trường events) ghi số alarm bị bỏ.

## 1.12.56 — kiểm tra camera trên đầu ghi Dahua
- Camera AI: vẫn kiểm tra cổng 82 như bản 1.12.48.
- Camera trên đầu ghi Dahua: nếu đặt `NVR_HOSTS="IP|tài_khoản|mật_khẩu"` (file `.env` cạnh docker-compose.yml), hệ thống hỏi trực tiếp đầu ghi mỗi 15 giây (trạng thái từng kênh + IP camera trong đầu ghi, thử kết nối tới IP đó). Ghép kênh với camera Milestone theo địa chỉ đầu ghi và số kênh.
- Xem kết quả: `/api/diag/nvr` (quản trị). Không đặt NVR_HOSTS thì dùng cách cũ.

