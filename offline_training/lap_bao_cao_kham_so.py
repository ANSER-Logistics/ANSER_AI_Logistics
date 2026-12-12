"""
offline_training/lap_bao_cao_kham_so.py — lập báo cáo khám sổ từ tệp Excel ngay trên máy của người chạy.

Dùng khi chưa có màn hình bên Body: người được phép xem tệp của khách chạy lệnh này trên máy mình, đọc rồi gửi báo cáo.

    py -m offline_training.lap_bao_cao_kham_so --ton-kho nxt.xlsx [--ton-kho-truoc nxt_cu.xlsx] \\
        [--khach kh.xlsx] [--ncc ncc.xlsx] [--hang-hoa hh.xlsx] [--cong-no-chi-tiet hd.xlsx] [--ten "Tên đơn vị"] [--khong-dem] --ra THU_MUC

Tệp nào bị bỏ thì ghi thêm `bo_cuc_tep_khong_doc.txt`: bố cục ĐÃ CHE (`tom_tat_cau_truc.py`), để biết kiểu tệp nào cần
thêm mà không phải gửi tệp. Người chạy đọc lại trước khi gửi.

R2: không gọi mạng, không in nội dung tệp ra màn hình (chỉ số đếm và đường dẫn). Báo cáo chứa số liệu thật nên
KHÔNG được ghi vào trong repo (dễ lỡ commit lên repo công khai).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Optional

from offline_training.tom_tat_cau_truc import tom_tat_tep
from src.core import inventory_import as inv_import
from src.core import metrics
from src.core import partner_import as pi
from src.core import vat_catalog as vc
from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.utils import hom_nay_vn

GOC_REPO = Path(__file__).resolve().parents[1]


_TEN_TEP = {"ton_kho": "tồn kho", "ton_kho_truoc": "tồn kho bản cũ", "khach_hang": "khách hàng",
            "nha_cung_cap": "nhà cung cấp", "hang_hoa": "danh mục hàng", "hoa_don_no": "công nợ chi tiết"}


def _nap(a: argparse.Namespace) -> tuple[dict[str, Any], list[str], list[tuple[str, Path]]]:
    """
    Đọc các tệp được đưa -> (dữ liệu, ghi chú cho mục "chưa kiểm", các tệp không dùng được).

    Tệp đọc không chắc chắn thì bỏ, không soi trên dữ liệu lệch cột. Tệp dùng được vẫn mang theo cảnh báo của bộ đọc
    (mã lặp, thiếu cột, bị cắt): bỏ chúng đi là báo cáo nói chắc hơn bộ đọc.
    """
    du_lieu: dict[str, Any] = {}
    ghi_chu: list[str] = []
    bo: list[tuple[str, Path]] = []
    for khoa, duong, doc, lay in (
        ("ton_kho", a.ton_kho, inv_import.load_xlsx_bytes, lambda r: r),
        ("ton_kho_truoc", a.ton_kho_truoc, inv_import.load_xlsx_bytes, lambda r: r),
        ("khach_hang", a.khach, lambda b: pi.load_partners_xlsx_bytes(b, role=pi.KHACH_HANG), lambda r: r.partners),
        ("nha_cung_cap", a.ncc, lambda b: pi.load_partners_xlsx_bytes(b, role=pi.NHA_CUNG_CAP), lambda r: r.partners),
        ("hang_hoa", a.hang_hoa, vc.load_products_xlsx_bytes, lambda r: r.products),
        ("hoa_don_no", a.cong_no_chi_tiet, pi.load_invoices_xlsx_bytes, lambda r: r.invoices),
    ):
        if duong is None:
            continue
        kq = doc(duong.read_bytes())
        ten = f"Tệp {_TEN_TEP[khoa]}"
        ghi_chu += [f"{ten}: {w}" for w in kq.warnings]
        if not kq.ok:
            ghi_chu.append(f"{ten}: đọc không chắc chắn nên không dùng.")
            bo.append((khoa, duong))
        elif khoa == "hang_hoa" and "vat_flag" not in kq.checks.get("columns", {}):
            # Thiếu cột cờ thuế mà vẫn soát thì mọi mã thành "chưa gắn cờ", tức buộc tội oan cả danh mục.
            ghi_chu.append(f"{ten}: không có cột giảm thuế GTGT nên không đối chiếu thuế suất.")
            bo.append((khoa, duong))
        else:
            du_lieu[khoa] = lay(kq)
    return du_lieu, ghi_chu, bo


def _ghi_bo_cuc(ra: Path, bo: list[tuple[str, Path]]) -> None:
    dong = ["Đọc lại trước khi gửi: không được có tên người, tên công ty, tuyến đường hay số liệu."]
    for i, (khoa, duong) in enumerate(bo, 1):
        dong += ["", f"Loại: {_TEN_TEP[khoa]}", *tom_tat_tep(duong, i)]
    ra.mkdir(parents=True, exist_ok=True)
    (ra / "bo_cuc_tep_khong_doc.txt").write_text("\n".join(dong) + "\n", encoding="utf-8")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for co in ("--ton-kho", "--ton-kho-truoc", "--khach", "--ncc", "--hang-hoa", "--cong-no-chi-tiet"):
        ap.add_argument(co, type=Path)
    ap.add_argument("--ten", default="", help="tên đơn vị in trên báo cáo")
    ap.add_argument("--ra", type=Path, required=True, help="thư mục ghi báo cáo, NGOÀI repo")
    ap.add_argument("--khong-dem", action="store_true", help="lượt nhóm chạy thử: không tính vào số lần dùng")
    a = ap.parse_args(argv)

    ra = a.ra.resolve()
    if ra == GOC_REPO or GOC_REPO in ra.parents:
        ap.error("--ra phải nằm ngoài thư mục repo: báo cáo chứa số liệu thật")
    du_lieu, ghi_chu, bo = _nap(a)
    if bo:
        _ghi_bo_cuc(ra, bo)          # ghi TRƯỚC khi lập: không đọc được tệp nào là lúc cần bố cục nhất
        print(f"Đã ghi bo_cuc_tep_khong_doc.txt vào {ra}")
    if "ton_kho" not in du_lieu:
        du_lieu.pop("ton_kho_truoc", None)
    try:
        kq = lap_bao_cao(ngay=hom_nay_vn(), ten_cong_ty=a.ten, chua_kiem_them=ghi_chu, **du_lieu)
    except ValueError as exc:
        print(f"Không lập được: {exc}. Tệp không dùng được: {len(bo)}.")
        return 1

    ra.mkdir(parents=True, exist_ok=True)
    (ra / f"{kq['ten_tep']}.html").write_text(kq["html"], encoding="utf-8")
    (ra / f"{kq['ten_tep']}.docx").write_bytes(kq["noi_dung"])
    dem = kq["tom_tat"]["so_phat_hien"]
    # Chưa có màn hình bên Body thì đây là đường khách nhận báo cáo: không đếm thì tuần có báo cáo thành tuần không ai dùng.
    if not a.khong_dem:
        metrics.ghi_su_dung("/tools/health-report", 200, metrics.muc_dem(sum(dem.values()), bool(kq["chua_kiem"])))
    print("Phát hiện: " + ", ".join(f"{k}={v}" for k, v in dem.items()))
    print(f"Mục chưa kiểm được: {len(kq['chua_kiem'])}. Tệp không dùng được: {len(bo)}.")
    print(f"Đã ghi {kq['ten_tep']}.html và .docx vào {ra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
