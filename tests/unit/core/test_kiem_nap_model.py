"""
tests/unit/core/test_kiem_nap_model.py — nạp model kho tri thức hỏng ở mã native không được kéo Brain chết theo (#289).

Tiến trình con ở đây là tiến trình THẬT (cùng trình thông dịch), chỉ thay mã nó chạy: `os._exit(7)` đóng vai một lần chết
không qua Python (như `0xC0000005` trên Windows). Không nạp model nào.
"""

from __future__ import annotations

import subprocess
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from src.core import kiem_nap_model as knm
from src.core.kiem_nap_model import KhoTriThucKhongChayDuoc, bat_kiem, kiem_truoc, mo_ta_ma_thoat

CHET = "import os; os._exit(7)"


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    monkeypatch.setattr(knm, "_KET_QUA", {})
    monkeypatch.setenv("KB_KIEM_TRUOC", "1")


def _ma_con(monkeypatch, ma: str):
    monkeypatch.setattr(knm, "_MA_CON", ma)


# --- công tắc --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gia_tri,nen_tang,mong", [
    ("auto", "win32", True), ("auto", "linux", False), ("", "win32", True),
    ("1", "linux", True), ("0", "win32", False),
])
def test_bat_kiem(monkeypatch, gia_tri, nen_tang, mong):
    monkeypatch.setenv("KB_KIEM_TRUOC", gia_tri)
    monkeypatch.setattr(knm.sys, "platform", nen_tang)
    assert bat_kiem() is mong


def test_gia_tri_la_la_loi_cau_hinh(monkeypatch):
    monkeypatch.setenv("KB_KIEM_TRUOC", "co")
    with pytest.raises(ValueError, match="KB_KIEM_TRUOC"):
        bat_kiem()


def test_tat_thi_khong_chay_tien_trinh_con(monkeypatch):
    monkeypatch.setenv("KB_KIEM_TRUOC", "0")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("không được chạy tiến trình con"))
    kiem_truoc("embedder", "x/y", {"device": "cpu"})


# --- mã thoát --------------------------------------------------------------------------------------------------------

def test_mo_ta_ma_thoat():
    assert mo_ta_ma_thoat(0xC0000005) == "mã thoát 0xC0000005 (access violation)"
    assert mo_ta_ma_thoat(-11) == "bị tín hiệu 11 giết"
    assert mo_ta_ma_thoat(7) == "mã thoát 7"


# --- tiến trình con thật -----------------------------------------------------------------------------------------------

def test_con_chet_thi_nem_loi_va_nho_ket_qua(monkeypatch):
    _ma_con(monkeypatch, CHET)
    with pytest.raises(KhoTriThucKhongChayDuoc, match=r"mã thoát 7.*#289"):
        kiem_truoc("embedder", "x/y", {"device": "cpu"})
    # Lần sau không sinh tiến trình con nữa: nhớ tới khi khởi động lại.
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("không được thử lại"))
    with pytest.raises(KhoTriThucKhongChayDuoc):
        kiem_truoc("embedder", "x/y", {"device": "cpu"})


@pytest.mark.parametrize("ma,trang_thai", [
    ("import sys; sys.exit(0)", "ok"),
    (f"import sys; sys.exit({knm.MA_THIEU_THU_VIEN})", "thieu_thu_vien"),
    (f"import sys; sys.exit({knm.MA_LOI_PYTHON})", "loi_python"),
])
def test_con_thoat_binh_thuong_hay_loi_thuong_thi_khong_chan(monkeypatch, ma, trang_thai):
    """Lỗi thường (thiếu thư viện, sai tên model) để tiến trình chính tự báo như cũ: hành vi với lỗi thường không đổi."""
    _ma_con(monkeypatch, ma)
    assert kiem_truoc("reranker", "x/y", {"device": "cpu", "max_length": 384}) == trang_thai
    # Chỉ nạp được thật (mã 0) mới được nhớ là an toàn; lỗi thường thì lần sau thử lại.
    lan_hai = "da_kiem" if trang_thai == "ok" else trang_thai
    assert kiem_truoc("reranker", "x/y", {"device": "cpu", "max_length": 384}) == lan_hai


def test_loi_python_lan_dau_khong_duoc_nho_la_an_toan(monkeypatch):
    """Hồi quy (review #308): lượt 1 lỗi Python tạm thời (vd mạng rớt khi tải), lượt 2 con CHẾT thì vẫn phải chặn."""
    _ma_con(monkeypatch, f"import sys; sys.exit({knm.MA_LOI_PYTHON})")
    assert kiem_truoc("embedder", "x/y", {"device": "cpu"}) == "loi_python"
    _ma_con(monkeypatch, CHET)
    with pytest.raises(KhoTriThucKhongChayDuoc):
        kiem_truoc("embedder", "x/y", {"device": "cpu"})


def test_qua_han_thi_khong_ket_luan_va_lan_sau_thu_lai(monkeypatch):
    _ma_con(monkeypatch, "import time; time.sleep(30)")
    kiem_truoc("embedder", "x/y", {"device": "cpu"}, han_giay=0.5)
    assert knm._KET_QUA == {}


def test_mang_con_that_bao_thieu_thu_vien_bang_ma_rieng(monkeypatch):
    """Mã thật của tiến trình con: máy không có `sentence_transformers` thì thoát bằng mã riêng, không bị tính là chết."""
    import importlib.util
    if importlib.util.find_spec("sentence_transformers") is not None:
        pytest.skip("máy có sentence_transformers: ca này chỉ kiểm nhánh thiếu thư viện")
    kq = subprocess.run([knm.sys.executable, "-c", knm._MA_CON, "embedder", "x/y", "{}"], capture_output=True)
    assert kq.returncode == knm.MA_THIEU_THU_VIEN


# --- đường HTTP: Brain sống ----------------------------------------------------------------------------------------------

def test_nap_tai_lieu_khi_model_lam_con_chet_tra_503_va_brain_van_song(monkeypatch):
    from src.api import dependencies as deps
    from src.api.main import app
    from src.core.knowledge import KnowledgeBase
    from tests.unit.core.test_knowledge import FakeCollection, FakeReranker

    _ma_con(monkeypatch, CHET)
    # embedder=None: nạp lười, đi qua bước thử trong tiến trình con như máy thật.
    monkeypatch.setattr(deps.runtime, "kb", KnowledgeBase(reranker=FakeReranker(), collection=FakeCollection()), raising=False)
    client = TestClient(app)

    r = client.post("/knowledge/documents", files={"file": ("a.txt", BytesIO("Điều 5. Thanh toán 30 ngày.".encode()), "text/plain")},
                    data={"workspace_id": "khach-hu-cau"})
    assert r.status_code == 503, r.text
    assert r.json()["error"] == "kho_tri_thuc_khong_chay" and "#289" in r.json()["detail"]
    assert client.get("/health").status_code == 200


def test_import_hong_khong_phai_importerror_la_loi_thuong(monkeypatch, tmp_path):
    """Gói có mà import ném lỗi khác (vd OSError khi nạp DLL): lỗi Python thường, không bị tính là chết, không trả 503."""
    goi = tmp_path / "sentence_transformers"
    goi.mkdir()
    (goi / "__init__.py").write_text("raise OSError('không nạp được DLL (giả)')\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert kiem_truoc("embedder", "x/y", {"device": "cpu"}) == "loi_python"
