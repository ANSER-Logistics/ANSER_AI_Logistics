"""
Kiểm thử src/core/period_diff.py — số cũ đã đổi giữa hai lần xuất. Mọi mã hàng và con số là hư cấu.

Phần quan trọng nhất KHÔNG phải là "bắt được lỗi" mà là "im lặng đúng chỗ":
kỳ dài hơn thì số tăng lên là bình thường, và giá vốn bình quân được tính lại
cũng là bình thường. Một công cụ báo động cả hai thứ đó sẽ bị tắt sau một tuần.

Khi đã nói thì phải HỎI: bảng tổng hợp không cho thấy phiếu nào, và số đổi có khi là sửa cho đúng.
"""

from __future__ import annotations

import pytest

from src.core.inventory import InventoryLine
from src.core.inventory_import import ParseResult
from src.core.period_diff import doi_chieu_hai_lan_xuat


def _ky(lines, den, tu="2026-01-01", kho="KHO HÀNG HÓA") -> ParseResult:
    return ParseResult(lines=lines, warehouse=kho, period_start=tu, period_end=den)


def _dong(code, **kw) -> InventoryLine:
    goc = dict(name="Dầu nhớt thử", unit="Lít", opening_qty=0.0, opening_value=0.0,
               in_qty=0.0, in_value=0.0, out_qty=0.0, out_value=0.0,
               closing_qty=0.0, closing_value=0.0)
    goc.update(kw)
    return InventoryLine(code=code, **goc)


def _kinds(kq) -> list[str]:
    return [f["kind"] for f in kq["findings"]]


# ---------------------------------------------------------------------------
# Đúng một lượng xuất chạy từ mã này sang mã kia
# ---------------------------------------------------------------------------

def _hai_ky_doi_ma(den_truoc="2026-07-24", den_sau="2026-08-11"):
    truoc = _ky([
        _dong("MA-01", opening_qty=80, opening_value=4_800_000,
              in_qty=1000, in_value=60_000_000,
              out_qty=1100, out_value=66_000_000,
              closing_qty=-20, closing_value=-1_200_000),
        _dong("MA-02", opening_qty=30, opening_value=1_500_000,
              in_qty=200, in_value=10_000_000,
              out_qty=230, out_value=11_500_000,
              closing_qty=0, closing_value=0),
    ], den=den_truoc)
    sau = _ky([
        _dong("MA-01", opening_qty=80, opening_value=4_800_000,
              in_qty=1000, in_value=60_000_000,
              out_qty=1000, out_value=60_000_000,
              closing_qty=80, closing_value=4_800_000),
        _dong("MA-02", opening_qty=30, opening_value=1_500_000,
              in_qty=200, in_value=10_000_000,
              out_qty=330, out_value=11_500_000,
              closing_qty=-100, closing_value=0),
    ], den=den_sau)
    return truoc, sau


def test_bat_duoc_so_xuat_luy_ke_GIAM():
    """Cùng ngày bắt đầu mà xuất luỹ kế giảm: mọi phép kiểm trên MỘT bản báo cáo đều không thấy được."""
    kq = doi_chieu_hai_lan_xuat(*_hai_ky_doi_ma())
    giam = [f for f in kq["findings"] if f["kind"] == "history_decreased"]
    assert len(giam) == 1
    f = giam[0]
    assert f["code"] == "MA-01"
    assert f["severity"] == "cao"
    assert f["evidence"]["chênh"] == -100.0
    assert f["money_impact"] == 6_000_000


def test_chi_dung_ma_nhan_dung_bang_luong_bi_mat_va_hoi_chu_khong_ket_luan():
    """Mã nhận chỉ là ứng viên: đổi mã một phiếu có khi là kế toán sửa cho đúng, có khi chỉ là trùng số."""
    kq = doi_chieu_hai_lan_xuat(*_hai_ky_doi_ma())
    f = next(f for f in kq["findings"] if f["kind"] == "history_decreased")
    assert f["evidence"]["mã_tăng_đúng_bằng_lượng_này"] == ["MA-02"]
    goi_y = f["suggestion"]
    assert "Bản trước ghi xuất 1.100, bản này còn 1.000, giảm 100. Cùng lúc mã MA-02 tăng đúng 100." in goi_y
    assert "sửa cho đúng" in goi_y and "trùng số" in goi_y and "đếm lại kho" in goi_y


def test_nhieu_ma_cung_tang_dung_bang_thi_neu_het():
    truoc, sau = _hai_ky_doi_ma()
    truoc.lines.append(_dong("MA-03", out_qty=10))
    sau.lines.append(_dong("MA-03", out_qty=110))
    f = next(f for f in doi_chieu_hai_lan_xuat(truoc, sau)["findings"] if f["kind"] == "history_decreased")
    assert f["evidence"]["mã_tăng_đúng_bằng_lượng_này"] == ["MA-02", "MA-03"]
    assert "các mã MA-02, MA-03 mỗi mã tăng đúng 100" in f["suggestion"]


def test_ma_nhan_co_the_la_ma_chua_co_o_ban_truoc():
    truoc, sau = _hai_ky_doi_ma()
    sau.lines[1].out_qty = 230
    sau.lines.append(_dong("MA-MOI", out_qty=100, closing_qty=-100))
    f = next(f for f in doi_chieu_hai_lan_xuat(truoc, sau)["findings"] if f["kind"] == "history_decreased")
    assert f["evidence"]["mã_tăng_đúng_bằng_lượng_này"] == ["MA-MOI"]


def test_hai_ban_cung_ngay_ket_thuc_thi_khong_noi_ky_dai_hon():
    kq = doi_chieu_hai_lan_xuat(*_hai_ky_doi_ma(den_truoc="2026-08-11"))
    f = next(f for f in kq["findings"] if f["kind"] == "history_decreased")
    assert f["title"] == "Số xuất luỹ kế giảm so với bản xuất trước"
    assert "kỳ dài hơn" not in f["title"] + f["suggestion"].lower()


def test_khong_ghep_bua_khi_khong_co_ma_nao_khop():
    truoc, sau = _hai_ky_doi_ma()
    sau.lines[1].out_qty = 324          # tăng 94, không phải 100
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    f = next(f for f in kq["findings"] if f["kind"] == "history_decreased")
    assert "mã_tăng_đúng_bằng_lượng_này" not in f["evidence"]
    # Phiếu điều chỉnh ghi số âm cũng làm luỹ kế giảm: không được nói "phát sinh mới không thể làm giảm".
    assert "ghi số âm" in f["suggestion"] and "không thể" not in f["suggestion"]


def test_tom_tat_noi_ro_co_sua_hoi_to():
    kq = doi_chieu_hai_lan_xuat(*_hai_ky_doi_ma())
    assert kq["summary"]["có_sửa_hồi_tố"] is True
    assert kq["summary"]["số_mã_so_được"] == 2


# ---------------------------------------------------------------------------
# Im lặng đúng chỗ
# ---------------------------------------------------------------------------

def test_so_voi_chinh_no_thi_khong_co_phat_hien_nao():
    _, sau = _hai_ky_doi_ma()
    assert doi_chieu_hai_lan_xuat(sau, sau)["findings"] == []


def test_ky_dai_hon_ma_so_TANG_la_binh_thuong():
    truoc = _ky([_dong("A", in_qty=100, in_value=1000, out_qty=50, out_value=500)],
                den="2026-07-24")
    sau = _ky([_dong("A", in_qty=180, in_value=1800, out_qty=90, out_value=900)],
              den="2026-08-11")
    assert doi_chieu_hai_lan_xuat(truoc, sau)["findings"] == []


def test_gia_tri_XUAT_doi_ma_so_luong_giu_nguyen_thi_KHONG_bao():
    """
    Giá vốn bình quân cuối kỳ được tính lại trên kỳ dài hơn, nên giá trị xuất
    đổi trong khi số lượng xuất y nguyên là hệ quả bình thường của phương pháp
    tính giá. Bắt lỗi ở đây sẽ báo động trên gần như mọi mã hàng.
    """
    truoc = _ky([_dong("A", out_qty=100, out_value=6_000_000)], den="2026-07-24")
    sau = _ky([_dong("A", out_qty=100, out_value=6_350_000)], den="2026-08-11")
    assert doi_chieu_hai_lan_xuat(truoc, sau)["findings"] == []


def test_ma_moi_khong_co_ton_dau_ky_thi_khong_bao():
    """Hàng mới nhập lần đầu trong kỳ — không phải bất thường."""
    truoc = _ky([_dong("A")], den="2026-07-24")
    sau = _ky([_dong("A"), _dong("MOI", in_qty=4, in_value=7_360_000,
                                 closing_qty=4, closing_value=7_360_000)],
              den="2026-08-11")
    assert doi_chieu_hai_lan_xuat(truoc, sau)["findings"] == []


# ---------------------------------------------------------------------------
# Giá trị NHẬP đổi — có nhiều lý do đúng, nên hỏi
# ---------------------------------------------------------------------------

def test_gia_tri_NHAP_doi_ma_so_luong_giu_nguyen_thi_BAO():
    truoc = _ky([_dong("A", in_qty=100, in_value=6_000_000)], den="2026-07-24")
    sau = _ky([_dong("A", in_qty=100, in_value=6_500_000)], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert _kinds(kq) == ["purchase_value_changed"]
    f = kq["findings"][0]
    assert f["money_impact"] == 500_000 and f["severity"] == "trung bình"
    assert "giá trị nhập tăng 500.000 đồng" in f["suggestion"]
    for ly_do in ("phân bổ chi phí vận chuyển", "chiết khấu", "giá tạm tính", "công ty gửi hoá đơn chậm", "sửa đơn giá"):
        assert ly_do in f["suggestion"]


def test_gia_tri_nhap_giam_thi_ghi_la_giam():
    truoc = _ky([_dong("A", in_qty=100, in_value=6_500_000)], den="2026-07-24")
    sau = _ky([_dong("A", in_qty=100, in_value=6_000_000)], den="2026-08-11")
    assert "giá trị nhập giảm 500.000 đồng" in doi_chieu_hai_lan_xuat(truoc, sau)["findings"][0]["suggestion"]


# ---------------------------------------------------------------------------
# Tồn đầu kỳ — số cũ đã đổi, nhưng máy không biết kỳ trước đã nộp báo cáo chưa
# ---------------------------------------------------------------------------

def test_ton_dau_ky_doi_thi_bao_muc_cao():
    truoc = _ky([_dong("A", opening_qty=100, opening_value=6_000_000)], den="2026-07-24")
    sau = _ky([_dong("A", opening_qty=90, opening_value=5_400_000)], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert _kinds(kq) == ["opening_changed"], "số lượng và giá trị cùng đổi là một chuyện"
    f = kq["findings"][0]
    assert f["severity"] == "cao" and f["money_impact"] == 600_000
    assert f["title"] == "Tồn đầu kỳ đổi giữa hai lần xuất"
    assert f["evidence"] == {
        "đầu_kỳ_bản_trước": 100, "đầu_kỳ_bản_sau": 90, "chênh": -10,
        "giá_trị_bản_trước": 6_000_000, "giá_trị_bản_sau": 5_400_000, "chênh_giá_trị": -600_000,
    }
    c = f["suggestion"]
    assert "Tồn đầu kỳ giảm 10 Lít, giá trị giảm 600.000 đồng so với bản xuất trước" in c
    assert c.count("số nào khớp báo cáo tài chính kỳ trước?") == 1
    assert "Nếu kỳ trước đã nộp báo cáo" in c, "máy không biết kỳ trước đã nộp hay chưa"


@pytest.mark.parametrize("sau_doi, tieu_de, tien, khoa", [
    ({"opening_value": 1_200_000}, "Giá trị tồn đầu kỳ đổi giữa hai lần xuất", 200_000,
     {"giá_trị_bản_trước", "giá_trị_bản_sau", "chênh"}),
    ({"opening_qty": 12}, "Tồn đầu kỳ đổi giữa hai lần xuất", None,
     {"đầu_kỳ_bản_trước", "đầu_kỳ_bản_sau", "chênh"}),
    ({"opening_qty": 12, "opening_value": None}, "Tồn đầu kỳ đổi giữa hai lần xuất", None,
     {"đầu_kỳ_bản_trước", "đầu_kỳ_bản_sau", "chênh"}),
])
def test_ton_dau_chi_doi_mot_ve_thi_chi_noi_ve_do(sau_doi, tieu_de, tien, khoa):
    goc = {"opening_qty": 10, "opening_value": 1_000_000}
    kq = doi_chieu_hai_lan_xuat(_ky([_dong("A", **goc)], den="2026-07-24"),
                                _ky([_dong("A", **(goc | sau_doi))], den="2026-08-11"))
    [f] = kq["findings"]
    assert (f["title"], f["money_impact"], set(f["evidence"])) == (tieu_de, tien, khoa)


def test_chuyen_so_du_dau_ky_giua_hai_ma_thi_moi_ma_mot_phat_hien():
    truoc = _ky([_dong("A", opening_qty=10, opening_value=1_000_000), _dong("B", opening_qty=10, opening_value=1_000_000)],
                den="2026-07-24")
    sau = _ky([_dong("A", opening_qty=5, opening_value=500_000), _dong("B", opening_qty=15, opening_value=1_500_000)],
              den="2026-08-11")
    fs = doi_chieu_hai_lan_xuat(truoc, sau)["findings"]
    assert [(f["kind"], f["code"]) for f in fs] == [("opening_changed", "A"), ("opening_changed", "B")]


def test_ma_moi_ma_da_co_ton_dau_ky_thi_bao():
    truoc = _ky([_dong("A")], den="2026-07-24")
    sau = _ky([_dong("A"), _dong("LA", opening_qty=50, opening_value=3_000_000)],
              den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert _kinds(kq) == ["opening_appeared"]
    assert kq["findings"][0]["money_impact"] == 3_000_000


def test_ma_bien_mat_thi_bao():
    truoc = _ky([_dong("A", closing_qty=10, closing_value=600_000), _dong("B")],
                den="2026-07-24")
    sau = _ky([_dong("B")], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert _kinds(kq) == ["line_disappeared"]
    f = kq["findings"][0]
    assert f["code"] == "A" and f["severity"] == "cao"
    assert "có_thể_đổi_thành_mã" not in f["evidence"]
    assert kq["summary"]["có_sửa_hồi_tố"] is True


# ---------------------------------------------------------------------------
# Đổi mã hàng: "biến mất" cộng "mới xuất hiện" là MỘT chuyện
# ---------------------------------------------------------------------------

def _cu(code="CU-1", **kw):
    goc = dict(opening_qty=50, opening_value=3_000_000, in_qty=20, in_value=1_200_000,
               out_qty=30, out_value=1_800_000, closing_qty=40, closing_value=2_400_000)
    return _dong(code, **(goc | kw))


def test_bien_mat_va_moi_xuat_hien_cung_so_du_dau_thi_ghep_thanh_mot_cau_hoi():
    truoc = _ky([_cu("CU-1"), _dong("B")], den="2026-07-24")
    sau = _ky([_cu("MOI-1", name="Dầu nhớt tên mới", out_qty=35, out_value=2_100_000), _dong("B")], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert _kinds(kq) == ["line_disappeared"]
    f = kq["findings"][0]
    assert f["title"] == "Có thể mã CU-1 đã đổi thành mã MOI-1"
    assert f["code"] == "CU-1" and f["severity"] == "trung bình"
    assert f["evidence"]["có_thể_đổi_thành_mã"] == "MOI-1"
    assert f["evidence"]["tên_mã_mới"] == "Dầu nhớt tên mới"
    assert f["evidence"]["tồn_cuối_bản_trước"] == 40, "khoá bằng chứng cũ vẫn còn"
    assert "50 Lít" in f["suggestion"] and "có phải đổi mã không" in f["suggestion"]
    assert kq["summary"]["có_sửa_hồi_tố"] is False, "đổi tên mã thì số cũ vẫn nguyên"


@pytest.mark.parametrize("khac", [
    {"opening_qty": 51}, {"opening_value": 3_000_500}, {"opening_value": None},
])
def test_so_du_dau_khong_bang_nhau_hoac_chua_biet_thi_khong_ghep(khac):
    truoc = _ky([_cu("CU-1")], den="2026-07-24")
    sau = _ky([_cu("MOI-1", **khac)], den="2026-08-11")
    assert sorted(_kinds(doi_chieu_hai_lan_xuat(truoc, sau))) == ["line_disappeared", "opening_appeared"]


def test_doi_ten_ma_thuan_thi_khong_co_dong_nao_bi_anh_huong():
    """Chỉ tên mã đổi, mọi con số y nguyên: 0 đồng thay đổi, không được ghi giá trị tồn thành tiền ảnh hưởng."""
    so = dict(opening_qty=10, opening_value=500_000_000, in_qty=5, in_value=250_000_000,
              out_qty=3, out_value=150_000_000, closing_qty=12, closing_value=600_000_000)
    kq = doi_chieu_hai_lan_xuat(_ky([_dong("DN-1", **so)], den="2026-07-24"), _ky([_dong("DN-1M", **so)], den="2026-08-11"))
    [f] = kq["findings"]
    assert f["money_impact"] is None
    assert f["evidence"]["giá_trị_cuối_bản_trước"] == 600_000_000, "giá trị tồn vẫn nằm ở bằng chứng"
    assert "bình thường" in f["suggestion"]
    s = kq["summary"]
    assert s["tổng_tiền_ảnh_hưởng"] == 0 and s["số_phát_hiện_chưa_quy_ra_tiền"] == 1
    assert s["có_sửa_hồi_tố"] is False


def _loc_gio_va_dau_nhot(don_vi_moi):
    so = dict(opening_qty=10, opening_value=1_000_000)
    return (_ky([_dong("LOC-01", name="Lọc gió", unit="cái", **so)], den="2026-07-24"),
            _ky([_dong("DN-P", name="Dầu nhớt phuy", unit=don_vi_moi, **so)], den="2026-08-11"))


def test_khac_don_vi_tinh_thi_khong_ghep_va_khong_goi_y_ma_do():
    """10 cái và 10 phuy không phải là cùng một số."""
    kq = doi_chieu_hai_lan_xuat(*_loc_gio_va_dau_nhot("phuy"))
    assert sorted(_kinds(kq)) == ["line_disappeared", "opening_appeared"]
    assert all(f["severity"] == "cao" for f in kq["findings"])
    assert "DN-P" not in str(next(f for f in kq["findings"] if f["code"] == "LOC-01"))
    assert kq["summary"]["có_sửa_hồi_tố"] is True


@pytest.mark.parametrize("don_vi, in_ra", [("Cái", "Cái"), ("", "chưa biết")])
def test_ten_khac_han_thi_van_hoi_nhung_ke_ca_hai_ten_va_khong_noi_la_binh_thuong(don_vi, in_ra):
    kq = doi_chieu_hai_lan_xuat(*_loc_gio_va_dau_nhot(don_vi))
    [f] = kq["findings"]
    assert f["evidence"]["có_thể_đổi_thành_mã"] == "DN-P"
    assert (f["evidence"]["tên_mã_cũ"], f["evidence"]["tên_mã_mới"]) == ("Lọc gió", "Dầu nhớt phuy")
    assert f"'Lọc gió' (đơn vị: cái) và 'Dầu nhớt phuy' (đơn vị: {in_ra})" in f["suggestion"]
    assert "trùng số" in f["suggestion"] and "bình thường" not in f["suggestion"]
    assert kq["summary"]["có_sửa_hồi_tố"] is True


# ---------------------------------------------------------------------------
# Mã biến mất chưa ghép được: vẫn chỉ ra mã có số tăng đúng bằng
# ---------------------------------------------------------------------------

def test_doi_ten_ma_khong_co_ton_dau_thi_cau_hoi_neu_ma_co_so_nhap_dung_bang():
    so = dict(in_qty=5, in_value=250_000_000, closing_qty=5, closing_value=250_000_000)
    kq = doi_chieu_hai_lan_xuat(_ky([_dong("DN-1", **so)], den="2026-07-24"), _ky([_dong("DN-1M", **so)], den="2026-08-11"))
    [f] = kq["findings"]
    assert f["kind"] == "line_disappeared" and f["severity"] == "cao"
    assert f["evidence"]["mã_có_số_tăng_đúng_bằng"] == ["DN-1M"]
    assert "có_thể_đổi_thành_mã" not in f["evidence"], "chỉ là gợi ý, chưa ghép"
    assert "mã DN-1 có phải đã đổi hoặc gộp sang mã đó không?" in f["suggestion"]
    assert "DN-1M" in f["suggestion"] and "trùng số" in f["suggestion"]


def test_gop_ma_vao_ma_san_co_thi_noi_ma_nhan_tang_dung_bang():
    truoc = _ky([_dong("A", opening_qty=10, opening_value=1_000_000), _dong("B", opening_qty=10, opening_value=1_000_000)],
                den="2026-07-24")
    sau = _ky([_dong("B", opening_qty=20, opening_value=2_000_000)], den="2026-08-11")
    fs = doi_chieu_hai_lan_xuat(truoc, sau)["findings"]
    assert sorted((f["kind"], f["code"]) for f in fs) == [("line_disappeared", "A"), ("opening_changed", "B")]
    mat = next(f for f in fs if f["code"] == "A")
    assert mat["evidence"]["mã_có_số_tăng_đúng_bằng"] == ["B"] and "mã B tăng đúng bằng" in mat["suggestion"]


def test_nhieu_ma_cung_tang_dung_bang_thi_bang_chung_du_con_cau_chi_ke_ba():
    so = dict(in_qty=5, in_value=250_000)
    kq = doi_chieu_hai_lan_xuat(_ky([_dong("CU", **so)], den="2026-07-24"),
                                _ky([_dong(f"M{i}", **so) for i in range(1, 6)], den="2026-08-11"))
    [f] = kq["findings"]
    assert f["evidence"]["mã_có_số_tăng_đúng_bằng"] == ["M1", "M2", "M3", "M4", "M5"]
    assert "M1, M2, M3 và 2 mã khác" in f["suggestion"] and "mã nào trong số đó" in f["suggestion"]


@pytest.mark.parametrize("moi", [
    {"in_qty": 5, "in_value": None}, {"in_qty": 5, "in_value": 260_000}, {"in_qty": 5, "in_value": 250_000, "unit": "Phuy"},
])
def test_gia_tri_chua_biet_khac_gia_tri_hoac_khac_don_vi_thi_khong_goi_y(moi):
    kq = doi_chieu_hai_lan_xuat(_ky([_dong("CU", in_qty=5, in_value=250_000)], den="2026-07-24"),
                                _ky([_dong("MOI", **moi)], den="2026-08-11"))
    [f] = kq["findings"]
    assert "mã_có_số_tăng_đúng_bằng" not in f["evidence"] and "mã này giờ nằm ở đâu?" in f["suggestion"]


def test_hai_ung_vien_nhu_nhau_thi_khong_doan_ho():
    mot_cu = _ky([_cu("CU-1")], den="2026-07-24")
    hai_moi = _ky([_cu("MOI-1"), _cu("MOI-2")], den="2026-08-11")
    assert sorted(_kinds(doi_chieu_hai_lan_xuat(mot_cu, hai_moi))) == ["line_disappeared", "opening_appeared", "opening_appeared"]

    hai_cu = _ky([_cu("CU-1"), _cu("CU-2")], den="2026-07-24")
    mot_moi = _ky([_cu("MOI-1")], den="2026-08-11")
    assert sorted(_kinds(doi_chieu_hai_lan_xuat(hai_cu, mot_moi))) == ["line_disappeared", "line_disappeared", "opening_appeared"]


def test_ton_dau_bang_0_thi_khong_dung_de_ghep():
    """Mã nào tồn đầu bằng 0 cũng giống mã nào."""
    truoc = _ky([_cu("CU-1", opening_qty=0, opening_value=0)], den="2026-07-24")
    sau = _ky([_cu("MOI-1", opening_qty=0, opening_value=0)], den="2026-08-11")
    assert _kinds(doi_chieu_hai_lan_xuat(truoc, sau)) == ["line_disappeared"]


def test_nhieu_cap_doi_ma_thi_moi_cap_mot_phat_hien_dung_doi():
    truoc = _ky([_cu(f"CU-{i}", opening_value=1_000_000 * i) for i in range(1, 6)], den="2026-07-24")
    sau = _ky([_cu(f"MOI-{i}", opening_value=1_000_000 * i) for i in range(5, 0, -1)], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert {f["code"]: f["evidence"]["có_thể_đổi_thành_mã"] for f in kq["findings"]} == {
        f"CU-{i}": f"MOI-{i}" for i in range(1, 6)}


def test_doi_ma_ma_so_luy_ke_cung_giam_thi_van_bao_va_noi_ro_dang_so_voi_ma_nao():
    """Ghép tên mã không được che việc số cũ đã đổi."""
    truoc = _ky([_cu("CU-1")], den="2026-07-24")
    sau = _ky([_cu("MOI-1", out_qty=25, in_value=1_500_000)], den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    theo = {f["kind"]: f for f in kq["findings"]}
    assert set(theo) == {"line_disappeared", "history_decreased", "purchase_value_changed"}
    assert theo["history_decreased"]["code"] == "MOI-1"
    assert "Bản trước ghi xuất 30 (ở mã CU-1), bản này còn 25" in theo["history_decreased"]["suggestion"]
    assert "(ở mã CU-1)" in theo["purchase_value_changed"]["suggestion"]
    assert kq["summary"]["có_sửa_hồi_tố"] is True


# ---------------------------------------------------------------------------
# Từ chối so khi hai bản không so được
# ---------------------------------------------------------------------------

def test_khac_kho_thi_tu_choi_so():
    a = _ky([_dong("A")], den="2026-07-24", kho="KHO KHUYẾN MẠI")
    b = _ky([_dong("A", out_qty=-999)], den="2026-08-11", kho="KHO HÀNG HÓA")
    kq = doi_chieu_hai_lan_xuat(a, b)
    assert kq["findings"] == []
    assert any("khác kho" in w for w in kq["warnings"])
    assert kq["summary"]["so_sánh_được"] is False


def test_khac_ngay_bat_dau_thi_tu_choi_so():
    a = _ky([_dong("A", out_qty=500)], tu="2026-01-01", den="2026-07-24")
    b = _ky([_dong("A", out_qty=100)], tu="2026-04-01", den="2026-08-11")
    kq = doi_chieu_hai_lan_xuat(a, b)
    assert kq["findings"] == []
    assert any("ngày bắt đầu" in w for w in kq["warnings"])


def test_truyen_nham_thu_tu_thi_noi_ro_la_nham_thu_tu():
    truoc, sau = _hai_ky_doi_ma()
    kq = doi_chieu_hai_lan_xuat(sau, truoc)
    assert kq["findings"] == []
    assert any("nhầm thứ tự" in w for w in kq["warnings"])


def test_thieu_ngay_bat_dau_thi_tu_choi_so():
    a = _ky([_dong("A")], den="2026-07-24", tu=None)
    b = _ky([_dong("A")], den="2026-08-11")
    assert any("Thiếu ngày bắt đầu" in w for w in doi_chieu_hai_lan_xuat(a, b)["warnings"])


# ---------------------------------------------------------------------------
# Hình dạng kết quả
# ---------------------------------------------------------------------------

def test_phat_hien_cung_hinh_dang_voi_audit_inventory():
    kq = doi_chieu_hai_lan_xuat(*_hai_ky_doi_ma())
    for f in kq["findings"]:
        assert set(f) == {"kind", "severity", "code", "product", "unit",
                          "title", "evidence", "money_impact", "suggestion"}
        assert f["severity"] in ("cao", "trung bình", "thấp")


def test_nang_truoc_nhieu_tien_truoc():
    truoc = _ky([
        _dong("NHE", in_qty=10, in_value=1_000),
        _dong("NANG", opening_qty=100, opening_value=9_000_000),
    ], den="2026-07-24")
    sau = _ky([
        _dong("NHE", in_qty=10, in_value=1_500),
        _dong("NANG", opening_qty=50, opening_value=4_000_000),
    ], den="2026-08-11")
    kinds = _kinds(doi_chieu_hai_lan_xuat(truoc, sau))
    assert kinds[0] == "opening_changed"
    assert kinds[-1] == "purchase_value_changed"


def test_hai_cach_viet_cua_mot_don_vi_thi_van_ghep_ma():
    truoc = _ky([_dong("A", unit="Kg", opening_qty=10, opening_value=1_000_000, closing_qty=10, closing_value=1_000_000)], "2026-07-31")
    sau = _ky([_dong("A2", unit="Kilogam", opening_qty=10, opening_value=1_000_000, closing_qty=10, closing_value=1_000_000)], "2026-07-31")
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert [f["evidence"].get("có_thể_đổi_thành_mã") for f in kq["findings"]] == ["A2"]


# ---------------------------------------------------------------------------
# Bảng nhiều kho (Thành, PR #403)
# ---------------------------------------------------------------------------

def _nhieu_kho(den, *dong, kho_dong=True) -> ParseResult:
    lines = [InventoryLine(code=ma, name=ma, opening_qty=100, opening_value=5_000_000, out_qty=xuat, out_value=xuat * 50_000,
                           closing_qty=100 - xuat, closing_value=(100 - xuat) * 50_000, warehouse=kho if kho_dong else "") for kho, ma, xuat in dong]
    return _ky(lines, den, kho=", ".join(dict.fromkeys(k for k, _, _ in dong)))


@pytest.mark.parametrize("kho_dong", [True, False])
def test_doi_thu_tu_kho_van_so_va_thay_xuat_giam(kho_dong):
    truoc = _nhieu_kho("2026-02-28", ("Kho HN", "A01", 5), ("Kho SG", "B01", 10), kho_dong=kho_dong)
    sau = _nhieu_kho("2026-03-31", ("Kho SG", "B01", 2), ("Kho HN", "A01", 5), kho_dong=kho_dong)
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert kq["warnings"] == [] and kq["summary"]["có_sửa_hồi_tố"] is True
    assert [(f["kind"], f["code"], f["money_impact"]) for f in kq["findings"]] == [("history_decreased", "B01", 400_000)]
    assert kq["findings"][0]["evidence"].get("kho") == ("Kho SG" if kho_dong else None)


@pytest.mark.parametrize("kho_dong", [True, False])
def test_mot_ma_o_hai_kho_thi_khong_so_kho_nay_voi_kho_kia(kho_dong):
    truoc = _nhieu_kho("2026-02-28", ("Kho HN", "A01", 5), ("Kho SG", "A01", 60), kho_dong=kho_dong)
    sau = _nhieu_kho("2026-03-31", ("Kho SG", "A01", 60), ("Kho HN", "A01", 5), kho_dong=kho_dong)
    assert doi_chieu_hai_lan_xuat(truoc, sau)["findings"] == []


def test_ban_sau_them_mot_kho_thi_van_so_phan_chung_va_noi_ro_kho_chua_so():
    truoc = _nhieu_kho("2026-02-28", ("Kho HN", "A01", 5), ("Kho SG", "B01", 10))
    sau = _nhieu_kho("2026-03-31", ("Kho HN", "A01", 5), ("Kho SG", "B01", 2), ("Kho DN", "A01", 1), ("Kho DN", "C01", 1))
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert kq["warnings"] == [], "với Body, warnings không rỗng nghĩa là từ chối so"
    assert {f["kind"] for f in kq["findings"]} == {"history_decreased", "warehouse_not_compared"}
    assert kq["summary"]["kho_không_so"] == ["Kho DN"] and kq["summary"]["số_mã_so_được"] == 2


def test_them_kho_ma_dong_khong_ghi_kho_thi_tu_choi_va_noi_vi_sao():
    truoc = _nhieu_kho("2026-02-28", ("Kho HN", "A01", 5), kho_dong=False)
    sau = _nhieu_kho("2026-03-31", ("Kho HN", "A01", 5), ("Kho SG", "A01", 9), kho_dong=False)
    kq = doi_chieu_hai_lan_xuat(truoc, sau)
    assert kq["findings"] == [] and "không ghi dòng nào thuộc kho nào" in kq["warnings"][0]
