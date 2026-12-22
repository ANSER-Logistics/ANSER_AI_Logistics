"""
Sinh bộ PDF hoá đơn HƯ CẤU và đáp án cho `tests/unit/core/test_hoa_don_pdf.py`. Kết quả đã commit sẵn: chỉ chạy lại khi đổi bộ ca.

    pip install fpdf2==2.9.0 pypdf==6.21.4
    python tests/fixtures/hoa_don_pdf/tao_pdf.py

fpdf2 KHÔNG nằm trong requirements của service hay của test. Ba bố cục đều do chúng ta tự dựng, CHƯA đối chiếu với hoá đơn PDF thật
của khách pilot: bộ này kiểm rằng bộ đọc không đọc sai, không chứng minh nó đọc được mọi mẫu của các phần mềm hoá đơn.

Đáp án ghi đúng những gì IN trên tờ giấy (kể cả số cố ý in sai), không phải số "đúng ra phải thế".
"""

from __future__ import annotations

import datetime as dt
import json
from io import BytesIO
from pathlib import Path
from typing import Any

GOC = Path(__file__).resolve().parent
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_DAM = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

CTY = {"ten": "CÔNG TY TNHH THƯƠNG MẠI VÀ VẬN TẢI MẪU", "mst": "0991234566", "dia_chi": "2 đường Hư Cấu, TP. Mẫu"}
NCC = {"ten": "Công ty TNHH Dầu nhớt Mẫu Phương Nam", "mst": "0990010316", "dia_chi": "Số 1 đường Hư Cấu, phường Mẫu, TP. Hồ Chí Minh"}
KH = {"ten": "Công ty TNHH Vận tải Mẫu Đại Phát", "mst": "0990002918", "dia_chi": "3 đường Hư Cấu, TP. Mẫu"}


def vn(v: float | int) -> str:
    """Số in kiểu Việt: chấm ngăn nghìn, phẩy thập phân."""
    nguyen, _, le = f"{v:.2f}".partition(".")
    le = le.rstrip("0")
    am = nguyen.startswith("-")
    n = f"{abs(int(nguyen)):,}".replace(",", ".")
    return ("-" if am else "") + n + ("," + le if le else "")


def hang(ten: str, dv: str, sl: float, gia: int, *, ma: str = "", suat: str = "8%", in_tien: int | None = None,
         khuyen_mai: bool = False, trong: tuple[str, ...] = ()) -> dict[str, Any]:
    tien = int(round(sl * gia))
    return {"ten": ten, "dv": dv, "sl": sl, "gia": gia, "ma": ma, "suat": suat, "tien": tien if in_tien is None else in_tien,
            "khuyen_mai": khuyen_mai, "trong": trong}


DAU = hang("Dầu động cơ Diesel CF-4 15W40 phuy 200L", "phuy", 5, 4_300_000, ma="PN-CF4")
THUY_LUC = hang("Dầu thủy lực AW46 can 18L", "can", 20, 305_000, ma="PN-TL46")
PHANH = hang("Dầu phanh DOT4 chai 1L", "chai", 24, 85_000, ma="PN-DOT4")
PHEU = hang("Phễu rót dầu nhớt (hàng khuyến mại)", "Cái", 2, 0, ma="PN-PHEU", khuyen_mai=True)
MO = hang("Mỡ bôi trơn chịu nhiệt 2,5 kg", "hộp", 1.5, 240_000, ma="PN-MO2")


def suat_so(s: str) -> int:
    return 0 if s in ("KCT", "KKKNT") else int(s.rstrip("%"))


def tong_hop(dong: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bảng theo thuế suất, theo thứ tự xuất hiện."""
    muc: dict[str, int] = {}
    for d in dong:
        if d["khuyen_mai"]:
            continue
        muc[d["suat"]] = muc.get(d["suat"], 0) + d["tien"]
    return [{"suat": s, "tien": t, "thue": t * suat_so(s) // 100} for s, t in muc.items()]


class Ca:
    def __init__(self, ten: str, bo_cuc: int, dong: list[dict[str, Any]], *, ban: dict[str, str] = NCC, mua: dict[str, str] = CTY,
                 lech_thue: int = 0, lech_truoc: int = 0, lech_tong: int = 0, lech_bang: int = 0, lien_quan: str = "",
                 tien_te: str = "VND", phat_hien: tuple[str, ...] = (), doc_du: bool = True, so: int = 123) -> None:
        self.ten, self.bo_cuc, self.dong, self.ban, self.mua = ten, bo_cuc, dong, ban, mua
        self.bang = tong_hop(dong)
        self.chua_thue = sum(b["tien"] for b in self.bang) + lech_truoc
        self.thue = sum(b["thue"] for b in self.bang) + lech_thue
        self.thanh_toan = sum(b["tien"] for b in self.bang) + sum(b["thue"] for b in self.bang) + lech_tong
        self.lech_bang = lech_bang
        self.lien_quan, self.tien_te, self.phat_hien, self.doc_du, self.so = lien_quan, tien_te, phat_hien, doc_du, so

    def dap_an(self) -> dict[str, Any]:
        def dong_da(i: int, d: dict[str, Any]) -> dict[str, Any]:
            trong = d["trong"]
            return {"stt": str(i), "ten": d["ten"], "ma": d["ma"] if self.bo_cuc == 2 else "", "don_vi": d["dv"],
                    "so_luong": None if "sl" in trong else d["sl"], "don_gia": None if "gia" in trong else d["gia"],
                    "thanh_tien": None if "tien" in trong else d["tien"], "thue_suat": d["suat"]}

        hang_tinh = [d for d in self.dong if not d["khuyen_mai"]]
        suat_khac = sorted({d["suat"] for d in hang_tinh})
        return {
            "bo_cuc": self.bo_cuc, "doc_du": self.doc_du, "phat_hien": list(self.phat_hien),
            "hd": {
                "mau_so": "1", "ky_hieu": {1: "C26TMA", 2: "C26TNB", 3: "C26TAB"}[self.bo_cuc], "so": f"{self.so:08d}",
                "ngay_lap": "2026-11-20", "tien_te": self.tien_te,
                "ben_ban": {"ten": self.ban["ten"], "ma_so_thue": self.ban["mst"], "dia_chi": self.ban["dia_chi"]},
                "ben_mua": {"ten": self.mua["ten"], "ma_so_thue": self.mua["mst"], "dia_chi": self.mua["dia_chi"]},
                "dong": [dong_da(i, d) for i, d in enumerate(self.dong, 1)],
                "tong_chua_thue": self.chua_thue, "tong_thue": self.thue, "tong_thanh_toan": self.thanh_toan,
                "lien_quan": self.lien_quan or None, "co_ma_co_quan_thue": True,
                "thue_suat_duy_nhat": suat_khac[0] if len(suat_khac) == 1 else None,
            },
        }


# ---------------------------------------------------------------------------
# Vẽ
# ---------------------------------------------------------------------------
def _pdf() -> Any:
    from fpdf import FPDF

    p = FPDF()
    p.set_creation_date(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    p.set_auto_page_break(False)
    p.add_font("d", "", FONT)
    p.add_font("d", "B", FONT_DAM)
    return p


def _dong_chu(p: Any, chu: str, co: float = 8, kieu: str = "", canh: str = "L", cao: float = 5) -> None:
    p.set_font("d", kieu, co)
    p.cell(0, cao, chu, new_x="LMARGIN", new_y="NEXT", align=canh)


def _xuong_dong(p: Any, chu: str, rong: float) -> list[str]:
    """Cắt tên dài thành nhiều dòng vừa bề rộng cột (tại dấu cách)."""
    ra = [""]
    for tu in chu.split():
        thu = f"{ra[-1]} {tu}".strip()
        if p.get_string_width(thu) > rong - 2 and ra[-1]:
            ra.append(tu)
        else:
            ra[-1] = thu
    return ra


def _hang_bang(p: Any, rong: list[float], o: list[str], canh: list[str], cot_ten: int, *, vien: int, giua: bool, cao: float = 6) -> None:
    """Một dòng bảng; tên dài xuống nhiều dòng, các ô khác canh giữa (`giua`) hoặc canh trên."""
    ten = _xuong_dong(p, o[cot_ten], rong[cot_ten])
    x0, y0 = p.get_x(), p.get_y()
    nhieu = len(ten) > 1
    tong_cao = 4 * len(ten) + 1.0 if nhieu else cao
    for i, (w, v) in enumerate(zip(rong, o)):
        x = x0 + sum(rong[:i])
        if vien:
            p.rect(x, y0, w, tong_cao)
        if i == cot_ten:
            for k, phan in enumerate(ten):
                p.set_xy(x, y0 + (0.5 + 4 * k if nhieu else 0))
                p.cell(w, 4 if nhieu else cao, phan, align=canh[i])
        else:
            p.set_xy(x, y0 + ((tong_cao - 4) / 2 if giua and nhieu else (0.5 if nhieu else 0)))
            p.cell(w, 4 if nhieu else cao, v, align=canh[i])
    p.set_xy(x0, y0 + tong_cao)


def _o_hang(ca: Ca, i: int, d: dict[str, Any], cot: list[str]) -> list[str]:
    trong = d["trong"]
    gt = {"stt": str(i), "ma": d["ma"], "ten": d["ten"], "dv": d["dv"],
          "sl": "" if "sl" in trong else vn(d["sl"]), "gia": "" if "gia" in trong else vn(d["gia"]),
          "tien": "" if "tien" in trong else vn(d["tien"]), "suat": d["suat"],
          "thue": vn(d["tien"] * suat_so(d["suat"]) // 100)}
    return [gt[c] for c in cot]


def bo_cuc_1(ca: Ca) -> bytes:
    """Song ngữ, có viền, một thuế suất chung."""
    p = _pdf()
    p.add_page()
    _dong_chu(p, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", 13, "B", "C")
    _dong_chu(p, "(VAT INVOICE)", 8, "", "C")
    _dong_chu(p, "Ngày (date) 20 tháng (month) 11 năm (year) 2026", 8, "", "C")
    _dong_chu(p, f"Ký hiệu (Serial No.): 1C26TMA          Số (No.): {ca.so:08d}", 8, "", "R")
    _dong_chu(p, "Mã của cơ quan thuế: 00A1B2C3D4E5F6A7B8C9D0E1F2A3B4C5")
    _dong_chu(p, f"Đơn vị bán hàng (Seller): {ca.ban['ten']}")
    _dong_chu(p, f"Mã số thuế (Tax code): {ca.ban['mst']}")
    _dong_chu(p, f"Địa chỉ (Address): {ca.ban['dia_chi']}")
    _dong_chu(p, "Họ tên người mua hàng (Buyer): Nguyễn Văn Mẫu")
    _dong_chu(p, f"Tên đơn vị (Company name): {ca.mua['ten']}")
    _dong_chu(p, f"Mã số thuế (Tax code): {ca.mua['mst']}")
    _dong_chu(p, f"Địa chỉ (Address): {ca.mua['dia_chi']}")
    _dong_chu(p, "Hình thức thanh toán (Payment method): TM/CK")
    if ca.lien_quan:
        _dong_chu(p, f"Hóa đơn {ca.lien_quan} cho hóa đơn ký hiệu 1C26TMA số 99 ngày 01/11/2026", 8, "B")
    rong = [10.0, 72, 15, 20, 28, 35]
    cot = ["stt", "ten", "dv", "sl", "gia", "tien"]
    canh = ["C", "L", "C", "R", "R", "R"]
    p.set_font("d", "B", 8)
    for w, t in zip(rong, ["STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền"]):
        p.cell(w, 5, t, border=1, align="C")
    p.ln()
    p.set_font("d", "", 7)
    for w, t in zip(rong, ["(No.)", "(Description)", "(Unit)", "(Quantity)", "(Unit price)", "(Amount)"]):
        p.cell(w, 4, t, border=1, align="C")
    p.ln()
    p.set_font("d", "", 8)
    for w, t in zip(rong, ["1", "2", "3", "4", "5", "6=4x5"]):
        p.cell(w, 5, t, border=1, align="C")
    p.ln()
    for i, d in enumerate(ca.dong, 1):
        _hang_bang(p, rong, _o_hang(ca, i, d, cot), canh, 1, vien=1, giua=True)
    _dong_chu(p, f"Cộng tiền hàng (Total amount): {vn(ca.chua_thue)}", canh="R")
    suat = ca.bang[0]["suat"]
    _dong_chu(p, f"Thuế suất GTGT (VAT rate): {suat}      Tiền thuế GTGT (VAT amount): {vn(ca.thue)}")
    _dong_chu(p, f"Tổng cộng tiền thanh toán (Total payment): {vn(ca.thanh_toan)}", canh="R")
    _dong_chu(p, "Số tiền viết bằng chữ (Amount in words): Một số tiền hư cấu đồng")
    _dong_chu(p, "Người mua hàng (Buyer)                                       Người bán hàng (Seller)")
    _dong_chu(p, "Chứng từ hư cấu dùng để chạy thử. Đơn vị cung cấp dịch vụ hóa đơn: Công ty Mẫu, MST: 0100000000", 6)
    return bytes(p.output())


def bo_cuc_2(ca: Ca) -> bytes:
    """Chỉ tiếng Việt, không viền, có mã hàng, thuế suất theo dòng và bảng tổng hợp; tên công ty bán không có nhãn."""
    p = _pdf()
    p.add_page()
    _dong_chu(p, ca.ban["ten"], 10, "B")
    _dong_chu(p, f"Mã số thuế: {ca.ban['mst']}")
    _dong_chu(p, f"Địa chỉ: {ca.ban['dia_chi']}")
    _dong_chu(p, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", 13, "B", "C")
    _dong_chu(p, "Ngày 20 tháng 11 năm 2026", 8, "", "C")
    _dong_chu(p, f"Ký hiệu: 1C26TNB          Số: {ca.so:08d}", 8, "", "C")
    _dong_chu(p, "Mã CQT: A1B2C3D4E5F6A7B8C9D0", 7, "", "C")
    _dong_chu(p, "Họ tên người mua hàng: Trần Thị Mẫu")
    _dong_chu(p, f"Tên đơn vị: {ca.mua['ten']}")
    _dong_chu(p, f"Mã số thuế: {ca.mua['mst']}")
    _dong_chu(p, f"Địa chỉ: {ca.mua['dia_chi']}")
    if ca.lien_quan:
        _dong_chu(p, f"Hóa đơn {ca.lien_quan} cho hóa đơn ký hiệu 1C26TNB số 99", 8, "B")
    rong = [8.0, 17, 52, 12, 16, 22, 25, 14, 24]
    cot = ["stt", "ma", "ten", "dv", "sl", "gia", "tien", "suat", "thue"]
    canh = ["C", "L", "L", "C", "R", "R", "R", "C", "R"]
    p.set_font("d", "B", 7)
    for w, t in zip(rong, ["STT", "Mã hàng", "Tên hàng hóa", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền", "Thuế suất", "Tiền thuế"]):
        p.cell(w, 6, t, align="C")
    p.ln()
    p.set_font("d", "", 7)
    for i, d in enumerate(ca.dong, 1):
        _hang_bang(p, rong, _o_hang(ca, i, d, cot), canh, 2, vien=0, giua=False)
    p.ln(2)
    p.set_font("d", "B", 8)
    for w, t in zip([40, 40, 40, 40], ["Thuế suất", "Tiền hàng", "Tiền thuế", "Tổng cộng"]):
        p.cell(w, 5, t, align="C")
    p.ln()
    p.set_font("d", "", 8)
    for n, b in enumerate(ca.bang):
        tien = b["tien"] + (ca.lech_bang if n == 0 else 0)
        nhan = "Không chịu thuế" if b["suat"] == "KCT" else f"Thuế suất {b['suat']}"
        for w, t, a in zip([40, 40, 40, 40], [nhan, vn(tien), vn(b["thue"]), vn(tien + b["thue"])], ["L", "R", "R", "R"]):
            p.cell(w, 5, t, align=a)
        p.ln()
    p.ln(2)
    _dong_chu(p, f"Tổng tiền chưa thuế: {vn(ca.chua_thue)}", canh="R")
    _dong_chu(p, f"Tổng tiền thuế GTGT: {vn(ca.thue)}", canh="R")
    _dong_chu(p, f"Tổng tiền thanh toán: {vn(ca.thanh_toan)}", canh="R")
    _dong_chu(p, "Số tiền viết bằng chữ: Một số tiền hư cấu đồng")
    _dong_chu(p, "Người mua hàng                                       Người bán hàng")
    return bytes(p.output())


def bo_cuc_3(ca: Ca) -> bytes:
    """Mẫu số và ký hiệu tách riêng, tiêu đề bảng hai dòng, nhiều trang, chân trang đánh số."""
    p = _pdf()
    cot = ["stt", "ten", "dv", "sl", "gia", "tien"]
    rong = [12.0, 76, 16, 18, 26, 32]
    canh = ["C", "L", "C", "R", "R", "R"]
    moi_trang = 30
    trang = max(1, (len(ca.dong) + moi_trang - 1) // moi_trang)

    def tieu_de_bang() -> None:
        p.set_font("d", "B", 8)
        x, y = p.get_x(), p.get_y()
        for i, (w, t) in enumerate(zip(rong, [("STT",), ("Tên hàng hóa, dịch vụ",), ("Đơn vị", "tính"), ("Số", "lượng"), ("Đơn giá",), ("Thành tiền",)])):
            p.rect(x + sum(rong[:i]), y, w, 9)
            for k, phan in enumerate(t):
                p.set_xy(x + sum(rong[:i]), y + 0.5 + 4 * k)
                p.cell(w, 4, phan, align="C")
        p.set_xy(x, y + 9)
        p.set_font("d", "", 8)

    for so_trang in range(trang):
        p.add_page()
        _dong_chu(p, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", 12, "B", "C")
        _dong_chu(p, "Mẫu số: 1        Ký hiệu: C26TAB", 8, "", "R")
        _dong_chu(p, f"Số: {ca.so:08d}", 8, "", "R")
        _dong_chu(p, "Ngày 20 tháng 11 năm 2026", 8, "", "C")
        _dong_chu(p, "Mã của cơ quan thuế: M1-26-ABCDE-00000000001  00F1E2D3C4B5A69788")
        _dong_chu(p, f"Đơn vị bán hàng: {ca.ban['ten']}")
        _dong_chu(p, f"Mã số thuế: {ca.ban['mst']}")
        _dong_chu(p, f"Địa chỉ: {ca.ban['dia_chi']}")
        _dong_chu(p, "Người mua hàng: Lê Văn Mẫu")
        _dong_chu(p, f"Tên đơn vị: {ca.mua['ten']}")
        _dong_chu(p, f"Mã số thuế: {ca.mua['mst']}")
        _dong_chu(p, f"Địa chỉ: {ca.mua['dia_chi']}")
        if ca.tien_te != "VND":
            _dong_chu(p, f"Đồng tiền thanh toán: {ca.tien_te}      Tỷ giá: 25.400")
        if ca.lien_quan:
            _dong_chu(p, f"Hóa đơn {ca.lien_quan} cho hóa đơn mẫu số 1, ký hiệu C26TAB, số 99", 8, "B")
        tieu_de_bang()
        for i in range(so_trang * moi_trang, min(len(ca.dong), (so_trang + 1) * moi_trang)):
            _hang_bang(p, rong, _o_hang(ca, i + 1, ca.dong[i], cot), canh, 1, vien=1, giua=True)
        if so_trang == trang - 1:
            _dong_chu(p, f"Cộng tiền hàng: {vn(ca.chua_thue)}", canh="R")
            _dong_chu(p, f"Thuế suất GTGT: {ca.bang[0]['suat']}")
            _dong_chu(p, f"Tiền thuế GTGT: {vn(ca.thue)}", canh="R")
            _dong_chu(p, f"Tổng cộng tiền thanh toán: {vn(ca.thanh_toan)}", canh="R")
            don_vi = "đồng" if ca.tien_te == "VND" else "đô la"
            _dong_chu(p, f"Số tiền viết bằng chữ: Một số tiền hư cấu {don_vi}")
        if trang > 1:
            p.set_xy(10, 285)
            p.set_font("d", "", 7)
            p.cell(0, 4, f"Trang {so_trang + 1}/{trang}", align="R")
    return bytes(p.output())


def _anh_scan() -> bytes:
    """PDF chỉ có ảnh, như bản quét."""
    from PIL import Image, ImageDraw

    anh = Image.new("RGB", (800, 1100), "white")
    ve = ImageDraw.Draw(anh)
    for y in range(100, 900, 40):
        ve.line([(60, y), (740, y)], fill="black")
    ve.rectangle([60, 40, 420, 80], fill="black")
    dem = BytesIO()
    anh.save(dem, format="PNG")
    p = _pdf()
    p.add_page()
    p.image(dem, x=0, y=0, w=210)
    return bytes(p.output())


def _co_mat_khau(du: bytes) -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    w.append(PdfReader(BytesIO(du)))
    w.encrypt(user_password="mat-khau-hu-cau", owner_password="chu-hu-cau", algorithm="RC4-128")
    dem = BytesIO()
    w.write(dem)
    return dem.getvalue()


def cac_ca() -> list[Ca]:
    nhieu = [hang(f"Vật tư hư cấu số {i}", "Cái", i % 7 + 1, 1000 * (i + 10)) for i in range(1, 46)]
    dai = hang("Dầu động cơ Diesel cao cấp CI-4 Plus SAE 15W40 đóng phuy hai trăm lít dùng cho xe tải nặng và máy công trình",
               "phuy", 3, 5_100_000, ma="PN-CI4")
    khuyet = hang("Dầu cầu GL-5 85W140 can 18L", "can", 4, 690_000, ma="PN-GL5", trong=("gia",))
    return [
        Ca("01_co_ban", 1, [DAU, THUY_LUC]),
        Ca("02_lech_dong", 1, [DAU, hang("Dầu phanh DOT4 chai 1L", "chai", 24, 85_000, in_tien=2_400_000)],
           phat_hien=("line_amount_mismatch",)),
        Ca("03_lech_tong_thanh_toan", 1, [DAU, THUY_LUC], lech_tong=100_000, phat_hien=("grand_total_mismatch",)),
        Ca("04_lech_tien_thue", 1, [DAU, THUY_LUC], lech_thue=50_000, phat_hien=("tax_amount_mismatch",)),
        Ca("05_lech_tien_hang", 1, [DAU, THUY_LUC], lech_truoc=10_000, phat_hien=("total_before_tax_mismatch",)),
        Ca("06_khuyen_mai", 1, [DAU, PHEU, MO]),
        Ca("07_thieu_don_gia", 1, [DAU, khuyet], doc_du=False, phat_hien=("number_unreadable",)),
        Ca("08_ten_dai_canh_giua", 1, [dai, THUY_LUC, dict(dai, ten=dai["ten"] + " loại mới", tien=15_300_000), PHANH]),
        Ca("09_ma_hang", 2, [DAU, THUY_LUC, PHANH]),
        Ca("10_nhieu_thue_suat", 2, [DAU, hang("Phí giao hàng hư cấu", "chuyến", 1, 500_000, ma="PHI", suat="10%"),
                                     hang("Sổ tay bảo dưỡng", "cuốn", 10, 25_000, ma="SO-TAY", suat="KCT")]),
        Ca("11_lech_bang_thue", 2, [DAU, THUY_LUC], lech_bang=200_000, phat_hien=("tax_table_amount_mismatch",)),
        Ca("12_ban_ra", 2, [hang("Dầu động cơ xăng SG 20W50 can 18L", "can", 10, 420_000, ma="DN-SG"), PHANH], ban=CTY, mua=KH, so=456),
        Ca("13_dieu_chinh", 2, [DAU], lien_quan="điều chỉnh"),
        Ca("14_ten_dai_canh_tren", 2, [dai, THUY_LUC]),
        Ca("15_mau_so_rieng", 3, [hang("Lọc dầu hư cấu", "Cái", 12, 95_000, suat="10%"), hang("Gioăng làm kín", "bộ", 2.5, 40_000, suat="10%")]),
        Ca("16_nhieu_trang", 3, nhieu),
        Ca("17_nhieu_trang_lech", 3, [dict(d, tien=d["tien"] + 5000) if i == 40 else d for i, d in enumerate(nhieu)],
           phat_hien=("line_amount_mismatch",)),
        Ca("18_thay_the", 3, [hang("Lọc nhớt hư cấu", "Cái", 6, 120_000)], lien_quan="thay thế"),
        Ca("19_ngoai_te", 3, [hang("Phụ gia nhập khẩu hư cấu", "thùng", 2, 150, suat="10%")], tien_te="USD"),
        Ca("20_so_le", 1, [hang("Xăng trắng pha chế hư cấu", "lít", 12.5, 21_000), hang("Dung môi hư cấu", "kg", 0.75, 80_000)]),
    ]


def main() -> None:
    ve = {1: bo_cuc_1, 2: bo_cuc_2, 3: bo_cuc_3}
    dap_an = {}
    for ca in cac_ca():
        (GOC / f"{ca.ten}.pdf").write_bytes(ve[ca.bo_cuc](ca))
        dap_an[ca.ten] = ca.dap_an()
    (GOC / "scan.pdf").write_bytes(_anh_scan())
    (GOC / "mat_khau.pdf").write_bytes(_co_mat_khau(bo_cuc_1(Ca("mk", 1, [DAU]))))
    (GOC / "dap_an.json").write_text(json.dumps(dap_an, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
