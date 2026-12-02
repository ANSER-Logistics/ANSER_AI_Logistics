"""
tests/integration/api/test_obligations_endpoint.py — POST /tools/obligations-upcoming, lớp HTTP.
Ca không token / sai token do tests/integration/api/test_auth_bao_phu.py quét toàn bộ bảng route.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.routes import tools

client = TestClient(app, raise_server_exceptions=False)
URL = "/tools/obligations-upcoming"


def test_ho_so_qua_json_ra_dung_han_va_so_tien():
    than = {"tu_ngay": "2026-12-01", "ho_so": {
        "ky_khai_thue": "thang", "co_lao_dong": True, "dong_bhxh_hang_thang": True, "ngay_bat_dau_nghi_tet": "2027-02-03",
        "tong_tai_san": [{"nam": 2025, "so_tien": 10_000_000_000}], "phuong_tien": [{"ten": "Xe 1", "phu_hieu_het_han": "2026-12-12"}],
    }}
    r = client.post(URL, json=than)
    assert r.status_code == 200, r.text
    thang = {m["han"]: m for m in r.json()["muc"] if m["ma"] == "thue_thang"}
    assert thang["2026-12-21"]["ap_dung"] == "co"
    muc = {m["ma"]: m for m in r.json()["muc"]}
    assert muc["quy_thien_tai_dot_2"]["so_tien_ca_nam"] == 2_000_000
    assert muc["xe_phu_hieu"]["ten"].endswith("Xe 1") and muc["thong_bao_nghi_tet"]["han"] == "2027-01-04"


def test_than_rong_dung_hom_nay_gio_viet_nam(monkeypatch):
    monkeypatch.setattr(tools, "hom_nay_vn", lambda: __import__("datetime").date(2026, 12, 1))
    r = client.post(URL, json={})
    assert r.status_code == 200 and r.json()["tinh_den"] == "2026-12-01"
    assert r.json()["can_bo_sung"]


@pytest.mark.parametrize("than", [
    {"ho_so": {"ky_khai_thue": "nam"}},
    {"ho_so": {"truong_la": 1}},
    {"truong_la": 1},
    {"so_ngay": 0},
    {"so_ngay": 4000},
    {"tu_ngay": "2026-13-01"},
    {"tu_ngay": "9999-12-31"},
    {"ho_so": {"tong_tai_san": [{"nam": 2025, "so_tien": -1}]}},
    {"ho_so": {"phuong_tien": [{"ten": ""}]}},
    {"ho_so": {"ngay_bat_dau_nghi_tet": "0001-01-01"}},
    {"ho_so": {"phuong_tien": [{"ten": "x", "phu_hieu_het_han": "0001-01-05"}]}},
])
def test_dau_vao_xau_422_khong_500(than):
    r = client.post(URL, json=than)
    assert r.status_code == 422, (r.status_code, r.text[:300])


def test_chua_dua_cho_mo_hinh_goi():
    assert "obligations" not in str(client.get("/tools").json()["tools"])
