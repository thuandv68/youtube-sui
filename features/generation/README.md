# Generation Feature

Feature sở hữu nghiệp vụ tạo media AI (video VEO3, sau này là ảnh), độc lập với provider cụ thể.

Trạng thái: **tạo video VEO3 đã triển khai** (trang "Tạo video VEO3"). App gọi Flow SDK qua mini-app "YTS Bridge" chạy trong Flow; tool này là thành phần bắt buộc khi chạy thật, không được xóa. Tạo ảnh chưa làm.

Phạm vi dự kiến:

- Domain job/output dùng chung cho video và ảnh.
- Queue, Start/Stop/Resume/Retry và chống submit trùng.
- CSV/recovery và quy tắc ghi output.
- Trang/card tạo video và tạo ảnh.

Tool chạy trong Flow không lưu được state, nên toàn bộ queue/recovery thuộc feature này. Adapter nói chuyện với tool nằm tại `providers/google_flow/`.

## Tài liệu

- [docs/VIDEO_GENERATION.md](docs/VIDEO_GENERATION.md): nghiên cứu, spike và thiết kế chính thức (mục 8) tạo video VEO3.
