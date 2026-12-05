"""
src/core/bieu_mau.py — dựng biểu mẫu Word (.docx) từ dữ liệu bán hàng: báo giá, đề nghị thanh toán, biên bản giao nhận, đối chiếu công nợ.

NGUYÊN TẮC
    - Tổng, còn lại và số tiền bằng chữ do mã tính (R1). Tổng người gọi gửi mà khác tổng các dòng thì TỪ CHỐI dựng.
    - Thiếu thông tin thì in "[CHƯA CÓ: ...]" tô vàng và liệt kê trong kết quả; không để trống, không đoán.
    - Mẫu nằm trong mã, không nhận mẫu hay chuỗi định dạng từ người dùng (không có máy chạy mẫu nào để chèn lệnh vào).
    - Đây là MẪU THAM KHẢO, chưa được kế toán hay luật sư duyệt; không có mẫu hợp đồng.

R2: chỉ dựng trong bộ nhớ, không ghi đĩa, không gọi mạng.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Optional

MAU = {
    "bao_gia": "Báo giá",
    "de_nghi_thanh_toan": "Đề nghị thanh toán",
    "bien_ban_giao_nhan": "Biên bản giao nhận",
    "doi_chieu_cong_no": "Biên bản đối chiếu công nợ",
}
TOI_DA_DONG = 500
TOI_DA_GHI_CHU = 5      # mỗi ghi chú in nguyên văn dưới bảng, trên chỗ ký
_KY_TU_XML_CAM = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")
_CHU = ("không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín")


# ---------------------------------------------------------------------------
# Số tiền bằng chữ
# ---------------------------------------------------------------------------
def _doc_nhom(n: int, du: bool) -> list[str]:
    """0..999. `du`: nhóm đứng sau một nhóm lớn hơn thì đọc đủ hàng trăm ("không trăm linh năm")."""
    tram, chuc, don_vi = n // 100, n // 10 % 10, n % 10
    ra = [_CHU[tram], "trăm"] if tram or du else []
    if chuc == 0:
        if don_vi:
            ra += (["linh"] if ra else []) + [_CHU[don_vi]]
    elif chuc == 1:
        ra.append("mười")
        if don_vi:
            ra.append("lăm" if don_vi == 5 else _CHU[don_vi])
    else:
        ra += [_CHU[chuc], "mươi"]
        if don_vi:
            ra.append({1: "mốt", 5: "lăm"}.get(don_vi, _CHU[don_vi]))
    return ra


def _doc_so(n: int, du: bool) -> list[str]:
    if n >= 10**9:
        cao, thap = divmod(n, 10**9)
        return _doc_so(cao, du) + ["tỷ"] + (_doc_so(thap, True) if thap else [])
    ra: list[str] = []
    for he_so, ten in ((10**6, "triệu"), (10**3, "nghìn"), (1, "")):
        nhom = n // he_so % 1000
        if nhom:
            ra += _doc_nhom(nhom, du or bool(ra)) + ([ten] if ten else [])
    return ra


def tien_bang_chu(so_tien: int) -> str:
    """12_345_000 -> "Mười hai triệu ba trăm bốn mươi lăm nghìn đồng". Số âm là lỗi."""
    if isinstance(so_tien, bool) or not isinstance(so_tien, int) or so_tien < 0 or so_tien >= 10**18:
        raise ValueError("số tiền phải là số nguyên không âm")
    chu = " ".join(_doc_so(so_tien, False)) if so_tien else "không"
    return chu[0].upper() + chu[1:] + " đồng"


# ---------------------------------------------------------------------------
# Dựng tệp
# ---------------------------------------------------------------------------
@dataclass
class _Tai:
    """Một tài liệu đang dựng, kèm danh sách chỗ còn thiếu."""

    doc: Any
    thieu: list[str] = field(default_factory=list)

    def gia_tri(self, v: Any, ten: str) -> tuple[str, bool]:
        chu = _KY_TU_XML_CAM.sub("", "" if v is None else str(v)).strip()
        if chu:
            return chu, False
        if ten not in self.thieu:
            self.thieu.append(ten)
        return f"[CHƯA CÓ: {ten}]", True

    def doan(self, *phan: Any, dam: bool = False, giua: bool = False, nghieng: bool = False) -> Any:
        """Mỗi phần là chuỗi cố định, hoặc cặp (giá trị, tên trường) được tô vàng khi thiếu."""
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX

        p = self.doc.add_paragraph()
        if giua:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for x in phan:
            chu, thieu = self.gia_tri(*x) if isinstance(x, tuple) else (x, False)
            r = p.add_run(chu)
            r.bold, r.italic = dam, nghieng
            if thieu:
                r.font.highlight_color = WD_COLOR_INDEX.YELLOW
        return p

    def bang(self, tieu_de: list[str], dong: list[list[str]], cuoi: Optional[list[tuple[str, str]]] = None) -> None:
        t = self.doc.add_table(rows=1, cols=len(tieu_de))
        t.style = "Table Grid"
        for o, chu in zip(t.rows[0].cells, tieu_de):
            o.text = chu
            o.paragraphs[0].runs[0].bold = True
        for d in dong:
            for o, chu in zip(t.add_row().cells, d):
                o.text = _KY_TU_XML_CAM.sub("", chu)
        for nhan, gia in cuoi or []:
            o = t.add_row().cells
            gop = o[0].merge(o[-2])
            gop.text = nhan
            o[-1].text = gia
            o[-1].paragraphs[0].runs[0].bold = True

    def chu_ky(self, trai: str, phai: str) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        self.doc.add_paragraph()
        t = self.doc.add_table(rows=2, cols=2)
        for o, chu, dam in ((t.rows[0].cells[0], trai, True), (t.rows[0].cells[1], phai, True),
                            (t.rows[1].cells[0], "(Ký, ghi rõ họ tên)", False), (t.rows[1].cells[1], "(Ký, ghi rõ họ tên)", False)):
            o.text = chu
            o.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            o.paragraphs[0].runs[0].bold = dam


def _tien(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _luong(x: float) -> str:
    return f"{x:,.3f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",").replace(" ", ".")


def _ngay(d: Optional[dt.date]) -> str:
    return d.strftime("%d/%m/%Y") if d else ""


def _quoc_hieu(t: _Tai) -> None:
    t.doan("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", dam=True, giua=True)
    t.doan("Độc lập - Tự do - Hạnh phúc", dam=True, giua=True)


def _ben(t: _Tai, nhan: str, b: dict[str, Any], ten_goi: str) -> None:
    t.doan(f"{nhan}: ", (b.get("ten"), f"tên {ten_goi}"), dam=True)
    t.doan("Địa chỉ: ", (b.get("dia_chi"), f"địa chỉ {ten_goi}"))
    t.doan("Mã số thuế: ", (b.get("ma_so_thue"), f"mã số thuế {ten_goi}"))
    if b.get("dien_thoai"):
        t.doan("Điện thoại: ", (b.get("dien_thoai"), "điện thoại"))


def _dong_hang(dong: list[dict[str, Any]]) -> tuple[list[list[str]], int, list[str]]:
    hang, tong, canh_bao = [], 0, []
    for i, d in enumerate(dong, 1):
        thanh_tien, so_luong, don_gia = d["thanh_tien"], d["so_luong"], d["don_gia"]
        if abs(so_luong * don_gia - thanh_tien) > 1:
            canh_bao.append(f"Dòng {i}: thành tiền khác số lượng × đơn giá (có thể là chiết khấu; kiểm trước khi gửi).")
        tong += thanh_tien
        hang.append([str(i), d["ten"], d.get("don_vi") or "", _luong(so_luong), _tien(don_gia), _tien(thanh_tien)])
    return hang, tong, canh_bao


def dung_bieu_mau(mau: str, du_lieu: dict[str, Any]) -> dict[str, Any]:
    """`ValueError` khi mẫu lạ, thiếu dòng, tổng không khớp hay đã thu vượt tổng."""
    if mau not in MAU:
        raise ValueError(f"mẫu lạ: {mau}")
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:  # pragma: no cover - phụ thuộc tuỳ chọn
        raise RuntimeError("Cần python-docx để dựng biểu mẫu") from exc

    doc = Document()
    kieu = doc.styles["Normal"]
    kieu.font.name, kieu.font.size = "Times New Roman", Pt(12)
    t = _Tai(doc)
    ben_lap, doi_tac = du_lieu.get("ben_lap") or {}, du_lieu.get("doi_tac") or {}
    ngay: dt.date = du_lieu["ngay"]
    canh_bao: list[str] = []
    tong = con_lai = None

    if mau != "bao_gia":
        _quoc_hieu(t)
    t.doan(MAU[mau].upper(), dam=True, giua=True)
    t.doan("Số: ", (du_lieu.get("so"), "số văn bản"), "    Ngày ", _ngay(ngay), giua=True)
    if du_lieu.get("cong_trinh"):
        t.doan("Công trình: ", (du_lieu.get("cong_trinh"), "công trình"), giua=True)
    _ben(t, "Bên bán" if mau != "de_nghi_thanh_toan" else "Đơn vị đề nghị", ben_lap, "bên lập")
    _ben(t, "Bên mua" if mau != "de_nghi_thanh_toan" else "Kính gửi", doi_tac, "đối tác")

    if mau == "doi_chieu_cong_no":
        hoa_don = du_lieu.get("hoa_don") or []
        if not hoa_don or len(hoa_don) > TOI_DA_DONG:
            raise ValueError("cần từ 1 đến 500 hoá đơn để đối chiếu")
        hang, con_lai = [], 0
        for i, h in enumerate(hoa_don, 1):
            if h["da_thu"] > h["tong"]:
                raise ValueError(f"hoá đơn thứ {i}: đã thu nhiều hơn tổng")
            con = h["tong"] - h["da_thu"]
            con_lai += con
            hang.append([str(i), h.get("so") or "", _ngay(h.get("ngay")), _tien(h["tong"]), _tien(h["da_thu"]), _tien(con)])
        t.doan(f"Số liệu đến hết ngày {_ngay(ngay)} (đồng):")
        # Chỉ là tổng của các hoá đơn LIỆT KÊ: nợ đầu kỳ và hoá đơn không có trong bảng thì người gọi nói ở `ghi_chu`, không nằm trong con số này.
        t.bang(["STT", "Hoá đơn", "Ngày", "Giá trị", "Đã thanh toán", "Còn lại"], hang, [("Tổng còn lại của các hoá đơn trên", _tien(con_lai))])
        t.doan("Bằng chữ: ", tien_bang_chu(con_lai), nghieng=True)
        t.doan("Đề nghị quý đơn vị đối chiếu và xác nhận. Chênh lệch (nếu có) ghi rõ dưới đây: ..............................")
    else:
        dong = du_lieu.get("dong") or []
        if not dong or len(dong) > TOI_DA_DONG:
            raise ValueError("cần từ 1 đến 500 dòng hàng")
        hang, tong, canh_bao = _dong_hang(dong)
        if du_lieu.get("tong") is not None and du_lieu["tong"] != tong:
            raise ValueError(f"tổng gửi kèm ({_tien(du_lieu['tong'])}) khác tổng các dòng ({_tien(tong)})")
        if mau == "bien_ban_giao_nhan":
            t.doan("Địa điểm giao: ", (du_lieu.get("dia_diem"), "địa điểm giao"))
            t.bang(["STT", "Tên hàng", "Đơn vị", "Số lượng"], [h[:4] for h in hang])
            t.doan("Bên nhận đã kiểm đủ số lượng, đúng chủng loại. Ghi chú: ..............................")
        else:
            da_thu = du_lieu.get("da_thu") or 0
            if da_thu > tong:
                raise ValueError("số đã thu nhiều hơn tổng")
            cuoi = [("Tổng cộng", _tien(tong))]
            if mau == "de_nghi_thanh_toan":
                con_lai = tong - da_thu
                cuoi += [("Đã thanh toán", _tien(da_thu)), ("Đề nghị thanh toán", _tien(con_lai))]
            t.bang(["STT", "Tên hàng", "Đơn vị", "Số lượng", "Đơn giá", "Thành tiền"], hang, cuoi)
            t.doan("Bằng chữ: ", tien_bang_chu(con_lai if con_lai is not None else tong), nghieng=True)
            t.doan("Thuế GTGT: ", (du_lieu.get("thue_ghi_chu"), "giá đã gồm hay chưa gồm thuế GTGT"))
        if mau == "bao_gia":
            t.doan("Báo giá có hiệu lực đến hết ngày ", (_ngay(du_lieu.get("hieu_luc_den")), "ngày hết hiệu lực"), ".")
        if mau == "de_nghi_thanh_toan":
            t.doan("Hạn thanh toán: ", (_ngay(du_lieu.get("han_thanh_toan")), "hạn thanh toán"))
            t.doan("Tài khoản nhận: ", (ben_lap.get("tai_khoan"), "số tài khoản"), " tại ", (ben_lap.get("ngan_hang"), "ngân hàng"))

    ghi_chu = [_KY_TU_XML_CAM.sub("", str(x)).strip() for x in (du_lieu.get("ghi_chu") or [])]
    ghi_chu = [x for x in ghi_chu if x]
    if len(ghi_chu) > TOI_DA_GHI_CHU:
        raise ValueError(f"tối đa {TOI_DA_GHI_CHU} ghi chú")
    for x in ghi_chu:
        t.doan("Lưu ý: ", x, dam=True)
    canh_bao += ghi_chu
    t.chu_ky(*{"bao_gia": ("KHÁCH HÀNG", "NGƯỜI BÁO GIÁ"), "de_nghi_thanh_toan": ("KẾ TOÁN", "THỦ TRƯỞNG ĐƠN VỊ"),
               "bien_ban_giao_nhan": ("BÊN GIAO", "BÊN NHẬN"), "doi_chieu_cong_no": ("ĐẠI DIỆN BÊN BÁN", "ĐẠI DIỆN BÊN MUA")}[mau])
    ra = BytesIO()
    doc.save(ra)
    return {
        "ok": True, "mau": mau, "ten_tep": f"{mau}_{ngay.isoformat()}.docx", "noi_dung": ra.getvalue(), "thieu": t.thieu,
        "canh_bao": canh_bao, "tong": tong, "con_lai": con_lai,
        "luu_y": ["Mẫu tham khảo, chưa được kế toán hay luật sư duyệt: đọc lại trước khi gửi."],
    }
