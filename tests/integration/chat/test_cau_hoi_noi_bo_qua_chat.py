"""
tests/integration/chat/test_cau_hoi_noi_bo_qua_chat.py — câu hỏi nội bộ đi hết đường /chat với ROUTER THẬT (chế độ từ khoá, như ENV=SERVER).

Test đơn vị của router chỉ nói câu được xếp nhánh nào. Ở đây kiểm thứ người dùng nhận: có hỏi kho không, và khi kho không có thì nói gì.
"""

from __future__ import annotations

import pytest

from src.agents.manager import ManagerAgent, SemanticRouter
from src.core.knowledge import Passage
from src.core.prompts import Prompts
from src.core.retrieval_policy import (
    KHO_KHONG_TRA_DUOC,
    KHONG_CO_TAI_LIEU,
    NGUON_LOI_NGUOI_DUNG,
    SO_KHONG_NAM_TRONG_TAI_LIEU,
)
from tests.support.chat import _hoi, _KhoGia


@pytest.fixture
def router_that(moi_truong, monkeypatch):
    router = SemanticRouter(tu_nap_embedder=False)

    async def phan_loai(cau):
        kq = router.route_with_score(cau)
        return {"category": kq["route"], "score": kq["score"], "margin": kq["margin"], "method": kq["method"]}

    async def tra_loi_chung(task, history=None):
        return "Góp ý chung của trợ lý."

    monkeypatch.setattr(moi_truong, "analyze_task", phan_loai)
    monkeypatch.setattr(moi_truong, "answer_general", tra_loi_chung)
    return moi_truong


def _dat_kho(monkeypatch, passages) -> _KhoGia:
    from src.api import dependencies as deps

    kho = _KhoGia(passages=passages)
    monkeypatch.setattr(deps.runtime, "kb", kho, raising=False)
    return kho


def test_co_tai_lieu_thi_tra_loi_theo_tai_lieu(router_that, monkeypatch):
    kho = _dat_kho(monkeypatch, [Passage(text="Nội thành 25.000 đồng mỗi đơn.", source="chinh_sach.txt", score=0.9)])
    _hoi("phí ship nội thành bên mình là bao nhiêu")
    assert len(kho.calls) == 1, "trước 22/12/2026 câu này vào hội thoại tự do, kho không được hỏi lần nào"
    assert "25.000" in router_that.contexts[0]


def test_kho_khong_co_thi_noi_khong_co_chu_khong_doan(router_that, monkeypatch):
    _dat_kho(monkeypatch, [])
    assert _hoi("mức phụ cấp ăn trưa cho tài xế bên mình là bao nhiêu") == KHONG_CO_TAI_LIEU


def test_go_khong_dau_thi_nhac_go_co_dau_truoc_khi_doi_tai_lieu(router_that, monkeypatch):
    """Câu không dấu hay tìm sót tài liệu ĐÃ CÓ; chỉ nói "tải văn bản lên" là chỉ sai việc."""
    _dat_kho(monkeypatch, [])
    tra_loi = _hoi("phi ship noi thanh ben minh la bao nhieu")
    assert tra_loi.startswith(KHONG_CO_TAI_LIEU) and "gõ lại có dấu" in tra_loi


@pytest.mark.parametrize("cau", ["làm thế nào để khách của mình quay lại nhiều hơn", "bạn nhớ tên của tôi không"])
def test_khong_hoi_quy_dinh_ma_kho_khong_co_thi_van_tra_loi_nhu_thuong(router_that, monkeypatch, cau):
    kho = _dat_kho(monkeypatch, [])
    assert _hoi(cau) == "Góp ý chung của trợ lý."
    assert len(kho.calls) == 1


# ---------------------------------------------------------------------------
# Kho hỏng khác kho không có (Thành, PR #393)
# ---------------------------------------------------------------------------

class _KhoHong(_KhoGia):
    def search(self, workspace_id: str, query: str, top_k: int = 3, **kw):
        raise RuntimeError("mất kết nối")


@pytest.mark.parametrize("kho", [_KhoHong(), None], ids=["tim-bi-loi", "chua-khoi-tao-duoc"])
def test_kho_hong_thi_khong_bao_tai_tai_lieu_len(router_that, monkeypatch, kho):
    from src.api import dependencies as deps

    monkeypatch.setattr(deps.runtime, "kb", kho, raising=False)
    assert _hoi("phí ship nội thành bên mình là bao nhiêu") == KHO_KHONG_TRA_DUOC
    # Câu router gửi thẳng vào nhánh này, không qua luật "nội bộ", cũng vậy.
    monkeypatch.setattr(router_that, "analyze_task", _xep_thang_vao_tra_tai_lieu)
    assert _hoi("chính sách công nợ bên mình quy định thế nào") == KHO_KHONG_TRA_DUOC


async def _xep_thang_vao_tra_tai_lieu(cau):
    return {"category": "RETRIEVAL", "score": 1.0, "margin": 1.0, "method": "embedding"}


# ---------------------------------------------------------------------------
# Kho không có: nói đúng thứ đang thiếu (Thành, PR #393)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cau", ["hôm nay shop mình có bao nhiêu đơn", "công nợ bên mình bao nhiêu", "tồn kho bên mình còn bao nhiêu dầu 5W30"])
def test_hoi_so_trong_so_thi_chi_sang_bao_cao(router_that, monkeypatch, cau):
    _dat_kho(monkeypatch, [])
    assert _hoi(cau) == SO_KHONG_NAM_TRONG_TAI_LIEU


@pytest.mark.parametrize("cau", ["làm sao giảm phí vận chuyển", "khách trả hàng thì hạch toán thế nào"])
def test_kien_thuc_chung_thi_tra_loi_nhu_thuong(router_that, monkeypatch, cau):
    _dat_kho(monkeypatch, [])
    assert _hoi(cau) == "Góp ý chung của trợ lý."


@pytest.mark.parametrize("cau", ["iPhone bảo hành mấy năm", "phí ship nội thành là bao nhiêu"])
def test_hoi_mot_muc_ma_khong_noi_cua_ai_thi_tra_loi_kem_luu_y(router_that, monkeypatch, cau):
    """Không từ chối, nhưng người hỏi cửa hàng mình không được đọc con số chung của model như quy định của cửa hàng."""
    _dat_kho(monkeypatch, [])
    tra_loi = _hoi(cau)
    assert tra_loi.startswith("Góp ý chung của trợ lý.")
    assert "không phải quy định của cửa hàng bạn. Kho tài liệu chưa có văn bản" in tra_loi


def _tin(role: str, content: str) -> dict:
    return {"role": role, "content": content}


def test_nguoi_dung_da_noi_o_luot_truoc_thi_tra_loi_theo_do(router_that, monkeypatch):
    _dat_kho(monkeypatch, [])
    router_that.answer = "Bên bạn có 12 nhân viên."
    lich_su = [_tin("user", "Shop mình có 3 kho, 12 nhân viên. Phí ship bên mình 25k"), _tin("assistant", "Tôi đã ghi nhận.")]
    assert _hoi("bên mình có bao nhiêu nhân viên", lich_su) == f"Bên bạn có 12 nhân viên.\n\n{NGUON_LOI_NGUOI_DUNG}"
    assert "12 nhân viên" in router_that.contexts[0] and "25k" not in router_that.contexts[0], "chỉ đưa câu có liên quan"


def test_cau_xin_y_kien_khong_bi_go_vao_dieu_da_noi(router_that, monkeypatch):
    """Lịch sử chỉ thay cho lời từ chối. Câu xin ý kiến thì hội thoại thường trả lời tốt hơn là đọc lại lời người dùng."""
    _dat_kho(monkeypatch, [])
    lich_su = [_tin("user", "khách của mình ít quay lại sau tháng đầu")]
    assert _hoi("làm thế nào để khách của mình quay lại nhiều hơn", lich_su) == "Góp ý chung của trợ lý."


def test_hoi_khong_noi_cua_ai_ma_da_noi_truoc_do_thi_khong_goi_la_kien_thuc_chung(router_that, monkeypatch):
    _dat_kho(monkeypatch, [])
    router_that.answer = "Phí ship nội thành là 25.000 đồng."
    tra_loi = _hoi("phí ship nội thành là bao nhiêu", [_tin("user", "phí ship bên mình 25k một đơn")])
    assert tra_loi == f"Phí ship nội thành là 25.000 đồng.\n\n{NGUON_LOI_NGUOI_DUNG}"


def test_so_model_bia_van_bi_chan_khi_tra_loi_theo_lich_su(router_that, monkeypatch):
    _dat_kho(monkeypatch, [])
    router_that.answer = "Phí ship bên bạn là 30.000 đồng."
    tra_loi = _hoi("phí ship bên mình là bao nhiêu", [_tin("user", "phí ship bên mình 25k một đơn")])
    assert "30000 không tìm thấy trong dữ liệu" in tra_loi


@pytest.mark.parametrize("lich_su", [
    [_tin("assistant", "Phí ship bên bạn thường là 30.000 đồng.")],         # lời model đoán không phải căn cứ
    [_tin("user", "phí ship bên mình là bao nhiêu"), _tin("assistant", KHONG_CO_TAI_LIEU)],      # hỏi lại lần hai
    [_tin("user", "phí ship bên mình hơi cao")],                            # có nhắc, không có con số
    [_tin("user", "shop mình có 3 kho, 12 nhân viên")],                     # chuyện khác
], ids=["loi-tro-ly", "cau-hoi-cu", "khong-co-so", "chuyen-khac"])
def test_lich_su_khong_co_cau_tra_loi_thi_van_noi_khong_co(router_that, monkeypatch, lich_su):
    _dat_kho(monkeypatch, [])
    assert _hoi("phí ship bên mình là bao nhiêu", lich_su) == KHONG_CO_TAI_LIEU


# ---------------------------------------------------------------------------
# Chốt neo số và con số người dùng tự nêu (Thành, PR #393)
# ---------------------------------------------------------------------------

_MIEN_PHI_SHIP = Passage(text="Miễn phí ship cho đơn từ 500.000 đồng. Dưới mức đó thu 25.000 đồng.", source="chinh_sach.txt", score=0.9)


@pytest.mark.parametrize("cau, tra_loi_model", [
    ("đơn 2.500.000 đồng bên mình có được miễn phí ship không", "Có. Đơn 2.500.000 đồng được miễn phí ship."),
    ("đơn 2,5 triệu bên mình có được miễn phí ship không", "Có. Đơn 2.500.000 đồng được miễn phí ship."),
    ("đơn 2.500.000 đồng bên mình được miễn phí ship đúng không", "Đúng. Đơn 2.500.000 đồng được miễn phí ship."),
    ("phí ship cho đơn 2.500.000 đồng bên mình là bao nhiêu", "Miễn phí, vì 2.500.000 đồng vượt mức 500.000 đồng."),
])
def test_nhac_lai_gia_tri_don_thi_khong_bi_chan(router_that, monkeypatch, cau, tra_loi_model):
    _dat_kho(monkeypatch, [_MIEN_PHI_SHIP])
    router_that.answer = tra_loi_model
    assert _hoi(cau).startswith(tra_loi_model)


@pytest.mark.parametrize("cau, tra_loi_model", [
    ("đơn 2.500.000 đồng bên mình có được miễn phí ship không", "Có, và được giảm thêm 100.000 đồng."),    # số không ở đâu cả
    # Gật theo mức phí sai của người hỏi (tài liệu ghi 25.000), hỏi kiểu nào cũng vậy.
    ("phí ship bên mình là 30.000 đồng đúng không", "Đúng, phí ship là 30.000 đồng."),
    ("phí ship bên mình là 30.000 đồng hay 50.000 đồng", "Phí ship là 30.000 đồng."),
    ("sao phí ship bên mình lại là 30.000 đồng", "Phí ship là 30.000 đồng theo quy định."),
    ("phí ship bên mình mỗi đơn 30.000 đồng à", "Đúng, mỗi đơn 30.000 đồng."),
    ("phí ship bên mình 30.000 đồng phải không", "Phí ship là 30.000 đồng, miễn phí cho đơn từ 500.000 đồng."),     # kèm một số thật của tài liệu
])
def test_so_bia_va_gat_theo_so_sai_van_bi_chan(router_that, monkeypatch, cau, tra_loi_model):
    _dat_kho(monkeypatch, [_MIEN_PHI_SHIP])
    router_that.answer = tra_loi_model
    assert "không tìm thấy trong dữ liệu" in _hoi(cau)


# ---------------------------------------------------------------------------
# Prompt của nhánh tra tài liệu
# ---------------------------------------------------------------------------

def test_prompt_tra_tai_lieu_khong_cho_dung_kien_thuc_rieng():
    """Bản trước dặn "nếu không liên quan thì dùng kiến thức của bạn" và cấm nói là tài liệu không có thông tin."""
    p = " ".join(Prompts.RETRIEVAL_SYSTEM.split())
    assert "dùng kiến thức của bạn" not in p and "Không bình luận về việc tài liệu" not in p
    assert "CHỈ trả lời bằng thông tin có trong TÀI LIỆU" in p
    assert "tài liệu tìm được chưa nói về việc này" in p


@pytest.mark.asyncio
async def test_khong_co_ngu_canh_thi_khong_dung_prompt_chi_theo_tai_lieu():
    """Câu luật thuế tra web không ra gì: `chat.py` gắn lưu ý "dựa vào kiến thức của mô hình", nên prompt phải cho phép đúng điều đó."""
    da_gui: list[str] = []

    class _Engine:
        async def generate_chat(self, system, user, max_tokens, temperature, **kw):
            da_gui.append(system)
            return "ok"

    m = ManagerAgent.__new__(ManagerAgent)
    m.engine, m.name, m.kb = _Engine(), "manager", None
    await m.answer_retrieval("thuế môn bài là gì", context="")
    await m.answer_retrieval("thuế môn bài là gì", context="ĐOẠN A")
    assert da_gui[0] == Prompts.GENERAL_SYSTEM
    assert da_gui[1] == Prompts.RETRIEVAL_SYSTEM.format(context="ĐOẠN A")


# ---------------------------------------------------------------------------
# Câu router chuyển sang tra kho (#393) mà được phép tra web: vẫn qua chốt lọc truy vấn (#385)
# ---------------------------------------------------------------------------

def test_cau_noi_bo_duoc_tra_web_nhung_loc_khong_sach_thi_khong_goi_web(router_that, monkeypatch):
    from src.api.routes import chat as chat_mod
    from src.core.retrieval_policy import KHONG_GUI_TRA_CUU

    da_goi = []
    monkeypatch.setattr(chat_mod, "web_search_fallback", lambda q: da_goi.append(q) or "")
    kho = _dat_kho(monkeypatch, [])
    cau = "shop mình nợ bảo hiểm xã hội 3 củ thì làm thủ tục gì"
    assert SemanticRouter(tu_nap_embedder=False).route_with_score(cau)["method"] == "noi_bo"

    assert _hoi(cau).endswith(KHONG_GUI_TRA_CUU)
    assert len(kho.calls) == 1 and not da_goi
