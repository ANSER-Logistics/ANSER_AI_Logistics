"""Ghép cặp mã nghi ghi nhầm: đúng cặp, đúng chiều, và không đoán khi không đủ bằng chứng."""

import pytest

from src.core.cap_ma_hang import (
    DaDem,
    DanhMuc,
    anh_em,
    cap_mot_ben,
    cap_tu_so_dem,
    cap_tu_ton_am,
    cung_ho,
    quy_cach,
)
from src.core.inventory import InventoryLine


def _d(ma: str, ten: str, cuoi: float = 50, dvt: str = "chai", gia: float = 100_000, xuat: float = 20) -> InventoryLine:
    dau = cuoi + xuat
    return InventoryLine(code=ma, name=ten, unit=dvt, opening_qty=dau, opening_value=dau * gia, out_qty=xuat, out_value=xuat * gia, closing_qty=cuoi, closing_value=cuoi * gia)


def _kho(**cuoi: float) -> list[InventoryLine]:
    """Sáu mã hư cấu, trong đó hai cỡ chai của cùng một thứ nhớt."""
    return [
        _d("NX08", "Nhớt xe số Alpha 4T 20W40 chai 0,8L", cuoi.get("NX08", 50), gia=80_000),
        _d("NX10", "Nhớt xe số Alpha 4T 20W40 chai 1L", cuoi.get("NX10", 50), gia=95_000),
        _d("TL68C", "Dầu thuỷ lực Beta 68 can 18L", cuoi.get("TL68C", 30), "can", 900_000),
        _d("TL68P", "Dầu thuỷ lực Beta 68 phuy 200L", cuoi.get("TL68P", 9), "phuy", 9_000_000),
        _d("MB3", "Mỡ bò Gamma L3 xô 15kg", cuoi.get("MB3", 12), "xô", 1_100_000),
        _d("LG1", "Lọc gió xe tải Delta 5 tấn", cuoi.get("LG1", 40), "cái", 150_000),
    ]


@pytest.mark.parametrize("ten, ra", [
    ("Nhớt chai 0,8L", (0.8, "l")), ("Can 18 lít", (18, "l")), ("Phụ gia 180ml", (0.18, "l")), ("Mỡ phuy 180kg", (180, "kg")),
    ("Dầu 15W40", (None, "")), ("Thùng 18L tặng chai 1L", (None, "")), ("", (None, "")),
])
def test_quy_cach_doc_tu_ten_va_khong_doan_khi_co_hai_so(ten, ra):
    assert quy_cach(ten) == pytest.approx(ra)


@pytest.mark.parametrize("ten, dvt, ra", [
    ("Dầu 20W-50 (200L)", "Phuy", (200, "l")),
    ("Dầu 20W-50 (200L)", "Lít", (1, "l")),             # số lượng trên sổ ĐÃ là lít: chia tiếp cho 200 là ra giá sai 200 lần
    ("Mỡ L3 (180kg)", "kg", (1, "kg")),
    ("Nhớt 4T (1L/24)", "Thùng", (None, "")),           # một thùng 24 chai, không phải 1 lít
    ("Nhớt 4T (1L/24)", "Chai", (1, "l")),
    ("Vòi rót can 18L", "Cái", (None, "")),             # 18 lít là cỡ can nó lắp vào
])
def test_mot_don_vi_tinh_la_bao_nhieu_lit(ten, dvt, ra):
    assert DanhMuc.tu([_d("A", ten, dvt=dvt)]).mot_don_vi("A") == ra


def test_hai_ma_con_du_hang_ma_dem_lech_bu_nhau_thi_chi_dung_cap():
    """Câu đầu tiên người bán nhớt hỏi: giao chai 0,8 mà phiếu ghi chai 1 lít, cả hai mã đều còn hàng. Sổ không lộ gì, phải có số đếm."""
    kho = _kho()
    assert cap_tu_ton_am(kho) == {}
    [c] = cap_tu_so_dem(kho, {"NX08": -12, "NX10": 12, "MB3": 0, "LG1": 0})
    assert (c.so_ghi_thua, c.so_ghi_thieu, c.so_luong, c.khop) == ("NX08", "NX10", 12, True)


def test_lech_gan_bu_nhau_thi_ghep_ma_khong_noi_da_khop():
    [c] = cap_tu_so_dem(_kho(), {"NX08": -13, "NX10": 12})
    assert (c.so_ghi_thua, c.so_ghi_thieu, c.khop) == ("NX08", "NX10", False)


def test_mo_phuy_chiet_ra_can_la_doi_bao_bi_chu_khong_phai_nham_ma():
    [c] = cap_tu_so_dem(_kho(), {"TL68P": -1, "TL68C": 11})
    assert c.doi_bao_bi and c.so_ghi_thua == "TL68P" and "200 lít" in c.ly_do[0] and "198 lít" in c.ly_do[0]


def _dung_moi():
    return [_d("DMP", "Dung môi Beta phuy 200L", 7), _d("DM20", "Dung môi Beta can 20L", 40), _d("DM5", "Dung môi Beta can 5L", 60), _d("DM1", "Dung môi Beta chai 1L", 30),
            _d("AXP", "Axit Gama phuy 200L", 5), _d("AX20", "Axit Gama can 20L", 30)]


def test_mot_phuy_chiet_ra_nhieu_co_can():
    cap = cap_tu_so_dem(_dung_moi(), {"DMP": -3, "DM20": 22, "DM5": 31, "DM1": 0, "AXP": 0, "AX20": 0})
    assert {(c.so_ghi_thua, c.so_ghi_thieu) for c in cap} == {("DMP", "DM20"), ("DMP", "DM5")} and all(c.doi_bao_bi for c in cap)
    assert abs(sum(c.so_luong for c in cap) - 595 / 200) < 0.01 and "600 lít" in cap[0].ly_do[0] and "440, 155" in cap[0].ly_do[0]


def test_lit_khong_khop_thi_khong_noi_la_chiet():
    assert not any(c.doi_bao_bi for c in cap_tu_so_dem(_dung_moi(), {"DMP": -3, "DM20": 12, "DM5": 20}))


def test_mot_can_khop_san_thi_khong_keo_them_co_khac_vao():
    """Phuy đã khớp đúng với can 20 lít thì 2 can 5 lít thừa là chuyện khác, không được gộp cho đủ nhóm."""
    cap = cap_tu_so_dem(_dung_moi(), {"DMP": -2, "DM20": 20, "DM5": 2})
    assert [(c.so_ghi_thua, c.so_ghi_thieu) for c in cap if c.doi_bao_bi] == [("DMP", "DM20")]


def test_hai_ma_khac_han_nhau_lech_mot_don_vi_thi_khong_ghep():
    assert cap_tu_so_dem(_kho(), {"LG1": -1, "MB3": 1, "NX08": -1, "TL68P": 1}) == []


def test_mot_can_hut_khong_ghep_voi_hai_phuy_du():
    """Hồi quy: sổ mẫu ra "nghi ghi nhầm giữa can 18L và phuy 200L" chỉ vì một can hao hụt đứng cạnh hai phuy dư."""
    assert cap_tu_so_dem(_kho(), {"TL68C": -1, "TL68P": 2, "NX08": 0}) == []


def test_cung_lech_mot_chieu_thi_khong_co_cap_nao():
    assert cap_tu_so_dem(_kho(), {"NX08": -12, "NX10": -12}) == []


def test_ton_am_chi_toi_da_ba_ma_de_nham_va_chi_noi_it_nhat_bang_nay():
    kho = _kho(NX10=-7)
    [dau, *_] = cap_tu_ton_am(kho)["NX10"]
    assert dau.so_ghi_thua == "NX08" and dau.so_luong == pytest.approx(7) and dau.toi_thieu and not dau.khop
    assert len(cap_tu_ton_am(kho)["NX10"]) <= 3


def test_ton_am_khong_co_ma_nao_giong_thi_khong_bia_ra_cap():
    assert not cap_tu_ton_am(_kho(LG1=-4)).get("LG1")


def test_ma_giong_ma_khong_du_hang_thi_khong_the_la_ma_bi_nham():
    """Nhầm 7 chai thì mã kia phải còn thừa ít nhất 7 trên sổ."""
    assert "NX08" not in [c.so_ghi_thua for c in cap_tu_ton_am(_kho(NX10=-7, NX08=2)).get("NX10", [])]


def test_dem_thua_mot_ben_thi_neu_ma_anh_em_chua_dem():
    kho = _kho()
    ra = cap_mot_ben(DanhMuc.tu(kho), {"NX10": 12}, {"NX10": 12, "MB3": 0})
    assert [c.so_ghi_thua for c in ra["NX10"]][0] == "NX08"
    assert not cap_mot_ben(DanhMuc.tu(kho), {"NX10": 12}, {"NX10": 12, "NX08": 0}).get("NX10")     # mã anh em đã đếm và không lệch


def test_ma_am_da_dem_thi_khong_nghi_sang_bao_bi_khac_han():
    """Phuy âm, đã đếm; mọi mã cùng cỡ đã đếm và khớp sổ. Còn lại can 18 lít chưa đếm: dễ là thiếu phiếu nhập hơn là cầm nhầm can với phuy."""
    kho = _kho(TL68P=-2)
    assert [c.so_ghi_thua for c in cap_tu_ton_am(kho)["TL68P"]] == ["TL68C"]       # chưa đếm gì thì vẫn nêu
    assert not cap_tu_ton_am(kho, {"TL68P": 7}).get("TL68P")


def test_ma_nam_o_hai_kho_thi_khong_ghep():
    kho = [*_kho(), _d("NX08", "Nhớt xe số Alpha 4T 20W40 chai 0,8L", 5)]
    assert cap_tu_so_dem(kho, {"NX10": 12}) == [] and "NX08" not in DanhMuc.tu(kho).dong


def test_anh_em_la_ma_cung_thu_hang_khac_co():
    dm = DanhMuc.tu(_kho())
    assert anh_em(dm, "NX08", 1) == ["NX10"] and dm.cung_goc("TL68C", "TL68P") and not dm.cung_goc("NX08", "MB3")


def test_ket_qua_khong_phu_thuoc_thu_tu_dong():
    kho, lech = _kho(), {"NX08": -12, "NX10": 12, "TL68P": -1, "TL68C": 11}
    assert set(cap_tu_so_dem(kho, lech)) == set(cap_tu_so_dem(kho[::-1], dict(reversed(lech.items()))))


def test_danh_muc_rong():
    assert cap_tu_so_dem([], {}) == [] and cap_tu_ton_am([]) == {}


def test_ma_cung_so_hieu_dung_dau_phieu_dem_du_ten_giong_duoi_nguong():
    kho = [_d("A", "Vòng bi cầu 6205-2RS", dvt="vòng"), _d("B", "Vòng bi cầu 6205-ZZ", dvt="vòng"),
           *(_d(f"R{s}", f"Vòng bi cầu {s}-2RS", dvt="vòng") for s in ("6204", "6206", "6207", "6305"))]
    dm = DanhMuc.tu(kho)
    assert anh_em(dm, "A", 3)[0] == "B" and anh_em(dm, "B", 3)[0] == "A"


@pytest.mark.parametrize("a, b, dung", [
    ("Que hàn E6013 3,2mm Việt Đức", "Que hàn E6013 3,2mm Kim Tín", True),
    ("Ống nhựa D21 Bình Minh", "Ống nhựa D21 Hoa Sen", True),
    ("Dây điện 2x1,5 Cadivi", "Dây điện 2x1,5 Trần Phú", True),
    ("Vòng bi 6205-2RS SKF", "Vòng bi 6205-2RS NTN", True),
    ("Ống nhựa D21 Bình Minh", "Ống nhựa D27 Bình Minh", False),         # khác cỡ
    ("Dầu hộp số 90 Castrol", "Dầu thuỷ lực 90 Castrol", False),         # khác công dụng
    ("Giẻ lau trắng", "Giẻ lau màu", False),                             # không có số thì không đủ chắc là cùng một thứ
])
def test_cung_ho_la_cung_thu_hang_khac_hang(a, b, dung):
    assert cung_ho(DanhMuc.tu([_d("A", a), _d("B", b)]), "A", "B") is dung


def test_so_chung_cua_ca_kho_khong_chiem_het_phieu_dem():
    """Cả kho cùng mang "100 yard": mã giống tên nhất (cùng loại, cùng khổ, 80 yard) vẫn phải có trên phiếu."""
    loai, kho_rong, dai = ("trong", "đục", "vải", "in chữ"), (12, 24, 36, 48, 60, 72), (80, 100, 200)
    dm = DanhMuc.tu([_d(f"{lo}{w}x{y}", f"Băng dính {lo} {w}mm x {y} yard", dvt="cuộn") for lo in loai for w in kho_rong for y in dai])
    for y, kia in ((100, 80), (80, 100), (200, 100)):
        assert f"trong48x{kia}" in anh_em(dm, f"trong48x{y}", 19)[:6]


def test_so_chu_khop_ra_dung_nhu_difflib():
    import random
    from difflib import SequenceMatcher

    from src.core.cap_ma_hang import _so_chu_khop

    r = random.Random(3)
    for _ in range(5000):
        x, y = ("".join(r.choice("0123wxm") for _ in range(r.randrange(1, 10))) for _ in "xy")
        assert 2 * _so_chu_khop(x, y) / (len(x) + len(y)) == SequenceMatcher(None, x, y).ratio(), (x, y)


def test_bo_som_khong_lam_doi_diem_cua_doi_con_dang_xet():
    dm = DanhMuc.tu(_kho())
    for a in dm.dong:
        for b in dm.dong:
            if a != b:
                du = dm.giong(a, b)
                assert dm.giong(a, b, 0.3) == du if du >= 0.3 else dm.giong(a, b, 0.3) < 0.3


def test_dem_san_tren_bang_lech_ra_dung_nhu_dem_tung_lan():
    """`DaDem` xếp sẵn để tìm nhanh; phải bằng đúng cách đếm thẳng, kể cả ở các mức bằng nhau."""
    dong = [InventoryLine(code=f"A{i}", name=f"Dây điện loại {i % 4} cỡ {i % 3 + 1}.5", unit="m", closing_qty=float(i * 7 % 40)) for i in range(40)]
    dm = DanhMuc.tu(dong)
    lech = {f"A{i}": float((0, -3, 2, 5, -5, 12, -1)[i % 7]) for i in range(0, 40, 2)}
    dem = DaDem(dm, lech)
    co = {m: max(dm.dong[m].closing_qty, dm.dong[m].closing_qty + d, 1.0) for m, d in lech.items()}
    for m, d in lech.items():
        for k in dm.dong:
            muc = dm.giong(m, k) - 1e-9
            assert dem.so_ma_giong(m, muc, True) == sum(1 for x in dm.dong if x != m and dm.giong(m, x) >= muc)
            assert dem.so_ma_giong(m, muc, False) == sum(1 for x in lech if x != m and dm.giong(m, x) >= muc)
        if d:
            phan = 0.0 if abs(d) <= 3 else abs(d) / co[m]
            dung = [x for x, y in lech.items() if x != m and abs(y) >= abs(d) - 0.01 and abs(y) / co[x] >= phan - 1e-9]
            assert dem.so_ma_lech_co_do(m, abs(d)) == len(dung)
            assert dem.so_ma_lech_co_do(m, abs(d), "A2") == len([x for x in dung if x != "A2"])
