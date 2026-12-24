"""
src/core/bao_cao_kham_so.py — gộp các phép soát sổ thành MỘT báo cáo đọc được (HTML và Word).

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
from typing import Any, Optional

from src.core import inventory as inv
from src.core import period_diff as pdiff
from src.core import receivables as rcv
from src.core import vat_catalog as vc
from src.core.bieu_mau import _KY_TU_XML_CAM, _luong, _tien
from src.core.findings import MUC_DO
from src.core.inventory_import import ParseResult
from src.core.partner_import import KhoanNo, Partner

TOI_DA_PHAT_HIEN = 200      # mỗi phần; phần dư được nói ra trong báo cáo, không cắt im lặng
CHUA_BIET = "chưa biết"
CHUA_CHAC = " (chưa chắc, xem mục Chưa kiểm được)"
_Khoi = tuple[Any, ...]     # ("h1"|"h2"|"h3"|"p", chữ) hoặc ("bang", tiêu_đề, dòng)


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
        return "; ".join(f"{str(k).replace('_', ' ')}: {_gia_tri(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return ", ".join(_gia_tri(x) for x in v) or "không có"
    return str(v)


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
    khach_hang: Optional[list[Partner]] = None,
    nha_cung_cap: Optional[list[Partner]] = None,
    hang_hoa: Optional[list[vc.SanPham]] = None,
    hoa_don_no: Optional[list[KhoanNo]] = None,
    chua_kiem_them: Optional[list[str]] = None,
) -> dict[str, Any]:
    """`ValueError` khi không có phần dữ liệu nào, hoặc đưa bản cũ mà không đưa bản mới."""
    co_kho = ton_kho is not None and bool(ton_kho.lines)
    khach, ncc, hang = list(khach_hang or []), list(nha_cung_cap or []), list(hang_hoa or [])
    if ton_kho_truoc is not None and not co_kho:
        raise ValueError("có bảng tồn kho bản trước mà không có bản sau để so")
    no = list(hoa_don_no or [])
    if not (co_kho or khach or ncc or hang or no):
        raise ValueError("không có dữ liệu nào để lập báo cáo")

    chua_kiem = list(chua_kiem_them or [])
    cac_phan: list[tuple[str, list[dict[str, Any]]]] = []
    dong_dau: list[str] = []
    tom_tat: dict[str, Any] = {
        "ton_kho_cuoi_ky": None, "tien_dong_trong_kho": None,
        "phai_thu": None, "phai_tra": None, "no_qua_han": None, "tien_dang_ket": None,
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
        if am:
            chua_kiem.append(f"Sổ kho: {am} dòng ghi giá trị âm; tổng tồn đã gồm các số âm đó, tiền đọng thì không.")
        dong_dau.append(
            f"Kho: {ton_kho.warehouse or CHUA_BIET}. Kỳ: {ton_kho.period_start or CHUA_BIET} đến {ton_kho.period_end or CHUA_BIET}. "
            f"{len(ton_kho.lines)} dòng hàng.")
        if dong_kho["hong"]:
            chua_kiem.append(f"Sổ kho: {dong_kho['hong']} dòng trong tệp không tự cân nên máy dừng các phép soát khác của mã đó. Xuất lại tệp rồi soát lại.")
        if dong_kho["phan"]["dead_stock"] is None:
            chua_kiem.append(f"Hàng không xuất: kỳ dài {dong_kho['so_ngay']} ngày, cần ít nhất {inv._DEAD_MIN_DAYS} ngày.")
        if dong_kho["phan"]["slow_moving"] is None:
            chua_kiem.append("Hàng bán chậm: không đọc được độ dài kỳ.")
        if ton_kho_truoc is not None and not ton_kho_truoc.lines:
            # So với bản rỗng thì mọi mã có tồn đầu đều thành "mới thêm sau": một lời buộc tội sai.
            chua_kiem.append("Chứng từ bị sửa lùi ngày: bản xuất cũ không có dòng hàng nào.")
        elif ton_kho_truoc is not None:
            ss = pdiff.doi_chieu_hai_lan_xuat(ton_kho_truoc, ton_kho)
            if ss["warnings"]:
                chua_kiem += [f"So hai bản xuất: {w}" for w in ss["warnings"]]
            else:
                cac_phan.append(("Chứng từ bị sửa sau khi đã xuất báo cáo", ss["findings"]))
        else:
            chua_kiem.append("Chứng từ bị sửa lùi ngày: cần thêm một bản xuất cũ hơn của cùng kỳ.")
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
            chua_kiem.append("Công nợ: chưa quy khoản phải thu ra số ngày bán (cần giá vốn của mọi kho trong kỳ).")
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

    ket = ("tien_dong_trong_kho", "no_qua_han")
    biet = [tom_tat[k] for k in ket if tom_tat[k] is not None]
    du = len(biet) == len(ket) and not any(k in mot_phan for k in ket)
    if biet and (du or any(biet)):       # 0 từ một nửa dữ liệu là "chưa biết", không phải "không kẹt đồng nào"
        tom_tat["tien_dang_ket"] = sum(biet)
        if not du:
            mot_phan.append("tien_dang_ket")

    tat_ca = [f for _, fs in cac_phan for f in fs]
    tom_tat["so_phat_hien"] = {m: sum(1 for f in tat_ca if f["severity"] == m) for m in MUC_DO}

    khoi: list[_Khoi] = [("h1", "Báo cáo khám sổ")]
    khoi.append(("p", f"{ten_cong_ty.strip() or 'Đơn vị: ' + CHUA_BIET}. Lập ngày {ngay.strftime('%d/%m/%Y')}."))
    khoi += [("p", x) for x in dong_dau]
    khoi.append(("p", "Máy lập từ chính các bảng được gửi lên. Quy tắc kiểm chưa được kế toán nào duyệt: "
                      "mỗi phát hiện là chỗ cần mở sổ chi tiết đối chiếu, chưa phải kết luận sổ sai."))
    khoi.append(("h2", "Tóm tắt"))
    dem = tom_tat["so_phat_hien"]
    def so(khoa: str) -> str:
        return _dong(tom_tat[khoa]) + (CHUA_CHAC if khoa in mot_phan else "")

    khoi.append(("bang", ["Mục", "Giá trị"], [
        ["Số phát hiện (cao / trung bình / thấp)", " / ".join(str(dem[m]) for m in MUC_DO)],
        ["Tiền đang kẹt (hàng đọng cộng nợ quá hạn)", so("tien_dang_ket")],
        ["Giá trị tồn kho cuối kỳ", so("ton_kho_cuoi_ky")],
        ["Tiền đọng ở hàng không xuất và bán chậm", so("tien_dong_trong_kho")],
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

    for ten, fs in cac_phan:
        khoi.append(("h2", ten))
        _phat_hien(khoi, fs)

    khoi.append(("h2", "Chưa kiểm được"))
    khoi += [("p", f"• {x}") for x in chua_kiem]

    return {
        "tom_tat": tom_tat,
        "chua_kiem": chua_kiem,
        "html": _ra_html(khoi),
        "noi_dung": _ra_docx(khoi),
        "ten_tep": f"kham_so_{ngay.isoformat()}",
    }


def _ra_html(khoi: list[_Khoi]) -> str:
    """Một trang tự đứng: không tải gì từ ngoài, mọi chữ đến từ tệp khách đều được escape."""
    than: list[str] = []
    for k in khoi:
        if k[0] == "bang":
            dau = "".join(f"<th>{escape(x)}</th>" for x in k[1])
            dong = "".join("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in d) + "</tr>" for d in k[2])
            than.append(f"<table><tr>{dau}</tr>{dong}</table>")
        else:
            than.append(f"<{k[0]}>{escape(k[1])}</{k[0]}>")
    return (
        '<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Báo cáo khám sổ</title>'
        "<style>body{font-family:serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.45}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #999;padding:.3rem .5rem;text-align:left;vertical-align:top}"
        "h3{margin-bottom:.2rem}p{margin:.25rem 0}</style></head><body>" + "".join(than) + "</body></html>"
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
        elif k[0] == "p":
            doc.add_paragraph(sach(k[1]))
        else:
            doc.add_heading(sach(k[1]), level=int(k[0][1]) - 1)
    ra = BytesIO()
    doc.save(ra)
    return ra.getvalue()
