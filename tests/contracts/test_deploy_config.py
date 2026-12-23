"""
tests/contracts/test_deploy_config.py — khoá hợp đồng giữa FILE TRIỂN KHAI và CODE.

VÌ SAO CÓ FILE NÀY
------------------
Ngày 13/08/2026, chạy test nội bộ qua HTTP thật phát hiện: `deploy/docker-compose.yml`
đặt biến `API_TOKEN`, còn `dependencies.py` đọc `API_AUTH_TOKEN`. Và
`require_api_token` BỎ QUA mọi kiểm tra khi biến nó đọc rỗng.

Hậu quả nếu triển khai đúng theo README: một Brain **không kiểm token nào**, đưa
thẳng ra Internet qua Cloudflare tunnel, trong khi người vận hành vừa bị `:?` bắt
điền token nên đinh ninh đã khoá. Không log nào kêu, không test nào đỏ — vì mọi
test đều chạy TestClient trong cùng tiến trình, nơi file compose không tồn tại.

Đây là loại lỗi mà test đơn vị về bản chất không thấy được: hai tạo tác đúng
riêng lẻ, sai khi ghép. Nên phải có một test đọc CẢ HAI và đối chiếu.
"""

from __future__ import annotations

import os
import pathlib
import re

import pytest

from src.api import hmac_auth

GOC = pathlib.Path(__file__).resolve().parents[2]
COMPOSE = GOC / "deploy" / "docker-compose.yml"
ENV_MAU = GOC / "deploy" / ".env.example"

# Biến compose đặt cho `brain` mà code CỐ Ý chưa đọc, kèm lý do. Danh sách này
# tồn tại để một biến chưa nối phải được KHAI BÁO, thay vì nằm im trông như đã
# chạy. Nối xong thì xoá khỏi đây.
CHUA_NOI: dict[str, str] = {
    # REDIS_URL đã nối 09/11/2026 (#15): engine.tao_task_registry() đọc nó.
    # VLLM_VISION_BASE_URL, VLLM_VISION_MODEL đã nối 09/11/2026 (#14):
    # VLLMServerClient.cho_vision() đọc cả hai.
}

# Biến đọc qua f-string nên quét bằng regex không thấy:
#     os.getenv(f"{prefix}MAX_CONCURRENT")  với prefix = f"ANSER_{name.upper()}_"
DOC_QUA_FSTRING = {
    "ANSER_TEXT_MAX_CONCURRENT",
    "ANSER_TEXT_MAX_QUEUE",
    "ANSER_TEXT_WAIT_TIMEOUT_S",
    "ANSER_VISION_MAX_CONCURRENT",
    "ANSER_VISION_MAX_QUEUE",
    "ANSER_VISION_WAIT_TIMEOUT_S",
    # `gioi_han_toc_do.doc_cau_hinh` đọc qua bảng TEN_BIEN rồi `env.get(ten)` (#218).
    "RATE_LIMIT_GPU_PER_MIN",
    "RATE_LIMIT_GPU_BURST",
    "RATE_LIMIT_TOOLS_PER_MIN",
    "RATE_LIMIT_TOOLS_BURST",
}

# Biến do thư viện/hệ điều hành đọc, không phải code mình.
# `API_HMAC_KEY_*`: `hmac_auth.nap_khoa()` đọc mọi biến có tiền tố đó (một biến một bên gọi), nên regex `getenv("TÊN")` không thấy.
# `API_HMAC_TENANTS_*`: `hmac_auth.nap_tenant()` cũng đọc theo tiền tố (#367).
# `OMP_NUM_THREADS`: OpenMP của torch đọc (#214).
NGOAI_CODE = {"ENV", "PYTHONPATH", "PYTHONUNBUFFERED", "TZ", "OMP_NUM_THREADS",
              *(f"API_HMAC_{loai}_{ben}{duoi}" for loai in ("KEY", "TENANTS") for ben in ("BODY", "N8N") for duoi in ("", "_2"))}


def _env_cua_brain() -> list[str]:
    """Tên biến trong khối `environment:` của service `brain`."""
    text = COMPOSE.read_text(encoding="utf-8")
    m = re.search(r"^  brain:.*?^    environment:\n(.*?)(?=^\s{4}\w|\Z)", text, re.S | re.M)
    assert m, "không tìm thấy khối environment của service 'brain' trong compose"
    return re.findall(r"^\s{6}([A-Z_][A-Z0-9_]*):", m.group(1), re.M)


def _env_code_doc() -> set[str]:
    """Mọi tên biến môi trường code đọc bằng chuỗi tường minh."""
    ra: set[str] = set()
    mau = (
        re.compile(r"getenv\(\s*[\"']([A-Z_][A-Z0-9_]*)[\"']"),
        re.compile(r"environ\.get\(\s*[\"']([A-Z_][A-Z0-9_]*)[\"']"),
        re.compile(r"environ\[\s*[\"']([A-Z_][A-Z0-9_]*)[\"']\s*\]"),
        # `nguong_p95._doc("P95_...", mặc định)`: đọc env + kiểm số > 0 (#9).
        re.compile(r"\b_doc\(\s*[\"']([A-Z_][A-Z0-9_]*)[\"']"),
    )
    for p in (GOC / "src").rglob("*.py"):
        noi_dung = p.read_text(encoding="utf-8")
        for rx in mau:
            ra |= set(rx.findall(noi_dung))
    return ra | DOC_QUA_FSTRING


# ---------------------------------------------------------------------------
# Xác thực — chỗ đã hỏng thật
# ---------------------------------------------------------------------------

def test_compose_dat_dung_ten_bien_token_ma_code_doc():
    """
    Đây là ca đã hỏng thật. Sai tên biến này không làm gì đổ — nó chỉ lặng lẽ
    TẮT xác thực trên một dịch vụ đang mở ra Internet.
    """
    from src.api import dependencies

    ten_code_doc = re.search(
        r"API_AUTH_TOKEN = os\.getenv\(\s*[\"'](\w+)[\"']",
        (GOC / "src" / "api" / "dependencies.py").read_text(encoding="utf-8"),
    )
    assert ten_code_doc, "không đọc được tên biến token trong dependencies.py"
    ten = ten_code_doc.group(1)
    assert ten in _env_cua_brain(), (
        f"compose phải đặt biến '{ten}' cho service brain — đó là tên code đọc. "
        f"Đặt tên khác là tắt xác thực mà không có dấu hiệu nào."
    )
    assert hasattr(dependencies, "API_AUTH_TOKEN")


def test_khong_kiem_token_khi_chua_dat_thi_health_phai_noi_ra():
    """
    `require_api_token` cho qua khi token rỗng — hợp lý lúc chạy máy mình. Nhưng
    trạng thái đó PHẢI nhìn thấy được từ ngoài, nếu không thì một lần đặt sai tên
    biến là mở toang mà không ai biết.
    """
    from fastapi.testclient import TestClient

    from src.api.main import app

    body = TestClient(app).get("/health").json()
    assert "auth_enabled" in body, "/health phải cho biết xác thực đang bật hay tắt"
    assert isinstance(body["auth_enabled"], bool)


def test_env_mau_co_khoa_token():
    assert "API_TOKEN=" in ENV_MAU.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Không để biến nào nằm im trông như đã chạy
# ---------------------------------------------------------------------------

def test_moi_bien_compose_dat_deu_duoc_code_doc_hoac_khai_bao_la_chua_noi():
    """
    Một biến compose đặt mà code không đọc là lời hứa suông: nó làm file triển
    khai đọc như thể tính năng đã có. Chưa nối thì phải ghi vào `CHUA_NOI` kèm
    lý do — người đọc compose có quyền biết cái gì thật, cái gì mới là dự định.
    """
    doc = _env_code_doc()
    treo = [x for x in _env_cua_brain()
            if x not in doc and x not in CHUA_NOI and x not in NGOAI_CODE]
    assert not treo, (
        f"compose đặt {treo} nhưng không chỗ nào trong src/ đọc. Nối vào code, "
        f"hoặc thêm vào CHUA_NOI kèm lý do."
    )


@pytest.mark.parametrize("ten", sorted(CHUA_NOI))
def test_bien_khai_bao_chua_noi_thi_dung_la_chua_noi(ten):
    """
    Chiều ngược lại: nối xong rồi mà quên xoá khỏi `CHUA_NOI` thì danh sách đó
    thành sai lệch, và lần sau không ai tin nó nữa.
    """
    assert ten not in _env_code_doc(), (
        f"'{ten}' nay đã được code đọc — xoá khỏi CHUA_NOI trong file test này."
    )
    assert CHUA_NOI[ten].strip(), f"'{ten}' phải kèm lý do vì sao chưa nối"


# Biến mà phép quét regex ở trên KHÔNG đủ để tin. Chúng nằm trong `getenv` của
# `serving.py` từ lâu, trong khi không caller nào gọi `VLLMServerClient`: đọc
# khác dùng (SRS chu kỳ 01 §BR-03). Mỗi biến trỏ tới phép thử chứng minh nó
# THỰC SỰ được dùng — server giả trên socket thật phải nhận được request.
NOI_CO_PHEP_THU: dict[str, str] = {
    "VLLM_BASE_URL": "tests/integration/runtime/test_engine_backend.py::test_generate_chat_thuc_su_goi_toi_vllm_server",
    "VLLM_MODEL": "tests/integration/runtime/test_engine_backend.py::test_generate_chat_thuc_su_goi_toi_vllm_server",
}


@pytest.mark.parametrize("ten", sorted(NOI_CO_PHEP_THU))
def test_bien_vllm_da_noi_co_phep_thu_thi_hanh(ten):
    """Phép thử được trỏ tới phải còn tồn tại và còn nhắc tới đúng biến đó."""
    duong, ten_test = NOI_CO_PHEP_THU[ten].split("::")
    noi_dung = (GOC / duong).read_text(encoding="utf-8")
    assert f"def {ten_test}(" in noi_dung, f"{NOI_CO_PHEP_THU[ten]} không còn"
    assert ten in noi_dung, f"{duong} không còn đặt {ten}"
    assert ten not in CHUA_NOI


def test_cau_hinh_compose_that_ra_dung_backend():
    """
    BR-03 yêu cầu 7. Trước đây `ENV: SERVER` rơi vào nhánh nạp model lên CUDA
    trong container Brain, vì mã chỉ rẽ ở `== "LOCAL"`. Đọc CHÍNH giá trị trong
    compose rồi cho qua `chon_backend`: text phải đi server, vision tắt có
    tuyên bố, và không có gì nạp trong tiến trình.
    """
    from src.core.engine import chon_backend

    text = COMPOSE.read_text(encoding="utf-8")

    def gia_tri(ten: str) -> str:
        m = re.search(rf"^\s{{6}}{ten}:\s*(\S+)", text, re.M)
        assert m, f"compose không đặt {ten} cho brain"
        return m.group(1)

    assert chon_backend(gia_tri("ENV"), gia_tri("VLLM_BASE_URL")) == ("server", "none")


def test_compose_dat_redis_url_thi_task_registry_dung_redis(monkeypatch):
    """
    Thay cho test cũ khoá chuyện "Redis chạy mà TASK_REGISTRY vẫn trong RAM"
    (#15, 09/11/2026). Giờ đúng chiều ngược lại: giá trị compose đặt cho
    `brain` phải làm registry chọn Redis — không thì compose dựng Redis vô ích
    và nhiều worker vẫn trả "Task not found".
    """
    pytest.importorskip("redis", reason="cần gói `redis` (requirements.txt)")
    from src.core import engine

    text = COMPOSE.read_text(encoding="utf-8")
    m = re.search(r"^\s{6}REDIS_URL:\s*(\S+)", text, re.M)
    assert m, "compose không đặt REDIS_URL cho brain"
    monkeypatch.setenv("REDIS_URL", m.group(1))
    assert isinstance(engine.tao_task_registry(), engine.RedisTaskRegistry)


# ---------------------------------------------------------------------------
# R5 — danh sách biến trong AGENTS.md phải là tên THẬT
# ---------------------------------------------------------------------------
# AGENTS.md §2 R5 liệt kê các biến "tham số phần cứng đọc từ biến môi trường".
# Soát 04/11/2026: BA trong TÁM tên đó không tồn tại trong code —
# `GPU_MEMORY_UTILIZATION`, `MAX_MODEL_LEN`, `QUANTIZATION`. Tên thật là
# `TEXT_GPU_FRACTION`, `TEXT_MAX_MODEL_LEN`, `TEXT_QUANTIZATION`.
#
# Một cái tên sai trong tài liệu cấu hình tệ hơn không ghi gì: ai đặt
# `GPU_MEMORY_UTILIZATION` trong .env sẽ thấy KHÔNG CÓ GÌ xảy ra và tin rằng
# mình đã cấu hình xong. Không ghi thì người ta đi đọc code.

AGENTS_MD = GOC / "AGENTS.md"

_MO_KHOI_R5 = "Mọi tham số phần cứng đọc từ biến môi trường"


def _bien_trong_khoi_r5() -> list[str]:
    """Tên biến trong khối mã của mục R5 trong AGENTS.md."""
    text = AGENTS_MD.read_text(encoding="utf-8")
    i = text.find(_MO_KHOI_R5)
    assert i != -1, "không tìm thấy mục R5 trong AGENTS.md"
    dau = text.find("```python", i)
    assert dau != -1, "mục R5 không còn khối ```python"
    cuoi = text.find("```", dau + len("```python"))
    khoi = text[dau + len("```python"):cuoi]
    return re.findall(r"^([A-Z_][A-Z0-9_]*)", khoi, re.M)


def test_moi_bien_r5_trong_agents_la_ten_that():
    """Mỗi tên trong khối R5 phải thực sự được `src/` đọc.

    Đây là phép kiểm mà nếu có từ trước thì ba cái tên sai kia không sống nổi
    tới 04/11/2026.
    """
    doc = _env_code_doc()
    treo = [x for x in _bien_trong_khoi_r5() if x not in doc]
    assert not treo, (
        f"AGENTS.md §R5 hứa {treo} nhưng không chỗ nào trong src/ đọc. "
        f"Sửa tên trong AGENTS.md cho khớp code, hoặc nối vào code."
    )


def test_khoi_r5_khong_rong():
    """Chốt chặn cho chính phép kiểm trên: nó lặp trên một danh sách.

    Khối R5 rỗng (hoặc regex không khớp nữa) làm `test_moi_bien_r5...` xanh
    suông. Đã gặp đúng lớp lỗi này ngày 04/11 ở một test khác — xem
    `tests/unit/core/test_agent_middleware.py::test_node_bi_chan_khong_nam_trong_danh_muc`.
    """
    bien = _bien_trong_khoi_r5()
    assert len(bien) >= 6, bien
    assert "TEXT_GPU_FRACTION" in bien
    assert "TEXT_MODEL_ID" in bien


def test_phan_vram_doc_tu_env_khong_hardcode(monkeypatch):
    """`gpu_memory_utilization` đến từ env, mặc định 0.55, và ĐỔI được.

    Tiêu chí nghiệm thu của R5: "chuyển từ GPU thuê sang máy tự sở hữu chỉ đổi
    .env, không sửa dòng code nào". Trước 04/11/2026 dòng này là hằng số 0.55 —
    con số đo trên L4 22,5GB — nên chuyển sang 3090 24GB thì phải sửa code.

    Kiểm cả hai chiều: thiếu biến thì giữ nguyên 0.55 (không đổi hành vi), và
    đặt biến thì giá trị phải đi theo (đọc rồi bỏ cũng là một cách hỏng).
    """
    import importlib

    from src.core import config as mod_config

    monkeypatch.delenv("TEXT_GPU_FRACTION", raising=False)
    importlib.reload(mod_config)
    assert mod_config.Config().vllm_config["gpu_memory_utilization"] == 0.55

    monkeypatch.setenv("TEXT_GPU_FRACTION", "0.80")
    importlib.reload(mod_config)
    assert mod_config.Config().vllm_config["gpu_memory_utilization"] == 0.80


def test_ten_phan_vram_giong_compose():
    """Cùng một tham số thì cùng một tên ở cả hai đường chạy (R4).

    Compose truyền `--gpu-memory-utilization=${TEXT_GPU_FRACTION:-0.62}` cho
    container vLLM. Nếu đường trong-tiến-trình đọc một tên KHÁC thì đặt biến
    một chỗ chỉ sửa được một nửa hệ thống, mà nửa còn lại không báo gì.
    """
    assert "TEXT_GPU_FRACTION" in COMPOSE.read_text(encoding="utf-8")
    assert "TEXT_GPU_FRACTION" in _env_code_doc()


# ---------------------------------------------------------------------------
# .env.example — mỗi khoá phải thực sự tới được một chỗ nào đó
# ---------------------------------------------------------------------------
# `.env.example` là thứ người triển khai COPY rồi điền. Một khoá nằm trong đó mà
# không đi tới đâu là lời hứa suông ở mức tệ nhất: người ta đặt giá trị, khởi
# động lại, và không có gì đổi — không lỗi, không cảnh báo.
#
# Soát 04/11/2026 tìm thấy đúng một ca như vậy, và nó đứt ở HAI chỗ cùng lúc:
# `P95_NGUONG_MS` / `P95_MS_MOI_TOKEN` được `src/core/nguong_p95.py` đọc và
# `Config.__init__` gán vào `self.p95_*`, nhưng (1) compose không truyền hai biến
# đó vào container `brain`, và (2) không nơi nào đọc `self.p95_*`. Chuỗi có bốn
# khâu và hỏng ở khâu 3 lẫn khâu 4.
#
# Phép kiểm cũ ở trên không thấy được: nó soi KHOÁ trong khối `environment:` của
# service `brain` — tức tên biến mà tiến trình Brain nhận. Đúng cho mục đích của
# nó, nhưng `.env.example` là một không gian tên KHÁC (những gì người ta gõ vào
# `.env`), và không có phép kiểm nào cho không gian tên đó.

# Khoá `.env.example` mà compose CỐ Ý không truyền, kèm nơi nó thật sự có tác
# dụng. Danh sách này là lời khai, không phải ngoại lệ miễn phí: mỗi dòng phải
# nói ai đọc biến đó.
#
# Rỗng từ #9 (17/11/2026): hai khoá P95 từng nằm đây, nay compose truyền đi và
# /health dùng chúng.
ENV_MAU_NGOAI_COMPOSE: dict[str, str] = {}


def _khoa_env_mau() -> list[str]:
    """Tên khoá trong deploy/.env.example."""
    return re.findall(r"^([A-Z_][A-Z0-9_]*)=", ENV_MAU.read_text(encoding="utf-8"), re.M)


def _khoa_compose_thay_the() -> set[str]:
    """Khoá .env mà compose thay thế vào, tức `${TEN}` ở bất kỳ service nào."""
    return set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", COMPOSE.read_text(encoding="utf-8")))


def test_moi_khoa_env_mau_den_duoc_mot_cho():
    """Khoá trong `.env.example` phải được compose truyền đi, hoặc được khai báo.

    Chú ý: đây là `${TEN}` ở MỌI service, không riêng `brain` — `TEXT_GPU_FRACTION`
    đi vào `command:` của container vLLM, và đó là một đích đến hợp lệ.
    """
    treo = [k for k in _khoa_env_mau()
            if k not in _khoa_compose_thay_the() and k not in ENV_MAU_NGOAI_COMPOSE]
    assert not treo, (
        f".env.example dạy người ta đặt {treo} nhưng compose không truyền đi đâu. "
        f"Nối vào compose, hoặc thêm vào ENV_MAU_NGOAI_COMPOSE kèm nơi nó có tác dụng."
    )


def test_moi_khoa_compose_can_deu_co_trong_env_mau():
    """Chiều ngược lại: compose đòi một khoá mà `.env.example` không khai.

    Với khoá dùng `${TEN:?...}` thì thiếu nó làm `docker compose up` chết ngay —
    đỡ hơn im lặng, nhưng người triển khai chỉ biết sau khi đã thử dựng.
    """
    thieu = [k for k in sorted(_khoa_compose_thay_the()) if k not in _khoa_env_mau()]
    assert not thieu, f"compose cần {thieu} nhưng .env.example không khai"


@pytest.mark.parametrize("ten", sorted(ENV_MAU_NGOAI_COMPOSE))
def test_khoa_khai_ngoai_compose_dung_la_ngoai_compose(ten):
    """Nối vào compose rồi mà quên xoá khỏi danh sách thì danh sách thành sai."""
    assert ten not in _khoa_compose_thay_the(), (
        f"'{ten}' nay đã được compose truyền — xoá khỏi ENV_MAU_NGOAI_COMPOSE."
    )
    assert ENV_MAU_NGOAI_COMPOSE[ten].strip(), f"'{ten}' phải kèm nơi nó có tác dụng"


def test_khong_con_thuoc_tinh_nguong_p95_chet_trong_config():
    """`Config` không được gán ngưỡng p95 mà không ai đọc.

    Trước 04/11/2026 `Config.__init__` gán `self.p95_nguong_ms` và
    `self.p95_ms_moi_token`, và không nơi nào trong repo đọc chúng. Để lại thì
    `Config` trông như đã áp ngưỡng NFR-03 trong khi service không kiểm gì.

    Test này đỏ theo CẢ HAI chiều, và chiều thứ hai mới là chiều đáng giá: nối
    ngưỡng vào /health thật thì nó cũng đỏ, buộc người làm quay lại xoá nó đi
    thay vì để một phép kiểm lỗi thời chặn việc đúng.
    """
    import inspect

    from src.core import config as mod_config

    nguon = inspect.getsource(mod_config)
    gan = [d for d in nguon.splitlines()
           if "self.p95_" in d and not d.lstrip().startswith("#")]
    assert not gan, (
        f"Config gán {gan}. Nếu p95 nay ĐƯỢC dùng thật thì xoá test này và ghi "
        f"rõ chỗ đọc; nếu chưa, đừng gán."
    )


# ---------------------------------------------------------------------------
# Biến ĐỔI HÀNH VI phải có mặt trong .env.example
# ---------------------------------------------------------------------------
# Chiều ngược của phép kiểm ở trên. Hai chiều, hai lớp lỗi khác nhau:
#
#   .env.example dạy đặt một biến không đi tới đâu  -> người ta đặt, không gì đổi
#   code đọc một biến triển khai không bao giờ đặt  -> tính năng chết, không ai biết
#
# Đo 04/11/2026: `src/` đọc 31 biến môi trường, 22 trong số đó không xuất hiện ở
# compose lẫn .env.example. Nhưng KHÔNG phải cả 22 đều đáng khai: phần lớn là núm
# tinh chỉnh có mặc định an toàn (`LOG_LEVEL`, `MAX_HISTORY_TURNS`, `KB_DEVICE`,
# `TEXT_REPETITION_PENALTY`). Đòi khai hết 22 là việc bận tay, không phải phép
# kiểm.
#
# Quy tắc hẹp hơn, và là quy tắc thật sự bắt lỗi: biến mà THIẾU NÓ ĐỔI HÀNH VI
# theo cách người vận hành không đoán được thì phải có trong .env.example.
#
# Không có cách máy móc nào phân biệt "núm tinh chỉnh" với "công tắc tính năng",
# nên đây là danh sách KHAI BÁO. Nó trung thực chừng nào mỗi dòng nói rõ thiếu nó
# thì hỏng cái gì.
DOI_HANH_VI: dict[str, str] = {
    "N8N_QUOTE_WEBHOOK_URL": (
        "Thiếu thì nhánh LOGISTICS trả lời 'Hệ thống báo giá chưa được nối với "
        "n8n' — nghiệp vụ ƯU TIÊN 1 (AGENTS §8) chết."
    ),
    "KB_WORKSPACE_ID": (
        "Phải khớp BRAIN_KB_WORKSPACE bên Body. Lệch thì Brain tra một kho, Body "
        "nạp vào kho khác, và không có lỗi nào — chỉ 'không tìm thấy tài liệu'."
    ),
    "N8N_TEMPLATES_DIR": (
        "Thiếu thì dùng catalog dự phòng; typeVersion có thể không khớp n8n của "
        "Body, và lỗi đó chỉ lộ ra lúc import workflow."
    ),
    "BODY_CALLBACK_URL": (
        "Đặt URL là BẬT một lời gọi ra ngoài mang theo câu trả lời của AI. Rỗng "
        "là tắt. Phải tài liệu hoá vì hậu quả của việc điền nó không hiển nhiên."
    ),
    "VLLM_VISION_BASE_URL": (
        "Rỗng thì vision tắt ở ENV=SERVER (đọc ảnh hoá đơn trả 503). Phải đặt "
        "CÙNG LÚC với `--profile vision`: đặt mà container không chạy thì /health "
        "báo degraded vĩnh viễn (#14)."
    ),
    "FUEL_PRICE_WARN_DAYS": (
        "Giá dầu cũ từ ngần này ngày thì báo giá có cảnh báo (mặc định 2). Compose "
        "không truyền thì AGENTS §3.1c nói 'đổi được bằng env' mà triển khai không đổi "
        "được; đặt sai thì dịch vụ không khởi động."
    ),
    "FUEL_PRICE_MAX_DAYS": (
        "Giá dầu cũ từ ngần này ngày thì /tools/quote trả 422, từ chối báo giá (mặc "
        "định 7). Đây là ngưỡng quyết định khi nào khách KHÔNG nhận được báo giá, nên "
        "phải đổi được khi triển khai."
    ),
    "KB_MAX_CHUNKS_PER_DOC": (
        "Trần số đoạn mỗi tài liệu nạp kho tri thức (mặc định 500, #210). Tài liệu "
        "vượt trần bị từ chối. Compose không truyền thì đặt trong deploy/.env không "
        "có tác dụng, container vẫn dùng 500 (Minh soát ra ở PR #322)."
    ),
    "KB_RELEVANCE_THRESHOLD": (
        "Điểm tối thiểu để một đoạn tài liệu được đưa vào câu trả lời (#34). Quyết định "
        "lúc nào hệ thống nói 'chưa có trong tài liệu'; trước 22/12/2026 compose không "
        "truyền nên không đổi được khi triển khai."
    ),
    "KB_RERANKER_MAX_LENGTH": (
        "Số token tối đa mỗi cặp (câu hỏi, đoạn) vào reranker (#214). Đổi độ trễ "
        "search() và có thể đổi recall; compose không truyền thì đặt trong deploy/.env "
        "không có tác dụng (Thành soát ra ở PR #322)."
    ),
}


@pytest.mark.parametrize("ten", sorted(DOI_HANH_VI))
def test_bien_doi_hanh_vi_co_trong_env_mau(ten):
    """Biến đổi hành vi phải có trong `.env.example`, và phải tới được container.

    Chỉ một trong hai là chưa đủ: có trong `.env.example` mà compose không truyền
    thì người ta đặt rồi không gì đổi (đúng lớp lỗi sửa ở 07131e6); compose
    truyền mà `.env.example` không ghi thì không ai biết tên biến mà đặt.
    """
    assert ten in _khoa_env_mau(), (
        f"'{ten}' đổi hành vi thật nhưng .env.example không ghi: "
        f"{DOI_HANH_VI[ten]}"
    )
    assert ten in _khoa_compose_thay_the(), (
        f"'{ten}' có trong .env.example nhưng compose không truyền đi đâu"
    )


@pytest.mark.parametrize("ten", sorted(DOI_HANH_VI))
def test_bien_doi_hanh_vi_duoc_code_doc(ten):
    """Và code phải thực sự đọc nó.

    Chiều này chặn việc danh sách trên thành nơi chứa tên biến đã bỏ: xoá tính
    năng mà quên xoá khỏi đây thì `.env.example` dạy người ta đặt một biến vô
    nghĩa, và phép kiểm còn lại vẫn xanh.
    """
    assert ten in _env_code_doc(), (
        f"'{ten}' nằm trong DOI_HANH_VI nhưng không chỗ nào trong src/ đọc. "
        f"Tính năng đã bỏ thì xoá khỏi đây, khỏi .env.example và khỏi compose."
    )


def test_danh_sach_doi_hanh_vi_khong_rong():
    """Chốt chống xanh suông cho hai phép kiểm tham số hoá ở trên.

    `parametrize` trên một dict rỗng sinh ra ZERO test và pytest vẫn xanh. Đã gặp
    đúng lớp lỗi này hai lần trong ngày 04/11 — xem 0c11d8f và 9efad94.
    """
    assert len(DOI_HANH_VI) >= 4
    assert all(ly_do.strip() for ly_do in DOI_HANH_VI.values())


# ---------------------------------------------------------------------------
# #35 — phiên bản vLLM và lượng tử hoá: compose phải khớp phần còn lại (R4)
# ---------------------------------------------------------------------------
# Trước 17/11/2026 `vllm-text` ghim `v0.8.5` và ép `--quantization=awq`, trong
# khi `requirements-gpu.txt` khai `vllm>=0.10.2,<0.12`, mọi phép đo (BR-04,
# BR-05) chạy 0.10.2–0.11.2, và `config.py` cố ý KHÔNG ép lượng tử hoá. Tức là
# chạy compose là chạy một cấu hình chưa ai đo. Không gì báo, vì file compose
# chưa từng được chạy.

REQ_GPU = GOC / "requirements-gpu.txt"


def _anh_vllm() -> list[str]:
    """Phiên bản của mọi image `vllm/vllm-openai:vX.Y.Z` trong compose."""
    return re.findall(r"image:\s*vllm/vllm-openai:v?(\S+)", COMPOSE.read_text(encoding="utf-8"))


def _so(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def test_moi_container_vllm_cung_mot_ban():
    anh = _anh_vllm()
    assert len(anh) >= 2, f"mong có vllm-text và vllm-vision, thấy {anh}"
    assert len(set(anh)) == 1, (
        f"compose ghim nhiều bản vLLM khác nhau: {sorted(set(anh))}. Một con số "
        "version không được tồn tại ở hai nơi lệch nhau (R4)."
    )


def test_ban_vllm_cua_compose_nam_trong_khoang_requirements_gpu():
    m = re.search(r"^vllm>=([\d.]+),<([\d.]+)", REQ_GPU.read_text(encoding="utf-8"), re.M)
    assert m, "requirements-gpu.txt không còn dòng `vllm>=a,<b`"
    san, tran = _so(m.group(1)), _so(m.group(2))
    for ban in _anh_vllm():
        assert san <= _so(ban) < tran, (
            f"compose dùng vLLM {ban}, ngoài khoảng {m.group(1)}..<{m.group(2)} mà "
            "requirements-gpu.txt (và mọi phép đo) dùng. Đổi một bên thì đổi cả hai."
        )


def test_compose_khong_ep_cung_luong_tu_hoa():
    """`--quantization` chỉ được đến từ `TEXT_QUANTIZATION` — cùng tên với
    đường trong tiến trình (`config.py`), mặc định rỗng để vLLM tự nhận."""
    text = COMPOSE.read_text(encoding="utf-8")
    ep_cung = re.findall(r"--quantization[= ](?!\$)[A-Za-z0-9_]+", text)
    assert not ep_cung, f"compose ép cứng lượng tử hoá: {ep_cung}"
    assert "--quantization=$$TEXT_QUANTIZATION" in text, (
        "compose phải truyền --quantization từ TEXT_QUANTIZATION (rỗng thì bỏ cờ)"
    )
    assert "TEXT_QUANTIZATION" in _env_code_doc(), "tên phải trùng với tên code đọc"
    assert re.search(r"^TEXT_QUANTIZATION=\s*$", ENV_MAU.read_text(encoding="utf-8"), re.M), (
        ".env.example phải khai TEXT_QUANTIZATION và để RỖNG mặc định"
    )


# ---------------------------------------------------------------------------
# .env.example không được nói hai điều ngược nhau (#273, review của Thành trên PR #277)
# ---------------------------------------------------------------------------
# Pilot phục vụ tên `anser-v5`. Một chú thích còn bảo chép `anser-v3-awq` ngay trên
# `TEXT_MODEL_DIR=anser-v5-awq` thì người dựng máy chép nhầm trọng số v3: `/health` vẫn
# xanh mà bóc yêu cầu chỉ 62/98 thay vì 91/98 (#176). Tương tự, chú thích về mặc định cũ
# (32768 / 0.62) bị bỏ lơ lửng trên một khoảng trống thì không biết nó nói về biến nào.


def test_chu_thich_tren_text_model_dir_khong_chi_trong_so_v3():
    """Khối chú thích ngay trên `TEXT_MODEL_DIR=` không được bảo chép v3.

    Chỉ khoá đúng khối này: server n8n thứ hai (#176) dùng v3 hợp lệ, chú thích của nó được nhắc v3.
    """
    dong = ENV_MAU.read_text(encoding="utf-8").splitlines()
    vi_tri = [i for i, s in enumerate(dong) if s.startswith("TEXT_MODEL_DIR=")]
    assert len(vi_tri) == 1, "cần đúng một dòng TEXT_MODEL_DIR= trong .env.example"
    i = vi_tri[0]
    assert dong[i] == "TEXT_MODEL_DIR=anser-v5-awq"
    while i > 0 and dong[i - 1].lstrip().startswith("#"):
        i -= 1
        assert "anser-v3-awq" not in dong[i], f".env.example dòng {i + 1}: chú thích trên TEXT_MODEL_DIR còn bảo chép anser-v3-awq"


def test_readme_deploy_khong_con_chi_trong_so_v3():
    noi_dung = (GOC / "deploy" / "README.md").read_text(encoding="utf-8")
    assert "anser-v3-awq" not in noi_dung


def test_env_mau_ket_thuc_bang_xuong_dong():
    assert ENV_MAU.read_bytes().endswith(b"\n"), ".env.example thiếu ký tự xuống dòng cuối tệp"


def test_chu_thich_mac_dinh_cu_phai_nam_ngay_tren_mot_khoa():
    """Chú thích nhắc 32768 hay 0.62 phải đi liền với khoá nó mô tả, không treo trên dòng trống."""
    dong = ENV_MAU.read_text(encoding="utf-8").splitlines()
    treo = []
    i = 0
    while i < len(dong):
        if not dong[i].lstrip().startswith("#"):
            i += 1
            continue
        dau = i
        while i < len(dong) and dong[i].lstrip().startswith("#"):
            i += 1
        khoi = dong[dau:i]
        if any("32768" in s or "0.62" in s for s in khoi):
            sau = dong[i] if i < len(dong) else ""
            if not re.match(r"^[A-Z][A-Z0-9_]*=", sau):
                treo.append(dau + 1)
    assert not treo, f".env.example có chú thích 32768/0.62 không đi liền một khoá, bắt đầu ở dòng {treo}"


# ---------------------------------------------------------------------------
# HMAC enforce qua compose (#394)
# ---------------------------------------------------------------------------
# Container `brain` chỉ thấy biến nào compose chuyển vào. `.env` khai đủ `API_HMAC_TENANTS_BODY` mà compose không chuyển thì
# `kiem_cau_hinh` vẫn ném lỗi và Brain không khởi động. Test HMAC khác tự đặt biến bằng `monkeypatch` nên không thấy.

def _brain_nhan(env_file: dict[str, str]) -> dict[str, str]:
    """Biến container `brain` nhận khi `.env` có `env_file`: đọc khối `environment`, thay `${X}`, `${X:-mặc định}`, `${X:?lỗi}`."""
    text = COMPOSE.read_text(encoding="utf-8")
    khoi = re.search(r"^  brain:.*?^    environment:\n(.*?)(?=^\s{4}\w|\Z)", text, re.S | re.M)
    assert khoi, "không tìm thấy khối environment của service 'brain' trong compose"

    def thay(m: re.Match[str]) -> str:
        return env_file.get(m[1]) or (m[3] if m[2] == ":-" else "")

    return {ten: re.sub(r"\$\{([A-Z_][A-Z0-9_]*)(?:(:[-?])([^}]*))?\}", thay, tho.strip())
            for ten, tho in re.findall(r"^\s{6}([A-Z_][A-Z0-9_]*):(.*)$", khoi.group(1), re.M)}


def _dat_bien_hmac_qua_compose(monkeypatch, env_file: dict[str, str]) -> None:
    for ten in [t for t in os.environ if t.startswith("API_HMAC_")]:
        monkeypatch.delenv(ten)
    for ten, gia_tri in _brain_nhan(env_file).items():
        if ten.startswith("API_HMAC_"):
            monkeypatch.setenv(ten, gia_tri)


def test_enforce_qua_compose_khoi_dong_duoc_khi_env_khai_du(monkeypatch):
    """Cả khoá đang dùng lẫn khoá xoay (`_2`) và mã khách của chúng phải tới được container. Bỏ một dòng trong compose là test đỏ."""
    env_file = {"API_HMAC_MODE": "enforce"}
    for ben, khach in (("BODY", "*"), ("N8N", "7,abc")):
        for duoi in ("", "_2"):
            env_file[f"API_HMAC_KEY_{ben}{duoi}"] = f"{ben}{duoi}".lower() * 16
            env_file[f"API_HMAC_TENANTS_{ben}{duoi}"] = khach
    _dat_bien_hmac_qua_compose(monkeypatch, env_file)

    hmac_auth.kiem_cau_hinh()

    assert set(hmac_auth.nap_khoa()) == {"body", "body-2", "n8n", "n8n-2"}
    assert hmac_auth.nap_tenant() == {"body": None, "body-2": None,
                                      "n8n": frozenset({"7", "abc"}), "n8n-2": frozenset({"7", "abc"})}


def test_enforce_qua_compose_khong_tu_coi_thieu_la_moi_khach(monkeypatch):
    """`.env` không khai mã khách thì vẫn từ chối khởi động: compose không được đặt mặc định `*` (#367)."""
    _dat_bien_hmac_qua_compose(monkeypatch, {"API_HMAC_MODE": "enforce", "API_HMAC_KEY_BODY": "k" * 32})

    with pytest.raises(RuntimeError, match="API_HMAC_TENANTS_"):
        hmac_auth.kiem_cau_hinh()
