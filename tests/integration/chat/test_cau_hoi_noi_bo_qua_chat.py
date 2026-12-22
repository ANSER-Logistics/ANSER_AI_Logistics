"""
tests/integration/chat/test_cau_hoi_noi_bo_qua_chat.py — câu hỏi nội bộ đi hết đường /chat với ROUTER THẬT (chế độ từ khoá, như ENV=SERVER).

Test đơn vị của router chỉ nói câu được xếp nhánh nào. Ở đây kiểm thứ người dùng nhận: có hỏi kho không, và khi kho không có thì nói gì.
"""

from __future__ import annotations

import pytest

from src.agents.manager import ManagerAgent, SemanticRouter
from src.core.knowledge import Passage
from src.core.prompts import Prompts
from src.core.retrieval_policy import KHONG_CO_TAI_LIEU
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
