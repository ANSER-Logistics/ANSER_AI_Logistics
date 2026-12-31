"""
Kiểm thử src/core/vat_catalog.py — bảng tra thuế suất GTGT 8% / 10%.

ĐÂY LÀ FILE TEST CÓ RỦI RO PHÁP LÝ CAO NHẤT TRONG DỰ ÁN
-------------------------------------------------------
Bảng tra sai không làm chương trình đổ; nó làm doanh nghiệp xuất hoá đơn sai
thuế suất. Hai chiều sai không cùng giá:

* nói 10% cho mặt hàng thực ra 8% -> hoá đơn sai thuế suất, phải điều chỉnh
* nói 8%  cho mặt hàng thực ra 10% -> bị truy thu, cộng tiền chậm nộp, phạt

Vì vậy phần lớn test ở đây kiểm chuyện KHÔNG kết luận: bảng tra phải biết im
khi không chắc, và phải xét quy tắc loại trừ trước quy tắc giảm.
"""

from __future__ import annotations

from datetime import date

import pytest

from src.core import vat_catalog as vc
from src.core.vat_catalog import (
    CHUA_XAC_DINH,
    DUOC_GIAM,
    KHONG_GIAM,
    SanPham,
    audit_vat_catalog,
    parse_product_table,
    phan_loai_thue_suat,
)

NGAY = date(2026, 7, 1)      # trong hạn của bảng tra; test hết hạn truyền ngày riêng


def sp(code, name, co="Chưa xác định", nhom="HH") -> SanPham:
    return SanPham(code=code, name=name, vat_flag=co, group=nhom, unit="Lít")


def kinds(kq) -> list[str]:
    return [f["kind"] for f in kq["findings"]]


# ---------------------------------------------------------------------------
# Được giảm — mặt hàng lõi của nhà phân phối dầu nhớt
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ten", [
    "Dầu nhớt động cơ 4 kỳ SJ-40 (0.8Lx24)",
    "Dầu nhớt động cơ xe máy 4 kỳ SJ 20W-40",
    "Dầu truyền động ENEOS Gear GL 590 (18L)",
    "Dầu bánh răng công nghiệp Bonnoc TS 150 (200L)",
    "Dầu cắt gọt pha nước ENEOS UNISOLUBLE EM-V (18L)",
    "Dầu chống gỉ dài hạn Antirust LS (20L)",
    "Dầu trợ lực Fluid Matic IID18(1L)",
    "Dầu Caltex Rando HD 46",
    "Dầu Caltex Delo Silver MG 15W40",
    "Dầu Mobilgear 600 XP 150, 20LT, PAIL",
    "Dầu TL AW68",
    "Mỡ bôi trơn đa năng chịu nhiệt 130 độ",
    "Mỡ Litium L3 (180kg)",
    "Mỡ Caltex Multifak EP3",
    "Mỡ số 0",
])
def test_dau_mo_boi_tron_duoc_giam_con_8(ten):
    """
    Nghị định 174/2025 đã bỏ 'sản phẩm dầu mỏ tinh chế' — trong đó ghi rõ dầu
    mỡ bôi trơn — khỏi danh mục loại trừ, hiệu lực 01/7/2025. Trước đó nhóm này
    chịu 10%, nên đây là thay đổi dễ bỏ sót nhất.
    """
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == DUOC_GIAM
    assert "174/2025" in kq.can_cu


def test_can_cu_luon_di_kem_ket_luan():
    kq = phan_loai_thue_suat("Dầu nhớt động cơ")
    assert kq.can_cu and "204/2025/QH15" in kq.can_cu


@pytest.mark.parametrize("ten", [
    "Cước vận chuyển hàng từ Hà Nội đến Huế",
    "Quạt điện ENEOS",
    "Dung dịch làm sạch buồng đốt động cơ ô tô",
])
def test_hang_dich_vu_thong_thuong_duoc_giam(ten):
    assert phan_loai_thue_suat(ten).ket_luan == DUOC_GIAM


# ---------------------------------------------------------------------------
# KHÔNG được giảm — xét trước, vì sai chiều này đắt hơn
# ---------------------------------------------------------------------------

def test_bia_trong_danh_muc_khuyen_mai_van_la_hang_chiu_TTDB():
    """
    Danh mục của nhà phân phối dầu nhớt có thể lẫn bia làm hàng tặng khách. Bia
    chịu thuế tiêu thụ đặc biệt nên KHÔNG được giảm, dù mọi mã xung quanh nó đều được.
    """
    kq = phan_loai_thue_suat("Bia 333")
    assert kq.ket_luan == KHONG_GIAM
    assert "tiêu thụ đặc biệt" in kq.can_cu


@pytest.mark.parametrize("ten", [
    "Thép hộp mạ kẽm",
    "Tôn lạnh mạ màu",
    "Rượu vang Đà Lạt",
    "Thuốc lá Vinataba",
    "Cước viễn thông tháng 8",
    "Phí bảo hiểm hàng hoá",
    "Quặng sắt loại 1",
])
def test_nhom_loai_tru_giu_nguyen_10(ten):
    assert phan_loai_thue_suat(ten).ket_luan == KHONG_GIAM


def test_xang_la_NGOAI_LE_cua_nhom_chiu_TTDB():
    """
    Hàng chịu thuế TTĐB không được giảm, nhưng xăng được nêu đích danh là ngoại
    lệ trong Nghị quyết 204/2025 — nên xăng vẫn 8%.
    """
    assert phan_loai_thue_suat("Xăng RON 95").ket_luan == DUOC_GIAM


def test_loai_tru_duoc_xet_TRUOC_duoc_giam():
    """
    'Dầu' khớp quy tắc được giảm, 'rượu' khớp quy tắc loại trừ. Tên chứa cả hai
    thì phải ra kết luận AN TOÀN, tức là không giảm.
    """
    assert phan_loai_thue_suat("Dầu ngâm rượu thuốc").ket_luan == KHONG_GIAM


# ---------------------------------------------------------------------------
# Biết im khi không chắc
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ten", [
    "Dầu ăn Neptune",
    "Dầu gội đầu Clear",
    "Dầu cá Omega 3",
    "Mỡ heo tinh luyện",
])
def test_dau_mo_THUC_PHAM_va_MY_PHAM_thi_khong_ket_luan(ten):
    """
    Quy tắc 'tên bắt đầu bằng Dầu/Mỡ' đúng trong danh mục một nhà phân phối dầu
    nhớt, nhưng sẽ đi lạc nếu đem sang ngành thực phẩm. Chặn tường minh, để
    người quyết định, thay vì gắn cho nó căn cứ 'dầu mỡ bôi trơn'.
    """
    assert phan_loai_thue_suat(ten).ket_luan == CHUA_XAC_DINH


@pytest.mark.parametrize("ten", [
    "LONG ĐEN ỐC XẢ DẦU",
    "Clarion MVF501 (Camera lùi)",
    "",
    "   ",
])
def test_khong_khop_quy_tac_nao_thi_tra_chua_xac_dinh(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH
    assert not kq.chac_chan


@pytest.mark.parametrize("ten", [
    "Lọc nhớt xe máy", "Bộ lọc dầu thuỷ lực", "Lõi lọc nhớt Sakura C-1112", "Phễu rót dầu nhớt", "Ống dẫn dầu thuỷ lực phi 21",
    "Đồng hồ đo dầu nhớt", "Phớt dầu hộp số", "Khăn lau nhớt", "Lọc xăng", "Đầu nối ống dầu", "Dụng cụ mở lọc nhớt", "Khay hứng nhớt",
    "Bơm mỡ bằng tay 500cc", "Máy bơm mỡ khí nén", "Gioăng nắp dầu",
])
def test_phu_tung_dung_cu_khong_nhan_ket_luan_cua_dau_mo(ten):
    """
    Đo 30/11/2026: "Lọc nhớt", "Phễu rót dầu nhớt", "Ống dẫn dầu"… trả 8% với căn cứ "dầu mỡ bôi trơn" chỉ vì tên có chữ nhớt hay dầu.
    Con số có thể đúng, căn cứ thì sai, và đoán 8% cho mã đáng 10% là bị truy thu.
    """
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH and not kq.chac_chan
    assert "Phụ tùng" in kq.can_cu and "bôi trơn" not in kq.can_cu


@pytest.mark.parametrize("ten", [
    "Dầu rửa lọc nhớt", "Dầu bơm chân không", "Mỡ bơm đa dụng", "Phụ gia súc rửa nhớt", "Dầu phanh DOT4", "Nhớt Castrol 4T",
])
def test_dau_mo_va_hoa_chat_co_chu_cua_phu_tung_van_duoc_giam(ten):
    assert phan_loai_thue_suat(ten).ket_luan == DUOC_GIAM


def test_phu_tung_bang_kim_loai_van_theo_nhom_loai_tru():
    assert phan_loai_thue_suat("Ống thép dẫn dầu").ket_luan == KHONG_GIAM


@pytest.mark.parametrize("ten", [
    "Tư vấn tài chính", "Dịch vụ tư vấn tài chính doanh nghiệp", "tu van tai chinh", "Tư vấn tài chính quốc tế",
    "Cố vấn tài chính", "co van tai chinh", "Tham vấn tài chính", "Tư-vấn tài chính", "Tư vấn tài liệu", "Tư vấn tài sản",
    "Dịch vụ quảng cáo", "quang cao Facebook", "Bìa hồ sơ", "Bìa carton",
    "Dây an toàn toàn thân", "Gương soi toàn thân", "Hàng mạ kẽm", "Hàng má phanh",
])
def test_chu_bo_dau_trung_tu_khoa_nhom_khac_thi_khong_ket_luan(ten):
    """'vấn tài' trùng 'vận tải' nên từng ra 8%; 'quảng' trùng 'quặng', 'bìa' trùng 'bia' nên từng ra 10% với căn cứ sai."""
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH and "quốc tế" not in kq.can_cu


@pytest.mark.parametrize("ten, ket_luan", [
    ("Khí dầu mỏ hoá lỏng", DUOC_GIAM), ("khi dau mo", DUOC_GIAM), ("Vận tải hàng hoá", DUOC_GIAM), ("Thu hộ phí vận tải", DUOC_GIAM),
    ("Đầu tư vận tải", DUOC_GIAM), ("Vật tư vận tải", DUOC_GIAM), ("dau tu van tai", DUOC_GIAM), ("Vận tải chính ngạch", DUOC_GIAM),
    ("Thu hộ vận tải chính tuyến", DUOC_GIAM), ("Than", DUOC_GIAM), ("Bao than", DUOC_GIAM), ("Hàng mã", KHONG_GIAM), ("Vàng mã", KHONG_GIAM),
    ("Cho thuê văn phòng", KHONG_GIAM), ("cho thue van phong", KHONG_GIAM), ("Quặng sắt", KHONG_GIAM), ("quang bauxite", KHONG_GIAM), ("Bia lon", KHONG_GIAM), ("BIA HƠI", KHONG_GIAM),
])
def test_tu_khoa_go_dung_dau_hoac_khong_dau_van_nhan(ten, ket_luan):
    assert phan_loai_thue_suat(ten).ket_luan == ket_luan


def test_vat_tu_van_tai_quoc_te_van_giu_ly_do_quoc_te():
    kq = phan_loai_thue_suat("Vật tư vận tải quốc tế")
    assert kq.ket_luan == CHUA_XAC_DINH and "quốc tế" in kq.can_cu


# ---------------------------------------------------------------------------
# Từ khoá dễ dẫn sang nhầm nhóm: trả lại cho kế toán kèm lý do
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ten", [
    "Dầu cắt gọt kim loại can 20L", "Dầu chống gỉ kim loại", "Dầu cán thép", "Phuy dầu cắt gọt kim loại 200L", "Nhớt cắt gọt kim loại",
    "Dung dịch tẩy rửa kim loại", "DẦU CẮT GỌT KIM LOẠI", "dau cat got kim loai",
])
def test_dau_dung_cho_kim_loai_khong_phai_san_pham_kim_loai(ten):
    """Chưa tra được mã ngành của nhóm này, nên không nói 10% mà cũng không khẳng định 8%."""
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH
    assert "không phải sản phẩm kim loại" in kq.can_cu and "Kế toán xác nhận" in kq.can_cu


@pytest.mark.parametrize("ten", ["Thép tấm cán nguội", "Đầu nối inox", "Mỏ hàn inox", "Ống thép dẫn dầu cắt gọt"])
def test_san_pham_kim_loai_that_van_la_nhom_loai_tru(ten):
    assert phan_loai_thue_suat(ten).ket_luan == KHONG_GIAM


@pytest.mark.parametrize("ten", ["Mũ bảo hiểm quà tặng", "Nón bảo hiểm nửa đầu", "Mũ bảo hiểm"])
def test_mu_bao_hiem_la_hang_hoa_khong_phai_dich_vu_bao_hiem(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == DUOC_GIAM and "Hàng hoá thông thường" in kq.can_cu


@pytest.mark.parametrize("ten", ["Bảo hiểm xe tải", "Phí bảo hiểm mũ xe máy", "Bảo hiểm hàng vận chuyển quốc tế"])
def test_dich_vu_bao_hiem_van_la_nhom_loai_tru(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == KHONG_GIAM and "bảo hiểm" in kq.can_cu


@pytest.mark.parametrize("ten, y", [
    ("Mỡ bò chịu nhiệt EP2", "mỡ bôi trơn"), ("Mỡ bò bôi trơn số 3", "mỡ bôi trơn"), ("Mỡ bò", "hoặc mỡ động vật"), ("mo bo chiu nhiet", "mỡ bôi trơn"),
])
def test_mo_bo_co_the_la_mo_boi_tron_nen_hoi_lai(ten, y):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH
    assert y in kq.can_cu and "kế toán xác nhận" in kq.can_cu


@pytest.mark.parametrize("ten", ["Dịch vụ cho vay", "Cấp tín dụng ngắn hạn", "Lãi vay tháng 6", "Ngân hàng cho vay"])
def test_cho_vay_khong_nam_trong_nhom_giu_10(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan != KHONG_GIAM and not kq.chac_chan
    assert "không chịu thuế GTGT" in kq.can_cu


@pytest.mark.parametrize("ten, ket_luan", [
    ("Điều hoà 12.000 BTU", CHUA_XAC_DINH), ("Điều hòa Daikin 24.000BTU", CHUA_XAC_DINH), ("Máy lạnh 18000 btu/h", CHUA_XAC_DINH),
    ("Điều hoà 24.001 BTU", KHONG_GIAM), ("Máy điều hoà nhiệt độ 36000 BTU", KHONG_GIAM), ("Điều hoà 90.000 BTU", KHONG_GIAM),
    ("Điều hoà trung tâm 100,000 BTU", CHUA_XAC_DINH),
])
def test_dieu_hoa_theo_nguong_cong_suat_tu_2026(ten, ket_luan):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == ket_luan
    assert "trên 24.000 đến 90.000 BTU" in kq.can_cu


def test_dieu_hoa_khong_ghi_cong_suat_thi_hoi():
    kq = phan_loai_thue_suat("Điều hoà không khí Inverter 1.5HP")
    assert kq.ket_luan == CHUA_XAC_DINH and "không ghi số BTU" in kq.can_cu


@pytest.mark.parametrize("ten", ["Cước vận chuyển quốc tế", "Cước tàu biển quốc tế Hải Phòng - Busan", "Cước quốc tế đường biển", "Dịch vụ quốc tế: vận tải hàng rời"])
def test_van_tai_quoc_te_xet_rieng(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH
    assert "0%" in kq.can_cu and "kế toán xác nhận" in kq.can_cu


@pytest.mark.parametrize("ten", ["Vận chuyển đi sân bay quốc tế Nội Bài", "Vận chuyển ra cảng quốc tế Cái Mép"])
def test_ten_dia_danh_quoc_te_khong_bien_chuyen_trong_nuoc_thanh_quoc_te(ten):
    assert phan_loai_thue_suat(ten).ket_luan == DUOC_GIAM


@pytest.mark.parametrize("ten", [
    "Cước vận chuyển thép", "Bốc xếp thép cuộn", "Lưu kho sắt thép", "Vận tải bia", "Cước vận chuyển đá xây dựng", "Cước chở thép",
    "Phí nâng hạ container", "Vận chuyển dầu cắt gọt kim loại", "Vận chuyển mũ bảo hiểm",
])
def test_thue_suat_dich_vu_van_tai_khong_theo_loai_hang_duoc_cho(ten):
    kq = phan_loai_thue_suat(ten, "DV")
    assert kq.ket_luan == DUOC_GIAM and "vận tải" in kq.can_cu


@pytest.mark.parametrize("ten", ["Cước internet cáp quang", "Phí bảo hiểm vận chuyển", "Vận chuyển và bảo hiểm hàng hoá", "Phí ngân hàng"])
def test_cuoc_phi_cua_nhom_loai_tru_khong_thanh_van_tai(ten):
    assert phan_loai_thue_suat(ten).ket_luan == KHONG_GIAM


@pytest.mark.parametrize("ten", [
    "Cước vận tải đường biển đi Hàn Quốc", "Vận chuyển gạo xuất khẩu sang Lào", "Cước hàng không đi Mỹ", "Vận chuyển từ sân bay quốc tế Nội Bài đi Nhật Bản",
    "Cước vận tải quốc tế, không gồm phí nội địa",
])
def test_van_tai_di_nuoc_ngoai_khong_can_chu_quoc_te(ten):
    kq = phan_loai_thue_suat(ten, "DV")
    assert kq.ket_luan == CHUA_XAC_DINH and "Vận tải quốc tế" in kq.can_cu


@pytest.mark.parametrize("ten", [
    "Vận chuyển nội địa cho Công ty Quốc Tế ABC", "Vận chuyển từ cảng hàng không quốc tế Nội Bài về kho", "Vận chuyển từ cảng container quốc tế về kho",
    "Vận chuyển cho Công ty TNHH Vận tải Quốc tế ABC", "Vận chuyển cho Công ty Xuất Nhập khẩu ABC", "Vận chuyển đi Lào Cai", "Vận chuyển đi Mỹ Tho",
    "Vận chuyển nội địa hàng nhập khẩu",
])
def test_ten_cong_ty_dia_danh_va_chuyen_noi_dia_khong_phai_van_tai_quoc_te(ten):
    assert phan_loai_thue_suat(ten).ket_luan == DUOC_GIAM


@pytest.mark.parametrize("ten", [
    "Phuy dầu tôi kim loại", "Can dầu rửa kim loại 5L", "Bình xịt chống gỉ kim loại RP7", "Chai xịt chống rỉ sét kim loại", "Chất tẩy rửa kim loại",
    "Sơn chống gỉ kim loại", "Can hoá chất tẩy rửa kim loại",
])
def test_kim_loai_dung_sau_chu_chi_cong_dung_thi_hoi_ke_toan(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == CHUA_XAC_DINH and "không phải sản phẩm kim loại" in kq.can_cu


@pytest.mark.parametrize("ten", [
    "Chậu rửa inox", "Tấm kim loại sơn tĩnh điện", "Ống thép sơn chống gỉ kim loại", "Ống dẫn dầu kim loại", "Thùng thép 200L", "Phuy thép 200L",
    "Nắp thùng inox",
])
def test_mon_hang_bang_kim_loai_van_giu_10(ten):
    assert phan_loai_thue_suat(ten).ket_luan == KHONG_GIAM


@pytest.mark.parametrize("ten", ["Dầu thuỷ lực AW46 phuy thép 200L", "Dầu nhớt can thép 18L"])
def test_vo_bao_bi_bang_thep_khong_doi_nhom_cua_dau_mo(ten):
    kq = phan_loai_thue_suat(ten)
    assert kq.ket_luan == DUOC_GIAM and "Dầu mỡ bôi trơn" in kq.can_cu


@pytest.mark.parametrize("ten", ["Dầu cán thép phuy sắt 200L", "Dầu cắt gọt kim loại phuy thép 200L", "dau can thep"])
def test_bo_vo_bao_bi_khong_bo_mat_cong_dung_cua_dau(ten):
    assert phan_loai_thue_suat(ten).ket_luan == CHUA_XAC_DINH


@pytest.mark.parametrize("ten", ["Đầu kéo Hyundai", "Đậu nành sấy", "Mô tơ điện 3 pha", "Mô-tơ điện", "Mỏ lết 12 inch", "Mở khoá cửa kho"])
def test_chu_khac_dau_khong_bi_doc_thanh_dau_mo(ten):
    """'Đầu', 'đậu', 'mô', 'mỏ' bỏ dấu đều trùng 'dầu', 'mỡ'; trước đây chúng nhận mức 8% với căn cứ dầu mỡ bôi trơn."""
    assert phan_loai_thue_suat(ten).ket_luan == CHUA_XAC_DINH


def test_can_cu_lay_theo_danh_tu_dung_truoc():
    """Cước vận chuyển dầu nhớt là dịch vụ vận tải: con số giống nhau, căn cứ thì không."""
    can_cu = phan_loai_thue_suat("Cước vận chuyển dầu nhớt").can_cu
    assert "vận tải" in can_cu and "bôi trơn" not in can_cu


def test_dau_phanh_khong_khang_dinh_la_dau_mo_boi_tron():
    can_cu = phan_loai_thue_suat("Dầu phanh DOT4").can_cu
    assert "chứ không phải dầu mỡ bôi trơn" in can_cu and "Kế toán xác nhận" in can_cu


def test_chua_xac_dinh_la_mac_dinh_chu_khong_phai_loi():
    assert phan_loai_thue_suat("Một mặt hàng hoàn toàn lạ").ket_luan == CHUA_XAC_DINH


# ---------------------------------------------------------------------------
# Soi cả danh mục
# ---------------------------------------------------------------------------

def test_ca_danh_muc_chua_gan_co_thi_bao_MOT_lan_chu_khong_moi_ma_mot_lan():
    """Trăm phát hiện giống nhau thì không ai đọc — gộp thành một."""
    ds = [sp(f"VT{i:05d}", "Dầu nhớt động cơ") for i in range(100)]
    kq = audit_vat_catalog(ds, NGAY)
    assert kinds(kq).count("vat_flag_unset_all") == 1
    assert "vat_flag_unset" not in kinds(kq)
    assert kq["findings"][0]["evidence"]["số_mã"] == 100


def test_chi_MOT_SO_ma_chua_gan_co_thi_bao_kieu_khac():
    ds = [sp("A", "Dầu nhớt động cơ", co="Được giảm"),
          sp("B", "Dầu nhớt động cơ")]
    k = kinds(audit_vat_catalog(ds, NGAY))
    assert "vat_flag_unset" in k and "vat_flag_unset_all" not in k


def test_bao_rieng_nhom_dang_le_duoc_giam_ma_chua_gan_co():
    ds = [sp("A", "Dầu nhớt động cơ"), sp("B", "Mỡ bôi trơn đa năng")]
    f = next(x for x in audit_vat_catalog(ds, NGAY)["findings"]
             if x["kind"] == "vat_reduction_missed")
    assert f["severity"] == "trung bình"        # máy chưa thấy hoá đơn nào nên chỉ hỏi
    assert f["evidence"]["số_mã"] == 2
    assert "01/07/2025" in f["suggestion"] and "31/12/2026" in f["suggestion"]


def test_ma_co_dau_hieu_KHONG_duoc_giam_thi_bao_rieng_tung_ma():
    """Nhóm này ít nhưng đắt — mỗi mã một phát hiện để không ai lướt qua."""
    ds = [sp("KM00025", "Bia 333"), sp("A", "Dầu nhớt động cơ")]
    f = [x for x in audit_vat_catalog(ds, NGAY)["findings"] if x["kind"] == "vat_rate_review"]
    assert len(f) == 1 and f[0]["code"] == "KM00025"
    assert f[0]["severity"] == "trung bình"
    assert "truy thu" in f[0]["suggestion"] and "Hỏi kế toán" in f[0]["suggestion"]


def test_ma_khong_tra_duoc_thi_noi_thang_la_can_nguoi():
    ds = [sp("A", "Dầu nhớt động cơ"), sp("X", "Vật gì đó không rõ")]
    f = next(x for x in audit_vat_catalog(ds, NGAY)["findings"]
             if x["kind"] == "vat_needs_human")
    assert f["evidence"]["các_mã"] == ["X"]
    assert "đừng suy" in f["suggestion"]


def _mot(kq, kind) -> dict:
    ra = [f for f in kq["findings"] if f["kind"] == kind]
    assert len(ra) == 1, kinds(kq)
    return ra[0]


def test_can_cu_ghi_rieng_theo_tung_ma():
    """Trước đây cả nhóm nhận căn cứ của mã đầu tiên, nên cước vận chuyển cũng thành 'dầu mỡ bôi trơn'."""
    ds = [sp("A", "Dầu nhớt 4T"), sp("B", "Dầu phanh DOT4"), sp("C", "Nước làm mát"), sp("D", "Cước vận chuyển"), sp("E", "Nhớt 2T")]
    ev = _mot(audit_vat_catalog(ds, NGAY), "vat_reduction_missed")["evidence"]
    theo_ma = {ma: can_cu for dong in ev["căn_cứ_từng_mã"] for cac_ma, can_cu in [dong.split(": ", 1)] for ma in cac_ma.split(", ")}
    assert set(theo_ma) == {"A", "B", "C", "D", "E"}
    assert "bôi trơn" in theo_ma["A"] and theo_ma["A"] == theo_ma["E"]
    assert "Dầu phanh" in theo_ma["B"]
    assert "hoá chất" in theo_ma["C"] and "bôi trơn" not in theo_ma["C"]
    assert "vận tải" in theo_ma["D"] and "bôi trơn" not in theo_ma["D"]
    assert ev["căn_cứ"] == vc.CAN_CU_CHUNG       # căn cứ chung của cả nhóm không được mượn của riêng mã nào


def test_nhieu_ma_chung_can_cu_thi_noi_ro_con_bao_nhieu_ma():
    ev = _mot(audit_vat_catalog([sp(f"M{i:02d}", "Dầu nhớt") for i in range(23)], NGAY), "vat_reduction_missed")["evidence"]
    (dong,) = ev["căn_cứ_từng_mã"]
    assert "M19 và 3 mã khác: " in dong and "M20" not in dong


def test_ma_can_nguoi_xem_kem_ly_do_cua_chinh_no():
    f = _mot(audit_vat_catalog([sp("A", "Mỡ bò chịu nhiệt"), sp("B", "Cho vay ngắn hạn"), sp("X", "Vật lạ")], NGAY), "vat_needs_human")
    ly_do = f["evidence"]["lý_do_từng_mã"]
    assert [x.split(": ")[0] for x in ly_do] == ["A", "B"] and "không chịu thuế" in ly_do[1]
    assert "Các mã còn lại có tên không khớp quy tắc nào" in f["suggestion"]
    # Không mã nào có dấu hiệu thì không có khoá này: khoá rỗng sẽ được in ra như thể đã xét.
    assert "lý_do_từng_mã" not in _mot(audit_vat_catalog([sp("X", "Vật lạ")], NGAY), "vat_needs_human")["evidence"]


def test_co_chua_gan_thi_hoi_chu_khong_noi_phan_mem_lam_gi():
    """Máy chỉ đọc cột cờ. Nói 'phần mềm không tự áp thuế suất' là nói điều chưa đọc."""
    for ds in ([sp("A", "Dầu nhớt")], [sp("A", "Dầu nhớt"), sp("B", "Dầu nhớt", co="Được giảm")]):
        f = next(x for x in audit_vat_catalog(ds, NGAY)["findings"] if x["kind"].startswith("vat_flag_unset"))
        assert f["severity"] == "trung bình"
        assert "chưa đọc cột thuế suất" in f["suggestion"] and "Hỏi kế toán" in f["suggestion"]
        assert "không tự áp" not in f["suggestion"]
        assert "công ty" in f["suggestion"]          # nguyên nhân từ phía công ty cũng phải có mặt


def test_loi_goi_y_khong_so_voi_doi_thu_va_khong_noi_da_thay_hoa_don():
    s = _mot(audit_vat_catalog([sp("A", "Dầu nhớt")], NGAY), "vat_reduction_missed")["suggestion"]
    assert "đối thủ" not in s and "cao hơn" not in s
    assert "chưa xem hoá đơn nào" in s


# ---------------------------------------------------------------------------
# Tháng cuối của mức giảm
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ngay, co", [
    (date(2026, 11, 30), False), (date(2026, 12, 1), True), (date(2026, 12, 23), True), (date(2026, 12, 31), True), (date(2027, 1, 1), False),
])
def test_cau_nhac_het_han_chi_co_trong_thang_cuoi(ngay, co):
    assert bool(vc.loi_nhac_sap_het_han(ngay)) is co


@pytest.mark.parametrize("ds", [
    [sp("A", "Dầu nhớt"), sp("B", "Vật lạ")],                                    # có mã đề xuất 8%
    [sp("B", "Vật lạ")],                                                         # cả danh mục chưa gắn cờ, không mã nào ra 8%
    [sp("A", "Dầu nhớt", co="Được giảm"), sp("B", "Vật lạ")],                    # một phần chưa gắn cờ
])
def test_bao_cao_thang_12_nhac_han_va_viec_lap_danh_sach_dung_mot_lan(ds):
    kq = audit_vat_catalog(ds, date(2026, 12, 23))
    nhac = vc.loi_nhac_sap_het_han(date(2026, 12, 23))
    assert sum(nhac in f["suggestion"] for f in kq["findings"]) == 1
    assert nhac in kq["summary"]["lưu_ý"]
    assert "chỉ áp đến hết 31/12/2026" in nhac and "danh sách mã đang để 8%" in nhac and "01/01/2027" in nhac
    assert "chưa thấy văn bản gia hạn trong bảng tra của máy" in nhac and "không gia hạn" not in nhac


def test_truoc_thang_12_khong_co_cau_nhac():
    kq = audit_vat_catalog([sp("A", "Dầu nhớt")], date(2026, 11, 30))
    assert all("01/01/2027" not in f["suggestion"] for f in kq["findings"]) and "01/01/2027" not in kq["summary"]["lưu_ý"]


def test_het_han_thi_hoi_van_ban_moi_va_nhac_hoa_don_dieu_chinh():
    f = _mot(audit_vat_catalog([sp("A", "Dầu nhớt")], date(2027, 1, 2)), "vat_table_expired")
    assert "Hỏi kế toán" in f["suggestion"] and "vẫn giữ 8%" in f["suggestion"]


def test_hoa_don_2027_ghi_8_phan_tram_la_viec_can_ke_toan_xem():
    """Vẫn là lỗi để `/tools/vat` không trả một con số trông hợp lệ, nhưng câu chữ kể cả ca hoá đơn điều chỉnh còn giữ 8%."""
    loi, canh_bao = vc.kiem_hieu_luc_giam_thue("2027-01-01", True)
    assert canh_bao == [] and loi is not None
    assert "01/01/2027" in loi and "cần kế toán xem" in loi
    assert "điều chỉnh, thay thế" in loi and "vẫn giữ 8%" in loi
    assert "phải tính mức 10%" not in loi


def test_ma_da_gan_co_roi_thi_khong_bi_de_xuat_lai():
    ds = [sp("A", "Dầu nhớt động cơ", co="Được giảm"),
          sp("B", "Dầu nhớt động cơ", co="Được giảm")]
    assert audit_vat_catalog(ds, NGAY)["findings"] == []


def test_ma_dang_de_duoc_giam_ma_ten_thuoc_nhom_giu_10_thi_hoi():
    kq = audit_vat_catalog([sp("T1", "Thép tấm", co="Được giảm")], NGAY)
    f = _mot(kq, "vat_rate_review")
    assert kq["summary"]["tra_ra_10%"] == 1 and len(kq["findings"]) == 1
    assert f["title"] == "Mã đang để diện giảm mà tên có dấu hiệu không thuộc diện giảm" and f["severity"] == "trung bình"
    assert set(f["evidence"]) == {"tên_hàng", "cờ_trong_misa", "từ_khoá_khớp", "căn_cứ"} and f["evidence"]["cờ_trong_misa"] == "Được giảm"
    assert "Hỏi kế toán" in f["suggestion"] and "công ty" in f["suggestion"]


@pytest.mark.parametrize("co", ["Không được giảm", "Không giảm", "1", "x", "Có", "Nhóm B"])
def test_co_khong_doc_chac_la_duoc_giam_thi_khong_doan(co):
    assert audit_vat_catalog([sp("T1", "Thép tấm", co=co)], NGAY)["findings"] == []


def test_ngay_trong_so_lieu_viet_kieu_viet_nam():
    ds = [sp("A", "Dầu nhớt")]
    kq = audit_vat_catalog(ds, NGAY)
    assert _mot(kq, "vat_flag_unset_all")["evidence"]["hiệu_lực_giảm_thuế"] == "01/07/2025 → 31/12/2026"
    assert _mot(kq, "vat_reduction_missed")["evidence"]["hiệu_lực"] == "01/07/2025 → 31/12/2026"
    het = _mot(audit_vat_catalog(ds, date(2027, 1, 2)), "vat_table_expired")["evidence"]
    assert (het["bảng_tra_đến"], het["ngày_soát"]) == ("31/12/2026", "02/01/2027")


def test_chi_phi_mua_hang_khong_phai_hang_hoa_nen_bi_loai_khoi_pham_vi():
    """CPMH là khoản phân bổ chi phí, không có thuế suất để bàn."""
    ds = [sp("CPMH", "Chi phí mua hàng"), sp("A", "Dầu nhớt động cơ")]
    kq = audit_vat_catalog(ds, NGAY)
    assert kq["summary"]["số_mã"] == 1
    assert "vat_needs_human" not in kinds(kq)


def test_tom_tat_luon_nhac_ke_toan_chiu_trach_nhiem_cuoi_cung():
    kq = audit_vat_catalog([sp("A", "Dầu nhớt động cơ")], NGAY)
    assert "kế toán" in kq["summary"]["lưu_ý"]
    assert kq["summary"]["hiệu_lực_đến"] == "2026-12-31"


def test_danh_muc_rong_khong_no_ra_loi():
    kq = audit_vat_catalog([], NGAY)
    assert kq["findings"] == [] and kq["summary"]["số_mã"] == 0


# ---------------------------------------------------------------------------
# Đọc file danh mục
# ---------------------------------------------------------------------------

TIEU_DE = ["STT", "Mã", "Tên", "Giảm 2% thuế suất thuế GTGT", "Nhóm VTHH",
           "Đơn vị tính chính", "Số lượng tồn", "Giá trị tồn"]


def _bang(*dong):
    return [["DANH SÁCH HÀNG HÓA, DỊCH VỤ"] + [""] * 7,
            [""] * 8, list(TIEU_DE)] + [list(d) for d in dong]


def test_doc_dung_bang_danh_muc_kieu_misa():
    rows = _bang(
        [1, "CPMH", "Chi phí mua hàng", "Chưa xác định", "", "", 0, 0],
        [2, "VT00002", "Dầu Mobilgear 600 XP 150", "Chưa xác định", "HH", "Xô", 4, 8000000],
        ["", "", "Tổng", "", "", "", "", 8000000],
    )
    res = parse_product_table(rows)
    assert res.ok and len(res.products) == 2
    p = res.products[1]
    assert p.code == "VT00002" and p.group == "HH" and p.unit == "Xô"
    assert p.qty == 4 and p.value == 8000000
    assert p.chua_gan_co()


def test_cot_ma_khong_nuot_cot_ten():
    res = parse_product_table(_bang([1, "VT1", "Dầu nhớt", "Chưa xác định", "HH", "Lít", 1, 2]))
    assert res.products[0].code == "VT1"
    assert res.products[0].name == "Dầu nhớt"


def test_thieu_cot_co_thue_thi_van_doc_duoc_nhung_canh_bao():
    rows = [["STT", "Mã", "Tên"], [1, "A", "Dầu nhớt"]]
    res = parse_product_table(rows)
    assert len(res.products) == 1
    assert any("Giảm 2%" in w for w in res.warnings)


def test_o_co_thue_rong_cung_la_chua_gan_co():
    assert SanPham(code="A", name="x", vat_flag="").chua_gan_co()
    assert SanPham(code="A", name="x", vat_flag="Chưa xác định").chua_gan_co()
    assert not SanPham(code="A", name="x", vat_flag="Được giảm").chua_gan_co()


def test_thieu_cot_bat_buoc_thi_tu_choi_doc():
    res = parse_product_table([["STT", "Địa chỉ"], [1, "HN"]])
    assert not res.ok and res.products == []


def test_sau_ngay_het_hieu_luc_khong_de_xuat_thue_suat_nao():
    hang = [vc.SanPham(code="A", name="Dầu nhớt động cơ 20W50", vat_flag="")]
    con = vc.audit_vat_catalog(hang, ngay=date(2026, 12, 31))
    assert con["summary"]["tra_ra_8%"] == 1 and "vat_reduction_missed" in {f["kind"] for f in con["findings"]}
    het = vc.audit_vat_catalog(hang, ngay=date(2027, 1, 1))
    assert [f["kind"] for f in het["findings"]] == ["vat_table_expired"]
    assert set(het["summary"]) == set(con["summary"])
    assert (het["summary"]["tra_ra_8%"], het["summary"]["không_tra_được"]) == (0, 1)


def test_ngay_la_bat_buoc():
    """Quên truyền ngày không được lặng lẽ nhận hành vi "bảng tra còn đúng"."""
    with pytest.raises(TypeError):
        vc.audit_vat_catalog([])      # type: ignore[call-arg]


@pytest.mark.parametrize("ngay, con", [(date(2026, 12, 31), True), (date(2027, 1, 1), False), (date(2025, 7, 1), True)])
def test_mot_ham_quyet_bang_tra_con_hieu_luc(ngay, con):
    assert vc.bang_tra_con_hieu_luc(ngay) is con


@pytest.mark.parametrize("ten", [
    "Phí vận chuyển và tiền thép tấm", "Vận chuyển và lắp đặt lan can inox", "Cước vận chuyển + thép cuộn", "Vận chuyển, bán bia",
    "Logistics và viễn thông", "Bốc xếp và cho thuê văn phòng",
])
def test_van_chuyen_gop_voi_mon_giu_10_thi_khong_ket_luan(ten):
    kl = phan_loai_thue_suat(ten)
    assert kl.ket_luan == CHUA_XAC_DINH and "tách thành từng dòng" in kl.can_cu


@pytest.mark.parametrize("ten,ket_luan", [
    ("Bồn chứa dầu kim loại", KHONG_GIAM), ("Tủ sơn tĩnh điện kim loại", KHONG_GIAM), ("Bu lông chống gỉ kim loại", KHONG_GIAM),
    ("Bình xịt chống gỉ kim loại", CHUA_XAC_DINH),
    ("Vận chuyển hàng nhập khẩu từ cảng Hải Phòng về kho", DUOC_GIAM), ("Vận chuyển đi An Đô", DUOC_GIAM), ("Vận chuyển đi Mỹ Tho", DUOC_GIAM),
    ("Vận chuyển đi Mỹ bằng đường biển", CHUA_XAC_DINH), ("Cước tàu biển Singapore", CHUA_XAC_DINH), ("Cước biển số", CHUA_XAC_DINH),
])
def test_do_vat_kim_loai_va_chuyen_trong_nuoc(ten, ket_luan):
    assert phan_loai_thue_suat(ten).ket_luan == ket_luan
