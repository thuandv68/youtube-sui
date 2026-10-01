# Feature Footage

Feature tìm footage và ảnh stock hiện đang hoạt động.

- domain/: model và rule thuần.
- application/: search runner, download runner và persistence orchestration.
- project/: đọc/ghi CSV, progress và recovery.
- storage/: asset library và thumbnail.
- ai/: AI scoring dành riêng cho chọn stock.
- ui/: queue controller và footage card.

Provider được inject từ providers/stock/. Transfer, browser và proxy đến từ infrastructure/. Code trong feature không được import UI của app shell.

## Tài liệu

- docs/ARCHITECTURE.md: schema CSV, search, scoring, result, download và recovery của feature footage.
