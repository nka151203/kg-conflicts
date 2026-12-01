Nếu phải chắt lọc lại đúng **2 benchmark tiêu biểu nhất** để đánh giá mô hình **Doc-TKG** trước khi tạo benchmark mở rộng, bạn nên chọn cặp đôi bổ trợ hoàn hảo sau: **WikiSTAR-Bench (2026)** và **WIKICOLLIDE (2025/2026)**.

Sự kết hợp này tạo nên thế **"kiềng hai chân"** vững chắc: một bên đại diện trọn vẹn cho bài toán **Phân tích Cấu trúc & Tiến hóa Tài liệu (đúng gu ICDAR)**, một bên là thước đo chuẩn xác cho **Phát hiện Mâu thuẫn Tri thức & Khử nhập nhằng (sức mạnh cốt lõi của Knowledge Graph)**.

---

### 1. Benchmark 1: WikiSTAR-Bench (2026) — Đại diện cho "Document Analysis & Evolution"
* **Nguồn gốc & Quy mô**: Được công bố bởi nhóm nghiên cứu WIKISTAR, gồm **1.387 cặp section revision** từ 29 bài viết Wikipedia chuyên sâu (thuộc Biology, Computer Science, Neuroscience). Toàn bộ dữ liệu đều có nhãn vàng do 4 chuyên gia/nghiên cứu sinh STEM gán nhãn thủ công với độ đồng thuận cao (Cohen’s \\(\kappa = 0.89\\)).
* **Vì sao bắt buộc phải có cho ICDAR 2027?**
  * **Đúng tôn chỉ Document Analysis**: ICDAR tập trung vào *document semantics*, cấu trúc phân cấp và mối liên hệ nội tại của tài liệu. WikiSTAR-Bench đánh giá chính xác ở cấp độ **Section** — đơn vị cấu trúc tự nhiên nhất chứa đủ ngữ cảnh để định vị thay đổi.
  * **Taxonomy chuyên gia đa chiều**: Cung cấp 10 nhãn thay đổi ngữ nghĩa chi tiết (thêm/xóa thông tin khoa học, thêm/xóa tài liệu tham chiếu academic references, thay đổi diễn giải, thêm số liệu định lượng...).
* **Đồ thị (KG) chứng minh điều gì ở đây?**
  * Đồ thị cấu trúc (*Section Node \\(\to\\) Claim Node \\(\to\\) Reference Node*) sẽ chứng minh khả năng phân loại chính xác các thao tác nội dung và phát hiện các thay đổi dẫn chứng vượt trội hơn hẳn so với việc các mô hình ngôn ngữ lớn (như GPT-4o, GPT-5) chỉ đọc text diff phẳng.
* **Metrics đánh giá**: Macro-F1, Micro-F1, Per-label F1.

---

### 2. Benchmark 2: WIKICOLLIDE (2025/2026) — Đại diện cho "Knowledge Conflict & Graph Reasoning"
* **Nguồn gốc & Quy mô**: Bộ benchmark chuẩn mực từ nghiên cứu của Stanford (hệ thống CLAIRE), gồm **955 claim nguyên tử thực tế từ Wikipedia** được kiểm chứng bởi con người (331 claim mâu thuẫn - *Inconsistent*, 624 claim nhất quán - *Consistent*).
* **Vì sao đây là "sân khấu" lý tưởng nhất để khẳng định giá trị của KG?**
  * **Đo lường trực diện năng lực Conflict Detection**: Mentor đã chỉ rõ rằng các benchmark revision thông thường không đo được mâu thuẫn giữa các claim. WIKICOLLIDE chính là bộ dữ liệu thực tế duy nhất chuyên sâu về mâu thuẫn tri thức.
  * **Khắc phục điểm yếu chí mạng của LLM Agent (Entity Disambiguation)**: Nghiên cứu của CLAIRE chỉ ra nguyên nhân lớn nhất khiến các hệ thống LLM/Agent phẳng bị báo mâu thuẫn sai (*false positives*) là do **nhầm lẫn giữa các thực thể trùng tên** hoặc thiếu ngữ cảnh thời gian/số học. 
  * Khi đưa vào Knowledge Graph, các thực thể được liên kết và chuẩn hóa tường minh (Entity Linking/Wikidata QID), giúp loại bỏ triệt để lỗi này và giải quyết các mâu thuẫn cần suy luận đa chặng (*multi-hop reasoning*).
* **Metrics đánh giá**: **AUROC** (thước đo chính của bài toán phát hiện mâu thuẫn để đo độ tin cậy của hệ thống khi lọc cho con người kiểm tra), Accuracy và F1.

---

### 3. Đối chiếu với gợi ý của Mentor trong `idea_icard.md`: Tại sao không chọn TACTICAL làm Top 2?

Trong `idea_icard.md`, mentor gợi ý hai benchmark là **WikiSTAR-Bench** và **TACTICAL**:
* **Điểm mạnh của TACTICAL (2026)**: Rất lớn (10.605 cặp revision) và có thiết kế các tập chia theo thời gian rất chặt chẽ (*Time-based splits: TFwd, TRvsd*).
* **Tuy nhiên, hạn chế lớn của TACTICAL mà mentor đã thẳng thắn chỉ ra**:
  1. Nhãn của TACTICAL (*Change/No-change*, *Atomic/Multiple*) được trích xuất bằng **heuristic xếp tầng kết hợp kiểm tra mẫu ngẫu nhiên**, không phải 100% nhãn vàng do con người gán (*gold labels*).
  2. TACTICAL **không có nhãn mâu thuẫn (conflict)**. Bạn không thể lấy nhãn "thay đổi nguyên tử" (*atomic change*) của TACTICAL để tuyên bố mô hình phát hiện được mâu thuẫn.

Do đó:
* Nếu bài báo của bạn muốn **nhấn mạnh năng lực giải quyết Mâu thuẫn Tri thức bằng Knowledge Graph**, **WIKICOLLIDE** là lựa chọn vượt trội hơn TACTICAL để làm đối trọng với WikiSTAR-Bench.
* Bạn vẫn có thể giữ **TACTICAL** ở vai trò **dữ liệu huấn luyện bổ trợ / weak supervision** cho bước phân loại thay đổi thô ban đầu như mentor gợi ý.

---

### Tóm tắt chiến lược thực nghiệm trên 2 Benchmark

| Benchmark | Nhiệm vụ đánh giá | Câu hỏi nghiên cứu được trả lời | Baseline so sánh trực tiếp |
| :--- | :--- | :--- | :--- |
| **WikiSTAR-Bench** (1.387 pairs) | Phân loại thay đổi ngữ nghĩa cấp Section (*10 nhãn*). | *Biểu diễn đồ thị cấu trúc tài liệu có hiểu sâu sự dịch chuyển nội dung và nguồn dẫn hơn text diff không?* | GPT-4o, GPT-5-mini, LLaMA-3.3-70B |
| **WIKICOLLIDE** (955 claims) | Phát hiện mâu thuẫn tri thức (*Corpus-level Inconsistency*). | *Cơ chế KG khử nhập nhằng thực thể và suy luận quan hệ có đẩy AUROC vượt qua giới hạn của LLM Agent không?* | CLAIRE (ReAct Agent), Retrieve-and-Verify, NLI Pipeline |

Cặp đôi này giúp bài báo của bạn vừa thuyết phục tuyệt đối các reviewer mảng **Document Analysis (ICDAR)** nhờ WikiSTAR-Bench, vừa chứng minh giá trị đột phá của **Knowledge Graph** trên bài toán mâu thuẫn tri thức nhờ WIKICOLLIDE.

---

💡 *Bạn có muốn xem thiết kế chi tiết về cách chuyển đổi dữ liệu từ WIKICOLLIDE và WikiSTAR-Bench sang cấu trúc Graph (nodes & edges) để chạy thử nghiệm không?*