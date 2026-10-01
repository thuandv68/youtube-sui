# Provider Google Flow

Boundary tích hợp Google Flow.

Browser Google Flow dùng profile riêng (`app/paths.py::google_flow_profile_dir`) và khai dấu vết trình duyệt giống Chrome (`infrastructure/browser/identity.py`). Trang `Đăng nhập Google Flow` và script kiểm tra login (`GOOGLE_FLOW_CHECK_LOGIN_SCRIPT`) vẫn nằm trong `ui/main_window.py`, chưa tách vào provider này.

Cơ chế tạo video qua tool "YTS Bridge" đã gỡ ngày 2026-10-01; tóm tắt nằm ở mục "Lịch sử" của [VIDEO_GENERATION.md](../../features/generation/docs/VIDEO_GENERATION.md).

WebSocket service nhận message từ extension và hỗ trợ ping/token request-response. Phần RPC vẫn được kiểm tra riêng qua `research/demo_flow_rpc.py`:

- `extension_websocket.py`: server asyncio loopback, nhận message, ping/pong và ghép `captcha_request`/`captcha_response` theo request ID.
- `extension_websocket_service.py`: quản lý event loop trên QThread; `request_captcha_token()` trả `Future[str]`.
- `rpc_protocol.py`: dựng payload RPC và parse response.
- `rpc_client.py`: dựng và gửi HTTP request batchexecute.

`GoogleFlowVideoWorkflow.create_video_from_extension()` yêu cầu token qua WebSocket service rồi chạy request HTTP trong worker thread. `GoogleFlowVideoBackend` trong `features/generation/application/` kết nối workflow vào `VideoRunner`: create, poll, parse `as29s`, tải signed URL trên allowlist và trả base64 chunks. Chỉ bước tạo video yêu cầu token; polling, preview và download không xin token. API/CDN cần phản hồi theo schema ở `research/duong.txt`; kiểm thử tích hợp dùng stub, chưa gửi request thật.

`page_samples/_trang_chu.html` là HTML trang chủ Flow chụp khi đang đăng nhập, chỉ dùng tham khảo khi kiểm tra login. File bị gitignore (có thông tin phiên), không tham gia runtime.
