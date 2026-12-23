"""
tests/unit/core/test_doi_chieu_dau_vao.py — đối chiếu hoá đơn đầu vào với bảng mua hàng (#389).

Mọi công ty, mã số thuế và số tiền đều hư cấu. Bố cục bảng theo tên cột trên trang trợ giúp MISA, chưa đối chiếu tệp thật.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from src.core.doi_chieu_dau_vao import (
    HoaDonVao,
    chuan_ky_hieu,
    chuan_mst,
    chuan_so,
    doc_bang_mua,
    doi_chieu,
    tu_dict,
)

SO_CHI_TIET = ["Ngày hạch toán", "Ngày chứng từ", "Số chứng từ", "Mẫu số hóa đơn", "Ký hiệu hóa đơn", "Ngày hóa đơn", "Số hóa đơn",
               "Diễn giải", "Mã nhà cung cấp", "Tên nhà cung cấp", "Mã số thuế/CCCD", "Tên hàng", "Số lượng mua", "Đơn giá NT",
               "Giá trị mua NT", "Giá trị mua", "Chiết khấu", "Thuế GTGT NT", "Thuế GTGT"]
KY = "Từ ngày 01/12/2026 đến ngày 31/12/2026"
NCC = {"A": ("0990000011", "Công ty TNHH Hư Cấu A"), "B": ("0990000022", "Công ty TNHH Hư Cấu B")}


def _ngay(n: int) -> dt.date:
    return dt.date(2026, 12, n)


def dong(so, ncc="A", ngay=5, gia_tri=1_000_000, thue=100_000, chiet_khau=None, ct=None, ky_hieu="C26TAA", mau="1", mst=None) -> list:
    m, ten = NCC[ncc]
    d = _ngay(ngay) if isinstance(ngay, int) else ngay
    ct = ct or f"NK{so}"
    return [d, d, ct, mau, ky_hieu, d, so, "Mua hàng", "NCC" + ncc, ten, mst or m, "Hàng mẫu", 1, None, None, gia_tri, chiet_khau, None, thue]


def bang(*dong_so, ky=KY, tieu_de=SO_CHI_TIET):
    dau = [["SỔ CHI TIẾT MUA HÀNG"], [ky] if ky else [], []]
    return doc_bang_mua(dau + [list(tieu_de)] + [list(d) for d in dong_so] + [["Tổng cộng"] + [None] * 14 + [999_999_999, None, None, 999]])


def hd(so, ncc="A", ngay=5, tong=1_100_000, thue=100_000, ky_hieu="C26TAA", **kw) -> HoaDonVao:
    m, ten = NCC[ncc]
    return HoaDonVao(ref=f"hd{so}.xml", mst=m, ten=ten, mau_so=kw.pop("mau_so", "1"), ky_hieu=ky_hieu, so=chuan_so(so),
                     ngay=_ngay(ngay) if isinstance(ngay, int) else ngay, tien_te=kw.pop("tien_te", "VND"),
                     tong=None if tong is None else Decimal(tong), thue=None if thue is None else Decimal(thue), chieu="mua", **kw)


def so_cua(nhom) -> list[str]:
    return sorted(m["so"] for m in nhom)


def test_bo_mau_5_sot_5_lech_bat_du_10_khong_bao_nham():
    """Tiêu chí của #389: 30 hoá đơn, 5 chưa vào sổ, 5 sổ ghi lệch tiền, 20 đúng."""
    hoa_don, dong_so = [], []
    for i in range(1, 31):
        ncc = "A" if i % 2 else "B"
        ngay = 2 + i % 27
        gia, thue = 1_000_000 + i * 1000, 100_000 + i * 100
        hoa_don.append(hd(i, ncc, ngay, tong=gia + thue, thue=thue))
        if i <= 5:
            continue                                                    # sót: không vào sổ
        if i <= 10:
            gia += 90_000                                               # lệch tiền
        # hai dòng hàng cho một hoá đơn, số có số 0 ở đầu, tiền dạng chữ kiểu Việt
        dong_so.append(dong(f"{i:07d}", ncc, ngay, gia_tri=f"{gia - 500:,}".replace(",", "."), thue=thue))
        dong_so.append(dong(f"{i:07d}", ncc, ngay, gia_tri=500, thue=0))

    kq = doi_chieu(hoa_don, bang(*dong_so))

    assert so_cua(kq["thieu_trong_so"]) == sorted(str(i) for i in range(1, 6))
    assert so_cua(kq["lech_tien"]) == sorted(str(i) for i in range(6, 11))
    assert kq["khong_co_tep"] == kq["trung"] == kq["khong_du_thong_tin"] == kq["ngoai_khoang"] == []
    assert kq["tong_ket"]["khop"] == 20
    assert {m["chenh"] for m in kq["lech_tien"]} == {-90_000}


def test_ngoai_ky_cua_so_thi_khong_goi_la_sot():
    kq = doi_chieu([hd(1, ngay=dt.date(2027, 1, 3)), hd(2, ngay=20), hd(3, ngay=5)], bang(dong(3)))
    assert so_cua(kq["thieu_trong_so"]) == ["2"]
    assert so_cua(kq["ngoai_khoang"]) == ["1"]


def test_so_khong_co_tep_chi_tinh_trong_khoang_ngay_cua_cac_tep():
    kq = doi_chieu([hd(1, ngay=10), hd(2, ngay=12)], bang(dong(1, ngay=10), dong(2, ngay=12), dong(3, ngay=11), dong(4, ngay=28)))
    assert so_cua(kq["khong_co_tep"]) == ["3"]
    assert so_cua(kq["ngoai_khoang"]) == ["4"]
    assert kq["khoang"]["chung"] == ["2026-12-10", "2026-12-12"]


def test_ky_cua_so_lay_tu_tham_so_roi_tieu_de_roi_du_lieu():
    b = bang(dong(3, ngay=5), ky="Tháng 12 năm 2026")
    assert b.ky == (_ngay(1), _ngay(31))
    assert bang(dong(3), ky="Quý 4 năm 2026").ky == (dt.date(2026, 10, 1), _ngay(31))
    khong_ky = bang(dong(3, ngay=5), ky="")
    assert khong_ky.ky is None
    kq = doi_chieu([hd(2, ngay=20), hd(3)], khong_ky)
    assert kq["khoang"]["nguon_so_sach"] == "ngày trên các dòng" and so_cua(kq["ngoai_khoang"]) == ["2"]
    assert any("Khai kỳ" in w for w in kq["warnings"])
    kq = doi_chieu([hd(2, ngay=20), hd(3)], khong_ky, tu_ngay=_ngay(1), den_ngay=_ngay(31))
    assert so_cua(kq["thieu_trong_so"]) == ["2"]


def test_hai_tep_cung_mot_hoa_don_chi_so_mot_lan():
    kq = doi_chieu([hd(1), hd(1), hd(2, tong=5, thue=0), hd(2, tong=6, thue=0)], bang(dong(1), dong(2, gia_tri=5, thue=0)))
    assert so_cua(kq["trung"]) == ["1", "2"]
    assert any("KHÁC NHAU" in m["ly_do"] for m in kq["trung"])
    assert kq["tong_ket"]["khop"] == 2


def test_so_ghi_hai_chung_tu_la_trung_con_chia_hai_chung_tu_thi_khop():
    kq = doi_chieu([hd(1), hd(2)], bang(dong(1, ct="NK1"), dong(1, ct="NK9"),
                                        dong(2, ct="NK2", gia_tri=600_000, thue=60_000), dong(2, ct="NK3", gia_tri=400_000, thue=40_000)))
    assert so_cua(kq["trung"]) == ["1"] and kq["tong_ket"]["khop"] == 1 and kq["lech_tien"] == []


def test_so_ghi_trung_khong_co_cot_chung_tu_thi_bao_lech_gap_doi():
    tieu_de = [c for c in SO_CHI_TIET if c != "Số chứng từ"]
    d = dong(1)
    del d[2]
    kq = doi_chieu([hd(1)], bang(d, d, tieu_de=tieu_de))
    assert "gấp đôi" in kq["lech_tien"][0]["ly_do"]


def test_lech_dung_bang_thue_thi_noi_co_the_chua_ghi_thue():
    kq = doi_chieu([hd(1)], bang(dong(1, thue=0)))
    assert "thuế GTGT" in kq["lech_tien"][0]["ly_do"]


def test_lam_tron_mot_dong_moi_dong_hang_thi_van_khop():
    kq = doi_chieu([hd(1, tong=1_100_002)], bang(dong(1, gia_tri=500_000, thue=50_000), dong(1, gia_tri=500_000, thue=50_000)))
    assert kq["tong_ket"]["khop"] == 1
    assert doi_chieu([hd(1, tong=1_100_003)], bang(dong(1, gia_tri=500_000, thue=50_000), dong(1, gia_tri=500_000, thue=50_000)))["lech_tien"]


def test_bang_thieu_cot_ky_hieu_thi_doi_trung_ngay():
    tieu_de = [c for c in SO_CHI_TIET if c != "Ký hiệu hóa đơn"]

    def bo(d):
        del d[4]
        return d

    b = bang(bo(dong(1, ngay=5)), bo(dong(2, ngay=9)), tieu_de=tieu_de)
    kq = doi_chieu([hd(1, ngay=5), hd(2, ngay=8)], b)
    assert kq["tong_ket"]["khop"] == 1
    assert so_cua(kq["thieu_trong_so"]) == ["2"] and so_cua(kq["khong_co_tep"]) == []   # dòng số 2 ngày 9 nằm ngoài ngày 5..8
    assert so_cua(kq["ngoai_khoang"]) == ["2"]


def test_so_ghi_ky_hieu_khac_cung_ngay_thi_de_nguoi_kiem_khong_goi_la_sot():
    kq = doi_chieu([hd(1, ky_hieu="C26TAB")], bang(dong(1, ky_hieu="C26TAA")))
    assert kq["thieu_trong_so"] == [] and "ký hiệu khác" in kq["khong_du_thong_tin"][0]["ly_do"]


def test_cung_so_nam_truoc_khong_bi_nham_la_cung_hoa_don():
    kq = doi_chieu([hd(1, ky_hieu="C26TAA", ngay=5)], bang(dong(1, ky_hieu="C25TAA", ngay=2)))
    assert so_cua(kq["thieu_trong_so"]) == ["1"]


def test_o_thue_trong_chi_la_0_khi_hoa_don_noi_khong_co_thue():
    kq = doi_chieu([hd(1, tong=1_000_000, thue=0), hd(2, tong=1_000_000, thue=None, mau_so="2"), hd(3)],
                   bang(dong(1, thue=None), dong(2, thue=None, mau="2"), dong(3, thue=None)))
    assert kq["tong_ket"]["khop"] == 2 and so_cua(kq["khong_du_thong_tin"]) == ["3"]
    assert kq["khong_du_thong_tin"][0]["tong_so"] is None


def test_tien_viet_kieu_anh_khong_doan():
    b = bang(dong(1, gia_tri="1,000,000"))
    assert any("không đọc chắc" in w for w in b.warnings)
    assert so_cua(doi_chieu([hd(1)], b)["khong_du_thong_tin"]) == ["1"]


def test_thieu_mst_hoac_so_thi_khong_du_thong_tin():
    h = hd(1)
    h.mst = ""
    kq = doi_chieu([h], bang(dong(1)))
    assert kq["khong_du_thong_tin"] and kq["thieu_trong_so"] == []


def test_thay_the_dieu_chinh_va_ban_goc_de_ke_toan():
    kq = doi_chieu([hd(1), hd(2, lien_quan=("C26TAA", "1", "thay thế"))], bang(dong(2)))
    assert so_cua(kq["khong_du_thong_tin"]) == ["1", "2"] and kq["thieu_trong_so"] == kq["khong_co_tep"] == []


def test_ngoai_te_va_hoa_don_ban_ra():
    ban = hd(2)
    ban.chieu = "ban"
    kq = doi_chieu([hd(1, tien_te="USD", tong=100), ban], bang(dong(1)))
    assert "ngoại tệ" in kq["khong_du_thong_tin"][0]["ly_do"]
    assert so_cua(kq["bo_qua"]) == ["2"] and kq["thieu_trong_so"] == []


def test_bang_ke_mua_vao_va_cot_ngoai_te_khong_bi_doc_nham():
    tieu_de = ["Ký hiệu mẫu HĐ", "Ký hiệu HĐ", "Số hóa đơn", "Ngày hóa đơn", "Tên người bán", "Mã số thuế người bán",
               "Giá trị HHDV mua vào chưa có thuế NT", "Giá trị HHDV mua vào chưa có thuế", "Thuế GTGT NT", "Thuế GTGT"]
    b = doc_bang_mua([tieu_de, ["1", "1C26TAA", "0000007", "05/12/2026", "Công ty TNHH Hư Cấu A", 990000011, 40, 1_000_000, 4, 100_000]])
    assert b.ok
    d = b.dong[0]
    assert (d.mst, d.ky_hieu, d.so, d.chua_thue, d.thue) == ("0990000011", "C26TAA", "7", 1_000_000, 100_000)


def test_bang_thieu_cot_bat_buoc_thi_tu_choi_ca_bang():
    b = doc_bang_mua([["Ngày hóa đơn", "Số hóa đơn", "Tên người bán", "Giá trị mua"], ["05/12/2026", "1", "A", 1]])
    assert not b.ok and b.checks["missing_columns"] == ["mã số thuế người bán"]


def test_dong_tra_lai_va_dong_cong_bi_bo_qua():
    tieu_de = SO_CHI_TIET + ["Giá trị trả lại"]
    tra = dong(9, gia_tri=None, thue=None) + [200_000]
    b = bang(dong(1) + [None], tra, tieu_de=tieu_de)
    assert [d.so for d in b.dong] == ["1"]
    assert any("trả lại" in w for w in b.warnings) and any("dòng cộng" in w for w in b.warnings)


def test_chuan_hoa():
    assert chuan_so("0000123") == chuan_so(123.0) == "123"
    assert chuan_ky_hieu("1c26taa ") == "C26TAA" and chuan_ky_hieu("AB/26E") == "AB/26E"
    assert chuan_mst("0101243150-001") == chuan_mst("0101243150001")
    assert chuan_mst(101243150) == "0101243150"
    h = tu_dict({"ngay_lap": "05/12/2026", "tong_thanh_toan": 1100000.0, "lien_quan": {"ky_hieu": "1C26TAA", "so": "001"}})
    assert h.ngay == _ngay(5) and h.tong == 1_100_000 and h.lien_quan == ("C26TAA", "1", "") and h.thue is None


# ── Các trường hợp soát phản biện tìm ra: mỗi cái từng cho kết luận sai ──────────────────────


def test_ma_so_thue_ben_so_trong_hoac_khac_thi_khong_goi_la_sot():
    for mst_so in (None, "0990000011-001", "0990000019"):            # trống, có đuôi chi nhánh, gõ sai một số
        d = dong(1)
        d[10] = mst_so
        kq = doi_chieu([hd(1)], bang(d))
        assert kq["thieu_trong_so"] == kq["khong_co_tep"] == [], mst_so
        assert so_cua(kq["khong_du_thong_tin"]) == ["1"], mst_so


def test_hai_nguoi_ban_khac_han_cung_so_cung_ngay_van_la_sot():
    kq = doi_chieu([hd(1, "A")], bang(dong(1, "B", gia_tri=5_000_000, thue=500_000)))
    assert so_cua(kq["thieu_trong_so"]) == ["1"]


@pytest.mark.parametrize("tinh_chat", ["thay thế", "điều chỉnh"])
def test_hoa_don_thay_the_dieu_chinh_chua_vao_so_la_sot(tinh_chat):
    kq = doi_chieu([hd(5, lien_quan=("C26TAA", "3", tinh_chat))], bang(dong(1)))
    assert so_cua(kq["thieu_trong_so"]) == ["5"] and "thay thế hoặc điều chỉnh" in kq["thieu_trong_so"][0]["ly_do"]


def test_hoa_don_goc_bi_dieu_chinh_ma_chua_ghi_van_la_sot():
    kq = doi_chieu([hd(1), hd(2, lien_quan=("C26TAA", "1", "điều chỉnh"))], bang(dong(2)))
    assert so_cua(kq["thieu_trong_so"]) == ["1"]


def test_sat_cuoi_ky_thi_nhac_xem_so_ky_sau():
    kq = doi_chieu([hd(1, ngay=30), hd(2, ngay=10)], bang(dong(9)))
    ly_do = {m["so"]: m["ly_do"] for m in kq["thieu_trong_so"]}
    assert "kỳ sau" in ly_do["1"] and "kỳ sau" not in ly_do["2"]


@pytest.mark.parametrize("cot_ngay", ["Ngày, tháng, năm phát hành", "Ngày, tháng, năm lập hóa đơn"])
def test_tieu_de_ngay_cua_bang_ke(cot_ngay):
    tieu_de = [cot_ngay if c == "Ngày hóa đơn" else c for c in SO_CHI_TIET]
    assert bang(dong(1), tieu_de=tieu_de).dong[0].ngay == _ngay(5)


def test_tieu_de_hai_tang_va_dong_danh_so_cot():
    tren = ["Hóa đơn, chứng từ", None, None, "Tên người bán", "Mã số thuế người bán", "Giá trị HHDV mua vào chưa có thuế", "Thuế GTGT"]
    duoi = ["Ký hiệu", "Số", "Ngày, tháng, năm phát hành", None, None, None, None]
    b = doc_bang_mua([tren, duoi, ["(1)", "(2)", "(3)", "(4)", "(5)", "(6)", "(7)"],
                      ["C26TAA", "1", "05/12/2026", "Công ty TNHH Hư Cấu A", "0990000011", 1_000_000, 100_000]])
    assert b.ok and len(b.dong) == 1
    d = b.dong[0]
    assert (d.ky_hieu, d.so, d.ngay, d.mst, d.chua_thue) == ("C26TAA", "1", _ngay(5), "0990000011", 1_000_000)


def test_ghi_hai_lan_mot_lan_thieu_ky_hieu_la_trung():
    kq = doi_chieu([hd(1)], bang(dong(1), dong(1, ct="NK9", ky_hieu=None)))
    assert kq["tong_ket"]["khop"] == 1 and so_cua(kq["trung"]) == ["1"] and kq["khong_co_tep"] == []


def test_xml_va_pdf_thieu_ky_hieu_cua_cung_hoa_don_chi_so_mot_lan():
    kq = doi_chieu([hd(1, ky_hieu="", tong=None), hd(1)], bang(dong(1, gia_tri=500_000, thue=100_000)))
    assert so_cua(kq["lech_tien"]) == ["1"] and so_cua(kq["trung"]) == ["1"] and kq["khong_du_thong_tin"] == []
    kq = doi_chieu([hd(1, ky_hieu="", tong=None), hd(1)], bang(dong(2)))
    assert so_cua(kq["thieu_trong_so"]) == ["1"]


def test_o_gop_khong_cho_ra_lech_tien_gia():
    """Ô gộp: dòng hàng thứ hai chỉ còn cột tiền, không số hoá đơn, không mã số thuế."""
    hai = [None] * len(SO_CHI_TIET)
    hai[15], hai[18] = 1_000_000, 100_000
    kq = doi_chieu([hd(1, tong=2_200_000, thue=200_000)], bang(dong(1), hai))
    assert kq["lech_tien"] == [] and any("ô gộp" in m["ly_do"] for m in kq["khong_du_thong_tin"])


@pytest.mark.parametrize("dong_ky, ky", [
    ("Từ tháng 10 đến tháng 12 năm 2026", (dt.date(2026, 10, 1), dt.date(2026, 12, 31))),
    ("Từ tháng 11/2025 đến tháng 01/2026", (dt.date(2025, 11, 1), dt.date(2026, 1, 31))),
])
def test_ky_nhieu_thang(dong_ky, ky):
    assert bang(dong(1), ky=dong_ky).ky == ky


def test_o_ngay_tien_te_gach_va_dong_tong_kieu_khac():
    d = dong(1)
    d[5], d[16] = "05/12/26 00:00:00", "-"
    tong_so = ["Tổng số"] + [None] * 14 + [999]
    b = bang(d, tong_so, ["Cộng phát sinh:"] + [None] * 14 + [999])
    assert len(b.dong) == 1 and b.dong[0].ngay == _ngay(5) and b.dong[0].chua_thue == 1_000_000
    assert not any("không đọc" in w for w in b.warnings)
    assert tu_dict({"tien_te": "VNĐ"}).tien_te == tu_dict({"tien_te": "đồng"}).tien_te == "VND"


def test_hoa_don_ngoai_ky_duoc_dem_va_canh_bao():
    kq = doi_chieu([hd(1, ngay=dt.date(2026, 11, 3))], bang(dong(2)))
    assert kq["tong_ket"]["ngoai_khoang"] >= 1 and any("CHƯA được so" in w for w in kq["warnings"])


def test_dong_chan_bang_khong_che_mat_lech_tien():
    """Dòng tổng ở cuối tệp (có hay không nhãn quen) không được đẩy lệch tiền thật sang nhóm "không đủ thông tin"."""
    chan = [None] * len(SO_CHI_TIET)
    chan[15], chan[18] = 9_000_000, 900_000
    kq = doi_chieu([hd(1, tong=2_200_000, thue=200_000)], bang(dong(1), chan))
    assert so_cua(kq["lech_tien"]) == ["1"]
    for nhan in ("Số dòng = 1", "Tổng cộng cuối kỳ"):
        chan[0] = nhan
        assert len(bang(dong(1), chan).dong) == 1, nhan


# ---------------------------------------------------------------------------
# Review PR #390 ngày 22/12
# ---------------------------------------------------------------------------
def _bang_sat(*dau_tep, dong_so=()):
    """Bảng không có dòng trống giữa phần đầu tệp và tiêu đề cột."""
    return doc_bang_mua([["SỔ CHI TIẾT MUA HÀNG"], *[[x] for x in dau_tep], list(SO_CHI_TIET), *[list(d) for d in dong_so]])


@pytest.mark.parametrize("dong_ky", [KY, "Tháng 12 năm 2026", "Từ ngày 01 tháng 12 năm 2026 đến ngày 31 tháng 12 năm 2026"])
def test_dong_ky_nam_sat_tieu_de_cot_van_duoc_doc(dong_ky):
    b = _bang_sat(dong_ky, dong_so=[dong(1, ngay=5)])
    assert b.ky == (_ngay(1), _ngay(31))
    kq = doi_chieu([hd(1, ngay=5), hd(2, ngay=20)], b)
    assert so_cua(kq["thieu_trong_so"]) == ["2"] and kq["ngoai_khoang"] == []


def test_ngay_cua_thong_tu_khong_phai_ky():
    b = _bang_sat("(Ban hành theo Thông tư số 99/2025/TT-BTC ngày 27 tháng 10 năm 2025)", "Tháng 12 năm 2026", dong_so=[dong(1)])
    assert b.ky == (_ngay(1), _ngay(31))
    assert _bang_sat("(Ban hành ngày 27 tháng 10 năm 2025)", dong_so=[dong(1)]).ky is None


def _bo_truong(dong_so: list, *cot: str) -> list:
    for c in cot:
        dong_so[SO_CHI_TIET.index(c)] = None
    return dong_so


@pytest.mark.parametrize("cot", [("Ngày hóa đơn", "Ký hiệu hóa đơn"), ("Mã số thuế/CCCD", "Ngày hóa đơn"), ("Số hóa đơn",),
                                 ("Mã số thuế/CCCD", "Ngày hóa đơn", "Ký hiệu hóa đơn")])
def test_dong_so_thieu_truong_thi_khong_goi_la_sot(cot):
    kq = doi_chieu([hd(7)], bang(_bo_truong(dong(7), *cot)))
    assert kq["thieu_trong_so"] == [] and so_cua(kq["khong_du_thong_tin"]) == ["7"] and len(kq["khong_du_thong_tin"]) == 1
    assert kq["khong_du_thong_tin"][0]["ref"] == "hd7.xml" and kq["khong_du_thong_tin"][0]["dong_so"]


def test_dong_so_thieu_truong_cua_nguoi_ban_khac_khong_che_hoa_don_sot():
    khac = _bo_truong(dong(7, ncc="B", gia_tri=5, thue=0), "Ngày hóa đơn", "Ký hiệu hóa đơn")
    kq = doi_chieu([hd(7)], bang(khac))
    assert so_cua(kq["thieu_trong_so"]) == ["7"]


def test_tong_khop_nhung_tien_thue_khac_thi_bao_lech():
    kq = doi_chieu([hd(1, tong=1_100_000, thue=100_000)], bang(dong(1, gia_tri=1_020_000, thue=80_000)))
    assert kq["tong_ket"]["khop"] == 0 and so_cua(kq["lech_tien"]) == ["1"]
    assert "tiền thuế GTGT khác" in kq["lech_tien"][0]["ly_do"] and "80000" in kq["lech_tien"][0]["ly_do"]


def test_so_ghi_ngay_khac_thi_khong_tinh_la_khop():
    d = dong(1)
    d[SO_CHI_TIET.index("Ngày hóa đơn")] = dt.date(2025, 3, 5)
    kq = doi_chieu([hd(1)], bang(d))
    assert kq["tong_ket"]["khop"] == 0 and "05/03/2025" in kq["khong_du_thong_tin"][0]["ly_do"] and kq["thieu_trong_so"] == []


def test_so_khong_co_cot_ky_hieu_hai_hoa_don_cung_so_khong_bao_lech_gia():
    bo = SO_CHI_TIET.index("Ký hiệu hóa đơn")
    tieu_de = SO_CHI_TIET[:bo] + SO_CHI_TIET[bo + 1:]
    dong_so = [d[:bo] + d[bo + 1:] for d in (dong(1, gia_tri=1_000_000, thue=100_000), dong(1, gia_tri=2_000_000, thue=200_000, ct="NK2"))]
    kq = doi_chieu([hd(1), hd(1, tong=2_200_000, thue=200_000, ky_hieu="C26TBB")], bang(*dong_so, tieu_de=tieu_de))
    assert kq["lech_tien"] == kq["thieu_trong_so"] == kq["khong_co_tep"] == []
    assert len(kq["khong_du_thong_tin"]) == 2 and all(m["chenh"] is None for m in kq["khong_du_thong_tin"])



def test_mot_dong_so_thieu_thong_tin_chi_giai_thich_duoc_mot_hoa_don():
    khong_so = _bo_truong(dong(9, gia_tri=1_000_000, thue=100_000), "Số hóa đơn", "Ngày hóa đơn", "Ký hiệu hóa đơn")
    kq = doi_chieu([hd(1, ngay=1), hd(2, ngay=8), hd(3, ngay=15)], bang(khong_so))
    assert len(kq["khong_du_thong_tin"]) == 1 and len(kq["thieu_trong_so"]) == 2
    assert all("đã tính cho hoá đơn khác" in m["ly_do"] for m in kq["thieu_trong_so"])


def test_dong_so_cung_so_cua_hai_nguoi_ban_khong_bi_cong_don():
    cot = ("Mã số thuế/CCCD", "Ngày hóa đơn")
    kq = doi_chieu([hd(5)], bang(_bo_truong(dong(5, ct="PK1"), *cot), _bo_truong(dong(5, ncc="B", ct="PK2", gia_tri=7_000_000, thue=700_000), *cot)))
    cua_hd = [m for m in kq["khong_du_thong_tin"] if m["ref"] == "hd5.xml"]
    assert [(m["tong_so"], m["chenh"]) for m in cua_hd] == [(1_100_000, 0)]


@pytest.mark.parametrize("dong_ky", [
    "Từ ngày 01 tháng 12 đến ngày 31 tháng 12 năm 2026",
    "Từ ngày 01 tháng 12 năm 2026 đến hết ngày 31 tháng 12 năm 2026",
    "Từ ngày 01 tháng 12 năm 2026 đến ngày 31/12/2026",
    "Từ ngày 01/12 đến ngày 31/12/2026",
])
def test_ky_viet_bang_chu_hoac_tron_so_va_chu(dong_ky):
    kq = doi_chieu([hd(1, ngay=1), hd(3, ngay=30)], bang(dong(2, ngay=10), ky=dong_ky))
    assert kq["khoang"]["so_sach"] == ["2026-12-01", "2026-12-31"] and so_cua(kq["thieu_trong_so"]) == ["1", "3"]


def _khong_so(ct, **kw):
    return dong("", ct=ct, **kw)


def test_so_de_trong_so_hoa_don_nhieu_dong_hang_thi_cong_ca_lan_ghi():
    b = bang(_khong_so("NK1", gia_tri=400_000, thue=40_000), _khong_so("NK1", gia_tri=600_000, thue=60_000))
    kq = doi_chieu([hd(1)], b)
    assert kq["thieu_trong_so"] == [] and so_cua(kq["khong_du_thong_tin"]) == ["1"]
    assert kq["khong_du_thong_tin"][0]["tong_so"] == 1_100_000 and len(kq["khong_du_thong_tin"][0]["dong_so"]) == 2


def test_hai_hoa_don_ghi_chung_mot_chung_tu_thi_moi_dong_van_giai_thich_duoc_mot_hoa_don():
    b = bang(_khong_so("NK1"), _khong_so("NK1", gia_tri=2_000_000, thue=200_000))
    kq = doi_chieu([hd(1), hd(2, tong=2_200_000, thue=200_000)], b)
    assert kq["thieu_trong_so"] == [] and len(kq["khong_du_thong_tin"]) == 2


@pytest.mark.parametrize("dao", [False, True])
def test_ket_qua_khong_phu_thuoc_thu_tu_tep(dao):
    cac = [hd(1, ngay=5), hd(2, ngay=12)]
    b = bang(_khong_so("NK1", ngay=None), _khong_so("NK2", ngay=5))
    kq = doi_chieu(cac[::-1] if dao else cac, b)
    assert kq["thieu_trong_so"] == []
    assert {m["so"]: m["chung_tu"] for m in kq["khong_du_thong_tin"]} == {"1": ["NK2"], "2": ["NK1"]}


@pytest.mark.parametrize("dao", [False, True])
def test_doi_cho_de_giai_thich_them_duoc_mot_hoa_don(dao):
    # Hoá đơn 1 thích NK1 hơn (đúng ngày), nhưng hoá đơn 2 (ký hiệu khác NK2) chỉ dùng được NK1: hoá đơn 1 phải nhường sang NK2.
    cac = [hd(1, ngay=5), hd(2, ngay=5, ky_hieu="C26TBB")]
    b = bang(_khong_so("NK1", ky_hieu=""), _khong_so("NK2", ky_hieu="C26TAA", ngay=None))
    kq = doi_chieu(cac[::-1] if dao else cac, b)
    assert kq["thieu_trong_so"] == []
    assert {m["so"]: m["chung_tu"] for m in kq["khong_du_thong_tin"]} == {"1": ["NK2"], "2": ["NK1"]}


def test_mot_dong_so_khong_giai_thich_hai_hoa_don():
    kq = doi_chieu([hd(1), hd(2), hd(3)], bang(_khong_so("NK1")))
    assert len(kq["thieu_trong_so"]) == 2

