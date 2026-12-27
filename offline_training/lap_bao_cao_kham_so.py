"""
offline_training/lap_bao_cao_kham_so.py — lập báo cáo khám sổ từ tệp Excel ngay trên máy của người chạy.

Dùng khi chưa có màn hình bên Body: người được phép xem tệp của khách chạy lệnh này trên máy mình, đọc rồi gửi báo cáo.

    py -m offline_training.lap_bao_cao_kham_so --ton-kho nxt.xlsx [--kiem-ke dem.xlsx] [--ton-kho-truoc nxt_cu.xlsx] \\
        [--khach kh.xlsx] [--ncc ncc.xlsx] [--hang-hoa hh.xlsx] [--cong-no-chi-tiet hd.xlsx] [--ten "Tên đơn vị"] [--khong-dem] \\
        [--chung-tu-den 30/11/2026] [--dem-them "MA1,MA2"] [--so-ma-dem 20] [--phieu-ky-truoc phieu_dem_1.xlsx] [--so-chi-tiet ct.xlsx] \\
        [--ton-kho-2 kho2.xlsx --kiem-ke-2 dem2.xlsx] --ra THU_MUC

`--chung-tu-den`: ngày cuối mà kế toán nói đã nhập hết chứng từ. `--dem-them`: mã người dùng muốn đếm, máy kèm thêm mã dễ nhầm với chúng. `--so-ma-dem`: phiếu đếm dài bao nhiêu mã.
`--phieu-ky-truoc`: phiếu đã đếm ở kỳ trước, để phiếu kỳ này nhường chỗ cho mã chưa đếm lần nào.
`--so-chi-tiet`: sổ chi tiết vật tư hàng hoá cùng kỳ, cùng kho, của các mã đang lệch; có nó thì báo cáo chỉ ra phiếu nên mở trước.
`--xem-danh-muc`: chỉ đọc tên hàng, ghi `xem_danh_muc.txt` nói máy đọc được tới đâu, mã nào dễ lẫn; làm trước khi nhờ ai đếm kho.
`--ton-kho-2`, `--kiem-ke-2`: kho thứ hai, để nhận ra hàng chuyển kho quên ghi phiếu.

Ghi ra: báo cáo (.html, .docx), `tin_nhan_kho.txt` hỏi người giữ kho trước, `tin_nhan_ke_toan.txt` hỏi kế toán sau, và `phieu_dem_1.xlsx` gồm các mã nên đếm. Điền số đếm vào phiếu đó rồi chạy
lại với `--kiem-ke phieu_dem_1.xlsx` thì báo cáo chỉ ra được mã nào đang ghi nhầm sang mã nào.

Quá 40 mã chưa đếm thì ghi thêm `ma_chua_dem.csv`, đủ mọi mã. Không lập được báo cáo thì `vi_sao_khong_doc_duoc.txt` nói cột nào, mã nào đáng xem trước.

Tệp nào bị bỏ thì ghi thêm `bo_cuc_tep_khong_doc.txt`: bố cục ĐÃ CHE (`tom_tat_cau_truc.py`), để biết kiểu tệp nào cần
thêm mà không phải gửi tệp. Người chạy đọc lại trước khi gửi.

R2: không gọi mạng, không in nội dung tệp ra màn hình (chỉ số đếm và đường dẫn). Báo cáo chứa số liệu thật nên
KHÔNG được ghi vào trong repo (dễ lỡ commit lên repo công khai).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Any, Optional

from offline_training.tom_tat_cau_truc import tom_tat_tep
from src.core import inventory_import as inv_import
from src.core import metrics
from src.core import partner_import as pi
from src.core import vat_catalog as vc
from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.kiem_ke import KiemKe, load_kiem_ke_xlsx_bytes
from src.core.so_chi_tiet import load_so_chi_tiet_xlsx_bytes
from src.core.utils import hom_nay_vn
from src.core.viec_can_hoi import TOI_DA_MA_DEM
from src.core.xem_danh_muc import xem_danh_muc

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


def _o_csv(x: str) -> str:
    """Ô mở đầu bằng = + - @ thì Excel coi là công thức; chữ của khách phải ra đúng là chữ."""
    x = f"'{x}" if x[:1] in {"=", "+", "@"} else x
    return '"' + x.replace('"', '""') + '"'


def _ngay_vn(chu: str) -> dt.date:
    try:
        return dt.datetime.strptime(chu.strip(), "%d/%m/%Y").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"'{chu}' không phải ngày dạng 30/11/2026") from exc


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for co in ("--ton-kho", "--ton-kho-truoc", "--kiem-ke", "--khach", "--ncc", "--hang-hoa", "--cong-no-chi-tiet"):
        ap.add_argument(co, type=Path)
    ap.add_argument("--ten", default="", help="tên đơn vị in trên báo cáo")
    ap.add_argument("--ra", type=Path, required=True, help="thư mục ghi báo cáo, NGOÀI repo")
    ap.add_argument("--khong-dem", action="store_true", help="lượt nhóm chạy thử: không tính vào số lần dùng")
    ap.add_argument("--chung-tu-den", type=_ngay_vn, help="ngày cuối mà kế toán xác nhận đã nhập hết chứng từ, dạng ngày/tháng/năm")
    ap.add_argument("--dem-them", default="", help="mã hàng người dùng muốn đếm, cách nhau bằng dấu phẩy")
    ap.add_argument("--so-ma-dem", type=int, default=TOI_DA_MA_DEM, help=f"số mã trên phiếu đếm, mặc định {TOI_DA_MA_DEM}")
    ap.add_argument("--phieu-ky-truoc", type=Path, nargs="*", default=[], help="các phiếu đã đếm ở kỳ trước")
    ap.add_argument("--so-chi-tiet", type=Path, help="sổ chi tiết vật tư hàng hoá, để chỉ ra phiếu nên mở trước")
    ap.add_argument("--xem-danh-muc", action="store_true", help="chỉ xem tên hàng máy đọc được tới đâu, không lập báo cáo")
    ap.add_argument("--ton-kho-2", type=Path)
    ap.add_argument("--kiem-ke-2", type=Path)
    a = ap.parse_args(argv)
    if (a.ton_kho_2 is None) != (a.kiem_ke_2 is None):
        ap.error("--ton-kho-2 và --kiem-ke-2 phải đi cùng nhau")

    ra = a.ra.resolve()
    if ra == GOC_REPO or GOC_REPO in ra.parents:
        ap.error("--ra phải nằm ngoài thư mục repo: báo cáo chứa số liệu thật")
    du_lieu, ghi_chu, bo = _nap(a)
    if bo:
        _ghi_bo_cuc(ra, bo)          # ghi TRƯỚC khi lập: không đọc được tệp nào là lúc cần bố cục nhất
        print(f"Đã ghi bo_cuc_tep_khong_doc.txt vào {ra}")
    if a.xem_danh_muc:
        # Chỉ đọc mã, tên, đơn vị tính: tệp không có cột số lượng, hay số không cân, vẫn xem được.
        dong = inv_import.load_xlsx_bytes(a.ton_kho.read_bytes()).lines if a.ton_kho else []
        if not dong:
            print("Không tìm thấy cột Mã hàng và dòng hàng nào trong tệp nên chưa xem được danh mục.")
            return 1
        ra.mkdir(parents=True, exist_ok=True)
        (ra / "xem_danh_muc.txt").write_text("\n".join(xem_danh_muc(dong)) + "\n", encoding="utf-8")
        print(f"Đã ghi xem_danh_muc.txt vào {ra}")
        return 0
    if "ton_kho" not in du_lieu:
        du_lieu.pop("ton_kho_truoc", None)
    elif a.kiem_ke is not None:
        kiem_ke: Optional[KiemKe] = None
        try:
            kiem_ke = load_kiem_ke_xlsx_bytes(a.kiem_ke.read_bytes())
        except ValueError as exc:      # bảng đếm hỏng không được làm mất cả báo cáo; người chạy thấy ngay cách sửa
            print(f"Không dùng được bảng đếm kho: {exc}")
            ghi_chu.append("Bảng đếm kho: đọc không được nên không so.")
        if kiem_ke is not None:
            du_lieu["kiem_ke"] = kiem_ke
    if a.ton_kho_2 is not None and "kiem_ke" in du_lieu:
        kho_2 = inv_import.load_xlsx_bytes(a.ton_kho_2.read_bytes())
        try:
            dem_2: Optional[KiemKe] = load_kiem_ke_xlsx_bytes(a.kiem_ke_2.read_bytes())
        except ValueError as exc:
            print(f"Không dùng được bảng đếm của kho thứ hai: {exc}")
            dem_2 = None
        if kho_2.ok and dem_2 is not None:
            du_lieu["kho_khac"] = (kho_2, dem_2)
        else:
            ghi_chu.append("Kho thứ hai: đọc không chắc chắn nên không dùng, chưa tìm được hàng chuyển kho quên ghi phiếu.")
    if a.so_chi_tiet is not None and "ton_kho" in du_lieu:
        du_lieu["so_chi_tiet"] = load_so_chi_tiet_xlsx_bytes(a.so_chi_tiet.read_bytes())
    if "ton_kho" in du_lieu:
        da_dem: set[str] = set()
        for tep in a.phieu_ky_truoc:
            try:
                da_dem |= set(load_kiem_ke_xlsx_bytes(tep.read_bytes()).so_dem)
            except ValueError as exc:      # chỉ ảnh hưởng tới việc chọn mã đi đếm, không ảnh hưởng kết quả soát
                print(f"Bỏ qua phiếu kỳ trước {tep.name}: {exc}")
        du_lieu |= {"dem_ky_truoc": da_dem, "chung_tu_den": a.chung_tu_den, "ma_chon": a.dem_them.split(","), "so_ma_dem": max(1, a.so_ma_dem)}
    try:
        kq = lap_bao_cao(ngay=hom_nay_vn(), ten_cong_ty=a.ten, chua_kiem_them=ghi_chu, **du_lieu)
    except ValueError as exc:
        print(f"Không lập được: {exc}. Tệp không dùng được: {len(bo)}.")
        if ghi_chu:          # lý do có tên mã nên để trong tệp trên máy người chạy, không in ra màn hình
            ra.mkdir(parents=True, exist_ok=True)
            (ra / "vi_sao_khong_doc_duoc.txt").write_text("\n".join(ghi_chu) + "\n", encoding="utf-8")
            print(f"Lý do nằm ở vi_sao_khong_doc_duoc.txt trong {ra}")
        return 1

    ra.mkdir(parents=True, exist_ok=True)
    (ra / f"{kq['ten_tep']}.html").write_text(kq["html"], encoding="utf-8")
    (ra / f"{kq['ten_tep']}.docx").write_bytes(kq["noi_dung"])
    if kq["tin_nhan_ke_toan"]:
        (ra / "tin_nhan_ke_toan.txt").write_text(kq["tin_nhan_ke_toan"] + "\n", encoding="utf-8")
    if kq["tin_nhan_kho"]:
        (ra / "tin_nhan_kho.txt").write_text(kq["tin_nhan_kho"] + "\n", encoding="utf-8")
    if kq["phieu_dem"]:
        # Không ghi đè: tệp cũ có thể đã được điền số đếm, và chính nó có thể vừa là đầu vào của lượt này.
        so = 1
        while (phieu := ra / f"phieu_dem_{so}.xlsx").exists():
            so += 1
        phieu.write_bytes(kq["phieu_dem"])
        print(f"Phiếu đếm: {phieu.name}")
    if len(kq["ma_chua_dem"]) > 40:          # báo cáo chỉ kể 40 mã đầu
        (ra / "ma_chua_dem.csv").write_text("\ufeff" + "\n".join(["Mã hàng;Tên hàng;ĐVT;Sổ còn", *(
            ";".join(_o_csv(x) for x in (m["ma"], m["ten"], m["dvt"], f"{m['so_ghi']:g}".replace(".", ","))) for m in kq["ma_chua_dem"])]) + "\n", encoding="utf-8")
        print(f"Danh sách đủ {len(kq['ma_chua_dem'])} mã chưa đếm: ma_chua_dem.csv")
    dem = kq["tom_tat"]["so_phat_hien"]
    # Chưa có màn hình bên Body thì đây là đường khách nhận báo cáo: không đếm thì tuần có báo cáo thành tuần không ai dùng.
    if not a.khong_dem:
        metrics.ghi_su_dung("/tools/health-report", 200, metrics.muc_dem(sum(dem.values()), bool(kq["chua_kiem"])))
    viec = kq["tom_tat"]["so_viec"]
    print(f"Việc: {viec['so_can_sua']} chỗ sổ cần sửa, {viec['can_hoi']} chỗ cần hỏi, {viec['tin_kinh_doanh']} tin kinh doanh. Nên đếm {len(kq['can_dem'])} mã.")
    if kq["so_ma_lech"] is not None:
        print(f"Đã so {kq['so_ma_lech'][1]} mã có số đếm, {kq['so_ma_lech'][0]} mã lệch.")
    print("Phát hiện: " + ", ".join(f"{k}={v}" for k, v in dem.items()))
    print(f"Mục chưa kiểm được: {len(kq['chua_kiem'])}. Tệp không dùng được: {len(bo)}.")
    print(f"Đã ghi {kq['ten_tep']}.html và .docx vào {ra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
