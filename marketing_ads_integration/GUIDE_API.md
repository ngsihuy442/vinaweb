# Hướng dẫn lấy Token cho Facebook và Google Ads

Sau đây là các bước để bạn lấy được các thông tin đăng nhập (Credentials) cần thiết cho Odoo.

---
EAAVE84sBZAz0BRJdgciTLhfYGDUiyNzzZAViJxDnDk3nEBrGY0YCHepLu24xNHmnsCvKfKwhIPZAJLcbpxNbhTeE1RRZA4cnMh2iObIx2CytoQvJkpHbEiQz86ZAZBneEwavDbkLofDo9WNguuyST1JB9v9sa1aet6dLh9EPOHqguHZAoR9I0ZA3c2rcjMAxrkLXR36A7JCg

## 1. Hướng dẫn chi tiết lấy Token Facebook Ads (Vĩnh viễn)

Việc lấy Token thông thường qua Developer Portal chỉ sống được 2 tháng. Để dùng cho hệ thống Odoo chạy ẩn (cron job) hàng ngày, **bạn bắt buộc phải lấy System User Token (Token hệ thống không bao giờ hết hạn).**

### Bước 1: Tạo Ứng dụng (App) kết nối
1. Truy cập [Facebook Developers](https://developers.facebook.com/) và Đăng nhập.
2. Nhấn nút **My Apps** (Ứng dụng của tôi) ở góc trên bên phải > Nút **Create App** (Tạo ứng dụng).
3. Chọn loại ứng dụng là **Business** (Ứng dụng Doanh nghiệp) > Nhấn **Next**.
4. Điền tên ứng dụng (VD: *Odoo ERP Ads Sync*) và nhập email liên hệ.
5. Ở phần **Business Account**, bắt buộc chọn tài khoản Trình quản lý kinh doanh (BM) chứa tài khoản quảng cáo của bạn > Nhấn **Create app**.
6. Tại bảng điều khiển App, tìm ô **Marketing API** và nhấn **Set up** (Thiết lập).

### Bước 2: Tạo System User (Người dùng hệ thống ẩn)
1. Truy cập vào **Cài đặt doanh nghiệp (Business Settings)** tại: `business.facebook.com/settings`
2. Ở menu bên trái, phần **Users (Người dùng)**, chọn **System Users (Người dùng hệ thống)**.
3. Bấm **Add (Thêm)**. Đặt tên (VD: `Odoo API User`) và chọn Role là **Admin (Quản trị viên hệ thống)** hoặc **Employee**. Nhấn tạo.

### Bước 3: Cấp quyền truy cập Tài khoản Quảng cáo cho System User
1. Vẫn ở màn hình của `Odoo API User` vừa tạo, nhấn nút **Add Assets (Thêm tài sản)**.
2. Cửa sổ hiện ra, chọn cột trái là **Ad Accounts (Tài khoản quảng cáo)**.
3. Tích chọn tài khoản quảng cáo bạn muốn theo dõi.
4. Ở cột bên phải, bật công tắc **Manage Ad Account (Quản lý TKQC)** hoặc ít nhất là **View Performance (Xem hiệu suất)** > Bấm **Lưu thay đổi**.

### Bước 4: Tạo Token (Access Token vĩnh viễn)
1. Nhấn nút **Generate New Token (Tạo token mới)** ngay tại màn hình System User đó.
2. Chọn ứng dụng (`Odoo ERP Ads Sync`) mà bạn đã tạo ở Bước 1.
3. Tích chọn các quyền (Permissions) cực kỳ quan trọng sau:
   - `ads_read` (Quyền đọc dữ liệu chiến dịch)
   - `read_insights` (Quyền đọc số tiền đã chi tiêu)
   - *Nếu cẩn thận bạn có thể chọn thêm `ads_management` và `business_management`*.
4. Bấm **Generate Token (Tạo)**.
5. **QUAN TRỌNG:** Một đoạn mã Token rất dài sẽ hiện ra. Hãy bôi đen và **Copy ngay lập tức** vì Facebook sẽ không bao giờ hiển thị lại đoạn mã này lần thứ 2. Đây là `fb_access_token` bạn cần điền vào Odoo.

### Bước 5: Lấy ID Tài khoản Quảng cáo
1. Mở [Trình quản lý quảng cáo (Ads Manager)](https://adsmanager.facebook.com/).
2. Nhìn lên thanh đường dẫn trang web (URL) của trình duyệt, bạn sẽ thấy đoạn: `?act=12345678901234...` . Hoặc bấm vào menu xổ xuống chọn Tài khoản quảng cáo, bạn sẽ thấy chữ `Tài khoản quảng cáo: ID 1234567890...`.
3. Lấy đúng phần số `12345678901234` (đừng copy chữ `act_` nhé). Đây chính là `fb_ad_account_id` bạn nhập vào Odoo.

---

## 2. Google Ads API

Lưu ý: Bạn nên có một tài khoản **MCC (Google Ads Manager Account)** để quản lý dễ dàng hơn.

### Bước 1: Lấy Developer Token
1. Đăng nhập vào tài khoản MCC Google Ads của bạn.
2. Vào **Tools & Settings** > **Setup** > **API Center**.
3. Điền thông tin và yêu cầu cấp **Developer Token**. (Lúc đầu bạn sẽ được cấp token ở trạng thái "Test Account", vẫn dùng được cho môi trường thử nghiệm).

### Bước 2: Tạo OAuth Client ID trên Google Cloud
1. Truy cập [Google Cloud Console](https://console.cloud.google.com/).
2. Tạo một Project mới.
3. Tìm và **Enable "Google Ads API"**.
4. Vào mục **APIs & Services** > **Credentials**.
5. Nhấn **Create Credentials** > **OAuth client ID**.
6. Chọn application type là **Desktop App** hoặc **Web Application**.
7. Bạn sẽ nhận được `Client ID` và `Client Secret`.

### Bước 3: Lấy Refresh Token
Google yêu cầu người dùng phải cấp quyền thủ công lần đầu để lấy Refresh Token (dùng lâu dài).
1. Bạn có thể sử dụng script mẫu của Google Ads Python library hoặc công cụ [OAuth2 Playground](https://developers.google.com/oauthplayground/).
2. Trong OAuth2 Playground, chọn scope là `https://www.googleapis.com/auth/adwords`.
3. Nhấn **Authorize APIs** và đăng nhập tài khoản Google Ads.
4. Nhấn **Exchange authorization code for tokens** để nhận `Refresh Token`.

### Bước 4: Lấy Customer ID
1. Đăng nhập Google Ads.
2. ID nằm ở góc trên bên phải trang web, có dạng `123-456-7890`. Hãy bỏ dấu gạch ngang khi nhập vào Odoo: `1234567890`.

---

## 3. Nhập vào Odoo

Sau khi có đủ thông tin, hãy vào Odoo: **Settings > Technical > System Parameters** và thêm các dòng sau:

| Key | Description |
| :--- | :--- |
| `marketing_ads.fb_access_token` | Facebook Token lấy ở bước 1.3 |
| `marketing_ads.fb_ad_account_id` | Facebook ID lấy ở bước 1.4 |
| `marketing_ads.gg_developer_token` | Token lấy ở bước 2.1 |
| `marketing_ads.gg_client_id` | Client ID lấy ở bước 2.2 |
| `marketing_ads.gg_client_secret` | Client Secret lấy ở bước 2.2 |
| `marketing_ads.gg_refresh_token` | Refresh Token lấy ở bước 2.3 |
| `marketing_ads.gg_customer_id` | Customer ID lấy ở bước 2.4 |
