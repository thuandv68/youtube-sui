"""Envato provider integration (scrape qua browser nhúng, không có API công khai).

Khác `pexels/` và `pixabay/`, package này cố tình KHÔNG re-export gì: `app.settings_service`
cần `providers.stock.envato.constants` + `search_url_builder`, trong khi `browser_controller` lại
import ngược `app.settings_service` — re-export ở đây sẽ tạo circular import. Import trực tiếp
từng submodule khi cần.
"""
