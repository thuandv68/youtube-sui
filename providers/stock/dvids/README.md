# DVIDS Hub provider

Dùng `provider=dvids` trong CSV. Provider hỗ trợ cả `item_type=image` (được chuẩn hóa thành
`photos`) và `item_type=stock-video`.

DVIDS yêu cầu access key. Tạo application tại https://api.dvidshub.net rồi nhập key trong
**Cài đặt > Nguồn tìm kiếm > DVIDS Hub**.

Luồng xử lý:

1. `/search` tìm asset theo `visual_query`.
2. `/asset` lấy ảnh gốc hoặc danh sách MP4.
3. Ảnh tải bản gốc; video ưu tiên bản gần 1080p nhất.

Nội dung DVIDS nhìn chung là tác phẩm Chính phủ Hoa Kỳ, nhưng một số asset có quyền của bên
thứ ba. Luôn kiểm tra mục copyright trên trang asset. Không được dùng theo cách ngụ ý DoD bảo
trợ hoặc chứng thực sản phẩm/dịch vụ.

Tài liệu: https://api.dvidshub.net/docs
