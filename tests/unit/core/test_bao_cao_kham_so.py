"""
Báo cáo khám sổ gộp các phép soát. Đáp án lấy từ chính dữ liệu gieo của `sample_data` (tính độc lập với module),
và phần quan trọng nhất: thiếu dữ liệu thì ghi "chưa biết"/"chưa kiểm", không ghi 0.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from offline_training import lap_bao_cao_kham_so as cli
from sample_data import make_sample_data as mau
from src.api.main import app
from src.core import metrics
from src.core.bao_cao_kham_so import TOI_DA_PHAT_HIEN, lap_bao_cao
from src.core.inventory import InventoryLine
from src.core.inventory_import import ParseResult, parse_inventory_table
from src.core.partner_import import KHACH_HANG, NHA_CUNG_CAP, KhoanNo, Partner
from src.core.vat_catalog import SanPham

docx = pytest.importorskip("docx")

NGAY = dt.date(2026, 12, 8)
# Đáp án: giá trị tồn của đúng hai mã gieo "đứng im" và "bán chậm".
TIEN_DONG = round(sum(d.ck_value() for d in mau.DONG if set(d.loi_gieo) & {"dead_stock", "slow_moving"}))


def _doi_tac(vai):
    return [Partner(code=p.code, name=p.name, balance=p.balance, tax_id=p.tax_id, role=vai) for p in mau.DOI_TAC[vai]]


def _chu(vnd: int) -> str:
    return f"{vnd:,}".replace(",", ".") + " đ"


def _chu_docx(noi_dung: bytes) -> str:
    d = docx.Document(BytesIO(noi_dung))
    o = [c.text for t in d.tables for r in t.rows for c in r.cells]
    return "\n".join([p.text for p in d.paragraphs] + o)


def test_du_lieu_mau_cho_dung_cac_tong():
    kq = lap_bao_cao(
        ngay=NGAY,
        ton_kho=parse_inventory_table(mau.bang(mau.KY_DEN_SAU, mau.DONG_BAN_SAU)),
        ton_kho_truoc=parse_inventory_table(mau.bang()),
        khach_hang=_doi_tac(KHACH_HANG),
        nha_cung_cap=_doi_tac(NHA_CUNG_CAP),
    )
    tt = kq["tom_tat"]
    dong_sau = {d.code: d for d in mau.DONG_BAN_SAU}
    dung = round(sum(dong_sau[d.code].ck_value() for d in mau.DONG if set(d.loi_gieo) & {"dead_stock", "slow_moving"}))
    # Bảng mẫu có một dòng không tự cân (DN-BR-18): máy không soát được mã đó, nên tổng phải tự nói là chưa đủ.
    assert tt["tien_dong_trong_kho"] == dung and "tien_dong_trong_kho" in tt["mot_phan"] and "Chưa kiểm được" in kq["html"]
    assert tt["phai_thu"] == round(sum(p.balance for p in mau.DOI_TAC[KHACH_HANG] if p.balance > 0))
    assert tt["phai_tra"] == round(sum(p.balance for p in mau.DOI_TAC[NHA_CUNG_CAP] if p.balance > 0))
    assert tt["no_qua_han"] is None
    chu = _chu_docx(kq["noi_dung"])
    for ban in (kq["html"], chu):
        assert _chu(dung) in ban and _chu(tt["phai_thu"]) in ban
        assert "Chứng từ bị sửa sau khi đã xuất báo cáo" in ban
        for ma in mau.LOI_HOI_TO:
            assert ma in ban


def test_thieu_du_lieu_khong_thanh_0():
    kq = lap_bao_cao(ngay=NGAY, khach_hang=[Partner(code="K1", name="Khách chưa rõ số dư", balance=None, role=KHACH_HANG)])
    tt = kq["tom_tat"]
    assert tt["phai_thu"] is None and tt["phai_tra"] is None
    assert tt["ton_kho_cuoi_ky"] is None and tt["tien_dong_trong_kho"] is None
    assert "0 đ" not in kq["html"]
    assert any(x.startswith("Sổ kho:") for x in kq["chua_kiem"])
    assert any(x.startswith("Thuế suất:") for x in kq["chua_kiem"])


def test_ky_ngan_khong_noi_khong_co_tien_dong():
    dong = InventoryLine(code="A", name="Nhớt", unit="can", opening_qty=5, opening_value=500_000, closing_qty=5, closing_value=500_000)
    kq = lap_bao_cao(ngay=NGAY, ton_kho=ParseResult(lines=[dong], period_start="2026-11-01", period_end="2026-11-30"))
    assert kq["tom_tat"]["tien_dong_trong_kho"] is None
    assert any("cần ít nhất 90 ngày" in x for x in kq["chua_kiem"])
    assert "Không mã nào đứng im" not in kq["html"]


def test_hang_dung_im_thieu_gia_tri_thi_noi_la_chua_biet():
    dong = InventoryLine(code="A", name="Nhớt", unit="can", opening_qty=5, closing_qty=5, closing_value=None)
    kq = lap_bao_cao(ngay=NGAY, ton_kho=ParseResult(lines=[dong], period_start="2026-01-01", period_end="2026-06-30"))
    assert kq["tom_tat"]["tien_dong_trong_kho"] is None
    assert kq["tom_tat"]["ton_kho_cuoi_ky"] is None


def test_bang_thue_het_hieu_luc_thi_khong_soat():
    hang = [SanPham(code="D1", name="Dầu động cơ 15W40")]
    con = lap_bao_cao(ngay=dt.date(2026, 12, 31), hang_hoa=hang)
    het = lap_bao_cao(ngay=dt.date(2027, 1, 1), hang_hoa=hang)
    assert "Thuế suất trong danh mục" in con["html"]
    assert "Thuế suất trong danh mục" not in het["html"]
    assert any("hiệu lực đến 2026-12-31" in x for x in het["chua_kiem"])


def test_ten_tu_tep_khach_duoc_escape():
    ten = '<script>alert(1)</script>\x01'
    kq = lap_bao_cao(ngay=NGAY, ten_cong_ty=ten, khach_hang=[Partner(code="K1", name=ten, balance=-5, role=KHACH_HANG)])
    assert "<script>" not in kq["html"] and "&lt;script&gt;" in kq["html"]
    assert "<script>" in _chu_docx(kq["noi_dung"])      # Word giữ chữ, bỏ ký tự điều khiển, không nổ


@pytest.mark.parametrize("doi_so", [
    {},
    {"ton_kho": ParseResult()},
    {"ton_kho_truoc": ParseResult(lines=[InventoryLine(code="A")])},
])
def test_khong_du_du_lieu_thi_tu_choi(doi_so):
    with pytest.raises(ValueError):
        lap_bao_cao(ngay=NGAY, **doi_so)


def test_route_tra_html_va_docx_cung_so():
    kho = parse_inventory_table(mau.bang())
    khoa = ("code", "name", "unit", "opening_qty", "opening_value", "in_qty", "in_value", "out_qty", "out_value", "closing_qty", "closing_value")
    than = {"inventory": {"lines": [{k: getattr(d, k) for k in khoa} for d in kho.lines], "warehouse": kho.warehouse,
                          "period_start": kho.period_start, "period_end": kho.period_end},
            "report_date": "2026-12-08"}
    with TestClient(app) as client:
        r = client.post("/tools/health-report", json=than)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["tom_tat"]["tien_dong_trong_kho"] == TIEN_DONG
        assert _chu(TIEN_DONG) in j["html"] and _chu(TIEN_DONG) in _chu_docx(base64.b64decode(j["docx_base64"]))
        assert client.post("/tools/health-report", json={}).status_code == 422
        assert client.post("/tools/health-report", json={**than, "la": 1}).status_code == 422


def test_cli_ghi_ngoai_repo_va_tu_choi_ghi_trong_repo(tmp_path, capsys):
    tep = mau.ghi_xlsx(tmp_path / "nxt.xlsx")
    assert cli.main(["--ton-kho", str(tep), "--ra", str(tmp_path / "ra")]) == 0
    assert len(list((tmp_path / "ra").iterdir())) == 2
    assert "DN-CAT-20" not in capsys.readouterr().out      # màn hình chỉ có số đếm
    with pytest.raises(SystemExit):
        cli.main(["--ton-kho", str(tep), "--ra", str(cli.GOC_REPO / "ket_qua")])
    assert not (cli.GOC_REPO / "ket_qua").exists()


def test_so_thieu_hoac_dem_trung_phai_mang_nhan():
    khach = [Partner(code="K1", balance=1_000_000, role=KHACH_HANG), Partner(code="K2", balance=None, role=KHACH_HANG)]
    ncc = [Partner(code="N1", balance=1_000_000, role=NHA_CUNG_CAP)] * 2
    kho = [InventoryLine(code="A", closing_qty=1, closing_value=1_000), InventoryLine(code="B", closing_qty=1, closing_value=None)]
    kq = lap_bao_cao(ngay=NGAY, khach_hang=khach, nha_cung_cap=ncc, ton_kho=ParseResult(lines=kho))
    assert {"phai_thu", "phai_tra", "ton_kho_cuoi_ky"} <= set(kq["tom_tat"]["mot_phan"])
    assert "1.000.000 đ (chưa chắc" in kq["html"]
    assert any("xuất hiện nhiều lần" in x for x in kq["chua_kiem"])


def test_gia_tri_am_khong_tru_bot_tien_dong():
    dong = [InventoryLine(code=m, opening_qty=5, opening_value=v, closing_qty=5, closing_value=v) for m, v in (("A", 5_000_000), ("B", -4_000_000))]
    kq = lap_bao_cao(ngay=NGAY, ton_kho=ParseResult(lines=dong, period_start="2026-01-01", period_end="2026-06-30"))
    assert kq["tom_tat"]["tien_dong_trong_kho"] == 5_000_000
    assert "tien_dong_trong_kho" in kq["tom_tat"]["mot_phan"]


def test_ban_cu_rong_khong_sinh_loi_buoc_toi():
    kho = parse_inventory_table(mau.bang())
    rong = ParseResult(warehouse=kho.warehouse, period_start=kho.period_start, period_end="2026-03-31")
    kq = lap_bao_cao(ngay=NGAY, ton_kho=kho, ton_kho_truoc=rong)
    assert "Chứng từ bị sửa sau khi đã xuất báo cáo" not in kq["html"]
    assert any("không có dòng hàng nào" in x for x in kq["chua_kiem"])


def test_cat_bot_phat_hien_thi_noi_dung_muc_do():
    khach = [Partner(code=f"K{i}", balance=-1000, role=KHACH_HANG) for i in range(TOI_DA_PHAT_HIEN + 3)]
    html = lap_bao_cao(ngay=NGAY, khach_hang=khach)["html"]
    assert "phát hiện không in ở đây: " in html and "nhẹ hơn" not in html


def test_so_qua_lon_tra_422_khong_500():
    than = {"customers": [{"code": "K1", "balance": 1e308}, {"code": "K2", "balance": 1e308}]}
    with TestClient(app) as client:
        assert client.post("/tools/health-report", json=than).status_code == 422


def test_cli_bo_danh_muc_thieu_cot_thue(tmp_path, capsys):
    from openpyxl import Workbook

    wb = Workbook()
    for dong in (["Mã", "Tên"], ["B1", "Bia lon"]):
        wb.active.append(dong)
    wb.save(tmp_path / "hh.xlsx")
    assert cli.main(["--ton-kho", str(mau.ghi_xlsx(tmp_path / "nxt.xlsx")), "--hang-hoa", str(tmp_path / "hh.xlsx"),
                     "--ra", str(tmp_path / "ra")]) == 0
    html = next((tmp_path / "ra").glob("*.html")).read_text(encoding="utf-8")
    assert "Thuế suất trong danh mục" not in html and "không có cột giảm thuế GTGT" in html
    assert "Tệp không dùng được: 1." in capsys.readouterr().out


def test_route_danh_muc_khong_co_co_thue_va_ma_lap_khac_hoa_thuong():
    than = {"products": [{"code": "D1", "name": "Dầu động cơ 15W40"}],
            "customers": [{"code": "K1", "balance": 5}, {"code": "k1 ", "balance": 5}], "report_date": "2026-12-08"}
    with TestClient(app) as client:
        j = client.post("/tools/health-report", json=than).json()
        assert "Thuế suất trong danh mục" not in j["html"]
        assert [x for x in j["chua_kiem"] if x.startswith("Thuế suất")] == [
            "Thuế suất: danh mục gửi lên không có cờ giảm thuế GTGT nên không đối chiếu."]
        assert "phai_thu" in j["tom_tat"]["mot_phan"]
        than["products"][0]["vat_flag"] = ""
        assert "Thuế suất trong danh mục" in client.post("/tools/health-report", json=than).json()["html"]


def test_cli_tep_khong_doc_duoc_thi_ghi_bo_cuc_da_che(tmp_path, capsys):
    from openpyxl import Workbook

    wb = Workbook()
    for dong in (["Mã hàng", "Cột lạ Khách Bí Mật", "Giá trị"], ["SP-BIMAT", "Khách Bí Mật", 987654321]):
        wb.active.append(dong)
    wb.save(tmp_path / "la.xlsx")
    assert cli.main(["--ton-kho", str(tmp_path / "la.xlsx"), "--ra", str(tmp_path / "ra")]) == 1
    van = (tmp_path / "ra" / "bo_cuc_tep_khong_doc.txt").read_text(encoding="utf-8")
    assert "Loại: tồn kho" in van and "mã hàng" in van
    man_hinh = van + capsys.readouterr().out
    assert not any(x in man_hinh for x in ("BIMAT", "Bí Mật", "bí mật", "987654321", "la.xlsx"))


def test_tien_dang_ket_cong_hai_phan_va_khong_bien_thieu_thanh_0():
    chi_kho = lap_bao_cao(ngay=NGAY, ton_kho=parse_inventory_table(mau.bang()))["tom_tat"]
    assert chi_kho["tien_dang_ket"] == chi_kho["tien_dong_trong_kho"] and "tien_dang_ket" in chi_kho["mot_phan"]
    khoan = [KhoanNo(code="K", name="K", invoice="1", invoice_date=dt.date(2026, 1, 1), due_date=dt.date(2026, 2, 1), remaining=700)]
    tu_can = [d for d in mau.DONG if "balance_mismatch" not in d.loi_gieo]          # dòng không tự cân thì tổng nào cũng là một phần
    ca_hai = lap_bao_cao(ngay=NGAY, ton_kho=parse_inventory_table(mau.bang(dong=tu_can)), hoa_don_no=khoan)
    tt = ca_hai["tom_tat"]
    assert tt["tien_dang_ket"] == tt["tien_dong_trong_kho"] + 700 and "tien_dang_ket" not in tt["mot_phan"]
    assert "Tiền đang kẹt" in ca_hai["html"]


def test_cli_dem_mot_luot_va_co_khong_dem(tmp_path):
    kho = tmp_path / "nxt.xlsx"
    import openpyxl

    wb = openpyxl.Workbook()
    for dong in mau.bang():
        wb.active.append(list(dong))
    wb.save(kho)
    nhat_ky = Path(metrics.METRICS_PATH).with_name("su_dung_cong_cu.jsonl")
    assert cli.main(["--ton-kho", str(kho), "--ra", str(tmp_path / "ra"), "--khong-dem"]) == 0
    assert not nhat_ky.exists()
    assert cli.main(["--ton-kho", str(kho), "--ra", str(tmp_path / "ra")]) == 0
    muc = json.loads(nhat_ky.read_text(encoding="utf-8"))
    assert muc["duong_dan"] == "/tools/health-report" and muc["so_phat_hien"] > 0 and muc["soat_thieu"] == 1
