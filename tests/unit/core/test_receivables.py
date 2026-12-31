"""
Kiểm thử src/core/receivables.py. Mọi tên, mã số thuế và số tiền ở đây là hư cấu.

Ngoài phép tính, file này canh GIỌNG của câu gợi ý: bảng số dư không cho thấy phiếu nào, nên máy
chỉ được hỏi, phải kể cả nguyên nhân bình thường, và không khuyên gộp mã hay đòi tiền.
"""

from __future__ import annotations

import pytest

from src.core.partner_import import KHACH_HANG, NHA_CUNG_CAP, Partner
from src.core.receivables import audit_partners, suc_khoe_von_luu_dong


def kh(code, name="CÔNG TY TNHH THỬ", so_du=0.0, mst="0991234566") -> Partner:
    return Partner(code=code, name=name, balance=so_du, tax_id=mst, role=KHACH_HANG)


def ncc(code, name="CÔNG TY TNHH NCC", so_du=0.0, mst="9902000029") -> Partner:
    return Partner(code=code, name=name, balance=so_du, tax_id=mst, role=NHA_CUNG_CAP)


def kinds(kq) -> list[str]:
    return [f["kind"] for f in kq["findings"]]


def lay(kq, kind) -> list[dict]:
    return [f for f in kq["findings"] if f["kind"] == kind]


# ---------------------------------------------------------------------------
# Số dư ngược dấu
# ---------------------------------------------------------------------------

def test_phai_thu_am_duoc_bao_va_quy_ra_tien():
    kq = audit_partners([kh("KH053", "NGUYỄN VĂN MẪU", -1_200_000, "")])
    f = lay(kq, "negative_receivable")[0]
    assert f["money_impact"] == 1_200_000
    assert f["code"] == "KH053"


def test_phai_thu_am_thi_hoi_du_nguyen_nhan_chu_khong_khang_dinh_thieu_hoa_don():
    """Khách ứng trước là chuyện thường. Hoá đơn bán hàng đi theo ngày giao, không theo ngày thu tiền."""
    f = lay(audit_partners([kh("A", so_du=-8_500_000)]), "negative_receivable")[0]
    assert f["severity"] == "trung bình"
    goi_y = f["suggestion"]
    assert "8.500.000 đồng" in goi_y and "Hỏi kế toán" in goi_y
    for nguyen_nhan in ("ứng trước", "chưa ghi doanh thu", "công ty gửi chứng từ giao hàng chậm",
                        "khách khác ghi nhầm"):
        assert nguyen_nhan in goi_y


def test_phai_tra_am_thi_hoa_don_chua_vao_so_va_ung_truoc_dung_truoc_tra_nham():
    f = lay(audit_partners([], [ncc("N", so_du=-5_000_000)]), "negative_payable")[0]
    goi_y = f["suggestion"]
    assert "5.000.000 đồng" in goi_y
    assert (goi_y.index("chưa vào sổ") < goi_y.index("ứng trước") < goi_y.index("trả hai lần"))
    assert "công ty gửi hoá đơn chậm" in goi_y
    assert "đòi" not in goi_y


def test_phai_tra_am_duoc_bao_rieng_khong_gop_voi_phai_thu():
    kq = audit_partners([], [ncc("NCCMAU03", "NCC MẪU MỘT", -3_000)])
    assert kinds(kq) == ["negative_payable"]
    assert lay(kq, "negative_payable")[0]["money_impact"] == 3_000


def test_so_du_duong_khong_bi_bao():
    kq = audit_partners([kh("A", so_du=1_000_000)])
    assert lay(kq, "negative_receivable") == []


def test_so_du_None_khong_bi_coi_la_am():
    """`None` là CHƯA BIẾT. Coi nó là 0 hay số âm đều là bịa dữ liệu."""
    p = Partner(code="A", name="CÔNG TY A", balance=None, tax_id="0991234566")
    assert lay(audit_partners([p]), "negative_receivable") == []


# ---------------------------------------------------------------------------
# Tập trung khách hàng — tin kinh doanh, không phải lỗi sổ
# ---------------------------------------------------------------------------

def test_khach_dau_va_ba_khach_dau_nam_chung_mot_phat_hien_muc_thap():
    ds = [kh(c, so_du=v) for c, v in
          [("A", 300), ("B", 200), ("C", 100), ("D", 100), ("E", 100),
           ("F", 100), ("G", 100)]]
    fs = lay(audit_partners(ds), "customer_concentration")
    assert len(fs) == 1, "hai dòng là đếm khoản nợ của khách đầu hai lần"
    f = fs[0]
    assert f["title"] == "Khách nợ nhiều nhất chiếm 30% tiền phải thu, ba khách đầu chiếm 60%"
    assert f["severity"] == "thấp"
    assert f["code"] == "A" and f["money_impact"] == 300
    assert f["evidence"]["số_dư_ba_khách_đầu"] == [300, 200, 100]
    assert "không phải lỗi sổ" in f["suggestion"]


@pytest.mark.parametrize("no,co_bao", [
    ([100] * 5, False),                 # nợ đều nhau: ba khách đầu chiếm 60% chỉ vì có năm khách
    ([100] * 6, False),
    ([400, 200, 200, 200], False),      # đúng 40%
    ([410, 200, 200, 190], True),
    ([100], False),                     # một, hai khách nợ thì khách đầu luôn từ một nửa trở lên
    ([100, 100], False),
    ([900, 100], False),
    ([100_000_000] * 5 + [1_000] * 2, False),       # hai khoản lặt vặt không làm thành bảy khách
    ([100_000_000] * 2 + [1_000] * 5, False),
    ([1_000_000] + [50] * 200, True),   # một khách giữ 99% giữa hai trăm khách: ca tập trung nặng nhất, phải nói
    ([500_000, 495_000] + [180] * 50, True),
    ([98_500] + [15] * 100, True),      # nhiều khoản nhỏ cộng lại trên 1% thì vẫn là nhiều khách
    ([200, 150, 150] + [100] * 5, True),    # tám khách: khách đầu đúng 20%
    ([100] * 7, False),
])
def test_it_khach_thi_chi_bao_khi_mot_khach_vuot_40_phan_tram(no, co_bao):
    ds = [kh(f"K{i}", so_du=v) for i, v in enumerate(no)]
    assert bool(lay(audit_partners(ds), "customer_concentration")) == co_bao


def test_khach_khong_no_khong_duoc_tinh_vao_so_khach():
    """Ngưỡng "ít khách" đếm khách CÒN NỢ: thêm khách số dư 0, âm hay chưa biết không đổi kết quả."""
    ds = [kh(f"K{i}", so_du=100) for i in range(6)]
    ds += [kh("O", so_du=0), kh("P", so_du=-50), kh("Q", so_du=None)]
    assert lay(audit_partners(ds), "customer_concentration") == []


def test_phai_thu_deu_thi_khong_bao_tap_trung():
    ds = [kh(f"K{i}", so_du=100) for i in range(10)]
    assert lay(audit_partners(ds), "customer_concentration") == []


def test_so_du_am_khong_lam_meo_ty_le_tap_trung():
    """
    Mẫu số phải là tổng các số dư DƯƠNG.

    Cộng cả số âm vào sẽ làm mẫu số teo lại và đẩy tỷ lệ lên quá 100% — một con số vô nghĩa nhưng
    vẫn qua được mọi ngưỡng, nên sẽ không ai phát hiện ra là sai.
    """
    ds = [kh("A", so_du=600), kh("B", so_du=300), kh("C", so_du=300),
          kh("E", so_du=-1_000)]
    f = lay(audit_partners(ds), "customer_concentration")[0]
    assert f["evidence"]["tổng_phải_thu"] == 1200
    assert f["evidence"]["tỷ_lệ_%"] == 50.0


def test_khong_co_khach_nao_thi_khong_no_ra_loi():
    kq = audit_partners([])
    assert kq["findings"] == []
    assert kq["summary"]["tổng_phải_thu"] == 0


# ---------------------------------------------------------------------------
# Vừa là khách vừa là nhà cung cấp
# ---------------------------------------------------------------------------

def test_ca_hai_chieu_cung_duong_thi_neu_kha_nang_bu_tru_kem_dieu_kien():
    a = kh("KH021", "CÔNG TY MẪU HAI", 50_000_000, "9906000069")
    b = ncc("KH021", "CÔNG TY MẪU HAI", 30_000_000, "9906000069")
    f = lay(audit_partners([a], [b]), "partner_both_roles")[0]
    assert f["money_impact"] == 30_000_000, "bù trừ được bằng số NHỎ HƠN"
    assert f["evidence"]["bù_trừ_được"] == 30_000_000
    assert "hợp đồng phải có điều khoản bù trừ" in f["suggestion"]
    assert "biên bản đối chiếu" in f["suggestion"]


@pytest.mark.parametrize("so_du_ncc", [0, 20_000_000, None])
def test_khach_am_ma_cung_la_ncc_thi_chi_mot_phat_hien(so_du_ncc):
    """Hai dòng cho cùng một số tiền là đếm hai lần; và chưa có phiếu thì không khẳng định là ghi nhầm tài khoản."""
    a = kh("KH021", "CÔNG TY MẪU HAI", -28_000_000, "9906000069")
    b = ncc("NCC021", "CÔNG TY MẪU HAI", so_du_ncc, "9906000069")
    fs = audit_partners([a], [b])["findings"]
    assert [f["kind"] for f in fs] == ["negative_receivable"]
    f = fs[0]
    assert f["severity"] == "trung bình" and f["money_impact"] == 28_000_000
    assert "cũng là nhà cung cấp" in f["title"]
    assert f["evidence"]["số_dư"] == -28_000_000
    assert f["evidence"]["mã_nhà_cung_cấp"] == "NCC021"
    assert f["evidence"]["số_dư_phải_trả"] == so_du_ncc, "chưa biết thì để trống, không ghi 0"


def test_khach_am_khong_phai_ncc_thi_khong_nhac_vai_nha_cung_cap():
    f = lay(audit_partners([kh("A", so_du=-1_000_000)], [ncc("N", so_du=5)]), "negative_receivable")[0]
    assert "nhà cung cấp" not in f["title"] + f["suggestion"]
    assert "mã_nhà_cung_cấp" not in f["evidence"]


def test_ca_hai_chieu_bang_khong_thi_khong_bao():
    a = kh("KHMAU22", "CÔNG TY MẪU BA", 0, "9905000059")
    b = ncc("KHMAU22", "CÔNG TY MẪU BA", 0, "9905000059")
    assert lay(audit_partners([a], [b]), "partner_both_roles") == []


def test_gop_theo_ma_so_thue_ke_ca_khi_ma_doi_tac_khac_nhau():
    a = kh("KHMAU99", "CÔNG TY X", 10_000_000, "9906000069")
    b = ncc("NCCMAU99", "CÔNG TY X", 4_000_000, "9906000069")
    assert len(lay(audit_partners([a], [b]), "partner_both_roles")) == 1


def test_khong_co_mst_thi_gop_theo_ma_doi_tac():
    a = kh("X1", "Ông A", 10_000, "")
    b = ncc("X1", "Ông A", 4_000, "")
    assert len(lay(audit_partners([a], [b]), "partner_both_roles")) == 1


def test_khong_co_mst_ma_ten_viet_khac_hoa_thuong_khoang_trang_van_la_mot():
    assert len(lay(audit_partners([kh("x1", "ÔNG  A", 10_000, "")], [ncc("X1", "Ông A ", 4_000, "")]), "partner_both_roles")) == 1


@pytest.mark.parametrize("no", [30_000_000, -5_000_000])
def test_trung_ma_ma_khac_ten_thi_khong_phai_mot_doi_tac(no):
    kq = audit_partners([kh("001", "Anh Tư", no, "")], [ncc("001", "Chị Năm", 18_000_000, "")])
    assert not lay(kq, "partner_both_roles")
    assert not any("cũng là" in f["title"] for f in kq["findings"])


def _khach_no_50(so_du=50_000_000):
    return kh("K1", "CÔNG TY MẪU HAI", so_du, "9906000069")


def _hai_ma_ncc(a, b, dao):
    ds = [ncc("N1", "CÔNG TY MẪU HAI", a, "9906000069"), ncc("N2", "CÔNG TY MẪU HAI", b, "9906000069")]
    return ds[::-1] if dao else ds


@pytest.mark.parametrize("dao", [False, True])
def test_ncc_co_hai_ma_thi_cong_lai_va_khong_phu_thuoc_thu_tu_dong(dao):
    f = lay(audit_partners([_khach_no_50()], _hai_ma_ncc(10_000_000, 0, dao)), "partner_both_roles")
    assert [x["evidence"]["bù_trừ_được"] for x in f] == [10_000_000]
    assert f[0]["severity"] == "trung bình"
    assert f[0]["evidence"]["mã_nhà_cung_cấp"] == "N1, N2" and f[0]["evidence"]["số_dư_phải_trả"] == 10_000_000

    am = lay(audit_partners([_khach_no_50(-8_000_000)], _hai_ma_ncc(10_000_000, 0, dao)), "negative_receivable")[0]
    assert (am["evidence"]["mã_nhà_cung_cấp"], am["evidence"]["số_dư_phải_trả"]) == ("N1, N2", 10_000_000)


def test_mot_ma_ncc_chua_biet_so_du_thi_cong_phan_da_biet_va_noi_con_thieu():
    f = lay(audit_partners([_khach_no_50()], _hai_ma_ncc(10_000_000, None, False)), "partner_both_roles")[0]
    assert f["evidence"]["số_dư_phải_trả"] == 10_000_000 and f["evidence"]["số_mã_chưa_có_số_dư"] == 1
    assert "Mã N2 chưa có số dư" in f["suggestion"]
    f = lay(audit_partners([_khach_no_50()], _hai_ma_ncc(None, None, False)), "partner_both_roles")[0]
    assert f["evidence"]["số_dư_phải_trả"] is None, "không mã nào biết thì là chưa biết, không phải 0"


def test_khach_co_hai_ma_thi_khong_dem_mot_khoan_phai_tra_hai_lan():
    ds = [kh("K1", "CÔNG TY MẪU HAI", 50, "9906000069"), kh("K2", "CÔNG TY MẪU HAI", 40, "9906000069")]
    [f] = lay(audit_partners(ds, [ncc("N1", "CÔNG TY MẪU HAI", 30, "9906000069")]), "partner_both_roles")
    assert f["money_impact"] == 30 and f["evidence"]["mã_khách_hàng"] == "K1, K2"


def test_ncc_am_ma_cung_la_khach_thi_noi_trong_mot_phat_hien_khong_co_cau_trai_nguoc():
    """Phải thu dương, phải trả âm: hai số cùng phía, không có gì để bù trừ."""
    fs = audit_partners([_khach_no_50()], [ncc("N1", "CÔNG TY MẪU HAI", -50_000_000, "9906000069")])["findings"]
    assert [f["kind"] for f in fs] == ["negative_payable"]
    f = fs[0]
    assert f["title"] == "Nhà cung cấp có số dư phải trả âm, cũng là khách hàng"
    assert (f["evidence"]["mã_khách_hàng"], f["evidence"]["số_dư_phải_thu"]) == ("K1", 50_000_000)
    assert "Không phải lỗi" not in f["suggestion"] and "cũng là khách hàng" in f["suggestion"]


def test_mot_ma_am_mot_ma_duong_thi_khong_noi_khong_phai_loi():
    fs = audit_partners([_khach_no_50()], _hai_ma_ncc(10_000_000, -10_000_000, False))["findings"]
    assert [f["code"] for f in fs if f["kind"] == "negative_payable"] == ["N2"]
    assert not any("Không phải lỗi" in f["suggestion"] for f in fs)


@pytest.mark.parametrize("thu,tra,ma_thieu", [(None, 20_000_000, "K1"), (50_000_000, None, "N1")])
def test_hai_vai_ma_mot_so_du_chua_biet_thi_noi_chua_biet(thu, tra, ma_thieu):
    [f] = lay(audit_partners([_khach_no_50(thu)], [ncc("N1", "CÔNG TY MẪU HAI", tra, "9906000069")]), "partner_both_roles")
    assert f["severity"] == "thấp" and f["money_impact"] is None
    assert f"Mã {ma_thieu} chưa biết số dư nên chưa nói được" in f["suggestion"]
    assert "Không phải lỗi" not in f["suggestion"]


# ---------------------------------------------------------------------------
# Mã số thuế
# ---------------------------------------------------------------------------

def test_mst_sai_so_kiem_tra_bao_muc_cao():
    f = lay(audit_partners([kh("A", "CÔNG TY A", 0, "0991234562")]), "invalid_tax_id")[0]
    assert f["severity"] == "cao"


def test_mst_sai_thi_viec_can_lam_cua_khach_va_nha_cung_cap_khac_nhau():
    """Với khách thì mình xuất hoá đơn, với nhà cung cấp thì mình nhận hoá đơn."""
    kq = audit_partners([kh("A", "CÔNG TY A", 0, "0991234562")], [ncc("N", "CÔNG TY N", 0, "0991234562")])
    khach, nha_cc = (next(f for f in lay(kq, "invalid_tax_id") if f["code"] == ma) for ma in ("A", "N"))
    assert "trước khi xuất hoá đơn tiếp theo" in khach["suggestion"]
    assert "khấu trừ" not in khach["suggestion"]
    assert "hoá đơn họ đã xuất" in nha_cc["suggestion"] and "trước khi khấu trừ thuế" in nha_cc["suggestion"]
    assert "xuất hoá đơn tiếp theo" not in nha_cc["suggestion"]


def test_khong_con_goi_co_quan_thue_bang_ten_cu():
    kq = audit_partners([kh("A", "CÔNG TY A", 0, "0991234562"), kh("B", "CÔNG TY B", 0, "12345")],
                        [ncc("N", "CÔNG TY N", 0, "0991234562"), ncc("M", "CÔNG TY M", 0, "")])
    cau = [f["suggestion"] for f in kq["findings"]]
    assert not any("Tổng cục Thuế" in c for c in cau)
    assert sum("Cục Thuế" in c for c in cau) == 3


def test_thieu_mst_thi_khong_noi_moi_to_chuc_deu_bat_buoc_co():
    """Tổ chức nước ngoài có thể không có mã số thuế; nhà cung cấp thì lấy mã từ hoá đơn họ xuất."""
    kq = audit_partners([kh("A", "CÔNG TY A", 0, "")], [ncc("N", "CÔNG TY N", 0, "")])
    khach, nha_cc = (next(f for f in lay(kq, "missing_tax_id") if f["code"] == ma) for ma in ("A", "N"))
    assert "nước ngoài" in khach["suggestion"] and "bắt buộc" not in khach["suggestion"]
    assert "trước lần xuất hoá đơn" in khach["suggestion"]
    assert "hoá đơn họ đã xuất" in nha_cc["suggestion"]


def test_mst_sai_khuon_bao_muc_thap_hon_sai_so_kiem_tra():
    """Sai khuôn có thể chỉ là gõ thiếu; sai số kiểm tra thì chắc chắn sai."""
    khuon = lay(audit_partners([kh("A", "CÔNG TY A", 0, "12345")]), "invalid_tax_id")[0]
    kiem = lay(audit_partners([kh("B", "CÔNG TY B", 0, "0991234562")]), "invalid_tax_id")[0]
    assert khuon["severity"] == "trung bình"
    assert kiem["severity"] == "cao"


def test_so_dinh_danh_ca_nhan_12_so_KHONG_bi_bao_la_sai():
    """
    Đã gặp trên sổ thật: hộ kinh doanh và cá nhân ghi số định danh thay mã số thuế. Báo chúng là
    "không đúng khuôn" là buộc tội những dòng hợp lệ, người đọc sẽ thôi tin phần còn lại.
    """
    ds = [kh("KHMAU71", "HỘ KINH DOANH LÊ VĂN MẪU 1983", 5_000_000, "700000000001"),
          kh("KHMAU86", "TRẦN THỊ MẪU", 1_000_000, "700000000002")]
    assert lay(audit_partners(ds), "invalid_tax_id") == []


def test_hai_khach_dung_chung_mot_so_dinh_danh_thi_van_bao_trung():
    ds = [kh("A", "LÊ VĂN MẪU", 1_000, "700000000001"),
          kh("B", "LE VAN MAU", 2_000, "700000000001")]
    assert len(lay(audit_partners(ds), "duplicate_partner")) == 1


def test_ca_nhan_khong_co_mst_thi_KHONG_bao():
    """Đã gặp trên sổ thật: nhiều khách là khách lẻ. Báo hết thì báo cáo thành rác."""
    kq = audit_partners([kh("KHMAU23", "Phạm Văn Mẫu", 500_000, "")])
    assert lay(kq, "missing_tax_id") == []
    assert lay(kq, "invalid_tax_id") == []


def test_to_chuc_khong_co_mst_thi_BAO():
    kq = audit_partners([kh("A", "CÔNG TY TNHH KHÔNG MST", 500_000, "")])
    assert len(lay(kq, "missing_tax_id")) == 1


def test_mot_mst_dung_cho_hai_ma_khach_thi_bao_trung():
    ds = [kh("KHMAU10", "CÔNG TY A", 5_000_000, "0991234566"),
          kh("KHMAU88", "CTY A", 3_000_000, "0991234566")]
    f = lay(audit_partners(ds), "duplicate_partner")[0]
    assert f["evidence"]["các_mã"] == ["KHMAU10", "KHMAU88"]
    assert f["evidence"]["tổng_số_dư"] == 8_000_000
    assert f["severity"] == "trung bình", "có thể cố ý tách mã, nên là câu hỏi chứ không phải lỗi"
    assert "chia nhỏ" in f["suggestion"] and "cố ý tách mã" in f["suggestion"]
    assert "gộp" not in f["suggestion"].lower()
    assert "mã_có_tên_giống_chi_nhánh" not in f["evidence"]


@pytest.mark.parametrize("ten", [
    "DOANH NGHIỆP MẪU - CN 2", "DN MẪU CN2", "Chi nhánh Hà Nội - Công ty Mẫu", "CTY MẪU - Cửa hàng số 3",
    "CTY MẪU - CN Hà Nội", "CTY MẪU (CN Hà Nội)", "CTY MẪU HÀ NỘI CN", "CN Công ty Mẫu tại Hà Nội",
])
def test_trung_mst_ma_ten_giong_chi_nhanh_thi_goi_y_ma_13_so_truoc_va_khong_khuyen_gop(ten):
    ds = [kh("KH008", "DOANH NGHIỆP MẪU", 15_000_000), kh("KH009", ten, 7_000_000)]
    f = lay(audit_partners(ds), "duplicate_partner")[0]
    goi_y = f["suggestion"]
    assert f["evidence"]["mã_có_tên_giống_chi_nhánh"] == ["KH009"]
    assert "KH009" in goi_y
    assert goi_y.index("13 số") < goi_y.index("tạo trùng"), "khả năng chi nhánh phải đứng trước"
    assert "không gộp" in goi_y and "Hỏi kế toán" in goi_y


@pytest.mark.parametrize("ten", [
    "CÔNG TY TNHH CN MẪU", "CTY CP CN MẪU", "CÔNG TY CNC MẪU", "CÔNG TY CHÁNH MẪU", "CÔNG TY CỔ PHẦN CN MẪU",
    "CÔNG TY TNHH MTV CN MẪU", "CÔNG TY TNHH SX TM CN MẪU", "KHU CN MẪU", "KHU CN 2",
])
def test_chu_cong_nghiep_viet_tat_khong_bi_doc_la_chi_nhanh(ten):
    ds = [kh("A", ten), kh("B", ten + " TÊN KHÁC")]
    assert "mã_có_tên_giống_chi_nhánh" not in lay(audit_partners(ds), "duplicate_partner")[0]["evidence"]


def test_moi_ma_trung_het_ten_thi_ten_khong_phai_dau_hieu_chi_nhanh():
    ds = [kh("A", "CTY MẪU - CN 2"), kh("B", "Cty Mẫu - CN 2")]
    f = lay(audit_partners(ds), "duplicate_partner")[0]
    assert "mã_có_tên_giống_chi_nhánh" not in f["evidence"] and "13 số" not in f["suggestion"]


def test_trung_doi_tac_va_sai_ma_so_thue_ma_chua_co_so_du_thi_khong_ghi_0():
    """Chưa biết khác 0: không có tổng, không có tiền, không có 'số dư 0'."""
    f = lay(audit_partners([kh("A", so_du=None), kh("B", so_du=None)]), "duplicate_partner")[0]
    assert f["evidence"]["số_dư_từng_mã"] == [None, None]
    assert f["evidence"]["tổng_số_dư"] is None and f["money_impact"] is None

    f = lay(audit_partners([kh("A", so_du=5_000), kh("B", so_du=None)]), "duplicate_partner")[0]
    assert f["evidence"]["số_dư_từng_mã"] == [5_000, None] and f["evidence"]["tổng_số_dư"] == 5_000
    assert f["evidence"]["số_mã_chưa_có_số_dư"] == 1 and f["money_impact"] == 5_000

    kq = audit_partners([kh("A", "CÔNG TY A", None, "0991234562"), kh("B", "CÔNG TY B", None, "")])
    assert lay(kq, "invalid_tax_id")[0]["evidence"]["số_dư"] is None
    assert lay(kq, "missing_tax_id")[0]["evidence"]["số_dư"] is None


def test_trung_so_dinh_danh_ca_nhan_thi_khong_noi_chuyen_ma_13_so():
    """Mã 13 số là của đơn vị phụ thuộc doanh nghiệp; số định danh 12 số không có chi nhánh."""
    ds = [kh("A", "CỬA HÀNG ÔNG MẪU", 1_000, "700000000001"), kh("B", "ÔNG MẪU", 2_000, "700000000001")]
    assert "13 số" not in lay(audit_partners(ds), "duplicate_partner")[0]["suggestion"]


def test_chi_nhanh_va_cong_ty_me_KHONG_bi_coi_la_trung():
    """13 số và 10 số là hai pháp nhân khác nhau khi xuất hoá đơn."""
    ds = [kh("A", "CÔNG TY MẸ", 0, "0993000034"),
          kh("B", "CHI NHÁNH", 0, "0993000034-001")]
    assert lay(audit_partners(ds), "duplicate_partner") == []


# ---------------------------------------------------------------------------
# Phải thu quy ra số ngày
# ---------------------------------------------------------------------------

def test_phai_thu_qua_nhieu_ngay_doanh_thu_thi_bao_nhu_tin_kinh_doanh():
    kq = audit_partners([kh("A", so_du=1_000_000_000)],
                        doanh_thu_moi_ngay=8_000_000, gia_von_moi_ngay=6_000_000)
    f = lay(kq, "receivable_days_high")[0]
    assert f["title"] == "Phải thu bằng khoảng 125 ngày doanh thu (đã gồm thuế)"
    assert f["severity"] == "thấp"
    assert f["evidence"]["số_ngày"] == 125.0
    assert f["evidence"]["giá_vốn_mỗi_ngày"] == 6_000_000
    assert kq["summary"]["phải_thu_quy_ra_ngày"] == 125.0


def test_chi_co_gia_von_thi_noi_chua_tinh_duoc_chu_khong_chia_cho_gia_von():
    """Phải thu gồm thuế và lãi, giá vốn thì không: chia hai thứ khác gốc cho số ngày cao hơn thật."""
    kq = audit_partners([kh("A", so_du=1_000_000_000)], gia_von_moi_ngay=6_000_000)
    assert lay(kq, "receivable_days_high") == []
    assert "phải_thu_quy_ra_ngày" not in kq["summary"]
    assert any("chưa tính được, cần doanh thu cùng kỳ" in x for x in kq["summary"]["không_phân_tích_được"])


def test_khong_co_doanh_thu_lan_gia_von_thi_bo_qua_chu_khong_doan():
    kq = audit_partners([kh("A", so_du=1_000_000_000)])
    assert lay(kq, "receivable_days_high") == []
    assert "phải_thu_quy_ra_ngày" not in kq["summary"]


def test_doanh_thu_bang_0_khong_lam_chia_cho_khong():
    kq = audit_partners([kh("A", so_du=1_000)], doanh_thu_moi_ngay=0)
    assert lay(kq, "receivable_days_high") == []


def test_duoi_nguong_thi_khong_bao():
    kq = audit_partners([kh("A", so_du=100)], doanh_thu_moi_ngay=100)   # 1 ngày
    assert lay(kq, "receivable_days_high") == []


# ---------------------------------------------------------------------------
# Nói thẳng cái KHÔNG làm được
# ---------------------------------------------------------------------------

def test_tom_tat_noi_ro_khong_tinh_duoc_tuoi_no():
    """
    Số dư không kèm ngày hoá đơn. Nếu không viết ra, người đọc sẽ tưởng phần
    phân tích công nợ này đã bao gồm nợ quá hạn.
    """
    kq = audit_partners([kh("A", so_du=1)])
    ghi_chu = " ".join(kq["summary"]["không_phân_tích_được"])
    assert "Tuổi nợ" in ghi_chu and "Sổ chi tiết công nợ" in ghi_chu


# ---------------------------------------------------------------------------
# Vốn lưu động
# ---------------------------------------------------------------------------

def test_von_luu_dong_quy_ra_ngay_moi_khoan_theo_dung_goc_cua_no():
    """Phải thu theo doanh thu gồm thuế; tồn kho và phải trả theo giá vốn."""
    sk = suc_khoe_von_luu_dong(
        phai_thu=1_000_000_000, phai_tra=300_000_000, ton_kho=600_000_000,
        gia_von_moi_ngay=6_000_000, doanh_thu_moi_ngay=8_000_000,
    )
    assert sk["vốn_lưu_động_kẹt"] == 1_300_000_000
    assert sk["phải_thu_ngày"] == 125.0
    assert sk["tồn_kho_ngày"] == 100.0
    assert sk["phải_trả_ngày"] == 50.0
    assert sk["chu_kỳ_tiền_mặt_ngày"] == 175.0
    assert "chưa_tính_được" not in sk


def test_von_luu_dong_thieu_doanh_thu_thi_noi_ro_la_thieu():
    sk = suc_khoe_von_luu_dong(phai_thu=100, phai_tra=30, ton_kho=50, gia_von_moi_ngay=10)
    assert "phải_thu_ngày" not in sk and "chu_kỳ_tiền_mặt_ngày" not in sk
    assert "cần doanh thu cùng kỳ" in sk["chưa_tính_được"][0]


def test_von_luu_dong_thieu_gia_von_thi_noi_ro_la_thieu():
    sk = suc_khoe_von_luu_dong(phai_thu=100, phai_tra=30, ton_kho=50, doanh_thu_moi_ngay=10)
    assert sk["phải_thu_ngày"] == 10
    assert not {"tồn_kho_ngày", "phải_trả_ngày", "chu_kỳ_tiền_mặt_ngày"} & set(sk)
    assert "cần giá vốn cùng kỳ" in sk["chưa_tính_được"][0]


def test_khong_co_gia_von_thi_chi_tra_ba_so_tuyet_doi():
    sk = suc_khoe_von_luu_dong(phai_thu=100, phai_tra=30, ton_kho=50)
    assert sk["vốn_lưu_động_kẹt"] == 120
    assert "phải_thu_ngày" not in sk


def test_phai_tra_lon_hon_thi_von_ket_am():
    """Được nhà cung cấp cho nợ nhiều hơn phần mình bị chiếm dụng — điều tốt."""
    sk = suc_khoe_von_luu_dong(phai_thu=100, phai_tra=500, ton_kho=50)
    assert sk["vốn_lưu_động_kẹt"] == -350


# ---------------------------------------------------------------------------
# Hình dạng
# ---------------------------------------------------------------------------

def test_moi_phat_hien_cung_hinh_dang_voi_cac_module_khac():
    ds = [kh("A", "CÔNG TY A", -5_000, "0991234562"), kh("B", so_du=900_000)]
    for f in audit_partners(ds, [ncc("N", so_du=-100)])["findings"]:
        assert set(f) == {"kind", "severity", "code", "product", "unit",
                          "title", "evidence", "money_impact", "suggestion"}
        assert f["severity"] in ("cao", "trung bình", "thấp")


def test_nang_truoc_nhieu_tien_truoc():
    ds = [kh("NHO", "CÔNG TY NHỎ", -1_000), kh("SAI", "CÔNG TY SAI", 0, "0991234562"),
          kh("A", so_du=900_000), kh("B", so_du=50_000), kh("C", so_du=50_000)]
    fs = audit_partners(ds)["findings"]
    assert fs[0]["severity"] == "cao"
