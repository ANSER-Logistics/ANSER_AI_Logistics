"""
Mẫu `retail_sepay_poll` gọi SePay API v2, lịch 1 phút (chủ dự án chốt 12/12/2026).

Hình dạng phản hồi lấy từ tài liệu chính thức https://developer.sepay.vn/vi/sepay-api/v2/giao-dich/danh-sach (giá trị là bịa).
Đoạn mã của node lọc chạy thật bằng Node: n8n không có ở máy dev, nên đây là cách duy nhất để biết nó đọc đúng `data`, số nguyên và UUID.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import shutil
import subprocess

import pytest

GOC = pathlib.Path(__file__).resolve().parents[3]
MAU = json.loads((GOC / "data" / "n8n_templates" / "retail_sepay_poll.json").read_text(encoding="utf-8"))
NODE = {n["name"]: n for n in MAU["nodes"]}
UUID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"


def test_goi_api_v2_voi_khoa_dat_trong_bien_moi_truong():
    p = NODE["Fetch SePay Transactions"]["parameters"]
    assert p["url"].startswith("https://userapi.sepay.vn/v2/transactions")
    assert "userapi/transactions" not in json.dumps(MAU)          # không còn đường v1
    assert p["headerParameters"]["parameters"] == [{"name": "Authorization", "value": "=Bearer {{ $env.SEPAY_API_KEY }}"}]


def test_lich_mot_phut_va_qua_cong_kiem_workflow():
    assert NODE["Mỗi phút"]["parameters"]["rule"]["interval"] == [{"field": "minutes", "minutesInterval": 1}]
    from src.core import workflow_schema as ws
    for n in MAU["nodes"]:
        tham_so = n.get("parameters") if isinstance(n.get("parameters"), dict) else {}
        assert not (ws._duyet_bieu_thuc(tham_so) or ws._loi_tham_so_nguy_hiem(n["type"], tham_so)), n["name"]


def _chay_loc(phan_hoi: dict) -> list[dict]:
    ma = NODE["Filter New Incoming"]["parameters"]["jsCode"]
    kich_ban = ("const ma = JSON.parse(process.argv[1]); const dau_vao = JSON.parse(process.argv[2]);"
                "const f = new Function('$input', ma); const ra = f({ first: () => ({ json: dau_vao }) });"
                "console.log(JSON.stringify(ra.map(x => JSON.parse(x.json.webhook_body))));")
    r = subprocess.run(["node", "-e", kich_ban, json.dumps(ma), json.dumps(phan_hoi)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _giao_dich(phut_truoc: int, **ghi_de) -> dict:
    gio = dt.datetime.now(dt.timezone(dt.timedelta(hours=7))) - dt.timedelta(minutes=phut_truoc)
    return {"id": UUID, "transaction_date": gio.strftime("%Y-%m-%d %H:%M:%S"), "account_number": "0123456789", "va": "VA001", "transfer_type": "in",
            "amount_in": 500000, "amount_out": 0, "accumulated": 1500000, "transaction_content": "Thanh toan don hang #123",
            "reference_number": "FT26069ABC", "code": None, "bank_brand_name": "ACB", **ghi_de}


@pytest.mark.skipif(shutil.which("node") is None, reason="cần Node để chạy đoạn mã của node n8n")
def test_loc_doc_dung_phan_hoi_v2():
    v2 = {"status": "success", "data": [
        _giao_dich(2),                                                       # tiền vào, mới: lấy
        _giao_dich(2, id="b2c3d4e5-f6a7-8901-bcde-f12345678901", transfer_type="out", amount_in=0, amount_out=70000),   # tiền ra: bỏ
        _giao_dich(30, id="c3d4e5f6-a7b8-9012-cdef-123456789012"),          # quá 10 phút: bỏ
    ], "meta": {"pagination": {"total": 3, "per_page": 20, "current_page": 1, "last_page": 1, "has_more": False}}}
    ra = _chay_loc(v2)
    assert len(ra) == 1
    assert ra[0]["id"] == UUID                      # UUID giữ nguyên, không bị ép thành số (Number(UUID) là NaN)
    assert ra[0]["transferAmount"] == 500000 and ra[0]["transferType"] == "in"
    assert ra[0]["gateway"] == "ACB" and ra[0]["referenceCode"] == "FT26069ABC" and ra[0]["content"] == "Thanh toan don hang #123"


@pytest.mark.skipif(shutil.which("node") is None, reason="cần Node để chạy đoạn mã của node n8n")
def test_phan_hoi_rong_hoac_khong_co_data_thi_dung_em():
    assert _chay_loc({"status": "success", "data": [], "meta": {}}) == []
    assert _chay_loc({"status": "success"}) == []
