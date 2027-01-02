"""
Kiểm thử engine kiểm toán tồn kho (src/core/inventory.py).

DỮ LIỆU Ở ĐÂY LÀ TỔNG HỢP, KHÔNG PHẢI CỦA KHÁCH (P2).
Các con số được dựng lại để tái tạo ĐÚNG những quan hệ số học có trong bản
xuất thật của khách (TỔNG HỢP TỒN KHO, MISA), nhưng làm tròn cho dễ đọc:

  - tồn cuối âm (xuất nhiều hơn số có)
  - đơn giá tồn cuối cao hơn mọi giá đầu vào
  - FIFO và bình quân chạy song song trong cùng một kỳ
  - hàng chết, hàng bán chậm, giá nhập nhảy vọt
  - kho khuyến mại ghi số lượng nhưng giá trị bằng 0

Giá vốn thật của khách KHÔNG được commit vào repo.
"""

from __future__ import annotations

import pytest

from src.core.inventory import (
    InventoryLine,
    audit_inventory,
    fill_missing_cogs,
    unit_cost_table,
)
from src.core.reporting import ReportRequest, SaleLine, build_report

PERIOD = {"period_start": "2026-01-01", "period_end": "2026-07-24"}  # 205 ngày, tính cả hai đầu


def kinds(result, severity=None):
    return {
        f["kind"] for f in result["findings"]
        if severity is None or f["severity"] == severity
    }


def one(result, kind):
    hits = [f for f in result["findings"] if f["kind"] == kind]
    assert hits, f"không tìm thấy phát hiện '{kind}'; có: {kinds(result)}"
    return hits[0]


# --- một dòng hoàn toàn sạch: không được sinh phát hiện nào -----------------

CLEAN = InventoryLine(
    code="VT0001", name="Dầu động cơ A", unit="Lít",
    opening_qty=100, opening_value=6_000_000,      # 60.000/lít
    in_qty=400, in_value=24_800_000,               # 62.000/lít
    out_qty=300, out_value=18_480_000,             # 61.600 = bình quân cả kỳ
    closing_qty=200, closing_value=12_320_000,     # 61.600/lít
)


def test_dong_sach_khong_sinh_phat_hien():
    r = audit_inventory([CLEAN], **PERIOD)
    assert r["findings"] == []
    assert r["explain"]["confidence"] == "cao"


def test_can_doi_du_lieu_that_van_khop():
    """Bảng kế toán luôn cân đối — engine không được báo động giả ở đây."""
    r = audit_inventory([CLEAN], **PERIOD)
    assert "balance_mismatch" not in kinds(r)


# --- A. cân đối ------------------------------------------------------------

def test_lech_so_luong_bi_bat():
    ln = InventoryLine(code="X", opening_qty=10, in_qty=5, out_qty=3, closing_qty=99)
    f = one(audit_inventory([ln], **PERIOD), "balance_mismatch")
    assert f["severity"] == "cao"
    assert f["evidence"]["cuối_kỳ_phải_là"] == 12


def test_lech_gia_tri_bi_bat():
    ln = InventoryLine(
        code="X", opening_qty=10, opening_value=1000, in_qty=5, in_value=500,
        out_qty=3, out_value=300, closing_qty=12, closing_value=9999,
    )
    fs = [f for f in audit_inventory([ln], **PERIOD)["findings"]
          if f["kind"] == "balance_mismatch"]
    assert any(f["evidence"].get("cuối_kỳ_phải_là") == 1200 for f in fs)


def test_lam_tron_mot_dong_khong_bi_bao_dong_gia():
    """Phần mềm kế toán làm tròn đến đồng — chênh 1đ không phải lỗi."""
    ln = InventoryLine(
        code="X", opening_qty=10, opening_value=1000, in_qty=5, in_value=500,
        out_qty=3, out_value=300, closing_qty=12, closing_value=1201,
    )
    assert "balance_mismatch" not in kinds(audit_inventory([ln], **PERIOD))


# --- B. tồn âm -------------------------------------------------------------

def test_ton_am_bi_bat():
    """87 + 4400 − 4508 = −21: xuất nhiều hơn số thực có."""
    ln = InventoryLine(
        code="VT00059", name="Diesel 200L", unit="Lít",
        opening_qty=87, opening_value=5_000_000,
        in_qty=4400, in_value=254_000_000,
        out_qty=4508, out_value=260_200_000,
        closing_qty=-21, closing_value=-1_200_000,
    )
    f = one(audit_inventory([ln], **PERIOD), "negative_stock")
    assert f["severity"] == "cao"
    assert f["evidence"]["thiếu"] == 21
    assert f["money_impact"] == 1_200_000     # trị tuyệt đối, không âm


# --- C. trôi giá vốn + mâu thuẫn dấu ---------------------------------------
#
# Nhóm test này canh một hồi quy CỤ THỂ: bản đầu của engine coi "đơn giá tồn
# cuối cao hơn mọi giá đầu vào" là bằng chứng sổ ghi sai, và gắn cờ oan 18/18
# mã trên bản xuất thật. Với FIFO + giá tăng trong kỳ, đó là kết quả ĐÚNG.

def test_fifo_gia_tang_KHONG_bi_coi_la_loi():
    """
    Hồi quy 30/07/2026. Chữ ký FIFO giá tăng: xuất < bình quân < tồn cuối.
    Không có giá từng lô thì không thể kết luận sổ sai — và không được kết luận.
    """
    ln = InventoryLine(
        code="VT00023", unit="Lít",
        opening_qty=100, opening_value=5_000_000,     # 50.000
        in_qty=900, in_value=54_000_000,              # 60.000 bình quân cả kỳ
        out_qty=900, out_value=52_000_000,            # 57.777 — bán lô cũ rẻ
        closing_qty=100, closing_value=7_000_000,     # 70.000 — còn lô mới đắt
    )
    ks = kinds(audit_inventory([ln], **PERIOD))
    assert "impossible_closing_cost" not in ks
    assert "impossible_out_cost" not in ks


def test_gia_von_ton_cao_hon_da_ban_thi_hoi_truoc_khi_doi_gia_ban():
    """Có thể đúng (lô sau đắt hơn), cũng có thể giá xuất kho chưa tính lại: bảng này không phân biệt được."""
    ln = InventoryLine(
        code="VT00023", unit="Lít",
        opening_qty=100, opening_value=5_000_000,
        in_qty=900, in_value=54_000_000,
        out_qty=900, out_value=52_000_000,            # 57.777,78/lít
        closing_qty=100, closing_value=7_000_000,     # 70.000/lít
    )
    f = one(audit_inventory([ln], **PERIOD), "rising_cost_basis")
    assert f["severity"] == "trung bình"
    assert f["evidence"]["chênh_lệch_pct"] == pytest.approx(21.2, abs=0.3)
    assert f["money_impact"] == pytest.approx(1_222_222, abs=2)
    assert "Hỏi kế toán trước khi đổi giá bán" in f["suggestion"]


def test_gia_von_ton_thap_hon_da_ban_la_co_hoi_khong_phai_loi():
    ln = InventoryLine(
        code="Y", opening_qty=100, opening_value=7_000_000,
        in_qty=100, in_value=5_000_000,
        out_qty=100, out_value=7_000_000,             # 70.000
        closing_qty=100, closing_value=5_000_000,     # 50.000
    )
    f = one(audit_inventory([ln], **PERIOD), "falling_cost_basis")
    assert f["severity"] == "thấp"


def test_troi_gia_von_nho_thi_im_lang():
    ln = InventoryLine(
        code="Y", opening_qty=100, opening_value=5_000_000,
        in_qty=100, in_value=5_100_000,
        out_qty=100, out_value=5_000_000,             # 50.000
        closing_qty=100, closing_value=5_100_000,     # 51.000 -> +2%
    )
    ks = kinds(audit_inventory([ln], **PERIOD))
    assert "rising_cost_basis" not in ks


def test_con_hang_ma_gia_tri_am_la_mau_thuan_that():
    ln = InventoryLine(code="Z", opening_qty=0, opening_value=0,
                       in_qty=100, in_value=1_000_000,
                       out_qty=40, out_value=2_000_000,
                       closing_qty=60, closing_value=-1_000_000)
    f = one(audit_inventory([ln], **PERIOD), "value_sign_conflict")
    assert f["severity"] == "cao"
    assert f["money_impact"] == 1_000_000


def test_het_hang_ma_con_gia_tri_treo_lai():
    ln = InventoryLine(code="Z", opening_qty=100, opening_value=5_000_000,
                       in_qty=0, in_value=0,
                       out_qty=100, out_value=3_000_000,
                       closing_qty=0, closing_value=2_000_000)
    f = one(audit_inventory([ln], **PERIOD), "value_sign_conflict")
    assert f["severity"] == "cao" and "tính lại giá xuất kho" in f["suggestion"]


# --- D. phương pháp tính giá vốn -------------------------------------------

_BINH_QUAN = InventoryLine(
    code="BQ1", opening_qty=100, opening_value=5_000_000,   # 50.000
    in_qty=100, in_value=7_000_000,                         # 70.000
    out_qty=100, out_value=6_000_000,                       # 60.000 = bình quân
    closing_qty=100, closing_value=6_000_000,
)
_FIFO = InventoryLine(
    code="FF1", opening_qty=140, opening_value=9_800_000,   # 70.000
    in_qty=320, in_value=29_760_000,                        # 93.000
    out_qty=105, out_value=7_350_000,                       # 70.000 = giá lô đầu kỳ
    closing_qty=355, closing_value=32_210_000,
)


def test_vai_ma_trung_so_binh_quan_khong_phai_la_hai_phuong_phap():
    """Bản trước báo mức CAO "hai phương pháp chạy song song" cho đúng bảng này. Bảng tổng hợp không chứng minh được điều đó."""
    ks = kinds(audit_inventory([_BINH_QUAN, _BINH_QUAN, _FIFO], **PERIOD))
    assert not ks & {"costing_method_mixed", "issue_cost_outlier"}


def _bq(ma: str, gia_nhap: int) -> InventoryLine:
    """Sổ tính bình quân cả kỳ: 100 đơn vị giá 50.000 + 100 đơn vị giá `gia_nhap`, xuất 100."""
    nhap = 100 * gia_nhap
    return InventoryLine(code=ma, opening_qty=100, opening_value=5_000_000, in_qty=100, in_value=nhap,
                         out_qty=100, out_value=(5_000_000 + nhap) / 2, closing_qty=100, closing_value=(5_000_000 + nhap) / 2)


def test_ca_so_theo_binh_quan_ma_mot_ma_lac_thi_hoi():
    so = [_bq(f"M{i}", 60_000 + i * 1_000) for i in range(9)]
    lac = InventoryLine(code="LAC", opening_qty=100, opening_value=5_000_000, in_qty=100, in_value=7_000_000,
                        out_qty=100, out_value=5_000_000, closing_qty=100, closing_value=7_000_000)
    f = one(audit_inventory([*so, lac], **PERIOD), "issue_cost_outlier")
    assert f["code"] == "LAC" and f["severity"] == "trung bình"
    assert f["money_impact"] == pytest.approx(1_000_000)
    assert "issue_cost_outlier" not in kinds(audit_inventory(so, **PERIOD))


def test_ma_khong_can_doi_thi_khong_hoi_them_ve_gia_xuat():
    so = [_bq(f"M{i}", 60_000 + i * 1_000) for i in range(9)]
    lech = InventoryLine(code="LECH", opening_qty=100, opening_value=5_000_000, in_qty=100, in_value=7_000_000,
                         out_qty=100, out_value=5_000_000, closing_qty=50, closing_value=7_000_000)
    ks = {f["kind"] for f in audit_inventory([*so, lech], **PERIOD)["findings"] if f["code"] == "LECH"}
    assert "balance_mismatch" in ks and "issue_cost_outlier" not in ks


# --- D2. đơn giá phi lý, xuất chưa có giá vốn, dòng hỏng ---------------------

def _mua(gia_nhap: float) -> InventoryLine:
    """Đầu kỳ 10 đơn vị giá 100.000, nhập 20 đơn vị, chưa xuất."""
    nhap = 20 * gia_nhap
    return InventoryLine(code="GIA", unit="chai", opening_qty=10, opening_value=1_000_000, in_qty=20, in_value=nhap, closing_qty=30, closing_value=1_000_000 + nhap)


@pytest.mark.parametrize("gia, bi_bat", [(1_000_000, True), (10_000, True), (300_000, True), (290_000, False), (35_000, False), (0, False)])
def test_don_gia_nhap_gap_nhieu_lan_la_nghi_go_sai_chu_khong_phai_tang_gia(gia, bi_bat):
    r = audit_inventory([_mua(gia)], **PERIOD)
    assert ("unit_price_outlier" in kinds(r, "cao")) is bi_bat
    if bi_bat:
        assert not kinds(r) & {"price_jump", "rising_cost_basis"}       # một lỗi, một phát hiện
        assert one(r, "unit_price_outlier")["money_impact"] == pytest.approx(abs(20 * gia - 2_000_000))
    if gia == 0:
        assert "price_jump" not in kinds(r)         # nhập 0 đồng là hàng tặng, không phải "giá giảm 100%"


def test_xuat_kho_ma_gia_von_0_thi_hoi_da_tinh_gia_xuat_kho_chua():
    ln = InventoryLine(code="X", opening_qty=10, opening_value=1_000_000, in_qty=20, in_value=2_000_000, out_qty=15, out_value=0, closing_qty=15, closing_value=3_000_000)
    f = one(audit_inventory([ln], **PERIOD), "issue_without_cost")
    assert f["severity"] == "cao" and f["money_impact"] == 1_500_000
    tang = InventoryLine(code="T", in_qty=20, in_value=0, out_qty=15, out_value=0, closing_qty=5, closing_value=0)
    chua_biet = InventoryLine(code="C", opening_qty=10, opening_value=1_000_000, out_qty=5, out_value=None, closing_qty=5, closing_value=500_000)
    assert "issue_without_cost" not in kinds(audit_inventory([tang, chua_biet], **PERIOD))


def test_con_hang_ma_gia_von_da_tru_het_vao_phan_da_xuat():
    ln = InventoryLine(code="H", in_qty=10, in_value=1_000_000, out_qty=4, out_value=1_000_000, closing_qty=6, closing_value=0)
    ks = kinds(audit_inventory([ln], **PERIOD))
    assert "stock_cost_used_up" in ks and not ks & {"zero_valued_stock", "falling_cost_basis"}


def test_dong_lech_nho_van_bao_ton_am_kem_tien_va_chay_cac_phep_soat_khac():
    """Thành, PR #403: tồn -500 lít mà số lượng lệch 0,1 do làm tròn thì trước đó mất hẳn phát hiện tồn âm."""
    ln = InventoryLine(code="AM", unit="lít", opening_qty=100, opening_value=1_000_000, in_qty=400, in_value=4_000_000, out_qty=1000, out_value=10_000_000, closing_qty=-500.1, closing_value=-5_000_000)
    r = audit_inventory([ln], **PERIOD)
    assert one(r, "negative_stock")["money_impact"] == 5_000_000
    lech = one(r, "balance_mismatch")
    assert lech["severity"] == "trung bình" and "làm tròn" in lech["suggestion"]
    tang = InventoryLine(code="T", opening_qty=100, opening_value=1_000_000, in_qty=100, in_value=1_500_000, out_qty=0, out_value=0, closing_qty=200.1, closing_value=2_500_000)
    assert "price_jump" in kinds(audit_inventory([tang], **PERIOD)), "lệch cỡ làm tròn không được tắt các phép soát khác"


@pytest.mark.parametrize("cuoi, muc", [(148, "trung bình"), (147, "cao")])
def test_moc_giua_lech_lam_tron_va_tep_hong(cuoi, muc):
    ln = InventoryLine(code="A", opening_qty=100, in_qty=300, out_qty=250, closing_qty=cuoi)
    assert one(audit_inventory([ln], **PERIOD), "balance_mismatch")["severity"] == muc


def test_nhap_hang_gia_0_thi_hoi_hang_tang_hay_thieu_don_gia():
    """Thành, PR #403: đầu kỳ 10 lít giá 1.000.000, nhập 100 lít giá 0, xuất 50 lít bình quân."""
    ln = InventoryLine(code="N", unit="lít", opening_qty=10, opening_value=1_000_000, in_qty=100, in_value=0, out_qty=50, out_value=454_545, closing_qty=60, closing_value=545_455)
    f = one(audit_inventory([ln], **PERIOD), "purchase_zero_value")
    assert "hàng tặng hay phiếu nhập thiếu đơn giá" in f["suggestion"] and f["evidence"]["quy_theo_giá_đầu_kỳ"] == 10_000_000
    assert f["money_impact"] is None, "chưa biết là hàng tặng hay thiếu giá thì chưa có số tiền ảnh hưởng"
    assert "price_jump" not in kinds(audit_inventory([ln], **PERIOD))


@pytest.mark.parametrize("doi", [{"in_value": None}, {"in_qty": 0}, {"opening_qty": 0, "opening_value": 0}, {"in_value": 9_000_000}])
def test_khong_hoi_thieu_don_gia_khi_chua_biet_hoac_khong_nhap(doi):
    ln = InventoryLine(**{"code": "N", "opening_qty": 10, "opening_value": 1_000_000, "in_qty": 100, "in_value": 0, "closing_qty": 110, "closing_value": 1_000_000} | doi)
    assert "purchase_zero_value" not in kinds(audit_inventory([ln], **PERIOD))


def test_dong_hong_chi_giu_ton_am_va_gia_tri_nguoc_dau_con_lai_dung():
    ln = InventoryLine(code="HONG", opening_qty=10, opening_value=1_000_000, in_qty=25, in_value=2_500_000, out_qty=1, out_value=100_000, closing_qty=20, closing_value=-5)
    fs = audit_inventory([ln], **PERIOD)["findings"]
    assert [f["kind"] for f in fs] == ["value_sign_conflict", "balance_mismatch"]
    fs = fs[1:]
    assert fs[0]["evidence"]["cuối_kỳ_phải_là"] == 34 and fs[0]["evidence"]["giá_trị_cuối_kỳ_ghi"] == -5


@pytest.mark.parametrize("du, muc", [(900, None), (5_000, "thấp"), (50_000, "cao")])
def test_het_hang_con_vai_dong_le_thi_khong_bao(du, muc):
    ln = InventoryLine(code="L", opening_qty=10, opening_value=1_000_000 + du, out_qty=10, out_value=1_000_000, closing_qty=0, closing_value=du)
    fs = [f for f in audit_inventory([ln], **PERIOD)["findings"] if f["kind"] == "value_sign_conflict"]
    assert [f["severity"] for f in fs] == ([muc] if muc else [])


def test_quy_mot_dung_90_ngay_nen_van_soat_hang_dung_im():
    ln = InventoryLine(code="D", opening_qty=50, opening_value=3_000_000, closing_qty=50, closing_value=3_000_000)
    r = audit_inventory([ln], period_start="2026-01-01", period_end="2026-03-31")
    assert r["period"]["days"] == 90 and "dead_stock" in kinds(r)


def test_ton_am_khong_noi_chac_lai_gop_bi_sai():
    ln = InventoryLine(code="AM", unit="chai", opening_qty=5, opening_value=500_000, out_qty=10, out_value=500_000, closing_qty=-5, closing_value=0)
    f = one(audit_inventory([ln], **PERIOD), "negative_stock")
    assert f["money_impact"] == 500_000 and "ghi nhầm mã" in f["suggestion"] and "chưa phải số lãi bị sai" in f["suggestion"]


def test_khong_doan_phuong_phap_khi_thieu_bang_chung():
    """Giá đầu kỳ trùng giá nhập -> FIFO và bình quân cho cùng kết quả."""
    ln = InventoryLine(
        code="A", opening_qty=100, opening_value=5_000_000,
        in_qty=100, in_value=5_000_000, out_qty=50, out_value=2_500_000,
        closing_qty=150, closing_value=7_500_000,
    )
    r = audit_inventory([ln], **PERIOD)
    assert r["explain"]["costing_methods_detected"] == {}


def test_bien_gia_qua_hep_thi_khong_ket_luan_phuong_phap():
    """
    Hồi quy 30/07/2026: trên sổ thật, nhiều mã chỉ lệch vài đồng tới vài trăm đồng
    giữa giá đầu kỳ và giá nhập. Ở biên đó FIFO và bình quân cho cùng con
    số, nên mọi kết luận về phương pháp đều là nhiễu.
    """
    ln = InventoryLine(
        code="VT00016", opening_qty=252, opening_value=252 * 59_395,
        in_qty=1000, in_value=1000 * 59_400,
        out_qty=1000, out_value=1000 * 59_399,
        closing_qty=252, closing_value=252 * 59_399,
    )
    assert audit_inventory([ln], **PERIOD)["explain"]["costing_methods_detected"] == {}


def test_binh_quan_doi_ca_hang_xuat_lan_hang_ton_cung_don_gia():
    """
    Chữ ký bình quân là CẢ BA trùng nhau (xuất = tồn = bình quân). Chỉ so đơn
    giá xuất với bình quân là không đủ — đó là lỗi của bản đầu, khiến FIFO giá
    tăng bị nhận nhầm thành bình quân trên dữ liệu thật.
    """
    fifo_gia_tang = InventoryLine(
        code="VT00013", opening_qty=432, opening_value=432 * 64_889,
        in_qty=200, in_value=200 * 72_199,
        out_qty=101, out_value=101 * 64_889,        # đúng giá lô đầu kỳ
        closing_qty=531,
        closing_value=432 * 64_889 + 200 * 72_199 - 101 * 64_889,
    )
    detected = audit_inventory([fifo_gia_tang], **PERIOD)["explain"]["costing_methods_detected"]
    assert list(detected) == ["fifo"]


# --- E. hàng chết / bán chậm -----------------------------------------------

def test_hang_chet_bi_bat_khi_ky_du_dai():
    ln = InventoryLine(code="D", opening_qty=50, opening_value=3_000_000,
                       closing_qty=50, closing_value=3_000_000)
    f = one(audit_inventory([ln], **PERIOD), "dead_stock")
    assert f["money_impact"] == 3_000_000


def test_ky_ngan_thi_chua_xuat_la_binh_thuong():
    ln = InventoryLine(code="D", opening_qty=50, opening_value=3_000_000,
                       closing_qty=50, closing_value=3_000_000)
    r = audit_inventory([ln], period_start="2026-07-01", period_end="2026-07-24")
    assert "dead_stock" not in kinds(r)


def test_hang_ban_cham_bi_bat():
    """Bán 105 trong 204 ngày, tồn 355 -> đủ bán ~690 ngày."""
    r = audit_inventory([_FIFO], **PERIOD)
    f = one(r, "slow_moving")
    assert f["evidence"]["số_ngày_đủ_bán"] == pytest.approx(690, abs=15)


# --- F. giá nhập nhảy vọt ---------------------------------------------------

def test_gia_nhap_tang_manh_bi_canh_bao():
    f = one(audit_inventory([_FIFO], **PERIOD), "price_jump")
    assert f["evidence"]["thay_đổi_pct"] == pytest.approx(32.9, abs=0.5)
    assert "bán lỗ" not in f["suggestion"]          # bảng này không có giá bán


def test_gia_nhap_giam_la_muc_thap():
    ln = InventoryLine(code="G", opening_qty=10, opening_value=1_000_000,
                       in_qty=10, in_value=700_000, out_qty=20, out_value=1_700_000,
                       closing_qty=0, closing_value=0)
    f = one(audit_inventory([ln], **PERIOD), "price_jump")
    assert f["severity"] == "thấp"


# --- G. kho khuyến mại: có số lượng, không có giá trị -----------------------

def test_hang_khong_ghi_nhan_gia_tri():
    ln = InventoryLine(code="KM00001", name="Dầu xe máy KM", unit="Lít",
                       opening_qty=836.8, opening_value=0,
                       in_qty=2092.8, in_value=0,
                       out_qty=1497.6, out_value=0,
                       closing_qty=1432.0, closing_value=0)
    f = one(audit_inventory([ln], warehouse="KHO KHUYẾN MẠI", **PERIOD),
            "zero_valued_stock")
    assert f["severity"] == "trung bình"            # hàng nhà cung cấp cho là chuyện thường: hỏi, không kết tội
    assert "nhà cung cấp cho" in f["suggestion"] and "tự mua" in f["suggestion"]


def test_hang_ton_khong_phat_sinh_thi_khong_bao_gia_tri_0():
    """Chưa nhập chưa xuất thì giá trị 0 không nói lên điều gì."""
    ln = InventoryLine(code="K", opening_qty=5, opening_value=0, closing_qty=5,
                       closing_value=0)
    assert "zero_valued_stock" not in kinds(audit_inventory([ln], **PERIOD))


# --- H. tổng hợp & xếp hạng -------------------------------------------------

def test_tong_hop_va_vong_quay():
    r = audit_inventory([CLEAN], **PERIOD)
    s = r["summary"]
    assert s["out_value"] == 18_480_000          # = giá vốn hàng bán của kỳ
    assert s["closing_value"] == 12_320_000
    # tồn bình quân (6tr + 12,32tr)/2 = 9,16tr -> vòng quay 18,48/9,16
    assert s["turnover"] == pytest.approx(2.02, abs=0.05)
    assert s["days_on_hand"] == pytest.approx(101, abs=3)


@pytest.mark.parametrize("dong, kind", [
    (InventoryLine(code="Q", in_qty=30, in_value=0, closing_qty=30, closing_value=0), "zero_valued_stock"),
    (InventoryLine(code="N", opening_qty=10, opening_value=600_000, in_qty=10, in_value=0,
                   out_qty=5, out_value=150_000, closing_qty=15, closing_value=450_000), "purchase_zero_value"),
])
def test_hang_0_dong_chua_xac_nhan_thi_khong_ghi_do_tin_cay_cao(dong, kind):
    """Không có mức cao nào, nhưng giá vốn còn chờ người xác nhận."""
    r = audit_inventory([dong, CLEAN], **PERIOD)
    assert kind in [f["kind"] for f in r["findings"]] and all(f["severity"] != "cao" for f in r["findings"])
    assert r["explain"]["confidence"] == "trung bình"


def test_nhan_dien_mua_dut_ban_doan():
    cd = InventoryLine(code="CD", in_qty=100, in_value=6_000_000,
                       out_qty=100, out_value=6_000_000,
                       closing_qty=0, closing_value=0)
    s = audit_inventory([cd, CLEAN], **PERIOD)["summary"]
    assert s["cross_dock_skus"] == 1
    assert s["cross_dock_value"] == 6_000_000


def test_thieu_cot_gia_tri_duoc_dem_rieng_khong_coi_la_0():
    ln = InventoryLine(code="M", opening_qty=10, in_qty=5, out_qty=5, closing_qty=10)
    r = audit_inventory([ln, CLEAN], **PERIOD)
    assert any("thiếu cột giá trị" in w for w in r["warnings"])
    assert r["summary"]["out_value"] == CLEAN.out_value   # không cộng None như 0


def test_phat_hien_xep_theo_muc_do_nghiem_trong():
    ln_cao = InventoryLine(code="A", opening_qty=1, in_qty=0, out_qty=5,
                           closing_qty=-4, closing_value=-100)
    ln_tb = InventoryLine(code="B", opening_qty=50, opening_value=3_000_000,
                          closing_qty=50, closing_value=3_000_000)
    r = audit_inventory([ln_tb, ln_cao], **PERIOD)
    assert r["findings"][0]["severity"] == "cao"
    assert r["explain"]["confidence"] == "trung bình"
    assert any("mức CAO" in w for w in r["warnings"])


# --- I. cầu nối sang reporting.py ------------------------------------------

def test_bang_tra_don_gia_uu_tien_gia_xuat():
    t = unit_cost_table([CLEAN])
    assert t["VT0001"] == pytest.approx(61_600)
    assert t["Dầu động cơ A"] == pytest.approx(61_600)   # tra được cả bằng tên


def test_bang_tra_lui_ve_ton_cuoi_khi_khong_co_xuat():
    ln = InventoryLine(code="P", opening_qty=0, in_qty=10, in_value=500_000,
                       out_qty=0, out_value=0, closing_qty=10, closing_value=500_000)
    assert unit_cost_table([ln])["P"] == pytest.approx(50_000)


def test_dien_gia_von_con_thieu():
    sales = [
        SaleLine(date="2026-03-01", revenue=1_000_000, product="VT0001", quantity=10),
        SaleLine(date="2026-03-02", revenue=500_000, product="Dầu động cơ A", quantity=5),
    ]
    stats = fill_missing_cogs(sales, unit_cost_table([CLEAN]))
    assert stats["filled"] == 2
    assert stats["coverage_pct"] == 100.0
    assert sales[0].cogs == pytest.approx(616_000)
    assert any("ƯỚC TÍNH" in n for n in stats["notes"])


def test_khong_ghi_de_gia_von_da_co():
    sales = [SaleLine(date="2026-03-01", revenue=1_000_000, product="VT0001",
                      quantity=10, cogs=123_456)]
    stats = fill_missing_cogs(sales, unit_cost_table([CLEAN]))
    assert sales[0].cogs == 123_456
    assert stats["filled"] == 0 and stats["already_had_cogs"] == 1


def test_thieu_so_luong_thi_bo_qua_chu_khong_doan():
    sales = [SaleLine(date="2026-03-01", revenue=1_000_000, product="VT0001")]
    stats = fill_missing_cogs(sales, unit_cost_table([CLEAN]))
    assert sales[0].cogs is None
    assert stats["skipped_no_quantity"] == 1


def test_khong_khop_ten_thi_bao_ro():
    sales = [SaleLine(date="2026-03-01", revenue=1_000_000, product="Hàng lạ",
                      quantity=3)]
    stats = fill_missing_cogs(sales, unit_cost_table([CLEAN]))
    assert stats["skipped_no_match"] == 1
    assert sales[0].cogs is None


def test_cau_noi_nang_do_phu_gia_von_cua_bao_cao():
    """Đây là lý do tồn tại của cả module: báo cáo lãi lỗ hết phải nói 'chưa đủ'."""
    sales = [
        SaleLine(date="2026-03-01", revenue=1_000_000, product="VT0001", quantity=10),
        SaleLine(date="2026-04-01", revenue=2_000_000, product="VT0001", quantity=20),
    ]
    truoc = build_report(ReportRequest(granularity="quarter", sales=list(sales)))
    assert truoc["explain"]["cogs_coverage_pct"] == 0.0
    assert truoc["explain"]["confidence"] == "thấp"

    fill_missing_cogs(sales, unit_cost_table([CLEAN]))
    sau = build_report(ReportRequest(granularity="quarter", sales=sales))
    assert sau["explain"]["cogs_coverage_pct"] == 100.0
    assert sau["explain"]["confidence"] == "cao"


# --- J. tầng REST + vòng agentic -------------------------------------------

_LINE_JSON = {
    "code": "VT00023", "name": "Diesel CF-4", "unit": "Lít",
    "opening_qty": 100, "opening_value": 5_000_000,
    "in_qty": 900, "in_value": 54_000_000,
    "out_qty": 900, "out_value": 52_000_000,
    "closing_qty": 100, "closing_value": 7_000_000,
}


def test_endpoint_inventory_audit():
    from fastapi.testclient import TestClient

    from src.api.main import app

    resp = TestClient(app).post("/tools/inventory-audit", json={
        "lines": [_LINE_JSON], "warehouse": "KHO HÀNG HÓA",
        "period_start": "2026-01-01", "period_end": "2026-07-24",
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["warehouse"] == "KHO HÀNG HÓA"
    assert body["period"]["days"] == 205
    assert "rising_cost_basis" in {f["kind"] for f in body["findings"]}


@pytest.mark.asyncio
async def test_vong_agentic_goi_duoc_tool():
    """Tool phải gọi được qua run_tool — cùng một định nghĩa, ba nơi dùng (P4)."""
    from src.api.routes.tools import get_tool_defs, run_tool

    assert "inventory_audit" in {t["name"] for t in get_tool_defs()}
    out = await run_tool("inventory_audit", {"lines": [_LINE_JSON]})
    assert "findings" in out and "error" not in out


@pytest.mark.asyncio
async def test_tham_so_sai_tra_loi_co_cau_truc_khong_nem_ngoai_le():
    from src.api.routes.tools import run_tool

    out = await run_tool("inventory_audit", {"lines": [{"name": "thiếu mã"}]})
    assert out["error"] == "tham số không hợp lệ"
