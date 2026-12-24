"""Sổ chi tiết: chỉ ra phiếu nên mở trước, và im lặng khi sổ chi tiết không khớp bảng tổng hợp."""

import datetime as dt
from io import BytesIO

import pytest

from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.inventory import InventoryLine
from src.core.inventory_import import ParseResult
from src.core.kiem_ke import KiemKe
from src.core.so_chi_tiet import (
    am_giua_ky,
    gan_phieu,
    khop_bang_tong,
    load_so_chi_tiet_xlsx_bytes,
    parse_so_chi_tiet,
)

CUOI = dt.date(2026, 6, 30)
MOT_TANG = ["Mã hàng", "Tên hàng", "Ngày hạch toán", "Số chứng từ", "Diễn giải", "ĐVT", "Đơn giá", "Số lượng nhập", "Giá trị nhập", "Số lượng xuất", "Giá trị xuất", "Số lượng tồn", "Tên đối tượng"]


def _p(ma, ngay, so, nhap=0, xuat=0, khach="", gia=80_000):
    return [ma, "", ngay, so, "", "chai", gia, nhap or None, nhap * gia or None, xuat or None, xuat * gia or None, None, khach]


# Khách A trước giờ chỉ lấy NX08, một lần phiếu ghi NX10 đúng 12 chai; khách B vẫn hay lấy NX10.
PHIEU = [
    _p("NX08", "05/01/2026", "XK001", xuat=20, khach="Khách A"), _p("NX08", "05/02/2026", "XK004", xuat=40, khach="Khách A"),
    _p("NX10", "10/01/2026", "XK002", xuat=36, khach="Khách B"), _p("NX10", "10/02/2026", "XK005", xuat=12, khach="Khách B"),
    _p("NX10", "15/03/2026", "XK009", xuat=12, khach="Khách A"),
]


def _d(ma, dau, nhap, xuat, gia=80_000, ten="", tien_nhap=None):
    tn = nhap * gia if tien_nhap is None else tien_nhap
    cuoi = dau + nhap - xuat
    return InventoryLine(code=ma, name=ten or f"Nhớt Alpha 4T 20W40 {ma}", unit="chai", opening_qty=dau, opening_value=dau * gia, in_qty=nhap, in_value=tn, out_qty=xuat, out_value=xuat * gia,
                         closing_qty=cuoi, closing_value=dau * gia + tn - xuat * gia)


def _viec(loai, ma, thua="", thieu="", sl=0.0):
    return {"loai": loai, "ma": ma, "cap_ma": [{"so_ghi_thua": thua, "so_ghi_thieu": thieu, "so_luong": sl}] if thua else None}


def test_phieu_trung_so_luong_khach_la_dung_truoc():
    lines = [_d("NX08", 100, 0, 60), _d("NX10", 100, 0, 60)]
    [v] = viec = [_viec("nham_ma", ["NX08", "NX10"], "NX08", "NX10", 12)]
    assert gan_phieu(viec, parse_so_chi_tiet([MOT_TANG, *PHIEU]), lines) == []
    assert v["phieu"].index("XK009") < v["phieu"].index("XK005")          # cả hai đều 12 chai, nhưng khách A chưa từng lấy NX10
    assert "ngày 15/03/2026" in v["phieu"] and "Khách A" in v["phieu"] and "XK002" not in v["phieu"]


def test_khong_phieu_nao_trung_thi_noi_khong_co():
    lines = [_d("NX08", 100, 0, 60), _d("NX10", 100, 0, 60)]
    [v] = viec = [_viec("nham_ma", ["NX08", "NX10"], "NX08", "NX10", 7)]
    gan_phieu(viec, parse_so_chi_tiet([MOT_TANG, *PHIEU]), lines)
    assert v["phieu"].startswith("Không phiếu nào có số lượng đúng bằng số lệch trong 3 phiếu")


def test_so_chi_tiet_khac_ky_thi_khong_chi_phieu():
    lines = [_d("NX08", 100, 0, 60), _d("NX10", 100, 0, 61)]
    [v] = viec = [_viec("nham_ma", ["NX08", "NX10"], "NX08", "NX10", 12)]
    assert gan_phieu(viec, parse_so_chi_tiet([MOT_TANG, *PHIEU]), lines) == ["NX10"] and v["phieu"] == ""


def test_phieu_nhap_gia_la_va_phieu_dau_tien_lam_so_am():
    rows = [MOT_TANG, _p("RG", "03/01/2026", "NK01", nhap=100, gia=10_000), _p("RG", "04/02/2026", "NK02", nhap=12, gia=500_000),
            _p("AM", "02/01/2026", "XK01", xuat=5), _p("AM", "09/03/2026", "XK07", xuat=8), _p("AM", "01/04/2026", "XK08", xuat=1)]
    lines = [_d("RG", 50, 112, 0, 10_000, tien_nhap=7_000_000), _d("AM", 10, 0, 14)]
    viec = [_viec("sai_don_vi", ["RG"]), _viec("ton_am", ["AM"])]
    gan_phieu(viec, parse_so_chi_tiet(rows), lines)
    assert "NK02" in viec[0]["phieu"] and "NK01" not in viec[0]["phieu"]
    assert viec[1]["phieu"].startswith("Lần âm kéo tới cuối kỳ bắt đầu từ phiếu XK07 ngày 09/03/2026") and "âm nhiều nhất 4 chai ngày 01/04/2026" in viec[1]["phieu"]


def test_dot_am_da_het_khong_bi_ke_la_dot_phai_giai_thich():
    """Hồi quy, kế toán soát mẫu chỉ ra: sổ âm tháng 9 rồi dương lại, tháng 11 âm tới cuối kỳ. Chỉ kể lần đầu thì người mở phiếu tìm sai chỗ."""
    rows = [MOT_TANG, _p("AM", "02/01/2026", "XK01", xuat=12), _p("AM", "10/01/2026", "NK01", nhap=20), _p("AM", "09/05/2026", "XK09", xuat=22)]
    [v] = viec = [_viec("ton_am", ["AM"])]
    gan_phieu(viec, parse_so_chi_tiet(rows), [_d("AM", 10, 20, 34)])
    assert v["phieu"].startswith("Lần âm kéo tới cuối kỳ bắt đầu từ phiếu XK09") and "Trước đó sổ cũng âm từ 02/01/2026 rồi hết âm ngày 10/01/2026" in v["phieu"]


def test_ma_am_giua_ky_ma_cuoi_ky_khong_am_van_duoc_ke():
    rows = [MOT_TANG, _p("GK", "02/01/2026", "XK01", xuat=12), _p("GK", "10/01/2026", "NK01", nhap=20), _p("ON", "10/01/2026", "XK02", xuat=3)]
    lines = [_d("GK", 10, 20, 12), _d("ON", 10, 0, 3)]
    so = parse_so_chi_tiet(rows)
    [(d, [dot])] = am_giua_ky(so, lines)
    assert (d.code, dot.dau.so, dot.sau_nhat, dot.ngay_het) == ("GK", "XK01", -2, dt.date(2026, 1, 10))
    html = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"), so_chi_tiet=so)["html"]
    assert "Mã có lúc âm trong kỳ dù cuối kỳ không âm" in html and "XK01 ngày 02/01/2026" in html


def test_cung_ngay_thi_tinh_phieu_nhap_truoc():
    so = parse_so_chi_tiet([MOT_TANG, _p("GK", "02/01/2026", "XK01", xuat=12), _p("GK", "02/01/2026", "NK01", nhap=20)])
    assert am_giua_ky(so, [_d("GK", 10, 20, 12)]) == []


@pytest.mark.parametrize("dang", ["hai_tang", "nhom"])
def test_doc_tieu_de_hai_tang_va_dong_nhom_ma(dang):
    if dang == "hai_tang":
        rows = [["SỔ CHI TIẾT VẬT TƯ HÀNG HOÁ"], ["Mã hàng", "Ngày chứng từ", "Số chứng từ", "Nhập", None, "Xuất", None, "Tồn", None],
                [None, None, None, "Số lượng", "Giá trị", "Số lượng", "Giá trị", "Số lượng", "Giá trị"],
                ["NX08", None, "Số dư đầu kỳ", None, None, None, None, 100, 8_000_000], ["NX08", "05/01/2026", "XK001", None, None, 20, 1_600_000, 80, 6_400_000],
                ["Cộng", None, None, None, None, 20, 1_600_000, None, None]]
    else:
        rows = [["Ngày hạch toán", "Số chứng từ", "Số lượng nhập", "Số lượng xuất"], ["Mã hàng: NX08"], ["05/01/2026", "XK001", None, 20], ["Cộng", None, None, 20]]
    so = parse_so_chi_tiet(rows)
    assert [(p.ma, p.so, p.xuat, p.ngay) for p in so.phieu] == [("NX08", "XK001", 20, dt.date(2026, 1, 5))]
    assert khop_bang_tong(so.phieu, [_d("NX08", 100, 0, 20)]) == {"NX08"}


def test_bang_khong_co_so_chung_tu_thi_noi_thieu_cot():
    assert not (so := parse_so_chi_tiet([["Mã hàng", "Số lượng nhập", "Số lượng xuất"], ["NX08", 1, 2]])).ok and "số chứng từ" in so.warnings[0]


def test_bao_cao_in_phieu_nen_mo_va_bang_doi_chieu():
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    for r in [MOT_TANG, *PHIEU]:
        wb.active.append(r)
    wb.save(tep := BytesIO())
    lines = [_d("NX08", 100, 0, 60, ten="Nhớt Alpha 4T 20W40 chai 0,8L"), _d("NX10", 100, 0, 60, ten="Nhớt Alpha 4T 20W40 chai 1L")]
    kq = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"), kiem_ke=KiemKe(so_dem={"NX08": 28, "NX10": 52}, ngay=CUOI),
                     so_chi_tiet=load_so_chi_tiet_xlsx_bytes(tep.getvalue()))
    assert "Mở phiếu nào" in kq["html"] and "XK009" in kq["tin_nhan_ke_toan"]
    assert "Kho đếm ngày 30/06/2026" in kq["html"] and "<td>-12</td>" in kq["html"] and "<td>-960.000 đ</td>" in kq["html"]
    assert "kho đếm ngày 30/06/2026" in kq["tin_nhan_ke_toan"]


def test_tin_nhan_ke_toan_khong_mang_ten_khach():
    lines = [_d("NX08", 100, 0, 60), _d("NX10", 100, 0, 60)]
    kq = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"),
                     kiem_ke=KiemKe(so_dem={"NX08": 28, "NX10": 52}, ngay=CUOI), so_chi_tiet=parse_so_chi_tiet([MOT_TANG, *PHIEU]))
    assert "XK009" in kq["tin_nhan_ke_toan"] and "Khách A" not in kq["tin_nhan_ke_toan"]
    assert "Khách A" in kq["html"]


def test_so_chi_tiet_thieu_ma_thi_noi_ra():
    lines = [_d("NX08", 100, 0, 60), _d("NX10", 100, 0, 60), _d("ZZ", 10, 0, 1)]
    html = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"), so_chi_tiet=parse_so_chi_tiet([MOT_TANG, *PHIEU]))["html"]
    assert "Sổ chi tiết không có 1 mã có nhập xuất trong kỳ" in html


def test_khoan_lech_chia_theo_viec_cong_rieng_thieu_va_thua():
    lines = [_d("NX08", 100, 0, 60, ten="Nhớt Alpha 4T 20W40 chai 0,8L"), _d("NX10", 100, 0, 60, ten="Nhớt Alpha 4T 20W40 chai 1L"), _d("LOC", 100, 0, 60, ten="Lọc gió Beta")]
    html = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"),
                       kiem_ke=KiemKe(so_dem={"NX08": 28, "NX10": 52, "LOC": 30}, ngay=CUOI))["html"]
    assert "<td>Nghi lẫn mã với nhau</td><td>2</td><td>960.000 đ</td><td>960.000 đ</td>" in html
    assert "<td>Chưa ghép được với gì, phải hỏi kho</td><td>1</td><td>800.000 đ</td><td>0 đ</td>" in html
    assert "<td>Cộng</td><td>3</td><td>1.760.000 đ</td><td>960.000 đ</td>" in html


def test_ma_moi_co_phieu_gia_la_thi_ke_so_phieu():
    phieu = [_p("MOI", "05/01/2026", "NK1", nhap=240, gia=10_000), _p("MOI", "05/02/2026", "NK2", nhap=10, gia=240_000), _p("MOI", "05/03/2026", "NK3", nhap=240, gia=10_000)]
    d = _d("MOI", 0, 490, 0, tien_nhap=7_200_000)
    v = _viec("gia_phieu_la", ["MOI"])
    gan_phieu([v], parse_so_chi_tiet([MOT_TANG, *phieu]), [d])
    assert "NK2" in v["phieu"] and "NK1" not in v["phieu"]


def test_ke_ten_moi_ma_chua_so_duoc():
    lines = [_d(f"M{i:02}", 100, 0, 60, ten=f"Hàng số {i}") for i in range(12)]
    kq = lap_bao_cao(ngay=CUOI, ton_kho=ParseResult(lines=lines, period_start="2026-01-01", period_end="2026-06-30"), kiem_ke=KiemKe(so_dem={"M00": 40}, ngay=CUOI))
    [cau] = [c for c in kq["chua_kiem"] if "chưa đếm nên chưa soát" in c]
    assert all(f"M{i:02}" in cau for i in range(1, 12)) and "M00" not in cau
