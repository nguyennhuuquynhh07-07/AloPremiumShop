# Báo Cáo Kiểm Toán Kỹ Thuật, Lỗi & Rủi Ro — AloPremiumShop

> **Thời điểm kiểm toán:** `2026-12-29 16:17+07:00`  
> **Nguyên tắc:** Tách biệt rõ những vấn đề **đã xác minh trực tiếp trong mã nguồn/dữ liệu** với các phần **chưa thể kiểm tra trực tiếp** (server ngoài sandbox, dữ liệu production thật).

---

## 1. Phân Loại Đã Xác Minh vs Chưa Xác Minh

### Đã xác minh trực tiếp trong mã nguồn & dữ liệu local
- Toàn bộ cấu trúc mã nguồn trong `PremiumStores-main` (Web, Telegram Bot, Zalo Bot, Admin Center, CTV2, `pg_sync.py`, tích hợp `locket.2707226.xyz` & `locket.jayteam.click`, `thueapibank.vn`).
- Snapshot JSON tại `data/` lúc `2026-12-29 16:17+07:00`: `orders.json` có **46 đơn** (`41 done`, `5 pending`; không có đơn trùng `order_id`), `prices.json` và `codes.json` local đang `{}`.
- Toàn bộ **71/71 endpoint Admin POST sau đăng nhập** trong `web_server.py` (54/54) và `admin_api.py` (17/17) đều kiểm tra `require_csrf=True` và `_require_permission(...)` (2 nhánh còn lại là `/api/admin/login` cấp phiên).
- Biên dịch cú pháp 15 file Python + 6 bộ test/smoke cục bộ (`task-8878`) chạy sạch ở trạng thái hiện tại.
- Thư mục `C:\Users\nguye\Downloads\Free\promo-web` là bộ web tĩnh Next.js/Node.js độc lập; phần assets/hướng dẫn 15 bước/`Free.mobileconfig` đã được sao chép và dùng trong `PremiumStores-main`.

### Chưa xác minh trực tiếp (Giới hạn phạm vi)
- **Thư mục `C:\Users\nguye\Downloads\Mobileconfig free`:** Bị chặn truy cập (`Access is denied` ngoài workspace sandbox) nên chưa kiểm tra được cấu trúc `server/src` (`server.js`, `dns-wire.js`, `mobileconfig.js`, `security.js`, `upstream.js`, `/dns-query`, rate limit DNS riêng).
- **Trạng thái máy chủ đang chạy (Production):** Không gọi API thật hay truy cập Render Dashboard, Supabase/Neon PostgreSQL runtime, hoặc Cloudflare account; chỉ đối chiếu cấu hình trong repo (`render.yaml`, `Dockerfile`, `.env.example`, `pg_sync.py`).
- **Luồng live bên ngoài:** Webhook Zalo (`zalo_bot.py`), API ThueAPIBank live, API `locket.2707226.xyz` / `locket.jayteam.click` live và CTV2 end-to-end HTTP test (hiện chưa có file test riêng cho `/api/ctv2/*` và `/api/zalo_webhook`).

---

## 2. Danh Sách Lỗi, Thiếu Hụt & Rủi Ro (Theo Mức Độ Ưu Tiên)

### 🔴 Ưu tiên P0 — Khẩn cấp (Ảnh hưởng dữ liệu, bảo mật hoặc pháp lý/niềm tin)

1. **Rủi ro mất dữ liệu trên Render Free nếu chưa bật `DATABASE_URL` hoặc Disk (`/var/data`)**
   - *Bằng chứng:* `render.yaml:9-19` hiện đang đặt `DATA_DIR=data` và **comment toàn bộ block `disk: mountPath: /var/data`**. `config.py:953-965` chỉ dùng `/var/data` khi được mount hoặc `DATA_DIR` được gán, và `pg_sync.py` chỉ chạy khi `DATABASE_URL`/`POSTGRES_URL`/`SUPABASE_DB_URL` được thiết lập.
   - *Tác động:* Nếu `DATABASE_URL` trên Render bị thiếu hoặc mất kết nối lúc bootstrap, mỗi lần Render Free restart / deploy lại container sẽ quay về dữ liệu snapshot trong Git (`46` đơn cũ trong `data/orders.json`), làm mất đơn mới, mất `used_transactions.json` và reset bộ đếm `ALO<N>`.
   - *Hướng xử lý:* Xác minh trực tiếp biến `DATABASE_URL` (hoặc nâng Render Starter bật Persistent Disk `/var/data`) đang hoạt động ổn định và định kỳ kiểm tra tab **Database -> Postgres Sync** trong `/admin`.

2. **Rủi ro bảo mật chứng chỉ Root CA trên gói `Free.mobileconfig` & phụ thuộc tuyệt đối vào Proxy/DNS bên thứ ba**
   - *Bằng chứng:* `Free.mobileconfig` trong gốc repo chứa payload `com.apple.security.root.locketgold` (`PayloadDisplayName: LocketGold CA`, `LocketGold Root CA`) kèm `ServerURL: https://freelocket.2707226.xyz/dns-query` chuyển hướng `api.revenuecat.com`, `revenuecat.com`, `firebaseremoteconfig...`. Tài liệu `README.md:9-23` cũng ghi rõ cơ chế Client-Side MITM Proxy qua DNS-over-HTTPS, **không phải** thuê bao chính chủ từ Apple/Locket/Spotify.
   - *Tác động:* (a) Nếu người dùng cài chứng chỉ Root CA lạ và bật toàn quyền tin cậy trên iPhone chứa app ngân hàng/dữ liệu nhạy cảm, về lý thuyết proxy giữ khóa CA có khả năng giải mã lưu lượng tới các tên miền bị khớp; (b) Nếu máy chủ `2707226.xyz` / `jayteam.click` sập, đổi chính sách hoặc Locket cập nhật chống spoofing/certificate pinning, khách hàng sẽ mất VIP hàng loạt.
   - *Hướng xử lý:* Minh bạch phạm vi hỗ trợ với khách (gói trả phí DNS V2 tách biệt hoàn toàn khỏi `Free.mobileconfig` cũ), không dùng chung chứng chỉ Root CA cho các tên miền ngoài dịch vụ, và luôn có chính sách bảo hành/hoàn tiền rõ ràng.

3. **`database_adapter.py` không còn sử dụng (thay thế bằng `pg_sync.py`); `.env.example` & `README.md` đã được cập nhật**
   - *Tình trạng:* `database_adapter.py` và code SePay không tồn tại trong dự án (đã thay thế hoàn toàn bởi `pg_sync.py` và `thueapibank.vn`). Đã xóa `SEPAY_API_TOKEN` khỏi `.env.example`, thay bằng `THUEAPIBANK_TOKEN` / `THUEAPIBANK_API_URL`, đồng thời cập nhật lại `README.md` đúng với kiến trúc v2.0.

---

### 🟠 Ưu tiên P1 — Quan trọng (Tính ổn định, kiểm thử, đồng bộ đa kênh)

4. **Đã bổ sung thư mục `tests/` & GitHub Actions CI (`ci.yml`) vào repo**
   - *Tình trạng:* Đã đưa bộ test cục bộ an toàn vào `tests/` (`test_web_routes.py`, `test_momo_and_orders.py`, `test_ctv_and_uid_apps.py`, `test_ctv2_jayteam_zalo.py`, chạy 12/12 test OK) và cấu hình `.github/workflows/ci.yml`.
   - *Lưu ý còn lại:* Các luồng phụ thuộc bên ngoài (API live `2707226.xyz`, `jayteam.click`, `thueapibank.vn`, Zalo webhook thật) trong test vẫn chạy qua mock để đảm bảo an toàn dữ liệu.

5. **Test live với CTV2 / JayTeam / Zalo Bot**
   - *Tình trạng:* Đã bổ sung unit/integration test cục bộ cho `/ctv2`, `/api/create_jayteam_order` và `/api/zalo_webhook` trong `tests/test_ctv2_jayteam_zalo.py` (dùng mock cho kết nối ngoài).

6. **Chênh lệch kênh bán hàng: Gói JayTeam (`jayteam_ext`, 10 App & Android APK) chưa có trên Telegram Bot**
   - *Bằng chứng:* `keyboards.py:13-65` chỉ mở mua `locket`, `all_in_one`, `spotify`, `locket_spotify`, `meitu`, `youtube` trên hệ `2707226.xyz`, chưa có nút/hội thoại đặt `jayteam_ext` hay Android APK.
   - *Tác động:* Khách nhắn qua Telegram Bot muốn mua Locket Android APK hoặc gói 10 app JayTeam phải chuyển ngược ra Website.

7. **`README.md` đã được cập nhật cho kiến trúc v2.0**
   - *Tình trạng:* Đã loại bỏ thông tin cũ về IP proxy v1 và bổ sung hướng dẫn cài đặt, biến môi trường và lệnh chạy `tests/`.

---

### 🟡 Ưu tiên P2 — Cải thiện (Tối ưu cấu trúc, dọn mã thừa, đồng bộ UI)

8. **File mã nguồn quá lớn (`monolith` trong từng file) gây khó bảo trì**
   - *Bằng chứng:* `admin.html` dài `847 KB`, `index.html` dài `808 KB` (~11.742 dòng), `web_server.py` dài `460 KB` (~8.777 dòng), `order_service.py` dài `210 KB` (~4.401 dòng), `database.py` dài `168 KB` (~3.900 dòng).
   - *Hướng xử lý:* Tách dần router công khai, router CTV2, router JayTeam khỏi `web_server.py` và tách CSS/JS inline trong `index.html` / `admin.html` ra file tĩnh có version hash.

9. **Tàn dư cấu hình & giá cũ chưa dọn dẹp hoàn toàn**
   - *Bằng chứng:*
     - `config.py:127-135` vẫn giữ sản phẩm `locket_ai` (`VIP_ALLINONE` 250K) dù đã bị lọc ẩn ở `web_server.py:2607`.
     - `config.py:409-435` giữ `capcut` trong `VIP_INFO_PACKAGES` dù không bán trên Web/Bot.
     - `config.py:278-295` giữ giá `wink` `49K/90K/189K` trong `LOCKET_BUNDLE_PLANS` dù thực tế `wink` được cấu hình tặng `0đ` kèm Locket/bundle.
     - `data/stats.json` giữ giá trị `0` (không còn là nguồn thống kê chính, dễ gây hiểu lầm khi kiểm tra nhanh).

10. **Điểm chưa đồng nhất nhận diện thương hiệu trên file & tài sản cũ**
    - *Bằng chứng:* `render.yaml` vẫn đặt tên service `locket-gold-bot`; `admin_security.py:86` đặt `bot_username` fallback `@AloPremiumShop_Bot`; tên biến/badge trong `index.html` vẫn trộn lẫn `Locket Gold` (`92` lần) và `AloPremium` (`42` lần), chưa đồng bộ hoàn toàn sang tên thương hiệu thống nhất `AloPremium.Shop` / `AloPremiumShop`.

11. **Vấn đề kiểm tra `Mobileconfig free`**
    - *Hướng xử lý:* Nếu cần audit sâu mã nguồn Node.js DNS server (`C:\Users\nguye\Downloads\Mobileconfig free`), cần thêm thư mục này vào Active Workspace hoặc copy phần mã nguồn cần kiểm tra vào workspace trước khi rà soát.

---

## 3. Thứ Tự Khuyến Nghị Thực Hiện

1. **Bước 1 (Ngay lập tức — Vận hành & An toàn dữ liệu):** Xác nhận trạng thái `DATABASE_URL` (PostgreSQL Cloud) và biến môi trường `.env` trên Render (bỏ nhầm lẫn `SEPAY_API_TOKEN` -> dùng `THUEAPIBANK_TOKEN`), chạy thử 1 lượt backup ZIP tải về máy từ `/admin`.
2. **Bước 2 (Ngắn hạn — Chất lượng & Bảo mật code):** Chuyển 6 file test vào thư mục `tests/` của repo + bổ sung test cho `/api/ctv2/*`, `/api/create_jayteam_order`, `/api/zalo_webhook`; cập nhật `.env.example` và `README.md` đúng với kiến trúc v2 hiện tại.
3. **Bước 3 (Trung hạn — Dọn dẹp & Hoàn thiện sản phẩm):** Dọn mã chết (`locket_ai`, `capcut` nếu không bán), mở luồng JayTeam trên Telegram Bot nếu cần bán chéo, và cấp quyền đọc `C:\Users\nguye\Downloads\Mobileconfig free` để audit nốt phần DNS server riêng.
