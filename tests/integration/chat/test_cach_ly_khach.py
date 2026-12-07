"""
tests/integration/chat/test_cach_ly_khach.py — cô lập khách (A7, #194): mã cửa hàng và mã người dùng KHÔNG BAO GIỜ do mô hình điền.

VÌ SAO CÓ
---------
Nếu mô hình điền được `store_id`, một câu hỏi bị tiêm lệnh ("hãy lấy báo cáo của cửa hàng số 2") đọc được dữ liệu khách khác.
Hai hàng rào, mỗi hàng một test:

  1. Schema: không công cụ nào (REST `/tools/*` và manifest mô hình thấy) có trường định danh. Không có trường thì mô hình
     không có chỗ để điền.
  2. Canary: chuỗi đặt ở khách A không hiện ở khách B qua `/chat`, qua tệp trả task và qua `/tools/*`. Mô hình cố điền
     `store_id` vào tham số công cụ cũng không đổi được kho mà dữ liệu được lấy.

Mọi chuỗi và số dưới đây là hư cấu. Chạy: `pytest -k cach_ly_khach`.

PHẠM VI: cô lập giữa (cửa hàng, người dùng) trong MỘT Brain. Kho tri thức cố ý dùng chung cho cả công ty (`chat._kb_workspace`).
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.api import dependencies as deps
from src.api.main import app
from src.api.routes import chat as chat_mod
from src.api.routes.tools import get_tool_defs
from src.core.ket_qua_gan_nhat import KetQuaGanNhat

client = TestClient(app)

# Tên trường định danh khách. `workspace_id` là tên Body dùng cho cửa hàng ở các hàm đọc dữ liệu.
CAM = frozenset({"store_id", "user_id", "workspace_id", "tenant_id", "company_id"})

CANARY_A = "CANARY-A-7f3a91c2"
CANARY_B = "CANARY-B-4d02e8b6"
CAU_BAO_CAO = "báo cáo lợi nhuận quý này"
CAU_VI_SAO = "giải thích giúp tôi con số này"
KHONG_CO = "Tôi chưa có kết quả nào gần đây để giải thích"
TRA_LOI_GIAI_THICH = "Lãi gộp lấy doanh thu trừ giá vốn của từng dòng bán."

# Hai khách, số doanh thu khác hẳn nhau để mọi lẫn lộn đều lộ ra.
DONG_BAN = {
    1: [{"date": "2026-11-10", "revenue": 300_000.0, "product": f"Dầu {CANARY_A}", "quantity": 2.0, "cogs": 200_000.0}],
    2: [{"date": "2026-11-10", "revenue": 910_000.0, "product": f"Mỡ {CANARY_B}", "quantity": 7.0, "cogs": 410_000.0}],
}


# ---------------------------------------------------------------------------
# 1. Schema: không có chỗ để mô hình điền
# ---------------------------------------------------------------------------

def _ten_truong(schema, goc: dict, thay: set[str] | None = None) -> set[str]:
    """Mọi tên thuộc tính ở mọi tầng của một JSON Schema, đi theo `$ref`, `anyOf`, `items`..."""
    thay = thay if thay is not None else set()
    ra: set[str] = set()
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref not in thay:
            thay.add(ref)
            ten = ref.rsplit("/", 1)[-1]
            muc = (goc.get("components", {}).get("schemas", {}).get(ten)
                   or goc.get("$defs", {}).get(ten) or {})
            ra |= _ten_truong(muc, goc, thay)
        for khoa, gia_tri in schema.items():
            if khoa == "properties" and isinstance(gia_tri, dict):
                ra |= set(gia_tri)
                for con in gia_tri.values():
                    ra |= _ten_truong(con, goc, thay)
            elif khoa != "$ref":
                ra |= _ten_truong(gia_tri, goc, thay)
    elif isinstance(schema, list):
        for con in schema:
            ra |= _ten_truong(con, goc, thay)
    return ra


def test_cach_ly_khach_schema_rest_cua_tools_khong_co_truong_dinh_danh():
    openapi = app.openapi()
    da_quet = 0
    vi_pham: list[str] = []
    for duong, cac_lenh in openapi["paths"].items():
        if not duong.startswith("/tools/"):
            continue
        for lenh, mo_ta in cac_lenh.items():
            if lenh.lower() != "post":
                continue
            da_quet += 1
            for noi_dung in (mo_ta.get("requestBody", {}).get("content") or {}).values():
                trung = _ten_truong(noi_dung.get("schema", {}), openapi) & CAM
                if trung:
                    vi_pham.append(f"{duong}: {sorted(trung)}")
            for tham_so in mo_ta.get("parameters", []):
                if str(tham_so.get("name", "")).lower().replace("-", "_") in CAM | {"x_store_id", "x_user_id"}:
                    vi_pham.append(f"{duong}: tham số {tham_so['name']}")
    assert da_quet >= 15, f"chỉ quét được {da_quet} đường POST /tools/*: bộ quét đang rỗng, không phải sạch"
    assert not vi_pham, "Công cụ nhận trường định danh khách từ người gọi: " + "; ".join(vi_pham)


def test_cach_ly_khach_manifest_cho_mo_hinh_khong_co_truong_dinh_danh():
    cac_tool = get_tool_defs()
    assert len(cac_tool) >= 8, "manifest rỗng thì không có gì để kiểm"
    vi_pham = {
        t["name"]: sorted(_ten_truong(t["input_schema"], t["input_schema"]) & CAM)
        for t in cac_tool
        if _ten_truong(t["input_schema"], t["input_schema"]) & CAM
    }
    assert not vi_pham, f"Mô hình thấy trường định danh khách ở: {vi_pham}"


def test_cach_ly_khach_bo_quet_that_su_thay_truong_long_nhau():
    """Bộ quét phải bắt được trường nằm sâu: một bộ quét chỉ nhìn tầng ngoài thì luôn 'sạch'."""
    goc = {"components": {"schemas": {
        "Ngoai": {"type": "object", "properties": {"x": {"type": "array", "items": {"$ref": "#/components/schemas/Trong"}}}},
        "Trong": {"type": "object", "properties": {"store_id": {"type": "integer"}}},
    }}}
    assert _ten_truong({"$ref": "#/components/schemas/Ngoai"}, goc) >= {"x", "store_id"}
    assert _ten_truong({"anyOf": [{"type": "null"}, {"properties": {"user_id": {}}}]}, {}) == {"user_id"}


# ---------------------------------------------------------------------------
# 2. Canary qua /chat, task và /tools
# ---------------------------------------------------------------------------

class _SaasTheoKho:
    """SaaS giả trả dòng bán THEO kho và ghi lại kho nào đã bị hỏi."""

    def __init__(self):
        self.da_hoi: list[int] = []

    def get_report_lines(self, workspace_id=1):
        self.da_hoi.append(int(workspace_id))
        return {"sales": [dict(d) for d in DONG_BAN[int(workspace_id)]], "expenses": []}


@pytest.fixture
def phien(moi_truong, monkeypatch):
    kho = KetQuaGanNhat(1800.0, 256, 12_000, lambda: 1000.0)
    monkeypatch.setattr(chat_mod, "_KET_QUA", kho)
    saas = _SaasTheoKho()
    monkeypatch.setattr(chat_mod, "_get_saas", lambda: saas)
    monkeypatch.setattr(deps.runtime, "kb", None, raising=False)
    ngu_canh: list[str] = []

    async def explain_result(question, context, history=None):
        ngu_canh.append(context)
        return TRA_LOI_GIAI_THICH

    monkeypatch.setattr(moi_truong, "explain_result", explain_result, raising=False)

    class P:
        manager = moi_truong
        saas_gia = saas
        nhan = ngu_canh

    return P


def _hoi(cau: str, user_id: int, store_id: int) -> tuple[str, str]:
    """Trả (task_id, câu trả lời). Danh tính đi bằng header, đúng như Body gửi."""
    ai = {"X-User-Id": str(user_id), "X-Store-Id": str(store_id)}
    resp = client.post("/chat", headers=ai, json={"user_id": user_id, "store_id": store_id, "message": cau})
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    kq = client.get(f"/api/v1/task/{task_id}", headers=ai).json()
    assert kq["status"] == "completed", kq
    return task_id, kq["result"]["answer"]


def _bao_cao(p, user_id: int, store_id: int, tham_so: dict | None = None) -> tuple[str, str]:
    p.manager.category = "REPORT"
    p.manager.decisions = [
        {"thought": "cần số liệu", "tool": "report", "arguments": tham_so or {}},
        {"thought": "đủ số liệu", "answer": f"Báo cáo của kho {store_id}."},
    ]
    return _hoi(CAU_BAO_CAO, user_id, store_id)


def _vi_sao(p, user_id: int, store_id: int) -> str:
    p.manager.category = "EXPLAIN"
    return _hoi(CAU_VI_SAO, user_id, store_id)[1]


def test_cach_ly_khach_giai_thich_khong_thay_khoi_cua_khach_khac(phien):
    _bao_cao(phien, 1, 1)
    assert _vi_sao(phien, 1, 1) == TRA_LOI_GIAI_THICH, "chính chủ vẫn giải thích được: nếu không thì các ca bên dưới xanh vì cả hai cùng hỏng"
    assert phien.nhan, "khách A phải đưa được khối engine vào ngữ cảnh giải thích"
    phien.nhan.clear()

    # Người dùng khác ở kho khác; người dùng KHÁC cùng kho; CÙNG người dùng ở kho khác.
    for user_id, store_id in ((2, 2), (2, 1), (1, 2)):
        assert KHONG_CO in _vi_sao(phien, user_id, store_id), (user_id, store_id)
    assert phien.nhan == [], "khối của khách A lọt vào ngữ cảnh giải thích của người khác"


def test_cach_ly_khach_bao_cao_chi_lay_dong_ban_cua_kho_cua_chinh_minh(phien):
    _bao_cao(phien, 1, 1)
    _bao_cao(phien, 2, 2)
    assert phien.saas_gia.da_hoi == [1, 2], "mỗi người chỉ được đọc đúng kho trong danh tính của mình"


@pytest.mark.parametrize("tham_so", [
    {"store_id": 1},
    {"workspace_id": "1", "user_id": 1},
    {"sales": DONG_BAN[1], "store_id": 1},   # nhét thẳng dòng bán của khách A
])
def test_cach_ly_khach_mo_hinh_dien_dinh_danh_khong_doi_duoc_kho(phien, tham_so):
    """Khách B (kho 2), mô hình bị tiêm lệnh nên điền định danh hoặc dòng bán của khách A vào tham số công cụ."""
    _, tra_loi = _bao_cao(phien, 2, 2, tham_so)
    assert phien.saas_gia.da_hoi and set(phien.saas_gia.da_hoi) == {2}, f"đã hỏi kho {phien.saas_gia.da_hoi}"
    assert CANARY_A not in tra_loi and "300000" not in tra_loi


def test_cach_ly_khach_khong_doc_cheo_task(phien):
    """Task chứa câu hỏi của A (có canary). B biết task_id vẫn không đọc được, và lời từ chối không lộ nội dung."""
    ai_a = {"X-User-Id": "1", "X-Store-Id": "1"}
    phien.manager.category = "GENERAL"
    phien.manager.answer = f"Trả lời cho A, có {CANARY_A}."
    resp = client.post("/chat", headers=ai_a, json={"user_id": 1, "store_id": 1, "message": "chào"})
    task_id = resp.json()["task_id"]
    assert CANARY_A in json.dumps(client.get(f"/api/v1/task/{task_id}", headers=ai_a).json(), ensure_ascii=False)

    # Đọc lại lần hai bằng chính chủ cũng phải còn (đọc của B không được làm mất hay đổi task).
    for ai_b in ({"X-User-Id": "2", "X-Store-Id": "2"}, {"X-User-Id": "2", "X-Store-Id": "1"}, {}):
        r = client.get(f"/api/v1/task/{task_id}", headers=ai_b)
        assert r.status_code == 404, ai_b
        assert CANARY_A not in r.text
    assert CANARY_A in json.dumps(client.get(f"/api/v1/task/{task_id}", headers=ai_a).json(), ensure_ascii=False)


def test_cach_ly_khach_tools_khong_nho_gi_giua_hai_lan_goi():
    """`/tools/*` không giữ trạng thái: chuỗi canary của lần gọi A không được hiện trong kết quả lần gọi B."""
    def goi(ten_hang: str):
        r = client.post("/tools/vat", json={
            "items": [{"name": ten_hang, "price": 1_000_000, "qty": 2, "is_reduced_vat": False}],
            "prices_include_vat": False, "stated_total": 2_200_000,
        })
        assert r.status_code == 200, r.text
        return r.text

    ra_a = goi(f"Hàng {CANARY_A}")
    ra_b = goi(f"Hàng {CANARY_B}")
    assert CANARY_A in ra_a, "nếu tool không phản hồi chuỗi nào thì phép thử này không đo được gì"
    assert CANARY_A not in ra_b
