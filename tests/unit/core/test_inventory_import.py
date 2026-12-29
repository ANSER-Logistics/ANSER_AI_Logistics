"""
Kiểm thử trình đọc bảng TỔNG HỢP TỒN KHO (src/core/inventory_import.py).

Trọng tâm là LỚP TỰ KIỂM. Lỗi nguy hiểm nhất của mọi trình đọc bảng không
phải "đọc hỏng" — hỏng thì thấy ngay. Nguy hiểm là LỆCH CỘT: mọi con số vẫn
đọc được, vẫn trông hợp lý, nhưng nằm sai chỗ. Các test dưới đây cố tình làm
lệch để chắc rằng parser BÁO chứ không nuốt.
"""

from __future__ import annotations

import time

import pytest

from src.core.inventory import audit_inventory
from src.core.inventory_import import (
    parse_inventory_table,
    parse_vn_number,
)

# ---------------------------------------------------------------------------
# Số theo quy ước Việt Nam
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expect", [
    ("57.660,45", 57660.45),
    ("254.755.000", 254755000.0),
    ("0,00", 0.0),
    ("3.810,52", 3810.52),
    ("(21,00)", -21.0),               # âm ghi bằng ngoặc — chuẩn kế toán
    ("(1.218.356)", -1218356.0),
    ("-1.500", -1500.0),
    ("1.579,20", 1579.2),
    (12345, 12345.0),                 # openpyxl trả số sẵn
    (57660.45, 57660.45),
])
def test_doc_so_viet_nam(raw, expect):
    assert parse_vn_number(raw) == pytest.approx(expect)


@pytest.mark.parametrize("raw", ["", "   ", None, "—", "n/a", ")"])
def test_o_rong_tra_none_chu_khong_tra_0(raw):
    """Nhầm 'chưa biết' với 0 là cách nhanh nhất để bịa ra một con số tài chính."""
    assert parse_vn_number(raw) is None


def test_dau_ngoac_roi_vai_khong_bien_thanh_so_am():
    """Bản xuất PDF hay rơi vãi ')' thừa giữa các ô."""
    assert parse_vn_number("38,40)") == pytest.approx(38.40)
    assert parse_vn_number("(38,40") == pytest.approx(38.40)


# ---------------------------------------------------------------------------
# Bảng mẫu — đúng hình dạng bản xuất MISA (header hai tầng, ô gộp)
# ---------------------------------------------------------------------------

def make_table(rows_data, totals=None):
    table = [
        ["CÔNG TY TNHH ABC"],
        ["Mã số thuế: 0100000000"],
        ["TỔNG HỢP TỒN KHO"],
        ["Kho: KHO HÀNG HÓA, Từ ngày 01/01/2026 đến ngày 24/07/2026"],
        [],
        # tầng nhóm: ô gộp -> chỉ ô đầu mỗi nhóm có chữ
        ["", "", "", "", "Đầu kỳ", "", "", "Nhập kho", "", "",
         "Xuất kho", "", "", "Cuối kỳ", "", ""],
        ["Tên kho", "Mã hàng", "Tên hàng", "ĐVT",
         "Số lượng", "Giá trị", "Đơn giá BQ",
         "Số lượng", "Giá trị", "Đơn giá BQ",
         "Số lượng", "Giá trị", "Đơn giá BQ",
         "Số lượng", "Giá trị", "Đơn giá BQ"],
    ]
    table += rows_data
    if totals:
        table.append(totals)
    return table


ROW_OK = ["KHO HÀNG HÓA", "VT00004", "Dầu ô tô SP/CF 15W-40", "Lít",
          "100,00", "6.000.000", "60.000,00",
          "400,00", "24.800.000", "62.000,00",
          "300,00", "18.480.000", "61.600,00",
          "200,00", "12.320.000", "61.600,00"]

ROW_NEG = ["KHO HÀNG HÓA", "VT00059", "Diesel CI4/SL (200L)", "Lít",
           "87,00", "5.016.459", "57.660,45",
           "4.400,00", "254.755.000", "57.898,86",
           "4.508,00", "260.989.815", "57.894,81",
           "(21,00)", "(1.218.356)", "58.016,95"]


def test_doc_duoc_sieu_du_lieu():
    r = parse_inventory_table(make_table([ROW_OK]))
    assert r.warehouse == "KHO HÀNG HÓA"
    assert r.period_start == "2026-01-01"
    assert r.period_end == "2026-07-24"


def test_doc_dung_mot_dong():
    r = parse_inventory_table(make_table([ROW_OK]))
    assert r.ok
    ln = r.lines[0]
    assert ln.code == "VT00004"
    assert ln.unit == "Lít"
    assert ln.opening_qty == 100.0
    assert ln.in_value == 24_800_000
    assert ln.out_value == 18_480_000        # = giá vốn hàng bán
    assert ln.closing_qty == 200.0


def test_doc_dung_dong_ton_am():
    r = parse_inventory_table(make_table([ROW_NEG]))
    ln = r.lines[0]
    assert ln.closing_qty == -21.0
    assert ln.closing_value == -1_218_356.0


def test_bo_qua_dong_tong_cong_nhung_dung_lam_doi_chieu():
    totals = ["Tổng cộng", "", "", "",
              "187,00", "11.016.459", "",
              "4.800,00", "279.555.000", "",
              "4.808,00", "279.469.815", "",
              "179,00", "11.101.644", ""]
    r = parse_inventory_table(make_table([ROW_OK, ROW_NEG], totals=totals))
    assert len(r.lines) == 2                       # dòng tổng KHÔNG thành hàng hoá
    assert r.checks["mismatches"] == []
    assert r.checks["totals"]["out_value"]["trong_file"] == 279_469_815


def test_tong_cong_lech_thi_bao_ngay():
    """Đây là lớp chặn LỆCH CỘT — file tự tố cáo chính nó."""
    totals = ["Tổng cộng", "", "", "",
              "187,00", "11.016.459", "",
              "4.800,00", "279.555.000", "",
              "4.808,00", "999.999.999", "",     # cố tình sai
              "179,00", "11.101.644", ""]
    r = parse_inventory_table(make_table([ROW_OK, ROW_NEG], totals=totals))
    assert not r.ok
    bad = [m for m in r.checks["mismatches"] if m["loại"] == "tổng_cộng"]
    assert bad and bad[0]["cột"] == "out_value"
    assert any("LỆCH CỘT" in w for w in r.warnings)


def test_don_gia_trong_file_lech_thi_bao():
    """Lớp chặn thứ hai: đơn giá BQ có sẵn phải khớp giá_trị / số_lượng."""
    row = list(ROW_OK)
    row[6] = "99.999,00"                            # đơn giá đầu kỳ sai
    r = parse_inventory_table(make_table([row]))
    assert not r.ok
    bad = [m for m in r.checks["mismatches"] if m["loại"] == "đơn_giá"]
    assert bad[0]["cột"] == "opening"
    assert bad[0]["đơn_giá_tính_lại"] == 60_000.0


def test_don_gia_lech_do_lam_tron_thi_bo_qua():
    row = list(ROW_OK)
    row[6] = "60.000,50"                            # lệch 0,5đ — kế toán làm tròn
    assert parse_inventory_table(make_table([row])).ok


# ---------------------------------------------------------------------------
# Hỏng định dạng
# ---------------------------------------------------------------------------

def test_khong_co_tieu_de_thi_bao_chu_khong_no():
    r = parse_inventory_table([["linh tinh"], ["1", "2", "3"]])
    assert r.lines == []
    assert any("Mã hàng" in w for w in r.warnings)
    assert not r.ok


def test_thieu_cot_bi_cat_thi_bao():
    """PDF nhiều trang hay tách Xuất kho / Cuối kỳ sang trang riêng."""
    table = [
        ["Kho: KHO KM, Từ ngày 01/01/2026 đến ngày 24/07/2026"],
        ["", "", "", "", "Đầu kỳ", "", ""],
        ["Tên kho", "Mã hàng", "Tên hàng", "ĐVT", "Số lượng", "Giá trị", "Đơn giá BQ"],
        ["KHO KM", "KM00001", "Dầu xe máy KM", "Lít", "836,80", "0", ""],
    ]
    r = parse_inventory_table(table)
    assert len(r.lines) == 1
    assert any("bị cắt cột" in w for w in r.warnings)


def test_khong_co_ngay_thi_noi_ro_hau_qua():
    table = make_table([ROW_OK])
    table[3] = ["Kho: KHO HÀNG HÓA"]
    r = parse_inventory_table(table)
    assert r.period_start is None
    assert any("hàng chết" in w for w in r.warnings)


def test_o_gia_tri_rong_giu_nguyen_none():
    row = list(ROW_OK)
    row[5] = row[8] = row[11] = row[14] = ""       # xoá hết cột giá trị
    ln = parse_inventory_table(make_table([row])).lines[0]
    assert ln.opening_value is None and ln.out_value is None
    assert ln.opening_qty == 100.0                 # số lượng vẫn đọc được


# ---------------------------------------------------------------------------
# Nối thẳng sang engine kiểm toán — đường đi thật từ file tới phát hiện
# ---------------------------------------------------------------------------

def test_doc_xong_kiem_toan_ra_dung_phat_hien():
    r = parse_inventory_table(make_table([ROW_OK, ROW_NEG]))
    audit = audit_inventory(r.lines, warehouse=r.warehouse,
                            period_start=r.period_start, period_end=r.period_end)
    assert audit["period"]["days"] == 205
    assert audit["warehouse"] == "KHO HÀNG HÓA"
    neg = [f for f in audit["findings"] if f["kind"] == "negative_stock"]
    assert neg and neg[0]["code"] == "VT00059"
    assert audit["summary"]["out_value"] == 18_480_000 + 260_989_815


def test_thieu_gia_tri_thi_bao_cao_dem_rieng_khong_coi_la_0():
    row = list(ROW_OK)
    row[5] = row[8] = row[11] = row[14] = ""
    r = parse_inventory_table(make_table([row, ROW_NEG]))
    audit = audit_inventory(r.lines, period_start=r.period_start,
                            period_end=r.period_end)
    assert any("thiếu cột giá trị" in w for w in audit["warnings"])


# ---------------------------------------------------------------------------
# Các kiểu bảng khác: tiêu đề một tầng, dòng tên nhóm, nhiều kho
# ---------------------------------------------------------------------------

_MOT_TANG = ["Mã hàng", "Tên hàng", "ĐVT", "Số lượng đầu kỳ", "Giá trị đầu kỳ", "SL nhập kho", "Giá trị nhập kho",
             "Số lượng xuất trong kỳ", "Giá trị xuất kho", "SL tồn cuối kỳ", "Giá trị cuối kỳ"]
_HANG_A = ["A1", "Hàng mẫu A", "Cái", 10, 1_000, 5, 500, 3, 300, 12, 1_200]
_HANG_B = ["B1", "Hàng mẫu B", "Cái", 1, 100, 0, 0, 0, 0, 1, 100]


def test_tieu_de_mot_tang_van_doc_dung_cot():
    r = parse_inventory_table([_MOT_TANG, _HANG_A])
    [ln] = r.lines
    assert (ln.opening_qty, ln.in_value, ln.out_qty, ln.out_value, ln.closing_qty, ln.closing_value) == (10, 500, 3, 300, 12, 1_200)


@pytest.mark.parametrize("dong_nhom", [["Tên kho : Kho chính (2)"], ["Nhóm VTHH: Dầu nhớt", "", "", 11, 1_100, 5, 500, 3, 300, 13, 1_300]])
def test_dong_ten_nhom_khong_thanh_ma_hang(dong_nhom):
    """Đọc dòng cộng của nhóm thành một mã hàng là đếm hai lần cả nhóm."""
    r = parse_inventory_table([_MOT_TANG, dong_nhom, _HANG_A, _HANG_B])
    assert [ln.code for ln in r.lines] == ["A1", "B1"] and any("tên nhóm" in w for w in r.warnings)


@pytest.mark.parametrize("nhan", ["Tổng cộng", "Cộng", "Tổng số", "Tổng"])
def test_moi_kieu_dong_cong_deu_khong_thanh_ma_hang(nhan):
    r = parse_inventory_table([_MOT_TANG, _HANG_A, _HANG_B, [nhan, "", "", 11, 1_100, 5, 500, 3, 300, 13, 1_300]])
    assert [ln.code for ln in r.lines] == ["A1", "B1"] and r.checks["mismatches"] == []


_CONG_A, _CONG_B = ["Cộng", "", "", *_HANG_A[3:]], ["Cộng", "", "", *_HANG_B[3:]]
_CONG_CA_HAI = ["Cộng", "", "", 11, 1_100, 5, 500, 3, 300, 13, 1_300]


@pytest.mark.parametrize("bang", [
    [["Kho: HN"], _HANG_A, _CONG_A, ["Kho: SG"], _HANG_B, _CONG_B],                     # mỗi kho một dòng Cộng
    [_HANG_A, _CONG_A, _HANG_B, _CONG_B, _CONG_CA_HAI],                                 # thêm một dòng Cộng cho cả bảng
    [_HANG_A, _CONG_A, _HANG_B, _CONG_B, ["Tổng cộng", *_CONG_CA_HAI[1:]]],
    [_HANG_A, _CONG_A, _HANG_B],                                                        # kho sau không có dòng Cộng
])
def test_dong_cong_theo_tung_kho_khong_bi_coi_la_doc_sai(bang):
    """Thành, PR #403: bảng cộng theo kho mà không có "Tổng cộng" vẫn phải soát được."""
    r = parse_inventory_table([_MOT_TANG, *bang])
    assert r.ok and [ln.code for ln in r.lines] == ["A1", "B1"]


def test_dong_cong_theo_kho_ma_lech_thi_van_bao_doc_sai():
    r = parse_inventory_table([_MOT_TANG, ["Kho: HN"], _HANG_A, _CONG_A, ["Kho: SG"], _HANG_B, ["Cộng", "", "", 1, 100, 7, 0, 0, 0, 1, 100]])
    assert not r.ok
    assert [(m["loại"], m["cột"], m["trong_file"], m["tính_lại"]) for m in r.checks["mismatches"]] == [("cộng_nhóm", "in_qty", 7, 0)]


def test_dong_nho_ten_kho_tu_cot_hoac_tu_dong_nhom():
    theo_nhom = parse_inventory_table([_MOT_TANG, ["Tên kho : HN (1)"], _HANG_A, ["Tên kho : SG (1)"], _HANG_B])
    theo_cot = parse_inventory_table([["Tên kho", *_MOT_TANG], ["HN", *_HANG_A], ["SG", *_HANG_B]])
    assert [ln.warehouse for ln in theo_nhom.lines] == [ln.warehouse for ln in theo_cot.lines] == ["HN", "SG"]


def test_ma_hang_bat_dau_bang_chu_tong_van_la_ma_hang():
    r = parse_inventory_table([_MOT_TANG, ["TONG01", "Tông đơ mẫu", "Cái", *_HANG_A[3:]]])
    assert [ln.code for ln in r.lines] == ["TONG01"]


def test_nhieu_kho_thi_noi_ten_kho_va_bao_ma_lap():
    r = parse_inventory_table([["Tên kho", *_MOT_TANG], ["Kho 1", *_HANG_A], ["Kho 2", *_HANG_A], ["Kho 2", *_HANG_B]])
    assert r.warehouse == "Kho 1, Kho 2" and len(r.lines) == 3
    assert any("nhiều dòng" in w and "A1" in w for w in r.warnings)


def test_ten_bao_cao_co_chu_kho_khong_thanh_ten_kho():
    assert not parse_inventory_table([["Tổng hợp tồn kho: tháng 6"], _MOT_TANG, _HANG_A]).warehouse


def _bang_gon(hang, tong):
    return [["Mã", "Tên", "ĐVT", "Đầu kỳ", "Nhập kho", "Xuất kho", "Cuối kỳ"], ["", "", ""] + ["Số lượng"] * 4, *hang, ["Tổng cộng", "", "", *tong]]


def test_tong_lech_thi_noi_cot_nao_va_ma_nao_dang_xem():
    a, b = ["A1", "Hàng A", "cái", 10, 5, 3, 12], ["B1", "Hàng B", "cái", 7, 0, 2, 5]
    assert parse_inventory_table(_bang_gon([a, b], [17, 5, 5, 17])).ok
    lap = parse_inventory_table(_bang_gon([a, a, b], [17, 5, 5, 17]))
    assert not lap.ok and any("một dòng của mã A1" in w for w in lap.warnings)
    sua = parse_inventory_table(_bang_gon([a, [*b[:6], 9]], [17, 5, 5, 17]))
    [cau] = [w for w in sua.warnings if "Dòng tổng của bảng" in w]
    assert not sua.ok and "số lượng cuối kỳ" in cau and "số lượng nhập" not in cau and "mã B1 tự nó cũng không cân" in cau
    hai = parse_inventory_table(_bang_gon([[*a[:6], 13], [*b[:6], 9]], [17, 5, 5, 17]))
    assert any("mã A1, B1 tự nó cũng không cân" in w for w in hai.warnings)
    khong_ro = parse_inventory_table(_bang_gon([a, b], [17, 5, 5, 40]))
    assert not khong_ro.ok and not any("mã A1" in w or "mã B1" in w for w in khong_ro.warnings)


# ── Bảng của phần mềm khác và Excel tự kẻ ────────────────────────────────────

_SO = [10, 1000, 5, 500, 3, 300, 12, 1200]
_KY = ["Từ ngày 01/07/2026 đến ngày 31/07/2026"]


@pytest.mark.parametrize("bang", [
    [_KY, ["Mã hàng", "Tên hàng", "Tồn đầu kì", "Giá trị đầu kì", "SL nhập", "Giá trị nhập", "SL xuất", "Giá trị xuất", "Tồn cuối kì", "Giá trị cuối kì"],
     ["SL mặt hàng: 1", None, *_SO], ["A1", "Ống", *_SO]],
    [_KY, ["Stt", "Mã vật tư", "Tên vật tư", "Đvt", "Tồn đầu", "Dư đầu", "SL nhập", "Tiền nhập", "SL xuất", "Tiền xuất", "Tồn cuối", "Dư cuối"],
     [1, "A1", "Ống", "cái", *_SO], [None, None, "Tổng cộng", None, *_SO]],
    [_KY, ["Mã SKU", "Tên phiên bản sản phẩm", "Đơn vị tính", "Tồn đầu kỳ", "Giá trị tồn đầu kỳ", "Nhập trong kỳ", "Giá trị nhập trong kỳ",
           "Xuất trong kỳ", "Giá trị xuất trong kỳ", "Tồn cuối kỳ", "Giá trị tồn cuối kỳ"], ["A1", "Ống", "cái", *_SO]],
    [["Tháng 7 năm 2026"], ["Mã VT", "Tên, quy cách", "ĐVT", "Tồn đầu kỳ", None, "Nhập trong kỳ", None, "Xuất trong kỳ", None, "Tồn cuối kỳ", None],
     [None, None, None, *["SL", "Thành tiền"] * 4], ["A1", "Ống", "cái", *_SO], ["Cộng", None, None, *_SO]],
], ids=["mot_tang_gia_tri", "ton_va_du", "nhap_trong_ky", "hai_tang_thanh_tien"])
def test_bang_cua_phan_mem_khac_doc_du_so_luong_va_tien(bang):
    r = parse_inventory_table(bang)
    [d] = r.lines
    assert r.ok and (r.period_start, r.period_end) == ("2026-07-01", "2026-07-31")
    assert [d.opening_qty, d.opening_value, d.in_qty, d.in_value, d.out_qty, d.out_value, d.closing_qty, d.closing_value] == _SO


@pytest.mark.parametrize("cuoi", ["Tồn", "Còn lại", "Dư cuối kỳ"])
def test_excel_tu_ke_chi_co_so_luong(cuoi):
    r = parse_inventory_table([["Quý 3/2026"], ["STT", "Mã", "Tên hàng", "Ngày nhập gần nhất", "Tồn đầu", "Nhập", "Xuất", cuoi], [1, "A1", "Ống", "02/07/2026", 10, 5, 3, 12]])
    [d] = r.lines
    assert r.ok and (d.opening_qty, d.in_qty, d.out_qty, d.closing_qty, d.closing_value) == (10, 5, 3, 12, None)
    assert (r.period_start, r.period_end) == ("2026-07-01", "2026-09-30")


def test_nhap_xuat_chia_nhieu_cot_thi_bao_thieu_chu_khong_lay_mot_phan():
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu kỳ", "Nhập NCC", "Nhập trả hàng", "Xuất bán", "Xuất huỷ", "Tồn cuối kỳ"], ["A1", "Ống", 10, 5, 0, 3, 0, 12]])
    assert not r.ok and any("số lượng nhập, số lượng xuất" in w and "cộng lại thành một cột" in w for w in r.warnings)


def test_qua_nua_so_dong_khong_can_thi_coi_la_lay_nham_cot():
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Tồn cuối"], *([f"A{i}", "Ống", 10, 5, 0, 3] for i in range(4))])
    assert not r.ok and any("4 trên 4 dòng" in w for w in r.warnings)


def test_tong_cong_nam_o_cot_ten_van_duoc_doi_chieu():
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Tồn cuối"], ["A1", "Ống", 10, 5, 3, 12], [None, "Tổng cộng", 10, 5, 3, 13]])
    assert not r.ok


def test_bang_khong_co_cot_ma_thi_noi_cach_sua():
    r = parse_inventory_table([_KY, ["Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Tồn cuối"], ["Ống", 10, 5, 3, 12]])
    assert not r.ok and any("thêm một cột 'Mã'" in w for w in r.warnings)


# ── Đọc nhầm mà vẫn báo ok (duyệt lại PR 405 ngày 27/12) ─────────────────────

_COT4 = ["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Tồn cuối"]


@pytest.mark.parametrize("dong_ky, ky", [
    ("Từ tháng 01/2026 đến tháng 06/2026", ("2026-01-01", "2026-06-30")),
    ("Từ tháng 1 đến tháng 6 năm 2026", ("2026-01-01", "2026-06-30")),
    ("Tháng 11/2025 - 02/2026", ("2025-11-01", "2026-02-28")),
    ("Từ quý 1 đến quý 2/2026", ("2026-01-01", "2026-06-30")),
    ("Quý 1 và quý 2/2026", (None, None)),
    ("Tháng 4, 5 và tháng 6/2026", (None, None)),
    ("Tháng 1-6/2026", (None, None)),
    ("6 tháng đầu năm 2026", (None, None)),
    ("Từ tháng 6/2026 đến tháng 1/2026", (None, None)),
    ("Tháng 13/2026", (None, None)),
    ("Tháng 6/2026. Ngày in 01/07/2026, ngày lập 02/07/2026", ("2026-06-01", "2026-06-30")),
    ("Từ ngày: 01/01/2026 Đến ngày: 30/06/2026", ("2026-01-01", "2026-06-30")),
    ("Từ đầu năm đến tháng 6/2026", (None, None)),
    ("Lũy kế đến tháng 6/2026", (None, None)),
    ("Từ tháng 1/2026 đến nay", (None, None)),
    ("Đến hết tháng 6/2026", (None, None)),
    ("Từ giữa tháng 5/2026 đến tháng 6/2026", (None, None)),
    ("Hà Nội, ngày 5 tháng 7 năm 2026", (None, None)),
    ("Từ 01/01/2026 đến tháng 6/2026", ("2026-01-01", "2026-06-30")),
    ("01/2026-06/2026", ("2026-01-01", "2026-06-30")),
    ("Từ ngày 15 tháng 3 năm 2026 đến ngày 20 tháng 3 năm 2026", ("2026-03-15", "2026-03-20")),
    ("Từ ngày 15 tháng 3 đến ngày 20 tháng 3 năm 2026", ("2026-03-15", "2026-03-20")),
    ("Từ ngày 1 đến ngày 30 tháng 6 năm 2026", ("2026-06-01", "2026-06-30")),
    ("Từ ngày 31/06/2026 đến ngày 31/07/2026", (None, None)),
    ("Tháng 6/2026. Hà Nội, ngày 5 tháng 7 năm 2026", ("2026-06-01", "2026-06-30")),
    ("Thông tư số 99/2025/TT-BTC ngày 27/10/2025. Tháng 6 năm 2026", ("2026-06-01", "2026-06-30")),
    ("Từ 01.06.2026 đến 30.06.2026", ("2026-06-01", "2026-06-30")),
    ("Từ ngày 01-06-2026 đến ngày 30-06-2026", ("2026-06-01", "2026-06-30")),
    ("Quý II/2026", ("2026-04-01", "2026-06-30")),
    ("Từ quý I đến quý IV năm 2026", ("2026-01-01", "2026-12-31")),
    ("Quý I và quý II năm 2026", (None, None)),
    ("Từ 01/06/26 đến 30/06/26", (None, None)),
    ("Từ 1.1 đến 30.6.2026", ("2026-01-01", "2026-06-30")),
    ("Từ 01-01 đến 30-06-2026", ("2026-01-01", "2026-06-30")),
    ("Từ 1.6 đến 30.6.2026", ("2026-06-01", "2026-06-30")),
    ("Từ 1.1 đến 30/6/2026", ("2026-01-01", "2026-06-30")),
    ("Từ 1 - 30/6/2026", ("2026-06-01", "2026-06-30")),
    ("Kho số 1 - Ngày 30/06/2026", (None, None)),
    ("Kho 2.1 - 30/06/2026", (None, None)),
    ("Tháng 5/2026 - 05/06/2026", (None, None)),
    ("Đến ngày 31/05/2026 - 05/06/2026", (None, None)),
    ("Kỳ 01/06/2026 - 30/06/2026", ("2026-06-01", "2026-06-30")),
    ("Từ ngày 01/06/2026 - 30/06/2026", ("2026-06-01", "2026-06-30")),
    ("Từ 15 tháng 3 đến 20 tháng 3 năm 2026", ("2026-03-15", "2026-03-20")),
    ("15 tháng 3 - 20 tháng 3 năm 2026", (None, None)),
    ("Kho 2 tháng 6/2026", (None, None)),
    ("Tồn kho vật tư, kho dầu - Tháng 6/2026", ("2026-06-01", "2026-06-30")),
    ("Số: 12/2026. Kỳ: 14/04 – 04/06/2026", (None, None)),          # số văn bản không phải tháng 12
    ("Số: 12/2026. Tháng 6/2026", ("2026-06-01", "2026-06-30")),
    ("Từ ngày 02-01-2026-01-11-2026", (None, None)),                # hai ngày viết liền, không phải ngày 2026-01-11
    ("Từ ngày 2026-06-01-2026-06-30", ("2026-06-01", "2026-06-30")),
])
def test_ky_nhieu_thang_khong_bi_doc_thanh_mot_thang(dong_ky, ky):
    r = parse_inventory_table([[dong_ky], _COT4, ["A1", "Ống", 10, 5, 3, 12]])
    assert (r.period_start, r.period_end) == ky
    assert any("khoảng thời gian" in w for w in r.warnings) is (ky[0] is None)


def test_thang_trong_ten_hang_khong_phai_ky_cua_bang():
    r = parse_inventory_table([["Bảng tồn kho"], _COT4, ["A1", "Sơn HSD tháng 12/2026", 10, 5, 3, 12]])
    assert r.ok and r.period_start is None


@pytest.mark.parametrize("la", ["Giá trị bán", "Giá trị nhập trả", "Giá trị xuất hủy", "Giá trị chuyển kho", "Đơn giá bán", "Giá trị (nghìn đồng)"])
def test_cot_tien_khac_khong_thanh_gia_tri_ton(la):
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu kỳ", "SL nhập", "SL xuất", "Tồn cuối kỳ", la], ["A1", "Ống", 10, 5, 3, 12, 450_000], ["A2", "Co", 1, 1, 1, 1, 90_000]])
    assert r.ok and all(v is None for d in r.lines for v in (d.opening_value, d.in_value, d.out_value, d.closing_value))


def test_mot_tang_gia_tri_dung_sau_tung_giai_doan():
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu", "Giá trị", "Nhập", "Giá trị", "Xuất", "Giá trị", "Tồn cuối", "Giá trị (VNĐ)"], ["A1", "Ống", *_SO]])
    [d] = r.lines
    assert r.ok and [d.opening_value, d.in_value, d.out_value, d.closing_value] == _SO[1::2]


@pytest.mark.parametrize("nhom", [("Số lượng", "Giá trị"), ("Giá trị", "Số lượng")])
@pytest.mark.parametrize("nhan_o_tren", [True, False])
def test_so_luong_gia_tri_nam_o_tang_tren(nhom, nhan_o_tren):
    nhan, trong = ["Mã hàng", "Tên hàng"], [None, None]
    so = {"Số lượng": _SO[::2], "Giá trị": _SO[1::2]}
    r = parse_inventory_table([_KY, [*(nhan if nhan_o_tren else trong), nhom[0], None, None, None, nhom[1], None, None, None],
                               [*(trong if nhan_o_tren else nhan), *["Tồn đầu", "Nhập", "Xuất", "Tồn cuối"] * 2], ["A1", "Ống", *so[nhom[0]], *so[nhom[1]]]])
    [d] = r.lines
    assert r.ok and [d.opening_qty, d.opening_value, d.in_qty, d.in_value, d.out_qty, d.out_value, d.closing_qty, d.closing_value] == _SO


def test_ba_tang_tieu_de():
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu kỳ", None, "Phát sinh trong kỳ", None, None, None, "Tồn cuối kỳ", None],
                               [None, None, None, None, "Nhập", None, "Xuất", None, None, None], [None, None, *["SL", "Giá trị"] * 4], ["A1", "Ống", *_SO]])
    [d] = r.lines
    assert r.ok and [d.opening_qty, d.opening_value, d.in_qty, d.in_value, d.out_qty, d.out_value, d.closing_qty, d.closing_value] == _SO


@pytest.mark.parametrize("tren", [[None] * 8, ["Kho A", None, None, None, "Kho B", None, None, None]])
def test_ten_tran_lap_lai_ma_so_khac_nhau_thi_tu_choi(tren):
    """Hai nhóm cột cùng ghi "Tồn đầu, Nhập, Xuất, Tồn cuối": không biết nhóm nào là số lượng hay kho nào."""
    r = parse_inventory_table([_KY, [None, None, *tren], ["Mã hàng", "Tên hàng", *["Tồn đầu", "Nhập", "Xuất", "Tồn cuối"] * 2], ["A1", "Ống", *_SO[1::2], *_SO[::2]]])
    assert not r.ok and any("mà số khác nhau" in w for w in r.warnings)


def _bang_tra(ten_nhap, tong_nhap, *, tra=3):
    """20 mã, `tra` mã đầu có 2 cái khách trả lại; cột nhập ghi 5, cộng cả trả lại mới cân."""
    dau = ["Mã hàng", "Tên hàng", "Tồn đầu", ten_nhap, "Nhập trả hàng", "Xuất", "Tồn cuối"]
    return parse_inventory_table([_KY, dau, *([f"A{i}", "Ống", 10, 7 if tong_nhap and i < tra else 5, 2 if i < tra else 0, 3, 14 if i < tra else 12] for i in range(20))])


def test_nhap_canh_nhap_tra_hang_chi_la_mot_phan_thi_tu_choi_va_neu_ten_cot():
    r = _bang_tra("Nhập", tong_nhap=False)
    assert not r.ok and any("'Nhập trả hàng'" in w and "3 dòng" in w for w in r.warnings)


@pytest.mark.parametrize("ten_nhap, tong_nhap, tra", [("Nhập", True, 3), ("Nhập trong kỳ", True, 3), ("Tổng nhập", True, 3), ("Nhập", False, 0)])
def test_cot_nhap_da_gom_phan_tra_lai_hay_khong_co_hang_tra_thi_doc_binh_thuong(ten_nhap, tong_nhap, tra):
    r = _bang_tra(ten_nhap, tong_nhap, tra=tra)
    assert r.ok and r.lines[0].in_qty == (7 if tra else 5)


@pytest.mark.parametrize("cot_la", ["Khách trả hàng", "Chuyển kho"])
def test_cot_la_nam_giua_dau_ky_va_cuoi_ky_cung_phai_kiem(cot_la):
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", cot_la, "Xuất", "Tồn cuối"], ["A1", "Ống", 10, 5, 2, 3, 14], *([f"B{i}", "Co", 10, 5, 0, 3, 12] for i in range(9))])
    assert not r.ok and any(f"'{cot_la}'" in w for w in r.warnings)


def test_so_ghi_sai_that_khong_bi_do_oan_cho_cot_khac():
    """Một dòng không cân vì sổ sai; "Giá vốn" có số ở mọi dòng nên không phải nguyên nhân. Để audit_inventory báo."""
    r = parse_inventory_table([_KY, ["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Giá vốn", "Xuất", "Tồn cuối"], ["A1", "Ống", 10, 5, 900, 3, 99], *([f"B{i}", "Co", 10, 5, 900, 3, 12] for i in range(9))])
    assert r.ok


def test_gia_tri_nhap_tra_canh_gia_tri_nhap():
    dau = ["Mã hàng", "Tên hàng", "Tồn đầu", "Giá trị tồn đầu", "Nhập", "Giá trị nhập", "Giá trị nhập trả", "Xuất", "Giá trị xuất", "Tồn cuối", "Giá trị tồn cuối"]
    r = parse_inventory_table([_KY, dau, ["A1", "Ống", 10, 1_000_000, 5, 500_000, 200_000, 3, 300_000, 12, 1_400_000]])
    assert not r.ok and any("'Giá trị nhập trả'" in w for w in r.warnings)


def test_ma_hang_thang_ma_nhom_dung_truoc():
    r = parse_inventory_table([_KY, ["Mã", "Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Tồn cuối"], ["N1", "A1", "Ống", 10, 5, 3, 12], ["N1", "A2", "Co", 10, 5, 3, 12]])
    assert r.ok and [d.code for d in r.lines] == ["A1", "A2"]


def test_ky_ghi_o_hai_dong():
    r = parse_inventory_table([["Từ ngày: 01/01/2026"], ["Đến ngày: 30/06/2026"], _COT4, ["A1", "Ống", 10, 5, 3, 12]])
    assert (r.period_start, r.period_end) == ("2026-01-01", "2026-06-30")


@pytest.mark.parametrize("tieu_de, dong, cot", [
    ([["Mã hàng", "Tên hàng", "Tồn đầu", "Nhập", "Xuất", "Giá vốn xuất", "Tồn cuối"]], ["A1", "Ống", 10, 5, 3, 300_000, 12], "Giá vốn xuất"),
    ([["Mã hàng", "Tên hàng", "Tồn đầu kỳ", None, "Nhập", None, "Xuất", None, "Tồn cuối kỳ", None], ["", ""] + ["SL", "TT"] * 4], ["A1", "Ống", 10, 100, 5, 50, 3, 30, 12, 120], "TT"),
], ids=["gia_von_xuat", "tt"])
def test_cot_tien_khong_hieu_thi_de_trong_va_noi_ra(tieu_de, dong, cot):
    r = parse_inventory_table([_KY, *tieu_de, dong])
    [cau] = [w for w in r.warnings if "Cột máy chưa hiểu" in w]
    assert cot in cau and "giá trị xuất" in cau and r.lines[0].out_value is None


def test_bang_chi_co_so_luong_thi_khong_nhac_cot_tien():
    r = parse_inventory_table([_KY, ["TT", *_COT4], [1, "A1", "Ống", 10, 5, 3, 12]])
    assert r.ok and not r.warnings


@pytest.mark.parametrize("chu", ["6/2026 ", "tháng 6 ", "tháng 6/2026 đến ", "từ ngày ", "1/6/2026 - ", "ngày 5 tháng 7 ", "quý ", "99/2025/tt-", "1-", "- "])
def test_o_dai_day_moc_thoi_gian_khong_giu_may_lau(chu):
    """Tệp 5 KB có một ô lặp "6/2026" từng giữ một luồng của Brain 15 giây."""
    dau = time.process_time()
    parse_inventory_table([[chu * (32_000 // len(chu))] * 4, _COT4, ["A1", "Ống", 10, 5, 3, 12]])
    assert time.process_time() - dau < 5


def test_ngay_thong_tu_o_dong_tren_khong_thanh_ngay_dau_ky():
    r = parse_inventory_table([["Mẫu theo Thông tư số 99/2025/TT-BTC ngày 27/10/2025"], ["Đến ngày 30/06/2026"], _COT4, ["A1", "Ống", 10, 5, 3, 12]])
    assert r.period_start is None and any("khoảng thời gian" in w for w in r.warnings)
