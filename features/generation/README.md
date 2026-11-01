# Feature Generation

Feature sở hữu nghiệp vụ tạo media AI (video VEO3, video Muse, sau này là ảnh), độc lập với provider cụ thể.

Trạng thái:

- **Tạo video VEO3: đã nối backend Google Flow** (model Veo 3.1 Lite).
  - Trang "Tạo video VEO3" giữ nguyên phần khung `VideoRunner`: hàng đợi, nghỉ giữa video, ghi file/CSV, inflight/recovery, tự nghỉ khi bị từ chối.
  - Runner gọi `GoogleFlowVideoBackend` qua cổng `VideoBackend` (`application/video_backend.py`). Backend lấy project từ status của extension, xin token qua WebSocket, gọi API, poll, tải file và trả chunk.
  - "Tùy chọn → Chế độ test" đổi sang backend giả lập (`testing/mock_backend.py`) để thử luồng phía app.
  - Kiểm thử tích hợp hiện dùng transport giả; cần cấu hình API/session và extension để chạy thật.
- **Tạo video Muse đã triển khai** (trang "Tạo video Muse", `application/muse_runner.py`, `ui/muse_page.py`, rule thuần ở `domain/muse.py`).
  - Ảnh tham chiếu: dòng `veo3` có cột `ref`/`reference` trỏ tới ảnh, hoặc CSV cũ dùng
    `path=ref/ten-anh.png`, sẽ tự gắn ảnh vào composer Muse trước khi gửi prompt. Đường dẫn tương đối
    được tìm từ thư mục CSV rồi thư mục project cha (ví dụ CSV ở `beats/`, ảnh ở `ref/`). Các prompt
    liên tiếp dùng cùng đúng một bộ ảnh ref được gom chung theo cài đặt số prompt/tin; đổi ref hoặc
    chuyển giữa có-ref/không-ref thì tự tách batch để không ghép nhầm ảnh.
  - Đọc cùng các dòng `item_type=veo3`. Mỗi lần gửi 1 prompt; prompt nào chưa có "Tạo video 16:9" thì thêm tiền tố này vào đầu.
  - Chờ video trong câu trả lời, đọc blob rồi lưu `footage/<asset_id>.mp4` và ghi `provider=muse`.
  - Mỗi lần chạy mở đoạn chat mới (`/thread/new`), cứ 12 video lại đổi đoạn chat. Tin đầu của mỗi đoạn chat nhắc lại quy tắc.
  - Không gửi gì khi chưa đăng nhập Muse. Dòng đã có file thì bỏ qua.
  - Adapter nằm ở `providers/muse/`. Trang đăng nhập "Đăng nhập Muse" vẫn nằm trong `ui/main_window.py`.
- **Tạo video Meta AI** (meta.ai) dùng chung trang "Tạo video Muse/Meta" và chung runner (`MuseRunner` với
  `META_SPEC`, `application/chat_video_spec.py`); rule thuần ở `domain/meta_ai.py`, adapter ở `providers/meta_ai/`.
  - Ô "Tạo bằng": chỉ Muse (mặc định, luồng như trước khi có Meta), Muse + Meta AI song song, chỉ Meta AI. Song song thì hai runner dùng
    chung hàng đợi và khóa CSV (`application/chat_video_dispatcher.py`): bên nào rảnh lấy batch kế; Muse hết hạn
    mức tuần thì rút lui, Meta AI làm nốt (và ngược lại).
  - Luôn gửi dạng batch có mã, chế độ "Suy nghĩ". Meta ghi mã ngay dưới video (ngược Muse), ghép theo
    `match_meta_reply`. Video 1280×720, 10s, ghi `provider=meta`.
  - Meta không có trang hạn mức: hết quota chỉ biết qua chữ "quota" trong câu trả lời (một tài khoản free hết
    sau ~10 video). Prompt bị hết quota được đưa về hàng đợi; tài khoản nghỉ `META_QUOTA_COOLDOWN_HOURS` giờ, xoay
    sang tài khoản kế tiếp ở tab "Đăng nhập Meta AI" (thêm bằng cookie, `providers/meta_ai/account_store.py`).
  - **CHƯA TEST APP CHẠY THỰC TẾ VỚI META.AI** (2026-10-15): mới thử thủ công trên Chrome (batch, chế độ Suy nghĩ,
    ghép mã, quota) và giả lập runner/điều phối bằng client giả. Chưa kiểm chứng trong app: ghi tin vào ô nhập
    Lexical (`fill_js`, `setEditorState`), gửi/poll/tải video trên trang ẩn, kiểm tra đăng nhập, xoay tài khoản khi
    hết quota, tên cookie phiên (`SESSION_COOKIES` đang đoán). `META_QUOTA_COOLDOWN_HOURS`/`META_DAILY_CAP` là số tạm.
- Tạo ảnh chưa làm.

Phạm vi dự kiến:

- Domain job/output dùng chung cho video và ảnh.
- Queue, Start/Stop/Resume/Retry và chống submit trùng.
- CSV/recovery và quy tắc ghi output.
- Trang/card tạo video và tạo ảnh.

Toàn bộ queue/recovery thuộc feature này; adapter của dịch vụ ngoài (Flow, Muse) nằm ở `providers/` và chỉ lo phần gửi/nhận.

`testing/` chứa code chỉ phục vụ thử nghiệm (backend giả lập); luồng chính không import trực tiếp, chỉ composition root truyền factory vào.

## Tài liệu

- [docs/VIDEO_GENERATION.md](docs/VIDEO_GENERATION.md): thiết kế VEO3 hiện tại (cổng `VideoBackend`, runner, recovery, chế độ test).
