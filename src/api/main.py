"""
src/api/main.py — Application factory.
Assembles FastAPI app with lifespan, middleware, and route modules.
This replaces the monolithic src/server.py.
"""

import asyncio
import logging
import math
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.api import gioi_han_toc_do, hmac_auth
from src.api.bao_cao_nen import kho_bao_cao
from src.api.dependencies import (
    API_AUTH_TOKEN,
    RUNTIME_PROFILE,
    auth_guard_hmac,
    runtime,
    thieu_token_o_trien_khai,
)
from src.api.gioi_han_than import GioiHanThanMiddleware
from src.api.gioi_han_toc_do import GioiHanTocDoMiddleware
from src.api.gioi_han_toc_do import kiem_cau_hinh as kiem_gioi_han_toc_do
from src.api.giu_tep_trong_ram import giu_trong_ram
from src.core import llm_suc_khoe, metrics, nguong_p95
from src.core.config import kb_max_chunks_per_doc
from src.core.engine import TASK_REGISTRY
from src.core.kiem_nap_model import KhoTriThucKhongChayDuoc
from src.core.serving import Overloaded

logger = logging.getLogger("projecta.api")
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]


# ---------------------------------------------------------------------------
# Lifespan: startup / shutdown
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup — nạp model là lười (trừ dựng máy khách vLLM, xem `dung_engine_som`); kiểm cấu hình xác thực.
    hmac_auth.kiem_cau_hinh()     # chế độ lạ, thiếu khoá hay khoá ngắn: từ chối khởi động (không in giá trị khoá)
    kiem_gioi_han_toc_do()        # hạn mức tốc độ hỏng: từ chối khởi động (đặt sai mà chạy tiếp là tưởng đã được bảo vệ)
    kb_max_chunks_per_doc()       # trần số đoạn mỗi tài liệu (#210) hỏng: từ chối khởi động, cùng lý do
    if thieu_token_o_trien_khai():
        # Cùng sự cố 13/08/2026: compose đặt sai TÊN biến token, Brain chạy mở mà không ai thấy. Trước 20/11/2026 chỉ
        # log CRITICAL và `/health.degraded`; chủ dự án chốt TỪ CHỐI KHỞI ĐỘNG: một dịch vụ mở cho bất kỳ ai tới được địa chỉ
        # của nó không phải trạng thái chạy được, và log không ai đọc thì không cứu được ai. Fail-closed như BR-34:
        # mọi `ENV` khác `LOCAL` (kể cả rỗng hay gõ sai) đều bị coi là triển khai.
        logger.critical(
            "API_AUTH_TOKEN TRỐNG khi ENV=%r (khác LOCAL): từ chối khởi động, vì MỌI route nghiệp vụ sẽ MỞ cho bất kỳ ai tới "
            "được Brain.",
            os.getenv("ENV", ""),
        )
        raise RuntimeError(
            "Từ chối khởi động: API_AUTH_TOKEN trống khi ENV khác LOCAL (mọi route nghiệp vụ sẽ mở cho bất kỳ ai). "
            "Đặt API_AUTH_TOKEN, hoặc ENV=LOCAL nếu chỉ chạy trên máy dev."
        )
    await runtime.dung_engine_som()   # model ở máy chủ vLLM thì /health nói đúng và thăm dò chạy ngay từ đầu
    # Thăm dò chủ động model (A21, #203): chỉ khi backend text là server vLLM và chu kỳ > 0.
    chu_ky = llm_suc_khoe.chu_ky_tham_do_s()
    tham_do = None
    if chu_ky > 0 and os.getenv("VLLM_BASE_URL", "").strip():
        tham_do = asyncio.create_task(llm_suc_khoe.vong_tham_do(
            lambda: getattr(runtime.engine, "server", None) if runtime.engine is not None else None, chu_ky))
    yield
    if tham_do is not None:
        tham_do.cancel()
    kho_bao_cao.dung()                # tiến trình con đang lập báo cáo không được sống lâu hơn Brain
    # Shutdown — close the shared HTTP client pool
    from src.core.utils import HttpClientPool
    await HttpClientPool.close()


# ---------------------------------------------------------------------------
# App Assembly
# ---------------------------------------------------------------------------

# `/openapi.json`, `/docs` và `/redoc` do FastAPI tự sinh, KHÔNG đi qua `auth_guard`: có
# `API_AUTH_TOKEN` rồi mà ba route này vẫn trả 200 (đo 15/11/2026, BR-34), và `/openapi.json` lộ toàn
# bộ lược đồ đầu vào của mọi route cho người không có token. Chỉ `ENV=LOCAL` (máy dev, không ra
# Internet) mới giữ chúng; mọi giá trị khác, kể cả giá trị gõ sai, là "triển khai" và tắt: lỗi gõ
# thì mất trang tài liệu chứ không lộ lược đồ (fail-closed). Không có biến bật lại: thêm một công tắc
# bảo mật là việc phải hỏi chủ dự án trước (AGENTS.md R2b mục 3).
_TAI_LIEU_TU_SINH = os.getenv("ENV", "").strip().upper() == "LOCAL"

app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if _TAI_LIEU_TU_SINH else None,
    redoc_url="/redoc" if _TAI_LIEU_TU_SINH else None,
    openapi_url="/openapi.json" if _TAI_LIEU_TU_SINH else None,
)

# Giới hạn tốc độ theo khách (#218): đăng ký TRƯỚC HMAC để nằm TRONG hơn nó, chạy sau khi HMAC đã đặt `key_id_xac_thuc`, và vẫn trước khi FastAPI đọc thân.
app.add_middleware(GioiHanTocDoMiddleware)
# HMAC (A6): đăng ký TRƯỚC các middleware khác để nằm TRONG cùng (chạy sau request-id, CORS). `/health` không cần chữ ký.
app.add_middleware(hmac_auth.HmacMiddleware, mien=frozenset({"/health"}))
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["POST", "GET", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Token", "X-User-Id", "X-Store-Id"],
)


def _dem_dung(request: Request, ma: int, o_dem: dict[str, int]) -> None:
    """
    Đếm lượt dùng công cụ. Đường dẫn lấy từ route ĐÃ KHỚP, không lấy từ URL: URL lạ có thể mang chữ do người gọi gõ (R2).
    Script kiểm và vận hành của nhóm gửi `X-Anser-Kiem` để không bị đếm thành khách dùng.
    """
    route = getattr(request.scope.get("route"), "path", "")
    if (request.method == "POST" and (route.startswith("/tools/") or route == "/mcp/tools/call")
            and "x-anser-kiem" not in request.headers):
        metrics.ghi_su_dung(route, ma, o_dem)


# Middleware: attach request ID
@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", os.urandom(8).hex())
    request.state.request_id = request_id
    o_dem = metrics.mo_o_dem()
    try:
        response = await call_next(request)
    except Exception:
        _dem_dung(request, 500, o_dem)      # lượt gặp lỗi vẫn là một lượt có người dùng
        raise
    response.headers["X-Request-ID"] = request_id
    _dem_dung(request, response.status_code, o_dem)
    return response


# Trần thân request (#210): đăng ký SAU CÙNG để nằm NGOÀI CÙNG — từ chối 413 trước khi bất kỳ lớp nào
# (HMAC đệm thân, FastAPI phân tích multipart) đọc tới thân. Xem docstring module.
app.add_middleware(GioiHanThanMiddleware)
# Tệp multipart ở lại trong RAM tới đúng trần trên, không tràn ra tệp tạm trên đĩa (#219, R2). Xem docstring module.
giu_trong_ram()


def _so_huu_han_hoac_chuoi(x):
    """NaN/Infinity -> chuỗi. JSON chuẩn không chứa được chúng."""
    if isinstance(x, float) and not math.isfinite(x):
        return str(x)
    if isinstance(x, dict):
        return {k: _so_huu_han_hoac_chuoi(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_so_huu_han_hoac_chuoi(v) for v in x]
    return x


# Handler 422 mặc định của FastAPI chép `input` của trường lỗi vào thân phản
# hồi. Trường lỗi là NaN/Infinity thì chính phản hồi 422 không render được ra
# JSON, và người gọi nhận 500 (QA 26/10, `/tools/vat` với `"price": NaN`).
# Giữ nguyên hình dạng `{"detail": [...]}`, chỉ đổi số không hữu hạn thành chuỗi.
@app.exception_handler(RequestValidationError)
async def handle_validation(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content=_so_huu_han_hoac_chuoi(jsonable_encoder({"detail": exc.errors()})),
    )


@app.exception_handler(KhoTriThucKhongChayDuoc)
async def handle_kho_tri_thuc_khong_chay(request: Request, exc: KhoTriThucKhongChayDuoc):
    """
    Model kho tri thức làm tiến trình con chết khi thử nạp (#289): Brain KHÔNG nạp nó, nên không chết theo.
    503 vì đây là môi trường chưa chạy được (sửa máy rồi khởi động lại), không phải lỗi của request; không Retry-After
    vì thử lại ngay không có ích. Mọi route chạm kho tri thức đi qua đây, không phải bắt ở từng route.
    """
    return JSONResponse(status_code=503, content={"error": "kho_tri_thuc_khong_chay", "detail": str(exc)})


# Quá tải KHÔNG phải lỗi máy chủ — nó là câu trả lời hợp lệ "đang bận, quay
# lại sau". Trả 500 ở đây khiến client retry ngay lập tức và làm tình hình tệ
# thêm; 503 kèm Retry-After nói cho client biết chờ bao lâu là đủ.
@app.exception_handler(Overloaded)
async def handle_overloaded(request: Request, exc: Overloaded):
    return JSONResponse(
        status_code=503,
        content={"error": "overloaded", "detail": str(exc),
                 "retry_after_s": exc.retry_after_s},
        headers={"Retry-After": str(exc.retry_after_s)},
    )


# Health endpoint (stays here — it's app-level, not domain-specific)
@app.get("/health")
async def health():
    # Thống kê điều tiết tải nằm ngay trong /health: chỉnh ngưỡng mà không đo
    # được hàng đợi thì chỉ là đoán. `peak_queued` và `rejected_total` là hai
    # con số quyết định nên nâng hay hạ max_concurrent.
    load: dict = {}
    engine = runtime.engine
    for name in ("text_guard", "vision_guard", "n8n_guard"):
        guard = getattr(engine, name, None)
        if guard is not None:
            load[name.replace("_guard", "")] = guard.snapshot()

    # Backend đang dùng (BR-03 yêu cầu 4, NFR-04). Chỉ THÊM trường: năm trường
    # Body đọc — status, degraded, engine_ready, vision_ready, load — giữ nguyên
    # tên và kiểu (PHAN_VIEC_CHU_KY_01 §6.2).
    backend: dict = {
        "text_backend": getattr(engine, "text_backend", None),
        "vision_backend": getattr(engine, "vision_backend", None),
    }
    # Lược đồ DB có khớp không. Mọi phương thức của MemoryManager đều bắt lỗi
    # rồi trả rỗng, nên thiếu bảng trông hệt như "chưa có dữ liệu" — người dùng
    # đọc được "chưa có cửa hàng" trong khi sự thật là lược đồ sai. Một dòng ở
    # đây biến lỗi câm thành lỗi nhìn ra ngay, cùng lý lẽ với `auth_enabled`.
    # Kết quả được MemoryManager nhớ lại nên không thêm truy vấn mỗi lần gọi.
    memory_schema_error = None
    memory_db = "not_loaded"      # MemoryManager nạp lười cùng text runtime
    if (mem := getattr(runtime, "memory", None)) is not None:
        memory_schema_error = mem.kiem_luoc_do()
        memory_db = mem.trang_thai_db

    auth_thieu = thieu_token_o_trien_khai()

    server_down = False
    server = getattr(engine, "server", None)
    if server is not None:
        # `health()` không bao giờ ném: vLLM chết thì Brain vẫn trả lời được.
        backend["vllm_server"] = await server.health()
        server_down = not backend["vllm_server"].get("ok", False)

    # Trạng thái tác vụ nền giữ ở đâu (#15). Redis lỗi thì registry đang lùi
    # về RAM — đúng với --workers 1, SAI với nhiều worker — nên tính vào
    # `degraded`, để người vận hành thấy trước khi khách thấy "Task not found".
    task_registry = TASK_REGISTRY.mo_ta()

    # vllm-vision qua HTTP (#14). Chết thì `degraded`, cùng lý lẽ với text: đọc
    # ảnh hoá đơn hỏng mà /health vẫn xanh là hỏng không triệu chứng.
    vision_server = getattr(engine, "vision_server", None)
    if vision_server is not None:
        backend["vllm_vision_server"] = await vision_server.health()
        server_down = server_down or not backend["vllm_vision_server"].get("ok", False)

    # Server text riêng cho n8n (#176). Chết thì `degraded` (mất tính năng sinh workflow) nhưng KHÔNG hạ mạch ngắt toàn cục của `/chat`.
    n8n_server = getattr(engine, "n8n_server", None)
    if n8n_server is not None:
        backend["vllm_n8n_server"] = await n8n_server.health()
        server_down = server_down or not backend["vllm_n8n_server"].get("ok", False)

    # p95 của 200 lượt gần nhất (#9, NFR-03). CHỈ ms/token "chưa đạt" mới hạ
    # `degraded`: nó đo sức khoẻ server (hàng đợi, batching, GPU tranh chấp).
    # Tổng ms chỉ báo cáo — câu trả lời dài vượt 5.000ms là chuyện đã biết.
    # "không đủ dữ liệu" (vừa khởi động, mock) KHÔNG hạ `degraded`, cũng
    # không báo đạt.
    p95 = metrics.p95_gan_day()

    return JSONResponse(
        {
            "status": "ok",
            "runtime_profile": RUNTIME_PROFILE,
            # Vision TẮT THEO THIẾT KẾ (ENV=SERVER, vision_backend "none") không
            # phải hỏng: không tính vào `degraded`. Nếu tính, cấu hình compose —
            # đúng cấu hình production dự kiến — sẽ báo hỏng vĩnh viễn ngay sau
            # lời gọi vision đầu tiên (QA 26/10). `vision_error` vẫn trả về để
            # người gọi biết lý do; `vision_backend` cho biết đây là chủ ý.
            # PHAN_VIEC §6.2 tách "tắt theo thiết kế" khỏi "hỏng".
            # Lược đồ DB sai TÍNH vào `degraded`: khác vision-tắt-theo-thiết-kế,
            # đây không phải chủ ý của ai cả. Lịch sử hội thoại không lưu được
            # là hỏng thật, chỉ là hỏng không có triệu chứng.
            "degraded": bool(
                runtime.engine_error or runtime.kb_error or server_down
                or memory_schema_error
                or auth_thieu
                or task_registry["redis_loi"]
                or (runtime.vision_error and backend["vision_backend"] != "none")
                or p95["muc"] == nguong_p95.CHUA_DAT
            ),
            **backend,
            "task_registry": task_registry,
            "p95": p95,
            "engine_ready": runtime.engine is not None,
            "kb_ready": runtime.kb is not None,
            "vision_ready": runtime.vision is not None,
            "engine_error": runtime.engine_error,
            "kb_error": runtime.kb_error,
            "vision_error": runtime.vision_error,
            "memory_schema_error": memory_schema_error,
            # `memory_schema_error: null` từng là câu trả lời cho cả "đủ bảng", "chưa đặt DATABASE_URL"
            # và "kết nối hỏng lúc kiểm". Trường này tách bốn trường hợp (BR-20); chỉ THÊM.
            "memory_db": memory_db,
            # Trạng thái xác thực phải NHÌN THẤY ĐƯỢC từ ngoài.
            #
            # `require_api_token` bỏ qua mọi kiểm tra khi API_AUTH_TOKEN rỗng —
            # hợp lý lúc chạy máy mình, nhưng nếu biến bị đặt sai tên lúc triển
            # khai thì Brain mở toang mà không có dấu hiệu nào. Đúng chuyện đã
            # xảy ra với compose ngày 13/08/2026. Một dòng ở /health biến lỗi
            # câm thành lỗi nhìn ra ngay.
            "auth_enabled": bool(API_AUTH_TOKEN),
            # HMAC (A6): chế độ, key id (KHÔNG có khoá) và bộ đếm theo lý do. Chỉ THÊM khoá.
            "hmac": hmac_auth.thong_ke(),
            # Chạy như bản triển khai (ENV khác LOCAL) mà không có token: kéo `degraded` lên và có dòng CRITICAL
            # lúc khởi động. Chỉ THÊM khoá; xem `thieu_token_o_trien_khai`.
            "auth_missing_in_deployment": auth_thieu,
            # Mạch ngắt model (A21): False = GPU/vLLM mất, `/chat` trả 503 `llm_unavailable`; `/tools/*` vẫn chạy. Chỉ THÊM khoá.
            "llm": llm_suc_khoe.trang_thai(),
            # Chốt chặn câu trả lời (số liệu, suy biến): số lượt bị chặn từ lúc khởi động, theo lý do (A13). Chỉ THÊM khoá.
            "guard": metrics.thong_ke_chan(),
            "rate_limit": gioi_han_toc_do.thong_ke(),
            "load": load,
        }
    )


# Register routers
from src.api.routes.bao_cao_nen import router as bao_cao_nen_router
from src.api.routes.chat import router as chat_router
from src.api.routes.documents import router as documents_router
from src.api.routes.knowledge import router as knowledge_router
from src.api.routes.tools import mcp_router
from src.api.routes.tools import router as tools_router

# `auth_guard` gắn Ở ĐÂY, một chỗ cho mọi router — xem docstring của nó.
#
# Ngắn gọn: gọi tay trong từng handler thì quên là không ai báo, và `GET /tools`
# lẫn `GET /api/v1/task/{id}` đã quên thật (15/08/2026). Danh sách dưới đây là
# chỗ DUY NHẤT quyết định cái gì cần token, nên thêm router mới mà bỏ quên
# `dependencies` thì nhìn ra ngay tại dòng thêm vào.
#
# `/health` KHÔNG nằm trong danh sách này (nó gắn thẳng vào `app`): nó phải trả
# lời được cả khi người hỏi chưa có token — đó là chỗ để biết Brain sống hay
# chết, và để nhìn `auth_enabled`.
_CAN_TOKEN = [Depends(auth_guard_hmac)]

app.include_router(chat_router, dependencies=_CAN_TOKEN)
app.include_router(documents_router, dependencies=_CAN_TOKEN)
app.include_router(bao_cao_nen_router, dependencies=_CAN_TOKEN)   # khám sổ kho chạy nền (#407)
app.include_router(tools_router, dependencies=_CAN_TOKEN)   # tầng tool tất định — n8n + agentic dùng chung
app.include_router(knowledge_router, dependencies=_CAN_TOKEN)  # nạp/tra cứu kho tri thức (RAG), có workspace
app.include_router(mcp_router, dependencies=_CAN_TOKEN)     # MCP bọc đúng manifest trên (không định nghĩa lại)
