 Dựa trên toàn bộ các tài liệu nghiên cứu đã chắt lọc cùng định hướng cốt lõi của mentor trong `idea_icard.md`, đây là bản đề xuất chi tiết về hướng bài toán kết hợp **Knowledge Graph (KG)**, vừa giữ trọn tinh thần của mentor, vừa tối ưu hóa để phù hợp với tiêu chí của hội nghị **ICDAR 2027**.

---

### 1. Phân tích nhận định: Vì sao KG là một "mảnh ghép vàng", nhưng cần cẩn trọng?

Nhận định của bạn là **rất chính xác và nhạy bén**:
* Nhìn lại các công trình gần nhất trong tập ngữ liệu:
  * **TACTICAL (2026)** chỉ trích xuất cặp văn bản thô theo năm dựa trên heuristic xếp tầng (cascaded heuristics) và bảng biểu, phân loại thay đổi thành *atomic* hay *multiple changes*.
  * **WikiSTAR (2026)** phân loại thay đổi ngữ nghĩa cấp section bằng LLM nhưng xử lý từng cặp section độc lập dưới dạng chuỗi văn bản.
  * **Knowledge Pull Requests - KPRs (2026)** phân rã tài liệu thành danh sách claim nguyên tử phẳng (flat claims) rồi dùng LLM prompt để lọc mâu thuẫn (*Claim Proposal*) và sinh diff văn bản.
  * **CLAIRE (2025/2026)** sử dụng kiến trúc agent ReAct duyệt văn bản phẳng và sinh câu hỏi làm rõ thực thể (*clarify_entity*).
  * **When Facts Change (2026)** và **FRESCO (2026)** chỉ ra rằng LLM rất dễ nhầm lẫn mâu thuẫn thời gian do thiếu cơ chế phân định tính biến đổi của sự thật (*fact mutability*) và phụ thuộc vào văn bản semantically rich nhưng lỗi thời.

* **Tuy nhiên, cần nhớ lời cảnh báo then chốt của mentor trong `idea_icard.md`**:
  > Mentor khuyên: *“Không đặt bài toán chính là tự động vẽ event timeline”*, và *“Đóng góp của bạn sẽ là phân tích ý nghĩa của thay đổi trong tài liệu và truy nguyên nó về bằng chứng, thay vì chỉ dựng temporal KG... Wikipedia là văn bản số, nên bài vẫn cần nhấn mạnh góc nhìn document analysis rõ ràng”*.

**Chiến lược kết hợp hoàn hảo:**
Nếu bạn chỉ trích xuất bộ ba `<Subject, Predicate, Object>` rồi đưa vào một Knowledge Graph trừu tượng ngoài đời (External World KG), bài báo sẽ bị coi là thuần NLP/Semantic Web (hợp với ACL/EMNLP/ISWC hơn). 
Thay vào đó, để **trúng gu ICDAR 2027** (*Document Representation Modeling*, *Document Structure Analysis*, *Document Forensics & Provenance*), bạn hãy mô hình hóa **chính tài liệu tiến hóa thành một Đồ thị Tri thức Cấu trúc Tài liệu Đa phiên bản (Document-Grounded Temporal Knowledge Graph - Doc-TKG)**. KG ở đây không chỉ chứa thực thể thế giới, mà còn liên kết chặt chẽ cấu trúc văn bản: *Section \\(\to\\) Claim \\(\to\\) Evidence Span \\(\to\\) Citation \\(\to\\) Timestamp*.

---

### 2. Đề xuất Hướng bài toán cho ICDAR 2027

#### Tên đề tài đề xuất (Tiếng Anh)
> **Doc-TKG: Revision-Aware Document Knowledge Graphs for Temporal Claim Evolution and Evidence-Based Conflict Resolution**  
> *(Hoặc: Structural Document Graphs for Disentangling Temporal Updates, Errors, and Knowledge Conflicts in Evolving Text)*

#### Định nghĩa bài toán (Task Formulation)
* **Đầu vào (Input)**:
  * Một chuỗi các phiên bản của tài liệu \\(D = \{D_{t_1}, D_{t_2}, \dots, D_{t_n}\}\\).
  * Cấu trúc nội tại của tài liệu ở mỗi phiên bản: Tiêu đề section, phân đoạn đoạn văn, bảng dữ liệu (infobox/tables), hệ thống trích dẫn tham chiếu (citation/references) và metadata phiên bản (*revision_time*, *author_id*).
* **Mô hình hóa trung gian (Core Mechanism - Điểm mới về KG)**:
  * Xây dựng **Đồ thị Tri thức Cấu trúc Tài liệu Động (Dynamic Heterogeneous Document Graph)** biểu diễn đồng thời:
    1. Cấu trúc văn bản và nguồn dẫn (*Document Structure & Provenance*).
    2. Các claim nguyên tử và thực thể được khử nhập nhằng (*Atomic Claims & Disambiguated Entities*).
    3. Trục thời gian kép: Thời điểm chỉnh sửa tài liệu (*revision_time*) và Thời điểm sự kiện thực tế diễn ra (*event_time*).
* **Đầu ra (Output)**:
  1. **Căn chỉnh Claim qua các phiên bản (Claim Alignment)**: Xác định claim \\(c_{\text{new}} \in D_{t_2}\\) kế thừa, thay thế hoặc mâu thuẫn với claim \\(c_{\text{old}} \in D_{t_1}\\).
  2. **Phân loại Chuyển dịch Ngữ nghĩa (Semantic Transition)**: Phân biệt rõ các trạng thái:
     * `STATE_UPDATE`: Thay đổi trạng thái hợp lệ theo thời gian (\\(event\_time_{new} > event\_time_{old}\\)).
     * `CONTRADICTION`: Mâu thuẫn thực sự về cùng một sự kiện trong cùng khoảng thời gian hiệu lực.
     * `SOURCE_BACKED_CORRECTION`: Đính chính/sửa sai có trích dẫn nguồn uy tín thay thế nguồn cũ.
     * `EDITORIAL_REVERT_NOISE`: Tranh chấp biên tập, phá hoại (vandalism) hoặc hoàn tác hình thức.
  3. **Trích xuất Dẫn chứng & Nguồn gốc (Provenance & Evidence Spans)**: Trích xuất chính xác đoạn văn bản làm bằng chứng (*evidence span*) và liên kết tới node trích dẫn (*citation ID*) trên đồ thị.

---

### 3. Thiết kế Đồ thị: Biểu diễn "Doc-TKG" như thế nào?

Để thuyết phục hội đồng ICDAR, KG phải phản ánh được bản chất phân tích tài liệu sâu sắc (*document analysis*), gồm 5 loại node và các hệ thống cạnh đặc thù:

```
[Document Node]
       │
       ▼ (has_section)
[Section Node] ◄────────────────────────────────────────┐ (cross-section context)
       │                                                │
       ▼ (contains_claim)                               │
 [Claim Node c1] ───(mentions_entity)───► [Entity Node E1]
       │                                        ▲
       ├─────(grounded_in)─────► [Span Node]   │
       │                            │           │
       ├─────(supported_by)────► [Citation Ref] │
       │                                        │
  (transition_edge: CONTRADICTION / UPDATE)     │
       │                                        │
       ▼                                        │
 [Claim Node c2] ───(mentions_entity)───────────┘
```

#### Các loại Node (Nodes Schema)
1. **Structural Nodes**: `Document`, `Section`, `Table/Infobox`. Lưu trữ vị trí phân cấp hình thức.
2. **Claim Nodes**: Các khẳng định sự thật nguyên tử (*Atomic Facts/Claims*) được trích xuất (tương tự KPR decomposition). Mỗi claim gắn với 2 thuộc tính thời gian: \\(\tau_{\text{rev}}\\) (thời điểm tài liệu) và \\(\tau_{\text{event}}\\) (thời điểm sự kiện).
3. **Entity Nodes**: Các thực thể thế giới thực được liên kết (Wikidata QID / Wikipedia Title). Điều này giải quyết bài toán cốt tử mà CLAIRE và các hệ thống LLM gặp phải: nhầm lẫn các thực thể trùng tên (*entity disambiguation errors*).
4. **Evidence & Provenance Nodes**: Các đoạn text gốc (*evidence span*) và thẻ trích dẫn tham chiếu (*citation/URL node*).

#### Các loại Cạnh (Edges Schema)
* **Cạnh cấu trúc (Hierarchical Edges)**: `Section -> contains -> Claim`, `Claim -> grounded_in -> EvidenceSpan -> cites -> Citation`.
* **Cạnh ngữ nghĩa thực thể (Entity Relations)**: Nối giữa các Entity theo quan hệ thuộc tính (ví dụ: \\(E_1 \xrightarrow{\text{head\_coach\_of}} E_2\\)), thừa hưởng từ thông tin bảng hoặc Wikidata.
* **Cạnh tiến hóa đa phiên bản (Temporal Transition Edges)**: Nối giữa \\(c_{old}^{(t_1)}\\) và \\(c_{new}^{(t_2)}\\) mang nhãn quan hệ: `UPDATES`, `CONTRADICTS`, `CORRECTS`, `REVERTS`.

---

### 4. Lợi thế vượt trội của việc dùng KG so với các nghiên cứu hiện tại

| Tiêu chí | Tiếp cận hiện tại (Văn bản phẳng / Heuristics / LLM RAG) | Tiếp cận đề xuất: Doc-TKG (Document Knowledge Graph) |
| :--- | :--- | :--- |
| **Bản chất mô hình** | Xử lý cặp câu/đoạn độc lập; prompt LLM với text diff (WikiSTAR, KPR, CLAIRE). | Mô hình hóa toàn vẹn cấu trúc tài liệu, phân cấp section và mạng lưới trích dẫn thành đồ thị. |
| **Xử lý nhập nhằng thực thể** | Thường xuyên báo mâu thuẫn giả do các thực thể trùng tên (lỗi lớn nhất của CLAIRE). | Node Entity được chuẩn hóa và liên kết tường minh, loại bỏ triệt để xung đột do nhầm lẫn danh xưng. |
| **Hiệu ứng lan truyền (Ripple / Domino Effect)** | TACTICAL chỉ ra rằng text diff không nắm bắt được phản ứng dây chuyền khi một sự kiện thay đổi. | Suy luận đa chặng (*Multi-hop Graph Reasoning*): khi node A đổi trạng thái, các claim phụ thuộc trên đồ thị tự động được cảnh báo kiểm tra. |
| **Phân định Thời gian & Tính khả biến** | LLM bị thiên kiến ngữ nghĩa (semantic bias), chọn văn bản chi tiết nhưng cũ (FRESCO) và bỏ qua tính ổn định của sự thật (When Facts Change). | Tách bạch 2 thuộc tính \\(\tau_{\text{rev}}\\) và \\(\tau_{\text{event}}\\), kết hợp thuộc tính cạnh biến đổi (*fact mutability*) để quyết định chấp nhận hay từ chối ngữ cảnh. |
| **Tính giải thích & Kiểm chứng (Provenance)** | Chỉ đưa ra đoạn diff hoặc câu trả lời tóm tắt. | Truy vết nguồn gốc chính xác: dẫn chứng được nối trực tiếp từ Claim tới Citation ID và Revision ID cụ thể. |

---

### 6. Khung câu hỏi nghiên cứu (Research Questions) cho bài báo

Khi viết bài nộp ICDAR 2027, bạn có thể triển khai hệ thống 3 câu hỏi nghiên cứu cốt lõi:
* **RQ1 (Document Representation)**: *Việc biểu diễn tài liệu tiến hóa dưới dạng Đồ thị Tri thức Đa phiên bản (Doc-TKG) có giúp nắm bắt cấu trúc phân cấp, bảng biểu và mạng lưới trích dẫn tốt hơn so với các phương pháp căn chỉnh text-diff truyền thống hay không?*
* **RQ2 (Conflict vs. Update Discrimination)**: *Cơ chế suy luận trên đồ thị (kết hợp event-time và revision-time) cải thiện độ chính xác trong việc phân biệt giữa cập nhật trạng thái hợp lệ (`STATE_UPDATE`) và mâu thuẫn tri thức (`CONTRADICTION`) như thế nào so với các mô hình ngôn ngữ lớn (LLM) chỉ xử lý ngữ cảnh phẳng?*
* **RQ3 (Provenance & Verification)**: *Việc truy vết đường đi trên đồ thị tới các node trích dẫn (citations) có hỗ trợ hiệu quả cho việc xác định mâu thuẫn đã được đính chính bằng nguồn (`SOURCE_BACKED_CORRECTION`) hay chưa được giải quyết hay không?*

---

💡 *Bạn có muốn đi sâu vào thiết kế chi tiết thuật toán xây dựng đồ thị từ Wikitext (pipeline bóc tách từ raw text sang các node/edge), hay muốn phác thảo thử phần thí nghiệm và bảng kết quả kỳ vọng (experimental setup & baseline comparison) cho đề tài này?*