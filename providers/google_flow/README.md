# Google Flow Provider

Boundary tích hợp Google Flow.

Hiện chỉ có phần đăng nhập: browser Google Flow dùng profile riêng (`app/paths.py::google_flow_profile_dir`), khai dấu vết trình duyệt giống Chrome (`infrastructure/browser/identity.py`). Trang `Login Google Flow` và script kiểm tra login (`GOOGLE_FLOW_CHECK_LOGIN_SCRIPT`) vẫn nằm trong `ui/main_window.py`, chưa tách vào provider này.

Cơ chế tạo video qua tool "YTS Bridge" (`bridge_client.py`, `bridge_protocol.py`, `switchable_bridge.py`, `flow_tool_samples/`) đã gỡ ngày 2026-10-01; tóm tắt nằm ở mục "Lịch sử" của [VIDEO_GENERATION.md](../../features/generation/docs/VIDEO_GENERATION.md). Khi có cơ chế mới, adapter của nó đặt ở đây và thực hiện cổng `VideoBackend` của feature generation.

`page_samples/_trang_chu.html` là HTML trang chủ Flow chụp khi đang đăng nhập, chỉ dùng tham khảo khi kiểm tra login. File bị gitignore (có thông tin phiên), không tham gia runtime.
