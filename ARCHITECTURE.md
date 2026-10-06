# Kiến trúc dự án

## Phạm vi sản phẩm

Ứng dụng là desktop app tổng hợp workflow media với bốn feature độc lập: tìm footage, tạo video AI, tạo ảnh AI và dựng video.

## Sơ đồ thư mục

    app/                         khởi động, cấu hình, đường dẫn, logging, vòng đời
    ui/                          app shell và UI dùng chung
      pages/                     page cấp ứng dụng, hiện có Settings
    features/
      footage/
        domain/                  model và rule thuần
        application/             điều phối tìm kiếm/tải về
        project/                 CSV, recovery và progress
        storage/                 asset library, lưu thumbnail
        ai/                      AI scoring dành riêng cho footage
        ui/                      queue controller, footage card
      generation/                tạo video VEO3 (chưa có cơ chế, có chế độ test) và qua Muse
      video_builder/             feature dựng video trong tương lai
    providers/
      stock/                     Envato, Pexels, Pixabay
      google_flow/               session/login, RPC và WebSocket extension Google Flow
      muse/                      điều khiển chat muse.ai qua DOM
    infrastructure/
      browser/                   browser controller dùng chung
      downloads/                 truyền tải, giải nén, đổi tên, log tải về
      proxy/                     network/proxy dùng chung

## Chiều phụ thuộc

    ui/app -> feature application -> feature domain
                  |                    ^
                  v                    |
               providers        project/storage
                  |
                  v
            infrastructure

Quy tắc:

- Domain không import Qt, provider, UI hoặc infrastructure.
- Application điều phối use case và phát state/event; không chứa selector DOM.
- Provider chỉ hiểu dịch vụ ngoài, API hoặc DOM; không sở hữu queue hay widget.
- Infrastructure không import feature cụ thể.
- UI render state và gửi command; không trực tiếp sửa CSV, DB hoặc chạy JavaScript.
- Feature không import UI/application của feature khác.
- app/ và ui/main_window.py là composition root, chỉ khởi tạo và nối dependency.

## Ranh giới feature

### Footage

features/footage/ sở hữu SearchInputRow, StockCandidate, search/download workflow, CSV/recovery, asset library và AI scoring. Stock provider nằm ngoài feature vì là adapter dịch vụ.

### Generation

features/generation/ sở hữu VideoJob/VideoSettings, đọc dòng veo3 từ CSV, VideoRunner (hàng đợi 1 luồng, nghỉ ngẫu nhiên, tải về, ghi CSV, recovery inflight, tự nghỉ) và trang "Tạo video VEO3". Ghi provider/path dùng lại features/footage/project/beat_csv_writer.py (contract CSV chung). Thiết kế: features/generation/docs/VIDEO_GENERATION.md.

Runner gọi cơ chế tạo video qua cổng VideoBackend (`application/video_backend.py`). `ui/main_window.py` nối `SwitchableVideoBackend(GoogleFlowVideoBackend, mock_factory=MockVideoBackend)`. Backend Google Flow dùng model Veo 3.1 Lite; cần extension WebSocket có kết nối và đang mở project. Backend giả lập vẫn nằm trong `features/generation/testing/` và được bật qua chế độ test.

`features/generation/application/google_flow_video_backend.py` chuyển contract của `VideoRunner` sang provider workflow: tạo job, poll, tải media, trả chunk và release. Provider lấy project ID từ status URL của extension; API/CDN được cấu hình trong `providers/google_flow/`. Profile browser riêng và script kiểm tra login vẫn nằm trong `ui/main_window.py`. Kiểm thử tích hợp dùng extension/API/CDN giả lập; chưa gửi request tạo video thật.

Feature này còn có MuseRunner (application/muse_runner.py) và trang "Tạo video Muse" (ui/muse_page.py). Hai thành phần này cũng đọc các dòng veo3 của CSV nhưng tạo video bằng cách điều khiển chat muse.ai qua providers/muse/ (muse_client.py, dom_scripts.py). Rule thuần (tiền tố "Tạo video 16:9", quy tắc của đoạn chat, timeout) nằm ở domain/muse.py. Muse chỉ hydrate khi trang đang hiển thị, nên trang điều khiển chạy trong một cửa sổ tool không viền đặt ngoài màn hình. Mỗi tin gửi một batch 1–10 prompt (chọn trên trang, mặc định 3, app nhớ lựa chọn trong generation_settings.json khóa muse; Muse khuyên tối đa 5); batch nhiều prompt ghi mã [asset_id] trước mỗi prompt, Muse trả cả batch trong một lượt và video được ghép với mã theo chữ "[mã]" đứng trước video và mã trong tên file — không chắc thì báo lỗi mã đó, không đoán theo thứ tự. Cứ khoảng 12 video thì mở đoạn chat mới. Video ghi ra footage/<asset_id>.mp4 với provider=muse. Dòng nào đã có file thì bỏ qua, nên VEO3 và Muse không tạo trùng.

### Video builder

features/video_builder/ nhận asset từ CSV hoặc media manifest, sở hữu timeline/render workflow và adapter engine dựng. Nó không đọc state card nội bộ của footage/generation.

## Contract dùng chung

- CSV project là boundary trao đổi hiện tại giữa các feature.
- asset_id là identity ổn định; provider và path là output contract.
- Khi có nhiều output, dùng manifest hoặc JSON array có schema.
- Runtime data tiếp tục nằm trong data/; refactor source không đổi settings, log, recovery hoặc database.
- Download engine dùng chung nhận request/result thuần, không nhận StockCandidate hay GenerationJob.

## Ghép nối UI

Sidebar thuộc app shell. Mỗi feature cung cấp page/widget/controller riêng. Main window chỉ khởi tạo dependency, đăng ký page, nối signal cấp ứng dụng và quản lý shutdown.

Code nghiệp vụ mới không được thêm vào ui/main_window.py. File này còn logic footage cũ, phần đăng nhập Google Flow và phần đăng nhập Muse (browser, trang "Đăng nhập Muse", kiểm tra login). Các phần này sẽ được tách dần theo behavior test, không rewrite big-bang.

## Quy tắc provider

- providers/stock/ tích hợp nguồn stock.
- providers/google_flow/ tích hợp session, giao thức RPC và kết nối extension của Google Flow; orchestration generation vẫn thuộc feature generation.
- providers/muse/ điều khiển chat muse.ai qua DOM. Muse không có SDK, nên client chỉ biết DOM; hàng đợi/CSV thuộc feature generation.
- Provider trả result có cấu trúc; JavaScript DOM trả ok, code, message, data và debug.
- Page samples là test fixtures, không tham gia runtime.
- Không dùng class Angular sinh động làm selector chính.

## Nợ kỹ thuật hiện tại

Cấu trúc thư mục đã đúng hướng nhưng dependency chưa hoàn toàn đạt trạng thái đích:

1. `ui/main_window.py` vẫn chứa nhiều state/orchestration footage, script kiểm tra login Google Flow và phần browser/trang đăng nhập/kiểm tra login Muse. Cần tách lần lượt FootagePage, LoginPage, session adapter của Google Flow và Muse, và application controller dựa trên behavior test.
2. app/settings_service.py đang import catalog AI và default của stock provider. Cần tách AppSettings thành cấu hình app chung và cấu hình theo feature/provider, sau đó compose ở bootstrap.
3. infrastructure/browser và infrastructure/proxy đang nhận AppSettings. Cần thay bằng BrowserConfig và ProxyConfig nhỏ, không phụ thuộc application settings.
4. Stock provider đang map trực tiếp sang model StockCandidate của footage. Điều này chấp nhận được khi provider chỉ phục vụ footage; nếu provider được tái sử dụng, cần provider DTO/port trung lập.
5. features/footage/application/download_utils.py còn hiểu StockCandidate. Trước khi generation dùng download chung, cần đưa download request/result thuần xuống infrastructure.

Đây là roadmap refactor theo boundary, không phải lý do để rewrite toàn bộ cùng lúc. Mọi bước phải giữ behavior và dữ liệu runtime tương thích. Repo hiện không có test tự động (tests/ đã xóa 2026-09-28), nên mỗi bước cần kiểm tra bằng smoke test hoặc chạy thật.

## Chiến lược thay đổi

Mỗi lần tách module phải giữ behavior và runtime data, di chuyển một boundary nhỏ, cập nhật import/test/build, chạy compile và toàn bộ test, rồi mới xóa path cũ.

Cấu trúc này giữ ownership theo feature nhưng vẫn tái sử dụng provider và infrastructure, phù hợp khi ứng dụng phát triển thành media production suite.
