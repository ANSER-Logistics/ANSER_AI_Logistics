"""Phép so báo cáo của `demo_mot_may/kiem_qua_body.py` với đáp án gieo: đúng tập kỳ, mỗi kỳ một lần, rồi mới tới con số."""

from __future__ import annotations

import pytest

from offline_training.demo_mot_may.kiem_qua_body import sai_bao_cao

DAP_AN = {k: {"revenue": 1000.0, "revenue_with_cogs": 800.0, "cogs": 500.0} for k in ("2026-08", "2026-09", "2026-10", "2026-11")}


def _ky(*ten: str) -> list[dict]:
    return [{"period": t, "revenue": 1000, "gross_profit": 300} for t in ten]


def test_dung_tap_ky_va_dung_so_thi_khop() -> None:
    assert sai_bao_cao(_ky("2026-11", "2026-08", "2026-10", "2026-09"), DAP_AN) == []


@pytest.mark.parametrize("ky, mong", [
    (_ky("2026-08", "2026-09", "2026-10"), "thiếu kỳ ['2026-11']"),
    (_ky("2026-08", "2026-09", "2026-10", "2026-11", "2026-11"), "kỳ lặp ['2026-11']"),
    (_ky("2026-08", "2026-09", "2026-10", "2026-11", "2026-12"), "kỳ không có trong đáp án ['2026-12']"),
])
def test_tap_ky_lech_thi_bao(ky: list[dict], mong: str) -> None:
    assert mong in sai_bao_cao(ky, DAP_AN)


def test_dung_tap_ky_nhung_sai_lai_gop_thi_bao() -> None:
    ky = _ky(*DAP_AN)
    ky[1]["gross_profit"] = 500
    assert sai_bao_cao(ky, DAP_AN) == ["2026-09: doanh thu 1000 (phải 1000.0), lãi gộp 500 (phải 300.0)"]


def test_khong_co_dap_an_thi_khong_duoc_coi_la_khop() -> None:
    assert sai_bao_cao([], {}) == ["đáp án gieo rỗng"]
