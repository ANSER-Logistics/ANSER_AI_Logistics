# deploy/Dockerfile — Brain, KHÔNG có CUDA.
#
# Mọi phần cần GPU đã nằm sau HTTP (vllm-text, vllm-vision). Còn lại là FastAPI
# + các engine tất định, và sửa một dòng code nghiệp vụ không phải nạp lại 6GB
# weights.
#
# Chỉ cài `requirements.txt` (phần CPU). Phần GPU ở `requirements-gpu.txt` và
# KHÔNG vào image. Trước 10/11/2026 hai phần chung một file, và câu "không CUDA"
# ở đây là sai: vllm ghim cứng torch==2.9.0 nên pip gỡ torch CPU ở dưới rồi kéo
# torch CUDA + 16 gói nvidia-*. Đo bằng pip --dry-run cho Linux/py3.12 (issue
# #17): wheel tải về 5,31 GB trước khi tách, 0,43 GB sau — 0 gói CUDA, torch
# giữ 2.15.0+cpu. Đó là dung lượng NÉN; con số `docker images` thật chưa đo.
#
# torch bản CPU vẫn cần cho sentence-transformers (embedder + reranker của RAG).
# Cài từ index CPU riêng để không kéo về ~2.5GB wheel CUDA.

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

# Lớp phụ thuộc tách riêng để cache: đổi code không phải cài lại thư viện.
# `requirements.lock` ghim mọi gói (#197): hai lần dựng ảnh ra cùng một bộ, và bộ đó là thứ CI quét lỗ hổng.
# torch lấy đúng số trong tệp khoá, nếu không bước sau sẽ thay nó bằng bản CUDA từ PyPI.
COPY requirements.txt requirements.lock ./
RUN pip install --index-url https://download.pytorch.org/whl/cpu "$(grep -oE '^torch==[0-9.]+' requirements.lock)" \
 && pip install -r requirements.txt -c requirements.lock

COPY src/ ./src/
COPY offline_training/ ./offline_training/

# Chạy bằng user thường: container này nhận traffic từ Internet qua tunnel.
# /sao-luu: chỗ gắn volume của service `sao-luu-redis` (#204). Tạo sẵn và giao cho
# anser để volume mới mang đúng chủ sở hữu; không có thì volume thuộc root và
# user thường không ghi được.
RUN useradd --create-home --uid 10001 anser \
 && mkdir -p /app/data/vector_db /app/data/metrics /sao-luu \
 && chown -R anser:anser /app /sao-luu
USER anser

EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

# Một worker là mặc định an toàn. Từ 09/11/2026 (#15) TASK_REGISTRY dùng Redis
# khi có REDIS_URL (compose đã đặt), nên NÂNG --workers ĐƯỢC — với điều kiện
# `/health` báo `task_registry.backend: "redis"` và `redis_loi: false`. Redis
# lỗi thì registry lùi về RAM: đúng với 1 worker, SAI với nhiều worker.
CMD ["uvicorn", "src.api.main:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--timeout-keep-alive", "65", \
     "--no-access-log"]
