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


# ---------------------------------------------------------------------------
# Review PR #363 ngày 22/12: mức của dòng này không được áp sang dòng khác, mức 10 in trên tờ đang kiểm thắng lựa chọn cũ
# ---------------------------------------------------------------------------
def _hoa_don(*dong, stated, **chung) -> str:
    """dong = (tên, giá, mức) — mức None thì dòng không ghi."""
    items = [{"name": t, "price": g, "quantity": 1, **({} if m is None else {"vat_rate": m})} for t, g, m in dong]
    return "Kiểm hoá đơn lập ngày 01/12/2026, giá chưa gồm VAT: " + json.dumps({"items": items, "stated_total": stated, **chung}, ensure_ascii=False)


def _chay(cau: str, stated: int, history=None):
    from src.core.doc_dau_vao import chot_dau_vao
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [], "stated_total": stated}, cau, history=history)
    if hoi:
        return None, hoi, ly_do, ""
    kq = MCPServer.validate_invoice_total(args["items"], args["stated_total"], prices_include_vat=args["prices_include_vat"])
    return kq, hoi, ly_do, _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}], ensure_ascii=False), "Xong.", cau)


NOI_DIA, QUOC_TE, NUOC = "Cước vận chuyển nội địa", "Cước vận chuyển quốc tế", "Nước sạch"


@pytest.mark.parametrize("muc_1, ten_2, muc_2, tong", [(8, QUOC_TE, 0, 6_080_000), (8, NUOC, 5, 6_330_000), (10, QUOC_TE, 0, 6_100_000),
                                                     (8, QUOC_TE, "KCT", 6_080_000), (8, QUOC_TE, "0%", 6_080_000)])
def test_co_muc_khac_8_va_10_thi_khong_tinh_lai_va_khong_bao_lech(muc_1, ten_2, muc_2, tong):
    cau = _hoa_don((NOI_DIA, 1_000_000, muc_1), (ten_2, 5_000_000, muc_2), stated=tong)
    _, hoi, ly_do, dong = _chay(cau, tong)
    assert ly_do == "thue_suat_khac" and "không tính lại" in hoi and dong == ""


@pytest.mark.parametrize("chung, muc", [({"vat_rate": 10}, None), ({}, 10)])
def test_muc_10_in_tren_hoa_don_dang_kiem_thang_lua_chon_cu(chung, muc):
    ls = [{"role": "user", "content": HOA_DON_A}, {"role": "assistant", "content": "..."}, {"role": "user", "content": "8%"}]
    cau = _hoa_don((TU_VAN, 1_000_000, muc), stated=1_100_000, **chung)
    kq, _, ly_do, dong = _chay(cau, 1_100_000, history=ls)
    assert ly_do == "ok" and kq["is_valid"] is True and dong == ""


def test_hai_muc_8_va_10_tinh_theo_tung_dong():
    cau = _hoa_don((NOI_DIA, 1_000_000, 8), (TU_VAN, 1_000_000, 10), stated=2_180_000)
    kq, _, ly_do, _ = _chay(cau, 2_180_000)
    assert ly_do == "ok" and kq["is_valid"] is True
    # Người dùng trả lời một mức cho cả tờ: dòng đã in 10% vẫn tính 10%.
    kq, _, ly_do, _ = _chay(cau + "\n8%", 2_180_000)
    assert ly_do == "ok" and kq["is_valid"] is True


def test_dong_in_8_ma_chua_du_can_cu_trong_to_nhieu_muc_thi_noi_ro():
    cau = _hoa_don((TU_VAN, 1_000_000, 8), ("Phí hồ sơ", 1_000_000, 10), stated=2_180_000)
    kq, _, ly_do, dong = _chay(cau, 2_180_000)
    assert ly_do == "ok" and kq["is_valid"] is False and "Hoá đơn ghi thuế suất 8%" in dong


@pytest.mark.parametrize("gia_tri, muc", [(80_000, None), ("80.000", None), ("800000", None), (0.08, "8"), (0.1, "10"), ("8 %", "8"), (None, None)])
def test_khoa_vat_co_the_la_tien_thue(gia_tri, muc):
    from src.core.doc_dau_vao import thue_suat_ghi_tren_hoa_don
    cau = json.dumps({"vat": gia_tri})
    assert thue_suat_ghi_tren_hoa_don(cau) == muc
    # Số tiền thuế không được làm tờ bị coi là "mức khác". (Lưới số bỏ sót vẫn có thể hỏi lại về số đó, việc này không đổi.)
    assert _chay(_hoa_don((TU_VAN, 1_000_000, None), stated=1_100_000, vat=gia_tri), 1_100_000)[2] != "thue_suat_khac"


@pytest.mark.parametrize("khoa", ["vatRate", "taxRate", "thuế suất"])
def test_ten_khoa_thue_viet_kieu_khac_cung_duoc_doc(khoa):
    cau = json.dumps({"items": [{"name": NOI_DIA, "price": 1, khoa: 8}, {"name": QUOC_TE, "price": 1, khoa: 0}]}, ensure_ascii=False)
    from src.core.doc_dau_vao import muc_in_theo_dong
    assert muc_in_theo_dong(cau) == ["8", "khac"]


@pytest.mark.parametrize("muc_1, muc_2, tra_loi, tong", [(10, None, "8%", 2_180_000), (8, None, "8%", 2_160_000), (8, None, "10%", 2_200_000)])
def test_to_ghi_dong_co_dong_khong_thi_cau_tra_loi_khong_de_muc_10_da_in(muc_1, muc_2, tra_loi, tong):
    cau = _hoa_don((NOI_DIA, 1_000_000, muc_1), ("Dầu nhớt", 1_000_000, muc_2), stated=tong)
    kq, _, ly_do, _ = _chay(cau + "\n" + tra_loi, tong)
    assert ly_do == "ok" and kq["calculated_total"] == tong


def test_bang_tra_het_han_nguoi_dung_chon_10_thi_tinh_duoc_to_hai_muc():
    cau = _hoa_don((NOI_DIA, 1_000_000, 8), ("Dầu nhớt", 1_000_000, 10), stated=2_200_000).replace("01/12/2026", "05/01/2027")
    kq, _, ly_do, _ = _chay(cau + "\ntính 10%", 2_200_000)
    assert ly_do == "ok" and kq["calculated_total"] == 2_200_000


def test_hai_dong_trung_ten_khong_bi_ghi_chu_nham():
    cau = _hoa_don((NOI_DIA, 1_000_000, 8), (NOI_DIA, 1_000_000, 10), stated=2_500_000)
    _, _, _, dong = _chay(cau, 2_500_000)
    assert "2.180.000" in dong and "Hoá đơn ghi thuế suất 8%" not in dong


@pytest.mark.parametrize("gia_tri, muc", [("VAT 8%", "8"), ("8% VAT", "8"), ("8 phần trăm", "8"), ("thuế 10%", "10"), ("N/A", None), ("-", None),
                                          ("80.000 đ", None), ("KCT", "khac"), ("Không chịu thuế", "khac"), ("0", "khac"), ("5%", "khac")])
def test_cach_viet_muc_thue(gia_tri, muc):
    from src.core.doc_dau_vao import muc_in_theo_dong
    cau = json.dumps({"items": [{"name": NOI_DIA, "price": 1, "vat_rate": gia_tri}]}, ensure_ascii=False)
    assert muc_in_theo_dong(cau) == ([muc] if muc else None)


@pytest.mark.parametrize("khoa", ["vat_percent", "tax", "thue_gtgt", "thue_suat_gtgt", "VAT rate"])
def test_them_ten_khoa_thue_gap_0_thi_khong_tinh(khoa):
    cau = json.dumps({"items": [{"name": QUOC_TE, "price": 5_000_000, khoa: 0}]}, ensure_ascii=False)
    assert _chay("Kiểm hoá đơn: " + cau, 5_000_000)[2] == "thue_suat_khac"



# Gộp với #403: câu trả lời tự nhiên cho câu Brain vừa hỏi, trên hoá đơn đã in mức thuế.
@pytest.mark.parametrize("tra_loi, muc", [("10%", 0.10), ("em lấy 10 nhé", 0.10), ("8%", 0.08), ("lấy 8 nhé", 0.08), ("vẫn muốn 8%", 0.08)])
def test_tra_loi_cau_hoi_thue_tren_hoa_don_in_san(tra_loi, muc):
    from src.core.doc_dau_vao import chot_dau_vao, noi_tra_loi_hoi_thue

    hoa_don = _hoa_don(("Cho vay vốn", 1_000_000, 8), stated=999_999)
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [], "stated_total": 999_999}, hoa_don)
    assert ly_do == "thue_suat" and "Cho vay" in hoi           # dòng chưa rõ: hỏi, không tự lấy mức in 8%
    ls = [{"role": "user", "content": hoa_don}, {"role": "assistant", "content": hoi}]
    ghep = noi_tra_loi_hoi_thue(tra_loi, ls)
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [], "stated_total": 999_999}, ghep, history=ls)
    assert ly_do == "ok" and hoi is None
    assert args["items"][0]["is_reduced_vat"] is (muc == 0.08)
    kq = {"is_valid": False, "calculated_total": 1_000_000 * (1 + muc), "stated_total": 999_999, "difference": 1,
          "lines": [{"base": 1_000_000, "tax_rate": muc}]}
    # Đã chọn mức nào thì không còn câu "hoá đơn ghi 8% nhưng có dòng tôi tính 10% vì chưa đủ căn cứ".
    assert "Hoá đơn ghi thuế suất 8%" not in _cau_so_dung(json.dumps([{"tool": "vat", "result": kq}]), "Có sai.", ghep)
