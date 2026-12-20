# Youtube Suite AI

> Project đang được mở rộng thành media production suite. Kiến trúc và quy tắc phát triển xem tại [ARCHITECTURE.md](ARCHITECTURE.md); chỉ mục tài liệu xem tại [DOCUMENTATION.md](DOCUMENTATION.md).

Ứng dụng desktop chạy local để tìm footage/photo theo CSV, chọn 1 kết quả phù hợp cho từng beat, hiển thị trong Result và download/lưu file theo beat.

App có menu riêng cho Tìm footage, Tạo video VEO3, Tạo video Muse/Meta, Đăng nhập Envato, Đăng nhập Google Flow, Đăng nhập Muse, Đăng nhập Meta AI, Cài đặt và Hướng dẫn. Browser Envato chỉ hiển thị ở trang Đăng nhập Envato; khi tìm footage, giao diện chính chỉ còn queue, result card và panel log trượt bên phải.

## Chức Năng Chính

- Import CSV request theo beat.
- Tìm footage hỗ trợ `item_type=footage` và `item_type=image`; row `item_type=veo3` do trang "Tạo video VEO3" xử lý (lưu vào thư mục `footage/` cạnh CSV, tên file là mã asset). Trang "Tạo video Muse/Meta" cũng đọc các row `item_type=veo3` nhưng tạo video qua chat muse.ai và/hoặc meta.ai (chạy song song được), ghi `provider=muse` hoặc `provider=meta`; row nào đã có file `footage/<asset_id>.mp4` thì bỏ qua, nên hai trang không tạo trùng.
- Search theo `visual_query` qua Envato, Pexels, Pixabay hoặc Wikimedia Commons tùy `provider`/settings.
- Với video, app tự áp `min_media_length` và `max_media_length` theo từng row CSV.
- Gom top candidate theo setting; OpenAI API scoring mặc định dùng text metadata, chỉ gửi thumbnail `detail=low` khi bật tùy chọn chấm thumbnail.
- Có thể tự download ngay sau khi chọn xong từng row, hoặc download thủ công các card đang tick trong Result.
- Hỗ trợ proxy SOCKS5 cố định để browser Envato và download đi cùng IP.

## CSV Đầu Vào

CSV hiện dùng các cột:

```text
asset_id,item_type,visual_query,min_media_length,max_media_length,avoid,provider,path
```

- `asset_id`: mã asset duy nhất, dùng để hiển thị, đặt tên file và ghi ngược `provider/path` đúng dòng.
- `item_type`: `footage`, `image`, hoặc `veo3` (tìm footage bỏ qua; trang VEO3 và trang Muse dùng `visual_query` làm prompt). Header cũ `itemType` vẫn được nhận nếu CSV đang dùng tên này.
- `main_idea`: cột phụ nếu có; tool không bắt buộc.
- `visual_query`: nội dung search Envato và đầu vào chính cho scoring.
- `min_media_length`, `max_media_length`: filter thời lượng cho video.
- `avoid`: nội dung cần tránh khi scoring.
- `beat_id` và `script`: nếu có trong CSV thì tool bỏ qua, không dùng để định danh hay search.
- `provider`: app tự điền sau khi asset sẵn sàng, ví dụ `envato`, `pexels`, `pixabay`, `wikimedia`, `dvids`, `muse`, `meta`.
- Ảnh tham chiếu Muse: thêm cột `ref` (hoặc `reference`) với đường dẫn ảnh; tương thích file cũ ghi
  `ref/...png` trong cột `path`. App tự gắn ảnh vào tin Muse và gửi riêng prompt đó.
- `path`: app tự điền đường dẫn tuyệt đối tới file asset; nếu xóa `path`, row sẽ được tìm/tải lại.

## Settings

Nhóm `Provider`:

- `Số candidate/query`: số candidate cần gom cho mỗi row.
- `Zoom`: tỷ lệ zoom browser Envato.
- `URL mẫu video`: URL search video đã chọn filter.
- `URL photo template`: URL search ảnh đã chọn filter.
- `Pexels API key`: dùng khi CSV có `provider=pexels`. Nhập **mỗi dòng 1 key** — app theo dõi cả
  hạn mức giờ (200/giờ) lẫn hạn mức tháng của từng key và tự chuyển sang key kế tiếp khi sắp hết.
- `Pixabay API key`: dùng khi CSV có `provider=pixabay`.
- Wikimedia Commons không cần API key; dùng `provider=wikimedia` với `item_type=image`.
- `DVIDS API key`: dùng khi CSV có `provider=dvids`; hỗ trợ ảnh và video từ DVIDS Hub.
- `Chấm điểm AI`: API key, model, retry; tùy chọn chấm thumbnail sẽ gửi ảnh cho OpenAI API và có thể tốn thêm chi phí khoảng gấp 5 lần.
- `Proxy SOCKS5`: host, port, username, password; có thể paste dạng `host:port:username:password`.
- `Download`: bật/tắt tự động download, giới hạn dung lượng video, và tùy chọn lưu/reuse asset qua database.

Khi chạy, app chỉ thay query param `term` bằng `visual_query`; các filter khác giữ nguyên theo URL template. Với video, app override thêm `filter.min_media_length` và `filter.max_media_length` nếu CSV có giá trị.

## Luồng Xử Lý

1. User login Envato trong browser nhúng.
   Có thể bấm `Export cookie…` trong trang Đăng nhập Envato để chuyển phiên sang máy khác;
   trên máy mới bấm `Chọn file…` và nạp file JSON đã xuất. File này là thông tin đăng nhập nhạy cảm,
   chỉ chuyển qua kênh an toàn và xóa sau khi nạp.
2. Import CSV.
3. App chạy lần lượt từng row.
4. Mỗi row gom candidate từ provider tương ứng. Envato lấy title/thumbnail/video preview ngay từ trang kết quả search; Wikimedia lấy thumbnail, file gốc và metadata giấy phép qua MediaWiki API.
5. App chọn 1 candidate bằng AI scoring hoặc rule-based scoring; nếu bật chấm thumbnail, OpenAI API gửi thumbnail hợp lệ với `detail=low`, text payload chỉ gồm `id/title`.
6. Card được chọn hiển thị trong Result và lưu vào recovery (để phục hồi nếu app tắt/crash giữa chừng).
7. Nếu bật lưu database, app kiểm tra SQLite theo `source_provider + source_url` để reuse trước khi download.
8. Nếu DB có asset và file còn tồn tại, app không download lại, ghi `provider/path` vào CSV và hiển thị `Reused`.
9. Nếu không bật lưu database hoặc không reuse được, app download như bình thường.
10. Khi download xong, app luôn ghi `provider/path` vào CSV; chỉ insert/update SQLite khi bật tùy chọn lưu database.
11. Nếu bật auto download, app mở detail, kiểm tra điều kiện download, bắt đầu transfer file rồi chuyển sang row tiếp theo; file tiếp tục tải nền.

## Candidate Pool Và Recovery

- Sau khi gom candidate cho mỗi row, app giữ toàn bộ candidate pool theo `row_id` trong RAM để có thể chọn lại nếu candidate đã chọn không đạt điều kiện kỹ thuật trước khi download.
- Candidate pool được lưu kèm recovery file để tránh mất dữ liệu khi app tắt/crash; recovery khóa theo đường dẫn CSV, merge với state cũ và có fallback theo beat/asset để đọc lại recovery cũ sau khi CSV đã được tool ghi `provider/path`.
- Khi kiểm tra trước download thấy candidate vượt ngưỡng dung lượng, app loại candidate đó khỏi pool của row, ghi nhận vào danh sách rejected, rồi chạy lại AI scoring hoặc rule-based scoring trên các candidate còn lại trước khi bắt đầu transfer.
- Candidate pool/rejected list được thay mới khi user import CSV khác hoặc bắt đầu một lượt search mới từ đầu.
- Khi toàn bộ result hợp lệ đã download xong, recovery tạm có thể được xóa.

## Download

- App tạo thư mục `footage` cạnh file CSV.
- File download đặt tên theo mẫu:

```text
{asset_id}-{tiêu đề rút gọn tối đa 20 ký tự}
```

- Nếu trùng tên, app tự thêm hậu tố `_02`, `_03`, ...
- Video ưu tiên download `1080P` nếu Envato có menu chất lượng.
- Với `stock-video`, app kiểm tra dung lượng format `1080P` trên trang detail trước khi bấm download. Nếu vượt giới hạn trong Settings, candidate đó bị loại và app chọn lại candidate khác từ pool của row.
- Khi auto download bật, app chỉ chờ tới khi file bắt đầu transfer; sau đó browser quay lại search row tiếp theo. Trạng thái queue hiển thị `Downloading...`, rồi cập nhật dạng `↓ 42% (68/150MB) · 3.8MB/s` nếu aria2c trả về tiến trình.
- Nếu file tải về là `.zip`, app giải nén media bên trong, đổi tên theo quy tắc trên, rồi xóa file zip/thư mục tạm.
- Nếu download lỗi, app retry tối đa 2 lần; sau đó card giữ trạng thái lỗi để user tải lại riêng.

## Ghi Ngược Vào CSV

App không tạo file `_selected.txt`/`_downloaded.txt` riêng. Khi asset download xong (hoặc reuse từ DB nếu bật), app ghi thẳng 2 cột vào chính file CSV đầu vào (tự thêm cột nếu CSV chưa có):

- `provider`: nguồn asset (`envato`, `pexels`, ...).
- `path`: **đường dẫn tuyệt đối** tới file asset.

> CSV nhận đường dẫn tuyệt đối để dùng trực tiếp ở bước dựng video; riêng SQLite vẫn lưu
> đường dẫn tương đối từ root kênh (để di chuyển cả thư mục kênh không hỏng dữ liệu).

### Row đã có sẵn `path`

Khi import CSV, row nào đã có `path` sẽ bị **bỏ qua hoàn toàn** — không search, không
download, không tốn quota provider. Tool phân biệt 2 nguồn gốc và hiện trạng thái khác nhau:

| Trạng thái | Nghĩa |
|---|---|
| `Ready` | Path đã có trong CSV trước khi tool chạy |
| `Downloaded` | Tool đã tải asset về ở lần chạy trước |
| `Reused` | Tool dùng lại asset có sẵn trong kho DB ở lần chạy trước |

Trạng thái này giữ nguyên sau khi tắt/mở lại tool — kể cả khi bấm Start chạy tiếp,
row đã tải xong vẫn hiện `Downloaded`/`Reused` chứ không bị hạ về `Selected`.

Phần "chính tool điền" được nhớ trong `data/csv_progress/`, khoá theo **đường dẫn CSV**
(không theo nội dung) nên vẫn đúng sau khi tool ghi `provider`/`path` vào chính file đó.

Trạng thái "đã chọn nhưng chưa tải" không ghi vào CSV — được theo dõi qua recovery (xem mục Candidate Pool Và Recovery). Nếu bật lưu database, dữ liệu đầy đủ hơn (title, description, thumbnail, dung lượng...) nằm trong `data/asset_library.sqlite3`, tra theo `source_provider + source_url`.

## Cấu Trúc Module

App tổ chức thành các module Python chính:

| Module | Vai trò |
|---|---|
| `features/footage/` | Feature đang hoạt động: domain, search/download orchestration, CSV/recovery, asset library, AI scoring và UI footage |
| `features/generation/` | Tạo video AI từ các row `veo3`: trang "Tạo video VEO3" (khung hàng đợi/recovery, chưa có cơ chế tạo, có chế độ test) và "Tạo video Muse" (muse.ai); tạo ảnh chưa làm |
| `features/video_builder/` | Boundary dành cho feature dựng video sẽ tích hợp sau |
| `providers/stock/` | Adapter nguồn stock: Envato, Pexels, Pixabay, Wikimedia Commons và helper dùng chung |
| `providers/google_flow/` | Google Flow: đăng nhập (vẫn nối trong `ui/main_window.py`), WebSocket extension và RPC tạo video |
| `providers/meta_ai/` | meta.ai: điều khiển chat qua DOM (chế độ Suy nghĩ, gửi batch prompt, chờ video, tải file) trên cửa sổ ẩn, mỗi tài khoản một profile |
| `providers/muse/` | muse.ai: điều khiển chat qua DOM (gửi prompt, chờ video, đọc blob) trên cửa sổ ẩn dùng chung profile Muse |
| `infrastructure/` | Browser nhúng, transfer/download và proxy có thể dùng chung giữa các feature |
| `app/` | Bootstrap, settings, path, constant và run logging cấp ứng dụng |
| `ui/` | App shell (`main_window.py`), trang Settings (`pages/`) và widget dùng chung |

Chi tiết luồng xử lý từng module xem [thiết kế feature footage](features/footage/docs/ARCHITECTURE.md).

Ngoài code, project có các thư mục sau:

| Thư mục | Nội dung | Commit lên git? |
|---|---|---|
| `assets/` | Icon app (`icons/app_icon.png`, các `.svg` dùng trong Settings) | Có |
| `bin/` | `aria2c.exe` để tăng tốc download; `aria2c-docs/` là file license kèm theo | Có |
| `examples/` | CSV đầu vào mẫu + `settings.example.json` để tra cứu tên setting | Có |
| `dev_scripts/` | Script chạy tay để debug Envato/AI, không thuộc workflow chính | Có |
| `data/` | Toàn bộ dữ liệu runtime: DB, settings (có API key), browser profile, log, cache và recovery | **Không** |

`providers/stock/envato/page_samples/` chứa HTML thật của trang Envato để đối chiếu DOM khi Envato
đổi giao diện — xem [README của thư mục đó](providers/stock/envato/page_samples/README.md) để biết
khi nào cần mở file nào.

## Chạy Dev

### macOS

Yêu cầu: macOS 12+ và Python 3.10–3.13 (khuyến nghị Python 3.13). Lần đầu chạy:

```bash
cd youtube-suite
./setup_macos.sh
./run_macos.command
```

Sau khi setup, có thể double-click `run_macos.command` trong Finder. Launcher tự thêm
Homebrew vào PATH để Qt tìm được `aria2c` khi app được mở ngoài Terminal. `aria2` là
tùy chọn vì app có downloader tích hợp; để tải nhanh hơn:

```bash
brew install aria2
```

Nếu macOS chặn launcher tải từ nơi khác, mở Terminal tại thư mục app và chạy:

```bash
chmod +x setup_macos.sh run_macos.command
```

### Python trực tiếp

```bash
pip install -r requirements.txt
python main.py
```

Trên Windows có thể chạy:

```bat
run_windows.bat
```

## Bản Quyền

© 2026 Dương Nguyễn. All rights reserved. Xem [COPYRIGHT](COPYRIGHT).
