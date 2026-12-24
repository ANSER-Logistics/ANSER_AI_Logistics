# Vận hành Brain trên máy thuê — Giai đoạn 1b

> **Đây là blocker cứng của cả dự án.** Colab **cấm** phục vụ traffic (ToS), nên
> tới lúc này Brain chưa có chỗ nào chạy được thật. Không có mục này thì không
> tích hợp được với Body, không đo được gì, không pilot được.

---

## 1. Vấn đề đang sửa

Brain gọi model theo kiểu này ([engine.py:190](../src/core/engine.py#L190)):

```python
outputs = self.llm.generate([prompt], params)
return await loop.run_in_executor(None, _blocking_generate)
```

Ba lỗi chồng lên nhau, và chúng cùng nhau tạo ra đúng hiện tượng *"quá tải rồi treo"*:

| # | Lỗi | Hậu quả |
|---|---|---|
| 1 | `vllm.LLM` là API **chạy lô ngoại tuyến**, gọi với **một** prompt | **Continuous batching bị vô hiệu hoá hoàn toàn** — tính năng đắt giá nhất của vLLM đang không chạy |
| 2 | `run_in_executor(None, …)` dùng thread pool mặc định (~32 luồng) | Tới 32 lệnh `.generate()` chồng lên nhau trên **cùng một** đối tượng LLM |
| 3 | Không có giới hạn đồng thời nào | Tải tăng thì **mọi** request cùng chậm dần đều tới lúc hết giờ |

Điểm 1 quan trọng nhất: **nguyên nhân "quá tải" không phải model yếu**, mà là vLLM
đang chạy sai chế độ.

## 2. Kiến trúc sau khi sửa

```
                     ┌──────────────┐
        ┌───────────▶│  vllm-text   │  GPU ~62%   Qwen3-8B AWQ    :8001
┌───────┴─────┐ HTTP └──────────────┘
│    brain    │      ┌──────────────┐
│  CPU thuần  │─────▶│ vllm-vision  │  GPU ~25%   Qwen3-VL-2B     :8002
└───────┬─────┘      └──────────────┘
        │            ┌──────────────┐
        └───────────▶│    redis     │  trạng thái tác vụ nền
                     └──────────────┘
        ▲
        │ cloudflared (tunnel ra Internet, không mở cổng nào)
```

**Brain không cần GPU.** Mọi phần nặng nằm sau HTTP; còn lại là FastAPI + các
engine tất định (pricing, reporting, inventory, calibration) — toàn số học thuần.
Hệ quả thực tế:

- image Brain ~1GB thay vì ~8GB, build và restart tính bằng giây
- sửa một dòng code nghiệp vụ **không** phải nạp lại 6GB weights
- vLLM sập thì `/health` và `/tools/*` vẫn sống

Cái mất: một chặng mạng nội bộ (~1ms), không đáng kể so với hàng trăm ms sinh token.

## 3. Dựng lên

```bash
# Chép model đã quantize từ Drive xuống máy thuê. Pilot một GPU (#273): text là anser-v5
# (KHÔNG phải v3: compose phục vụ tên `anser-v5`, chạy trọng số v3 dưới tên đó thì /health vẫn
# xanh mà bóc yêu cầu chỉ 62/98 thay vì 91/98, #176). Đường dẫn Drive theo nơi Thành lưu (#176).
mkdir -p deploy/models
rclone copy drive:ANSER_AI_Logistics/anser-v5-awq deploy/models/anser-v5-awq   # TEXT_MODEL_DIR=anser-v5-awq
# Vision 7B GPTQ W4A16 tự lượng tử hoá (#189): thư mục sạch và MANIFEST.sha256 ở #271 (RUNBOOK §8).
# Đặt vào deploy/models/<thư mục> rồi VISION_MODEL_ID=/models/<thư mục> trong .env.

# Workflow n8n THẬT của Body -> deploy/n8n-body/ (chỉ đọc repo Body, #20).
# Thiếu bước này Brain vẫn chạy, nhưng sinh workflow theo catalog dự phòng.
python offline_training/dong_bo_n8n_body.py tai
python offline_training/dong_bo_n8n_body.py kiem --thu-muc deploy/n8n-body   # mã thoát 1 = lệch

cd deploy
cp .env.example .env && nano .env          # điền API_TOKEN + CLOUDFLARE_TUNNEL_TOKEN
docker compose up -d

# Nạp 6GB weights mất 3-5 phút. Theo dõi:
docker compose logs -f vllm-text
curl -s localhost:8000/health | jq
```

Bật thêm VLM (Giai đoạn 3b):

```bash
docker compose --profile vision up -d
```

## 4. Điều tiết tải

`ConcurrencyGuard` ([serving.py](../src/core/serving.py)) có ba tham số, trả lời ba
câu hỏi khác nhau:

| Tham số | Câu hỏi | Mặc định |
|---|---|---|
| `max_concurrent` | Bao nhiêu request được chạm GPU cùng lúc | 4 |
| `max_queue` | Bao nhiêu request được phép **đứng chờ** | 16 |
| `wait_timeout_s` | Chờ tối đa bao lâu rồi bỏ cuộc | 20 |

Vượt trần hàng đợi → **503 kèm `Retry-After`** ngay lập tức, không nhận vào rồi để đó.

> **Từ chối nhanh là lựa chọn có ý thức, không phải thiếu sót.** Client đã chờ 60
> giây thì thường đã bỏ đi — phục vụ nó lúc đó là lấy mất GPU của một request còn
> đang có người ngồi đợi. Hàng đợi không trần thì hệ thống *trông vẫn sống* mà
> thực chất không ai nhận được gì; đó là kiểu hỏng tệ nhất vì không ai báo động.

## 5. Đo trước, chỉnh sau

**`max_concurrent=4` là điểm khởi đầu thận trọng, KHÔNG phải con số đã đo.** Số
đúng phụ thuộc KV-cache còn trống, mà cái đó phụ thuộc độ dài prompt thực tế.

```bash
# Prompt dài thật, không phải "hello"
hey -n 200 -c 8 -m POST \
    -H "X-API-Token: $API_TOKEN" -H "Content-Type: application/json" \
    -d @prompt_that.json \
    http://localhost:8000/chat

curl -s localhost:8000/health | jq .load.text
```

Đọc kết quả:

| Quan sát | Nghĩa là | Làm gì |
|---|---|---|
| `rejected_total` > 0 mà `peak_in_flight` < `max_concurrent` | Nghẽn ở nơi khác, không phải GPU | Xem log vLLM, kiểm tra `max_model_len` |
| `peak_queued` chạm trần `max_queue` liên tục | Đang thiếu công suất thật | Tăng `max_concurrent`, theo dõi p95 |
| p95 tăng vọt khi tăng `max_concurrent` | Đã vượt sức KV-cache | Hạ lại; đây là trần thật của máy |
| `avg_wait_seconds` cao mà `in_flight` thấp | Từng request quá chậm | Vấn đề ở model/độ dài, không phải đồng thời |

**Cổng ra Giai đoạn 1b:** `p95 ≤ 5s` ở mức đồng thời mục tiêu, và máy dựng lại
được từ số không bằng **một lệnh**.

## 6. Cloudflare Tunnel

Cần: tên miền đã trỏ nameserver về Cloudflare.

1. Zero Trust → Networks → Tunnels → **Create a tunnel** (loại `Cloudflared`)
2. Copy token → `CLOUDFLARE_TUNNEL_TOKEN` trong `.env`
3. Public Hostname: `brain.tenmien.com` → `http://brain:8000`
4. Zero Trust → Access → Application: chỉ cho phép IP của Body

Vì sao tunnel thay vì mở cổng: máy thuê theo giờ **không có IP tĩnh**, và mở
cổng thẳng nghĩa là tự lo tường lửa + chứng chỉ TLS + gia hạn. Tunnel gọi ra
ngoài nên **không cổng nào mở vào**.

## 7. Vấn đề còn lại, đã biết

| Việc | Vì sao chưa làm | Chặn cái gì |
|---|---|---|

Đã sửa ngày 10/11/2026 (issue #17), bỏ khỏi bảng: Dockerfile cài cả `vllm` +
torch CUDA. Nay `requirements.txt` chỉ còn phần CPU, phần GPU tách sang
`requirements-gpu.txt`; wheel tải về khi build giảm 5,31 GB -> 0,43 GB (đo
bằng pip dry-run, chưa phải `docker images`).

Từ 09/12/2026 (#197) ảnh cài theo `requirements.lock`. Đổi `requirements.txt` thì
sinh lại tệp khoá bằng lệnh ghi ở hai dòng đầu của nó.

Đã sửa ngày 26/10/2026 (BR-03), bỏ khỏi bảng: Brain nay gọi `vllm-text` qua
`VLLMServerClient` khi có `VLLM_BASE_URL`; `max_model_len` mặc định 8192 từ
15/08; `TEXT_MODEL_ID` không còn mặc định trỏ vào model v2, thiếu biến khi nạp
trong tiến trình là báo lỗi ngay. Bằng chứng trên GPU thật thuộc BR-04.

Đã sửa ngày 09/11/2026 (#15), bỏ khỏi bảng: `TASK_REGISTRY` dùng Redis khi có
`REDIS_URL` (compose đã đặt), TTL 24 giờ (`TASK_TTL_S`). Nâng `--workers` trong
Dockerfile được, với điều kiện `/health` báo `task_registry.backend: "redis"` và
`redis_loi: false`. Redis lỗi thì registry lùi về RAM và `/health` báo `degraded`
— đúng với một worker, sai với nhiều worker.

Đã sửa ngày 09/11/2026 (#14), bỏ khỏi bảng: Brain có client HTTP cho
`vllm-vision`. Bật vision: đặt `VLLM_VISION_BASE_URL=http://vllm-vision:8002`
trong `.env` VÀ chạy `docker compose --profile vision up -d`; `/health` phải báo
`vision_backend: "server"` và `vllm_vision_server.ok: true`. Để trống biến đó
(mặc định) thì vision tắt có tuyên bố như trước.

Đã sửa ngày 17/11/2026 (#35), bỏ khỏi bảng: `vllm-text` ghim `v0.8.5` và ép
`--quantization=awq`, lệch với mọi phép đo (vLLM 0.10.2–0.11.2, tự nhận lượng tử
hoá). Nay cả hai container dùng `vllm/vllm-openai:v0.11.2`, và `--quantization` /
`--dtype` chỉ thêm khi đặt `TEXT_QUANTIZATION` / `TEXT_DTYPE` trong `.env` (mặc
định rỗng — vLLM tự nhận từ `config.json`, chọn nhân `awq_marlin`).
`tests/contracts/test_deploy_config.py` khoá cả hai điều. **Chưa chạy trên GPU**: cần
`docker compose up` rồi `/health` trả `vllm_server.ok: true` với model AWQ.

## 8. Sao lưu Redis và khôi phục (#204)

Redis giữ trạng thái tác vụ nền. Service `sao-luu-redis` chụp một bản RDB vào
đầu mỗi giờ, lưu vào volume `redis-sao-luu`:

| Thư mục | Giữ | Đổi bằng |
|---|---|---|
| `/sao-luu/gio/redis-<UTC>.rdb` | 24 bản mới nhất | `SAO_LUU_GIU_GIO` trong `environment` của service |
| `/sao-luu/ngay/redis-<ngày UTC>.rdb` | 7 bản (bản đầu tiên của mỗi ngày) | `SAO_LUU_GIU_NGAY` |

Mỗi bản có tệp `.json` đi kèm, ghi số khoá ngay trước lúc chụp và mã sha256.
Healthcheck của service chuyển đỏ khi bản mới nhất đã cũ hơn 2 giờ:
`docker compose ps` phải thấy `sao-luu-redis` ở trạng thái `healthy`.

**Chưa có:** bản sao mã hoá gửi ra ngoài máy mỗi ngày. Việc này cần chủ dự án
chọn khoá mã hoá và nơi lưu (R2b, R3). Trong lúc chờ, mất máy thuê là mất luôn
các bản sao lưu.

```bash
# Chụp ngay một bản, không chờ tới đầu giờ
docker compose exec sao-luu-redis python offline_training/sao_luu_redis.py chup

# Kiểm một bản: nạp vào Redis tạm (chỉ nghe 127.0.0.1), đếm khoá, so với số ghi lúc chụp
docker compose cp sao-luu-redis:/sao-luu/ngay ./sao-luu-ngay
python offline_training/sao_luu_redis.py kiem-ban --ban ./sao-luu-ngay/redis-<ngày>.rdb

# Diễn tập đầu cuối trên dữ liệu hư cấu (cần Docker): mã thoát 0 = số khoá khớp 100% trong 30 phút
python offline_training/sao_luu_redis.py dien-tap
```

Khôi phục thật, khi Redis mất dữ liệu:

```bash
docker compose stop brain sao-luu-redis redis
# Chép bản muốn khôi phục thành dump.rdb của volume redis-data
docker run --rm -v deploy_redis-data:/data -v deploy_redis-sao-luu:/sao-luu:ro redis:7-alpine \
    sh -c 'cp /sao-luu/gio/redis-<UTC>.rdb /data/dump.rdb && chown redis:redis /data/dump.rdb'
docker compose up -d redis
docker compose exec redis redis-cli DBSIZE   # so với so_khoa_truoc_bgsave trong tệp .json cùng tên
docker compose up -d
```

Tên volume có tiền tố là tên project compose (mặc định là tên thư mục,
`deploy`): kiểm bằng `docker volume ls`.

**Chưa chạy trên máy thuê.** Lần đầu `docker compose up` (#273) phải kiểm
service này: user `anser` của image đọc được `/redis-data/dump.rdb` (tệp do
Redis ghi), và sau một giờ có tệp trong `/sao-luu/gio/`.

## 9. Chạy trên pod RunPod, một container (#325)

Pod RunPod không chạy `docker compose` (#315, chốt 05/12/2026: hướng B). Trên pod, Brain, hai server vLLM và
Redis chạy trong **một container**, dựng từ [`Dockerfile.pod`](Dockerfile.pod). Trình khởi động
[`offline_training/chay_pod.py`](../offline_training/chay_pod.py) thay compose: nó **đọc chính
`docker-compose.yml`** (lệnh, biến, volume, healthcheck, thứ tự bật) và `Dockerfile` (lệnh chạy Brain), rồi
chạy mỗi service thành một tiến trình. Không có bản số thứ hai: sửa `0.43`/`14336` trong compose là pod đổi
theo; thêm biến cho `brain` trong compose là pod nhận biến đó (R4).

Compose dịch sang một container như sau:

| Compose | Trên pod |
|---|---|
| Mạng giữa các container (`http://vllm-text:8001`) | Chung một máy: `://<tên service>:` đổi thành `://127.0.0.1:`, vẫn qua `kiem_url_noi_bo` |
| Volume có tên (`redis-data`, `vector-db`...) | Thư mục `<--du-lieu>/<tên>` trên ổ mạng, nối vào đích bằng liên kết tượng trưng |
| Bind (`${MODELS_DIR}:/models:ro`) | Liên kết `/models -> MODELS_DIR`. **`:ro` không được ép** |
| `depends_on: service_healthy` | Chờ healthcheck đạt rồi mới bật service sau |
| `restart: unless-stopped` | Tiến trình chết thì bật lại, chờ giãn dần 1, 2, 4... tới 60 giây |
| `ports`, `shm_size`, `deploy.resources` | Bỏ qua |
| `tunnel` | Không chạy (`--bo tunnel`): RunPod có proxy HTTP riêng cho cổng 8000 |

### 9.1. Dựng ảnh (một lần mỗi phiên bản mã)

**Thường không cần dựng tay.** Workflow [`.github/workflows/anh-pod.yml`](../.github/workflows/anh-pod.yml) dựng ảnh
mỗi khi mã liên quan đổi trên nhánh `feat/325-pod-mot-container`, nhánh tích hợp và `main`. Nó kiểm ảnh trước khi đẩy:
torch bản CPU, không có `.env`, `HOME` của `anser`, chặn biến `RUNPOD_*`, `ke-hoach` chạy được. Sau đó nó đẩy
`ghcr.io/anser-logistics/anser-brain-pod:<SHA 7 ký tự>`, không có thẻ `latest`. Tên ảnh và kích thước nằm ở phần
Summary của lượt chạy. Registry là GHCR, chế độ công khai (người làm #374 chọn, 24/12/2026).

Dựng tay thì ảnh nền vLLM giải nén ra khoảng 20 GB; cần chừng 30 GB trống ở ổ chứa dữ liệu Docker. Cần một máy có Docker, **build từ bản clone sạch** (`COPY src/` chép cả `src/data/` của máy build, R2). Bản
vLLM lấy từ compose, không ghi tay:

```bash
docker build -f deploy/Dockerfile.pod \
  --build-arg VLLM_IMAGE=$(python offline_training/chay_pod.py anh-vllm) \
  -t <registry>/anser-pod:<commit> .
docker push <registry>/anser-pod:<commit>
```

Chọn registry (GHCR, Docker Hub...) và chế độ công khai hay riêng tư là việc của chủ dự án. Ảnh không chứa
khoá hay trọng số; nó chứa mã của repo này (đã công khai).

### 9.2. Chuẩn bị ổ mạng của pod (một lần)

Ổ mạng gắn ở `/workspace` (còn lại sau khi tắt bật pod). Bố cục mặc định, khớp `CMD` của `Dockerfile.pod`:

```
/workspace/models/<thư mục text anser-v5>/            # trọng số, không nằm trong ảnh
/workspace/models/<thư mục vision GPTQ>/MANIFEST.sha256  # bắt buộc, #271
/workspace/anser/.env                                  # chép từ deploy/.env.example rồi điền
/workspace/anser/<volume>/                             # trình khởi động tự tạo
```

Trong `/workspace/anser/.env`, ngoài các biến như khi chạy compose:

```
MODELS_DIR=/workspace/models
TEXT_MODEL_DIR=<TÊN thư mục text, không phải đường dẫn: anser-v5-awq, không phải /workspace/models/anser-v5-awq>
VISION_MODEL_ID=/models/<thư mục vision GPTQ>
VLLM_VISION_BASE_URL=http://vllm-vision:8002
N8N_TEMPLATES_DIR=/workspace/anser/n8n-body   # chép deploy/n8n-body/ của máy dev lên đây
```

`N8N_TEMPLATES_DIR` phải đặt: compose gắn `./n8n-body` (thư mục cạnh compose trên máy dev), còn trên pod thư mục cạnh
compose nằm trong ảnh và rỗng (`.dockerignore` loại nó), nên Brain lặng lẽ dùng danh mục dựng sẵn.

`.env` nằm trên ổ mạng, không trong ảnh và không trong biến môi trường của mẫu pod (R2b). Không thêm biến bí
mật nào ngoài những biến `.env.example` đã có.

Mẫu pod (template): ảnh vừa đẩy; mở **chỉ cổng HTTP 8000** (Brain kiểm `API_AUTH_TOKEN`). Không mở 8001, 8002,
6379: vLLM và Redis không có xác thực.

### 9.3. Bật, tắt, bật lại

- **Bật:** Start pod. Trình khởi động là tiến trình chính của container. Nó kiểm `MANIFEST.sha256` của vision
  (băm cả thư mục; thời gian chưa đo), tạo liên kết volume, rồi bật `vllm-text` và `redis` ngay; chờ text
  khoẻ rồi bật `vllm-vision` và `brain`; chờ Redis khoẻ rồi bật `sao-luu-redis`. `brain` không chờ vision:
  trong lúc vision còn nạp, `/health` báo `degraded`. Log của mỗi service có tiền tố `[tên]` trong log của pod.
  Chờ khoẻ có hạn như compose: hỏng trong `start_period` không tính, sau đó hỏng `retries` lần liền là
  unhealthy; trình khởi động báo `LỖI`, tắt hết và thoát mã 1 (với `vllm-text`: khoảng 300 + 5 × 15 giây).
  `brain` chạy bằng `anser` với `HOME=/home/anser`, gid của `anser`, không nhóm phụ, như `USER` của Docker.
- **Tắt:** Stop pod. `tini` (PID 1) chuyển SIGTERM cho trình khởi động; nó thức dậy ngay (kể cả khi đang chờ khoẻ
  hay chờ bật lại), gửi SIGTERM cho **mọi** service cùng lúc, chờ chung tối đa 8 giây rồi giết phần còn lại: Docker
  chỉ chờ container 10 giây. Mỗi service chạy trong nhóm tiến trình riêng và lệnh tắt gửi cho **cả nhóm**: vLLM tách tiến
  trình EngineCore giữ VRAM, chỉ tắt tiến trình cha thì EngineCore có thể sống sót. Service chết rồi được bật lại
  cũng vậy: phần còn lại của nhóm bị dọn trước khi bật, để lần bật lại không thiếu bộ nhớ GPU.
- **Service `restart: no` chết trong lúc service khác đang chờ nó khoẻ:** trình khởi động báo lỗi, tắt hết và thoát
  mã 1, thay vì chờ mãi. (Hiện không service nào như vậy.)
- **Bật lại:** Start pod lần nữa. Volume và trọng số còn trên ổ mạng. Mục tiêu của #325: `/health` ok trong
  10 phút kể từ lúc bấm Start.
- **Xem trước kế hoạch mà không bật gì** (trong terminal của pod hay trên máy có Python):

  ```bash
  /opt/brain/bin/python offline_training/chay_pod.py ke-hoach --env-file /workspace/anser/.env \
    --du-lieu /workspace/anser --profile vision --bo tunnel --brain-venv /opt/brain
  ```

  Lệnh này in lệnh, thư mục, volume và **tên** biến của từng service, không in giá trị biến. Lệnh và đường dẫn volume
  thì in **sau khi đã thay biến** (ví dụ `/models/anser-v5-awq`): hiện không giá trị nào trong đó là bí mật, nhưng đừng
  đưa bí mật vào `command:` hay đường dẫn volume của compose.

Lỗi cấu hình (thiếu `API_TOKEN`, manifest lệch, thư mục đích đã có dữ liệu...) làm trình khởi động thoát mã 2
**trước khi bật bất kỳ gì**, kèm một dòng `LỖI CẤU HÌNH` nói rõ chỗ hỏng.

### 9.4. Đo khi chạy lần đầu (#325, Thành)

- Thời gian khởi động nguội: từ lúc Start pod tới khi `curl -fsS http://localhost:8000/health` trả `ok`.
- VRAM đỉnh: `nvidia-smi --query-gpu=memory.used,memory.total --format=csv -l 5` trong lúc chạy
  `chay_that_dau_cuoi.py`; so với 88,4% đo trên L4 (#124).

### 9.5. Khác compose, đã biết

| Khác | Hệ quả |
|---|---|
| Redis là bản 6 của apt Ubuntu, compose dùng `redis:7-alpine` | Brain chỉ dùng `GET`/`SET EX`, chạy được trên cả hai. Bản RDB của pod kiểm được bằng `sao_luu_redis.py kiem-ban` (Redis 7 đọc được bản 6), nhưng bản chụp từ compose (Redis 7) **không** nạp vào Redis của pod được |
| `:ro` không ép | Brain về lý thuyết ghi được vào `/models`. Brain không ghi ở đó; vLLM chạy bằng root |
| Không có healthcheck của Docker | Service sống mà không khoẻ thì không bị bật lại (compose cũng không bật lại), chỉ thấy qua `/health` |
| `TEXT_MODEL_DIR` đường dẫn tuyệt đối | Thành `/models//...`; trình khởi động báo `LỖI CẤU HÌNH` và không bật gì. Compose cũng hỏng như vậy, chỉ là báo muộn hơn (lúc vLLM nạp) |
| Môi trường của máy chủ | Container của compose không thấy biến của máy chủ. Trên pod, trình khởi động truyền biến của ảnh (CUDA, `VLLM_*`...) nhưng chặn `RUNPOD_*`, `PUBLIC_KEY`, `JUPYTER_*` và mọi tên chứa KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL, trừ khi compose khai cho service đó |
| `.env` | Đọc như dotenv của compose cho các dạng thường gặp (`K=v`, `K='v' # chú thích`, `export K=v`). Chuỗi thoát trong nháy kép (`\n`) chưa được dịch |
| Chung một máy, chung cổng | Hai service không được nghe cùng cổng. Hiện 8000, 8001, 8002, 6379 |

**Chưa chạy trên pod thật** (19/12/2026): chưa ai chạy ảnh này trên pod (#315). Đã kiểm trên máy dev: kế hoạch dựng đúng từ
compose, giám sát tiến trình chạy với tiến trình giả (`tests/offline_training/test_chay_pod.py`); việc dọn tiến trình cháu
có test chạy thật trên Linux (CI), bỏ qua trên Windows.
`Dockerfile.pod` chưa build lần nào.
