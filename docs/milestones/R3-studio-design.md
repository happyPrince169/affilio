# R3 — Studio: dựng video tự động, nhiều kênh

- **Trạng thái:** thiết kế, chờ duyệt (2026-11-29). Chưa có dòng code nào.
- **Yêu cầu của chủ dự án:** "Dựng video kiểu thêm chữ và nhạc, câu chuyện lấy từ Threads/Reddit.
  Sản xuất nhiều video cho nhiều kênh với workflow phần lớn tự động. Phải có plan và thiết kế
  chi tiết trước khi phát triển."
- **Lựa chọn đã chốt (2026-11-29):** video **chỉ chữ + nhạc** (không giọng đọc); nhạc từ **thư
  viện của chủ dự án**. Nguồn chuyện: **Serper (chủ đề và câu hỏi từ Google) → AI tự viết chuyện
  mới** là nguồn chính từ R3.3 ([ADR 0016](../decisions/0016-serper-topic-discovery.md)); Threads và
  Reddit qua API chính thức khi được duyệt.

---

## 1. Mục tiêu

| Chỉ tiêu | Mục tiêu giai đoạn đầu | Ghi chú |
| --- | --- | --- |
| Số video mới mỗi ngày | 20–40 (đo lại sau R3.1) | Giới hạn chính là CPU của NAS (mục 9) |
| Số kênh | 4 Page Facebook hiện có, mở rộng được | Mỗi kênh có phong cách riêng |
| Thời gian của người mỗi ngày | ≤ 15 phút | Duyệt hàng loạt trên điện thoại |
| Video trùng lặp giữa các kênh | 0 | Không kênh nào nhận cùng tổ hợp chuyện + cảnh + nhạc |
| Video lỗi kỹ thuật lọt tới bước đăng | 0 | Kiểm tra tự động trước khi tới tay người duyệt |

**Không làm trong R3:** giọng đọc AI, video do AI tạo hình (Sora/Veo…), đăng lên nền tảng ngoài
Facebook, tự động trả lời comment.

## 2. Nguyên tắc (không thay đổi khi mở rộng)

1. **Người duyệt trước khi đăng.** Studio chỉ tạo video ở trạng thái *chờ duyệt*. Tự duyệt chỉ có ở
   bước R3.8, bật riêng từng kênh, sau khi chất lượng đã được chứng minh.
2. **Chỉ API chính thức.** Không cào web, không điều khiển trình duyệt, không dùng cookie.
3. **Không chép nguyên văn.** Câu chuyện nguồn chỉ là ý tưởng; AI viết lại bằng tiếng Việt, không
   nêu tên/username người viết, có kiểm tra độ trùng chữ (mục 6.3).
4. **Nhạc có giấy phép.** Mỗi bài nhạc phải được khai báo nguồn và loại giấy phép trước khi dùng.
5. **NAS:** originals và proxies chỉ đọc. Studio chỉ ghi vào **một root mới `studio`**, qua
   `RootBinding.resolve()` và ghi file tạm rồi đổi tên. Không lưu đường dẫn tuyệt đối vào DB.
6. **Không thêm hạ tầng phân tán.** Hàng đợi trong PostgreSQL (lease + `SKIP LOCKED`) như worker,
   publisher, exporter hiện tại. Không Redis, không message broker.
7. **Chi phí AI có trần.** Ngân sách ngày; vượt trần thì dừng tạo mới và báo trên Today.

## 3. Quy trình tổng thể

```
 ┌─────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
 │ 1. Nguồn    │──▶│ 2. Kho chuyện│──▶│ 3. Kịch bản  │──▶│ 4. Chọn cảnh │
 │ Threads API │   │ lọc, chống   │   │ AI viết lại, │   │ footage của  │
 │ Reddit API* │   │ trùng, chấm  │   │ kiểm tra an  │   │ sản phẩm,    │
 │ dán tay     │   │ điểm         │   │ toàn         │   │ chọn nhạc    │
 └─────────────┘   └──────────────┘   └──────────────┘   └──────┬───────┘
                                                                │
 ┌─────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────▼───────┐
 │ 8. Đăng     │◀──│ 7. Duyệt     │◀──│ 6. Kiểm tra  │◀──│ 5. Dựng      │
 │ autopilot   │   │ hàng loạt    │   │ tự động (QA) │   │ FFmpeg trên  │
 │ (đã có)     │   │ trên Today   │   │              │   │ NAS, ban đêm │
 └─────────────┘   └──────────────┘   └──────────────┘   └──────────────┘
                                                        * khi Reddit duyệt
```

**Một ngày điển hình khi đã tự động hóa (R3.5):**

| Giờ (Asia/Ho_Chi_Minh) | Việc | Ai làm |
| --- | --- | --- |
| 01:00 | Tìm chuyện mới theo từ khóa của từng kênh | Studio (Threads API) |
| 01:30 | Lọc, chấm điểm, chọn chuyện cho ngày mai | Studio |
| 02:00 | AI viết kịch bản cho từng (chuyện, sản phẩm, kênh) | Studio (AI) |
| 02:30–06:30 | Dựng video, kiểm tra tự động | Studio renderer |
| 07:00 | Video chờ duyệt hiện trên **Today** | — |
| 07:00–08:00 | Duyệt hàng loạt: giữ / bỏ / sửa chữ | **Người** |
| sau đó | Autopilot lập lịch và đăng như hiện nay | AFFILIO (đã có) |

## 4. Thành phần và vị trí trong hệ thống

- **Module mới `studio`** trong `apps/api/src/affilio/modules/studio/`. Thứ tự trong
  `DOMAIN_MODULES`: sau `content`, trước `publishing` (studio dùng media, products, accounts; không
  phụ thuộc publishing). Autopilot vẫn là nơi lập lịch đăng.
- **Dịch vụ mới `studio-renderer`** (cùng image api, lệnh `docker-entrypoint.sh studio`), giống
  `exporter`: một tiến trình, một FFmpeg tại một thời điểm, chạy theo khung giờ cấu hình.
- **Root mới `studio`** (ghi được) cho video dựng ra và file tạm; **root `music`** (chỉ đọc) cho thư
  viện nhạc.
- **Mount cho renderer:** proxies (chỉ đọc), originals (chỉ đọc, dùng khi không có proxy), music
  (chỉ đọc), studio (ghi), thumbnails (ghi).
- **Kết quả dựng là một `MediaAsset` mới**: `asset_kind = final`, `ingest_source = studio`,
  `handoff_status = pending_review`, tự gắn sản phẩm (`ProductMediaLink`). Nhờ vậy duyệt, xuất,
  đăng, comment link dùng lại toàn bộ đường đi hiện có. Bản dựng đã đúng chuẩn Reels (H.264 8-bit,
  1080×1920) nên exporter sẽ báo `skipped`.
- **Web:** mục **Studio** nằm trong **Videos** (tab thứ ba), phần duyệt nằm trên **Today**.

## 5. Mô hình dữ liệu (dự kiến)

Mọi bảng có `organization_id`, khóa UUID, thời gian có múi giờ, trạng thái là VARCHAR + CHECK.

| Bảng | Vai trò | Trường chính |
| --- | --- | --- |
| `studio_channel_styles` | Phong cách của từng kênh (1–1 với `social_accounts`) | font, cỡ chữ, màu chữ/viền/nền, vị trí chữ, logo/watermark, độ dài mục tiêu, giọng văn (vui, chân thành, hài), chủ đề/từ khóa tìm chuyện, nhóm nhạc ưa dùng, số video/ngày |
| `studio_story_sources` | Cấu hình tìm chuyện | nền tảng (`threads`, `reddit`, `manual`), từ khóa, ngôn ngữ, kênh áp dụng, bật/tắt, lần chạy cuối |
| `studio_stories` | Kho chuyện | nền tảng, id bài gốc, link gốc (chỉ lưu nội bộ), nội dung gốc (lưu có thời hạn, mục 10), độ dài, tương tác (nếu API cho), điểm phù hợp, trạng thái `new/shortlisted/used/rejected/expired`, dấu vân tay chống trùng |
| `studio_scripts` | Kịch bản (có phiên bản) | chuyện, sản phẩm, kênh, câu hook, các dòng chữ (thứ tự, thời lượng), câu dẫn sản phẩm, tâm trạng nhạc, caption, điểm kiểm tra an toàn, độ trùng chữ với bản gốc, chi phí AI, trạng thái |
| `studio_footage_segments` | Các đoạn cắt được từ footage | asset footage, thời điểm bắt đầu/kết thúc, hướng (dọc/ngang), độ sáng, có chuyển động, ảnh đại diện, điểm AI (R3.6), sản phẩm |
| `studio_music_tracks` | Thư viện nhạc | file trong root `music`, tên, thời lượng, BPM, tâm trạng, **nguồn + loại giấy phép** (bắt buộc), kênh được dùng, số lần đã dùng |
| `studio_render_jobs` | Hàng đợi dựng | kịch bản, kênh, danh sách đoạn cảnh, bài nhạc, recipe, trạng thái `queued/running/ready/failed/cancelled`, lease, heartbeat, lần thử, lỗi, thống kê (thời gian dựng, kích thước), asset kết quả |
| `studio_daily_budget` | Trần chi phí và sản lượng | ngày, số kịch bản, số video, chi phí AI ước tính, trần |

**Chống trùng:** một ràng buộc duy nhất trên (chuyện, kênh) và kiểm tra bộ (chuyện, tập đoạn cảnh,
nhạc) không lặp giữa các kênh. Cùng một chuyện có thể dùng cho 2 kênh khác nhau nhưng phải khác
hook, khác cảnh, khác nhạc; mặc định tắt và bật được trong phong cách kênh.

## 6. Chi tiết từng bước

### 6.1 Nguồn chuyện

| Nguồn | Cách lấy | Điều kiện | Trạng thái |
| --- | --- | --- | --- |
| **Serper (nguồn chính)** | Theo từ khóa của từng kênh: tin tức, "Mọi người cũng hỏi", tìm kiếm liên quan, gợi ý tìm kiếm. Chỉ lưu **tiêu đề, đoạn trích, câu hỏi** làm *chủ đề*; AI tự viết chuyện mới | Khóa API Serper; ngoại lệ ghi trong ADR 0016 | R3.3 |
| Dán tay | Dán chữ hoặc link vào Studio | Không | Có từ R3.3 |
| Threads | `keyword_search` của Threads API, theo từ khóa của từng kênh | App có use case Threads và Meta duyệt quyền `threads_keyword_search`; chưa duyệt thì chỉ tìm được bài của chính tài khoản | R3.4 |
| Reddit | Reddit Data API (OAuth) | Reddit duyệt mục đích thương mại; điều khoản và chi phí chưa rõ | R3.7, chỉ khi được duyệt |

- **Serper chỉ là nguồn chủ đề:** không mở, không tải trang trong kết quả; không dùng ảnh từ kết quả
  tìm ảnh; không đưa link hay tên trang nguồn vào video. Chủ đề được lưu như một "chuyện" loại
  `topic`, và kịch bản viết từ chủ đề là **sáng tác mới** (kiểm tra độ trùng vẫn chạy với đoạn
  trích). Số truy vấn mỗi đêm có trần cấu hình.
- Gọi API theo giới hạn của nền tảng; lưu thời điểm gọi để không vượt trần.
- **Lọc trước khi tốn tiền AI:** độ dài 200–2.000 ký tự, ngôn ngữ, loại bỏ nội dung nhạy cảm
  (chính trị, y tế, tình dục, bạo lực, thông tin cá nhân), loại chuyện đã có trong kho (vân tay).
- **Điểm phù hợp:** tương tác (nếu API trả về), độ mới, mức khớp với chủ đề kênh.

### 6.2 Kịch bản (AI)

Đầu vào: chuyện nguồn, sản phẩm (tên, loại, giá, điểm nổi bật), phong cách kênh. Đầu ra là JSON có
cấu trúc, được kiểm tra bằng Pydantic:

```json
{
  "hook": "Đi phỏng vấn mà quên ủi áo, và cái kết…",
  "lines": [
    {"text": "Sáng đó mình dậy trễ 20 phút", "seconds": 3.0},
    {"text": "Áo sơ mi nhăn như giấy vo", "seconds": 3.0}
  ],
  "product_bridge": "Từ đó mình chỉ mặc polo không cần ủi",
  "music_mood": "funny",
  "caption": "…",
  "hashtags": ["congso", "polo"]
}
```

- 5–8 dòng, mỗi dòng ≤ 12 từ, tổng 15–40 giây; giọng văn theo kênh.
- **Không bịa công dụng sản phẩm.** Chỉ dùng thông tin có trong dữ liệu sản phẩm.
- Một lần gọi AI cho mỗi (chuyện, sản phẩm, kênh); sửa chữ trên Today không tốn thêm lần gọi.

### 6.3 Kiểm tra an toàn kịch bản (tự động, không dùng AI)

| Kiểm tra | Ngưỡng | Nếu trượt |
| --- | --- | --- |
| Trùng chữ với bản gốc (n-gram 5 từ) | ≤ 15% | Viết lại một lần, rồi bỏ |
| Tên người, username, số điện thoại, địa chỉ | 0 | Bỏ |
| Từ cấm (danh sách cấu hình) | 0 | Bỏ |
| Độ dài, số dòng, thời lượng | trong khoảng | Viết lại một lần |
| Giá/thông tin sản phẩm khớp dữ liệu | bắt buộc | Bỏ |

### 6.4 Chọn cảnh và nhạc

- **Footage của sản phẩm:** footage gắn với sản phẩm (dùng lại `ProductMediaLink`, nay áp dụng cả
  cho footage), cộng footage cùng danh mục sản phẩm làm cảnh phụ.
- **Cắt đoạn (R3.2):** phát hiện chuyển cảnh trên proxy bằng FFmpeg (`select='gt(scene,0.3)'`), bỏ
  đoạn tối, đoạn quá ngắn (< 1,5 giây), đoạn rung; lưu vào `studio_footage_segments`. Chạy một lần
  cho mỗi footage, không dựng lại.
- **Ghép:** mỗi dòng chữ đi với một đoạn cảnh; ưu tiên đoạn chưa dùng trên kênh đó, đoạn dọc, đoạn
  có sản phẩm rõ (R3.6: AI chấm điểm ảnh đại diện).
- **Nhạc:** chọn theo `music_mood`, nhóm nhạc của kênh, bài dùng ít nhất gần đây; cắt đúng độ dài,
  fade in/out.

### 6.5 Dựng (recipe `studio-reel-v1`)

- 1080×1920, H.264 High, 8-bit `yuv420p`, 30 fps, CRF 20, `+faststart`; AAC 48 kHz.
- Footage ngang được crop giữa thành 9:16 (R3.6 có thể chọn vùng crop thông minh).
- **Chữ tiếng Việt:** phụ đề ASS dựng từ kịch bản (font có dấu tiếng Việt, ví dụ Be Vietnam Pro
  hoặc Noto Sans, đóng gói trong image), vùng an toàn tránh giao diện Reels (trên 14%, dưới 20%),
  chữ có viền hoặc nền mờ để đọc được trên mọi cảnh.
- **Âm thanh:** chỉ nhạc; chuẩn hóa độ to `loudnorm` khoảng −14 LUFS; bỏ âm thanh gốc của footage
  (tùy chọn giữ nhỏ trong phong cách kênh).
- Logo/watermark của kênh (tùy chọn), góc trên.
- Ghi vào root `studio` theo đường dẫn `studio/<aa>/<asset hex>.mp4`, file tạm + `os.replace`,
  rồi tạo `MediaAsset` và variant `final` trong cùng một commit có fence (như exporter).

### 6.6 Kiểm tra tự động sau khi dựng (QA)

ffprobe khớp recipe; thời lượng 15–90 giây; có âm thanh; không có khung đen dài
(`blackdetect`); độ to trong khoảng; ảnh thumbnail tạo được. Trượt thì job `failed` và hiện trong
**Needs attention**; không bao giờ tới bước duyệt.

### 6.7 Duyệt

- Trên **Today** có mục **Studio videos to review**: xem video ngay trên điện thoại, đọc kịch bản,
  thấy chuyện nguồn (link nội bộ), sản phẩm, kênh, nhạc.
- Thao tác: **Duyệt tất cả**, bỏ từng video (chọn lý do), **sửa chữ** (dựng lại, không gọi AI).
- Lý do bỏ được lưu để chỉnh từ khóa, giọng văn và ngưỡng điểm sau này.
- Duyệt xong → `handoff_status = approved` → autopilot lập lịch như video thường, link affiliate
  theo sản phẩm (tùy chọn, R1.8/R1.9).

## 7. AI

- **Nhà cung cấp:** Claude (Anthropic API) cho viết kịch bản (R3.3) và chấm ảnh cảnh (R3.6). Chọn
  model cụ thể và giá ở bước R3.3, sau khi đo chất lượng tiếng Việt trên 20 chuyện mẫu.
- Khóa API trong `Settings` dạng `SecretStr`, chỉ nằm trên server; không bao giờ trả về qua API.
- Kết quả có cấu trúc (JSON), kiểm tra Pydantic; lỗi định dạng → thử lại một lần.
- **Test không gọi API thật**: dùng provider giả lập như MockMetaProvider.
- **Trần chi phí:** cấu hình theo ngày; ước tính chi phí từng lần gọi và cộng dồn vào
  `studio_daily_budget`; vượt trần thì dừng tạo kịch bản mới.

## 8. Nhiều kênh

- Mỗi kênh có **phong cách riêng** (mục 5) để video giữa các kênh không giống nhau.
- **Phân bổ:** mỗi ngày, Studio tạo cho mỗi kênh số video = `studio_daily_videos` của kênh (không
  vượt số bài/ngày của autopilot), trộn sản phẩm theo luật: ưu tiên sản phẩm có link, ít bài, mới
  về mẫu.
- **Không trùng:** một chuyện không dùng cho 2 kênh trong cùng 14 ngày (cấu hình); không dùng lại
  bộ (cảnh, nhạc) cho cùng kênh.
- Kênh mới chỉ cần: kết nối Page, bật autopilot, tạo phong cách. Không cần code.

## 9. Công suất NAS và tài nguyên

- Theo compose hiện tại: Synology **DS923+**, không có GPU, chỉ encode x264 bằng phần mềm. Exporter
  hiện đặt 2 luồng, `nice 10`, giới hạn RAM 1,5 GB.
- **Ước tính chưa đo:** một video 30 giây 1080×1920, x264 preset `veryfast`, 2 luồng: khoảng 1–3
  phút, nếu đọc proxy và chữ là phụ đề. Khung đêm 4 tiếng → khoảng 80–200 video. **R3.1 phải đo
  thật** và ghi vào tài liệu trước khi chốt sản lượng.
- Renderer chỉ chạy trong khung giờ cấu hình (mặc định 01:00–07:00) và nhường CPU cho publisher.
- Nếu NAS không đủ: renderer là một dịch vụ riêng, có thể chạy trên một máy tính khác trong mạng
  nội bộ (cùng DB, đọc proxy qua mount chỉ đọc). Đây là quyết định riêng, chưa làm.

## 10. Pháp lý và rủi ro

| Rủi ro | Biện pháp |
| --- | --- |
| Bản quyền câu chuyện | Viết lại, kiểm tra độ trùng, không nêu tác giả; người duyệt cuối cùng |
| Serper không phải API chính thức của Google | Chỉ dùng làm nguồn chủ đề, không đăng, không tải trang, không lấy ảnh; có thể thay bằng Google Custom Search JSON API mà không đổi phần còn lại (ADR 0016) |
| Điều khoản Threads/Reddit về dùng nội dung | **Phải đọc điều khoản nền tảng trước R3.4/R3.7**; chỉ lưu nội dung gốc trong thời hạn tối thiểu (mặc định 30 ngày) rồi xóa, giữ lại vân tay |
| Bản quyền nhạc | Chỉ bài có khai báo giấy phép; Facebook vẫn có thể tắt tiếng video → phát hiện qua trạng thái bài và đưa vào Needs attention |
| Facebook coi là nội dung trùng/spam | Phong cách riêng từng kênh, không trùng bộ chuyện/cảnh/nhạc, giới hạn số bài/ngày |
| Quảng cáo sai sự thật | AI chỉ dùng dữ liệu sản phẩm có thật; kiểm tra giá; người duyệt |
| Nhãn nội dung AI của Meta | Video là cảnh thật + chữ, không phải hình do AI tạo; tài liệu hóa để xem lại nếu Meta đổi quy định |
| NAS quá tải | Khung giờ đêm, 2 luồng, `nice`, một job một lúc, giới hạn RAM |
| Chi phí AI | Trần ngày, cảnh báo trên Today |

## 11. Lộ trình (mỗi bước: làm, kiểm thử, dừng, chờ duyệt)

| Bước | Nội dung | Tiêu chí hoàn thành | Phụ thuộc |
| --- | --- | --- | --- |
| **R3.1 Bộ dựng** | Module `studio`, root `studio` + `music`, thư viện nhạc (khai báo giấy phép), phong cách kênh, renderer `studio-reel-v1`, QA tự động; kịch bản gõ tay; video ra chờ duyệt trong Videos | Dựng được video có chữ tiếng Việt đúng dấu và nhạc từ footage của 1 sản phẩm; **đo thời gian dựng trên NAS**; video qua được exporter (`skipped`) và publisher | Không |
| **R3.2 Cắt cảnh** | Gắn footage với sản phẩm, phát hiện chuyển cảnh, bảng đoạn cảnh, chọn cảnh theo luật | Dựng tự động không cần chọn cảnh tay; không đoạn tối/rung | R3.1 |
| **R3.3 AI kịch bản + chủ đề Serper** | Serper tìm chủ đề và câu hỏi theo từ khóa từng kênh; Claude viết chuyện mới và kịch bản (từ chủ đề hoặc chuyện dán tay); kiểm tra an toàn; trần chi phí và trần truy vấn; duyệt hàng loạt trên Today, sửa chữ để dựng lại | 20 chủ đề mẫu → kịch bản đạt kiểm tra; chủ dự án chấm ≥ 70% dùng được | R3.1, khóa Claude + Serper |
| R3.4 Threads | Thêm Threads làm nguồn chuyện bên cạnh Serper | Có thêm chuyện từ Threads mỗi đêm | Meta duyệt `threads_keyword_search`; đọc điều khoản Threads |
| **R3.5 Tự động hằng đêm** | Lịch đêm: tìm chủ đề → kịch bản → dựng → QA → chờ duyệt lúc 07:00; phân bổ theo kênh; báo cáo sản lượng | 7 đêm liên tiếp đủ sản lượng, không lỗi lọt tới duyệt | R3.2, R3.3 (Threads không bắt buộc) |
| **R3.6 AI chọn cảnh** | AI chấm ảnh đại diện từng đoạn (rõ sản phẩm, đẹp), crop thông minh | Tỉ lệ bị bỏ vì "cảnh xấu" giảm | R3.2, R3.3 |
| R3.7 Reddit | Như R3.4 với Reddit | — | Reddit duyệt thương mại |
| R3.8 Tự duyệt theo kênh | Kênh đạt tỉ lệ duyệt ≥ 90% trong 2 tuần có thể bật tự duyệt | Bật/tắt từng kênh, có nhật ký | R3.5 |

Đề xuất thêm, **chưa chốt**: R3.9 cảnh mở đầu không có sản phẩm bằng Veo API (tùy chọn theo kênh,
có trần chi phí, gắn nhãn AI); duyệt video qua Telegram đưa vào R2 (thông báo).

R3.1 và R3.2 không cần ai cấp quyền nên làm được ngay. Trong lúc đó chủ dự án xin quyền Threads và
chuẩn bị nhạc.

## 12. Cần chủ dự án quyết định hoặc cung cấp

1. **Sản lượng mong muốn:** bao nhiêu video/ngày cho mỗi kênh?
2. **Kênh:** chỉ 4 Page Facebook, hay sắp có thêm (TikTok, YouTube Shorts)? (Ảnh hưởng recipe
   và phong cách, không ảnh hưởng R3.1.)
3. **Footage:** footage thô đã được sắp theo sản phẩm chưa (thư mục, tên file)? Mỗi sản phẩm có
   khoảng bao nhiêu phút footage?
4. **Phong cách mẫu:** 1–2 video mẫu cho mỗi kênh (font, vị trí chữ, nhịp).
5. **Nhạc:** thư mục nhạc trên NAS và nguồn giấy phép của từng bộ nhạc.
6. **Ngân sách AI:** trần mỗi tháng.
7. **Threads:** dùng tài khoản Threads nào để gắn với app Meta (cần cho quyền tìm kiếm).
8. **Serper:** gói đang dùng (số truy vấn/tháng) để đặt trần truy vấn mỗi đêm.

## 13. Nguồn đã tham khảo

- Threads API, keyword search và quyền `threads_keyword_search`:
  https://developers.facebook.com/docs/threads/keyword-search
- Threads API, get started (App Review, app phải được publish):
  https://developers.facebook.com/docs/threads/get-started
- Reddit Data API dùng thương mại (nguồn thứ ba, cần đối chiếu điều khoản chính thức của Reddit):
  https://www.redditapis.com/blogs/reddit-api-commercial-use-licensing-explained-2026
- Hệ thống hiện tại: `docs/architecture/media-exports.md`, ADR 0004 (worker dùng DB), ADR 0005
  (proxy), ADR 0010 (exports), `docs/milestones/M5-claude-agent.md`.
