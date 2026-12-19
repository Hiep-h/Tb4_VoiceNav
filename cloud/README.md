# Web giao hàng cho khách trên cloud (Supabase + Cloudflare Pages)

**Đang chạy: https://robot-giao-hang.pages.dev** (Supabase `ftyovmhjidpyoainbsjn`, Singapore; Cloudflare Pages `robot-giao-hang`).

Khách mở một link https cố định trên điện thoại (4G hay wifi nào cũng được), đăng nhập, gửi
hàng từ trạm này tới trạm khác, theo dõi robot và lấy mã QR + PIN nhận hàng. Robot nhận đơn qua
Supabase, chạy bằng mission_manager như mọi đơn khác. Kế hoạch đầy đủ:
[`docs/KE_HOACH_WEB_CLOUD.md`](../docs/KE_HOACH_WEB_CLOUD.md).

```
cloud/
  web/                  trang tĩnh, Cloudflare Pages phát thư mục này
    index.html app.js app.css db.js config.js version.json _headers
    vendor/             supabase-js 2.120.1, qrcode-generator 1.4.4 (MIT, không dùng CDN)
  supabase/schema.sql   bảng, trigger, quyền (chạy một lần)
  supabase/seed.sql     robot r1 + tài khoản vận hành
  tools/fake_robot.py   robot giả để làm / thử web khi chưa có robot
  tools/rls_check.py    kiểm tra quyền trên project Supabase thật
  tests/                thử schema trên Postgres cục bộ, bản giả để xem giao diện
  robot.env.example     mẫu file khoá của robot
```

Cầu nối nằm trong `mission_manager/mission_manager/cloud.py` (bật bằng `cloud_env:=...`).

## Dựng từ đầu (làm một lần, ~30 phút)

### 1. Supabase

1. supabase.com → **New project**, vùng **Singapore**, đặt mật khẩu database và cất riêng.
2. **SQL Editor** → dán toàn bộ `supabase/schema.sql` → **Run**. Không có lỗi là xong
   (bucket `maps` cho ảnh bản đồ cũng được tạo luôn).
3. **Authentication → Sign In / Providers**: bật **Email**. Lúc thử có thể tắt
   **Confirm email** để đăng ký xong vào được ngay.
4. **Authentication → Users → Add user**: `robot1@nhom.local`, mật khẩu dài ngẫu nhiên
   (`openssl rand -base64 24`). Đây là tài khoản của robot, không phải của người.
5. Tự đăng ký tài khoản của mình (ở bước 2.4 khi web đã lên, hoặc **Add user**).
6. **SQL Editor** → dán `supabase/seed.sql`, sửa 2 email → **Run**. Kết quả phải có 1 robot
   `co_tai_khoan = true` và 1 `van_hanh`.
7. **Project Settings → API Keys**: chép **Project URL** và **Publishable key**
   (`sb_publishable_...`). **Không** dùng secret key / service_role key ở đâu cả.

### 2. Web lên Cloudflare Pages

1. Sửa `web/config.js`: `SUPABASE_URL`, `SUPABASE_KEY` (publishable), commit, push.
2. dash.cloudflare.com → **Workers & Pages → Create → Pages → Connect to Git**, chỉ cấp quyền
   repo `Tb4_VoiceNav`.
3. Cấu hình build:
   - Framework preset: **None**
   - Build command: `echo "{\"v\": \"$CF_PAGES_COMMIT_SHA\"}" > cloud/web/version.json`
     (để web đang mở biết có bản mới và hiện nút **Tải lại**)
   - Build output directory: `cloud/web`
4. Environment variables: `SKIP_DEPENDENCY_INSTALL` = `1` (không thì Cloudflare tự cài `requirements.txt` của robot, biên dịch numpy rất lâu). **Save and Deploy** → link dạng `https://<tên>.pages.dev`. Mỗi lần push lên `main` web tự
   cập nhật sau khoảng 1 phút.
5. Quay lại Supabase → **Authentication → URL Configuration**: Site URL = link đó; Redirect
   URLs thêm `https://<tên>.pages.dev/**` (cho thư đặt lại mật khẩu, xác nhận email).

Dự phòng khi Cloudflare có sự cố: GitHub Pages (Settings → Pages) phát thư mục `cloud/web`
qua một workflow chép thư mục, hoặc chạy tạm trên laptop `python3 -m http.server -d cloud/web`.

### 2b. Đăng nhập bằng Google (sau khi có link `.pages.dev`)

1. https://console.cloud.google.com → tạo project → **APIs & Services → OAuth consent screen**:
   External, tên app "Robot giao hàng", email hỗ trợ; Publish app (để ai cũng đăng nhập được).
2. **Credentials → Create credentials → OAuth client ID** → Web application.
   Authorized redirect URI: `https://<project>.supabase.co/auth/v1/callback` (Supabase hiện sẵn
   ở Authentication → Sign In / Providers → Google).
3. Supabase → Authentication → Providers → **Google**: bật, dán Client ID và Client secret
   (tự dán, không gửi vào chat) → Save.
4. Authentication → URL Configuration: Site URL = link `.pages.dev`, thêm nó vào Redirect URLs.
5. Tài khoản vận hành: đăng nhập web bằng Google một lần, rồi chạy phần `van_hanh` trong
   `seed.sql` (tài khoản phải có trước thì mới gán quyền được).

### 3. Robot (hoặc robot giả)

```bash
mkdir -p ~/.tb4_mission
cp cloud/robot.env.example ~/.tb4_mission/cloud.env
nano ~/.tb4_mission/cloud.env        # URL, publishable key, email + mật khẩu robot1, ROBOT_ID=r1
chmod 600 ~/.tb4_mission/cloud.env
```

- **Robot giả** (không cần ROS): `python3 cloud/tools/fake_robot.py --env ~/.tb4_mission/cloud.env`
  (thêm `--verify` để thử mã QR / PIN). Nó đẩy 3 trạm giả A, B, C và bản đồ vẽ sẵn lên cloud.
- **Robot thật**: `ros2 launch mission_manager demo.launch.py ... cloud_env:=$HOME/.tb4_mission/cloud.env`.
  Web laptop hiện chip **Cloud: đã kết nối**. Trạm và bản đồ thật được đẩy lên tự động.

### 4. Kiểm tra quyền (trước khi đưa link cho người khác)

Tạo 2 tài khoản khách thử (A, B), rồi:

```bash
python3 cloud/tools/rls_check.py --env ~/.tb4_mission/rls_check.env
```

Mọi dòng phải **ĐẠT** (mẫu file env nằm đầu `rls_check.py`). Chạy khi hàng đợi robot trống.

## Thử khi chưa có Supabase

```bash
python3 -m pytest -q cloud/tests          # schema trên Postgres cục bộ (cần quyền postgres)
python3 -m pytest -q mission_manager/test/test_cloud.py
```

Xem giao diện với dữ liệu giả: mở `web/index.html` qua một server tĩnh và chèn
`tests/mock_db.js` trước `db.js` (cách làm trong phần kiểm thử của REVIEW_LOG vòng 28):
`?as=none` (chưa đăng nhập), `?as=khach`, thêm `&live=1` để robot chạy.

## Lưu ý vận hành

- Gói miễn phí Supabase **tạm dừng project sau 7 ngày không hoạt động**: mở dashboard trước
  buổi demo.
- Nút **Dừng khẩn** trên web chỉ là phụ (trễ 1–3 s). Nút dừng thật là nút trên robot.
- Lỡ đẩy mật khẩu robot lên GitHub: đổi mật khẩu ngay trong Supabase (xoá commit không đủ).
- Web khách chỉ cho khách. Đơn mới đi thẳng về mission_manager (`settings.tu_duyet = true`,
  `seed.sql`) và **nhân viên duyệt trên web laptop** (thẻ "Đơn từ web khách chờ duyệt"); từ
  chối thì khách thấy "Nhân viên không duyệt: <lý do>". Mission phải chạy với `cloud_env` thì
  đơn mới tới được (trước đó đơn hiện "Đang chuyển đơn tới hệ thống điều phối robot").
