"""
src/core/hoa_don_dien_tu.py — đọc XML hoá đơn điện tử, kiểm số học, khớp mã hàng, dựng BẢN NHÁP phiếu nhập kho.
PDF có sẵn chữ được đọc ở `hoa_don_pdf.py` thành cùng một dict, rồi đi chung phần kiểm và bản nháp.

Toàn bộ bằng mã (R1): số lấy nguyên từ tệp (`Decimal`), không có mô hình nào đọc hay tính. Giai đoạn 1 KHÔNG ghi vào kho: mọi bản nháp chờ người duyệt.

CĂN CỨ CẤU TRÚC THẺ
    Quyết định 1450/QĐ-TCT (07/10/2021), Quy định về thành phần chứa dữ liệu nghiệp vụ hoá đơn điện tử, XML phiên bản 2.0.0. ĐÃ ĐỐI CHIẾU ngày 05/12/2026
    với bản chính thức tải từ cổng gdt.gov.vn (bản quét có số, ngày và chữ ký, cùng bản `.doc` kỹ thuật): tên thẻ, thứ bậc thẻ và các giá trị liệt kê
    (Phụ lục IV `TChat` 1-4, Phụ lục V nhãn `TSuat`, Phụ lục VI `LHDCLQuan`, `TCHDon` 1 thay thế / 2 điều chỉnh) đều khớp; bảng đối chiếu ở Brain #300.
    `tests/unit/core/test_hoa_don_khop_quy_dinh_1450.py` khoá phần đã đối chiếu.
    CHƯA kiểm được, đừng tin như đã kiểm:
      - phiên bản `PBan` 2.0.1, 2.1.0, 2.1.1: văn bản 1450 chỉ nêu 2.0.0; ba bản kia chắc đến từ Quyết định 1510/QĐ-TCT, chưa đọc;
      - `TChat` = 5 và nhãn thuế mới [CHƯA KIỂM]: dựa trên "Quyết định 1233/QĐ-CT (27/8/2026)" lấy từ một bài tóm tắt; tìm công khai ngày 05/12/2026
        không thấy văn bản mang số hiệu đó, nên số hiệu và nội dung đều chưa xác nhận;
      - các công thức số học (thành tiền dòng, tổng, thuế theo mức): văn bản 1450 không viết chúng, đó là quy ước kế toán chứ không phải quy tắc của định dạng.
    Chỗ nào không chắc, bộ đọc trả "chưa kiểm được", không đoán.

KHÔNG làm: kiểm chữ ký số, tra trạng thái hoá đơn trên cổng thuế. Chỉ báo CÓ hay KHÔNG CÓ chữ ký người bán và mã của cơ quan thuế.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from decimal import Decimal, localcontext
from typing import Any, Iterable, Optional

from src.core import vat_catalog
from src.core.findings import finding, sap_xep
from src.core.khop_ten_hang import TuKhoa, _tach, diem_khop_tap, tap_ten
from src.core.tax_id import kiem_ma_so_thue, ma_chu_quan
from src.core.xml_an_toan import doc_xml

TOI_DA_DONG = 2000
TOI_DA_MUC_BANG = 100      # bảng thuế suất và bảng phí: hoá đơn thật chỉ có vài mục; mỗi mục thuế lại duyệt mọi dòng hàng
LUU_Y_CHUNG = ("Chưa kiểm chữ ký số và chưa tra trạng thái hoá đơn trên cổng thuế: bản nháp không chứng minh hoá đơn hợp lệ.",
               "Người duyệt đối chiếu với hoá đơn gốc trước khi ghi sổ.")
LUU_Y_PDF = ("Bản PDF không phải tệp gốc của hoá đơn: có tệp XML thì nên dùng tệp XML.",
             "Bộ đọc PDF chưa được đối chiếu với mọi bố cục: kiểm từng số với bản gốc trước khi duyệt.")
HANG_HOA, KHUYEN_MAI, CHIET_KHAU, GHI_CHU = 1, 2, 3, 4
TINH_CHAT_MOI = 5      # có trong chuẩn 2026 theo bài tóm tắt, chưa đọc được nghĩa: không cộng, không lập phiếu, người duyệt xử lý
# Phiên bản định dạng đã gặp trong văn bản đọc được. Phiên bản khác vẫn đọc nhưng cảnh báo: tên thẻ có thể đã đổi.
PHIEN_BAN_DA_BIET = ("2.0.0", "2.0.1", "2.1.0", "2.1.1")
_SO = re.compile(r"-?\d{1,21}(\.\d{1,6})?", re.ASCII)
_DO_CHINH_XAC = 80      # tích hai số 21 chữ số không được bị làm tròn hay làm vỡ `quantize`


# ---------------------------------------------------------------------------
# Đọc cây XML (phân tích an toàn ở `xml_an_toan`)
# ---------------------------------------------------------------------------
def _ten(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _con(el: Optional[ET.Element], ten: str) -> list[ET.Element]:
    return [] if el is None else [c for c in el if _ten(c) == ten]


def _tim(el: Optional[ET.Element], duong: str) -> Optional[ET.Element]:
    for buoc in duong.split("/"):
        ds = _con(el, buoc)
        el = ds[0] if ds else None
        if el is None:
            return None
    return el


def _chu(el: Optional[ET.Element], duong: str) -> str:
    n = _tim(el, duong)
    return " ".join((n.text or "").split()) if n is not None else ""


class _DocSo:
    """Đọc số theo định dạng XML (dấu chấm thập phân). Không đúng khuôn thì None kèm ghi nhận: KHÔNG đoán dấu phân cách, không coi là 0."""

    def __init__(self) -> None:
        self.hong: list[dict[str, str]] = []

    def __call__(self, el: Optional[ET.Element], duong: str, cho: str) -> Optional[Decimal]:
        tho = _chu(el, duong)
        if not tho:
            return None
        if not _SO.fullmatch(tho):
            self.hong.append({"chỗ": cho, "thẻ": duong, "giá_trị": tho[:40]})
            return None
        return Decimal(tho)


def _so_ra(v: Optional[Decimal]) -> Optional[float | int]:
    if v is None:
        return None
    return int(v) if v == v.to_integral_value() else float(v)


def doc_thue_suat(nhan: str) -> Optional[Decimal]:
    """Phần trăm thuế của một nhãn `TSuat`; "KCT", "KKKNT" là 0 (không có tiền thuế); nhãn lạ là None (chưa biết)."""
    s = nhan.strip().upper().replace(" ", "")
    if s in ("KCT", "KKKNT"):
        return Decimal(0)
    m = re.fullmatch(r"(?:KHAC:)?(\d{1,3}(?:\.\d{1,2})?)%", s)
    return Decimal(m.group(1)) if m else None


def doc_hoa_don_xml(du: bytes) -> dict[str, Any]:
    """Tệp XML -> dict hoá đơn (số là `Decimal`). Ném `ValueError` khi tệp không phải đúng một hoá đơn đọc được."""
    goc = doc_xml(du)
    cac = [e for e in goc.iter() if _ten(e) == "HDon" and _tim(e, "DLHDon") is not None]
    if not cac:
        raise ValueError("Không thấy hoá đơn (thẻ HDon/DLHDon) trong tệp.")
    if len(cac) > 1:
        raise ValueError(f"Tệp chứa {len(cac)} hoá đơn: tải từng hoá đơn một.")
    hd = cac[0]
    chung, nd = _tim(hd, "DLHDon/TTChung"), _tim(hd, "DLHDon/NDHDon")
    if chung is None or nd is None:
        raise ValueError("Hoá đơn thiếu phần TTChung hoặc NDHDon.")
    so = _DocSo()

    def ben(ten: str) -> dict[str, str]:
        b = _tim(nd, ten)
        return {"ten": _chu(b, "Ten"), "ma_so_thue": _chu(b, "MST"), "dia_chi": _chu(b, "DChi")}

    cac_dong = _con(_tim(nd, "DSHHDVu"), "HHDVu")
    if len(cac_dong) > TOI_DA_DONG:
        raise ValueError(f"Hoá đơn có {len(cac_dong)} dòng, vượt trần {TOI_DA_DONG}.")
    dong = []
    for i, d in enumerate(cac_dong, 1):
        cho = f"dòng {i}"
        tchat = _chu(d, "TChat")
        dong.append({
            "stt": _chu(d, "STT") or str(i), "tinh_chat": int(tchat) if re.fullmatch(r"\d", tchat) else None,
            "ma": _chu(d, "MHHDVu"), "ten": _chu(d, "THHDVu"), "don_vi": _chu(d, "DVTinh"),
            "so_luong": so(d, "SLuong", cho), "don_gia": so(d, "DGia", cho), "chiet_khau": so(d, "STCKhau", cho),
            "thanh_tien": so(d, "ThTien", cho), "thue_suat": _chu(d, "TSuat"),
        })
    toan = _tim(nd, "TToan")
    muc_thue, muc_phi = _con(_tim(toan, "THTTLTSuat"), "LTSuat"), _con(_tim(toan, "DSLPhi"), "LPhi")
    for ten_bang, muc in (("thuế suất", muc_thue), ("phí", muc_phi)):
        if len(muc) > TOI_DA_MUC_BANG:
            raise ValueError(f"Bảng {ten_bang} có {len(muc)} mục, vượt trần {TOI_DA_MUC_BANG}.")
    theo_suat = [{"thue_suat": _chu(x, "TSuat"), "thanh_tien": so(x, "ThTien", "bảng thuế suất"), "tien_thue": so(x, "TThue", "bảng thuế suất")}
                 for x in muc_thue]
    phi = [{"ten": _chu(x, "TLPhi"), "tien": so(x, "TPhi", "phí")} for x in muc_phi]
    lq = _tim(chung, "TTHDLQuan")
    lien_quan = None if lq is None else {
        "tinh_chat": {"1": "thay thế", "2": "điều chỉnh"}.get(_chu(lq, "TCHDon"), "không rõ"),
        "ky_hieu": _chu(lq, "KHHDCLQuan"), "so": _chu(lq, "SHDCLQuan"), "ngay": _chu(lq, "NLHDCLQuan"),
        "mau_so": _chu(lq, "KHMSHDCLQuan"), "loai": _chu(lq, "LHDCLQuan")}
    return {
        "phien_ban": _chu(chung, "PBan"), "mau_so": _chu(chung, "KHMSHDon"), "ky_hieu": _chu(chung, "KHHDon"), "so": _chu(chung, "SHDon"),
        "ngay_lap": _chu(chung, "NLap"), "tien_te": _chu(chung, "DVTTe").upper() or None, "ty_gia": so(chung, "TGia", "thông tin chung"),
        "ben_ban": ben("NBan"), "ben_mua": ben("NMua"), "dong": dong, "theo_thue_suat": theo_suat, "phi": phi,
        "tong_chua_thue": so(toan, "TgTCThue", "tổng"), "tong_thue": so(toan, "TgTThue", "tổng"),
        "chiet_khau_thuong_mai": so(toan, "TTCKTMai", "tổng"), "tong_thanh_toan": so(toan, "TgTTTBSo", "tổng"),
        "lien_quan": lien_quan,
        "co_chu_ky_nguoi_ban": _tim(hd, "DSCKS/NBan/Signature") is not None,
        "co_ma_co_quan_thue": bool(_chu(hd, "MCCQT")),
        "so_khong_doc_duoc": so.hong,
    }


# ---------------------------------------------------------------------------
# Kiểm số học
# ---------------------------------------------------------------------------
def _tong(cac: Iterable[Optional[Decimal]]) -> Optional[Decimal]:
    """Tổng, hoặc None nếu thiếu bất kỳ số nào (thiếu thì không có tổng, không coi là 0)."""
    ra = Decimal(0)
    for v in cac:
        if v is None:
            return None
        ra += v
    return ra


def _nhan_suat(nhan: str) -> str:
    return nhan.upper().replace(" ", "")


def kiem_so_hoc(hd: dict[str, Any], nguon: str = "xml") -> list[dict[str, Any]]:
    """`nguon`: "xml" hoặc "pdf" (PDF không có phiên bản định dạng và không kiểm được chữ ký số)."""
    with localcontext() as ngu_canh:
        ngu_canh.prec = _DO_CHINH_XAC
        return _kiem_so_hoc(hd, nguon)


def _kiem_so_hoc(hd: dict[str, Any], nguon: str) -> list[dict[str, Any]]:
    ra: list[dict[str, Any]] = []
    sai_so = Decimal(1) if hd["tien_te"] in (None, "VND") else Decimal("0.01")

    def bao(kind: str, muc: str, tieu_de: str, bang_chung: dict[str, Any], goi_y: str, tien: Optional[Decimal] = None, **kw: Any) -> None:
        ra.append(finding(kind, muc, tieu_de, {k: _so_ra(v) if isinstance(v, Decimal) else v for k, v in bang_chung.items()}, goi_y,
                          money_impact=float(tien) if tien is not None and sai_so == 1 else None, **kw))

    def lech(kind: str, tieu_de: str, in_tren: Optional[Decimal], tinh: Optional[Decimal], dung_sai: Decimal = sai_so, muc: str = "cao") -> None:
        if in_tren is None or tinh is None:
            return
        if abs(in_tren - tinh) > dung_sai:
            bao(kind, muc, tieu_de, {"trên_hoá_đơn": in_tren, "tính_lại": tinh, "chênh": in_tren - tinh},
                "Đối chiếu với hoá đơn gốc; sai thật thì đề nghị bên bán lập hoá đơn điều chỉnh.", abs(in_tren - tinh))

    for h in hd["so_khong_doc_duoc"]:
        bao("number_unreadable", "cao", f"Không đọc được một con số ở {h['chỗ']}", h, "Mở tệp gốc kiểm lại; bộ đọc không đoán dấu phân cách.")
    dong = hd["dong"]
    for d in dong:
        if d["tinh_chat"] != HANG_HOA or d["so_luong"] is None or d["don_gia"] is None or d["thanh_tien"] is None:
            continue
        tinh = d["so_luong"] * d["don_gia"] - (d["chiet_khau"] or Decimal(0))
        if abs(tinh - d["thanh_tien"]) > sai_so:
            bao("line_amount_mismatch", "cao", f"Dòng {d['stt']}: thành tiền không bằng số lượng × đơn giá trừ chiết khấu",
                {"số_lượng": d["so_luong"], "đơn_giá": d["don_gia"], "chiết_khấu": d["chiet_khau"], "thành_tiền": d["thanh_tien"], "tính_lại": tinh},
                "Đối chiếu dòng này với hoá đơn gốc.", abs(tinh - d["thanh_tien"]), product=d["ten"], code=d["ma"] or None)
    if nguon == "xml" and hd["phien_ban"] not in PHIEN_BAN_DA_BIET:
        bao("xml_version_unknown", "trung bình", "Phiên bản định dạng hoá đơn chưa được đối chiếu", {"phiên_bản": hd["phien_ban"][:20] or "không ghi"},
            "Đối chiếu các số đọc được với bản in của hoá đơn.")
    moi = [d["stt"] for d in dong if d["tinh_chat"] == TINH_CHAT_MOI]
    if moi:
        bao("line_nature_review", "trung bình", "Có dòng tính chất số 5: phần mềm chưa biết cách tính", {"dòng": moi[:20]},
            "Kế toán xác định cách ghi sổ; tổng tiền chưa được kiểm theo dòng.")
    la = [d["stt"] for d in dong if d["tinh_chat"] not in (HANG_HOA, KHUYEN_MAI, CHIET_KHAU, GHI_CHU, TINH_CHAT_MOI)]
    if la:
        bao("line_nature_unknown", "trung bình", "Có dòng không rõ tính chất (TChat)", {"dòng": la[:20]},
            "Người duyệt xác định dòng là hàng hoá, khuyến mại, chiết khấu hay ghi chú.")

    hang = [d for d in dong if d["tinh_chat"] == HANG_HOA]
    thieu_luong = [d["stt"] for d in hang if d["so_luong"] is None]
    if thieu_luong:
        bao("line_quantity_missing", "trung bình", "Có dòng hàng hoá không có số lượng: không kiểm được và không nhập kho được", {"dòng": thieu_luong[:20]},
            "Đối chiếu các dòng này với hoá đơn gốc.")
    thieu_tien = [d["stt"] for d in hang if d["thanh_tien"] is None]
    if thieu_tien:
        bao("line_amount_missing", "trung bình", "Có dòng hàng hoá không có thành tiền: không cộng được các dòng", {"dòng": thieu_tien[:20]},
            "Đối chiếu các dòng này với hoá đơn gốc.")

    # Cộng dòng chỉ đáng tin khi mọi dòng rõ tính chất, không có chiết khấu thương mại (quy ước dấu chưa kiểm) và hàng khuyến mại không có tiền.
    dong_ck = [d for d in dong if d["tinh_chat"] == CHIET_KHAU]
    co_chiet_khau = bool(dong_ck) or bool(hd["chiet_khau_thuong_mai"])
    km_co_tien = [d["stt"] for d in dong if d["tinh_chat"] == KHUYEN_MAI and d["thanh_tien"]]
    if km_co_tien:
        bao("total_unverified", "trung bình", "Dòng khuyến mại có ghi tiền: chưa kiểm được tổng tiền trước thuế", {"dòng": km_co_tien[:20]},
            "Người duyệt cộng lại theo hoá đơn gốc.")
    cong_duoc = bool(hang) and not la and not moi and not km_co_tien and not thieu_tien
    tong_dong = _tong(d["thanh_tien"] for d in hang) if cong_duoc else None
    if not co_chiet_khau:
        lech("total_before_tax_mismatch", "Tổng tiền trước thuế không bằng tổng các dòng", hd["tong_chua_thue"], tong_dong)
    elif tong_dong is not None and hd["tong_chua_thue"] is not None:
        ck = _tong(d["thanh_tien"] for d in dong_ck)
        tinh = None if ck is None else tong_dong - abs(ck)
        if tinh is None or abs(tinh - hd["tong_chua_thue"]) > sai_so:
            bao("total_unverified", "trung bình", "Có chiết khấu thương mại: chưa kiểm chắc được tổng tiền trước thuế",
                {"trên_hoá_đơn": hd["tong_chua_thue"], "cộng_dòng_trừ_chiết_khấu": tinh}, "Người duyệt cộng lại theo hoá đơn gốc.")

    bang = hd["theo_thue_suat"]
    if bang:
        lech("tax_table_amount_mismatch", "Bảng thuế suất cộng lại khác tổng tiền trước thuế", hd["tong_chua_thue"], _tong(b["thanh_tien"] for b in bang))
        lech("tax_table_tax_mismatch", "Bảng thuế suất cộng lại khác tổng tiền thuế", hd["tong_thue"], _tong(b["tien_thue"] for b in bang))
    # So từng mức với các dòng chỉ khi MỌI dòng hàng ghi thuế suất đọc được, nếu không thì phần chênh có thể chỉ là dòng không ghi mức.
    du_suat = cong_duoc and not co_chiet_khau and all(doc_thue_suat(d["thue_suat"]) is not None for d in hang)
    so_lan = Counter(_nhan_suat(b["thue_suat"]) for b in bang)
    for b in bang:
        nhan = _nhan_suat(b["thue_suat"])
        suat = doc_thue_suat(nhan)
        if suat is None:
            bao("tax_rate_unknown", "trung bình", f"Không hiểu thuế suất {b['thue_suat'][:20]!r}", {"thuế_suất": b["thue_suat"][:20]},
                "Người duyệt kiểm thuế suất này.")
            continue
        cung = [d for d in hang if _nhan_suat(d["thue_suat"]) == nhan]
        if b["thanh_tien"] is None or b["tien_thue"] is None:
            if not (suat == 0 and b["tien_thue"] is None):
                bao("tax_table_incomplete", "trung bình", f"Bảng thuế suất mức {b['thue_suat']} thiếu số: không kiểm được", {"thuế_suất": b["thue_suat"]},
                    "Kiểm trên hoá đơn gốc.")
        else:
            dung_sai = sai_so * max(1, len(cung))        # làm tròn theo từng dòng cộng dồn lại
            lech("tax_amount_mismatch", f"Tiền thuế của mức {b['thue_suat']} không khớp thuế suất", b["tien_thue"], b["thanh_tien"] * suat / 100, dung_sai)
        if du_suat and cung and so_lan[nhan] == 1:
            lech("rate_group_mismatch", f"Tiền hàng mức {b['thue_suat']} khác tổng các dòng cùng mức", b["thanh_tien"], _tong(d["thanh_tien"] for d in cung))

    # Không có bảng thuế suất thì tiền thuế phải được tính lại từ các dòng, hoặc nói rõ là chưa kiểm.
    if not bang and hd["tong_thue"] is not None and hang:
        if du_suat:
            tinh = sum((d["thanh_tien"] * doc_thue_suat(d["thue_suat"]) / 100 for d in hang), Decimal(0))
            lech("tax_amount_mismatch", "Tiền thuế không khớp thuế suất ghi trên các dòng", hd["tong_thue"], tinh, sai_so * len(hang))
        else:
            bao("tax_unverified", "trung bình", "Chưa kiểm được tiền thuế: không có bảng thuế suất và không tính lại được từ các dòng",
                {"tổng_thuế": hd["tong_thue"]}, "Người duyệt tính lại tiền thuế theo hoá đơn gốc.")

    tien_phi = _tong(p["tien"] for p in hd["phi"])
    thieu = [t for t, v in (("tổng trước thuế", hd["tong_chua_thue"]), ("tổng thuế", hd["tong_thue"]), ("tổng thanh toán", hd["tong_thanh_toan"]),
                            ("tiền phí", tien_phi)) if v is None]
    if thieu:
        bao("total_missing", "trung bình", "Hoá đơn thiếu số tổng: không kiểm được hết", {"thiếu": thieu}, "Kiểm trên hoá đơn gốc.")
    if tien_phi is not None and hd["tong_chua_thue"] is not None and hd["tong_thue"] is not None and hd["tong_thanh_toan"] is not None:
        tinh = hd["tong_chua_thue"] + hd["tong_thue"] + tien_phi
        if not hd["chiet_khau_thuong_mai"]:
            lech("grand_total_mismatch", "Tổng thanh toán không bằng tiền hàng cộng thuế và phí", hd["tong_thanh_toan"], tinh)
        elif abs(hd["tong_thanh_toan"] - tinh) > sai_so:
            bao("total_unverified", "trung bình", "Có chiết khấu thương mại: chưa kiểm chắc được tổng thanh toán",
                {"trên_hoá_đơn": hd["tong_thanh_toan"], "tiền_hàng_cộng_thuế_phí": tinh}, "Người duyệt cộng lại theo hoá đơn gốc.")

    for vai, muc in (("ben_ban", "cao"), ("ben_mua", "trung bình")):
        mst = kiem_ma_so_thue(hd[vai]["ma_so_thue"])
        if mst.hop_le is False or (vai == "ben_ban" and not mst.chuan_hoa):
            bao("tax_id_invalid", muc, f"Mã số thuế {'bên bán' if vai == 'ben_ban' else 'bên mua'} không hợp lệ", {"lý_do": mst.ly_do},
                "Đối chiếu mã số thuế trên hoá đơn gốc.")
    try:
        ngay: Optional[str] = dt.date.fromisoformat(hd["ngay_lap"]).isoformat()
    except ValueError:
        ngay = None
        bao("issue_date_invalid", "cao", "Ngày lập hoá đơn thiếu hoặc sai khuôn", {"ngày_lập": hd["ngay_lap"][:20]}, "Kiểm ngày lập trên hoá đơn gốc.")
    if ngay is not None and any(doc_thue_suat(d["thue_suat"]) == 8 for d in dong):
        loi, canh_bao = vat_catalog.kiem_hieu_luc_giam_thue(ngay, True)     # R4: một nơi giữ khoảng hiệu lực mức 8%
        for noi_dung, muc in [(loi, "cao")] + [(c, "trung bình") for c in canh_bao]:
            if noi_dung:
                bao("vat_reduction_period", muc, "Mức thuế 8% cần kiểm theo ngày lập", {"chi_tiết": noi_dung}, "Kế toán xác nhận thuế suất.")
    if not hd["co_chu_ky_nguoi_ban"]:
        tieu_de = "Không kiểm được chữ ký số của người bán từ tệp PDF" if nguon == "pdf" else "Không thấy chữ ký số của người bán trong tệp"
        bao("seller_signature_missing", "trung bình", tieu_de, {}, "Tải tệp XML đã ký từ phần mềm hoá đơn hoặc cổng thuế.")
    return sap_xep(ra)


# ---------------------------------------------------------------------------
# Chiều mua/bán, bản nháp
# ---------------------------------------------------------------------------
def xac_dinh_chieu(hd: dict[str, Any], ma_so_thue_cong_ty: str) -> tuple[Optional[str], str]:
    """("mua" | "ban" | None, lý do). Chi nhánh khớp công ty mẹ theo 10 số đầu."""
    ta = ma_chu_quan(ma_so_thue_cong_ty)
    if not ta:
        return None, "Chưa có mã số thuế công ty (hoặc sai khuôn): không biết hoá đơn là mua vào hay bán ra."
    mua, ban = ma_chu_quan(hd["ben_mua"]["ma_so_thue"]) == ta, ma_chu_quan(hd["ben_ban"]["ma_so_thue"]) == ta
    if mua and ban:
        return None, "Bên mua và bên bán cùng một pháp nhân (hoá đơn nội bộ): người duyệt quyết."
    if mua:
        return "mua", "Bên mua trùng mã số thuế công ty."
    if ban:
        return "ban", "Bên bán trùng mã số thuế công ty."
    return None, "Mã số thuế công ty không có ở bên mua hay bên bán."


def khoa_hoa_don(hd: dict[str, Any]) -> Optional[str]:
    """Khoá chống nạp trùng: MST người bán, mẫu số, ký hiệu, số. Thiếu phần nào thì None."""
    phan = (hd["ben_ban"]["ma_so_thue"].replace(" ", ""), hd["mau_so"], hd["ky_hieu"], hd["so"].lstrip("0"))
    return "|".join(phan) if all(phan) else None


def _dung_nhap(hd: dict[str, Any], chieu: Optional[str], co_loi_nang: bool) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    if hd["lien_quan"] is not None:
        return None, f"Hoá đơn {hd['lien_quan']['tinh_chat']} cho hoá đơn khác: kế toán xử lý tay."
    if chieu is None:
        return None, "Chưa xác định được chiều mua hay bán."
    if chieu == "ban":
        return None, "Hoá đơn bán ra đã trừ kho khi lập trên phần mềm: chỉ đối chiếu, không lập phiếu xuất lần hai."
    dong, bo_qua = [], []
    vnd = hd["tien_te"] in (None, "VND")
    for d in hd["dong"]:
        if d["tinh_chat"] not in (HANG_HOA, KHUYEN_MAI):
            ly_do = {CHIET_KHAU: "chiết khấu thương mại", GHI_CHU: "ghi chú", TINH_CHAT_MOI: "tính chất số 5, kế toán xử lý"}
            bo_qua.append({"stt": d["stt"], "ten": d["ten"], "ly_do": ly_do.get(d["tinh_chat"], "không rõ tính chất")})
            continue
        ghi_chu: list[str] = []
        gia_von = None
        if d["tinh_chat"] == KHUYEN_MAI:
            ghi_chu.append("Hàng khuyến mại: người duyệt quyết giá vốn.")
        elif not vnd:
            ghi_chu.append(f"Ngoại tệ {hd['tien_te']}: người duyệt quy đổi giá vốn.")
        elif d["thanh_tien"] is not None and d["thanh_tien"] < 0:
            ghi_chu.append("Thành tiền âm: người duyệt xử lý.")
        elif d["thanh_tien"] is not None and d["so_luong"] is not None and d["so_luong"] > 0:
            gia_von = (d["thanh_tien"] / d["so_luong"]).quantize(Decimal("0.01"))
        if not d["ten"]:
            ghi_chu.append("Không đọc được tên hàng: xem hoá đơn gốc.")
        if d["so_luong"] is None or d["so_luong"] <= 0:
            ghi_chu.append("Số lượng thiếu hoặc không dương: không nhập được kho.")
        dong.append({"stt": d["stt"], "ma_ben_ban": d["ma"], "ten": d["ten"], "don_vi": d["don_vi"], "so_luong": _so_ra(d["so_luong"]),
                     "don_gia_von": _so_ra(gia_von), "thanh_tien_truoc_thue": _so_ra(d["thanh_tien"]), "thue_suat": d["thue_suat"], "ghi_chu": ghi_chu})
    if not dong:
        return None, "Không có dòng hàng hoá nào để lập phiếu."
    canh_bao = ["Giá vốn đề xuất là thành tiền trước thuế chia số lượng (giả định khấu trừ thuế đầu vào; kế toán xác nhận)."]
    if hd["chiet_khau_thuong_mai"] or any(b["ly_do"] == "chiết khấu thương mại" for b in bo_qua):
        canh_bao.append("Có chiết khấu thương mại CHƯA phân bổ vào giá vốn.")
    if co_loi_nang:
        canh_bao.insert(0, "Hoá đơn có lỗi mức cao (xem danh sách phát hiện): kiểm xong mới duyệt.")
    return {"loai": "phieu_nhap_kho", "trang_thai": "cho_duyet", "dong": dong, "dong_bo_qua": bo_qua, "canh_bao": canh_bao}, None


def doc_va_kiem(du: bytes, ma_so_thue_cong_ty: str = "") -> dict[str, Any]:
    """Một lượt đủ cho route: đọc, kiểm, xác định chiều, dựng nháp. Không ghi gì. Loại tệp nhận theo nội dung, không theo đuôi."""
    nguon = "pdf" if du.lstrip()[:5] == b"%PDF-" else "xml"
    if nguon == "pdf":
        # import muộn: module PDF dùng hằng số của module này
        from src.core.hoa_don_pdf import doc_hoa_don_pdf

        hd = doc_hoa_don_pdf(du)
    else:
        hd = doc_hoa_don_xml(du)
    chieu, ly_do = xac_dinh_chieu(hd, ma_so_thue_cong_ty)
    # PDF: bố cục hai bên in cạnh nhau có thể gán mã số thuế của mình cho bên mua. Không đọc được bên bán thì không kết luận là mua vào.
    if nguon == "pdf" and chieu == "mua" and not hd["ben_ban"]["ma_so_thue"]:
        chieu, ly_do = None, "Không đọc được mã số thuế bên bán trên PDF: không chắc đây là hoá đơn mua vào."
    phat_hien = kiem_so_hoc(hd, nguon)
    if chieu == "mua":
        tong = hd["tong_thanh_toan"]
        nhac = vat_catalog.canh_bao_khong_tien_mat(None if tong is None else float(tong), hd["ngay_lap"] or None, hd["tien_te"])
        if nhac:
            phat_hien = sap_xep(phat_hien + [finding("non_cash_payment_proof", "trung bình", "Cần chứng từ thanh toán không dùng tiền mặt",
                                                     {"tổng_thanh_toán": _so_ra(tong), "ngưỡng": vat_catalog.NGUONG_KHONG_TIEN_MAT}, nhac)])
    co_loi_nang = any(f["severity"] == "cao" for f in phat_hien)
    with localcontext() as ngu_canh:
        ngu_canh.prec = _DO_CHINH_XAC
        nhap, ly_do_khong = _dung_nhap(hd, chieu, co_loi_nang)
    if nhap is not None and nguon == "pdf":
        nhap["canh_bao"].append("Đọc từ PDF, không phải tệp gốc: kiểm từng số với bản gốc trước khi duyệt.")

    def ra(v: Any) -> Any:
        if isinstance(v, Decimal):
            return _so_ra(v)
        if isinstance(v, dict):
            return {k: ra(x) for k, x in v.items()}
        return [ra(x) for x in v] if isinstance(v, list) else v

    # Mã băm cho nơi lưu trữ: cùng khoá mà khác mã băm là hai tệp khác nhau của một số hoá đơn (xung đột, người xử lý).
    return {"ok": True, "hoa_don": ra(hd), "khoa": khoa_hoa_don(hd), "ma_bam_tep": hashlib.sha256(du).hexdigest(),
            "chieu": chieu, "ly_do_chieu": ly_do, "findings": phat_hien,
            "co_loi_nang": co_loi_nang, "nhap": nhap, "ly_do_khong_nhap": ly_do_khong,
            "luu_y": list(LUU_Y_CHUNG) + (list(LUU_Y_PDF) if nguon == "pdf" else [])}


# ---------------------------------------------------------------------------
# Khớp mã hàng
# ---------------------------------------------------------------------------
def _chuan(s: str) -> str:
    return " ".join(unicodedata.normalize("NFC", s or "").casefold().split())


# Ứng viên gần đúng (#376): CHỈ để người duyệt chọn, không bao giờ đổi `status`. Ngưỡng là đề xuất, chưa đo trên dữ liệu khách.
UNG_VIEN_TOI_DA = 3
DIEM_UNG_VIEN_TOI_THIEU = 0.5   # dưới mức này là trùng ngẫu nhiên một hai từ chung ("dầu", "thùng"), đưa ra chỉ làm rối
SAT_NUT = 0.05                  # hai ứng viên đầu cách nhau ít hơn thế thì ghi rõ là khó phân biệt
SO_CHAM_TOI_DA = 200            # số sản phẩm chung nhiều từ nhất được chấm điểm cho mỗi dòng


def _tu_khoa_ten(ten: str) -> TuKhoa:
    tu, noi = _tach(ten)
    return TuKhoa(frozenset(tu), noi)


def _khoa_chi_muc(t: str) -> str:
    """Khoá chỉ mục: từ dài từ 3 ký tự khớp theo tiền tố nên gom theo 3 ký tự đầu; từ 2 ký tự chỉ khớp nguyên từ."""
    return t[:3]


class _DanhMucGanDung:
    """Danh mục đã tách sẵn để chấm nhiều dòng mà không tách lại tên từng sản phẩm."""

    def __init__(self, san_pham: list[dict[str, Any]]) -> None:
        self._sp = [(p, tap_ten(p.get("name", "")), _tu_khoa_ten(p.get("name", ""))) for p in san_pham]
        self._chi_muc: dict[str, set[int]] = {}
        self._nho: dict[tuple[str, str], list[dict[str, Any]]] = {}     # hoá đơn lặp cùng một tên hàng nhiều dòng
        for i, (_, tap, _) in enumerate(self._sp):
            for t in tap:
                self._chi_muc.setdefault(_khoa_chi_muc(t), set()).add(i)

    def ung_vien(self, ten_dong: str, dv_dong: str) -> list[dict[str, Any]]:
        khoa = (_chuan(ten_dong), _chuan(dv_dong))
        if khoa not in self._nho:
            self._nho[khoa] = self._tinh(ten_dong, dv_dong)
        return [dict(u) for u in self._nho[khoa]]

    def _tinh(self, ten_dong: str, dv_dong: str) -> list[dict[str, Any]]:
        """
        Tối đa `UNG_VIEN_TOI_DA` sản phẩm có tên gần với `ten_dong`, điểm trong [0, 1]. Điểm là trung bình điều hoà của độ phủ hai chiều
        (từ của dòng trên tên sản phẩm, và ngược lại), để một tên ngắn như "Dầu" không khớp cao với mọi thứ có chữ "dầu".
        """
        tk_dong = _tu_khoa_ten(ten_dong)
        if len(tk_dong.co_so) < 2:      # tên một từ ("Dầu") gần với mọi thứ cùng chữ: gợi ý lúc đó là đoán, không phải gợi ý
            return []
        tap_dong = tap_ten(ten_dong)
        # Chỉ chấm những sản phẩm chung nhiều khoá nhất với dòng: danh mục 20.000 dòng mà dòng nào cũng có chữ "dầu" thì chấm hết là chậm.
        dem: Counter[int] = Counter()
        for k in {_khoa_chi_muc(t) for t in tk_dong.co_so | set(tk_dong.noi)}:
            dem.update(self._chi_muc.get(k, ()))
        gan = sorted(dem, key=lambda i: (-dem[i], i))[:SO_CHAM_TOI_DA]
        cham = []
        for i in gan:
            p, tap_sp, tk_sp = self._sp[i]
            xuoi, nguoc = diem_khop_tap(tk_dong, tap_sp), diem_khop_tap(tk_sp, tap_dong)
            diem = 0.0 if xuoi + nguoc == 0 else 2 * xuoi * nguoc / (xuoi + nguoc)
            if diem >= DIEM_UNG_VIEN_TOI_THIEU:
                cham.append((round(diem, 3), i, p))
        cham.sort(key=lambda x: (-x[0], x[1]))      # hoà điểm thì theo thứ tự danh mục: kết quả tất định
        ra = []
        for diem, _, p in cham[:UNG_VIEN_TOI_DA]:
            a, b = _chuan(dv_dong), _chuan(p.get("unit", ""))
            ra.append({"ref": p.get("ref"), "code": p.get("code"), "name": p.get("name"), "unit": p.get("unit"), "score": diem,
                       "unit_differs": bool(a and b and a != b)})
        return ra


def khop_hang(dong: list[dict[str, Any]], san_pham: list[dict[str, Any]], chieu: str) -> list[dict[str, Any]]:
    """
    Mỗi dòng hoá đơn -> `exact_code`, `exact_name` hoặc `none`. Không tự chọn ứng viên gần đúng, không quy đổi đơn vị.

    Dòng `none` có thêm `candidates`: tối đa ba sản phẩm tên gần giống kèm điểm (#376), để người duyệt chọn. Có ứng viên KHÔNG đổi
    `status`: nhầm mã hàng là thứ khách đang khổ, nên máy chỉ gợi ý, người quyết.

    Hoá đơn MUA: mã trên hoá đơn là mã của BÊN BÁN, trùng mã trong kho mà khác tên thì là hai thứ khác nhau; chỉ nhận mã khi tên cũng trùng.
    """
    theo_ma: dict[str, list[dict[str, Any]]] = {}
    theo_ten: dict[str, list[dict[str, Any]]] = {}
    theo_cap: dict[tuple[str, str], list[dict[str, Any]]] = {}      # tra thẳng theo (mã, tên): danh mục lớn không thành phép so từng đôi
    for p in san_pham:
        theo_cap.setdefault((_chuan(p.get("code", "")), _chuan(p.get("name", ""))), []).append(p)
        if _chuan(p.get("code", "")):
            theo_ma.setdefault(_chuan(p["code"]), []).append(p)
        theo_ten.setdefault(_chuan(p.get("name", "")), []).append(p)
    gan_dung: Optional[_DanhMucGanDung] = None      # dựng lười: hoá đơn khớp hết thì không tốn công tách danh mục
    ra = []
    for d in dong:
        ma = theo_ma.get(_chuan(d.get("code", "")), []) if _chuan(d.get("code", "")) else []
        ten = theo_ten.get(_chuan(d.get("name", "")), []) if _chuan(d.get("name", "")) else []
        chon: Optional[dict[str, Any]] = None
        kieu, ly_do = "none", "Không có mã hay tên trùng khớp."
        if chieu == "ban" and len(ma) == 1:
            chon, kieu, ly_do = ma[0], "exact_code", "Trùng mã."
        elif chieu == "ban" and len(ma) > 1:
            ly_do = "Mã trùng với nhiều sản phẩm."
        elif ma and len(chung := theo_cap.get((_chuan(d.get("code", "")), _chuan(d.get("name", ""))), [])) == 1:
            chon, kieu, ly_do = chung[0], "exact_code", "Trùng cả mã và tên."
        elif len(ten) == 1:
            chon, kieu, ly_do = ten[0], "exact_name", "Trùng tên."
        elif len(ten) > 1:
            ly_do = "Tên trùng với nhiều sản phẩm."
        elif ma:
            ly_do = "Trùng mã nhưng khác tên: mã trên hoá đơn mua là mã của bên bán."
        if chon is not None:
            a, b = _chuan(d.get("unit", "")), _chuan(chon.get("unit", ""))
            if a and b and a != b:
                ly_do = f"Đơn vị tính khác ({d.get('unit')!r} và {chon.get('unit')!r}): không tự quy đổi."
                chon, kieu = None, "none"
            elif not (a and b):
                ly_do += " Thiếu đơn vị tính ở một bên: người duyệt kiểm."
        muc: dict[str, Any] = {"index": d.get("index"), "status": kieu, "ref": None if chon is None else chon.get("ref"), "reason": ly_do}
        if kieu == "none":
            gan_dung = gan_dung or _DanhMucGanDung(san_pham)
            uv = gan_dung.ung_vien(d.get("name", ""), d.get("unit", ""))
            muc["candidates"] = uv
            if uv:
                muc["reason"] = ly_do + f" Có {len(uv)} sản phẩm tên gần giống để người duyệt chọn."
                if len(uv) > 1 and uv[0]["score"] - uv[1]["score"] < SAT_NUT:
                    muc["reason"] += " Hai ứng viên đầu điểm gần bằng nhau: cần xem kỹ."
        ra.append(muc)
    return ra
