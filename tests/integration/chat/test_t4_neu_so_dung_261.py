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


def _ca_t4() -> dict:
    from offline_training.benchmark_integration import TESTS
    return next(t for t in TESTS if t["id"] == "T4")


def test_ca_t4_mot_luot_chay_toi_vat_va_ra_so_dung():
    """Hoá đơn dán vào đã ghi `"vat_rate": 8`: không hỏi lại thuế suất, tool `vat` chạy, dòng do mã viết ra có tổng đúng."""
    from src.core.doc_dau_vao import chot_dau_vao
    from src.core.vat_catalog import HIEU_LUC_DEN  # noqa: F401  (câu T4 ghi ngày lập trong hạn)

    cau = _ca_t4()["prompt"]
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [], "stated_total": 3_960_000}, cau)
    assert (hoi, ly_do) == (None, "ok")
    assert args["invoice_date"] == "2026-12-01" and all(i["is_reduced_vat"] is True for i in args["items"])
    kq = MCPServer.validate_invoice_total(args["items"], args["stated_total"], prices_include_vat=args["prices_include_vat"])
    dong = _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}]), "Hoá đơn có sai.")
    assert "3.672.000" in dong
    ok = {ten: kiem(dong, None) for ten, kiem in _ca_t4()["checks"]}
    assert ok["nêu số đúng"] and ok["phát hiện sai"]


def test_tieu_chi_phat_hien_sai_khong_qua_oan_nho_cau_hoi_lai_thue_suat():
    cau_hoi_lai = "Hàng này thuộc diện được giảm 8%... tính 8% sai thì bị truy thu, bạn chọn 8% hay 10%?"
    kiem = dict(_ca_t4()["checks"])["phát hiện sai"]
    assert not kiem(cau_hoi_lai, None)


def test_so_dung_nam_trong_so_dai_hon_khong_tinh_la_da_neu():
    neo = _neo(3_960_000)
    assert _cau_so_dung(neo, "Mã đơn 136720001 có sai.") != ""
    assert _cau_so_dung(neo, "Tổng đúng là 3.672.000 đồng.") == ""


@pytest.mark.parametrize("cau, muc", [
    ('{"items": [], "vat_rate": 8}', "8"),
    ('{"vat_rate": 10.0, "x": 1}', "10"),
    ('{"vat_rate": 8, "ghi_chu": "thuế 10%"}', None),       # hai mức: mâu thuẫn, hỏi lại
    ('vat_rate: 8', None),                                 # không có ngoặc kép: không phải khoá JSON
    ('{"vat_rate": 80}', None),
])
def test_thue_suat_ghi_san_trong_hoa_don_dan_vao(cau, muc):
    from src.core.doc_dau_vao import noi_thue_suat
    assert noi_thue_suat(cau) == muc

