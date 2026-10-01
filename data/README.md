# data/ - Dữ liệu Runtime

Toàn bộ dữ liệu app tự sinh khi chạy đều nằm trong thư mục này (gitignore, trừ file README).
Khi đóng gói portable, thư mục này nằm cạnh file `.exe`.

| Đường dẫn | Nội dung |
|---|---|
| `asset_library.sqlite3` | Kho asset đã tải (xem chi tiết bên dưới) |
| `settings.json` | Settings người dùng, **có chứa API key** — không commit, không chia sẻ |
| `google_flow_api.json` | Link API tạo video (provider `google_flow`): `base_url`, `batchexecute_path`, `asset_allowed_hosts`. Tự tạo với giá trị mặc định ở lần chạy đầu; sửa khi deploy API rồi mở lại app |
| `browser_profile/` | Cookie/session của browser Envato nhúng |
| `recovery/` | Trạng thái card/pool đã chọn theo từng CSV project; khóa theo đường dẫn CSV và merge với recovery cũ khi CSV được tool cập nhật |
| `logs/run/` | Log tổng thể từng lượt chạy (search, scoring, workflow) |
| `logs/download/` | Log chi tiết từng lượt download (engine, proxy, tốc độ, lỗi) |
+

| `pexels_cache/`, `pixabay_cache/` | Cache response API 24h |
| `ai_codex_tmp/` | File tạm khi gọi Codex CLI cho AI scoring |

Xoá cả thư mục `data/` = reset app về trạng thái mới cài (mất luôn lịch sử tải và API key đã lưu).

---

# Database asset library

File SQLite local: `data/asset_library.sqlite3`.

Database này là kho asset đã tải về để tool có thể reuse trước khi download lại. Chức năng này chỉ chạy khi bật `Lưu asset vào database` trong Settings Download. File DB là dữ liệu local, không commit lên git.

Khi bật lưu DB và một asset đã tồn tại trong DB với file vật lý còn đủ, tool ghi `provider/path` vào CSV beat và không download lại. Nếu tắt lưu DB, tool bỏ qua bước check reuse/upsert SQLite và chỉ ghi CSV sau khi download.

Recovery chỉ giữ các file gần nhất (hiện tại 20 file) để `data/recovery/` không phình quá lớn.

## Bảng `channels`

Lưu thông tin kênh chứa asset.

| Trường | Mô tả |
| --- | --- |
| `id` | ID nội bộ. |
| `channel_code` | Mã kênh viết liền, không dấu. |
| `channel_name` | Tên kênh hiển thị. |
| `channel_root_path` | Đường dẫn root của kênh trên máy. |
| `created_at` | Thời điểm tạo dòng. |
| `updated_at` | Thời điểm cập nhật gần nhất. |

## Bảng `assets`

Lưu từng asset vật lý đã tải về.

| Trường | Mô tả |
| --- | --- |
| `id` | ID nội bộ. |
| `channel_id` | Kênh chứa asset, liên kết tới `channels.id`. |
| `video_code` | Mã thư mục video chứa asset, ví dụ `0830_cfo`. |
| `asset_type` | Loại asset: `stock-video` hoặc `photos`. |
| `file_name` | Tên file asset đã lưu. |
| `title` | Tiêu đề asset lấy từ trang nguồn. |
| `description` | Mô tả asset lấy từ trang nguồn. |
| `thumbnail_path` | Đường dẫn thumbnail tương đối từ root kênh. |
| `duration_seconds` | Thời lượng video, để trống với ảnh. |
| `file_size_mb` | Dung lượng file asset tính bằng MB. |
| `relative_path` | Đường dẫn asset tương đối từ root kênh. |
| `source_provider` | Nền tảng nguồn, ví dụ `envato`, `pexels`. |
| `source_url` | Link gốc duy nhất của asset trên nền tảng nguồn. |
| `created_at` | Thời điểm tạo dòng. |
| `updated_at` | Thời điểm cập nhật gần nhất. |

Ràng buộc chính:

- `source_provider + source_url` là duy nhất để tránh tải/lưu trùng asset.
- `channel_id + relative_path` là duy nhất để tránh trùng file vật lý trong cùng một kênh.
