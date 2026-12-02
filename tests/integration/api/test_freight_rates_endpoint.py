"""
tests/integration/api/test_freight_rates_endpoint.py — /tools/freight-rates-import và /tools/freight-rates-compare, lớp HTTP.
Ca không token / sai token do tests/integration/api/test_auth_bao_phu.py quét toàn bộ bảng route.
"""

from __future__ import annotations

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from src.api.main import app

client = TestClient(app, raise_server_exceptions=False)
IMPORT, SO = "/tools/freight-rates-import", "/tools/freight-rates-compare"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx(*rows) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(list(r))
    ra = BytesIO()
    wb.save(ra)
    return ra.getvalue()


def nap(du: bytes, **form):
    return client.post(IMPORT, files={"file": ("gia.xlsx", du, XLSX)}, data=form)


def test_hai_tep_hai_nha_xe_roi_so():
    a = nap(xlsx(["Tuyến", "Tải trọng", "Giá cước", "Phí lưu ca"], ["Hải Phòng - Hà Nội", "5 tấn", 6_000_000, 500_000]),
            carrier="Nhà xe A", don_vi="chuyen", thue="chua_gom", gio_ca="8", gio_mien_phi="4")
    b = nap(xlsx(["Tuyến", "Tải trọng", "Giá cước"], ["Hải Phòng - Hà Nội", "5T", 5_900_000]),
            carrier="Nhà xe B", don_vi="chuyen", thue="chua_gom")
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    dong = a.json()["dong"] + b.json()["dong"]
    than = {"dong": dong, "diem_di": "Hải Phòng", "diem_den": "Hà Nội", "tai_trong": "5 tấn", "gio_cho": 13, "ngay": "2026-12-01"}
    r = client.post(SO, json=than)
    assert r.status_code == 200, r.text
    n = r.json()["nhom"][0]
    assert [(m["nha_xe"], m["tong_truoc_thue"]) for m in n["xep_hang"]] == [("Nhà xe A", 7_000_000)]
    assert n["chua_so_duoc"][0]["nha_xe"] == "Nhà xe B"      # rẻ hơn nhưng không ghi phí chờ
    r = client.post(SO, json={**than, "gio_cho": 0})
    assert [m["nha_xe"] for m in r.json()["nhom"][0]["xep_hang"]] == ["Nhà xe B", "Nhà xe A"]


@pytest.mark.parametrize("form", [{"don_vi": "khoi"}, {"thue": "co"}, {"gio_ca": "0"}, {"gio_ca": "nan"}, {"gio_mien_phi": "-1"}, {"sheet": "x"}])
def test_tham_so_xau_422(form):
    r = nap(xlsx(["Tuyến", "Tải trọng", "Giá"], ["A - B", "5T", 1_000_000]), carrier="X", **form)
    assert r.status_code == 422, (r.status_code, r.text[:300])


def test_tep_hong_422():
    assert nap(b"khong phai excel").status_code == 422


def test_bang_la_tra_ok_false():
    r = nap(xlsx(["Mã", "Tên"], [1, 2]))
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["dong"] == []


DONG = {"nha_xe": "A", "diem_di": "x", "diem_den": "y", "tai_tan": 5, "gia": 1000000}


@pytest.mark.parametrize("doi", [{"dong": []}, {"dong": [{**DONG, "truong_la": 1}]}, {"dong": [{**DONG, "gia": -1}]},
                                 {"dong": [{**DONG, "den_ngay": "31/12/2026"}]}, {"gio_cho": -1}, {"tai_trong": "tuỳ"}, {"truong_la": 1},
                                 {"don_vi": "khoi"}])
def test_so_dau_vao_xau_422(doi):
    r = client.post(SO, json={"dong": [DONG], "diem_di": "x", "diem_den": "y", "tai_trong": "5T", **doi})
    assert r.status_code == 422, (r.status_code, r.text[:300])


def test_chua_dua_cho_mo_hinh_goi():
    assert "freight-rates" not in str(client.get("/tools").json()["tools"])
