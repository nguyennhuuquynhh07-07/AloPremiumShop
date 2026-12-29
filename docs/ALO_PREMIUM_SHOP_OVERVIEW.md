# Tổng Quan Kiến Trúc & Sản Phẩm — AloPremiumShop

> **Thời điểm kiểm kê:** `2026-12-29 16:17+07:00`  
> **Phạm vi đã kiểm tra trực tiếp:** Thư mục gốc workspace `PremiumStores-main` (toàn bộ mã nguồn Python, HTML, cấu hình triển khai, dữ liệu JSON local trong `data/`) và thư mục `C:\Users\nguye\Downloads\Free\promo-web`.  
> **Phạm vi chưa kiểm tra trực tiếp:** Thư mục `C:\Users\nguye\Downloads\Mobileconfig free` trả về lỗi `Access is denied` ngoài phạm vi workspace nên toàn bộ phần server Node.js riêng của dự án DNS này được ghi nhận là **Chưa xác minh trực tiếp**. Trạng thái runtime trên máy chủ Render / PostgreSQL / Cloudflare production cũng **Chưa xác minh trực tiếp** (chỉ kiểm tra cấu hình khai báo trong repo và snapshot `data/` cục bộ).

---

## 1. Tổng Quan Dự Án & Các Hệ Thống Thành Phần

**AloPremiumShop** (`https://alopremium.shop/`) là nền tảng kinh doanh tự động 24/7 các gói tiện ích số cho iOS (và mở rộng Locket Android APK), kết hợp cơ chế hồ sơ cấu hình DNS + Studio tùy biến (Khung Widget, Caption, Bộ lọc màu 3D LUT).

Dự án trong workspace `PremiumStores-main` thực chất vận hành **6 phân hệ** trong cùng một tiến trình khởi chạy (`python bot.py`):

1. **Website Bán Hàng & Studio (`index.html`, `huong-dan.html`, `web_server.py`):** Cửa hàng công khai, tạo đơn VietQR/MoMo tự động, tra cứu đơn/DNS, Studio Khung/Caption/LUT, cài miễn phí `Free.mobileconfig`.
2. **Cổng Đại Lý CTV Cấp 2 (`ctv2.html`, `/ctv2`):** Cổng đăng nhập bằng mã CTV2 nội bộ, trừ ví số dư/lượt, áp mã giảm CTV2 và kích hoạt gói JayTeam.
3. **Telegram Bot (`bot.py`, `handlers/user_handlers.py`, `handlers/admin_handlers.py`, `keyboards.py`):** Bot mua hàng, check UID, nhận QR/DNS, reset IP Spotify, CSKH và bộ lệnh điều hành Admin.
4. **Zalo Bot Webhook (`zalo_bot.py`, `POST /api/zalo_webhook`):** Trợ lý tự động cho chat 1-1 và Nhóm Zalo (lệnh `/1`..`/7`, `/check`, `/dns`, `/mua` tạo đơn VietQR, nhắc cài DNS).
5. **Admin Control Center (`admin.html`, `admin_api.py`, `admin_security.py`, `web_server.py`):** Trang quản trị `/admin` với RBAC 3 cấp (`SUPER_ADMIN`, `ADMIN`, `STAFF`), CSRF token, quản lý đơn/giá/Sale/coupon, đối soát AutoBank, điều khiển 2 upstream CTV (`2707226.xyz` và `jayteam.click`), backup/restore và mô phỏng mobile.
6. **Lớp Lưu Trữ Bền Vững & Đồng Bộ Cloud (`database.py`, `pg_sync.py`):** Lưu file JSON nguyên tử (`os.replace`) trong `DATA_DIR` kèm worker đồng bộ nền 2 chiều sang PostgreSQL (`ap_kv_store`, `ap_media_store`) khi có `DATABASE_URL`.

> **Đối chiếu hai thư mục liên quan bên ngoài:**
> - `C:\Users\nguye\Downloads\Free\promo-web`: Đã đọc trực tiếp. Đây là bản web tĩnh Next.js export + Node.js (`server.js`, `package.json`, `vercel.json`). Tài nguyên tĩnh của nó (`assets/`, `fonts/SF-Pro-Rounded-*`, `huong dan image/step_1..15.jpg`, `seo/*`, `Free.mobileconfig`, `huong-dan.html`) **đã được đưa vào `PremiumStores-main`** và nâng cấp thành giao diện động trên `web_server.py`; phần `server.js`, `_next/`, `vercel.json`, `LocketGold.mobileconfig` của `promo-web` không dùng trong `PremiumStores-main` (vẫn là 2 thư mục tách biệt).
> - `C:\Users\nguye\Downloads\Mobileconfig free`: **Chưa truy cập được (`Access is denied`)**. Trong `PremiumStores-main` có sẵn file tĩnh `Free.mobileconfig` trỏ DoH về `https://freelocket.2707226.xyz/dns-query` kèm chứng chỉ `LocketGold Root CA`.

---

## 2. Sơ Đồ Kiến Trúc Hệ Thống

```mermaid
flowchart TD
    KH["Khách hàng (iOS / Android / Web)"] --> WEB["Website AloPremium.Shop (index.html, ctv2.html)"]
    KH --> TGBOT["Telegram Bot (bot.py)"]
    KH --> ZLB["Zalo Bot (zalo_bot.py / Webhook)"]
    ADMIN["Admin / Staff (Trình duyệt & Telegram Admin)"] --> ADMUI["Admin Control Center (/admin - admin.html)"]

    WEB --> API["HTTP & API Server (web_server.py + admin_api.py)"]
    TGBOT --> API
    ZLB --> API
    ADMUI --> RBAC["RBAC & CSRF Guard (admin_security.py)"] --> API

    API --> SVC["Order & Sync Engine (order_service.py)"]
    API --> DB["JSON Storage (database.py - DATA_DIR)"]
    SVC --> DB
    DB <-->|"Bootstrap Pull & Async Push"| PG["PostgreSQL Cloud (pg_sync.py - DATABASE_URL)"]

    SVC -->|"Polling lịch sử giao dịch"| BANK["ThueAPIBank API (ACB / TPBank)"]
    KH -->|"Chuyển khoản VietQR / MoMo số lẻ"| BANK

    SVC -->|"Cấp gói chính + Studio + App Toggle"| UP1["API CTV Chính (locket.2707226.xyz / api_client.py)"]
    SVC -->|"Gói mở rộng iOS 10 App & Android APK"| UP2["API Partner JayTeam (locket.jayteam.click / jayteam_client.py)"]

    UP1 -->|"Link .mobileconfig DNS V2"| DNS["DNS Profile Host (doh.2707226.xyz & Free.mobileconfig)"]
    UP2 -->|"Link DNS JayTeam / File APK"| KH
    DNS -->|"Cài cấu hình trên Safari / iOS"| KH
```

---

## 3. Kiểm Kê Toàn Bộ Gói Sản Phẩm & Đối Chiếu Giá

### 3.1. Nhóm Sản Phẩm Hệ Sinh Thái Chính (`locket.2707226.xyz` — `config.py`, `database.py`, `web_server.py`)

> **Lưu ý về nguồn giá:** Trong snapshot repo hiện tại, `data/prices.json` đang rỗng (`{}`), nên giá hiệu lực là giá mặc định trong `config.py`. Tuy nhiên hệ thống hỗ trợ **ghi đè động** qua `data/prices.json` (chỉnh tại Admin Tab Giá / Khu vực Sale `/api/admin/sale/apply`, `/api/admin/update_all_prices`) hoặc đồng bộ lên PostgreSQL khi chạy production. Trên **Telegram Bot**, giá được lấy động qua `utils.get_dynamic_products()` và đọc cùng `config.py` / `database.py` (riêng một số gói mở rộng như JayTeam chưa có menu mua trực tiếp trên Telegram Bot).

| # | Tên sản phẩm & Gói | Mã SP / PackageCode | Thời hạn | Giá bán & KM hiện tại (mặc định code) | Giá vốn | Quyền lợi mô tả | Bảo hành | Cách giao hàng | Trạng thái (`config.py` / `/api/packages`) | File / Vị trí |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **Locket Gold VIP** (Test 3 ngày / 6T / 1Y / Vĩnh viễn) | `locket` (`LKGT3D`, `LKG6M`, `LKG1Y`, `LKGVV`) | 3 ngày, 6 tháng, 1 năm, Vĩnh viễn | `5.000đ` / `40.000đ` / `60.000đ` / `160.000đ` *(chưa có KM mặc định; Sale chỉnh ở Admin)* | Tính theo Coin CTV trên `locket.2707226.xyz` (lưu động khi duyệt qua `ctv_cost_coin`, không hardcode giá VND trong code) | Mở khóa full Locket Gold, widget live, tặng kèm **Wink VIP 0đ** (khi mua gói trả phí nếu cấu hình mặc định), truy cập Studio Khung/Caption miễn phí hạn mức cơ bản | Tự động 24/7, kiểm tra/tải lại DNS V2 trọn đời qua tab Tra cứu | Tạo link `https://doh.2707226.xyz/combo-profile/<token>` & QR tự động qua `POST /api/uid/create` + bật App qua `/api/uid/apps` | **Đang bán** (Web, Bot, Zalo) | `config.py:92-103`, `web_server.py:2593+`, `keyboards.py:22+` |
| 2 | **Locket Gold Free (0đ)** | `free_locket` / `/Free.mobileconfig` | Theo server miễn phí | `0đ` | 0 Coin | Trải nghiệm Locket Gold cơ bản qua hồ sơ miễn phí | Không cam kết SLA như gói trả phí | Quét QR hoặc mở `Free.mobileconfig` bằng Safari + bật tin cậy `LocketGold Root CA` | **Đang mở** (Bật/tắt từ Admin `free_tier_enabled`) | `Free.mobileconfig`, `web_server.py:2683`, `zalo_bot.py:131` |
| 3 | **Spotify Premium** | `spotify` (`SPT`, `SP6M`, `SPOTIFY1Y`, `SPVV`) | 3 ngày, 6 tháng, 1 năm, Vĩnh viễn | `5.000đ` / `40.000đ` / `60.000đ` / `180.000đ` | Tính theo Coin CTV `locket.2707226.xyz` | Nghe nhạc không quảng cáo, phát không giới hạn qua DNS, tặng kèm `Wink 0đ` nếu mua qua bundle | Hỗ trợ Reset IP Spotify tự động qua `/api/reset_spotify` & `/resetspotify` | Kích hoạt UID/link Spotify trên `2707226.xyz` + cấp link DNS V2 | **Đang bán** (Riêng gói `SPT` 3 ngày bị ẩn ở luồng `plan_kb` Telegram & bundle user Locket) | `config.py:104-115`, `keyboards.py:85` |
| 4 | **Combo Duo VIP (Locket + Spotify)** | `locket_spotify` (`COMBO6M`, `COMBO1Y`, `COMBOVV`) | 6 tháng, 1 năm, Vĩnh viễn | `65.000đ` / `99.000đ` / `259.000đ` | Tổng Coin CTV Locket + Spotify trên `2707226.xyz` | Bật đồng thời Locket Gold VIP + Spotify Premium (+ tùy chọn Wink 0đ & addon thêm) | Như Locket + Spotify (kèm Reset IP Spotify) | Kích hoạt đồng thời 2 dịch vụ qua `execute_order_activation`, cấp link DNS V2 + QR | **Đang bán** (Web, Bot, Zalo) | `config.py:116-126`, `order_service.py:1523+` |
| 5 | **VIP ALL-IN-ONE (Cố định cũ)** | `locket_ai` (`VIP_ALLINONE`) | Vĩnh viễn | `250.000đ` | Không cố định | Từng mô tả: Locket Gold, AI Filters, Spotify, SoundCloud Go+, YouTube Premium | — | — | **Ẩn trên Web** (`web_server.py:2607` lọc bỏ `pk == "locket_ai"`), chỉ còn 1 đơn cũ trong `data/orders.json` | `config.py:127-135`, `web_server.py:2607` |
| 6 | **ALL IN ONE (Tự chọn linh hoạt)** | `all_in_one` (tổ hợp từ `locket`, `meitu`, `youtube`, `spotify`, `duolingo` + tặng `wink`) | 6 tháng, 1 năm, Vĩnh viễn | Tổng giá các app đã chọn theo bảng bundle; giảm ẩn mặc định `8%` (2 app), `12%` (3 app), tối thiểu `15%` (full app); nếu chọn đúng Locket+Spotify tự áp trần không cao hơn Combo Duo (`65K`/`99K`/`259K`) | Tính theo Coin CTV (Locket / Spotify) & bật app trên DNS V2 | Bật tự động mọi app đã tick + tặng kèm Wink VIP `0đ` qua cùng 1 link DNS V2 | Bảo hành theo thời hạn gói đã chọn | Kích hoạt UID nền Locket/Spotify + gọi `set_uid_apps` bật toàn bộ app trong `all_enabled_apps` | **Đang bán** (Web + Bot `product:all_in_one` + Zalo `/mua aio`) | `config.py:678-805`, `keyboards.py:27+`, `zalo_bot.py` |
| 7 | **Meitu VIP (Mua kèm/riêng qua User Locket)** | `locket_bundle_meitu` (`BUNDLE_MEITU_6M`, `BUNDLE_MEITU_1Y`, `BUNDLE_MEITU_VV`) | 6 tháng, 1 năm, Vĩnh viễn | `49.000đ` / `90.000đ` / `199.000đ` *(mua lẻ)*; mua kèm Locket cùng hạn áp dụng cặp tổng mặc định `80K`/`135K`/`340K` | Theo gói nền Locket nếu khách chưa có UID | Làm đẹp AI, bộ lọc cao cấp, không Ads, xuất không watermark, tặng kèm `Wink VIP 0đ` | Theo thời hạn DNS V2 | Kích hoạt trên hệ thống `2707226.xyz` bằng Username Locket, tắt/bật đúng App qua `/api/uid/apps` | **Đang bán** (Web, Bot `product:meitu`, Zalo `/mua meitu`) | `config.py:277-285`, `config.py:345-350` |
| 8 | **Wink VIP (Mua riêng / Addon / Tặng kèm)** | `locket_bundle_wink` & `apps_addon:wink` | 6 tháng, 1 năm, Vĩnh viễn | `49.000đ` / `90.000đ` / `189.000đ` *(trong `LOCKET_BUNDLE_PLANS`)*; **0đ (`is_gift: True`)** khi tặng kèm Locket/Spotify/Meitu/YouTube/All-in-One | 0 Coin phụ thu thêm trên UID có sẵn | Video 4K AI, khử nhiễu, xóa vật thể/watermark | Theo thời hạn DNS V2 | Tự động bật `wink` qua `/api/uid/apps`; không còn hiện như sản phẩm bán riêng độc lập ở hàng menu chính | **Bán ẩn/tặng kèm 0đ** (trong `APPS_ADDON_CATALOG` = `0đ`, vẫn giữ `LOCKET_BUNDLE_PLANS["wink"]` ở backend) | `config.py:241-248`, `config.py:287-295`, `order_service.py:420+` |
| 9 | **YouTube Premium (Mua qua User Locket)** | `locket_bundle_youtube` (`BUNDLE_YOUTUBE_6M`, `BUNDLE_YOUTUBE_1Y`, `BUNDLE_YOUTUBE_VV`) | 6 tháng, 1 năm, Vĩnh viễn | `49.000đ` / `90.000đ` / `189.000đ` *(mua lẻ)*; kèm Locket tính theo `DEFAULT_LOCKET_PAIR_BUNDLE_PRICES` | Theo nền UID CTV | Xem không quảng cáo, phát nền, cửa sổ nổi, tặng kèm `Wink VIP 0đ` | Theo thời hạn DNS V2 | Kích hoạt & bật `youtube` (+ `wink`) qua `2707226.xyz` DNS V2 | **Đang bán** (Web, Bot `product:youtube`, Zalo `/mua youtube`) | `config.py:302-310`, `keyboards.py:55` |
| 10 | **Duolingo Super** | `locket_bundle_duolingo` (`BUNDLE_DUOLINGO_6M/1Y/VV`) & `apps_addon:duolingo` | 6 tháng, 1 năm, Vĩnh viễn | `25.000đ` / `45.000đ` / `90.000đ` *(trong bundle)*; addon cố định cũ `10.000đ` | 0 Coin thêm nếu cùng UID | Học ngoại ngữ không giới hạn tim | Theo thời hạn DNS V2 | Bật `duolingo` qua `POST /api/uid/apps` | **Đang bán** trong ALL IN ONE & Nâng cấp thêm App (`/api/addon_upgrade/*`) | `config.py:263-268`, `config.py:322-330` |
| 11 | **CapCut Pro** | `capcut` (chỉ còn trong `VIP_INFO_PACKAGES`) | Không có gói bán | Không có giá bán | — | Mô tả tính năng tham khảo (hiệu ứng Pro, 4K, tracking) | — | Không có luồng giao hàng riêng trên `2707226.xyz` | **Ngừng bán / Chỉ còn thẻ thông tin** (chỉ liệt kê ở `VIP_INFO_PACKAGES`, không có trong `PRODUCTS` hay `APPS_ADDON_CATALOG`) | `config.py:409-435` |
| 12 | **Nạp Lượt Filter AI (Studio)** | `filter_topup` (`FILTER_20`, `FILTER_50`, `FILTER_100`) | Theo lượt (`20`/`50`/`100` lượt) | `7.000đ` / `17.000đ` / `33.000đ` | Theo gói `filter` trên `2707226.xyz` | Cộng lượt dùng AI Filter | — | Gọi API kích hoạt gói `filter` + báo Telegram Admin | **Đang bán** (`/api/create_filter_order`, Bot Studio) | `config.py:931-935`, `web_server.py:7848` |
| 13 | **Gói Caption VIP (Studio)** | `caption_pack` (`10`, `30`) | Theo lượt (`+10` / `+30` caption; miễn phí `5` caption đầu) | `5.000đ` / `10.000đ` | 0 Coin | Tăng hạn mức lưu Brand/Custom Caption trên Locket Studio | — | Cộng trực tiếp vào `data/caption_quotas.json` | **Đang bán** (`/api/create_caption_order`, Bot Studio) | `config.py:936-940`, `web_server.py:7982` |
| 14 | **Nâng cấp App Đi Kèm (khách cũ)** | `apps_upgrade` | 6 tháng, 1 năm, Vĩnh viễn | Theo `LOCKET_BUNDLE_PLANS` từng app (`0đ` cho `wink` nếu đủ điều kiện, trừ giảm combo gộp) | 0 Coin thêm nếu giữ nguyên UID còn hạn | Bật thêm app cho khách đã mua Locket/Spotify từ trước | Theo hạn UID hiện có | Gọi `POST /api/uid/apps` bật thêm các app mới cho UID cũ | **Đang bán** (`/api/addon_upgrade/check`, `/api/addon_upgrade/create_order`) | `web_server.py:7462-7760`, `order_service.py:1340+` |
| 15 | **Gói Addon Cũ (`APPS_ADDON_CATALOG`)** | `apps_addon` (`youtube`: `30K`, `wink`: `0đ`, `meitu`: `50K`, `spotify`: `10K`, `duolingo`: `10K`) | Đi kèm gói chính | Theo từng app (`0đ`–`50.000đ`), tổng combo gộp cũ `APPS_ADDON_PRICE=20.000đ` | — | Tùy chọn bật thêm app khi mua gói chính | Theo gói chính | Bật qua `POST /api/uid/apps` | **Đang bán** (cho phép tùy biến giá từng app trong Admin `/api/admin/addon_catalog`) | `config.py:233-275` |

### 3.2. Nhóm Gói Mở Rộng JayTeam API v2.0 (`locket.jayteam.click` — `config.py:137-232`, `database.py`, `jayteam_client.py`)

| # | Tên gói JayTeam | Mã / ID | Thời hạn | Giá bán mặc định (hệ số x giá gốc) | Giá vốn | Quyền lợi mô tả | Bảo hành | Cách giao hàng | Trạng thái | File / Vị trí |
|---|---|---|---|---|---|---|---|---|---|---|
| 16 | **iOS Combo 4in1 (Nền)** | `jayteam_ext` (`VIP_6MONTHS`, `VIP_1YEAR`, `VIP_LIFETIME`) | 6T / 1Y / Vĩnh viễn *(7N, 1T, 3T đang `enabled: False`)* | `29.000đ` mốc 30N × hệ số (`4.5` / `8.0` / `15.0`) = **`130.000đ`** (6T) / **`232.000đ`** (1Y) / **`435.000đ`** (VV) | Tính theo Coin/Credit trên `locket.jayteam.click` (tra động qua `/api/ctv/activation-quote`) | Gồm 4 app nền: **Locket Gold VIP, YouTube VIP (NoAds & PiP), Spotify Premium VIP, SoundCloud Go+** | Tự động qua API JayTeam v2.0 (hỗ trợ Đổi ID `transfer_customer_id`, Gia hạn `renew_customer`, Bật/Tắt từng app) | Gọi `POST /api/v1/activate` -> trả link DNS JayTeam + QR cài trên iPhone | **Đang bán** (Web `#section_ext`, Cổng `/ctv2`) | `config.py:143-220`, `jayteam_client.py:310` |
| 17 | **iOS Full 10 App (4in1 + 6 Addon)** | `jayteam_ext` + 6 addon (`duolingo`, `wink`, `camscanner`, `elsa`, `alightmotion`, `meitu`) | 6T / 1Y / Vĩnh viễn | Mỗi addon `+5.000đ` × hệ số (6T: `5.000 × 6 = 30.000đ`) -> **`160.000đ`** (6T) / **`262.000đ`** (1Y) / **`465.000đ`** (VV) | Tính qua API JayTeam | Đủ 10 app iOS: Locket, YouTube, Spotify, SoundCloud, Duolingo Max, Wink VIP, CamScanner SVIP, ELSA Pro, Alight Motion Pro, Meitu VIP | Như trên | Như trên (`allowed_apps` gửi 10 app) | **Đang bán** | `config.py:143-205` |
| 18 | **iOS Locket Lẻ (JayTeam)** | `jayteam_ext` (`ios_mode="locket"`) | 6T / 1Y / Vĩnh viễn | `19.000đ` mốc 30N × hệ số = **`86.000đ`** (6T) / **`152.000đ`** (1Y) / **`285.000đ`** (VV) | Tính qua API JayTeam | Chỉ bật `locket` trên hệ thống JayTeam | Như trên | Link DNS JayTeam riêng | **Đang bán** | `config.py:203`, `database.py` (`calc_jayteam_ext_price`) |
| 19 | **iOS Mua Lẻ Từng App JayTeam (10 App)** | `jayteam_ext` (`ios_mode="standalone"`) cho từng app trong `JAYTEAM_EXT_APPS` | 6T / 1Y / Vĩnh viễn *(7N/1M/3M tắt)* | Giá mặc định theo từng app: **`59.000đ`** (6T) / **`79.000đ`** (1Y) / **`119.000đ`** (VV) | Tính qua API JayTeam | Mua riêng 1 trong 10 app (`Locket`, `YouTube`, `Spotify`, `SoundCloud`, `Duolingo`, `Wink`, `CamScanner`, `ELSA`, `Alight Motion`, `Meitu`) | Như trên | Link DNS JayTeam (nếu app ngoài Locket, không cần nhập user Locket — tự tạo hoặc nhận từ API) | **Đang bán** | `config.py:155-162`, `order_service.py:1410+` |
| 20 | **Locket Android APK (JayTeam)** | `ANDROID_180D`, `ANDROID_365D` *(ẩn `ANDROID_1M`, `ANDROID_LIFETIME`)* | 6 Tháng / 1 Năm *(1T & VV đang `default_enabled: False`)* | **`69.000đ`** (6T) / **`99.000đ`** (1Y) *(1T: `49K`, VV: `199K` đang tắt)* | Tính qua API JayTeam | Locket Gold phiên bản Android (cài file APK) | Qua API JayTeam | Trả về `apk_download_url` + QR tải APK | **Đang bán** | `config.py:171-176`, `jayteam_client.py:372` |
| 21 | **Ưu đãi Chuyển/Nâng cấp Khách Cũ 2707226 -> JayTeam** | `is_legacy_migration` (`legacy_upgrade_fees`) | Theo gói còn hạn trên `2707226.xyz` | Chuyển cùng gói: **`0đ` gốc + `10.000đ` phí chuyển**; Khác gói: `7d=0đ`, `30d=10K`, `90d=15K`, `180d=20K`, `365d=30K`, `lifetime=50K` | Tính theo API JayTeam | Chuyển khách cũ đang còn hạn bên `2707226` sang DNS JayTeam (nhắc xóa DNS cũ) | Theo hạn gói mới | Kích hoạt JayTeam + hiển thị nhắc xóa DNS cũ trên web | **Đang bật** (`legacy_migration_enabled: True`) | `config.py:193-201`, `web_server.py:8151+` |

### 3.3. Đối Chiếu Các Mức Giá Cũ Bạn Nêu Với Code Hiện Tại

| Mục đối chiếu cũ | Giá / Tình trạng thực tế trong code hiện tại |
|---|---|
| **Locket Gold: Test 1 ngày 5K, 6T 40K, 1Y 60K, VV 160K** | Hiện `config.py:98-101` là **Test 3 Ngày (`LKGT3D`) = 5.000đ** (không phải 1 ngày); 6T `40.000đ`, 1Y `60.000đ`, VV `160.000đ` khớp. |
| **Combo Duo VIP: 230K** | Hiện `config.py:124` cho `COMBOVV` (Vĩnh viễn) là **`259.000đ`** (6T `65.000đ`, 1Y `99.000đ`). Số `230K` không còn trong `config.py` (nếu có trước đây có thể từng chỉnh qua `prices.json` runtime). |
| **VIP All-in-One: 250K** | Vẫn còn nguyên trong `config.py:127-135` (`locket_ai` = `250.000đ`), nhưng đã bị **`web_server.py:2607` ẩn khỏi `/api/packages`**, thay thế bằng gói động **`ALL IN ONE` (`calc_all_in_one_pricing`)** tự chọn app. |
| **Meitu 59K/6T; Wink 49K/6T** | Trong `LOCKET_BUNDLE_PLANS` (`config.py:278-295`): `meitu` 6T = **`49.000đ`** (còn bên **JayTeam standalone** `meitu` 6T = **`59.000đ`**). `wink` vẫn ghi `49.000đ` trong `LOCKET_BUNDLE_PLANS` nhưng khi đi kèm gói Locket/Spotify/Meitu/YouTube trong `APPS_ADDON_CATALOG` được đặt là **`0đ` (Tặng kèm)**. |
| **Khuyến mãi Noel: Locket 1Y 20K, VV 60K, mã NOEL2026 giảm 60%** | Không có hardcode trong mã nguồn Python/HTML hiện tại (`Select-String` tìm `NOEL` cho 0 kết quả mã giảm). Trên production nếu từng dùng thì được tạo động qua `data/codes.json` và `data/prices.json` (tại local snapshot hiện `codes.json = {}`, `prices.json = {}`). |

---

## 4. Mô Tả Chi Tiết Các Phân Hệ

### 4.1. Website Bán Hàng (`index.html`, `huong-dan.html`, `web_server.py`)
- **Trang chủ & Danh mục (`index.html` ~11.742 dòng):** Gồm khu Banner ưu đãi, **Store chính (`#section_store`)** với vuốt ngang tối ưu Mobile/Desktop (Locket Gold, ALL IN ONE, Spotify, Combo Duo, Meitu + Wink 0đ, YouTube + Wink 0đ), khu **Mở rộng JayTeam (`#section_ext`)** tách biệt (iOS 4in1 + 6 addon, Locket lẻ, App lẻ, Android APK), **Gói Free 0đ (`#section_free`)**, **Tiện ích Studio (`#section_features`: Khung Widget, Caption, Bộ lọc 3D LUT)**, **Tra cứu đơn & Tải lại DNS (`#section_lookup`)**, **Hướng dẫn cài đặt (`#section_guide` & trang `/huong-dan` 15 ảnh)**, **Nhóm Zalo (`#section_zalo_group`)**.
- **Đặt hàng & Thanh toán (`#paymentModal`):** Kiểm tra hợp lệ Username/Link Spotify real-time (`POST /api/check_account`), áp mã giảm giá có kiểm tra phạm vi gói (`applicable_products` / `excluded_products`), sinh VietQR ngân hàng (`ACB`/`TPBank` theo `BANK_CODE`) và hỗ trợ **chuyển đổi QR MoMo/ZaloPay số tiền lẻ duy nhất** (`POST /api/order/momo_amount` giảm `101..899đ` để khớp tự động khi ví cắt nội dung CK), đếm ngược 20 phút và polling `/api/order_status` mỗi vài giây.
- **Đánh số đơn sạch (`TMP...` -> `ALO<N>`):** Đơn mới tạo dùng mã tạm `TMPxxxxxx` (không nhảy số `ALO` và không trừ lượt coupon nếu chưa thanh toán); chỉ khi tiền về hoặc Admin duyệt mới nâng lên `ALO1, ALO2...` qua `promote_order_to_official_id()` (`database.py:684`). Tab Tra cứu công khai (`/api/lookup`, `/api/recent_purchases`) chỉ hiện đơn đã xử lý / hợp lệ, ẩn đơn chờ thanh toán.

### 4.2. Telegram Bot (`bot.py`, `handlers/*.py`, `keyboards.py`)
- **Khách hàng:** `/start`, `/menu`, `/web`, `/account`, `/check`, `/myorders`, `/resetspotify`, `/guide`, `/fix`, `/support`, `/zalo`, `/coupon`/`/magg`, `/apidocs`, `/apierrors`, `/setlang`, `/help`, `/cancel`. Luồng mua `ConversationHandler` (`WAITING_IDENTIFIER`) hỗ trợ chọn Locket, Spotify, Combo Duo, Meitu, YouTube, ALL IN ONE, Free 0đ, Studio AI/Caption, áp coupon và gửi ảnh VietQR.
- **Admin trên Telegram:** `/admin`, `/duyet`, `/orders`, `/find`, `/stats`, `/users`, `/ban`, `/unban`, `/addcode`, `/delcode`, `/codes`, `/setprice`, `/coin`/`/balance`, `/packages`, `/rs`/`/resetspotify`, `/sync`, `/syncapps`, `/clearcache`, `/grantcaption`, `/checkbank`, `/noti`, `/notistop`, `/tokens`. Kèm nút duyệt 1 chạm cho đơn Web (`admin_approve:`, `admin_reject:`) và cảnh báo ví MoMo/ZaloPay thiếu mã (`admin:mm:<skey>`).
- **Cơ chế phân biệt bản quyền vs thiết bị (theo `README.md` & `Free.mobileconfig`):** Việc mở khóa qua `.mobileconfig` sử dụng **DNS-over-HTTPS / MITM Proxy** (`doh.2707226.xyz`, `freelocket.2707226.xyz` hoặc `locket.jayteam.click`) chuyển hướng/lọc domain kiểm tra gói (`api.revenuecat.com`, `spclient.wg.spotify.com`...), **không phải mua thuê bao trực tiếp từ Apple/Locket/Spotify**. Vì vậy cài đặt phụ thuộc tính sẵn sàng của server DNS và chứng chỉ Root CA (trên `Free.mobileconfig` có payload `com.apple.security.root.locketgold`) đòi hỏi người dùng chủ động bật tin cậy trên iOS.

### 4.3. Admin Control Center (`admin.html`, `admin_api.py`, `admin_security.py`)
- **12 Tab quản trị trên `/admin`:** `analytics`, `orders`, `users`, `sale` (Khu Vực Sale hàng loạt), `prices` (Giá từng gói, Addon từng app, JayTeam), `website` (Banner, SEO, Ẩn/hiện sản phẩm & tính năng, Welcome Popup, KB Locket, Showcase), `mobile_preview` (Giả lập điện thoại), `bot` (Trạng thái Telegram Bot, Bật/tắt bảo trì, Broadcast), `api` (Thống kê & Biểu đồ CTV, Lịch sử Coin, Danh sách UID `GET /api/uid/list`, App Mặc Định `scope=all`, JayTeam Overview & CTV2, Studio Khung/Caption/LUT), `database` (Backup/Restore ZIP, Postgres Sync status), `logs` (Audit, System, API Telemetry), `system` (Quản lý Admin RBAC, Rate Limit, Integrations).
- **Bảo mật & RBAC (`admin_security.py`):** 3 vai trò `SUPER_ADMIN`, `ADMIN`, `STAFF` phân theo 16 module quyền (`ALL_MODULES`). Token phiên HMAC-SHA256 TTL 8 giờ, thu hồi token lưu file, chống brute-force IP, `X-CSRF-Token` kiểm tra trên **71/71 endpoint POST sau đăng nhập** (`web_server.py` + `admin_api.py`).

### 4.4. Thanh Toán, Đối Soát & Giao Hàng Tự Động (`order_service.py`)
- Vòng lặp nền `bank_worker` trong `bot.py` gọi `check_bank_payments()` theo chu kỳ (mặc định cấu hình `2s`, tự động hủy đơn quá `20 phút` chưa trả qua `cancel_expired_pending_orders()`, kèm cửa sổ ân hạn `1 giờ` cho giao dịch đến muộn).
- Đọc lịch sử giao dịch từ **ThueAPIBank.vn** (`THUEAPIBANK_API_URL`, hỗ trợ cả `historyapitpbv2` TPBank và `historyapiacb` ACB; riêng biến `SEPAY_API_TOKEN` chỉ còn dấu vết trong `.env.example`, không có code SePay).
- Chống trùng giao dịch qua `data/used_transactions.json` (`mark_tx_used`) + `_db_lock`, khôi phục trạng thái trả tiền nếu gián đoạn qua `recover_order_payments()` (đã loại trừ đơn bị Admin hủy chủ động `admin_rejected`).
- **Giao hàng tự động sau thanh toán (`execute_order_activation`):**
  1. Đơn hệ `2707226.xyz` (`locket`, `spotify`, `locket_spotify`, `all_in_one`, `locket_bundle_*`, `filter_topup`): Gọi `POST /api/uid/create` (kèm retry & khôi phục chống trừ Coin 2 lần `_create_subscription_with_recovery`) -> lấy `dnsV2Token` & `dnsV2ProfileUrl` (`https://doh.2707226.xyz/combo-profile/<token>`) -> đồng bộ Bật/Tắt đúng App đã mua qua `POST /api/uid/apps`.
  2. Đơn nâng cấp (`apps_upgrade`) / Caption (`caption_pack`): Cập nhật `apps` cho UID sẵn có hoặc cộng quota vào `caption_quotas.json`.
  3. Đơn JayTeam (`jayteam_ext` từ Web hoặc `/api/ctv2/activate`): Gọi `POST /api/v1/activate` kèm `X-Idempotency-Key: <order_id>` -> trả link DNS JayTeam hoặc link tải Android APK.
  4. Tự động gỡ nút duyệt trên tin nhắn Telegram Admin cũ và gửi link DNS/APK cho khách qua Bot/Zalo/Web Polling.

### 4.5. Database, Lưu Trữ & Hạ Tầng (`database.py`, `pg_sync.py`, `render.yaml`, `Dockerfile`)
- **DATA_DIR (`config.py:953`):** Ưu tiên `DATA_DIR` từ env -> `/var/data` nếu mount disk trên Linux -> fallback `data/` trong repo.
- **Snapshot `data/` trong repo tại `2026-12-29T16:17+07:00`:**
  - `orders.json`: **46 đơn** (`done: 41`, `pending: 5`; theo SP: `locket: 39`, `spotify: 5`, `locket_ai: 1`, `combo: 1`; theo nguồn: `web_chu: 39`, `web: 6`, `admin: 1`). Tổng tiền các đơn `done` trong snapshot local: `448.000đ`.
  - `stats.json`: `{"total_orders": 0, "total_revenue": 0, "products": {}}` (cũ, chưa ghi lịch sử đồng bộ cũ vào file này; thống kê Admin tính trực tiếp từ `orders.json`).
  - `order_seq.json`: `last_seq = 3` (`ALO3`, cập nhật 2026-12-27).
  - `frames.json`: **22 khung** (`frames.backup.json` cũng có bản sao lưu).
  - `codes.json`: `{}` (rỗng), `prices.json`: `{}` (rỗng), `users.json`: `{}` (rỗng), `used_transactions.json`: 1 giao dịch mẫu, `admin_accounts.json`: 2 tài khoản, `audit_logs.json`: 13 bản ghi, `banner.json`: `✨ UY TÍN — Một Chữ Tín - Vạn Niềm Tin`, `coin_history.json`: lưu snapshot/sự kiện Coin.
- **Triển khai & Hosting:** `render.yaml` cấu hình web service `locket-gold-bot` (`python bot.py`, healthcheck `/health`, `autoDeploy: true`, `DATA_DIR=data` và block Persistent Disk `/var/data` đang **comment** vì Render Free không hỗ trợ Disk). Để tránh mất dữ liệu khi Render Free restart/spin down, hệ thống dùng `pg_sync.py` (PostgreSQL miễn phí ngoài thông qua `DATABASE_URL`) + `.github/workflows/render-keepalive.yml` ping `/health` mỗi 10 phút + `cloudflare_purge.py` xóa cache CDN Cloudflare.
