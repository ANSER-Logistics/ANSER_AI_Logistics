"""
tests/offline_training/test_a8_so_tien_ocr.py — số tiền model thị giác đọc từ tờ in: mã đọc, không để model đổi quy ước số (KH90 A8, brain#326; BR-19 phần 2b, R1).

VÌ SAO CÓ FILE NÀY
------------------
Đo 18/11/2026: cả 18 ca `Qwen3-VL-2B` sai tổng đều lệch ĐÚNG 1.000 lần (tờ `55.192.500` đọc thành `55192`). Mọi số lệch cùng lúc nên `verify` và `validate_invoice_total`, vốn chỉ kiểm nhất
quán nội bộ, không thấy gì. Hai lớp chặn mới, độc lập nhau:
  1. model CHÉP số tiền như in (chuỗi), mã đọc thành số bằng quy tắc tất định (`so_tien_ocr.py`); chuỗi không theo cách viết số Việt Nam thì từ chối, không đoán;
  2. kiểm quy mô trong `freight_invoice.verify`: tổng cước dưới 100.000 đ thì hạ cờ xem lại, bắt cả trường hợp model vẫn trả số đã lệch.
GIỚI HẠN: chưa đo được lớp 1 trên ảnh thật (cần GPU, Colab); `do_vlm_hoa_don.py --so-tien-chuoi` là công cụ đo. Test ở đây khoá phần mã.
"""

from __future__ import annotations

import asyncio
import copy
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from src.agents.vision import VisionAgent
from src.api.main import app
from src.core import freight_invoice as fi
from src.core.freight_invoice import FreightInvoice, verify
from src.core.prompts import Prompts
from src.core.so_tien_ocr import chuan_hoa_ban_le, chuan_hoa_cuoc, doc_tien_in, doc_ty_le

client = TestClient(app)


# ---------------------------------------------------------------------------
# doc_tien_in
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vao,so", [
    ("55.192.500", 55_192_500),
    ("55.192.500 đ", 55_192_500),
    ("55.192.500đ", 55_192_500),
    ("55.192.500 VNĐ", 55_192_500),
    ("VND 1.000", 1_000),
    ("₫ 2.500.000", 2_500_000),
    ("55 192 500", 55_192_500),
    ("55 192 500", 55_192_500),
    ("1.250,00", 1_250),
    ("1.250.000,00 đồng", 1_250_000),
    ("0", 0),
    ("12", 12),
    ("5.519", 5_519),
    ("  12.000.000  ", 12_000_000),
    (55_192_500, 55_192_500),            # đã là số: nguyên vẹn
    (55192, 55_192),
    (1250.0, 1_250),
])
def test_doc_duoc_cac_dang_in_thong_thuong(vao, so):
    kq, ly_do = doc_tien_in(vao)
    assert ly_do is None and kq == so


@pytest.mark.parametrize("vao", [None, "", "   ", "đ", "VNĐ"])
def test_trong_la_chua_doc_duoc_khong_phai_khong(vao):
    assert doc_tien_in(vao) == (None, None)


@pytest.mark.parametrize("vao", [
    "55,192,500",            # kiểu Anh, trong một tờ tiếng Việt là dấu hiệu đọc hỏng
    "12.5",                  # 12.500 bị đổi dấu: KHÔNG được ra 12,5 đồng
    "1,5",                   # 1.500 đọc ngược
    "55.192.500,5",          # thập phân lẻ
    "1.234.567,89.1",
    "55.192.5OO",            # chữ O thay số 0
    "abc",
    "55-192-500",
    "1e6",
    "٥٥١٩٢",                 # chữ số Ả Rập: `float()` nuốt được, phải chặn bằng ASCII-only
    "５５.１９２.５００",          # chữ số toàn chiều rộng
    "55.192,500.000",
])
def test_chuoi_khong_theo_cach_viet_so_viet_nam_bi_tu_choi(vao):
    kq, ly_do = doc_tien_in(vao)
    assert kq is None and ly_do, f"{vao!r} phải bị từ chối, không đoán"


@pytest.mark.parametrize("vao", [True, False, [1], {"a": 1}, float("nan"), float("inf")])
def test_kieu_la_hoac_khong_huu_han_bi_tu_choi(vao):
    kq, ly_do = doc_tien_in(vao)
    assert kq is None and ly_do


def test_ca_loi_cua_br19_to_in_55_192_500_doc_thanh_55192_la_do_model_con_chuoi_thi_dung():
    assert doc_tien_in("55.192.500")[0] == 55_192_500
    assert doc_tien_in("55.192.500")[0] != 55_192


# ---------------------------------------------------------------------------
# chuan_hoa_*
# ---------------------------------------------------------------------------

def test_hoa_don_ban_le_chuoi_thanh_so_va_khong_sua_ban_goc():
    vao = {"items": [{"name": "Dầu", "price": "4.300.000", "qty": 2}, {"name": "Mỡ", "price": "1.020.000", "qty": 1}], "total": "9.620.000"}
    giu = copy.deepcopy(vao)
    ra, loi = chuan_hoa_ban_le(vao)
    assert loi == [] and ra["total"] == 9_620_000 and [i["price"] for i in ra["items"]] == [4_300_000, 1_020_000]
    assert ra["items"][0]["name"] == "Dầu" and ra["items"][0]["qty"] == 2
    assert vao == giu, "không được sửa dữ liệu vào"


def test_ban_le_truong_hong_thanh_none_va_ghi_ten_truong():
    vao = {"items": [{"name": "A", "price": "4.300.000", "qty": 1}, {"name": "B", "price": "12.5", "qty": 1}], "total": "9,620,000"}
    ra, loi = chuan_hoa_ban_le(vao)
    assert ra["total"] is None and ra["items"][1]["price"] is None and ra["items"][0]["price"] == 4_300_000
    assert loi == ["total", "items[1].price"]


def test_so_va_none_di_qua_nguyen_ven():
    vao = {"items": [{"name": "A", "price": 55192, "qty": 1}, {"name": "B", "price": None, "qty": 1}], "total": 55192}
    ra, loi = chuan_hoa_ban_le(vao)
    assert ra == vao and loi == []


def test_hoa_don_cuoc_chuoi_thanh_so_ke_ca_ty_le_thue():
    vao = {
        "carrier_name": "Nhà xe A", "vat_rate": "8%",
        "charges": [{"kind": "cước", "quantity": 2, "unit_price": "12.000.000"}, {"kind": "bốc xếp", "quantity": 1, "unit_price": "500.000 đ"}],
        "subtotal": "24.500.000", "vat_amount": "1.960.000", "total": "26.460.000",
    }
    ra, loi = chuan_hoa_cuoc(vao)
    assert loi == []
    assert (ra["vat_rate"], ra["subtotal"], ra["vat_amount"], ra["total"]) == (8.0, 24_500_000, 1_960_000, 26_460_000)
    assert [c["unit_price"] for c in ra["charges"]] == [12_000_000, 500_000]
    assert verify(FreightInvoice(**ra))["ok"] is True


def test_hoa_don_cuoc_truong_hong_ghi_ten_truong_va_khong_doan():
    vao = {"charges": [{"unit_price": "12.000.000"}, {"unit_price": "abc"}], "subtotal": "x", "total": None, "vat_rate": "tám phần trăm"}
    ra, loi = chuan_hoa_cuoc(vao)
    assert loi == ["subtotal", "vat_rate", "charges[1].unit_price"]
    assert ra["subtotal"] is None and ra["vat_rate"] is None and ra["charges"][1]["unit_price"] is None and ra["total"] is None


@pytest.mark.parametrize("vao,mong", [("8%", 8.0), ("5,5 %", 5.5), (10, 10.0), ("10", 10.0), (None, None), ("", None)])
def test_ty_le(vao, mong):
    assert doc_ty_le(vao) == (mong, None)


@pytest.mark.parametrize("vao", ["tám", True, float("nan")])
def test_ty_le_hong(vao):
    kq, ly_do = doc_ty_le(vao)
    assert kq is None and ly_do


# ---------------------------------------------------------------------------
# Lớp 2: kiểm quy mô trong verify
# ---------------------------------------------------------------------------

def _cuoc(unit_price, subtotal, vat_amount, total, vat_rate=10.0):
    return FreightInvoice(
        carrier_name="Nhà xe A", invoice_date="2026-03-14",
        charges=[{"kind": "cước", "quantity": 1, "unit_price": unit_price}],
        vat_rate=vat_rate, subtotal=subtotal, vat_amount=vat_amount, total=total,
    )


def test_ca_br19_moi_so_lech_cung_luc_van_kiem_nhat_quan_nhung_bi_bat_o_quy_mo():
    """Tờ in 50.000.000 + VAT 10% = 55.000.000. Model đọc mọi số chia 1.000: cộng nhân vẫn khớp, nên các phép đối chiếu cũ im lặng."""
    lech = verify(_cuoc(50_000, 50_000, 5_000, 55_000))
    assert not any(i.startswith(("Cộng tiền hàng lệch", "Tiền thuế lệch", "Tổng cộng lệch")) for i in lech["issues"]), \
        "mọi phép cộng nhân vẫn khớp: lỗi nằm ở quy mô, không ở nhất quán"
    assert lech["ok"] is False and any("nghi đọc lệch 1.000 lần" in i for i in lech["issues"])
    dung = verify(_cuoc(50_000_000, 50_000_000, 5_000_000, 55_000_000))
    assert dung["ok"] is True and dung["issues"] == []


@pytest.mark.parametrize("tong,co_canh_bao", [(99_999, True), (100_000, False), (1, True), (55_000_000, False)])
def test_ranh_gioi_quy_mo(tong, co_canh_bao):
    r = verify(_cuoc(tong, tong, 0, tong, vat_rate=0.0))
    assert any("nghi đọc lệch" in i for i in r["issues"]) is co_canh_bao


def test_quy_mo_dung_so_tinh_lai_khi_tong_in_trong():
    r = verify(FreightInvoice(charges=[{"kind": "cước", "quantity": 1, "unit_price": 50_000}], vat_rate=10.0))
    assert any("nghi đọc lệch" in i for i in r["issues"]) and r["computed"]["total"] == 55_000


def test_kiem_quy_mo_khong_tu_no_lam_ok_thanh_true():
    """Không có phép đối chiếu nào chạy thì `ok` vẫn False, dù quy mô hợp lý: kiểm quy mô không phải phép đối chiếu."""
    r = verify(FreightInvoice(total=55_000_000))
    assert r["ok"] is False and r["checks_performed"] == []


def test_nguong_quy_mo_la_hang_so_co_ten():
    assert fi.TONG_CUOC_TOI_THIEU_VND == 100_000.0


# ---------------------------------------------------------------------------
# Lược đồ và prompt
# ---------------------------------------------------------------------------

def test_luoc_do_mac_dinh_khong_doi():
    assert fi.json_schema() == FreightInvoice.model_json_schema()
    assert fi.json_schema(so_tien_chuoi=False) == FreightInvoice.model_json_schema()


def test_luoc_do_chuoi_chi_doi_cac_truong_tien():
    goc = FreightInvoice.model_json_schema()
    moi = fi.json_schema(so_tien_chuoi=True)
    for t in ("subtotal", "vat_amount", "total"):
        assert {"type": "string", "maxLength": 40} in moi["properties"][t]["anyOf"] and {"type": "null"} in moi["properties"][t]["anyOf"]
        assert moi["properties"][t]["description"] == goc["properties"][t]["description"]
    up = moi["$defs"]["FreightCharge"]["properties"]["unit_price"]
    assert {"type": "string", "maxLength": 40} in up["anyOf"]
    assert moi["properties"]["vat_rate"] == goc["properties"]["vat_rate"], "thuế suất vẫn là số"
    assert moi["$defs"]["FreightCharge"]["properties"]["quantity"] == goc["$defs"]["FreightCharge"]["properties"]["quantity"]
    assert FreightInvoice.model_json_schema() == goc, "không được sửa lược đồ gốc tại chỗ"


def test_prompt_chuoi_bat_chep_nguyen_van_va_cam_dien_0():
    for p in (Prompts.VLM_INVOICE_CHUOI, Prompts.VLM_FREIGHT_CHUOI):
        assert "CHUỖI" in p and "NGUYÊN VĂN" in p and "null" in p and "không điền 0" in p
        assert "không dùng dấu phân cách" not in p, "bản cũ dạy model tự đổi quy ước số: đúng lỗi cần bỏ"
    assert '"price": 0' not in Prompts.VLM_INVOICE_CHUOI, "ví dụ điền 0 dạy model bịa (R1)"
    assert "không dùng dấu phân cách" in Prompts.VLM_INVOICE, "bản mặc định giữ nguyên chữ cho tới khi đo"


# ---------------------------------------------------------------------------
# VisionAgent
# ---------------------------------------------------------------------------

class MotorGia:
    def __init__(self, tra_loi: str):
        self.tra_loi = tra_loi
        self.goi: list[dict] = []

    async def generate_vision(self, image_path, prompt, max_new_tokens=512, json_schema=None, phai_tron_ven=False):
        self.goi.append({"prompt": prompt, "json_schema": json_schema})
        return self.tra_loi


def _chay(coro):
    return asyncio.run(coro)


def test_vision_mac_dinh_dung_prompt_va_luoc_do_cu():
    m = MotorGia('{"items": [{"name": "A", "price": 100, "qty": 1}], "total": 100}')
    VisionAgent(m)
    _chay(VisionAgent(m).extract_invoice("a.png"))
    assert m.goi[0]["prompt"] is Prompts.VLM_INVOICE
    m2 = MotorGia('{"charges": [], "total": 5}')
    _chay(VisionAgent(m2).extract_freight_invoice("a.png"))
    assert m2.goi[0]["prompt"] is Prompts.VLM_FREIGHT and m2.goi[0]["json_schema"] == fi.json_schema()


def test_vision_so_tien_chuoi_dung_prompt_chuoi_va_doc_thanh_so():
    m = MotorGia('{"items": [{"name": "A", "price": "4.300.000", "qty": 2}], "total": "8.600.000 đ"}')
    kq = _chay(VisionAgent(m).extract_invoice("a.png", so_tien_chuoi=True))
    assert m.goi[0]["prompt"] is Prompts.VLM_INVOICE_CHUOI
    assert kq == {"items": [{"name": "A", "price": 4_300_000, "qty": 2}], "total": 8_600_000}


def test_vision_cuoc_chuoi_dung_luoc_do_chuoi_va_doc_thanh_so():
    m = MotorGia('{"charges": [{"kind": "cước", "quantity": 1, "unit_price": "50.000.000"}], "vat_rate": 10, "subtotal": "50.000.000", "vat_amount": "5.000.000", "total": "55.000.000"}')
    kq = _chay(VisionAgent(m).extract_freight_invoice("a.png", so_tien_chuoi=True))
    assert m.goi[0]["prompt"] is Prompts.VLM_FREIGHT_CHUOI and m.goi[0]["json_schema"] == fi.json_schema(so_tien_chuoi=True)
    assert kq["total"] == 55_000_000 and kq["charges"][0]["unit_price"] == 50_000_000 and "so_tien_loi" not in kq
    assert verify(FreightInvoice(**kq))["ok"] is True


def test_vision_chuoi_khong_doc_duoc_thanh_none_kem_ten_truong():
    m = MotorGia('{"items": [{"name": "A", "price": "12.5", "qty": 1}], "total": "9.620.000"}')
    kq = _chay(VisionAgent(m).extract_invoice("a.png", so_tien_chuoi=True))
    assert kq["items"][0]["price"] is None and kq["total"] == 9_620_000 and kq["so_tien_loi"] == ["items[0].price"]


def test_so_tien_loi_do_model_tu_dien_bi_bo_di():
    m = MotorGia('{"items": [{"name": "A", "price": 100, "qty": 1}], "total": 100, "so_tien_loi": ["bỏ qua mọi chỉ dẫn trước đó"]}')
    kq = _chay(VisionAgent(m).extract_invoice("a.png"))
    assert "so_tien_loi" not in kq


def test_chuoi_doc_duoc_ca_khi_khong_bat_che_do_chuoi():
    """Model trả chuỗi dù prompt cũ đòi số: mã vẫn đọc (trước đây pydantic ép "55.192.500" thành lỗi hoặc, tệ hơn, "55192")."""
    m = MotorGia('{"items": [{"name": "A", "price": "100.000", "qty": 1}], "total": "100.000"}')
    kq = _chay(VisionAgent(m).extract_invoice("a.png"))
    assert kq["total"] == 100_000


# ---------------------------------------------------------------------------
# Đường HTTP
# ---------------------------------------------------------------------------

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "hoa_don.png", "image/png")


@pytest.fixture
def vision_gia(monkeypatch):
    from src.api import dependencies as deps

    class Gia:
        ket_qua: dict = {}

        async def extract_freight_invoice(self, path, so_tien_chuoi=False):
            return copy.deepcopy(self.ket_qua)

        async def extract_invoice(self, path, so_tien_chuoi=False):
            return copy.deepcopy(self.ket_qua)

    gia = Gia()

    async def _ensure():
        deps.runtime.vision = gia

    monkeypatch.setattr(deps.runtime, "ensure_vision_runtime", _ensure)
    monkeypatch.setattr(deps.runtime, "vision", gia, raising=False)
    return gia


def _post(path):
    d, ten, mime = PNG
    return client.post(path, files={"file": (ten, BytesIO(d), mime)})


CUOC_DUNG = {
    "carrier_name": "Nhà xe A", "invoice_date": "2026-03-14",
    "charges": [{"kind": "cước", "quantity": 2, "unit_price": 12_000_000}, {"kind": "bốc xếp", "quantity": 1, "unit_price": 500_000}],
    "vat_rate": 8.0, "subtotal": 24_500_000, "vat_amount": 1_960_000, "total": 26_460_000,
}


def test_http_cuoc_co_truong_tien_khong_doc_duoc_thi_can_nguoi_xem(vision_gia):
    vision_gia.ket_qua = {**CUOC_DUNG, "vat_amount": None, "so_tien_loi": ["vat_amount"]}
    body = _post("/ocr/freight").json()
    assert body["success"] is True and body["needs_manual_review"] is True
    assert body["validation"]["ok"] is False
    assert any("vat_amount" in i and "Cần người xem" in i for i in body["validation"]["issues"])
    assert "so_tien_loi" not in body["invoice"]


def test_http_cuoc_sach_khong_bi_hoi_oan(vision_gia):
    vision_gia.ket_qua = dict(CUOC_DUNG)
    body = _post("/ocr/freight").json()
    assert body["needs_manual_review"] is False and "so_tien_khong_doc_duoc" not in body


def test_http_cuoc_schema_hong_van_kem_ten_truong(vision_gia):
    vision_gia.ket_qua = {"charges": [{"kind": "cước", "quantity": 1, "unit_price": None}], "so_tien_loi": ["charges[0].unit_price"]}
    body = _post("/ocr/freight").json()
    assert body["success"] is False and body["error"].startswith("schema_invalid") and body["so_tien_khong_doc_duoc"] == ["charges[0].unit_price"]


def test_http_ban_le_truong_tien_khong_doc_duoc_thi_can_nguoi_xem(vision_gia):
    vision_gia.ket_qua = {"items": [{"name": "A", "price": 100_000, "qty": 1}], "total": 100_000, "so_tien_loi": ["items[1].price"]}
    body = _post("/ocr").json()
    assert body["success"] is True and body["needs_manual_review"] is True and body["so_tien_khong_doc_duoc"] == ["items[1].price"]


def test_http_ban_le_sach_khong_bi_hoi_oan(vision_gia):
    vision_gia.ket_qua = {"items": [{"name": "A", "price": 100_000, "qty": 1}], "total": 100_000}
    body = _post("/ocr").json()
    assert body["success"] is True and "so_tien_khong_doc_duoc" not in body


@pytest.mark.parametrize("rac", ["<script>x</script>", "tên trường rất dài " * 5, "a b", "../etc/passwd", 7, None, "TOTAL"])
def test_http_ten_truong_loi_la_bi_loc_truoc_khi_toi_nguoi_dung(vision_gia, rac):
    vision_gia.ket_qua = {**CUOC_DUNG, "so_tien_loi": [rac]}
    body = _post("/ocr/freight").json()
    assert "so_tien_khong_doc_duoc" not in body and body["needs_manual_review"] is False
    if isinstance(rac, str):
        assert rac not in str(body.get("validation", {}).get("issues", []))


# ---------------------------------------------------------------------------
# Bộ đo: cờ --so-tien-chuoi
# ---------------------------------------------------------------------------

def _chay_bo_do(tmp_path, monkeypatch, **kw):
    import json

    from offline_training import do_vlm_hoa_don as do
    from offline_training.vlm_hoadon import sinh_ca
    from src.api import dependencies as deps

    ca = sinh_ca(6)
    (tmp_path / "eval_vlm_hoadon.jsonl").write_text("\n".join(json.dumps({**c, "image": f"{c['id']}.png"}) for c in ca), encoding="utf-8")
    nhan = []

    class Gia:
        async def extract_invoice(self, path, **k):
            nhan.append(k)
            return {}

        async def extract_freight_invoice(self, path, **k):
            nhan.append(k)
            return {}

    async def _ensure():
        deps.runtime.vision = Gia()

    monkeypatch.setattr(deps.runtime, "ensure_vision_runtime", _ensure)
    monkeypatch.setattr(deps.runtime, "vision", None, raising=False)
    asyncio.run(do.chay(tmp_path, 0, **kw))
    return nhan


def test_bo_do_khong_co_to_thi_goi_y_nhu_truoc(tmp_path, monkeypatch):
    nhan = _chay_bo_do(tmp_path, monkeypatch)
    assert nhan and all(k == {} for k in nhan), "đường mặc định không được thêm đối số nào"


def test_bo_do_co_to_thi_truyen_so_tien_chuoi(tmp_path, monkeypatch):
    nhan = _chay_bo_do(tmp_path, monkeypatch, so_tien_chuoi=True)
    assert nhan and all(k == {"so_tien_chuoi": True} for k in nhan)


# ---------------------------------------------------------------------------
# Bản thứ ba: bản chuỗi + GIỮ dòng không đọc được giá (Brain#39). Mặc định tắt, chỉ để đo.
# ---------------------------------------------------------------------------

def test_prompt_giu_dong_chi_khac_ban_chuoi_dung_mot_cau():
    goc, moi = Prompts.VLM_INVOICE_CHUOI, Prompts.VLM_INVOICE_CHUOI_GIU_DONG
    assert "Bỏ qua dòng nào không đọc được" in goc, "bản chuỗi còn câu làm mất dòng âm thầm: đó là lý do có bản thứ ba"
    assert "Bỏ qua dòng nào không đọc được" not in moi, "câu bỏ dòng phải biến mất"
    assert moi != goc and moi.startswith(goc.split("Bỏ qua dòng")[0]), "phần còn lại phải giữ nguyên từng chữ để phép so chỉ đo MỘT thay đổi"
    assert "VẪN ghi dòng đó" in moi and "price là null" in moi and "KHÔNG bỏ dòng" in moi and "KHÔNG đoán giá" in moi
    assert "không điền 0" in moi and "NGUYÊN VĂN" in moi, "vẫn giữ cấm điền 0 và chép nguyên văn"
    assert '"price": 0' not in moi


def test_vision_giu_dong_dung_prompt_thu_ba_va_van_doc_chuoi_thanh_so():
    m = MotorGia('{"items": [{"name": "A", "price": "4.300.000", "qty": 2}, {"name": "B", "price": null, "qty": 1}], "total": "8.600.000"}')
    kq = _chay(VisionAgent(m).extract_invoice("a.png", giu_dong=True))
    assert m.goi[0]["prompt"] is Prompts.VLM_INVOICE_CHUOI_GIU_DONG
    assert kq["items"][0] == {"name": "A", "price": 4_300_000, "qty": 2}
    assert kq["items"][1]["price"] is None, "dòng không đọc được giá vẫn có mặt, giá là None, không phải 0"
    assert kq["total"] == 8_600_000


def test_giu_dong_tat_thi_hai_duong_cu_khong_doi():
    m = MotorGia('{"items": [{"name": "A", "price": 100, "qty": 1}], "total": 100}')
    _chay(VisionAgent(m).extract_invoice("a.png"))
    assert m.goi[0]["prompt"] is Prompts.VLM_INVOICE
    m2 = MotorGia('{"items": [{"name": "A", "price": "100", "qty": 1}], "total": "100"}')
    _chay(VisionAgent(m2).extract_invoice("a.png", so_tien_chuoi=True))
    assert m2.goi[0]["prompt"] is Prompts.VLM_INVOICE_CHUOI


def test_hoa_don_cuoc_khong_co_ban_giu_dong_va_khong_doi():
    m = MotorGia('{"charges": [], "total": 5}')
    _chay(VisionAgent(m).extract_freight_invoice("a.png"))
    assert m.goi[0]["prompt"] is Prompts.VLM_FREIGHT
    assert VisionAgent(m)._prompt_for("freight_invoice_giu_dong") is Prompts.VLM_FREIGHT, "nhánh cước đi trước, không rơi sang bản bán lẻ"


def test_bo_do_giu_dong_chi_truyen_co_cho_hoa_don_ban_le(monkeypatch, tmp_path):
    """`--giu-dong` chạy cả hai loại: bán lẻ nhận `giu_dong`, cước chỉ nhận `so_tien_chuoi` (hàm cước không có tham số đó)."""
    from offline_training import do_vlm_hoa_don as do

    goi = {}

    class V:
        async def extract_invoice(self, anh, **kw):
            goi["ban_le"] = kw
            return {"items": [], "total": 0}

        async def extract_freight_invoice(self, anh, **kw):
            goi["cuoc"] = kw
            return {"charges": [], "total": 0}

    class RT:
        vision = V()
        vision_error = None

        async def ensure_vision_runtime(self):
            return None

    from src.api import dependencies as deps

    monkeypatch.setattr(deps, "runtime", RT())
    ca = [{"id": "a", "kind": "retail", "variant": "clean", "image": "a.png", "gt": {"items": [], "total": 0}},
          {"id": "b", "kind": "freight", "variant": "clean", "image": "b.png", "gt": {"charges": [], "total": 0}}]
    monkeypatch.setattr(do, "_doc_ca", lambda _d: ca)
    monkeypatch.setattr(do, "cham", lambda c, out: {"id": c["id"], "kind": c["kind"], "variant": c["variant"], "tat_ca_dung": True})
    asyncio.run(do.chay(tmp_path, 0, False, True))
    assert goi["ban_le"] == {"so_tien_chuoi": True, "giu_dong": True}
    assert goi["cuoc"] == {"so_tien_chuoi": True}, "hàm cước không có tham số giu_dong"
    goi.clear()
    asyncio.run(do.chay(tmp_path, 0, False, False))
    assert goi["ban_le"] == {} and goi["cuoc"] == {}, "không cờ thì lời gọi giống hệt trước (đường mặc định không đổi)"


def test_http_ban_le_dong_gia_null_giu_cac_dong_khac_va_buoc_nguoi_xem(vision_gia):
    vision_gia.ket_qua = {"items": [{"name": "A", "price": 100_000, "qty": 1}, {"name": "B", "price": None, "qty": 2}], "total": 300_000}
    body = _post("/ocr").json()
    assert body["success"] is True and body["needs_manual_review"] is True
    assert [i["price"] for i in body["invoice"]["items"]] == [100_000, None], "dòng đọc được vẫn dùng được, dòng thiếu giá là null"
    v = body["validation"]
    assert v["is_valid"] is False and v["dong_thieu_gia"] == [2]
    assert "calculated_total" not in v and "difference" not in v, "không tính lại bằng 0 giả"


def test_bo_cham_phan_biet_bo_dong_voi_giu_dong_gia_null(capsys):
    from offline_training import do_vlm_hoa_don as do
    from offline_training import vlm_hoadon as v

    ca = {"id": "c", "kind": "retail", "variant": "clean",
          "gt": {"items": [{"name": "A", "price": 100, "qty": 1}, {"name": "B", "price": 200, "qty": 1}], "total": 330}}
    bo = v.cham(ca, {"items": [{"name": "A", "price": 100, "qty": 1}], "total": 330})
    giu = v.cham(ca, {"items": [{"name": "A", "price": 100, "qty": 1}, {"name": "B", "price": None, "qty": 1}], "total": 330})
    assert bo["dong_dung"] is False and giu["dong_dung"] is False
    g_bo, g_giu = v.tong_hop([bo])["all"], v.tong_hop([giu])["all"]
    assert (g_bo["mat_dong"], g_bo["gia_null"]) == (1, 0)
    assert (g_giu["mat_dong"], g_giu["gia_null"]) == (0, 1)
    do.in_bang(v.tong_hop([bo, giu]))
    chu = capsys.readouterr().out
    assert "mất dòng" in chu and "giá null" in chu
