"""
tests/unit/core/test_bang_gia_van_tai.py — đọc và so bảng giá nhà xe. Số liệu hư cấu.

Điều phải giữ (R1): phí chờ chưa biết không bao giờ thành 0; thuế không rõ thì không xếp hạng; cùng nhà xe cùng tuyến khác giá thì loại cả hai;
kết quả không phụ thuộc thứ tự dòng; dòng hết hạn bị loại có lý do chứ không biến mất; không khớp mờ địa danh.
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.core import bang_gia_van_tai as bg

NGAY = dt.date(2026, 12, 1)
TIEU_DE = ["STT", "Nhà xe", "Điểm đi", "Điểm đến", "Tải trọng", "Loại thùng", "Giá cước (VNĐ/chuyến)", "Đơn vị tính", "VAT",
           "Phí lưu ca", "Số giờ/ca", "Giờ miễn phí", "Hiệu lực từ", "Hiệu lực đến"]


def hang(xe="Xe A", di="Hải Phòng", den="Hà Nội", tai="5 tấn", thung="thùng kín", gia=6_000_000, dv="chuyến", vat="Chưa gồm VAT",
         phi=500_000, ca=8, mien=4, tu=None, den_ngay=None):
    return [1, xe, di, den, tai, thung, gia, dv, vat, phi, ca, mien, tu, den_ngay]


def doc(*cac, **kw):
    kq = bg.doc_bang_gia([["BẢNG GIÁ CƯỚC"], [], TIEU_DE, *cac], ten_tep="mau.xlsx", **kw)
    assert kq["ok"], kq
    return kq


def so(kq_hoac_dong, **kw):
    dong = kq_hoac_dong["dong"] if isinstance(kq_hoac_dong, dict) else kq_hoac_dong
    mac = {"diem_di": "Hải Phòng", "diem_den": "Hà Nội", "tai_trong": "5T", "ngay": NGAY}
    return bg.so_bang_gia(dong, **{**mac, **kw})


def xep(kq) -> list[tuple[str, int | None]]:
    return [(m["nha_xe"], m["tong_truoc_thue"]) for n in kq["nhom"] for m in n["xep_hang"]]


def chua(kq) -> dict[str, list[str]]:
    return {m["nha_xe"]: m["ly_do"] for n in kq["nhom"] for m in n["chua_so_duoc"]}


# ---------------------------------------------------------------------------
# Phí lưu ca (ca thử của nghiên cứu)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("gio, tong", [(0, 6_000_000), (3, 6_000_000), (4, 6_000_000), (6, 6_500_000), (12, 6_500_000), (13, 7_000_000)])
def test_phi_luu_ca_theo_gio_cho(gio, tong):
    assert xep(so(doc(hang()), gio_cho=gio)) == [("Xe A", tong)]


def test_thieu_phi_cho_ma_co_cho_thi_khong_xep_hang_du_re_nhat():
    kq = doc(hang(), hang(xe="Xe B", gia=1_000_000, phi=None), hang(xe="Xe C", gia=1_500_000, phi="thoả thuận"))
    r = so(kq, gio_cho=6)
    assert xep(r) == [("Xe A", 6_500_000)]
    assert chua(r)["Xe B"] == ["không ghi phí lưu ca"] == chua(r)["Xe C"]
    assert all(m["tien_cho"] is None for n in r["nhom"] for m in n["chua_so_duoc"])
    # Không chờ thì phí chờ không cần biết.
    assert [x for x, _ in xep(so(kq))] == ["Xe B", "Xe C", "Xe A"]


@pytest.mark.parametrize("doi, ly_do", [({"mien": None}, "không ghi số giờ miễn phí"), ({"ca": None}, "không ghi một ca dài bao nhiêu giờ"),
                                        ({"ca": 0}, "không ghi một ca dài bao nhiêu giờ")])
def test_thieu_dieu_kien_tinh_phi_cho(doi, ly_do):
    assert chua(so(doc(hang(**doi)), gio_cho=10))["Xe A"] == [ly_do]


def test_mien_phi_cho_thi_khong_can_gio_ca():
    assert xep(so(doc(hang(phi="Miễn phí", ca=None, mien=None)), gio_cho=30)) == [("Xe A", 6_000_000)]


# ---------------------------------------------------------------------------
# Thuế
# ---------------------------------------------------------------------------
def test_gia_gom_thue_quy_ve_truoc_thue():
    kq = doc(hang(gia=6_480_000, vat="Đã gồm VAT 8%", phi=0), hang(xe="Xe B", gia=6_600_000, vat="Đã bao gồm VAT 10%", phi=0),
             hang(xe="Xe C", gia=6_100_000, phi=0))
    assert xep(so(kq)) == [("Xe A", 6_000_000), ("Xe B", 6_000_000), ("Xe C", 6_100_000)]
    assert [m["hang"] for m in so(kq)["nhom"][0]["xep_hang"]] == [1, 1, 3]


@pytest.mark.parametrize("vat, ly_do", [(None, "không rõ giá đã gồm thuế hay chưa"), ("8%", "không rõ giá đã gồm thuế hay chưa"),
                                        ("Đã gồm VAT", "giá đã gồm thuế nhưng không ghi mức")])
def test_thue_khong_ro_thi_khong_xep_hang(vat, ly_do):
    r = so(doc(hang(vat=vat)))
    assert xep(r) == [] and chua(r)["Xe A"] == [ly_do]


def test_nguoi_dung_khai_cho_ca_tep_nhung_o_trong_bang_thang():
    kq = doc(hang(vat=None, dv=None), hang(xe="Xe B", vat="Đã gồm VAT 8%", dv=None), thue_mac_dinh="chua_gom", don_vi_mac_dinh="chuyen")
    assert [(d["thue"], d["don_vi"]) for d in kq["dong"]] == [("chua_gom", "chuyen"), ("gom_8", "chuyen")]


# ---------------------------------------------------------------------------
# Trùng, hiệu lực, tuyến
# ---------------------------------------------------------------------------
def test_trung_khac_gia_thi_loai_ca_hai_va_neu_du_gia():
    kq = doc(hang(), hang(gia=5_000_000), hang(xe="Xe B", gia=7_000_000))
    r = so(kq)
    assert xep(r) == [("Xe B", 7_000_000)]
    assert [m["nha_xe"] for m in r["bi_loai"]] == ["Xe A", "Xe A"]
    assert r["findings"][0]["kind"] == "freight_conflicting_rows" and r["findings"][0]["evidence"]["giá"] == "5.000.000, 6.000.000"


def test_trung_hoan_toan_thi_gop():
    r = so(doc(hang(), hang()))
    assert xep(r) == [("Xe A", 6_000_000)] and r["bi_loai"] == [] and r["findings"] == []


def test_ket_qua_khong_phu_thuoc_thu_tu():
    cac = [hang(), hang(gia=5_000_000), hang(xe="Xe B"), hang(xe="Xe C", gia=5_500_000), hang(xe="Xe C", gia=5_500_000), hang(xe="Xe D", phi=None)]
    thuan, nguoc = doc(*cac)["dong"], doc(*cac[::-1])["dong"]
    a, b = so(thuan, gio_cho=6), so(nguoc, gio_cho=6)
    assert xep(a) == xep(b) and chua(a) == chua(b) and [m["nha_xe"] for m in a["bi_loai"]] == [m["nha_xe"] for m in b["bi_loai"]]


def test_het_han_va_chua_toi_han_bi_loai_co_ly_do():
    kq = doc(hang(den_ngay="30/11/2026"), hang(xe="Xe B", tu=dt.datetime(2026, 12, 15)), hang(xe="Xe C", tu="01/12/2026", den_ngay="01/12/2026"))
    r = so(kq)
    assert xep(r) == [("Xe C", 6_000_000)]
    ly = {m["nha_xe"]: m["ly_do"] for m in r["bi_loai"]}
    assert "hết hiệu lực" in ly["Xe A"] and "2026-12-15" in ly["Xe B"]


def test_nguoc_chieu_va_tai_khac_la_tuyen_khac():
    kq = doc(hang(xe="Xe B", di="Hà Nội", den="Hải Phòng"), hang(xe="Xe C", tai="8 tấn"), hang())
    assert xep(so(kq)) == [("Xe A", 6_000_000)]
    assert xep(so(kq, diem_di="Hà Nội", diem_den="Hải Phòng")) == [("Xe B", 6_000_000)]


def test_dia_danh_chi_khop_dung_chu_va_bi_danh_tuong_minh():
    kq = doc(hang(di="TP. Hải Phòng", den="HN"), hang(xe="Xe B", di="Hải Dương"), hang(xe="Xe C", den="KCN Quế Võ"))
    assert xep(so(kq)) == [("Xe A", 6_000_000)]
    assert xep(so(kq, diem_den="Quế Võ")) == []
    r = so(kq, bi_danh={"Hải Dương": "Hải Phòng"})
    assert sorted(x for x, _ in xep(r)) == ["Xe A", "Xe B"]


def test_loai_thung_tach_nhom_va_loc():
    kq = doc(hang(), hang(xe="Xe B", thung="thùng lạnh", gia=9_000_000), hang(xe="Xe C", thung=None))
    assert [n["loai_thung"] for n in so(kq)["nhom"]] == ["không ghi", "thùng kín", "thùng lạnh"]
    r = so(kq, loai_thung="Thùng Kín")
    assert xep(r) == [("Xe A", 6_000_000)] and chua(r)["Xe C"] == ["không ghi loại thùng"]
    assert [m["nha_xe"] for m in r["bi_loai"]] == ["Xe B"]


def test_don_vi_khac_hoac_khong_ro_thi_khong_xep():
    r = so(doc(hang(xe="Xe B", dv="tấn", gia=400_000), hang(xe="Xe C", dv=None), hang(xe="Xe D", dv="khối")))
    assert xep(r) == []
    assert chua(r)["Xe B"] == ["giá tính theo tan, đang so theo chuyen"]
    assert chua(r)["Xe C"] == chua(r)["Xe D"] == ["không rõ giá tính theo chuyến, tấn hay km"]


def test_gia_nghin_dong_khong_tu_nhan_va_khong_xep():
    r = so(doc(hang(gia=6000)))
    assert chua(r)["Xe A"] == ["giá nhỏ bất thường, có thể bảng ghi theo nghìn đồng"]


@pytest.mark.parametrize("o", ["liên hệ", "6tr", "6,5", -1])
def test_gia_khong_doc_duoc_la_chua_biet(o):
    kq = doc(hang(gia=o))
    assert kq["dong"][0]["gia"] is None and any(f["kind"] == "freight_price_unread" for f in kq["findings"])
    assert chua(so(kq))["Xe A"] == ["chưa có giá"]


# ---------------------------------------------------------------------------
# Đọc bảng
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("tho, mong", [
    ("5T", (5.0, None)), ("5 tấn", (5.0, None)), ("xe 8 tấn", (8.0, None)), ("1T25", (1.25, None)), ("3,5T", (3.5, None)),
    ("1.250 kg", (1.25, None)), (5, (5.0, None)), ("Xe 5T dài 6m2", (5.0, None)), ("cont 20", (None, "20")), ("Container 40'", (None, "40")),
    ("20ft", (None, "20")), ("8 - 10 tấn", (None, None)), ("5t - 7t", (None, None)), ("thùng kín", (None, None)), ("2 thùng", (None, None)),
    ("", (None, None)), (None, (None, None)), (15000, (None, None)), (True, (None, None)),
])
def test_doc_tai_trong(tho, mong):
    assert bg.doc_tai_trong(tho) == mong


def test_bang_ma_tran():
    rows = [["Tuyến", "1,25 tấn", "5 tấn", "Cont 20", "Ghi chú"],
            ["Hải Phòng - Hà Nội", 1_800_000, 3_500_000, "liên hệ", ""],
            ["Hải Phòng - Thái Bình", None, 2_900_000, 5_000_000, ""],
            ["Nội thành", 900_000, None, None, ""]]
    kq = bg.doc_bang_gia(rows, nha_xe="Xe M", thue_mac_dinh="chua_gom", don_vi_mac_dinh="chuyen")
    assert kq["ok"] and kq["bo_cuc"] == "ma_tran" and len(kq["dong"]) == 5
    assert {f["kind"] for f in kq["findings"]} == {"freight_price_unread", "freight_route_unread"}
    assert xep(so(kq)) == [("Xe M", 3_500_000)]
    assert chua(so(kq, tai_trong="cont 20"))["Xe M"] == ["chưa có giá"]


def test_cot_tuyen_gop_va_nha_xe_tu_nguoi_dung():
    rows = [["Tuyến đường", "Loại xe", "Đơn giá"], ["Hải Phòng → Hà Nội", "Xe 5 tấn thùng kín", "3.500.000"]]
    d = bg.doc_bang_gia(rows, nha_xe="Xe T")["dong"][0]
    assert (d["nha_xe"], d["tai_tan"], d["loai_thung"], d["gia"], d["thue"], d["don_vi"]) == ("Xe T", 5.0, "thùng kín", 3_500_000, None, None)


def test_khong_biet_nha_xe_thi_bo_dong_co_phat_hien():
    kq = bg.doc_bang_gia([["Tuyến", "Loại xe", "Giá"], ["A - B", "5T", 1_000_000]])
    assert not kq["ok"] and kq["findings"][0]["kind"] == "freight_carrier_missing"


@pytest.mark.parametrize("rows", [[], [["Mã hàng", "Tên", "Số lượng"]], [["Tuyến", "Ghi chú"], ["A - B", "x"]], [["Điểm đi", "Giá"], ["A", 1]]])
def test_bang_khong_nhan_ra_thi_khong_doan(rows):
    kq = bg.doc_bang_gia(rows, nha_xe="X")
    assert not kq["ok"] and kq["dong"] == [] and kq["ly_do"]


def test_tai_trong_ghi_sai_khong_lay_so_o_cot_khac():
    d = doc(hang(tai="tuỳ chuyến", thung="5 tấn thùng kín"))
    assert (d["dong"][0]["tai_tan"], d["dong"][0]["container"]) == (None, None)


@pytest.mark.parametrize("kw", [{"tai_trong": "tuỳ"}, {"diem_di": "  "}, {"don_vi": "khoi"}])
def test_cau_hoi_sai_thi_bao_loi(kw):
    with pytest.raises(ValueError):
        so(doc(hang()), **kw)


def test_qua_nhieu_dong():
    with pytest.raises(ValueError, match="dòng"):
        bg.doc_bang_gia([TIEU_DE] + [hang()] * (bg.TOI_DA_DONG + 1))
