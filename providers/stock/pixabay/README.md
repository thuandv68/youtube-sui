# Pixabay Provider

Module này chứa logic tìm và tải asset từ Pixabay API.

## Vai trò

- Search ảnh/video theo `visual_query`.
- Dùng `Top candidate/query` chung với provider khác.
- Video: server lọc `min_width=1920`/`min_height=1080`; API không có param orientation cho
  video nên app tự lọc landscape (16:9) ở `candidate_mapper.py`, giống cách lọc duration.
- Photo: server lọc landscape + `min_width=1920`/`min_height=1080`.
- Map dữ liệu Pixabay về candidate chung để AI/rule-based scoring chọn như các provider khác.
- Download bằng direct URL từ API, sau đó ghi DB và cập nhật `provider/path` vào CSV.

## Giới hạn chất lượng ảnh cần lưu ý

Response ảnh của Pixabay chỉ có `fullHDURL`/`imageURL` (độ phân giải cao) với một số API key
được Pixabay cấp quyền mở rộng; với API key thường, trường cao nhất có sẵn là `largeImageURL`
(tối đa khoảng 1280px chiều ngang). `download_selector.py` ưu tiên `fullHDURL` > `imageURL` >
`largeImageURL` > `webformatURL`, tự động dùng field tốt nhất mà key hiện có trả về. Video không
bị giới hạn này: tier `large`/`medium` thường đạt hoặc vượt 1920x1080.

## Giới hạn query 100 ký tự

Pixabay chỉ nhận param `q` tối đa 100 ký tự (vượt là `HTTP 400`) và match theo tag, nên câu
`visual_query` mô tả cảnh quay dài (kiểu `Shot 1: ... Shot 2: ...`) không dùng trực tiếp được.
`query_builder.py` chuyển câu đó thành chuỗi keyword: bỏ marker `Shot N:`, bỏ stopword và từ
chỉ kỹ thuật quay/phong cách (`slow`, `tracking`, `documentary`, `mood`...), giữ tối đa 12 từ
còn lại theo đúng thứ tự xuất hiện rồi cắt theo ranh giới từ cho đủ 100 ký tự.

Ví dụ (139 ký tự -> 75 ký tự):

```text
Shot 1: candles reveal a crowded medieval feast hall. Shot 2: servants carry
platters past anxious nobles, slow tracking shot, lavish mood.
->  candles crowded medieval feast hall servants platters anxious nobles lavish
```

`client.py` còn chốt chặn thêm một lần bằng `clamp_query_length()` để không bao giờ gửi
query quá 100 ký tự, kể cả khi gọi trực tiếp client mà không qua `provider.py`.

Envato và Pexels không có giới hạn này nên vẫn dùng nguyên `visual_query`.

## Cloudflare chặn burst - phải tải bằng 1 kết nối

Đo thực tế trên URL ảnh `https://pixabay.com/get/...`:

| Cấu hình aria2c | Kết quả |
|---|---|
| 4 kết nối song song (mặc định của tool) | HTTP 429 -> aria2c exit code 22 |
| 1 kết nối | OK, 4.7 MiB/s |

Cloudflare trước `pixabay.com` coi nhiều kết nối song song từ 1 IP là bot. Vì vậy
`features/footage/application/download_utils.py` liệt `pixabay.com` vào `SINGLE_CONNECTION_HOSTS`: tải ảnh
Pixabay bằng đúng 1 kết nối và không retry (retry ngay sau 429 chỉ làm block nặng thêm).

Riêng `cdn.pixabay.com` (nơi chứa **video**) là CDN tách biệt, đo được vẫn OK với 4 kết nối
(10 MiB/s) nên không bị giới hạn.

Hệ quả cần biết: khi IP đã bị Cloudflare chặn thì **cả API search lẫn tải ảnh đều lỗi**
(cùng domain `pixabay.com`), trong khi tải video vẫn chạy bình thường. Lúc đó chỉ có thể
chờ vài phút cho hết chặn, không có cách vượt.

## File chính

- `client.py`: gọi Pixabay API, xử lý API key (query param `key`), paging.
- `query_builder.py`: rút gọn `visual_query` thành query keyword <= 100 ký tự.
- `candidate_mapper.py`: chuyển response Pixabay thành candidate chung; tự lọc landscape cho video.
- `download_selector.py`: chọn URL tải phù hợp cho ảnh/video, ưu tiên gần 1920x1080 nhất.
- `provider.py`: cổng chính để workflow gọi Pixabay.

## Function chính

- `search_pixabay_assets(row, settings)`: search theo row CSV.
- `search_pixabay_photos(query, per_page, page, api_key)`: gọi API ảnh.
- `search_pixabay_videos(query, per_page, page, api_key)`: gọi API video.
- `map_pixabay_candidates(raw_response, row)`: map response về candidate chung.
- `select_pixabay_download_url(candidate)`: chọn direct URL để tải.

## Code dùng chung

Cache response, vòng lặp search phân trang và helper map candidate nằm ở
`providers/stock/shared/` (xem thiết kế feature footage tại `features/footage/docs/ARCHITECTURE.md`, mục 4.3).

Tài liệu API: https://pixabay.com/api/docs/
