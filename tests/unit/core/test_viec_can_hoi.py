"""Gom phát hiện thành việc: một nguyên nhân một việc, câu hỏi không buộc tội, không nói chắc khi chỉ có bảng tổng hợp."""

import datetime as dt
import re
import time

import pytest

from src.core.cap_ma_hang import DanhMuc
from src.core.inventory import InventoryLine, audit_inventory
from src.core.kiem_ke import KiemKe
from src.core.viec_can_hoi import (
    _DICH,
    CAN_HOI,
    KHO_TRUOC,
    KHOP,
    NGHI,
    SO_CAN_SUA,
    TIN,
    KhoKhac,
    _ngoai_tran,
    _phieu_sai_don_vi,
    _viec_gia_lit,
    hoi_truoc,
    lap_viec,
    tin_nhan_ke_toan,
    tin_nhan_kho,
)

KY = {"period_start": "2026-01-01", "period_end": "2026-06-30"}
CUOI = dt.date(2026, 6, 30)


def _d(ma: str, ten: str, cuoi: float = 50, dvt: str = "chai", gia: float = 100_000, xuat: float = 60) -> InventoryLine:
    dau = cuoi + xuat
    return InventoryLine(code=ma, name=ten, unit=dvt, opening_qty=dau, opening_value=dau * gia, out_qty=xuat, out_value=xuat * gia, closing_qty=cuoi, closing_value=cuoi * gia)


def _kho(**cuoi: float) -> list[InventoryLine]:
    return [
        _d("NX08", "Nhớt xe số Alpha 4T 20W40 chai 0,8L", cuoi.get("NX08", 50), gia=80_000),
        _d("NX10", "Nhớt xe số Alpha 4T 20W40 chai 1L", cuoi.get("NX10", 50), gia=95_000),
        _d("TL68C", "Dầu thuỷ lực Beta 68 can 18L", cuoi.get("TL68C", 30), "can", 900_000),
        _d("TL68P", "Dầu thuỷ lực Beta 68 phuy 200L", cuoi.get("TL68P", 9), "phuy", 9_000_000),
        _d("MB3", "Mỡ bò Gamma L3 xô 15kg", cuoi.get("MB3", 12), "xô", 1_100_000),
    ]


def _lap(kho, dem=None):
    kk = None if dem is None else KiemKe(so_dem=dem, ngay=CUOI)
    return lap_viec(kho, audit_inventory(kho, **KY)["findings"], kk, CUOI)


def test_so_sach_dung_thi_khong_co_viec_nao_len_man_dau():
    kq = _lap(_kho())
    assert hoi_truoc(kq.viec) == [] and tin_nhan_ke_toan(kq.viec) == ""


def test_so_dem_khop_thi_mot_viec_noi_ro_hai_ma_va_cau_hoi():
    kq = _lap(_kho(), {"NX08": 38, "NX10": 62, "TL68C": 30, "TL68P": 9, "MB3": 12})
    [v] = hoi_truoc(kq.viec)
    assert (v["loai"], v["nhom"], v["muc_do"], v["chac_chan"], v["hoi_ai"]) == ("nham_ma", SO_CAN_SUA, "cao", KHOP, KHO_TRUOC)
    assert v["cap_ma"] == [{"so_ghi_thua": "NX08", "so_ghi_thieu": "NX10", "so_luong": 12}]
    assert v["tien"] == 12 * 80_000
    assert "NX08" in v["cau_hoi"] and "NX10" in v["cau_hoi"] and v["cau_hoi"].endswith("?")
    assert any("sổ ghi 50, đếm được 38, thiếu 12 chai" in s for s in v["so_lieu"])
    assert any("180.000 đ" in s for s in v["so_lieu"])          # 12 × (95.000 − 80.000): phần giá trị tồn kho thật sự đổi khi sửa mã
    assert "Kho giao nhầm" in v["nguyen_nhan"][0]                # phiếu có thể đúng, không hỏi kế toán như thể họ sai
    assert v["hoi_kho"] in tin_nhan_kho(kq.viec) and v["cau_hoi"] in tin_nhan_ke_toan(kq.viec)


def test_ton_am_la_mot_viec_neu_ca_nguyen_nhan_do_cong_ty():
    kq = _lap(_kho(NX10=-7))
    viec = [v for v in kq.viec if "NX10" in v["ma"]]
    assert len(viec) == 1                                   # giá trị âm, giá vốn lệch của chính mã đó là hệ quả, không kể lại
    [v] = viec
    assert v["chac_chan"] == NGHI and "NX08" in v["ma"]
    assert any("công ty gửi hoá đơn chậm" in n for n in v["nguyen_nhan"]) and len(v["nguyen_nhan"]) >= 3


def test_phan_lech_khong_ghep_duoc_van_duoc_ke_ra():
    kq = _lap(_kho(), {"NX08": 50, "NX10": 50, "TL68C": 30, "TL68P": 9, "MB3": 4})
    [v] = [v for v in kq.viec if v["loai"] == "lech_kho"]
    assert v["ma"] == ["MB3"] and v["hoi_ai"] == "người giữ kho" and v["tien"] == 8 * 1_100_000 and "thiếu 8 xô" in v["so_lieu"][0]


def test_dem_thua_ma_ma_anh_em_chua_dem_thi_viec_la_dem_them():
    kq = _lap(_kho(), {"NX10": 62})
    [v] = hoi_truoc(kq.viec)
    assert v["hoi_ai"] == "người giữ kho" and v["cau_hoi"].startswith("Đếm thêm giúp") and "NX08" in v["cau_hoi"]


def test_doi_bao_bi_hoi_nguoi_giu_kho():
    kq = _lap(_kho(), {"TL68P": 8, "TL68C": 41})
    [v] = [v for v in kq.viec if v["loai"] == "doi_bao_bi"]
    assert v["hoi_ai"] == "người giữ kho" and "phiếu chuyển đổi" in v["cau_hoi"]


def test_gia_mot_lit_la_thi_hoi_don_vi_tinh():
    """Hai bao bì của cùng một thứ dầu: can 50.000 đ/lít, phuy 2.000 đ/lít. Phuy ghi theo lít hoặc theo can mà đơn vị tính để là phuy."""
    kho = [_d("A18", "Nước làm mát Epsilon can 18L", 30, "can", 900_000), _d("A200", "Nước làm mát Epsilon phuy 200L", 295, "phuy", 400_000)]
    [v] = [v for v in _lap(kho).viec if v["loai"] == "don_gia_la"]
    assert v["nhom"] == CAN_HOI and set(v["ma"]) == {"A18", "A200"} and "đơn vị tính" in v["cau_hoi"]
    assert "2.000 đ một lít" in " ".join(v["so_lieu"])


def test_don_vi_tinh_la_lit_thi_khong_bao_gia_la():
    """Hồi quy: ĐVT "Lít" mà tên ghi (200L). Bản đầu chia giá cho 200 và báo gần như mọi mã của bảng."""
    kho = [_d("L18", "Dầu Zeta 46 (18L)", 900, "Lít", 52_000), _d("L200", "Dầu Zeta 46 (200L)", 4_000, "Lít", 47_000)]
    assert not [v for v in _lap(kho).viec if v["loai"] == "don_gia_la"]


def test_chai_phu_gia_nho_dat_hon_theo_lit_la_binh_thuong():
    kho = [_d(f"P{i}", f"Dầu số {i} phuy 200L", 9, "phuy", 9_000_000 + i) for i in range(6)] + [_d("PG", "Phụ gia súc rửa 180ml", 40, "chai", 180_000)]
    assert not [v for v in _lap(kho).viec if v["loai"] == "don_gia_la"]


def test_can_dem_uu_tien_ma_dang_nghi_va_khong_qua_muoi():
    kq = _lap([*_kho(NX10=-7), *(_d(f"K{i:02}", f"Phụ tùng loại {i} kiểu {chr(65 + i)}", 20, "cái", 1_000_000) for i in range(20))])
    assert [m["ma"] for m in kq.can_dem][:2] == ["NX10", "NX08"] and len(kq.can_dem) <= 10


def test_tin_kinh_doanh_khong_len_man_dau_va_khong_vao_tin_nhan():
    kho = [*_kho(), InventoryLine(code="CU", name="Hàng cũ", unit="cái", opening_qty=90, opening_value=90_000_000, closing_qty=90, closing_value=90_000_000)]
    kq = _lap(kho)
    assert any(v["nhom"] == TIN and "CU" in v["ma"] for v in kq.viec) and hoi_truoc(kq.viec) == []


def test_viec_can_sua_dung_truoc_viec_can_hoi_dung_truoc_tin():
    kho = [*_kho(NX10=-7), InventoryLine(code="T0", name="Áo mưa tặng", unit="cái", opening_qty=9, opening_value=0, closing_qty=9, closing_value=0)]
    nhom = [v["nhom"] for v in _lap(kho).viec]
    assert nhom == sorted(nhom, key=[SO_CAN_SUA, CAN_HOI, TIN].index) and nhom[0] == SO_CAN_SUA


_BUOC_TOI = re.compile(r"(gian lận|làm sai|cố ý|che giấu|lỗi của kế toán|kế toán (?:ghi|làm) sai|nghiêm trọng|chắc chắn)", re.I)


@pytest.mark.parametrize("dem", [None, {"NX08": 38, "NX10": 62}, {"MB3": 4}, {"NX10": 62}, {"TL68P": 8, "TL68C": 41}])
@pytest.mark.parametrize("cuoi", [{}, {"NX10": -7}, {"TL68P": -1}])
def test_khong_cau_nao_buoc_toi_va_viec_nao_cung_co_du_phan(dem, cuoi):
    for v in _lap(_kho(**cuoi), dem).viec:
        chu = " ".join([v["tieu_de"], v["cau_hoi"], *v["so_lieu"], *v["nguyen_nhan"]])
        assert not _BUOC_TOI.search(chu), chu
        assert v["nhom"] == TIN or (v["hoi_ai"] and v["cau_hoi"] and v["nguyen_nhan"])
        assert "_" not in chu.replace("__", ""), chu         # không lộ tên khoá của máy


def test_moi_loai_phat_hien_cua_ton_kho_deu_co_cho_trong_bang_dich():
    """Thêm một phép soát mà quên dịch thì phát hiện đó biến mất khỏi báo cáo mà không ai biết."""
    from pathlib import Path

    from src.core import inventory
    ma = Path(inventory.__file__).read_text(encoding="utf-8")
    kinds = set(re.findall(r'_finding\(\s*"([a-z_]+)"', ma))
    assert kinds and kinds - set(_DICH) == {"negative_stock"}       # tồn âm có hàm dựng riêng


def _dong(ma: str, **o: float) -> InventoryLine:
    return InventoryLine(**{**dict(code=ma, name=f"Hàng {ma}", unit="chai", opening_qty=10, opening_value=1_000_000, in_qty=5, in_value=500_000,
                                   out_qty=5, out_value=500_000, closing_qty=10, closing_value=1_000_000), **o})


def test_dong_lech_do_lam_tron_khong_bao_tep_hong_va_khong_che_phat_hien_khac():
    """Lệch cỡ làm tròn mà đã xếp vào "bảng không tự cân" thì các dấu hiệu thật của mã đó bị coi là hệ quả và biến mất."""
    lon = dict(opening_qty=1000, opening_value=100_000_000, closing_value=100_000_000)
    dong = _dong("A", **{**lon, "closing_qty": 1000.4, "closing_value": 0})
    viec = {v["loai"]: v for v in lap_viec([dong], audit_inventory([dong])["findings"]).viec}
    assert "lech_can_doi" in viec                                   # tiền lệch 100 triệu thì vẫn là tệp hỏng
    dong = _dong("A", **{**lon, "closing_qty": 1000.4})
    viec = {v["loai"]: v for v in lap_viec([dong], audit_inventory([dong])["findings"]).viec}
    assert "lech_can_doi" not in viec and viec["lech_lam_tron"]["muc_do"] == "thấp"


def test_nhap_gia_0_thanh_mot_cau_hoi_ke_ro_so_luong():
    dong = _dong("A", in_value=0, out_value=333_333, closing_value=666_667)
    viec = {v["loai"]: v for v in lap_viec([dong], audit_inventory([dong])["findings"]).viec}
    v = viec["nhap_gia_0"]
    assert v["ma"] == ["A"] and "nhập 5" in v["so_lieu"][0] and "hàng tặng" in v["cau_hoi"]


def test_doi_ma_hang_la_cau_hoi_khong_phai_so_bi_sua():
    """Đổi tên mã mà báo "số liệu kỳ cũ đã thay đổi, 600 triệu" là sai: không đồng nào đổi."""
    f = {"kind": "line_disappeared", "severity": "trung bình", "title": "Có thể mã A đã đổi thành mã B", "code": "A", "product": "A Hàng mẫu", "money_impact": None,
         "evidence": {"có_thể_đổi_thành_mã": "B", "tồn_đầu_kỳ": 10}, "suggestion": ""}
    that = {**f, "code": "C", "product": "C Hàng khác", "severity": "cao", "title": "Mã hàng có ở lần xuất trước, không còn ở lần xuất sau", "money_impact": 5, "evidence": {}}
    v = {x["loai"]: x for x in lap_viec([], [f, that]).viec}
    assert v["doi_ma_hang"]["nhom"] == CAN_HOI and v["doi_ma_hang"]["tien"] is None and "mã B" in v["doi_ma_hang"]["tieu_de"]
    assert v["so_bi_sua_lui"]["nhom"] == SO_CAN_SUA and v["so_bi_sua_lui"]["ma"] == ["C"]


def test_ton_am_ma_kho_con_hang_thi_phai_tim_ca_khoang_cach():
    """Hồi quy: sổ âm 2, kho đếm còn 5 thì sổ thiếu 7. Bản đầu chỉ hỏi và quy tiền cho 2, kế toán tìm được 2 là dừng."""
    kq = _lap(_kho(TL68P=-2), {"TL68P": 5, "TL68C": 30, "NX08": 50, "NX10": 50, "MB3": 12})
    [v] = [v for v in kq.viec if "TL68P" in v["ma"]]
    assert v["tien"] == 7 * 9_000_000 and "Tổng cộng chênh 7 phuy" in v["cau_hoi"]
    assert v["hoi_ai"] == KHO_TRUOC and "khách đã mua mà chưa lấy" in v["hoi_kho"]          # hàng khách gửi lại thì chỉ người giữ kho biết
    assert any("khách chưa lấy hàng" in n for n in v["nguyen_nhan"])
    assert not any("chai" in n for n in v["nguyen_nhan"] if "đơn vị tính" in n)         # mã tính theo phuy thì không hỏi "thùng thành chai"


def test_tien_tinh_theo_gia_von_tren_so_khong_theo_gia_nhap():
    d = InventoryLine(code="P", name="Dầu Kappa phuy 200L", unit="phuy", opening_qty=10, opening_value=100_000_000, in_qty=10, in_value=120_000_000,
                      out_qty=5, out_value=55_000_000, closing_qty=15, closing_value=165_000_000)
    [v] = [v for v in _lap([d], {"P": 13}).viec if v["loai"] == "lech_kho"]
    assert v["tien"] == 2 * 11_000_000


def test_don_gia_nhap_la_noi_ro_gia_von_va_ton_cuoi_va_moi_dem():
    """Nhập 20 hộp giá gấp mười lần: giá vốn đã xuất và tồn cuối đều dính, và đếm lại là cách phân biệt sai giá với sai số lượng."""
    dau, nhap = 50 * 100_000, 20 * 1_000_000
    bq = (dau + nhap) / 70
    d = InventoryLine(code="H", name="Lọc gió Lamda", unit="hộp", opening_qty=50, opening_value=dau, in_qty=20, in_value=nhap, out_qty=40, out_value=40 * bq,
                      closing_qty=30, closing_value=30 * bq)
    kq = _lap([d, *_kho()])
    [v] = [v for v in kq.viec if v["loai"] == "don_gia_la"]
    ke = " ".join(v["so_lieu"])
    assert f"{round(40 * (bq - 100_000)):,}".replace(",", ".") in ke and f"{round(30 * (bq - 100_000)):,}".replace(",", ".") in ke
    assert "H" in [m["ma"] for m in kq.can_dem]


def test_ma_khach_chon_dem_truoc_kem_ma_de_nham_va_ma_la_duoc_noi_ra():
    kq = lap_viec(_kho(), [], None, CUOI, ma_chon=[" nx08 ", "KHONG-CO", ""])
    assert [m["ma"] for m in kq.can_dem][:2] == ["NX08", "NX10"] and kq.can_dem[0]["vi_sao"] == "anh/chị chọn"
    assert kq.ma_chon_la == ["KHONG-CO"]


def test_moi_dem_cap_cung_co_bao_bi_khong_moi_phuy_voi_can():
    kq = lap_viec(_kho(), [], None, CUOI)
    vi_sao = {m["ma"]: m["vi_sao"] for m in kq.can_dem}
    assert "dễ nhầm" in vi_sao["NX08"] and "dễ nhầm" in vi_sao["NX10"]
    assert vi_sao["TL68P"] == vi_sao["TL68C"] == "tồn nhiều tiền"          # can 18 lít với phuy 200 lít: không ai bốc nhầm, chỉ có chiết


def test_hai_kho_bu_nhau_cung_ma_la_chuyen_kho_khong_phai_lan_ma():
    dem = KiemKe(so_dem={"NX08": 38, "NX10": 62, "TL68C": 30, "TL68P": 9, "MB3": 12}, ngay=CUOI)
    kho = _kho()
    kq = lap_viec(kho, audit_inventory(kho, **KY)["findings"], dem, CUOI, kho_khac=KhoKhac("Kho hai", {"NX08": 12, "NX10": -12}))
    assert [v["loai"] for v in kq.viec if v["nhom"] == SO_CAN_SUA] == ["chuyen_kho"]
    kq = lap_viec(kho, audit_inventory(kho, **KY)["findings"], dem, CUOI, kho_khac=KhoKhac("Kho hai", {"NX08": 11, "NX10": 0}))
    assert [v["loai"] for v in kq.viec if v["nhom"] == SO_CAN_SUA] == ["nham_ma"]          # không bù đúng bằng thì không kết luận chuyển kho


def test_ghi_chu_cua_nguoi_dem_di_theo_viec():
    kho = _kho()
    kq = lap_viec(kho, [], KiemKe(so_dem={"MB3": 15}, ghi_chu={"mb3": "khách chưa lấy 3"}, ngay=CUOI), CUOI)
    [v] = [v for v in kq.viec if "MB3" in v["ma"]]
    assert "Người đếm ghi ở MB3: khách chưa lấy 3." in v["so_lieu"]


def test_tin_ke_toan_hoi_chung_tu_da_vao_het_chua_truoc():
    kq = _lap(_kho(NX10=-7))
    chua = tin_nhan_ke_toan(kq.viec, cuoi_ky=CUOI)
    assert chua.index("đã vào sổ hết chưa") < chua.index("1. ") and "chưa phải kết luận sổ sai" in chua
    assert "đã vào sổ hết chưa" not in tin_nhan_ke_toan(kq.viec, cuoi_ky=CUOI, chung_tu_den=CUOI)
    assert "đã vào sổ hết chưa" in tin_nhan_ke_toan(kq.viec, cuoi_ky=CUOI, chung_tu_den=CUOI.replace(day=1))


def test_hang_cat_le_theo_met_hoi_hao_hut_dau_thua():
    d = InventoryLine(code="CV", name="Cáp Kappa 2x4", unit="Mét", opening_qty=900, opening_value=9_000_000, closing_qty=900, closing_value=9_000_000)
    [v] = [v for v in _lap([d], {"CV": 870}).viec if v["loai"] == "lech_kho"]
    assert any("đầu thừa" in n for n in v["nguyen_nhan"])


def test_dem_lech_mot_hai_cai_thi_nho_dem_lai_chua_hoi_ke_toan():
    [v] = hoi_truoc(_lap(_kho(), {"NX08": 49, "NX10": 51, "TL68C": 30, "TL68P": 9, "MB3": 12}).viec)
    assert (v["loai"], v["muc_do"], v["chac_chan"], v["hoi_ai"]) == ("nham_ma", "trung bình", NGHI, "người giữ kho")
    assert v["cau_hoi"].startswith("Đếm lại giúp") and v["nguyen_nhan"][0].startswith("Đếm sót")
    kq = _lap(_kho(), {"NX08": 50, "NX10": 51, "TL68C": 30, "TL68P": 9, "MB3": 12})
    assert tin_nhan_ke_toan(kq.viec) == "" and "Đếm lại" in tin_nhan_kho(kq.viec)
    kq = _lap(_kho(), {"NX10": 52})                                     # mã anh em chưa đếm: đếm lại mã này trước, vẫn thừa mới đếm thêm
    assert "Nếu vẫn ra số cũ thì đếm thêm" in hoi_truoc(kq.viec)[0]["cau_hoi"]


def test_nam_phuy_dem_ra_bon_thi_khong_phai_dem_sot():
    kho = [_d("P68", "Dầu thuỷ lực Beta 68 phuy 200L", 5, "phuy", 9_000_000), _d("P46", "Dầu thuỷ lực Beta 46 phuy 200L", 5, "phuy", 9_000_000)]
    [v] = hoi_truoc(_lap(kho, {"P68": 4, "P46": 6}).viec)
    assert v["hoi_ai"] == KHO_TRUOC and v["chac_chan"] == NGHI          # một với một bằng nhau vẫn có thể tình cờ


def test_sai_don_vi_tinh_la_mot_viec_va_tien_tinh_lai_theo_so_dung():
    # Mua 12 cuộn × 50 mét = 600 mét, 6.000.000 đ; phiếu nhập ghi 12 mét. Đầu kỳ 100 mét giá 10.000 đ, xuất 90 mét.
    ong = InventoryLine(code="RG20", name="Ống ruột gà D20", unit="mét", opening_qty=100, opening_value=1_000_000, in_qty=12, in_value=6_000_000,
                        out_qty=90, out_value=5_625_000, closing_qty=22, closing_value=1_375_000)
    kho = [ong, _d("RG25", "Ống ruột gà D25", 700, "mét", 12_000), *_kho()]
    viec = [v for v in _lap(kho, {"RG20": 610}).viec if "RG20" in v["ma"]]
    [v] = viec                                                           # không thêm "đơn giá lạ" và "kho thừa, có thể lẫn mã với RG25"
    assert (v["loai"], v["chac_chan"], v["hoi_ai"]) == ("sai_don_vi", KHOP, "kế toán")
    assert "đúng 50 lần" in v["tieu_de"] and v["tien_la"].startswith("nếu đúng 12 là số cuộn") and "thừa 588 mét" in v["cau_hoi"]
    assert v["tien"] == 5_625_000 - 90 * 7_000_000 / 700
    assert "12 cuộn × 50 = 600 mét, sổ ghi 12" in " ".join(v["so_lieu"]) and "một mét" in v["cau_hoi"]


def test_don_gia_la_da_dem_thi_khong_bao_dem_lai():
    kho = [InventoryLine(code="XC", name="Xịt chống gỉ 300g", unit="lon", opening_qty=100, opening_value=5_000_000, in_qty=100, in_value=50_000_000,
                         out_qty=100, out_value=27_500_000, closing_qty=100, closing_value=27_500_000), *_kho()]

    def ke(dem):
        [v] = [v for v in _lap(kho, dem).viec if v["loai"] == "don_gia_la"]
        return " ".join(v["so_lieu"])

    assert "đếm lại mã này là biết" in ke(None)
    assert "nghiêng về sai đơn giá" in ke({"XC": 100})
    assert "là biết" not in ke({"XC": 90}) and "nghiêng về" not in ke({"XC": 90})


def test_ma_am_da_dem_ma_anh_em_giong_nhat_khop_so_thi_hoi_thieu_phieu_nhap():
    kho = [_d("M10", "Dây hàn MIG 1,0mm cuộn 15kg", -4, "cuộn", 600_000), _d("M12", "Dây hàn MIG 1,2mm cuộn 15kg", 40, "cuộn", 600_000), _d("T10", "Dây hàn TIG 1,0mm cuộn 15kg", 30, "cuộn", 900_000),
           _d("B10", "Béc hàn MIG 1,0mm", 200, "cái", 8_000)]
    [v] = [v for v in _lap(kho, {"M10": 8, "M12": 40}).viec if "M10" in v["ma"]]
    assert v["loai"] == "ton_am" and "phiếu nhập" in v["cau_hoi"] and "12 cuộn" in v["cau_hoi"]
    assert "Béc hàn" not in v["cau_hoi"] + " ".join(v["nguyen_nhan"])   # giá một béc hàn bằng một phần bảy mươi giá một cuộn dây


def test_gia_mot_kg_chi_so_trong_cung_loai_hang():
    que = [_d(f"Q{i}", f"Que hàn J42{i} 3,2mm hộp 5kg", 40, "hộp", 150_000) for i in range(6)]
    kho = [*que, _d("MUOI", "Muối hạt bao 50kg", 40, "bao", 100_000)]
    assert not [v for v in _lap(kho).viec if v["loai"] == "don_gia_la"]


def test_phieu_dem_dai_theo_yeu_cau():
    kho = [_d(f"N{i}", f"Nhớt {i} 20W40 chai {c}", 50) for i in range(20) for c in ("0,8L",)] + [_d(f"M{i}", f"Nhớt {i} 20W40 chai 1L", 50) for i in range(20)]
    f = audit_inventory(kho, **KY)["findings"]
    assert len(lap_viec(kho, f).can_dem) == 10 and len(lap_viec(kho, f, so_ma_dem=25).can_dem) == 25
    ca_kho = [x["ten"] for x in lap_viec(kho, f, so_ma_dem=500).can_dem]
    assert len(ca_kho) == 40 and ca_kho == sorted(ca_kho)


def test_bang_khong_co_cot_tien_van_ra_phieu_dem():
    kho = [InventoryLine(code=f"K{i}", name=ten, unit="cái", opening_qty=30, out_qty=10, closing_qty=20) for i, ten in enumerate(("Bút bi xanh", "Ghim bấm", "Kéo văn phòng"))]
    assert {x["ma"] for x in lap_viec(kho, audit_inventory(kho, **KY)["findings"]).can_dem} == {"K0", "K1", "K2"}


def test_ky_sau_phieu_nhuong_cho_ma_chua_dem_lan_nao():
    kho = [_d(f"{c}{i}", f"Nhớt {i} 20W40 chai {t}", 50) for i in range(20) for c, t in (("N", "0,8L"), ("M", "1L"))]
    f = audit_inventory(kho, **KY)["findings"]
    dau = {x["ma"] for x in lap_viec(kho, f).can_dem}
    sau = {x["ma"] for x in lap_viec(kho, f, dem_ky_truoc=[m.lower() for m in dau]).can_dem}
    assert len(sau) == 10 and len(dau & sau) <= 2


def test_ten_dai_thi_tu_lan_nhac_thu_hai_goi_bang_ma():
    """Hai mã dễ nhầm có tên gần như một: lặp nguyên tên hai lần trong một câu thì người đọc trên điện thoại trả lời ngược."""
    [v] = hoi_truoc(_lap(_kho(), {"NX08": 38, "NX10": 62, "TL68C": 30, "TL68P": 9, "MB3": 12}).viec)
    assert "đơn ghi NX10 mà giao NX08" in v["hoi_kho"] and v["hoi_kho"].count("chai 0,8L") == 1


def test_nho_dem_lai_thi_cho_so_lan_truoc_khong_cho_so_so_sach():
    """Bảo "nếu vẫn thiếu" mà không nói thiếu so với đâu thì người kho không làm được; đưa số trên sổ thì họ dễ chép lại."""
    tin = tin_nhan_kho(_lap(_kho(), {"NX08": 50, "NX10": 50, "TL68C": 27, "TL68P": 9, "MB3": 12}).viec)
    assert "(TL68C) lần trước đếm 27 can" in tin and "30" not in tin
    assert tin.splitlines()[-1].startswith("Mã nào đếm lại thì ghi ngày đếm, kèm số đã nhập và đã xuất")
    tin = tin_nhan_kho(_lap(_kho(), {"NX08": 38, "NX10": 62, "TL68C": 30, "TL68P": 9, "MB3": 12}).viec)
    assert "Đếm lại giúp cho chắc" in tin and "ghi ngày đếm" in tin      # hai mã lệch ngược nhau cũng đếm lại trước khi hỏi kế toán
    tin = tin_nhan_kho(_lap(_kho(TL68P=-2), {"NX08": 50, "NX10": 50, "TL68C": 30, "TL68P": 5, "MB3": 12}).viec)
    assert "TL68P" in tin and "ghi ngày đếm" not in tin                  # không nhờ đếm lại thì không dặn


def test_ghep_mot_phan_thi_van_noi_so_dem_that():
    """Hồi quy: sổ 50 đếm 10, mã kia thừa 38. Bản trước trừ phần đã ghép rồi nói "lần trước đếm 48", một số không ai đếm ra."""
    kq = _lap(_kho(), {"NX08": 10, "NX10": 88, "TL68C": 30, "TL68P": 9, "MB3": 12})
    [v] = [v for v in kq.viec if v["loai"] == "lech_kho"]
    assert "đếm được 10, thiếu 40 chai, trong đó 2 chai chưa ghép được" in v["so_lieu"][0]
    assert "lần trước đếm 10 chai" in v["hoi_kho"] and "48" not in tin_nhan_kho(kq.viec)


def test_thua_mot_hai_cai_khong_gui_ke_toan_thua_nhieu_thi_ghi_ro_ma_va_so():
    kho = [_d("PG", "Phụ gia Delta 250ml", 10), *_kho()]
    dem = {"NX08": 50, "NX10": 50, "TL68C": 30, "TL68P": 9, "MB3": 12}
    kq = _lap(kho, {**dem, "PG": 12})                                    # tồn 10 mà đếm 12: vẫn là chuyện đếm dư
    assert tin_nhan_ke_toan(kq.viec) == "" and "(PG) lần trước đếm 12 chai" in tin_nhan_kho(kq.viec)
    kq = _lap(kho, {**dem, "PG": 25, "LA1": 4})
    assert "(PG) thừa 15 chai, LA1 (sổ không có mã này) 4" in tin_nhan_ke_toan(kq.viec) and "Đếm lại giúp" in tin_nhan_kho(kq.viec)


def test_nhan_nguoi_kho_thi_ke_du_cac_ma_thieu():
    kho = [_d(f"M{i}", ten, 60) for i, ten in enumerate(("Bút bi", "Vở kẻ ngang", "Thước nhựa", "Kéo cắt giấy", "Hồ dán"))]
    tin = tin_nhan_kho(_lap(kho, {f"M{i}": 40 - i for i in range(5)}).viec)
    assert all(f"lần trước đếm {40 - i} chai" in tin for i in range(5)) and "mã khác" not in tin


def test_am_ma_ma_giong_no_chua_dem_thi_van_hoi_kho_truoc():
    kq = _lap(_kho(NX10=-3))
    [v] = [v for v in kq.viec if "NX10" in v["ma"]]
    assert v["hoi_ai"] == KHO_TRUOC and "đơn ghi mã này mà giao" in tin_nhan_kho(kq.viec)


def test_chon_mot_ma_thi_phieu_danh_cho_cac_ma_de_nham_voi_no():
    """Khách chỉ biết một mã lệch và chưa có bản đếm cả kho: đếm mã đó cùng các mã giống nó là đủ thử."""
    kho = [_d(f"VB{i}", f"Vòng bi 620{i} 2RS", 40) for i in range(9)] + [_d(f"DD{i}", f"Dây đai thang B{i}0 cao su", 500, gia=900_000) for i in range(9)]
    can = lap_viec(kho, audit_inventory(kho, **KY)["findings"], None, CUOI, ma_chon=["VB3"]).can_dem
    assert can[0]["ma"] == "VB3" and len(can) == 10 and sum(x["ma"].startswith("VB") for x in can) == 9


def _bi(**cuoi):
    return [_d(m, f"Vòng bi 6205-2RS {hang}", cuoi.get(m, 100), "vòng", 40_000) for m, hang in (("SK", "SKF"), ("NT", "NTN"), ("NS", "NSK"), ("KO", "KOYO"))] + _kho()


def test_ba_bon_hang_lan_nhau_la_mot_viec_khong_xe_ra_tung_doi():
    dem = {d.code: d.closing_qty for d in _bi()} | {"SK": 86, "NT": 96, "NS": 109, "KO": 107}
    kq = _lap(_bi(), dem)
    [v] = [v for v in kq.viec if v["loai"] in ("nham_ma", "lech_kho")]
    assert set(v["ma"]) == {"SK", "NT", "NS", "KO"} and v["chac_chan"] == NGHI
    assert "Cộng cả nhóm: thiếu 18, thừa 16, còn lệch 2." in v["so_lieu"]


def test_cap_khop_dung_bang_thi_khong_bi_gop_vao_ho():
    dem = {d.code: d.closing_qty for d in _bi()} | {"SK": 80, "NS": 120, "NT": 95, "KO": 107}
    viec = [v for v in _lap(_bi(), dem).viec if v["loai"] == "nham_ma"]
    assert viec[0]["chac_chan"] == KHOP and set(viec[0]["ma"]) == {"SK", "NS"}


def _nhap(ma, dau, nhap, tien, xuat, gia=10_000):
    gt = dau * gia + tien
    bq = gt / (dau + nhap)
    return InventoryLine(code=ma, name="Khẩu trang vải hộp 50 cái", unit="hộp", opening_qty=dau, opening_value=dau * gia, in_qty=nhap, in_value=tien, out_qty=xuat, out_value=xuat * bq,
                         closing_qty=dau + nhap - xuat, closing_value=gt - xuat * bq)


def test_mot_phieu_trong_bon_ghi_thung_thanh_hop():
    """Ba lần nhập 240 hộp ghi đúng, một lần ghi 10 thùng thành 10 hộp: giá bình quân chỉ tăng 31%, nhưng tiền nhập chia giá cũ ra đúng 960 hộp."""
    kho = [*_kho(), _nhap("HOP", 500, 730, 9_600_000, 800)]
    kq = _lap(kho, {d.code: d.closing_qty for d in kho} | {"HOP": 660})
    [v] = [v for v in kq.viec if "HOP" in v["ma"] and v["nhom"] == SO_CAN_SUA]
    assert v["loai"] == "sai_don_vi" and v["chac_chan"] == NGHI and "960" in v["cau_hoi"] and "730" in v["cau_hoi"]


def test_kho_thua_vi_quen_phieu_thi_khong_do_cho_don_vi():
    kho = [*_kho(), _nhap("HOP", 500, 730, 7_300_000, 800)]          # tiền nhập khớp số nhập: hàng thừa là hàng khác
    kq = _lap(kho, {d.code: d.closing_qty for d in kho} | {"HOP": 660})
    assert not [v for v in kq.viec if v["loai"] == "sai_don_vi"]


def test_thieu_nhieu_ma_ma_kia_thua_vai_cai_thi_khong_ghep():
    kq = _lap(_kho(NX08=200), {"NX08": 100, "NX10": 53, "TL68C": 30, "TL68P": 9, "MB3": 12})
    assert not [v for v in kq.viec if v["loai"] == "nham_ma"]


def test_co_so_chi_tiet_thi_nhan_ra_phieu_sai_don_vi_ke_ca_ma_moi():
    """Mã mới, đầu kỳ chưa có hàng: bảng tổng hợp không có giá cũ để so, nhưng sổ từng phiếu cho thấy một phiếu có giá gấp 24 lần các phiếu kia."""
    kho = [*_kho(), _nhap("MOI", 0, 490, 7_200_000, 300)]            # hai phiếu 240 hộp giá 10.000 đ, một phiếu 10 thùng ghi thành 10 hộp
    dem = KiemKe(so_dem={d.code: d.closing_qty for d in kho} | {"MOI": 420}, ngay=CUOI)
    phieu = {"MOI": [(240, 2_400_000), (10, 2_400_000), (240, 2_400_000)]}

    def viec(phieu_nhap):
        return [v for v in lap_viec(kho, audit_inventory(kho, **KY)["findings"], dem, CUOI, phieu_nhap=phieu_nhap).viec if v["loai"] == "sai_don_vi"]

    assert not viec(None)
    [v] = viec(phieu)
    assert v["chac_chan"] == KHOP and "240.000 đ" in v["cau_hoi"] and "10 hộp" in v["cau_hoi"] and "số thùng" in v["cau_hoi"]


def test_phieu_gia_la_ma_so_dem_khong_khop_thi_khong_doan():
    kho = [*_kho(), _nhap("MOI", 0, 490, 7_200_000, 300)]
    dem = KiemKe(so_dem={d.code: d.closing_qty for d in kho} | {"MOI": 150}, ngay=CUOI)
    phieu = {"MOI": [(240, 2_400_000), (10, 2_400_000), (240, 2_400_000)]}
    kq = lap_viec(kho, audit_inventory(kho, **KY)["findings"], dem, CUOI, phieu_nhap=phieu)
    assert not [v for v in kq.viec if v["loai"] == "sai_don_vi"]


def test_mot_phieu_nhap_gia_khac_han_cac_phieu_kia_thi_hoi_dung_phieu():
    """Màng PE lúc ghi cuộn lúc ghi ký: giá bình quân cả kỳ chỉ lệch nhẹ, nhưng một phiếu có giá mỗi cuộn bằng một phần tư các phiếu khác."""
    kho = [*_kho(), _nhap("PE", 100, 140, 1_100_000, 80)]
    phieu = {"PE": [(40, 400_000), (60, 150_000), (40, 400_000)], "A18": [(10, 900_000), (12, 1_100_000)]}
    viec = [v for v in lap_viec(kho, audit_inventory(kho, **KY)["findings"], None, CUOI, phieu_nhap=phieu).viec if v["loai"] == "gia_phieu_la"]
    [v] = viec
    assert v["ma"] == ["PE"] and v["nhom"] == CAN_HOI and "2.500 đ" in " ".join(v["so_lieu"]) and "10.000 đ" in " ".join(v["so_lieu"])


def test_gia_phieu_chi_co_mot_gia_khac_de_so_thi_khong_doan():
    from src.core.viec_can_hoi import gia_phieu_la
    assert gia_phieu_la([(10, 100_000), (10, 400_000)], None) == []
    assert [i for i, _ in gia_phieu_la([(10, 100_000), (10, 400_000)], 10_000)] == [1]
    assert gia_phieu_la([(10, 100_000), (10, 130_000), (10, 170_000)], 10_000) == []


def test_hai_phieu_cung_ghi_sai_don_vi_thi_cong_ca_hai():
    """Người quen ghi thùng thành hộp thường sai vài phiếu. Phải tính HẾT các phiếu lạ giá, khớp phần lệch thì mới nói."""
    kho = [*_kho(), _nhap("MOI", 100, 497, 9_080_000, 300)]            # hai phiếu 240 hộp, hai phiếu 10 và 7 thùng ghi thành hộp
    phieu = {"MOI": [(240, 2_400_000), (10, 2_400_000), (240, 2_400_000), (7, 1_680_000)]}

    def viec(dem_duoc):
        dem = KiemKe(so_dem={d.code: d.closing_qty for d in kho} | {"MOI": dem_duoc}, ngay=CUOI)
        return [v for v in lap_viec(kho, audit_inventory(kho, **KY)["findings"], dem, CUOI, phieu_nhap=phieu).viec if v["loai"] == "sai_don_vi" and v["chac_chan"] == KHOP]

    [v] = viec(297 + 17 * 23)
    assert "2 phiếu nhập, cộng lại 17 hộp" in v["cau_hoi"]
    assert not viec(297 + 60)


def test_kho_thua_ma_ma_giong_nhat_da_dem_khop_thi_khong_do_cho_ma_khac():
    kho = [_d("A42", "Dây đai thang bản A A42", dvt="sợi"), _d("A45", "Dây đai thang bản A A45", dvt="sợi"), _d("B55", "Dây đai thang bản B B55", dvt="sợi"), *_kho()]
    [v] = [v for v in _lap(kho, {"A42": 62, "A45": 50}).viec if "A42" in v["ma"]]
    assert "chưa rõ vì sao" in v["tieu_de"] and "đã đếm, khớp sổ" in v["so_lieu"][1]


def test_tin_ke_toan_noi_con_bao_nhieu_cho_chua_hoi():
    viec = [{"nhom": "so_can_sua", "loai": "x", "hoi_ai": "kế toán", "tieu_de": f"Chỗ {i}", "cau_hoi": f"Câu {i}?", "chac_chan": KHOP, "muc_do": "cao", "tien": 1.0, "ma": [str(i)]} for i in range(7)]
    tin = tin_nhan_ke_toan(viec)
    assert "Có 5 chỗ nhờ anh/chị xem giúp trước." in tin and "Còn 2 chỗ nữa để sau, chưa cần trả lời: Chỗ 5; Chỗ 6." in tin


def test_ghi_chu_cua_nguoi_dem_khong_dua_ten_khach_vao_tin_nhan():
    """Ghi chú có thể có tên khách: nguyên lời chỉ nằm trong báo cáo, hai tin nhắn chép sẵn chỉ nhắc là có ghi chú."""
    kho = _kho()
    for so in (32, 2):
        kq = lap_viec(kho, [], KiemKe(so_dem={"MB3": so}, ghi_chu={"MB3": "anh Tú chưa lấy 20"}, ngay=CUOI), CUOI)
        tin = tin_nhan_kho(kq.viec) + tin_nhan_ke_toan(kq.viec)
        assert "ghi chú ở MB3" in tin and "anh Tú" not in tin and any("anh Tú" in x for v in kq.viec for x in v["so_lieu"])


def test_ma_moi_phieu_sai_don_vi_dong_hon_phieu_dung():
    """Mã mới không có giá đầu kỳ, nhập ba lần, hai lần ghi thùng (24 hộp) thành hộp."""
    d = _d("KT", "Khẩu trang hộp", 120, dvt="hộp")
    d = type(d)(**{**d.__dict__, "opening_qty": 0, "opening_value": 0})
    phieu = [(5, 5 * 24 * 40_000.0), (240, 240 * 40_500.0), (10, 10 * 24 * 41_000.0)]
    assert _phieu_sai_don_vi(d, 15 * 23, phieu)[0] == [0, 2]
    assert _phieu_sai_don_vi(d, 200, phieu) is None


def test_hao_vat_rai_rac_khong_thanh_viec_nang():
    """Hai mươi mã, mỗi mã hụt hai, cộng lại hơn 2% giá trị tồn: vẫn kể ra, nhưng không phải việc phải dò gấp. Một mã hụt hai mươi thì có."""
    kho = [_d(f"M{i:02d}", f"Mặt hàng {chr(97 + i)}{chr(97 + i)}{chr(97 + i)}") for i in range(20)]
    rai = [v for v in _lap(kho, {d.code: d.closing_qty - 2 for d in kho}).viec if v["loai"] == "lech_kho"]
    assert [v["muc_do"] for v in rai] == ["trung bình"] and rai[0]["tien"] == 20 * 2 * 100_000
    [don] = [v for v in _lap(kho, {d.code: d.closing_qty - (20 if d.code == "M00" else 0) for d in kho}).viec if v["loai"] == "lech_kho"]
    assert don["muc_do"] == "cao"


def test_dem_lech_mot_hai_bao_o_nhieu_thu_hang_khong_thanh_nhieu_lan_chiet():
    """Một bao 50 kg hụt, hai bao 25 kg dư, ở ba thứ hàng khác nhau: hỏi nhiều nhất một đôi, phần kia nằm ở danh sách đếm lại."""
    ten = {"A": "Phân đạm Sông Cầu", "B": "Phân kali Hồng Hà", "C": "Phân lân Núi Voi"}
    kho = [_d(f"{k}{kg}", f"{t} bao {kg}kg", dvt="bao", gia=kg * 10_000) for k, t in ten.items() for kg in (50, 25)]
    lech = {f"{k}{kg}": (-1 if kg == 50 else 2) for k in ten for kg in (50, 25)}
    kq = _lap(kho, {d.code: d.closing_qty + lech[d.code] for d in kho})
    assert sum(1 for v in kq.viec if v["cap_ma"]) == 1
    assert {m for v in kq.viec for m in v["ma"]} >= set(lech)


def _dem_voi(lines: list[InventoryLine], **so: float):
    return lap_viec(lines, [], KiemKe(so_dem={d.code: d.closing_qty for d in lines} | so), CUOI)


@pytest.mark.parametrize("hai_ma", [("A1", "A2"), ("A2", "A1")])
def test_hai_ma_cung_thieu_dung_so_thua_thi_chi_nghi_va_neu_ca_ma_kia(hai_ma):
    lines = [_d(hai_ma[0], "Nhớt Alpha 10W40"), _d(hai_ma[1], "Nhớt Alpha 20W50"), _d("A3", "Nhớt Alpha 15W40"), *_kho()]
    v = next(v for v in _dem_voi(lines, A1=38, A2=38, A3=62).viec if v["loai"] == "nham_ma")
    assert v["chac_chan"] == NGHI
    assert any("cũng thiếu đúng 12 chai" in s for s in v["so_lieu"])


def test_chai_hang_nay_thieu_3_can_hang_khac_thua_3_thi_khong_noi_khop():
    lines = [_d("B1", "Nhớt Alpha 10W40 chai 1L"), _d("B2", "Dầu thuỷ lực Beta can 20L", gia=1_200_000), *_kho()]
    assert all(v["chac_chan"] != KHOP for v in _dem_voi(lines, B1=47, B2=53).viec)


def test_ma_o_hai_kho_ma_dem_lech_thi_khong_vang_va_khong_neu_so_sai():
    lines = [_d("NX08", "Nhớt Alpha", 30), _d("NX08", "Nhớt Alpha", 20), *_kho()[1:]]
    k = lap_viec(lines, [], KiemKe(so_dem={d.code: d.closing_qty for d in lines} | {"NX08": 45}), CUOI)
    assert not any("NX08" in v["ma"] for v in k.viec)
    assert k.lech is not None and k.lech.nhieu_dong == ["NX08"]


def test_ma_khach_hoi_lech_2_thi_duoc_ghep_truoc_doi_yeu_cua_ma_khac():
    """A thiếu 2, B thừa 2, C thiếu 2: khách hỏi về A thì nêu A với B, không để B bị ghép mất với C."""
    lines = [_d("A", "Sơn dầu Alpha xám đậm 0,45L"), _d("B", "Sơn dầu Alpha xám nhạt 0,45L"), _d("C", "Sơn dầu Alpha xám 0,45L"), *_kho()]
    dem = KiemKe(so_dem={d.code: d.closing_qty for d in lines} | {"A": 48, "B": 52, "C": 48})
    for hoi in ("A", "C"):
        cap = [v for v in lap_viec(lines, [], dem, CUOI, ma_chon=[hoi]).viec if v["cap_ma"]]
        assert (cap[0]["cap_ma"][0]["so_ghi_thua"], cap[0]["cap_ma"][0]["so_ghi_thieu"]) == (hoi, "B")
        assert cap[0]["chac_chan"] == NGHI


def test_ma_khach_hoi_ma_khong_ma_nao_hop_thi_khong_ghep_bua():
    lines = [_d("A", "Sơn dầu Alpha 0,45L xám"), _d("Z", "Bugi Epsilon 7"), *_kho()]
    dem = KiemKe(so_dem={d.code: d.closing_qty for d in lines} | {"A": 48, "Z": 52})
    assert not [v for v in lap_viec(lines, [], dem, CUOI, ma_chon=["A"]).viec if v["cap_ma"]]


def test_danh_muc_5000_ma_trung_ten_van_chay_nhanh():
    """Nhà phân phối có một thứ hàng nhiều cỡ, nhiều hãng nên tên trùng nhau hàng loạt. Bản cũ mất cả phút ở đây, quá giờ chờ của lời gọi."""
    kho = [_d(f"M{i:05d}", f"Nhớt loại {i % 37} can {i % 5}L", -3 - i % 7 if i % 100 == 0 else 20 + i % 50, "can") for i in range(5000)]
    phat_hien = audit_inventory(kho)["findings"]
    dau = time.process_time()          # giờ CPU, để máy CI đang bận không làm test đỏ oan
    assert lap_viec(kho, phat_hien).viec
    assert time.process_time() - dau < 30


def test_gia_mot_lit_chi_so_trong_cung_mot_thu_hang():
    """Gom theo tên trước khi so thì vẫn phải ra đủ mọi đôi chênh giá, theo thứ tự của bảng."""
    kho = [_d("A1", "Dầu Alpha can 18L", dvt="can", gia=1_800_000), _d("B1", "Dầu Beta can 18L", dvt="can", gia=1_800_000),
           _d("A2", "Dầu Alpha phuy 200L", dvt="phuy", gia=2_000_000), _d("B2", "Dầu Beta phuy 200L", dvt="phuy", gia=2_000_000), _d("A3", "Dầu Alpha chai 1L", gia=1_000_000)]
    ma = [v["ma"] for v in _viec_gia_lit(kho, DanhMuc.tu(kho), set()) if len(v["ma"]) == 2]
    assert ma == [["A1", "A2"], ["A1", "A3"], ["B1", "B2"], ["A2", "A3"]]


def test_kho_lon_dem_du_ma_lech_nhieu_van_chay_nhanh():
    """Một phần mười số mã lệch thì có hàng chục nghìn đôi phải xét; bản cũ đi hết danh mục ở từng đôi: 1.000 mã mất 14 giây, 5.000 mã quá mười phút."""
    kho = [_d(f"M{i:05d}", f"Nhớt loại {i % 37} can {i % 5}L", 20 + i % 50, "can") for i in range(1000)]
    dem = KiemKe(so_dem={d.code: d.closing_qty + ((-3, 2, -1, 5, -8, 1)[i // 10 % 6] if i % 10 == 0 else 0) for i, d in enumerate(kho)})
    phat_hien = audit_inventory(kho)["findings"]
    dau = time.process_time()          # giờ CPU, để máy CI đang bận không làm test đỏ oan
    assert lap_viec(kho, phat_hien, dem).viec
    assert time.process_time() - dau < 12


def _kho_lech_nhieu():
    """Mười hai mã nhiều tiền lệch từng đôi (25, 38, 51...), tám mã rẻ cũng lệch, còn lại đếm đúng."""
    mau = ["đỏ", "đen", "vàng", "nâu", "lam", "lục"]
    kho = [_d(f"S{i}{k}", f"Sơn dầu Alpha {m} {k} 5L", 100, "thùng", 1_000_000) for i, m in enumerate(mau) for k in ("bóng", "mờ")]
    kho += [_d(f"R{i}", f"Đinh vít số {i}", 100, "hộp", 1_000) for i in range(8)] + _kho()
    dem = {d.code: d.closing_qty for d in kho}
    for i in range(6):
        dem[f"S{i}bóng"] -= 25 + 13 * i
        dem[f"S{i}mờ"] += 25 + 13 * i
    return kho, dem | {f"R{i}": 100 + (20 + i if i % 2 else -20 - i) for i in range(8)}


def test_kho_lech_qua_tran_thi_chi_ghep_ma_nhieu_tien_nhat_va_noi_ra(monkeypatch):
    kho, dem = _kho_lech_nhieu()
    du = _lap(kho, dem)
    assert KHOP in {v["chac_chan"] for v in du.viec} and not any("quá nhiều để ghép hết" in g for g in du.lech.ghi_chu)
    monkeypatch.setattr("src.core.viec_can_hoi.TOI_DA_MA_GHEP", 12)
    kq = _lap(kho, dem)
    [cau] = [g for g in kq.lech.ghi_chu if "quá nhiều để ghép hết" in g]
    assert "Còn 20 mã lệch" in cau and "trong 12 mã lệch nhiều tiền nhất" in cau and "8 mã còn lại" in cau
    cap = [v for v in kq.viec if v["loai"] == "nham_ma"]
    assert cap and all(m.startswith("S") for v in cap for m in v["ma"])
    assert all(v["chac_chan"] == NGHI for v in cap)             # mã bị để ra ngoài cũng có thể lệch đúng số đó
    assert {f"R{i}" for i in range(8)} <= {m for v in kq.viec if v["loai"] == "lech_kho" for m in v["ma"]}     # không ghép nhưng vẫn kể trong phần lệch chung


def test_ma_khach_hoi_khong_bi_tran_bo_ra(monkeypatch):
    kho, dem = _kho_lech_nhieu()
    monkeypatch.setattr("src.core.viec_can_hoi.TOI_DA_MA_GHEP", 12)
    assert "R1" in _ngoai_tran({d.code: dem[d.code] - d.closing_qty for d in kho}, {d.code: d for d in kho}, [])
    assert "R1" not in _ngoai_tran({d.code: dem[d.code] - d.closing_qty for d in kho}, {d.code: d for d in kho}, ["R1"])


def test_dem_du_ca_kho_thi_khong_tim_them_ma_de_dem(monkeypatch):
    """Không còn mã nào chưa đếm mà vẫn đi so từng mã lệch với cả danh mục: kho 5.000 mã lệch nhiều mất vài phút cho một danh sách rỗng."""
    kho, dem = _kho_lech_nhieu()
    monkeypatch.setattr("src.core.viec_can_hoi.anh_em_theo_lech", lambda *a, **k: pytest.fail("không được tìm nữa"))
    assert _lap(kho, dem).can_dem == []
