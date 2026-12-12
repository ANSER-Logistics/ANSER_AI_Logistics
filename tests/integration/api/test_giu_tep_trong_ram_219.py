"""
tests/integration/api/test_giu_tep_trong_ram_219.py — tệp tải lên tới các route hứa "KHÔNG ghi ra đĩa" thật sự không tạo tệp tạm (#219, R2).

Đếm mọi lần `tempfile` tạo tệp trên đĩa (`TemporaryFile`, `NamedTemporaryFile`, `mkstemp`; `SpooledTemporaryFile.rollover` đi qua
`TemporaryFile`) trong lúc xử lý request. Có ca đối chứng: hạ ngưỡng về 1 MiB như mặc định của Starlette thì bộ đếm PHẢI thấy tệp tạm,
nên phép đo không câm. Dữ liệu là byte ngẫu nhiên (hư cấu).

Chạy được trên cả hai họ Starlette mà `fastapi<1` cho phép (review của Minh trên PR #279): ca dùng parser THẬT đọc tên ngưỡng bằng
`ten_nguong()` (`spool_max_size` từ 0.46, `max_file_size` ở 0.27–0.45) thay vì gõ cứng một tên; ca mô phỏng phiên bản dùng lớp giả
truyền vào `giu_trong_ram(lop=...)`, không sửa lớp thật.
"""

from __future__ import annotations

import base64
import inspect
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from starlette.formparsers import MultiPartParser

from src.api import giu_tep_trong_ram
from src.api.gioi_han_than import TRAN_THAN_MAC_DINH
from src.api.main import app
from src.api.routes import knowledge
from src.core.config import MAX_UPLOAD_BYTES
from src.core.engine import _doc_anh

client = TestClient(app, raise_server_exceptions=False)

# Sát trần tệp: chừa 64 KiB cho phần bao multipart để không chạm trần 413 của handler.
SAT_TRAN = MAX_UPLOAD_BYTES - 64 * 1024

ROUTE_KHONG_GHI_DIA = [
    ("/tools/inventory-import", {}),
    ("/tools/partner-import", {}),
    ("/tools/product-import", {}),
    ("/knowledge/documents", {"workspace_id": "khach-hu-cau"}),
]


@pytest.fixture
def dem_tep_tam(monkeypatch):
    """Số tệp tạm trên đĩa được tạo kể từ lúc fixture bắt đầu."""
    dem = {"n": 0}
    for ten in ("TemporaryFile", "NamedTemporaryFile", "mkstemp"):
        goc = getattr(tempfile, ten)

        def boc(*a, _goc=goc, **k):
            dem["n"] += 1
            return _goc(*a, **k)

        monkeypatch.setattr(tempfile, ten, boc)
    return dem


@pytest.fixture(autouse=True)
def _kb_khong_nap_model(monkeypatch):
    """Dừng /knowledge/documents ngay sau `file.read()`: phép đo là bước phân tích multipart, không cần model embedding."""
    def dung(*a, **k):
        raise ValueError("dừng sau khi đọc tệp")

    monkeypatch.setattr(knowledge.doc_extract, "extract", dung)


def _gui(path: str, form: dict, so_byte: int):
    return client.post(path, files={"file": ("tep_hu_cau.xlsx", os.urandom(so_byte))}, data=form)


@pytest.mark.parametrize("path,form", ROUTE_KHONG_GHI_DIA, ids=[p for p, _ in ROUTE_KHONG_GHI_DIA])
@pytest.mark.parametrize("so_byte", [2 * 1024 * 1024, SAT_TRAN], ids=["2MB", "sat-tran"])
def test_tep_lon_hon_1mb_khong_tao_tep_tam(dem_tep_tam, path, form, so_byte):
    r = _gui(path, form, so_byte)
    # Handler đã đọc tệp (422 vì byte ngẫu nhiên không phải .xlsx, hoặc vì bước bóc chữ bị dừng), không bị từ chối ở trần.
    assert r.status_code == 422, (r.status_code, r.text[:200])
    assert dem_tep_tam["n"] == 0, f"{path}: tệp {so_byte} byte tạo {dem_tep_tam['n']} tệp tạm trên đĩa"


def test_doi_chung_nguong_mac_dinh_cua_starlette_thi_co_tep_tam(dem_tep_tam, monkeypatch):
    """Chứng minh bộ đếm không câm: đúng ngưỡng 1 MiB cũ thì tệp 2 MB PHẢI chạm đĩa (đây là lỗi #219 trước khi sửa)."""
    monkeypatch.setattr(MultiPartParser, NGUONG, 1024 * 1024)
    _gui("/tools/inventory-import", {}, 2 * 1024 * 1024)
    assert dem_tep_tam["n"] >= 1


# --- Parser THẬT đang cài -------------------------------------------------------------------------------------------------

NGUONG = giu_tep_trong_ram.ten_nguong()


def test_ten_nguong_la_thu_dat_co_ban_dem_cua_parser_dang_cai():
    """Tên tìm được phải đúng là thứ parser đang cài đưa vào `SpooledTemporaryFile(max_size=...)`, không chỉ là một thuộc tính trùng tên."""
    assert f"SpooledTemporaryFile(max_size=self.{NGUONG})" in inspect.getsource(MultiPartParser)


def test_nguong_giu_trong_ram_bang_tran_than_request():
    """Một phần tệp không thể lớn hơn trần thân (middleware cắt trước), nên ngưỡng >= trần là đủ để không bao giờ tràn ra đĩa."""
    assert getattr(MultiPartParser, NGUONG) >= TRAN_THAN_MAC_DINH


def test_parser_that_khong_ha_nguong_da_cao_hon(monkeypatch):
    monkeypatch.setattr(MultiPartParser, NGUONG, TRAN_THAN_MAC_DINH * 2)
    assert giu_tep_trong_ram.giu_trong_ram() == NGUONG
    assert getattr(MultiPartParser, NGUONG) == TRAN_THAN_MAC_DINH * 2


def test_parser_that_nang_nguong_thap(monkeypatch):
    monkeypatch.setattr(MultiPartParser, NGUONG, 1024 * 1024)
    assert giu_tep_trong_ram.giu_trong_ram() == NGUONG
    assert getattr(MultiPartParser, NGUONG) == TRAN_THAN_MAC_DINH


# --- Lớp giả mô phỏng từng họ Starlette (không đụng lớp thật) -------------------------------------------------------------


def _lop(**thuoc_tinh):
    return type("ParserGia", (), dict(thuoc_tinh))


MIB = 1024 * 1024


@pytest.mark.parametrize("ten", ["spool_max_size", "max_file_size"], ids=["starlette>=0.46", "starlette-0.27..0.45"])
def test_lop_gia_nang_dung_thuoc_tinh(ten):
    lop = _lop(**{ten: MIB})
    assert giu_tep_trong_ram.giu_trong_ram(lop=lop) == ten
    assert getattr(lop, ten) == TRAN_THAN_MAC_DINH


@pytest.mark.parametrize("ten", ["spool_max_size", "max_file_size"])
def test_lop_gia_khong_ha_nguong_da_cao_hon(ten):
    lop = _lop(**{ten: TRAN_THAN_MAC_DINH * 2})
    giu_tep_trong_ram.giu_trong_ram(lop=lop)
    assert getattr(lop, ten) == TRAN_THAN_MAC_DINH * 2


def test_lop_gia_co_ca_hai_ten_thi_uu_tien_ten_moi():
    """Bản nào đó có cả hai: `spool_max_size` mới là cái đặt cỡ bản đệm, `max_file_size` có thể mang nghĩa khác."""
    lop = _lop(spool_max_size=MIB, max_file_size=7)
    assert giu_tep_trong_ram.giu_trong_ram(lop=lop) == "spool_max_size"
    assert lop.spool_max_size == TRAN_THAN_MAC_DINH
    assert lop.max_file_size == 7


def test_lop_gia_khong_co_thuoc_tinh_nao_thi_dung_khong_lang_le():
    """Không thấy thuộc tính ngưỡng nào (ví dụ Starlette 0.13): không biết tệp có chạm đĩa không, nên phải ném lỗi."""
    with pytest.raises(RuntimeError, match="spool_max_size.*max_file_size"):
        giu_tep_trong_ram.giu_trong_ram(lop=_lop())


@pytest.mark.parametrize("gia_tri", [None, True, "1048576", 1.5])
@pytest.mark.parametrize("ten", ["spool_max_size", "max_file_size"])
def test_lop_gia_thuoc_tinh_sai_kieu_thi_dung(ten, gia_tri):
    with pytest.raises(RuntimeError):
        giu_tep_trong_ram.giu_trong_ram(lop=_lop(**{ten: gia_tri}))


# --- Ảnh hoá đơn: /upload, /ocr, /ocr/freight (#320) ------------------------------------------------------------------------


@pytest.fixture
def vision_gia(monkeypatch):
    """Vision giả ghi lại thứ route đưa cho nó."""
    nhan: list[str] = []

    class Gia:
        async def analyze_image(self, anh, **kw):
            nhan.append(anh)
            return "mô tả hư cấu"

        async def extract_invoice(self, anh):
            nhan.append(anh)
            return {"error": "hư cấu"}

        extract_freight_invoice = extract_invoice

    async def san_sang():
        return None

    from src.api.dependencies import runtime

    monkeypatch.setattr(runtime, "ensure_vision_runtime", san_sang)
    monkeypatch.setattr(runtime, "vision", Gia())
    return nhan


@pytest.mark.parametrize("path", ["/upload", "/ocr", "/ocr/freight"])
@pytest.mark.parametrize("so_byte", [2 * 1024 * 1024, SAT_TRAN], ids=["2MB", "sat-tran"])
def test_anh_tai_len_di_thang_toi_vision_khong_qua_tep_tam(dem_tep_tam, vision_gia, path, so_byte):
    goc = os.urandom(so_byte)
    r = client.post(path, files={"file": ("hoa_don_hu_cau.png", goc)})
    assert r.status_code == 200, (r.status_code, r.text[:200])
    assert dem_tep_tam["n"] == 0
    (anh,) = vision_gia
    assert _doc_anh(anh) == (goc, "image/png")


def test_tep_khong_phai_anh_bao_loi_khong_kem_noi_dung():
    noi_dung = base64.b64encode(b"noi dung rieng cua khach").decode()
    with pytest.raises(ValueError) as loi:
        _doc_anh(f"data:application/pdf;base64,{noi_dung}")
    assert "không phải ảnh" in str(loi.value) and noi_dung not in str(loi.value)
