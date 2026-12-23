"""
tests/unit/core/test_inventory_lam_tron_ve_0.py — cảnh báo khi cột số lượng có dấu hiệu bị làm tròn về 0 (Brain#202, A18).

Hàng bán theo lít hay kg lẻ xuất ra Excel với định dạng số nguyên: ô số lượng thành 0, cột giá trị vẫn là số thật. Không cảnh báo thì mọi phép tính đơn giá
và "hàng chết" sau đó lệch mà không ai biết. Chỉ CẢNH BÁO, không sửa số; và `None` ở cột giá trị là chưa biết, không phải 0 (R1).
Mọi dòng dưới đây là số bịa.
"""

from __future__ import annotations

import pytest

from src.core.inventory import InventoryLine, audit_inventory


def dong(**kw) -> InventoryLine:
    co_ban = dict(code="DN-001", name="Dầu mẫu", unit="Lít", opening_qty=10.0, opening_value=1_000_000.0, in_qty=5.0, in_value=500_000.0,
                  out_qty=3.0, out_value=300_000.0, closing_qty=12.0, closing_value=1_200_000.0)
    co_ban.update(kw)
    return InventoryLine(**co_ban)


def tim(ket_qua: dict, kind: str) -> list[dict]:
    return [f for f in ket_qua["findings"] if f["kind"] == kind]


def test_dong_binh_thuong_khong_bi_canh_bao():
    assert not tim(audit_inventory([dong()]), "quantity_rounded_to_zero")


def test_nhap_ve_0_ma_gia_tri_con_thi_canh_bao_dung_cot():
    # 0,4 lít nhập bị làm tròn về 0; cân đối số lượng vẫn "đúng" vì tồn cuối cũng làm tròn theo.
    kq = audit_inventory([dong(in_qty=0.0, in_value=40_000.0, closing_qty=7.0, closing_value=740_000.0)])
    (f,) = tim(kq, "quantity_rounded_to_zero")
    assert f["severity"] == "trung bình"
    assert [c["cột"] for c in f["evidence"]["các_cột"]] == ["nhập trong kỳ"]
    assert f["evidence"]["các_cột"][0]["giá_trị"] == 40_000
    assert f["code"] == "DN-001"


def test_nhieu_cot_cung_mot_dong_chi_ra_mot_phat_hien():
    kq = audit_inventory([dong(in_qty=0.0, in_value=40_000.0, out_qty=0.0, out_value=30_000.0, closing_qty=10.0, closing_value=1_010_000.0)])
    (f,) = tim(kq, "quantity_rounded_to_zero")
    assert [c["cột"] for c in f["evidence"]["các_cột"]] == ["nhập trong kỳ", "xuất trong kỳ"]


@pytest.mark.parametrize("o_ton", [
    dict(opening_qty=2.0, opening_value=200_000.0, in_qty=0.0, in_value=0.0, out_qty=2.0, out_value=160_000.0, closing_qty=0.0, closing_value=40_000.0),
    dict(opening_qty=0.0, opening_value=40_000.0, in_qty=2.0, in_value=160_000.0, out_qty=2.0, out_value=200_000.0, closing_qty=0.0, closing_value=0.0),
], ids=["ton-cuoi", "ton-dau"])
def test_ton_dau_cuoi_ve_0_chi_ra_dung_mot_phat_hien_va_goi_y_neu_kha_nang_lam_tron(o_ton):
    kq = audit_inventory([dong(**o_ton)])
    (f,) = [f for f in kq["findings"] if f["kind"] in ("value_sign_conflict", "quantity_rounded_to_zero")]
    assert f["kind"] == "value_sign_conflict"
    assert "làm tròn" in f["suggestion"]


@pytest.mark.parametrize("gia_tri", [None, 0.0, 1.0, 2.0])
def test_khong_canh_bao_khi_gia_tri_chua_biet_bang_0_hoac_chi_la_le_dong(gia_tri):
    """`None` là chưa biết (không coi là 0); giá trị bằng 0 thật hoặc chỉ vài đồng lẻ thì không phải dấu hiệu làm tròn."""
    kq = audit_inventory([dong(opening_qty=0.0, opening_value=gia_tri, in_qty=0.0, in_value=gia_tri, out_qty=0.0, out_value=gia_tri,
                               closing_qty=0.0, closing_value=gia_tri)])
    assert not tim(kq, "quantity_rounded_to_zero")


def test_ton_am_van_la_ton_am_khong_bi_nhan_nham_thanh_lam_tron():
    kq = audit_inventory([dong(opening_qty=0.0, opening_value=0.0, in_qty=0.0, in_value=0.0, out_qty=115.2, out_value=1_000_000.0,
                               closing_qty=-115.2, closing_value=-1_000_000.0)])
    assert tim(kq, "negative_stock")
    assert not tim(kq, "quantity_rounded_to_zero")


def test_canh_bao_khong_sua_so_va_khong_doi_cac_phat_hien_khac():
    d = dong(in_qty=0.0, in_value=40_000.0, closing_qty=7.0, closing_value=740_000.0)
    truoc = (d.in_qty, d.in_value, d.closing_qty, d.closing_value)
    kq = audit_inventory([d])
    assert (d.in_qty, d.in_value, d.closing_qty, d.closing_value) == truoc, "không được sửa số của người dùng"
    assert {f["kind"] for f in kq["findings"]} >= {"quantity_rounded_to_zero"}


@pytest.mark.parametrize("gia_tri_xuat, la_hang_chet", [(300_000.0, False), (0.0, True), (None, True)])
def test_xuat_co_gia_tri_ma_so_luong_0_thi_khong_goi_la_hang_chet(gia_tri_xuat, la_hang_chet):
    d = dong(in_qty=0.0, in_value=0.0, out_qty=0.0, out_value=gia_tri_xuat, closing_qty=10.0)
    d.closing_value = (d.opening_value or 0) - (gia_tri_xuat or 0)       # dòng phải tự cân, nếu không mọi phép soát khác dừng lại
    kq = audit_inventory([d], period_start="2026-01-01", period_end="2026-12-31")
    assert bool(tim(kq, "dead_stock")) is la_hang_chet
