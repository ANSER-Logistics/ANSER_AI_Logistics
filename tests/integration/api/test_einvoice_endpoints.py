"""
tests/integration/api/test_einvoice_endpoints.py — POST /tools/einvoice-import và /tools/einvoice-match.

Phần đọc và kiểm đã test ở tests/unit/core/test_hoa_don_dien_tu.py; đây chỉ kiểm lớp HTTP. Ca không token / sai token do
tests/integration/api/test_auth_bao_phu.py quét toàn bộ bảng route.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from sample_data.make_sample_data import CONG_TY_MAU, hoa_don_xml
from src.api.dependencies import MAX_UPLOAD_BYTES
from src.api.main import app

client = TestClient(app, raise_server_exceptions=False)
URL_NAP, URL_KHOP = "/tools/einvoice-import", "/tools/einvoice-match"


def nap(du: bytes, **form):
    return client.post(URL_NAP, files={"file": ("hd.xml", du, "text/xml")}, data=form)


def test_nap_hoa_don_mua_tra_ban_nhap():
    r = nap(hoa_don_xml("hoa_don_mua_mau.xml"), company_tax_id=CONG_TY_MAU[1])
    assert r.status_code == 200, r.text
    kq = r.json()
    assert kq["chieu"] == "mua" and kq["nhap"]["trang_thai"] == "cho_duyet"
    assert kq["nhap"]["dong"][0]["don_gia_von"] == 4_300_000 and kq["hoa_don"]["tong_thanh_toan"] == 29_808_000


def test_khong_gui_ma_so_thue_cong_ty_thi_doc_duoc_nhung_khong_co_nhap():
    kq = nap(hoa_don_xml("hoa_don_mua_mau.xml")).json()
    assert kq["ok"] and kq["nhap"] is None and kq["ly_do_khong_nhap"]


def test_tep_xau_ra_422_khong_phai_500():
    for du in (b"khong phai xml", b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>', b""):
        r = nap(du)
        assert r.status_code == 422, (du, r.status_code, r.text)


def test_tep_qua_lon_ra_413():
    assert nap(b" " * (MAX_UPLOAD_BYTES + 1)).status_code == 413


def _yeu_cau(**them):
    return {"direction": "mua", "lines": [{"index": 0, "code": "X", "name": "Dầu A", "unit": "can"}],
            "products": [{"ref": "7", "code": "DA", "name": "Dầu A", "unit": "can"}], **them}


def test_khop_ma():
    r = client.post(URL_KHOP, json=_yeu_cau())
    assert r.status_code == 200, r.text
    assert r.json()["matches"] == [{"index": 0, "status": "exact_name", "ref": "7", "reason": "Trùng tên."}]


def test_khop_ma_dong_khong_khop_tra_ung_vien_gan_dung():
    r = client.post(URL_KHOP, json=_yeu_cau(
        lines=[{"index": 0, "code": "X", "name": "Dau thuy luc AW-46", "unit": "can"}],
        products=[{"ref": "7", "code": "DA", "name": "Dầu thuỷ lực AW46", "unit": "can"}]))
    assert r.status_code == 200, r.text
    m = r.json()["matches"][0]
    assert (m["status"], m["ref"]) == ("none", None)
    assert [(u["ref"], u["unit_differs"]) for u in m["candidates"]] == [("7", False)]


def test_khop_ma_tu_choi_dau_vao_sai():
    assert client.post(URL_KHOP, json=_yeu_cau(direction="khac")).status_code == 422
    assert client.post(URL_KHOP, json=_yeu_cau(la=1)).status_code == 422
    assert client.post(URL_KHOP, json=_yeu_cau(lines=[])).status_code == 422


def test_hai_route_khong_nam_trong_manifest_cho_mo_hinh():
    ten = {t["name"] for t in client.get("/tools").json()["tools"]}
    assert ten and not any("einvoice" in t for t in ten)
