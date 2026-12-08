"""
Đếm lượt dùng công cụ `/tools/*` cho tiêu chí "dùng đều". Nhật ký chỉ được chứa giờ, đường dẫn route và mã trạng thái.
"""

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from offline_training import su_dung_hang_tuan as sd
from src.api.main import app
from src.core import metrics


def _nhat_ky() -> list[dict]:
    tep = Path(metrics.METRICS_PATH).with_name("su_dung_cong_cu.jsonl")
    return [json.loads(d) for d in tep.read_text(encoding="utf-8").splitlines()] if tep.is_file() else []


def test_goi_cong_cu_ghi_dung_ba_truong_va_khong_ghi_noi_dung():
    with TestClient(app) as client:
        assert client.post("/tools/vat", json={"amount": 1000, "category": "Khach Hang Bi Mat"}).status_code < 500
        client.post("/tools/Khach-Hang-Bi-Mat", json={})       # URL lạ: không route nào khớp
        client.get("/health")
    dong = _nhat_ky()
    assert [d["duong_dan"] for d in dong] == ["/tools/vat"]
    assert set(dong[0]) == {"ts", "duong_dan", "ma"}
    assert "Bi Mat" not in json.dumps(dong) and "Bi-Mat" not in json.dumps(dong)


def test_gom_theo_tuan_gio_viet_nam_va_dong_hong():
    dong = [
        '{"ts":"2027-01-03T18:00:00+00:00","duong_dan":"/tools/health-report","ma":200}',   # 01:00 thứ Hai 04/01 giờ VN
        '{"ts":"2027-01-05T03:00:00+00:00","duong_dan":"/tools/inventory-import","ma":422}',
        "rác",
    ]
    tuan, hong = sd.gom_tuan(dong)
    assert hong == 1 and list(tuan) == ["2027-W01"]
    assert (tuan["2027-W01"]["dat"], tuan["2027-W01"]["loi"]) == (1, 1)
    assert tuan["2027-W01"]["cong_cu"] == {"health-report": 1}


def test_khong_co_du_lieu_thi_thoat_2(tmp_path):
    assert sd.main([str(tmp_path / "khong_co.jsonl")]) == 2


def test_luot_loi_500_va_luot_qua_mcp_van_dem_con_script_kiem_thi_khong():
    def no():
        raise RuntimeError("thử")

    app.add_api_route("/tools/__thu_loi", no, methods=["POST"])
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            assert client.post("/tools/__thu_loi").status_code == 500
            client.post("/mcp/tools/call", json={"name": "vat", "arguments": {}})
            client.post("/tools/vat", json={}, headers={"X-Anser-Kiem": "1"})
    finally:
        app.router.routes.pop()
    assert [d["duong_dan"] for d in _nhat_ky()] == ["/tools/__thu_loi", "/mcp/tools/call"]
    assert _nhat_ky()[0]["ma"] == 500


def test_cong_cu_soat_ghi_so_phat_hien_con_so_khong_duoc_thi_vang():
    dong = {"code": "A", "name": "A", "opening_qty": 0, "opening_value": 0, "in_qty": 0, "in_value": 0,
            "out_qty": 5, "out_value": 500, "closing_qty": -5, "closing_value": -500}
    with TestClient(app) as client:
        kq = client.post("/tools/inventory-audit", json={"lines": [dong]})
        assert kq.status_code == 200 and kq.json()["findings"]
        client.post("/tools/vat", json={"amount": 1000, "category": "x"})
    soat, vat = _nhat_ky()
    assert soat["so_phat_hien"] == len(kq.json()["findings"])
    assert "so_phat_hien" not in vat
    tuan, _ = sd.gom_tuan([json.dumps(soat), json.dumps(vat)])
    assert [m["phat_hien"] for m in tuan.values()] == [soat["so_phat_hien"]]


def test_phep_kiem_khong_chay_thi_khong_ghi_0(capsys, tmp_path):
    pytest.importorskip("docx")      # /health-report dựng .docx
    dong = {"code": "A", "name": "A", "opening_qty": 5, "opening_value": 500, "in_qty": 0, "in_value": 0,
            "out_qty": 0, "out_value": 0, "closing_qty": 5, "closing_value": 500}
    no = {"code": "K", "invoice": "H1", "remaining": 100, "due_date": "2026-01-01"}
    with TestClient(app) as client:
        # Kỳ nhập ngược: phép kiểm hàng chết bị bỏ. Báo cáo chỉ có công nợ: không phép soát nào chạy.
        assert client.post("/tools/inventory-audit", json={
            "lines": [dong], "period_start": "2026-02-01", "period_end": "2026-01-01"}).status_code == 200
        assert client.post("/tools/health-report", json={"invoices": [no]}).status_code == 200
        # Kỳ 30 ngày và không gửi kỳ: phép kiểm bị bỏ mà bộ soát không cảnh báo.
        assert client.post("/tools/inventory-audit", json={
            "lines": [dong], "period_start": "2026-01-01", "period_end": "2026-01-31"}).status_code == 200
        assert client.post("/tools/inventory-audit", json={"lines": [dong]}).status_code == 200
        # Dòng không phải hàng hoá bị loại hết: không mã nào được đối chiếu thuế suất.
        assert client.post("/tools/vat-catalog-audit", json={
            "products": [{"code": "X", "name": "Chi phí vận chuyển"}]}).status_code == 200
    ghi = _nhat_ky()
    assert [(d.get("so_phat_hien"), d.get("soat_thieu")) for d in ghi] == [(None, 1)] * 5

    tep = tmp_path / "tuan.jsonl"
    tep.write_text("\n".join(json.dumps(d) for d in [*ghi, {**ghi[0], "so_phat_hien": 2}]), encoding="utf-8")
    assert sd.main([str(tep)]) == 0
    assert "phát hiện: 2 (chưa đủ)" in capsys.readouterr().out


def test_route_nhap_tep_cung_duoc_dem_va_bo_soat_thi_la_thieu(capsys, tmp_path, monkeypatch):
    pytest.importorskip("openpyxl")
    from sample_data import make_sample_data as m

    monkeypatch.setattr("src.api.routes.tools.hom_nay_vn", lambda: date(2026, 12, 1))      # bảng thuế còn hiệu lực

    m.ghi_doi_tac(tmp_path / "khach.xlsx", "khách hàng")
    m.ghi_danh_muc(tmp_path / "hang.xlsx")
    m.ghi_hoa_don(tmp_path / "hd.xml", "hoa_don_mua_mau.xml")
    hong = tmp_path / "hong.xlsx"
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.append(["Không phải bảng nào cả"])
    wb.save(hong)

    def gui(client, duong_dan, tep, **form):
        kq = client.post(duong_dan, files={"file": (tep.name, tep.read_bytes())}, data=form)
        assert kq.status_code == 200, (duong_dan, kq.status_code, kq.text[:200])
        return kq.json()

    with TestClient(app) as client:
        doi_tac = gui(client, "/tools/partner-import", tmp_path / "khach.xlsx", role="khách hàng")
        hang = gui(client, "/tools/product-import", tmp_path / "hang.xlsx")
        hoa_don = gui(client, "/tools/einvoice-import", tmp_path / "hd.xml", company_tax_id=m.CONG_TY_MAU[1])
        for duong_dan in ("/tools/partner-import", "/tools/product-import", "/tools/inventory-import"):
            assert gui(client, duong_dan, hong)["audit"] is None
    ghi = _nhat_ky()
    assert [d.get("so_phat_hien") for d in ghi[:3]] == [len(x) for x in (doi_tac["audit"]["findings"], hang["audit"]["findings"], hoa_don["findings"])]
    assert [(d.get("so_phat_hien"), d.get("soat_thieu")) for d in ghi[3:]] == [(None, 1)] * 3

    tep = tmp_path / "tuan.jsonl"
    tep.write_text("\n".join(json.dumps(d) for d in [{**ghi[0], "so_phat_hien": 0}, ghi[3]]), encoding="utf-8")
    assert sd.main([str(tep)]) == 0
    assert "phát hiện: chưa biết" in capsys.readouterr().out
    tuan, hong_dong = sd.gom_tuan([json.dumps({**ghi[0], "so_phat_hien": None})])
    assert hong_dong == 0 and [x["dat"] for x in tuan.values()] == [1]


def test_bang_thue_het_hieu_luc_thi_khong_dem_loi_bao(monkeypatch):
    monkeypatch.setattr("src.api.routes.tools.hom_nay_vn", lambda: date(2027, 1, 2))
    with TestClient(app) as client:
        kq = client.post("/tools/vat-catalog-audit", json={"products": [{"code": "A", "name": "Dầu nhớt động cơ 20W50"}]})
    assert [f["kind"] for f in kq.json()["findings"]] == ["vat_table_expired"]
    assert [(d.get("so_phat_hien"), d.get("soat_thieu")) for d in _nhat_ky()] == [(None, 1)]
