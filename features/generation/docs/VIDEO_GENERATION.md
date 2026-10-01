# Tạo video VEO3

Trạng thái (2026-10-01): **đã nối API nội bộ do người dùng tự phát triển và sở hữu** cùng extension WebSocket vào trang tạo video. Đây không phải API nội bộ hay endpoint tạo video của Google Flow; `GoogleFlowVideoWorkflow` gửi request tới link API cấu hình trong `data/google_flow_api.json` (mặc định `http://localhost:8080/`, xem mục "Cấu hình link API"). UI hiện chỉ cho chọn Veo 3.1 Lite (720p, 8 giây); cần extension kết nối và đang mở project để bật Start. Kiểm thử tích hợp hiện dùng WebSocket/API/CDN stub, chưa gửi request tạo video thật.

## 1. Mục tiêu

Tạo một video qua API nội bộ cho mỗi row `item_type=veo3` trong CSV, tải video về máy, đặt tên theo `asset_id`, ghi `provider`/`path` ngược vào CSV và hiển thị trạng thái theo từng card.

## 2. Kiến trúc hiện tại

```
VideoGenerationPage ──lệnh──▶ VideoRunner ──VideoBackend──▶ SwitchableVideoBackend
                                                            ├─ GoogleFlowVideoBackend (mặc định)
                                                            └─ MockVideoBackend     (Chế độ test)
```

- `VideoRunner` sở hữu toàn bộ nghiệp vụ và không biết cơ chế gửi job. Nó chỉ gọi cổng `VideoBackend` (`application/video_backend.py`).
- `GoogleFlowVideoBackend` chuyển start/poll/download/chunk/release sang `GoogleFlowVideoWorkflow`; project ID lấy từ `status.labsTabUrl` của extension.
- Khi bấm Start, `create_video_from_extension()` gửi `captcha_request` qua WebSocket tới extension do người dùng sở hữu; response `captcha_response` được ghép theo ID. Token nhận về được đưa vào payload gửi tới API nội bộ do người dùng sở hữu, chạy trong worker thread. Luồng này không gọi API tạo video của Google Flow.
- Chỉ bước create cần token CAPTCHA; poll, lấy preview và download dùng session/API contract của backend, không yêu cầu token mới.
- `UnavailableBackend` vẫn là fallback cho trường hợp chưa cấu hình backend; không còn là primary.
- Job được ghi nhận ở backend ngay khi gửi: trong lúc chờ token/API, `list_jobs` vẫn báo `running`, runner không báo mất job dù bước tạo chậm.
- Sau khi có mediaId, poll/tải đi qua HTTP tới API; extension mất kết nối WebSocket không làm mất job đã gửi (chỉ job đang chờ token bị lỗi "Không gửi được").
- Trạng thái media đọc ở `row[5][8][0]` của response `jwpduf`: `2`/`6` đang xử lý, `3` xong, mã khác → job lỗi "API báo tạo video thất bại (mã trạng thái N)". Hai tập mã nằm ở `PROCESSING_STATUS_CODES`/`COMPLETED_STATUS_CODES` trong `providers/google_flow/video_workflow.py`.
- Mỗi lúc chỉ có một lượt poll/tải; lượt poll đến khi lượt trước chưa xong chỉ nhận trạng thái đang có. Video xong nhưng tải lỗi 3 lần liên tiếp → job lỗi, không làm hỏng lượt poll của job khác. Job ở nhiều project được poll theo từng project.
- Runner nhả (`release`) job ở backend khi job lỗi/mất (trừ job quá thời gian còn chờ xong muộn); `reconnect` xóa mọi job ở backend. Backend không giữ job "ma" bị poll mãi.

### Cấu hình link API

File `data/google_flow_api.json` (cạnh `.exe` khi đóng gói; `providers/google_flow/api_config.py` tự tạo với giá trị mặc định nếu chưa có). Sửa file rồi mở lại app:

```json
{
  "base_url": "http://localhost:8080/",
  "batchexecute_path": "/_/AiSandboxAngularFrontend/data/batchexecute",
  "asset_allowed_hosts": ["flow-content.google"]
}
```

- `base_url`: gốc API của người dùng; request gửi tới `base_url + batchexecute_path`.
- `asset_allowed_hosts`: host HTTPS được phép cho URL preview/download video do API trả về.
- Biến môi trường `FLOW_API_BASE_URL`, `FLOW_BATCHEXECUTE_PATH`, `FLOW_ASSET_ALLOWED_HOSTS` (phân tách bằng dấu phẩy) ghi đè giá trị trong file.

### Cổng `VideoBackend`

Mô hình start → poll → đọc theo đoạn → release (API hiện trả trạng thái nhưng không có phần trăm tiến độ hoặc lệnh hủy job):

| Thành phần | Ý nghĩa |
|---|---|
| `state`, `message`, signal `state_changed(state, message)` | Trạng thái hiển thị: `unavailable`, `loading`, `ready`, `error`, `not_logged_in` (hiện banner "Mở Flow") |
| `can_generate` | `False` → trang khóa nút tạo, mọi lệnh tạo/tạo lại báo "chưa tạo được video" |
| `ensure_ready(callback(ok, message))` | Chuẩn bị trước khi gửi; `ok=False` → runner bỏ hàng đợi, hiện banner lỗi |
| `start_video(job_id, options, cb)` | Gửi 1 job, trả ngay. `options` = `VideoSettings.generate_options()` (`prompt`, `modelDisplayName`, `aspectRatio`, `resolution`, `durationSeconds`). `job_id` trùng không được tạo lại |
| `list_jobs(cb)` | `data` = danh sách `{ jobId, status: running/done/error, startedAt, finishedAt?, mimeType?, mediaId?, error?: { name, message } }` |
| `read_chunk(job_id, offset, length, cb)` | `data` = `{ chunk (base64), offset, total }`, đọc 1MB ký tự/lần |
| `release(job_id, cb)` | Giải phóng dữ liệu sau khi app đã lưu file |
| signal `jobs_lost(reason)` | Backend mất các job đang tạo → runner báo "Mất kết nối khi đang tạo", giữ inflight |
| signal `diag(message)` | Dòng kỹ thuật vào file log VEO3 |
| `reconnect(reason)` (tùy chọn) | Runner gọi khi `list_jobs` lỗi liên tục quá 90s lúc còn video đang tạo |

Mọi callback kết quả có dạng `(result, error)`: `result` là `{ ok, code, message, data }` hoặc `None`, `error` là lỗi kênh truyền (rỗng nếu gọi được).

### Chế độ test

- Bật bằng "Tùy chọn → Chế độ test" khi hàng đợi không chạy, lưu ở `features.mock_backend`.
- `MockVideoBackend` (`features/generation/testing/mock_backend.py`) luôn sẵn sàng. Mỗi video "xong" sau `YTS_MOCK_GENERATION_MS` (mặc định 1200ms) và trả một MP4 giả 1280×720, 4.011s, không phát được.
- Luồng chính không import mock: `ui/main_window.py` chỉ truyền `mock_factory`, backend giả lập được tạo khi bật lần đầu.
- Runner vẫn ghi file thật vào `footage/` và ghi CSV `provider=google_flow`. Vì vậy cần dùng CSV test riêng.
- Mock không giả lập lỗi. Các nhánh tự nghỉ, quá thời gian và mất job chưa thử được bằng mock.

## 3. Luồng của runner

1. Chọn CSV → đọc **tất cả** dòng `item_type=veo3` có `asset_id` và `visual_query` (prompt). Dòng đã xong (cột `path` trỏ tới file có thật, hoặc đã có `footage/<asset_id>.mp4`) hiện ✓ Xong.
2. Bấm "Bắt đầu tạo" → hỏi xác nhận kèm ước tính credit → gửi lần lượt các dòng **Chờ** theo thứ tự CSV.
3. `ensure_ready`, rồi gửi **1 job một lúc**, poll `list_jobs` mỗi 5s. Job xong → `read_chunk` → decode → kiểm tra box MP4 và kích thước khung → ghi `<thư mục CSV>/footage/<asset_id>.mp4` qua `.part` → ghi `provider=google_flow`, `path=<đường dẫn tuyệt đối>` vào CSV → `release`.
4. Lỗi từ backend → trạng thái Lỗi, lưu message gốc + lý do rút gọn (`classify_error`), không tự thử lại. "Không đủ credit" dừng hàng đợi. "Giới hạn tốc độ" → tự nghỉ (mục 4) nếu bật, nếu không thì dừng hàng đợi. Nút ↻ hoặc "Tạo lại N video" gửi lại, luôn hỏi xác nhận credit.
5. Sau mỗi video (xong hoặc lỗi) nghỉ ngẫu nhiên trong khoảng "Nghỉ giữa các video".
6. Dừng: ngừng gửi job mới; job đang tạo vẫn được chờ và tải về.
7. Khối kết quả chỉ hiện card của video tạo trong phiên hiện tại.

## 4. Recovery, chống trùng, tự nghỉ

- **Inflight:** mỗi job đã gửi được ghi vào `data/recovery/veo3_inflight_<hash CSV>.json`, chỉ xóa khi đã lưu video hoặc backend báo lỗi (không tạo video). Mất job / app bị đóng khi đang tạo → Lỗi "Mất kết nối khi đang tạo…"; lần mở CSV sau các asset này hiện Lỗi thay vì Chờ để tránh tốn credit 2 lần.
- **Timeout theo model** (`MODEL_SPECS`): Omni 5 phút, Veo Lite/Fast 8 phút, Quality 15 phút. Quá giờ → Lỗi "Quá thời gian", hàng đợi chạy tiếp, nhưng nếu job xong muộn trong lúc app còn chạy thì vẫn tải về.
- **Hàng đợi:** `data/recovery/veo3_queue_<hash CSV>.json` lưu asset chưa gửi, cấu hình và cờ `cooling_down`. Bấm Dừng/hết hàng đợi thì xóa; đóng app/crash thì giữ → mở lại CSV hiện banner "Khôi phục hàng đợi".
- **Chống gửi trùng:** một asset chỉ vào hàng đợi một lần; trước khi gửi bỏ qua nếu đã có file hoặc asset còn trong inflight (trừ khi người dùng xác nhận tạo lại). Khóa `veo3_lock_<hash>.json` (làm mới mỗi 5s, hết hạn 90s, bỏ qua khi process giữ khóa đã chết) chặn hai cửa sổ app cùng chạy một CSV.
- **Tự nghỉ rồi thử lại** (bật mặc định): lỗi giới hạn tốc độ → dừng gửi, đưa video vừa lỗi về đầu hàng đợi, nghỉ tăng dần `COOLDOWN_STEPS_MIN` = 10 → 20 → 40 → 60 → 60 → 60 phút; hết mỗi lần nghỉ gửi đúng 1 video thử; thành công thì chạy tiếp. Hết 6 lần vẫn bị từ chối → dừng, giữ file hàng đợi. Banner có nút "Thử ngay".
- **Công tắc** ("Tùy chọn", lưu ở `data/generation_settings.json` khóa `features`): `queue_persistence`, `auto_cooldown`, `mock_backend`.

## 5. Model và thông số

| Model (`modelDisplayName`) | API `model_key` | Resolution | Duration | Credit ước tính |
|---|---|---|---|---|
| `Veo 3.1 - Lite` | `veo_3_1_t2v_lite` | 720p | 8s | 10 |

- Cố định trên giao diện/backend: 16:9, 720p (1280×720), Lite 8s, một luồng. Nghỉ giữa các video 0–600s, mặc định 10–20s.
- Không có % tiến độ thật: % trên bảng/card ước tính theo `expected_seconds` (Omni 60s, Lite 150s, Fast 180s, Quality 420s), giữ tối đa 95% đến khi xong.

## 6. Log chẩn đoán

- Mỗi lần chọn CSV tạo `data/logs/veo3/veo3_<tên CSV>_<thời gian>.log` (giữ 30 file mới nhất); đường dẫn in ở dòng đầu khung Nhật ký.
- Backend Google Flow ghi dòng `backend: …`: cấu hình API lúc khởi động, kết nối/mất kết nối extension, đổi project, trạng thái backend; mỗi job: chờ/nhận token (thời gian, độ dài), gửi `YhhmEf` (project, model, độ dài prompt), HTTP status + thời gian từng RPC, mediaId/taskId và số credit còn lại; mỗi lần mã trạng thái đổi; tải video (host, thời gian, số byte, lỗi); release/reconnect. Lỗi HTTP ghi kèm 300 ký tự đầu của body. Không ghi token, cookie, XSRF hay chữ ký URL.
- Khung Nhật ký hiện thêm "API đã nhận <asset> · mediaId … · còn N credit" khi API nhận job.
- Ghi mọi dòng Nhật ký và dòng `DIAG` chỉ có trong file: môi trường, cấu hình mỗi lần chạy, dòng `backend: …` do backend phát, options mỗi job, kết quả `list_jobs` khi trạng thái đổi, từng `read_chunk`, thông tin MP4, file và dòng CSV đã ghi, nghỉ, lỗi, dừng; traceback đầy đủ khi callback lỗi bất ngờ ("Lỗi nội bộ VEO3"). base64 dài bị cắt khi ghi.

## 7. Cấu trúc code

| File | Vai trò |
|---|---|
| `features/generation/domain/models.py` | `VideoJob`, `VideoSettings`, `MODEL_SPECS`, `GenerationFeatures`, % ước tính, phân loại lỗi |
| `features/generation/domain/mp4_probe.py` | Kiểm tra box MP4, đọc kích thước/thời lượng/audio |
| `features/generation/project/csv_loader.py` | Đọc dòng veo3 từ CSV, đường dẫn `footage/<asset_id>.mp4` |
| `features/generation/project/job_store.py` | Cấu hình trang, inflight, hàng đợi, khóa CSV |
| `features/generation/application/video_backend.py` | Cổng `VideoBackend`, hằng trạng thái, `UnavailableBackend` |
| `features/generation/application/google_flow_video_backend.py` | Adapter API/WebSocket cho `VideoRunner`, mapping Lite và chunk download |
| `features/generation/application/switchable_backend.py` | Chuyển giữa backend chính và backend giả lập |
| `features/generation/application/video_runner.py` | Hàng đợi 1 luồng, nghỉ, poll, tải về, ghi file/CSV, recovery, tự nghỉ |
| `features/generation/application/video_logger.py` | File log `data/logs/veo3/` |
| `features/generation/testing/mock_backend.py` | Backend giả lập cho Chế độ test |
| `features/generation/ui/video_page.py`, `video_card.py` | Trang 2 khối, card + thumbnail (cache `data/veo3_thumbs/`) |
| `ui/main_window.py` | Chỉ nối: backend, runner, page, xác nhận khi đóng app lúc đang tạo |

## 8. Kiểm chứng

- Không có bộ test tự động (thư mục `tests/` đã xóa 2026-09-28).
- 2026-10-01: smoke test offscreen (dữ liệu ở thư mục tạm) đạt 22/22. Các mục đã thử:
  - backend trống từ chối và không để lại khóa/hàng đợi;
  - Chế độ test tạo 2 video, ghi file và CSV đúng dòng, dòng footage không bị động tới, inflight/hàng đợi/khóa được dọn;
  - mở lại CSV thấy đã xong;
  - `VideoRunner` tích hợp với `GoogleFlowVideoBackend` qua fixture: nhận status project, nhận token giả qua WebSocket, gọi stub `YhhmEf`/`jwpduf`/`as29s`, tải MP4 fixture, ghi file và release; không có request mạng thật.
