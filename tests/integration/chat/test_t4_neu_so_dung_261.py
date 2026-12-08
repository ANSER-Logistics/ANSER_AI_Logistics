"""
Hoá đơn lệch thì câu trả lời có tổng đúng, do mã viết (#261 ca T4). Số liệu là ca đo trong benchmark_integration (bịa).
"""

from __future__ import annotations

import json

import pytest

from src.api.routes.chat import _cau_so_dung
from src.core.mcp_server import MCPServer

DONG = [{"name": "Phí kiểm đếm, lưu kho bãi", "price": 500_000, "qty": 2}, {"name": "Cước vận chuyển HN-HP", "price": 800_000, "qty": 3}]


def _neo(stated_total) -> str:
    kq = MCPServer.validate_invoice_total(DONG, stated_total, default_is_reduced=True)
    return json.dumps([{"tool": "vat", "result": kq}], ensure_ascii=False)


def test_lech_ma_cau_tra_loi_khong_neu_so_thi_ma_neu():
    ra = _cau_so_dung(_neo(3_960_000), "Hoá đơn này có sai, thuế suất khai là 8%.")
    assert "tổng đúng là 3.672.000 đồng" in ra and "3.960.000" in ra and "lệch 288.000" in ra and "8%" in ra


@pytest.mark.parametrize("tra_loi", ["Tổng đúng là 3.672.000 đồng.", "Đúng ra 3,672,000đ.", "phải là 3672000"])
def test_cau_da_neu_tong_dung_thi_khong_lap(tra_loi):
    assert _cau_so_dung(_neo(3_960_000), tra_loi) == ""


def test_hoa_don_khop_hoac_khong_co_tong_thi_khong_viet_gi():
    assert _cau_so_dung(_neo(3_672_000), "Hợp lệ.") == ""
    assert _cau_so_dung(_neo(0), "Chưa rõ.") == ""


@pytest.mark.parametrize("neo", ["", "[TÀI LIỆU NỘI BỘ]\n[1] x", '{"a": 1}', '[{"tool": "quote", "result": {"is_valid": false}}]',
                                 '[{"tool": "vat", "result": {"error": "thiếu đơn giá", "is_valid": false, "stated_total": 5}}]'])
def test_du_lieu_khac_thi_khong_viet_gi(neo):
    assert _cau_so_dung(neo, "x") == ""
