# Application Modules

> Tài liệu này mô tả feature footage hiện có. Ranh giới toàn ứng dụng xem tại [kiến trúc toàn ứng dụng](../../../ARCHITECTURE.md).

Tài liệu này mô tả cấu trúc source code và luồng xử lý hiện tại của tool.

## 1. Mục Tiêu App

Footage Finder AI là desktop app local dùng để:

- Import CSV project theo từng beat.
- Tìm asset theo `visual_query` qua Envato, Pexels, Pixabay hoặc Wikimedia Commons.
- Hỗ trợ CSV `footage` và `image` (runtime nội bộ vẫn map về `stock-video` và `photos`).
- Bỏ qua row có `item_type=veo3` hoặc `itemType=veo3`.
- Chọn 1 card đại diện cho mỗi beat bằng AI scoring hoặc rule-based scoring.
- Download từng card đã chọn, hoặc cho user tick card trong Result rồi download thủ công.
- Ghi log runtime/download; log UI nằm trong panel `Nhật ký` trượt bên phải.

## 2. CSV Đầu Vào

CSV hiện dùng các cột:

- `asset_id`: mã asset duy nhất, dùng cho queue, card Result, tên file tải về và ghi ngược CSV.
- `item_type`: loại asset cần tìm. App xử lý `footage`, `image`; bỏ qua `veo3`. Header cũ `itemType` vẫn được nhận.
- `main_idea`: lưu theo row, chưa dùng trực tiếp trong scoring.
- `visual_query`: nội dung tìm kiếm chính. App dùng nguyên giá trị này làm query.
- `min_media_length`: thời lượng tối thiểu cho video.
- `max_media_length`: thời lượng tối đa cho video.
- `avoid`: nội dung cần tránh khi AI/rule-based scoring chọn card.
- `beat_id` và `script`: nếu có trong CSV thì tool bỏ qua để tránh lỗi khi `beat_id` trùng hoặc script thay đổi.
- `provider`: app tự điền sau khi asset sẵn sàng, ví dụ `envato`, `pexels`.
- `path`: app tự điền đường dẫn tuyệt đối tới asset đã sẵn sàng; nếu user xóa `path`, row được tìm/tải lại.

Module liên quan:

- `features/footage/project/csv_loader.py`: đọc CSV, validate header, bỏ qua `veo3`, map dữ liệu vào `SearchInputRow`.
- `features/footage/project/beat_csv_writer.py`: ghi `provider/path` (đường dẫn tuyệt đối) vào đúng row CSV.
- `features/footage/project/csv_progress.py`: nhớ row nào do tool điền, để lần mở CSV sau phân biệt được
  với row đã có `path` từ trước.
- `features/footage/domain/models.py`: định nghĩa `SearchInputRow`, `StockCandidate` và các trạng thái row/candidate.

## 3. Settings

Settings được lưu local trong thư mục data của app.

Nhóm Provider:

- `Số candidate/query`: số candidate tạm cần gom cho mỗi row.
- `Zoom`: tỷ lệ zoom của browser Envato.
- `URL mẫu video`: URL search video, app chỉ thay query param `term`; min/max media length lấy theo CSV.
- `URL photo template`: URL search ảnh, app chỉ thay query param `term`.
- `Pexels API key`: key dùng cho Pexels API khi CSV yêu cầu `provider=pexels`.
- `Pixabay API key`: key dùng cho Pixabay API khi CSV yêu cầu `provider=pixabay`.
- `DVIDS API key`: key dùng cho Search/Asset API khi CSV yêu cầu `provider=dvids`.

Nhóm Proxy:

- Bật/tắt proxy SOCKS5.
- Host, port, username, password.
- Có thể paste chuỗi `host:port:username:password` vào ô Host để tự tách.
- Có nút kiểm tra proxy trong Settings và kiểm tra proxy/browser trong trang Đăng nhập Envato.

Nhóm Chấm điểm AI:

- Bật/tắt AI scoring.
- API key OpenAI.
- Model.
- Tùy chọn chấm thumbnail bằng OpenAI API; khi bật sẽ gửi ảnh và có thể tốn thêm chi phí khoảng gấp 5 lần.
- Retry khi AI lỗi.

Nhóm Workflow:

- `Tự động download kết quả`: khi bật, app download từng asset ngay sau khi chọn xong cho từng row.
- `Lưu asset vào database`: khi bật mới check reuse/upsert SQLite; khi tắt chỉ ghi `provider/path` vào CSV.

Module liên quan:

- `app/settings_service.py`: load/save/normalize settings.
- `ui/pages/settings_page.py`: trang Settings nhúng trong app shell.
- `ui/widgets/settings_widgets.py`: widget tự vẽ dùng trong Settings.
- `features/footage/ai/codex_auth_controller.py`: chạy `codex login/logout/status` cho trang Chấm điểm AI.
- `infrastructure/proxy/proxy_service.py`: kiểm tra proxy.
- `infrastructure/proxy/local_socks_bridge.py`: bridge local để browser/download dùng cùng proxy SOCKS5 có auth.

## 4. Search Envato

Luồng search cho từng row:

1. App lấy `visual_query` từ CSV.
2. Dựa vào `item_type`/`itemType`, app chọn `URL mẫu video` hoặc `URL mẫu ảnh`.
3. App thay query param `term` bằng `visual_query`.
4. Nếu là `stock-video`, app ghi đè `filter.min_media_length` và `filter.max_media_length` theo CSV nếu có.
5. Browser Envato load URL.
6. JavaScript extractor đọc các card đang render trên trang kết quả, gồm title, URL, duration, thumbnail từ `img/srcset` và preview video nếu có.
7. Nếu chưa đủ số candidate cần gom, app scroll và extract lại trong giới hạn mặc định.
8. Candidate trùng trong cùng row được loại theo Envato item id hoặc URL.

Module liên quan:

- `providers/stock/envato/search_url_builder.py`: build search URL theo template.
- `providers/stock/envato/page_extractor.py`: JavaScript extract card từ trang kết quả.
- `providers/stock/envato/candidate_mapper.py`: parse dữ liệu raw thành `StockCandidate`.
- `providers/stock/envato/browser_controller.py`: điều khiển browser nhúng.
- `features/footage/application/search_runner.py`: điều phối search theo từng row.

## 4.1. Pexels Provider

Module `providers/stock/pexels/` chứa phần tích hợp Pexels API.

- `client.py`: gọi API search ảnh/video, paging, rate limit.
- `candidate_mapper.py`: map response API thành candidate chung.
- `download_selector.py`: chọn URL tải ảnh/video phù hợp.

Pexels dùng khi CSV có `provider=pexels`; không phụ thuộc DOM/browser Envato.

## 4.2. Pixabay Provider

Module `providers/stock/pixabay/` chứa phần tích hợp Pixabay API, cấu trúc mirror `pexels/`.

- `client.py`: gọi API search ảnh (`/api/`) và video (`/api/videos/`), auth qua query param `key`.
- `candidate_mapper.py`: map response API thành candidate chung; video Pixabay không có param
  orientation nên tự lọc landscape (16:9) ở đây; title video lấy từ vài tag đầu (pageURL video
  Pixabay không có slug mô tả, chỉ dạng `id-<id>`), title ảnh vẫn parse từ slug URL.
- `download_selector.py`: chọn URL tải phù hợp, ưu tiên `fullHDURL` > `imageURL` >
  `largeImageURL` > `webformatURL` cho ảnh (2 field đầu chỉ có ở một số API key được cấp quyền
  mở rộng); chọn tier video gần 1920x1080 nhất trong `large/medium/small/tiny`.

Pixabay dùng khi CSV có `provider=pixabay`.

## 4.3. Code Dùng Chung Giữa Các Provider

- `providers/stock/shared/cache.py`: `ApiResponseCache` cache response API theo từng provider,
  TTL 24h (Pixabay bắt buộc cache 24h theo ToS, Pexels dùng để tiết kiệm quota).
- `providers/stock/shared/paged_search.py`: vòng lặp gom candidate qua nhiều trang, ưu tiên cache;
  mỗi provider chỉ cần cấp hàm gọi API, hàm map candidate và cách nhận biết còn trang sau.
- `providers/stock/shared/candidate_utils.py`: `to_float`, `title_from_url`, `candidate_asset`.
- `features/footage/domain/media_filters.py`: `is_landscape_16_9`, `duration_in_range`, `check_remote_file_size`.

## 4.4. Wikimedia Commons Provider

Module `providers/stock/wikimedia/` gọi MediaWiki API và chỉ xử lý ảnh. CSV đặt
`provider=wikimedia`, `item_type=image`; provider không cần API key. Query thông thường tìm trong
namespace File. Query dạng `Wikimedia Commons File:<tên file> — <mô tả>` khóa đúng file đã chọn.
Candidate giữ URL trang Commons, URL ảnh gốc, thumbnail, kích thước, tác giả và giấy phép; download
dùng ảnh Commons scale tối đa 1920px để đủ Full HD nhưng không gây tải dồn file gốc lên máy chủ.

## 4.5. DVIDS Hub Provider

Module `providers/stock/dvids/` gọi API chính thức của DVIDS Hub. CSV đặt `provider=dvids`;
hỗ trợ cả ảnh và video, sau search sẽ gọi Asset API để lấy ảnh gốc hoặc MP4 tải trực tiếp.

## 5. Chọn Card

Sau khi gom candidate cho một row:

- Nếu bật AI scoring bằng OpenAI API, mặc định app gửi text-only (`id/title`). Nếu bật thêm chấm thumbnail, app gửi thumbnail hợp lệ theo số card đã gom dưới dạng `input_image` với `detail=low`. Nếu model vision lỗi, app fallback text-only.
- Nếu dùng Codex CLI, app gửi text-only vì luồng CLI chưa có image input ổn định.
- AI phải trả đúng 1 `candidate_id`.
- Nếu tắt AI scoring, app dùng rule-based scoring local.
- App chỉ thêm 1 card đại diện vào Result cho mỗi row.
- Sau khi card được chọn, app ghi lại vào recovery (chưa ghi gì vào CSV ở bước này).

Module liên quan:

- `features/footage/ai/prompts.py`: prompt AI scoring.
- `features/footage/ai/openai_client.py`: gọi OpenAI Responses API text hoặc multimodal.
- `features/footage/ai/response_parser.py`: parse id do AI trả về.
- `features/footage/ai/scorer.py`: AI scoring (OpenAI API multimodal / Codex CLI text-only).
- `features/footage/domain/rule_scorer.py`: rule-based scoring khi tắt AI.
- `features/footage/ai/thumbnail_payload.py`: lọc URL thumbnail hợp lệ từ search-result candidate để gửi cho OpenAI vision.
- Ghi chú sau: có thể giảm chi phí thêm bằng chấm text-only trước, rồi gửi thumbnail cho top candidate ở vòng hai.
- `features/footage/ai/usage_tracker.py`: cộng dồn token/chi phí AI theo lượt chạy.
- `features/footage/project/recovery_service.py`: lưu/khôi phục card đã chọn theo CSV project.

## 6. Result Grid

Result chỉ hiển thị card đã chọn cuối cùng cho từng row.

Tính năng UI:

- Checkbox `Chọn tất cả`.
- Click từng card để chọn/bỏ chọn download thủ công.
- Icon download trên từng card.
- Card hiển thị thumbnail, duration nếu là video, icon ảnh nếu là photo, beat và title.
- Trạng thái download thể hiện bằng icon/màu trên card và status ở queue.

Module liên quan:

- `ui/main_window.py`: layout chính, result grid, select all, start/stop/download.
- `features/footage/ui/queue_table.py`: bảng Request Queue (trạng thái, màu, badge provider).
- `features/footage/ui/footage_card.py`: card UI.

## 7. Download

Luồng download:

1. Nếu bật lưu database, trước khi download app kiểm tra SQLite asset library theo `source_provider + source_url`.
2. Nếu DB có asset và file vật lý còn tồn tại, app không download lại, ghi `provider/path` vào CSV và hiển thị `Reused`.
3. Nếu tắt lưu database hoặc không reuse được, app mở trang detail/direct URL để download như bình thường.
4. App click download trên detail page.
5. Với video có nhiều format, app ưu tiên chọn 1080P.
6. App cố lấy direct download URL từ Qt download request.
7. Nếu có `aria2c.exe`, app dùng aria2c để tải nhanh hơn.
8. Nếu không dùng được aria2c, app fallback sang built-in downloader của Qt.
9. Nếu proxy đang bật, aria2c đi qua local SOCKS bridge để giữ cùng IP với browser.
10. File tải về được đổi tên theo `{asset_id}-{tiêu đề rút gọn tối đa 20 ký tự}` và tránh trùng bằng suffix `_02`, `_03`.
11. Nếu file tải về là archive hỗ trợ, app giải nén file media bên trong, đổi tên theo quy tắc app, rồi xóa file archive và thư mục tạm.
12. Sau khi download thành công, app ghi `provider/path` vào đúng row CSV; nếu bật lưu database thì insert/update SQLite và lưu thumbnail nền.

Module liên quan:

- `features/footage/application/download_runner.py`: điều phối download (state machine, chọn engine, retry).
- `features/footage/application/asset_persistence.py`: ghi CSV, tùy chọn ghi SQLite và tải thumbnail nền.
- `features/footage/application/download_utils.py`: helper thuần (đọc Qt download object, đặt tên, format tiến trình).
- `providers/stock/envato/detail_download_clicker.py`: click download trong trang detail.
- `infrastructure/downloads/accelerated_downloader.py`: chạy aria2c.
- `infrastructure/downloads/direct_downloader.py`: tải trực tiếp qua URL (provider API như Pexels/Pixabay).
- `infrastructure/downloads/download_logger.py`: log chi tiết download ra file.
- `infrastructure/downloads/archive_handler.py`: xử lý archive.
- `infrastructure/downloads/renamer.py`: đặt tên file.
- `features/footage/project/beat_csv_writer.py`: ghi `provider/path` vào đúng row CSV.
- `features/footage/storage/asset_library.py`: lookup/upsert SQLite asset library.
- `features/footage/domain/source_provider.py`: chuẩn hóa provider và source URL dùng chung.
- `features/footage/storage/thumbnail_saver.py`: tải + lưu thumbnail cho asset đã download.

## 8. Ghi Ngược Vào CSV

App không tạo file `_selected.txt`/`_downloaded.txt` riêng. Khi asset download xong hoặc reuse từ DB nếu bật, app ghi 2 cột `provider`/`path` vào đúng row CSV (tự thêm cột nếu CSV chưa có) — trạng thái "đã chọn nhưng chưa tải" chỉ theo dõi qua recovery, không ghi vào CSV.

Nếu bật lưu database, thông tin chi tiết hơn (title, description, thumbnail_path, duration, file_size_mb) nằm trong `asset_library.sqlite3`, tra theo `source_provider + source_url` — xem `data/README.md`.

## 9. Nhật ký

App có hai nhóm log:

- Run log: log tổng thể search, scoring, trạng thái workflow.
- Download log: log chi tiết từng lượt download, engine tải, proxy, tốc độ, lỗi fallback.

Module liên quan:

- `app/run_logger.py`: ghi `data/logs/run/run_*.log`.
- `infrastructure/downloads/download_logger.py`: ghi `data/logs/download/*.log`.

Cả 2 loại log của cùng một lượt chạy nằm chung trong `data/logs/`. Trên UI, log không chiếm màn hình chính; người dùng mở/đóng bằng nút `Nhật ký` ở Kết quả.

## 10. Đóng gói

Các file đóng gói local nằm ngoài git trong:

```text
D:\YOUTUBE AI\TOOL\TOOL-YOUTUBE\packaged-apps
```

Thư mục này chỉ dùng để lưu bản `.exe/.zip` cho user chạy trực tiếp, không commit lên GitHub.
