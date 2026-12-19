# Kế hoạch: web giao hàng cho khách trên cloud (Supabase + Cloudflare Pages)

Tài liệu này để giao cho Claude Code làm **từng bước một**. Mỗi bước có: việc phải làm, file
nào, và **điều kiện xong** (chưa đạt thì chưa sang bước sau). Viết dựa trên bản nháp
"Web giao hàng robot: dựng giống web Tự học Tiếng Anh" (19/12/2026), đã sửa những chỗ bản
nháp không khớp với robot thật của dự án (xem mục 2).

Ngày: 19/12/2026 · Người yêu cầu: Hiệp · Repo: `Hiep-h/Tb4_VoiceNav`

> **Đổi sau khi dựng (Hiệp, 19/12):** web cloud **chỉ dành cho khách**, bỏ màn Vận hành (bước 8).
> Đơn đi thẳng về mission_manager (`tu_duyet = true`), **nhân viên duyệt / từ chối trên web
> laptop** (`CloudSync.decide`, `POST /api/cloud/{id}/approve|reject`), vì chỉ mission nối với
> robot. Bản đồ trên web khách vẫn do mission đẩy lên (mục 5). Các chỗ "vận hành trên web"
> bên dưới là thiết kế cũ.

---

## 0. Đọc trước khi làm (quy ước bắt buộc)

1. Trả lời và viết tài liệu bằng **tiếng Việt, ngắn gọn**.
2. Commit dưới tên `Hiep-h <hiepga05102005@gmail.com>`:
   `git -c user.name="Hiep-h" -c user.email="hiepga05102005@gmail.com" commit -m "..."`.
   **Không** thêm dòng `Co-Authored-By`, không ghi "Claude" trong commit hay PR.
3. Không sửa `docs/interfaces.md`, không ghi đè `destinations.yaml` của nhóm.
4. Python: `flake8 --max-line-length 99` sạch; mọi code không cần ROS phải có test pytest
   chạy được **không cần ROS** (CI repo nhóm dùng OpenCV 4.11, numpy < 2).
5. Mục nào quyết định không làm / để sau thì ghi vào README, mục
   "Đề xuất review không sửa hoặc để sau (và lý do)".
6. **Không bao giờ** dùng `service_role` key hay secret key của Supabase ở web, ở robot, hay
   trong repo. Web chỉ có Project URL + publishable key (`sb_publishable_...`). Robot dùng
   **tài khoản robot riêng** (email + mật khẩu) lưu trong file `.env` không commit.
7. Trước khi `git push`: `git pull --rebase` (Antigravity cũng đẩy vào repo này).
8. Mỗi bước xong: chạy test, commit, báo lại một đoạn ngắn: đã làm gì, test gì, còn gì.

---

## 1. Mục tiêu và giả định

**Mục tiêu (bản 1):** khách mở một link https cố định trên điện thoại (dùng 4G hay wifi nào
cũng được, không cần cùng mạng với robot), đăng nhập, đặt đơn "lấy ở trạm X, giao tới trạm
Y", theo dõi robot theo thời gian thực, và thấy mã QR + PIN để nhận hàng. Robot nhận đơn qua
cloud, chạy bằng **mission_manager hiện có** (Nav2, nút bấm, cử chỉ, QR/PIN, kiểm tra vật
cấm, tự về dock giữ nguyên). Web điều khiển trên laptop (`http://<IP>:8080`) vẫn giữ
nguyên cho người vận hành trong phòng.

**Giả định đã chọn (Hiệp chưa trả lời, có thể đổi sau):**

| Câu hỏi | Chọn | Lý do |
|---|---|---|
| Cloud | **Supabase** (Postgres + Auth + Realtime + Storage), vùng Singapore | Giống web học tiếng Anh, gói miễn phí đủ |
| Nơi đặt web | **Cloudflare Pages** (chính), GitHub Pages (dự phòng) | Giống web học; https sẵn, push là cập nhật |
| Khách đăng nhập | **Email + mật khẩu** của Supabase Auth, mở đăng ký; **đơn mới phải được duyệt** (có nút bật "tự duyệt") | Đăng nhập bằng số điện thoại cần nhà cung cấp SMS (tốn tiền). Duyệt đơn chặn người lạ gọi robot |
| Vị trí khách tự chọn (chạm bản đồ / QR "Tôi ở đây") | **Để giai đoạn 2** (mục 10), bản 1 chỉ chọn **trạm** | Phải sửa lõi mission_manager và kiểm tra an toàn điểm tới; làm sau khi bản 1 chạy ổn |
| Robot tự tìm người khi tới gần | **Giai đoạn 3** | Phụ thuộc giai đoạn 2 |
| Nơi để code | Thư mục mới **`cloud/`** trong repo `Tb4_VoiceNav` + một module trong `mission_manager` | Cầu nối phải chạy cùng mission_manager; một repo dễ quản lý |

---

## 2. Những chỗ bản nháp PDF phải sửa (đừng chép nguyên)

| Bản nháp | Vấn đề | Làm thế này |
|---|---|---|
| `robot_bridge.py` gửi thẳng mục tiêu cho Nav2 | Robot đã có **mission_manager** điều khiển Nav2. Hai nơi cùng ra lệnh Nav2 sẽ giành nhau; mất luôn nút bấm, cử chỉ, QR/PIN, vật cấm, tự về dock | Cầu nối **chạy trong mission_manager**, tạo đơn bằng `bridge.request({'intent': 'CREATE_DELIVERY', ...}, actor)` như web laptop đang làm. Không đụng Nav2 |
| `time.sleep(10)` trong callback Nav2 | Chặn luồng ROS, robot đứng hình 10 s | Không cần: mission_manager đã chờ bỏ hàng (nút 3/4, 👍, giọng nói) |
| Trạng thái `cho_duyet → da_xep → dang_lay → dang_giao → da_giao` | Thiếu bước chờ bỏ hàng / chờ nhận hàng mà robot thật có | Dùng bảng trạng thái ở mục 4.3 (ánh xạ 1-1 với `core.py`) |
| Vận hành sửa `stations` trên web | Toạ độ trạm thật nằm trong file trạm của robot (`$DEST`). Hai nơi sửa sẽ lệch nhau → robot đi sai chỗ | **Robot là nguồn sự thật**: cầu nối đẩy danh sách trạm lên cloud; web chỉ đọc |
| Dừng khẩn = web ghi `robots.trang_thai = 'dung_khan'` | Robot cũng ghi `trang_thai` mỗi giây → ghi đè lẫn nhau | Tách cột **`lenh`** (web ghi) và **`trang_thai`** (robot ghi) |
| Policy "robot cập nhật chính nó" cho sửa mọi cột | Robot có thể tự đổi `tai_khoan` | Cấp quyền sửa **theo cột** (`grant update (cột,...)`) |
| Người nhận là `uuid` | Khách không biết uuid của nhau | Khách nhập **tên** (bắt buộc) và **email** người nhận (không bắt buộc); trigger tự tìm tài khoản theo email |
| Không có PIN / QR | Robot thật xác thực người nhận bằng QR + PIN | Bảng `order_secrets` (chỉ người gửi đọc được, tự chuyển cho người nhận; Hiệp chốt 19/12) |
| Vị trí robot qua Broadcast | Thư viện realtime Python cần 3.11 (Humble là 3.10); Broadcast qua REST phức tạp hơn | Bản 1: ghi `robots.x, y, yaw` mỗi **2 s** (đủ mượt cho bản đồ, ~43 000 lần ghi/ngày khi chạy suốt, trong hạn mức miễn phí) |

---

## 3. Kiến trúc

```
Điện thoại khách ──https──▶ Cloudflare Pages (cloud/web: HTML/CSS/JS tĩnh)
        │                         │ supabase-js (publishable key)
        └──────── https / websocket ───────▶ Supabase
                                              ├ Auth: khách, vận hành, tài khoản robot
                                              ├ Postgres + RLS: orders, robots, stations, ...
                                              ├ Realtime: orders, robots, order_events
                                              └ Storage: ảnh bản đồ (bucket maps)
                                                    ▲
                                    https (REST), chỉ gọi ra ngoài
                                                    │
Laptop robot: mission_manager_node ── luồng cloud (mission_manager/cloud.py)
              │  bridge.request(...) / bridge.snapshot()
              ▼
         MissionCore ── Nav2, HMI, cử chỉ, QR/PIN, vật cấm (như cũ)
```

- Robot **không cần IP công khai**, không mở cổng: cầu nối chỉ gọi ra Supabase.
- Web **không bao giờ** nói thẳng với robot.
- Mất mạng: robot làm tiếp đơn đang chạy; web hiện "Robot mất kết nối" (dựa vào
  `robots.cap_nhat` cũ hơn 10 s). Nút dừng khẩn thật vẫn là nút trên robot.

---

## 4. Dữ liệu trên Supabase

### 4.1. Các bảng

| Bảng | Giữ gì | Ai ghi |
|---|---|---|
| `profiles` | `id` (= auth.users), `ten`, `vai_tro` ∈ `nguoi_dung`, `van_hanh`, `robot` | Chính người đó sửa `ten`; `vai_tro` chỉ đổi bằng SQL |
| `settings` | Một dòng: `tu_duyet` (bool) | Vận hành |
| `robots` | `id`, `ten`, `tai_khoan`, `trang_thai`, `lenh`, `pin`, `x`, `y`, `yaw`, `chi_tiet`, `cap_nhat` | Robot: trạng thái/vị trí; vận hành: `lenh` |
| `stations` | `id`, `ten`, `x`, `y`, `yaw`, `robot_id`, `an` | **Chỉ robot** (đồng bộ từ file trạm) |
| `maps` | `robot_id`, `resolution`, `origin_x`, `origin_y`, `width`, `height`, `version`, `png_path` | Chỉ robot |
| `orders` | đơn hàng (mục 4.2) | Khách tạo; robot / vận hành đổi trạng thái |
| `order_secrets` | `order_id`, `pin`, `qr_text` | Chỉ robot của đơn đó |
| `order_events` | nhật ký mỗi lần đổi trạng thái | Trigger tự ghi |

### 4.2. Cột của `orders`

`id` (bigint identity), `nguoi_gui` (uuid, mặc định `auth.uid()`), `ten_nguoi_nhan` (text,
bắt buộc, ≤ 40), `email_nguoi_nhan` (text, có thể trống), `nguoi_nhan` (uuid, trigger tự điền
theo email), `tram_lay`, `tram_giao` (text, tham chiếu `stations`, phải khác nhau), `ghi_chu`
(≤ 200), `trang_thai`, `chi_tiet` (text: "Đang tránh người", "Tạm dừng: ...", để hiện cho
khách), `ly_do` (lý do lỗi / huỷ / từ chối), `robot_id`, `delivery_id` (mã đơn bên
mission_manager, unique), `tao_luc`, `cap_nhat`.

### 4.3. Trạng thái đơn và ánh xạ với robot

| `orders.trang_thai` | Nghĩa (hiện cho khách) | Trạng thái `core.py` |
|---|---|---|
| `cho_duyet` | Chờ duyệt | — (chưa tới robot) |
| `da_xep` | Đã duyệt, chờ robot | — hoặc `PENDING` (đã vào hàng đợi robot) |
| `dang_toi_lay` | Robot đang tới trạm lấy | `TO_PICKUP` |
| `cho_bo_hang` | Robot đã tới, mời bỏ hàng | `WAIT_LOADING` |
| `dang_giao` | Đang giao | `TO_DROPOFF` |
| `cho_nhan` | Robot đã tới, mời nhận hàng (QR/PIN) | `WAIT_UNLOADING` |
| `da_giao` | Đã giao xong | `COMPLETED` |
| `huy` | Đã huỷ | `CANCELLED` |
| `loi` | Không giao được | `FAILED` |
| *(giữ nguyên trạng thái trước)* | ghi `chi_tiet` = "Tạm dừng" / "Đang bị chặn đường" | `PAUSED`, `BLOCKED` |

Chuyển trạng thái hợp lệ (trigger kiểm tra, sai thì `raise exception`):

- khách: chỉ qua hàm `huy_don` (từ `cho_duyet`, `da_xep`, `dang_toi_lay` → `huy`);
- vận hành: `cho_duyet → da_xep | huy`; mọi trạng thái chưa kết thúc → `huy | loi`;
- robot: đi tới theo thứ tự `da_xep → dang_toi_lay → cho_bo_hang → dang_giao → cho_nhan →
  da_giao` (cho phép nhảy bước khi bỏ lỡ cập nhật, **không** đi lùi), và → `huy | loi`;
- `da_giao`, `huy`, `loi` là trạng thái cuối, không đổi nữa.

### 4.4. File `cloud/supabase/schema.sql` (chạy một lần trong SQL Editor)

Claude Code viết đầy đủ theo khung dưới đây. **Điều kiện xong** ở bước 1 (mục 8).

```sql
-- ===== hồ sơ và vai trò =====
create table public.profiles (
  id uuid primary key references auth.users on delete cascade,
  ten text check (char_length(ten) <= 40),
  vai_tro text not null default 'nguoi_dung'
    check (vai_tro in ('nguoi_dung','van_hanh','robot')),
  tao_luc timestamptz default now()
);
create or replace function public.my_role() returns text
  language sql stable security definer set search_path = public
  as $$ select vai_tro from profiles where id = auth.uid() $$;

create or replace function public.tao_profile() returns trigger
  language plpgsql security definer set search_path = public as $$
begin
  insert into profiles(id, ten) values (new.id, split_part(new.email, '@', 1));
  return new;
end $$;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function tao_profile();

create table public.settings (
  id int primary key default 1 check (id = 1),
  tu_duyet boolean not null default false
);
insert into settings default values;

-- ===== robot, trạm, bản đồ =====
create table public.robots (
  id text primary key,
  ten text not null,
  tai_khoan uuid unique references auth.users,
  trang_thai text not null default 'offline'
    check (trang_thai in ('offline','roi','dang_chay','sac_pin','loi','dung_khan')),
  lenh text check (lenh in ('dung_khan','tiep_tuc')),   -- vận hành ghi, robot đọc
  pin int, x double precision, y double precision, yaw double precision,
  chi_tiet text, cap_nhat timestamptz default now()
);
create or replace function public.my_robot() returns text
  language sql stable security definer set search_path = public
  as $$ select id from robots where tai_khoan = auth.uid() $$;

create table public.stations (
  id text primary key, ten text not null,
  x double precision not null, y double precision not null, yaw double precision default 0,
  robot_id text references robots, an boolean not null default false,
  cap_nhat timestamptz default now()
);
create table public.maps (
  robot_id text primary key references robots,
  resolution double precision not null, origin_x double precision not null,
  origin_y double precision not null, width int not null, height int not null,
  version int not null default 1, png_path text not null, cap_nhat timestamptz default now()
);

-- ===== đơn =====
create table public.orders (
  id bigint generated always as identity primary key,
  nguoi_gui uuid not null default auth.uid() references auth.users,
  ten_nguoi_nhan text not null check (char_length(ten_nguoi_nhan) between 1 and 40),
  email_nguoi_nhan text check (email_nguoi_nhan is null or char_length(email_nguoi_nhan) <= 120),
  nguoi_nhan uuid references auth.users,
  tram_lay text not null references stations, tram_giao text not null references stations,
  ghi_chu text check (ghi_chu is null or char_length(ghi_chu) <= 200),
  trang_thai text not null default 'cho_duyet' check (trang_thai in
    ('cho_duyet','da_xep','dang_toi_lay','cho_bo_hang','dang_giao','cho_nhan',
     'da_giao','huy','loi')),
  chi_tiet text, ly_do text,
  robot_id text references robots, delivery_id text unique,
  tao_luc timestamptz default now(), cap_nhat timestamptz default now(),
  check (tram_lay <> tram_giao)
);
create table public.order_secrets (
  order_id bigint primary key references orders on delete cascade,
  pin text not null, qr_text text not null
);
create table public.order_events (
  id bigint generated always as identity primary key,
  order_id bigint references orders on delete cascade,
  trang_thai text, ghi_chu text, boi uuid default auth.uid(), luc timestamptz default now()
);
```

Các trigger / hàm phải viết thêm trong cùng file (Claude Code viết thân hàm):

1. `orders_truoc_khi_them` (**before insert**, security definer):
   - người gọi phải có `vai_tro` `nguoi_dung` hoặc `van_hanh` (robot không đặt đơn);
   - ép `nguoi_gui = auth.uid()`, `robot_id = null`, `delivery_id = null`, `ly_do = null`;
   - `trang_thai = 'da_xep'` nếu `settings.tu_duyet`, ngược lại `'cho_duyet'`;
   - tìm `nguoi_nhan` trong `auth.users` theo `lower(email) = lower(new.email_nguoi_nhan)`;
   - chặn lạm dụng: người đó đang có **≥ 2 đơn chưa kết thúc** hoặc **≥ 10 đơn trong 24 giờ**
     → `raise exception 'Bạn đã đặt quá nhiều đơn'`;
   - hai trạm phải tồn tại và `an = false`.
2. `orders_kiem_tra_chuyen` (**before update**): kiểm tra bảng chuyển ở mục 4.3 theo
   `my_role()`; robot chỉ sửa đơn có `robot_id = my_robot()`; cập nhật `cap_nhat = now()`.
3. `orders_ghi_nhat_ky` (**after insert or update**): khi `trang_thai` hoặc `chi_tiet` đổi →
   thêm dòng `order_events` (ghi chú = `chi_tiet` hoặc `ly_do`).
4. `huy_don(p_id bigint)` (security definer): chỉ `nguoi_gui = auth.uid()`, chỉ từ
   `cho_duyet`, `da_xep`, `dang_toi_lay`; đặt `ly_do = 'Người gửi huỷ'`.
5. `duyet_don(p_id bigint, p_dong_y boolean, p_ly_do text)` (security definer): chỉ
   `van_hanh`; `cho_duyet → da_xep` hoặc `→ huy` kèm lý do.
6. `nhan_don_tiep(p_robot text) returns orders` (security definer): kiểm
   `p_robot = my_robot()`; lấy đơn `da_xep` có `robot_id is null` cũ nhất
   `for update skip locked`, gán `robot_id = p_robot` (**giữ** `trang_thai = 'da_xep'`), trả
   về đơn đó (hoặc null).

Quyền (RLS bật cho **mọi** bảng; `grant` theo cột):

```sql
alter table profiles enable row level security;   -- ... và mọi bảng khác
revoke update on robots, orders, stations, maps, profiles from authenticated;
grant update (ten) on profiles to authenticated;
grant update (trang_thai, pin, x, y, yaw, chi_tiet, cap_nhat, lenh) on robots to authenticated;
grant update (trang_thai, chi_tiet, ly_do, delivery_id) on orders to authenticated;
grant update (ten, x, y, yaw, an, cap_nhat) on stations to authenticated;
grant update (resolution, origin_x, origin_y, width, height, version, png_path, cap_nhat)
  on maps to authenticated;
```

| Bảng | select | insert | update | delete |
|---|---|---|---|---|
| profiles | chính mình, vận hành | (trigger) | chính mình (cột `ten`) | — |
| settings | mọi người đã đăng nhập | — | vận hành | — |
| robots | mọi người đã đăng nhập | vận hành | robot: dòng của mình, cột `lenh` chỉ được đặt về `null` (trigger kiểm tra); vận hành: cột `lenh` | vận hành |
| stations, maps | mọi người đã đăng nhập | robot (`robot_id = my_robot()`) | robot của dòng đó | — |
| orders | người gửi, người nhận, vận hành, robot của đơn | khách (qua trigger 1) | robot của đơn, vận hành (qua trigger 2) | — |
| order_secrets | người gửi, người nhận, vận hành | robot của đơn | robot của đơn | — |
| order_events | ai xem được đơn đó | (trigger) | — | — |

Realtime: `alter publication supabase_realtime add table orders, robots, order_events;`
(**không** thêm `order_secrets`).

Storage: bucket `maps`, **private**; policy đọc cho `authenticated`; ghi cho robot vào thư mục
`<robot_id>/`.

File phụ `cloud/supabase/seed.sql` (chạy sau khi tạo tài khoản): tạo robot `r1` gắn với
`robot1@<tên-nhóm>.local`, đặt `vai_tro = 'robot'`; đặt `van_hanh` cho email của Hiệp.

---

## 5. Cầu nối trên laptop robot: `mission_manager/mission_manager/cloud.py`

Module **không import rclpy** (để test được), chạy trong một luồng của `mission_manager_node`.

### 5.1. Cấu hình

- Tham số node `cloud_env` (mặc định `''` = tắt). Ví dụ `~/.tb4_mission/cloud.env`
  (chmod 600, **không** nằm trong repo), mẫu ở `cloud/robot.env.example`:
  ```
  SUPABASE_URL=https://<project>.supabase.co
  SUPABASE_KEY=sb_publishable_...
  ROBOT_EMAIL=robot1@nhom.local
  ROBOT_PASSWORD=...
  ROBOT_ID=r1
  ```
- `demo.launch.py` và `mission.launch.py`: thêm arg `cloud_env` (mặc định `''`).
- Thư viện: chỉ `requests` (có sẵn trên Ubuntu 22.04), REST thuần, timeout 10 s.

### 5.2. Các lớp

1. `SupaRest(url, key, email, password, http=requests)`: `login()` (grant_type=password),
   tự `refresh_token` trước khi hết hạn 60 s, `get(table, query)`, `patch(table, filter,
   data)`, `upsert(table, rows, on_conflict)`, `rpc(name, args)`, `upload(bucket, path,
   bytes, content_type)`. Lỗi mạng → ném `CloudError`, không làm chết luồng.
2. `CloudSync(supa, bridge, robot_id, clock=time.monotonic)`: toàn bộ logic, gọi
   `step()` mỗi 1 s. Có thể truyền `bridge` giả để test.

### 5.3. Việc `step()` làm (theo thứ tự)

| # | Việc | Chi tiết |
|---|---|---|
| 1 | Đăng nhập / làm mới token | Lỗi → ghi log một lần, thử lại sau 5 s, 10 s, 30 s (lùi dần) |
| 2 | Lần đầu và khi `bridge.stations` đổi: **đẩy trạm** | `upsert stations` (id, ten = `name`, x, y, yaw, robot_id). Trạm không còn trong file → `an = true`. Bỏ trạm dock `S` |
| 3 | Lần đầu và khi `bridge.map_meta['version']` đổi: **đẩy bản đồ** | `upload maps/<robot_id>/map-<version>.png` từ `bridge.map_png()`; `upsert maps` |
| 4 | Mỗi 2 s: **nhịp tim robot** | `patch robots` : `trang_thai` (`dung_khan` nếu `snap['estop']`; `dang_chay` nếu có đơn chạy; `sac_pin` nếu `power.charging`; còn lại `roi`), `pin = power.percent`, `x, y, yaw` từ `snap['robot']`, `chi_tiet`, `cap_nhat = now()` |
| 5 | **Lệnh từ web** | Đọc `robots.lenh`: `dung_khan` và robot chưa dừng → `bridge.request({'intent': 'EMERGENCY_STOP'}, actor_van_hanh)`; `tiep_tuc` và đang dừng → `RELEASE_STOP`. Sau khi làm xong thì `patch lenh = null` (cầu nối được phép xoá `lenh`, không được đặt) |
| 6 | **Nhận đơn mới** | Khi hàng đợi robot (`snap['queue']`) < 2 và không dừng khẩn: `rpc nhan_don_tiep(p_robot)`. Có đơn → `bridge.request({'intent': 'CREATE_DELIVERY', 'source_station': tram_lay, 'destination_station': tram_giao, 'recipient': ten_nguoi_nhan}, Actor(f'web: {ten người gửi}', OPERATOR, 'CLOUD'))`. `ACCEPTED` → `patch orders delivery_id`. `REJECTED/INVALID` → `trang_thai = 'loi'`, `ly_do` = lý do của robot |
| 7 | **Bù sau khi khởi động lại** | Đơn của robot này có `delivery_id is null` và `trang_thai = 'da_xep'` → tạo lại như (6). Đơn có `delivery_id` mà robot không còn biết (core không có) và chưa kết thúc → `loi`, `ly_do = 'Robot khởi động lại giữa đơn'` |
| 8 | **Đẩy trạng thái** | Với mỗi đơn cloud chưa kết thúc của robot này: tìm đơn core theo `delivery_id` (`core.orders`), ánh xạ theo mục 4.3, khác thì `patch` (`trang_thai`, `chi_tiet`, `ly_do`). Chỉ patch khi đổi |
| 9 | **PIN / QR** | Đơn core có `verify_required` → `upsert order_secrets` (`pin`, `qr_text = order.qr_text`) một lần |
| 10 | **Huỷ từ cloud** | Đơn cloud `huy` mà đơn core chưa kết thúc → `bridge.request({'intent': 'CANCEL', 'delivery_id': ...}, actor)` |

Ghi chú:
- Actor cloud dùng role `OPERATOR` để được tạo / huỷ đơn; kênh `'CLOUD'` (thêm vào chỗ
  `Actor.label` xử lý kênh nếu cần, hiện `label` mặc định dùng `user`). Kiểm tra
  `core.py` xem `channel` mới có làm đổi quyền gì không; thêm test.
- Không bao giờ gửi toạ độ từ cloud cho robot ở bản 1: robot chỉ nhận **mã trạm có trong file
  trạm của nó**; mã lạ thì core tự từ chối.
- Log ngắn, không lặp: mất mạng chỉ báo một lần, có mạng lại báo một lần.
- `snapshot` thêm khoá `cloud`: `{on, online, last_ok, error, robot_id}` để web laptop hiện
  "Cloud: đã kết nối / mất kết nối".

### 5.4. Robot giả để làm web khi chưa có robot: `cloud/tools/fake_robot.py`

Dùng `SupaRest` + `CloudSync` với một `FakeBridge` (không ROS): có 3 trạm A, B, C, ảnh bản đồ
nhỏ vẽ bằng Pillow; đơn tự đi qua các trạng thái mỗi 5 s (`TO_PICKUP → WAIT_LOADING →
TO_DROPOFF → WAIT_UNLOADING → COMPLETED`), toạ độ robot chạy dần giữa các trạm, có PIN.
Chạy: `python3 cloud/tools/fake_robot.py --env ~/.tb4_mission/cloud.env`.

### 5.5. Test (`mission_manager/test/test_cloud.py`, không cần mạng)

`FakeHttp` ghi lại mọi request và trả JSON soạn sẵn. Phải có:

1. đăng nhập rồi tự làm mới token khi gần hết hạn;
2. đẩy trạm: đúng cột, bỏ dock, trạm bị xoá thành `an = true`;
3. nhận đơn → `CREATE_DELIVERY` đúng trạm / người nhận → `delivery_id` được ghi;
4. robot từ chối đơn → cloud `loi` + lý do;
5. ánh xạ đủ mọi trạng thái mục 4.3, PAUSED/BLOCKED chỉ đổi `chi_tiet`;
6. chỉ patch khi trạng thái đổi (không ghi lặp);
7. PIN ghi một lần;
8. huỷ từ cloud → `CANCEL` ở core;
9. `lenh = dung_khan` → `EMERGENCY_STOP`, rồi xoá `lenh`;
10. mất mạng: `step()` không ném lỗi, đơn core vẫn chạy, có mạng lại thì đẩy trạng thái mới nhất;
11. khởi động lại: đơn `da_xep` chưa có `delivery_id` được tạo lại; đơn có `delivery_id` lạ → `loi`;
12. hàng đợi robot đã 2 đơn → không gọi `nhan_don_tiep`.

---

## 6. Web khách: `cloud/web/`

HTML + CSS + JS thuần (giống web học), **mobile-first**, không build. supabase-js (2.120.1) và
`qrcode-generator` (1.4.4) **chép vào `cloud/web/vendor/`** (đã làm ở vòng 28: không phụ thuộc
CDN, bản cố định). Tái dùng màu, cỡ chữ, các bước 4 chấm của trang `/m` hiện có
(`mission_manager/static/m.css`, `m.js`).

### 6.1. File

```
cloud/
  web/
    index.html        một trang, các "màn" ẩn/hiện bằng JS
    app.js            logic (supabase-js)
    app.css
    config.js         SUPABASE_URL + publishable key (được commit: là key công khai)
    version.json      {"v": "<commit ngắn>"} để báo "Có bản mới"
    _headers          Cloudflare: Cache-Control no-cache cho index.html, version.json
  supabase/schema.sql, seed.sql
  tools/fake_robot.py, rls_check.py
  robot.env.example
  README.md           cách dựng từ đầu (mục 9)
```

### 6.2. Các màn hình

| Màn | Ai thấy | Nội dung |
|---|---|---|
| Đăng nhập / Đăng ký | Chưa đăng nhập | Email, mật khẩu, tên hiển thị; "Quên mật khẩu" (Supabase gửi mail) |
| Gửi hàng | Đã đăng nhập | Chọn trạm lấy, trạm giao (danh sách từ `stations`, `an = false`), tên người nhận (bắt buộc), email người nhận (không bắt buộc), ghi chú. Nút Gửi. Hiện lỗi của trigger (quá nhiều đơn...) bằng câu dễ hiểu |
| Đơn của tôi | Đã đăng nhập | Danh sách đơn mình gửi **và** đơn gửi cho mình; mới nhất trên cùng |
| Chi tiết đơn | Người gửi / người nhận | 4 bước (Tới lấy → Bỏ hàng → Đang giao → Tới nơi), câu hướng dẫn theo trạng thái (lấy từ `m.js`), `chi_tiet`, bản đồ nhỏ có chấm robot + 2 trạm, nhật ký (`order_events`). Khi `cho_nhan`: **mã QR to nền trắng + PIN** (đọc `order_secrets`). Nút **Huỷ** khi còn huỷ được |
| Vận hành | `van_hanh` | Đơn chờ duyệt (Duyệt / Từ chối + lý do), công tắc **Tự duyệt**, robot: trực tuyến?, pin, trạng thái, nút **Dừng khẩn** / **Cho chạy tiếp** (ghi `robots.lenh`), danh sách mọi đơn |

Bản đồ: tải ảnh từ Storage (`createSignedUrl`), đổi mét → điểm ảnh:
`px = (x - origin_x) / resolution`, `py = height - (y - origin_y) / resolution`.

Thời gian thực: một kênh `postgres_changes` cho `orders` (lọc theo quyền nhờ RLS), `robots`,
`order_events`. Mất kết nối → hiện dải "Đang kết nối lại…" và tải lại dữ liệu khi có mạng.
Robot "mất kết nối" khi `now - robots.cap_nhat > 10 s`.

Yêu cầu chất lượng: chữ ≥ 16 px, nút cao ≥ 48 px, chạy tốt ở bề ngang 360 px, chế độ tối,
không lỗi console, mọi trạng thái rỗng / đang tải / lỗi đều có câu hiện ra.

---

## 7. Bảo mật và an toàn

- Chỉ publishable key ở web; RLS bật cho mọi bảng **trước** khi gửi link cho ai.
- `cloud/tools/rls_check.py`: đăng nhập 2 tài khoản thường + 1 vận hành + 1 robot (mật khẩu
  lấy từ biến môi trường), kiểm tra tự động:
  - A không đọc được đơn / PIN của B;
  - khách không sửa được `orders.trang_thai`, `robots.lenh`, `stations`;
  - khách không đặt quá 2 đơn đang chạy;
  - robot không sửa được đơn của robot khác, không đặt được `lenh`, không đặt đơn;
  - đơn đã `da_giao` không đổi được nữa.
- `.env` trong `.gitignore`. Lỡ đẩy mật khẩu robot lên GitHub → đổi mật khẩu ngay.
- Khi Cloudflare xin quyền GitHub: chỉ cấp **đúng repo này**.
- Nút dừng khẩn trên web chỉ là phụ (trễ 1–3 s); nút dừng thật là nút trên robot.
- Gói miễn phí Supabase **tạm dừng dự án sau 7 ngày không hoạt động**: mở dashboard trước
  buổi demo.

---

## 8. Các bước làm (Claude Code làm lần lượt, mỗi bước một commit)

| Bước | Việc | Điều kiện xong |
|---|---|---|
| **1** | Viết `cloud/supabase/schema.sql`, `seed.sql` đầy đủ (mục 4) | Hiệp chạy trên Supabase không lỗi; bảng / hàm / policy hiện trong dashboard |
| **2** | `cloud/tools/rls_check.py` (mục 7) | Hiệp chạy: mọi mục **ĐẠT** |
| **3** | `mission_manager/cloud.py` + `test_cloud.py` (mục 5.1–5.3, 5.5) | 12 test qua, flake8 sạch, test cũ vẫn qua |
| **4** | Gắn vào `mission_manager_node` (luồng, tham số `cloud_env`), launch arg, khoá `cloud` trong snapshot + dòng "Cloud" trên web laptop | `cloud_env` trống: không đổi gì so với trước (test cũ qua) |
| **5** | `cloud/tools/fake_robot.py` (mục 5.4) | Chạy với Supabase thật: đơn tạo bằng SQL đi hết các trạng thái |
| **6** | Web: đăng nhập, gửi hàng, đơn của tôi (mục 6) | Với robot giả: đặt đơn trên điện thoại → thấy đủ 4 bước chạy |
| **7** | Web: chi tiết đơn, bản đồ, QR + PIN, huỷ | Mã QR trên điện thoại đọc được bằng `qr_node`/OpenCV ra đúng `TB4:<delivery_id>:<pin>` |
| **8** | Web: màn vận hành (duyệt, tự duyệt, dừng khẩn) | Bấm Dừng khẩn trên web → robot giả / robot thật dừng trong ≤ 3 s |
| **9** | Cloudflare Pages + `version.json` + `_headers`; `cloud/README.md` (mục 9) | Link `*.pages.dev` mở được bằng 4G |
| **10** | Chạy với robot thật (sim trước nếu được) | 3 đơn liền A→B, B→C, C→A đi đúng, trạng thái trên web khớp robot, QR nhận hàng được |
| **11** | Tài liệu: README (mục mới), HUONG_DAN_CHAY (mục mới), INTERFACE.md (bảng cloud), REVIEW_LOG ("chờ Antigravity review") | Antigravity review |

Bước 1–2 phải xong trước; bước 3–5 và 6–8 làm song song được (dùng robot giả).

---

## 9. Hiệp làm tay trên các trang web (một lần)

Claude Code **không** tự tạo tài khoản dịch vụ. Hiệp làm, rồi đưa Project URL + publishable
key (không đưa secret key):

1. **Supabase**: supabase.com → New project (vùng Singapore) → SQL Editor dán `schema.sql` →
   Run. Authentication → Sign In / Providers: bật Email (lúc thử có thể tắt "Confirm email").
   Authentication → Users → Add user: `robot1@<nhóm>.local` (mật khẩu dài, ngẫu nhiên).
   SQL Editor chạy `seed.sql` (sửa email của mình). Storage → tạo bucket `maps` (private).
   Project Settings → API Keys: chép **Project URL** và **publishable key**.
2. **Cloudflare Pages**: Workers & Pages → Create → Pages → Connect to Git → chỉ chọn repo
   `Tb4_VoiceNav` → Framework: None, Build command:
   `echo "{\"v\": \"$CF_PAGES_COMMIT_SHA\"}" > cloud/web/version.json`, Build output directory:
   `cloud/web` → Save and Deploy. Chép link `*.pages.dev`, quay lại Supabase → Authentication
   → URL Configuration: Site URL = link đó, Redirect URLs thêm `link/**`.
3. **Laptop robot**: tạo `~/.tb4_mission/cloud.env` theo `cloud/robot.env.example`,
   `chmod 600`, rồi `ros2 launch mission_manager demo.launch.py ... cloud_env:=$HOME/.tb4_mission/cloud.env`.

---

## 10. Giai đoạn 2: khách chọn vị trí của mình (làm sau khi bản 1 chạy)

GPS điện thoại không dùng được trong nhà, nên khách **tự báo vị trí**:

- **A. Chạm lên bản đồ**: màn Gửi hàng có nút "Lấy hàng ở chỗ tôi" → bản đồ, chạm một điểm →
  web đổi điểm ảnh → mét (công thức mục 6.2) → gửi `lay_x, lay_y` (thêm cột vào `orders`,
  `lay_kieu` ∈ `tram`, `diem`).
- **B. Quét QR "Tôi ở đây"**: bảng `diem_qr(id, ten, x, y, yaw)` do robot đồng bộ (như trạm);
  mã QR dán ở mỗi điểm chứa link `https://<site>/?diem=<id>` → mở web là điền sẵn vị trí.
- **Kiểm tra an toàn ở robot** (bắt buộc, cloud không được tin):
  - điểm phải là ô trống trên map, cách vật cản ≥ 0,35 m (dùng lại `pose_search` / lưới map
    của `robot_bringup`); không đạt thì dời tới ô trống gần nhất trong 1 m, không có thì từ chối;
  - nằm trong **vùng cho phép** (đa giác trong file trạm, ví dụ `allowed_area:`) và ngoài
    **vùng cấm** (`keepout:`);
  - lõi mission_manager: `CREATE_DELIVERY` nhận thêm `source_pose` / `destination_pose`, tạo
    "trạm tạm" `P<id đơn>` chỉ sống trong đơn đó; test riêng cho từng trường hợp từ chối.
- **Giai đoạn 3 (C)**: tới gần điểm thì dùng nhận diện người tiến lại cách người ~1 m.

---

## 11. Không làm ở bản 1

- Đăng nhập bằng số điện thoại / OTP (cần nhà cung cấp SMS trả tiền).
- Nhiều robot chạy cùng lúc (bảng đã hỗ trợ `robot_id`, nhưng cầu nối và web chỉ thử 1 robot).
- Thông báo đẩy (push notification) khi hàng tới; bản 1 chỉ cập nhật trên trang đang mở.
- Sửa toạ độ trạm trên web (robot là nguồn sự thật).
