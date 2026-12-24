"""
tests/integration/api/test_doi_chieu_endpoint.py — POST /tools/purchase-reconcile (#389). Dữ liệu hư cấu.
"""

from __future__ import annotations

import datetime as dt
import json
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from sample_data import make_sample_data as m
from src.api.main import app

URL = "/tools/purchase-reconcile"
TIEU_DE = ["Số chứng từ", "Ký hiệu hóa đơn", "Ngày hóa đơn", "Số hóa đơn", "Tên nhà cung cấp", "Mã số thuế/CCCD", "Giá trị mua", "Thuế GTGT"]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def xlsx(*dong, tieu_de=TIEU_DE) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for row in [["SỔ CHI TIẾT MUA HÀNG"], ["Tháng 10 năm 2026"], tieu_de, *dong]:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def goi(client, du: bytes, hoa_don, **truong):
    return client.post(URL, files={"file": ("mua_hang.xlsx", du)}, data={"invoices": hoa_don if isinstance(hoa_don, str) else json.dumps(hoa_don), **truong})


def hoa_don_tu_einvoice(client, tmp_path) -> dict:
    """Đọc một hoá đơn XML mẫu bằng route thật rồi đổi sang dạng route đối chiếu nhận — đúng việc Body sẽ làm."""
    tep = m.ghi_hoa_don(tmp_path / "hoa_don_mua_mau.xml", "hoa_don_mua_mau.xml")
    r = client.post("/tools/einvoice-import", files={"file": (tep.name, tep.read_bytes())}, data={"company_tax_id": m.CONG_TY_MAU[1]}).json()
    h = r["hoa_don"]
    return {"ref": tep.name, "mst_ban": h["ben_ban"]["ma_so_thue"], "ten_ban": h["ben_ban"]["ten"], "mau_so": h["mau_so"], "ky_hieu": h["ky_hieu"],
            "so": h["so"], "ngay_lap": h["ngay_lap"], "tien_te": h["tien_te"], "tong_thanh_toan": h["tong_thanh_toan"],
            "tong_thue": h["tong_thue"], "tong_chua_thue": h["tong_chua_thue"], "chieu": r["chieu"], "lien_quan": h["lien_quan"]}


def test_hoa_don_doc_tu_xml_that_khop_dong_so_va_bao_sot_khi_so_thieu(client, tmp_path):
    hd = hoa_don_tu_einvoice(client, tmp_path)
    ngay = dt.date.fromisoformat(hd["ngay_lap"])
    dong = ["NK1", hd["ky_hieu"], ngay, hd["so"], hd["ten_ban"], hd["mst_ban"], hd["tong_chua_thue"], hd["tong_thue"]]
    ky = {"period_start": ngay.replace(day=1).isoformat(), "period_end": ngay.replace(day=28).isoformat()}

    r = goi(client, xlsx(dong), [hd], **ky)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] and r.json()["ket_qua"]["tong_ket"]["khop"] == 1

    khac = [*dong]
    khac[3] = "999999"
    kq = goi(client, xlsx(khac), [hd], **ky).json()["ket_qua"]
    assert [x["so"] for x in kq["thieu_trong_so"]] == [hd["so"].lstrip("0")]
    assert kq["gioi_han"] and "chưa từng nhận" in kq["gioi_han"][0]


def test_bang_thieu_cot_thi_ok_false_khong_co_ket_qua(client):
    r = goi(client, xlsx(tieu_de=["Số hóa đơn", "Ngày hóa đơn", "Giá trị mua", "Ghi chú"]), [{"so": "1"}])
    assert r.status_code == 200
    assert r.json() == {"ok": False, "ket_qua": None, "checks": {"missing_columns": ["mã số thuế người bán"]}, "warnings": r.json()["warnings"]}


@pytest.mark.parametrize("hoa_don", ["khong-phai-json", "[]", json.dumps([{"so": "1", "truong_la": "MST-BI-MAT-0990000099"}]),
                                     json.dumps([{"tong_thanh_toan": "MST-BI-MAT-0990000099"}])])
def test_danh_sach_hoa_don_sai_thi_422_khong_vong_lai_gia_tri(client, hoa_don):
    r = goi(client, xlsx(), hoa_don)
    assert r.status_code == 422
    assert "BI-MAT" not in r.text


def test_tep_hong_ky_nguoc_hoac_khai_mot_dau_thi_422(client):
    assert goi(client, b"khong phai xlsx", [{"so": "1"}]).status_code == 422
    assert goi(client, xlsx(), [{"so": "1"}], period_start="2026-12-31", period_end="2026-12-01").status_code == 422
    assert goi(client, xlsx(), [{"so": "1"}], period_start="2026-12-01").status_code == 422


def test_thieu_truong_invoices_thi_422_khong_coi_la_khong_co_hoa_don(client):
    r = client.post(URL, files={"file": ("mua_hang.xlsx", xlsx())})
    assert r.status_code == 422
