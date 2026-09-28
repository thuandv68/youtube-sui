# VEO3 Video Generation

Trạng thái: **đã triển khai** (2026-09-28): trang "Tạo video VEO3" trong app, xem mục 8. Mục 3–7 giữ lại làm lịch sử nghiên cứu/spike.

## 1. Mục tiêu

Tạo một video Google Flow cho mỗi row `item_type=veo3` trong CSV, tải video về máy, đặt tên theo `asset_id`, ghi `provider`/`path` ngược vào CSV và hiển thị trạng thái theo từng card.

## 2. Vì sao bỏ hướng DOM

Hướng cũ điều khiển giao diện trang project Flow: nhập prompt vào ProseMirror, ghép tile kết quả với job, mở menu tải xuống. Cách này phụ thuộc DOM Angular dễ đổi, khó ghép đúng output khi chạy nhiều job, và không chạy song song an toàn. Toàn bộ code, tài liệu và mẫu khảo sát của hướng này đã được gỡ.

## 3. Khảo sát tool "Veo 3.1 CSV Batcher"

Người dùng đã nhờ AI trình tạo công cụ của Flow làm một mini-app chạy trực tiếp trong Flow. Mã nguồn lưu tại `providers/google_flow/flow_tool_samples/` (`app.tsx`, `1.tsx` = Primitives, `2.tsx` = StoryCard, ảnh chụp `image_0.png`, `image_1.png`).

Cơ chế chính: tool không điều khiển DOM mà gọi SDK nội bộ `flow-sdk`, mỗi video là một lời gọi:

```ts
const result = await Flow.generate.video({
  prompt, modelDisplayName: 'Veo 3.1 - Fast', aspectRatio: '16:9',
  durationSeconds: 8, resolution: '360p' /* tùy chọn */,
});
// result = { base64, mimeType, mediaId }
```

Tool có worker pool 1–3 luồng, tải file qua `Flow.download` (tên `{asset_id}.mp4`) và gói ZIP bằng JSZip.

Lỗi của tool mẫu, không dùng nguyên cho production:

- Header yêu cầu `itemtype`, CSV của app dùng `item_type`.
- Regex tách cột làm vỡ prompt có dấu cách mà không bọc ngoặc kép.
- Video chỉ giữ trong RAM của tab, reload là mất.
- Nút "Tạo video ngay"/"Tạo lại" không chặn khi batch đang chạy, dễ submit trùng.
- Dừng không hủy được job đang chạy. Không có retry/timeout/mã lỗi.

## 4. Flow SDK và sandbox (theo trả lời của AI Flow)

Nguồn: hỏi trực tiếp AI trình tạo công cụ của Flow. Những điểm ghi "cần kiểm chứng" phải được spike xác nhận.

### API

| API | Tham số chính | Trả về |
|---|---|---|
| `Flow.generate.video(o)` | `prompt`, `modelDisplayName` (bắt buộc), `aspectRatio` `16:9`/`9:16`, `durationSeconds`, `resolution` `360p`/`720p`, `firstFrameImageMediaId`, `lastFrameImageMediaId`, `referenceImageMediaIds[]`, `sourceVideoMediaId` + `sourceVideoMode:'edit'`, `audioReferenceMediaIds[]` | `{ base64, mimeType, mediaId }` |
| `Flow.generate.image(o)` | `prompt`, `modelDisplayName`, `aspectRatio` `1:1`/`16:9`/`9:16`/`4:3`/`3:4`, `referenceImageMediaIds[]` | `{ base64, mimeType, mediaId }` |
| `Flow.generate.text(prompt, o?)` | `systemInstruction`, `thinkingLevel`, `images[]` | `{ text }` — tốn credit, dùng Gemini |
| `Flow.upload(o)` | `{ base64, mimeType: png/jpeg/mp4, name? }` | `{ mediaId }` |
| `Flow.save(o)` | `{ base64, mimeType, name? }` | `{ mediaId }` — tự gọi sau generate |
| `Flow.download(o)` | `{ base64, mimeType?, filename? }` | `{ isSuccess }` — cách duy nhất để tool đưa file ra máy |
| `Flow.media.select(o?)` / `selectMultiple` | `{ id?, filter? }` | `MediaItem` — thường mở hộp chọn cho người dùng |

Camera/microphone có API riêng, ngoài phạm vi.

### Model và thông số video

Nguồn: hỏi AI trình tạo công cụ (2026-09-28, gói Pro) và kiểm chứng bằng test thật (cột "Đã test").

| Model (`modelDisplayName`) | `durationSeconds` | `resolution` | `aspectRatio` | Credit (theo AI Flow) | Đã test |
|---|---|---|---|---|---|
| `Omni 1.1 Flash` | 4, 6, 8, 10 | 360p, 720p | 16:9, 9:16 | 360p: 4/5/6/7 · 720p: 7/10/12/15 (4/6/8/10s) | 4s: 360p 16:9, 360p 9:16, 720p, mặc định |
| `Veo 3.1 - Lite` | 8 (4/6s chỉ gói Ultra) | 720p | 16:9, 9:16 | 10 | Chưa |
| `Veo 3.1 - Fast` | 8 | 720p | 16:9, 9:16 | 20 | Chưa |
| `Veo 3.1 - Quality` | 8 | 720p | 16:9, 9:16 | 100 | Chưa |

- Chỉ tạo đúng tên model như bảng (phân biệt hoa thường, có khoảng trắng quanh `-`).
- Mặc định (AI Flow): `resolution` = 720p (**đã kiểm chứng**: không truyền → file 1280×720), `aspectRatio` = 16:9, `durationSeconds` không có mặc định cố định → app luôn truyền.
- **Không có 1080p/4K qua SDK**: `resolution: '1080p'` bị SDK từ chối ngay phía client (34 ms, không tạo job), message nguyên văn `mk\`Flow.generate.video()\`1080p`. Không có API upscale (chỉ có trên giao diện Flow). `Flow.download` không có tham số chất lượng, chỉ tải lại đúng base64 đưa vào. Base64 nhận từ `generate.video` chính là file cuối cùng, không có bản chất lượng cao hơn để tải.
- Kích thước file thật: 360p 16:9 → 640×360; 360p 9:16 → 360×640; 720p → 1280×720. Tất cả 4.011s, có track audio, có logo ✦ Flow góc phải dưới.
- Kiểu `VideoGenerateOptions` (AI Flow): `prompt` (bắt buộc), `modelDisplayName` (bắt buộc), `durationSeconds?`, `resolution?: '360p'|'720p'`, `aspectRatio?: '16:9'|'9:16'`, `firstFrameImageMediaId?`, `lastFrameImageMediaId?`, `referenceImageMediaIds?` (Omni ≤7, Lite/Fast ≤3, Quality không), `sourceVideoMediaId?` + `sourceVideoMode?: 'edit'` (chỉ Omni), `audioReferenceMediaIds?` (Omni ≤5, Lite/Fast ≤1, Quality không).
- Thời gian: thường 1–3 phút/video. Không hủy được (không có AbortSignal).
- Song song: không có giới hạn cứng, Flow tự queue/rate-limit. Khuyến nghị 1–3 luồng.
- Lỗi: `Error` với message dạng text ("Insufficient credits", "Policy violation"…), không có mã lỗi. App phải phân loại theo message.
- Output tự lưu vào Gallery của project hiện tại với tên "Mini-App Output", không đặt tên được.

### Sandbox

- Tool chạy trong iframe `sandbox="allow-scripts"`, origin opaque.
- CSP chặn fetch/XHR/WS ngoài whitelist (esm.sh, unpkg, jsdelivr, huggingface.co, img.youtube.com), kể cả `127.0.0.1`. Tool **không** gọi được server local của app.
- `postMessage('*')` bị chặn; chỉ dùng được `MessageChannel`.
- Không đọc được query/hash hay tham số khởi tạo từ ngoài.
- localStorage/IndexedDB không được giữ sau reload.
- Không có API liệt kê media hoặc lấy base64 theo `mediaId` mà không cần người dùng chọn.
- Tool vẫn chạy khi tab ở nền (có thể bị throttle) và ở `mode=VIEW`. Đóng khung trình tạo công cụ thì iframe bị hủy.

## 5. Hướng đề xuất: YTS Bridge

Vì tool không liên lạc ra ngoài được, chiều duy nhất là **app chạy JavaScript vào iframe của tool**. `BrowserController` hiện chỉ gọi `page.runJavaScript` trên main frame; PySide6 ≥ 6.8 có `QWebEngineFrame.runJavaScript` cho frame con (máy dev đang dùng 6.11.1).

Phân vai:

- **Tool "YTS Bridge" trong Flow**: stateless, chỉ gọi SDK. Đặt `window.ytsBridge` với các hàm đồng bộ, không throw, luôn trả `{ ok, code, message, data }`:
  - `ping()`
  - `startVideo(jobId, options)`, `startImage(jobId, options)`, `startUpload(jobId, options)`: chạy nền, trả về ngay; `jobId` trùng thì không gọi lại (chống submit trùng).
  - `getStatus(jobId)`, `listJobs()`
  - `readChunk(jobId, offset, length)`: đọc base64 theo đoạn (khoảng 1MB) để không nghẽn kênh Qt.
  - `release(jobId)`: giải phóng bộ nhớ sau khi app đọc xong.
- **App (youtube-suite)**: mở URL tool ở `mode=VIEW` bằng browser Google Flow đã login, sở hữu queue/state machine/recovery/CSV/card. Poll `getStatus`, đọc chunk, ghi mp4, validate, ghi CSV atomic.

`runJavaScript` của Qt không chờ Promise, nên bridge dùng mô hình start → poll thay vì trả kết quả trực tiếp.

Prompt tạo tool bridge (dán vào trình tạo công cụ của Flow):

```text
Tạo một mini-app tên "YTS Bridge". Đây là cầu nối để một ứng dụng desktop điều khiển
Flow SDK bằng JavaScript. Không có CSV, không có nút chạy batch, không tự tạo video.

1. Khi load, gán lên window một object (không dùng React state để lưu job, dùng Map
   thường ở module scope):

window.ytsBridge = {
  version: "1",
  ping(): { ok: true, version: "1", jobs: number },

  // Trả về NGAY (không await). Chạy Flow.generate.video ở nền.
  // Nếu jobId đã tồn tại thì không gọi lại, trả về trạng thái hiện tại (chống tạo trùng).
  startVideo(jobId: string, options: VideoGenerateOptions):
      { ok: boolean, code: string, message: string, data?: JobStatus },

  // Tương tự cho ảnh, dùng Flow.generate.image.
  startImage(jobId: string, options: ImageGenerateOptions): cùng kiểu trả về,

  // Upload ảnh để lấy mediaId (dùng làm first/last frame hoặc reference).
  startUpload(jobId: string, options: { base64, mimeType, name }): cùng kiểu trả về,

  getStatus(jobId): { ok, code, message, data?: JobStatus },
  listJobs(): { ok, data: JobStatus[] },

  // Đọc base64 của kết quả theo đoạn. offset/length tính theo ký tự base64.
  readChunk(jobId, offset: number, length: number):
      { ok, code, message, data?: { chunk: string, offset, total } },

  // Xóa base64 khỏi bộ nhớ sau khi app đã đọc xong.
  release(jobId): { ok, code, message }
}

JobStatus = {
  jobId, kind: "video" | "image" | "upload",
  status: "running" | "done" | "error",
  startedAt: number, finishedAt?: number,
  mediaId?: string, mimeType?: string, base64Length?: number,
  error?: { name: string, message: string }
}

2. Mọi hàm phải đồng bộ, không throw, luôn trả object { ok, code, message, data }.
   code dùng: "OK", "NOT_FOUND", "ALREADY_EXISTS", "RUNNING", "FAILED", "BAD_ARGS".
   Lỗi từ SDK: giữ nguyên error.name và error.message, không tự dịch.

3. Truyền options thẳng vào Flow.generate.video / Flow.generate.image, không tự sửa
   hay thêm giá trị mặc định.

4. Giao diện chỉ để theo dõi: dòng trạng thái "Bridge ready v1", bảng job
   (jobId, kind, status, thời gian chạy, lỗi) và log 50 dòng gần nhất. Không có nút
   nào gọi generate.

5. Đặt document.title = "YTS Bridge" và thuộc tính data-yts-bridge="ready" trên
   <body> khi sẵn sàng.
```

Phương án dự phòng nếu app không chạy được JS trong frame: tool tự gọi `Flow.download` và app bắt download qua `QWebEngineProfile.downloadRequested`. Phương án này vẫn cần một cách đưa lệnh vào tool, nên chỉ xét khi spike S1 thất bại.

### Hệ quả cho recovery

- Tool không nhớ gì sau reload. Toàn bộ trạng thái thuộc app.
- Nếu app/tab chết khi job đang `running`, `mediaId` chưa có nên không lấy lại được video (dù Flow đã lưu vào Gallery). Row đó chuyển `needs_review`; **không tự submit lại** để tránh tốn credit hai lần, người dùng quyết định retry.
- Stop chỉ ngừng gửi job mới; job đang chạy vẫn tốn credit và được chờ tới khi xong.

## 6. Kế hoạch thử nghiệm (spike)

Chạy bằng một dev script trong `dev_scripts/`, dùng profile `google_flow_profile` đã login. Mọi kết quả ghi vào log chẩn đoán `DIAG` để người dùng chạy một lần là đủ.

| Bước | Nội dung | Tốn credit | Tiêu chí đạt |
|---|---|---|---|
| S0 | Người dùng tạo tool "YTS Bridge" bằng prompt ở mục 5, gửi URL tool ở `mode=VIEW` | Không | Tool hiện "Bridge ready v1" |
| S1 | Mở URL tool trong QWebEngine, liệt kê cây frame (URL/origin), tìm frame có `window.ytsBridge`, gọi `ping()` | Không | `ping()` trả `{ ok: true }` từ frame sandbox |
| S2 | Kiểm tra hành vi: gọi `getStatus` với jobId không tồn tại, `startVideo` với options thiếu `prompt` | Không | Trả `NOT_FOUND`/`BAD_ARGS`, không throw |
| S3 | Tạo 1 video rẻ nhất: `Omni 1.1 Flash`, `360p`, `4s`, `16:9`. Poll `getStatus` mỗi 5 giây, đọc `readChunk` 1MB/lần, ghi mp4, `release` | Có (1 video) | File mp4 mở được, size > 0; ghi lại thời gian tạo, thời gian đọc chunk, `mimeType`, `mediaId` |
| S4 | Thử lỗi: `durationSeconds` không hợp lệ cho model (ví dụ Veo 10s) | Có thể | Ghi lại nguyên văn `error.name`/`error.message` |
| S5 | Reload tab khi có job `running` rồi kiểm tra `listJobs()` | Có (1 video) | Xác nhận job mất sau reload và video vẫn xuất hiện trong Gallery |
| S6 | Chạy 2–3 job song song | Có (2–3 video) | Không bị rate-limit; ghi thời gian từng job |

Chỉ chạy S3 trở đi khi người dùng đồng ý tốn credit. Nếu S1 thất bại, dừng spike và đánh giá lại phương án dự phòng.

Sau spike: cập nhật tài liệu này thành thiết kế chính thức (CSV, state machine, UI, cấu trúc code), trình duyệt, rồi mới code trọn module.

### Kết quả S0 (2026-09-28)

- Tool "YTS Bridge" đã tạo và lưu (tạo tool không tốn credit):
  `https://flow.google.com/project/1b70a44b-663c-4907-b39e-041384f247b0/tool/4792e94d-7973-4550-a9ef-e70b2166f054?mode=VIEW`
- Mã gồm `types.ts`, `bridge.ts`, `App.tsx`. Đã yêu cầu sửa thêm: validate `jobId`/`prompt`/`modelDisplayName` (thiếu → `BAD_ARGS`, không gọi SDK), `startUpload` bắt buộc `base64`/`mimeType`, `readChunk` validate `offset`/`length` và trả `FAILED`/`RUNNING`/`NOT_FOUND "Data released"` theo trạng thái, mọi hàm bọc try/catch. `options` truyền nguyên vẹn vào SDK.
- Khác prompt gốc: `version` là `"1.1"`; `ping()` trả `{ ok, code:"OK", message:"pong", data:{ version, jobs } }`; UI hiện "YTS Bridge Console v1.1" thay cho "Bridge ready v1".
- `window.ytsBridge`, `data-yts-bridge="ready"`, `document.title` được gán ở module scope của `App.tsx`.
- Cây frame ở `mode=VIEW` (quan sát từ Chrome): iframe hiển thị tool có origin `*.scf.usercontent.goog` với `sandbox="allow-same-origin allow-scripts allow-forms allow-popups"`, khác mô tả "origin opaque, chỉ allow-scripts" ở mục 4. Code tool có thể nằm trong frame này hoặc frame lồng bên trong; S1 phải xác nhận.
- Không thử được `ping()` từ Chrome vì extension chỉ chạy JS ở main frame, frame tool là cross-origin. Bước thử nhanh trên Chrome bỏ qua; kiểm chứng ở S1 bằng QtWebEngine.

## 7. Việc cần làm tiếp

1. ~~Người dùng cài extension Claude in Chrome, đăng nhập Google Flow.~~ Xong. Lưu ý: máy có 2 Chrome kết nối extension, phải chọn đúng Chrome đang đăng nhập tài khoản Pro.
2. ~~Claude kiểm tra kết nối Chrome.~~ Xong, `flow.google.com` không bị chặn.
3. ~~S0 qua Chrome.~~ Xong, xem "Kết quả S0".
4. ~~Thử nhanh trên Chrome.~~ Bỏ qua: extension không chạy JS được trong frame cross-origin của tool.
5. **Dev script spike S1–S2**: `dev_scripts/spike_veo3_bridge.py`. Đóng app rồi chạy `python dev_scripts/spike_veo3_bridge.py`; script dùng profile `google_flow_profile` và proxy theo settings của app, tự chạy S1–S2 sau khi tool load, ghi `data/logs/spike/veo3_bridge_*.log` (DIAG) và `.json`.
   **Kết quả 2026-09-28 (`veo3_bridge_20260928_011339.log`): S1 PASS, S2 PASS 13/13.**
   - Bridge nằm ở frame con cấp 1 của trang tool (`main/4`), URL `blob:https://<hash>-h985969333.scf.usercontent.goog/...`, title "YTS Bridge", `data-yts-bridge="ready"`. Iframe có `sandbox="allow-same-origin allow-scripts allow-forms allow-popups"`. Hash subdomain đổi mỗi lần load → app phải dò frame theo `typeof window.ytsBridge`, không theo URL/origin.
   - Bridge xuất hiện khoảng 7 giây sau `loadFinished` (2 vòng dò đầu chưa thấy).
   - Các frame khác trên trang: `accounts.google.com/RotateCookiesPage`, "Compiler Frame" (blob cùng họ `scf.usercontent.goog`), reCAPTCHA, `about:blank`.
   - `QWebEngineFrame.runJavaScript(script, 0, callback)` gọi vào frame cross-origin bình thường; mỗi lời gọi < 1 ms, trả đồng bộ, không throw; `listJobs` sau test vẫn rỗng (không gọi SDK, không tốn credit).
6. **S3–S6** chỉ chạy khi người dùng đồng ý tốn credit.
   **S3 PASS 2026-09-28** (người dùng cho phép dùng credit; `python dev_scripts/spike_veo3_bridge.py --s3 --exit`, log `veo3_bridge_20260928_011759.log`):
   - Options: `Omni 1.1 Flash`, `360p`, `16:9`, `durationSeconds: 4`, prompt tiếng Anh ngắn. SDK chấp nhận tổ hợp này.
   - Tạo video mất ~37 giây (startedAt → finishedAt), app phát hiện `done` ở lần poll 40s (poll 5s).
   - `mimeType=video/mp4`, `base64Length=592080` → 1 chunk 1MB, đọc 0.01s. File 444 059 byte, box MP4 `ftyp(isom) uuid moov free mdat`, QtMultimedia đọc được: 4.01s, 640×360, có audio. Nội dung khớp prompt; góc phải dưới có logo ✦ của Flow (watermark hiển thị).
   - `release` OK, `readChunk` sau đó trả `NOT_FOUND "Data released"`.
   - File lưu ở `data/spike_output/spike_s3_20260928_011759.mp4`, ghi qua `.part` rồi rename.
   - Luồng hoàn chỉnh trong script: dò frame → `startVideo` → poll `getStatus` → `readChunk` → decode base64 → ghi atomic → kiểm tra MP4 → `release`.
   **Ma trận Omni 4s PASS 2026-09-28** (`--matrix --exit`, 3 job song song, log `veo3_bridge_20260928_012735.log`, video ở `data/spike_output/matrix_20260928_012735/`):

   | Case | Kết quả | Thời gian tạo | File |
   |---|---|---|---|
   | 360p 9:16 | OK | 31.2s | 360×640, 2.1 MB |
   | 720p 16:9 | OK | 46.9s | 1280×720, 7.0 MB |
   | không truyền resolution | OK | 51.0s | 1280×720, 5.5 MB |
   | 1080p (S4) | Lỗi ngay, không tạo job | 0.0s | `Error: mk\`Flow.generate.video()\`1080p` |

   - S6 (song song): 3 job chạy cùng lúc không bị rate-limit; cả matrix hết 55s. Chạy song song giúp tổng thời gian ≈ job chậm nhất.
   - Message lỗi SDK có dạng mã rút gọn, không phải câu tiếng Anh → app lưu nguyên văn và phân loại theo pattern, không dựa vào text dễ đọc.
   - Còn lại: S5 (reload khi đang chạy) và các model Veo chưa test (người dùng muốn tiết kiệm credit).
7. Cập nhật tài liệu thành thiết kế chính thức → người dùng duyệt → code trọn module.

## 8. Thiết kế chính thức (đã triển khai)

Người dùng duyệt giao diện tối giản 2 khối ngày 2026-09-28.

### Luồng

1. Chọn CSV → đọc các dòng `item_type=veo3` có `asset_id` và `visual_query` (prompt). Dòng có `path` tồn tại trên đĩa = đã xong.
2. Bấm "Bắt đầu tạo" → hỏi xác nhận kèm ước tính credit → chỉ gửi các dòng **Chờ** trong phạm vi Từ/Đến dòng (số thứ tự cột `#`, đánh trên các dòng veo3).
3. App mở tool YTS Bridge trên một `QWebEnginePage` ẩn (dùng chung profile Google Flow của app, `setVisible(True)` để không bị throttle), dò frame có `window.ytsBridge` tối đa 60s, kiểm tra version `1.x` và đủ hàm.
4. Gửi tối đa N job song song (`startVideo`), poll `listJobs` mỗi 5s. Job xong → `readChunk` 1MB/lần → decode → kiểm tra box MP4 → ghi `<thư mục CSV>/veo3/<asset_id>.mp4` qua file `.part` → ghi `provider=google_flow`, `path=<đường dẫn tuyệt đối>` vào CSV (atomic) → `release`.
5. Lỗi SDK → trạng thái Lỗi, lưu message gốc + lý do rút gọn; không tự thử lại. Nút ↻ (bảng/card) hoặc "Tạo lại N video" (card đã chọn) gửi lại, luôn hỏi xác nhận credit.
6. Dừng: ngừng gửi job mới, job đang tạo vẫn được chờ và tải về (credit đã trừ).

### Recovery

- Mỗi job gửi lên Flow được ghi vào `data/recovery/veo3_inflight_<hash CSV>.json` và chỉ xóa khi đã lưu video hoặc khi SDK báo lỗi (không tạo video).
- Trang tool bị tải lại/crash, app bị đóng khi đang tạo, hoặc job biến mất khỏi `listJobs` → job thành Lỗi "Mất kết nối khi đang tạo…". Lần mở CSV sau, các asset còn trong file inflight hiện Lỗi thay vì Chờ, để người dùng kiểm tra Gallery Flow trước khi tạo lại (tránh tốn credit 2 lần).
- Timeout một job: 12 phút.

### Cấu trúc code

| File | Vai trò |
|---|---|
| `features/generation/domain/models.py` | `VideoJob`, `VideoSettings`, `MODEL_SPECS` (thời lượng/độ phân giải/credit/thời gian ước tính theo model), `% ước tính`, phân loại lỗi |
| `features/generation/domain/mp4_probe.py` | Kiểm tra box MP4, đọc kích thước/thời lượng/audio |
| `features/generation/project/csv_loader.py` | Đọc dòng veo3 từ CSV |
| `features/generation/project/job_store.py` | Cấu hình trang (`data/generation_settings.json`, gồm URL tool) và file inflight |
| `features/generation/application/video_runner.py` | Hàng đợi, song song, poll, tải về, ghi file/CSV, recovery |
| `features/generation/ui/video_page.py`, `video_card.py` | Trang 2 khối, card + lấy thumbnail (cache `data/veo3_thumbs/`) |
| `providers/google_flow/bridge_client.py` | Trang ẩn chạy tool, dò frame, gọi bridge có timeout |
| `ui/main_window.py` | Chỉ nối: nút sidebar, page, bridge, runner, xác nhận khi đóng app lúc đang tạo |

### Cấu hình

- Model: Omni 1.1 Flash (4/6/8/10s, 360p/720p), Veo 3.1 Lite/Fast/Quality (8s, 720p). Ô thời lượng/độ phân giải chỉ liệt kê giá trị model hỗ trợ.
- Tỷ lệ 16:9/9:16, chạy song song 1–3.
- URL tool đổi qua link "Đổi URL tool" dưới khối cấu hình; mặc định là tool đã tạo ở S0.

### Kiểm chứng

- Unit test `tests/test_generation_video.py` (14 test): settings/credit, CSV, MP4 probe, runner với bridge giả (song song, lỗi SDK, bridge không sẵn sàng, dừng, mất kết nối + phát hiện lại khi mở CSV, tạo lại).
- E2E thật 2026-09-28 qua code module: 2 video Omni 360p 4s song song, bridge sẵn sàng sau 5.8s, tạo xong 29s/35s, file 640×360 4.01s, CSV ghi đúng, dòng footage không bị động tới.
