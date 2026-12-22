# Đo và huấn luyện trên pod RunPod

Từ 08/12/2026 mọi việc cần GPU chạy trên pod, thay Google Colab ([AGENTS.md §3.1b](../AGENTS.md)). Trang này nói cách chạy; ý nghĩa của các con số đo vẫn đọc ở [RUNBOOK.md](RUNBOOK.md).

> **Trang này dựng từ mã trong repo và tài liệu RunPod; chưa có ai chạy trọn nó trên pod.** Những chỗ vấp ở lần dùng pod đầu (08/12/2026, bình luận ở #315) đã sửa vào đây. Lệnh nào hỏng thì sửa trang này trong cùng PR với kết quả đo.

## 0. Ba luật trước khi bật máy

1. **Tiền.** Giờ GPU đo và huấn luyện tính vào trần GPU của tháng ([AGENTS.md R3](../AGENTS.md)). Ước số giờ trước khi chạy, ghi giờ đã dùng vào #315, xong thì **Terminate** pod. Ổ mạng vẫn tính tiền sau khi Terminate (khoảng 0,07 USD cho mỗi GB mỗi tháng theo [bảng giá RunPod](https://docs.runpod.io/storage/network-volumes), đọc 08/12/2026): 50 GB là khoảng 3,5 USD mỗi tháng.
2. **Dữ liệu (R2).** Chỉ đưa lên pod dữ liệu **hư cấu** và trọng số mô hình. Không tệp khách, kể cả bản đã ẩn danh.
3. **Khoá (R2b).** Không đặt khoá API vào ảnh container, template, ổ mạng hay tệp trong repo.

## 1. Tạo pod

| Mục | Chọn | Vì sao |
|---|---|---|
| Loại | **Secure Cloud** | Ổ mạng chỉ có ở Secure Cloud |
| GPU | một GPU **24 GB** | Bằng trần production (một L4 24 GB); số đo trên máy lớn hơn không dùng được |
| Ổ mạng | gắn **ngay lúc tạo**, nằm ở `/workspace` | Không gắn thêm được vào pod đã tạo |
| Dung lượng ổ mạng | 50 GB để đo, 100 GB nếu huấn luyện (ước, chưa đo) | Mô hình gốc và bản gộp mỗi cái khoảng 16 GB |
| Đĩa container | từ 40 GB (ước, chưa đo) | torch và vLLM cài ở đây |
| Ảnh | template PyTorch của RunPod, Python 3.10 đến 3.13 | |

Ba điều đã gặp ngày 08/12/2026:

- **Cổng bị chiếm.** nginx của template giữ sẵn 8001, 9091, 7861, 8081, 7270 và 3001. vLLM bật ở 8001 chết với `Address already in use`, trong khi nginx vẫn trả lời `/health` nên tưởng đã lên. Trên pod dùng **18001** (và 18002 cho server thứ hai), kể cả khi chép lệnh từ [RUNBOOK.md](RUNBOOK.md).
- **Jupyter Lab (cổng 8888) mở ra internet qua proxy của RunPod.** Không dùng thì bỏ 8888 khỏi *Expose HTTP Ports* lúc tạo pod. Bắt buộc tắt trước khi pod có bất kỳ dữ liệu thật nào.
- **Pod không gắn ổ mạng** thì Terminate là mất venv và trọng số; dựng lại mất 30 đến 40 phút, tính cả chép trọng số. A5000 Secure có lúc hết hàng; phương án dự phòng là 3090.

## 2. Mã và thư viện (mỗi pod mới)

```bash
cd /workspace
git clone -b feat/workflow-format-and-deterministic-core https://github.com/ANSER-Logistics/ANSER_AI_Logistics.git ANSER_AI 2>/dev/null || git -C ANSER_AI pull --ff-only
python -m venv /root/venv && source /root/venv/bin/activate     # đĩa container: nhanh, mất khi Terminate
pip install -r ANSER_AI/requirements-gpu.txt "vllm==0.11.2" "transformers<5"
export HF_HOME=/workspace/hf ANSER_GENERATED_DIR=/workspace/generated
cd ANSER_AI
```

`vllm==0.11.2` là bản của `deploy/docker-compose.yml`. Ghi `git rev-parse --short HEAD` vào kết quả đo.

## 3. Chép trọng số và tập đo sang ổ mạng (một lần)

Chúng đang ở Google Drive của chủ dự án (`ANSER_AI_Logistics/`). Chỉ chép đúng những thứ cần:

- thư mục mô hình cần đo (`anser-v5-awq`, thêm `anser-v3-awq` nếu so);
- ba tập đo hư cấu: `generated/eval_extraction.jsonl`, `eval_narration.jsonl`, `eval_agent.jsonl`. Tập thứ tư (`eval_n8n.jsonl`) lấy từ repo, không lấy bản trên Drive.

Cách chép bằng [`runpodctl send` / `receive`](https://docs.runpod.io/runpodctl/transfer-files) (`runpodctl` có sẵn trên pod). Một notebook Colab **miễn phí, không GPU** đọc được Drive nên không cần giữ Colab Pro:

```python
# Colab
from google.colab import drive; drive.mount("/content/drive")
!wget -q https://github.com/runpod/runpodctl/releases/latest/download/runpodctl-linux-amd64 -O /content/runpodctl && chmod +x /content/runpodctl
%cd /content/drive/MyDrive/ANSER_AI_Logistics
!tar -cf /content/anser.tar anser-v5-awq generated/eval_extraction.jsonl generated/eval_narration.jsonl generated/eval_agent.jsonl
!sha256sum /content/anser.tar
%cd /content
!./runpodctl send anser.tar          # in ra một mã dùng một lần
```

```bash
# Pod
cd /workspace && runpodctl receive <mã>
sha256sum anser.tar                  # phải khớp
tar -xf anser.tar && rm anser.tar
cp ANSER_AI/offline_training/generated/eval_n8n.jsonl generated/
```

## 4. Chạy cổng đo bốn tập, lặp năm lần (#199)

Một server vLLM, đo qua HTTP đúng như production. Cờ ngữ cảnh và phần GPU giống [RUNBOOK.md §6.4](RUNBOOK.md) (mô hình một mình trên một GPU).

```bash
TEN=anser-v5     # mô hình đang đo
nohup vllm serve /workspace/$TEN-awq --served-model-name=$TEN --max-model-len=32768 \
    --gpu-memory-utilization=0.62 --port=18001 --disable-log-requests > /workspace/vllm_$TEN.log 2>&1 &
# Chờ đúng TÊN MÔ HÌNH, không chờ /health: tiến trình khác giữ cổng cũng trả 200. Server chết thì in cuối nhật ký.
until curl -sf localhost:18001/v1/models | grep -q "\"$TEN\""; do
  pgrep -f "vllm serve" > /dev/null || { tail -30 /workspace/vllm_$TEN.log; break; }
  sleep 5
done

KQ=/workspace/kq_199/$TEN && mkdir -p $KQ
for i in 1 2 3 4 5; do
  python offline_training/benchmark_v3.py --model "openai:http://127.0.0.1:18001/v1#$TEN" \
      --doi-du-tap-do --thu-lai-n8n --json $KQ/lan$i.json --tho $KQ/lan$i.jsonl > $KQ/lan$i.log 2>&1
  echo "lần $i: mã thoát $?"          # 0 đạt, 1 dưới ngưỡng, 2 thiếu tập đo
done

python -m offline_training.bang_nhieu_lan_chay \
    --lan l1=$KQ/lan1.json --lan l2=$KQ/lan2.json --lan l3=$KQ/lan3.json \
    --lan l4=$KQ/lan4.json --lan l5=$KQ/lan5.json | tee $KQ/bang.txt
```

Bảng in cho từng lớp: điểm từng lần và dòng **"Đúng ở MỌI 5 lần chạy"** (đó là pass^5). Thêm `--sau-thu-lai` để tính nhánh n8n sau một lần thử lại như `/chat`.

**Mô hình nào.** #199 đo `anser-v5`, bản pilot một GPU sẽ phục vụ (#176). Còn giờ thì đo thêm `anser-v3` để so: tắt server (`pkill -f "vllm serve"`), chép thêm `anser-v3-awq` (mục 3), đổi `TEN`, chạy lại.

## 5. Huấn luyện, gộp, lượng tử hoá

Trình tự và ngưỡng như [RUNBOOK.md](RUNBOOK.md); chỉ đường dẫn khác. Tập huấn luyện (`train_v3.jsonl`, `eval_v3.jsonl`) chép vào `/workspace/generated` theo mục 3.

```bash
python -m venv --system-site-packages /root/venv-train && source /root/venv-train/bin/activate   # dùng torch của template
pip install -r offline_training/requirements_training.txt
export HF_HOME=/workspace/hf ANSER_GENERATED_DIR=/workspace/generated
export OUT_DIR=/workspace/ckpt/out LORA_DIR=/workspace/ckpt/lora MERGED_DIR=/workspace/ckpt/merged AWQ_DIR=/workspace/ckpt/awq

EPOCHS=0.05 python offline_training/train_v3.py      # chạy thử vài phút trước: bắt OOM sớm
python offline_training/train_v3.py
python offline_training/merge_and_quantize.py --stage merge
pip install autoawq==0.2.9
python offline_training/merge_and_quantize.py --stage quant
```

Đặt đủ bốn biến đường dẫn: mặc định của các script còn trỏ vào `/content`, mất khi Terminate. Đổi tên thư mục theo phiên bản đang huấn luyện để không đè bản cũ.

## 6. Bật Brain trên pod (cho phép đo đầu cuối, [RUNBOOK.md §11](RUNBOOK.md))

Với server vLLM của mục 4 đang chạy:

```bash
export ENV=SERVER VLLM_BASE_URL=http://127.0.0.1:18001/v1 VLLM_MODEL=$TEN
export API_AUTH_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(32))")   # token tạm của phiên, không ghi tệp
export BRAIN_URL=http://127.0.0.1:8000 BRAIN_API_TOKEN=$API_AUTH_TOKEN AI_METRICS_PATH=/workspace/ai_metrics.jsonl
export OMP_NUM_THREADS=8 KB_RERANKER_MAX_LENGTH=384   # chạy thẳng uvicorn nên không có giá trị của compose; số luồng = số lõi được cấp (cat /sys/fs/cgroup/cpu.max)
nohup uvicorn src.api.main:app --host 127.0.0.1 --port 8000 > /workspace/brain.log 2>&1 &
# Chờ `degraded: false`, không chờ 200: Brain trả 200 ngay cả khi máy chủ mô hình chưa sẵn sàng, đo lúc đó là đo lỗi khởi động (#337, #373).
for i in $(seq 200); do curl -sf localhost:8000/health | grep -q '"degraded": *false' && break; sleep 3; done
curl -s localhost:8000/health; echo     # quá 10 phút vẫn degraded thì xem dòng này và /workspace/brain.log trước khi đo
python offline_training/chay_that_dau_cuoi.py --json /workspace/ket_qua_chay_that.json
```

Không cần mở cổng ra ngoài hay đường hầm. `bat_lai_brain.py`, `demo_colab.py` và hai notebook viết cho Colab: **đừng chạy trên pod**.

## 7. Khoá API (chỉ khi sinh dữ liệu hoặc đo mốc tham chiếu)

Mục 4 và 6 **không cần khoá nào**. Khi cần `DEEPSEEK_API_KEY` hay `ANTHROPIC_API_KEY`, gõ vào phiên, không hiện ra màn hình, không vào lịch sử lệnh:

```bash
read -rs DEEPSEEK_API_KEY && export DEEPSEEK_API_KEY
```

**Không dùng tính năng Secrets của RunPod** (08/12/2026): đó là đổi cách quản lý bí mật, muốn đổi phải hỏi chủ dự án trước (R2b).

## 8. Xong việc

```bash
cd /workspace && tar -cf kq.tar kq_199 && runpodctl send kq.tar     # nhận trên máy bạn: runpodctl receive <mã>
```

Rồi **Terminate** pod (Stop vẫn tính tiền đĩa). Ghi số giờ GPU vào #315; ghi GPU, commit và bảng vào issue của việc đo.
