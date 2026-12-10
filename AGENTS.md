# Hướng dẫn cho agent (Claude Code, Codex, Cursor...)

Youtube Suite AI là app desktop PySide6 (`main.py`, người dùng thường mở bằng `youtube-suite.exe` / `run_windows.bat`).
Mỗi phiên app luôn mở một **kênh giám sát + điều khiển** (`app/live_control.py`), nên agent theo dõi và điều khiển được
app đang chạy **dù người dùng tự mở hay agent mở**. Không cần đọc stdout của process.

## Việc đầu tiên: app đang mở hay đóng?

```bash
python dev_scripts/ctl.py
```

In ra một trong các trạng thái (kèm mã thoát) và tóm tắt đang làm gì:

| Kết quả | Mã | Ý nghĩa / làm gì tiếp |
|---|---|---|
| `APP ĐANG MỞ, điều khiển được` | 0 | Có tóm tắt: luồng Muse, tài khoản, job, lỗi gần nhất. Dùng các lệnh bên dưới. |
| `APP ĐÃ ĐÓNG` | 3 | Không có process. Muốn chạy thì mở app (xem cuối file). |
| `APP ĐÃ TẮT ĐỘT NGỘT` | 4 | Crash/bị kill. In trạng thái cuối; xem `data/logs/crash/`, `data/logs/heartbeat/`. |
| `APP ĐANG MỞ NHƯNG KHÔNG PHẢN HỒI` | 5 | Treo. Xem `data/logs/heartbeat/` (gui_lag tăng = luồng giao diện treo). |
| `... KHÔNG CÓ KÊNH ĐIỀU KHIỂN` | 6 | Bản đang chạy cũ hơn tính năng này / chưa khởi động xong. Chờ, hoặc nhờ người dùng mở lại. |

## Giám sát

```bash
python dev_scripts/ctl.py status          # JSON đầy đủ: trang hiện tại, Muse (chế độ, từng luồng, batch, tài khoản, lỗi), footage, VEO3
python dev_scripts/ctl.py log 100         # 100 dòng Nhật ký cuối
python dev_scripts/ctl.py shot            # chụp cửa sổ app -> data/live/screenshot.png (mở ảnh để xem)
```

File (đọc được cả khi app đã tắt):
- `data/live/status.json` — ghi lại mỗi 5 giây; `closing: true` = đóng bình thường.
- `data/live/live_<thời gian>_<pid>.log` — mọi dòng Nhật ký + cảnh báo của phiên.
- `data/live/control.json` — pid, cổng, token; **chỉ tồn tại khi app đang mở** (crash thì còn sót, `ctl.py` tự nhận ra).
- Log Muse chi tiết (DIAG từng bước): đường dẫn ở `status.muse.detail_log` (`data/logs/veo3/`).
- `data/logs/heartbeat/` (RAM, độ trễ GUI), `data/logs/crash/`, `data/logs/run/` (footage).

## Điều khiển

```bash
python dev_scripts/ctl.py show muse|muse_login|meta_login|search|veo3|envato|flow
python dev_scripts/ctl.py stop                       # Muse: dừng gửi tin mới (batch đang tạo vẫn chờ tải về)
python dev_scripts/ctl.py start [đường_dẫn.csv]      # Muse: tạo mọi video chưa có  ⚠ TỐN HẠN MỨC
python dev_scripts/ctl.py retry                      # Muse: chạy lại video lỗi      ⚠ TỐN HẠN MỨC
python dev_scripts/ctl.py mode muse|muse2|muse3|meta|both
python dev_scripts/ctl.py batch 4                    # số prompt mỗi tin
python dev_scripts/ctl.py switch <luồng 1-3> <id|tên tài khoản>
python dev_scripts/ctl.py check-accounts             # đọc lại hạn mức mọi tài khoản Muse
python dev_scripts/ctl.py eval "<python>"            # chạy code trong app, trên luồng GUI
```

`eval`: biến `w` = `MainWindow`, `app` = `QApplication`. Biểu thức thì trả luôn giá trị; nhiều câu lệnh thì gán `result = ...`.
Dùng khi chưa có lệnh riêng, ví dụ `ctl.py eval "w.muse_page.jobs[0].error"`, hoặc bấm nút:
`ctl.py eval "w.muse_page.some_button.click()"`. Tìm thuộc tính trong `ui/main_window.py`, `features/generation/ui/muse_page.py`.

API gốc: HTTP trên `127.0.0.1:<port>` với header `X-Token` (cả hai trong `control.json`); `GET /` liệt kê route.

## Quy tắc

- `start`, `retry` và mọi `eval` gửi tin/tạo video **tốn hạn mức thật** — chỉ làm khi người dùng yêu cầu.
  `check-accounts` không tốn hạn mức nhưng lần lượt đổi tài khoản trên trang Muse — chỉ chạy khi app không tạo video.
- Không đóng/kill app người dùng đang mở nếu không được bảo. Mở app mới sẽ **kill phiên cũ** (`app/instance_guard.py`).
- Mở app khi cần: `.venv\Scripts\pythonw.exe main.py` (hoặc `pythonw main.py`) chạy tách rời, rồi dùng `ctl.py` như trên.
  `dev_scripts/run_app_muse.py --csv ...` mở app + tự bắt đầu tạo Muse (tốn hạn mức).
- Commit/push thẳng lên `main`, không tạo nhánh.
