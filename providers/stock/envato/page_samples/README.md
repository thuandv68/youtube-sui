# Envato Page Samples

HTML thật đã render của trang Envato, lưu lại để đối chiếu DOM khi sửa code scrape.

**App KHÔNG đọc các file này lúc chạy** — đây là tài liệu tham chiếu cho người sửa code.
Chúng nằm cạnh `page_extractor.py` / `detail_download_clicker.py` vì đó là 2 file chứa
JavaScript phụ thuộc trực tiếp vào cấu trúc DOM trong đây.

## Khi nào cần mở các file này

Mở khi Envato đổi giao diện và một trong các triệu chứng sau xuất hiện:

| Triệu chứng | File cần đối chiếu | Code cần sửa |
|---|---|---|
| Search xong nhưng không gom được candidate nào (log báo `extract` trả 0 kết quả) | `search_stock_video.html` (video), `search_photos.html` (ảnh) | `providers/stock/envato/page_extractor.py` → `FIRST_RESULT_SCRIPT` |
| Gom được candidate nhưng thiếu title/thumbnail/duration/URL | `search_stock_video.html`, `search_photos.html` | `page_extractor.py` → `FIRST_RESULT_SCRIPT`, rồi `candidate_mapper.py` |
| Scroll không load thêm kết quả | `search_stock_video.html` | `page_extractor.py` → `SCROLL_RESULTS_SCRIPT` |
| Không bấm được nút Download trên trang detail | `detail_stock_video.html` (video), `detail_photos.html` (ảnh) | `providers/stock/envato/detail_download_clicker.py` |
| Bấm được Download nhưng không chọn đúng chất lượng 1080P | `detail_stock_video_4k_1080.html` | `detail_download_clicker.py` → phần chọn format |

## Danh sách file

| File | Trang | itemType |
|---|---|---|
| `search_stock_video.html` | Kết quả search | `stock-video` |
| `search_photos.html` | Kết quả search | `photos` |
| `search_footage.html` | Kết quả search | `footage` / `motion-graphics` (category khác, app hiện không dùng — giữ để so sánh DOM giữa các category) |
| `detail_stock_video.html` | Chi tiết + nút Download | `stock-video` |
| `detail_stock_video_4k_1080.html` | Chi tiết có menu chọn chất lượng 4K/1080P | `stock-video` |
| `detail_photos.html` | Chi tiết + nút Download | `photos` |

## Cách cập nhật khi Envato đổi giao diện

1. Mở trang Envato tương ứng trên trình duyệt (đã đăng nhập).
2. Chờ trang render xong (kết quả/nút Download đã hiện).
3. Lưu bằng `Ctrl+S` → chọn "Webpage, HTML Only" (không cần asset đi kèm).
4. Ghi đè đúng file trong thư mục này, giữ nguyên tên.
5. Đối chiếu selector mới rồi sửa JS trong `page_extractor.py` / `detail_download_clicker.py`.

Mỗi file khoảng 0.8–1.4 MB (tổng ~6 MB).

## Lưu ý bảo mật khi lưu file mới

HTML đã kiểm tra: **không chứa** cookie, session, email hay thông tin tài khoản của người dùng.
Nhưng có nhúng sẵn 4 API key frontend của chính Envato (dạng `AIzaSy...`, dùng cho search backend
của họ) — đây là key Envato trả về cho mọi khách truy cập, không phải key riêng của mình.

Repo hiện là private nên không sao. **Nếu chuyển repo sang public thì phải xoá thư mục này
khỏi git trước**, vì khi đó mình đang phát tán key frontend của Envato ra ngoài.

Khi lưu file mới, kiểm tra lại bằng lệnh sau trước khi commit:

```bash
grep -oiE '(set-cookie|"email"|authenticity_token|Bearer [A-Za-z0-9._-]{20,})' <file>.html
```
