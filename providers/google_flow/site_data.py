"""Domain/origin dữ liệu trang của Google Flow dùng cho "Xóa dữ liệu Flow (giữ đăng nhập)".

Không gồm google.com / accounts.google.com: cookie phiên đăng nhập tài khoản Google nằm ở đó.
"""

from __future__ import annotations

FLOW_SITE_DOMAINS = ("flow.google.com", "labs.google", "usercontent.goog")
FLOW_SITE_ORIGINS = ("https://flow.google.com", "https://labs.google")
