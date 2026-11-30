"""
tests/integration/api/test_legal_updates_endpoint.py — POST /tools/legal-updates, chỉ lớp HTTP (không gọi mạng).
Ca không token / sai token do tests/integration/api/test_auth_bao_phu.py quét toàn bộ bảng route.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.main import app
from src.api.routes import tools

client = TestClient(app, raise_server_exceptions=False)
URL = "/tools/legal-updates"


class _Gia:
    def __init__(self, loi: Exception | None = None):
        self.goi: list[bool] = []
        self.loi = loi

    def kiem(self, lam_moi: bool = False):
        self.goi.append(lam_moi)
        if self.loi:
            raise self.loi
        return {"ok": True, "van_ban": []}


def test_mac_dinh_dung_bo_nho_dem_va_kiem_ngay_thi_truyen_co(monkeypatch):
    gia = _Gia()
    monkeypatch.setattr(tools, "BO_KIEM_VAN_BAN", gia)
    assert client.post(URL, json={}).json() == {"ok": True, "van_ban": []}
    assert client.post(URL, json={"lam_moi": True}).status_code == 200
    assert gia.goi == [False, True]


def test_dang_doc_do_thi_503(monkeypatch):
    monkeypatch.setattr(tools, "BO_KIEM_VAN_BAN", _Gia(RuntimeError("Đang đọc các nguồn văn bản, thử lại sau ít giây.")))
    r = client.post(URL, json={})
    assert r.status_code == 503 and "thử lại" in r.json()["detail"]


def test_khong_nhan_dia_chi_hay_truong_la_tu_nguoi_goi(monkeypatch):
    gia = _Gia()
    monkeypatch.setattr(tools, "BO_KIEM_VAN_BAN", gia)
    assert client.post(URL, json={"url": "https://xau.example"}).status_code == 422 and gia.goi == []
    assert "legal" not in str(client.get("/tools").json()["tools"]), "chưa đưa cho mô hình gọi"
