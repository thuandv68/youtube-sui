# Documentation Index

Tài liệu được quản lý theo ownership, không gom thiết kế của mọi module vào một thư mục chung.

## Cấp ứng dụng

- README.md: cách dùng và hành vi sản phẩm.
- ARCHITECTURE.md: ranh giới toàn hệ thống, dependency rule và technical debt.
- DOCUMENTATION.md: quy ước và chỉ mục tài liệu.

## Theo module

- features/footage/README.md: phạm vi feature footage.
- features/footage/docs/ARCHITECTURE.md: luồng và thiết kế chi tiết footage.
- features/generation/README.md: phạm vi feature generation.
- features/generation/docs/VIDEO_GENERATION.md: thiết kế VEO3 hiện tại (cổng VideoBackend, runner, recovery, chế độ test) và lịch sử YTS Bridge.
- features/video_builder/README.md: phạm vi video-builder tương lai.
- providers/google_flow/README.md: trách nhiệm provider Google Flow.
- providers/muse/: chưa có README; mô tả tạm nằm trong docstring của muse_client.py và dom_scripts.py, cùng mục Generation của ARCHITECTURE.md.
- infrastructure/README.md: browser, download và proxy dùng chung.
- README trong từng stock provider: hành vi và giới hạn riêng của provider.
- README trong page_samples: mục đích và cách cập nhật fixture.

## Quy ước tên

- README.md: entrypoint của module, ownership, API/boundary và link đến tài liệu chi tiết.
- docs/ARCHITECTURE.md: cấu trúc nội bộ của một module.
- docs/VIDEO_GENERATION.md hoặc docs/IMAGE_GENERATION.md: thiết kế một capability cụ thể.
- docs/DOM_CONTRACT.md: selector, script result và quy tắc automation của provider.
- docs/ADR-NNN-title.md: quyết định kiến trúc quan trọng và lý do.

Không dùng tên DESIGN.md hoặc MODULES.md chung chung vì không thể hiện module/capability sở hữu nội dung.
