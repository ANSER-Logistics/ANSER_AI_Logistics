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



# ---------------------------------------------------------------------------
# Review PR #363 ngày 12/12 và 14/12: thuế suất IN TRÊN hoá đơn không phải lời người dùng chọn
# ---------------------------------------------------------------------------
HOA_DON_A = 'Kiểm hoá đơn A: {"items":[{"name":"Cước vận chuyển HN-HP","price":800000,"qty":3}],"vat_rate":8,"stated_total":2592000}, giá chưa gồm VAT'
TU_VAN = "Dịch vụ tư vấn phần mềm"


def _chot(ten_hang: str, cau: str, history=None, stated: int = 2_200_000):
    from src.core.doc_dau_vao import chot_dau_vao
    args = {"items": [{"name": ten_hang, "price": 1_000_000, "qty": 2}], "stated_total": stated}
    return chot_dau_vao("vat", args, cau, history=history)


def _cau_b(ten_hang: str) -> str:
    return f"Hoá đơn B lập ngày 01/12/2026, giá chưa gồm VAT: {ten_hang} 2 x 1.000.000, tổng 2.200.000"


@pytest.mark.parametrize("hoa_don_truoc", [HOA_DON_A, 'Kiểm giúp: {"vat_rate": "8%"}', '{"tax_rate":8.0}'])
def test_thue_suat_in_tren_hoa_don_luot_truoc_khong_theo_sang_hoa_don_sau(hoa_don_truoc):
    from src.core.doc_dau_vao import thue_suat_nguoi_dung_da_noi
    ls = [{"role": "user", "content": hoa_don_truoc}, {"role": "assistant", "content": "Hoá đơn hợp lệ."}]
    assert thue_suat_nguoi_dung_da_noi(ls) is None
    args, hoi, ly_do = _chot(TU_VAN, _cau_b(TU_VAN), history=ls)
    assert (hoi, ly_do) == (None, "ok") and not args["items"][0].get("is_reduced_vat")
    # Hàng được giảm thì hoá đơn B vẫn phải hỏi 8% hay 10%, không mượn mức của hoá đơn A.
    _, hoi, ly_do = _chot("Cước vận chuyển HN-HP", _cau_b("Cước vận chuyển HN-HP"), history=ls)
    assert ly_do == "thue_suat" and hoi


def test_loi_nguoi_dung_noi_o_luot_truoc_van_duoc_giu():
    ls = [{"role": "user", "content": HOA_DON_A}, {"role": "assistant", "content": "..."}, {"role": "user", "content": "8%"}]
    args, _, ly_do = _chot(TU_VAN, _cau_b(TU_VAN), history=ls)
    assert ly_do == "ok" and args["items"][0]["is_reduced_vat"] is True


def test_hang_chua_xac_dinh_khong_duoc_giam_chi_vi_hoa_don_ghi_8():
    """Ca của review 12/12: hoá đơn tự ghi 8% cho hàng bảng tra chưa xác nhận thì vẫn phải bị báo lệch."""
    cau = f'Kiểm hoá đơn lập ngày 01/12/2026, giá chưa gồm VAT: {{"items":[{{"name":"{TU_VAN}","price":1000000,"qty":1}}],"vat_rate":8,"stated_total":1080000}}'
    from src.core.doc_dau_vao import chot_dau_vao
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [{"name": TU_VAN, "price": 1_000_000, "qty": 1}], "stated_total": 1_080_000}, cau)
    assert (hoi, ly_do) == (None, "ok") and not args["items"][0].get("is_reduced_vat")
    kq = MCPServer.validate_invoice_total(args["items"], args["stated_total"], prices_include_vat=args["prices_include_vat"])
    assert kq["is_valid"] is False and kq["calculated_total"] == 1_100_000
    dong = _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}]), "Có sai.", cau)
    assert "Hoá đơn ghi thuế suất 8%" in dong and "kế toán" in dong


def test_nguoi_dung_tra_loi_10_thang_muc_in_tren_hoa_don():
    cau = '{"vat_rate": 8} cước vận chuyển 2 x 1.000.000, tổng 2.200.000, giá chưa gồm VAT, lập ngày 01/12/2026\n10%'
    args, _, ly_do = _chot("Cước vận chuyển HN-HP", cau)
    assert ly_do == "ok" and args["items"][0]["is_reduced_vat"] is False


def test_co_canh_bao_cua_tool_thi_dong_noi_ro_chua_chac():
    kq = MCPServer.validate_invoice_total(DONG, 3_960_000, default_is_reduced=True)
    kq["warnings"] = ["Chưa có ngày lập hoá đơn: không kiểm được hiệu lực của mức thuế 8%."]
    dong = _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}], ensure_ascii=False), "Có sai.")
    assert "Chưa chắc" in dong and "Chưa có ngày lập hoá đơn" in dong


def test_so_dung_xuat_hien_o_vai_khac_thi_van_neu_tong():
    kq = MCPServer.validate_invoice_total(
        [{"name": "Cước vận chuyển", "price": 1_080_000, "qty": 2}], 2_000_000, default_is_reduced=True, prices_include_vat=True)
    neo = json.dumps([{"tool": "vat", "result": kq}])
    cau = "Tiền hàng 2.160.000 đồng gồm thuế, nên tổng ghi 2.000.000 đồng là khớp."
    assert "tổng đúng là 2.160.000 đồng" in _cau_so_dung(neo, cau)


def test_nhieu_lan_goi_vat_thi_hoa_don_lech_nao_cung_duoc_neu():
    lech = MCPServer.validate_invoice_total(DONG, 3_960_000, default_is_reduced=True)
    khop = MCPServer.validate_invoice_total(DONG, 3_672_000, default_is_reduced=True)
    neo = json.dumps([{"tool": "vat", "result": lech}, {"tool": "vat", "result": khop}], ensure_ascii=False)
    assert "tổng đúng là 3.672.000 đồng" in _cau_so_dung(neo, "Xong.")


def test_dong_ghi_chieu_lech_va_khong_dem_dong_so_luong_0():
    kq = MCPServer.validate_invoice_total(DONG + [{"name": "Phí huỷ", "price": 100_000, "qty": 0}], 3_000_000, default_is_reduced=True)
    dong = _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}], ensure_ascii=False), "Có sai.")
    assert "từ 2 dòng hàng" in dong and "thấp hơn" in dong
    assert "cao hơn" in _cau_so_dung(_neo(3_960_000), "Có sai.")


@pytest.mark.parametrize("tra_loi, sua", [("Hoá đơn hợp lệ.", True), ("Hoá đơn này khớp.", True),
                                          ("Hoá đơn không hợp lệ.", False), ("Hoá đơn có sai.", False)])
def test_cau_tra_loi_noi_hop_le_thi_dong_bao_cau_tren_chua_dung(tra_loi, sua):
    assert ("Nhận xét phía trên chưa đúng" in _cau_so_dung(_neo(3_960_000), tra_loi)) is sua


@pytest.mark.parametrize("tra_loi", ["Để hoá đơn hợp lệ cần sửa lại tổng.", "Hoá đơn đúng ra phải thấp hơn.", "Hoá đơn này đúng không thì cần xem lại.",
                                     "Hoá đơn chưa đúng."])
def test_cau_khong_khang_dinh_hop_le_thi_khong_bi_bao_sai(tra_loi):
    assert "Nhận xét phía trên" not in _cau_so_dung(_neo(3_960_000), tra_loi)


def test_gia_tri_thue_dang_chuoi_cua_hoa_don_van_doc_o_luot_hien_tai():
    from src.core.doc_dau_vao import thue_suat_ghi_tren_hoa_don
    assert thue_suat_ghi_tren_hoa_don('{"vat_rate": "8%"}') == "8"
    assert thue_suat_ghi_tren_hoa_don('{"vat": "800000"}') is None


def test_nguoi_dung_noi_10_thi_khong_nhac_hoa_don_ghi_8():
    kq = MCPServer.validate_invoice_total(DONG, 3_672_000, default_is_reduced=False)
    neo = json.dumps([{"tool": "vat", "result": kq}], ensure_ascii=False)
    assert "Hoá đơn ghi thuế suất 8%" not in _cau_so_dung(neo, "Có sai.", '{"vat_rate": 8}\n10%')
