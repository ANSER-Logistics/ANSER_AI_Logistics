import asyncio
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any

from src.core import llm_suc_khoe
from src.core.config import MAX_HISTORY_TURNS, Config
from src.core.serving import (
    REPETITION_PENALTY_TU_DO,
    BackendTimeout,
    BackendTruncated,
    BackendUnavailable,
    CauHinhSai,
    ChatRequest,
    CompletionRequest,
    KetQuaSinh,
    VLLMServerClient,
    guard_from_env,
)
from src.core.utils import loai_loi

logger = logging.getLogger("projecta.engine")


def _ket_qua_trong_tien_trinh(out) -> tuple[str, int | None]:
    """
    (chữ đã strip, số token sinh ra) từ một `CompletionOutput` của vLLM.

    Số token đếm từ `token_ids` THẬT của output — cùng con số vLLM server ghi
    vào `usage.completion_tokens`. Thiếu `token_ids` thì None, không đoán (#16).
    """
    ids = getattr(out, "token_ids", None)
    return out.text.strip(), (len(ids) if ids is not None else None)


def _bi_cat_cut(token_moi: list[int], toi_da: int, eos: list[int | None]) -> bool:
    """
    Đường trong tiến trình (transformers) không có `finish_reason`: suy ra từ độ dài.
    Cụt = sinh đủ `toi_da` token mà token cuối KHÔNG phải EOS. Sinh đủ `toi_da` mà
    token cuối đúng là EOS thì model vừa kịp kết thúc: không cụt.

    Rỗng (không sinh gì) không phải cụt: đó là đầu ra rỗng, và người đọc đã coi
    rỗng là không đọc được.
    """
    if not token_moi or len(token_moi) < toi_da:
        return False
    return token_moi[-1] not in {e for e in eos if e is not None}


def _doc_anh(nguon: str) -> tuple[bytes, str]:
    """
    (bytes, mime) của ảnh cho model thị giác (#14). `nguon` là đường dẫn tệp (script đo) hoặc `data:<mime>;base64,...` (tệp tải lên, giữ trong
    RAM, #320). Ảnh đi trong JSON dạng base64, to thêm khoảng 1/3, nên giữ đúng trần `MAX_UPLOAD_BYTES` của route.

    Thông báo lỗi KHÔNG được chứa chuỗi base64: đó là nguyên nội dung tệp khách (R2).
    """
    import base64
    import mimetypes

    from src.core.config import MAX_UPLOAD_BYTES

    if nguon.startswith("data:"):
        dau, _, than = nguon.partition(";base64,")
        ten, mime, du_lieu = "tải lên", dau[len("data:"):], base64.b64decode(than)
    else:
        with open(nguon, "rb") as f:
            du_lieu = f.read(MAX_UPLOAD_BYTES + 1)
        ten, mime = nguon, mimetypes.guess_type(nguon)[0] or "image/jpeg"
    if len(du_lieu) > MAX_UPLOAD_BYTES:
        raise ValueError(f"Ảnh {ten} vượt MAX_UPLOAD_BYTES={MAX_UPLOAD_BYTES}, không gửi cho model thị giác")
    if not mime.startswith("image/"):
        raise ValueError(f"Tệp {ten} không phải ảnh ({mime}): model thị giác chỉ nhận ảnh")
    return du_lieu, mime


def chon_lop_nap_vision(transformers_module):
    """
    Lớp `Auto...` nạp model thị giác trong tiến trình. Hàm thuần, nhận module để test được
    mà không nạp transformers thật (nặng RAM).

    `AutoModelForImageTextToText` trước: nó là lớp đọc được Qwen2-VL, Qwen2.5-VL và Qwen3-VL
    (README của Qwen3-VL dùng chính nó). `AutoModelForVision2Seq` chỉ là chỗ lùi cho transformers
    cũ chưa có lớp kia. Không có lớp nào thì báo rõ, không lặng lẽ trả None.
    """
    for ten in ("AutoModelForImageTextToText", "AutoModelForVision2Seq"):
        lop = getattr(transformers_module, ten, None)
        if lop is not None:
            return lop
    raise ImportError(
        "transformers không có AutoModelForImageTextToText lẫn AutoModelForVision2Seq: "
        "nâng transformers (Qwen3-VL cần >= 4.57)."
    )


# ---------------------------------------------------------------------------
# Chọn backend — MỘT chỗ quyết định (SRS chu kỳ 01, BR-03 yêu cầu 1, 2, 7)
# ---------------------------------------------------------------------------

ENV_NAP_TRONG_TIEN_TRINH = frozenset({"GPU", "COLAB"})
ENV_HOP_LE = frozenset({"LOCAL", "SERVER"}) | ENV_NAP_TRONG_TIEN_TRINH


def chon_backend(env: str, vllm_base_url: str,
                 vllm_vision_base_url: str = "") -> tuple[str, str]:
    """
    -> (text_backend, vision_backend). Hàm thuần, không đọc env, không nạp gì.

    | ENV        | VLLM_BASE_URL | text       | vision (không có VLLM_VISION_BASE_URL) |
    |------------|---------------|------------|------------|
    | LOCAL      | rỗng          | mock       | mock       |
    | LOCAL      | có            | server     | mock       |
    | GPU, COLAB | rỗng          | in_process | in_process |
    | GPU, COLAB | có            | server     | in_process |
    | SERVER     | có            | server     | none       |
    | SERVER     | rỗng          | lỗi        |            |
    | khác       |               | lỗi        |            |

    Có `VLLM_VISION_BASE_URL` thì vision = `server` ở MỌI môi trường (#14,
    09/11/2026) — cùng nguyên tắc với text. Compose đặt sẵn biến đó trỏ vào
    container `vllm-vision`, nên ENV=SERVER không còn vision tắt.

    Rẽ theo BACKEND, không theo tên môi trường: có `VLLM_BASE_URL` thì text đi
    server ở MỌI môi trường. Nhờ vậy phép thử server giả chạy được dưới
    `ENV=LOCAL` mà không phải import torch/vllm, và máy dev gọi được vLLM ở xa.

    `GPU`/`COLAB` + `VLLM_BASE_URL` là cấu hình của BR-04: vLLM server cộng
    vision nạp trong tiến trình (chủ dự án chốt 24/10: thiếu chỗ thì hạ ctx,
    không tách vision sang tiến trình riêng).

    `SERVER` nghĩa là "Brain không nạp model nào": text qua HTTP, vision qua
    HTTP nếu có `VLLM_VISION_BASE_URL`, không thì tắt có tuyên bố. Trước đây `SERVER` rơi
    vào nhánh nạp CUDA ngay trong container Brain (`env == "LOCAL"` là phép rẽ
    duy nhất). Giá trị lạ ném lỗi luôn: gõ nhầm `LCOAL` mà lặng lẽ nạp CUDA là
    đúng loại hỏng im lặng SRS §3.3 cảnh báo.
    """
    env = (env or "").strip().upper()
    co_server = bool((vllm_base_url or "").strip())

    if env not in ENV_HOP_LE:
        raise CauHinhSai(
            f"ENV={env!r} không hợp lệ. Chọn một trong {sorted(ENV_HOP_LE)}."
        )
    if env == "SERVER" and not co_server:
        raise CauHinhSai(
            "ENV=SERVER nghĩa là Brain không nạp model nào, nên PHẢI có "
            "VLLM_BASE_URL. Muốn nạp model trong tiến trình thì đặt ENV=GPU."
        )

    text = "server" if co_server else ("mock" if env == "LOCAL" else "in_process")
    if (vllm_vision_base_url or "").strip():
        vision = "server"
    elif env == "LOCAL":
        vision = "mock"
    elif env == "SERVER":
        vision = "none"
    else:
        vision = "in_process"
    return text, vision


class TaskRegistry:
    """Thread-safe, bounded task registry with FIFO eviction."""

    def __init__(self, max_size: int = 1000):
        self._store: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._max_size = max_size

    def get(self, task_id: str):
        with self._lock:
            entry = self._store.get(task_id)
            if entry is None:
                return None
            return dict(entry)  # return a copy

    def set(self, task_id: str, data: dict):
        """
        Ghi trạng thái task. `_created_at` và `_owner` MANG THEO từ bản ghi cũ.

        `_owner` phải bền qua mọi lần ghi đè vì worker nền ghi lại toàn bộ bản
        ghi ở mỗi chặng (`running` -> `completed`), mà nó không biết ai là chủ.
        Không mang theo thì chủ sở hữu biến mất ngay lần cập nhật đầu tiên, và
        phép kiểm quyền đọc trở thành vô hiệu đúng lúc task có dữ liệu để giấu.
        """
        with self._lock:
            cu = self._store.get(task_id) or {}
            data["_created_at"] = data.get("_created_at", cu.get("_created_at", time.time()))
            if "_owner" not in data and "_owner" in cu:
                data["_owner"] = cu["_owner"]
            self._store[task_id] = data
            # FIFO eviction when over capacity
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def __contains__(self, task_id: str):
        with self._lock:
            return task_id in self._store

    def mo_ta(self) -> dict[str, Any]:
        """Cho /health: đang giữ trạng thái tác vụ ở đâu."""
        return {"backend": "ram", "redis_loi": False}


# ---------------------------------------------------------------------------
# TASK_REGISTRY trên Redis (#15, 09/11/2026)
# ---------------------------------------------------------------------------
# RAM thì mỗi worker một bản: worker A ghi task, lượt hỏi kết quả rơi vào worker
# B -> "Task not found". Nên Brain buộc chạy `--workers 1`, và restart là mất
# sạch task đang chạy. Có `REDIS_URL` thì mọi worker dùng chung một chỗ.
#
# Ba quyết định, ghi lại vì issue đòi quyết TRƯỚC:
#
# 1. Redis không truy cập được -> LÙI VỀ RAM cho đúng lời gọi đó, ghi log lỗi
#    kèm task_id, và `redis_loi` bật lên để /health báo `degraded`. Không ném
#    lỗi ra: /chat không được sập vì một kho trạng thái phụ. Lùi về RAM chỉ sai
#    khi chạy nhiều worker — và `degraded` cho người vận hành thấy ngay lúc đó.
#    `get` đọc Redis trước rồi tới RAM, để task lỡ ghi vào RAM lúc Redis chập
#    chờn vẫn tìm thấy được trên chính worker đó.
#
# 2. TTL mặc định 24 giờ (`TASK_TTL_S`). Body hỏi kết quả trong vài phút sau
#    khi gửi; 24 giờ dư cho việc thử lại, hoặc đọc lại sau khi restart Brain.
#    Không có TTL thì Redis không quên như RAM (RAM tự đuổi khi quá 1000), và
#    task_id tích mãi.
#
# 3. Lưu JSON, không pickle. Mọi thứ ghi vào đây đã là JSON được (kết quả là
#    `RetailChatResponse.model_dump()`). Thứ không JSON được thì `json.dumps`
#    ném TypeError — không lặng lẽ biến nó thành chuỗi (`default=str` sẽ làm
#    hỏng dữ liệu mà không ai biết).
#
# `_owner` (kiểm quyền đọc ở chat.get_task_status) và `_created_at` mang theo
# qua mọi lần ghi, đúng như bản RAM.

TASK_TTL_S = int(os.getenv("TASK_TTL_S", str(24 * 3600)))
_KHOA_REDIS = "anser:task:"


class RedisTaskRegistry:
    """Cùng giao diện với `TaskRegistry`, giữ trạng thái trên Redis."""

    def __init__(self, url: str, ttl_s: int = TASK_TTL_S):
        import redis  # nạp lười: ENV=LOCAL không cần gói này

        # Timeout ngắn: Redis treo thì /chat chờ tối đa ~1s rồi lùi về RAM,
        # không đứng chờ theo mặc định của thư viện.
        self._r = redis.Redis.from_url(
            url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True,
        )
        self._loi_redis = redis.RedisError
        self._ttl = ttl_s
        self._ram = TaskRegistry(max_size=1000)
        self._url_an = url.split("@")[-1]          # không ghi mật khẩu vào log
        self.redis_loi = False

    def _loi(self, viec: str, task_id: str, exc: Exception) -> None:
        self.redis_loi = True
        logger.error("TASK_REGISTRY: Redis lỗi khi %s task %s (%s) — lùi về RAM: %s",
                     viec, task_id, self._url_an, loai_loi())

    def get(self, task_id: str):
        try:
            # `Any`: redis-py khai kiểu trả về là `Awaitable | Any` cho cả bản
            # sync lẫn async; client ở đây là bản sync nên luôn là chuỗi/None.
            raw: Any = self._r.get(_KHOA_REDIS + task_id)
            self.redis_loi = False
            if raw is not None:
                return json.loads(raw)
        except self._loi_redis as exc:
            self._loi("đọc", task_id, exc)
        return self._ram.get(task_id)

    def set(self, task_id: str, data: dict):
        try:
            raw: Any = self._r.get(_KHOA_REDIS + task_id)
            cu = json.loads(raw) if raw else (self._ram.get(task_id) or {})
            data["_created_at"] = data.get("_created_at", cu.get("_created_at", time.time()))
            if "_owner" not in data and "_owner" in cu:
                data["_owner"] = cu["_owner"]
            self._r.set(_KHOA_REDIS + task_id, json.dumps(data, ensure_ascii=False),
                        ex=self._ttl)
            self.redis_loi = False
        except self._loi_redis as exc:
            self._loi("ghi", task_id, exc)
            self._ram.set(task_id, data)

    def __contains__(self, task_id: str):
        return self.get(task_id) is not None

    def mo_ta(self) -> dict[str, Any]:
        return {"backend": "redis", "redis_loi": self.redis_loi, "ttl_s": self._ttl}


def tao_task_registry() -> "TaskRegistry | RedisTaskRegistry":
    """
    `REDIS_URL` có -> Redis; không có -> RAM (ENV=LOCAL chạy đủ bộ test không
    cần hạ tầng nào, AGENTS §3.1). Thiếu gói `redis` dù đã đặt URL thì cũng lùi
    về RAM, nhưng ghi lỗi to: đó là triển khai sai, không phải chủ ý.
    """
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return TaskRegistry(max_size=1000)
    try:
        return RedisTaskRegistry(url)
    except ImportError:
        logger.error("REDIS_URL đã đặt nhưng thiếu gói `redis` (%s) — TASK_REGISTRY "
                     "lùi về RAM, chỉ đúng khi chạy --workers 1", loai_loi())
        return TaskRegistry(max_size=1000)


TASK_REGISTRY = tao_task_registry()

# `MAX_HISTORY_TURNS` (số lượt hội thoại tối đa đưa lại vào prompt) khai ở `core/config.py` (R4):
# route /chat và memory cũng cần. Giữ tên ở đây để `engine.MAX_HISTORY_TURNS` dùng như cũ.
# Lượt cũ dài hơn mức này bị cắt: câu trả lời workflow JSON có thể vài nghìn
# token, nhét nguyên vào lượt sau là vô ích mà tốn ngữ cảnh.
MAX_HISTORY_CHARS = int(os.getenv("MAX_HISTORY_CHARS", "1200"))


def sanitize_history(history: list[dict] | None) -> list[dict]:
    """
    Lọc lịch sử hội thoại trước khi đưa vào chat template.

    Bỏ bản ghi sai vai/rỗng, cắt lượt quá dài, giữ N lượt gần nhất, và đảm bảo
    lượt đầu tiên là 'user' — chat template của Qwen kỳ vọng user/assistant xen
    kẽ, mở đầu bằng 'assistant' làm hỏng cấu trúc ChatML.
    """
    if not history:
        return []

    cleaned = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        if len(content) > MAX_HISTORY_CHARS:
            content = content[:MAX_HISTORY_CHARS] + " […đã rút gọn]"
        cleaned.append({"role": role, "content": content})

    cleaned = cleaned[-MAX_HISTORY_TURNS:]
    while cleaned and cleaned[0]["role"] != "user":
        cleaned.pop(0)
    return cleaned


def _prefix_allowed_fn(tokenizer, json_schema: dict):
    """
    Ràng buộc giải mã theo JSON Schema cho `model.generate()` của transformers.

    Trả `None` khi không dựng được — gọi bên ngoài phải coi đó là "chạy tự do"
    chứ không phải lỗi. Đọc được mà JSON lệch vẫn hơn không đọc được gì; nhưng
    lớp kiểm số học phía sau (`freight_invoice.verify`) mới là chỗ chặn thật, và
    nó không dựa vào ràng buộc này.

    Dùng `lm-format-enforcer` chứ không phải `outlines`: nó cắm thẳng vào
    `prefix_allowed_tokens_fn` — đúng cơ chế transformers đã có sẵn — nên không
    phải bọc lại vòng sinh, và không đụng gì tới đường vLLM.
    """
    try:
        from lmformatenforcer import JsonSchemaParser
        from lmformatenforcer.integrations.transformers import (
            build_transformers_prefix_allowed_tokens_fn,
        )
    except ImportError:
        logger.warning(
            "Thiếu lm-format-enforcer — sinh JSON KHÔNG ràng buộc. "
            "Cài: pip install lm-format-enforcer"
        )
        return None
    try:
        return build_transformers_prefix_allowed_tokens_fn(
            tokenizer, JsonSchemaParser(json_schema)
        )
    except Exception:
        logger.warning("Không dựng được ràng buộc JSON (%s) — sinh tự do", loai_loi())
        return None


class ModelEngine:
    """
    Singleton quản lý hai đường sinh, backend chọn bởi `chon_backend()`:
      - Text: vLLM server qua HTTP (`VLLM_BASE_URL`), hoặc `vllm.LLM` trong
        tiến trình (đường cũ cho Colab), hoặc mock (ENV=LOCAL).
      - Vision: transformers trong tiến trình (NẰM NGOÀI pool vLLM), mock, hoặc
        tắt có tuyên bố (ENV=SERVER).
    Model cụ thể đọc từ env (R5), không ghi ở đây.

    LƯU Ý KIẾN TRÚC: đây là NGUỒN VISION DUY NHẤT. VisionAgent (vision.py) PHẢI
    gọi engine.generate_vision(...) thay vì tự load Florence-2 riêng — nếu không sẽ
    nạp 2 model vision song song và lãng phí ~4.5GB VRAM.
    """

    _instance = None
    # Khoá LUỒNG (không phải asyncio): từ 23/08/2026 việc nạp runtime được đẩy
    # sang `run_in_executor` để khỏi chặn event loop, mà text và vision đi qua
    # hai asyncio.Lock KHÁC NHAU — nghĩa là hai THREAD có thể cùng gọi
    # `ModelEngine()` thật sự song song. Không có khoá này thì cả hai thấy
    # `_instance is None` và nạp model hai lần lên cùng một GPU.
    _khoa_singleton = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._khoa_singleton:
                # Kiểm lại trong khoá: luồng kia có thể vừa nạp xong.
                if cls._instance is None:
                    inst = super(ModelEngine, cls).__new__(cls)
                    try:
                        inst._initialize()
                    except Exception:
                        # Không giữ instance hỏng — lần gọi sau sẽ thử khởi tạo lại
                        cls._instance = None
                        raise
                    cls._instance = inst
        return cls._instance

    def _initialize(self):
        """
        Nạp model — CHẶN LUỒNG hàng phút (vLLM dựng engine, VLM về VRAM).

        Người gọi từ code async PHẢI đẩy qua `run_in_executor`
        (`RuntimeState._nap_text_runtime_dong_bo`), nếu không event loop đứng
        im suốt thời gian nạp: /health câm và mọi request đang bay đông cứng.
        """
        self.env = os.getenv("ENV", "LOCAL").upper()
        # Quyết định MỘT lần ở đây. Các phương thức bên dưới chỉ đọc hai thuộc
        # tính này, không đọc lại ENV hay VLLM_BASE_URL (BR-03 yêu cầu 2).
        self.text_backend, self.vision_backend = chon_backend(
            self.env, os.getenv("VLLM_BASE_URL", ""), os.getenv("VLLM_VISION_BASE_URL", "")
        )
        self.config = Config()

        # Điều tiết tải. Trước đây KHÔNG có giới hạn nào: `run_in_executor(None, …)`
        # dùng thread pool mặc định (~32 luồng), nên tới 32 lệnh `llm.generate()`
        # có thể chồng lên nhau trên cùng một đối tượng LLM. Đó chính là hiện
        # tượng "quá tải rồi treo" — xem src/core/serving.py.
        #
        # Guard giữ nguyên ở đường server: nó bảo vệ BRAIN khỏi ôm nhiều request
        # hơn số nó chuyển tiếp nổi, và là chỗ ra 503 + Retry-After.
        self.text_guard = guard_from_env("text")
        self.vision_guard = guard_from_env("vision")

        self.llm = None
        self.server: VLLMServerClient | None = None
        # Server text thứ hai CHỈ cho workflow n8n (#176): v3 gộp cho n8n, v5 gộp cho phần còn lại. Không đặt `VLLM_N8N_BASE_URL` thì None và
        # mọi tác vụ đi một server như cũ (hành vi hiện nay không đổi).
        self.n8n_server: VLLMServerClient | None = None
        self.n8n_guard = None
        self.vision_server: VLLMServerClient | None = None
        self.vision_model = None
        self.vision_processor = None

        logger.info(
            "Engine ENV=%s — text=%s, vision=%s",
            self.env, self.text_backend, self.vision_backend,
        )
        if self.text_backend == "server":
            self.server = VLLMServerClient()
            logger.info(
                "Text qua vLLM server %s (model=%s)",
                self.server.base_url, self.server.model or "<mặc định của server>",
            )
        elif self.text_backend == "in_process":
            self._nap_text_trong_tien_trinh()

        if os.getenv("VLLM_N8N_BASE_URL", "").strip():
            # Fail-closed như mọi cấu hình sai khác (BR-03): đặt địa chỉ server n8n mà text không đi qua server vLLM thì địa chỉ đó bị bỏ qua lặng lẽ,
            # và người vận hành tin rằng n8n đang chạy trên v3.
            if self.text_backend != "server":
                raise CauHinhSai(
                    "VLLM_N8N_BASE_URL chỉ có nghĩa khi text đi qua vLLM server (đặt VLLM_BASE_URL). "
                    f"Backend text hiện tại: {self.text_backend}."
                )
            self.n8n_server = VLLMServerClient.cho_n8n()
            self.n8n_guard = guard_from_env("n8n")
            logger.info("Workflow n8n qua server riêng %s (model=%s)", self.n8n_server.base_url,
                        self.n8n_server.model or "<mặc định của server>")

        if self.vision_backend == "in_process":
            self._nap_vision_trong_tien_trinh()
        elif self.vision_backend == "server":
            self.vision_server = VLLMServerClient.cho_vision()
            logger.info(
                "Vision qua vLLM server %s (model=%s)",
                self.vision_server.base_url,
                self.vision_server.model or "<mặc định của server>",
            )

        logger.info("Engine online")

    def _nap_text_trong_tien_trinh(self) -> None:
        """Đường cũ cho Colab: `vllm.LLM` ngay trong tiến trình Brain."""
        # Kiểm TRƯỚC import vllm: báo đúng nguyên nhân, không phải lỗi import.
        if not self.config.text_model_id:
            raise CauHinhSai(
                "Nạp text trong tiến trình cần TEXT_MODEL_ID (đường dẫn hoặc HF id "
                "của model AWQ, ví dụ thư mục anser-v3-awq). Hoặc đặt VLLM_BASE_URL "
                "để gọi vLLM server thay vì nạp trong tiến trình."
            )
        from vllm import LLM

        # 1) Text brain — vLLM.
        #    gpu_memory_utilization là TỔNG ngân sách vLLM (weights + activation + KV-cache).
        vc = self.config.vllm_config
        logger.info(
            "Loading text model: %s (util=%.2f, max_len=%d, quant=%s)",
            self.config.text_model_id,
            vc["gpu_memory_utilization"],
            vc["max_model_len"],
            vc.get("quantization"),
        )
        self.llm = LLM(
            model=self.config.text_model_id,
            gpu_memory_utilization=vc["gpu_memory_utilization"],
            max_model_len=vc["max_model_len"],
            dtype=vc["dtype"],
            # None = để vLLM tự đọc `quantization_config` trong config.json và
            # chọn nhân hợp GPU. Chỉ khác None khi có TEXT_QUANTIZATION.
            quantization=vc.get("quantization"),
            enforce_eager=vc.get("enforce_eager", False),  # fix CUDA graph bug với Qwen
            trust_remote_code=True,
        )

    def _nap_vision_trong_tien_trinh(self) -> None:
        """Vision qua transformers, nạp trong tiến trình. Dùng cả khi text đi server."""
        import torch
        import transformers
        from transformers import AutoProcessor

        # 2) Vision eye — transformers, load vào phần VRAM CÒN LẠI ngoài pool vLLM.
        #
        #    Lớp `Auto...` thay cho `Qwen2VLForConditionalGeneration` (03/08/2026):
        #    lớp cụ thể kia KHÔNG nạp được Qwen2.5-VL — kiến trúc đó cần
        #    `Qwen2_5_VLForConditionalGeneration`. Đóng đinh một lớp cụ thể nghĩa
        #    là mỗi lần đổi model vision lại phải sửa code; `Auto...` đọc
        #    `architectures` trong config.json và chọn đúng lớp.
        #    17/11/2026: đổi sang `AutoModelForImageTextToText` vì mặc định vision
        #    đổi sang Qwen3-VL (giấy phép, xem config.py); `chon_lop_nap_vision`
        #    lùi về `AutoModelForVision2Seq` cho transformers cũ.
        #
        #    VRAM bf16: Qwen3-VL-2B ~4,3GB, Qwen3-VL-4B ~8,9GB (tính từ số tham số
        #    trên Hugging Face, 17/11/2026, chưa phải VRAM đỉnh thật; bản 3B cũ
        #    đo ~7,5GB). Cộng cả vLLM (gpu_memory_utilization là phần GIỮ CHỖ,
        #    không phải phần dùng thật) thì L4 22,5GB rất sát trần — xem
        #    RAG_VLM_KE_HOACH.md §B.2.4, và đó là lý do embedder/reranker của RAG
        #    chạy CPU. Bản 4B nặng hơn 3B cũ khoảng 1,4GB: phải đo lại VRAM đỉnh.
        logger.info("Loading vision model: %s", self.config.vision_model_id)
        lop_nap = chon_lop_nap_vision(transformers)
        self.vision_model = lop_nap.from_pretrained(
            self.config.vision_model_id,
            torch_dtype=torch.bfloat16,
            device_map="cuda",
        )
        self.vision_model.eval()
        self.vision_processor = AutoProcessor.from_pretrained(self.config.vision_model_id)

    # ------------------------------------------------------------------
    # TEXT
    # ------------------------------------------------------------------
    async def generate_text(self, prompt, max_tokens=1024, temperature=0.1) -> KetQuaSinh:
        """Sinh text từ prompt THÔ. Cùng hình dạng trả về (`KetQuaSinh`) ở cả ba backend."""
        if self.text_backend == "mock":
            await asyncio.sleep(0.05)
            # Số token KHÔNG BIẾT (None), không phải 0 — mock không sinh token nào thật.
            return KetQuaSinh('{"mock_response": "LOCAL mock text response."}')

        if self.text_backend == "server":
            assert self.server is not None
            async with self.text_guard.slot():
                return await self.server.complete(CompletionRequest(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    repetition_penalty=REPETITION_PENALTY_TU_DO,
                ))

        from vllm import SamplingParams

        loop = asyncio.get_running_loop()
        # KHÔNG thêm no_repeat_ngram_size: đó là tham số của HF transformers,
        # vLLM SamplingParams chưa bao giờ có field này -> TypeError sập MỌI lần
        # gọi /chat trên GPU (fix fdec1d2 nhánh anser-ai, wikiepeidia/ANSER).
        params = SamplingParams(
            temperature=temperature,
            max_tokens=max_tokens,
            repetition_penalty=1.25,     # Ngày 7: 1.15 chưa đủ, model vẫn lặp nguyên câu
        )

        def _blocking_generate():
            outputs = self.llm.generate([prompt], params)
            return _ket_qua_trong_tien_trinh(outputs[0].outputs[0])

        # vLLM generate là blocking -> đẩy ra thread pool để không nghẽn event loop.
        # Guard chặn trước cửa: quá tải thì từ chối dứt khoát (503 + Retry-After)
        # thay vì để mọi request cùng chậm dần đều cho tới lúc hết giờ.
        async with self.text_guard.slot():
            t0 = time.perf_counter()
            text, so_token = await loop.run_in_executor(None, _blocking_generate)
            return KetQuaSinh(text, so_token, (time.perf_counter() - t0) * 1000)

    @staticmethod
    def _messages(system: str, user: str, history: list[dict] | None) -> list[dict]:
        """[system, ...lịch sử đã lọc, user] — dùng chung cho đường server và trong tiến trình."""
        messages = [{"role": "system", "content": system}]
        messages.extend(sanitize_history(history))
        messages.append({"role": "user", "content": user})
        return messages

    @staticmethod
    def _build_guided_decoding(json_schema: dict):
        """
        Dựng GuidedDecodingParams cho vLLM. Trả None nếu bản vLLM không hỗ trợ.

        Guided decoding ép output khớp JSON Schema ngay ở tầng SAMPLING — token nào
        làm JSON sai schema thì bị loại khỏi phân phối. JSON hỏng trở thành BẤT KHẢ
        THI về cấu trúc, thay vì "hy vọng model làm đúng rồi retry".

        Không raise khi thiếu: bản vLLM cũ vẫn chạy được, chỉ là quay về đường
        validate + retry cũ.
        """
        if not json_schema:
            return None
        try:
            from vllm.sampling_params import GuidedDecodingParams
        except ImportError:
            logger.warning(
                "vLLM không có GuidedDecodingParams — bỏ qua guided decoding, "
                "dùng lại đường validate+retry. Cân nhắc nâng cấp vLLM."
            )
            return None
        return GuidedDecodingParams(json=json_schema)

    async def generate_chat(
        self,
        system: str,
        user: str,
        max_tokens=1024,
        temperature=0.1,
        json_schema: dict | None = None,
        history: list[dict] | None = None,
        tac_vu: str = "chung",
    ) -> KetQuaSinh:
        """
        Sinh text theo ĐÚNG định dạng chat của Qwen.

        `tac_vu="n8n"`: nếu có server thứ hai (`VLLM_N8N_BASE_URL`) thì gọi nó, với guard riêng. Lỗi mất kết nối của đường này KHÔNG
        nuôi mạch ngắt toàn cục (`kenh="n8n"`, xem `background_worker`): server n8n chết thì chỉ sinh workflow hỏng, `/chat` còn lại vẫn chạy.
        Tự dựng messages [system, ...history, user] rồi để
        tokenizer.apply_chat_template chèn token ChatML chuẩn.

        `json_schema`: bật guided decoding, ép output khớp schema. Dùng cho nhánh
        sinh workflow và trích xuất hoá đơn.

        `history`: các lượt trước dạng [{"role": "user"|"assistant", "content": ...}].
        Không có nó thì mọi tin nhắn là một phiên độc lập — "thế xe 3 tấn thì
        sao?" không thể hiểu được. Lịch sử đi vào ĐÚNG khe hội thoại của chat
        template, KHÔNG nối vào system prompt (nối tay khiến model coi lời của
        chính nó là chỉ thị hệ thống).

        Đường server (BR-03): `messages` gửi nguyên cho `/v1/chat/completions`,
        server áp chat template. `enable_thinking=False` và
        `repetition_penalty=1.0` khi có grammar do `ChatRequest` đảm bảo — hai
        đường cùng một hợp đồng, xem SRS §3.3.
        """
        if self.text_backend == "mock":
            await asyncio.sleep(0.05)
            return KetQuaSinh('{"mock_response": "LOCAL mock chat response."}')

        messages = self._messages(system, user, history)

        if self.text_backend == "server":
            assert self.server is not None
            yeu_cau = ChatRequest(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                guided_json=json_schema or None,
            )
            if tac_vu == "n8n" and self.n8n_server is not None:
                async with self.n8n_guard.slot():
                    try:
                        return await self.n8n_server.chat(yeu_cau)
                    except (BackendUnavailable, BackendTimeout) as e:
                        e.kenh = "n8n"
                        raise
            async with self.text_guard.slot():
                return await self.server.chat(yeu_cau)

        from vllm import SamplingParams

        loop = asyncio.get_running_loop()

        # KHÔNG thêm no_repeat_ngram_size: đó là tham số của HF transformers,
        # vLLM SamplingParams chưa bao giờ có field này -> TypeError sập MỌI lần
        # gọi /chat trên GPU (fix fdec1d2 nhánh anser-ai, wikiepeidia/ANSER).
        sampling_kwargs = dict(
            temperature=temperature,
            max_tokens=max_tokens,
            repetition_penalty=1.25,     # Ngày 7: 1.15 chưa đủ, model vẫn lặp nguyên câu
        )

        guided = self._build_guided_decoding(json_schema) if json_schema else None
        if guided is not None:
            sampling_kwargs["guided_decoding"] = guided
            # Grammar đã ép cấu trúc. Giữ repetition_penalty cao sẽ PHẠT các token
            # lặp hợp lệ mà JSON bắt buộc ("typeVersion", "position", dấu ngoặc
            # giữa các node) -> model bị dồn vào nhánh grammar kém hơn. Nới về 1.0.
            sampling_kwargs["repetition_penalty"] = 1.0

        params = SamplingParams(**sampling_kwargs)

        def _blocking_generate():
            tokenizer = self.llm.get_tokenizer()
            # enable_thinking=False: với Qwen3, template mặc định bật thinking —
            # model xổ chuỗi <think> dài trước mọi câu trả lời (tốn token, và
            # dataset v3 train KHÔNG think). Qwen2.5 không có biến này trong
            # template nên kwargs thừa bị bỏ qua — an toàn cho cả hai đời model.
            prompt = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            outputs = self.llm.generate([prompt], params)
            return _ket_qua_trong_tien_trinh(outputs[0].outputs[0])

        async with self.text_guard.slot():
            t0 = time.perf_counter()
            text, so_token = await loop.run_in_executor(None, _blocking_generate)
            return KetQuaSinh(text, so_token, (time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------------------
    # VISION  (method MỚI — để vision_model không còn là "dead load")
    # ------------------------------------------------------------------
    async def generate_vision(self, image_path: str, prompt: str, max_new_tokens: int = 512,
                              json_schema: dict | None = None, phai_tron_ven: bool = False):
        """
        Chạy VLM trên 1 ảnh + prompt, trả về text.
        Bất đồng bộ: inference nặng được đẩy ra thread pool (không block event loop).

        `phai_tron_ven=True` khi người gọi sẽ lấy SỐ từ đầu ra: model hết `max_new_tokens`
        mà chưa tự kết thúc thì ném `BackendTruncated` thay vì trả nửa chuỗi (cả đường
        server lẫn đường trong tiến trình). Xem `serving.BackendTruncated`.

        `json_schema` bật RÀNG BUỘC GIẢI MÃ: model chỉ được sinh ra token nào giữ
        chuỗi hợp lệ theo lược đồ. Đường text (vLLM) đã có `guided_json` từ lâu;
        đường ảnh chạy qua transformers nên trước giờ KHÔNG có gì ràng buộc —
        JSON hỏng là chuyện thường, và `json_repair` chỉ vá được cú pháp chứ
        không dựng lại được trường bị thiếu.

        Thiếu `lm-format-enforcer` thì chạy KHÔNG ràng buộc kèm cảnh báo, chứ
        không chết: đọc được mà JSON lệch vẫn hơn không đọc gì.
        """
        if self.vision_backend == "mock":
            await asyncio.sleep(0.05)
            return '{"mock_vision": "LOCAL mock OCR/caption result."}'
        if self.vision_backend == "none":
            raise BackendUnavailable(
                "Vision tắt ở ENV=SERVER: chưa đặt VLLM_VISION_BASE_URL. Trỏ biến "
                "đó vào vllm-vision (compose đặt sẵn), hoặc đặt ENV=GPU để nạp "
                "trong tiến trình."
            )
        if self.vision_backend == "server":
            # Trả CHỮ như đường trong tiến trình: VisionAgent làm sạch đầu ra
            # (repair_json, lược đồ ở documents.py) y như cũ — client này không
            # đi vòng qua lớp đó (AGENTS §4.1 quy tắc 8: hoá đơn là dữ liệu ngoài).
            #
            # Số token (`usage`) CỐ Ý không trả lên ở đây: đường vision hôm nay chỉ
            # đi qua /documents, không qua lượt chat, nên không có `TurnMetric` nào
            # để nó thiếu. Khi vision vào lượt chat thì phải trả `KetQuaSinh` như
            # đường text (#16) — nếu không, một ảnh làm ms/token cả lượt thành
            # KHÔNG BIẾT và #9 bỏ qua lượt đó.
            assert self.vision_server is not None
            anh, mime = _doc_anh(image_path)
            async with self.vision_guard.slot():
                return await self.vision_server.vision(
                    anh, mime, prompt, max_tokens=max_new_tokens, json_schema=json_schema,
                    phai_tron_ven=phai_tron_ven,
                )

        if image_path.startswith("data:"):
            # `qwen_vl_utils` gặp chuỗi `data:` không phải ảnh thì in NGUYÊN chuỗi vào thông báo lỗi; chặn trước khi nó tới đó.
            _doc_anh(image_path)

        loop = asyncio.get_running_loop()

        def _blocking_vision():
            import torch
            from qwen_vl_utils import process_vision_info

            messages = [{
                "role": "user",
                "content": [
                    {"type": "image", "image": image_path},
                    {"type": "text", "text": prompt},
                ],
            }]
            text = self.vision_processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            image_inputs, video_inputs = process_vision_info(messages)
            inputs = self.vision_processor(
                text=[text],
                images=image_inputs,
                videos=video_inputs,
                padding=True,
                return_tensors="pt",
            ).to(self.vision_model.device)

            gen_kwargs = {"max_new_tokens": max_new_tokens}
            if json_schema is not None:
                fn = _prefix_allowed_fn(self.vision_processor.tokenizer, json_schema)
                if fn is not None:
                    gen_kwargs["prefix_allowed_tokens_fn"] = fn

            with torch.no_grad():
                generated = self.vision_model.generate(**inputs, **gen_kwargs)
            trimmed = [out[len(inp):] for inp, out in zip(inputs.input_ids, generated)]
            if phai_tron_ven and trimmed:
                gc = getattr(self.vision_model, "generation_config", None)
                eos = getattr(gc, "eos_token_id", None)
                eos_ids = list(eos) if isinstance(eos, (list, tuple)) else [eos]
                eos_ids.append(getattr(getattr(self.vision_processor, "tokenizer", None),
                                       "eos_token_id", None))
                if _bi_cat_cut(trimmed[0].tolist(), max_new_tokens, eos_ids):
                    raise BackendTruncated(
                        f"Model thị giác dừng vì hết {max_new_tokens} token mà chưa tự kết thúc: "
                        "đầu ra cụt, không dùng được để lấy số"
                    )
            return self.vision_processor.batch_decode(
                trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
            )[0].strip()

        # Guard riêng cho vision: ảnh ngốn VRAM khác hẳn text, trộn chung một
        # ngưỡng thì một luồng OCR nặng có thể đói cả nhánh chat.
        async with self.vision_guard.slot():
            return await loop.run_in_executor(None, _blocking_vision)

    # ------------------------------------------------------------------
    # BACKGROUND
    # ------------------------------------------------------------------
    async def background_worker(self, task_id: str, handler_func, *args, **kwargs):
        """Worker nền. handler_func PHẢI là async coroutine. Cập nhật TASK_REGISTRY."""
        try:
            TASK_REGISTRY.set(task_id, {"status": "running"})
            result = await handler_func(*args, **kwargs)
            TASK_REGISTRY.set(task_id, {"status": "completed", "result": result})
            llm_suc_khoe.ghi_ok()
        except Exception as e:
            # Chỉ lỗi của kênh chung nuôi mạch ngắt: server n8n riêng chết không được kéo `/chat` thường vào 503 `llm_unavailable`.
            if isinstance(e, (BackendUnavailable, BackendTimeout)) and e.kenh == "chung":
                llm_suc_khoe.ghi_loi()
            logger.error("Error in background worker for task %s: %s", task_id, loai_loi())
            TASK_REGISTRY.set(task_id, {"status": "failed", "error": str(e)})
