"""Dấu vết ghi nhầm mã trong sổ chi tiết. Mọi mã, tên khách, con số ở đây đều hư cấu."""

import datetime as dt

from src.core.bao_cao_kham_so import _chia_lech
from src.core.cap_ma_hang import (
    DanhMuc,
    anh_em_theo_lech,
    cap_mot_ben_thieu,
    cap_tu_so_dem,
    cap_tu_ton_am,
)
from src.core.inventory import InventoryLine
from src.core.kiem_ke import KiemKe
from src.core.so_chi_tiet import Phieu, SoChiTiet, dau_vet_phieu
from src.core.viec_can_hoi import KHOP, lap_viec


def _kho(phieu, ten, dau=100.0, gia=None):
    """Dựng bảng tổng hợp từ chính các phiếu, để hai bên luôn cộng khớp."""
    so = SoChiTiet(phieu=[Phieu(ma, f"P{i}", dt.date(2026, 1, 1) + dt.timedelta(days=i), nhap, xuat, khach, nhap * gia_nhap if nhap else None, i)
                          for i, (ma, nhap, xuat, khach, gia_nhap) in enumerate(phieu)])
    ra = []
    for ma, t in ten.items():
        g = (gia or {}).get(ma, 1000.0)
        nhap, tien = sum(p.nhap for p in so.phieu if p.ma == ma), sum(p.tien_nhap or 0 for p in so.phieu if p.ma == ma)
        xuat = sum(p.xuat for p in so.phieu if p.ma == ma)
        ra.append(InventoryLine(ma, t, "cái", dau, dau * g, nhap, tien, xuat, xuat * g, dau + nhap - xuat, dau * g + tien - xuat * g))
    return ra, so


TEN = {f"BL{i}": f"Bu lông M{m}x{d} cấp 8.8" for i, (m, d) in enumerate((m, d) for m in (8, 10, 12) for d in (20, 30, 40, 50))}


def _ban():
    """Khách An chỉ lấy BL3; một lần sổ ghi BL0 cho An. Khách Bình hay lấy BL0."""
    return [*[("BL3", 0, 12, "An", 0) for _ in range(6)], ("BL0", 0, 12, "An", 0), *[("BL0", 0, 5, "Bình", 0) for _ in range(6)], *[(m, 0, 7, "Chi", 0) for m in TEN if m not in ("BL0", "BL3")]]


def test_phieu_cua_khach_la_keo_ma_dung_len_dau():
    lines, so = _kho(_ban(), TEN)
    dm = DanhMuc.tu(lines, dau_vet_phieu(so, lines))
    assert anh_em_theo_lech(dm, "BL0", 12.0, 3)[0] == "BL3"            # sổ ghi BL0 thiếu 12, mã đã giao thật là BL3
    assert anh_em_theo_lech(dm, "BL3", -12.0, 3)[0] == "BL0"
    assert anh_em_theo_lech(DanhMuc.tu(lines), "BL0", 12.0, 3)[0] != "BL3"      # không có sổ chi tiết thì chỉ còn tên hàng


def test_ma_kia_khong_du_hang_de_thieu_thi_khong_bao_dem():
    lines, so = _kho(_ban(), TEN)
    dm = DanhMuc.tu(lines, dau_vet_phieu(so, lines))
    assert "BL3" not in anh_em_theo_lech(dm, "BL0", 60.0, 11)          # sổ BL3 chỉ còn 28


def test_phieu_nhap_dung_gia_ma_khac():
    gia = {m: 1000.0 + 700 * i for i, m in enumerate(TEN)}
    lines, so = _kho([("BL1", 40, 0, "NCC", gia["BL1"]), ("BL1", 24, 0, "NCC", gia["BL6"]), ("BL2", 24, 0, "NCC", gia["BL2"])], TEN, gia=gia)
    dv = dau_vet_phieu(so, lines)
    assert dv.ti_so("BL1", "BL6", 24) > 5 * dv.ti_so("BL1", "BL2", 24)
    assert dv.ti_so("BL2", "BL6", 24) < 0.5                             # phiếu nhập BL2 đúng giá BL2: không giống ghi nhầm


def test_ngay_ghi_nham_phai_truoc_ngay_so_am():
    phieu = [("BL3", 0, 30, "An", 0), ("BL0", 0, 95, "Bình", 0), ("BL0", 0, 30, "An", 0), ("BL0", 0, 30, "Dũng", 0), ("BL3", 0, 30, "Dũng", 0)]
    lines, so = _kho(phieu, TEN)
    dv = dau_vet_phieu(so, lines)
    p_an, p_dung = (p for p in so.phieu if p.ma == "BL0" and p.xuat == 30)
    assert dv._hop_ngay(p_an, "BL3", "BL0") == dv._trai_ngay < 0.15                     # trừ lại 30 thì BL0 vẫn còn âm về sau
    assert dv._hop_ngay(p_dung, "BL4", "BL0") == dv._trai_ngay                   # sổ đã âm từ trước phiếu này


def test_so_chi_tiet_thieu_phieu_thi_khong_noi_gi():
    lines, so = _kho(_ban(), TEN)
    so.phieu = [p for p in so.phieu if p.ma != "BL3"]
    dv = dau_vet_phieu(so, lines)
    assert dv.ti_so("BL3", "BL0", 12) is None
    assert DanhMuc.tu(lines, dv).cong_phieu("BL3", "BL0", 12) == 0.0


def test_dem_mot_ma_lech_thi_phieu_dem_sau_uu_tien_ma_ben_kia():
    lines, so = _kho(_ban(), TEN)
    ton = {d.code: d.closing_qty for d in lines}
    kv = lap_viec(lines, [], KiemKe(so_dem={"BL0": ton["BL0"] + 12}), ma_chon=["BL0"], so_ma_dem=4, dau_vet=dau_vet_phieu(so, lines))
    assert [x["ma"] for x in kv.can_dem][0] == "BL3" and "BL0" not in [x["ma"] for x in kv.can_dem]
    kv = lap_viec(lines, [], KiemKe(so_dem={"BL0": ton["BL0"] + 12, **{x["ma"]: ton[x["ma"]] - (12 if x["ma"] == "BL3" else 0) for x in kv.can_dem}}), dau_vet=dau_vet_phieu(so, lines))
    assert kv.viec[0]["cap_ma"][0] == {"so_ghi_thua": "BL3", "so_ghi_thieu": "BL0", "so_luong": 12} and kv.viec[0]["chac_chan"] == KHOP


def test_hai_ma_cung_thieu_mot_so_thi_khong_noi_chac():
    lines, _ = _kho([], TEN)
    het = dict.fromkeys(TEN, 0.0)
    mot = cap_tu_so_dem(lines, {**het, "BL0": 15.0, "BL1": -15.0})
    hai = cap_tu_so_dem(lines, {**het, "BL0": 15.0, "BL1": -15.0, "BL2": -15.0})
    assert [c.khop for c in mot] == [True] and [c.khop for c in hai] == [False]


def test_so_nho_trung_nhau_giua_kho_hay_lech_thi_khong_noi_chac():
    lines, _ = _kho([], TEN)
    assert not cap_tu_so_dem(lines, {"BL0": 4.0, "BL1": -4.0, "BL7": -5.0})[0].khop
    assert not any(c.khop for c in cap_tu_so_dem(lines, {"BL0": 2.0, "BL1": 2.0, "BL2": -4.0}))      # 2 + 2 = 4 là chuyện tình cờ


def test_thieu_nhieu_ma_ma_anh_em_chua_dem_thi_hoi_dem_not():
    lines, _ = _kho([], TEN)
    dm = DanhMuc.tu(lines)
    assert cap_mot_ben_thieu(dm, {"BL0": 20.0}, {"BL0": -20.0})["BL0"][0].so_ghi_thua == "BL0"
    assert cap_mot_ben_thieu(dm, {"BL0": 3.0}, {"BL0": -3.0}) == {}                                   # hao hụt thường ngày
    v = next(v for v in lap_viec(lines, [], KiemKe(so_dem={"BL0": 80.0})).viec if v["cap_ma"])
    assert v["chac_chan"] != KHOP and "Đếm thêm giúp" in v["cau_hoi"] and any("Mất" in n for n in v["nguyen_nhan"])
    assert v["chua_ro"] and "mới biết lẫn mã hay thiếu thật" in v["tieu_de"]                        # chưa thấy mã nào thừa thì chưa được gọi là lẫn mã
    assert "Nghi lẫn mã với nhau" not in str(_chia_lech([(d, -20.0) for d in lines if d.code == "BL0"], [v]))


def test_moi_dem_hai_ma_khong_co_phieu_thi_khong_noi_chac():
    lines, _ = _kho([], TEN)
    assert [c.khop for c in cap_tu_so_dem(lines, {"BL0": 15.0, "BL1": -15.0})] == [False]              # mười mã giống vậy còn chưa đếm


def test_kho_nhieu_ma_lech_vat_thi_khong_ghep_cap_lung_tung():
    lines, _ = _kho([], TEN)
    vat = {m: (1.0 if i % 2 else -1.0) * (1 + i % 3) for i, m in enumerate(TEN)}
    cap = cap_tu_so_dem(lines, vat)
    assert len(cap) <= 1 and not any(c.khop for c in cap)
    ro = cap_tu_so_dem(lines, {**vat, "BL0": 40.0, "BL1": -40.0})
    assert ro[0].so_luong == 40 and {ro[0].so_ghi_thua, ro[0].so_ghi_thieu} == {"BL0", "BL1"}


def test_go_nham_ma_ten_khac_han_van_neu_nhung_khong_noi_chac():
    ten = {**TEN, "SN1": "Sơn dầu trắng bóng lon 800ml"}
    lines, _ = _kho([], ten)
    c = cap_tu_so_dem(lines, {**dict.fromkeys(ten, 0.0), "BL4": 25.0, "SN1": -25.0})[0]
    assert {c.so_ghi_thua, c.so_ghi_thieu} == {"BL4", "SN1"} and c.so_luong == 25 and not c.khop


def test_chi_biet_it_nhat_thi_bo_thoi_quen_cua_khach():
    lines, so = _kho(_ban(), TEN)
    dv = dau_vet_phieu(so, lines)
    p = next(p for p in so.phieu if p.ma == "BL0" and p.doi_tuong == "An")
    assert dv._xuat_nham(p, "BL3", "BL0", biet_so=True) != dv._xuat_nham(p, "BL3", "BL0", biet_so=False)


def test_lech_nho_ma_so_chi_tiet_khong_co_phieu_co_do_thi_khong_ghep_them_cap():
    """Đã có một cặp rõ; đôi lệch 7 kia không phiếu nào ghi cỡ đó thì để ở danh sách đếm lại, đừng hỏi thêm."""
    lines, so = _kho([*_ban(), ("BL8", 0, 25, "Dũng", 0), *[("BL11", 0, 25, "Dũng", 0) for _ in range(3)]], TEN)
    lech = {**dict.fromkeys(TEN, 0.0), "BL3": -12.0, "BL0": 12.0, "BL8": -9.0, "BL9": 8.0}
    co, khong = cap_tu_so_dem(lines, lech, DanhMuc.tu(lines, dau_vet_phieu(so, lines))), cap_tu_so_dem(lines, lech)
    assert [{c.so_ghi_thua, c.so_ghi_thieu} for c in co] == [{"BL0", "BL3"}]
    assert {"BL8", "BL9"} in [{c.so_ghi_thua, c.so_ghi_thieu} for c in khong]


def test_dem_het_tru_mot_ma_thi_hoi_dung_ma_do_du_khac_gia():
    ten = {**TEN, "MO1": "Mỡ bò L3 phuy 180kg", "MO2": "Mỡ bò L3 hộp 500g"}
    lines, _ = _kho([], ten, gia={"MO1": 9_000_000.0, "MO2": 40_000.0})
    viec = lap_viec(lines, [], KiemKe(so_dem={m: 100.0 + (60 if m == "MO2" else 0) for m in ten if m != "MO1"})).viec
    v = next(v for v in viec if v["cap_ma"])
    assert (v["cap_ma"][0]["so_ghi_thua"], v["cap_ma"][0]["so_ghi_thieu"]) == ("MO1", "MO2") and v["chac_chan"] != KHOP


def _dong(ma, ten, dvt, dau, nhap, xuat, gia):
    cuoi = dau + nhap - xuat
    return InventoryLine(ma, ten, dvt, dau, dau * gia, nhap, nhap * gia, xuat, xuat * gia, cuoi, cuoi * gia)


def _kho_day():
    return [_dong("CV4C", "Dây điện đơn CV 4mm2 cuộn 100m", "Cuộn", 4, 0, 1, 900_000), _dong("CV4M", "Dây điện đơn CV 4mm2 cắt lẻ", "Mét", 0, 0, 180, 9_500),
            _dong("CV6M", "Dây điện đơn CV 6mm2 cắt lẻ", "Mét", 500, 0, 40, 14_000), _dong("DK18", "Dầu bánh răng EP150 can 18L", "Can", 2, 0, 13, 1_100_000),
            _dong("DKP", "Dầu bánh răng EP150 phuy 200L", "Phuy", 3, 0, 1, 11_000_000), _dong("DT18", "Dầu thuỷ lực 46 can 18L", "Can", 40, 0, 10, 1_000_000)]


def test_so_am_vi_cat_le_hay_chiet_ma_quen_phieu():
    lines = _kho_day()
    dm = DanhMuc.tu(lines)
    assert (dm.chiet_duoc("CV4C", "CV4M"), dm.chiet_duoc("CV4M", "CV4C"), dm.chiet_duoc("CV4C", "CV6M")) == (100, 0, 0)
    viec = {v["ma"][0]: v for v in lap_viec(lines, []).viec if v["cap_ma"]}
    for nho, lon in (("CV4M", "CV4C"), ("DK18", "DKP")):
        v = viec[nho]
        assert v["loai"] == "doi_bao_bi" and v["chac_chan"] != KHOP
        assert (v["cap_ma"][0]["so_ghi_thua"], v["cap_ma"][0]["so_ghi_thieu"]) == (lon, nho)
        assert "chưa lập phiếu" in v["tieu_de"] and "nhập" in v["cau_hoi"]


def test_bao_bi_lon_khong_du_hang_thi_khong_bao_la_chiet():
    lines = _kho_day()
    lines[0] = _dong("CV4C", "Dây điện đơn CV 4mm2 cuộn 100m", "Cuộn", 2, 0, 1, 900_000)           # còn 1 cuộn = 100 m, sổ âm 180 m
    v = next(v for v in lap_viec(lines, []).viec if v["ma"][0] == "CV4M")
    assert "CV4C" not in [c["so_ghi_thua"] for c in v["cap_ma"] or []]


def test_mot_khach_bi_ghi_nham_hai_phieu_thi_hai_phieu_do_khong_tu_lam_chung():
    """An lúc nào cũng lấy BL3; sổ ghi BL0 cho An hai lần, 12 và 8. Hai phiếu sai không được làm An thành khách quen của BL0."""
    phieu = [*[("BL3", 0, q, "An", 0) for q in (12, 8, 12, 8, 12)], ("BL0", 0, 12, "An", 0), ("BL0", 0, 8, "An", 0),
             *[("BL0", 0, 5, "Bình", 0) for _ in range(5)], *[(m, 0, 7, "Chi", 0) for m in TEN if m not in ("BL0", "BL3")]]
    lines, so = _kho(phieu, TEN)
    dv = dau_vet_phieu(so, lines)
    assert dv.ti_so("BL3", "BL0", 20) > 5 * dv.ti_so("BL5", "BL0", 20)
    assert anh_em_theo_lech(DanhMuc.tu(lines, dv), "BL0", 20.0, 3)[0] == "BL3"


def _kho_lay_nham():
    """Phiếu ghi đúng BL0 cho Bình (Bình vẫn hay lấy BL0) mà kho đưa BL1."""
    return _kho([*[("BL0", 0, 17 if i == 3 else 3, "Bình", 0) for i in range(14)], *[("BL1", 0, 3, "Chi", 0) for _ in range(14)],
                 *[(m, 0, 7, "Chi", 0) for m in TEN if m not in ("BL0", "BL1")]], TEN)


def test_kho_lay_nham_hang_thi_thoi_quen_khach_khong_duoc_xoa_dau_vet():
    """Phiếu trông hoàn toàn bình thường, nhưng vẫn là phiếu duy nhất đúng số lệch."""
    lines, so = _kho_lay_nham()
    assert dau_vet_phieu(so, lines).ti_so("BL1", "BL0", 17) >= 0.5


def test_nha_cung_cap_giao_lon_thi_gia_dung_van_con_nghi():
    """Phiếu nhập BL1 đúng giá BL1, nhưng hàng về là BL6: giá không tố cáo được, số lượng thì có."""
    gia = {m: 1000.0 + 700 * i for i, m in enumerate(TEN)}
    lines, so = _kho([("BL1", 24, 0, "NCC", gia["BL1"]), ("BL2", 40, 0, "NCC", gia["BL2"])], TEN, gia=gia)
    dv = dau_vet_phieu(so, lines)
    assert dv.ti_so("BL1", "BL6", 24) > 3 * dv.ti_so("BL2", "BL6", 24)


def test_ma_tung_am_so_dang_nghi_hon_nhung_so_nhap_muon_thi_khong():
    phieu = [("BL0", 0, 95, "Bình", 0), ("BL0", 0, 9, "Dũng", 0), ("BL0", 50, 0, "NCC", 1000.0)]        # BL0 có lúc âm 4, cuối kỳ dương 46
    dv = dau_vet_phieu(*reversed(_kho(phieu, TEN)))
    assert dv.so_tung_am("BL0", 9) > 2 and dv.so_tung_am("BL1", 9) < 1
    assert dv.so_tung_am("BL0", 3) < 1                                      # âm 4 thì ghi nhầm 3 chưa giải thích hết
    muon = [(m, n, x, k, g) for m in TEN for n, x, k, g in ((0, 104, "Chi", 0), (50, 0, "NCC", 1000.0))]
    assert dau_vet_phieu(*reversed(_kho(muon, TEN))).so_tung_am("BL0", 9) < 1      # cả sổ nhập muộn thì từng âm không nói lên gì


def test_ma_kia_hut_them_thi_lay_so_tren_phieu():
    """Giao nhầm 17, BL0 lại hụt thêm 3 nên chỉ còn thừa 14: số nhầm phải là 17 trên phiếu, không phải 14."""
    lines, so = _kho_lay_nham()
    c = cap_tu_so_dem(lines, {**dict.fromkeys(TEN, 0.0), "BL1": -17.0, "BL0": 14.0}, DanhMuc.tu(lines, dau_vet_phieu(so, lines)))[0]
    assert (c.so_ghi_thua, c.so_ghi_thieu, c.so_luong) == ("BL1", "BL0", 17)


def test_mat_mot_bao_du_hai_bao_nho_o_kho_hay_hao_thi_khong_noi_chac():
    lines = [*_kho([], TEN)[0], _dong("XM50", "Keo dán gạch xám bao 50kg", "Bao", 100, 0, 0, 400_000), _dong("XM25", "Keo dán gạch xám bao 25kg", "Bao", 100, 0, 0, 210_000)]
    hao = {m: -2.0 for m in list(TEN)[:6]}
    # Một bao thiếu có thể chỉ là đếm sót; ba bao thiếu cạnh sáu bao dư thì không, trừ khi cả kho cũng lệch cỡ đó.
    for them, bao, chac in (({}, 1.0, False), ({}, 3.0, True), ({m: 4 * x for m, x in hao.items()}, 3.0, False)):
        viec = lap_viec(lines, [], KiemKe(so_dem={m: 100.0 + {"XM50": -bao, "XM25": 2 * bao, **them}.get(m, 0.0) for m in (*TEN, "XM50", "XM25")})).viec
        v = [v for v in viec if v["loai"] == "doi_bao_bi"]
        assert [x["chac_chan"] == KHOP for x in v] == [chac]


KHAC_TEN = {**TEN, "KE05": "Giấy nhám P320 Nikko", "KE06": "Keo dán gỗ 200g"}


def test_canh_nhau_tinh_theo_ma_hoac_theo_ten():
    dm = DanhMuc.tu(_kho([], {"A1": "Vít đen 3cm", "A2": "Ấm nhôm", "A3": "Bàn chải", "A8": "Bút bi", "A9": "Vít bắn tôn", "Z1": "Vòi nước"})[0])
    assert dm.canh_nhau("A1", "A2") == 1 and dm.canh_nhau("A2", "A3") == 1       # theo mã
    assert dm.canh_nhau("A1", "Z1") == 1                                           # theo tên, có dấu hay không cũng xếp như nhau
    assert dm.canh_nhau("A2", "Z1") == 0


def test_so_am_vi_bam_lech_dong_sang_mot_ma_khac_han_ten():
    """Nhập 60 KE06 mà gõ vào KE05 theo đúng giá KE06, rồi bán KE06 tới âm."""
    gia = {**dict.fromkeys(KHAC_TEN, 1000.0), "KE05": 3_000.0, "KE06": 21_000.0}
    phieu = [("KE05", 60, 0, "NCC", 3_000.0), ("KE05", 60, 0, "NCC", 21_000.0), *[("KE06", 0, 40, k, 0) for k in ("An", "Bình", "Chi")]]
    lines, so = _kho(phieu, KHAC_TEN, gia=gia)
    c = cap_tu_ton_am(lines, None, DanhMuc.tu(lines, dau_vet_phieu(so, lines)))["KE06"][0]
    assert c.so_ghi_thua == "KE05" and "cạnh nhau trong danh sách" in c.ly_do[0]
    assert "KE05" not in [x.so_ghi_thua for x in cap_tu_ton_am(lines)["KE06"]]           # chỉ có bảng tổng hợp thì không đủ để nêu tên khác hẳn


def test_dem_ca_kho_hai_ma_ke_nhau_lech_nguoc_dung_bang_thi_neu_cap():
    lines, so = _kho([("KE06", 0, 9, "An", 0), ("KE05", 0, 5, "An", 0)], KHAC_TEN)
    hao = {"BL1": -1.0, "BL5": -2.0, "BL9": 1.0}
    c = cap_tu_so_dem(lines, {**dict.fromkeys(KHAC_TEN, 0.0), **hao, "KE05": -10.0, "KE06": 9.0}, DanhMuc.tu(lines, dau_vet_phieu(so, lines)))
    assert ("KE05", "KE06", 9.0) in [(x.so_ghi_thua, x.so_ghi_thieu, x.so_luong) for x in c]


# Hai mã khác ngành đứng ở hai đầu danh mục, xếp theo mã hay theo tên đều vậy: đứng kề nhau thì có thể là bấm lệch dòng, và máy được phép hỏi.
KHAC_NGANH = {"AO": "Bạt che mưa 3x4m", **TEN, "ZD": "Đá cắt sắt 355x3,0x25mm"}


def _nhieu_chuyen(lech, am=None, ten=KHAC_NGANH):
    """Đếm cả kho, mỗi mã tồn sổ 100 trừ mã `am`; `lech` là số đếm trừ sổ. Trả việc có cặp mã và mọi việc."""
    lines = [_dong(m, t, "Cái", 100, 0, 107 if m == am else 0, 50_000) for m, t in ten.items()]
    return lap_viec(lines, [], KiemKe(so_dem={d.code: d.closing_qty + lech.get(d.code, 0.0) for d in lines})).viec


def test_mot_ma_am_lech_lon_khong_lam_cap_khop_dung_bang_thanh_chua_chac():
    v = _nhieu_chuyen({"BL3": -24.0, "BL0": 24.0, "AO": 60.0}, am="AO")
    cap = [x for x in v if x["cap_ma"] and x["cap_ma"][0]["so_ghi_thua"] == "BL3"]
    assert [x["chac_chan"] for x in cap] == [KHOP]


def test_ma_da_co_loi_giai_thi_khong_ghep_them_voi_ma_am():
    """BL3 thiếu 45 đã bù đúng BL0. Mã âm đếm thừa 40, tên gần giống BL3: đó là chuyện thiếu hoá đơn mua, không phải lẫn với BL3 lần nữa."""
    v = _nhieu_chuyen({"BL3": -45.0, "BL0": 45.0, "ZD": 40.0}, am="ZD", ten={**TEN, "ZD": "Bu lông M8x55 cấp 8.8"})
    assert [[c["so_ghi_thua"] for c in x["cap_ma"] or []] for x in v if "ZD" in x["ma"]] == [[]]


def test_hai_ten_khac_han_so_gan_bang_nhau_ma_khong_co_phieu_thi_khong_ghep():
    v = _nhieu_chuyen({"ZD": -13.0, "AO": 12.0})
    assert not [x for x in v if x["cap_ma"] and {"ZD", "AO"} <= set(x["ma"])]


def test_so_nhieu_chuyen_van_neu_cap_lech_nho_bu_dung_bang():
    """Kho đang có hai mã lệch lớn vì chuyện khác: hai mã giống nhau lệch 4 và bù đúng 4 vẫn phải được nêu, cạnh cặp lệch 24."""
    v = _nhieu_chuyen({"BL3": -24.0, "BL0": 24.0, "BL7": -4.0, "BL11": 4.0, "AO": -60.0, "ZD": 37.0})
    cap = {(c["so_ghi_thua"], c["so_ghi_thieu"]) for x in v for c in x["cap_ma"] or []}
    assert {("BL3", "BL0"), ("BL7", "BL11")} <= cap


def test_hai_ma_deu_hay_ban_chan_muoi_thi_khong_noi_chac():
    """Quên một phiếu 10 của mã này, ghi trùng một phiếu 10 của mã kia: số đếm bù nhau y như ghi nhầm."""
    phieu = [(m, 0, 10, k, 0) for m in ("BL0", "BL3") for k in ("An", "Bình", "Chi", "An", "Bình")]
    lines, so = _kho(phieu, TEN)
    dv = dau_vet_phieu(so, lines)
    assert dv.so_quen("BL0", "BL3", 10.0) == 1.0 and dv.so_quen("BL0", "BL3", 12.0) == 0.0
    dem = KiemKe(so_dem={d.code: d.closing_qty + {"BL3": -10.0, "BL0": 10.0}.get(d.code, 0.0) for d in lines})
    cap = [x for x in lap_viec(lines, [], dem, dau_vet=dv).viec if x["cap_ma"]]
    assert cap and all(x["chac_chan"] != KHOP for x in cap)
