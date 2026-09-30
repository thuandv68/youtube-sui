# Google Flow Provider

Boundary tích hợp Google Flow.

Hiện chỉ có phần đăng nhập: browser Google Flow dùng profile riêng (`app/paths.py::google_flow_profile_dir`), trang `Login Google Flow` và script kiểm tra login vẫn đang nối trong `ui/main_window.py`.

`bridge_client.py`: `FlowBridgeClient` mở tool "YTS Bridge" (URL `mode=VIEW`) trên một `QWebEnginePage` ẩn dùng chung profile Google Flow, dò frame có `window.ytsBridge`, kiểm tra version và gọi `startVideo`/`listJobs`/`readChunk`/`release` có timeout. Phát `page_reset` khi trang tool bị tải lại/crash để feature generation đánh dấu job mất kết nối. Mẫu tool khảo sát ban đầu nằm tại `flow_tool_samples/`.

`mock_api_bridge_client.py` + `switchable_bridge.py`: chế độ test bật bằng "Tùy chọn → Chế độ test" trên trang VEO3 (lưu `features.mock_bridge`). Bridge giả lập trả mp4 giả, không gọi Flow; chỉ đổi được khi hàng đợi không chạy.

`bridge_protocol.py` (thuần Python): ghép cặp phiên với frame tool, kiểm schema kết quả bridge, backoff kết nối lại.

`page_samples/_trang_chu.html` là HTML trang chủ Flow, chỉ dùng tham khảo khi kiểm tra login; không tham gia runtime.
