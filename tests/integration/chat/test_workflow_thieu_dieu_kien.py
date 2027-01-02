"""
tests/integration/chat/test_workflow_thieu_dieu_kien.py — /chat không trả workflow thiếu giờ hay ngưỡng người dùng nêu (#272, #415).

Cái dễ sai là cái không báo lỗi: workflow hợp lệ, người dùng bấm tạo, và nó chạy sai giờ hoặc báo mọi mặt hàng.
"""

from __future__ import annotations

import json
import logging

import pytest

from offline_training.benchmark_v3 import score_n8n
from src.core import workflow_schema as ws
from tests.support.chat import _hoi, moi_truong  # noqa: F401

CAU = "Tạo quy trình lúc 21 giờ mỗi tối kiểm tra kho, mặt hàng Bí Mật Q7 còn dưới 15 cái thì báo Discord"


def _wf(lich: dict, nguong: int | None) -> str:
    buoc = [("Lịch", "scheduleTrigger", {"rule": {"interval": [lich]}}),
            ("Lấy tồn", "httpRequest", {"url": "={{ $env.ANSER_API }}/api/x", "method": "GET"})]
    if nguong is not None:
        buoc.append(("Sắp hết?", "if", {"conditions": {"number": [{"value1": "={{ $json.stock }}", "operation": "smaller", "value2": nguong}]}}))
    return json.dumps(ws._vi_du(ws.get_node_catalog(), "Cảnh báo", buoc), ensure_ascii=False)


NGAY_21H = {"field": "days", "daysInterval": 1, "triggerAtHour": 21}


@pytest.fixture()
def chay(moi_truong, monkeypatch):  # noqa: F811
    """`chay(các lần coder viết)` -> (câu trả lời, các feedback, dòng đo của lượt)."""
    from src.api import dependencies as deps
    from src.core import metrics

    moi_truong.category = "TECHNICAL"
    do: list = []
    monkeypatch.setattr(metrics, "record", do.append)

    async def plan_or_ask(*a, **k):
        return "[PLAN]\n1. Lịch\n2. Lấy tồn"

    monkeypatch.setattr(moi_truong, "plan_or_ask", plan_or_ask, raising=False)

    def _chay(*viet: str):
        goi: list[str | None] = []

        class _Coder:
            async def write_code(self, user_msg, plan, feedback=None):
                goi.append(feedback)
                return viet[min(len(goi), len(viet)) - 1]

        monkeypatch.setattr(deps.runtime, "coder", _Coder(), raising=False)
        return _hoi(CAU), goi, do[-1]

    return _chay


def test_du_dieu_kien_thi_tra_ngay(chay):
    tra_loi, goi, do = chay(_wf(NGAY_21H, 15))
    assert json.loads(tra_loi)["action"] == "create_workflow" and len(goi) == 1
    assert do.workflow_valid is True and do.workflow_retried is False and do.ok is True


def test_thieu_thi_thu_lai_mot_lan_kem_dung_dieu_con_thieu(chay):
    tra_loi, goi, do = chay(_wf({"field": "hours", "hoursInterval": 6}, None), _wf(NGAY_21H, 15))
    assert json.loads(tra_loi)["action"] == "create_workflow"
    assert len(goi) == 2 and "chạy lúc 21 giờ" in goi[1] and "ngưỡng 15" in goi[1]
    assert do.workflow_valid is True and do.workflow_retried is True


def test_van_thieu_thi_noi_thieu_gi_va_khong_dua_ban_sai(chay, caplog):
    thieu = _wf(NGAY_21H, None)
    with caplog.at_level(logging.INFO):
        tra_loi, goi, do = chay(thieu, thieu)
    assert len(goi) == 2 and "ngưỡng 15" in tra_loi and "21 giờ" not in tra_loi
    assert "create_workflow" not in tra_loi and "{" not in tra_loi
    assert do.workflow_valid is False and do.ok is False
    assert "thiếu 1 điều" in caplog.text and "Bí Mật" not in caplog.text and "ngưỡng 15" not in caplog.text


def test_lan_dau_thieu_lan_sau_hong_cau_truc_thi_dung_loi_tu_choi_chung(chay):
    tra_loi, goi, do = chay(_wf(NGAY_21H, None), "không phải json")
    assert len(goi) == 2 and "chưa dựng được quy trình hợp lệ" in tra_loi and do.ok is False


def test_lich_24_gio_duoc_doi_bang_ma_nen_khong_ton_lan_thu_lai(chay):
    sai_kieu = _wf({"field": "hours", "hoursInterval": 24, "triggerAtHour": 21}, 15)
    tra_loi, goi, _ = chay(sai_kieu)
    assert len(goi) == 1
    assert json.loads(tra_loi)["payload"]["nodes"][0]["parameters"]["rule"]["interval"] == [NGAY_21H]
    # Bộ đo chấm sau đúng phép sửa đó (R4); cờ --khong-sua-noop vẫn tái tạo cách chấm không sửa.
    assert score_n8n([{"_id": "a"}], [sai_kieu])["per_row"] == [True]
    assert score_n8n([{"_id": "a"}], [sai_kieu], sua_noop=False)["per_row"] == [False]
