"""
tests/unit/agents/test_cau_hoi_noi_bo_vao_kho.py — câu hỏi về chính doanh nghiệp khách phải tới kho tài liệu.

Đo 22/12/2026 trên bộ đề `do_rag_eval.jsonl`, router chế độ từ khoá (ENV=SERVER): 13 trong 15 câu tự nhiên có đáp án trong kho bị xếp vào
hội thoại tự do, một câu vào báo cáo lãi lỗ vì "lỗi" khớp "lỗ". Hội thoại tự do không đọc tài liệu nào.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.agents.manager import SemanticRouter
from src.core.retrieval_policy import la_cau_xin_tu_van, phai_tim_trong_kho

ROUTER = SemanticRouter(tu_nap_embedder=False)
BO_DE = Path(__file__).resolve().parents[3] / "offline_training" / "generated" / "do_rag_eval.jsonl"


def _nhanh(cau: str) -> str:
    return ROUTER.route_with_score(cau)["route"]


def test_bo_de_cau_tu_nhien_co_dap_an_toi_duoc_kho():
    """Tiêu chí của thay đổi này: ít nhất 12 trong 15 câu tự nhiên có đáp án trong kho phải vào nhánh tra tài liệu."""
    de = [json.loads(dong) for dong in BO_DE.read_text(encoding="utf-8").splitlines() if dong.strip()]
    cau = [d["cau_hoi"] for d in de if d["nhom"] == "tu_nhien" and d.get("co_tai_lieu", True)]
    toi_kho = [c for c in cau if _nhanh(c) == "RETRIEVAL"]
    assert len(cau) == 15
    assert len(toi_kho) >= 12, f"chỉ {len(toi_kho)}/15 câu tới kho; lọt: {sorted(set(cau) - set(toi_kho))}"


@pytest.mark.parametrize("cau", [
    "phí ship nội thành bên mình là bao nhiêu",
    "Khách hạng vàng của cửa hàng bên mình được giảm mấy phần trăm?",
    "chính sách công nợ bên mình thế nào",
    "bên mình viết phiếu nhập theo quy trình nào",
])
def test_cau_hoi_noi_bo_vao_nhanh_tra_tai_lieu(cau):
    kq = ROUTER.route_with_score(cau)
    assert (kq["route"], kq["method"]) == ("RETRIEVAL", "noi_bo"), kq


@pytest.mark.parametrize("cau", [
    "xin chào",
    "bạn giúp được gì cho kho của tôi?",
    "viết giúp mình email xin lỗi khách của mình vì giao trễ",
    "Nhà xe của mình là Nhà xe Bình Minh, đã làm việc ba năm",
    "FOB là gì",
])
def test_khong_hoi_tai_lieu_thi_van_la_hoi_thoai(cau):
    assert _nhanh(cau) == "GENERAL", cau


def test_van_ban_dan_vao_de_xu_ly_khong_bi_coi_la_cau_hoi():
    dan = "tóm tắt giúp tôi hợp đồng này của công ty mình: " + "Bên A giao hàng cho bên B theo lịch đã thống nhất. " * 12
    assert not phai_tim_trong_kho(dan)


@pytest.mark.parametrize("cau, nhanh", [
    ("báo giá xe 5 tấn từ kho bên mình đi Hải Phòng", "LOGISTICS"),
    ("tạo workflow gửi báo cáo tồn kho của cửa hàng mình mỗi sáng", "TECHNICAL"),
    ("quý vừa rồi bên mình lãi hay lỗ", "REPORT"),
    ("tuần này bên mình bán được bao nhiêu tiền hàng, doanh số thế nào", "DATA_INTERNAL"),
])
def test_nhanh_da_nhan_cau_thi_giu_nguyen(cau, nhanh):
    """Luật nội bộ chỉ xét câu ĐỊNH đi hội thoại tự do, không giành câu của nhánh khác."""
    assert _nhanh(cau) == nhanh


@pytest.mark.parametrize("cau, la_bao_cao", [
    ("Sản phẩm bị lỗi được đổi mới trong bao nhiêu ngày?", False),
    ("tháng trước lỗ bao nhiêu", True),
    ("mặt hàng nào đang lỗ", True),
])
def test_loi_khong_phai_lo(cau, la_bao_cao):
    assert (_nhanh(cau) == "REPORT") is la_bao_cao


@pytest.mark.parametrize("cau, xin", [
    ("làm thế nào để khách của mình quay lại nhiều hơn", True),
    ("bên mình nên nhập thêm mặt hàng gì cho dịp Tết", True),
    ("phí ship nội thành bên mình là bao nhiêu", False),
    ("quy trình trả hàng bên mình thế nào", False),
])
def test_phan_biet_xin_tu_van_voi_hoi_quy_dinh(cau, xin):
    assert la_cau_xin_tu_van(cau) is xin
