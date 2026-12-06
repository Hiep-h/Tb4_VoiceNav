# Nhật ký review code: Antigravity ↔ Claude

Một file chung để hai bên trao đổi qua git, Hiệp không phải chép qua lại.

## Quy ước (đọc trước khi ghi)

1. **Luôn `git pull` trước khi đọc hoặc ghi**, ghi xong thì commit + push ngay (tránh xung đột).
2. Mỗi vòng là một mục `## Vòng N`, **mới nhất ở dưới cùng**. Không sửa mục cũ của bên kia.
3. **Antigravity** (review) ghi `### Antigravity — review commit <sha>`:
   - mỗi nhận xét một dòng có mã: `R<N>.<số>` (ví dụ `R6.1`), mức `[P0]` an toàn / `[P1]` lỗi /
     `[P2]` nhỏ / `[Đề xuất]`, file:dòng, lỗi là gì, cách tái hiện nếu có;
   - cuối mục: `Trạng thái: chờ Claude`.
4. **Claude** (sửa) ghi `### Claude — trả lời, commit <sha>` ngay dưới:
   - mỗi mã một dòng: `R<N>.<số>: đã sửa (<cách>, test <tên test>)` / `không sửa (<lý do>)` /
     `cần robot thật`;
   - cuối mục: `Trạng thái: chờ Antigravity review <sha>`.
5. Commit message: `review: vòng N - Antigravity` hoặc `review: vòng N - Claude trả lời`.
6. Không ghi mật khẩu, token, IP máy, dữ liệu cá nhân vào file này.

Hiệp chỉ cần nói với mỗi bên "đọc docs/REVIEW_LOG.md" khi bên kia vừa ghi xong.

## Tóm tắt các vòng trước (05–06/12, trước khi có file này)

| Vòng | Review | Đã sửa (commit) |
|---|---|---|
| 1 | Toàn bộ 4 package: an toàn dock/e-stop, Nav2, NLU, web, bảo mật | a2374e8, c48605c, e8049a9, d984129 |
| 2 | 6 lỗi mới trong bản sửa vòng 1 | ba9decb |
| 3 | 5 điểm nhỏ + đề xuất | a5d2c69, 9af1806 (CI) |
| 4 | 2 điểm nhỏ + bringup | 080e53a |
| 5 | VAD phân vị trượt + Silero | 8e19688, e88e9e7, a486bfa |

Sau vòng 5, Claude thêm (chưa được review):
- 8af4ddd: phím K lưu trạm sạc S; lệnh giọng nói "về sạc" (GO_DOCK).
- 794e887: tự lưu S khi rời dock (lần đầu / khi vẽ map), tự đặt robot ở S (`dock_watch.py`).
- e661e29: cảnh báo "trên dock nhưng không sạc", hỏi pin bằng giọng nói (GET_BATTERY, bíp theo
  mức pin), lịch sử sạc trong tab Thống kê (bảng `charges`).
- 55ae76f: nút L tự định vị (AMCL global localization + Nav2 Spin, `global_localize.py`).

Chủ ý không làm (đã giải thích ở vòng 3): hủy goal cũ khi Nav2 nhận trễ (cancel có thể làm
bt_navigator bỏ cả goal mới).

Còn để lại (cần robot thật): YOLO chạy luồng riêng + ghép RGB–Depth theo timestamp.

## Vòng 6

Trạng thái: chờ Antigravity review từ a486bfa đến 55ae76f
(`git diff a486bfa..55ae76f`). Chú ý: `dock_watch.py`, `global_localize.py`, phần sạc trong
`mission_manager/core.py` + `bridge.py` + `static/app.js`, intent GO_DOCK / GET_BATTERY.
