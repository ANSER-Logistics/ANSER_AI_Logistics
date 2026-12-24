"""
Báo cáo khám sổ gộp các phép soát. Đáp án lấy từ chính dữ liệu gieo của `sample_data` (tính độc lập với module),
và phần quan trọng nhất: thiếu dữ liệu thì ghi "chưa biết"/"chưa kiểm", không ghi 0.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
from html import escape as html_escape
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
from src.core.kiem_ke import TEN_COT_DEM, tu_cac_dong
from src.core.partner_import import KHACH_HANG, NHA_CUNG_CAP, KhoanNo, Partner
from src.core.vat_catalog import SanPham

docx = pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")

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
    assert tt["tien_dong_trong_kho"] == dung and "tien_dong_trong_kho" in tt["mot_phan"]
    assert "Chưa kiểm được" in kq["html"]
    assert tt["phai_thu"] == round(sum(p.balance for p in mau.DOI_TAC[KHACH_HANG] if p.balance > 0))
    assert tt["phai_tra"] == round(sum(p.balance for p in mau.DOI_TAC[NHA_CUNG_CAP] if p.balance > 0))
    assert tt["no_qua_han"] is None
    chu = _chu_docx(kq["noi_dung"])
    for ban in (kq["html"], chu):
        assert _chu(dung) in ban and _chu(tt["phai_thu"]) in ban
        assert "Số cũ đã đổi giữa hai lần xuất" in ban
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


@pytest.mark.parametrize("dem", [[], [{"code": "NX08", "quantity": 45}, {"code": "B1", "quantity": 9}]])
def test_route_ma_o_hai_kho_va_ten_co_ky_tu_dieu_khien_van_tra_bao_cao(dem):
    dong = [{"code": c, "name": t, "unit": "chai", "closing_qty": q, "closing_value": q * 1000}
            for c, t, q in (("NX08", "Nhớt\x0b xe số", 30), ("NX08", "Nhớt xe số", 20), ("B1", "Bugi", 10))]
    with TestClient(app) as client:
        r = client.post("/tools/health-report", json={"inventory": {"lines": dong}, "stock_count": dem})
    assert r.status_code == 200, r.text
    assert r.json()["phieu_dem_base64"] or dem
    if dem:
        assert "30 + 20 = 50, đếm được 45" in r.json()["html"]


def test_cli_ghi_ngoai_repo_va_tu_choi_ghi_trong_repo(tmp_path, capsys):
    tep = mau.ghi_xlsx(tmp_path / "nxt.xlsx")
    assert cli.main(["--ton-kho", str(tep), "--ra", str(tmp_path / "ra")]) == 0
    assert sorted(t.name.split("_2")[0] + t.suffix if t.stem.startswith("kham_so") else t.name for t in (tmp_path / "ra").iterdir()) == [
        "kham_so.docx", "kham_so.html", "phieu_dem_1.xlsx", "tin_nhan_ke_toan.txt"]
    assert "DN-CAT-20" not in capsys.readouterr().out      # màn hình chỉ có số đếm
    with pytest.raises(SystemExit):
        cli.main(["--ton-kho", str(tep), "--ra", str(cli.GOC_REPO / "ket_qua")])
    assert not (cli.GOC_REPO / "ket_qua").exists()


def test_cli_xem_danh_muc_chi_ghi_mot_tep_va_khong_lap_bao_cao(tmp_path, capsys):
    tep = mau.ghi_xlsx(tmp_path / "nxt.xlsx")
    assert cli.main(["--ton-kho", str(tep), "--ra", str(tmp_path / "ra"), "--xem-danh-muc"]) == 0
    assert [t.name for t in (tmp_path / "ra").iterdir()] == ["xem_danh_muc.txt"]
    assert (tmp_path / "ra" / "xem_danh_muc.txt").read_text(encoding="utf-8").strip()
    assert "DN-CAT-20" not in capsys.readouterr().out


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
    assert "Số cũ đã đổi giữa hai lần xuất" not in kq["html"]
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


def test_khong_cong_ton_kho_voi_cong_no_thanh_mot_so():
    """Tồn kho theo giá vốn, công nợ theo giá bán có thuế: cộng lại ra một số không có nghĩa."""
    khoan = [KhoanNo(code="K", name="K", invoice="1", invoice_date=dt.date(2026, 1, 1), due_date=dt.date(2026, 2, 1), remaining=700)]
    kq = lap_bao_cao(ngay=NGAY, ton_kho=parse_inventory_table(mau.bang()), hoa_don_no=khoan)
    assert kq["tom_tat"]["no_qua_han"] == 700
    assert "tien_dang_ket" not in kq["tom_tat"] and "Tiền đang kẹt" not in kq["html"]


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


# ---------------------------------------------------------------------------
# Màn đầu là việc cần hỏi, và số đếm kho
# ---------------------------------------------------------------------------

def _hai_co_chai(**them):
    def d(ma, ten, gia):
        return InventoryLine(code=ma, name=ten, unit="chai", opening_qty=80, opening_value=80 * gia, out_qty=30, out_value=30 * gia, closing_qty=50, closing_value=50 * gia)
    return ParseResult(lines=[d("NX08", "Nhớt mẫu 4T 20W40 chai 0,8L", 80_000), d("NX10", "Nhớt mẫu 4T 20W40 chai 1L", 95_000)], period_start="2026-01-01", period_end="2026-06-30", **them)


def test_man_dau_co_viec_so_mot_bao_nhieu_tien_hoi_ai_hoi_cau_gi():
    kq = lap_bao_cao(ngay=NGAY, ton_kho=_hai_co_chai(), kiem_ke=tu_cac_dong([("NX08", "", "chai", 38), ("NX10", "", "chai", 62)], dt.date(2026, 6, 30)))
    [v] = kq["viec"]
    dau = kq["html"][: kq["html"].index(html_escape(v["cau_hoi"])) + len(v["cau_hoi"]) + 100]
    assert "Nhớt mẫu 4T 20W40 chai 0,8L" in dau and "960.000" in dau and "kế toán" in dau
    assert v["cau_hoi"] in kq["tin_nhan_ke_toan"] and v["cau_hoi"] in _chu_docx(kq["noi_dung"])
    assert not re.search(r"\b(nham_ma|so_can_sua|closing_qty|kind)\b", re.sub(r"<style.*?</style>", "", kq["html"], flags=re.S))


def test_so_sach_dung_thi_noi_ro_khong_co_viec_va_khong_co_tin_nhan():
    kq = lap_bao_cao(ngay=NGAY, ton_kho=_hai_co_chai())
    assert not [v for v in kq["viec"] if v["nhom"] != "tin_kinh_doanh"] and not kq["tin_nhan_ke_toan"]


def test_route_nhan_so_dem_o_trong_la_chua_dem():
    than = {"inventory": {"lines": [{k: v for k, v in vars(d).items() if v is not None} for d in _hai_co_chai().lines], "period_start": "2026-01-01", "period_end": "2026-06-30"},
            "stock_count": [{"code": "NX08", "quantity": 38}, {"code": "NX10", "quantity": None}], "stock_count_date": "2026-06-30", "report_date": "2026-12-08"}
    with TestClient(app) as client:
        j = client.post("/tools/health-report", json=than).json()
        assert "sổ ghi 50, đếm được 38" in j["html"] and "đếm được 0" not in j["html"]
        assert base64.b64decode(j["phieu_dem_base64"])[:2] == b"PK"
        than["stock_count"][1]["quantity"] = 62
        [v] = client.post("/tools/health-report", json=than).json()["viec"]
        assert v["chac_chan"] == "khớp số đếm" and v["cap_ma"][0]["so_luong"] == 12
        than["stock_count"][0]["quantity"] = -1
        assert client.post("/tools/health-report", json=than).status_code == 422


def test_cli_dien_phieu_dem_roi_nap_lai(tmp_path, capsys):
    """Một vòng thật: máy in phiếu, người điền số, nạp lại đúng tệp đó; tệp đã điền không bị ghi đè."""
    from openpyxl import load_workbook

    ra, kho = tmp_path / "ra", str(mau.ghi_xlsx(tmp_path / "nxt.xlsx"))
    assert cli.main(["--ton-kho", kho, "--ra", str(ra), "--khong-dem"]) == 0
    phieu = ra / "phieu_dem_1.xlsx"
    wb = load_workbook(phieu)
    o = [(r, c) for r in wb.active.iter_rows() for c in r if c.value == TEN_COT_DEM]
    [(tieu_de, cot)] = o
    for r in range(tieu_de[0].row + 1, tieu_de[0].row + 4):
        wb.active.cell(r, cot.column).value = 5
    wb.save(phieu)
    truoc = phieu.read_bytes()
    assert cli.main(["--ton-kho", kho, "--kiem-ke", str(phieu), "--ra", str(ra), "--khong-dem"]) == 0
    assert phieu.read_bytes() == truoc and "Không dùng được bảng đếm" not in capsys.readouterr().out
    assert "đếm được 5" in max(ra.glob("*.html"), key=lambda t: t.stat().st_mtime_ns).read_text(encoding="utf-8")


def test_cli_bang_dem_hong_thi_van_ra_bao_cao(tmp_path, capsys):
    (tmp_path / "dem.xlsx").write_bytes(b"khong phai excel")
    assert cli.main(["--ton-kho", str(mau.ghi_xlsx(tmp_path / "nxt.xlsx")), "--kiem-ke", str(tmp_path / "dem.xlsx"), "--ra", str(tmp_path / "ra"), "--khong-dem"]) == 0
    assert "Không dùng được bảng đếm kho" in capsys.readouterr().out
    assert "Bảng đếm kho: đọc không được nên không so" in next((tmp_path / "ra").glob("*.html")).read_text(encoding="utf-8")


def test_thang_cuoi_cua_muc_8_phan_tram_thi_nhac_ca_khi_danh_muc_da_dat_du():
    hang = [SanPham(code="D1", name="Dầu động cơ mẫu 10W40", vat_flag="Có giảm")]
    assert "31/12/2026" in lap_bao_cao(ngay=dt.date(2026, 12, 23), hang_hoa=hang)["html"]
    assert "sắp hết hạn" not in lap_bao_cao(ngay=dt.date(2026, 11, 23), hang_hoa=hang)["html"]
    assert "sắp hết hạn" not in lap_bao_cao(ngay=dt.date(2026, 12, 23), ton_kho=_hai_co_chai())["html"]       # không gửi danh mục hàng thì không nói chuyện thuế


def test_bang_khong_co_cot_tien_van_chi_ra_cap_ma():
    """Khách không muốn đưa giá vốn: xoá các cột tiền rồi gửi. Phép tìm cặp mã chỉ cần số lượng; tiền thì ghi chưa quy ra được, không ghi 0."""
    def d(ma, ten):
        return InventoryLine(code=ma, name=ten, unit="chai", opening_qty=80, out_qty=30, closing_qty=50)
    kho = ParseResult(lines=[d("NX08", "Nhớt mẫu 4T 20W40 chai 0,8L"), d("NX10", "Nhớt mẫu 4T 20W40 chai 1L")], period_start="2026-01-01", period_end="2026-06-30")
    kq = lap_bao_cao(ngay=NGAY, ton_kho=kho, kiem_ke=tu_cac_dong([("NX08", "", "chai", 38), ("NX10", "", "chai", 62)], dt.date(2026, 6, 30)))
    [v] = [v for v in kq["viec"] if v["nhom"] != "tin_kinh_doanh"]
    assert v["chac_chan"] == "khớp số đếm" and v["tien"] is None
    assert "chưa quy ra tiền được" in kq["html"] and kq["tom_tat"]["ton_kho_cuoi_ky"] is None


def test_noi_ro_chung_tu_da_vao_so_den_dau():
    dem = tu_cac_dong([("NX08", "", "chai", 38), ("NX10", "", "chai", 62)], dt.date(2026, 6, 30))
    def chua(den):
        kq = lap_bao_cao(ngay=NGAY, ton_kho=_hai_co_chai(), kiem_ke=dem, chung_tu_den=den)
        return " ".join(kq["chua_kiem"]), kq
    assert "chưa hỏi kế toán" in chua(None)[0]
    assert "mới nhập chứng từ đến 31/05/2026" in chua(dt.date(2026, 5, 31))[0]
    ghi, kq = chua(dt.date(2026, 6, 30))
    assert "hỏi kế toán" not in ghi and "nhập chứng từ đến" not in ghi and "đã vào sổ hết chưa" not in kq["tin_nhan_ke_toan"]
    assert kq["html"].index("Hỏi người giữ kho trước") < kq["html"].index("Rồi hỏi kế toán")


def test_cli_hai_kho_va_ma_khach_chon(tmp_path):
    def nxt(ten, cuoi):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["TỔNG HỢP TỒN KHO"])
        ws.append(["Kho: Tất cả; Từ ngày 01/01/2026 đến ngày 30/06/2026"])
        ws.append(["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", None, "Nhập kho", None, "Xuất kho", None, "Cuối kỳ", None])
        ws.append([None, None, None, *["Số lượng", "Giá trị"] * 4])
        for ma, h, c in (("NX08", "Nhớt mẫu 4T 20W40 chai 0,8L", cuoi[0]), ("NX10", "Nhớt mẫu 4T 20W40 chai 1L", cuoi[1])):
            ws.append([ma, h, "chai", c + 30, (c + 30) * 1000, 0, 0, 30, 30_000, c, c * 1000])
        wb.save(tmp_path / ten)
        return str(tmp_path / ten)

    def dem(ten, sl):
        wb = openpyxl.Workbook()
        for r in (["Ngày đếm 30/06/2026"], ["Mã hàng", TEN_COT_DEM], ["NX08", sl[0]], ["NX10", sl[1]]):
            wb.active.append(r)
        wb.save(tmp_path / ten)
        return str(tmp_path / ten)

    lenh = ["--ton-kho", nxt("a.xlsx", (50, 50)), "--kiem-ke", dem("da.xlsx", (38, 50)), "--chung-tu-den", "30/06/2026", "--dem-them", "NX10,LA", "--khong-dem", "--ra", str(tmp_path / "ra")]
    assert cli.main([*lenh, "--ton-kho-2", nxt("b.xlsx", (20, 20)), "--kiem-ke-2", dem("db.xlsx", (32, 20))]) == 0
    html = next((tmp_path / "ra").glob("*.html")).read_text(encoding="utf-8")
    assert "Nghi chuyển kho mà chưa ghi phiếu" in html and "không có: LA" in html
    assert "chuyển" in (tmp_path / "ra" / "tin_nhan_kho.txt").read_text(encoding="utf-8")
    # Phiếu kỳ sau: dài đúng số mã đã chọn, và nhường chỗ cho mã kỳ trước chưa đếm.
    chung = ["--ton-kho", str(tmp_path / "a.xlsx"), "--khong-dem", "--so-ma-dem", "1"]
    def phieu(ra, *them):
        assert cli.main([*chung, *them, "--ra", str(tmp_path / ra)]) == 0
        ws = openpyxl.load_workbook(tmp_path / ra / "phieu_dem_1.xlsx").active
        return [str(o.value) for d in ws.iter_rows() for o in d if str(o.value) in ("NX08", "NX10")]

    [dau] = phieu("ky1")
    wb = openpyxl.Workbook()
    for r in (["Ngày đếm 31/03/2026"], ["Mã hàng", TEN_COT_DEM], [dau, 50]):
        wb.active.append(r)
    wb.save(tmp_path / "cu.xlsx")
    assert phieu("ky2", "--phieu-ky-truoc", str(tmp_path / "cu.xlsx")) == [{"NX08": "NX10", "NX10": "NX08"}[dau]]
    with pytest.raises(SystemExit):
        cli.main([*lenh, "--ton-kho-2", "x.xlsx"])
    with pytest.raises(SystemExit):
        cli.main([*lenh[:5], "2026-06-30", "--ra", str(tmp_path)])


def test_bao_cao_ke_du_ghi_chu_va_ma_so_khong_co():
    """Điều đã hứa bằng giấy: lời người đếm ghi được chép lại, mã nào chưa so được thì có tên, kể cả khi việc đó không lên màn đầu."""
    dem = tu_cac_dong([("NX08", "", "chai", 38), ("NX10", "", "chai", 62), *((f"LA{i:02}", "", "cái", 5) for i in range(30))], dt.date(2026, 6, 30))
    dem.ghi_chu = {"NX08": "hàng khuyến mại chưa ghi phiếu", "LA29": "khách gửi"}
    kq = lap_bao_cao(ngay=NGAY, ton_kho=_hai_co_chai(), kiem_ke=dem)
    assert "NX08: hàng khuyến mại chưa ghi phiếu" in kq["html"] and "LA29: khách gửi" in kq["html"]
    [dong] = [x for x in kq["chua_kiem"] if "sổ không có" in x]
    assert all(f"LA{i:02}" in dong for i in range(30))


def test_ma_thua_chua_ro_vi_sao_khong_xep_vao_nghi_lan_ma():
    def d(ma, ten):
        return InventoryLine(code=ma, name=ten, unit="vòng", opening_qty=80, opening_value=8_000_000, out_qty=30, out_value=3_000_000, closing_qty=50, closing_value=5_000_000)
    kho = ParseResult(lines=[d("A42", "Dây đai thang bản A A42"), d("A45", "Dây đai thang bản A A45"), d("B55", "Dây đai thang bản B B55"), *(d(f"H{i}", f"Hàng khác số {i}") for i in range(5))],
                      period_start="2026-01-01", period_end="2026-06-30")
    dem = tu_cac_dong([("A42", "", "vòng", 62), ("A45", "", "vòng", 50)], dt.date(2026, 6, 30))
    kq = lap_bao_cao(ngay=NGAY, ton_kho=kho, kiem_ke=dem)
    assert "A42, chưa rõ vì sao" in kq["html"] and "Nghi lẫn mã với nhau" not in kq["html"] and "Đang chờ đếm thêm mã dễ lẫn" in kq["html"]


def test_cli_xem_danh_muc_chi_can_ma_ten_don_vi(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    for dong in (["Mã VT", "Tên vật tư, hàng hoá", "Đơn vị tính"], ["A1", "Ống nhựa D21 Bình Minh", "cây"], ["A2", "Ống nhựa D27 Bình Minh", "cây"]):
        wb.active.append(dong)
    wb.save(tmp_path / "dm.xlsx")
    assert cli.main(["--ton-kho", str(tmp_path / "dm.xlsx"), "--ra", str(tmp_path / "ra"), "--xem-danh-muc"]) == 0
    ra = (tmp_path / "ra" / "xem_danh_muc.txt").read_text(encoding="utf-8")
    assert "Danh mục có 2 mã." in ra and "Dễ lẫn: 2 trên 2" in ra


def test_cli_khong_lap_duoc_thi_ghi_ly_do_ra_tep_khong_in_ma_ra_man_hinh(tmp_path, capsys):
    from openpyxl import Workbook

    wb = Workbook()
    for dong in (["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", "Nhập kho", "Xuất kho", "Cuối kỳ"], [None] * 3 + ["Số lượng"] * 4,
                 ["LAP1", "Hàng A", "cái", 10, 5, 3, 12], ["LAP1", "Hàng A", "cái", 10, 5, 3, 12], ["Tổng cộng", None, None, 10, 5, 3, 12]):
        wb.active.append(dong)
    wb.save(tmp_path / "nxt.xlsx")
    assert cli.main(["--ton-kho", str(tmp_path / "nxt.xlsx"), "--ra", str(tmp_path / "ra")]) == 1
    assert "một dòng của mã LAP1" in (tmp_path / "ra" / "vi_sao_khong_doc_duoc.txt").read_text(encoding="utf-8")
    assert "LAP1" not in capsys.readouterr().out


def test_cli_qua_40_ma_chua_dem_thi_ghi_danh_sach_du(tmp_path):
    from openpyxl import Workbook

    nxt, dem = Workbook(), Workbook()
    for dong in (["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", "Nhập kho", "Xuất kho", "Cuối kỳ"], [None] * 3 + ["Số lượng"] * 4,
                 *([f"M{i:02}", "=1+1" if i == 7 else f"Hàng số {i}", "cái", 10, 0, 0, 10] for i in range(50))):
        nxt.active.append(dong)
    nxt.active["B10"].data_type = "s"
    for dong in (["Mã hàng", "Số lượng thực tế"], ["M00", 10]):
        dem.active.append(dong)
    nxt.save(tmp_path / "nxt.xlsx")
    dem.save(tmp_path / "dem.xlsx")
    assert cli.main(["--ton-kho", str(tmp_path / "nxt.xlsx"), "--kiem-ke", str(tmp_path / "dem.xlsx"), "--ra", str(tmp_path / "ra")]) == 0
    dong = (tmp_path / "ra" / "ma_chua_dem.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(dong) == 50 and dong[1] == '"M01";"Hàng số 1";"cái";"10"' and '"\'=1+1"' in dong[7]


def test_ma_am_ma_chua_dem_ma_kia_thi_khong_tinh_tien_vao_nghi_chiet():
    def d(ma, ten, dau, xuat, dvt):
        return InventoryLine(code=ma, name=ten, unit=dvt, opening_qty=dau, opening_value=dau * 1e6, out_qty=xuat, out_value=xuat * 1e6, closing_qty=dau - xuat, closing_value=(dau - xuat) * 1e6)
    kho = ParseResult(lines=[d("P200", "Dầu thuỷ lực 46 phuy 200L", 9, 2, "phuy"), d("C18", "Dầu thuỷ lực 46 can 18L", 10, 14, "can"), *(d(f"H{i}", f"Hàng khác số {i}", 9, 1, "cái") for i in range(5))],
                      period_start="2026-01-01", period_end="2026-06-30")
    kq = lap_bao_cao(ngay=NGAY, ton_kho=kho, kiem_ke=tu_cac_dong([("C18", "", "", 9)], dt.date(2026, 6, 30)))
    [v] = [v for v in kq["viec"] if v["loai"] == "doi_bao_bi"]
    assert v["chua_ro"] and "Đếm giúp luôn Dầu thuỷ lực 46 phuy 200L" in kq["tin_nhan_kho"]
    assert "Nghi chiết, đóng lại" not in kq["html"] and "Đang chờ đếm thêm" in kq["html"]


def test_dong_dem_lap_thi_tin_nhan_ke_toan_cung_nhac():
    kho = ParseResult(lines=[InventoryLine(code="DP1", name="Dầu phanh", unit="chai", opening_qty=61, closing_qty=61, opening_value=61e4, closing_value=61e4)], period_end="2026-06-30")
    kq = lap_bao_cao(ngay=NGAY, ton_kho=kho, kiem_ke=tu_cac_dong([("DP1", "", "", 55), ("DP1", "", "", 55)], dt.date(2026, 6, 30)))
    assert "chép lặp" in kq["tin_nhan_ke_toan"] and "chép lặp" in kq["tin_nhan_kho"]
