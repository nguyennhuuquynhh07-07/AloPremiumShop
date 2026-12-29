# Ma Trận Tính Năng Toàn Hệ Thống — AloPremiumShop

> **Thời điểm kiểm tra:** `2026-12-29 16:17+07:00`  
> **Quy ước trạng thái:**  
> - **Đã có:** Đã triển khai đầy đủ trong mã nguồn và (khi áp dụng) đã kiểm chứng qua test cục bộ an toàn.  
> - **Một phần:** Có nền tảng hoặc hoạt động một nhánh, còn thiếu UI/đồng bộ hoặc vẫn giữ code cũ song song.  
> - **Chưa có:** Chưa triển khai trong mã nguồn.  
> - **Chưa xác minh:** Không kiểm tra được do thiếu quyền truy cập (ngoài workspace) hoặc thuộc hạ tầng runtime bên ngoài (Render/Cloudflare/API thật).

---

## 1. Website Bán Hàng & Cổng CTV2 (`index.html`, `huong-dan.html`, `ctv2.html`, `web_server.py`)

| Tính năng | Trạng thái | Bằng chứng (File / Hàm / Endpoint) | Phụ thuộc ngoài / Test |
|---|---|---|---|
| Trang chủ Storefront responsive Mobile & Desktop (vuốt ngang, modal QR) | **Đã có** | `index.html`, `GET /` (`web_server.py`) | Đã test HTTP 200 + inline JS syntax qua `verify_web.py` (`task-8878`) |
| Danh mục gói chính (`Locket`, `Spotify`, `Combo Duo`, `Meitu`, `YouTube`, `ALL IN ONE`) | **Đã có** | `GET /api/packages` (`web_server.py:2593`), `config.py` | Đồng bộ giá từ `database.py:apply_custom_prices()` |
| Gói Free 0đ & trang hướng dẫn 15 bước có ảnh | **Đã có** | `GET /Free.mobileconfig`, `GET /huong-dan`, `huong-dan.html`, `huong dan image/step_1..15.jpg` | `Free.mobileconfig` trỏ `freelocket.2707226.xyz` |
| Khu gói Mở rộng JayTeam (iOS 4in1, Full 10 App, Locket lẻ, App lẻ, Android APK) | **Đã có** | `#section_ext` (`index.html`), `GET /api/jayteam/ext-quote`, `POST /api/create_jayteam_order` (`web_server.py:8112`) | Phụ thuộc `locket.jayteam.click` (`JAYTEAM_API_KEY`) |
| Chuyển/nâng cấp khách cũ `2707226.xyz` -> JayTeam (`0đ + phí chuyển/nâng cấp`) | **Đã có** | `database.py` (`check_legacy_2707226_active`, `calc_jayteam_ext_price`), `web_server.py:8151` | Đọc dữ liệu đơn local + check upstream `2707226.xyz` |
| Kiểm tra tài khoản Username Locket / Link Spotify + phát hiện gói cũ | **Đã có** | `POST /api/check_account` (`web_server.py:6921`) | Phụ thuộc `api_client.resolve_uid` / `check_uid_status` |
| Mã giảm giá theo phạm vi gói & hiển thị công khai | **Đã có** | `POST /api/check_coupon` (`web_server.py:7104`), `database.py` | Không trừ lượt khi đơn chưa thanh toán (`TMP...`) |
| Thanh toán VietQR + chuyển đổi QR **MoMo/ZaloPay số tiền lẻ duy nhất** | **Đã có** | `POST /api/order/momo_amount` (`web_server.py:7077`), `allocate_momo_exact_amount` (`database.py:785`), `#paymentModal` (`index.html`) | Đã test qua `test_momo_auto_match.py` (`task-8878`) |
| Polling trạng thái đơn + Tra cứu đơn/DNS V2 + Nâng cấp thêm App cho khách cũ | **Đã có** | `GET /api/order_status`, `GET /api/lookup`, `GET /api/download_profile`, `POST /api/addon_upgrade/*` (`web_server.py`) | Đã test ẩn đơn chưa trả tiền qua `test_paid_only_seq_and_lookup.py` |
| Studio Khung Widget, Brand/Custom Caption, Bộ lọc 3D LUT | **Đã có** | `POST /api/features/connect_uid`, `apply_frame`, `save_caption`, `GET /api/features/filters` (`web_server.py`) | Phụ thuộc `/api/v1/ctv/*` trên `locket.2707226.xyz` |
| Reset IP Spotify / Làm mới DNS Locket công khai | **Đã có** | `POST /api/reset_spotify` (`web_server.py:8300`), `POST /api/reset_locket` (`web_server.py:8483`) | Phụ thuộc `locket.2707226.xyz` |
| Cổng Đại Lý CTV Cấp 2 (`/ctv2`) kích hoạt bằng số dư & coupon CTV2 | **Đã có** | `ctv2.html`, `POST /api/ctv2/login` (`web_server.py:4697`), `POST /api/ctv2/activate` (`web_server.py:4709`), `DB_CTV2` (`database.py:3545`) | Dùng ví nội bộ CTV2 + mock `jayteam_client`; đã test trong `tests/test_ctv2_jayteam_zalo.py` |
| Tìm kiếm sản phẩm / Giỏ hàng đa món (Cart checkout) | **Chưa có** | Giao diện mua trực tiếp từng gói hoặc chọn tổ hợp trong `ALL IN ONE` / `JayTeam` | Không cần thiết theo mô hình mua nhanh 1 chạm |
| Hợp nhất mã nguồn Next.js của `promo-web` | **Một phần** | Assets, fonts, 15 ảnh hướng dẫn, `Free.mobileconfig` đã nhập vào repo chính; `promo-web/server.js`, `_next/` không sử dụng | Chỉ kiểm tra thư mục `C:\Users\nguye\Downloads\Free\promo-web` |

---

## 2. Telegram Bot & Zalo Bot (`bot.py`, `handlers/*.py`, `keyboards.py`, `zalo_bot.py`)

| Tính năng | Trạng thái | Bằng chứng (File / Hàm / Handler) | Phụ thuộc ngoài / Ghi chú |
|---|---|---|---|
| Menu chính Telegram + Luồng mua `ConversationHandler` | **Đã có** | `bot.py:357-495`, `keyboards.main_menu_kb()`, `handlers/user_handlers.py` | Gồm Locket, ALL IN ONE, Spotify, Combo Duo, Meitu, YouTube, Studio |
| Lệnh người dùng (`/start`, `/web`, `/account`, `/check`, `/myorders`, `/resetspotify`, `/guide`, `/fix`, `/support`, `/zalo`, `/coupon`, `/apidocs`, `/setlang`) | **Đã có** | `bot.py:409-428`, `handlers/user_handlers.py` | Hỗ trợ đồng bộ giá động `utils.get_dynamic_products()` |
| Nhận Free `Free.mobileconfig` & tải lại hồ sơ DNS V2 qua Bot | **Đã có** | `cb_free_locket`, `cb_get_mobileconfig`, `cb_show_qr` (`handlers/user_handlers.py:462-589`) | Có fallback QR + link `/Free.mobileconfig` |
| Áp mã giảm giá & chọn App đi kèm trên Bot | **Đã có** | `cb_coupon`, `coupon_cmd`, `handle_user_coupon_text`, `cb_toggle_apps_addon`, `cb_aio_action` (`user_handlers.py`) | Giới hạn 1 mã/đơn; có kiểm tra scope gói |
| Nhắc cài đặt, chống spam / bảo trì (`bot_gate_middleware`) | **Đã có** | `bot.py:329-354` | Bật/tắt từ Admin Super Control |
| Bộ lệnh Admin Telegram + Duyệt đơn Web + Duyệt nhanh ví MoMo (`admin:mm:<skey>`) | **Đã có** | `handlers/admin_handlers.py` (`cb_admin`, `cb_admin_approve`, `cb_admin_reject`, `/duyet`, `/sync`, `/coin`, `/checkbank`, `/noti`...) | Đã đồng bộ sửa UID & kích hoạt lại |
| Mua gói **JayTeam (`jayteam_ext`)** trực tiếp bằng hội thoại Telegram Bot | **Chưa có** | `keyboards.py` chỉ có nút Website cho các gói chính + `2707226`; luồng `jayteam_ext` hiện chỉ nằm trên Web & `/ctv2` | Nên bổ sung nếu muốn bán JayTeam ngay trong Telegram Bot |
| **Zalo Bot Webhook** (`/1`..`/7`, `/check`, `/dns`, `/mua`, gửi ảnh QR, phản hồi ảnh) | **Đã có** | `zalo_bot.py`, `POST /api/zalo_webhook` (`web_server.py:4437`) | Xác thực `X-Bot-Api-Secret-Token`; phụ thuộc `ZALO_BOT_TOKEN` & webhook cấu hình trên `bot-api.zaloplatforms.com` (**Chưa test live**) |
| Tải lại đồng bộ người dùng Telegram vào `users.json` cho đơn cũ | **Đã có** | `database.py:173-204` (`get_users`) | Bỏ qua `user_id <= 0` (đơn Web) để tránh rác CRM |

---

## 3. Admin Control Center (`admin.html`, `admin_api.py`, `admin_security.py`, `web_server.py`)

| Tính năng | Trạng thái | Bằng chứng (File / Hàm / Endpoint) | Phụ thuộc ngoài / Test |
|---|---|---|---|
| Xác thực đa tài khoản RBAC (`SUPER_ADMIN`, `ADMIN`, `STAFF`) & HMAC Session 8h | **Đã có** | `admin_security.py` (`ROLE_*`, `ALL_MODULES`, `authenticate_admin`, `issue_admin_session`), `POST /api/admin/login` | Chống brute-force IP (`check_admin_pin_bruteforce`), thu hồi token |
| Bảo vệ CSRF trên toàn bộ endpoint Admin POST sau đăng nhập | **Đã có** | Kết quả kiểm đếm mã nguồn `2026-12-29`: `web_server.py` có **24 GET + 56 POST** (54 POST có `require_csrf=True`, trừ 2 nhánh `/api/admin/login`), `admin_api.py` có **14 GET + 17/17 POST** có `require_csrf=True` | Tổng **38 GET + 73 POST** route Admin; **71/71 POST sau login có `require_csrf=True`** |
| Quản lý Đơn hàng (Lọc, Tìm kiếm, Duyệt, Sửa UID, Hoàn tiền ghi nhận sổ, Hủy đơn cưỡng bức `paid_review`/`failed`) | **Đã có** | `web_server.py:5661-5855`, `admin_api.py:818`, `admin.html` (`rejectOrder`) | Đã test hủy cưỡng bức `paid_review` qua `test_force_reject_paid_review.py` (`task-8878`) |
| Quản lý Giá, Khu Vực Sale hàng loạt, Giá addon từng app, Cấu hình JayTeam | **Đã có** | `/api/admin/sale/apply`, `update_all_prices`, `update_plan_config`, `addon_catalog`, `jayteam/ext-config` (`web_server.py`) | Áp dụng tức thì qua `db.apply_custom_prices()` |
| Quản lý Mã giảm giá (phạm vi gói include/exclude, gift voucher, CTV2 coupon) | **Đã có** | `/api/admin/add_code`, `update_code`, `del_code`, `gift_voucher_config`, `ctv2/coupon/*` | Đã kiểm tra scope coupon |
| Điều khiển API CTV `2707226.xyz` (Check UID, Kích hoạt tay, Reset Spotify, Lịch sử Coin, Thống kê & Biểu đồ tăng trưởng, Đánh thức/Xóa hoàn Coin, **App Mặc Định `scope=all`**) | **Đã có** | `/api/admin/uid/apps` (hỗ trợ cả `uidString`/`token`/`scope=all`), `ctv/coin_history`, `sync_all_upstream`, `reconcile_uid_apps` (`web_server.py`, `api_client.py`, `admin.html`) | Đã test `scope=all` & `resolve_uid` username qua `test_ctv_spec_updates.py` và `test_uid_apps_reconcile.py` (`task-8878`) |
| Điều khiển API Partner `locket.jayteam.click` + Quản trị CTV2 | **Đã có** | `/api/admin/jayteam/*`, `/api/admin/ctv2/*` (`web_server.py`), `jayteam_client.py` | Đọc cấu hình, tra khách, đổi ID, gia hạn, bật/tắt 10 app |
| Backup/Restore ZIP (Re-auth 2 bước Super Admin), Audit Logs, Telemetry, Chế độ bảo trì, Mobile Preview | **Đã có** | `admin_api.py`, `database.py:3034-3170`, `admin.html` (`tab=mobile_preview`, `tab=database`, `tab=logs`) | Bảo vệ file nhạy cảm (`audit_logs`, `revoked_tokens`, `auth_bruteforce`) khi restore |

---

## 4. Thanh Toán, Database, Hạ Tầng & Hệ Thống DNS

| Tính năng | Trạng thái | Bằng chứng (File / Hàm) | Ghi chú & Giới hạn |
|---|---|---|---|
| Polling giao dịch ngân hàng (`thueapibank.vn` ACB / TPBank) | **Đã có** | `order_service.py:2352-2980` (`fetch_bank_transactions`, `check_bank_payments`), `bot.py:194` | Không có code SePay (chỉ còn biến mẫu `SEPAY_API_TOKEN` trong `.env.example`) |
| Khớp đơn theo `TMP...` / `ALO<N>` / số tiền lẻ MoMo + Thông báo Telegram 1-tap fallback | **Đã có** | `order_service.py:867-935`, `2950-2990`, `database.py:785-875` | Chống khớp nhầm `ALO1` vs `ALO10` và ngăn `recover_order_payments` bật lại đơn Admin đã hủy |
| Đồng bộ JSON ↔ PostgreSQL Cloud miễn phí (`ap_kv_store`, `ap_media_store`) | **Đã có** | `pg_sync.py` (`bootstrap_pull_to_dir`, `enqueue_json_sync`, `enqueue_media_*`) | Bù đắp việc Render Free không có Persistent Disk |
| Lưu trữ local nguyên tử + tự seed `DATA_DIR` | **Đã có** | `config.py:953-990` (`resolve_data_dir`, `ensure_data_dir_seeded`), `database.py:42-61` | File JSON cục bộ đồng bộ vào `data/` hoặc `/var/data` |
| Triển khai Render + Docker + Cloudflare Purge + Keep-Alive | **Một phần / Chưa xác minh trực tiếp** | `render.yaml`, `Dockerfile`, `.github/workflows/render-keepalive.yml`, `cloudflare_purge.py` | Disk `/var/data` trong `render.yaml` đang tắt (comment); máy chủ production thật **Chưa xác minh trực tiếp** |
| **AloPremiumShop DNS (`C:\Users\nguye\Downloads\Mobileconfig free`)** | **Chưa xác minh** | Bị `Access is denied` ngoài sandbox khi kiểm tra từ workspace `PremiumStores-main` | Chỉ xác minh được file `Free.mobileconfig` nằm trong `PremiumStores-main` (DoH `https://freelocket.2707226.xyz/dns-query` + `LocketGold Root CA`) và DNS V2 trả về từ `doh.2707226.xyz` / `locket.jayteam.click` |

---

## 5. Kết Quả Kiểm Thử Cục Bộ An Toàn (`2026-12-29`, Task `task-8878`)

*Tất cả test đều chạy hoàn toàn cục bộ với `tempfile` hoặc HTTP mock server nội bộ, không chạm DB thật hay gọi API thanh toán thật.*

| Kiểm tra | Phạm vi | Kết quả quan sát |
|---|---|---|
| `python -m py_compile` (15 file `.py`) | Cú pháp toàn bộ backend Python | **Đạt** (exit code `0`) |
| `test_ctv_spec_updates.py` (2 tests) | `resolve_uid -> create_subscription` username sync & `/api/uid/apps?scope=all` | **Đạt** (`2/2 OK`) |
| `test_force_reject_paid_review.py` (1 test) | Chặn 409 khi thiếu `force`, hủy cưỡng bức `paid_review`/`failed`, bảo vệ `recover_order_payments` | **Đạt** (`1/1 OK`) |
| `test_momo_auto_match.py` (2 tests) | Số tiền lẻ MoMo duy nhất, thăng hạng `TMP -> ALO`, hàng đợi Telegram fallback | **Đạt** (`2/2 OK`) |
| `test_paid_only_seq_and_lookup.py` (3 tests) | Không tiêu thụ số `ALO` / coupon khi chưa trả, ẩn đơn chưa trả khỏi lookup | **Đạt** (`3/3 OK`) |
| `test_uid_apps_reconcile.py` | Cú pháp JS inline `admin.html`, quy tắc bật/tắt app & hết hạn, fallback HTTP 500 | **Đạt** (`PASSED`) |
| `verify_web.py` | Cú pháp JS inline `index.html`, HTTP 200 `/`, `/huong-dan`, `/api/packages`, `/robots.txt`, `/sitemap.xml`, chặn `/.env` 403 | **Đạt** (`ALL VERIFICATION CHECKS PASSED`) |
