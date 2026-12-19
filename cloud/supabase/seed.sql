-- Chạy SAU schema.sql, khi đã:
--   1. tạo tài khoản robot ở Authentication → Users → Add user (vd. robot1@nhom.local),
--   2. tự đăng ký tài khoản của mình trên web (hoặc Add user).
-- Sửa 2 email dưới đây cho đúng rồi Run.

-- Robot r1 gắn với tài khoản robot
update public.profiles set vai_tro = 'robot', ten = 'Robot 1'
  where id = (select id from auth.users where email = 'robot1@nhom.local');
insert into public.robots (id, ten, tai_khoan)
  values ('r1', 'Robot 1', (select id from auth.users where email = 'robot1@nhom.local'))
  on conflict (id) do update set tai_khoan = excluded.tai_khoan;

-- Đơn mới đi thẳng về hệ thống điều phối robot; NHÂN VIÊN DUYỆT TRÊN WEB LAPTOP (mission_manager),
-- web khách không có trang vận hành (Hiệp 19/12)
update public.settings set tu_duyet = true where id = 1;

-- (Không bắt buộc) tài khoản quản trị trên cloud: xem mọi đơn bằng SQL / dashboard
update public.profiles set vai_tro = 'van_hanh'
  where id = (select id from auth.users where email = 'hiepga05102005@gmail.com');

-- Kiểm tra: phải ra 1 robot có tai_khoan
select id, ten, tai_khoan is not null as co_tai_khoan from public.robots;
select vai_tro, count(*) from public.profiles group by vai_tro;

-- Trạm KHÔNG thêm ở đây: robot tự đẩy danh sách trạm lên khi cầu nối chạy
-- (mission_manager cloud_env:=...). Muốn thử web trước khi có robot: chạy
-- cloud/tools/fake_robot.py, nó đẩy 3 trạm giả A, B, C.
