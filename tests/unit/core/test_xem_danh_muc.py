"""Danh mục hư cấu."""
from src.core.inventory import InventoryLine
from src.core.xem_danh_muc import xem_danh_muc


def _d(ma, ten, dvt="Cái"):
    return InventoryLine(ma, ten, dvt, 0, 0, 0, 0, 0, 0, 0, 0)


def test_noi_ro_cho_doc_duoc_va_cho_khong():
    ra = "\n".join(xem_danh_muc([
        _d("S1", "Sơn dầu đỏ lon 1L", "Lon"), _d("S2", "Sơn dầu đỏ lon 5L", "Lon"), _d("S3", "Sơn dầu xanh lon 1L", "Lon"), _d("S4", "Sơn dầu ghi", "Lon"),
        _d("C1", "Cọ quét 2 inch"), _d("C2", "Cọ quét 2 inch"), _d("X", ""), _d("L", "Giấy nhám tờ"), _d("L", "Giấy nhám tờ")]))
    assert "Danh mục có 8 mã." in ra
    assert "Trùng hệt tên mà khác mã: 1 nhóm" in ra and "C1, C2" in ra
    assert "số lít, số ký trong khi hàng cùng loại có ghi: 1 mã" in ra and "Sơn dầu ghi (S4)" in ra
    assert "(không có tên) (X)" in ra and "Mã nằm ở nhiều dòng: 1 mã, ví dụ L" in ra


def test_danh_muc_sach_va_danh_muc_rong():
    assert xem_danh_muc([]) == ["Không đọc được mã hàng nào."]
    assert "Không thấy tên nào máy không đọc được." in xem_danh_muc([_d("A1", "Bu lông M8x30"), _d("A2", "Ống nhựa D21")])
