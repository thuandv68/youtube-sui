# Feature Generation

Feature sở hữu nghiệp vụ tạo media AI (video VEO3, video Muse, sau này là ảnh), độc lập với provider cụ thể.

Trạng thái:

- **Tạo video VEO3: đã nối backend Google Flow** (model Veo 3.1 Lite).
  - Trang "Tạo video VEO3" giữ nguyên phần khung `VideoRunner`: hàng đợi, nghỉ giữa video, ghi file/CSV, inflight/recovery, tự nghỉ khi bị từ chối.
  - Runner gọi `GoogleFlowVideoBackend` qua cổng `VideoBackend` (`application/video_backend.py`). Backend lấy project từ status của extension, xin token qua WebSocket, gọi API, poll, tải file và trả chunk.
  - "Tùy chọn → Chế độ test" đổi sang backend giả lập (`testing/mock_backend.py`) để thử luồng phía app.
  - Kiểm thử tích hợp hiện dùng transport giả; cần cấu hình API/session và extension để chạy thật.
- **Tạo video Muse đã triển khai** (trang "Tạo video Muse", `application/muse_runner.py`, `ui/muse_page.py`, rule thuần ở `domain/muse.py`).
  - Đọc cùng các dòng `item_type=veo3`. Mỗi lần gửi 1 prompt; prompt nào chưa có "Tạo video 16:9" thì thêm tiền tố này vào đầu.
  - Chờ video trong câu trả lời, đọc blob rồi lưu `footage/<asset_id>.mp4` và ghi `provider=muse`.
  - Mỗi lần chạy mở đoạn chat mới (`/thread/new`), cứ 12 video lại đổi đoạn chat. Tin đầu của mỗi đoạn chat nhắc lại quy tắc.
  - Không gửi gì khi chưa đăng nhập Muse. Dòng đã có file thì bỏ qua.
  - Adapter nằm ở `providers/muse/`. Trang đăng nhập "Đăng nhập Muse" vẫn nằm trong `ui/main_window.py`.
- Tạo ảnh chưa làm.

Phạm vi dự kiến:

- Domain job/output dùng chung cho video và ảnh.
- Queue, Start/Stop/Resume/Retry và chống submit trùng.
- CSV/recovery và quy tắc ghi output.
- Trang/card tạo video và tạo ảnh.

Toàn bộ queue/recovery thuộc feature này; adapter của dịch vụ ngoài (Flow, Muse) nằm ở `providers/` và chỉ lo phần gửi/nhận.

`testing/` chứa code chỉ phục vụ thử nghiệm (backend giả lập); luồng chính không import trực tiếp, chỉ composition root truyền factory vào.

## Tài liệu

- [docs/VIDEO_GENERATION.md](docs/VIDEO_GENERATION.md): thiết kế VEO3 hiện tại (cổng `VideoBackend`, runner, recovery, chế độ test) và lịch sử YTS Bridge.
