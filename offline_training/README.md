# offline_training — pipeline fine-tune v3 (Qwen3-8B, logistics-first)

Viết lại 27/07/2026 theo 3 quyết định của chủ dự án:
**(1)** model gốc = `Qwen/Qwen3-8B` (ARCHITECTURE §5), **(2)** dữ liệu v2 cũ
khôi phục từ Drive vào [`v2_sources/`](v2_sources/), **(3)** dataset v3
**không có `<think>`** — các nhánh JSON chạy guided_json không cho phép think,
còn Qwen3 đã có thinking mode gốc bật/tắt được từng request.

Guided decoding đã gánh phần **cú pháp** (JSON sai schema là bất khả thi),
nên fine-tune v3 chỉ dạy **ngữ nghĩa**: "xe năm tấn"→`"5T"`, đổi "thứ 3 tuần
sau" ra ngày đúng, kỷ luật *thiếu-thì-null*, **kế thừa ngữ cảnh lượt trước**,
chọn node n8n hợp lý, và văn phong diễn giải số liệu do engine tính (P1 —
model không bao giờ tự tính).

Dữ liệu v2 khôi phục từ Drive nằm ở [`v2_sources/`](v2_sources/) — xem README
ở đó để biết file nào đi về nhánh nào.

## Trình tự chạy

| # | Script | Cần gì | Ra gì |
|---|---|---|---|
| 0 | *(tay)* copy 5 file v2 từ Drive vào `v2_sources/` | Drive | `train_retail_base`, `module_a_clean`, `module_b`, `module_c`, `module_d` |
| 1 | `make_extraction_seeds.py` | — | ground truth trích xuất (tất định, nhãn đúng tuyệt đối); **25% là cặp 2 lượt** dạy kế thừa ngữ cảnh |
| 2 | `reverse_generate.py` | `DEEPSEEK_API_KEY` | teacher viết tin nhắn cho ground truth có sẵn + verify tất định (lượt 2 bị loại nếu nhắc lại ngữ cảnh cũ) |
| 3 | `make_narration_pairs.py` | `DEEPSEEK_API_KEY` | 3 nhánh: diễn giải (`DATA`), giải thích xAI (`EXPLAIN`), báo cáo (`REPORT`) — **số từ engine thật**, teacher chỉ viết lời, chốt chặn "không bịa số" |
| 3b | `make_agent_traces.py` | `DEEPSEEK_API_KEY` | vòng agentic (`AGENT`): câu hỏi có đủ dữ kiện → **gọi tool thật** → trả lời; kèm ca thiếu dữ kiện phải HỎI LẠI |
| 4 | `make_n8n_pairs.py` | — | cặp yêu cầu→workflow từ 32 template Body + 4 logistics, lọc qua `validate_workflow()` |
| 5 | `build_dataset_v3.py` | — | `generated/train_v3.jsonl` + `eval_v3.jsonl` (gộp, lọc Make.com/think/secret, downsample v2) |
| 6 | `train_v3.py` | Colab GPU | LoRA r=32 trên Qwen3-8B — loss chỉ trên phần trả lời, eval theo epoch |
| 7 | `merge_and_quantize.py` | Colab GPU | gộp LoRA → AWQ 4-bit (calibration in-domain) → thư mục cho `TEXT_MODEL_ID` |
| 8 | `benchmark_v3.py` | Colab GPU + vllm | cổng chặn: extraction / n8n valid rate / không-bịa-số |

**Đo baseline trước khi tốn tiền API** (bước 1→4 không cần key, bước 8 chạy
được với model gốc): `python offline_training/benchmark_v3.py --model
Qwen/Qwen3-8B --no-gate`. Con số baseline quyết định fine-tune cần cứu bao
nhiêu điểm — và là mốc so sánh sau khi train.

### `--model` nhận ba dạng

`build_llm()` cũ chỉ nạp vLLM trong tiến trình, nên chỉ so được hai bộ weights
chạy cùng một runtime. Nay `benchmark_v3.py` đi qua `providers.py`:

| `--model` | Chạy ở đâu | `rang_buoc` ghi vào JSON |
|---|---|---|
| `Qwen/Qwen3-8B`, `<AWQ_DIR>` | vLLM trong tiến trình (**mặc định, hành vi cũ**) | `guided_json` |
| `openai:http://127.0.0.1:8001/v1#anser-v3` | endpoint tương thích OpenAI | `guided_json` |
| `anthropic:claude-opus-5` | API Anthropic | `structured_output` |

Năm hàm `score_*` không đổi — chúng là hàm thuần `(rows, outputs) -> dict`.
`compare_runs.py` cũng không đổi, và nay **cảnh báo khi hai lần chạy lệch
`rang_buoc`**: JSON bị ép bằng hai cơ chế khác nhau thì chênh lệch lẫn cả phần
do cơ chế, không thuần là năng lực model.

⚠️ **Dạng `anthropic:` gửi dữ liệu ra ngoài.** Theo R2 (AGENTS.md §2), chỉ được
chạy trên bộ đề **hoàn toàn hư cấu** (`generated/eval_*.jsonl` — sinh ngược nên tên
công ty, tuyến đường đều hư cấu; chủ dự án chốt 15/11/2026). Bộ đã ẩn danh qua
`sample_data/an_danh.py` KHÔNG đủ. Không bao giờ trên bản xuất MISA thật của khách.

Ba lần chạy rồi so từng cặp:

```bash
python offline_training/benchmark_v3.py --model Qwen/Qwen3-8B \
    --no-gate --json /content/qwen_base.json
python offline_training/benchmark_v3.py --model $AWQ_DIR \
    --json /content/qwen_tuned.json
python offline_training/benchmark_v3.py --model anthropic:claude-opus-5 \
    --no-gate --json /content/claude.json
python -m offline_training.compare_runs /content/qwen_tuned.json /content/claude.json
```

Mục `bang_luat` không đáng so giữa hai model: `score_planner` chạy
`tool_planner.plan_tools` — Python thuần, không có model trong đó, nên hai lần
chạy luôn ra kết quả giống hệt nhau.

Chi phí DeepSeek ước tính cho bước 2+3 (~800 call `deepseek-chat`, ~200
token/call): **dưới 1 USD**. Distill R1 đắt hơn chỉ dùng lại nếu cần thêm
data tư vấn — data tư vấn hiện lấy từ v2 convert lại.

## Quy tắc dữ liệu (bắt buộc)

- **P2**: seed gửi DeepSeek chỉ chứa dữ liệu **hư cấu hoặc công khai** (địa
  danh, tuyến đường). Tên nhà xe thật, bảng giá thật, biên thật của khách
  pilot **không bao giờ** được đưa vào seed/prompt gửi ra ngoài.
- **R2b**: `DEEPSEEK_API_KEY` chỉ nằm trong env / Colab Secrets.
  `build_dataset_v3.py` quét secret toàn bộ input — dính là dừng, không ghi file.
  5 file `v2_sources/` phải build pass (tức đã qua quét) **trước khi commit**.
- **P4**: system prompt / user format trong data lấy từ `src.core.prompts`
  và `workflow_schema` — không chép tay. Sửa prompt runtime = sinh lại dataset.
- **P1**: mọi con số trong data diễn giải phải truy ngược được về output engine
  (`narration_numbers_ok` chặn tự động).

## Ghi chú Colab

Từ 08/12/2026 đo và huấn luyện chạy trên pod: [RUNBOOK_RUNPOD.md](RUNBOOK_RUNPOD.md). Mục này là ghi chú cũ.

- `train_v3.py` tự nhận bf16 (L4/A100) hay fp16 (T4). Ghim version bằng
  `requirements_training.txt` — **đừng** cài bản mới nhất.
- `autoawq` cài riêng ở bước quantize (restart runtime nếu xung đột). Nếu
  autoawq không còn hỗ trợ kiến trúc mới, đường thay thế là `llm-compressor`
  (định dạng compressed-tensors — khi đó bỏ `quantization="awq"` trong
  `config.py` để vLLM tự nhận).
- Colab **chỉ** dùng cho train/quantize/benchmark — không phục vụ traffic
  thật (ARCHITECTURE §4.4).

## Tham chiếu pháp lý cũ (#187, 05/12/2026)

Báo cáo nghiên cứu pilot (repo tài liệu, riêng tư) ghi: NĐ 13/2023 hết hiệu lực từ 01/01/2026, hoá đơn điện tử nay theo
NĐ 254/2026 và TT 91/2026. Nguồn của báo cáo là trang sao chép thương mại, **chưa ai đối chiếu với văn bản chính thức hay
luật sư**, nên mọi chỗ dưới đây chỉ được gắn nhãn hoặc ghi chú, **không** viết điều khoản mới. Quét lại bằng
`git grep -nIE -e 13/2023 -e 123/2020 -e 78/2021 -- . ':!src/data'` (Body: không có chỗ nào ở `master`, đo 05/12/2026).

| Chỗ | Là gì | Quyết định |
|---|---|---|
| `src/core/prompts.py`, mọi `src/` trừ hai dòng bên dưới | Không có tham chiếu cũ | Giữ sạch: `tests/contracts/test_tham_chieu_phap_ly_cu.py` chặn thêm mới |
| `src/core/han_nghia_vu.py` (4 chỗ) | "NĐ 78/2021/NĐ-CP" là nghị định về **Quỹ phòng, chống thiên tai**, không phải TT 78/2021 về hoá đơn; bảng đã ghi văn bản thay thế `53/2026/NĐ-CP` và nhãn "T" (chưa kiểm) | Giữ |
| `src/core/retrieval_policy.py` (1 chỗ) | Ví dụ **định dạng** số hiệu trong chú thích, không khẳng định hiện hành | Giữ |
| `tests/` (3 chỗ) | Chuỗi đầu vào mẫu để thử bộ giữ số hiệu văn bản khi tra web | Giữ |
| `offline_training/hoa_don_luat.py` | Chú thích lịch sử "chế độ cũ lẫn mới (TT 78/2021 và TT 91/2026)" | Giữ |
| `offline_training/legal_miner.py` (4 chỗ) | Danh sách nguồn cào cho RAG, ưu tiên "high" cho NĐ 123/2020 và NĐ 13/2023 | **Gắn nhãn `[CHƯA KIỂM]`**, giữ mục, thêm khối giải thích |
| `.agents/agents.md` | Thiết lập v1 đã ghi **lỗi thời** | Giữ (không làm theo, xem AGENTS §4.2) |
| `src/core/hoa_don_dien_tu.py` (chú thích đầu tệp), và mô tả của PR Brain#311 | Gọi "Quyết định 1233/QĐ-CT (27/8/2026)" là chuẩn dữ liệu hiện hành; tìm công khai ngày 05/12/2026 **không thấy** văn bản mang số hiệu đó (xem bảng đối chiếu ở Brain#300) | **Gắn nhãn `[CHƯA KIỂM]`** trong chú thích, không sửa điều khoản; mô tả PR đã gộp thì không sửa |
| `seed_prompts.jsonl` (6 dòng) | Câu hỏi hạt giống kiểu v2 hỏi "theo NĐ 123/2020", "theo TT 78/2021", "NĐ 13/2023" | Giữ, **cần chủ dự án quyết** (xem dưới) |
| `v2_sources/train_final.jsonl` (42 mẫu: 119 lần "123/2020", 57 "78/2021", 12 "13/2023"), `distillation_v2_test.jsonl` (1 mẫu) | Mẫu huấn luyện v2 dạy mô hình trích các văn bản trên là hiện hành; `build_dataset_v3.py` vẫn đọc thư mục này | Giữ nguyên, **cần chủ dự án quyết** (xem dưới) |

**Cần quyết:** 43 mẫu v2 và 6 câu hạt giống có thể dạy mô hình trích văn bản đã bị thay. Gỡ hay giữ là quyết định về dữ liệu
huấn luyện (đổi là phải huấn luyện lại, tốn giờ Colab), và để thay bằng điều khoản đúng thì cần luật sư (AGENTS R1: không
để mô hình tự "biết luật"). Cho tới lúc đó, câu trả lời pháp lý của Brain đến từ kho tài liệu có nguồn (RAG, #34) và bảng
tất định có nhãn "chưa kiểm", không đến từ trí nhớ của mô hình.

## File cũ (giữ để tham khảo, KHÔNG chạy lại)

`training.py`, `day1_test_batch.py`, `day2_full_batch.py`, `merge_all.py`,
`train_v2.py`, `benchmark_integration.py` — pipeline v2 (Qwen2.5-7B, ép
`<think>`, loss trên cả prompt, đo hợp đồng JSON đã bỏ). Lý do thay thế ghi
trong docstring của `train_v3.py` và ARCHITECTURE §5.3. `seed_prompts.jsonl`
(400 seed retail) vẫn là input hợp lệ nếu cần distill thêm data tư vấn;
`validate_seeds.py` kiểm file đó trước khi gửi DeepSeek (chỉ đọc, an toàn để
chạy) — nhưng lệnh "tiếp theo" nó in ra là `training.py`, tức pipeline v2.
`legal_miner.py` (scrape pháp lý cho RAG) vẫn dùng. `vlm_invoice_prompt.py` thì
**không file nào import nó** (đo 12/11/2026); nó là bản prompt hoá đơn thứ ba, khác
cả `Prompts.INVOICE_SYSTEM` lẫn prompt inline trong `src/agents/vision.py` — gộp
cả ba về `prompts.py` là việc của GitHub #39.

## Công cụ đo và soát, chạy tay

Không file nào import chúng, và đó là bình thường: chúng chạy bằng
`python offline_training/<tên>.py`. Ghi ở đây để không ai tưởng chúng là code
chết (soát #21, 10/11/2026).

- `do_hinh_dang_tien.py` — đo hai luật phân loại con số của chốt neo số liệu
  (brain#42). Chỉ đọc. Còn sống cho tới khi `la_hinh_dang_tien` được bật hoặc
  bỏ hẳn.
- `do_router_dung_chung_embedder.py` — đo #85: router trên event loop và kho tri
  thức trên worker dùng chung một embedder, có ngoại lệ (`Already borrowed`) hay
  kết quả lệch không. Cần embedder thật (Colab). Mã thoát 0/1/2 = không thấy vấn
  đề / có vấn đề / không đo được. Logic của nó có test ở
  `tests/offline_training/test_do_router_dung_chung_embedder.py`.
- `do_lai_br33_colab.ipynb` — một phiên Colab cho #84 (BR-33: `Qwen3-8B-AWQ` so
  với `anser-v3-awq`, ctx 32768) và #85. Không train, không sinh dữ liệu.

`benchmark_v3.py` qua `providers.py` đọc `BENCH_MAX_MODEL_LEN` (mặc định 8192,
giữ số đo cũ). Đo ở ngữ cảnh production thì đặt `BENCH_MAX_MODEL_LEN=32768`.
