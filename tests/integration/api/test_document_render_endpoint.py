"""
tests/integration/api/test_document_render_endpoint.py — POST /tools/document-render, lớp HTTP.
Ca không token / sai token do tests/integration/api/test_auth_bao_phu.py quét toàn bộ bảng route.
"""

from __future__ import annotations

import base64
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from src.api.main import app

docx = pytest.importorskip("docx")
client = TestClient(app, raise_server_exceptions=False)
URL = "/tools/document-render"
DONG = {"ten": "Hàng thử", "so_luong": 2, "don_gia": 100000, "thanh_tien": 200000}


def test_tra_tep_word_doc_lai_duoc():
    r = client.post(URL, json={"mau": "de_nghi_thanh_toan", "ngay": "2026-12-01", "dong": [DONG], "doi_tac": {"ten": "Khách X"}})
    assert r.status_code == 200, r.text
    kq = r.json()
    assert kq["ten_tep"] == "de_nghi_thanh_toan_2026-12-01.docx" and kq["con_lai"] == 200000 and "mã số thuế đối tác" in kq["thieu"]
    d = docx.Document(BytesIO(base64.b64decode(kq["noi_dung_base64"])))
    assert any("Khách X" in p.text for p in d.paragraphs)


@pytest.mark.parametrize("doi", [{"mau": "hop_dong"}, {"dong": []}, {"tong": 5}, {"da_thu": 300000}, {"truong_la": 1},
                                 {"dong": [{**DONG, "so_luong": "nan"}]}, {"ben_lap": {"truong_la": "x"}}, {"ngay": "0001-01-01"},
                                 {"ghi_chu": ["x"] * 6}, {"ghi_chu": ["x" * 301]}, {"ghi_chu": "khong phai danh sach"},
                                 {"dong": [{**DONG, "thanh_tien": 1.5}]}, {"so": "x" * 501}])
def test_dau_vao_xau_422(doi):
    r = client.post(URL, json={"mau": "bao_gia", "dong": [DONG], **doi})
    assert r.status_code == 422, (r.status_code, r.text[:300])


def test_chua_dua_cho_mo_hinh_goi():
    assert "document-render" not in str(client.get("/tools").json()["tools"])


def test_ghi_chu_di_qua_route_va_hien_trong_canh_bao():
    r = client.post(URL, json={"mau": "doi_chieu_cong_no", "hoa_don": [{"so": "H1", "tong": 10, "da_thu": 0}], "ghi_chu": ["Chưa gồm nợ đầu kỳ."]})
    assert r.status_code == 200, r.text
    assert r.json()["canh_bao"] == ["Chưa gồm nợ đầu kỳ."]

