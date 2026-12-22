# Ba prompt dùng hằng ngày (đợt 21/12/2026 đến 03/01/2027)

Đi kèm [PLAYBOOK_21-12_DEN_03-01.md](PLAYBOOK_21-12_DEN_03-01.md). Dán nguyên văn vào phiên Claude Code mở ở `D:\AI_ANSER`, thay phần trong `<…>`. Cả ba prompt đều đọc [AGENTS.md](../../AGENTS.md) qua `CLAUDE.md`, nên không nhắc lại luật R1 đến R5.

---

## Prompt A: làm một thẻ

```text
Làm thẻ <P0-xx>, issue #<n>, theo docs/thuc-thi/PLAYBOOK_21-12_DEN_03-01.md.

1. Đọc issue #<n> và thẻ. Nếu thẻ thiếu XONG LÀ GÌ, VÙNG hoặc BẬC THANG thì viết bổ sung vào bình luận issue trước, rồi mới làm.
2. Kiểm trần: nếu đã có 3 PR của agent đang chờ duyệt thì dừng, báo tôi danh sách đó, không mở PR mới.
3. Tạo nhánh fix/<n>-<slug> hoặc feat/<n>-<slug> từ origin/feat/workflow-format-and-deterministic-core. Nếu đang có việc khác dở trên D:\AI_ANSER thì dùng worktree D:\anser-wt\<n>.
4. Đo trước khi sửa: chạy lệnh cho ra con số ĐÃ ĐO của thẻ, ghi SHA.
5. Sửa trong VÙNG của thẻ. Không sửa tệp nóng (§7.1); cần sửa thì dừng và đề xuất.
6. Chạy các bậc ở §8 mà thẻ yêu cầu, từng lệnh một. Ablate: gỡ bản sửa thì ít nhất một test mới phải đỏ; ghi lại.
7. Commit cục bộ. HỎI TÔI trước khi push hay mở PR.
8. Báo theo mẫu: số thật từng bậc; kết quả ablate; việc cố ý không làm; việc bị chặn và ai gỡ; trả lời bốn câu R1–R4 kèm chi phí VNĐ/tháng.

Không tự thử lại quá một lần. Lần hai trượt thì dừng và báo.
```

---

## Prompt B: duyệt một PR

```text
Duyệt PR #<n> của ANSER-Logistics/ANSER_AI_Logistics theo docs/thuc-thi/PLAYBOOK_21-12_DEN_03-01.md. Chỉ đọc và báo, chưa bình luận lên GitHub.

1. Base có phải feat/workflow-format-and-deterministic-core không. Có chạm tệp nóng (§7.1) hay repo khác không.
2. PR có nói XONG LÀ GÌ bằng một lệnh hay con số không. Số "đã đo" trong mô tả có lệnh và SHA đi kèm không; nếu không thì ghi là chưa kiểm.
3. Kéo nhánh về worktree tạm, chạy bậc 1 đến 4 ở §8 (thêm 5 và 6 nếu chạm schema hay chỗ nối Body). Dán kết quả thật.
4. Bốn câu R1–R4: model trả rác thì sổ sách có sai không; dữ liệu khách có đi đâu không; thêm bao nhiêu VNĐ/tháng; định nghĩa này có ở chỗ khác chưa.
5. Tìm cách phá: dữ liệu thiếu, dữ liệu bẩn, gọi đồng thời, khách A đọc dữ liệu khách B.
6. Kết luận một trong ba: gộp được / sửa rồi gộp (liệt kê từng chỗ, tệp:dòng) / không gộp (lý do).

Viết sẵn bình luận review để tôi đọc rồi mới đăng.
```

---

## Prompt C: tổng kết cuối ngày

```text
Tổng kết ngày <dd/mm> cho đợt docs/thuc-thi/PLAYBOOK_21-12_DEN_03-01.md. Chỉ đọc GitHub và repo, không sửa mã.

1. Chạy:
   gh pr list -R ANSER-Logistics/ANSER_AI_Logistics --state all --search "updated:>=<yyyy-mm-dd>" --limit 50
   gh issue list -R ANSER-Logistics/ANSER_AI_Logistics --state all --search "updated:>=<yyyy-mm-dd>" --limit 50
   gh pr list -R ANSER-Logistics/ANSER-logistics-body --state all --search "updated:>=<yyyy-mm-dd>" --limit 50
   git log --oneline origin/feat/workflow-format-and-deterministic-core --since="<yyyy-mm-dd> 00:00"
2. Với mỗi thẻ P0 ở §4: trạng thái thật (dựa trên PR, issue, commit), bằng chứng, việc đang chặn, bước kế tiếp. Không đổi trạng thái chỉ vì ai đó nói đã xong.
3. Cổng G0–G3: cổng nào đã đạt, cổng nào đang tới hạn mà chưa đạt.
4. Bảng điểm: mục nào có bằng chứng mới để cộng; mục nào phải ghi "chưa đo".
5. Danh sách quyết định còn chờ tôi (§11), cái nào gấp nhất cho ngày mai.
6. Đề xuất ba việc đầu tiên của ngày mai.

Trả lời dưới 250 chữ, mở đầu bằng việc tôi cần làm.
```
