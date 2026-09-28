# Project Architecture

## Product scope

Ứng dụng là desktop media workflow tổng hợp với bốn feature độc lập: tìm footage, tạo video AI, tạo ảnh AI và dựng video.

## Directory map

    app/                         bootstrap, config, paths, logging, lifecycle
    ui/                          app shell và UI dùng chung
      pages/                     page cấp ứng dụng, hiện có Settings
    features/
      footage/
        domain/                  model và rule thuần
        application/             search/download orchestration
        project/                 CSV, recovery và progress
        storage/                 asset library, thumbnail persistence
        ai/                      AI scoring dành riêng cho footage
        ui/                      queue controller, footage card
      generation/                tạo video VEO3 qua Flow (domain/project/application/ui)
      video_builder/             feature dựng video trong tương lai
    providers/
      stock/                     Envato, Pexels, Pixabay
      google_flow/               tích hợp Google Flow (hiện có login)
    infrastructure/
      browser/                   browser controller dùng chung
      downloads/                 transfer, archive, rename, download log
      proxy/                     network/proxy dùng chung

## Dependency direction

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

## Feature boundaries

### Footage

features/footage/ sở hữu SearchInputRow, StockCandidate, search/download workflow, CSV/recovery, asset library và AI scoring. Stock provider nằm ngoài feature vì là adapter dịch vụ.

### Generation

features/generation/ sở hữu VideoJob/VideoSettings, đọc dòng veo3 từ CSV, VideoRunner (hàng đợi 1 luồng, nghỉ ngẫu nhiên, tải về, ghi CSV, recovery inflight) và trang "Tạo video VEO3". Nó gọi Flow SDK qua providers/google_flow/bridge_client.py (tool "YTS Bridge" chạy trong Flow, trang ẩn dùng chung profile Google Flow). Ghi provider/path dùng lại features/footage/project/beat_csv_writer.py (contract CSV chung). Thiết kế: features/generation/docs/VIDEO_GENERATION.md mục 8.

Hiện providers/google_flow/ chỉ còn phần đăng nhập Google Flow (profile browser riêng, kiểm tra login).

### Video builder

features/video_builder/ nhận asset từ CSV hoặc media manifest, sở hữu timeline/render workflow và adapter engine dựng. Nó không đọc state card nội bộ của footage/generation.

## Shared contracts

- CSV project là boundary trao đổi hiện tại giữa các feature.
- asset_id là identity ổn định; provider và path là output contract.
- Khi có nhiều output, dùng manifest hoặc JSON array có schema.
- Runtime data tiếp tục nằm trong data/; refactor source không đổi settings, log, recovery hoặc database.
- Download engine dùng chung nhận request/result thuần, không nhận StockCandidate hay GenerationJob.

## UI composition

Sidebar thuộc app shell. Mỗi feature cung cấp page/widget/controller riêng. Main window chỉ khởi tạo dependency, đăng ký page, nối signal cấp ứng dụng và quản lý shutdown.

Code nghiệp vụ mới không được thêm vào ui/main_window.py. File này còn logic footage cũ và sẽ được tách dần theo behavior test, không rewrite big-bang.

## Provider rules

- providers/stock/ tích hợp nguồn stock.
- providers/google_flow/ tích hợp session và tạo media của Google Flow.
- Provider trả result có cấu trúc; JavaScript DOM trả ok, code, message, data và debug.
- Page samples là test fixtures, không tham gia runtime.
- Không dùng class Angular sinh động làm selector chính.

## Current technical debt

Cấu trúc thư mục đã đúng hướng nhưng dependency chưa hoàn toàn đạt trạng thái đích:

1. `ui/main_window.py` vẫn chứa nhiều state/orchestration footage và cả script kiểm tra login Google Flow. Cần tách lần lượt FootagePage, LoginPage, Google Flow session adapter và application controller dựa trên behavior test.
2. app/settings_service.py đang import catalog AI và default của stock provider. Cần tách AppSettings thành cấu hình app chung và cấu hình theo feature/provider, sau đó compose ở bootstrap.
3. infrastructure/browser và infrastructure/proxy đang nhận AppSettings. Cần thay bằng BrowserConfig và ProxyConfig nhỏ, không phụ thuộc application settings.
4. Stock provider đang map trực tiếp sang model StockCandidate của footage. Điều này chấp nhận được khi provider chỉ phục vụ footage; nếu provider được tái sử dụng, cần provider DTO/port trung lập.
5. features/footage/application/download_utils.py còn hiểu StockCandidate. Trước khi generation dùng download chung, cần đưa download request/result thuần xuống infrastructure.

Đây là roadmap refactor theo boundary, không phải lý do để rewrite toàn bộ cùng lúc. Mọi bước phải giữ test xanh và dữ liệu runtime tương thích.

## Change strategy

Mỗi lần tách module phải giữ behavior và runtime data, di chuyển một boundary nhỏ, cập nhật import/test/build, chạy compile và toàn bộ test, rồi mới xóa path cũ.

Cấu trúc này giữ ownership theo feature nhưng vẫn tái sử dụng provider và infrastructure, phù hợp khi ứng dụng phát triển thành media production suite.
