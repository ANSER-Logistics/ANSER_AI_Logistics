"""
tests/integration/api/test_tenant_367.py — khoá chỉ làm việc cho khách được phép (#367).

Trước #367, `workspace_id` (kho tri thức) và `store_id` (/chat) do bên gọi khai và không đối chiếu với khoá đã xác thực:
ai giữ một khoá hợp lệ bất kỳ đều đọc, ghi, xoá kho tri thức của khách khác. Các test dưới khoá lại ba điều:

1. Ở `enforce`, mã khách ngoài `API_HMAC_TENANTS_<ID>` của khoá nhận 403, ở MỌI lối vào nhận mã khách.
2. `*` nghĩa là mọi khách; danh sách nghĩa là chỉ các mã đó.
3. Thiếu ràng buộc là lỗi cấu hình lúc khởi động, không phải "mặc định mọi khách".
"""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

import src.api.dependencies as deps
import src.api.main as main_mod
from src.api import hmac_auth as h
from src.api.main import app

client = TestClient(app)
TOKEN = "token-cu-cho-test"
KHOA_BODY = "b" * 40
KHOA_N8N = "n" * 40


class _KhoGia:
    """Kho tri thức giả: chỉ ghi lại workspace nào được chạm tới. Đủ để biết 403 có chặn TRƯỚC khi chạm kho không."""

    def __init__(self) -> None:
        self.da_cham: list[str] = []

    def list_documents(self, ws):
        self.da_cham.append(ws)
        return []

    def delete_document(self, ws, source):
        self.da_cham.append(ws)
        return 0

    def search(self, ws, query, top_k, on_date=None):
        self.da_cham.append(ws)
        return {"results": [], "reason": "rỗng"}


@pytest.fixture(autouse=True)
def moi_truong(monkeypatch):
    for ten in [k for k in os.environ if k.startswith((h.TIEN_TO_KHOA, h.TIEN_TO_TENANT))]:
        monkeypatch.delenv(ten)
    monkeypatch.setattr(deps, "API_AUTH_TOKEN", TOKEN)
    monkeypatch.setattr(main_mod, "API_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("API_HMAC_MODE", "enforce")
    monkeypatch.setenv("API_HMAC_KEY_BODY", KHOA_BODY)
    monkeypatch.setenv("API_HMAC_KEY_N8N", KHOA_N8N)
    monkeypatch.setenv("API_HMAC_TENANTS_BODY", "*")
    monkeypatch.setenv("API_HMAC_TENANTS_N8N", "khach-a, 7")

    async def _khong_lam_gi():
        return None

    monkeypatch.setattr(deps.runtime, "ensure_text_runtime", _khong_lam_gi, raising=False)
    kho = _KhoGia()
    monkeypatch.setattr(deps.runtime, "kb", kho, raising=False)
    h.dat_lai_thong_ke()
    yield kho
    h.dat_lai_thong_ke()


def _goi(method, path, than: bytes = b"", query="", key_id="n8n", khoa=KHOA_N8N):
    import secrets
    import time
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    sig = h.ky(khoa.encode(), key_id, ts, nonce, method, path, query, than)
    dau = {"X-Key-Id": key_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": "v1=" + sig,
           "Content-Type": "application/json"}
    return client.request(method, path + (f"?{query}" if query else ""), content=than, headers=dau)


# --- Kho tri thức: cả bốn lối vào ------------------------------------------------

def test_khoa_hep_doc_duoc_khach_cua_minh(moi_truong):
    assert _goi("GET", "/knowledge/documents", query="workspace_id=khach-a").status_code == 200
    assert moi_truong.da_cham == ["khach-a"]


def test_khoa_hep_KHONG_doc_duoc_khach_khac(moi_truong):
    r = _goi("GET", "/knowledge/documents", query="workspace_id=khach-b")
    assert r.status_code == 403
    assert moi_truong.da_cham == [], "403 phải chặn TRƯỚC khi chạm kho"


def test_khoa_hep_KHONG_xoa_duoc_tai_lieu_khach_khac(moi_truong):
    r = _goi("DELETE", "/knowledge/documents", query="workspace_id=khach-b&source=a.docx")
    assert r.status_code == 403 and moi_truong.da_cham == []


def test_khoa_hep_KHONG_tra_cuu_duoc_kho_khach_khac(moi_truong):
    than = json.dumps({"workspace_id": "khach-b", "query": "hợp đồng"}).encode()
    assert _goi("POST", "/knowledge/search", than).status_code == 403
    assert moi_truong.da_cham == []


def test_khoa_hep_KHONG_nap_duoc_vao_kho_khach_khac(moi_truong):
    import secrets
    import time
    bien = "----anserbien"
    than = (f"--{bien}\r\nContent-Disposition: form-data; name=\"workspace_id\"\r\n\r\nkhach-b\r\n"
            f"--{bien}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n"
            f"Content-Type: text/plain\r\n\r\nxin chao\r\n--{bien}--\r\n").encode("utf-8")
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    sig = h.ky(KHOA_N8N.encode(), "n8n", ts, nonce, "POST", "/knowledge/documents", "", than)
    dau = {"X-Key-Id": "n8n", "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": "v1=" + sig,
           "Content-Type": f"multipart/form-data; boundary={bien}"}
    assert client.post("/knowledge/documents", content=than, headers=dau).status_code == 403


def test_khoa_sao_doc_duoc_moi_khach(moi_truong):
    assert _goi("GET", "/knowledge/documents", query="workspace_id=khach-b", key_id="body", khoa=KHOA_BODY).status_code == 200
    assert moi_truong.da_cham == ["khach-b"]


def test_ma_so_va_khoang_trang_van_khop(moi_truong):
    """`7` trong danh sách khớp `store_id` số 7 lẫn chuỗi "7"; khoảng trắng quanh dấu phẩy không làm lệch."""
    assert h.tenant_duoc_phep("n8n", 7) and h.tenant_duoc_phep("n8n", "7") and h.tenant_duoc_phep("n8n", " khach-a ")
    assert not h.tenant_duoc_phep("n8n", 8)
    assert not h.tenant_duoc_phep("khoa-la", "khach-a"), "khoá không có trong bảng: không được gì (fail-closed)"


# --- /chat --------------------------------------------------------------------------

def _chat(store_id, them_header=None, **kw):
    than = json.dumps({"user_id": 1, "store_id": store_id, "message": "chào"}).encode()
    import secrets
    import time
    key_id, khoa = kw.get("key_id", "n8n"), kw.get("khoa", KHOA_N8N)
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    sig = h.ky(khoa.encode(), key_id, ts, nonce, "POST", "/chat", "", than)
    dau = {"X-Key-Id": key_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": "v1=" + sig,
           "Content-Type": "application/json", **(them_header or {})}
    return client.post("/chat", content=than, headers=dau)


def test_chat_khoa_hep_khach_khac_la_403():
    assert _chat("khach-b").status_code == 403


def test_chat_khoa_hep_khong_muon_duoc_X_Store_Id_cua_khach_khac():
    """Thân khai khách của mình nhưng header khai khách khác: lớp giới hạn tốc độ đếm theo header, nên cũng phải chặn."""
    assert _chat("khach-a", {"X-Store-Id": "khach-b"}).status_code == 403


def test_chat_khach_duoc_phep_qua_cong_tenant():
    """Qua cổng tenant thì không 403; phía sau có thể 503 vì không có model ở máy test, điều đó không thuộc #367."""
    assert _chat(7).status_code != 403


# --- Cấu hình -------------------------------------------------------------------------

def test_enforce_thieu_rang_buoc_thi_tu_choi_khoi_dong(monkeypatch):
    monkeypatch.delenv("API_HMAC_TENANTS_N8N")
    with pytest.raises(RuntimeError, match="n8n"):
        h.kiem_cau_hinh()


def test_log_va_off_khong_bat_buoc_rang_buoc(monkeypatch):
    monkeypatch.delenv("API_HMAC_TENANTS_N8N")
    for cd in ("log", "off"):
        monkeypatch.setenv("API_HMAC_MODE", cd)
        h.kiem_cau_hinh()


def test_rang_buoc_cho_khoa_khong_ton_tai_la_loi(monkeypatch):
    monkeypatch.setenv("API_HMAC_TENANTS_BODYY", "*")
    with pytest.raises(RuntimeError, match="bodyy"):
        h.kiem_cau_hinh()


def test_tron_sao_voi_danh_sach_la_loi(monkeypatch):
    monkeypatch.setenv("API_HMAC_TENANTS_N8N", "*,khach-a")
    with pytest.raises(RuntimeError, match="trộn"):
        h.kiem_cau_hinh()


def test_cau_hinh_dung_thi_khoi_dong_duoc():
    h.kiem_cau_hinh()


def test_off_khong_ap_rang_buoc(monkeypatch, moi_truong):
    """Ở `off` danh tính là token dùng chung, không có khoá riêng để ràng buộc; hành vi cũ giữ nguyên."""
    monkeypatch.setenv("API_HMAC_MODE", "off")
    r = client.get("/knowledge/documents?workspace_id=khach-b", headers={"X-Api-Token": TOKEN})
    assert r.status_code == 200 and moi_truong.da_cham == ["khach-b"]
