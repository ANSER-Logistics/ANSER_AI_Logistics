"""
Shared dependencies for all API routes.
Contains RuntimeState, auth helpers, and text utilities.
"""

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Optional, Union

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from src.api import hmac_auth
from src.core.config import LICH_SU_TOI_DA_KY_TU, LICH_SU_TOI_DA_TIN
from src.core.config import MAX_UPLOAD_BYTES as _MAX_UPLOAD_BYTES
from src.core.utils import loai_loi

if TYPE_CHECKING:
    # Chỉ import lúc KIỂM KIỂU, không import lúc chạy.
    #
    # Sáu trường của `RuntimeState` trước đây khai `Optional[object]`, nên mypy
    # không kiểm được gì trên chúng: `runtime.vision.analyze_image(...)` và một
    # dòng gõ sai tên hàm là y như nhau dưới mắt bộ kiểm kiểu.
    #
    # Lý do khai `object` thì chính đáng: import thẳng ở đây sẽ kéo `torch`,
    # `transformers`, `chromadb` xuống NGAY LÚC IMPORT MODULE, phá đúng việc
    # nạp lười mà `fb8a4d4` dựng lên. `TYPE_CHECKING` được cả hai — mypy thấy
    # kiểu thật, còn lúc chạy khối này không tồn tại.
    from src.agents.coder import CoderAgent
    from src.agents.manager import ManagerAgent
    from src.agents.vision import VisionAgent
    from src.core.engine import ModelEngine
    from src.core.knowledge import KnowledgeBase
    from src.core.memory import MemoryManager

logger = logging.getLogger("projecta.api")

API_AUTH_TOKEN = os.getenv("API_AUTH_TOKEN", "").strip()
# Khai ở `core/config.py` (#14: client vision ở tầng engine cũng cần). Giữ tên ở
# đây để `routes/documents.py`, `routes/knowledge.py` import như cũ.
MAX_UPLOAD_BYTES = _MAX_UPLOAD_BYTES
RUNTIME_PROFILE = os.getenv("RUNTIME_PROFILE", "full").strip().lower()


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

_KY_TU_GHEP_DO_LE = re.compile("[\ud800-\udfff]")


def bo_ky_tu_ghep_do_le(chu: str) -> str:
    """
    Thay mỗi nửa cặp thay thế (surrogate) đứng một mình bằng U+FFFD.

    JSON nhận `"\\ud83d"` rời là chuỗi Python, nhưng không mã hoá được ra UTF-8. Đo 20/11/2026 trên mã trước bản
    sửa: `history[].content` có nó thì pydantic từ chối (`string_unicode`), rồi FastAPI dựng thân lỗi 422 có chép
    lại giá trị đó và không mã hoá nổi, nên Brain trả **500** chứ không phải 422. `message` có nó thì lọt qua và đi
    tiếp xuống model (httpx 0.28 không mã hoá được thân JSON; `tokenizers` ném TypeError). Chưa chạy qua vLLM thật.

    Nó đến được từ cách làm thường ngày: phía Body cắt chuỗi theo đơn vị UTF-16 (`slice(0, 4000)`), mà đúng ranh
    giới rơi giữa một emoji ngoài BMP (📦, 🚚) thì chỉ còn nửa đầu. Tin đó nằm lại trong lịch sử trình duyệt nên
    làm hỏng cả các lượt sau.

    Thay thế, không từ chối: 422 ở đây cũng làm hỏng đúng hội thoại đó, vì tin lỗi vẫn nằm trong lịch sử.
    Cặp thay thế ĐỦ (emoji nguyên vẹn) không bị đụng: `json.loads` đã gộp nó thành một ký tự trước khi tới đây.
    Phải chạy TRƯỚC kiểm kiểu của pydantic (`mode="before"`), vì chính kiểm kiểu mới từ chối nó.
    """
    return _KY_TU_GHEP_DO_LE.sub("�", chu)


class LuotHoiThoai(BaseModel):
    """
    Một tin trong lịch sử hội thoại do Body gửi kèm. CHỈ hai vai: `user` và `assistant`. Không có `system`:
    lịch sử là DỮ LIỆU từ ngoài, không được là chỗ để ai đó chèn chỉ thị hệ thống. Vai khác là 422.
    """
    role: Literal["user", "assistant"]
    content: str = Field(max_length=LICH_SU_TOI_DA_KY_TU)

    @field_validator("content", mode="before")
    @classmethod
    def _noi_dung_sach(cls, v: Any) -> Any:
        return bo_ky_tu_ghep_do_le(v) if isinstance(v, str) else v


class ChatRequest(BaseModel):
    # int HOẶC chuỗi. Body bán lẻ (Flask) gửi số nguyên; Body logistics (Next.js)
    # dùng UUID cho `users.id` và `warehouses.id`. Ép `int` ở đây chặn thẳng
    # Body mới, trong khi bên dưới vốn đã coi hai trường này là ĐỊNH DANH MỜ —
    # `memory.py` còn để mặc định `workspace_id="1"`, một chuỗi.
    #
    # Cố ý KHÔNG ép hết về str: số nguyên 1 và chuỗi "1" là hai khoá khác nhau
    # trong bảng lịch sử, nên ép kiểu sẽ làm mồ côi hội thoại cũ của Body bán lẻ.
    user_id: Union[int, str]
    store_id: Union[int, str]
    # Cùng trần với MỖI TIN của `history` (#210). Trước đây không có trần: thân 32 MB vẫn 200 và vào hàng chờ
    # model. Và không thể lớn hơn trần history: lượt sau Body gửi lại chính tin này trong `history`, nên một tin
    # 5.000 ký tự được nhận hôm nay sẽ làm MỌI lượt sau của cuộc hội thoại đó 422.
    message: str = Field(max_length=LICH_SU_TOI_DA_KY_TU)
    # Lịch sử hội thoại, CŨ NHẤT TRƯỚC (BR-38, Body#28). Ba trạng thái, khác nhau về nghĩa:
    #   - vắng (None): Body cũ chưa gửi -> Brain lùi về đọc DB như trước (với DB thật của Body thì
    #     ra rỗng, vì sáu bảng đó không tồn tại);
    #   - `[]`: Body có gửi và đây là lượt đầu -> KHÔNG đọc DB;
    #   - có tin: dùng đúng các tin đó (chỉ MAX_HISTORY_TURNS tin cuối, mặc định 6).
    # Trường lạ khác vẫn bị bỏ qua như trước; riêng `history` nay được nhận chứ không rơi im lặng.
    history: Optional[list[LuotHoiThoai]] = Field(default=None, max_length=LICH_SU_TOI_DA_TIN)

    @field_validator("message", mode="before")
    @classmethod
    def _tin_nhan_sach(cls, v: Any) -> Any:
        return bo_ky_tu_ghep_do_le(v) if isinstance(v, str) else v


# ---------------------------------------------------------------------------
# Concurrency Guards
# ---------------------------------------------------------------------------

# Prevents TOCTOU race when multiple concurrent requests trigger
# model loading simultaneously.  The lock is reentrant-safe: if
# _initialize completes (or raises), the lock is always released.
_model_load_lock = asyncio.Lock()
_vision_load_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# Runtime State (lazy-loaded singletons)
# ---------------------------------------------------------------------------

@dataclass
class RuntimeState:
    memory: Optional["MemoryManager"] = None
    engine: Optional["ModelEngine"] = None
    kb: Optional["KnowledgeBase"] = None
    manager: Optional["ManagerAgent"] = None
    coder: Optional["CoderAgent"] = None
    vision: Optional["VisionAgent"] = None
    engine_error: Optional[str] = None
    kb_error: Optional[str] = None
    vision_error: Optional[str] = None

    def _nap_text_runtime_dong_bo(self) -> None:
        """
        Phần nạp NẶNG của text runtime — hàm ĐỒNG BỘ, cố tình.

        Dựng `LLM(...)` của vLLM, nạp VLM và mở kho tri thức là công việc CPU/
        GPU chặn luồng, kéo dài 1–3 phút. Gọi thẳng trong coroutine thì suốt
        ngần ấy thời gian event loop KHÔNG chạy được callback nào: /health câm,
        mọi POST đang bay đông cứng, client báo Body timeout 180s ngay trên
        POST /chat (sự cố 23/08/2026). Vì vậy toàn bộ khối này nằm trong một
        hàm đồng bộ để `ensure_text_runtime` đẩy nó sang thread qua
        `run_in_executor` — loop còn thở trong lúc nạp.

        Chỉ được gọi khi ĐANG GIỮ `_model_load_lock`: hàm ghi thẳng vào state
        dùng chung, hai lượt chạy song song sẽ nạp model hai lần.
        """
        if not self.memory:
            from src.core.memory import MemoryManager
            self.memory = MemoryManager()

        if RUNTIME_PROFILE == "minimal":
            self.engine_error = "Text runtime disabled by RUNTIME_PROFILE=minimal"
            return

        try:
            from src.core.engine import ModelEngine
            self.engine = self.engine or ModelEngine()
        except Exception as exc:
            self.engine = None
            self.engine_error = str(exc)
            logger.error("Engine initialization failed: %s", loai_loi())

        # KB phải tạo TRƯỚC manager để manager dùng chung embedder của KB
        # (tránh nạp MiniLM 2 lần lên VRAM — xem SemanticRouter(embedder=...)).
        try:
            if not self.kb:
                from src.core.knowledge import KnowledgeBase
                self.kb = KnowledgeBase()
        except Exception as exc:
            self.kb = None
            self.kb_error = str(exc)
            logger.warning("Knowledge base initialization failed: %s", loai_loi())

        if self.engine:
            from src.agents.coder import CoderAgent
            from src.agents.manager import ManagerAgent
            self.manager = self.manager or ManagerAgent(self.engine, self.memory, kb=self.kb)
            self.coder = self.coder or CoderAgent(self.engine, self.memory)

    async def dung_engine_som(self) -> None:
        """
        Lúc khởi động: dựng `ModelEngine` khi nó CHỈ là máy khách HTTP (text ở máy chủ vLLM, vision không nạp trong tiến trình), mất vài mili giây.

        Không làm thế thì `/health` báo `engine_ready: false`, `text_backend: null` cho tới lời gọi AI đầu tiên, thăm dò model (A21) chưa chạy,
        và giao diện khoá chat theo `engine_ready` thì không ai gửi được câu đầu (Body#44). Cấu hình nạp model trong tiến trình (hàng phút, tốn VRAM)
        vẫn nạp lười; manager, coder, kho tri thức cũng vậy. Cấu hình sai thì ghi `engine_error` cho `/health`, không chặn khởi động.
        """
        url = os.getenv("VLLM_BASE_URL", "").strip()
        if not url or RUNTIME_PROFILE == "minimal":
            return
        try:
            from src.core.engine import ModelEngine, chon_backend

            _, vision = chon_backend(os.getenv("ENV", "LOCAL"), url, os.getenv("VLLM_VISION_BASE_URL", ""))
            if vision == "in_process":
                return
            async with _model_load_lock:
                if not self.engine:
                    self.engine = await asyncio.get_running_loop().run_in_executor(None, ModelEngine)
        except Exception as exc:
            self.engine = None
            self.engine_error = str(exc)
            logger.error("Engine initialization failed: %s", loai_loi())

    async def ensure_text_runtime(self) -> None:
        """Async, lock-guarded model initialization."""
        # Fast path: already loaded — no lock needed
        if self.manager and self.coder and self.memory:
            return

        async with _model_load_lock:
            # Double-check after acquiring lock (another coroutine may have finished)
            if self.manager and self.coder and self.memory:
                return

            # Khoá + double-check giữ NGUYÊN ngữ nghĩa cũ (hai request đầu đến
            # cùng lúc vẫn chỉ nạp một lần); chỉ khác ở chỗ phần nặng chạy
            # trong thread chứ không chặn event loop. `await` vẫn nằm trong
            # khoá nên không có cửa sổ nào cho lượt thứ hai chen vào nạp trùng.
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._nap_text_runtime_dong_bo)

    async def ensure_vision_runtime(self) -> None:
        """
        Async, lock-guarded vision initialization.

        Vision model (VISION_MODEL_ID, mặc định Qwen3-VL-2B) nay nằm TRONG ModelEngine -> VisionAgent chỉ là
        lớp mỏng dùng chung engine đó. Vì vậy phải đảm bảo engine sẵn sàng trước,
        rồi mới tạo VisionAgent(self.engine). (Đã bỏ Florence-2 tự-load.)
        """
        if self.vision:
            return

        async with _vision_load_lock:
            if self.vision:
                return
            if RUNTIME_PROFILE == "text-only":
                self.vision_error = "Vision runtime disabled by RUNTIME_PROFILE=text-only"
                return

            # Cùng lý do với text runtime: `ModelEngine()` nạp cả vLLM lẫn VLM,
            # chặn luồng hàng phút. Đẩy sang thread, khoá vẫn giữ nguyên.
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._nap_vision_runtime_dong_bo)

    def _nap_vision_runtime_dong_bo(self) -> None:
        """
        Phần nạp NẶNG của vision runtime — đồng bộ, chỉ gọi khi đang giữ
        `_vision_load_lock` (xem `_nap_text_runtime_dong_bo`).
        """
        # Engine sở hữu model vision -> tạo engine nếu chưa có (ModelEngine là singleton)
        if not self.engine:
            try:
                from src.core.engine import ModelEngine
                self.engine = ModelEngine()
            except Exception as exc:
                self.engine = None
                self.engine_error = str(exc)
                self.vision_error = self.engine_error
                logger.error("Engine init (for vision) failed: %s", loai_loi())
                return

        # ENV=SERVER: engine không có vision (vllm-vision qua HTTP thuộc chu kỳ
        # 02). Dựng VisionAgent ở đây thì /health báo `vision_ready: true` trong
        # khi mọi lời gọi đều ném BackendUnavailable — Body đọc trường đó và
        # tưởng vision chạy được (QA 26/10).
        if getattr(self.engine, "vision_backend", None) == "none":
            self.vision_error = (
                "Vision tắt ở ENV=SERVER: chưa đặt VLLM_VISION_BASE_URL "
                "(compose trỏ vào container vllm-vision)."
            )
            return

        try:
            from src.agents.vision import VisionAgent
            self.vision = VisionAgent(self.engine)   # <-- truyền engine vào (trước đây VisionAgent())
        except Exception as exc:
            self.vision = None
            self.vision_error = str(exc)
            logger.error("Vision initialization failed: %s", loai_loi())


# Global singleton
runtime = RuntimeState()


# ---------------------------------------------------------------------------
# Auth & Identity Helpers
# ---------------------------------------------------------------------------

def thieu_token_o_trien_khai() -> bool:
    """
    `True` khi Brain đang chạy như một BẢN TRIỂN KHAI mà không có `API_AUTH_TOKEN`: lúc đó mọi route
    nghiệp vụ mở cho bất kỳ ai tới được địa chỉ của nó (`require_api_token` bỏ qua kiểm tra khi token rỗng).

    "Triển khai" là mọi `ENV` khác `LOCAL`, kể cả rỗng hay gõ sai: cùng quy ước fail-closed với route tài liệu
    tự sinh (BR-34, `main.py`). Gõ sai thì báo thừa một cảnh báo, không im lặng bỏ qua một cổng mở.

    Đọc `ENV` và token LÚC GỌI để `/health` và test thấy đúng giá trị hiện tại.
    Từ 20/11/2026 (chủ dự án chốt) `lifespan` TỪ CHỐI KHỞI ĐỘNG khi hàm này trả `True`; `/health.auth_missing_in_deployment` vẫn
    còn cho các lời gọi không qua lifespan (TestClient không dùng `with`). Trước đó chỉ cảnh báo.
    """
    if hmac_auth.dang_cuong_che() and hmac_auth.nap_khoa():
        return False                       # `enforce`: cổng là HMAC (khoá đã kiểm lúc khởi động), token cũ không còn bắt buộc
    return os.getenv("ENV", "").strip().upper() != "LOCAL" and not API_AUTH_TOKEN


def require_api_token(x_api_token: Optional[str]) -> None:
    if hmac_auth.da_xac_thuc.get():
        return                             # `auth_guard` đã xác thực yêu cầu này bằng HMAC (chế độ `enforce`)
    if hmac_auth.dang_cuong_che():
        raise HTTPException(status_code=401, detail="Unauthorized")   # enforce: không có HMAC thì không có đường vào
    if not API_AUTH_TOKEN:
        return
    if x_api_token != API_AUTH_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")


async def auth_guard(x_api_token: Optional[str] = Header(None)) -> None:
    """
    CỔNG XÁC THỰC THẬT — gắn ở tầng router, không phải trong từng handler.

    VÌ SAO ĐỔI (15/08/2026). Trước đây mỗi handler tự gọi `require_api_token`.
    Cách đó hỏng theo hai kiểu, cả hai đều lộ ra khi quét từng endpoint qua HTTP
    thật chứ không phải bằng TestClient:

    1. QUÊN LÀ KHÔNG AI BÁO. `GET /tools` và `GET /api/v1/task/{id}` không hề
       gọi, nên mở công khai. Cái đầu trả 16,6KB lược đồ nội bộ; cái sau trả
       CÂU TRẢ LỜI của AI — tên khách, mã số thuế, số công nợ. Hai mươi endpoint
       kia đều đúng, nên không có gì cho thấy hai cái này sai.

    2. SAI THỨ TỰ. Gọi trong thân handler nghĩa là FastAPI đã validate xong thân
       request trước đó, nên người CHƯA xác thực nhận 422 kèm tên từng trường
       bắt buộc thay vì 401. Dò được lược đồ mà không cần token.

    Là dependency thì cả hai biến mất: FastAPI giải dependency TRƯỚC khi validate
    thân request (401 chạy trước 422), và endpoint mới không thể quên vì nó không
    phải nhớ gì cả.

    Lời gọi `require_api_token` trong các handler giữ nguyên — chúng vô hại và
    thành lớp thứ hai. Cổng thật nằm ở đây; `tests/integration/api/test_auth_bao_phu.py` canh
    rằng KHÔNG endpoint nào thoát ra ngoài cổng này.
    """
    require_api_token(x_api_token)


async def auth_guard_hmac(x_api_token: Optional[str] = Header(None)) -> None:
    """
    Cổng thật (xem `auth_guard`) theo `API_HMAC_MODE` (A6, `src/api/hmac_auth.py`).

    Việc đọc thân và kiểm chữ ký nằm ở `HmacMiddleware` (ASGI thuần, đăng ký ở `main.py`): dependency không đọc thân được an toàn
    (multipart ném `Stream consumed`). Ở đây chỉ còn quyết định theo kết quả của middleware:

    - `off` và `log`: token cũ vẫn là cổng (chế độ `log` chỉ ghi nhận HMAC).
    - `enforce`: phải có cờ `da_xac_thuc` do middleware đặt; không có thì 401. Dù ai đó gỡ middleware khỏi `main.py`, cổng vẫn đóng.
    """
    if hmac_auth.dang_cuong_che():
        if not hmac_auth.da_xac_thuc.get():
            raise HTTPException(status_code=401, detail="Unauthorized")
        return
    require_api_token(x_api_token)


def kiem_quyen_tenant(tenant: object) -> None:
    """
    403 nếu khoá đã xác thực không được làm việc cho mã khách `tenant` (#367). Gọi ở MỌI lối vào nhận mã khách từ bên gọi
    (`workspace_id` ở `/knowledge/*`, `store_id` ở `/chat`), SAU khi đã kiểm mã khách không rỗng.

    Chỉ có tác dụng ở `API_HMAC_MODE=enforce`: ở chế độ khác không có khoá riêng nào để ràng buộc (xem `hmac_auth`).
    Nhật ký ghi key id, không ghi mã khách được khai (giữ nhật ký khỏi danh sách khách).
    """
    if not hmac_auth.dang_cuong_che():
        return
    key_id = hmac_auth.key_id_xac_thuc.get()
    if not hmac_auth.tenant_duoc_phep(key_id, tenant):
        logging.getLogger("anser.hmac").warning("tenant: key_id=%s bị từ chối mã khách ngoài phạm vi (#367)", key_id or "-")
        raise HTTPException(status_code=403, detail="Forbidden")


def _coerce_identity(raw: str) -> Union[int, str]:
    """Giữ nguyên hình dạng: '7' -> 7, còn UUID thì để nguyên chuỗi."""
    try:
        return int(raw)
    except ValueError:
        return raw


def resolve_identity(
    req: ChatRequest, x_user_id: Optional[str], x_store_id: Optional[str]
) -> tuple[Union[int, str], Union[int, str]]:
    """
    Header thắng thân request khi có đủ cả hai.

    Trước đây header bắt buộc phải parse được thành int, nên UUID của Body
    logistics bị trả 400 ngay ở cửa. Giờ chấp cả hai dạng — cái nào vào thì
    giữ nguyên dạng đó, không ép qua lại.
    """
    if x_user_id and x_store_id:
        return _coerce_identity(x_user_id), _coerce_identity(x_store_id)
    return req.user_id, req.store_id


# ---------------------------------------------------------------------------
# Text Utilities
# ---------------------------------------------------------------------------

def clean_output(text: str) -> str:
    """
    Làm sạch output của model trước khi trả về Body.

    Bản Ngày 7 — sửa 3 lỗi của bản cũ:
      1. Regex <think>.*?</think> cần THẺ ĐÓNG. Khi model lặp tới hết token
         budget nó không kịp viết </think> -> regex không khớp -> toàn bộ nội
         suy lọt ra màn hình. Nay cắt cả trường hợp thẻ không đóng.
      2. Không chống lặp. Model lặp nguyên câu 12 lần vẫn đi thẳng ra ngoài.
      3. Trả chuỗi rỗng khi output toàn <think> -> Body hiện bong bóng trống.
    """
    if not text:
        return _EMPTY_FALLBACK

    # 1) Cắt khối <think> có đóng thẻ đầy đủ
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    # 2) Cắt <think> KHÔNG đóng thẻ (bị cắt giữa chừng vì hết token budget)
    text = re.sub(r"<think>.*$", "", text, flags=re.DOTALL | re.IGNORECASE)
    # 3) Cắt </think> mồ côi (model quên mở thẻ)
    text = re.sub(r"^.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)

    text = re.sub(r"```json\s*", "", text)
    text = re.sub(r"```", "", text)
    text = text.strip()

    text = _dedupe_lines(text)

    return text.strip() or _EMPTY_FALLBACK


_EMPTY_FALLBACK = (
    "Xin lỗi, tôi chưa tạo được câu trả lời cho câu này. "
    "Bạn thử hỏi lại ngắn gọn hơn giúp tôi nhé."
)

# Câu ngắn hơn ngưỡng này được phép lặp (ví dụ "Cảm ơn bạn.", dấu phân cách)
_DEDUPE_MIN_LEN = 40


def _dedupe_lines(text: str) -> str:
    """
    Bỏ dòng dài bị lặp. Giữ nguyên thứ tự, chỉ giữ lần xuất hiện đầu tiên.

    Không đụng tới output JSON (nhánh TECHNICAL) vì JSON có thể có dòng giống
    nhau hợp lệ.
    """
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return text

    seen = set()
    out = []
    for line in text.split("\n"):
        key = line.strip()
        if len(key) >= _DEDUPE_MIN_LEN:
            if key in seen:
                continue
            seen.add(key)
        out.append(line)
    return "\n".join(out)


def extract_user_content(full_text: str) -> str:
    match = re.search(r"\[USER REQUEST\]\s*(.*?)(?=\[|$)", full_text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return full_text


def web_search_fallback(query: str, max_results: int = 3) -> str:
    """
    Tra DuckDuckGo. Truy vấn đi qua `loc_truy_van_web` TRƯỚC KHI rời hệ thống.

    `decide_web_fallback` đã quyết định có tra web không, nhưng nó xét CHỦ ĐỀ,
    không xét nội dung gửi đi. AGENTS.md R2 cho đúng một ngoại lệ: "nguồn công
    khai, chỉ đọc, KHÔNG KÈM THAM SỐ CHỨA DỮ LIỆU KHÁCH" — cổng chủ đề chỉ thoả
    được vế đầu.

    Lọc ở ĐÂY chứ không ở chỗ gọi: còn chỗ gọi nào khác thêm vào sau này thì
    không phải nhớ lọc lại. Một lối ra, một lớp lọc.
    """
    from src.core.retrieval_policy import dinh_dang_ket_qua_web, loc_truy_van_web

    truy_van = loc_truy_van_web(query)
    if query and not truy_van:
        # `loc_truy_van_web` trả rỗng khi KHÔNG lọc sạch được (còn số tiền sau
        # khi lọc). Tra "" ra DuckDuckGo là một lời gọi vô nghĩa, và quay về gửi
        # bản gốc thì đảo ngược chính mục đích của chốt chặn.
        logger.info("Bỏ tra web: truy vấn không lọc sạch được dữ liệu (R2)")
        return ""
    if truy_van != query:
        logger.info(
            "Đã lọc số liệu khỏi truy vấn web trước khi gửi (R2)",
            extra={"query": truy_van[:120]},
        )
    # Log truy vấn ĐÃ LỌC, không log bản gốc: bản gốc chứa đúng thứ vừa lọc ra,
    # và log cũng là một nơi dữ liệu nằm lại.
    logger.info("Web fallback search started", extra={"query": truy_van[:120]})
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            results = list(ddgs.text(truy_van, max_results=max_results * 3, region="vn-vi"))   # lấy dư để còn chỗ đưa trang nhà nước lên
        if not results:
            return ""
        return dinh_dang_ket_qua_web(results, max_results)
    except Exception:
        logger.warning("Web fallback search failed: %s", loai_loi())
        return ""
