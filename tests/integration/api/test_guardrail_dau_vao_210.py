"""
tests/integration/api/test_guardrail_dau_vao_210.py — trần ĐẦU VÀO ngoài trần byte (#210).

`test_gioi_han_than_210.py` canh trần BYTE của thân request. Tệp này canh thứ trần byte không chặn được: một tệp nhỏ mà tốn rất nhiều
công xử lý. Đo 04/12/2026 trên máy dev (CPU), dữ liệu hư cấu:

| Đầu vào (dưới trần 5 MB)        | Trước                                                          | Sau                                     |
|----------------------------------|----------------------------------------------------------------|-----------------------------------------|
| PDF chữ 0,31 MB, 2.000 trang     | 1.999 đoạn, nhúng khoảng 33 phút, kho tri thức khoá suốt lúc đó | 422 trước khi nhúng, kho không đổi      |
| PDF chữ 4,75 MB, 30.000 trang    | 29.999 đoạn, khoảng 8 giờ                                       | 422                                     |
| xlsx 5,15 MB, 200.000 dòng       | partner/product đọc hết: khoảng 10 giây CPU, product không trần | 422, dừng đọc ở dòng vượt trần          |

Phần cuối quét MỌI route POST bằng đầu vào độc (lồng sâu, số 5.000 chữ số, bom nén, XML khai ENTITY...) và đòi KHÔNG route nào trả 500.
Danh sách route lấy từ OpenAPI: thêm route mới là tự vào diện kiểm.
"""

from __future__ import annotations

import io
import os
import zipfile

os.environ.setdefault("ENV", "LOCAL")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api.main import app  # noqa: E402
from src.core import config, partner_import, vat_catalog  # noqa: E402
from src.core.chunking import MAX_CHARS, OVERLAP_LINES, chunk_document  # noqa: E402
from src.core.knowledge import KnowledgeBase  # noqa: E402
from tests.unit.core.test_knowledge import FakeCollection, FakeEmbedder, FakeReranker  # noqa: E402

openpyxl = pytest.importorskip("openpyxl")

client = TestClient(app, raise_server_exceptions=False)
HP = "khach-hu-cau"


@pytest.fixture(autouse=True)
def _tat_han_muc_toc_do(monkeypatch):
    # Lớp giới hạn tốc độ đọc env lúc gọi; tắt để 429 không che mã thật của từng route.
    monkeypatch.setenv("RATE_LIMIT_GPU_PER_MIN", "0")
    monkeypatch.setenv("RATE_LIMIT_TOOLS_PER_MIN", "0")


DAU_HIEU = "Quy định hư cấu về vận chuyển"


class EmbedderDem(FakeEmbedder):
    """Đếm đoạn TÀI LIỆU đã nhúng. Embedder dùng chung với `SemanticRouter`, router nhúng câu ví dụ của nó ở lần dùng đầu: không đếm."""

    def __init__(self):
        self.so_doan_da_nhung = 0

    def encode(self, texts, **kwargs):
        self.so_doan_da_nhung += sum(DAU_HIEU in t for t in texts)
        return super().encode(texts, **kwargs)


def _kb(monkeypatch, tran: int | None = None) -> tuple[KnowledgeBase, EmbedderDem]:
    if tran is not None:
        monkeypatch.setenv("KB_MAX_CHUNKS_PER_DOC", str(tran))
    emb = EmbedderDem()
    kb = KnowledgeBase(embedder=emb, reranker=FakeReranker(), collection=FakeCollection())
    from src.api import dependencies as deps
    monkeypatch.setattr(deps.runtime, "kb", kb, raising=False)
    return kb, emb


def _van_ban(so_dieu: int) -> str:
    # Mỗi điều đủ dài để thành một đoạn riêng (đoạn tối đa 1.200 ký tự).
    return "\n\n".join(f"Điều {i}. " + f"{DAU_HIEU} hàng hoá. " * 30 for i in range(1, so_dieu + 1))


# --- kho tri thức: trần số đoạn mỗi tài liệu ---------------------------------------------------------------------------


def test_kb_max_chunks_mac_dinh_va_doc_env(monkeypatch):
    monkeypatch.delenv("KB_MAX_CHUNKS_PER_DOC", raising=False)
    assert config.kb_max_chunks_per_doc() == config.KB_MAX_CHUNKS_MAC_DINH == 500
    monkeypatch.setenv("KB_MAX_CHUNKS_PER_DOC", " 120 ")
    assert config.kb_max_chunks_per_doc() == 120


@pytest.mark.parametrize("tho", ["abc", "0", "-5", "1.5", str(config.KB_MAX_CHUNKS_TRAN + 1)])
def test_kb_max_chunks_hong_thi_loi_to(monkeypatch, tho):
    monkeypatch.setenv("KB_MAX_CHUNKS_PER_DOC", tho)
    with pytest.raises(ValueError, match="KB_MAX_CHUNKS_PER_DOC"):
        config.kb_max_chunks_per_doc()


def test_kb_max_chunks_hong_thi_tu_choi_khoi_dong(monkeypatch):
    monkeypatch.setenv("KB_MAX_CHUNKS_PER_DOC", "khong-phai-so")
    with pytest.raises(ValueError, match="KB_MAX_CHUNKS_PER_DOC"):
        with TestClient(app):
            pass


def test_tai_lieu_qua_tran_doan_422_truoc_khi_nhung(monkeypatch):
    kb, emb = _kb(monkeypatch, tran=5)
    van_ban = _van_ban(12)
    assert len(chunk_document(van_ban)) > 5, "đầu vào phải thật sự vượt trần, không thì test xanh suông"
    r = client.post("/knowledge/documents", files={"file": ("quy_dinh.txt", van_ban.encode())}, data={"workspace_id": HP})
    assert r.status_code == 422
    assert "vượt trần 5 đoạn" in r.json()["detail"]
    assert emb.so_doan_da_nhung == 0, "không được nhúng đoạn nào"
    assert kb.collection.rows == {}


def test_nap_lai_ban_qua_tran_khong_xoa_ban_cu(monkeypatch):
    """Kiểm trần TRƯỚC khi xoá: nạp lại một bản quá dài mà xoá mất bản cũ rồi mới báo lỗi thì khách mất tài liệu đang dùng."""
    kb, _ = _kb(monkeypatch, tran=5)
    cu = client.post("/knowledge/documents", files={"file": ("quy_dinh.txt", _van_ban(2).encode())}, data={"workspace_id": HP})
    assert cu.status_code == 200 and cu.json()["chunks"] > 0
    truoc = dict(kb.collection.rows)
    moi = client.post("/knowledge/documents", files={"file": ("quy_dinh.txt", _van_ban(12).encode())}, data={"workspace_id": HP})
    assert moi.status_code == 422
    assert kb.collection.rows == truoc


def _dong_rat_dai(so_dong: int = 400, do_dai: int = 12_000) -> str:
    """Đầu vào review #322: mỗi dòng dài hơn MAX_CHARS nên mỗi dòng thành một đoạn, số đoạn dưới trần nhưng mỗi đoạn rất dài."""
    dong = (DAU_HIEU + " ") + "x" * (do_dai - len(DAU_HIEU) - 1)
    return "\n".join(dong for _ in range(so_dong))


def test_doan_dai_duoi_tran_so_doan_van_422_khong_nhung(monkeypatch):
    """Review #322: trần số đoạn không đo độ dài đoạn. 400 dòng x 12.000 ký tự (4,8 MB) ra 400 đoạn < 500, đoạn dài nhất 36.002 ký tự."""
    kb, emb = _kb(monkeypatch)
    van_ban = _dong_rat_dai()
    doan = chunk_document(van_ban)
    assert len(doan) <= kb._max_chunks, "đầu vào phải lọt trần số đoạn, không thì test này đo trùng test trên"
    r = client.post("/knowledge/documents", files={"file": ("dong_dai.txt", van_ban.encode())}, data={"workspace_id": HP})
    assert r.status_code == 422
    assert "ký tự" in r.json()["detail"]
    assert emb.so_doan_da_nhung == 0, "không được nhúng đoạn nào"
    assert kb.collection.rows == {}


def test_nap_lai_ban_doan_dai_khong_xoa_ban_cu(monkeypatch):
    kb, _ = _kb(monkeypatch)
    cu = client.post("/knowledge/documents", files={"file": ("dong_dai.txt", _van_ban(2).encode())}, data={"workspace_id": HP})
    assert cu.status_code == 200 and cu.json()["chunks"] > 0
    truoc = dict(kb.collection.rows)
    moi = client.post("/knowledge/documents", files={"file": ("dong_dai.txt", _dong_rat_dai().encode())}, data={"workspace_id": HP})
    assert moi.status_code == 422
    assert kb.collection.rows == truoc


@pytest.mark.parametrize("vuot, ma", [(0, 200), (1, 422)])
def test_tran_ky_tu_bien_dung_tran_nap_them_mot_ky_tu_422(monkeypatch, vuot, ma):
    """Biên của trần ký tự (review #322 của Thành): tổng đúng bằng trần thì nạp, thêm 1 ký tự thì 422. Đổi `>` thành `>=` là đỏ.
    Một dòng duy nhất dài hơn MAX_CHARS thành đúng một đoạn dài bằng cả dòng, nên tổng ký tự nhúng = độ dài dòng."""
    tran = 5
    kb, emb = _kb(monkeypatch, tran=tran)
    tran_ky_tu = tran * (1 + OVERLAP_LINES) * (MAX_CHARS + 1)
    dong = (DAU_HIEU + " ") + "x" * (tran_ky_tu + vuot - len(DAU_HIEU) - 1)
    doan = chunk_document(dong)
    assert len(doan) == 1 and sum(len(c.text) for c in doan) == tran_ky_tu + vuot, "dựng sai đầu vào: phải là một đoạn dài đúng trần + vuot"
    r = client.post("/knowledge/documents", files={"file": ("bien.txt", dong.encode())}, data={"workspace_id": HP})
    assert r.status_code == ma, r.json()
    if ma == 200:
        assert emb.so_doan_da_nhung == 1
    else:
        assert "ký tự" in r.json()["detail"] and emb.so_doan_da_nhung == 0 and kb.collection.rows == {}


@pytest.mark.parametrize("do_dai", [200, 400, 800, 1_150, MAX_CHARS])
@pytest.mark.parametrize("cach_dong", ["\n", "\n\n"])
def test_dong_khong_qua_max_chars_khong_bao_gio_cham_tran_ky_tu(monkeypatch, do_dai, cach_dong):
    """Phần chồng lấn được chép sang đoạn sau, nên `trần đoạn x MAX_CHARS` chặn nhầm văn bản có đoạn văn dài (đo: 1,5-2,9 lần).
    Bất biến: dòng nào cũng <= MAX_CHARS và số đoạn lọt trần thì trần ký tự không được chặn, kể cả dòng dài đúng MAX_CHARS."""
    tran = 5
    kb, emb = _kb(monkeypatch, tran=tran)
    dong = (DAU_HIEU + " ") + "x" * (do_dai - len(DAU_HIEU) - 1)
    so_dong = 1
    while len(chunk_document(cach_dong.join([dong] * (so_dong + 1)))) <= tran:
        so_dong += 1
    van_ban = cach_dong.join([dong] * so_dong)
    # Ca xấu nhất: tài liệu dài nhất còn lọt trần số đoạn (có dòng trắng thì số đoạn nhảy 2 một lần, không chạm đúng trần).
    assert len(chunk_document(van_ban)) <= tran < len(chunk_document(cach_dong.join([dong] * (so_dong + 1))))
    assert len(chunk_document(van_ban)) >= tran - 1
    r = client.post("/knowledge/documents", files={"file": ("doan_van.txt", van_ban.encode())}, data={"workspace_id": HP})
    assert r.status_code == 200, r.json()


def test_tai_lieu_dung_tran_van_nap(monkeypatch):
    kb, emb = _kb(monkeypatch, tran=5)
    van_ban = _van_ban(3)
    so = len(chunk_document(van_ban))
    assert so <= 5
    r = client.post("/knowledge/documents", files={"file": ("ngan.txt", van_ban.encode())}, data={"workspace_id": HP})
    assert r.status_code == 200 and r.json()["chunks"] == so == emb.so_doan_da_nhung


def test_cau_hoi_tra_kho_qua_tran_422_khong_cham_kho(monkeypatch):
    from src.core.config import LICH_SU_TOI_DA_KY_TU
    kb, emb = _kb(monkeypatch)
    goi = {"n": 0}
    monkeypatch.setattr(kb, "search", lambda *a, **k: goi.__setitem__("n", goi["n"] + 1) or [])
    dai = client.post("/knowledge/search", json={"workspace_id": HP, "query": "a" * (LICH_SU_TOI_DA_KY_TU + 1)})
    assert dai.status_code == 422 and goi["n"] == 0
    vua = client.post("/knowledge/search", json={"workspace_id": HP, "query": "a" * LICH_SU_TOI_DA_KY_TU})
    assert vua.status_code == 200 and goi["n"] == 1, "đúng trần của /chat thì phải nhận: /chat đem chính message đi tra kho"


# --- xlsx: trần dòng, dừng đọc sớm -------------------------------------------------------------------------------------


def _xlsx(so_dong: int, tieu_de: list[str]) -> bytes:
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("Sheet")
    ws.append(tieu_de)
    for i in range(so_dong):
        ws.append([f"M{i}", f"Hàng hư cấu {i}", "cái", 1000])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


@pytest.mark.parametrize("path,module,ten", [
    ("/tools/partner-import", partner_import, "_MAX_ROWS"),
    ("/tools/product-import", vat_catalog, "TRAN_DONG_BANG_DANH_MUC"),
])
def test_xlsx_qua_tran_dong_422_khong_cat_lang_le(monkeypatch, path, module, ten):
    """Trước #210: partner đọc hết rồi cắt bớt kèm cảnh báo (vẫn 200, danh sách thiếu mà trông như đủ); product không có trần."""
    monkeypatch.setattr(module, ten, 5)
    r = client.post(path, files={"file": ("a.xlsx", _xlsx(20, ["Mã", "Tên", "Đơn vị tính", "Giá"]))})
    assert r.status_code == 422, r.text[:300]
    assert "quá 5 dòng" in r.json()["detail"]


def test_ba_importer_dung_chung_mot_tran_dong():
    from src.core import doc_xlsx, inventory_import
    assert inventory_import._MAX_ROWS == partner_import._MAX_ROWS == doc_xlsx.TRAN_DONG_BANG_DANH_MUC
    assert vat_catalog.TRAN_DONG_BANG_DANH_MUC is doc_xlsx.TRAN_DONG_BANG_DANH_MUC


# --- quét mọi route POST: đầu vào độc không bao giờ ra 500 --------------------------------------------------------------


def _route(loai: str) -> list[str]:
    ra = []
    for path, ops in app.openapi()["paths"].items():
        op = ops.get("post")
        if op and loai in (op.get("requestBody") or {}).get("content", {}):
            ra.append(path)
    return sorted(ra)


ROUTE_JSON = _route("application/json")
ROUTE_TEP = _route("multipart/form-data")

THAN_JSON_DOC = {
    "long-sau-100k": b"[" * 100_000 + b"]" * 100_000,
    "so-5000-chu-so": b'{"x": ' + b"9" * 5000 + b"}",   # Python từ chối đổi chuỗi số > 4.300 chữ số
    "khong-phai-utf8": b"\xff\xfe{",
    "nan": b'{"x": NaN}',
}


def test_quet_khong_rong():
    assert len(ROUTE_JSON) >= 10 and len(ROUTE_TEP) >= 5, "parametrize trên danh sách rỗng là xanh suông"


@pytest.mark.parametrize("ten", sorted(THAN_JSON_DOC))
@pytest.mark.parametrize("path", ROUTE_JSON)
def test_json_doc_khong_500(path, ten):
    r = client.post(path, content=THAN_JSON_DOC[ten], headers={"content-type": "application/json"})
    assert r.status_code < 500, (r.status_code, r.text[:200])
    assert r.status_code in (400, 401, 413, 422), r.status_code


def _zip_bom() -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", b"<a>" + b" " * (50 * 1024 * 1024) + b"</a>")
    return b.getvalue()


_XML_BOM = (
    b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;"><!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">]><HDon>&d;</HDon>'
)

TEP_DOC = {
    "rong": ("a.xlsx", lambda: b""),
    "rac": ("a.xlsx", lambda: os.urandom(64 * 1024)),
    "zip-bom": ("a.xlsx", _zip_bom),
    "xml-entity": ("a.xml", lambda: _XML_BOM),
    "pdf-hong": ("a.pdf", lambda: b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF"),
    "docx-hong": ("a.docx", lambda: b"PK\x03\x04hong"),
}


@pytest.fixture(scope="module")
def tep_doc():
    return {k: (ten, f()) for k, (ten, f) in TEP_DOC.items()}


@pytest.mark.parametrize("ten", sorted(TEP_DOC))
@pytest.mark.parametrize("path", ROUTE_TEP)
def test_tep_doc_khong_500(monkeypatch, tep_doc, path, ten):
    _kb(monkeypatch)
    ten_tep, du = tep_doc[ten]
    form = {"workspace_id": HP} if path.startswith("/knowledge") else {}
    r = client.post(path, files={"file": (ten_tep, du)}, data=form)
    assert r.status_code < 500, (r.status_code, r.text[:200])
