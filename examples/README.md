# Examples

File mẫu để tham khảo, app không đọc thư mục này lúc chạy.

| File | Dùng để |
|---|---|
| `csv_input_simple.csv` | CSV đầu vào tối giản (5 row) — dùng khi test nhanh workflow |
| `csv_input_full.csv` | CSV đầu vào thật từ 1 project (154 row) — dùng khi cần test tải nặng |
| `settings.example.json` | Cấu trúc đầy đủ của `data/settings.json`, xem tên và giá trị mặc định của từng setting |

## CSV đầu vào

Cột bắt buộc: `asset_id`, `item_type` (hoặc header cũ `itemType`), `visual_query`, `avoid`.
Giá trị `item_type`: `footage`, `image`, hoặc `veo3` để tool bỏ qua.

App ghi/cập nhật 2 cột `provider` và `path` sau khi asset tải xong. `asset_id` là khóa duy nhất để ghi đúng dòng; `beat_id` và `script` nếu có sẽ bị bỏ qua.

Muốn 1 row dùng Pexels/Pixabay thay vì Envato thì thêm cột `provider` với giá trị
`pexels` / `pixabay`; để trống hoặc không có cột thì mặc định là `envato`.

## settings.example.json

Chỉ để tra cứu tên setting. Không copy đè lên `data/settings.json` đang chạy — file thật
chứa API key và app tự tạo/ghi lại khi bấm Save trong dialog Settings.
