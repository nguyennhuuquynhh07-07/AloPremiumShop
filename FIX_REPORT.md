# FIX REPORT – KHẮC PHỤC TOÀN BỘ 8 LỖI FINAL AUDIT

**Ngày hoàn thành:** 2026-12-04  
**Phạm vi thực hiện:** Sửa triệt để toàn bộ 8 lỗi được phê duyệt từ `FINAL_AUDIT_REPORT.md`, chạy bộ kiểm thử cô lập đầy đủ và đối chiếu lại 53 endpoint.  
**Tuân thủ ràng buộc:** Không commit/push Git, không thay đổi dữ liệu thật `data/*.json`, không chỉnh `.env`/`ADMIN_PIN`/cấu hình Render đang chạy, không gọi API thanh toán/kích hoạt thật, không chuyển sang PostgreSQL/Redis.

---

## 1. Tổng hợp kết quả khắc phục 8/8 lỗi

| # | Mức độ | Mô tả lỗi gốc | Trạng thái | Tóm tắt giải pháp đã triển khai |
|---|---|---|---|---|
| **1** | **HIGH** | Mất dữ liệu JSON & backup khi Render restart/redeploy; các module dùng đường dẫn `data/` rời rạc | **ĐÃ SỬA (8/8 – mã nguồn sẵn sàng; cần thao tác gắn Disk thủ công trên Render)** | Thống nhất `DATA_DIR` từ `config.py` (`resolve_data_dir()` ưu tiên env `DATA_DIR` -> `/var/data` nếu đã mount -> `./data`); bổ sung `ensure_data_dir_seeded()` copy file `.json` mặc định còn thiếu (như `frames.json`) mà **không ghi đè** dữ liệu đã tồn tại. Đồng bộ toàn bộ `database.py`, `admin_security.py`, `web_server.py`. Cập nhật `render.yaml` & `Dockerfile` (`EXPOSE 8080`, `VOLUME ["/var/data"]`, block `disk:` mẫu có hướng dẫn thủ công, không tự ý bật gói trả phí). |
| **2** | **HIGH** | Cho phép PIN qua query string / JSON body bỏ qua CSRF & CORS mở `*` trên `/api/admin/*` | **ĐÃ SỬA** | `_authenticate_admin_request()` chỉ chấp nhận `Authorization: Bearer <session_token>` (loại bỏ hoàn toàn xác thực PIN qua query `?pin=`, JSON `body["pin"]`, header `X-Admin-PIN`, trừ `/api/admin/login`). `_require_permission(..., require_csrf=True)` luôn kiểm tra `X-CSRF-Token`, kể cả multipart `/api/admin/ctv/filters/upload`, `/api/upload_frame_image` và `/api/admin/logout`. Giới hạn CORS `/api/admin/*` qua `_resolve_allowed_admin_origin()` (chỉ nhận origin khớp `WEBSITE_URL`, `Host`, `.onrender.com`, `localhost` hoặc `ALLOWED_ADMIN_ORIGINS`, từ chối origin lạ). |
| **3** | **HIGH** | Lưu `ADMIN_PIN` thô trong `sessionStorage` & tự động re-login ngầm khi session hết hạn/thu hồi | **ĐÃ SỬA** | Xóa `currentPin`, `sessionStorage.setItem('admin_pin', ...)`, `X-Admin-PIN` và `{ pin: currentPin }` khỏi toàn bộ `admin.html`; chủ động `sessionStorage.removeItem('admin_pin')` để dọn dữ liệu cũ. Khi session trả `401`, xóa sạch session state và quay về màn hình `#loginSection` bắt buộc đăng nhập lại (đổi `verifyAndLoad` thành `verifySessionAndLoad` không re-login ngầm). |
| **4** | **MEDIUM** | `/api/admin/system_info` chỉ kiểm tra quyền `analytics` (để `STAFF` xem) & nhiều POST route cũ thiếu Audit Log | **ĐÃ SỬA** | Đổi `/api/admin/system_info` sang `_require_permission("system_settings")` (chặn `403` với `STAFF` và `ADMIN`). Bổ sung `self._audit_admin(...)` cho toàn bộ POST route còn thiếu: `add_code`, `manual_activate`, `update_order_account`, `test_sepay`, `ctv/frames`, `ctv/frames/delete`, `ctv/captions`, `ctv/captions/delete`, `ctv/filters/toggle`, `ctv/filters/upload`, `ctv/filters/upload_url`, `ctv/sync_frame_library`, `sync_all_upstream`, `dismiss_upstream_alert`, `/api/upload_frame_image` (luồng admin). |
| **5** | **MEDIUM** | `_require_vip_or_admin` không hỗ trợ `Authorization: Bearer <session_token>` | **ĐÃ SỬA** | Cập nhật `_require_vip_or_admin()` trong `web_server.py` kiểm tra header `Authorization: Bearer ...` qua `_require_admin()`, bỏ qua kiểm tra PIN header/query cũ; cập nhật `window.fetch` ở `admin.html` tự đính kèm Bearer token khi gọi `/api/features/*` và `/api/upload_frame_image`. |
| **6** | **MEDIUM** | Token thu hồi `_REVOKED_TOKENS` & khóa brute-force chỉ nằm trong RAM (mất khi restart), thiếu dọn stale buckets | **ĐÃ SỬA** | Lưu bền vững danh sách `jti` thu hồi tại `DATA_DIR/revoked_tokens.json` (`_sync_revoked_tokens_locked`), kèm trường `tokens_valid_after` theo user (tự vô hiệu mọi token cũ khi đổi mật khẩu, khóa tài khoản hoặc đổi role). Lưu bền vững `_ADMIN_PIN_FAILS` / `_ADMIN_PIN_BANNED` tại `DATA_DIR/auth_bruteforce.json` và hạ ngưỡng dọn stale cache `_IP_REQUESTS` / `_IP_BANNED` / `_UPLOAD_REQUESTS` (> 500 entries). |
| **7** | **MEDIUM** | Sai lệch `disabled_features` giữa Web/Bot (`reset_device`, `coupon`, `free_tier`) & lỗi UI RBAC trên `admin.html` | **ĐÃ SỬA** | Bot Telegram (`handlers/user_handlers.py`) kiểm tra `db.is_feature_enabled("reset_device")` & `"coupon"`; `database.py` đồng bộ 2 chiều `free_enabled` ↔ `free_tier` trong `disabled_features`. `index.html` đồng bộ `seo_description`, ẩn/hiện nút theo `disabled_features` (`reset_device`, `coupon`, `free_tier`, `studio`), `disabled_products` và khóa nút thanh toán khi `payments_enabled === false`. `admin.html` thêm `getFirstPermittedTab()` tự chuyển tab đầu tiên hợp lệ nếu `STAFF` không có quyền `analytics`, và ẩn nút Xóa theo `a.role !== 'SUPER_ADMIN'` (bảo vệ cả `supernnq`). |
| **8** | **LOW** | `restore_db_backup` không giữ `admin_security._SEC_LOCK` và có thể ghi đè `admin_accounts.json` | **ĐÃ SỬA** | `database.restore_db_backup()` giữ đồng thời `admin_security.security_lock()` và `_db_lock`; mặc định bảo vệ không ghi đè `admin_accounts.json` (`restore_admin_accounts=False`), `audit_logs.json`, `revoked_tokens.json`, `auth_bruteforce.json`; gọi lại `admin_security.sync_env_super_admin()` sau khi khôi phục. |

**Tổng kết:** **8/8 lỗi đã được khắc phục hoàn chỉnh trong mã nguồn.**

---

## 2. Danh sách các file đã thay đổi

1. [config.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/config.py#L140-L194) — Bổ sung `BASE_DIR`, `resolve_data_dir()`, `DATA_DIR`, `ensure_data_dir_seeded()` và gắn `DB_ORDERS`, `DB_STATS` theo `DATA_DIR`.
2. [database.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/database.py#L14-L32) — Toàn bộ `DB_*`, `DATA_DIR_PATH`, `BACKUPS_DIR` dùng `config.DATA_DIR`; đồng bộ `is_free_tier_enabled`/`set_free_tier_enabled` với `disabled_features`; nâng cấp `restore_db_backup` dùng `security_lock()` + bảo vệ `admin_accounts.json`, `audit_logs.json`, `revoked_tokens.json`, `auth_bruteforce.json`.
3. [admin_security.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/admin_security.py#L21-L32) — Dùng `config.DATA_DIR`, thêm `DB_REVOKED_TOKENS` (`revoked_tokens.json`), `tokens_valid_after` theo tài khoản, `security_lock()`, `sync_env_super_admin()`.
4. [admin_api.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/admin_api.py#L541-L553) — Siết `/api/admin/logout` kiểm tra Bearer + CSRF trước khi thu hồi token.
5. [web_server.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/web_server.py#L52-L960) — Dùng `DATA_DIR` cho `frames.json` & `auth_bruteforce.json`; dọn stale IP rate-limit; siết Bearer-only & CSRF-only (xóa PIN bypass); giới hạn CORS `/api/admin/*`; hỗ trợ Bearer trong `_require_vip_or_admin`; đổi quyền `/api/admin/system_info` -> `system_settings`; bổ sung `_audit_admin` cho các route POST quản trị còn thiếu.
6. [admin.html](file:///c:/Users/nguye/Downloads/PremiumStores-main/admin.html#L2160-L2644) — Loại bỏ hoàn toàn `admin_pin` / `currentPin` / `X-Admin-PIN` / tự re-login ngầm; đính kèm Bearer + CSRF cho `/api/admin/*`, `/api/upload_frame_image`, `/api/features/*`; tự chọn tab hợp lệ đầu tiên; kiểm tra `system_settings` trước khi gọi `/api/admin/system_info`; ẩn nút Xóa theo `a.role !== 'SUPER_ADMIN'`.
7. [index.html](file:///c:/Users/nguye/Downloads/PremiumStores-main/index.html#L4895-L4952) — Đồng bộ `seo_description`, `disabled_features` (`reset_device`, `coupon`, `free_tier`, `studio`), `disabled_products`, và khóa nút thanh toán khi `payments_enabled === false`.
8. [handlers/user_handlers.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/handlers/user_handlers.py#L1945-L2395) — Chặn `/resetspotify`, `cb_user_reset_spotify_menu`, `/coupon`, `cb_coupon` khi feature tương ứng bị tắt trong `disabled_features`.
9. [keyboards.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/keyboards.py#L13-L246) — Đồng bộ `main_menu_kb()`, `plan_kb()`, `payment_kb()`, `orders_kb()` theo `disabled_products`, `disabled_plans`, `disabled_features` (`free_tier`, `coupon`, `reset_device`).
10. [handlers/admin_handlers.py](file:///c:/Users/nguye/Downloads/PremiumStores-main/handlers/admin_handlers.py#L62-L73) — Bổ sung trạng thái Web / Bot / Thanh toán / Disk storage ngay trong menu `/admin` trên Telegram.
11. [render.yaml](file:///c:/Users/nguye/Downloads/PremiumStores-main/render.yaml#L1-L21) — Khai báo env `DATA_DIR` và bổ sung template block `disk:` (comment sẵn để không tự phát sinh chi phí) cho Render Persistent Disk.
12. [Dockerfile](file:///c:/Users/nguye/Downloads/PremiumStores-main/Dockerfile#L11-L18) — Thêm `EXPOSE 8080` và `VOLUME ["/var/data"]` (không tạo cứng `/var/data` trong image để tránh nhận diện sai khi chưa mount).

*(Không sửa bất kỳ file nào trong `data/*.json` hoặc `.env`; SHA-256 của 9/9 file `data/*.json` trước và sau kiểm thử giữ nguyên 100%.)*

---

## 3. Kết quả kiểm thử sau khi sửa

| Bộ kiểm thử | Phạm vi | Kết quả | Chi tiết thực tế |
|---|---|---|---|
| `python -m py_compile` | 13 file `.py` cốt lõi & handlers | **PASS** | 0 lỗi cú pháp Python (`config.py`, `database.py`, `admin_security.py`, `admin_api.py`, `web_server.py`, `bot.py`, `order_service.py`, `api_client.py`, `keyboards.py`, `utils.py`, `keep_alive.py`, `handlers/user_handlers.py`, `handlers/admin_handlers.py`). |
| `node --check` | Toàn bộ inline `<script>` của `admin.html` & `index.html` | **PASS** | 0 lỗi cú pháp JavaScript. |
| Đối chiếu Endpoint (`audit_cross_check.py`) | Toàn bộ `fetch('/api/...')` trong `admin.html` & route backend | **PASS** | **53/53 endpoint** khớp backend; tất cả route POST `/api/admin/*` (trừ `/api/admin/login`) có `auth=True` và `csrf=True`. |
| `fix1_unified_data_dir_seed` | Khởi tạo `DATA_DIR` tách biệt & seed không ghi đè | **PASS** | `db.DATA_DIR_PATH == adm_sec.DATA_DIR == config.DATA_DIR`, tự seed `frames.json`, không ghi đè file đã chỉnh. |
| `fix2_no_pin_bypass_and_cors` | Gửi `?pin=`, `body.pin`, `X-Admin-PIN` & Origin lạ lên `/api/admin/*` | **PASS** | Query/Body/Header PIN đều trả `401`; Origin `https://evil.attacker` không có `Access-Control-Allow-Origin`; Origin `https://alopremium.shop` được phép. |
| `fix2_csrf_all_admin_posts` | Gọi toàn bộ **43 route POST quản trị** với Bearer hợp lệ nhưng thiếu `X-CSRF-Token` | **PASS** | **43/43 route trả HTTP 403**, 0 route lọt qua. |
| `fix3_fix7_admin_html_security_and_ui` | Kiểm tra tĩnh `admin.html` | **PASS** | Không còn `sessionStorage.setItem('admin_pin'...)`, `currentPin`, `X-Admin-PIN`; có `getFirstPermittedTab()` và `a.role !== 'SUPER_ADMIN'`. |
| `fix4_rbac_and_audit_logs` | Ma trận RBAC (`STAFF`, `ADMIN`, `SUPER_ADMIN`) & Audit Log | **PASS** | `/api/admin/system_info`: `STAFF=403`, `ADMIN=403`, `SUPER_ADMIN=200`; `/api/admin/settings` `ADMIN=403`; Audit Log ghi nhận `add_code`, `manual_activate`, `dismiss_upstream_alert`. |
| `fix5_vip_or_admin_bearer` | Bearer token trên `/api/frames` & `/api/features/symbols` (mock CTV) | **PASS** | `STAFF` Bearer trả `200`, ẩn danh trả `403`. |
| `fix6_persistent_revoke_and_bruteforce` | Logout -> giả lập restart server; đổi mật khẩu; 5 lần sai PIN -> giả lập restart | **PASS** | Token đã logout vẫn bị từ chối `401` sau restart; token cũ bị vô hiệu `401` ngay khi đổi mật khẩu; IP sai quá 5 lần vẫn bị khóa `429` sau restart. |
| `fix7_feature_sync_web_and_bot` | `disabled_features`, `disabled_products`, `disabled_plans`, `menu_links`, Bot ON/OFF, `/admin` status, tương thích DB JSON | **PASS** | `free_off=True`, web `/api/check_coupon` & `/api/reset_spotify` trả `403`, Bot `/resetspotify`, `/coupon`, `keyboards.py` đồng bộ đúng, `/api/admin/bot/control` `disable`/`enable` trả `200`, `index.html` đồng bộ đủ (`menu_links`, `btnOpenPayment`), `db.get_db_overview()` có `storage_mode` và không có file lỗi. |
| `fix8_safe_restore_protects_security` | Tạo backup & test Restore từ file `.zip` chứa `admin_accounts.json`/`revoked_tokens.json`/`audit_logs.json` giả mạo | **PASS** | Restore trả `200`, khôi phục `codes.json`, bỏ qua toàn bộ 4 file bảo mật (`admin_accounts.json`, `audit_logs.json`, `auth_bruteforce.json`, `revoked_tokens.json`), tài khoản & token thu hồi vẫn nguyên vẹn. |
| `production_data_intact` & `no_secret_leaked` | Kiểm tra SHA-256 `data/*.json` & quét secret | **PASS** | 9/9 file `data/*.json` không thay đổi (SHA-256 khớp 100%); 0 secret (`ADMIN_PIN`, `BOT_TOKEN`, `SEPAY_API_TOKEN`, ...) lộ trong code/report. |

---

## 4. Hướng dẫn cấu hình Render Persistent Disk thủ công (BẮT BUỘC TRƯỚC KHI DEPLOY PRODUCTION)

Thông tin dịch vụ hiện tại trong `render.yaml`:
- **Service type:** `web` (`runtime: python`, tên `locket-gold-bot`, `startCommand: python bot.py`, `healthCheckPath: /health`).
- **Yêu cầu hạ tầng Render:** Persistent Disk của Render **chỉ khả dụng từ gói trả phí Starter trở lên** (Free plan chỉ dùng ổ đĩa ephemeral, sẽ mất dữ liệu mỗi khi restart/redeploy).
- **Mount Path chuẩn:** `/var/data` (đồng bộ với `config.resolve_data_dir()` và `VOLUME ["/var/data"]` trong `Dockerfile`).

### Các bước thực hiện thủ công trên Render Dashboard (khi sẵn sàng nâng cấp / triển khai):
1. Mở **Render Dashboard** -> chọn Web Service **locket-gold-bot**.
2. Kiểm tra gói dịch vụ (**Instance Type**): nếu đang ở **Free**, cần nâng cấp tối thiểu lên **Starter** mới có mục **Disks**.
3. Vào mục **Disks** -> bấm **Add Disk**:
   - **Name:** `premiumstores-data`
   - **Mount Path:** `/var/data`
   - **Size:** tối thiểu `1 GB`
4. Vào mục **Environment** -> cập nhật hoặc thêm biến môi trường:
   - `DATA_DIR` = `/var/data`
   - *(Khuyến nghị nếu dùng domain khác ngoài `WEBSITE_URL`)* `ALLOWED_ADMIN_ORIGINS` = `https://alopremium.shop`
5. *(Tùy chọn nếu giữ dữ liệu lịch sử đang có trên máy local trước khi khởi động lần đầu)* Sau khi gắn Disk lần đầu, dùng Render Shell hoặc tab Database Restore trên `/admin` để upload/khôi phục các bảng dữ liệu JSON hiện tại vào `/var/data` (các file mặc định trong `data/*.json` như `frames.json` sẽ được `config.ensure_data_dir_seeded()` tự chép vào `/var/data` nếu chưa có).
6. *(Nếu deploy bằng Render Blueprint `render.yaml`)* Có thể mở comment block `disk:` trong `render.yaml` và đổi `DATA_DIR` thành `/var/data` trước khi sync Blueprint.

---

## 5. Vấn đề / Giới hạn kiểm thử còn tồn tại

1. **Chưa gắn Persistent Disk thực tế trên Render** (tuân thủ chỉ thị không tự ý đổi cấu hình production hoặc phát sinh chi phí): nếu bấm deploy ngay lên môi trường Free/ephemeral mà chưa làm Mục 4, container restart vẫn làm mất dữ liệu phát sinh mới.
2. **Chưa test Live với API ngoài & giao dịch thật:** Luồng gọi thật `my.sepay.vn`, `locket.2707226.xyz` (`create_subscription`), Telegram `run_polling` trên mạng thực và click trực tiếp trên trình duyệt thật chưa chạy trên server production do quy định không gọi giao dịch thật & không deploy.

---

## 6. Trạng thái cuối cùng

> **TRẠNG THÁI: READY FOR DEPLOY** *(đối với mã nguồn — **với điều kiện bắt buộc** người vận hành hoàn tất bước gắn Persistent Disk `/var/data` và đặt `DATA_DIR=/var/data` thủ công trên Render trước khi chạy production để bảo toàn dữ liệu JSON).*
