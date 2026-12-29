# AloPremium.Shop — Hệ Thống Bán Gói VIP & Cấp Cấu Hình DNS Tự Động 24/7

> **Website chính thức:** `https://alopremium.shop`  
> **Cổng Đại Lý CTV2:** `https://alopremium.shop/ctv2`  
> **Trang Quản Trị Admin:** `https://alopremium.shop/admin`  
> **Tài liệu kiểm kê & kiến trúc chi tiết:** [docs/ALO_PREMIUM_SHOP_OVERVIEW.md](docs/ALO_PREMIUM_SHOP_OVERVIEW.md)

---

## 1. Tổng Quan Kiến Trúc

`AloPremium.Shop` vận hành đồng bộ trong một tiến trình Python (`python bot.py`), kết hợp 6 phân hệ:

1. **Website Storefront & Studio (`index.html`, `huong-dan.html`, `web_server.py`):**
   - Bán các gói **Locket Gold VIP**, **Spotify Premium**, **Combo Duo VIP**, **ALL IN ONE** (tự chọn đa ứng dụng + giảm combo 8%–15%), **Meitu VIP / YouTube Premium** (kèm **Wink VIP 0đ**), gói mở rộng **JayTeam API v2.0** (iOS 10 App & Locket Android APK), nạp lượt **AI Filter / Caption VIP** và gói **Locket Gold Free (`Free.mobileconfig`)**.
   - Hỗ trợ Clean URL routing (`/`, `/combo-vip`, `/tinh-nang`, `/tra-cuu`, `/cai-dat`, `/nhom-zalo`, `/goi-free`, `/huong-dan`).
   - Tích hợp **VietQR Ngân hàng** + **MoMo/ZaloPay số tiền lẻ duy nhất** (`momo_exact_amount`), mã đơn nháp `TMP...` chỉ thăng hạng tuần tự `ALO<N>` khi đã thanh toán.
   - Studio tùy biến **Khung Widget**, **Caption** (446+ SF Symbols) & **Bộ lọc màu 3D LUT**.
2. **Telegram Bot (`bot.py`, `handlers/user_handlers.py`, `handlers/admin_handlers.py`, `keyboards.py`):**
   - Mua gói trực tiếp qua hội thoại, kiểm tra trạng thái VIP/UID, tải hồ sơ DNS V2, reset IP Spotify, nhận thông báo đơn mới và duyệt nhanh 1 chạm (bao gồm cảnh báo giao dịch MoMo/ZaloPay thiếu mã).
3. **Zalo Bot Webhook (`zalo_bot.py`, `POST /api/zalo_webhook`):**
   - Hỗ trợ chat 1-1 và Nhóm Zalo với bộ lệnh nhanh (`/1`..`/7`, `/check`, `/dns`, `/mua`, `/free`).
4. **Cổng CTV Cấp 2 (`/ctv2`, `ctv2.html`):**
   - Tài khoản & mã đăng nhập riêng cho CTV2, trừ số dư/lượt nội bộ, áp mã giảm CTV2 và kích hoạt gói JayTeam.
5. **Admin Control Center (`/admin`, `admin.html`, `admin_api.py`, `admin_security.py`):**
   - Phân quyền RBAC 3 cấp (`SUPER_ADMIN`, `ADMIN`, `STAFF`), xác thực HMAC session 8 giờ, kiểm tra `X-CSRF-Token`, audit logs, quản lý giá & Khu Vực Sale, đối soát AutoBank, thống kê & biểu đồ tăng trưởng CTV, chỉnh App mặc định toàn shop (`scope=all`), backup/restore ZIP.
6. **Lưu Trữ & Đồng Bộ PostgreSQL Cloud (`database.py`, `pg_sync.py`):**
   - Lưu JSON nguyên tử trong `DATA_DIR` (`data/` hoặc `/var/data`), tự động đồng bộ 2 chiều sang PostgreSQL (`ap_kv_store`, `ap_media_store`) qua `DATABASE_URL` để chống mất dữ liệu khi restart trên Render Free.

---

## 2. Cơ Chế Thanh Toán & Giao Hàng Tự Động

- **AutoBank (`order_service.py`):** Quét sao kê ACB/TPBank định kỳ qua **ThueAPIBank.vn** (`THUEAPIBANK_TOKEN` & `THUEAPIBANK_API_URL`), tự động khớp theo mã đơn (`ALO<N>`, `TMP...`) hoặc số tiền lẻ MoMo (`momo_exact_amount`), chống xử lý trùng qua `used_transactions.json` và tự hủy đơn quá hạn 20 phút.
- **Giao hàng API CTV Chính (`api_client.py` → `locket.2707226.xyz`):** Gọi `POST /api/uid/resolve` → `POST /api/uid/create` (truyền đủ `uidString` và `username`) → nhận link DNS V2 (`https://doh.2707226.xyz/combo-profile/<token>`) → đồng bộ bật/tắt App qua `POST /api/uid/apps`.
- **Giao hàng Partner JayTeam (`jayteam_client.py` → `locket.jayteam.click`):** Gọi `POST /api/v1/activate` trả về link DNS iOS hoặc `apk_download_url` cho Locket Android, hỗ trợ chuyển đổi/nâng cấp khách cũ từ `2707226.xyz`.

---

## 3. Lưu Ý Về Cơ Chế DNS & Bảo Mật Thiết Bị

- Các gói kích hoạt qua `.mobileconfig` sử dụng **DNS-over-HTTPS** để định tuyến các domain cấu hình (như `api.revenuecat.com`, `spclient.wg.spotify.com`...) qua máy chủ dịch vụ — **không phải** mua thuê bao trực tiếp từ App Store/Locket/Spotify.
- Riêng hồ sơ miễn phí `Free.mobileconfig` yêu cầu cài và bật tin cậy chứng chỉ Root CA (`LocketGold Root CA`); tính ổn định của dịch vụ phụ thuộc vào máy chủ DNS/Proxy tương ứng.

---

## 4. Cài Đặt & Chạy Cục Bộ

### Bước 1: Tạo file `.env`
Sao chép `.env.example` thành `.env` và điền thông tin thật của bạn (**tuyệt đối không commit `.env`**):
```bash
cp .env.example .env
```

### Bước 2: Cài thư viện & Khởi chạy
```bash
pip install -r requirements.txt
python bot.py
```
*(Trên Windows có thể chạy `run_bot.bat`. Web server chạy mặc định trên cổng `$PORT` hoặc `8080`).*

---

## 5. Kiểm Thử Tự Động (`tests/`)

Toàn bộ test trong `tests/` chạy hoàn toàn cục bộ với thư mục tạm (`tempfile`) và mock HTTP/API (không gọi API ngân hàng hay làm thay đổi dữ liệu thật):

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```
