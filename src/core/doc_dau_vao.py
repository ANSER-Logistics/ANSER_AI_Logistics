"""
src/core/doc_dau_vao.py — đọc ĐẦU VÀO của tool từ chính câu người dùng, bằng mã.

VÌ SAO (BR-04 §5.2, BR-05; chủ dự án chốt 28/10/2026)
-----------------------------------------------------
Chốt neo số liệu (`guard_answer`) soi CÂU TRẢ LỜI so với KẾT QUẢ tool. Nó mù
trước lỗi ở chiều ngược lại: model CHÉP SAI ĐẦU VÀO rồi tool tính đúng trên số
sai. Đo được trên vLLM thật: hoá đơn hai dòng 5.000.000 + 500.000, model gửi
cho `vat` đúng MỘT dòng, Brain trả lời "tổng thực tế 5.500.000đ" kèm "kết quả
từ công cụ VAT" — sai mà trông có nguồn.

Hai cách, áp TUỲ TRƯỜNG HỢP:

  B — mã bóc thay model, khi câu có cấu trúc đọc được:
      `tach_hoa_don`  hoá đơn dán (JSON, hoặc các dòng "tên: số")  -> `vat`
      `tach_loi_chao` nhiều lời chào giá trong câu                -> `carrier_selection`
  A — lưới cho mọi trường hợp còn lại (`so_tien_bi_bo_sot`): mọi số tiền người
      dùng đưa ra phải có mặt trong tham số gửi cho tool. Thiếu thì KHÔNG chạy
      tool, hỏi lại đích danh số bị bỏ sót.

Mọi hàm ở đây là mã tất định, không gọi model, không đụng mạng — chỉ thư viện
chuẩn, để test được ở mọi máy.

A soát HAI CHIỀU (bổ sung 28/10 sau lần chạy thật):
  - `so_tien_bi_bo_sot`          số trong câu không có trong tham số -> chép THIẾU
  - `so_tien_khong_co_trong_cau` số tiền trong tham số không có trong câu -> BỊA
Số đọc được cả viết bằng chữ ("năm triệu rưỡi", "hai trăm nghìn") lẫn kiểu nói
tắt ("5 triệu rưỡi", "12tr5", "5 triệu 200 nghìn").

`co_so_thue` đọc câu nói giá ĐÃ GỒM hay CHƯA GỒM VAT. Không nói rõ thì `vat`
hỏi lại (chủ dự án chốt 28/10): hiểu sai chỗ này là lệch nguyên khoản thuế.

GIỚI HẠN, CÓ CHỦ ĐÍCH
---------------------
- Số chữ chỉ được coi là TIỀN khi có đơn vị nghìn/triệu/tỷ ("năm trăm" trơn,
  "năm 2026" không phải tiền).
- `tach_*` chỉ nhận dạng câu có cấu trúc rõ. Không nhận ra thì trả None/[] và
  tầng trên giữ nguyên tham số của model — không đoán.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date
from typing import Any, TypeGuard

from src.core.so_bang_chu import so_bang_chu
from src.core.utils import hom_nay_vn
from src.core.vat_catalog import (
    CHUA_XAC_DINH,
    DUOC_GIAM,
    HIEU_LUC_DEN,
    KHONG_GIAM,
    bang_tra_con_hieu_luc,
    phan_loai_thue_suat,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Đọc số tiền
# ---------------------------------------------------------------------------

# Đơn vị nhân. "tr" phải đứng riêng (\b) để không nuốt chữ "trả", "trong".
_HE_SO = {
    "tỷ": 1_000_000_000, "ty": 1_000_000_000,
    "triệu": 1_000_000, "trieu": 1_000_000, "tr": 1_000_000,
    "nghìn": 1_000, "ngàn": 1_000, "nghin": 1_000, "ngan": 1_000, "k": 1_000,
}
_DON_VI_TIEN = r"đồng|dong|vnđ|vnd|đ|d"

_SO = re.compile(
    r"(?<![\w.,/])"                                   # không dính vào số/chữ phía trước
    r"(?P<so>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)"
    r"(?![\d/])"                                      # không phải mảnh ngày "20/12"
    r"(?:\s*(?P<dv>tỷ|ty|triệu|trieu|tr|nghìn|ngàn|nghin|ngan|k|" + _DON_VI_TIEN + r")"
    # Nói tắt sau đơn vị: "5 triệu rưỡi", "12tr5", "5 triệu 2." — chữ số lẻ chỉ
    # nhận khi đứng cuối cụm, nên "5 triệu 2 chuyến" không thành 5.200.000.
    r"(?:\s*(?P<ruoi>rưỡi|ruoi)"
    r"|\s*(?P<le>\d{1,3})(?=\s*(?:$|[,;!?)\n]|\.(?!\d)|đồng|dong|đ(?!\w))))?"
    r")?"
    r"(?![\wđ%])",                                    # đơn vị là trọn từ; loại "8%"
    re.IGNORECASE,
)


def _thanh_so(chuoi: str, dv: str | None) -> int | None:
    nhom_nghin = re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", chuoi)
    he_so = _HE_SO.get((dv or "").lower())
    if he_so:
        # Có nhóm nghìn thì dấu là dấu NGĂN NGHÌN: "1.500 nghìn" = 1.500.000.
        # Không có thì là dấu thập phân: "5,4 triệu", "1.5 tỷ".
        gia_tri = (float(re.sub(r"[.,]", "", chuoi)) if nhom_nghin
                   else float(chuoi.replace(",", ".")))
        return round(gia_tri * he_so)
    if nhom_nghin:
        return int(re.sub(r"[.,]", "", chuoi))                  # "12.500.000"
    if dv:                                                       # "500000đ"
        return int(float(chuoi.replace(",", "."))) if "." not in chuoi and "," not in chuoi else None
    if chuoi.isdigit() and len(chuoi) >= 5 and not chuoi.startswith("0"):
        return int(chuoi)                                        # số trần trong JSON dán kèm
    return None                                                  # "3 cái", "2026", "40 feet"


def _gia_tri(m: re.Match) -> int | None:
    v = _thanh_so(m.group("so"), m.group("dv"))
    he_so = _HE_SO.get((m.group("dv") or "").lower())
    if v is None or not he_so:
        return v
    if m.group("ruoi"):
        return v + he_so // 2                                     # "5 triệu rưỡi"
    if m.group("le"):
        le = m.group("le")
        return v + int(le) * he_so // 10 ** len(le)               # "12tr5", "5 triệu 200"
    return v


def doc_so_tien(cau: str) -> list[int]:
    """
    Mọi số tiền trong câu, theo thứ tự xuất hiện (VND, số nguyên).

    Nhận: "12.500.000 đồng", "7.450.000đ", "5 triệu", "5,4 triệu", "15tr", "500k",
    "28.500 đồng/lít", số trần >= 5 chữ số (JSON dán kèm); nói tắt "5 triệu
    rưỡi", "12tr5", "5 triệu 200 nghìn"; chữ "năm triệu rưỡi", "hai trăm nghìn".
    Bỏ: phần trăm ("8%"), ngày ("20/12", "26/10/2026"), năm, số lượng ("3 cái"),
    số bắt đầu bằng 0 (điện thoại, mã).
    """
    q = unicodedata.normalize("NFC", cau or "")
    ra: list[tuple[int, int]] = []
    truoc: re.Match | None = None
    for m in _SO.finditer(q):
        v = _gia_tri(m)
        if not v or v <= 0:
            truoc = None
            continue
        # "5 triệu 200 nghìn" là MỘT khoản: gộp khi chỉ cách nhau khoảng trắng và
        # đơn vị sau nhỏ hơn đơn vị trước.
        hs = _HE_SO.get((m.group("dv") or "").lower())
        hs_truoc = (
            _HE_SO.get((truoc.group("dv") or "").lower())
            if truoc is not None else None
        )
        # `truoc is not None` nhắc lại ở điều kiện dưới: `hs_truoc` đã hàm ý nó,
        # nhưng bộ kiểm kiểu không suy được, mà `truoc.end()` thì cần biết chắc.
        if (hs and hs_truoc and truoc is not None
                and hs < hs_truoc and v < hs_truoc
                and not q[truoc.end():m.start()].strip()):
            ra[-1] = (ra[-1][0], ra[-1][1] + v)
            truoc = None
            continue
        ra.append((m.start(), v))
        truoc = m
    ra.extend(so_bang_chu(q))
    return [v for _, v in sorted(ra, key=lambda x: x[0])]


# ---------------------------------------------------------------------------
# A — chốt neo đầu vào
# ---------------------------------------------------------------------------

def _so_trong_tham_so(args: Any) -> set[int]:
    """Mọi con số trong tham số, cộng tích đơn giá × số lượng của từng dòng hàng."""
    gom: set[int] = set()

    def di(x: Any) -> None:
        if isinstance(x, bool):
            return
        if isinstance(x, (int, float)):
            gom.add(round(x))
        elif isinstance(x, dict):
            gia = x.get("price")
            sl = x.get("qty")
            if isinstance(gia, (int, float)) and isinstance(sl, (int, float)) \
                    and not isinstance(gia, bool) and not isinstance(sl, bool):
                gom.add(round(gia * sl))     # người dùng hay viết thành tiền của dòng
            # Tạm tính của cả danh sách dòng hàng: hoá đơn hay ghi sẵn `subtotal` (tổng các dòng, chưa thuế). Nó KHÔNG có ô riêng ở tool `vat` nên model
            # không chép, nhưng nó không bị bỏ sót: nó bằng tổng các dòng đã có trong tham số. Dòng nào bị bỏ thì tổng lệch và số đó vẫn bị báo (#261/T4).
            dong = x.get("items")
            if isinstance(dong, list) and len(dong) >= 2:
                tong, du = 0.0, True
                for d in dong:
                    g = d.get("price") if isinstance(d, dict) else None
                    q = d.get("qty") if isinstance(d, dict) else None
                    if isinstance(g, (int, float)) and isinstance(q, (int, float)) and not isinstance(g, bool) and not isinstance(q, bool):
                        tong += g * q
                    else:
                        du = False
                if du:
                    gom.add(round(tong))
            for v in x.values():
                di(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                di(v)

    di(args)
    return gom


def so_tien_bi_bo_sot(cau: str, args: dict) -> list[int]:
    """
    Số tiền có trong câu người dùng mà KHÔNG có mặt trong tham số gửi cho tool.

    Rỗng = tham số phủ đủ mọi số người dùng đưa ra. Không rỗng = model chép
    thiếu hoặc chép sai — chạy tool lúc này là tính đúng trên đầu vào sai.
    """
    co = _so_trong_tham_so(args)
    thieu: list[int] = []
    for v in doc_so_tien(cau):
        if v not in co and v not in thieu:
            thieu.append(v)
    return thieu


# Khoá mang SỐ TIỀN trong tham số của `vat` / `quote`. Chiều "bịa" chỉ soi các
# khoá này: `qty`, `%`, `fuel_sensitivity` không phải tiền và người dùng hay
# nói theo đơn vị khác ("5 tấn" -> 5000 kg).
_KHOA_TIEN = {
    "price", "stated_total", "carrier_cost", "current_fuel_price",
    "fuel_baseline_price", "min_margin_amount", "amount",
}


def so_tien_khong_co_trong_cau(cau: str, args: dict, bo_qua: tuple[str, ...] = ()) -> list[int]:
    """
    Số tiền model ĐIỀN vào tham số mà người dùng KHÔNG hề đưa — chiều ngược của
    `so_tien_bi_bo_sot`. Không rỗng = model bịa hoặc chép sai chữ số; chạy tool
    lúc này là tính đúng trên một con số không có nguồn.

    Đơn giá của dòng hàng được chấp nhận khi chính nó HOẶC thành tiền
    (đơn giá × số lượng) có trong câu. `bo_qua`: khoá cấp cao do MÃ điền (ví dụ
    `items` sau khi cách B bóc), không phải model.
    """
    trong_cau = set(doc_so_tien(cau))
    bia: list[int] = []

    def la_so(x: Any) -> TypeGuard[float]:
        """`TypeGuard` chứ không phải `bool`: hàm này là cổng thu hẹp kiểu duy
        nhất trước khi `gia * sl` và `ghi(gia)` chạy. Khai `bool` thì bộ kiểm
        kiểu không biết `gia` đã là số, nên không bắt được nếu có ai bỏ cổng.

        `not isinstance(x, bool)` vì `True` là `int` trong Python — `price: true`
        trong JSON hoá đơn bẩn sẽ thành 1 đồng chứ không phải lỗi.
        """
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    def ghi(v: float) -> None:
        v = round(v)
        if v > 0 and v not in trong_cau and v not in bia:
            bia.append(v)

    def di(x: Any) -> None:
        if isinstance(x, dict):
            gia, sl = x.get("price"), x.get("qty")
            if la_so(gia) and not (la_so(sl) and round(gia * sl) in trong_cau):
                ghi(gia)
            for k, v in x.items():
                if k in _KHOA_TIEN and k != "price" and la_so(v):
                    ghi(v)
                elif isinstance(v, (dict, list, tuple)):
                    di(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                di(v)

    di({k: v for k, v in (args or {}).items() if k not in bo_qua})
    return bia


# ---------------------------------------------------------------------------
# Giá đã gồm VAT hay chưa — câu hỏi nghiệp vụ, mã KHÔNG đoán
# ---------------------------------------------------------------------------

_DA_GOM_VAT = re.compile(
    r"(?:đã|da)\s+(?:bao\s+)?(?:gồm|gom|có|co|tính|tinh)\s+(?:cả\s+|ca\s+)?(?:thuế|thue|vat|gtgt)"
    r"|(?:bao\s+gồm|bao\s+gom|gồm|gom)\s+(?:cả\s+|ca\s+)?(?:thuế|thue|vat|gtgt)"
    r"|sau\s+(?:thuế|thue|vat)|incl\.?\s*vat|giá\s+có\s+vat",
    re.IGNORECASE,
)
_CHUA_GOM_VAT = re.compile(
    r"(?:chưa|chua|không|khong)\s+(?:bao\s+)?(?:gồm\s+|gom\s+|có\s+|co\s+|tính\s+|tinh\s+)?"
    r"(?:cả\s+|ca\s+)?(?:thuế|thue|vat|gtgt)"
    r"|trước\s+(?:thuế|vat)|truoc\s+(?:thue|vat)|excl\.?\s*vat",
    re.IGNORECASE,
)
# Hoá đơn GTGT ghi riêng một dòng tiền thuế ("VAT: 650.000", khoá JSON "vat")
# -> các dòng hàng là giá trước thuế.
_DONG_THUE_RIENG = re.compile(
    r"(?:^|[\n;{,\"'])\s*(?:tiền\s+)?(?:thuế|thue|vat|gtgt|tax)[^:\n\"'=%]{0,20}[\"']?\s*[:=]\s*\d[\d.,]*(?!\s*%)\s*(?:$|[\n;,}đdv])",
    re.IGNORECASE,
)

# Câu hỏi lại — cũng là MỐC để nhận ra câu trả lời ở lượt sau.
MOC_HOI_THUE = "là giá chưa gồm VAT hay đã gồm VAT"
CAU_HOI_THUE = (
    f"Các số tiền trên hoá đơn {MOC_HOI_THUE}? Bạn trả lời \"chưa gồm VAT\" "
    "hoặc \"đã gồm VAT\" là tôi tính tiếp ngay — hiểu sai chỗ này là lệch "
    "nguyên khoản thuế."
)


# Câu hỏi "bảng tra đã hết hạn" (`cau_hoi_bang_het_han`) — MỐC để nhận ra câu trả lời ở lượt sau (#395).
MOC_HOI_BANG_HET_HAN = "nên tôi không dùng nó để gợi ý mức 8%"
# Câu trả lời cho câu hỏi đó được viết lại thành dòng chuẩn trước khi ghép với hoá đơn, vì hai lẽ: ngày trả lời trơn ("01/12/2026") không
# kèm từ "lập hoá đơn" nên `ngay_lap_tu_cau` bỏ qua; và lời trả lời SAU phải thắng mức hay ngày đã ghi trong hoá đơn gốc, không thì hai
# giá trị trái nhau và Brain hỏi lại mãi.
_DONG_NGAY_DA_CHON = "Người dùng cho biết hoá đơn lập ngày "
_DONG_MUC_DA_CHON = "Người dùng chọn thuế suất "
_RE_NGAY_DA_CHON = re.compile(rf"^{_DONG_NGAY_DA_CHON}(\d{{2}})/(\d{{2}})/(\d{{4}})$", re.MULTILINE)
_RE_MUC_DA_CHON = re.compile(rf"^{_DONG_MUC_DA_CHON}(8|10)%$", re.MULTILINE)
# Số 8 hay 10 trong câu trả lời chỉ là mức thuế khi kèm "%" hoặc đứng ngay sau chữ chỉ mức, hay cả câu chỉ có nó. "tháng 10", "ngày 10" không phải.
_MUC_TRONG_TRA_LOI = re.compile(
    r"(?<!\w)(?:mức|muc|suất|suat|thuế|thue|vat|gtgt|tính|tinh|áp|ap|chọn|chon|lấy|lay|dùng|dung|theo)\s*(8|10)(?!\d|[.,]\d)(?!\s*(?:ngày|ngay|hôm|hom|tháng|thang|năm|nam)(?!\w))"
    r"(?:\s*(?:%|phần\s+trăm|phan\s+tram))?"
    r"|(?<![\d.,])(8|10)(?!\d|[.,]\d)\s*(?:%|phần\s+trăm|phan\s+tram)"
    r"|^\s*(8|10)(?=\s*[.!]?\s*$)",
    re.IGNORECASE,
)
_NGAY_TRA_LOI_CHU = re.compile(r"(?<!\d)(\d{1,2})\s*(?:tháng|thang)\s*(\d{1,2})\s*(?:năm|nam)\s*(\d{4})(?!\d)", re.IGNORECASE)
# Ngày thiếu năm ("1/12", "ngày 10 tháng 10", "1/12/26", "hôm nay"): nhận là đang trả lời nhưng chưa đủ, để hỏi lại mà không mất hoá đơn.
_NGAY_THIEU = re.compile(
    r"(?<![\d/.\-])\d{1,2}\s*[/.\-]\s*\d{1,4}(?:\s*[/.\-]\s*\d{2})?(?![\d/])(?!\s*%)"
    r"|(?<!\w)(?:ngày|ngay|hôm|hom|mùng|mồng|tháng|thang)\s*\d{1,2}(?!\d)(?!\s*(?:%|phần|phan))"
    r"|(?<!\w)(?:năm|nam)\s*\d{2,4}(?!\d)"
    r"|(?<!\w)(?:hôm|hom)\s+(?:nay|qua)(?!\w)",
    re.IGNORECASE,
)
# "giảm" chỉ là chữ đệm khi đi ngay với thuế hay mức: "giảm cho mình 10%" là xin chiết khấu, không phải chọn mức thuế.
_GIAM_THUE = re.compile(r"(?<!\w)(?:giảm|giam)(?=\s+(?:thuế|thue|vat|gtgt|còn|con)(?!\w))", re.IGNORECASE)
# Chữ được phép đi kèm một câu trả lời. Còn chữ nào khác thì coi là câu mới, không ghép: một hoá đơn khác dán vào không được nhập vào hoá
# đơn cũ, và "không phải 10%" không được đọc thành "10%".
_CHU_DEM_TRA_LOI = re.compile(
    r"(?<!\w)(?:hoá|hóa|hoa|đơn|don|hđ|hd|này|nay|đó|do|trên|tren|lập|lap|xuất|xuat|ghi|vào|vao|ngày|ngay|hôm|hom|tháng|thang|năm|nam"
    r"|thuế|thue|suất|suat|vat|gtgt|mức|muc|tính|tinh|áp|ap|theo|dùng|dung|lấy|lay|chọn|chon|còn|con|phần|phan|trăm|tram|là|la|thì|thi|được|duoc"
    r"|của|cua|tôi|toi|mình|minh|em|anh|chị|chi|bạn|ban|giúp|giup|cho|với|voi|cứ|cu|thế|the|thôi|thoi|nhé|nhe|nha|nhá|ạ|dạ|da|ừ|uh|um|vâng|vang"
    r"|ok|oke|okie|đi|di|luôn|luon|vậy|vay|ơi|oi|cảm|cám|cam|ơn|on)(?!\w)",
    re.IGNORECASE,
)


# "theo kế toán" là chữ đệm; "nên" chỉ là chữ đệm khi đã cho ngày lập và không phải câu hỏi: "nên tính 10%?" không phải đã chọn mức.
_THEO_KE_TOAN = re.compile(r"(?<!\w)theo\s+(?:kế toán|ke toan)(?!\w)", re.IGNORECASE)
_NEN = re.compile(r"(?<!\w)(?:nên|nen)(?!\w)", re.IGNORECASE)


def _doc_tra_loi_bang_het_han(cau: str) -> str | None:
    """
    Câu trả lời cho `cau_hoi_bang_het_han` -> các dòng chuẩn để ghép vào hoá đơn.

    None: không phải câu trả lời. Chuỗi rỗng: đang trả lời nhưng ngày thiếu năm, không thêm gì (hoá đơn gốc sẽ được hỏi lại).
    Nhận một ngày lập, một mức 8% hoặc 10%, hoặc cả hai, kèm chữ đệm. Hai ngày, hai mức, ngày không có thật hay còn chữ khác thì không nhận.
    """
    q = unicodedata.normalize("NFC", cau or "")
    ngay: set[date] = set()
    for mau, thu_tu in ((_NGAY_TRA_LOI_CHU, "dmy"), (_NGAY_THANG_NAM, "dmy"), (_NGAY_ISO, "ymd")):
        for m in mau.finditer(q):
            a, b, c = (int(g) for g in m.groups())
            d, mo, y = (a, b, c) if thu_tu == "dmy" else (c, b, a)
            try:
                ngay.add(date(y, mo, d))
            except ValueError:
                return None
        q = mau.sub(" ", q)
    q, thieu_nam = _NGAY_THIEU.subn(" ", q)
    q = _THEO_KE_TOAN.sub(" ", _GIAM_THUE.sub(" ", q))
    if ngay and "?" not in q:
        q = _NEN.sub(" ", q)
    muc = {next(g for g in m.groups() if g) for m in _MUC_TRONG_TRA_LOI.finditer(q)}
    con_lai = _CHU_DEM_TRA_LOI.sub(" ", _MUC_TRONG_TRA_LOI.sub(" ", q))
    if re.sub(r"[\s,.;:!?()\"'\-]+", "", con_lai) or len(ngay) > 1 or len(muc) > 1 or not (ngay or muc or thieu_nam):
        return None
    dong = [f"{_DONG_NGAY_DA_CHON}{d:%d/%m/%Y}" for d in ngay] + [f"{_DONG_MUC_DA_CHON}{m}%" for m in muc]
    return "\n".join(dong)


def co_so_thue(cau: str) -> str | None:
    """
    "chua_gom" | "da_gom" | None. None = câu không nói, hoặc nói cả hai chiều
    (mâu thuẫn) — tầng trên hỏi lại, không đoán.
    """
    q = unicodedata.normalize("NFC", cau or "")
    # "chưa gồm VAT" chứa "gồm VAT": soát chiều phủ định trước rồi xoá nó đi.
    chua = bool(_CHUA_GOM_VAT.search(q) or _DONG_THUE_RIENG.search(q))
    da = bool(_DA_GOM_VAT.search(_CHUA_GOM_VAT.sub(" ", q)))
    if chua == da:
        return None
    return "chua_gom" if chua else "da_gom"


# Người dùng hay dán lại cả hoá đơn khi trả lời câu hỏi thuế. Ghép nguyên văn vào hoá đơn trước thì tiền hàng và thuế bị cộng đôi (#400).
# Luật giữ cho an toàn: không sửa tin mới. Ở phần cũ CHỈ che các con số tiền bằng "…" cùng độ dài, khi tin mới chép lại y nguyên mọi dòng có
# tiền. Chữ, ngày và vị trí của chúng giữ nguyên, nên ngày lập và mức thuế vẫn đọc như trước. Gõ lại bằng chữ khác thì giữ cách ghép cũ.
# "thêm", "nữa" trên một dòng không có tiền nghĩa là người dùng đang cộng thêm khoản ("thêm một dòng:"); "thêm VAT", "thêm 10%" là nói về thuế.
_CONG_THEM = re.compile(r"(?<!\w)(?:thêm|bổ sung|nữa)(?!\w)(?!\s*(?:vat|gtgt|thuế|\d+\s*%))")
# Một chuyến, đợt, đơn hay xe KHÁC thì các dòng giống hệt là khoản mới. Đòi danh từ đứng trước để "thứ hai" (thứ trong tuần) không bị tính.
_CHUYEN_KHAC = re.compile(r"(?<!\w)(?:(?:chuyến|đợt)\s+(?:thứ\s+)?(?:[2-9]|hai|ba)|(?:chuyến|đợt|đơn|hoá đơn|hóa đơn|xe)\s+thứ\s+(?:[2-9]|hai|ba|tư|năm))"
                          r"(?!\w|[.,/]\d)(?!\s*chiều)")


def _chuan_dong(dong: str) -> str:
    """Dạng để so hai dòng: chữ thường, gộp khoảng trắng, bỏ gạch đầu dòng và dấu câu cuối."""
    return " ".join(unicodedata.normalize("NFC", dong).lower().split()).lstrip("-•*+ ").rstrip(" ,.")


def _che_tien_da_dan_lai(cu: str, moi: str) -> str:
    """`cu` với số tiền đã được che, nếu `moi` chép lại y nguyên mọi dòng có tiền của `cu` (";" cũng ngăn dòng). Không thì trả `cu` nguyên vẹn."""
    dong_cu = re.split(r"([\n;])", cu)          # [dòng, dấu ngăn, dòng, ...]
    con_lai = [c for c in map(_chuan_dong, re.split(r"[\n;]", moi)) if c]
    da_co = set(map(_chuan_dong, dong_cu[::2]))
    if any((_CONG_THEM.search(c) or _CHUYEN_KHAC.search(c)) and c not in da_co and not doc_so_tien(c) for c in con_lai):
        return cu
    for i in range(0, len(dong_cu), 2):
        if not doc_so_tien(dong_cu[i]):
            continue
        chuan = _chuan_dong(dong_cu[i])
        if chuan not in con_lai:
            return cu
        con_lai.remove(chuan)                   # mỗi dòng của tin mới chỉ khớp một dòng cũ
        che = _SO.sub(lambda m: "…" * len(m.group(0)) if _gia_tri(m) else m.group(0), dong_cu[i])
        if doc_so_tien(che):                    # số viết bằng chữ: không che được thì không sửa gì
            return cu
        dong_cu[i] = che
    return "".join(dong_cu)


def _ghep_chuoi_hoi_thue(chuoi: list[tuple[str, str]]) -> str:
    """Các tin của người dùng từ cũ tới mới, mỗi tin kèm câu hỏi nó trả lời -> một câu đủ dữ liệu."""
    phan: list[str] = []
    for tin, cau_hoi in chuoi:
        if not phan:
            phan = [tin]
        elif MOC_HOI_BANG_HET_HAN in cau_hoi:
            doc = _doc_tra_loi_bang_het_han(tin)
            # None: không phải câu trả lời, là một tin mới (hoá đơn khác) -> chuỗi bắt đầu lại từ đây.
            phan = [tin] if doc is None else phan + [doc]
        else:
            phan = [_che_tien_da_dan_lai("\n".join(phan), tin), tin]
    return "\n".join(p for p in phan if p)


def noi_tra_loi_hoi_thue(cau: str, history: list[dict] | None) -> str | None:
    """
    Lượt trước Brain hỏi `CAU_HOI_THUE` (giá đã gồm VAT chưa), câu hỏi thuế suất (8% hay 10%) hoặc câu
    "bảng tra đã hết hạn" (ngày lập hay 10%), lượt này người dùng trả lời -> ghép với tin nhắn hoá đơn của lượt trước (và mọi câu trả lời trước đó
    trong cùng chuỗi hỏi), để `vat` chạy lại trên ĐỦ dữ liệu. None khi không phải câu trả lời cho
    câu hỏi đó: trả lời "8%" cho câu hỏi "đã gồm VAT chưa" không phải là trả lời.
    """
    if not history:
        return None
    ds = [m for m in history if isinstance(m, dict)]
    for i in range(len(ds) - 1, -1, -1):
        if ds[i].get("role") != "assistant":
            continue
        noi = str(ds[i].get("content") or "")
        tra_loi: str | None
        if MOC_HOI_BANG_HET_HAN in noi:
            tra_loi = _doc_tra_loi_bang_het_han(cau)
        elif MOC_HOI_THUE in noi:
            tra_loi = cau if co_so_thue(cau) is not None else None
        elif MOC_HOI_THUE_SUAT in noi:
            tra_loi = cau if _muc_noi(cau, vua_hoi=True) is not None else None
        else:
            return None
        if tra_loi is None:
            return None
        # Đi ngược qua các cặp (người dùng, câu hỏi lại) liền nhau để tới tin nhắn hoá đơn gốc, rồi ghép xuôi.
        chuoi: list[tuple[str, str]] = [(cau, noi)]
        j = i - 1
        while j >= 0:
            if ds[j].get("role") == "user":
                truoc = ds[j - 1] if j >= 1 else None
                noi_truoc = str(truoc.get("content") or "") if truoc and truoc.get("role") == "assistant" else ""
                chuoi.append((str(ds[j].get("content") or ""), noi_truoc))
                if any(moc in noi_truoc for moc in (MOC_HOI_THUE, MOC_HOI_THUE_SUAT, MOC_HOI_BANG_HET_HAN)):
                    j -= 2
                    continue
                return _ghep_chuoi_hoi_thue(chuoi[::-1])
            j -= 1
        return None
    return None


TOOL_DOC_TU_CAU = ("vat", "quote", "carrier_selection")

# ---------------------------------------------------------------------------
# Ngày lập hoá đơn của `vat` (A15 / BR-43; mức 8% chỉ áp tới 31/12/2026)
# ---------------------------------------------------------------------------
# `invoice_date` của `/tools/vat` là NGUỒN của việc kiểm hiệu lực mức 8%, nên phải đến từ câu người dùng, không bao giờ từ model (cùng lý do `fuel_price_as_of`): lược đồ tool phơi
# trường này cho model, và một ngày model điền cho đủ khuôn ("2026-12-01" cho một hoá đơn lập 05/01/2027) làm phép kiểm hết hiệu lực trôi qua im lặng, đúng loại lỗi không có
# triệu chứng. Trước đó chỗ này chỉ có đường REST (`invoice_date` tuỳ chọn); đường `/chat` không bao giờ truyền ngày.
#
# Chỉ nhận ngày đi KÈM một từ nói tới việc lập hoá đơn ("hoá đơn lập ngày 05/01/2027", "xuất hoá đơn ngày..."), vì một câu hỏi thuế còn nhắc nhiều ngày khác ("áp dụng từ ngày 01/07/2025").
# Có đúng MỘT ngày như vậy thì dùng; không có, hoặc hai ngày khác nhau, thì để trống: `/tools/vat` sẽ cảnh báo "chưa có ngày lập" thay vì mã đoán.
_NGAY_THANG_NAM = re.compile(r"(?<![\d/.\-])(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4})(?![\d/])")
_NGAY_THANG_NAM_CHU = re.compile(r"ngày\s*(\d{1,2})\s*tháng\s*(\d{1,2})\s*năm\s*(\d{4})", re.IGNORECASE)
_NGAY_ISO = re.compile(r"(?<![\d\-])(\d{4})-(\d{2})-(\d{2})(?![\d\-])")
_TU_NOI_LAP_HOA_DON = ("hoá đơn", "hóa đơn", "hoa don", "hđ", "lập", "lap ngay", "xuất hoá", "xuất hóa", "xuat hoa")


def ngay_lap_tu_cau(cau: str) -> str | None:
    """
    Ngày lập hoá đơn (`YYYY-MM-DD`) người dùng nói trong câu, hoặc None khi không có đúng một ngày chắc chắn.

        "hoá đơn lập ngày 05/01/2027, dầu 1.000.000đ"  -> "2027-01-05"
        "xuất hoá đơn ngày 5 tháng 1 năm 2027"         -> "2027-01-05"
        "thuế 8% áp từ ngày 01/07/2025, hoá đơn 10tr"   -> None   (ngày đó là của luật, không đi kèm từ lập hoá đơn)
        "hoá đơn ngày 01/12/2026 và hoá đơn ngày 05/01/2027" -> None (hai ngày: không đoán)
    Ngày không có thật (31/02) bị bỏ. Thứ tự ngày/tháng/năm theo cách viết Việt Nam.
    """
    import datetime as _dt

    for d_, mo_, y_ in reversed(_RE_NGAY_DA_CHON.findall(unicodedata.normalize("NFC", cau or ""))):
        try:
            return _dt.date(int(y_), int(mo_), int(d_)).isoformat()
        except ValueError:
            continue
    ra: set[str] = set()
    tho = cau or ""
    thap = tho.lower()
    for mau, thu_tu in ((_NGAY_THANG_NAM, "dmy"), (_NGAY_THANG_NAM_CHU, "dmy"), (_NGAY_ISO, "ymd")):
        for m in mau.finditer(tho):
            a, b, c = (int(g) for g in m.groups())
            d, mo, y = (a, b, c) if thu_tu == "dmy" else (c, b, a)
            try:
                iso = _dt.date(y, mo, d).isoformat()
            except ValueError:
                continue
            truoc = thap[max(0, m.start() - 40): m.start()]
            if any(t in truoc for t in _TU_NOI_LAP_HOA_DON):
                ra.add(iso)
    return next(iter(ra)) if len(ra) == 1 else None

# Tham số CHÍNH SÁCH GIÁ của `quote` — của công ty, không phải của câu hỏi. BR-05
# chạy lại 28/10: model điền `fuel_sensitivity: 0.05` ở cả hai câu đủ dữ kiện
# (mặc định đã hiệu chỉnh 0,35 — phần điều chỉnh giá dầu nhỏ đi 7 lần) và bịa
# `min_margin_amount: 1000000`. Chủ dự án chốt: câu không nói tới thì MÃ XOÁ để
# tool dùng mặc định, vẫn tính ngay — không hỏi lại.
_CHINH_SACH_TIEN = ("min_margin_amount", "fuel_baseline_price")
_NOI_DO_NHAY_DAU = re.compile(
    r"(?:độ\s+nhạy|do\s+nhay|hệ\s+số|he\s+so)[^.;\n]{0,25}(?:dầu|dau|nhiên\s+liệu|nhien\s+lieu)",
    re.IGNORECASE,
)
_PHAN_TRAM = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")


def bo_chinh_sach_khong_noi_toi(cau: str, args: dict) -> tuple[dict, list[str]]:
    """
    Xoá tham số chính sách giá trong `pricing_rule` mà câu không nói tới.
    Trả (args mới, tên các trường đã xoá).
    """
    luat = args.get("pricing_rule")
    if not isinstance(luat, dict):
        return args, []
    luat = dict(luat)
    bo: list[str] = []
    if "fuel_sensitivity" in luat and not _NOI_DO_NHAY_DAU.search(cau):
        luat.pop("fuel_sensitivity")
        bo.append("fuel_sensitivity")
    tien = set(doc_so_tien(cau))
    for k in _CHINH_SACH_TIEN:
        v = luat.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and round(v) not in tien:
            luat.pop(k)
            bo.append(k)
    return ({**args, "pricing_rule": luat}, bo) if bo else (args, [])


def bien_khong_co_trong_cau(cau: str, args: dict) -> float | None:
    """`base_margin_pct` model điền mà câu không có "N%" nào bằng nó -> trả số
    đó (bịa). Trường bắt buộc, không có mặc định nên không xoá được — hỏi lại."""
    luat = args.get("pricing_rule")
    bien = luat.get("base_margin_pct") if isinstance(luat, dict) else None
    if not isinstance(bien, (int, float)) or isinstance(bien, bool):
        return None
    co = {float(m.group(1).replace(",", ".")) for m in _PHAN_TRAM.finditer(cau)}
    return None if float(bien) in co else float(bien)


# ---------------------------------------------------------------------------
# `vat`: thuế suất do BẢNG TRA quyết, số lượng phải có trong câu (BR-30, 15/11/2026)
# ---------------------------------------------------------------------------
# Khi gọi `vat`, model tự điền `is_reduced_vat` (8% hay 10%) và `qty`. Câu người dùng thường
# không nói cả hai. Thuế suất là một quy tắc pháp lý, không phải thứ đoán từ ngữ cảnh: model
# đọc sai "10 -> 100" hoặc chọn 8% cho một mặt hàng loại trừ thì `vat` vẫn tính ĐÚNG trên đầu
# vào sai, và kết quả trông có nguồn. Số lượng model bịa thì nhân vào mọi dòng.
#
# THUẾ SUẤT: người dùng chọn, mã không tự quyết (chủ dự án chỉ đạo 15/11/2026)
#   Khi bảng tra `vat_catalog` nói một mặt hàng "được giảm" còn 8% (dầu nhớt, cước vận tải...), mã
#   KHÔNG tự đặt 8% và model cũng không được chọn: bảng tra do team tự viết, chưa có kế toán thật
#   soát, và đổi mặc định 10% -> 8% là đổi MỌI con số `vat` trả ra. Nên để người dùng chọn.
#   Năm luật, theo thứ tự cho từng dòng hàng:
#     1. Bảng tra kết luận KHÔNG được giảm (kim loại, rượu bia, viễn thông, tài chính...) -> mã ép
#        `is_reduced_vat = False` (10%), kể cả khi người dùng nói 8%. Có căn cứ pháp lý, chiều an toàn.
#     2. Người dùng NÓI thuế suất ("giảm 8%", "VAT 10%", hoặc trả lời "8%" / "10%" cho câu hỏi dưới)
#        -> MÃ đặt cờ theo lời đó cho mọi dòng chưa bị luật 1 ép. Không để model đọc: model đọc sai
#        "10" thành "100" hay quên đặt cờ thì `vat` vẫn tính đúng trên đầu vào sai.
#     3. Người dùng KHÔNG nói, và có dòng bảng tra nói "được giảm" -> HỎI LẠI ("áp 8% hay 10%?"),
#        không chạy `vat`. Câu hỏi nói rõ căn cứ và cái giá của hai chiều sai.
#     4. Người dùng không nói, bảng tra không có dòng nào "được giảm" hay có lý do cần xác nhận ->
#        gỡ giá trị model điền, tool dùng mặc định 10%. Mức đã dùng luôn hiện ở `tax_rate` từng dòng.
#     5. Người dùng nói 8% hoặc không nói mức, mà bảng tra CHƯA kết luận và có lý do cụ thể (cho vay, vận tải quốc tế...) ->
#        nêu lý do và hỏi lại MỘT lần. Người dùng đã thấy lý do mà vẫn chọn thì tính theo lời họ (luật 2).
#   Lời trả lời cho câu Brain vừa hỏi thắng mức ghi trong hoá đơn gốc, rồi mới tới mức đã chọn ở các lượt trước.
#   Trả lời câu hỏi ở luật 3 và 5 ở lượt sau được ghép với hoá đơn (`noi_tra_loi_hoi_thue`), như câu hỏi
#   "đã gồm VAT chưa". CHƯA làm, cần Body: mặc định theo từng cửa hàng ("cửa hàng này luôn 8%"), vì
#   Brain không lưu thiết lập; Body gửi kèm một trường là đủ, xem đề xuất ở docs/de-xuat-body/.
#
# SỐ LƯỢNG: `qty` khác 1 mà không có số nào đó trong câu (số hoặc chữ) -> hỏi lại, không chạy.
# `qty` bắt buộc ở lược đồ nên không gỡ được như `is_reduced_vat`.
_TU_THUE = r"(?:thuế|thue|vat|gtgt)"
_THUE_8 = re.compile(
    rf"(?:{_TU_THUE}[^.\n]{{0,20}}\b8\s*%|\b8\s*%[^.\n]{{0,20}}{_TU_THUE}"
    rf"|giảm\s+(?:thuế|vat|gtgt)|giam\s+(?:thue|vat)|thuế\s+suất\s+(?:giảm|8\b))",
    re.IGNORECASE,
)
_THUE_10 = re.compile(
    rf"(?:{_TU_THUE}[^.\n]{{0,20}}\b10\s*%|\b10\s*%[^.\n]{{0,20}}{_TU_THUE}|thuế\s+suất\s+10\b)",
    re.IGNORECASE,
)
# Hoá đơn dán vào ĐÃ GHI thuế suất dưới dạng khoá: {"vat_rate": 8}. Đó là người dùng đưa vào, không phải model tự điền (#261, ca T4).
# Chỉ nhận khoá tên thuế đứng trong ngoặc kép: chữ "vat" trơ trong câu đã có `_THUE_8`.
# Mức IN TRÊN hoá đơn khác mức NGƯỜI DÙNG CHỌN (review #363, 12/12 và 14/12): nó chỉ có giá trị ở lượt đang kiểm chính hoá đơn đó. Mức 10 in trên
# hoá đơn luôn được dùng; mức 8 chỉ cho hàng bảng tra xếp "được giảm" (review 22/12). Không theo sang hoá đơn sau qua lịch sử.
# Mức khác 8 và 10 (0%, 5%, không chịu thuế): tool `vat` chưa tính được, nên không tính lại cả tờ (review 22/12).
_KHOA_THUE = ("vat_rate", "vatrate", "vat rate", "vat_percent", "vatpercent", "tax_rate", "taxrate", "tax", "thue_suat", "thuesuat",
              "thue_suat_gtgt", "thue_gtgt", "thuế_suất", "thuế suất", "thuế suất gtgt", "vat")
_THUE_KHOA = re.compile(rf"""["']({"|".join(_KHOA_THUE)})["']\s*:\s*("[^"\n]*"|'[^'\n]*'|[^,{{}}\[\]\s"']+)""", re.IGNORECASE)
_SO_TIEN_CO_NHOM = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
_MA_KHONG_THUE = re.compile(r"\bkct\b|\bkkknt\b|không chịu thuế|khong chiu thue|miễn thuế|mien thue|không thuế|khong thue", re.IGNORECASE)
_CHU_QUANH_MUC = re.compile(r"\b(?:vat|gtgt|thuế|thue|suất|suat)\b|phần trăm|phan tram|[%:()=]", re.IGNORECASE)


def _muc_in(gia_tri: Any) -> str | None:
    """
    Một khoá thuế của hoá đơn ghi mức nào: "8", "10", "khac" (mức tool chưa tính được).
    None = không đọc ra thuế suất (số tiền thuế, "N/A", "-", chữ lạ): coi như hoá đơn không ghi, và hỏi người dùng nếu cần.
    """
    if gia_tri is None or isinstance(gia_tri, bool):
        return None
    s = unicodedata.normalize("NFC", str(gia_tri)).strip().strip("\"'").strip()
    if _MA_KHONG_THUE.search(s):
        return "khac"
    so_tran = _CHU_QUANH_MUC.sub(" ", s).strip()                          # "VAT 8%", "8 phần trăm" -> "8"
    if _SO_TIEN_CO_NHOM.fullmatch(so_tran) or not re.fullmatch(r"\d+(?:[.,]\d+)?", so_tran):
        return None                                                     # "80.000" là tiền thuế, không phải thuế suất
    so = float(so_tran.replace(",", "."))
    if 0 < so < 1 and "%" not in s:                                      # 0.08
        so = round(so * 100, 4)
    if so > 100:
        return None
    return f"{so:g}" if so in (8, 10) else "khac"


def _cac_muc_in(cau: str) -> set[str]:
    cap = _THUE_KHOA.finditer(unicodedata.normalize("NFC", cau or ""))
    return {muc for m in cap if (muc := _muc_in(m.group(2)))}


def _muc_cua_doi_tuong(d: dict) -> str | None:
    muc = {m for k, v in d.items() if str(k).lower() in _KHOA_THUE and (m := _muc_in(v))}
    return muc.pop() if len(muc) == 1 else ("khac" if muc else None)


# Cả một dòng chỉ là câu trả lời ngắn: "8%", "giảm 8%", "tính 10%", "thuế suất 8".
_TRA_LOI_NGAN = re.compile(
    r"\s*(?:(?:thuế\s*suất|thue\s*suat|vat|tính|tinh|áp|ap|theo|giảm|giam|là|la)\s*)*(8|10)\s*(?:%|phần\s*trăm)?\s*[.!]?\s*",
    re.IGNORECASE,
)
# Lời nói tự nhiên: "vẫn muốn 8%", "dạ 10% ạ". Thiếu dấu % thì "em lấy 8 nhé" cũng là số lượng, nên khi đó chỉ nhận nếu Brain vừa hỏi thuế suất.
_TRA_LOI_TU_NHIEN = re.compile(
    r"\s*(?:(?:thuế\s*suất|thue\s*suat|thuế|thue|vat|tính|tinh|áp|ap|theo|giảm|giam|là|la|vẫn|van|muốn|muon|chọn|chon|lấy|lay|mức|muc|đúng|dung|ừ|vâng|vang|dạ|da|tôi|toi|em)\b[\s,]*)*"
    r"(8|10)\s*(%|phần\s*trăm)?(?:\s*(?:nhé|nhe|thôi|thoi|nha|ạ|đi|di|em|bạn|ban))*\s*[.!]?\s*",
    re.IGNORECASE,
)

CAU_THUE_SUAT_KHAC = (
    "Hoá đơn này có chỗ ghi thuế suất khác 8% và 10% (ví dụ 0%, 5% hoặc không chịu thuế). Tôi mới tính lại được hai mức đó, "
    "nên không tính lại tổng để tránh kết luận sai. Bạn nhờ kế toán soát giúp các dòng này."
)

# Câu hỏi lại về thuế suất — cũng là MỐC để nhận ra câu trả lời ở lượt sau.
MOC_HOI_THUE_SUAT = "áp thuế GTGT 8% hay 10%"


def _muc_da_chon(cau: str) -> str | None:
    """Mức người dùng chọn khi trả lời câu "bảng tra đã hết hạn" (#395): thắng mức ghi trong hoá đơn gốc."""
    da_chon = _RE_MUC_DA_CHON.findall(unicodedata.normalize("NFC", cau or ""))
    return da_chon[-1] if da_chon else None


def _loi_noi_8_10(cau: str, vua_hoi: bool = False) -> tuple[bool, bool]:
    """
    (có nói 8, có nói 10) trong LỜI người dùng: đã gỡ các cặp khoá-giá trị của hoá đơn dán vào.

    `vua_hoi`: tin ngay trước là câu hỏi thuế suất của Brain. Khi đó dòng CUỐI nói "lấy 8 nhé" (không dấu %) cũng là câu trả lời; lúc khác nó là số lượng.
    """
    da_chon = _muc_da_chon(cau)
    if da_chon:
        return da_chon == "8", da_chon == "10"
    q = _THUE_KHOA.sub(" ", unicodedata.normalize("NFC", cau or ""))
    co8 = bool(_THUE_8.search(q))
    co10 = bool(_THUE_10.search(q))
    cac_dong = re.split(r"[\n;]", q.rstrip())
    for i, dong in enumerate(cac_dong):
        m = _TRA_LOI_NGAN.fullmatch(dong) or _TRA_LOI_TU_NHIEN.fullmatch(dong)
        if m and (m.re is _TRA_LOI_NGAN or m.group(2) or (vua_hoi and i == len(cac_dong) - 1)):
            co8 = co8 or m.group(1) == "8"
            co10 = co10 or m.group(1) == "10"
    return co8, co10


def thue_suat_ghi_tren_hoa_don(cau: str) -> str | None:
    """"8" | "10" theo khoá thuế của hoá đơn dán vào; None khi không ghi, ghi nhiều mức, hoặc ghi mức khác."""
    muc = _cac_muc_in(cau)
    return muc.pop() if len(muc) == 1 and muc <= {"8", "10"} else None


def _muc_noi(cau: str, vua_hoi: bool = False) -> str | None:
    """"8" | "10" | None theo LỜI người dùng, không đọc khoá thuế của hoá đơn dán vào."""
    co8, co10 = _loi_noi_8_10(cau, vua_hoi)
    if co8 == co10:
        return None
    return "8" if co8 else "10"


def noi_thue_suat(cau: str, vua_hoi: bool = False) -> str | None:
    """
    "8" | "10" | None. None = câu không nói thuế suất, hoặc nói cả hai (mâu thuẫn): tầng trên hỏi lại.

    Gộp lời người dùng và khoá thuế của hoá đơn trong CÙNG một câu. Chỉ nhận "8%"/"10%" khi đứng cạnh chữ thuế/VAT/GTGT, hoặc khi CẢ MỘT DÒNG
    là câu trả lời ngắn: "chiết khấu 10%" trong một hoá đơn không phải thuế suất. `vua_hoi`: xem `_loi_noi_8_10`.
    """
    if (da_chon := _muc_da_chon(cau)):
        return da_chon
    co8, co10 = _loi_noi_8_10(cau, vua_hoi)
    tren_hoa_don = _cac_muc_in(cau)
    co8 = co8 or "8" in tren_hoa_don
    co10 = co10 or "10" in tren_hoa_don
    if co8 == co10:
        return None
    return "8" if co8 else "10"


def dong_in_8(cau: str) -> list[bool]:
    """Theo thứ tự dòng: dòng nào in 8%. Rỗng khi hoá đơn không ghi mức theo cấu trúc, hoặc người dùng tự bảo tính 10%."""
    if _loi_noi_8_10(cau, vua_hoi=True)[1]:        # "em lấy 10 nhé" trả lời câu hỏi của Brain cũng là bảo tính 10%
        return []
    return [m == "8" for m in muc_in_theo_dong(cau) or []]


def muc_cho_dong(
    cau: str, duoc_giam: bool, muc_da_chon: str | None, muc_dong: str | None = None, khong_deu: bool = False, tra_loi: str | None = None
) -> str | None:
    """
    Mức áp cho MỘT dòng hàng không bị bảng tra ép 10%: lời người dùng ở lượt này, rồi mức in trên hoá đơn đang kiểm (10 luôn dùng, 8 chỉ cho
    dòng "được giảm"), rồi lựa chọn ở lượt trước. None = chưa có gì để áp.

    `muc_dong`: mức in cho chính dòng này ("" = dòng không ghi); None = hoá đơn không ghi theo dòng, lấy mức chung của tờ.
    `khong_deu`: các dòng ghi khác nhau (cả 8 lẫn 10, hoặc dòng ghi dòng không). Khi đó một câu "8%" chỉ điền cho dòng còn thiếu, không đè
    mức đã in của dòng khác. Người dùng nói 10% thì vẫn đè được dòng in 8% (mức cao hơn, và là lối ra khi bảng tra hết hạn).
    `tra_loi`: mức người dùng vừa trả lời cho câu Brain hỏi. Câu ghép còn giữ chữ "thuế 8%" của hoá đơn gốc, nên lời mới nhất thay cả câu.
    """
    co8, co10 = (tra_loi == "8", tra_loi == "10") if tra_loi else _loi_noi_8_10(cau)
    if khong_deu and muc_dong == "10":
        return "10"
    if khong_deu and muc_dong == "8" and duoc_giam and not (co10 and not co8):
        return "8"
    if co8 != co10:
        return "8" if co8 else "10"
    if not (co8 or co10):
        ghi = thue_suat_ghi_tren_hoa_don(cau) if muc_dong is None else muc_dong
        if ghi == "10" or (ghi == "8" and duoc_giam):
            return ghi
    return muc_da_chon


def hang_duoc_giam(args: dict) -> list[tuple[str, str]]:
    """[(tên hàng, căn cứ)] các dòng của `vat` mà bảng tra kết luận "được giảm" (không tự đặt 8%)."""
    ra: list[tuple[str, str]] = []
    for it in args.get("items") or []:
        if isinstance(it, dict):
            kl = phan_loai_thue_suat(str(it.get("name") or ""))
            if kl.ket_luan == DUOC_GIAM:
                ra.append((str(it.get("name") or "")[:50], kl.can_cu))
    return ra


def _ke_ly_do(ds: list[tuple[str, str]]) -> str:
    """'"Tên A", "Tên B": lý do.' gom các dòng cùng lý do."""
    theo_ly_do: dict[str, list[str]] = {}
    for ten, ly_do in ds:
        theo_ly_do.setdefault(ly_do, []).append(f"\"{ten}\"")
    return " ".join(f"{', '.join(ten[:3])}{'…' if len(ten) > 3 else ''}: {ly_do}." for ly_do, ten in theo_ly_do.items())


_KHONG_TINH_MUC_0 = "Dòng nào không chịu thuế hoặc chịu mức 0% thì bạn gửi lại hoá đơn không có dòng đó, vì công cụ này chỉ tính mức 8% và 10%."


def _nhac_dong_chua_ket_luan(ds: list[tuple[str, str]]) -> str:
    """Đoạn nối sau một câu hỏi khác khi hoá đơn còn dòng bảng tra chưa kết luận. Rỗng khi không có dòng nào."""
    return f" Bảng tra chưa kết luận được cho các dòng sau. {_ke_ly_do(ds)} {_KHONG_TINH_MUC_0}" if ds else ""


def cau_hoi_thue_suat(duoc_giam: list[tuple[str, str]]) -> str:
    ten = ", ".join(f"\"{t}\"" for t, _ in duoc_giam[:3]) + ("…" if len(duoc_giam) > 3 else "")
    return (
        f"Hàng {ten} thuộc diện được giảm thuế GTGT còn 8% theo bảng tra của hệ thống "
        f"({duoc_giam[0][1]}), nên tôi chưa dám chọn thay bạn: bạn muốn {MOC_HOI_THUE_SUAT}? "
        "Bạn trả lời \"8%\" hoặc \"10%\" là tôi tính tiếp ngay. Bảng tra này do đội dự án soạn, chưa "
        "có kế toán soát: tính 8% sai thì bị truy thu cộng tiền chậm nộp, tính 10% thừa thì chỉ "
        "phải điều chỉnh hoá đơn."
    )


def hang_can_xac_nhan(args: dict) -> list[tuple[str, str]]:
    """[(tên hàng, lý do)] các dòng của `vat` mà bảng tra chưa kết luận nhưng nêu được lý do. Tên lạ, không có lý do, thì không kể."""
    ra: list[tuple[str, str]] = []
    for it in args.get("items") or []:
        if isinstance(it, dict):
            kl = phan_loai_thue_suat(str(it.get("name") or ""))
            if kl.ket_luan == CHUA_XAC_DINH and kl.can_cu:
                ra.append((str(it.get("name") or "")[:50], kl.can_cu))
    return ra


def cau_hoi_can_xac_nhan(ds: list[tuple[str, str]], da_chon_8: bool = True) -> str:
    """`da_chon_8` = False: người dùng chưa nói mức nào, nên không mở đầu bằng "Bạn chọn mức 8%"."""
    if da_chon_8:
        mo, hoi = "Bạn chọn mức 8%, nhưng bảng tra", "bạn vẫn muốn"
    else:
        mo, hoi = "Bạn chưa cho biết mức thuế, và bảng tra", "bạn muốn"
    return (
        f"{mo} của hệ thống chưa kết luận được cho các dòng sau. {_ke_ly_do(ds)} "
        f"Sau khi xem lý do trên, {hoi} {MOC_HOI_THUE_SUAT}? Bạn trả lời \"8%\" hoặc \"10%\" là tôi tính tiếp. "
        f"Mức bạn chọn áp cho mọi dòng, trừ dòng thuộc nhóm giữ 10%. {_KHONG_TINH_MUC_0}"
    )


def _vua_hoi_thue_suat(history: list[dict] | None) -> bool:
    """Tin gần nhất của Brain trong `history` là câu hỏi "8% hay 10%"."""
    tro_ly = [str(m.get("content") or "") for m in (history or []) if isinstance(m, dict) and m.get("role") == "assistant"]
    return bool(tro_ly) and MOC_HOI_THUE_SUAT in tro_ly[-1]


def _chua_nghe_ly_do(ds: list[tuple[str, str]], cau: str, history: list[dict] | None) -> list[tuple[str, str]]:
    """Bỏ các dòng mà Brain đã nêu lý do trong 12 tin gần nhất và người dùng đã chọn mức thuế SAU đó: hỏi một lần là đủ."""
    ds_tin = [m for m in (history or []) if isinstance(m, dict)][-12:]
    da_nghe, tra_loi = "", _muc_noi(cau.rsplit("\n", 1)[-1], vua_hoi=_vua_hoi_thue_suat(ds_tin)) is not None
    for i in range(len(ds_tin) - 1, -1, -1):
        m, noi = ds_tin[i], str(ds_tin[i].get("content") or "")
        if m.get("role") == "user":
            tra_loi = tra_loi or _muc_noi(noi, vua_hoi=_vua_hoi_thue_suat(ds_tin[:i])) is not None
        elif tra_loi and MOC_HOI_THUE_SUAT in noi:
            da_nghe += noi
    return [x for x in ds if x[1] not in da_nghe]


def _muc_vua_tra_loi(cau: str, history: list[dict] | None) -> str | None:
    """
    Mức ở dòng cuối của `cau` khi tin gần nhất của Brain là câu hỏi thuế suất. Câu ghép của `noi_tra_loi_hoi_thue` có thể chứa cả "thuế 8%" lúc đầu
    lẫn "10%" vừa trả lời: đọc cả câu thì mâu thuẫn, còn câu trả lời mới là lời sau cùng của người dùng.
    """
    return _muc_noi(cau.rsplit("\n", 1)[-1], vua_hoi=True) if _vua_hoi_thue_suat(history) else None


def cau_hoi_bang_het_han(ngay: date, co_ngay_lap: bool) -> str:
    """Bảng tra thuế suất chỉ đúng đến `HIEU_LUC_DEN`: không đề xuất 8% cho hoá đơn ngoài hạn, cũng không tự chọn thay người dùng."""
    goc = f"lập ngày {ngay.strftime('%d/%m/%Y')}" if co_ngay_lap else f"(chưa ghi ngày lập, tôi lấy hôm nay {ngay.strftime('%d/%m/%Y')})"
    return (
        f"Bảng tra thuế suất của hệ thống chỉ có hiệu lực đến hết {date.fromisoformat(HIEU_LUC_DEN).strftime('%d/%m/%Y')}, "
        f"còn hoá đơn này {goc}, {MOC_HOI_BANG_HET_HAN}. "
        "Bạn cho tôi biết ngày lập hoá đơn, đủ ngày tháng năm (nếu lập đến hết ngày đó thì mức 8% vẫn áp được), hoặc trả lời \"10%\" "
        "để tôi tính theo mức 10%. Mức thuế áp từ ngày đó kế toán cần xác nhận."
    )


_SO_DEM_CHU = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6, "bảy": 7, "tám": 8,
               "chín": 9, "mười": 10, "mốt": 1}
_SO_TRONG_CAU = re.compile(r"\d+(?:[.,]\d+)*")


def thue_suat_nguoi_dung_da_noi(history: list[dict] | None) -> str | None:
    """
    Thuế suất người dùng đã nói ở một lượt TRƯỚC trong cùng cuộc hội thoại (lần gần nhất, trong 12 tin).

    Hỏi "8% hay 10%?" ở mọi hoá đơn là làm phiền: đã chọn một lần thì giữ trong hội thoại. Lượt hiện
    tại nói khác thì lời ở lượt hiện tại thắng (xem `chot_dau_vao`). Chỉ đọc tin của NGƯỜI DÙNG.
    """
    ds = [m for m in (history or []) if isinstance(m, dict)][-12:]
    for i in range(len(ds) - 1, -1, -1):
        if ds[i].get("role") != "user":
            continue
        noi = str(ds[i].get("content") or "")
        if i and ds[i - 1].get("role") == "assistant" and MOC_HOI_BANG_HET_HAN in str(ds[i - 1].get("content") or ""):
            noi = _doc_tra_loi_bang_het_han(noi) or noi      # "theo mức 10% nhé" trả lời câu hết hạn cũng là đã chọn mức
        muc = _muc_noi(noi, vua_hoi=bool(i) and ds[i - 1].get("role") == "assistant" and _vua_hoi_thue_suat(ds[:i]))     # không đọc khoá của hoá đơn cũ (review #363)
        if muc is not None:
            return muc
    return None


def ap_thue_suat_tu_bang_tra(
    cau: str, args: dict, muc_da_chon: str | None = None, muc_theo_dong: list[str] | None = None, tra_loi: str | None = None
) -> tuple[dict, list[str]]:
    """
    Áp luật 1, 2 và 4 ở khối chú thích trên cho từng dòng của `vat` (luật 3 và 5, hỏi lại, nằm ở
    `chot_dau_vao` vì nó trả câu hỏi). Trả (args mới, mô tả các thay đổi).

    `muc_da_chon`: mức người dùng đã chọn ở lượt trước. `tra_loi`: xem `muc_cho_dong`.
    """
    items = args.get("items")
    if not isinstance(items, list):
        return args, []
    doi: list[str] = []
    moi: list[Any] = []
    if muc_theo_dong is not None and len(muc_theo_dong) != len(items):
        muc_theo_dong = None
    khong_deu = muc_theo_dong is not None and len(set(muc_theo_dong)) > 1
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            moi.append(it)
            continue
        it = dict(it)
        truoc = it.get("is_reduced_vat")
        ket_luan = phan_loai_thue_suat(str(it.get("name") or "")).ket_luan
        muc = muc_cho_dong(cau, ket_luan == DUOC_GIAM, muc_da_chon, None if muc_theo_dong is None else muc_theo_dong[i], khong_deu, tra_loi)
        if ket_luan == KHONG_GIAM:
            it["is_reduced_vat"] = False                       # luật 1
        elif muc is not None:
            it["is_reduced_vat"] = muc == "8"                  # luật 2
        else:
            it.pop("is_reduced_vat", None)                     # luật 3/4: gỡ lời model
        if it.get("is_reduced_vat") != truoc:
            doi.append(f"{it.get('name')!s:.40}: {truoc!r} -> {it.get('is_reduced_vat')!r}")
        moi.append(it)
    ra = {**args, "items": moi}
    if "default_is_reduced" in ra:
        ra.pop("default_is_reduced")
        doi.append("default_is_reduced: gỡ")
    return ra, doi


def _so_trong_cau(cau: str) -> set[float]:
    """Mọi số đếm trong câu, đọc cả hai nghĩa của dấu chấm/phẩy, cộng số viết bằng chữ nhỏ."""
    ra: set[float] = set()
    for m in _SO_TRONG_CAU.finditer(cau or ""):
        tho = m.group(0)
        chi_so = tho.replace(".", "").replace(",", "")
        if chi_so.isdigit():
            ra.add(float(chi_so))
        if tho.count(".") + tho.count(",") == 1:
            try:
                ra.add(float(tho.replace(",", ".")))
            except ValueError:
                # Chuỗi không đọc được thành số thì cách đọc thập phân đó không tồn tại: bình
                # thường, không phải lỗi cần ghi.
                pass
    low = unicodedata.normalize("NFC", (cau or "").lower())
    for tu, gia_tri in _SO_DEM_CHU.items():
        if re.search(rf"(?<!\w){tu}(?!\w)", low):
            ra.add(float(gia_tri))
    return ra


def so_luong_khong_co_trong_cau(cau: str, args: dict, bo_qua: tuple[str, ...] = ()) -> list[float]:
    """
    `qty` model điền (khác 1) mà câu không có số nào bằng nó -> trả các giá trị đó (bịa).
    1 là nghĩa "không ghi số lượng" (xem `calculate_vat`), nên luôn hợp lệ.
    """
    if "items" in bo_qua:
        return []
    items = args.get("items")
    if not isinstance(items, list):
        return []
    co = _so_trong_cau(cau)
    ra: list[float] = []
    for it in items:
        q = it.get("qty") if isinstance(it, dict) else None
        if isinstance(q, bool) or not isinstance(q, (int, float)) or q == 1:
            continue
        if float(q) not in co and float(q) not in ra:
            ra.append(float(q))
    return ra


def chot_dau_vao(
    ten: str, args: dict, cau: str, history: list[dict] | None = None, hom_nay: date | None = None
) -> tuple[dict, str | None, str]:
    """
    MỘT chỗ duy nhất quyết định đầu vào tool lấy từ câu người dùng — `chat.py`
    gọi lúc phục vụ, `benchmark_v3.py` gọi lúc đo (R4: đo đúng thứ chạy thật).

    Trả (args, câu_hỏi_lại | None, lý_do). `lý_do`:
      ""               không áp dụng (tool khác, câu rỗng, hoặc bóc không được)
      "boc_loi_chao"   carrier_selection: mã dựng carriers/offers từ câu
      "ok"             vat/quote: đầu vào khớp câu, chạy tool được
      "bo_sot"         có số tiền trong câu mà tham số thiếu
      "bia"            tham số có số tiền không có trong câu
      "so_luong"       vat: `qty` model điền không có trong câu
      "thue_suat"      vat: câu không nói 8% hay 10% mà bảng tra nói "được giảm" hoặc chưa kết luận và có lý do cụ thể,
                       hoặc câu nói 8% mà bảng tra chưa kết luận và có lý do cụ thể -> hỏi người dùng
      "bang_het_han"   vat: hoá đơn ngoài hạn của bảng tra (ngày lập, hoặc hôm nay khi câu không ghi) -> hỏi ngày lập hay 10%
      "thue"           vat: câu không nói giá đã gồm VAT hay chưa
      "thue_suat_khac" vat: hoá đơn dán vào ghi mức khác 8% và 10% -> không tính lại
    """
    args = dict(args or {})
    if ten == "quote" and "fuel_price_as_of" in args:
        # `fuel_price_as_of` là NGUỒN GỐC của giá dầu (báo giá ghi lại "dựa trên giá ngày
        # nào"): phải đến từ nơi lấy giá, không bao giờ từ model. Lược đồ tool phơi trường
        # này cho model; một ngày model bịa vào đây được lưu như bằng chứng thật (review
        # độc lập 12/11/2026). Gỡ TRƯỚC mọi lối thoát sớm, kể cả khi câu rỗng.
        args.pop("fuel_price_as_of")
        logger.info("quote: gỡ fuel_price_as_of do model tự điền")
    if ten == "vat" and "invoice_date" in args:
        # Cùng lý do: ngày lập là nguồn của phép kiểm hiệu lực mức 8%, chỉ được đến từ câu người dùng (xem `ngay_lap_tu_cau`). Gỡ TRƯỚC mọi lối thoát sớm.
        args.pop("invoice_date")
        logger.info("vat: gỡ invoice_date do model tự điền")
    if not cau or ten not in TOOL_DOC_TU_CAU:
        return args, None, ""

    if ten == "carrier_selection":
        tu_cau = tham_so_chon_nha_xe(cau)
        return ({**args, **tu_cau}, None, "boc_loi_chao") if tu_cau else (args, None, "")

    ma_dien: tuple[str, ...] = ()
    if ten == "vat":
        ngay_lap = ngay_lap_tu_cau(cau)
        if ngay_lap:
            args = {**args, "invoice_date": ngay_lap}
        if "khac" in _cac_muc_in(cau):
            return args, CAU_THUE_SUAT_KHAC, "thue_suat_khac"
        dong = tach_hoa_don(cau)
        muc_theo_dong = muc_in_theo_dong(cau) if dong else None
        if dong:
            args, ma_dien = {**args, "items": dong}, ("items",)
        muc_da_chon = thue_suat_nguoi_dung_da_noi(history)
        tra_loi = _muc_vua_tra_loi(cau, history)
        args, doi_thue = ap_thue_suat_tu_bang_tra(cau, args, muc_da_chon, muc_theo_dong, tra_loi)
        if doi_thue:
            logger.info("vat: thuế suất chỉnh theo luật bảng tra/câu, không theo model: %s", "; ".join(doi_thue))
        sai_sl = so_luong_khong_co_trong_cau(cau, args, bo_qua=ma_dien)
        if sai_sl:
            ds = ", ".join(f"{v:g}" for v in sai_sl)
            return args, (
                f"Tôi không thấy số lượng {ds} trong tin nhắn của bạn, nên chưa dùng nó để "
                "tính — tôi không tự thêm số. Bạn cho tôi biết số lượng từng mặt hàng nhé."
            ), "so_luong"
    if ten == "quote":
        args, bo = bo_chinh_sach_khong_noi_toi(cau, args)
        if bo:
            logger.info("quote: xoá tham số chính sách câu không nói tới: %s", ", ".join(bo))
        bien = bien_khong_co_trong_cau(cau, args)
        if bien is not None:
            return args, (
                f"Tôi không thấy biên lợi nhuận {bien:g}% trong tin nhắn của bạn. "
                "Bạn cho tôi biết biên lợi nhuận muốn áp cho chuyến này nhé."
            ), "bia"

    bo_sot = so_tien_bi_bo_sot(cau, args)
    if bo_sot:
        ds = ", ".join(dinh_dang_vnd(v) for v in bo_sot)
        cach_viet = (
            "Bạn liệt kê lại giúp tôi từng khoản (tên: số tiền), mỗi khoản một "
            "dòng, kèm tổng ghi trên hoá đơn nếu có nhé."
            if ten == "vat" else
            "Bạn cho tôi biết rõ khoản đó là giá nhà xe chào, giá dầu hiện tại, "
            "giá dầu lúc chốt bảng giá, hay một phụ phí nhé."
        )
        return args, (
            f"Tôi chưa đưa được khoản {ds} đồng trong tin nhắn của bạn vào phép "
            "tính, nên chưa dám trả lời — tính thiếu một khoản là ra con số sai. "
            + cach_viet
        ), "bo_sot"

    bia = so_tien_khong_co_trong_cau(cau, args, bo_qua=ma_dien)
    if bia:
        ds = ", ".join(dinh_dang_vnd(v) for v in bia)
        return args, (
            f"Tôi không thấy khoản {ds} đồng trong tin nhắn của bạn, nên không "
            "dùng nó để tính — tôi không tự thêm số. Bạn gửi lại đủ các khoản "
            "(tên: số tiền) giúp tôi nhé."
        ), "bia"

    if ten == "vat":
        co_so = co_so_thue(cau)
        if co_so is None:
            return args, CAU_HOI_THUE, "thue"
        args = {**args, "prices_include_vat": co_so == "da_gom"}
        duoc_giam, chua_ro = hang_duoc_giam(args), hang_can_xac_nhan(args)
        items = args.get("items") or []
        theo_dong = muc_theo_dong if muc_theo_dong and len(muc_theo_dong) == len(items) else [None] * len(items)
        khong_deu = len(set(theo_dong)) > 1
        cac_muc: set[str | None] = set()                     # mức của các dòng "được giảm"
        chua_noi: list[tuple[str, str]] = []                 # dòng chưa rõ mà người dùng chưa nói mức: phải hỏi, không lặng lẽ lấy 10%
        chon_8: list[tuple[str, str]] = []                   # dòng chưa rõ sẽ tính 8% theo lời người dùng
        con_lai = iter(chua_ro)
        for it, m in zip(items, theo_dong):
            if not isinstance(it, dict):
                continue
            kl = phan_loai_thue_suat(str(it.get("name") or ""))
            if kl.ket_luan == DUOC_GIAM:
                cac_muc.add(muc_cho_dong(cau, True, muc_da_chon, m, khong_deu, tra_loi))
            elif kl.ket_luan == CHUA_XAC_DINH and kl.can_cu:
                dong_nay = next(con_lai)
                muc = muc_cho_dong(cau, False, muc_da_chon, m, khong_deu, tra_loi)
                if muc is None:
                    chua_noi.append(dong_nay)
                elif muc == "8":
                    chon_8.append(dong_nay)
        if duoc_giam or chua_noi:
            co_ngay_lap = bool(args.get("invoice_date"))
            ngay = date.fromisoformat(args["invoice_date"]) if co_ngay_lap else (hom_nay or hom_nay_vn())
            # Chọn "10%" thì không còn gì để hỏi. Chọn "8%" kèm ngày lập ngoài hạn thì để `/tools/vat` từ chối, nó nêu căn cứ.
            if not bang_tra_con_hieu_luc(ngay) and cac_muc != {"10"} and not (cac_muc == {"8"} and co_ngay_lap):
                return args, cau_hoi_bang_het_han(ngay, co_ngay_lap) + _nhac_dong_chua_ket_luan(chua_noi), "bang_het_han"
            if None in cac_muc:
                return args, cau_hoi_thue_suat(duoc_giam) + _nhac_dong_chua_ket_luan(chua_noi), "thue_suat"
            if chua_noi:
                return args, cau_hoi_can_xac_nhan(chua_noi, da_chon_8=False), "thue_suat"
        # Ngày lập ngoài hạn thì không hỏi: `/tools/vat` từ chối mức 8% và nêu căn cứ.
        ngoai_han = bool(args.get("invoice_date")) and not bang_tra_con_hieu_luc(date.fromisoformat(args["invoice_date"]))
        if not ngoai_han and (can_hoi := _chua_nghe_ly_do(chon_8, cau, history)):
            return args, cau_hoi_can_xac_nhan(can_hoi), "thue_suat"
    return args, None, "ok"


def dinh_dang_vnd(v: int) -> str:
    return f"{v:,}".replace(",", ".")


# ---------------------------------------------------------------------------
# B — hoá đơn dán kèm -> dòng hàng cho `vat`
# ---------------------------------------------------------------------------

# Nhãn KHÔNG phải dòng hàng: tổng, thuế, chiết khấu… Bóc nhầm "Tổng cộng" thành
# một dòng hàng là cộng tổng vào chính nó.
_KHONG_PHAI_DONG_HANG = re.compile(
    r"tổng|tong|total|thuế|thue|vat|gtgt|chiết khấu|chiet khau|giảm giá|giam gia"
    r"|discount|tax|subtotal|cộng|cong tien",
    re.IGNORECASE,
)
_KHOA_TEN = ("name", "ten", "tên", "description", "item")
_KHOA_GIA = ("price", "unit_price", "don_gia", "đơn_giá", "gia")
_KHOA_SL = ("qty", "quantity", "so_luong", "số_lượng", "sl")


def _lay(d: dict, khoa: tuple[str, ...]) -> Any:
    for k in khoa:
        if k in d:
            return d[k]
    return None


def _dong_tu_json(obj: Any) -> list[dict] | None:
    # {"items": [...], ...}
    if isinstance(obj, dict) and isinstance(obj.get("items"), list):
        chung = _muc_cua_doi_tuong(obj)                       # mức ghi cho cả tờ, dòng nào không ghi riêng thì theo nó
        ra = _dong_tu_json(obj["items"])
        return [{**d, "_thue": d["_thue"] or chung} for d in ra] if ra else None
    # [{"name":…, "unit_price":…, "quantity":…}, …]
    if isinstance(obj, list):
        ra = []
        for d in obj:
            if not isinstance(d, dict):
                return None
            gia, sl = _lay(d, _KHOA_GIA), _lay(d, _KHOA_SL)
            if isinstance(gia, bool) or not isinstance(gia, (int, float)):
                return None
            if sl is None:
                sl = 1
            if isinstance(sl, bool) or not isinstance(sl, (int, float)):
                return None
            ra.append({"name": str(_lay(d, _KHOA_TEN) or "Unknown"), "price": gia, "qty": sl, "_thue": _muc_cua_doi_tuong(d)})
        return ra or None
    # {"Cước vận chuyển HN-HP": 5000000, "Phụ phí xăng dầu": 500000}
    if isinstance(obj, dict):
        ra = []
        for ten, gia in obj.items():
            if _KHONG_PHAI_DONG_HANG.search(str(ten)):
                continue
            if isinstance(gia, bool) or not isinstance(gia, (int, float)):
                return None
            ra.append({"name": str(ten), "price": gia, "qty": 1, "_thue": None})
        return ra or None
    return None


_DONG_TEN_SO = re.compile(r"^\s*[-•*+]?\s*(?P<ten>[^:\n]{1,60}?)\s*[:=]\s*(?P<so>.+?)\s*$")


def tach_hoa_don(cau: str) -> list[dict] | None:
    """Dòng hàng của hoá đơn dán trong câu, không kèm mức thuế in. Xem `_tach_hoa_don`."""
    ra = _tach_hoa_don(cau)
    return [{k: v for k, v in d.items() if k != "_thue"} for d in ra] if ra else None


def muc_in_theo_dong(cau: str) -> list[str] | None:
    """Mức thuế in cho từng dòng của `tach_hoa_don` ("" = dòng không ghi); None khi hoá đơn không ghi mức theo cấu trúc dòng."""
    muc = [d.get("_thue") or "" for d in (_tach_hoa_don(cau) or [])]
    return muc if any(muc) else None


def _tach_hoa_don(cau: str) -> list[dict] | None:
    """
    Dòng hàng của MỘT tờ hoá đơn dán trong câu, dạng `VatItem` (`name`, `price`,
    `qty`). None = không nhận ra cấu trúc nào — tầng trên giữ nguyên `items` của
    model, không đoán.

    Nhận hai dạng:
      1. JSON: object `{"tên": số}`, mảng dòng hàng, hoặc `{"items": [...]}`
      2. Từ HAI dòng trở lên dạng "tên: số tiền" (mỗi dòng một khoản)
    """
    q = cau or ""
    # 1. JSON — thử từ khối ngoặc lớn nhất trở xuống
    for m in re.finditer(r"[\[{]", q):
        for vi_tri_dong in (q.rfind("}"), q.rfind("]")):
            if vi_tri_dong > m.start():
                try:
                    ra = _dong_tu_json(json.loads(q[m.start():vi_tri_dong + 1]))
                except (ValueError, TypeError):
                    continue
                if ra:
                    return ra
    # 2. Các dòng "tên: số"
    ra = []
    # `khop` chứ không dùng lại tên `m` của vòng trên: ở đó `m` luôn là một
    # Match, ở đây có thể là None. Một tên cho hai kiểu làm mất khả năng
    # kiểm kiểu trên cả hai vòng.
    for dong in re.split(r"[\n;]", q):
        khop = _DONG_TEN_SO.match(dong)
        if not khop or _KHONG_PHAI_DONG_HANG.search(khop.group("ten")):
            continue
        so = doc_so_tien(khop.group("so"))
        if len(so) == 1:
            ra.append({"name": khop.group("ten").strip(), "price": so[0], "qty": 1})
    return ra if len(ra) >= 2 else None


# ---------------------------------------------------------------------------
# B — nhiều lời chào giá -> carriers/offers cho `carrier_selection`
# ---------------------------------------------------------------------------

# Chỉ gỡ động từ CÓ DẤU (cộng "chao"/"bao gia" không dấu, ít khi là tên riêng).
# "gia", "la" không dấu thì không gỡ: nhà xe "Phú Gia" phải giữ nguyên tên.
_DUOI_DONG_TU = re.compile(
    r"(?:\s*(?:vừa\s+)?(?:chào\s+giá|chào|chao|báo\s+giá|bao\s+gia|báo|chốt|giá|là|[=:-]))+\s*$",
    re.IGNORECASE,
)
# Không gỡ "bên": "Bên A chào …" thì "Bên A" là tên.
_DAU_THUA = re.compile(r"^\s*(?:còn|và|với|rồi)\s+", re.IGNORECASE)
_CHIET_KHAU = re.compile(r"(?:chiết khấu|chiet khau|ck)\s*(\d+(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_CONG_NO = re.compile(r"(?:công nợ|cong no)\s*(\d+)\s*(?:ngày|ngay)", re.IGNORECASE)


def tach_loi_chao(cau: str) -> list[dict]:
    """
    Các lời chào giá trong câu: `[{"ten", "gia", "chiet_khau_pct", "cong_no_ngay"}]`.

    Tên nhà xe = đoạn chữ ngay trước số tiền, tính từ dấu ngăn gần nhất (, ; :
    xuống dòng), bỏ động từ "chào/báo/chốt" và từ nối "còn/và". Điều khoản đọc
    trong đoạn từ sau số tiền tới số tiền kế tiếp. Lời chào không có tên thì bỏ.
    """
    q = cau or ""
    so = [(m, _gia_tri(m)) for m in _SO.finditer(q)]
    so = [(m, v) for m, v in so if v]
    ra: list[dict] = []
    for i, (m, gia) in enumerate(so):
        dau = max(q.rfind(c, 0, m.start()) for c in ",;:\n")
        if i > 0:
            dau = max(dau, so[i - 1][0].end())
        ten = _DAU_THUA.sub("", _DUOI_DONG_TU.sub("", q[dau + 1:m.start()])).strip(" ,.;:-")
        if not ten or len(ten) > 40 or not re.search(r"[^\W\d_]", ten):
            continue
        het = so[i + 1][0].start() if i + 1 < len(so) else len(q)
        duoi = q[m.end():het]
        ck, cn = _CHIET_KHAU.search(duoi), _CONG_NO.search(duoi)
        if any(r["ten"].lower() == ten.lower() for r in ra):
            continue
        ra.append({
            "ten": ten,
            "gia": gia,
            "chiet_khau_pct": float(ck.group(1).replace(",", ".")) if ck else None,
            "cong_no_ngay": int(cn.group(1)) if cn else None,
        })
    return ra


def tham_so_chon_nha_xe(cau: str) -> dict | None:
    """
    `carriers` + `offers` cho `/tools/carrier-selection` dựng từ câu. None khi
    bóc được dưới hai lời chào — không có gì để so.

    `vehicle_types` để rỗng: câu không nói nhà xe nào có xe gì, và lọc cứng của
    tool bỏ qua kiểm loại xe khi danh sách rỗng — không đoán.
    """
    loi_chao = tach_loi_chao(cau)
    if len(loi_chao) < 2:
        return None
    carriers, offers = [], []
    for i, lc in enumerate(loi_chao, 1):
        ma = f"C{i}"
        carriers.append({"id": ma, "name": lc["ten"], "vehicle_types": [],
                         "discount_pct": lc["chiet_khau_pct"],
                         "credit_days": lc["cong_no_ngay"]})
        offers.append({"carrier_id": ma, "price": lc["gia"]})
    return {"carriers": carriers, "offers": offers}


__all__ = [
    "CAU_HOI_THUE",
    "MOC_HOI_BANG_HET_HAN",
    "MOC_HOI_THUE",
    "MOC_HOI_THUE_SUAT",
    "TOOL_DOC_TU_CAU",
    "bien_khong_co_trong_cau",
    "bo_chinh_sach_khong_noi_toi",
    "chot_dau_vao",
    "co_so_thue",
    "dinh_dang_vnd",
    "doc_so_tien",
    "cau_hoi_thue_suat",
    "hang_duoc_giam",
    "noi_thue_suat",
    "muc_cho_dong",
    "thue_suat_ghi_tren_hoa_don",
    "muc_in_theo_dong",
    "dong_in_8",
    "thue_suat_nguoi_dung_da_noi",
    "noi_tra_loi_hoi_thue",
    "so_tien_bi_bo_sot",
    "so_tien_khong_co_trong_cau",
    "tach_hoa_don",
    "tach_loi_chao",
    "tham_so_chon_nha_xe",
]
