"""
tests/unit/core/test_workflow_dung_yeu_cau.py — workflow hợp lệ phải chạy ĐÚNG điều người dùng nêu (#272, #415).

Buổi GPU 27/12/2026: sáu workflow được chấp nhận mà không cái nào làm đủ yêu cầu: lịch "21 giờ" viết bằng kiểu `hours` (n8n bỏ
qua `triggerAtHour`), email đọc `$json.email_html` không bước nào tạo, và ngưỡng "dưới 15 cái" biến mất.
"""
import copy
import json
from pathlib import Path

import pytest

from src.core import workflow_schema as ws

GOC = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _catalog_du_phong(monkeypatch):
    monkeypatch.delenv("N8N_TEMPLATES_DIR", raising=False)
    ws.reload_catalog()
    yield
    ws.reload_catalog()


def _wf(buoc: list[tuple[str, str, dict]]) -> dict:
    return ws._vi_du(ws.DEFAULT_NODE_CATALOG, "Thử", buoc)


def _lich(**o) -> tuple[str, str, dict]:
    return ("Lịch", "scheduleTrigger", {"rule": {"interval": [o]}})


def _set(**truong) -> dict:
    return {"assignments": {"assignments": [{"name": k, "value": v, "type": "string"} for k, v in truong.items()]}}


LAY = ("Lấy", "httpRequest", {"url": "={{ $env.ANSER_API }}/api/x", "method": "GET"})
EMAIL = ("Gửi", "emailSend", {"toEmail": "a@x.vn", "subject": "={{ $json.email_subject }}", "html": "={{ $json.email_html }}"})
NGAY_21H = _lich(field="days", daysInterval=1, triggerAtHour=21)


# --- lịch -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("o, manh", [
    ({"field": "hours", "hoursInterval": 24, "triggerAtHour": 21}, "triggerAtHour"),
    ({"field": "hours", "hoursInterval": 1, "triggerAtHour": 21}, "triggerAtHour"),
    ({"field": "minutes", "minutesInterval": 30, "triggerAtHour": 21}, "triggerAtHour"),
    ({"field": "hours", "hoursInterval": 24}, "từ 1 đến 23"),
    ({"field": "minutes", "minutesInterval": 90}, "từ 1 đến 59"),
    ({"field": "days", "daysInterval": 0, "triggerAtHour": 8}, "từ 1 đến 31"),
    ({"field": "days", "daysInterval": 1, "triggerAtHour": 24}, "từ 0 đến 23"),
    ({"field": "days", "daysInterval": 1, "triggerAtHour": 8, "triggerAtMinute": 60}, "từ 0 đến 59"),
])
def test_lich_n8n_khong_chay_dung_thi_bi_chan_va_noi_ro(o, manh):
    ok, ly_do = ws.validate_workflow(_wf([_lich(**o), LAY]))
    assert ok is False and manh in ly_do and "Lịch" in ly_do


@pytest.mark.parametrize("o", [
    {"field": "hours", "hoursInterval": 4}, {"field": "hours", "hoursInterval": 23, "triggerAtMinute": 15},
    {"field": "minutes", "minutesInterval": 59}, {"field": "days", "daysInterval": 1, "triggerAtHour": 21},
    {"triggerAtHour": 21}, {"field": "weeks", "weeksInterval": 1, "triggerAtDay": [1], "triggerAtHour": 8},
    {"field": "months", "monthsInterval": 3, "triggerAtDayOfMonth": 1}, {"field": "cronExpression", "expression": "0 21 * * *"},
    {"field": "days", "daysInterval": 1, "triggerAtHour": "={{ $env.GIO }}"},
])
def test_lich_dung_van_qua(o):
    assert ws.validate_workflow(_wf([_lich(**o), LAY])) == (True, "")


def test_sua_lich_chi_khi_co_dung_mot_cach_hieu():
    wf = _wf([_lich(field="hours", hoursInterval=24, triggerAtHour=21, triggerAtMinute=30), LAY])
    truoc = copy.deepcopy(wf)
    moi, n = ws.sua_lich_ngay(wf)
    assert n == 1 and wf == truoc, "không đổi đối tượng gốc"
    assert moi["payload"]["nodes"][0]["parameters"]["rule"]["interval"] == [
        {"field": "days", "daysInterval": 1, "triggerAtHour": 21, "triggerAtMinute": 30}]
    assert ws.validate_workflow(moi) == (True, "")


@pytest.mark.parametrize("o", [{"field": "hours", "hoursInterval": 1, "triggerAtHour": 21}, {"field": "hours", "hoursInterval": 24},
                               {"field": "hours", "hoursInterval": 4}])
def test_lich_mo_ho_thi_khong_tu_sua(o):
    wf = _wf([_lich(**o), LAY])
    assert ws.sua_lich_ngay(wf) == (wf, 0)


@pytest.mark.parametrize("vao", [None, "x", [], {}, {"payload": None}, {"payload": {"nodes": None}}, {"payload": {"nodes": [1, {}]}},
                                 {"payload": {"nodes": [{"type": "n8n-nodes-base.scheduleTrigger", "parameters": {"rule": [1]}}]}}])
def test_sua_lich_dau_vao_la_thi_tra_nguyen(vao):
    assert ws.sua_lich_ngay(vao) == (vao, 0)


# --- nội dung phải có bước tạo ra -------------------------------------------------------------------------------------

def test_email_doc_noi_dung_tu_noop_thi_bi_chan():
    ok, ly_do = ws.validate_workflow(_wf([NGAY_21H, LAY, ("Tạo báo cáo", "noOp", {}), EMAIL]))
    assert ok is False and "email_subject" in ly_do and "set" in ly_do


def test_email_co_node_set_tao_noi_dung_thi_qua():
    soan = ("Soạn", "set", _set(email_subject="Doanh số", email_html="=<p>{{ $json.total }}</p>"))
    assert ws.validate_workflow(_wf([NGAY_21H, LAY, soan, EMAIL])) == (True, "")
    co_if = ("Có gì?", "if", {"conditions": {"string": [{"value1": "={{ $json.email_html }}", "operation": "isNotEmpty"}]}})
    assert ws.validate_workflow(_wf([NGAY_21H, LAY, soan, co_if, EMAIL])) == (True, ""), "if cho dữ liệu đi qua nguyên vẹn"


@pytest.mark.parametrize("giua", [
    [("Soạn", "set", _set(email_html="<p>x</p>"))],                                                   # thiếu email_subject
    [("Soạn", "set", _set(email_subject="a", email_html=""))],                                        # gán rỗng
    [("Soạn", "set", _set(email_subject="a", email_html="b")), ("Ghi", "httpRequest", LAY[2])],       # bước giữa thay dữ liệu
    [("Soạn", "set", _set(email_subject="a", email_html="b")), ("Đổi", "set", _set(khac="c"))],       # set sau bỏ trường cũ
])
def test_noi_dung_bi_mat_giua_duong_thi_bi_chan(giua):
    assert ws.validate_workflow(_wf([NGAY_21H, LAY, *giua, EMAIL]))[0] is False


@pytest.mark.parametrize("tham_so", [
    {"fields": {"values": [{"name": "email_html", "stringValue": "x"}, {"name": "email_subject", "stringValue": "y"}]}},
    {"values": {"string": [{"name": "email_html", "value": "x"}, {"name": "email_subject", "value": "y"}]}},
    {"mode": "raw", "jsonOutput": '{"email_html": "x", "email_subject": "y"}'},
])
def test_cac_cach_viet_khac_cua_node_set(tham_so):
    assert ws.validate_workflow(_wf([NGAY_21H, LAY, ("Soạn", "set", tham_so), EMAIL])) == (True, "")


def test_doc_theo_ten_node_va_du_lieu_webhook():
    soan = ("Soạn", "set", _set(discord_body="x"))
    gui = ("Gửi", "httpRequest", {"url": "={{ $env.DISCORD_WEBHOOK_URL }}", "method": "POST", "body": "={{ $('Soạn').first().json.discord_body }}"})
    assert ws.validate_workflow(_wf([NGAY_21H, soan, LAY, gui])) == (True, "")
    gui_sai = ("Gửi", "httpRequest", {**gui[2], "body": "={{ $('Lấy').item.json['discord_body'] }}"})
    assert ws.validate_workflow(_wf([NGAY_21H, soan, LAY, gui_sai]))[0] is False
    hook = ("Nhận", "webhook", {"path": "x", "httpMethod": "POST"})
    tu_body = ("Gửi", "emailSend", {"toEmail": "a@x.vn", "subject": "x", "html": "={{ $json.body.email_html }}"})
    assert ws.validate_workflow(_wf([hook, tu_body])) == (True, ""), "nội dung do người gọi webhook gửi là có thật"


def test_hai_nhanh_vao_mot_nhanh_co_la_du_va_vong_lap_khong_treo():
    wf = _wf([NGAY_21H, LAY, ("Lặp", "splitInBatches", {}), ("Gửi", "emailSend", {"toEmail": "a@x.vn", "html": "={{ $json.email_html }}"})])
    wf["payload"]["connections"]["Gửi"] = {"main": [[{"node": "Lặp", "type": "main", "index": 0}]]}
    assert ws.validate_workflow(wf)[0] is False
    wf["payload"]["nodes"].append({"name": "Soạn", "type": "n8n-nodes-base.set", "typeVersion": 3.4, "position": [0, 200],
                                   "parameters": _set(email_html="x")})
    wf["payload"]["connections"]["Lịch"]["main"][0].append({"node": "Soạn", "type": "main", "index": 0})
    wf["payload"]["connections"]["Soạn"] = {"main": [[{"node": "Lặp", "type": "main", "index": 0}]]}
    assert ws.validate_workflow(wf) == (True, "")


# --- điều người dùng nêu bằng số ------------------------------------------------------------------------------------

def _loc(so, them: str = "") -> tuple[str, str, dict]:
    return ("Lọc", "if", {"conditions": {"number": [{"value1": "={{ $json.stock }}", "operation": "smaller", "value2": so}]}})


T1 = "Tạo quy trình mỗi 4 tiếng kiểm tra kho, sản phẩm nào còn dưới 15 cái thì báo lên Discord"
T3 = "Tạo quy trình gửi tổng kết bán hàng vào 21 giờ mỗi tối qua email"
MOI_4H = _lich(field="hours", hoursInterval=4)


def test_hai_de_cua_buoi_gpu():
    assert ws.thieu_so_da_neu(T1, _wf([MOI_4H, LAY, _loc(15)])) == []
    assert ws.thieu_so_da_neu(T1, _wf([MOI_4H, LAY])) == ["ngưỡng 15"]
    assert ws.thieu_so_da_neu(T1, _wf([NGAY_21H, LAY, _loc(10)])) == ["chạy mỗi 4 tiếng", "ngưỡng 15"]
    assert ws.thieu_so_da_neu(T3, _wf([NGAY_21H, LAY])) == []
    assert ws.thieu_so_da_neu(T3, _wf([MOI_4H, LAY])) == ["chạy lúc 21 giờ"]
    assert ws.thieu_so_da_neu(T3, _wf([_lich(field="days", daysInterval=1), LAY])) == ["chạy lúc 21 giờ"], "bỏ trống giờ là chạy lúc 0 giờ"


def test_nhac_lai_nguong_trong_loi_khong_phai_la_loc():
    tin = ("Hàng dưới 15 cái", "set", _set(message="=Hàng còn dưới 15 cái: {{ $json.name }}"))
    assert ws.thieu_so_da_neu(T1, _wf([MOI_4H, LAY, tin])) == ["ngưỡng 15"]


@pytest.mark.parametrize("nut", [
    ("Đọc", "postgres", {"operation": "executeQuery", "query": "SELECT name FROM products WHERE stock < 15"}),
    ("Đọc", "httpRequest", {"url": "={{ $env.ANSER_API }}/low-stock?threshold=15&x=1", "method": "GET"}),
    ("Đọc", "httpRequest", {"url": "={{ $env.ANSER_API }}/x", "queryParameters": {"parameters": [{"name": "max", "value": "15"}]}}),
    ("Đọc", "httpRequest", {"url": "={{ $env.ANSER_API }}/x", "jsonBody": '{"nguong": 15}'}),
    ("Đọc", "if", {"conditions": {"boolean": [{"value1": "={{ $json.stock < 15 }}", "value2": True}]}}),
])
def test_nguong_nam_o_cho_nao_dieu_khien_luong_cung_duoc(nut):
    assert ws.thieu_so_da_neu(T1, _wf([MOI_4H, nut])) == []


def test_limit_khong_phai_nguong():
    sql = ("Đọc", "postgres", {"operation": "executeQuery", "query": "SELECT name FROM products ORDER BY stock LIMIT 15"})
    assert ws.thieu_so_da_neu(T1, _wf([MOI_4H, sql])) == ["ngưỡng 15"]


@pytest.mark.parametrize("cau, dung, sai", [
    ("khách nợ trên 5 triệu thì nhắc", 5_000_000, 5),
    ("đơn hàng trên 500k", 500_000, 500),
    ("số dư dưới 1.500.000 đồng", 1_500_000, 1.5),
    ("giá dầu vượt 25.000đ/lít", 25_000, 2_500),
    ("giá nhập tăng quá 10%", 0.1, 100),
    ("giá nhập tăng quá 10%", 1.1, 11),
    ("doanh thu giảm hơn 2,5%", -2.5, 25),
    ("đơn từ 10 triệu đồng trở lên", 10_000_000, 10),
    ("tồn không quá 5 thùng", 6, 7),
    ("tồn kho < 20", 20, 21),
])
def test_doc_nguong_kieu_viet(cau, dung, sai):
    assert ws.thieu_so_da_neu(cau, _wf([MOI_4H, LAY, _loc(dung)])) == []
    assert len(ws.thieu_so_da_neu(cau, _wf([MOI_4H, LAY, _loc(sai)]))) == 1


def test_hai_nguong_trong_mot_cau_deu_duoc_kiem():
    assert ws.thieu_so_da_neu("tồn dưới 10, hoặc trên 50 thì báo", _wf([MOI_4H, LAY, _loc(10)])) == ["ngưỡng 50"]


@pytest.mark.parametrize("cau", [
    "khách quá 90 ngày không mua", "báo trên 3 kênh Discord", "gửi trên Zalo", "khi có ít nhất 1 đơn mới thì báo",
    "cửa hàng tôi có hơn 100 sản phẩm, gửi danh sách", "đơn trên 2 triệu rưỡi", "biên lợi nhuận dưới 5-7%", "gửi lại tối đa 3 lần",
    "đơn quá 24h chưa giao", "trước 8h sáng mỗi ngày", "chạy mỗi giờ từ 8h sáng đến 5h chiều", "sau 5 giờ chiều", "nhân viên làm việc 8 giờ mỗi ngày",
    "trong vòng 2 giờ sau khi có đơn", "tỷ lệ 1:30", "top 10 mặt hàng bán chạy", "không phải 9 giờ sáng",
])
def test_cau_khong_ro_la_dieu_kien_thi_khong_bao_thieu_oan(cau):
    assert ws.thieu_so_da_neu(cau, _wf([_lich(field="weeks", triggerAtHour=4, triggerAtMinute=7), LAY])) == []


@pytest.mark.parametrize("cau, gio, phut", [
    ("mỗi tối lúc 9h gửi báo cáo", 21, 0), ("9 giờ tối hằng ngày", 21, 0), ("mỗi ngày 7h30", 7, 30), ("mỗi sáng 8h", 8, 0),
    ("8h hằng ngày", 8, 0), ("mỗi 2 giờ sáng sao lưu", 2, 0), ("lúc 12 giờ đêm", 0, 0), ("lúc 12h trưa", 12, 0), ("1 giờ trưa", 13, 0),
    ("11 giờ đêm", 23, 0), ("chốt lúc 23h59 mỗi ngày", 23, 59), ("lúc 8 giờ rưỡi sáng", 8, 30), ("gửi lúc 17:30", 17, 30),
    ("lúc 9h", 21, 0), ("lúc 9h", 9, 0), ("Gửi lúc 8 giờ 10 đơn mới nhất", 8, 0), ("LÚC 21 GIỜ", 21, 0),
])
def test_doc_gio_kieu_viet(cau, gio, phut):
    dung = _wf([_lich(field="days", daysInterval=1, triggerAtHour=gio, triggerAtMinute=phut), LAY])
    assert ws.thieu_so_da_neu(cau, dung) == []
    cron = _wf([_lich(field="cronExpression", expression=f"{phut} {gio} * * *"), LAY])
    assert ws.thieu_so_da_neu(cau, cron) == []
    sai = _wf([_lich(field="days", daysInterval=1, triggerAtHour=(gio + 5) % 24), LAY])
    assert len(ws.thieu_so_da_neu(cau, sai)) == 1


def test_hai_gio_trong_mot_cau():
    cau = "nhắc kiểm kho lúc 8h sáng và 5h chiều"
    assert ws.thieu_so_da_neu(cau, _wf([_lich(field="cronExpression", expression="0 8,17 * * *"), LAY])) == []
    assert ws.thieu_so_da_neu(cau, _wf([_lich(field="days", triggerAtHour=8), LAY])) == ["chạy lúc 5 giờ chiều"]


@pytest.mark.parametrize("cau, o", [
    ("cứ 30 phút một lần", {"field": "minutes", "minutesInterval": 30}),
    ("4 tiếng một lần", {"field": "cronExpression", "expression": "0 */4 * * *"}),
    ("mỗi 6 giờ", {"field": "cronExpression", "expression": "0 0,6,12,18 * * *"}),
    ("mỗi 60 phút", {"field": "hours", "hoursInterval": 1}),
    ("mỗi 24 giờ", {"field": "days", "daysInterval": 1, "triggerAtHour": 6}),
    ("từ 8h đến 17h cứ 2 tiếng kiểm", {"field": "cronExpression", "expression": "0 8-17/2 * * *"}),
])
def test_nhip_lap(cau, o):
    assert ws.thieu_so_da_neu(cau, _wf([_lich(**o), LAY])) == []
    assert len(ws.thieu_so_da_neu(cau, _wf([_lich(field="hours", hoursInterval=5), LAY]))) == 1


def test_khong_doan_khi_khong_doc_duoc_lich_hay_khong_phai_lich():
    assert ws.thieu_so_da_neu(T3, _wf([("Nhận", "webhook", {"path": "x"}), LAY])) == []
    assert ws.thieu_so_da_neu(T3, _wf([_lich(field="days", triggerAtHour="={{ $env.GIO }}"), LAY])) == []
    assert ws.thieu_so_da_neu(T3, _wf([_lich(field="cronExpression", expression="hỏng"), LAY])) == []


def test_chu_to_hop_roi_van_doc_duoc():
    import unicodedata
    assert ws.thieu_so_da_neu(unicodedata.normalize("NFD", T3), _wf([MOI_4H, LAY])) == ["chạy lúc 21 giờ"]


# --- thứ đưa cho model phải tự qua được bộ kiểm ------------------------------------------------------------------------

def _mau_kieu_body(thu_muc: Path) -> None:
    """Hình dạng mẫu của Body: gọi địa chỉ nội bộ, node `code` dựng nội dung email."""
    (thu_muc / "bao_cao.json").write_text(json.dumps({
        "name": "Báo cáo", "connections": {"A": {"main": [[{"node": "B", "type": "main", "index": 0}]]},
                                           "B": {"main": [[{"node": "C", "type": "main", "index": 0}]]},
                                           "C": {"main": [[{"node": "D", "type": "main", "index": 0}]]}},
        "nodes": [
            {"name": "A", "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2, "position": [0, 0],
             "parameters": {"rule": {"interval": [{"field": "days", "triggerAtHour": 20}]}}},
            {"name": "B", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.9, "position": [1, 0],
             "parameters": {"url": "http://host.docker.internal:3000/api/x"}},
            {"name": "C", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [2, 0], "parameters": {"jsCode": "x"}},
            {"name": "D", "type": "n8n-nodes-base.emailSend", "typeVersion": 2.1, "position": [3, 0],
             "parameters": {"html": "={{ $json.email_html }}"}},
        ]}), encoding="utf-8")


def test_prompt_khong_con_day_dia_chi_bi_cam_hay_noop_thay_buoc_soan(monkeypatch, tmp_path):
    _mau_kieu_body(tmp_path)
    monkeypatch.setenv("N8N_TEMPLATES_DIR", str(tmp_path))
    ws.reload_catalog()
    assert ws.is_using_real_templates()
    assert "docker.internal" not in ws.render_node_catalog() + ws.render_examples()
    http = ws.get_node_catalog()["n8n-nodes-base.httpRequest"]
    assert http["typeVersion"] == 4.9 and http["example"] == ws.DEFAULT_NODE_CATALOG["n8n-nodes-base.httpRequest"]["example"]
    for vd in ws._active()[1]:
        assert ws.validate_workflow(vd) == (True, "")
        assert "n8n-nodes-base.noOp" not in {n["type"] for n in vd["payload"]["nodes"]}


@pytest.mark.parametrize("dao", [False, True])
def test_mau_dung_duoc_thang_mau_bi_chan_cung_version_bat_ke_thu_tu(tmp_path, dao):
    for ten, url in zip(("a", "b") if not dao else ("b", "a"), ("http://localhost:3000/x", "={{ $env.X }}/y")):
        (tmp_path / f"{ten}.json").write_text(json.dumps({"nodes": [
            {"name": "N", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.4, "parameters": {"url": url}}]}), encoding="utf-8")
    assert ws.load_catalog_from_templates(tmp_path)["n8n-nodes-base.httpRequest"]["example"] == {"url": "={{ $env.X }}/y"}


def test_mau_sach_cua_body_thi_duoc_dung_lam_vi_du(monkeypatch, tmp_path):
    (tmp_path / "sach.json").write_text(json.dumps({"name": "Sạch", **{
        k: v for k, v in _wf([NGAY_21H, LAY, _loc(1)])["payload"].items()}}), encoding="utf-8")
    monkeypatch.setenv("N8N_TEMPLATES_DIR", str(tmp_path))
    ws.reload_catalog()
    assert [v["name"] for v in ws._active()[1]] == ["Sạch"]


@pytest.mark.parametrize("bo", [None, GOC / "data" / "n8n_templates"])
def test_vi_du_viet_tay_qua_bo_kiem_va_khong_trung_de_cua_bo_do(monkeypatch, bo):
    from offline_training.benchmark_integration import DE_T1, DE_T3
    if bo:
        monkeypatch.setenv("N8N_TEMPLATES_DIR", str(bo))
        ws.reload_catalog()
    vd = ws._active()[1]
    assert len(vd) == 2
    for v in vd:
        assert ws.validate_workflow(v) == (True, "")
        assert ws.thieu_so_da_neu(DE_T1, v) and ws.thieu_so_da_neu(DE_T3, v), "chép nguyên ví dụ mà đạt đề thì bộ đo vô nghĩa"
    assert not any(15 in ws._so_dieu_kien(m["example"]) for m in ws.get_node_catalog().values())


def test_bo_do_tich_hop_cham_noi_dung():
    from offline_training.benchmark_integration import TESTS
    kiem = {t["id"]: dict(t["checks"]) for t in TESTS if t["id"] in ("T1", "T3")}
    dung = {"T1": _wf([MOI_4H, LAY, _loc(15)]), "T3": _wf([NGAY_21H, LAY])}
    for ma, wf in dung.items():
        assert all(fn("", wf) for fn in kiem[ma].values())
        sai = _wf([_lich(field="hours", hoursInterval=5), LAY])
        assert [ten for ten, fn in kiem[ma].items() if not fn("", sai)] == [list(kiem[ma])[-1]]
        assert not any(fn("", None) for fn in kiem[ma].values())
