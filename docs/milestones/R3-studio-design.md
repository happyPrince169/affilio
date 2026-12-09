# R3/R4 — Studio: dựng video tự động, nhiều kênh, nhiều model

- **Trạng thái:** thiết kế, chờ duyệt (cập nhật 2026-11-30). Chưa có dòng code nào.
- **Hai nhánh dùng chung một nền:**
  - **R3 — Video sản phẩm:** footage thật + chữ + nhạc. Rẻ, đúng sản phẩm, dùng cho kênh bán hàng.
  - **R4 — Phim truyện AI** (mục 15): nhân vật cố định, nhiều cảnh do AI tạo ảnh và video, ghép
    thành tập. Đắt hơn, dùng để nuôi kênh; link affiliate tùy chọn.
  - Nền chung: nguồn chuyện (Serper), AI viết kịch bản, **lớp nhiều model** (mục 7), ghép FFmpeg,
    kiểm tra tự động, duyệt trên Today, autopilot đăng.
- **Yêu cầu của chủ dự án:** "Dựng video kiểu thêm chữ và nhạc, câu chuyện lấy từ Threads/Reddit.
  Sản xuất nhiều video cho nhiều kênh với workflow phần lớn tự động. Phải có plan và thiết kế
  chi tiết trước khi phát triển."
- **Lựa chọn đã chốt (2026-11-29):** video **chỉ chữ + nhạc** (không giọng đọc); nhạc từ **thư
  viện của chủ dự án**. Nguồn chuyện: **Serper (chủ đề và câu hỏi từ Google) → AI tự viết chuyện
  mới** là nguồn chính từ R3.3 ([ADR 0016](../decisions/0016-serper-topic-discovery.md)); Threads và
  Reddit qua API chính thức khi được duyệt.
- **Ghi chú 2026-12-07:** lựa chọn "không giọng đọc" ở trên được giữ nguyên như đã viết cho video
  chuyện R3. Với Studio V1 (dựng lại từ nguồn Reup bằng recipe), chủ dự án đã cho phép giọng đọc AI
  tiếng Việt: xem [ADR 0020](../decisions/0020-studio-edit-recipes.md).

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

## 7. AI và lớp nhiều model

Studio không gắn chặt với một hãng AI. Mỗi **việc** có một giao diện provider, phía sau là nhiều
adapter (giống `MetaProvider` có bản mock và bản live).

| Việc | Giao diện | Model ví dụ (API chính thức) | Mặc định |
| --- | --- | --- | --- |
| Viết chuyện, kịch bản, chia cảnh | `ScriptModel` | Claude; có thể thêm model khác | Claude, gọi thẳng Anthropic API |
| Tạo ảnh khung, ảnh nhân vật (R4) | `ImageModel` | Google (Gemini image/Imagen), Flux, OpenAI image… | Chọn sau khi so sánh |
| Tạo video từ ảnh (R4, R3.9) | `VideoModel` | Google Veo, Kling, Runway, Luma… | Chọn sau khi so sánh |
| Chấm ảnh, chọn cảnh (R3.6) | `VisionModel` | Claude (vision) | Claude |
| Tìm chủ đề | `TopicSource` | Serper; sau này Threads, Reddit, Google Custom Search | Serper |

- **Bảng model** (`studio_models`): việc, nhà cung cấp, tên model, giá ước tính (theo token, ảnh
  hoặc giây video), giới hạn tốc độ, độ dài tối đa, bật/tắt. Thêm model = thêm adapter + một dòng
  cấu hình, không sửa quy trình.
- **Chọn model:** mặc định theo việc → ghi đè theo bộ truyện → ghi đè theo kênh.
- **Dự phòng:** lỗi, quá tải hoặc từ chối nội dung → model dự phòng đã cấu hình, có nhật ký.
- **Một tập dùng một model video** để nhân vật và phong cách không lệch giữa các cảnh.
- **So sánh:** tạo cùng một cảnh bằng 2–3 model, đặt cạnh nhau kèm giá; chủ dự án chọn mặc định.
- **Cổng gom (fal.ai, Replicate…):** một khóa cho nhiều model ảnh/video, thanh toán một chỗ. Đề
  xuất: Claude gọi thẳng; ảnh/video qua một cổng gom để thử nhanh, model dùng nhiều thì chuyển gọi
  thẳng nếu rẻ hơn. Mỗi model đưa vào đều kiểm tra API, giá và điều khoản tại thời điểm làm.
- Khóa API: `SecretStr` trong `Settings`, chỉ trên server, không bao giờ trả về qua API.
- Kết quả có cấu trúc (JSON), kiểm tra Pydantic; lỗi định dạng → thử lại một lần.
- **Test không gọi API thật:** mỗi giao diện có adapter giả lập.
- **Chi phí:** trần theo ngày, theo nhà cung cấp, theo tập; **chi phí ước tính hiện trước khi
  chạy**; nút **dừng khẩn cấp** hủy mọi job đang chờ. Ghi chi phí thật của từng lần gọi.
- Giá tham khảo (ước tính 2026-11, cần đo lại): kịch bản Claude khoảng $0,02–0,05; Veo 3.1 khoảng
  $0,10–0,40 mỗi giây video (nguồn thứ ba, chưa xác minh với Google).

## 8. Nhiều kênh

- Mỗi kênh có **phong cách riêng** (mục 5) để video giữa các kênh không giống nhau.
- **Phân bổ:** mỗi ngày, Studio tạo cho mỗi kênh số video = `studio_daily_videos` của kênh (không
  vượt số bài/ngày của autopilot), trộn sản phẩm theo luật: ưu tiên sản phẩm có link, ít bài, mới
  về mẫu.
- **Không trùng:** một chuyện không dùng cho 2 kênh trong cùng 14 ngày (cấu hình); không dùng lại
  bộ (cảnh, nhạc) cho cùng kênh.
- Kênh mới chỉ cần: kết nối Page, bật autopilot, tạo phong cách. Không cần code.

## 9. Công suất NAS và tài nguyên

(R4 tạo ảnh/video trên máy chủ của nhà cung cấp; NAS chỉ ghép và mã hóa, nhẹ hơn R3 trên mỗi giây
video.)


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
| Chi phí AI | Trần ngày, theo nhà cung cấp, theo tập; ước tính trước khi chạy; dừng khẩn cấp |
| Video AI vẽ sai sản phẩm (R4) | Không để nhân vật AI "dùng" sản phẩm thật; kênh sản phẩm dùng R3 |
| Nhãn AI của Meta (R4, R3.9) | Video có cảnh AI trông như thật được gắn nhãn AI khi đăng |
| Nhân vật giống người thật/nhân vật có bản quyền (R4) | Chỉ nhân vật tự tạo; danh sách cấm tên người nổi tiếng/thương hiệu trong mô tả |
| Điều khoản từng nhà cung cấp model | Kiểm tra quyền dùng thương mại của ảnh/video tạo ra trước khi bật model |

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

Đề xuất thêm, **chưa chốt**: R3.9 cảnh mở đầu không có sản phẩm bằng model video (tùy chọn theo
kênh, có trần chi phí, gắn nhãn AI); duyệt video qua Telegram đưa vào R2 (thông báo).

Lộ trình R4 ở mục 15.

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
9. **R4:** mục đích chính (nuôi kênh hay bán hàng), ngân sách mỗi tập, kết quả thử 2–3 tập trên
   Google Flow.
10. **Tài khoản AI** đang có: Google AI Studio/Vertex, fal.ai, Replicate, Kling, Runway, OpenAI…;
    model video đã thấy ưng.

## 13. Nguồn đã tham khảo

- Threads API, keyword search và quyền `threads_keyword_search`:
  https://developers.facebook.com/docs/threads/keyword-search
- Threads API, get started (App Review, app phải được publish):
  https://developers.facebook.com/docs/threads/get-started
- Reddit Data API dùng thương mại (nguồn thứ ba, cần đối chiếu điều khoản chính thức của Reddit):
  https://www.redditapis.com/blogs/reddit-api-commercial-use-licensing-explained-2026
- Hệ thống hiện tại: `docs/architecture/media-exports.md`, ADR 0004 (worker dùng DB), ADR 0005
  (proxy), ADR 0010 (exports), `docs/milestones/M5-claude-agent.md`.
- Google Flow và giá Veo (nguồn thứ ba): https://labs.google/flow,
  https://wavespeed.ai/blog/cost-and-billing/google-flow-pricing-2026/
- Hermes Agent (Nous Research): https://hermes-agent.nousresearch.com/docs

## 14. Đã cân nhắc và không dùng

| Lựa chọn | Kết luận | Lý do |
| --- | --- | --- |
| AI điều khiển trình duyệt lấy link Shopee | Không | Shopee cấm bot; dễ khóa tài khoản affiliate; trái quy tắc dự án. Giữ AffiScout/MeoScout |
| Tự động hóa giao diện Google Flow | Không | Điều khiển trình duyệt; credit Flow không dùng cho API. AFFILIO gọi API model chính thức |
| Google Flow làm video sản phẩm | Không | AI vẽ sai sản phẩm thật → quảng cáo sai; đắt hơn nhiều so với footage thật |
| Hermes Agent làm "bộ não" | Không | Trùng vai với quy trình cố định của AFFILIO; agent tự hành động trên NAS là rủi ro; không giải phần khó (dựng đúng, không trùng, bản quyền). Học ý tưởng: điều khiển qua Telegram, học từ phản hồi |
| Giọng đọc AI | Chưa | Chủ dự án chọn chỉ chữ + nhạc |

## 15. R4 — Phim truyện AI

Kiểu nội dung như công cụ "MLT Ultra Elite" chạy trên Google Flow: một **bộ truyện** có nhân vật
cố định, mỗi tập nhiều cảnh 8–10 giây, AI tạo ảnh khung rồi tạo video, ghép thành tập.

**Điều kiện bắt đầu:** chủ dự án làm thử thủ công 2–3 tập trên Google Flow, đăng lên 1 Page, đo
lượt xem, người theo dõi mới, lượt bấm link. Chỉ thiết kế chi tiết và làm R4 khi kết quả tốt.

### 15.1 Quy trình một tập

```
Chủ đề (Serper/dán tay) → AI viết tập: cảnh, shot, lời thoại, tag nhân vật/bối cảnh
  → Tạo ẢNH KHUNG cho từng shot (rẻ) với ảnh tham chiếu nhân vật
  → NGƯỜI DUYỆT ảnh khung (đổi, tạo lại từng shot)
  → Hiện CHI PHÍ ƯỚC TÍNH → "Chạy tất cả"
  → Tạo VIDEO từ ảnh khung cho từng shot (song song có giới hạn, nghỉ giữa lượt)
  → Tạo lại shot lỗi riêng lẻ
  → Ghép tập (FFmpeg): phụ đề tiếng Việt, nhạc, chuyển cảnh, mở/kết
  → Kiểm tra tự động → duyệt trên Today (gắn nhãn AI) → autopilot đăng
```

### 15.2 Dữ liệu thêm (dự kiến)

| Bảng | Vai trò |
| --- | --- |
| `studio_series` | Bộ truyện: tên, thể loại, kênh, phong cách chung (master rule), ngôn ngữ, model mặc định |
| `studio_characters` / `studio_locations` | "DNA": mô tả chi tiết + 1–3 ảnh tham chiếu (root `studio`), tag |
| `studio_episodes` | Tập: chủ đề nguồn, kịch bản, trạng thái, chi phí ước tính/thật |
| `studio_shots` | Shot: thứ tự, mô tả, lời thoại, tag nhân vật/bối cảnh, thời lượng, ảnh khung, video, model, số lần tạo lại |
| `studio_generation_jobs` | Hàng đợi gọi model ảnh/video: lease, song song, nghỉ, thử lại, chi phí |

### 15.3 Lộ trình R4 (sau R3.1–R3.3)

| Bước | Nội dung | Phụ thuộc |
| --- | --- | --- |
| R4.0 Thử nghiệm | Chủ dự án làm thử trên Flow, đo kết quả | Không |
| R4.1 Bộ truyện + kịch bản | Series, DNA nhân vật/bối cảnh, AI viết tập chia shot | R3.3 |
| R4.2 Ảnh khung | `ImageModel`, ảnh tham chiếu, duyệt ảnh khung, tạo lại | Khóa model ảnh |
| R4.3 Video từ ảnh | `VideoModel`, hàng đợi song song, chi phí trước khi chạy, dừng khẩn cấp | Khóa model video |
| R4.4 Ghép tập + đăng | Ghép, phụ đề, nhạc, nhãn AI, duyệt, autopilot | R3.1 |
| R4.5 So sánh model | Một shot trên nhiều model, chọn mặc định theo bộ truyện | R4.3 |

