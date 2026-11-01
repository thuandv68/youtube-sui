# Wikimedia Commons provider

Provider ảnh miễn phí, không cần API key. CSV dùng:

```csv
asset_id,item_type,visual_query,avoid,provider,path
B001,image,M3 Stuart tank 1941,no model or game render,wikimedia,
```

Nếu `provider` để trống nhưng query bắt đầu bằng `Wikimedia Commons File:`, app tự nhận nguồn
Wikimedia. Search từ khóa thông thường vẫn cần `provider=wikimedia`.

Có thể khóa đúng một file Commons bằng query từ beatmap:

```text
Wikimedia Commons File:M3-light-tank-tennessee-maneuvers.jpg — M3 light tank, 1941
```

Provider gọi MediaWiki API, lưu trong candidate URL trang file, ảnh gốc, thumbnail, kích thước,
tác giả, giấy phép và URL giấy phép. Download dùng bản Commons scale tối đa 1920px (đủ Full HD,
tránh rate limit khi kéo hàng loạt file gốc); sau khi tải app vẫn ghi
`provider=wikimedia` và đường dẫn tuyệt đối vào CSV như các provider khác.
