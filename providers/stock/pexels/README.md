# Pexels Provider

Module này chứa logic tìm và tải asset từ Pexels API.

## Vai trò

- Search ảnh/video theo `visual_query`.
- Dùng `Top candidate/query` chung với provider khác.
- Video: ưu tiên landscape, 1080p, lọc thêm `min_media_length` và `max_media_length` bằng dữ liệu API trả về.
- Photo: ưu tiên landscape.
- Map dữ liệu Pexels về candidate chung để AI/rule-based scoring chọn như các provider khác.
- Download bằng direct URL từ API, sau đó ghi DB và cập nhật `provider/path` vào CSV.

## Nhiều API key và tự xoay vòng

Pexels có **đồng thời 2 hạn mức**, phải kiểm cả hai mới xoay key đúng:

| Hạn mức | Mức | Có header báo không? |
|---|---|---|
| Theo giờ | 200 request/giờ | **Không** — phải tự đếm ở client |
| Theo tháng | 20.000 (key hiện tại: 25.000) | Có, nhưng chỉ trên response thành công |

Header (chỉ phản ánh hạn mức **tháng**, và **không** kèm theo response 429):

| Header | Ví dụ | Ý nghĩa |
|---|---|---|
| `x-ratelimit-limit` | 25000 | Tổng hạn mức tháng |
| `x-ratelimit-remaining` | 24974 | Còn lại trong tháng |
| `x-ratelimit-reset` | 1791022085 | Lúc chu kỳ tháng lăn qua (~29 ngày sau) |

### Cách xử lý

- **Tháng**: đọc `remaining` từ header, đổi key khi còn ≤ `LOW_QUOTA_THRESHOLD` (5).
- **Giờ**: tự đếm số request theo cửa sổ 1 giờ cho từng key, đổi key trước khi chạm 200.
- **Gặp 429**: response không kèm header nên phải suy ra chạm trần nào —
  còn nhiều hạn mức tháng mà vẫn 429 thì hiểu là **trần giờ**, chỉ cho key nghỉ
  `HOURLY_COOLDOWN_SECONDS` (15 phút) rồi dùng lại; chỉ khi hạn mức tháng đã gần cạn
  mới coi là hết tháng và chờ tới `reset_at`.

  > Đây là chỗ dễ sai nhất: nếu khoá key tới mốc reset tháng khi chỉ chạm trần giờ thì
  > key bị treo cả tháng dù thực tế chỉ cần chờ ít phút.

- Key nhập trong Settings, **mỗi dòng 1 key**, dùng theo đúng thứ tự nhập.
- Trạng thái lưu ở `data/pexels_key_state.json`, khoá theo **hash** của key
  (không lưu key gốc, vì file này hay được gửi kèm khi báo lỗi).
- Hết sạch key khả dụng thì báo lỗi rõ thay vì lỗi 429 khó hiểu.
- Mỗi lượt search ghi 1 dòng log kèm cả 2 hạn mức:
  `Pexels: dùng key N3KShG...EJ5H (tháng: 24974/25000, giờ: 197/200)`

## File chính

- `client.py`: gọi Pexels API, xoay vòng key khi gặp 429, paging.
- `key_pool.py`: quản lý nhiều key + hạn mức còn lại của từng key.
- `candidate_mapper.py`: chuyển response Pexels thành candidate chung.
- `download_selector.py`: chọn URL tải phù hợp cho ảnh/video.
- `provider.py`: cổng chính để workflow gọi Pexels.

## Function chính

- `search_pexels_assets(row, settings)`: search theo row CSV.
- `search_pexels_videos(query, per_page, page, api_key)`: gọi API video.
- `search_pexels_photos(query, per_page, page, api_key)`: gọi API photo.
- `map_pexels_candidates(raw_response, row)`: map response về candidate chung.
- `select_pexels_download_url(candidate)`: chọn direct URL để tải.

## Code dùng chung

Cache response, vòng lặp search phân trang và helper map candidate nằm ở
`providers/stock/shared/` (xem thiết kế feature footage tại `features/footage/docs/ARCHITECTURE.md`, mục 4.3).

Tài liệu API: https://www.pexels.com/api/documentation/
