# Hạ tầng (Infrastructure)

Hạ tầng kỹ thuật có thể dùng bởi nhiều feature:

- browser/: Qt WebEngine controller.
- downloads/: transfer engine, archive, rename và download logging.
- proxy/: SOCKS bridge và cấu hình proxy runtime.

Infrastructure không được phụ thuộc model cụ thể như StockCandidate hoặc GenerationJob. Application layer phải chuyển dữ liệu nghiệp vụ thành request/result thuần trước khi gọi.
