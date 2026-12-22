"""
tests/unit/agents/test_cau_hoi_noi_bo_vao_kho.py — câu hỏi về chính doanh nghiệp khách phải tới kho tài liệu.

Đo 22/12/2026 trên bộ đề `do_rag_eval.jsonl`, router chế độ từ khoá (ENV=SERVER): 13 trong 15 câu tự nhiên có đáp án trong kho bị xếp vào
hội thoại tự do, một câu vào báo cáo lãi lỗ vì "lỗi" khớp "lỗ". Hội thoại tự do không đọc tài liệu nào.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.agents.manager import SemanticRouter
from src.core.retrieval_policy import (
    dieu_nguoi_dung_da_noi,
    hoi_so_trong_so,
    phai_noi_khong_co_tai_lieu,
    phai_tim_trong_kho,
)
from src.core.tool_planner import _bo_dau

ROUTER = SemanticRouter(tu_nap_embedder=False)
BO_DE = Path(__file__).resolve().parents[3] / "offline_training" / "generated" / "do_rag_eval.jsonl"


def _nhanh(cau: str) -> str:
    return ROUTER.route_with_score(cau)["route"]


def _cau_tu_nhien_co_dap_an() -> list[str]:
    de = [json.loads(dong) for dong in BO_DE.read_text(encoding="utf-8").splitlines() if dong.strip()]
    cau = [d["cau_hoi"] for d in de if d["nhom"] == "tu_nhien" and d.get("co_tai_lieu", True)]
    assert len(cau) == 15
    return cau


@pytest.mark.parametrize("khong_dau", [False, True])
@pytest.mark.parametrize("xung_ho", ["bên mình", "shop mình", "cửa hàng mình", "bên em", "công ty em", "bọn mình", "cửa hàng của chúng tôi"])
def test_cau_tu_nhien_co_dap_an_toi_duoc_kho(xung_ho, khong_dau):
    """
    Tiêu chí của thay đổi này: ít nhất 12 trong 15 câu tự nhiên có đáp án trong kho phải vào nhánh tra tài liệu.

    Bộ đề chỉ viết "bên mình". Bản đầu của luật chỉ nhận đúng cụm đó: đổi sang "shop mình" thì còn 1/15 câu tới kho.
    """
    cau = [re.sub(r"(?:cửa hàng |của )?bên mình", xung_ho, c) for c in _cau_tu_nhien_co_dap_an()]
    cau = [_bo_dau(c) for c in cau] if khong_dau else cau
    lot = [c for c in cau if _nhanh(c) != "RETRIEVAL"]
    assert len(lot) <= 3, lot


@pytest.mark.parametrize("cau", [
    "phí ship nội thành bên mình là bao nhiêu",
    "Khách hạng vàng của cửa hàng bên mình được giảm mấy phần trăm?",
    "chính sách công nợ bên mình thế nào",
    "bên mình viết phiếu nhập theo quy trình nào",
    "phí ship nội thành là bao nhiêu",
    "kho em nhận hàng mấy giờ",
    "cua hang minh doi hang trong may ngay",
    "phí ship bên mình là 30.000 đồng hay 50.000 đồng",      # hội thoại tự do không có tài liệu để đối chiếu con số
    "phí ship bên mình mỗi đơn 30.000 đồng à",
    "tồn kho bên mình còn bao nhiêu dầu 5W30",       # kho tài liệu không có, nhưng nhánh này nói thẳng; hội thoại tự do thì đoán được
])
def test_cau_hoi_noi_bo_vao_nhanh_tra_tai_lieu(cau):
    kq = ROUTER.route_with_score(cau)
    assert (kq["route"], kq["method"]) == ("RETRIEVAL", "noi_bo"), kq


@pytest.mark.parametrize("cau", [
    "xin chào",
    "em chào anh, em ở công ty mình ạ",
    "em chao anh, em o cong ty minh a",
    "khách của mình hay quay lại vào cuối tháng",
    "bạn giúp được gì cho kho của tôi?",
    "viết giúp mình email xin lỗi khách của mình vì giao trễ",
    "Nhà xe của mình là Nhà xe Bình Minh, đã làm việc ba năm",
    "FOB là gì",
    "bảo hành là gì",
    "tên của tôi là gì",
    "cửa hàng của mình muốn dùng AI",
    "tóm tắt giúp mình đoạn này của công ty: Khách được đổi hàng trong 7 ngày.",
    "Webhook nhận yêu cầu hoàn tiền của cửa hàng tôi",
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


@pytest.mark.parametrize("cau, tu_choi", [
    # Hỏi quy định hay con số của cửa hàng: model không thể biết.
    ("phí ship nội thành bên mình là bao nhiêu", True),
    ("quy trình trả hàng bên mình thế nào", True),
    ("bên mình làm sao để được đổi hàng", True),
    ("phí tư vấn bên mình bao nhiêu", True),
    ("quy đổi điểm tích lũy bên mình thế nào", True),
    ("giờ mở cửa bên mình là khi nào", True),
    # Trò chuyện, xin ý kiến, luật chung: kho không có gì thì vẫn trả lời như hội thoại thường.
    ("làm thế nào để khách của mình quay lại nhiều hơn", False),
    ("bên mình nên giảm giá bao nhiêu cho dịp Tết", False),
    ("có cách nào giữ khách của mình không", False),
    ("bạn nhớ tên của tôi không", False),
    ("ý của mình là bước 2 làm gì tiếp", False),
    ("công ty tôi có phải xuất hoá đơn điện tử không", False),
    ("làm sao giảm phí vận chuyển cho shop mình", False),
    ("khách bên mình trả hàng thì hạch toán thế nào", False),
    # Không nói là của cửa hàng mình (Thành, PR #393).
    ("phí ship nội thành là bao nhiêu", False),
    ("iPhone bảo hành mấy năm", False),
    ("khách trả hàng thì hạch toán thế nào", False),
])
def test_chi_tu_choi_khi_hoi_quy_dinh_hay_con_so_cua_cua_hang(cau, tu_choi):
    assert phai_noi_khong_co_tai_lieu(cau) is tu_choi


@pytest.mark.parametrize("khong_dau", [False, True])
@pytest.mark.parametrize("cau, la_so", [
    ("hôm nay shop mình có bao nhiêu đơn", True),
    ("công nợ bên mình bao nhiêu", True),
    ("khách bên mình đang nợ bao nhiêu", True),
    ("bên mình bán được mấy đơn trong tuần này", True),
    ("bên mình có bao nhiêu đơn chưa giao", True),
    ("bên mình nợ nhà cung cấp bao nhiêu", True),
    # Cùng những từ đó nhưng hỏi quy định: câu trả lời nằm trong tài liệu.
    ("công nợ bên mình bao nhiêu ngày", False),
    ("hạn mức công nợ bên mình bao nhiêu", False),
    ("khách còn nợ bao nhiêu thì bên mình dừng giao hàng", False),
    ("tháng này bên mình giảm bao nhiêu tiền cho khách hạng vàng", False),
    ("năm nay bên mình nghỉ Tết mấy ngày", False),
    ("khách sỉ bên mình được nợ bao nhiêu", False),
    ("mua bao nhiêu đơn thì bên mình tặng quà", False),
])
def test_phan_biet_so_trong_so_voi_quy_dinh(cau, la_so, khong_dau):
    assert hoi_so_trong_so(_bo_dau(cau) if khong_dau else cau) is la_so


@pytest.mark.parametrize("cau, da_noi, co", [
    ("bên mình có mấy kho", "shop mình có 3 kho, 12 nhân viên", True),
    ("khách sỉ bên mình được nợ bao lâu", "Khách sỉ được nợ 30 ngày.", True),
    ("vừa nãy tôi nói bên mình có mấy kho", "shop mình có 3 kho, 12 nhân viên", True),
    ("vua nay toi noi ben minh co may kho", "shop mình có 3 kho, 12 nhân viên", True),
    ("bên mình có bao nhiêu nhân viên", "shop minh co 3 kho, 12 nhan vien", True),          # một bên gõ không dấu
    ("tài xế bên mình bị phạt bao nhiêu", "shop mình có 3 kho và 2 xe tải", False),
    ("tai xe ben minh bi phat bao nhieu", "shop minh co 3 kho va 2 xe tai", False),         # bỏ dấu thì "tài xế" và "xe tải" cùng tiếng
    ("hôm nay shop mình có bao nhiêu đơn", "hôm nay bán được 14 đơn rồi", True),
    ("hôm nay shop mình có bao nhiêu đơn", "hôm qua bán được 14 đơn", False),               # khác kỳ
])
def test_dieu_da_noi_phai_dung_viec_dang_hoi(cau, da_noi, co):
    assert dieu_nguoi_dung_da_noi(cau, [{"role": "user", "content": da_noi}]) == ([da_noi] if co else [])
