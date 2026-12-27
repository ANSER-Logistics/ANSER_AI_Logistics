"""
src/core/kham_so_tu_tep.py — từ các tệp Excel của khách tới báo cáo khám sổ. MỘT chỗ cho cả lệnh chạy tay và đường HTTP (R4).

Tệp đọc không chắc chắn thì bỏ và nói ra, không soi trên dữ liệu lệch cột. Tệp dùng được vẫn mang theo cảnh báo của bộ đọc (mã lặp, thiếu cột,
bị cắt): bỏ chúng đi là báo cáo nói chắc hơn bộ đọc. Code thuần, không mô hình (R1); đọc trong bộ nhớ, không gọi mạng (R2).
Dựng phiếu đếm thì openpyxl có ghi tệp tạm rồi tự xoá; đường chạy nền gom chúng vào thư mục riêng của từng việc (`bao_cao_nen`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from src.core import inventory_import as inv_import
from src.core import partner_import as pi
from src.core import vat_catalog as vc
from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.doc_xlsx import sheet_chua_doc
from src.core.kiem_ke import load_kiem_ke_xlsx_bytes
from src.core.so_chi_tiet import load_so_chi_tiet_xlsx_bytes

# Khoá trùng tên tham số của `lap_bao_cao`.
TEN_TEP = {"ton_kho": "tồn kho", "ton_kho_truoc": "tồn kho bản cũ", "khach_hang": "khách hàng", "nha_cung_cap": "nhà cung cấp",
           "hang_hoa": "danh mục hàng", "hoa_don_no": "công nợ chi tiết", "kiem_ke": "đếm kho", "so_chi_tiet": "sổ chi tiết"}
THIEU_TON_KHO = "không có bảng tồn kho dùng được để so."

_BO_DOC: dict[str, tuple[Callable[[bytes], Any], Callable[[Any], Any]]] = {
    "ton_kho": (inv_import.load_xlsx_bytes, lambda r: r),
    "ton_kho_truoc": (inv_import.load_xlsx_bytes, lambda r: r),
    "khach_hang": (lambda b: pi.load_partners_xlsx_bytes(b, role=pi.KHACH_HANG), lambda r: r.partners),
    "nha_cung_cap": (lambda b: pi.load_partners_xlsx_bytes(b, role=pi.NHA_CUNG_CAP), lambda r: r.partners),
    "hang_hoa": (vc.load_products_xlsx_bytes, lambda r: r.products),
    "hoa_don_no": (pi.load_invoices_xlsx_bytes, lambda r: r.invoices),
}


@dataclass
class CacTep:
    du_lieu: dict[str, Any] = field(default_factory=dict)            # đưa thẳng vào `lap_bao_cao`
    ghi_chu: list[str] = field(default_factory=list)                 # cho mục "chưa kiểm" của báo cáo
    khong_dung: dict[str, str] = field(default_factory=dict)         # khoá tệp -> vì sao không dùng


def doc_cac_tep(tep: Mapping[str, bytes]) -> CacTep:
    """`tep`: khoá của `TEN_TEP` -> nội dung. Khoá lạ là `KeyError`: bỏ im thì báo cáo thiếu một phần mà không ai biết."""
    if la := set(tep) - set(TEN_TEP):
        raise KeyError(f"không có loại tệp {sorted(la)}")
    ra = CacTep()
    for khoa, noi_dung in tep.items():
        if them := sheet_chua_doc(noi_dung):
            ra.ghi_chu.append(f"Tệp {TEN_TEP[khoa]}: máy chỉ đọc sheet đầu, chưa đọc {len(them)} sheet khác có dữ liệu ({', '.join(them[:5])}{'...' if len(them) > 5 else ''}). "
                              "Nếu hàng nằm ở các sheet đó thì gộp vào sheet đầu rồi lập lại.")
    for khoa, (doc, lay) in _BO_DOC.items():
        if khoa not in tep:
            continue
        ten = f"Tệp {TEN_TEP[khoa]}"
        try:
            kq = doc(tep[khoa])
        except ValueError as exc:
            ra.ghi_chu.append(f"{ten}: {exc}")
            ra.khong_dung[khoa] = str(exc)
            continue
        ra.ghi_chu += [f"{ten}: {w}" for w in kq.warnings]
        if not kq.ok:
            ra.ghi_chu.append(f"{ten}: đọc không chắc chắn nên không dùng.")
            ra.khong_dung[khoa] = " ".join(["Đọc không chắc chắn nên không dùng.", *kq.warnings])
        elif khoa == "hang_hoa" and "vat_flag" not in kq.checks.get("columns", {}):
            # Thiếu cột cờ thuế mà vẫn soát thì mọi mã thành "chưa gắn cờ", tức buộc tội oan cả danh mục.
            ra.ghi_chu.append(f"{ten}: không có cột giảm thuế GTGT nên không đối chiếu thuế suất.")
            ra.khong_dung[khoa] = "Không có cột giảm thuế GTGT."
        else:
            ra.du_lieu[khoa] = lay(kq)

    if "ton_kho" not in ra.du_lieu:
        ra.du_lieu.pop("ton_kho_truoc", None)
        for khoa in ("ton_kho_truoc", "kiem_ke", "so_chi_tiet"):
            if khoa in tep and khoa not in ra.khong_dung:
                ra.ghi_chu.append(f"Tệp {TEN_TEP[khoa]}: {THIEU_TON_KHO}")
                ra.khong_dung[khoa] = THIEU_TON_KHO
        return ra
    if "kiem_ke" in tep:
        try:
            ra.du_lieu["kiem_ke"] = load_kiem_ke_xlsx_bytes(tep["kiem_ke"])
        except ValueError as exc:              # bảng đếm hỏng không được làm mất cả báo cáo
            ra.ghi_chu.append("Bảng đếm kho: đọc không được nên không so.")
            ra.khong_dung["kiem_ke"] = str(exc)
    if "so_chi_tiet" in tep:
        try:
            so = load_so_chi_tiet_xlsx_bytes(tep["so_chi_tiet"])
        except ValueError as exc:
            ra.ghi_chu.append(f"Sổ chi tiết: {exc}")
            ra.khong_dung["so_chi_tiet"] = str(exc)
        else:
            ra.du_lieu["so_chi_tiet"] = so     # đọc không ra phiếu nào thì `lap_bao_cao` tự nói trong mục "chưa kiểm"
            if not so.ok:
                ra.khong_dung["so_chi_tiet"] = " ".join(so.warnings)
    return ra


def lap_bao_cao_tu_tep(tep: Mapping[str, bytes], *, ten_phan: Optional[Mapping[str, str]] = None, **them: Any) -> dict[str, Any]:
    """
    Kết quả của `lap_bao_cao` cộng `tep_khong_dung` (khoá tệp -> lý do; `ten_phan` đổi khoá sang tên mà bên gọi đã dùng). `them` là các tham số còn lại
    của `lap_bao_cao` (ngày, tên đơn vị...).
    Không tệp nào dùng được thì `ValueError` nói từng tệp hỏng ở đâu: câu "không có dữ liệu" trơ trọi thì người dùng không biết sửa gì.
    """
    doc = doc_cac_tep(tep)
    if not doc.du_lieu:
        raise ValueError("Không đọc được tệp nào. " + " ".join(f"Tệp {TEN_TEP[k]}: {v}" for k, v in doc.khong_dung.items()))
    return {**lap_bao_cao(chua_kiem_them=doc.ghi_chu, **doc.du_lieu, **them), "tep_khong_dung": {(ten_phan or {}).get(k, k): v for k, v in doc.khong_dung.items()}}
