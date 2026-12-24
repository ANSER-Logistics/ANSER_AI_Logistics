"""Đọc bảng đếm kho và đặt cạnh sổ. Luật quan trọng nhất: CHƯA ĐẾM khác với ĐẾM ĐƯỢC 0."""

from __future__ import annotations

import datetime as dt
import unicodedata
from io import BytesIO

import pytest

from src.core.inventory import InventoryLine
from src.core.kiem_ke import (
    TEN_COT_DEM,
    KiemKe,
    load_kiem_ke_xlsx_bytes,
    parse_bang_dem,
    phieu_dem_xlsx,
    so_voi_so_sach,
    tu_cac_dong,
)

openpyxl = pytest.importorskip("openpyxl")


def _xlsx(rows, gop=()):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    for o in gop:
        wb.active.merge_cells(o)
    b = BytesIO()
    wb.save(b)
    return b.getvalue()


def _so(ma, cuoi, dvt="chai"):
    return InventoryLine(code=ma, name=f"Hàng {ma}", unit=dvt, closing_qty=cuoi)


@pytest.mark.parametrize("ten_cot", ["Số lượng thực tế", "Thực tế", "SL đếm", "Số lượng kiểm kê", "Tồn thực tế", "SỐ ĐẾM", "Số lượng theo kiểm kê"])
def test_ten_cot_dem_hay_gap(ten_cot):
    kk = load_kiem_ke_xlsx_bytes(_xlsx([["Kho nhà"], [], ["STT", "Mã hàng", "Tên hàng", "ĐVT", "Tồn sổ", ten_cot, "Chênh lệch", "Ghi chú"],
                                        [1, "A1", "Hàng A", "chai", 10, 8, -2, None], [2, "B1", "Hàng B", "chai", 5, "1.200", None, "xa"]]))
    assert kk.so_dem == {"A1": 8, "B1": 1200}


def test_o_trong_la_chua_dem_con_so_0_la_dem_duoc_0():
    kk = parse_bang_dem([["Mã hàng", "Thực tế"], ["A", None], ["B", 0], ["C", "-"], ["D", "3 thùng lẻ"], ["E", -4]])
    assert kk.so_dem == {"B": 0}
    assert kk.chua_dem == ["A", "C", "D", "E"]
    assert any("D" in w for w in kk.warnings) and any("E" in w for w in kk.warnings)
    assert not any(" A" in w or " C" in w for w in kk.warnings)


def test_bien_ban_kiem_ke_tieu_de_ba_tang():
    rows = [
        ["Đơn vị: X"], ["BIÊN BẢN KIỂM KÊ VẬT TƯ, HÀNG HOÁ"], ["Thời điểm kiểm kê 17 giờ ngày 30 tháng 6 năm 2026"], [],
        ["STT", "Tên, nhãn hiệu, quy cách", "Mã số", "Đơn vị tính", "Đơn giá", "Theo sổ kế toán", None, "Theo kiểm kê", None, "Chênh lệch", None, None, None, "Phẩm chất", None, None],
        [None, None, None, None, None, "Số lượng", "Thành tiền", "Số lượng", "Thành tiền", "Thừa", None, "Thiếu", None, "Còn tốt 100%", "Kém phẩm chất", "Mất phẩm chất"],
        [None, None, None, None, None, None, None, None, None, "Số lượng", "Thành tiền", "Số lượng", "Thành tiền", None, None, None],
        ["A", "B", "C", "D", 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
        [1, "Hàng A", "A1", "chai", 1000, 10, 10000, 8, 8000, None, None, 2, 2000, 8, None, None],
        [2, "Hàng B", "B1", "chai", 1000, 5, 5000, 7, 7000, 2, 2000, None, None, 7, None, None],
        ["Cộng", None, None, None, None, 15, 15000, 15, 15000, 2, 2000, 2, 2000, None, None, None],
        ["Giám đốc", None, "Kế toán trưởng"],
    ]
    kk = load_kiem_ke_xlsx_bytes(_xlsx(rows, gop=("F5:G5", "H5:I5", "J5:M5", "J6:K6", "L6:M6")))
    assert kk.so_dem == {"A1": 8, "B1": 7}
    assert kk.ngay == dt.date(2026, 6, 30)


def test_nhom_nam_tren_dong_ma_hang():
    kk = parse_bang_dem([[None, None, None, "Theo sổ kế toán", None, "Theo kiểm kê", None],
                         ["Mã hàng", "Tên hàng", "ĐVT", "Số lượng", "Thành tiền", "Số lượng", "Thành tiền"], ["A", "Hàng A", "chai", 9, 90, 4, 40]])
    assert kk.so_dem == {"A": 4}


def test_khong_co_cot_dem_thi_noi_ten_cot_can_dat():
    with pytest.raises(ValueError, match=TEN_COT_DEM):
        parse_bang_dem([["Mã hàng", "Tên hàng", "Số lượng theo sổ kế toán", "Chênh lệch"], ["A", "Hàng A", 9, 1]])
    with pytest.raises(ValueError, match="mã hàng"):
        parse_bang_dem([["Tên", "Số lượng thực tế"], ["A", 1]])


def test_dem_nhieu_dong_mot_ma_thi_cong_va_noi_ra():
    kk = parse_bang_dem([["Mã hàng", "Thực tế"], ["A", 2], ["a ", 3], [1203.0, 4]])
    assert kk.so_dem == {"A": 5, "1203": 4}
    assert any("cộng lại" in w for w in kk.warnings)


def test_so_voi_so_khong_dem_thieu_thanh_mat_hang():
    kk = KiemKe(so_dem={"A": 8, "X": 3, "15": 6, "T": 2}, dvt={"T": "thùng", "A": "Chai"}, ngay=dt.date(2026, 6, 28))
    lk = so_voi_so_sach([_so("A", 10), _so("B", 4), _so("0015", 6), _so("T", 48), _so("K", 0)], kk, dt.date(2026, 6, 30))
    assert lk.lech == {"A": -2, "0015": 0}
    assert lk.chua_dem == ["B"]                 # B còn trên sổ mà chưa đếm; K bằng 0 thì không cần đếm
    assert lk.ngoai_so == {"X": 3}
    assert lk.khac_dvt == ["T"]
    assert lk.so_khop == 1
    assert any("28/06/2026" in g for g in lk.ghi_chu)


def test_phieu_dem_khong_lo_so_so_va_dien_xong_doc_lai_duoc():
    b = phieu_dem_xlsx([("0015", "Dầu 4T 0,8L", "chai"), ("B", "=1+1", "can")])
    wb = openpyxl.load_workbook(BytesIO(b))
    ws = wb.active
    assert not any(isinstance(c.value, (int, float)) for r in ws.iter_rows() for c in r)
    assert load_kiem_ke_xlsx_bytes(b).so_dem == {}
    dau = next(c.row for c in ws["A"] if c.value == "Mã hàng")
    assert [c.value for c in ws[dau]] == ["Mã hàng", "Tên hàng", "ĐVT", "Số lượng thực tế", "Ghi chú"]
    for r in ws.iter_rows(min_row=dau + 1):
        r[3].value, r[4].value = "3x2+1", "khách chưa lấy 1"
    ra = BytesIO()
    wb.save(ra)
    kk = load_kiem_ke_xlsx_bytes(ra.getvalue())
    assert kk.so_dem == {"0015": 7, "B": 7} and kk.ghi_chu == {"0015": "khách chưa lấy 1", "B": "khách chưa lấy 1"}
    assert kk.ten["B"] == "=1+1"


@pytest.mark.parametrize("o, ra", [("2x24+5", 53), ("3 × 100 + 45", 345), ("24*2", 48), ("10+7", 17), ("2x1,5+3", 6), ("2x24+", None), ("3 thùng+5", None), ("2xhai", None), ("x24", None)])
def test_o_dem_ghi_phep_cong(o, ra):
    """Người đếm thùng, cuộn ghi "2x24+5" chứ không nhẩm ra 53. Có chữ xen vào thì không đoán."""
    kk = parse_bang_dem([["Mã hàng", "Thực tế"], ["A", o], ["B", 1]])
    assert kk.so_dem.get("A") == ra
    assert any("máy đã tính" in w and "A" in w for w in kk.warnings) == (ra is not None)


def _dem(**so_dem):
    return KiemKe(so_dem=dict(so_dem))


@pytest.mark.parametrize("hai_ma", [("NX08", "NX08"), ("nx08", "NX08")])
def test_ma_o_hai_dong_thi_so_voi_tong_khong_gan_lech_cho_mot_kho(hai_ma):
    lines = [_so(hai_ma[0], 30), _so(hai_ma[1], 20)]
    khop = so_voi_so_sach(lines, _dem(NX08=50))
    assert list(khop.lech.values()) == [0] and not khop.nhieu_dong
    lech = so_voi_so_sach(lines, _dem(NX08=45))
    assert not lech.lech and lech.nhieu_dong == [hai_ma[0]] and not lech.chua_dem
    assert any("30 + 20 = 50, đếm được 45" in g for g in lech.ghi_chu)


def test_hai_ma_dem_tro_ve_mot_ma_tren_so_thi_cong_lai_va_noi_ra():
    lk = so_voi_so_sach([_so("0012", 30), _so("B1", 5)], KiemKe(so_dem={"0012": 10, "12": 20}))
    assert lk.lech == {"0012": 0}
    assert any("0012 và 12" in g and "30" in g for g in lk.ghi_chu)


def test_ma_thieu_so_0_o_dau_van_khop_nhung_phai_noi_ra():
    lk = so_voi_so_sach([_so("0012", 30), _so("B1", 5)], _dem(**{"12": 28, "B1": 5}))
    assert lk.lech == {"0012": -2, "B1": 0}
    assert [g for g in lk.ghi_chu if "12 là 0012" in g] and not any("B1" in g for g in lk.ghi_chu)


def test_ma_go_unicode_to_hop_va_dung_san_la_mot():
    """Unikey có kiểu gõ tổ hợp: hai mã trông y hệt nhau mà chuỗi khác nhau."""
    lk = so_voi_so_sach([_so(unicodedata.normalize("NFC", "DẦU1"), 30)], KiemKe(so_dem={unicodedata.normalize("NFD", "DẦU1"): 30}))
    assert list(lk.lech.values()) == [0] and not lk.ngoai_so and not lk.chua_dem


def test_dong_cong_nhom_khong_phai_ma_hang_nhung_ma_co_that_thi_giu():
    kk = KiemKe(so_dem={"Cộng nhóm nhớt": 50, "Tổng kho A": 90, "X9": 4})
    lk = so_voi_so_sach([_so("A1", 50)], kk)
    assert lk.ngoai_so == {"X9": 4}
    assert any("Cộng nhóm nhớt" in g and "Tổng kho A" in g for g in lk.ghi_chu)
    assert so_voi_so_sach([_so("Cộng nhóm nhớt", 50)], kk).lech == {"Cộng nhóm nhớt": 0}


def test_hai_cot_so_dem_deu_co_so_thi_bao_loi_neu_ten_cot():
    with pytest.raises(ValueError, match="Đếm kho 1.*Đếm kho 2"):
        parse_bang_dem([["Mã hàng", "Đếm kho 1", "Đếm kho 2"], ["A", 30, 20]])
    assert parse_bang_dem([["Mã hàng", "Đếm kho 1", "Đếm kho 2"], ["A", None, 20]]).so_dem == {"A": 20}
    assert parse_bang_dem([["Mã hàng", "Số lượng thực tế", "Kiểm đếm"], ["A", 30, 20]]).so_dem == {"A": 30}


def test_phieu_dem_bo_ky_tu_dieu_khien():
    b = phieu_dem_xlsx([("A\x0b1", "Nhớt\x0b X", "cha\x01i")], "Kho\x0c A")
    o = [c for r in openpyxl.load_workbook(BytesIO(b)).active.iter_rows(values_only=True) for c in r if c]
    assert "PHIẾU ĐẾM KHO: Kho A" in o and {"A1", "Nhớt X", "chai"} <= set(o)


def test_phieu_dem_lap_dong_dung_bang_so_so_thi_khong_so_va_noi_ra():
    """Chép lặp một dòng rồi cộng lại thành thừa gấp đôi là đi hỏi kế toán về hàng không có thật."""
    lk = so_voi_so_sach([_so("DP1", 61), _so("B1", 5)], tu_cac_dong([("DP1", "", "", 61), ("DP1", "", "", 61), ("B1", "", "", 5)]))
    assert lk.lech == {"B1": 0} and not lk.chua_dem
    assert any("bị lặp dòng" in g and "DP1 (2 dòng cùng ghi 61, sổ cũng ghi 61)" in g for g in lk.ghi_chu)


def test_so_dem_cong_tu_nhieu_dong_thi_ke_tung_so_o_ma_lech():
    lk = so_voi_so_sach([_so("A", 20), _so("B", 10), _so("C", 9)], tu_cac_dong([("A", "", "", 6), ("A", "", "", 4), ("B", "", "", 6), ("B", "", "", 4), ("C", "", "", 6), ("C", "", "", 6)]))
    assert lk.lech == {"A": -10, "B": 0, "C": 3}
    assert "6 + 4" in lk.nhac["A"] and "chép lặp" not in lk.nhac["A"] and "chép lặp" in lk.nhac["C"] and "B" not in lk.nhac
    assert lk.lap_dong == {"C"}


def test_phieu_dem_ghi_ma_nay_ten_kia_thi_noi_ra():
    lines = [_so("A1", 5), _so("B1", 9), _so("C1", 2)]
    lk = so_voi_so_sach(lines, tu_cac_dong([("A1", "HÀNG  b1", "", 9), ("B1", "Hàng A1", "", 5), ("C1", "tên viết tắt", "", 2)]))
    assert lk.lech == {"A1": 4, "B1": -4, "C1": 0}
    assert "tên của B1" in lk.nhac["A1"] and "tên của A1" in lk.nhac["B1"] and "C1" not in lk.nhac
    assert [g for g in lk.ghi_chu if "A1 ghi tên của B1, B1 ghi tên của A1" in g]
