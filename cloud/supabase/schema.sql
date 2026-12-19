-- Web giao hàng robot: dữ liệu trên Supabase (docs/KE_HOACH_WEB_CLOUD.md mục 4).
-- Dán toàn bộ file vào Supabase → SQL Editor → Run (một lần, trên project mới).
-- Sau đó tạo tài khoản robot rồi chạy seed.sql.
--
-- Nguyên tắc:
--   * mọi bảng bật Row Level Security; web chỉ có publishable key;
--   * quyền sửa cấp THEO CỘT (grant update (cột...)), trigger kiểm tra chuyển trạng thái;
--   * robot là nguồn sự thật cho trạm và bản đồ; web chỉ đọc;
--   * web ghi robots.lenh (dừng khẩn), robot ghi robots.trang_thai: không ghi đè nhau.

-- ============================================================ hồ sơ, vai trò
create table public.profiles (
  id uuid primary key references auth.users on delete cascade,
  ten text check (ten is null or char_length(ten) <= 40),
  vai_tro text not null default 'nguoi_dung'
    check (vai_tro in ('nguoi_dung', 'van_hanh', 'robot')),
  tao_luc timestamptz not null default now()
);

create or replace function public.my_role() returns text
  language sql stable security definer set search_path = public
  as $$ select vai_tro from public.profiles where id = auth.uid() $$;

create or replace function public.tao_profile() returns trigger
  language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles(id, ten)
  values (new.id, left(coalesce(nullif(new.raw_user_meta_data ->> 'ten', ''),
    nullif(new.raw_user_meta_data ->> 'full_name', ''),       -- Google
    nullif(new.raw_user_meta_data ->> 'name', ''), split_part(new.email, '@', 1)), 40))
  on conflict (id) do nothing;
  return new;
end $$;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.tao_profile();

create table public.settings (
  id int primary key default 1 check (id = 1),
  tu_duyet boolean not null default false        -- true: đơn mới vào thẳng hàng đợi robot
);
insert into public.settings default values;

-- ============================================================ robot, trạm, bản đồ
create table public.robots (
  id text primary key,
  ten text not null,
  tai_khoan uuid unique references auth.users,
  trang_thai text not null default 'offline'
    check (trang_thai in ('offline', 'roi', 'dang_chay', 'sac_pin', 'loi', 'dung_khan')),
  lenh text check (lenh in ('dung_khan', 'tiep_tuc')),   -- vận hành ghi, robot đọc rồi xoá
  pin int check (pin is null or pin between 0 and 100),
  x double precision, y double precision, yaw double precision,
  chi_tiet text check (chi_tiet is null or char_length(chi_tiet) <= 120),
  cap_nhat timestamptz not null default now()
);

create or replace function public.my_robot() returns text
  language sql stable security definer set search_path = public
  as $$ select id from public.robots where tai_khoan = auth.uid() $$;

create table public.stations (
  id text primary key,
  ten text not null check (char_length(ten) <= 60),
  x double precision not null, y double precision not null, yaw double precision not null default 0,
  robot_id text references public.robots,
  an boolean not null default false,             -- trạm không còn trong file trạm của robot
  cap_nhat timestamptz not null default now()
);

create table public.maps (
  robot_id text primary key references public.robots,
  resolution double precision not null, origin_x double precision not null,
  origin_y double precision not null, width int not null, height int not null,
  version int not null default 1, png_path text not null,
  cap_nhat timestamptz not null default now()
);

-- ============================================================ đơn
create table public.orders (
  id bigint generated always as identity primary key,
  nguoi_gui uuid not null default auth.uid() references auth.users,
  ten_nguoi_gui text,                             -- trigger điền từ profiles (người nhận thấy được)
  ten_nguoi_nhan text not null check (char_length(ten_nguoi_nhan) between 1 and 40),
  email_nguoi_nhan text check (email_nguoi_nhan is null or char_length(email_nguoi_nhan) <= 120),
  nguoi_nhan uuid references auth.users,          -- trigger tìm theo email
  tram_lay text not null references public.stations,
  tram_giao text not null references public.stations,
  ghi_chu text check (ghi_chu is null or char_length(ghi_chu) <= 200),
  trang_thai text not null default 'cho_duyet' check (trang_thai in
    ('cho_duyet', 'da_xep', 'dang_toi_lay', 'cho_bo_hang', 'dang_giao', 'cho_nhan',
     'da_giao', 'huy', 'loi')),
  chi_tiet text check (chi_tiet is null or char_length(chi_tiet) <= 120),
  ly_do text check (ly_do is null or char_length(ly_do) <= 200),
  robot_id text references public.robots,
  delivery_id text unique,                        -- mã đơn bên mission_manager
  tao_luc timestamptz not null default now(),
  cap_nhat timestamptz not null default now(),
  check (tram_lay <> tram_giao)
);
create index orders_nguoi_gui on public.orders (nguoi_gui, tao_luc desc);
create index orders_nguoi_nhan on public.orders (nguoi_nhan);
create index orders_cho_robot on public.orders (trang_thai, robot_id, tao_luc);

create table public.order_secrets (
  order_id bigint primary key references public.orders on delete cascade,
  pin text not null check (pin ~ '^[0-9]{4}$'),
  qr_text text not null check (char_length(qr_text) <= 120)
);

create table public.order_events (
  id bigint generated always as identity primary key,
  order_id bigint not null references public.orders on delete cascade,
  trang_thai text, ghi_chu text,
  boi uuid default auth.uid(),
  luc timestamptz not null default now()
);
create index order_events_order on public.order_events (order_id, luc);

-- ============================================================ trigger: đơn
create or replace function public.orders_truoc_khi_them() returns trigger
  language plpgsql security definer set search_path = public as $$
declare
  r text := public.my_role();
  n_active int; n_day int;
begin
  if r is null or r not in ('nguoi_dung', 'van_hanh') then
    raise exception 'Tài khoản này không đặt đơn được';
  end if;
  new.nguoi_gui := auth.uid();
  new.ten_nguoi_gui := (select ten from public.profiles where id = auth.uid());
  new.robot_id := null; new.delivery_id := null; new.ly_do := null; new.chi_tiet := null;
  new.tao_luc := now(); new.cap_nhat := now();
  new.trang_thai := case when (select tu_duyet from public.settings where id = 1)
                         then 'da_xep' else 'cho_duyet' end;
  new.ten_nguoi_nhan := btrim(new.ten_nguoi_nhan);
  new.email_nguoi_nhan := nullif(lower(btrim(coalesce(new.email_nguoi_nhan, ''))), '');
  new.nguoi_nhan := (select id from auth.users
                     where lower(email) = new.email_nguoi_nhan limit 1);
  if not exists (select 1 from public.stations where id = new.tram_lay and not an)
     or not exists (select 1 from public.stations where id = new.tram_giao and not an) then
    raise exception 'Trạm không tồn tại hoặc đang tạm ẩn';
  end if;
  if r = 'nguoi_dung' then                          -- chặn gọi robot liên tục
    select count(*) into n_active from public.orders
      where nguoi_gui = new.nguoi_gui and trang_thai not in ('da_giao', 'huy', 'loi');
    if n_active >= 2 then
      raise exception 'Bạn đang có 2 đơn chưa xong, chờ xong rồi đặt tiếp';
    end if;
    select count(*) into n_day from public.orders
      where nguoi_gui = new.nguoi_gui and tao_luc > now() - interval '24 hours';
    if n_day >= 10 then
      raise exception 'Bạn đã đặt 10 đơn trong 24 giờ, thử lại sau';
    end if;
  end if;
  return new;
end $$;
create trigger orders_truoc_khi_them before insert on public.orders
  for each row execute function public.orders_truoc_khi_them();

-- Chuyển trạng thái hợp lệ (mục 4.3). Khách chỉ huỷ qua huy_don(); vận hành duyệt / huỷ /
-- báo lỗi; robot chỉ đi tới (được nhảy bước, không đi lùi) hoặc huỷ / lỗi.
create or replace function public.orders_kiem_tra_chuyen() returns trigger
  language plpgsql security definer set search_path = public as $$
declare
  r text := public.my_role();
  me text := public.my_robot();
  tien text[] := array['da_xep', 'dang_toi_lay', 'cho_bo_hang', 'dang_giao', 'cho_nhan', 'da_giao'];
begin
  if new.nguoi_gui is distinct from old.nguoi_gui or new.tram_lay is distinct from old.tram_lay
     or new.tram_giao is distinct from old.tram_giao or new.tao_luc is distinct from old.tao_luc then
    raise exception 'Không sửa được thông tin gốc của đơn';
  end if;
  if r = 'robot' then
    if coalesce(old.robot_id, new.robot_id) is distinct from me then
      raise exception 'Không phải đơn của robot này';
    end if;
  end if;
  if new.robot_id is distinct from old.robot_id then
    if not (r = 'van_hanh' or (r = 'robot' and old.robot_id is null and new.robot_id = me)) then
      raise exception 'Không đổi được robot của đơn';
    end if;
  end if;
  if new.delivery_id is distinct from old.delivery_id and old.delivery_id is not null then
    raise exception 'Đơn đã có mã bên robot';
  end if;
  if new.trang_thai is distinct from old.trang_thai then
    if old.trang_thai in ('da_giao', 'huy', 'loi') then
      raise exception 'Đơn đã kết thúc';
    end if;
    if r = 'van_hanh' then
      if not ((old.trang_thai = 'cho_duyet' and new.trang_thai in ('da_xep', 'huy'))
              or new.trang_thai in ('huy', 'loi')) then
        raise exception 'Vận hành chỉ duyệt, huỷ hoặc báo lỗi đơn';
      end if;
    elsif r = 'robot' then
      if not (new.trang_thai in ('huy', 'loi')
              or coalesce(array_position(tien, new.trang_thai), 0)
                 > coalesce(array_position(tien, old.trang_thai), 99)) then
        raise exception 'Robot không chuyển được % → %', old.trang_thai, new.trang_thai;
      end if;
    elsif r = 'nguoi_dung' then
      if not (new.trang_thai = 'huy' and old.nguoi_gui = auth.uid()
              and old.trang_thai in ('cho_duyet', 'da_xep', 'dang_toi_lay')) then
        raise exception 'Không huỷ được đơn ở bước này';
      end if;
    else
      raise exception 'Không có quyền đổi trạng thái đơn';
    end if;
  end if;
  new.cap_nhat := now();
  return new;
end $$;
create trigger orders_kiem_tra_chuyen before update on public.orders
  for each row execute function public.orders_kiem_tra_chuyen();

create or replace function public.orders_ghi_nhat_ky() returns trigger
  language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' or new.trang_thai is distinct from old.trang_thai
     or new.chi_tiet is distinct from old.chi_tiet then
    insert into public.order_events(order_id, trang_thai, ghi_chu)
    values (new.id, new.trang_thai, coalesce(new.chi_tiet, new.ly_do));
  end if;
  return null;
end $$;
create trigger orders_ghi_nhat_ky after insert or update on public.orders
  for each row execute function public.orders_ghi_nhat_ky();

-- ============================================================ trigger: robot
-- Robot chỉ được XOÁ lệnh (đặt null), không tự đặt lệnh; vận hành chỉ đổi lệnh và tên.
create or replace function public.robots_kiem_tra() returns trigger
  language plpgsql security definer set search_path = public as $$
declare
  r text := public.my_role();
begin
  if new.tai_khoan is distinct from old.tai_khoan and r is distinct from 'van_hanh' then
    raise exception 'Không đổi được tài khoản robot';
  end if;
  if r = 'robot' and old.tai_khoan = auth.uid() then
    if new.lenh is not null and new.lenh is distinct from old.lenh then
      raise exception 'Robot chỉ được xoá lệnh';
    end if;
    new.cap_nhat := now();
  else                                         -- vận hành: giữ nguyên phần robot tự báo
    new.trang_thai := old.trang_thai; new.pin := old.pin; new.x := old.x; new.y := old.y;
    new.yaw := old.yaw; new.chi_tiet := old.chi_tiet; new.cap_nhat := old.cap_nhat;
  end if;
  return new;
end $$;
create trigger robots_kiem_tra before update on public.robots
  for each row execute function public.robots_kiem_tra();

-- ============================================================ hàm gọi từ web / robot
create or replace function public.huy_don(p_id bigint) returns void
  language plpgsql security definer set search_path = public as $$
begin
  update public.orders set trang_thai = 'huy', ly_do = 'Người gửi huỷ'
    where id = p_id and nguoi_gui = auth.uid()
      and trang_thai in ('cho_duyet', 'da_xep', 'dang_toi_lay');
  if not found then
    raise exception 'Không huỷ được đơn này (đã quá bước huỷ hoặc không phải đơn của bạn)';
  end if;
end $$;

create or replace function public.duyet_don(p_id bigint, p_dong_y boolean, p_ly_do text default null)
  returns void language plpgsql security definer set search_path = public as $$
begin
  if public.my_role() is distinct from 'van_hanh' then
    raise exception 'Chỉ vận hành duyệt đơn';
  end if;
  update public.orders
    set trang_thai = case when p_dong_y then 'da_xep' else 'huy' end,
        ly_do = case when p_dong_y then null
                     else left(coalesce(nullif(btrim(p_ly_do), ''), 'Vận hành từ chối'), 200) end
    where id = p_id and trang_thai = 'cho_duyet';
  if not found then
    raise exception 'Đơn không còn chờ duyệt';
  end if;
end $$;

-- Robot lấy đơn đã duyệt cũ nhất chưa có robot (không hai robot lấy trùng). Trạng thái giữ
-- 'da_xep' tới khi mission_manager báo robot bắt đầu đi.
create or replace function public.nhan_don_tiep(p_robot text) returns setof public.orders
  language plpgsql security definer set search_path = public as $$
declare
  d public.orders;
begin
  if p_robot is distinct from public.my_robot() then
    raise exception 'Không phải robot của bạn';
  end if;
  select * into d from public.orders
    where trang_thai = 'da_xep' and robot_id is null
    order by tao_luc for update skip locked limit 1;
  if d.id is null then
    return;
  end if;
  update public.orders set robot_id = p_robot where id = d.id returning * into d;
  return next d;
end $$;

revoke execute on function public.nhan_don_tiep(text), public.huy_don(bigint),
  public.duyet_don(bigint, boolean, text) from public, anon;
grant execute on function public.nhan_don_tiep(text), public.huy_don(bigint),
  public.duyet_don(bigint, boolean, text) to authenticated;

-- ============================================================ quyền: RLS + theo cột
alter table public.profiles enable row level security;
alter table public.settings enable row level security;
alter table public.robots enable row level security;
alter table public.stations enable row level security;
alter table public.maps enable row level security;
alter table public.orders enable row level security;
alter table public.order_secrets enable row level security;
alter table public.order_events enable row level security;

revoke all on public.profiles, public.settings, public.robots, public.stations, public.maps,
  public.orders, public.order_secrets, public.order_events from anon;
revoke insert, update, delete on public.profiles, public.settings, public.robots,
  public.stations, public.maps, public.orders, public.order_secrets, public.order_events
  from authenticated;
grant select on public.profiles, public.settings, public.robots, public.stations, public.maps,
  public.orders, public.order_secrets, public.order_events to authenticated;
grant update (ten) on public.profiles to authenticated;
grant update (tu_duyet) on public.settings to authenticated;
grant insert, delete on public.robots to authenticated;
grant update (ten, trang_thai, lenh, pin, x, y, yaw, chi_tiet, cap_nhat) on public.robots
  to authenticated;
grant insert on public.stations, public.maps, public.order_secrets to authenticated;
-- PostgREST upsert (resolution=merge-duplicates) ghi lại MỌI cột gửi lên, kể cả cột khoá,
-- nên cột khoá cũng phải có quyền update (RLS vẫn chặn sửa sang hàng / robot khác).
grant update (id, ten, x, y, yaw, an, robot_id, cap_nhat) on public.stations to authenticated;
grant update (robot_id, resolution, origin_x, origin_y, width, height, version, png_path, cap_nhat)
  on public.maps to authenticated;
grant update (order_id, pin, qr_text) on public.order_secrets to authenticated;
grant insert (ten_nguoi_nhan, email_nguoi_nhan, tram_lay, tram_giao, ghi_chu)
  on public.orders to authenticated;
grant update (trang_thai, chi_tiet, ly_do, delivery_id) on public.orders to authenticated;

-- profiles
create policy "xem hồ sơ của mình" on public.profiles for select to authenticated
  using (id = auth.uid() or public.my_role() = 'van_hanh');
create policy "sửa tên của mình" on public.profiles for update to authenticated
  using (id = auth.uid()) with check (id = auth.uid());

-- settings
create policy "ai đăng nhập cũng xem cài đặt" on public.settings for select to authenticated
  using (true);
create policy "vận hành sửa cài đặt" on public.settings for update to authenticated
  using (public.my_role() = 'van_hanh') with check (public.my_role() = 'van_hanh');

-- robots
create policy "ai đăng nhập cũng xem robot" on public.robots for select to authenticated
  using (true);
create policy "robot cập nhật chính nó" on public.robots for update to authenticated
  using (tai_khoan = auth.uid()) with check (tai_khoan = auth.uid());
create policy "vận hành sửa robot" on public.robots for update to authenticated
  using (public.my_role() = 'van_hanh') with check (public.my_role() = 'van_hanh');
create policy "vận hành thêm robot" on public.robots for insert to authenticated
  with check (public.my_role() = 'van_hanh');
create policy "vận hành xoá robot" on public.robots for delete to authenticated
  using (public.my_role() = 'van_hanh');

-- stations, maps: robot là nguồn sự thật
create policy "ai đăng nhập cũng xem trạm" on public.stations for select to authenticated
  using (true);
create policy "robot thêm trạm" on public.stations for insert to authenticated
  with check (robot_id = public.my_robot());
create policy "robot sửa trạm" on public.stations for update to authenticated
  using (robot_id = public.my_robot()) with check (robot_id = public.my_robot());
create policy "ai đăng nhập cũng xem bản đồ" on public.maps for select to authenticated
  using (true);
create policy "robot thêm bản đồ" on public.maps for insert to authenticated
  with check (robot_id = public.my_robot());
create policy "robot sửa bản đồ" on public.maps for update to authenticated
  using (robot_id = public.my_robot()) with check (robot_id = public.my_robot());

-- orders
create policy "xem đơn liên quan" on public.orders for select to authenticated
  using (nguoi_gui = auth.uid() or nguoi_nhan = auth.uid()
         or public.my_role() = 'van_hanh' or robot_id = public.my_robot());
create policy "đặt đơn cho chính mình" on public.orders for insert to authenticated
  with check (nguoi_gui = auth.uid() and robot_id is null and delivery_id is null
              and trang_thai in ('cho_duyet', 'da_xep'));
create policy "robot đổi đơn của nó" on public.orders for update to authenticated
  using (robot_id = public.my_robot()) with check (robot_id = public.my_robot());
create policy "vận hành sửa đơn" on public.orders for update to authenticated
  using (public.my_role() = 'van_hanh') with check (public.my_role() = 'van_hanh');

-- order_secrets: PIN chỉ người gửi, người nhận, vận hành (và robot của đơn) đọc được
create policy "xem PIN đơn của mình" on public.order_secrets for select to authenticated
  using (exists (select 1 from public.orders o where o.id = order_id
                 and (o.nguoi_gui = auth.uid() or o.nguoi_nhan = auth.uid()
                      or o.robot_id = public.my_robot()))
         or public.my_role() = 'van_hanh');
create policy "robot ghi PIN" on public.order_secrets for insert to authenticated
  with check (exists (select 1 from public.orders o where o.id = order_id
                      and o.robot_id = public.my_robot()));
create policy "robot sửa PIN" on public.order_secrets for update to authenticated
  using (exists (select 1 from public.orders o where o.id = order_id
                 and o.robot_id = public.my_robot()))
  with check (exists (select 1 from public.orders o where o.id = order_id
                      and o.robot_id = public.my_robot()));

-- order_events
create policy "xem nhật ký đơn mình xem được" on public.order_events for select
  to authenticated using (order_id in (select id from public.orders));

-- ============================================================ thời gian thực
alter publication supabase_realtime add table public.orders, public.robots, public.order_events;

-- ============================================================ ảnh bản đồ (Storage)
insert into storage.buckets (id, name, public) values ('maps', 'maps', false)
  on conflict (id) do nothing;
create policy "đọc ảnh bản đồ" on storage.objects for select to authenticated
  using (bucket_id = 'maps');
create policy "robot tải ảnh bản đồ" on storage.objects for insert to authenticated
  with check (bucket_id = 'maps' and (storage.foldername(name))[1] = public.my_robot());
create policy "robot thay ảnh bản đồ" on storage.objects for update to authenticated
  using (bucket_id = 'maps' and (storage.foldername(name))[1] = public.my_robot())
  with check (bucket_id = 'maps' and (storage.foldername(name))[1] = public.my_robot());
