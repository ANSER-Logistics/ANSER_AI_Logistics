"""
Tuổi nợ theo hoá đơn. Ví dụ nghiệm thu: nợ 12 triệu ngày 01/11, được nợ 30 ngày, trả 5 triệu thì hạn 01/12,
còn 7 triệu, ngày 04/12 là quá 3 ngày; thiếu số tiền là "chưa rõ"; trả thừa thì phần dư nằm riêng.
"""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from offline_training import lap_bao_cao_kham_so as cli
from src.api.main import app
from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.partner_import import KhoanNo, Partner, parse_invoice_table
from src.core.receivables import CHUA_RO_HAN, tuoi_no

NGAY = dt.date(2026, 12, 4)


def _khoan(**kw):
    goc = {"code": "K1", "invoice": "HD1", "invoice_date": dt.date(2026, 11, 1), "term_days": 30, "amount": 12_000_000, "paid": 5_000_000}
    return KhoanNo(**{**goc, **kw})


def test_vi_du_nghiem_thu():
    kq = tuoi_no([_khoan()], NGAY)
    assert kq["con_no"] == kq["qua_han"] == 7_000_000 and kq["day_du"]
    q = kq["chi_tiet_qua_han"][0]
    assert q["han"] == dt.date(2026, 12, 1) and q["tre"] == 3
    assert kq["nhom"]["quá 1–30 ngày"] == {"so_khoan": 1, "tien": 7_000_000}


@pytest.mark.parametrize("tre,nhom", [(-1, "chưa đến hạn"), (0, "đến hạn hôm nay"), (1, "quá 1–30 ngày"), (30, "quá 1–30 ngày"),
                                      (31, "quá 31–60 ngày"), (61, "quá 61–90 ngày"), (90, "quá 61–90 ngày"), (91, "quá trên 90 ngày")])
def test_bien_cac_nhom(tre, nhom):
    kq = tuoi_no([_khoan(due_date=NGAY - dt.timedelta(days=tre))], NGAY)
    assert kq["nhom"][nhom]["so_khoan"] == 1


def test_thieu_so_tien_hay_han_khong_thanh_0():
    thieu_tien = tuoi_no([_khoan(paid=None)], NGAY)
    assert thieu_tien["con_no"] is None and thieu_tien["qua_han"] is None and thieu_tien["chua_ro_so_tien"] == 1
    thieu_han = tuoi_no([_khoan(term_days=None)], NGAY)
    assert thieu_han["qua_han"] is None and thieu_han["nhom"][CHUA_RO_HAN]["tien"] == 7_000_000
    mot_chua_den_han_mot_mu = tuoi_no([_khoan(due_date=dt.date(2026, 12, 30)), _khoan(invoice="HD2", term_days=None)], NGAY)
    assert mot_chua_den_han_mot_mu["qua_han"] is None


def test_tra_thua_nam_rieng_va_hoa_don_lap_bi_danh_dau():
    kq = tuoi_no([_khoan(), _khoan(invoice="HD2", paid=13_000_000)], NGAY)
    assert kq["du_chua_can_tru"] == 1_000_000 and kq["con_no"] == 7_000_000
    assert not tuoi_no([_khoan(), _khoan(invoice=" hd1 ")], NGAY)["day_du"]
    assert not tuoi_no([_khoan(remaining=9_000_000)], NGAY)["day_du"]


def test_doc_bang_va_tu_choi_bang_nhom_theo_khach():
    tieu_de = ["Mã khách hàng", "Tên khách hàng", "Số hóa đơn", "Ngày hóa đơn", "Hạn thanh toán", "Còn phải thu"]
    kq = parse_invoice_table([["SỔ CÔNG NỢ"], tieu_de, ["K1", "Garage Mẫu", "001", "01/11/2026", "01/12/2026", "7.000.000"],
                              ["K1", "Garage Mẫu", "002", "không rõ", "", ""], ["Tổng cộng", "", "", "", "", "7.000.000"]])
    assert kq.ok and [k.remaining for k in kq.invoices] == [7_000_000, None]
    assert kq.invoices[0].due_date == dt.date(2026, 12, 1)
    assert any("ô ngày không đọc được" in w for w in kq.warnings)
    nhom = parse_invoice_table([tieu_de, ["K1", "Garage Mẫu", "", "", "", ""], ["", "", "001", "01/11/2026", "", "7.000.000"]])
    assert not nhom.ok and nhom.checks["thieu_doi_tac"] == 1
    assert not parse_invoice_table([["Mã khách hàng", "Tên khách hàng", "Giá trị"], ["K1", "A", 5]]).ok


def test_vao_bao_cao_qua_route_va_cli(tmp_path):
    with TestClient(app) as client:
        r = client.post("/tools/health-report", json={"report_date": "2026-12-04", "invoices": [
            {"code": "K1", "invoice": "HD1", "invoice_date": "2026-11-01", "term_days": 30, "amount": 12000000, "paid": 5000000}]})
        assert r.status_code == 200, r.text
        assert r.json()["tom_tat"]["no_qua_han"] == 7_000_000 and "Tuổi nợ phải thu" in r.json()["html"]
    from openpyxl import Workbook

    wb = Workbook()
    for dong in (["Mã khách hàng", "Hạn thanh toán", "Còn phải thu"], ["K1", "01/01/2020", 1000]):  # bảng tối thiểu
        wb.active.append(dong)
    wb.save(tmp_path / "hd.xlsx")
    assert cli.main(["--cong-no-chi-tiet", str(tmp_path / "hd.xlsx"), "--ra", str(tmp_path / "ra")]) == 0
    assert "quá trên 90 ngày" in next((tmp_path / "ra").glob("*.html")).read_text(encoding="utf-8")


def test_khong_co_bang_chi_tiet_thi_noi_chua_kiem():
    kq = lap_bao_cao(ngay=NGAY, hoa_don_no=[], khach_hang=[Partner(code="K1", balance=5)])
    assert kq["tom_tat"]["no_qua_han"] is None and any(x.startswith("Tuổi nợ:") for x in kq["chua_kiem"])


_TIEU_DE = ["Mã khách hàng", "Tên khách hàng", "Số hóa đơn", "Hạn thanh toán", "Còn phải thu"]


def test_ten_khach_bat_dau_bang_cong_tong_khong_bi_coi_la_dong_cong():
    ten = ["Công ty TNHH Mẫu", "Tổng công ty Xây dựng Mẫu", "Cộng đồng Mẫu", "Hộ kinh doanh Mẫu"]
    dong = [[f"KH{i}", t, f"00{i}", "01/11/2026", 1_000_000] for i, t in enumerate(ten)]
    dong.append(["TONGHOP", "Công ty CP Mẫu", "009", "01/11/2026", 1_000_000])
    kq = parse_invoice_table([_TIEU_DE, *dong, ["", "Tổng cộng", "", "", 5_000_000], ["Cộng", "", "", "", 5_000_000]])
    assert kq.ok and len(kq.invoices) == 5
    assert "Bỏ qua 2 dòng cộng." in kq.warnings


@pytest.mark.parametrize("dong_la", [["KH1", "Công ty Mẫu", "", "", 1000], ["KH1", "Số dư đầu kỳ", "", "", 1000]])
def test_dong_tien_khong_co_chung_tu_thi_tu_choi_ca_bang(dong_la):
    kq = parse_invoice_table([_TIEU_DE, ["KH1", "Công ty Mẫu", "001", "01/11/2026", 1000], dong_la])
    assert not kq.ok and kq.checks["thieu_chung_tu"] == 1


def test_cot_con_phai_thu_khong_bi_nhan_la_gia_tri():
    kq = parse_invoice_table([["Mã KH", "Tên KH", "Số hóa đơn", "Hạn thanh toán", "Số tiền còn phải thu", "Số tiền", "Số tiền đã thu"],
                              ["K1", "A", "1", "01/11/2026", 300, 1000, 700]])
    k = kq.invoices[0]
    assert (k.remaining, k.amount, k.paid) == (300, 1000, 700)
    assert not parse_invoice_table([["Mã KH", "Số hóa đơn", "Giá trị đã xuất", "Đã thu"], ["K1", "1", 5, 1]]).ok


def test_dau_phay_ngan_nghin_khong_doan():
    kq = parse_invoice_table([_TIEU_DE, ["K1", "A", "1", "01/11/2026", "500,000"], ["K1", "A", "2", "01/11/2026", "12,5"]])
    assert [k.remaining for k in kq.invoices] == [None, 12.5]
    assert any("ô tiền không đọc chắc được" in w for w in kq.warnings)
    assert not parse_invoice_table([["Mã khách hàng", "Còn phải thu"], ["K1", 5]]).ok      # danh sách số dư, không phải công nợ chi tiết


def test_route_tu_choi_so_tien_phi_ly():
    with TestClient(app) as client:
        assert client.post("/tools/health-report", json={"invoices": [{"code": "K1", "remaining": 1e308}]}).status_code == 422


@pytest.mark.parametrize("ten", ["Tổng công ty Mẫu", "Cổng nhôm đúc Mẫu"])
def test_ten_giong_nhan_cong_ma_thieu_chung_tu_thi_tu_choi_chu_khong_bo(ten):
    kq = parse_invoice_table([_TIEU_DE, ["K1", "A", "1", "01/11/2026", 100], ["K2", ten, "", "", 900]])
    assert not kq.ok and kq.checks["thieu_chung_tu"] == 1


def test_chu_cong_o_cot_so_hoa_don_la_dong_cong():
    kq = parse_invoice_table([_TIEU_DE, ["K1", "A", "1", "01/11/2026", 300], ["K1", "A", "Cộng", "", 300],
                              ["K1", "Cộng nhóm: K1", "", "", 300], ["", "Tổng cộng (1 khách)", "", "", 300]])
    assert kq.ok and [k.remaining for k in kq.invoices] == [300]
    assert "Bỏ qua 3 dòng cộng." in kq.warnings


def test_cot_dem_ngay_khong_bi_nhan_la_tien():
    kq = parse_invoice_table([["Mã KH", "Số hóa đơn", "Hạn thanh toán", "Còn lại (ngày)", "Số tiền", "Đã thu"],
                              ["K1", "1", "01/11/2026", 5, 1000, 0]])
    k = kq.invoices[0]
    assert (k.remaining, k.amount, k.paid) == (None, 1000, 0)


@pytest.mark.parametrize("dong", [["", "Tổng cộng", "", "31/01/2026", 500], ["Tổng cộng", "", "1", "", 500],
                                  ["Cộng", "", "", "31/01/2026", 500]])
def test_dong_cong_co_ngay_hay_so_dem_khong_thanh_hoa_don(dong):
    kq = parse_invoice_table([_TIEU_DE, ["K1", "A", "1", "01/11/2026", 500], dong])
    assert kq.ok and [k.remaining for k in kq.invoices] == [500]
    assert "Bỏ qua 1 dòng cộng." in kq.warnings


def test_khach_ten_cong_tong_co_chung_tu_van_la_hoa_don():
    kq = parse_invoice_table([_TIEU_DE, ["CONG", "Công", "1", "01/11/2026", 5], ["TONG", "Tống", "2", "01/11/2026", 6]])
    assert kq.ok and [k.remaining for k in kq.invoices] == [5, 6]


def test_cot_so_ngay_duoc_no_van_tinh_ra_han():
    kq = parse_invoice_table([["Mã KH", "Ngày hóa đơn", "Số ngày được nợ", "Còn phải thu"], ["K1", "01/01/2026", 30, 500]])
    assert kq.invoices[0].term_days == 30
