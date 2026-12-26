"""Khám sổ kho chạy nền (#407): kết quả y hệt đường trả ngay, đọc được từ tệp Excel, không lộ sang khách khác, dừng được khi quá hạn."""

import datetime as dt
import json
import logging
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("docx")

from src.api import bao_cao_nen as bcn  # noqa: E402
from src.api.main import app  # noqa: E402
from src.core import metrics  # noqa: E402
from src.core.bao_cao_con import tra_ve  # noqa: E402
from src.core.kham_so_tu_tep import lap_bao_cao_tu_tep  # noqa: E402
from src.core.serving import Overloaded  # noqa: E402

DUONG = "/api/v1/health-report/jobs"
CHU = {"X-User-Id": "nguoi-1", "X-Store-Id": "kho-1"}
NGU = (sys.executable, "-c", "import time; time.sleep(60)")
A: bcn.Chu = ("", "nguoi-1", "kho-1")


def _xlsx(*dong) -> bytes:
    from openpyxl import Workbook

    wb, ra = Workbook(), BytesIO()
    for d in dong:
        wb.active.append(list(d))
    wb.save(ra)
    return ra.getvalue()


TON_KHO = _xlsx(
    ["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", None, "Nhập kho", None, "Xuất kho", None, "Cuối kỳ", None],
    [None, None, None, "Số lượng", "Giá trị", "Số lượng", "Giá trị", "Số lượng", "Giá trị", "Số lượng", "Giá trị"],
    ["NX08", "Nhớt mẫu 4T 20W40 chai 0,8L", "chai", 110, 8_800_000, 0, 0, 60, 4_800_000, 50, 4_000_000],
    ["NX10", "Nhớt mẫu 4T 20W40 chai 1L", "chai", 110, 10_450_000, 0, 0, 60, 5_700_000, 50, 4_750_000],
)
DEM = _xlsx(["Mã hàng", "Tên hàng", "ĐVT", "Số đếm"], ["NX08", "", "chai", 38], ["NX10", "", "chai", 62])
SO_CHI_TIET = _xlsx(
    ["Mã hàng", "Ngày hạch toán", "Số chứng từ", "Số lượng nhập", "Số lượng xuất", "Tên đối tượng"],
    ["NX08", "05/01/2026", "XK001", None, 60, "Khách A"], ["NX10", "10/01/2026", "XK002", None, 48, "Khách B"], ["NX10", "15/03/2026", "XK009", None, 12, "Khách A"],
)
THAN = {
    "inventory": {"lines": [
        {"code": "NX08", "name": "Nhớt mẫu 4T 20W40 chai 0,8L", "unit": "chai", "opening_qty": 80, "opening_value": 6_400_000, "out_qty": 30, "out_value": 2_400_000, "closing_qty": 50, "closing_value": 4_000_000},
        {"code": "NX10", "name": "Nhớt mẫu 4T 20W40 chai 1L", "unit": "chai", "opening_qty": 80, "opening_value": 7_600_000, "out_qty": 30, "out_value": 2_850_000, "closing_qty": 50, "closing_value": 4_750_000},
    ], "period_start": "2026-01-01", "period_end": "2026-06-30"},
    "stock_count": [{"code": "NX08", "quantity": 38}, {"code": "NX10", "quantity": 62}], "stock_count_date": "2026-06-30",
    "products": [{"code": "NX08", "name": "Nhớt mẫu 4T 20W40 chai 0,8L"}],          # không có cờ thuế: phải ra "không đối chiếu", y như đường trả ngay
    "company_name": "Đơn vị mẫu", "report_date": "2026-12-08",
}


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _cho(client, ma: str, chu=CHU) -> dict:
    han = time.monotonic() + 60
    while (j := client.get(f"{DUONG}/{ma}", headers=chu).json()).get("status") == "running":
        assert time.monotonic() < han
        time.sleep(0.05)
    return j


def _gui_tep(client, chu=CHU, data=None, **tep) -> dict:
    r = client.post(f"{DUONG}/files", headers=chu, data=data or {}, files={k: ("a.xlsx", v) for k, v in tep.items()})
    assert r.status_code == 202, r.text
    return _cho(client, r.json()["task_id"])


def _nhat_ky() -> list[dict]:
    tep = Path(metrics.METRICS_PATH).with_name("su_dung_cong_cu.jsonl")
    return [json.loads(d) for d in tep.read_text(encoding="utf-8").splitlines()] if tep.is_file() else []


def _khong_docx(kq: dict) -> dict:
    return {k: v for k, v in kq.items() if k not in ("docx_base64", "phieu_dem_base64")}           # tệp Office mang giờ tạo


# ---------------------------------------------------------------------------
# Kết quả
# ---------------------------------------------------------------------------

def test_ket_qua_y_het_duong_tra_ngay(client):
    ngay = client.post("/tools/health-report", json=THAN).json()
    r = client.post(DUONG, json=THAN, headers=CHU)
    assert r.status_code == 202 and r.json()["status"] == "running"
    j = _cho(client, r.json()["task_id"])
    assert j["status"] == "completed" and set(j["result"]) == set(ngay)
    assert _khong_docx(j["result"]) == _khong_docx(ngay)
    assert ngay["viec"][0]["chac_chan"] == "khớp số đếm" and j["result"]["docx_base64"]


def test_tu_ba_tep_excel_ra_cap_ma_va_phieu_nen_mo(client):
    j = _gui_tep(client, data={"report_date": "2026-12-08", "company_name": "Đơn vị mẫu"}, inventory_file=TON_KHO, stock_count_file=DEM, stock_ledger_file=SO_CHI_TIET)
    assert j["status"] == "completed", j
    kq = j["result"]
    [v] = [v for v in kq["viec"] if v["loai"] == "nham_ma"]
    assert (v["cap_ma"][0]["so_ghi_thua"], v["cap_ma"][0]["so_ghi_thieu"], v["cap_ma"][0]["so_luong"]) == ("NX08", "NX10", 12)
    assert "XK009" in v["phieu"] and kq["tep_khong_dung"] == {} and "Đơn vị mẫu" in kq["html"]
    tay = lap_bao_cao_tu_tep({"ton_kho": TON_KHO, "kiem_ke": DEM, "so_chi_tiet": SO_CHI_TIET}, ngay=dt.date(2026, 12, 8), ten_cong_ty="Đơn vị mẫu")
    assert _khong_docx(kq) == _khong_docx(json.loads(json.dumps(tra_ve(tay))))


def test_tep_dem_hong_thi_van_ra_bao_cao_va_noi_dung_tep(client):
    kq = _gui_tep(client, inventory_file=TON_KHO, stock_count_file=b"khong phai excel")["result"]
    assert list(kq["tep_khong_dung"]) == ["stock_count_file"] and any("Bảng đếm kho: đọc không được" in x for x in kq["chua_kiem"])


def test_khong_co_ton_kho_dung_duoc_thi_khong_im_lang_bo_phieu_dem(client):
    khach = _xlsx(["Mã khách hàng", "Tên khách hàng", "Số dư nợ"], ["K1", "Khách mẫu", 1_000_000])
    kq = _gui_tep(client, customers_file=khach, stock_count_file=DEM)["result"]
    assert list(kq["tep_khong_dung"]) == ["stock_count_file"] and any("Tệp đếm kho: không có bảng tồn kho" in x for x in kq["chua_kiem"])


def test_khong_tep_nao_doc_duoc_thi_noi_tung_tep(client):
    j = _gui_tep(client, inventory_file=b"hong", stock_count_file=DEM)
    assert j["status"] == "failed" and j["error_status"] == 422
    assert "Tệp tồn kho:" in j["error"] and "Tệp đếm kho:" in j["error"] and "result" not in j


def test_du_lieu_sai_thi_bao_nhu_duong_tra_ngay(client):
    ngay = client.post("/tools/health-report", json={"stock_count": THAN["stock_count"]})
    j = _cho(client, client.post(DUONG, json={"stock_count": THAN["stock_count"]}, headers=CHU).json()["task_id"])
    assert (j["error_status"], j["error"]) == (ngay.status_code, ngay.json()["detail"]) and ngay.status_code == 422


def test_hoi_ket_qua_khong_tinh_vao_han_muc_toc_do():
    from src.api.gioi_han_toc_do import NHOM_TOOLS, nhom_cua

    assert nhom_cua("GET", f"{DUONG}/x") is None and nhom_cua("POST", DUONG) == nhom_cua("POST", f"{DUONG}/files") == NHOM_TOOLS


@pytest.mark.parametrize("phan", [[("stockcount_file", ("a.xlsx", DEM))], [("inventory_file", ("a.xlsx", TON_KHO)), ("inventory_file", ("b.xlsx", TON_KHO))], [("la", (None, "1"))]])
def test_sai_ten_phan_hay_gui_lap_thi_422_ngay(client, phan):
    r = client.post(f"{DUONG}/files", headers=CHU, files=[("customers_file", ("k.xlsx", b"x")), *phan])
    assert r.status_code == 422 and "không hợp lệ hoặc bị lặp" in r.json()["detail"]


def test_khong_co_tep_nao_thi_422(client):
    assert client.post(f"{DUONG}/files", headers=CHU, data={"company_name": "x"}).status_code == 422


# ---------------------------------------------------------------------------
# Của ai người nấy đọc
# ---------------------------------------------------------------------------

def test_ma_la_va_doc_cheo_khach_tra_404_y_het_nhau(client):
    ma = client.post(DUONG, json=THAN, headers=CHU).json()["task_id"]
    assert _cho(client, ma)["status"] == "completed"
    la = client.get(f"{DUONG}/khong-co-ma-nay", headers=CHU)
    for chu in ({**CHU, "X-User-Id": "nguoi-2"}, {**CHU, "X-Store-Id": "kho-2"}):
        r = client.get(f"{DUONG}/{ma}", headers=chu)
        assert (r.status_code, r.content) == (la.status_code, la.content) == (404, b'{"detail":"Task not found"}')
    assert client.get(f"{DUONG}/{ma}", headers=CHU).json()["status"] == "completed"
    assert client.get(f"/api/v1/task/{ma}", headers=CHU).status_code == 404


@pytest.mark.parametrize("chu", [{}, {"X-User-Id": "nguoi-1"}, {"X-User-Id": " ", "X-Store-Id": "kho-1"}])
def test_thieu_danh_tinh_thi_khong_nhan_viec(client, chu):
    assert client.post(DUONG, json=THAN, headers=chu).status_code == 400
    assert client.get(f"{DUONG}/x", headers=chu).status_code == 400


def test_khoa_hmac_khac_thi_khong_doc_duoc():
    kho = bcn.KhoBaoCao(lenh=NGU)
    ma = kho.nhan(("khoa-1", "u", "s"), "du_lieu", {})
    assert kho.xem(("khoa-1", "u", "s"), ma) is not None and kho.xem(("khoa-2", "u", "s"), ma) is None
    kho.dung()


# ---------------------------------------------------------------------------
# Quá hạn, đầy, hết hạn giữ, tắt máy
# ---------------------------------------------------------------------------

def _doi(dieu_kien, han=20.0):
    het = time.monotonic() + han
    while not dieu_kien():
        assert time.monotonic() < het
        time.sleep(0.02)


def test_qua_han_thi_dung_han_tien_trinh_con():
    kho = bcn.KhoBaoCao(lenh=NGU, han_chay_s=0.5)
    ma = kho.nhan(A, "du_lieu", {})
    _doi(lambda: kho.xem(A, ma).con is not None)
    con = kho.xem(A, ma).con
    _doi(lambda: kho.xem(A, ma).trang_thai == "failed")
    v = kho.xem(A, ma)
    assert v.ma_loi == 504 and "quá" in v.loi and con.poll() is not None
    assert _nhat_ky()[-1] == {**_nhat_ky()[-1], "duong_dan": "/tools/health-report", "ma": 504}
    kho.dung()


def test_tien_trinh_con_chet_thi_bao_loi_va_khong_ghi_noi_dung(caplog):
    kho = bcn.KhoBaoCao(lenh=(sys.executable, "-c", "import sys; sys.stdin.buffer.read(); sys.exit(9)"))
    with caplog.at_level(logging.DEBUG):
        ma = kho.nhan(A, "du_lieu", {"ten_cong_ty": "Khách Bí Mật"})
        _doi(lambda: kho.xem(A, ma).trang_thai == "failed")
    assert kho.xem(A, ma).ma_loi == 500 and "ChildProcessError" in caplog.text and "Bí Mật" not in caplog.text
    kho.dung()


def test_loi_trong_chuong_trinh_thi_nhat_ky_chi_co_vi_tri(caplog):
    kho = bcn.KhoBaoCao()
    with caplog.at_level(logging.DEBUG):
        ma = kho.nhan(A, "du_lieu", {"ngay": "Khách Bí Mật", "khach_hang": ["Khách Bí Mật"]})
        _doi(lambda: kho.xem(A, ma).trang_thai == "failed", 60)
    assert kho.xem(A, ma).ma_loi == 500 and "Bí Mật" not in caplog.text + kho.xem(A, ma).loi and ".py:" in caplog.text
    kho.dung()


def test_day_hang_doi_thi_503_co_retry_after(client, monkeypatch):
    from src.api.routes import bao_cao_nen as route

    kho = bcn.KhoBaoCao(lenh=NGU, chay_cung_luc=1, cho_toi_da=2, moi_chu=2)
    monkeypatch.setattr(route, "kho_bao_cao", kho)
    try:
        assert [client.post(DUONG, json=THAN, headers=CHU).status_code for _ in range(3)] == [202, 202, 503]        # một người tối đa hai việc
        assert client.post(DUONG, json=THAN, headers={**CHU, "X-User-Id": "nguoi-2"}).status_code == 202
        r = client.post(DUONG, json=THAN, headers={**CHU, "X-User-Id": "nguoi-3"})
        assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0
    finally:
        kho.dung()


def test_het_han_giu_thi_tu_xoa_du_khong_ai_hoi():
    kho = bcn.KhoBaoCao(lenh=(sys.executable, "-c", "import sys; sys.stdin.buffer.read(); print('{\"ma\": 422, \"loi\": \"x\"}')"), giu_s=0.3)
    kho.nhan(A, "du_lieu", {})
    _doi(lambda: any(v.xong_luc for v in kho._viec.values()))
    _doi(lambda: not kho._viec)


def test_giu_toi_da_thi_bo_ket_qua_cu_nhat():
    kho = bcn.KhoBaoCao(lenh=(sys.executable, "-c", "import sys; sys.stdin.buffer.read(); print('{\"ma\": 422, \"loi\": \"x\"}')"), chay_cung_luc=1, giu_toi_da=1)
    dau, sau = kho.nhan(A, "du_lieu", {}), kho.nhan(A, "du_lieu", {})
    _doi(lambda: kho.xem(A, sau).trang_thai == "failed" and len(kho._viec) == 1)
    assert kho.xem(A, dau) is None
    kho.dung()


def test_tat_may_thi_giet_tien_trinh_con_va_bo_viec_dang_cho():
    kho = bcn.KhoBaoCao(lenh=NGU, chay_cung_luc=1)
    ma = kho.nhan(A, "du_lieu", {})
    kho.nhan(A, "du_lieu", {})
    _doi(lambda: kho.xem(A, ma).con is not None)
    con: subprocess.Popen = kho.xem(A, ma).con
    kho.dung()
    con.wait(timeout=10)
    assert not kho._viec
    kho._tho.shutdown(wait=True)              # việc đang chờ thoát ngay, không sinh thêm tiến trình
    assert not kho._viec and not _nhat_ky()
    with pytest.raises(RuntimeError):
        kho.nhan(A, "du_lieu", {})


def test_qua_nhieu_viec_mot_nguoi_la_overloaded():
    kho = bcn.KhoBaoCao(lenh=NGU, moi_chu=1)
    kho.nhan(A, "du_lieu", {})
    with pytest.raises(Overloaded):
        kho.nhan(A, "du_lieu", {})
    kho.dung()


# ---------------------------------------------------------------------------
# Đếm lượt dùng
# ---------------------------------------------------------------------------

def test_dem_dung_mot_luot_khi_xong_va_script_kiem_khong_dem(client):
    _gui_tep(client, inventory_file=TON_KHO, stock_count_file=DEM)
    [d] = _nhat_ky()
    assert d["duong_dan"] == "/tools/health-report" and d["ma"] == 200 and d["soat_thieu"] == 1
    _gui_tep(client, chu={**CHU, "X-Anser-Kiem": "1"}, inventory_file=TON_KHO)
    assert len(_nhat_ky()) == 1
