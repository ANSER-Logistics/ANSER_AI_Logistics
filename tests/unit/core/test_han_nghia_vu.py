"""
tests/unit/core/test_han_nghia_vu.py — hạn nghĩa vụ: ngày tính bằng mã, thiếu hồ sơ thì nói "chưa biết".

Bảng ngày kỳ vọng 2026-2027 tính tay từ các quy tắc trong nghiên cứu 01/12/2026, độc lập với mã.
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.core import han_nghia_vu as hn

D = dt.date
HOM_NAY = D(2026, 12, 1)

DAY_DU = hn.HoSo(
    ky_khai_thue="thang", loai_hinh="khac", tinh="Hải Phòng", co_lao_dong=True, dong_bhxh_hang_thang=True, cho_thue_lai_lao_dong=False,
    pccc="phu_luc_2", co_giay_phep_moi_truong=True, nop_phi_duong_bo_theo_nam=True, dung_hoa_don_dien_tu=True,
    ngay_bat_dau_nghi_tet=D(2027, 2, 3), tong_tai_san={2025: 1_000_000_000, 2026: 600_000_000_000},
)


def han_theo_ma(kq: dict) -> dict[str, list[str]]:
    ra: dict[str, list[str]] = {}
    for m in kq["muc"]:
        ra.setdefault(m["ma"], []).append(m["han"])
    return ra


def test_cac_moc_khach_phai_lam_tu_nay_den_giua_thang_1():
    kq = han_theo_ma(hn.tinh_han_sap_toi(DAY_DU, HOM_NAY, so_ngay=45))
    assert kq["bc_lao_dong_cuoi_nam"] == ["2026-12-04"]
    assert kq["pccc_cuoi_nam"] == ["2026-12-14"]
    assert kq["thue_thang"] == ["2026-11-20", "2026-12-21"]        # kỳ 10 vừa qua; 20/12 là Chủ nhật; 20/01 ngoài 45 ngày
    assert kq["bhxh_thang"] == ["2026-11-30", "2026-12-31"]
    assert kq["phi_duong_bo_nam"] == ["2026-12-31"]
    assert kq["hoa_don_210"] == kq["giam_thue_gtgt_het"] == ["2026-12-31"]
    assert kq["bc_atvsld_nam"] == kq["bc_tai_nan_ld_nam"] == kq["bc_y_te_ld_cuoi_nam"] == ["2027-01-08"]
    assert kq["bc_bhtn_nam"] == kq["bc_moi_truong_nam"] == ["2027-01-14"]
    assert kq["thong_bao_nghi_tet"] == ["2027-01-04"]
    assert "thue_quy" not in kq and "bctc_30_ngay" not in kq and "bc_cho_thue_lai" not in kq
    assert "atvsld_ha_noi_2026" not in kq and "atvsld_dong_nai_2026" not in kq


def test_han_vua_qua_van_hien_va_ghi_da_qua():
    muc = {m["ma"]: m for m in hn.tinh_han_sap_toi(DAY_DU, HOM_NAY)["muc"]}
    dot_2 = muc["quy_thien_tai_dot_2"]
    assert (dot_2["han"], dot_2["tinh_trang"], dot_2["con_ngay"]) == ("2026-11-27", "da_qua", -4)      # "trước 30/11"
    assert muc["bc_lao_dong_cuoi_nam"]["tinh_trang"] == "trong_7_ngay"


def _ca_nam_2027(**doi) -> dict[str, list[str]]:
    ho_so = hn.HoSo(**{**DAY_DU.__dict__, **doi})
    # Từ 25/01/2027 tới cuối tháng 12, cộng cửa sổ đủ dài để bắt hạn tháng 1/2028.
    kq = hn.tinh_han_sap_toi(ho_so, D(2027, 1, 25), so_ngay=400, qua_ngay=0)
    return {k: [x for x in v if x <= "2027-12-31"] for k, v in han_theo_ma(kq).items()}


def test_bang_ngay_2027():
    kq = _ca_nam_2027()
    assert kq["thue_thang"] == ["2027-02-22", "2027-03-22", "2027-04-20", "2027-05-20", "2027-06-21", "2027-07-20", "2027-08-20",
                                "2027-09-20", "2027-10-20", "2027-11-22", "2027-12-20"]
    assert kq["bhxh_thang"] == ["2027-02-01", "2027-03-01", "2027-03-31", "2027-05-04", "2027-05-31", "2027-06-30", "2027-08-02",
                                "2027-08-31", "2027-09-30", "2027-11-01", "2027-11-30", "2027-12-31"]
    assert kq["tndn_tam_nop"] == ["2027-02-01", "2027-05-04", "2027-08-02", "2027-11-01"]
    assert kq["quyet_toan_nam"] == kq["bctc_90_ngay"] == ["2027-03-31"]
    assert kq["bc_lao_dong_giua_nam"] == ["2027-06-04"] and kq["bc_lao_dong_cuoi_nam"] == ["2027-12-03"]
    assert kq["pccc_giua_nam"] == ["2027-06-14"] and kq["pccc_cuoi_nam"] == ["2027-12-14"]
    assert kq["bc_y_te_ld_giua_nam"] == ["2027-07-02"]
    assert kq["quy_thien_tai_dot_1"] == ["2027-07-30"] and kq["quy_thien_tai_dot_2"] == ["2027-11-29"]
    assert kq["phi_duong_bo_nam"] == ["2027-12-31"]


def test_khai_theo_quy_va_doanh_nghiep_tu_nhan():
    kq = _ca_nam_2027(ky_khai_thue="quy", loai_hinh="dntn_hop_danh")
    assert kq["thue_quy"] == ["2027-02-01", "2027-05-04", "2027-08-02", "2027-11-01"] and "thue_thang" not in kq
    assert kq["bctc_30_ngay"] == ["2027-02-01"] and "bctc_90_ngay" not in kq


@pytest.mark.parametrize("tinh,ma", [("TP. Hà Nội", "atvsld_ha_noi_2026"), ("Thành phố Đồng Nai", "atvsld_dong_nai_2026"),
                                     ("tỉnh Đồng Nai", "atvsld_dong_nai_2026")])
def test_moc_rieng_theo_tinh(tinh, ma):
    kq = han_theo_ma(hn.tinh_han_sap_toi(hn.HoSo(co_lao_dong=True, tinh=tinh), HOM_NAY))
    assert ma in kq and sum(k.startswith("atvsld_") for k in kq) == 1


def test_ho_so_trong_thi_hien_chua_biet_kem_cau_hoi():
    kq = hn.tinh_han_sap_toi(hn.HoSo(), HOM_NAY)
    muc = {m["ma"]: m for m in kq["muc"]}
    for ma in ("thue_thang", "bhxh_thang", "pccc_cuoi_nam", "bc_lao_dong_cuoi_nam"):
        assert muc[ma]["ap_dung"] == "chua_biet" and muc[ma]["cau_hoi"], ma
    assert muc["giam_thue_gtgt_het"]["ap_dung"] == "co"
    can = {c["truong"] for c in kq["can_bo_sung"]}
    assert {"ky_khai_thue", "co_lao_dong", "pccc", "tinh", "tong_tai_san", "ngay_bat_dau_nghi_tet"} <= can
    assert "thong_bao_nghi_tet" not in muc      # chưa biết ngày nghỉ thì không bịa ngày thông báo


def test_noi_khong_thi_an():
    ho_so = hn.HoSo(co_lao_dong=False, pccc="khong", co_giay_phep_moi_truong=False, nop_phi_duong_bo_theo_nam=False,
                    dung_hoa_don_dien_tu=False)
    kq = han_theo_ma(hn.tinh_han_sap_toi(ho_so, HOM_NAY))
    assert not [k for k in kq if k.startswith(("bc_", "pccc", "bhxh", "atvsld", "phi_", "hoa_don", "thong_bao"))]


def test_pccc_phu_luc_1_la_chua_biet_khong_phai_co():
    muc = [m for m in hn.tinh_han_sap_toi(hn.HoSo(pccc="phu_luc_1"), HOM_NAY)["muc"] if m["ma"] == "pccc_cuoi_nam"]
    assert muc and muc[0]["ap_dung"] == "chua_biet"


@pytest.mark.parametrize("tai_san,tien", [(0, 500_000), (1_000_000_000, 500_000), (2_500_000_000, 500_000), (10_000_000_000, 2_000_000),
                                          (500_000_000_000, 100_000_000), (600_000_000_000, 100_000_000)])
def test_tien_quy_thien_tai(tai_san, tien):
    assert hn.tien_quy_thien_tai(tai_san) == tien


def test_tien_quy_dung_nam_va_thieu_thi_de_trong():
    muc = {m["ma"]: m for m in hn.tinh_han_sap_toi(DAY_DU, HOM_NAY)["muc"]}
    assert muc["quy_thien_tai_dot_2"]["so_tien_ca_nam"] == 500_000      # quỹ 2026 theo tài sản cuối 2025
    assert muc["quy_thien_tai_dot_2"]["so_tien_toi_thieu_dot_nay"] is None
    nam_sau = {m["ma"]: m for m in hn.tinh_han_sap_toi(DAY_DU, D(2027, 7, 1))["muc"]}["quy_thien_tai_dot_1"]
    assert (nam_sau["so_tien_ca_nam"], nam_sau["so_tien_toi_thieu_dot_nay"]) == (100_000_000, 50_000_000)
    thieu = {m["ma"]: m for m in hn.tinh_han_sap_toi(hn.HoSo(), HOM_NAY)["muc"]}["quy_thien_tai_dot_2"]
    assert thieu["so_tien_ca_nam"] is None and any("2025" in g for g in thieu["ghi_chu"])


def test_tai_san_am_bi_tu_choi():
    with pytest.raises(ValueError):
        hn.tien_quy_thien_tai(-1)


def test_giay_to_xe():
    xe = (hn.PhuongTien("15C-000.00", phu_hieu_het_han=D(2026, 12, 10), kiem_dinh_het_han=D(2026, 9, 1), bao_hiem_het_han=D(2027, 6, 1)),)
    muc = [m for m in hn.tinh_han_sap_toi(hn.HoSo(phuong_tien=xe), HOM_NAY)["muc"] if m["ma"].startswith("xe_")]
    assert [(m["ma"], m["han"], m["tinh_trang"]) for m in muc] == [("xe_kiem_dinh", "2026-09-01", "da_qua"),
                                                                  ("xe_phu_hieu", "2026-12-10", "sap_toi")]
    assert next(m for m in muc if m["ma"] == "xe_phu_hieu")["nhac_tu"] == "2026-11-25"


def test_moi_dong_co_nguon_nhan_va_chua_duyet():
    kq = hn.tinh_han_sap_toi(DAY_DU, HOM_NAY, so_ngay=400)
    assert kq["muc"]
    for m in kq["muc"]:
        assert m["nguon"].startswith("https://") and m["bang_chung"] in hn.NHAN_BANG_CHUNG and m["can_cu"], m["ma"]
        assert (m["duyet"], m["nguoi_duyet"]) == ("can_xac_nhan", None), m["ma"]
    assert [m["han"] for m in kq["muc"]] == sorted(m["han"] for m in kq["muc"])


def test_da_duyet_thi_ghi_nguoi_duyet(monkeypatch):
    monkeypatch.setitem(hn.DA_DUYET, "thue_thang", "Kế toán thử, 02/12/2026")
    m = next(x for x in hn.tinh_han_sap_toi(DAY_DU, HOM_NAY)["muc"] if x["ma"] == "thue_thang")
    assert (m["duyet"], m["nguoi_duyet"]) == ("da_duyet", "Kế toán thử, 02/12/2026")


def test_khong_con_le_phi_mon_bai():
    chu = " ".join(q.ten.casefold() for q in hn.QUY_TAC)
    assert "môn bài" not in chu and "lệ phí" not in chu


def test_ma_khong_trung_va_nhan_hop_le():
    ma = [q.ma for q in hn.QUY_TAC]
    assert len(ma) == len(set(ma)) and all(q.bang_chung in hn.NHAN_BANG_CHUNG for q in hn.QUY_TAC)


def test_ngoai_lich_nghi_da_biet_thi_noi():
    muc = hn.tinh_han_sap_toi(DAY_DU, D(2027, 12, 20), so_ngay=60)["muc"]
    bhxh = {m["ky"]: m for m in muc if m["ma"] == "bhxh_thang"}
    assert bhxh["tháng 11/2027"]["lich_nghi_da_biet"] is True
    assert bhxh["tháng 12/2027"]["lich_nghi_da_biet"] is False      # hạn tháng 1/2028, chưa có lịch nghỉ


@pytest.mark.parametrize("goc,cach,mong", [
    (D(2027, 2, 6), hn.DUNG_NGAY, D(2027, 2, 11)),      # giữa Tết thì dời qua hết Tết
    (D(2027, 2, 11), hn.TRUOC_NGAY, D(2027, 2, 3)),
    (D(2026, 12, 31), hn.HET_NGAY, D(2026, 12, 31)),
    (D(2027, 1, 2), hn.HET_NGAY, D(2027, 1, 2)),
])
def test_ba_cach_tinh(goc, cach, mong):
    assert hn.tinh_han(goc, cach) == mong


@pytest.mark.parametrize("tieu_de,co", [
    ("Sửa đổi, bổ sung một số điều của Nghị định số 105/2025/NĐ-CP ngày 15 tháng 5 năm 2025", "phòng cháy"),
    ("Thay thế Thông tư 07/2016/TT-BLĐTBXH", "an toàn"),
    ("Hướng dẫn Luật Bảo hiểm xã hội số 41/2024/QH15", "bảo hiểm xã hội"),
])
def test_van_ban_moi_nhac_can_cu_thi_gan_co(tieu_de, co):
    assert any(co in t for t in hn.can_cu_lien_quan(tieu_de))


@pytest.mark.parametrize("tieu_de", ["Sửa đổi Thông tư 107/2016/TT-BLĐTBXH", "Sửa đổi Nghị định 1105/2025/NĐ-CP",
                                     "Quy định về thời giờ làm việc", "Nghị định 105/2025/NĐ-CPX"])
def test_so_hieu_gan_giong_khong_gan_co(tieu_de):
    assert hn.can_cu_lien_quan(tieu_de) == []
