"""
src/core/bao_cao_kham_so.py — gộp các phép soát sổ thành MỘT báo cáo đọc được (HTML và Word).

THỨ TỰ: màn đầu trả lời "hỏi ai, câu gì, vì sao, bao nhiêu tiền" cho tối đa ba việc (`viec_can_hoi`); rồi tin nhắn chép sẵn, phiếu đếm, tin kinh doanh;
chi tiết từng phát hiện nằm cuối cho người cần đối chiếu số. Người đọc là chủ doanh nghiệp, không phải người viết phần mềm.

NGUYÊN TẮC
    - Mọi số do mã tính từ dữ liệu đầu vào, không mô hình nào tham gia (R1).
    - Phần không có dữ liệu ghi "chưa kiểm" kèm lý do; số chưa biết không thành 0.
    - KHÔNG cộng `money_impact` của các phát hiện với nhau: một mã hàng có thể dính nhiều phát hiện, cộng lại là đếm trùng.
      "Tiền đọng trong kho" chỉ cộng giá trị tồn của hàng không xuất và hàng bán chậm (mỗi dòng hàng nhiều nhất một trong hai).
    - HTML và Word dựng từ cùng một danh sách khối, nên hai bản không thể khác số.

R2: dựng trong bộ nhớ, không ghi đĩa, không gọi mạng.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from html import escape
from io import BytesIO
from typing import Any, Iterable, Optional

from src.core import inventory as inv
from src.core import period_diff as pdiff
from src.core import receivables as rcv
from src.core import vat_catalog as vc
from src.core.bieu_mau import _KY_TU_XML_CAM, _luong, _tien
from src.core.findings import MUC_DO
from src.core.inventory_import import ParseResult
from src.core.kiem_ke import KiemKe, ke_ma, khoa_ma, phieu_dem_xlsx, so_voi_so_sach
from src.core.partner_import import KhoanNo, Partner
from src.core.so_chi_tiet import SoChiTiet, am_giua_ky, dau_vet_phieu, gan_phieu, phieu_nhap_theo_ma
from src.core.viec_can_hoi import (
    TIN,
    TOI_DA_MA_DEM,
    KetQuaViec,
    KhoKhac,
    gia_von,
    hoi_truoc,
    lap_viec,
    tin_nhan_ke_toan,
    tin_nhan_kho,
)

TOI_DA_PHAT_HIEN = 200      # mỗi phần; phần dư được nói ra trong báo cáo, không cắt im lặng
CHUA_BIET = "chưa biết"
CHUA_CHAC = " (chưa chắc, xem mục Chưa kiểm được)"
# ("h1"|"h2"|"h3"|"p"|"nho"|"chep", chữ), ("bang", tiêu_đề, dòng), ("ds", các dòng) hoặc ("viec", số thứ tự, tiêu đề, [(nhãn, chữ)])
_Khoi = tuple[Any, ...]


def _dong(x: Optional[float]) -> str:
    return CHUA_BIET if x is None else f"{_tien(round(x))} đ"


def _gia_tri(v: Any) -> str:
    """Một giá trị trong `evidence` thành chữ người đọc được."""
    if v is None:
        return CHUA_BIET
    if isinstance(v, bool):
        return "có" if v else "không"
    if isinstance(v, int):
        return _tien(v)
    if isinstance(v, float):
        return _luong(v)
    if isinstance(v, dict):
        return "; ".join(f"{_nhan_khoa(str(k))}: {_gia_tri(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        chu = [_gia_tri(x) for x in v]
        return ("; " if any(": " in x for x in chu) else ", ").join(chu) or "không có"
    return str(v)


def _nhan_khoa(k: str) -> str:
    return k.removesuffix("_pct").replace("_", " ") + (" (%)" if k.endswith("_pct") else "")


def _doc_ngay(s: Optional[str]) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(str(s)[:10]) if s else None
    except ValueError:
        return None


def _ngay(s: Optional[str]) -> str:
    d = _doc_ngay(s)
    return d.strftime("%d/%m/%Y") if d else (s or CHUA_BIET)


def _phat_hien(khoi: list[_Khoi], findings: list[dict[str, Any]]) -> None:
    if not findings:
        khoi.append(("p", "Các phép kiểm đã chạy được của phần này không thấy bất thường. Phần chưa chạy được ghi ở mục Chưa kiểm được."))
        return
    for f in findings[:TOI_DA_PHAT_HIEN]:
        ma, hang = f.get("code") or "", f.get("product") or ""
        ai = hang if ma and ma in hang else " ".join(x for x in (ma, hang) if x)
        khoi.append(("h3", f"[{f['severity'].upper()}] {f['title']}" + (f" · {ai}" if ai else "")))
        khoi.append(("p", f"Số liệu để đối chiếu: {_gia_tri(f['evidence'])}"))
        if f.get("money_impact") is not None:
            khoi.append(("p", f"Quy mô tiền liên quan: {_dong(f['money_impact'])}"))
        khoi.append(("p", f"Nên làm: {f['suggestion']}"))
    if len(findings) > TOI_DA_PHAT_HIEN:
        con = Counter(f["severity"] for f in findings[TOI_DA_PHAT_HIEN:])
        khoi.append(("p", f"Còn {sum(con.values())} phát hiện không in ở đây: " + ", ".join(f"{v} mức {k}" for k, v in con.items()) + "."))


def _tien_dong(kq: dict[str, Any]) -> dict[str, Any]:
    """Giá trị tồn của hàng không xuất và hàng bán chậm. `None` = phép kiểm đó không chạy được."""
    so_ngay = kq["period"]["days"]
    phan: dict[str, Optional[dict[str, Any]]] = {}
    for loai, toi_thieu in (("dead_stock", inv._DEAD_MIN_DAYS), ("slow_moving", 1)):
        if so_ngay < toi_thieu:
            phan[loai] = None
            continue
        fs = [f for f in kq["findings"] if f["kind"] == loai]
        # Giá trị ghi sổ âm là lỗi sổ, không phải tiền đọng: không cho nó trừ bớt các mã khác.
        co = [f["money_impact"] for f in fs if f["money_impact"] is not None and f["money_impact"] >= 0]
        phan[loai] = {"cac_dong": fs, "gia_tri": sum(co) if co or not fs else None, "thieu_gia_tri": len(fs) - len(co)}
    biet = [p["gia_tri"] for p in phan.values() if p and p["gia_tri"] is not None]
    hong = sum(1 for f in kq["findings"] if f["kind"] == "balance_mismatch" and f["severity"] == "cao")        # dòng không tự cân thì không soát được mã đó có đứng im không
    day_du = not hong and all(p is not None and not p["thieu_gia_tri"] for p in phan.values())
    # Tổng 0 chỉ có nghĩa "không có tiền đọng" khi cả hai phép kiểm đã chạy đủ; thiếu một nửa thì 0 là chưa biết.
    tong = sum(biet) if biet and (day_du or any(biet)) else None
    return {"phan": phan, "tong": tong, "day_du": day_du, "so_ngay": so_ngay, "hong": hong}


def lap_bao_cao(
    *,
    ngay: dt.date,
    ten_cong_ty: str = "",
    ton_kho: Optional[ParseResult] = None,
    ton_kho_truoc: Optional[ParseResult] = None,
    kiem_ke: Optional[KiemKe] = None,
    khach_hang: Optional[list[Partner]] = None,
    nha_cung_cap: Optional[list[Partner]] = None,
    hang_hoa: Optional[list[vc.SanPham]] = None,
    hoa_don_no: Optional[list[KhoanNo]] = None,
    chua_kiem_them: Optional[list[str]] = None,
    chung_tu_den: Optional[dt.date] = None,
    ma_chon: Iterable[str] = (),
    kho_khac: Optional[tuple[ParseResult, KiemKe]] = None,
    so_ma_dem: int = TOI_DA_MA_DEM,
    dem_ky_truoc: Iterable[str] = (),
    so_chi_tiet: Optional[SoChiTiet] = None,
) -> dict[str, Any]:
    """
    `ValueError` khi không có phần dữ liệu nào, hoặc đưa bản cũ mà không đưa bản mới.

    `chung_tu_den`: ngày cuối mà kế toán xác nhận đã nhập hết chứng từ. `ma_chon`: mã người dùng muốn đếm. `kho_khac`: sổ và số đếm của kho thứ hai,
    chỉ dùng để nhận ra hàng chuyển kho quên ghi phiếu. `so_chi_tiet`: từng phiếu của các mã cần xem, để chỉ ra phiếu nên mở trước.
    """
    co_kho = ton_kho is not None and bool(ton_kho.lines)
    khach, ncc, hang = list(khach_hang or []), list(nha_cung_cap or []), list(hang_hoa or [])
    if ton_kho_truoc is not None and not co_kho:
        raise ValueError("có bảng tồn kho bản trước mà không có bản sau để so")
    if kiem_ke is not None and not co_kho:
        raise ValueError("có bảng đếm kho mà không có bảng nhập, xuất, tồn để so")
    no = list(hoa_don_no or [])
    if not (co_kho or khach or ncc or hang or no):
        raise ValueError("không có dữ liệu nào để lập báo cáo")

    chua_kiem = list(chua_kiem_them or [])
    cac_phan: list[tuple[str, list[dict[str, Any]]]] = []
    dong_dau: list[str] = []
    tom_tat: dict[str, Any] = {
        "ton_kho_cuoi_ky": None, "tien_dong_trong_kho": None,
        "phai_thu": None, "phai_tra": None, "no_qua_han": None,
        "mot_phan": [],      # tên các số ở trên đang thiếu dữ liệu hoặc có thể đếm trùng
    }
    mot_phan: list[str] = tom_tat["mot_phan"]
    dong_kho: Optional[dict[str, Any]] = None

    if co_kho:
        assert ton_kho is not None
        kq = inv.audit_inventory(
            ton_kho.lines, warehouse=ton_kho.warehouse, period_start=ton_kho.period_start, period_end=ton_kho.period_end)
        cac_phan.append(("Sổ kho", kq["findings"]))
        chua_kiem += [f"Sổ kho: {w}" for w in kq["warnings"] if "mức CAO" not in w]
        dong_kho = _tien_dong(kq)
        co_gia = [d.closing_value for d in ton_kho.lines if d.closing_value is not None]
        tom_tat["ton_kho_cuoi_ky"] = round(sum(co_gia)) if co_gia else None
        tom_tat["tien_dong_trong_kho"] = dong_kho["tong"]
        if dong_kho["tong"] is not None and not dong_kho["day_du"]:
            mot_phan.append("tien_dong_trong_kho")
        am = sum(1 for v in co_gia if v < 0)
        if co_gia and (am or len(co_gia) < len(ton_kho.lines)):
            mot_phan.append("ton_kho_cuoi_ky")
        if dong_kho["hong"]:
            chua_kiem.append(f"Sổ kho: {dong_kho['hong']} dòng trong tệp không tự cân nên máy dừng các phép soát khác của mã đó. Xuất lại tệp rồi soát lại.")
        if am:
            chua_kiem.append(f"Sổ kho: {am} dòng ghi giá trị âm; tổng tồn đã gồm các số âm đó, tiền đọng thì không.")
        dong_dau.append(
            (f"Kho: {ton_kho.warehouse}. " if ton_kho.warehouse else "") + f"Kỳ {_ngay(ton_kho.period_start)} đến {_ngay(ton_kho.period_end)}. "
            f"{len(ton_kho.lines)} dòng hàng." + ("" if ton_kho.warehouse else " Bảng không ghi tên kho."))
        cuoi_ky = _doc_ngay(ton_kho.period_end)
        if chung_tu_den is None:
            chua_kiem.append("Chứng từ đã vào sổ hết chưa: chưa hỏi kế toán. Sổ nhập dở thì hàng nào cũng có thể lệch mà không ai sai, nên câu này hỏi trước.")
        elif cuoi_ky and chung_tu_den < cuoi_ky:
            chua_kiem.append(f"Kế toán mới nhập chứng từ đến {chung_tu_den:%d/%m/%Y} mà bảng xuất đến {cuoi_ky:%d/%m/%Y}: các chỗ lệch dưới đây có thể chỉ là chưa nhập xong. "
                             f"Xuất lại bảng đến {chung_tu_den:%d/%m/%Y} rồi soát lại thì mới chắc.")
        if kiem_ke is None:
            chua_kiem.append("Sổ có khớp kho thật không: chưa có số đếm kho. Hai mã bị ghi nhầm cho nhau mà cả hai còn hàng thì chỉ số đếm mới làm lộ ra.")
        else:
            chua_kiem += [f"Bảng đếm kho: {w}" for w in kiem_ke.warnings]
        if dong_kho["phan"]["dead_stock"] is None:
            chua_kiem.append(f"Hàng không xuất: kỳ dài {dong_kho['so_ngay']} ngày, cần ít nhất {inv._DEAD_MIN_DAYS} ngày.")
        if dong_kho["phan"]["slow_moving"] is None:
            chua_kiem.append("Hàng bán chậm: không đọc được độ dài kỳ.")
        if ton_kho_truoc is not None and not ton_kho_truoc.lines:
            # So với bản rỗng thì mọi mã có tồn đầu đều thành "mới thêm sau": một lời buộc tội sai.
            chua_kiem.append("Số cũ có đổi không: bản xuất cũ không có dòng hàng nào.")
        elif ton_kho_truoc is not None:
            ss = pdiff.doi_chieu_hai_lan_xuat(ton_kho_truoc, ton_kho)
            if ss["warnings"]:
                chua_kiem += [f"So hai bản xuất: {w}" for w in ss["warnings"]]
            else:
                cac_phan.append(("Số cũ đã đổi giữa hai lần xuất", ss["findings"]))
        else:
            chua_kiem.append("Số cũ có đổi không: cần thêm một bản xuất cũ hơn, cùng ngày bắt đầu kỳ.")
    else:
        chua_kiem.append("Sổ kho: không có bảng tổng hợp nhập, xuất, tồn.")

    if khach or ncc:
        kq = rcv.audit_partners(khach, ncc)
        cac_phan.append(("Công nợ", kq["findings"]))
        chua_kiem += [f"Công nợ: {x}" for x in kq["summary"]["không_phân_tích_được"] if not (no and x.startswith("Tuổi nợ"))]
        for khoa, nhom, chua, tong in (("phai_thu", khach, "khách_chưa_có_số_dư", "tổng_phải_thu"),
                                       ("phai_tra", ncc, "nhà_cung_cấp_chưa_có_số_dư", "tổng_phải_trả")):
            # Không ai có số dư thì tổng của receivables là 0: ở đây phải là "chưa biết".
            tom_tat[khoa] = kq["summary"][tong] if len(nhom) > kq["summary"][chua] else None
            lap = sum(1 for so in Counter(p.code.strip().upper() for p in nhom if p.code.strip()).values() if so > 1)
            if lap:
                chua_kiem.append(f"Công nợ: {lap} mã đối tác xuất hiện nhiều lần, tổng có thể đang cộng hai lần.")
            if tom_tat[khoa] is not None and (lap or kq["summary"][chua]):
                mot_phan.append(khoa)
        if khach:
            chua_kiem.append("Công nợ: chưa quy khoản phải thu ra số ngày bán (cần doanh thu cùng kỳ, đã gồm thuế).")
    if not khach:
        chua_kiem.append("Công nợ phải thu: không có danh sách khách hàng.")
    if not ncc:
        chua_kiem.append("Công nợ phải trả: không có danh sách nhà cung cấp.")

    tuoi: Optional[dict[str, Any]] = None
    if no:
        tuoi = rcv.tuoi_no(no, ngay)
        tom_tat["no_qua_han"] = tuoi["qua_han"]
        if tuoi["qua_han"] is not None and not tuoi["day_du"]:
            mot_phan.append("no_qua_han")
        for dem_no, loi in ((tuoi["chua_ro_so_tien"], "hoá đơn không rõ còn nợ bao nhiêu, không cộng vào tuổi nợ"),
                        (tuoi["nhom"][rcv.CHUA_RO_HAN]["so_khoan"], "hoá đơn còn nợ mà không rõ hạn, không biết đã quá hạn chưa"),
                        (tuoi["hoa_don_lap"], "số hoá đơn xuất hiện nhiều lần, có thể đang cộng hai lần"),
                        (tuoi["lech_so_con_lai"], "hoá đơn có số còn lại khác giá trị trừ đã thu; báo cáo dùng số còn lại")):
            if dem_no:
                chua_kiem.append(f"Tuổi nợ: {dem_no} {loi}.")
    else:
        chua_kiem.append("Tuổi nợ: không có bảng công nợ chi tiết theo hoá đơn.")

    if not hang:
        if not any(x.startswith(("Thuế suất:", "Tệp danh mục hàng:")) for x in chua_kiem):
            chua_kiem.append("Thuế suất: không có danh mục hàng hoá.")
    elif not vc.bang_tra_con_hieu_luc(ngay):
        chua_kiem.append(f"Thuế suất: bảng tra trong phần mềm chỉ có hiệu lực đến {vc.HIEU_LUC_DEN}, cần cập nhật trước khi dùng.")
    else:
        cac_phan.append(("Thuế suất trong danh mục", vc.audit_vat_catalog(hang, ngay)["findings"]))

    tat_ca = [f for _, fs in cac_phan for f in fs]
    tom_tat["so_phat_hien"] = {m: sum(1 for f in tat_ca if f["severity"] == m) for m in MUC_DO}

    ky = f"từ {_ngay(ton_kho.period_start)} đến {_ngay(ton_kho.period_end)}" if ton_kho and _doc_ngay(ton_kho.period_start) and _doc_ngay(ton_kho.period_end) else ""
    ngay_cuoi = _doc_ngay(ton_kho.period_end) if ton_kho else None
    kia = None
    if kho_khac is not None and kiem_ke is not None:
        lech_kia = so_voi_so_sach(kho_khac[0].lines, kho_khac[1], _doc_ngay(kho_khac[0].period_end))
        kia = KhoKhac(ten=kho_khac[0].warehouse or "", lech=lech_kia.lech)
        chua_kiem += [f"Kho thứ hai: {g}" for g in (*kho_khac[1].warnings, *lech_kia.ghi_chu)]
        chua_kiem.append("Kho thứ hai chỉ dùng để tìm hàng chuyển kho quên ghi phiếu. Muốn soát sổ của kho đó thì lập một báo cáo riêng.")
    kv = lap_viec(ton_kho.lines if co_kho and ton_kho else [], tat_ca, kiem_ke if co_kho else None, ngay_cuoi, ma_chon, kia, so_ma_dem, dem_ky_truoc,
                  phieu_nhap_theo_ma(so_chi_tiet, ton_kho.lines) if so_chi_tiet is not None and co_kho and ton_kho is not None else None,
                  dau_vet_phieu(so_chi_tiet, ton_kho.lines) if so_chi_tiet is not None and co_kho and ton_kho is not None else None)
    if so_chi_tiet is not None and co_kho and ton_kho is not None:
        chua_kiem += [f"Sổ chi tiết: {w}" for w in so_chi_tiet.warnings]
        if (thieu_so := sum(1 for d in ton_kho.lines if d.in_qty or d.out_qty) - len({p.ma for p in so_chi_tiet.phieu} & {khoa_ma(d.code) for d in ton_kho.lines})) > 0:
            chua_kiem.append(f"Sổ chi tiết không có {thieu_so} mã có nhập xuất trong kỳ, nên chưa biết các mã đó có lúc nào âm giữa kỳ không.")
        if (khong_khop := gan_phieu(kv.viec, so_chi_tiet, ton_kho.lines)):
            chua_kiem.append(f"Sổ chi tiết: {', '.join(khong_khop[:5])}{' và mã khác' if len(khong_khop) > 5 else ''} cộng các phiếu lại không bằng bảng nhập xuất tồn "
                             "(khác kỳ, khác kho hoặc thiếu phiếu) nên không chỉ phiếu cho mã đó.")
    if kv.ma_chon_la:
        chua_kiem.append(f"Mã nhờ đếm mà bảng nhập xuất tồn không có: {', '.join(kv.ma_chon_la[:10])}. Xem lại cách viết mã.")
    if kv.lech is not None:
        chua_kiem += [f"Bảng đếm kho: {g}" for g in kv.lech.ghi_chu]
        if kv.lech.chua_dem:
            chua_kiem.append(f"Mã có số trên sổ mà chưa đếm nên chưa soát được: {ke_ma(kv.lech.chua_dem)}." + (" Danh sách đủ nằm ở tệp riêng, xin cùng lúc nhận báo cáo." if len(kv.lech.chua_dem) > 40 else ""))
    gia_la = {m for v in kv.viec if v["loai"] == "don_gia_la" for m in v["ma"]}
    if dong_kho and (nghi := sorted({f["code"] for p in dong_kho["phan"].values() if p for f in p["cac_dong"] if f["code"] in gia_la and f["money_impact"]})):
        chua_kiem.append(f"Sổ kho: giá trị hàng không xuất và bán chậm đang gồm {', '.join(nghi)}, mã có đơn giá lạ. Xem lại đơn vị tính trước khi tin số này.")
        if "tien_dong_trong_kho" not in mot_phan:
            mot_phan.append("tien_dong_trong_kho")
    if (nghi := sorted({f["code"] for f in tat_ca if f["kind"] == "unit_price_outlier" and f.get("code")})):
        chua_kiem.append(f"Sổ kho: giá trị tồn cuối kỳ và giá vốn đã xuất đang gồm {', '.join(nghi[:5])}{' và mã khác' if len(nghi) > 5 else ''}, mã có đơn giá nhập lạ. Hai số đó còn phải xem lại phiếu nhập, và còn đổi theo các mã lệch chưa rõ nguyên nhân.")
        if tom_tat["ton_kho_cuoi_ky"] is not None and "ton_kho_cuoi_ky" not in mot_phan:
            mot_phan.append("ton_kho_cuoi_ky")
    tom_tat["so_viec"] = {n: sum(1 for v in kv.viec if v["nhom"] == n) for n in ("so_can_sua", "can_hoi", TIN)}
    tin_nhan = tin_nhan_ke_toan(kv.viec, ky, cuoi_ky=ngay_cuoi, chung_tu_den=chung_tu_den,
                                ngay_dem=kiem_ke.ngay if kiem_ke else None)
    tin_kho = tin_nhan_kho(kv.viec) if kv.lech is not None else ""

    khoi: list[_Khoi] = [("h1", "Báo cáo khám sổ")]
    khoi.append(("nho", " ".join([f"{ten_cong_ty.strip()}." if ten_cong_ty.strip() else "", *dong_dau, f"Lập ngày {ngay.strftime('%d/%m/%Y')}."]).strip()))
    bang_lech = _bang_lech(ton_kho.lines, kv, kiem_ke, ton_kho.period_end, chung_tu_den) if ton_kho and kv.lech is not None else []
    khoi += _man_dau(kv, [ten for ten, _ in cac_phan], tin_nhan, tin_kho, vc.loi_nhac_sap_het_han(ngay) if hang else "", bang_lech)
    if so_chi_tiet is not None and co_kho and ton_kho is not None and (co_am := am_giua_ky(so_chi_tiet, ton_kho.lines)):
        khoi.append(("h2", "Mã có lúc âm trong kỳ dù cuối kỳ không âm"))
        khoi.append(("p", "Thường gặp nhất là phiếu nhập ghi ngày muộn hơn phiếu xuất. Xếp lại ngày cho đúng thì giá xuất kho tính theo thời điểm mới đúng; cuối kỳ thì số lượng không đổi."))
        khoi.append(("bang", ["Mã hàng", "Bắt đầu âm từ", "Âm nhiều nhất", "Số lần"], [
            [f"{d.name} ({d.code})" if d.name else d.code, f"{o[0].dau.so} ngày {o[0].dau.ngay:%d/%m/%Y}",
             (lambda x: f"{_luong(x.sau_nhat)} {d.unit}, ngày {x.ngay_sau_nhat:%d/%m/%Y}")(min(o, key=lambda x: x.sau_nhat)), str(len(o))] for d, o in co_am[:TOI_DA_PHAT_HIEN]]))
        if len(co_am) > TOI_DA_PHAT_HIEN:
            khoi.append(("p", f"Còn {len(co_am) - TOI_DA_PHAT_HIEN} mã nữa."))
    khoi.append(("h2", "Các con số chính"))
    dem = tom_tat["so_phat_hien"]
    def so(khoa: str) -> str:
        return _dong(tom_tat[khoa]) + (CHUA_CHAC if khoa in mot_phan else "")

    khoi.append(("bang", ["Mục", "Giá trị"], [
        ["Số dấu hiệu ở phần chi tiết (cao / trung bình / thấp)", " / ".join(str(dem[m]) for m in MUC_DO)],
        ["Giá trị tồn kho cuối kỳ", so("ton_kho_cuoi_ky")],
        ["Giá trị ghi sổ của hàng không xuất và bán chậm", so("tien_dong_trong_kho")],
        ["Khách đang nợ", so("phai_thu")],
        ["Hoá đơn khách nợ đã quá hạn", so("no_qua_han")],
        ["Đang nợ nhà cung cấp", so("phai_tra")],
    ]))

    if dong_kho is not None:
        khoi.append(("h2", "Tiền đọng trong kho"))
        dong = [[f.get("product") or f.get("code") or "", f"{_gia_tri(f['evidence'].get('tồn_cuối'))} {f.get('unit') or ''}".strip(),
                 f["title"], _dong(f["money_impact"])]
                for p in dong_kho["phan"].values() if p for f in p["cac_dong"]]
        if dong:
            khoi.append(("bang", ["Hàng", "Tồn cuối", "Lý do", "Giá trị ghi sổ"], dong))
            khoi.append(("p", f"Cộng: {_dong(dong_kho['tong'])}" + ("" if dong_kho["day_du"] else CHUA_CHAC)))
        elif dong_kho["day_du"]:
            khoi.append(("p", "Không mã nào đứng im hay bán chậm trong kỳ."))
        else:
            khoi.append(("p", "Chưa kiểm đủ để nói có hay không; xem mục Chưa kiểm được."))

    if tuoi is not None:
        khoi.append(("h2", "Tuổi nợ phải thu"))
        khoi.append(("p", "Tính từ bảng công nợ chi tiết; có thể không khớp số dư ở danh sách khách hàng, khi đó đối chiếu hai bảng."))
        khoi.append(("bang", ["Nhóm", "Số hoá đơn", "Còn nợ"],
                     [[ten, str(n["so_khoan"]), _dong(n["tien"])] for ten, n in tuoi["nhom"].items() if n["so_khoan"]]
                     or [["Không khoản nào còn nợ tính được", "0", CHUA_BIET]]))
        qh = tuoi["chi_tiet_qua_han"]
        if qh:
            khoi.append(("h3", "Hoá đơn quá hạn, trễ nhất xếp trước"))
            khoi.append(("bang", ["Khách", "Hoá đơn", "Hạn", "Quá (ngày)", "Còn nợ"],
                         [[" ".join(dict.fromkeys(x for x in (q["code"], q["name"]) if x)), q["invoice"],
                           q["han"].strftime("%d/%m/%Y"), str(q["tre"]), _dong(q["con"])] for q in qh[:TOI_DA_PHAT_HIEN]]))
            if len(qh) > TOI_DA_PHAT_HIEN:
                khoi.append(("p", f"Còn {len(qh) - TOI_DA_PHAT_HIEN} hoá đơn quá hạn không in ở đây."))
        if tuoi["du_chua_can_tru"]:
            khoi.append(("p", f"Khách trả thừa chưa cấn trừ: {_dong(tuoi['du_chua_can_tru'])} (không trừ vào nợ ở trên)."))

    khoi.append(("h2", "Chưa kiểm được"))
    khoi.append(("ds", chua_kiem))
    khoi.append(("h2", "Cách hiểu báo cáo này"))
    khoi.append(("ds", [
        "Máy tính từ chính các bảng được gửi lên, không có trí tuệ nhân tạo nào tính số hay đoán số.",
        "Mỗi việc là câu hỏi cần mở phiếu xem, chưa phải kết luận sổ sai.",
        "Bộ quy tắc soát chưa có kế toán có chứng chỉ ký duyệt. Số trong sổ sửa hay không là do kế toán của công ty quyết định.",
        "Khớp số lượng chưa chắc là không có lỗi: hai lỗi ngược chiều trên cùng một mã thì tự che nhau.",
        "Máy có thể sót. Trên sổ thử do nhóm tự dựng: đếm cả kho và chỉ có một cặp nhầm thì chỉ đúng khoảng 95 trên 100 lần; bài khó hơn, có mã chưa đếm hoặc nhiều cặp nhầm cùng lúc, thì khoảng 82 trên 100. Mã lệch mà máy không ghép được vẫn nằm trong bảng đối chiếu ở trên.",
        "Số tiền đi kèm mỗi việc là quy mô tiền liên quan, không phải tiền mất, và không cộng các việc lại với nhau.",
    ]))

    khoi.append(("h2", "Chi tiết từng dấu hiệu, dành cho người đối chiếu số"))
    khoi.append(("p", "Số tiền ở phần này tính cho từng dấu hiệu đứng riêng, chưa xét số đếm kho, nên có thể khác số ở các việc phía trên. Khi khác nhau thì dùng số ở các việc phía trên."))
    for ten, fs in cac_phan:
        khoi.append(("h2", ten))
        _phat_hien(khoi, fs)

    chua_dem = set(kv.lech.chua_dem) if kv.lech is not None else set()
    return {
        "tom_tat": tom_tat,
        "chua_kiem": chua_kiem,
        "ma_chua_dem": [{"ma": d.code, "ten": d.name, "dvt": d.unit, "so_ghi": d.closing_qty} for d in (ton_kho.lines if ton_kho else []) if d.code in chua_dem],
        "viec": kv.viec,
        "tin_nhan_ke_toan": tin_nhan,
        "tin_nhan_kho": tin_kho,
        "can_dem": kv.can_dem,
        "so_ma_lech": None if kv.lech is None else (len(kv.lech.lech) - kv.lech.so_khop, len(kv.lech.lech)),
        "phieu_dem": phieu_dem_xlsx([(x["ma"], x["ten"], x["dvt"]) for x in kv.can_dem], (ton_kho.warehouse or "") if ton_kho else "") if kv.can_dem else None,
        "html": _ra_html(khoi),
        "noi_dung": _ra_docx(khoi),
        "ten_tep": f"kham_so_{ngay.isoformat()}",
    }


def _man_dau(kv: KetQuaViec, da_kiem: list[str], tin_nhan: str, tin_kho: str = "", nhac_han: str = "",
             bang_lech: Optional[list[_Khoi]] = None) -> list[_Khoi]:
    """Từ "hỏi ai, câu gì" tới tin kinh doanh. Mọi chữ về một việc lấy từ `viec_can_hoi`, không viết lại ở đây."""
    khoi: list[_Khoi] = []
    truoc = hoi_truoc(kv.viec)
    can = [v for v in kv.viec if v["nhom"] != TIN]
    if truoc:
        khoi.append(("h2", f"{len(truoc)} việc nên hỏi trước" if len(truoc) > 1 else "1 việc nên hỏi"))
        khoi.append(("p", "Mỗi việc là chỗ cần mở phiếu xem lại, chưa phải kết luận sổ sai."))
    else:
        khoi.append(("h2", "Không có việc nào cần hỏi ngay"))
        khoi.append(("p", f"Đã soát: {', '.join(x.lower() for x in da_kiem) or 'chưa phần nào'}. Phần chưa soát được ghi ở mục Chưa kiểm được."))
    for i, v in enumerate(truoc, 1):
        khoi.append(("viec", f"{i}/{len(truoc)}" if len(truoc) > 1 else "1", v["tieu_de"], [
            ("Số tiền liên quan", _tien_viec(v)), ("Hỏi ai", v["hoi_ai"].capitalize()), ("Hỏi câu này", v["cau_hoi"]),
            *([("Mở phiếu nào", v["phieu"])] if v.get("phieu") else []), ("Vì sao nghi", " ".join(v["so_lieu"])), ("Có thể là", "; ".join(v["nguyen_nhan"]) + ".")]))
    if truoc and len(can) > len(truoc):
        nang = max(can[len(truoc):], key=lambda v: v["tien"] or 0)
        tien = f"cộng cả {len(nang['ma'])} mã là {_dong(nang['tien'])}" if nang["loai"] == "lech_kho" and len(nang["ma"]) > 1 else _dong(nang["tien"])
        khoi.append(("p", f"Còn {len(can) - len(truoc)} việc nữa ở mục Các việc còn lại" + (f", nhiều tiền nhất: {nang['tieu_de']}, {tien}." if nang["tien"] else ".")))
    if nhac_han:            # in cả khi không có phát hiện nào: công ty đang để 8% cho mọi mã mới là nơi cần câu này nhất
        khoi += [("h2", "Mức thuế 8% sắp hết hạn"), ("p", nhac_han)]
    if tin_kho:
        khoi += [("h2", "Hỏi người giữ kho trước, tin nhắn chép sẵn"), ("chep", tin_kho)]
    if tin_nhan:
        khoi += [("h2", "Rồi hỏi kế toán, tin nhắn chép sẵn" if tin_kho else "Tin nhắn chép sẵn gửi kế toán"), ("chep", tin_nhan)]
    if kv.lech is not None:
        khoi.append(("h2", "Đối chiếu với số đếm kho"))
        con_lai = f"Còn {len(kv.lech.chua_dem)} mã có số trên sổ mà chưa đếm, máy không coi là mất hàng." if kv.lech.chua_dem else "Mã nào có số trên sổ cũng đã đếm."
        khoi.append(("p", f"Đã so {len(kv.lech.lech)} mã có số đếm: {kv.lech.so_khop} mã khớp sổ, {len(kv.lech.lech) - kv.lech.so_khop} mã lệch. {con_lai}"))
        khoi += bang_lech or []
    if kv.can_dem:
        khoi.append(("h2", f"Nên đếm {len(kv.can_dem)} mã này" + (" ở lần tới" if kv.lech is not None else "")))
        khoi.append(("p", "Đếm hàng thật trên kệ, ghi vào phiếu đếm gửi kèm, đừng xem số sổ trước. Có số đếm thì máy chỉ ra được mã nào đang ghi nhầm sang mã nào, kể cả khi sổ không âm."))
        khoi.append(("bang", ["Mã hàng", "Tên hàng", "ĐVT", "Vì sao đếm mã này"], [[x["ma"], x["ten"], x["dvt"], x["vi_sao"]] for x in kv.can_dem]))
    con = can[len(truoc):] if truoc else can
    if con:
        khoi.append(("h2", "Các việc còn lại, hỏi khi tiện"))
        khoi.append(("bang", ["Việc", "Hỏi ai", "Số tiền liên quan", "Câu hỏi"], [[v["tieu_de"], v["hoi_ai"], _tien_viec(v), v["cau_hoi"]] for v in con]))
    if (tin := [v for v in kv.viec if v["nhom"] == TIN]):
        khoi.append(("h2", "Tin kinh doanh, không phải lỗi sổ"))
        for v in tin:
            khoi += [("h3", v["tieu_de"]), ("ds", v["so_lieu"])]
        if any(v["loai"] in ("gia_von_tang", "gia_von_giam", "gia_nhap_doi") for v in tin):
            khoi.append(("p", "Trước khi đổi giá bán theo các số giá vốn ở trên, hỏi kế toán ba câu: công ty tính giá xuất kho theo cách nào; tính theo tháng, quý hay cả năm, "
                              "có tách từng kho không; lần tính giá gần nhất là ngày nào, sau đó có thêm hay sửa phiếu không."))
    return khoi


_CHIA = (("sai_don_vi", "Nghi phiếu nhập ghi sai đơn vị tính"), ("chuyen_kho", "Nghi chuyển kho chưa ghi phiếu"), ("doi_bao_bi", "Nghi chiết, đóng lại chưa lập phiếu"),
         ("nham_ma", "Nghi lẫn mã với nhau"), ("ton_am", "Sổ đang âm, chưa rõ vì sao"), ("don_gia_la", "Mã có đơn giá nhập lạ"))
_CHO_DEM = "Đang chờ đếm thêm mã dễ lẫn, chưa rõ vì sao"


def _chia_lech(lech: list[tuple[inv.InventoryLine, float]], viec: list[dict[str, Any]]) -> list[_Khoi]:
    """Khoản lệch chia theo việc đã nêu, thiếu và thừa cộng RIÊNG (không bù trừ). Mỗi mã chỉ nằm ở một dòng nên cột cộng đúng bằng tổng bảng trên."""
    thuoc: dict[str, str] = {}
    for loai, ten in _CHIA:
        for v in viec:
            if v["loai"] == loai and not v.get("chua_ro"):
                for m in v["ma"]:
                    thuoc.setdefault(khoa_ma(m), ten)
    for v in viec:
        if v.get("chua_ro"):
            thuoc.setdefault(khoa_ma(v["ma"][0]), _CHO_DEM)
    dong: dict[str, list[float]] = {}
    for d, x in lech:
        o = dong.setdefault(thuoc.get(khoa_ma(d.code), "Chưa ghép được với gì, phải hỏi kho"), [0, 0.0, 0.0, 0])
        g = gia_von(d)
        o[0] += 1
        o[3] += g is None
        o[1 if x < 0 else 2] += abs(x) * (g or 0)
    if not dong:
        return []
    thu_tu = [ten for _, ten in _CHIA if ten in dong] + sorted((t for t in dong if t not in {ten for _, ten in _CHIA}), key=lambda t: t != _CHO_DEM)
    cong = [sum(o[i] for o in dong.values()) for i in range(4)]
    khoi: list[_Khoi] = [("h3", "Khoản lệch đi về đâu"), ("bang", ["Nhóm", "Số mã", "Thiếu", "Thừa"], [
        *([t, str(int(dong[t][0])), _dong(dong[t][1]), _dong(dong[t][2])] for t in thu_tu), ["Cộng", str(int(cong[0])), _dong(cong[1]), _dong(cong[2])]])]
    khoi.append(("p", "Thiếu và thừa cộng riêng, không trừ vào nhau. Nhóm là chỗ máy nghi, mở phiếu xong mới chắc; mã ghép được một phần thì tính cả mã vào nhóm đó."
                      + (f" Còn {int(cong[3])} mã chưa có giá nên chưa có tiền." if cong[3] else "")))
    khoi.append(("p", "Chỗ nào chưa rõ vì sao thì kế toán ghi treo chờ xử lý như thường lệ. Xử lý phần thiếu, phần thừa thì cần biên bản kiểm kê và người có thẩm quyền của công ty duyệt; tờ này không thay biên bản đó."))
    return khoi


def _bang_lech(lines: list[inv.InventoryLine], kv: KetQuaViec, kk: Optional[KiemKe], cuoi_ky: Optional[str], chung_tu_den: Optional[dt.date]) -> list[_Khoi]:
    """Bảng đối chiếu kiểm kê: mọi mã lệch, đủ sổ, đếm, chênh, giá vốn, thành tiền, kèm hai ngày chốt. Kế toán cần đúng bảng này để lập biên bản xử lý chênh lệch."""
    if kv.lech is None:
        return []
    chot = f"Sổ tính đến {_ngay(cuoi_ky)}" + (f", kế toán xác nhận chứng từ đã vào đến {chung_tu_den:%d/%m/%Y}" if chung_tu_den else ", chưa hỏi chứng từ đã vào hết chưa")
    chot += f". Kho đếm ngày {kk.ngay:%d/%m/%Y}." if kk and kk.ngay else ". Phiếu đếm không ghi ngày."
    so = {khoa_ma(d.code): d for d in lines}
    lech = [(so[khoa_ma(m)], x) for m, x in kv.lech.lech.items() if abs(x) > 0.01 and khoa_ma(m) in so]
    lech.sort(key=lambda t: (-abs(t[1]) * (gia_von(t[0]) or 0), t[0].code))
    khoi: list[_Khoi] = [("p", chot)]
    if kk and kk.ghi_chu:
        khoi += [("p", "Người đếm ghi trên phiếu:"), ("ds", [f"{m}: {ghi}" for m, ghi in kk.ghi_chu.items()])]
    if lech:
        dong = []
        for d, x in lech[:TOI_DA_PHAT_HIEN]:
            g = gia_von(d)
            dong.append([f"{d.name} ({d.code})" if d.name else d.code, _luong(d.closing_qty), _luong(d.closing_qty + x), ("+" if x > 0 else "-") + _luong(abs(x)), _dong(g),
                         CHUA_BIET if g is None else ("" if x > 0 else "-") + _dong(abs(x) * g)])
        khoi.append(("bang", ["Mã lệch", "Sổ", "Đếm", "Chênh", "Giá vốn một đơn vị", "Thành tiền"], dong))
        if len(lech) > TOI_DA_PHAT_HIEN:
            khoi.append(("p", f"Còn {len(lech) - TOI_DA_PHAT_HIEN} mã lệch nữa không in ở đây, nhưng có tính vào bảng cộng dưới."))
        khoi.append(("p", "Giá vốn lấy từ tồn cuối kỳ trên sổ; mã có đơn giá nhập lạ thì lấy giá đầu kỳ. Máy không biết công ty tính giá xuất kho theo cách nào, nên tiền ở đây để biết độ lớn, số hạch toán do kế toán tính."))
        khoi += _chia_lech(lech, kv.viec)
        if sai_dv := [v["ma"][0] for v in kv.viec if v["loai"] == "sai_don_vi"]:
            khoi.append(("p", f"{', '.join(sai_dv)}: nghi phiếu nhập ghi sai đơn vị tính. Đúng vậy thì sửa số lượng và đơn giá trên phiếu nhập, giữ nguyên thành tiền theo hoá đơn, rồi tính lại giá xuất kho, không ghi hàng thừa hay thiếu theo số tiền trong bảng này."))
    return khoi


def _tien_viec(v: dict[str, Any]) -> str:
    return "chưa quy ra tiền được" if v["tien"] is None else _dong(v["tien"]) + (f" ({v['tien_la']})" if v["tien_la"] else "")


_KIEU = """
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;color:#1c1c1c;max-width:50rem;margin:1.2rem auto;padding:0 1rem;line-height:1.45;font-size:16px}
h1{font-size:1.35rem;margin:0 0 .1rem}h2{font-size:1.15rem;margin:1.5rem 0 .4rem}h3{font-size:1rem;margin:.9rem 0 .15rem}p{margin:.25rem 0}.nho{color:#555;font-size:.9rem}
ul{margin:.2rem 0;padding-left:1.2rem}table{border-collapse:collapse;width:100%;font-size:.93rem}td,th{border:1px solid #bbb;padding:.35rem .5rem;text-align:left;vertical-align:top}th{background:#f2f2f2}
.viec{border:1px solid #bbb;border-left:5px solid #a33;border-radius:4px;padding:.55rem .8rem;margin:.6rem 0;break-inside:avoid}.viec h3{margin:0 0 .3rem;font-size:1.05rem}
.viec dl{display:grid;grid-template-columns:8.5rem 1fr;gap:.2rem .7rem;margin:0}.viec dt{color:#555}.viec dd{margin:0}.viec .chinh{font-weight:600}
.chep{white-space:pre-wrap;border:1px dashed #888;border-radius:4px;padding:.6rem .8rem;user-select:all;-webkit-user-select:all}
@media(max-width:34rem){.viec dl{display:block}.viec dd{margin:0 0 .35rem}}@page{size:A4;margin:11mm 12mm}@media print{html{font-size:13px}h2,h3{break-after:avoid}tr{break-inside:avoid}body{margin:0;padding:0 2px 0 0;max-width:none;font-size:10pt;line-height:1.28}}
"""


def _ra_html(khoi: list[_Khoi]) -> str:
    """Một trang tự đứng: không tải gì từ ngoài, mọi chữ đến từ tệp khách đều được escape."""
    than: list[str] = []
    for k in khoi:
        if k[0] == "bang":
            dau = "".join(f"<th>{escape(x)}</th>" for x in k[1])
            dong = "".join("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in d) + "</tr>" for d in k[2])
            than.append(f"<table><tr>{dau}</tr>{dong}</table>")
        elif k[0] == "ds":
            than.append("<ul>" + "".join(f"<li>{escape(x)}</li>" for x in k[1]) + "</ul>")
        elif k[0] == "viec":
            # Ba dòng đầu (tiền, hỏi ai, câu hỏi) là thứ người đọc cần trong một phút; hai dòng sau là lý do.
            muc = "".join(f"<dt>{escape(n)}</dt><dd{' class=chinh' if i < 3 else ''}>{escape(c)}</dd>" for i, (n, c) in enumerate(k[3]))
            than.append(f'<div class="viec"><h3>Việc {k[1]}. {escape(k[2])}</h3><dl>{muc}</dl></div>')
        elif k[0] in ("nho", "chep"):
            than.append(f'<div class="{k[0]}">{escape(k[1])}</div>')
        else:
            than.append(f"<{k[0]}>{escape(k[1])}</{k[0]}>")
    return (
        '<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Báo cáo khám sổ</title>'
        f"<style>{_KIEU}</style></head><body>" + "".join(than) + "</body></html>"
    )


def _ra_docx(khoi: list[_Khoi]) -> bytes:
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:  # pragma: no cover - phụ thuộc tuỳ chọn
        raise RuntimeError("Cần python-docx để dựng báo cáo") from exc

    def sach(s: str) -> str:
        return _KY_TU_XML_CAM.sub("", s)

    doc = Document()
    kieu = doc.styles["Normal"]
    kieu.font.name, kieu.font.size = "Times New Roman", Pt(12)
    for k in khoi:
        if k[0] == "bang":
            t = doc.add_table(rows=1, cols=len(k[1]))
            t.style = "Table Grid"
            for o, chu in zip(t.rows[0].cells, k[1]):
                o.text = chu
                o.paragraphs[0].runs[0].bold = True
            for d in k[2]:
                for o, chu in zip(t.add_row().cells, d):
                    o.text = sach(chu)
        elif k[0] == "ds":
            for x in k[1]:
                doc.add_paragraph(sach(x), style="List Bullet")
        elif k[0] == "viec":
            doc.add_heading(sach(f"Việc {k[1]}. {k[2]}"), level=2)
            for n, c in k[3]:
                p = doc.add_paragraph()
                p.add_run(f"{n}: ").bold = True
                p.add_run(sach(c))
        elif k[0] in ("p", "nho", "chep"):
            doc.add_paragraph(sach(k[1]))
        else:
            doc.add_heading(sach(k[1]), level=int(k[0][1]) - 1)
    ra = BytesIO()
    doc.save(ra)
    return ra.getvalue()
