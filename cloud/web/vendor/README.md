# Thư viện đi kèm (không tải từ CDN lúc chạy)

| File | Gói npm | Giấy phép |
|---|---|---|
| `supabase-js-2.120.1.js` | `@supabase/supabase-js@2.120.1` (`dist/umd/supabase.js`) | MIT, © Supabase |
| `qrcode-generator-1.4.4.js` | `qrcode-generator@1.4.4` (`qrcode.js`) | MIT, © 2009 Kazuhiko Arase |

Lấy lại / nâng bản: `npm pack <gói>@<bản>`, giải nén, chép đúng file trên, sửa tên trong `index.html`.
Đi kèm để web không phụ thuộc CDN (một số mạng trường chặn jsdelivr) và để bản không tự đổi.
