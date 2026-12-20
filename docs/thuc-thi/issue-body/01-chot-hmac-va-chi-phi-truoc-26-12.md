# Bản nháp issue cho repo Body, mẫu "Việc cần làm"

> Soạn 21/12/2026. Chủ dự án mở **New issue → Việc cần làm** trong `ANSER-Logistics/ANSER-logistics-body` và dán từng mục dưới đây vào ô cùng tên. Agent không đăng trực tiếp (chỉ đội Body nhận việc trong repo đó).

**Tiêu đề:** Chốt hai PR chạm Brain (ký HMAC #90, chi phí vận hành #91) trước 26/12 để chạy thử Body với Brain thật

---

### Mục tiêu

Ngày 26/12 đội Brain chạy Brain có mô hình thật trên một máy GPU thuê, khoảng 3 giờ, và cần gọi nó từ Body đúng như khách sẽ dùng. Brain là dịch vụ AI và tính toán mà `frontend/src/server/brain.ts` gọi qua HTTP.

Hai PR của Body đang đổi đúng chỗ nối đó và cả hai đang ở trạng thái "Changes requested":

- #90 ký HMAC-SHA256 từng yêu cầu gửi tới Brain (thay cho token cố định). Nếu Body ký mà Brain không bật kiểm chữ ký, hoặc ngược lại, mọi lời gọi AI sẽ bị từ chối 401.
- #91 bảng chi phí vận hành và nối vào báo cáo lãi ròng. Báo cáo của Brain cần dòng chi phí này để "lãi ròng" không còn bằng "lãi gộp" (#23).

Sau khi xong, đội Brain biết chính xác Body sẽ gửi gì vào ngày 26/12 và kiểm được trước bằng một lệnh, thay vì phát hiện lệch lúc đang tốn tiền GPU.

### Xong khi nào

- [ ] Đội Body quyết cho từng PR #90 và #91: gộp vào `master` trước 24/12, hoặc để sau 26/12. Ghi quyết định vào issue này.
- [ ] Nếu #90 gộp: ghi rõ tên header chữ ký, cách tính chuỗi ký (phương thức, đường dẫn, thời điểm, thân yêu cầu) và tên biến môi trường chứa khoá, để Brain đặt cùng cấu hình.
- [ ] Nếu #91 gộp: ghi rõ Body gửi chi phí sang Brain ở trường nào của lời gọi báo cáo.
- [ ] Có một bản Body chạy được (máy dev hoặc bản thử) mà đội Brain được gọi vào trong khung 26/12; ghi người liên hệ trong buổi đó.
- [ ] Không gửi dữ liệu thật của khách trong buổi thử; dùng dữ liệu mẫu.

### Nghiệp vụ này đã được khách xác nhận chưa

Việc kỹ thuật, không liên quan nghiệp vụ

### Liên quan

- PR Body #90 (`feat/minhpt43/38-brain-hmac-signing`), issue Body #38.
- PR Body #91 (`feat/issue-23-chi-phi-van-hanh`), issue Body #23.
- Phía Brain: kiểm chữ ký HMAC là issue Brain #225 và #274; công cụ kiểm chỗ nối là `offline_training/kiem_tich_hop_body.py` trong repo Brain, nó gọi đúng những đường và header mà `brain.ts` gọi.
- Migration: #91 thêm bảng mới, đội Body tự quyết theo quy trình của Body (báo nhóm trước khi `pnpm db:generate`). #90 không cần migration.
