# Playbook thực thi ANSER, 21/12/2026 đến 03/01/2027

> Bản đề xuất để chủ dự án duyệt. Soạn 21/12/2026 theo cách làm của dự án PE (Pilot 2W Execution Playbook v2 và Kế hoạch 2 tuần pilot PE), áp vào ANSER Brain và chỗ nối với Body.
> Luật gốc vẫn là [AGENTS.md](../../AGENTS.md) (R1 đến R5, §5, §6.0, §7). Chỗ nào file này nói khác AGENTS.md thì AGENTS.md thắng.
> **Sửa 21/12, lượt hai:** ưu tiên mới là pilot của khách đầu tiên, xem §0 trước. **Lượt một:** ưu tiên mở và duyệt PR cho các thành viên Brain; chỉ giao việc cho người bên Brain. Đội Body do Sĩ và Dương Sơn quản lý; mọi yêu cầu mở rộng, tích hợp hay nhờ việc gửi sang đội đó đều bằng issue theo mẫu "Việc cần làm" của Thế Minh (§3b). Đây cũng là Sprint 01 "Project Audit & Pilot Readiness" trong khung quản trị chủ dự án đề xuất (§4b).
> Quy ước nhãn như PE: **ĐÃ ĐO** là số đọc từ GitHub hay chạy lệnh ngày 21/12; **ƯỚC LƯỢNG** là con số agent đoán; **ĐỀ XUẤT** là việc chờ chủ dự án chốt.

## 0. Hướng mới 21/12: chuẩn bị pilot của khách đầu tiên (thay thứ tự ưu tiên ở §4)

> Chủ dự án chốt 21/12: khách đầu tiên (gọi là **khách pilot**) đã sẵn sàng thử. Mục tiêu sprint không còn là "nâng điểm Brain" mà là **khách pilot dùng được và muốn dùng tiếp sau pilot**. Bảng điểm và hai buổi GPU vẫn chạy, nhưng chỉ phần phục vụ pilot.

### 0.1 Thứ tự làm việc

1. **Khôi phục trạng thái và gộp PR tồn đọng** (P0-01, P0-02). Đã gộp #322 ngày 21/12.
2. **Luồng nghiệp vụ khách pilot** (bảng 0.2). Phần lớn tầng tính toán tất định Brain **đã có**; chỗ thiếu nằm ở màn hình Body và ở việc chưa chạy hết một vòng trên dữ liệu thật.
3. **Toàn vẹn và bảo mật dữ liệu**: #367 (cô lập khách), không trùng giao dịch khi tải lại, mọi ghi sổ có dấu vết.
4. **Kiểm thử đầu cuối** trên dữ liệu tổng hợp trong CI; dữ liệu thật chỉ trên pod RunPod Secure sau khi thoả thuận xử lý dữ liệu được ký (R2).
5. **RAG nâng cao: khoảng 5% sức sprint.** Không đưa LangGraph, Airflow, Langfuse vào chỉ vì một bài viết. Tiền, thuế, tồn kho luôn tính bằng mã tất định, không bằng LLM (R1).

### 0.2 Luồng P0 của khách pilot, đối chiếu với mã hiện có (ĐÃ ĐO 21/12 bằng đọc `src/`)

| Nhu cầu | Brain đã có | Còn thiếu | Bên làm |
|---|---|---|---|
| Đọc hoá đơn đầu vào | `/tools/einvoice-import` đọc XML hoá đơn điện tử, kiểm số học (`hoa_don_dien_tu.py`) | Bóc chữ từ PDF có sẵn chữ; chạy trên tám tệp HDN ở chế độ bóng. **Không** làm OCR/VLM (chốt 21/12, §0.4) | Brain |
| Đối chiếu hoá đơn với tồn kho | `/tools/inventory-audit`, `/tools/period-diff` | Chạy một vòng trên hai tệp tồn kho mẫu; nối vào màn hình Body | Brain + issue Body |
| Phát hiện sai mã hàng | `/tools/einvoice-match`: chỉ khớp chính xác, không chắc thì để người chọn | Gợi ý gần đúng (fuzzy) có điểm tin cậy, người vẫn duyệt | Brain |
| Hoá đơn trùng | `khoa_hoa_don()` tạo khoá nghiệp vụ cho hoá đơn | Test "tải lại cùng tệp thì không tạo giao dịch mới" ở cả Brain và Body | Brain + issue Body |
| Tìm sản phẩm | — (thuộc Body) | Ô tìm theo tên ở trang nhập/xuất (biên bản 02/12: khách phải kéo rất dài) | issue Body |
| Nhập/xuất Excel | `/tools/inventory-import`, `/tools/product-import`, `/tools/partner-import` (nhập) | Xuất Excel; lịch sử nhập/xuất | issue Body |
| Phân quyền | Cô lập khách ở Brain: #367 (mã sẵn, Thành và Phương nhận) | Vai trò người dùng (RBAC) ở Body | Brain + issue Body |
| Dashboard | — | Bỏ thông tin thừa (biên bản 02/12) | issue Body |

Việc của Body đi bằng issue mẫu "Việc cần làm" (§3b), không mở PR sang Body.

### 0.3 Các bước pilot (không nhảy bước)

| Bước | Ai dùng | Dữ liệu | Xong khi |
|---|---|---|---|
| 1. Nội bộ | Đội ANSER | Tổng hợp (CI) | Luồng P0 qua đầu cuối, 0 lỗi nghiêm trọng mở |
| 2. Chế độ bóng (shadow) | Đội ANSER chạy song song với cách làm cũ của khách | Thật, trên pod Secure, sau khi ký thoả thuận | Có số baseline cho từng KPI ở 0.5 |
| 3. Có hỗ trợ | Khách dùng, đội ngồi cạnh | Thật | Khách tự làm hết luồng P0 trong UAT |
| 4. Vận hành có kiểm soát | Khách tự dùng | Thật | Theo dõi tuần, có đường lùi |

### 0.4 Đọc hoá đơn: chọn A (chủ dự án chốt 21/12)

Bản định hướng 21/12 xếp "XML, OCR, VLM" vào P0; ngày 12/12 chủ dự án đã bỏ VLM. Chốt lại 21/12: **A**. Khách làm việc gần như toàn bộ trên hoá đơn điện tử và nói đọc hoá đơn giấy là không cần, nên P0 chỉ gồm **đọc XML và bóc chữ PDF có sẵn chữ**. OCR và VLM ra khỏi sprint; PR VLM #328 giữ trạng thái dừng, không gộp, không đóng. Không tốn giờ GPU cho phần này.

**22/12, chủ dự án chốt:** buổi GPU 26/12 **tắt model đọc ảnh** (không chạy service `vllm-vision`). Trọng số vision ([#271](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/issues/271)) không còn là điều kiện của P0-04 và cổng G1. Số đo của buổi này không so thẳng được với lượt 21/12, vì lượt đó nạp cả model đọc ảnh.

Bộ đo và phiếu nhãn của nhánh VLM (`offline_training/vlm_hoadon.py`, `make_vlm_invoice_eval.py`) giữ lại để đo bộ đọc XML.

### 0.4b Hướng thay cho VLM: Edge AI, World Model (ĐỀ XUẤT, chưa duyệt)

Nguồn: [`docs/pilot/DE_XUAT_VIEC_EDGE_AI_CHO_PHUONG.md`](https://github.com/ANSER-Logistics/anser-brain-docs/blob/main/docs/pilot/DE_XUAT_VIEC_EDGE_AI_CHO_PHUONG.md) ở repo tài liệu. Tóm tắt và đề xuất cho sprint này:

- **Không đưa vào P0 của pilot.** Luồng P0 (§0.2) không cần Edge AI; khách chưa nói có camera hay nhật ký dầu.
- **Edge AI hợp với R2 và R3:** suy luận tại máy khách thì dữ liệu không rời khách, không tốn giờ GPU thuê. Đổi lại là ai cài và ai sửa thiết bị ở chỗ khách.
- **Việc ứng viên, theo mức khớp:** (A) đọc biển số ở cổng kho để đo giờ xe chờ, đối chiếu phí lưu ca; (B) phát hiện bất thường tiêu hao nhiên liệu từ nhật ký dầu, chỉ cảnh báo kèm bằng chứng (R1). Cả hai cần khách trả lời trước: có camera ở cổng không, có nhật ký dầu và quãng đường không.
- **World Model:** chưa đặt làm mục tiêu. Bước thực tế gần nhất là mô phỏng sự kiện rời rạc (SimPy) một kho hay một tuyến, dựng từ số đo thời gian thật; đó là mã tất định, hợp R1, và chỉ có nghĩa khi đã có số đo từ chế độ bóng.
- **Trong sprint này (thuộc 5% nghiên cứu):** Phương làm lộ trình học hai tuần trên dữ liệu công khai, không mua thiết bị, không tốn giờ GPU: YOLO nhỏ, xuất ONNX, lượng tử hoá int8, bảng so độ chính xác, độ trễ, kích thước. Mua thiết bị thử (Raspberry Pi, Jetson) là quyết định của chủ dự án (R3).
- **Hỏi khách cùng buổi shadow:** còn bao nhiêu hoá đơn giấy mỗi tháng; có camera ở cổng; có nhật ký dầu.

### 0.5 KPI: chỉ đề xuất ngưỡng sau khi đo baseline

Các KPI trong bản định hướng (thời gian nhập một hoá đơn, thời gian đối chiếu tồn kho, độ chính xác trường hoá đơn, precision của khớp tự động, số giao dịch trùng do tải lại, số giao dịch thiếu dấu vết, lỗi nghiêm trọng khi mở pilot, mức hài lòng) đều ghi **"Cần đo"**. Ngưỡng như "giảm ≥50%" hay "≥98%" là **ĐỀ XUẤT**, chỉ chốt sau bước 2 (chế độ bóng). Hai KPI chốt được ngay vì không phụ thuộc baseline: **0 giao dịch trùng** khi tải lại trong bộ test, và **0 giao dịch ghi sổ không có dấu vết**.

### 0.6 Phân bổ sức sprint (ĐỀ XUẤT của chủ dự án, chưa phải kế hoạch nhân sự đã xác nhận)

Document Intelligence 25%, Reconciliation và tồn kho 25%, giao diện 15%, duyệt PR và nợ kỹ thuật 15%, kiểm thử, bảo mật, triển khai 10%, RAG nâng cao 5%, hỗ trợ khách và tài liệu 5%.

### 0.7 Giao việc đã chốt 21/12

- **#367** giao cho **Thành và Phương (Erica)**. Agent đã viết sẵn mã và test trên nhánh cục bộ `fix/367-rang-buoc-tenant-voi-khoa`, bàn giao qua PR khi chủ dự án cho đẩy nhánh; người nhận duyệt và hoàn thiện.
- **Dương Sơn** vẫn nhận việc Brain (sắp tiếp quản một phần). Bảy issue Brain đang giữ không chuyển.
- **Ruleset cho `master` của Body**: Sĩ quyết.
- **Body #84 và #96** (cùng làm Body#66, xác thực webhook n8n): đề xuất giữ **#84**, lý do ở báo cáo trong luồng; chưa đóng PR nào.
- **PR VLM #328**: giữ dừng theo quyết định A (§0.4).

## 1. Tóm tắt trong một đoạn

Mười ngày tới không đủ để "làm hết". Đích tháng 12 có ba vế: bảng điểm Brain từ 20/22 trở lên, pilot chạy trên một GPU, và một lần chạy thật trên GPU. Hôm nay bảng điểm ghi **14,5/22**, cập nhật lần cuối 07/12 (ĐÃ ĐO, `TIEN_DO_BRAIN.md` ở repo tài liệu); mốc 14/12 và 21/12 chưa ai điền. Pod RunPod mới chạy **khoảng 1 giờ** trong cả tháng (08/12, 0,29 USD, ĐÃ ĐO ở #315). Nhánh tích hợp **không gộp PR nào từ 12/12** trong khi **12 PR đang mở** chờ (ĐÃ ĐO). Vì vậy cách làm của PE áp vào đây là: **cắt phạm vi xuống P0, gộp hàng đợi PR trước khi viết thêm, dồn mọi việc cần GPU vào hai buổi thuê máy có lịch, và chỉ tuyên bố "đạt" khi có bằng chứng chạy lệnh**. Nếu đến 27/12 cổng G2 không xanh thì ghi NO-GO có lý do, không nới tiêu chí.

## 2. Học gì từ PE, và đổi gì cho ANSER

| Cách làm của PE | Áp vào ANSER thế nào |
|---|---|
| Phần cắt P0 "phải sống trước 27/12", phần còn lại dời có ngày | §4: tám thẻ P0, mọi thứ khác dời sang tháng 1 với ngày cụ thể |
| Cổng G0 đến G3, không xanh thì không mời người thật | §5: G0 hàng đợi sạch, G1 buổi GPU sẵn sàng, G2 chạy thật đạt, G3 RC hoặc NO-GO |
| Mỗi thẻ có XONG LÀ GÌ, ĐÃ ĐO, VÙNG, BẬC THANG, KHÔNG LÀM, DỪNG KHI | §6: mẫu thẻ, cộng bốn câu hỏi R1 đến R4 và chi phí VNĐ |
| Chia vùng: mỗi đường dẫn một chủ, tệp nóng chỉ founder sửa | §7: vùng agent, vùng người, tệp nóng |
| Mỗi việc một worktree, một nhánh, một PR dưới khoảng 400 dòng | §7.2 |
| Bậc thang kiểm chạy từng lệnh một | §8: tám bậc, bậc nào cũng có lệnh có thật trong repo |
| Danh sách quyết định chỉ founder đưa ra | §11 |
| Mỗi vai một kênh: Nam, Long làm việc ngoài mã; Kiên duyệt backend | §3b: Brain nhận việc và duyệt PR trong repo Brain; đội Body chỉ nhận issue theo mẫu của Thế Minh |
| Thông lượng bị giới hạn bởi tốc độ review | §9: trần 3 PR agent đang chờ duyệt; dồn duyệt mỗi tối |
| Không báo Done chỉ vì agent nói xong | Xong là khi bậc thang xanh và có số đo dán trong PR |

Hai điểm PE làm mà ANSER **không** chép: (1) PE dựng vòng lặp chạy không người trông bằng Task Scheduler; ANSER giữ AGENTS.md §5.5 mục 2 "có người trong phiên", nên vòng lặp ở đây chạy khi chủ dự án mở phiên. (2) PE cho agent mở PR vào mọi vùng của repo; ANSER không mở PR hay nhánh mới ở Body, chỉ soạn issue theo `.github/ISSUE_TEMPLATE/task.yml` của Body.

## 3. Hiện trạng ngày 21/12 (ĐÃ ĐO)

**Brain** (`ANSER-Logistics/ANSER_AI_Logistics`)

- Nhánh tích hợp `feat/workflow-format-and-deterministic-core`, đầu `4cc96eb` (gộp #365 ngày 12/12). `main` chậm 504 commit; kế hoạch gộp vào `main` nằm ở [#321](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/issues/321).
- 12 PR mở: [#368](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/368) CodeQL (Thế Minh), [#363](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/363), [#362](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/362), [#356](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/356), [#353](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/353), [#350](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/350), [#334](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/334), [#328](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/328) (PCBoiz), [#337](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/337) container trên pod và [#322](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/pull/322) guardrail đầu vào (Dương Sơn), hai bản nháp #318 và #283.
- 48 issue mở. Có một lỗ hổng chưa ai nhận: [#367](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/issues/367), `workspace_id` do client gửi không ràng buộc với khoá xác thực, nên một caller hợp lệ đọc được kho tri thức của khách khác. Với pilot có dữ liệu thật, đây là việc P0.
- GPU: [#315](https://github.com/ANSER-Logistics/ANSER_AI_Logistics/issues/315) có pod RunPod A5000 0,27 USD/giờ, số dư khoảng 9,7 USD; một buổi đo 1 giờ ngày 08/12 cho #184, #271, #272, #261.

**Body** (`ANSER-Logistics/ANSER-logistics-body`, đã clone về `D:\ANSER-logistics-body`, `master` tại `3b868de`)

- 22 PR mở. Hai PR chạm chỗ nối với Brain: [Body#90](https://github.com/ANSER-Logistics/ANSER-logistics-body/pull/90) ký HMAC từng yêu cầu (Thế Minh) và [Body#91](https://github.com/ANSER-Logistics/ANSER-logistics-body/pull/91) bảng chi phí vận hành cho báo cáo lãi ròng (Dương Sơn). Ngày 20/12 có một đợt rà mới mở khoảng 15 issue P1/P2 kèm PR sửa (tác giả `hongnam207`).
- Quy tắc ghi lên Body: chỉ issue theo `task.yml`, không PR, không nhánh mới (chủ dự án chốt 08/12).

**Sheet việc** ("Danh sách việc cần làm ANSER, V2"): 10 mục đều thuộc thời Body còn là Flask (`dl_service`, `core/database.py`, `templates/`). Body nay là Next.js 16 + Drizzle, nên các mục này **đã lỗi thời**; đề xuất đánh dấu lưu trữ và lấy Project 6 làm nơi giao việc duy nhất (AGENTS.md §5.0).

## 3b. Đội và kênh làm việc

| Đội | Ai | Nhận việc thế nào | Agent được làm gì |
|---|---|---|---|
| **Brain** | Chủ dự án (`PCBoiz`), Thành (`tranthanh-riu`), agent; Phương (`erichocolatte`) không hoạt động từ 25/11 | Issue Brain trên Project 6, trả bằng PR vào nhánh tích hợp (AGENTS.md §5.0) | Mở PR, duyệt PR của thành viên, sửa theo review, giao việc cho người Brain qua issue |
| **Body** | Sĩ (`SiPhung953`) và Dương Sơn (`Dgsonn`) quản lý; Thế Minh (`wikiepeidia`) đã chuyển sang Body | Issue trong repo Body theo mẫu `.github/ISSUE_TEMPLATE/task.yml` ("Việc cần làm", Thế Minh soạn 03/11) | Chỉ soạn issue để chủ dự án dán. Không PR, không nhánh, không giao việc trực tiếp cho người Body |

Mẫu "Việc cần làm" có bốn ô, điền đủ cả bốn, viết sao cho người Body đọc mà không cần mở repo Brain (AGENTS.md §1):

1. **Mục tiêu:** người dùng hoặc đội dev làm được gì sau khi xong mà hôm nay chưa làm được.
2. **Xong khi nào:** điều kiện kiểm được, mỗi dòng một điều.
3. **Nghiệp vụ đã được khách xác nhận chưa:** Đã xác nhận / Chưa xác nhận / Việc kỹ thuật.
4. **Liên quan:** tệp, bảng, PR, issue; có cần migration không.

Bản nháp các issue gửi Body trong đợt này nằm ở [issue-body/](issue-body/).

PR Brain đang mở của người hiện ở đội Body (#337, #322 của Dương Sơn; #368 của Thế Minh) vẫn được duyệt và gộp như mọi PR Brain, vì đó là việc đã nộp. Việc Brain **mới** không giao cho họ.

## 4. Phần cắt P0: phải xong trước 27/12

Thứ tự theo phụ thuộc. Giờ công là ƯỚC LƯỢNG cho người khi agent viết phần lớn mã.

| ID | Việc | Chủ | Hạn | Giờ | Đóng bằng |
|---|---|---|---|---|---|
| **P0-01** | **Duyệt và gộp PR của thành viên trước, PR của agent sau** (thứ tự §9). Đã gộp #322 ngày 21/12 (`8dcffe3`); #368 đã duyệt, CI xanh, chạm `.github/**` nên chủ dự án quyết; #337 đã sửa theo review 14/12 ở `d88547e`, chờ Thành duyệt lại | Thành duyệt lại #337; agent duyệt lượt hai; chủ dự án gộp hoặc cho agent gộp | 22/12 | 4–6 | 0 PR của thành viên chờ quá 3 ngày; CI nhánh tích hợp xanh |
| **P0-02** | Cập nhật bảng điểm trung thực: đếm lại 22 mục trên mã hiện tại, điền mốc 14/12 và 21/12, bình luận #213 | agent | 22/12 | 2 | `TIEN_DO_BRAIN.md` có ngày 21/12; mỗi điểm cộng có link bằng chứng |
| **P0-03** | Vá #367: ràng buộc `workspace_id`/`store_id` với khoá, từ chối 403 khi lệch. Mã và 16 test đã viết sẵn (§0.7) | Thành và Phương duyệt, hoàn thiện; agent viết mã | 23/12 | 2–4 | Test âm: khoá A không đọc được KB của B; ablate gỡ bản vá thì test đỏ |
| **P0-04** | Chuẩn bị buổi GPU 1: #337 gộp, `preflight_check.py` qua, danh sách lệnh chạy theo thứ tự | Thành; agent soạn lệnh | 23/12 | 6–10 | Cổng G1 (§5) |
| **P0-05** | Buổi GPU 1 (khoảng 3 giờ): `chay_that_dau_cuoi.py`, số đo #184, #272 (giới hạn tốc độ), #199 (cổng đo bốn tập) | Thành chạy; agent đọc kết quả | 24/12 | 3 GPU + 3 người | JSON kết quả dán vào #315 và từng issue; mã thoát ghi rõ |
| **P0-06** | Chỗ nối Body: chạy `kiem_tich_hop_body.py --voi-brain-ts` trên Body `master` và trên nhánh của Body#90, Body#91 (đọc, không sửa). Nhờ đội Body chốt hai PR đó bằng issue [01](issue-body/01-chot-hmac-va-chi-phi-truoc-26-12.md) | agent chạy kiểm; chủ dự án dán issue | 22/12 dán issue; 24/12 chạy | 3 | Bảng đạt/trượt; lệch nào cũng thành issue Body theo mẫu của Thế Minh |
| **P0-07** | Buổi GPU 2 (khoảng 3 giờ): chạy lại sau sửa của buổi 1, cộng `kiem_tich_hop_body.py --can-model` qua một Body thật | Thành; chủ dự án mở Body thử | 26/12 | 3 GPU + 3 người | Cổng G2 (§5) |
| **P0-08** | Gói RC: bảng điểm cuối, SHA đã chạy, danh sách lỗi biết, quyết định GO hay NO-GO cho pilot một GPU | agent soạn; chủ dự án quyết | 27/12 | 3 | Cổng G3 (§5) |

Chi phí GPU của P0 (R3): hai buổi 3 giờ ở 0,28 USD/giờ là khoảng 1,7 USD, tức khoảng 45.000đ, cộng thời gian dựng pod. Số dư hiện có đủ; không cần nạp thêm nếu không vượt sáu giờ.

**Việc chỉ người làm được, chạy song song:** #316 tìm một kế toán soát bảng thuế; #290 và #292 xin tệp thật của khách và chọn người được xem tệp cho chế độ bóng #208. Agent không mở tệp khách (R2). Nếu đến 24/12 chưa có người, hai mục này ghi "trượt có lý do" trên bảng điểm, không ép.

## 4b. Khớp với Sprint 01 của khung quản trị

Chủ dự án đề xuất khung năm lớp (chiến lược, kinh doanh, sản phẩm, kỹ thuật, thực thi) và tám sprint hai tuần từ 21/12. Đợt này là Sprint 01 "Project Audit & Pilot Readiness". Playbook này phủ **Workstream B (Engineering & AI)**; Workstream A (kinh doanh) và C (vận hành) do chủ dự án giữ, agent chỉ cấp số liệu.

| ID Sprint 01 | Việc | Ở playbook này |
|---|---|---|
| T01 | Audit toàn bộ GitHub Organization | §3 (ĐÃ ĐO 21/12) |
| T02, T03 | Kiểm tra Body, kiểm tra Brain | §3; P0-06 cho chỗ nối |
| T04 | Luồng dữ liệu end-to-end | P0-06, P0-07 |
| T05 | Kiến trúc Brain và business rules | Đã có, đo bằng bậc 2 và 4 (§8) |
| T06 | Advanced RAG (P1) | Dời 28–31/12 (#34, #327) |
| T07 | Database và toàn vẹn dữ liệu | Phần Body: issue cho đội Body nếu cần; phần Brain: bậc 5 |
| T08 | Bảo mật, secrets, phân quyền | P0-03 (#367); quét bí mật đã chạy trong CI |
| T09, T10 | Bộ benchmark đại diện, baseline accuracy | P0-05 (#199, #186 bộ ca theo lớp ở #356) |
| T11 | Latency và chi phí AI (P1) | P0-05 (#184) |
| T12 | Sửa lỗi P0 | P0-01, P0-03, sửa sau buổi GPU 1 |
| T13 | Demo nghiệp vụ end-to-end | P0-07 |
| T14 | Technical Readiness Report | P0-08 |

Mỗi việc trả lời sáu câu của khung: tại sao làm, làm cho ai, giá trị gì, ai chịu trách nhiệm, khi nào xong, bằng chứng nào xác nhận. Sáu câu này nằm trong mẫu thẻ ở §6.

### Dời sang tháng 1, có ngày

| Khi nào | Việc |
|---|---|
| 28–31/12 (P1, chỉ khi P0 xong) | #203 sổ tay mất GPU và diễn tập; #34 + #327 đo RAG trên GPU; #218 giới hạn tốc độ theo khách; #289 |
| Tuần 05/01 | #321 gộp nhánh tích hợp vào `main` (chủ dự án quyết ngày); #369 bảng giá nhiều mức sau Body#65 |
| Tháng 1 | #177 huấn luyện v6; #113, #114 VLM; #186 bộ eval theo lớp đầy đủ; #302 tra web luật |
| Không làm trong đợt này | Mọi tính năng mới chưa có issue; đổi kiến trúc; nâng model to hơn (R3) |

## 5. Cổng

| Cổng | Điều kiện | Không đạt thì |
|---|---|---|
| **G0** hàng đợi sạch (22/12) | SHA đầu nhánh tích hợp ghi lại; CI xanh; không còn PR agent nào chờ quá 3 ngày; bảng điểm đã đếm lại | Không mở PR tính năng mới; chỉ sửa theo review |
| **G1** buổi GPU sẵn sàng (23/12) | #337 đã gộp; `preflight_check.py` thoát 0; lệnh của buổi viết sẵn theo thứ tự; người chạy và giờ đã chốt | Không thuê pod; dời buổi, không chạy thử mò trên pod tính tiền |
| **G2** chạy thật đạt (26/12) | `chay_that_dau_cuoi.py` thoát 0 (năm bước ĐẠT); `kiem_tich_hop_body.py --can-model` đạt qua Body; #367 đã gộp; không lỗi P0 mở | Không gọi là "pilot sẵn sàng"; ghi bước trượt và lý do |
| **G3** RC hoặc NO-GO (27/12) | Gói bằng chứng: SHA Brain và Body, cấu hình pod, kết quả JSON, bảng điểm, lỗi biết, cách quay lại | NO-GO có lý do vẫn là kết quả hợp lệ; không tuyên bố đạt 90% bằng điểm chưa có bằng chứng |

"KHÔNG CHẠY" không phải "ĐẠT". Đây đã là quy tắc của `chay_that_dau_cuoi.py` (mã thoát 2) và `bang_diem.py` ("chưa đo" thay vì 0); cổng dùng đúng quy tắc đó.

## 6. Mẫu thẻ việc

Mỗi việc trong §4 là một thẻ trên [Project 6](https://github.com/orgs/ANSER-Logistics/projects/6) (issue Brain) và một thẻ kanzo của agent. Thân issue hoặc thẻ viết theo mẫu:

```text
Tiêu đề: [P0-xx | #issue] <động từ> <vật> — <con số đích>
Nhãn: đúng một (bug | enhancement | documentation); Priority; Effort; Status theo AGENTS §5.4
Người nhận: chỉ người bên Brain hoặc agent. Cần đội Body thì tách thành issue Body theo mẫu "Việc cần làm".

VÌ SAO / CHO AI / GIÁ TRỊ. Một câu mỗi ý: vấn đề nào, người dùng nào được lợi, đổi được gì.
AI CHỊU TRÁCH NHIỆM / KHI NÀO. Một người, một ngày.
XONG LÀ GÌ. Một lệnh hoặc con số nói đúng/sai. Ví dụ: "pytest tests/x -q xanh, test mới 4 ca; gỡ bản vá thì ≥1 ca đỏ".
AI ĐI QUA. Route nào, từ Body gọi thế nào (brain.ts), ai KHÔNG đi qua.
ĐÃ ĐO. Số đã đo + lệnh + SHA. Chưa có số thì bước đầu tiên là đo.
VÙNG. Được sửa: <glob>. CẤM: tệp nóng §7, repo Body.
BẬC THANG. Bậc ở §8 phải chạy, từng lệnh một (ví dụ 1·2·3·4).
R1–R4. Model trả rác thì sổ sách có sai không? Có dữ liệu khách đi đâu không? Thêm bao nhiêu VNĐ/tháng? Định nghĩa này có ở chỗ khác chưa?
KHÔNG LÀM. Phạm vi cắt có chủ ý + lý do.
DỪNG KHI. Ràng buộc thật (thiếu GPU, thiếu tệp khách, cần đổi Body) ⇒ bình luận lý do, chuyển "Cho quyet", không đi vòng.
Nguồn: issue, tệp:dòng.
```

## 7. Chia vùng và cách làm trên máy

### 7.1 Ai sửa gì

| Vùng | Chủ | Đường dẫn |
|---|---|---|
| Mã Brain theo thẻ | **Agent** (Claude Code), mỗi thẻ một nhánh | `src/**`, `tests/**`, `offline_training/**` theo VÙNG của thẻ |
| Tệp nóng: chỉ chủ dự án gộp, agent chỉ đề xuất trong PR riêng | **Chủ dự án** | `AGENTS.md`, `CLAUDE.md`, `.claude/**`, `.agents/**`, `.github/**`, `requirements*.txt`, `pyproject.toml`, `deploy/**`, `src/core/workflow_schema.py`, `src/api/routes/tools.py` (hợp đồng với Body) |
| Chạy trên GPU thuê | **Thành** (Brain) | pod RunPod; agent không bấm thuê, không nạp tiền |
| Repo Body | **Đội Body** (Sĩ, Dương Sơn quản lý) | agent chỉ soạn issue theo mẫu "Việc cần làm" của Thế Minh, chủ dự án dán; không PR, không nhánh |
| Tệp khách, `src/data/` | **Người được chỉ định** | agent không đọc (R2, `.claude/settings.json` chặn) |

### 7.2 Nhánh và worktree

- Checkout chính `D:\AI_ANSER` để chủ dự án đọc và gộp. Khi có hai việc chạy cùng lúc, mỗi việc một worktree trong thư mục `D:\anser-wt\<id>` tạo từ `origin/feat/workflow-format-and-deterministic-core`.
- Tên nhánh: `fix/<issue>-<slug>`, `feat/<issue>-<slug>`, `docs/<slug>`. Base của PR luôn là nhánh tích hợp, không phải `main` (§6.0).
- Một thẻ, một nhánh, một PR, khoảng 400 dòng trở xuống. PR lớn hơn thì tách.
- Máy dev 16 GB: chạy một bộ kiểm nặng mỗi lần; dưới 3 GB trống thì chờ. Không chạy model trên máy dev.

## 8. Bậc thang kiểm (chạy từ gốc repo, `ENV=LOCAL`, từng lệnh một)

| Bậc | Lệnh | Khi nào |
|---|---|---|
| 1 | `ruff check src tests offline_training launch_demo.py execute_backup_and_push.py` | Mọi PR |
| 2 | `pytest tests/contracts -q` | Mọi PR (hợp đồng, R2, R4, tài liệu khớp mã) |
| 3 | `pytest -q -rs` | Mọi PR chạm `src/` |
| 4 | `python offline_training/kiem_server_that.py --json` | Mọi PR chạm route, cấu hình, phụ thuộc |
| 5 | `python offline_training/doi_chieu_hop_dong_body.py` | PR chạm schema đầu vào, và trước khi gộp vào `main` |
| 6 | `python offline_training/kiem_tich_hop_body.py --tu-bat --voi-brain-ts` | PR chạm chỗ nối với Body |
| 7 | `python offline_training/chay_that_dau_cuoi.py --json ket_qua.json` | Chỉ trên GPU thuê (cổng G2) |
| 8 | `python offline_training/bang_diem.py --khong-pytest` | Khi cập nhật bảng điểm |

Bậc 1 đến 4 là đúng các bước CI đang chạy (`.github/workflows/ci.yml`). Trước khi báo xong, chạy thêm skill `/anser-verify`.

**Smoke test cho buổi GPU** (đã có trong repo, không viết mới): bước 1 của `chay_that_dau_cuoi.py` là `kiem_server_that` (uvicorn thật, HMAC, VAT và báo giá ra số tính tay); bước 2 và 5 là `/health` trước và sau tải. Chạy riêng bước nhanh trước khi tốn giờ GPU: `python offline_training/kiem_server_that.py --json --hmac`.

## 9. Nhịp làm việc

**Hàng đợi duyệt (P0-01), PR của thành viên trước:**

1. #322 guardrail đầu vào (Dương Sơn): Thế Minh và Thành đã duyệt, CI xanh, không xung đột. Gộp được ngay.
2. #337 một container trên pod (Dương Sơn): đã sửa mọi điểm của lượt review 14/12 (`d88547e`), CI Linux xanh; agent chạy lại `test_chay_pod.py` trên Windows ngày 21/12: 53 qua, 5 bỏ qua vì chỉ chạy trên Linux. Còn chờ Thành duyệt lại để gỡ "Changes requested". Chặn G1.
3. #368 CodeQL và Dependabot (Thế Minh): đã duyệt, CI xanh; chạm `.github/**` nên chủ dự án quyết.

**Rồi tới PR của agent (tác giả `PCBoiz`):** #362 (làm sạch chuỗi người ngoài) → #363 (#261 hoá đơn lệch) → #350, #334, #353 (thuế, kho; #353 gộp sau #334) → #356 (bộ ca theo lớp, cần cho #199) → #328 (VLM). #318 và #283 là nháp quy trình, đề xuất đóng hoặc để sang tháng 1.

**Trần:** không quá 3 PR của agent cùng chờ duyệt. Đủ 3 thì agent dừng mở PR mới và chuyển sang sửa theo review hoặc soạn việc của người.

**Mỗi ngày:**

| Giờ | Việc | Ai |
|---|---|---|
| Sáng | Prompt A cho thẻ P0 kế tiếp | chủ dự án mở phiên, agent làm |
| Chiều | Prompt B cho từng PR mới | agent hoặc người duyệt thứ hai |
| Tối (khoảng 22:00) | Prompt C: tóm tắt ngày, cập nhật bảng điểm và danh sách chờ quyết | agent |

Ba quy tắc thất bại lấy từ PE: không tự thử lại một thẻ quá một lần (lần hai trượt thì chuyển "Cho quyet"); thẻ ở "In Progress" quá 24 giờ không có bình luận mới thì báo chủ dự án; lệnh bị chặn quyền thì dừng và hỏi, không đi đường vòng.

## 10. Lịch 21/12 đến 03/01

| Ngày | Kỹ thuật | Người ngoài mã |
|---|---|---|
| T2 21/12 | Duyệt playbook; G0 bắt đầu: duyệt và gộp hàng đợi | Chủ dự án chốt 6 quyết định ở §11 |
| T3 22/12 | Gộp xong PR thành viên; P0-02 bảng điểm; P0-03 #367 mở PR | Dán issue 01 sang Body; hỏi kế toán (#316); hỏi khách tệp (#290) |
| T4 23/12 | #337 xong; G1 | Chốt người chạy và giờ buổi GPU 1 |
| T5 24/12 | **Buổi GPU 1**; P0-06 chỗ nối Body | Đội Body trả lời issue 01 (#90, #91) |
| T6 25/12 | Sửa theo kết quả buổi 1 | |
| T7 26/12 | **Buổi GPU 2**; G2 | |
| CN 27/12 | P0-08 gói RC; **G3: GO hoặc NO-GO** | Chủ dự án quyết |
| 28–31/12 | P1 nếu P0 xong; nếu NO-GO thì chỉ sửa lỗi chặn | |
| 01/01 | Nghỉ; chỉ xử lý sự cố | |
| 02–03/01 | Retro; kế hoạch tháng 1; ngày gộp `main` (#321) | |

## 11. Quyết định chỉ chủ dự án đưa ra

**Đã chốt 21/12:** mục 2 (agent gộp #322, đã gộp), mục 4 (#367 giao Thành và Phương, agent viết mã sẵn), mục 9 (Dương Sơn vẫn nhận việc Brain), mục 10 (chọn A: chỉ XML và PDF có chữ), gộp #368. Ruleset Body `master` để Sĩ quyết. Còn mở: các mục còn lại dưới đây, và §0.4b (Edge AI) nếu muốn làm.


1. Duyệt phần cắt P0 ở §4 và việc dời ở bảng "Dời sang tháng 1".
2. Cho agent gộp PR thành viên đã đủ duyệt (#322 ngay hôm nay) vào nhánh tích hợp, hay chủ dự án tự gộp; #368 có gộp không.
3. Thành có nhận hai buổi GPU (24/12, 26/12) không, giờ nào, và trần số giờ GPU cho đợt này. Nếu Thành không nhận thì ai bên Brain chạy.
4. Có giao #367 cho agent làm ngay không (vá cách ly đa khách hàng).
5. Ai được xem tệp khách cho chế độ bóng (#208); nếu không có ai thì chấp nhận trượt mục này.
6. Tiêu chí GO của pilot một GPU: cần G2 đủ năm bước, hay chấp nhận thiếu bước nào.
7. Sheet "Việc cần làm V2" lưu trữ hay chuyển các mục còn đúng thành issue Body.
8. Playbook này ở repo mã (thư mục `docs/thuc-thi/`) hay chuyển sang `anser-brain-docs`.
9. Dương Sơn có còn nhận việc Brain không (đang giữ #325, #273, #274, #225, #218, #210, #369). Nếu không, các issue đó chuyển cho ai bên Brain.
10. ~~Đọc hoá đơn khách pilot: A hay B~~ Đã chốt A ngày 21/12 (§0.4).

## 12. Rủi ro và cách giảm

| Rủi ro | Dấu hiệu | Giảm |
|---|---|---|
| Hàng đợi PR không ai duyệt, việc mới chồng lên | 12 PR mở, 0 gộp từ 12/12 | Trần 3 PR agent; P0-01 trước mọi việc khác |
| Không có buổi GPU nào trước 27/12 | 1 giờ GPU cả tháng | G1 bắt buộc có người và giờ chốt từ 23/12 |
| Lỗ hổng #367 lọt vào pilot | Chưa ai nhận | P0-03, cổng G2 chặn |
| Chỗ nối Body đổi (HMAC, chi phí) mà Brain không biết | Body#90, #91 mở | P0-06 chạy bậc 5 và 6 trên nhánh của hai PR đó |
| Bảng điểm ghi điểm không có bằng chứng | Mốc 14/12 và 21/12 trống | Mỗi điểm cộng kèm link lệnh hoặc PR; "chưa đo" không phải 0 cũng không phải 1 |

## 13. Prompt dùng hằng ngày

Xem [PROMPTS.md](PROMPTS.md): A làm một thẻ, B duyệt một PR, C tổng kết cuối ngày.
