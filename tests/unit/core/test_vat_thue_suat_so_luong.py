"""
tests/unit/core/test_vat_thue_suat_so_luong.py — `vat`: thuế suất do NGƯỜI DÙNG chọn, số lượng không do model bịa (BR-30).

VÌ SAO CÓ FILE NÀY
------------------
Khi gọi `vat`, model tự điền `is_reduced_vat` (8% hay 10%) và `qty`. Câu người dùng thường không nói cả
hai. `vat` tính ĐÚNG trên đầu vào sai, và kết quả trông có nguồn: loại sai không ai thấy.

Thuế suất (chủ dự án chỉ đạo 15/11/2026: để người dùng chọn). Bảng tra `vat_catalog` do team viết, chưa có
kế toán soát, nên mã không tự đặt 8% và model cũng không được chọn:
  1. hàng bảng tra kết luận KHÔNG được giảm -> mã ép 10%;
  2. người dùng NÓI thuế suất -> MÃ đặt cờ theo lời đó, không để model đọc;
  3. người dùng không nói mà bảng tra nói "được giảm" -> HỎI LẠI "8% hay 10%?";
  4. còn lại -> gỡ lời model, tool dùng 10%;
  5. người dùng nói 8% mà bảng tra chưa kết luận và có lý do cụ thể -> nêu lý do, hỏi lại một lần.
Số lượng: `qty` khác 1 mà không có trong câu thì hỏi lại.
"""

from __future__ import annotations

from datetime import date

import pytest

from src.core.doc_dau_vao import (
    CAU_HOI_THUE,
    MOC_HOI_THUE_SUAT,
    ap_thue_suat_tu_bang_tra,
    cau_hoi_bang_het_han,
    cau_hoi_thue_suat,
    chot_dau_vao,
    doc_so_tien,
    hang_duoc_giam,
    ngay_lap_tu_cau,
    noi_thue_suat,
    noi_tra_loi_hoi_thue,
    so_luong_khong_co_trong_cau,
    thue_suat_nguoi_dung_da_noi,
)

HANG_MAU = "Hàng mẫu"          # bảng tra: chưa xác định
HANG_DUOC_GIAM = "Dầu nhớt Caltex"   # bảng tra: được giảm 8%


def _vat(items, cau, history=None, **kw):
    return chot_dau_vao("vat", {"items": items, **kw}, cau, history=history)


# ---------------------------------------------------------------------------
# Nhận ra thuế suất người dùng nói
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cau, muc", [
    ("áp giảm thuế 8% giúp tôi", "8"),
    ("giảm thuế GTGT", "8"),
    ("VAT 8%", "8"),
    ("thuế suất 10%", "10"),
    ("8%", "8"),
    ("giảm 8%", "8"),
    ("tính 10%", "10"),
    ("thuế suất 8", "8"),
    ("Dầu 500.000\nchưa gồm VAT\n8%", "8"),                 # trả lời ngắn nằm trên một dòng riêng
    ("Tính VAT giúp em, giá chưa gồm VAT\nDầu nhớt: 500.000\nem lấy 8 nhé", None),   # số lượng, không phải thuế suất
    ("lấy 10 thôi", None),
    ("Dầu nhớt: 500.000\nem lấy 8% nhé", "8"),
    ("chiết khấu 10% cho khách, chưa gồm VAT", None),      # 10% này không phải thuế suất
    ("thuế 8% hay 10% đây", None),                         # nói cả hai: mâu thuẫn
    ("không nói gì về thuế suất", None),
    ("", None),
])
def test_nhan_ra_thue_suat_nguoi_dung_noi(cau, muc):
    assert noi_thue_suat(cau) == muc


# ---------------------------------------------------------------------------
# Luật 4: không nói, bảng tra không biết -> 10%
# ---------------------------------------------------------------------------

def test_cau_khong_noi_thue_suat_va_bang_tra_khong_biet_thi_go_gia_tri_model():
    args, hoi, ly_do = _vat(
        [{"name": HANG_MAU, "price": 500_000, "qty": 1, "is_reduced_vat": True}],
        "Hàng mẫu 500.000, giá chưa gồm VAT, tính thuế giúp tôi",
    )
    assert ly_do == "ok" and hoi is None
    assert "is_reduced_vat" not in args["items"][0], "model tự chọn 8% mà câu không nói"


def test_default_is_reduced_do_model_dien_cung_bi_go():
    args, _, _ = _vat(
        [{"name": HANG_MAU, "price": 500_000, "qty": 1}], "Hàng mẫu 500.000, chưa gồm VAT",
        default_is_reduced=True,
    )
    assert "default_is_reduced" not in args


# ---------------------------------------------------------------------------
# Luật 2: người dùng nói -> MÃ đặt cờ
# ---------------------------------------------------------------------------

def test_nguoi_dung_noi_8_thi_ma_dat_co_ke_ca_khi_model_khong_dat():
    args, hoi, ly_do = _vat(
        [{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}],     # model KHÔNG điền cờ nào
        "Dầu nhớt Caltex 500.000, chưa gồm VAT, giảm thuế 8%",
    )
    assert ly_do == "ok" and hoi is None
    assert args["items"][0]["is_reduced_vat"] is True


def test_nguoi_dung_noi_10_thi_ma_dat_10_ke_ca_khi_model_chon_8():
    args, _, ly_do = _vat(
        [{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1, "is_reduced_vat": True}],
        "Dầu nhớt Caltex 500.000, chưa gồm VAT, thuế suất 10%",
    )
    assert ly_do == "ok" and args["items"][0]["is_reduced_vat"] is False


# ---------------------------------------------------------------------------
# Luật 1: hàng loại trừ luôn 10%
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ten", ["Thép cuộn cán nóng", "Bia lon 330ml", "Cước internet cáp quang"])
@pytest.mark.parametrize("cau_them", ["", ", áp giảm thuế 8%"])
def test_hang_bang_tra_loai_tru_thi_ma_ep_10_phan_tram_ke_ca_khi_cau_noi_8(ten, cau_them):
    args, _, _ = _vat(
        [{"name": ten, "price": 1_000_000, "qty": 1, "is_reduced_vat": True}],
        f"{ten} 1.000.000, chưa gồm VAT{cau_them}",
    )
    assert args["items"][0]["is_reduced_vat"] is False


def test_chi_dong_loai_tru_bi_ep_dong_khac_theo_loi_nguoi_dung():
    args, _ = ap_thue_suat_tu_bang_tra(
        "Thép và dầu nhớt, áp giảm thuế 8%",
        {"items": [
            {"name": "Thép tấm", "price": 1, "qty": 1},
            {"name": "Dầu nhớt", "price": 1, "qty": 1},
        ]},
    )
    assert args["items"][0]["is_reduced_vat"] is False
    assert args["items"][1]["is_reduced_vat"] is True


def test_khong_co_items_thi_khong_no():
    assert ap_thue_suat_tu_bang_tra("x", {}) == ({}, [])


# ---------------------------------------------------------------------------
# Luật 3: bảng tra nói "được giảm", người dùng không nói -> HỎI LẠI
# ---------------------------------------------------------------------------

def test_hang_duoc_giam_ma_cau_khong_noi_thi_hoi_lai_8_hay_10():
    args, hoi, ly_do = _vat(
        [{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}],
        "Dầu nhớt Caltex 500.000, chưa gồm VAT, tính thuế giúp tôi",
    )
    assert ly_do == "thue_suat"
    assert hoi and "Dầu nhớt Caltex" in hoi and "8%" in hoi and "10%" in hoi
    assert "chưa có kế toán soát" in hoi, "câu hỏi phải nói rõ bảng tra chưa được soát"
    assert MOC_HOI_THUE_SUAT in hoi
    assert "is_reduced_vat" not in args["items"][0]


def test_hoi_gom_vat_truoc_roi_moi_hoi_thue_suat():
    from src.core.doc_dau_vao import CAU_HOI_THUE

    _, hoi, ly_do = _vat([{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}], "Dầu nhớt Caltex 500.000")
    assert ly_do == "thue" and hoi == CAU_HOI_THUE


def test_chi_hoi_khi_co_it_nhat_mot_dong_duoc_giam():
    _, hoi, ly_do = _vat(
        [{"name": HANG_MAU, "price": 500_000, "qty": 1}, {"name": "Thép tấm", "price": 1_000_000, "qty": 1}],
        "Hàng mẫu 500.000 và Thép tấm 1.000.000, chưa gồm VAT",
    )
    assert ly_do == "ok" and hoi is None


def test_cau_hoi_liet_ke_toi_da_ba_hang():
    ds = [(f"Dầu {i}", "căn cứ") for i in range(5)]
    h = cau_hoi_thue_suat(ds)
    assert h.count("\"Dầu ") == 3 and "…" in h


def test_hang_duoc_giam_doc_ten_va_can_cu():
    ds = hang_duoc_giam({"items": [{"name": "Dầu nhớt"}, {"name": HANG_MAU}, {"name": "Thép"}]})
    assert [t for t, _ in ds] == ["Dầu nhớt"] and ds[0][1]


# ---------------------------------------------------------------------------
# Luật 5: người dùng nói 8%, bảng tra chưa kết luận và có lý do -> nêu lý do, hỏi lại một lần
# ---------------------------------------------------------------------------

CHUA_KET_LUAN = [("Dịch vụ cho vay", "không chịu thuế GTGT"), ("Cước vận tải quốc tế", "mức 0%")]


@pytest.mark.parametrize("ten, ly_do_bang", CHUA_KET_LUAN)
def test_noi_8_cho_dong_chua_ket_luan_thi_neu_ly_do_roi_hoi_lai(ten, ly_do_bang):
    _, hoi, ly_do = _vat([{"name": ten, "price": 1_000_000, "qty": 1}], f"{ten} 1.000.000, chưa gồm VAT, thuế 8%")
    assert ly_do == "thue_suat" and hoi and ten in hoi and ly_do_bang in hoi and MOC_HOI_THUE_SUAT in hoi


@pytest.mark.parametrize("ten, _ly_do", CHUA_KET_LUAN)
@pytest.mark.parametrize("tra_loi, co_giam", [("8%", True), ("10%", False)])
def test_da_thay_ly_do_thi_theo_cau_tra_loi_khong_hoi_mai(ten, _ly_do, tra_loi, co_giam):
    """Câu ghép có cả 'thuế 8%' lúc đầu lẫn '10%' vừa trả lời: lời sau cùng thắng."""
    cau, items = f"{ten} 1.000.000, chưa gồm VAT, thuế 8%", [{"name": ten, "price": 1_000_000, "qty": 1}]
    _, hoi, _ = _vat(items, cau)
    ls = [{"role": "user", "content": cau}, {"role": "assistant", "content": hoi}]
    gop = noi_tra_loi_hoi_thue(tra_loi, ls)
    assert gop == f"{cau}\n{tra_loi}"
    args, hoi_nua, ly_do = _vat(items, gop, history=ls)
    assert (hoi_nua, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is co_giam
    # Hoá đơn sau trong cùng hội thoại: đã nghe lý do và đã chọn, không hỏi lại.
    _, hoi_nua, ly_do = _vat(items, f"{ten} 1.000.000, chưa gồm VAT", history=[*ls, {"role": "user", "content": tra_loi}])
    assert (hoi_nua, ly_do) == (None, "ok")


def test_cau_hoi_dau_nhot_truoc_do_chua_neu_ly_do_cua_dong_cho_vay():
    ls = [{"role": "user", "content": HANG_DUOC_GIAM}, {"role": "assistant", "content": cau_hoi_thue_suat([(HANG_DUOC_GIAM, "căn cứ")])},
          {"role": "user", "content": "8%"}]
    _, hoi, ly_do = _vat([{"name": "Dịch vụ cho vay", "price": 1_000_000, "qty": 1}], "Dịch vụ cho vay 1.000.000, chưa gồm VAT", history=ls)
    assert ly_do == "thue_suat" and hoi and "không chịu thuế GTGT" in hoi


def test_ten_la_khong_co_ly_do_thi_van_theo_loi_nguoi_dung():
    args, hoi, ly_do = _vat([{"name": HANG_MAU, "price": 500_000, "qty": 1}], "Hàng mẫu 500.000, chưa gồm VAT, thuế 8%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is True


def test_cuoc_cho_thep_nguoi_dung_noi_8_thi_khong_bi_ep_10():
    args, hoi, ly_do = _vat([{"name": "Cước vận chuyển thép", "price": 1_000_000, "qty": 1}], "Cước vận chuyển thép 1.000.000, chưa gồm VAT, thuế 8%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is True


# ---------------------------------------------------------------------------
# Đã chọn một lần thì giữ trong hội thoại
# ---------------------------------------------------------------------------

def test_da_chon_8_o_luot_truoc_thi_khong_hoi_lai_o_luot_sau():
    ls = [{"role": "user", "content": "hoá đơn trước"},
          {"role": "assistant", "content": cau_hoi_thue_suat([("x", "y")])},
          {"role": "user", "content": "8%"}]
    assert thue_suat_nguoi_dung_da_noi(ls) == "8"
    args, hoi, ly_do = _vat(
        [{"name": HANG_DUOC_GIAM, "price": 700_000, "qty": 1}],
        "Dầu nhớt Caltex 700.000, chưa gồm VAT", history=ls,
    )
    assert ly_do == "ok" and hoi is None and args["items"][0]["is_reduced_vat"] is True


def test_loi_o_luot_hien_tai_thang_lich_su():
    ls = [{"role": "user", "content": "giảm thuế 8%"}]
    args, _, _ = _vat([{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}],
                      "Dầu nhớt Caltex 500.000, chưa gồm VAT, thuế suất 10%", history=ls)
    assert args["items"][0]["is_reduced_vat"] is False


def test_chi_doc_tin_cua_nguoi_dung_khong_doc_cau_tro_ly():
    ls = [{"role": "assistant", "content": "Bạn muốn áp thuế GTGT 8% hay 10%? giảm thuế 8%"}]
    assert thue_suat_nguoi_dung_da_noi(ls) is None
    assert thue_suat_nguoi_dung_da_noi(None) is None


# ---------------------------------------------------------------------------
# Ghép câu trả lời với hoá đơn gốc
# ---------------------------------------------------------------------------

HOA_DON = "Dầu nhớt Caltex 500.000"


def test_tra_loi_thue_suat_o_luot_sau_duoc_ghep_voi_hoa_don():
    ls = [{"role": "user", "content": HOA_DON},
          {"role": "assistant", "content": cau_hoi_thue_suat([("Dầu nhớt Caltex", "căn cứ")])}]
    assert noi_tra_loi_hoi_thue("8%", ls) == f"{HOA_DON}\n8%"


def test_hai_cau_hoi_noi_nhau_van_ghep_ve_hoa_don_goc():
    from src.core.doc_dau_vao import CAU_HOI_THUE

    ls = [{"role": "user", "content": HOA_DON}, {"role": "assistant", "content": CAU_HOI_THUE},
          {"role": "user", "content": "chưa gồm VAT"},
          {"role": "assistant", "content": cau_hoi_thue_suat([("Dầu nhớt Caltex", "căn cứ")])}]
    assert noi_tra_loi_hoi_thue("giảm 8%", ls) == f"{HOA_DON}\nchưa gồm VAT\ngiảm 8%"


def test_tra_loi_sai_loai_cau_hoi_khong_duoc_ghep():
    from src.core.doc_dau_vao import CAU_HOI_THUE

    hoi_thue_suat = [{"role": "user", "content": HOA_DON},
                     {"role": "assistant", "content": cau_hoi_thue_suat([("x", "y")])}]
    assert noi_tra_loi_hoi_thue("chưa gồm VAT", hoi_thue_suat) is None       # trả lời "gồm VAT" cho câu hỏi thuế suất
    hoi_gom_vat = [{"role": "user", "content": HOA_DON}, {"role": "assistant", "content": CAU_HOI_THUE}]
    assert noi_tra_loi_hoi_thue("8%", hoi_gom_vat) is None                   # trả lời thuế suất cho câu hỏi "gồm VAT"
    assert noi_tra_loi_hoi_thue("xin chào", hoi_thue_suat) is None


def test_so_luong_khong_bi_doc_thanh_thue_suat():
    """Thành, PR #403: "em lấy 8 nhé" cạnh hoá đơn là 8 can, "em lấy 10" trả lời câu "lấy mấy can?" cũng vậy."""
    cau = f"Tính VAT giúp em, giá chưa gồm VAT\n{HANG_DUOC_GIAM}: 500.000\nem lấy 8 nhé"
    _, hoi, ly_do = _vat([{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}], cau)
    assert ly_do == "thue_suat" and hoi and MOC_HOI_THUE_SUAT in hoi
    ls = [{"role": "user", "content": "cho em dầu nhớt"}, {"role": "assistant", "content": "Bạn lấy mấy can?"}, {"role": "user", "content": "em lấy 10"}]
    assert thue_suat_nguoi_dung_da_noi(ls) is None


@pytest.mark.parametrize("tra_loi, muc, giam", [("em lấy 8 nhé", "8", True), ("lấy 10 thôi", "10", False)])
def test_vua_hoi_thue_suat_thi_tra_loi_khong_co_dau_phan_tram_van_hieu(tra_loi, muc, giam):
    hoa_don = f"Tính VAT giúp em, giá chưa gồm VAT\n{HANG_DUOC_GIAM}: 500.000"
    ls = [{"role": "user", "content": hoa_don}, {"role": "assistant", "content": cau_hoi_thue_suat([(HANG_DUOC_GIAM, "căn cứ")])}]
    gop = noi_tra_loi_hoi_thue(tra_loi, ls)
    assert gop
    args, hoi, ly_do = _vat([{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}], gop, history=ls)
    assert ly_do == "ok" and hoi is None and args["items"][0]["is_reduced_vat"] is giam
    assert thue_suat_nguoi_dung_da_noi([*ls, {"role": "user", "content": tra_loi}]) == muc


def test_chuoi_ghep_chay_het_duong_ra_ket_qua_tinh_voi_8_phan_tram():
    ls = [{"role": "user", "content": HOA_DON}, {"role": "assistant", "content": "x " + MOC_HOI_THUE_SUAT}]
    gop = noi_tra_loi_hoi_thue("giảm 8%", ls)
    args, hoi, ly_do = chot_dau_vao(
        "vat", {"items": [{"name": HANG_DUOC_GIAM, "price": 500_000, "qty": 1}]},
        gop + ", chưa gồm VAT",
    )
    assert ly_do == "ok" and hoi is None and args["items"][0]["is_reduced_vat"] is True


# ---------------------------------------------------------------------------
# Số lượng
# ---------------------------------------------------------------------------

def test_so_luong_model_bia_thi_hoi_lai_khong_chay():
    args, hoi, ly_do = _vat(
        [{"name": HANG_MAU, "price": 500_000, "qty": 10}],
        "Hàng mẫu 500.000, chưa gồm VAT, tính thuế giúp tôi",
    )
    assert ly_do == "so_luong"
    assert hoi and "10" in hoi and "không tự thêm số" in hoi


@pytest.mark.parametrize("cau, qty", [
    ("Mua 10 thùng hàng mẫu giá 500.000, chưa gồm VAT", 10),
    ("Mua hai thùng hàng mẫu giá 500.000, chưa gồm VAT", 2),
    ("Mua 2,5 lít hàng mẫu giá 500.000, chưa gồm VAT", 2.5),
    ("Hàng mẫu 500.000, chưa gồm VAT", 1),          # 1 = "không ghi số lượng", luôn hợp lệ
])
def test_so_luong_co_trong_cau_thi_cho_qua(cau, qty):
    args, hoi, ly_do = _vat([{"name": HANG_MAU, "price": 500_000, "qty": qty}], cau)
    assert ly_do == "ok" and hoi is None
    assert args["items"][0]["qty"] == qty


def test_dong_do_ma_boc_tu_hoa_don_khong_bi_hoi_lai_so_luong():
    """Mã bóc dòng hàng và tự đặt qty = 1: số model điền không còn dùng."""
    cau = ('Kiểm tra hoá đơn: {"Cước vận chuyển": 5000000, "Phụ phí xăng dầu": 500000}, '
           "chưa gồm VAT, thuế suất 10%")
    args, hoi, ly_do = chot_dau_vao("vat", {"items": [{"name": "x", "price": 5_500_000, "qty": 7}]}, cau)
    assert ly_do == "ok" and hoi is None
    assert [i["qty"] for i in args["items"]] == [1, 1]


def test_so_luong_bool_va_khong_phai_so_bi_bo_qua():
    assert so_luong_khong_co_trong_cau("x", {"items": [{"qty": True}, {"qty": None}, {"qty": "ba"}]}) == []


def test_cac_tool_khac_khong_bi_dong_vao():
    args, hoi, ly_do = chot_dau_vao("quote", {"items": [{"qty": 99, "is_reduced_vat": True}]}, "báo giá")
    assert args["items"][0] == {"qty": 99, "is_reduced_vat": True} and ly_do != "so_luong"


# ---------------------------------------------------------------------------
# Sau hạn của bảng tra thuế (#350): `/chat` không gợi ý 8% theo bảng
# ---------------------------------------------------------------------------

CAU_HET_HAN = "Dầu nhớt Caltex 1.000.000, chưa gồm VAT"
ITEMS = [{"name": HANG_DUOC_GIAM, "price": 1_000_000, "qty": 1}]


@pytest.mark.parametrize("hom_nay, ly_do", [
    (date(2026, 12, 31), "thue_suat"),       # còn đúng hạn: hỏi 8% hay 10% như cũ
    (date(2027, 1, 1), "bang_het_han"),      # hết hạn, câu không ghi ngày lập: hỏi ngày lập hay 10%
])
def test_bang_tra_het_han_thi_khong_goi_y_muc_8(hom_nay, ly_do):
    args, hoi, kq = chot_dau_vao("vat", {"items": ITEMS}, CAU_HET_HAN, hom_nay=hom_nay)
    assert kq == ly_do and hoi and ("không dùng nó để gợi ý mức 8%" in hoi) == (ly_do == "bang_het_han")


def test_het_han_nhung_hoa_don_ghi_ngay_trong_han_thi_van_hoi_nhu_cu():
    _, _, kq = chot_dau_vao("vat", {"items": ITEMS}, CAU_HET_HAN + ", lập ngày 15/12/2026", hom_nay=date(2027, 2, 1))
    assert kq == "thue_suat"


def test_het_han_nguoi_dung_chon_10_thi_tinh_tiep():
    args, hoi, kq = chot_dau_vao("vat", {"items": ITEMS}, CAU_HET_HAN + ", thuế 10%", hom_nay=date(2027, 2, 1))
    assert (hoi, kq) == (None, "ok") and all(i.get("is_reduced_vat") is False for i in args["items"])


def test_het_han_chon_8_ma_khong_ghi_ngay_thi_van_hoi_ngay_lap():
    _, hoi, kq = chot_dau_vao("vat", {"items": ITEMS}, CAU_HET_HAN + ", thuế 8%", hom_nay=date(2027, 2, 1))
    assert kq == "bang_het_han" and "ngày lập" in hoi


def test_ngay_lap_sau_han_chon_8_thi_de_cong_cu_vat_tu_choi():
    """Có ngày lập rõ ràng ngoài hạn mà người dùng vẫn chọn 8%: `/tools/vat` từ chối và nêu căn cứ, không hỏi lại ở đây."""
    args, hoi, kq = chot_dau_vao("vat", {"items": ITEMS}, CAU_HET_HAN + ", lập ngày 05/01/2027, thuế 8%", hom_nay=date(2027, 2, 1))
    assert kq == "ok" and args["invoice_date"] == "2027-01-05"


# ---------------------------------------------------------------------------
# Trả lời câu "bảng tra đã hết hạn" ở lượt sau (#395)
# ---------------------------------------------------------------------------

HOM_NAY_2027 = date(2027, 1, 5)


def _hai_luot(dau: str, *tra_loi: str):
    """Chạy như `/chat`: mỗi lượt ghép (nếu là câu trả lời) rồi quyết bằng `chot_dau_vao`. Trả (câu đã ghép, args, câu hỏi, lý do) của lượt cuối."""
    lich_su: list[dict] = []
    for luot in (dau, *tra_loi):
        cau = noi_tra_loi_hoi_thue(luot, lich_su) or luot
        args, hoi, ly_do = chot_dau_vao("vat", {"items": [dict(i) for i in ITEMS]}, cau, history=list(lich_su), hom_nay=HOM_NAY_2027)
        lich_su += [{"role": "user", "content": luot}, {"role": "assistant", "content": hoi or "Đã tính."}]
    return cau, args, hoi, ly_do


@pytest.mark.parametrize("tra_loi", [
    "10%", "10", "theo mức 10% nhé", "tính 10%", "VAT 10%", "dạ 10% ạ", "mức 10 phần trăm", "10% nhe", "theo muc 10% nhe", "tinh 10%",
    "ừ 10%", "cứ tính 10%", "thế thì 10%", "oke 10%", "10% thôi", "10% giúp mình với", "10% nhé, cảm ơn", "tính ngay 10%",
])
def test_het_han_tra_loi_10_thi_tinh_duoc(tra_loi):
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, tra_loi)
    assert (hoi, ly_do) == (None, "ok") and [i["is_reduced_vat"] for i in args["items"]] == [False]
    assert [(i["price"], i["qty"]) for i in args["items"]] == [(1_000_000, 1)]


@pytest.mark.parametrize("tra_loi", [
    "01/12/2026", "lập ngày 1/12/2026", "Hoá đơn lập ngày 01-12-2026 nhé", "ngày 1 tháng 12 năm 2026", "2026-12-01", "của tôi lập hôm 1.12.2026 ạ",
    "lap ngay 01/12/2026", "hoa don lap ngay 1/12/2026", "ngay 1 thang 12 nam 2026", "hoá đơn này lập vào ngày 01/12/2026",
])
def test_het_han_tra_loi_ngay_lap_trong_han_thi_hoi_muc_roi_tinh_duoc(tra_loi):
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, tra_loi)
    assert ly_do == "thue_suat" and args["invoice_date"] == "2026-12-01"

    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, tra_loi, "8%")
    assert (hoi, ly_do) == (None, "ok") and args["invoice_date"] == "2026-12-01" and args["items"][0]["is_reduced_vat"] is True


def test_het_han_tra_loi_co_nen_va_theo_ke_toan():
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, "Lập ngày 01/12/2026 nên tính 8%")
    assert (hoi, ly_do) == (None, "ok") and args["invoice_date"] == "2026-12-01" and args["items"][0]["is_reduced_vat"] is True

    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, "Mức 10% theo kế toán")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False


def test_het_han_tra_loi_ca_ngay_lan_muc():
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, "hoá đơn lập ngày 01/12/2026, 8% ạ")
    assert (hoi, ly_do) == (None, "ok") and args["invoice_date"] == "2026-12-01" and args["items"][0]["is_reduced_vat"] is True


def test_het_han_tra_loi_ngay_moi_thang_ngay_cu_trong_hoa_don():
    """Hoá đơn ghi nhầm 2027, người dùng sửa lại: không được thấy "hai ngày" rồi hỏi lại mãi."""
    goc = CAU_HET_HAN + ", lập ngày 05/01/2027"
    _, args, _, ly_do = _hai_luot(goc, "01/12/2026")
    assert ly_do == "thue_suat" and args["invoice_date"] == "2026-12-01"

    _, args, hoi, ly_do = _hai_luot(goc, "10%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False

    _, args, _, ly_do = _hai_luot(goc, "8%")
    assert ly_do == "ok" and args["invoice_date"] == "2027-01-05"       # giữ luật cũ: `/tools/vat` từ chối 8% và nêu căn cứ


@pytest.mark.parametrize("them", [", thuế 8%", ", giảm thuế 8%"])
def test_het_han_hoa_don_ghi_8_nguoi_dung_doi_sang_10_thi_tinh_10(them):
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN + them, "10%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False


def test_het_han_tra_loi_8_thi_hoi_lai_ngay_lap_roi_doi_sang_10_van_thoat():
    _, _, hoi, ly_do = _hai_luot(CAU_HET_HAN, "8%")
    assert ly_do == "bang_het_han" and "ngày lập" in hoi

    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, "8%", "10%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False

    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, "8%", "01/12/2026")
    assert (hoi, ly_do) == (None, "ok") and args["invoice_date"] == "2026-12-01" and args["items"][0]["is_reduced_vat"] is True


@pytest.mark.parametrize("cau", [
    "xin chào", "không phải 10%", "8% hay 10%?", "01/12/2026 và 05/01/2027", "31/02/2026",
    "giá dầu ngày 01/12/2026 là bao nhiêu", "Gạo thơm 200.000, VAT 10%", "18%", "10,5%", "giảm cho mình 10%", "giảm 10%", "còn 10 ngày", "tính 10 ngày", "khong phai 10%",
    "nên tính 10%?", "nên tính 10%", "lập 01/12/2026 nên tính 8%?", "hỏi kế toán 10%",
])
def test_het_han_cau_khong_phai_tra_loi_thi_khong_ghep(cau):
    _, _, hoi, _ = _hai_luot(CAU_HET_HAN)
    ls = [{"role": "user", "content": CAU_HET_HAN}, {"role": "assistant", "content": hoi}]
    assert noi_tra_loi_hoi_thue(cau, ls) is None


@pytest.mark.parametrize("tra_loi", ["01/12", "lập ngày 1 tháng 12", "1/12/26", "hôm nay", "lập tháng 10", "ngày 10 tháng 10",
                                     "lập hôm 10", "hoá đơn ngày 10", "thuế tháng 10", "tháng 12 năm 2026"])
def test_het_han_ngay_thieu_nam_thi_hoi_lai_khong_doc_thanh_muc_thue(tra_loi):
    """"ngày 10 tháng 10" không phải mức 10%; hoá đơn gốc phải còn đó để câu trả lời sau ghép được."""
    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, tra_loi)
    assert ly_do == "bang_het_han" and "đủ ngày tháng năm" in hoi

    _, args, hoi, ly_do = _hai_luot(CAU_HET_HAN, tra_loi, "10%")
    assert (hoi, ly_do) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False


def test_het_han_dan_lai_hoa_don_khong_bi_cong_doi():
    """Sau câu hỏi, người dùng dán lại cả hoá đơn kèm ngày: đó là tin mới, hỏi mức xong không được ghép thành bốn dòng."""
    goc = "Dầu nhớt Caltex: 1.000.000\nMỡ bôi trơn: 500.000\nchưa gồm VAT"
    cau, args, hoi, ly_do = _hai_luot(goc, goc + "\nhoá đơn lập ngày 01/12/2026", "8%")
    assert (hoi, ly_do) == (None, "ok") and [i["price"] for i in args["items"]] == [1_000_000, 500_000]
    assert cau.count("Mỡ bôi trơn") == 1


def test_het_han_muc_chon_sau_cung_duoc_giu_cho_hoa_don_sau():
    lich_su = [{"role": "user", "content": CAU_HET_HAN}, {"role": "assistant", "content": cau_hoi_bang_het_han(HOM_NAY_2027, False)},
               {"role": "user", "content": "8%"}, {"role": "assistant", "content": cau_hoi_bang_het_han(HOM_NAY_2027, False)},
               {"role": "user", "content": "theo mức 10% nhé"}, {"role": "assistant", "content": "Đã tính."}]
    assert thue_suat_nguoi_dung_da_noi(lich_su) == "10"


# ---------------------------------------------------------------------------
# Dán lại cả hoá đơn khi trả lời câu hỏi thuế (#400)
# ---------------------------------------------------------------------------

HOA_DON_HAI_DONG = "Dầu nhớt Caltex: 1.000.000\nMỡ bôi trơn: 500.000"


def _nhieu_luot(*luot, hom_nay=date(2026, 12, 22)):
    """Chạy lần lượt các tin như ở /chat (không model). Trả (lý do, các giá của dòng hàng, câu đã ghép) của tin cuối."""
    lich_su, ra = [], None
    for tin in luot:
        cau = noi_tra_loi_hoi_thue(tin, lich_su) or tin
        args, hoi, ly_do = chot_dau_vao("vat", {"items": []}, cau, history=list(lich_su), hom_nay=hom_nay)
        ra = (ly_do, [i["price"] for i in args.get("items", [])], cau)
        lich_su += [{"role": "user", "content": tin}, {"role": "assistant", "content": hoi or "Đã tính."}]
    return ra


@pytest.mark.parametrize("luot", [
    (HOA_DON_HAI_DONG, HOA_DON_HAI_DONG + "\nchưa gồm VAT", "8%"),
    (HOA_DON_HAI_DONG, "chưa gồm VAT", HOA_DON_HAI_DONG + "\nchưa gồm VAT\n8%"),
    (HOA_DON_HAI_DONG, "Dầu nhớt Caltex: 1.000.000; Mỡ bôi trơn: 500.000; chưa gồm VAT", "8%"),
    (HOA_DON_HAI_DONG, "- dầu nhớt caltex: 1.000.000\n-  Mỡ bôi trơn: 500.000.\ngiá chưa gồm VAT", "8%"),
    (HOA_DON_HAI_DONG, HOA_DON_HAI_DONG + "\ncộng thêm VAT", "chưa gồm VAT", "8%"),
    ("Tính VAT giúp mình:\n" + HOA_DON_HAI_DONG, HOA_DON_HAI_DONG + "\nchưa gồm VAT", "8%"),
    (HOA_DON_HAI_DONG, "chưa gồm VAT", "8%"),
    (HOA_DON_HAI_DONG, HOA_DON_HAI_DONG + "\ngiao hôm thứ hai\nchưa gồm VAT", "8%"),       # thứ trong tuần, không phải chuyến thứ hai
    (HOA_DON_HAI_DONG, HOA_DON_HAI_DONG + "\nchuyến hai chiều\nchưa gồm VAT", "8%"),
])
def test_dan_lai_hoa_don_khi_tra_loi_thue_khong_bi_cong_doi(luot):
    ly_do, gia, _ = _nhieu_luot(*luot)
    assert (ly_do, gia) == ("ok", [1_000_000, 500_000])


@pytest.mark.parametrize("tra_loi, them", [
    ("chưa gồm VAT\nPhí ship: 50.000", [50_000]),
    ("chưa gồm VAT\nPhí ship: 500.000", [500_000]),                          # trùng số tiền nhưng khác khoản
    (HOA_DON_HAI_DONG + "\nthêm phí ship: 50.000\nchưa gồm VAT", [50_000]),   # dán lại kèm một khoản mới
    (HOA_DON_HAI_DONG + "\nPhí ship: 50.000\nchưa gồm VAT", [50_000]),
])
def test_khoan_moi_trong_tin_tra_loi_khong_lam_mat_khoan_cu(tra_loi, them):
    _, gia, cau = _nhieu_luot(HOA_DON_HAI_DONG, tra_loi, "8%")
    assert gia == [1_000_000, 500_000] + them and cau.count("Mỡ bôi trơn: 500.000") == 1


@pytest.mark.parametrize("goc, tra_loi, hom_nay, ly_do_mong, ngay_mong", [
    # Che số mà giữ nguyên chữ và vị trí: ngày không thuộc hoá đơn không bị kéo lại gần chữ "Hoá đơn" ...
    ("Hoá đơn:\n" + HOA_DON_HAI_DONG + "\nNợ cũ từ 30/12/2026", HOA_DON_HAI_DONG + "\nchưa gồm VAT, 8%",
     date(2027, 1, 10), "bang_het_han", None),
    # ... và ngày lập không bị rời khỏi dòng tiêu đề của nó.
    ("Hoá đơn lập ngày:\n05/01/2027\n" + HOA_DON_HAI_DONG, "Hoá đơn lập ngày:\n" + HOA_DON_HAI_DONG + "\nchưa gồm VAT, 8%",
     date(2026, 12, 22), "ok", "2027-01-05"),
])
def test_dan_lai_khong_doi_cach_doc_ngay_lap(goc, tra_loi, hom_nay, ly_do_mong, ngay_mong):
    ly_do, gia, cau = _nhieu_luot(goc, tra_loi, hom_nay=hom_nay)
    assert (ly_do, gia, ngay_lap_tu_cau(cau)) == (ly_do_mong, [1_000_000, 500_000], ngay_mong)


@pytest.mark.parametrize("goc, tra_loi", [
    ("Tính VAT dầu nhớt 500.000", "Tính VAT dầu nhớt 500.000\nchưa gồm VAT"),
    ('{"Dầu nhớt": 1000000, "Mỡ": 500000}', '{"Dầu nhớt": 1000000, "Mỡ": 500000}\nchưa gồm VAT'),
    ("Dầu: 1.000.000\nMỡ: 500.000", "Mỡ: 500.000\nDầu: 1.000.000\nchưa gồm VAT"),
])
def test_dan_lai_chi_che_so_tien_o_phan_cu(goc, tra_loi):
    lich_su = [{"role": "user", "content": goc}, {"role": "assistant", "content": CAU_HOI_THUE}]
    ghep = noi_tra_loi_hoi_thue(tra_loi, lich_su)
    # Phần cũ dài như trước và không còn số tiền nào; tin mới nguyên vẹn.
    assert len(ghep) == len(goc) + 1 + len(tra_loi) and ghep.endswith("\n" + tra_loi)
    assert doc_so_tien(ghep[:len(goc)]) == []


def test_dan_lai_thieu_dong_ngay_lap_thi_ngay_van_con():
    goc = "Lập ngày 05/01/2027\n" + HOA_DON_HAI_DONG
    ly_do, gia, cau = _nhieu_luot(goc, HOA_DON_HAI_DONG + "\nchưa gồm VAT")
    assert (ly_do, gia) == ("bang_het_han", [1_000_000, 500_000]) and "05/01/2027" in cau


@pytest.mark.parametrize("goc, tra_loi", [
    # Không chép y nguyên đủ mọi dòng có tiền, hay đang cộng thêm: không sửa gì ở phần cũ (thà giữ còn hơn mất mà không ai biết).
    (HOA_DON_HAI_DONG, "Mỡ bôi trơn: 500.000\nchưa gồm VAT"),
    (HOA_DON_HAI_DONG, "Dầu nhớt Caltex: 1.000.000\nMỡ bôi trơn: 600.000\nchưa gồm VAT"),
    ("Hoá đơn dầu nhớt 1.000.000, ngày 05/01/2027", "chưa gồm VAT\ndầu nhớt 1.000.000"),
    ("Dầu: 1.000.000, chiết khấu đại lý, 8%", "chưa gồm VAT\nDầu: 1.000.000"),
    ("Lọc gió Honda, loại lớn: 150.000", "chưa gồm VAT\nLọc gió Yamaha, loại lớn: 150.000"),
    ("Bàn gỗ: 500.000", "chưa gồm VAT\nGỗ: 500.000"),
    ("Bơ: 50.000", "chưa gồm VAT\nBò: 50.000"),
    ("Phí ship: 50.000", "chưa gồm VAT, thêm một dòng:\nPhí ship: 50.000"),
    ("Tính giúp mình đơn này nữa:\nPhí ship: 50.000", "chưa gồm VAT\nPhí ship: 50.000 nữa"),
    ("Phí: 50.000\nPhí: 50.000", "Phí: 50.000\nchưa gồm VAT"),
    ("Dầu: 5.000.000\nPhí vận chuyển: 500.000", "VAT: 500.000"),
    # Chuyến, đợt, xe khác có các dòng giống hệt là khoản mới (review #401).
    (HOA_DON_HAI_DONG, "chưa gồm VAT, chuyến thứ hai:\n" + HOA_DON_HAI_DONG),
    (HOA_DON_HAI_DONG, "chưa gồm VAT\nchuyến 2:\n" + HOA_DON_HAI_DONG),
    (HOA_DON_HAI_DONG, "chưa gồm VAT\nđợt 2\n" + HOA_DON_HAI_DONG),
    (HOA_DON_HAI_DONG, "chưa gồm VAT\nxe thứ hai\n" + HOA_DON_HAI_DONG),
])
def test_khong_chac_la_dan_lai_thi_giu_ca_hai(goc, tra_loi):
    lich_su = [{"role": "user", "content": goc}, {"role": "assistant", "content": CAU_HOI_THUE}]
    ghep = noi_tra_loi_hoi_thue(tra_loi, lich_su)
    assert ghep is None or ghep == f"{goc}\n{tra_loi}"


# ---------------------------------------------------------------------------
# Mức vừa trả lời thắng mức ghi trong hoá đơn gốc; dòng cần xác nhận thì hỏi cả khi người dùng chưa nói mức (duyệt lại PR 403)
# ---------------------------------------------------------------------------

DAU_CAT = "Dầu cắt gọt kim loại"          # bảng tra: chưa kết luận, có lý do
CUOC_NHAT = "Cước vận chuyển quốc tế đi Nhật Bản"


def _hoi_roi_tra_loi(ten, cau, tra_loi, **kw):
    """Lượt 1 bị hỏi lại, lượt 2 trả lời: chạy đúng đường `chat.py` đi (ghép câu rồi chốt đầu vào)."""
    items = [{"name": ten, "price": 10_000_000, "qty": 1}]
    _, hoi, ly_do = chot_dau_vao("vat", {"items": items}, cau, **kw)
    assert hoi
    ls = [{"role": "user", "content": cau}, {"role": "assistant", "content": hoi}]
    gop = noi_tra_loi_hoi_thue(tra_loi, ls)
    assert gop, tra_loi
    return hoi, ly_do, ls, chot_dau_vao("vat", {"items": items}, gop, history=ls, **kw)


@pytest.mark.parametrize("muc_dau, tra_loi, giam", [
    ("8%", "lấy 10 nhé", False), ("8%", "10 nhé", False), ("8%", "em lấy 10", False), ("8%", "dạ 10 ạ", False),
    ("8%", "10", False), ("8%", "10%", False), ("8%", "8 nhé", True), ("8%", "vẫn muốn 8%", True),
])
def test_muc_vua_tra_loi_thang_muc_ghi_o_hoa_don_goc(muc_dau, tra_loi, giam):
    cau = f"Tính VAT giúp em: {DAU_CAT} 10.000.000 đ, chưa gồm VAT, thuế {muc_dau}"
    _, ly_do, _, (args, hoi, kq) = _hoi_roi_tra_loi(DAU_CAT, cau, tra_loi, hom_nay=date(2026, 12, 27))
    assert ly_do == "thue_suat"
    assert (hoi, kq) == (None, "ok") and args["items"][0]["is_reduced_vat"] is giam


@pytest.mark.parametrize("tra_loi, giam", [("8%", True), ("lấy 10 nhé", False)])
def test_dong_can_xac_nhan_thi_hoi_ca_khi_nguoi_dung_chua_noi_muc(tra_loi, giam):
    cau = f"Tính VAT giúp em: {CUOC_NHAT} 10.000.000 đ, chưa gồm VAT"
    cau_hoi, ly_do, _, (args, hoi, kq) = _hoi_roi_tra_loi(CUOC_NHAT, cau, tra_loi, hom_nay=date(2026, 12, 27))
    assert ly_do == "thue_suat" and "mức 0%" in cau_hoi and MOC_HOI_THUE_SUAT in cau_hoi
    assert "Bạn chọn mức 8%" not in cau_hoi          # người dùng chưa chọn gì
    assert (hoi, kq) == (None, "ok") and args["items"][0]["is_reduced_vat"] is giam


def test_co_ca_dong_duoc_giam_lan_dong_can_xac_nhan_thi_hoi_mot_lan_neu_ca_hai():
    items = [{"name": HANG_DUOC_GIAM, "price": 1_000_000, "qty": 1}, {"name": CUOC_NHAT, "price": 2_000_000, "qty": 1}]
    cau = f"{HANG_DUOC_GIAM}: 1.000.000\n{CUOC_NHAT}: 2.000.000\nchưa gồm VAT"
    _, hoi, ly_do = chot_dau_vao("vat", {"items": items}, cau, hom_nay=date(2026, 12, 27))
    assert ly_do == "thue_suat" and HANG_DUOC_GIAM in hoi and "mức 0%" in hoi and hoi.count(MOC_HOI_THUE_SUAT) == 1
    ls = [{"role": "user", "content": cau}, {"role": "assistant", "content": hoi}]
    _, hoi_nua, kq = chot_dau_vao("vat", {"items": items}, noi_tra_loi_hoi_thue("8%", ls), history=ls, hom_nay=date(2026, 12, 27))
    assert (hoi_nua, kq) == (None, "ok")


@pytest.mark.parametrize("them_ngay", ["", ", lập ngày 05/01/2027"])
def test_het_han_dong_can_xac_nhan_thi_hoi_theo_cau_het_han_khong_moi_chon_8(them_ngay):
    cau = f"Tính VAT giúp em: {CUOC_NHAT} 10.000.000 đ, chưa gồm VAT{them_ngay}"
    cau_hoi, ly_do, _, (args, hoi, kq) = _hoi_roi_tra_loi(CUOC_NHAT, cau, "10%", hom_nay=date(2027, 1, 10))
    assert ly_do == "bang_het_han" and "mức 0%" in cau_hoi and MOC_HOI_THUE_SUAT not in cau_hoi
    assert (hoi, kq) == (None, "ok") and args["items"][0]["is_reduced_vat"] is False


def test_ten_la_khong_co_ly_do_ma_khong_noi_muc_thi_khong_hoi():
    _, hoi, kq = _vat([{"name": HANG_MAU, "price": 500_000, "qty": 1}], "Hàng mẫu 500.000, chưa gồm VAT")
    assert (hoi, kq) == (None, "ok")
