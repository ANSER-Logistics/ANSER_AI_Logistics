"""
src/core/inventory_import.py — đọc bảng TỔNG HỢP TỒN KHO thành InventoryLine.

VÌ SAO KHÔNG PHẢI OCR / VLM
---------------------------
Bản khách gửi là PDF, nhưng PDF đó được IN RA TỪ Excel — MISA/Fast/Bravo đều
xuất Excel gốc. Xin file .xlsx luôn thì đọc được chính xác 100%, còn OCR bảng
số tiền là tự chuốc lấy rủi ro đọc nhầm 5 thành 6 ở cột giá vốn. VLM để dành
cho thứ chỉ tồn tại dưới dạng ảnh: hoá đơn giấy của nhà xe.

Module này nhận `list[list]` nên nguồn nào cũng nạp được: openpyxl, csv,
pandas.values.tolist(), hay pdfplumber.extract_table() nếu buộc phải đọc PDF.

BA LỚP TỰ KIỂM (đây mới là phần quan trọng)
-------------------------------------------
Lỗi tệ nhất của mọi trình đọc bảng là LỆCH CỘT: giá trị nhảy sang ô bên cạnh,
mọi con số vẫn "hợp lý" nhưng sai hết. Ba lớp chặn:

1. Đơn giá BQ có sẵn trong file phải khớp với giá_trị / số_lượng do ta tính.
2. Dòng "Tổng cộng" của chính file phải khớp với tổng ta cộng lại.
3. ĐK + Nhập − Xuất = CK trên từng dòng (audit_inventory kiểm tiếp).

Không lớp nào tự sửa dữ liệu. Lệch thì báo, để người quyết định.
"""

from __future__ import annotations

import datetime as dt
import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from src.core.doc_xlsx import TRAN_DONG_BANG_DANH_MUC, doc_dong_xlsx, doc_dong_xlsx_bytes
from src.core.inventory import InventoryLine
from src.core.utils import bo_dau

# Dung sai khi đối chiếu — kế toán làm tròn đến đồng.
_VALUE_TOL = 2.0
_UNIT_TOL = 1.0
_QTY_TOL = 0.01

# Trần dòng khi đọc Excel. Bảng tổng hợp tồn kho của một SME cỡ vài trăm dòng;
# vượt xa mức này gần như chắc chắn là nhầm sang bảng kê chi tiết.
_MAX_ROWS = TRAN_DONG_BANG_DANH_MUC

# '25.000', '1.500.000' — mọi nhóm sau dấu chấm đều đúng 3 chữ số.
_THOUSAND_GROUPS_RE = re.compile(r"[+-]?\d{1,3}(?:\.\d{3})+")
# "Tổng hợp tồn kho: tháng 6" không phải tên kho.
_WAREHOUSE_RE = re.compile(r"(?<!tồn )\bkho\s*:\s*([^,;\n]+)", re.IGNORECASE)
# Dòng cộng: "Tổng cộng", "Tổng", "Cộng", "Tổng số", "Cộng nhóm hàng..."
_DONG_CONG_RE = re.compile(r"(tong|cong)(\s+(cong|so)\b.*|\s*:.*)?")
# Tên cột ngoài đời, tiêu đề một hay nhiều tầng: "Số lượng đầu kỳ", "SL tồn cuối kỳ", "Giá trị đầu kì", "Tồn đầu", "Dư cuối", "Tiền nhập", "Nhập trong kỳ", "Còn lại".
# Tên phải ghép TRỌN từ các mảnh dưới đây. "Ngày nhập gần nhất", "Nhập trả hàng", "Xuất huỷ", "Giá trị bán" có chữ lạ thì không nhận: thà báo thiếu cột còn hơn
# lấy một phần số nhập làm cả số nhập, hay lấy tiền bán làm giá trị tồn.
_GIAI_DOAN = (("opening", r"(?:ton |so du |du )?(?:kho )?dau(?: ky| ki| thang| nam)?"), ("closing", r"(?:ton |so du |du )?(?:kho )?cuoi(?: ky| ki| thang| nam)?|con lai"),
              ("in", r"nhap(?: kho)?"), ("out", r"xuat(?: kho)?"), ("ton", r"ton(?: kho)?"))
_LOAI_SO = (("unit", r"don gia(?: bq| binh quan(?: .*)?)?|gia (?:bq|binh quan)"), ("value", r"(?:tong )?(?:gia tri|gt|tri gia|thanh tien|tien)"), ("qty", r"so luong|sl|tong(?: so)?"))
_TRONG_KY = r"(?: trong (?:ky|ki|thang|nam))?"
# Đơn vị tiền và số thứ tự cột trong ngoặc không đổi nghĩa tên cột. "(nghìn đồng)" thì đổi, nên không bỏ.
_NGOAC_BO_QUA = re.compile(r"\s*\((?:vnd|d|dong|[\d+\-=x* ]+)\)")
# Tên cột có vẻ là một phần của số nhập hay số xuất mà máy không hiểu trọn. "Xuất xứ" không phải.
_NHAP_XUAT_LA = re.compile(r"(?:(?:so luong|sl|gia tri|gt|thanh tien|tien|tong(?: so)?) )?(nhap|xuat)\b(?! xu\b)")
_TEN_TIEN_LA = re.compile(r"(?:tong )?(?:gia tri|gt|tri gia|thanh tien|tien|gia von|tt)\b")
_TEN_TIEN = re.compile(r"(?:tong )?(?:gia tri|gt|tri gia|thanh tien|tien)\b")

# Kỳ của bảng, đọc trên chữ đã bỏ dấu, các dòng cách nhau bằng ";". "Đến", "tới" hay gạch nối giữa hai mốc mới là một khoảng.
_DEN = r"\s*;?\s*(?:den|toi|-|–|—)\s*(?:het\s*)?(?:ngay)?\s*:?\s*"
# "Thông tư số 99/2025/TT-BTC" in sẵn trên mẫu sổ không phải tháng 99 năm 2025.
_SO_VAN_BAN_RE = re.compile(r"\b\d{1,4}/20\d{2}/[a-z][\w\-]*|\b(?:thong tu|tt|nghi dinh|nd|quyet dinh|qd)\s*(?:so)?\s*:?\s*\d{1,4}/20\d{2}(?!\d)|\bso\s*:\s*\d{1,4}/20\d{2}(?!\d)")
_NGAY_ISO_RE = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?: 00:00:00)?(?!\d|-20\d{2}(?!-\d))")   # "02-01-2026-01-11-2026" là hai ngày viết liền
_NGAY_CHAM_RE = re.compile(r"(?<![\d.\-/])(\d{1,2})([.\-])(\d{1,2})\2(20\d{2})(?!\d)")
_QUY_LA_MA_RE = re.compile(r"\bquy (iv|i{1,3})\b")
_NGAY_CHU_RE = re.compile(r"(?<!vat )(?<!dau )(\b(?:ngay|tu|den|toi|het)\s*:?\s*)(\d{1,2})\s*thang\s*(\d{1,2})(?!\d)(?:\s*(?:/|-|,|nam)?\s*(20\d{2})(?!\d))?")
# Ngày đầu viết thiếu năm hay thiếu cả tháng. Phải có chữ "từ" ngay trước: "Kho số 1 - Ngày 30/06/2026" không phải từ ngày 1.
_NGAY_THIEU_RE = re.compile(rf"(?<!vat )(?<!dau )(\btu\s*(?:ngay)?\s*:?\s*)(\d{{1,2}})(?:[/.\-](\d{{1,2}}))?(?={_DEN}\d{{1,2}}/(\d{{1,2}})/(20\d{{2}})(?!\d))")
_MOC_RE = re.compile(r"(?<![\d/])(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<y>\d{4})(?!\d)|\b(?P<loai>thang|quy)\s*(?P<so>\d{1,2})(?!\d)(?:\s*(?:/|-|nam)?\s*(?P<nam>20\d{2})(?!\d))?"
                     r"|(?<![\d/.\-])(?P<so2>\d{1,2})\s*[/-]\s*(?P<nam2>20\d{2})(?!\d)")
# Mốc đứng một mình mà có các chữ này sát bên là một đầu của khoảng dài hơn, hoặc là ngày in. "Vật tư", "đầu tư" bỏ dấu cũng ra "tu".
_NUA_KHOANG_TRUOC = re.compile(r"(?:(?<!vat )(?<!dau )\btu|\bden|\btoi|\bhet|\bcuoi|\bgiua|\btruoc|\bsau|\bngay in|\bin ngay)\s*(?:het|cuoi|dau|giua)?\s*(?:ngay)?\s*:?\s*$")
_NGAY_DO_DANG = re.compile(r"\b(?:tu|den|toi)\s*(?:ngay)?\s*:?\s*$")
_TU_NGAY_RE = re.compile(r"(?<!vat )(?<!dau )\btu\s*(?:dau\s*)?(?:ngay)?\s*:?\s*$")
_MOT_NGAY_RE = re.compile(r"(?:(?:(?<!tu )(?<!tu: )|(?<=vat tu )|(?<=dau tu ))\bngay|\bden|\btoi|\btai)\s*:?\s*$")
_NUA_KHOANG_SAU = re.compile(r"\s*;?\s*(?:(?:den|toi|tro)\b|[-–—]\s*nay\b)")

_GIAI_DOAN_BANG = ("opening", "in", "out", "closing")


def _norm(value: Any) -> str:
    """Bỏ dấu, gộp khoảng trắng, hạ chữ thường — để so khớp tên cột."""
    return bo_dau(value)


def _ten_cot(value: Any) -> str:
    return _NGOAC_BO_QUA.sub("", _norm(value)).strip()


def _doc_ten_cot(text: str) -> tuple[str, str]:
    """
    Tên cột đã bỏ dấu → (giai đoạn, loại số); thiếu phần nào thì để trống phần đó, chữ lạ thì trống cả hai.

    "ton dau ky" → ("opening", ""), "tien nhap" → ("in", "value"), "sl" → ("", "qty"). "ton" trơ trọi → ("ton", ""): cuối kỳ hay không còn tuỳ các cột kia.
    """
    for loai, mau in (*_LOAI_SO, ("", "")):
        truoc = rf"(?:{mau}) (?:ton )?" if mau else ""
        for giai_doan, mau_gd in _GIAI_DOAN:
            if re.fullmatch(rf"{truoc}(?:{mau_gd}){_TRONG_KY}", text) or (mau and re.fullmatch(rf"(?:{mau_gd}){_TRONG_KY} (?:{mau})", text)):
                # "Dư đầu", "Dư cuối" đứng cạnh "Tồn đầu", "Tồn cuối" là tiền; đứng một mình thì không biết là gì, _build_columns xử.
                return giai_doan, "du" if not loai and re.match(r"(so )?du ", text) else loai
        if mau and re.fullmatch(mau, text):
            return "", loai
    return "", ""


def _la_tong(text: str) -> bool:
    """Tên tự nói là số của cả kỳ ("Nhập trong kỳ", "Tổng nhập"), nên cột "Nhập trả" đứng cạnh chỉ là phần con."""
    return text.startswith("tong ") or " trong " in text


def parse_vn_number(value: Any) -> Optional[float]:
    """
    Số theo quy ước Việt Nam: '.' phân nhóm nghìn, ',' phân thập phân.

        '57.660,45' -> 57660.45      '(21,00)' -> -21.0
        '25.000'    -> 25000.0       '25.5'    -> 25.5
        '0,00'      -> 0.0           ''        -> None

    Âm ghi bằng ngoặc đơn (chuẩn kế toán). Bản xuất PDF hay rơi vãi dấu ')'
    thừa giữa các ô — ngoặc chỉ được coi là dấu âm khi bọc CẢ HAI đầu.

    DẤU CHẤM ĐƠN ĐỘC — chỗ dễ sai chết người. '25.000' người Việt viết là hai
    mươi lăm nghìn, nhưng `float()` đọc thành 25.0. Với ô giá dầu thì sai lệch
    1000 lần đó đi thẳng vào `fuel_ratio` và làm hỏng toàn bộ hiệu chỉnh mà
    không báo một chữ nào. Nên: dấu chấm chỉ được coi là phân nhóm nghìn khi
    các nhóm sau nó ĐỀU đúng 3 chữ số ('25.000', '1.500.000'); ngược lại nó là
    dấu thập phân ('25.5', '0.75').

    Ô rỗng trả None ("chưa biết"), KHÔNG trả 0.0 — nhầm hai thứ này là cách
    nhanh nhất để bịa ra một con số tài chính.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace(" ", " ").replace(" ", "")
    if not text:
        return None

    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    if text.startswith("-"):
        negative, text = True, text[1:]

    text = text.strip("()")
    if not text or not any(c.isdigit() for c in text):
        return None

    if "," in text:
        # Có dấu phẩy -> phẩy là thập phân, chấm là phân nhóm nghìn.
        text = text.replace(".", "").replace(",", ".")
    elif _THOUSAND_GROUPS_RE.fullmatch(text):
        text = text.replace(".", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if negative else number


@dataclass
class ParseResult:
    lines: list[InventoryLine] = field(default_factory=list)
    warehouse: str = ""
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """
        Đọc sạch: có dòng, không lớp tự kiểm nào báo lệch, VÀ không thiếu cột
        thiết yếu.

        Vế cuối học được từ lần chạy thật đầu tiên (30/07/2026): parser đọc đúng
        tên kho, kỳ, mã hàng, tên hàng nhưng KHÔNG map được cột số nào, rồi vẫn
        trả ok=True vì `mismatches` rỗng — mà `mismatches` rỗng chính là *vì*
        không có cột nào để đối chiếu. Im lặng đúng lúc cần hét to nhất.
        """
        return (
            bool(self.lines)
            and not self.checks.get("mismatches")
            and not self.checks.get("missing_columns")
        )


_MA_DAY_DU = ("ma hang", "ma vat tu", "ma san pham", "ma vthh")


def _is_code_label(text: str) -> bool:
    return text.startswith(_MA_DAY_DU) or text in {"ma", "ma vt", "ma sp", "ma hh", "ma sku", "sku", "ma noi bo"}


def _is_name_label(text: str) -> bool:
    return (text.startswith(("ten hang", "ten vat tu", "ten san pham", "ten phien ban", "ten vthh", "ten mat hang", "ten, qu", "ten quy cach"))
            or text in {"ten", "ten vt", "ten sp", "ten hh", "san pham", "mat hang", "hang hoa"})


def _find_header(rows: list[list[Any]]) -> list[int]:
    """
    Các dòng tiêu đề, từ trên xuống; rỗng khi không có dòng nào ghi "Mã hàng".

    MISA xuất kiểu A — nhóm nằm CÙNG dòng với "Mã hàng", cột con ở dòng KẾ TIẾP:

        [7] Tên kho | Mã hàng | Tên hàng | ĐVT | Đầu kỳ  |         |
        [8]         |         |          |     | Số lượng| Giá trị | Đơn giá BQ

    Kiểu B — nhóm ở dòng TRÊN, cột con cùng dòng với "Mã hàng". Hai tầng cũng có thể đảo: "Số lượng", "Giá trị" ở trên, "Tồn đầu", "Nhập" ở dưới.

    Bỏ sót một dòng là mất nghĩa của cột mà vẫn đọc được mã hàng, tức là ra một bảng trông bình thường với con số sai. Nên lấy mọi dòng kề có tên cột số.
    """
    def dem(i: int) -> int:
        return sum(1 for c in rows[i] if _doc_ten_cot(_ten_cot(c)) not in (("", ""), ("ton", ""))) if 0 <= i < len(rows) else 0

    for i, row in enumerate(rows):
        if not any(_is_code_label(_norm(c)) for c in row):
            continue
        dau = cuoi = i
        while i - dau < 2 and dem(dau - 1) >= 1:
            dau -= 1
        while cuoi - i < 2 and dem(cuoi + 1) >= 2:      # dòng dưới có thể là dòng hàng, nên đòi hai ô
            cuoi += 1
        return list(range(dau, cuoi + 1))
    return []


@dataclass
class _Cot:
    i: int
    ten: str                    # tên trên tệp, để nói lại cho người đọc
    chu: str                    # tên đã bỏ dấu của tầng nói rõ nhất
    gd: str = ""
    loai: str = ""


@dataclass
class _BangCot:
    cols: dict[str, int] = field(default_factory=dict)      # tên trường -> chỉ số cột
    trung: list[tuple[str, _Cot, _Cot]] = field(default_factory=list)       # hai cột cùng nhận một trường: phải bằng nhau
    la: list[_Cot] = field(default_factory=list)            # cột có tên mà máy không hiểu
    co_tong: set[str] = field(default_factory=set)          # giai đoạn đã có cột tổng của cả kỳ


def _doc_mot_cot(i: int, tho: list[str], tren: list[str], gd_trai: str) -> _Cot:
    """
    Nghĩa của một cột, ghép từ các tầng tiêu đề. `tho`: chữ của chính ô ở từng tầng; `tren`: chữ các tầng trên sau khi kéo ô gộp sang phải; `gd_trai`: giai
    đoạn của cột bên trái, cho kiểu một tầng "Tồn đầu | Giá trị | Nhập | Giá trị".

    `gd` trống nghĩa là không hiểu.
    """
    duoi = tho[-1]
    tang = [*tren, duoi] if duoi else [t for t in tho if t]
    cot = _Cot(i, "", duoi or tang[-1])
    for t in tang:
        gd, loai = _doc_ten_cot(t)
        if t == duoi and not gd and not loai:
            return _Cot(i, "", duoi)                        # tầng dưới cùng có chữ lạ: tầng trên không cứu được
        if gd and cot.gd and gd != cot.gd and "ton" not in (gd, cot.gd):
            return _Cot(i, "", duoi)
        if loai and cot.loai and loai != cot.loai:
            return _Cot(i, "", duoi)
        cot.gd = cot.gd if gd in ("", "ton") and cot.gd else gd
        cot.loai = loai or cot.loai
    if not cot.gd and cot.loai and not any(tren):
        cot.gd = gd_trai
    return cot


def _build_columns(rows: list[list[Any]], dong: list[int]) -> _BangCot:
    """
    Ánh xạ tên trường -> chỉ số cột, kèm những chỗ phải so với số liệu mới biết đúng sai (`trung`, `la`).

    Ô gộp (merge) để lại ô trống ở các cột sau, nên chữ của tầng trên phải được kéo sang phải (forward-fill) cho tới khi gặp ô có chữ.
    """
    bang = _BangCot()
    cot_so: list[_Cot] = []
    ma: list[tuple[bool, int]] = []
    tren = [""] * (len(dong) - 1)
    ten_tren = [""] * (len(dong) - 1)
    gd_trai = ""
    for idx in range(max(len(rows[d]) for d in dong)):
        goc = ["" if (v := _cell(rows[d], idx)) is None else " ".join(str(v).split()) for d in dong]
        tho = [_ten_cot(v) for v in goc]
        for k, t in enumerate(tho[:-1]):
            if t:
                tren[k], ten_tren[k] = t, goc[k]
                tren[k + 1:] = [""] * (len(tren) - k - 1)            # sang nhóm mới thì chữ của tầng dưới không kéo theo
                ten_tren[k + 1:] = [""] * (len(tren) - k - 1)
        if not any(tho):
            continue
        nhan = True
        for t in tho:
            if _is_code_label(t):
                ma.append((not t.startswith(_MA_DAY_DU), idx))
            elif _is_name_label(t):
                bang.cols.setdefault("name", idx)
            elif t in {"dvt", "don vi tinh", "don vi", "dv tinh", "dv"}:
                bang.cols.setdefault("unit", idx)
            elif t.startswith("ten kho"):
                bang.cols.setdefault("warehouse", idx)
            else:
                continue
            break
        else:
            nhan = False
        if nhan:
            gd_trai = ""
            continue
        cot = _doc_mot_cot(idx, tho, tren, gd_trai)
        cot.ten = " / ".join(dict.fromkeys(t for t in ([*ten_tren, goc[-1]] if goc[-1] else goc) if t))
        gd_trai = cot.gd
        (cot_so if cot.gd else bang.la).append(cot)
    if ma:
        bang.cols["code"] = min(ma)[1]                      # "Mã hàng" thắng "Mã" đứng trước nó, vì "Mã" có thể là mã nhóm

    # Cột chỉ ghi "Tồn" là cuối kỳ khi ba giai đoạn kia đã có.
    co = {c.gd for c in cot_so}
    for c in cot_so:
        if c.gd == "ton" and "closing" not in co and {"opening", "in", "out"} <= co:
            c.gd = "closing"
    for gd in _GIAI_DOAN_BANG:
        cung = [c for c in cot_so if c.gd == gd]
        co_ton = any(c.loai in ("", "qty") for c in cung)
        nhom: dict[str, list[_Cot]] = {}
        for c in cung:
            loai = ("value" if co_ton else "qty") if c.loai == "du" else c.loai or "qty"      # tên trần ("Nhập", "Tồn đầu") là số lượng
            nhom.setdefault(loai, []).append(c)
        for loai, ds in nhom.items():
            tong = [c for c in ds if _la_tong(c.chu)] if gd in ("in", "out") else []
            if tong and loai == "qty":
                bang.co_tong.add(gd)
            chon, *khac = sorted(tong or ds, key=lambda c: (c.loai in ("", "du"), c.i))
            bang.cols[f"{gd}_{loai}"] = chon.i
            bang.trung += [(f"{gd}_{loai}", chon, c) for c in khac]
    return bang


def _cell(row: list[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _moc(m: re.Match[str], nam_muon: Optional[int] = None) -> Optional[tuple[dt.date, dt.date]]:
    """Một mốc trong tệp (ngày, tháng, quý) → ngày đầu, ngày cuối của mốc đó. None khi thiếu năm hay số không có thật."""
    try:
        if m["d"]:
            ngay = dt.date(int(m["y"]), int(m["m"]), int(m["d"]))
            return ngay, ngay
        nam = int(m["nam"] or m["nam2"] or nam_muon or 0)
        dai, so = (3 if m["loai"] == "quy" else 1), int(m["so"] or m["so2"])
        cuoi = so * dai
        return dt.date(nam, cuoi - dai + 1, 1), dt.date(nam, cuoi, monthrange(nam, cuoi)[1])
    except ValueError:
        return None


def _ngay_truoc(text: str, m: re.Match[str]) -> str:
    """Vài chữ sát trước một mốc. Cắt ngắn vì tìm lại từ đầu ô cho từng mốc thì một ô dài đầy chữ "tháng 6" mất cả phút."""
    return text[max(0, m.start() - 40):m.start()]


def _doc_ky(text: str) -> tuple[str, str] | None:
    """
    Kỳ của bảng từ phần đầu tệp (đã bỏ dấu) → (ngày đầu, ngày cuối), hoặc None khi không chắc.

    Nhận hai kiểu: hai mốc nối bằng "đến", và một tháng hay quý đứng riêng. "Từ đầu năm đến tháng 6", "luỹ kế tháng 6", "từ tháng 6", hai tháng kể cạnh nhau thì trả None:
    lấy một tháng làm cả kỳ thì số ngày sai, và phép soát hàng bán chậm mất phát hiện mà không ai biết. Ngày ký, ngày in đứng một mình không phải kỳ.
    """
    text = _NGAY_ISO_RE.sub(r"\3/\2/\1", _SO_VAN_BAN_RE.sub(" ", text))
    text = _QUY_LA_MA_RE.sub(lambda m: f"quy {('i', 'ii', 'iii', 'iv').index(m[1]) + 1}", _NGAY_CHAM_RE.sub(r"\1/\3/\4", text))
    text = _NGAY_CHU_RE.sub(lambda m: m[1] + "/".join(x for x in m.groups()[1:] if x), text)
    if re.search(r"(?<!\d)\d{1,2}\s*thang\s*\d", text):
        return None                             # "Kho 2 tháng 6/2026": số 2 là ngày hay tên kho thì không biết
    text = _NGAY_THIEU_RE.sub(lambda m: f"{m[1]}{m[2]}/{m[3] or m[4]}/{m[5]}", text)          # "từ 15/3 đến 20/3/2026"
    text = re.sub(r"(20\d{2})\s*[-–—]\s*(?=\d)", r"\1 - ", text)
    moc = list(_MOC_RE.finditer(text))

    khoang: set[Optional[tuple[dt.date, dt.date]]] = set()
    for a, b in zip(moc, moc[1:]):
        noi = text[a.end():b.start()]
        if ";" in noi and not _TU_NGAY_RE.search(_ngay_truoc(text, a)):
            continue                            # hai dòng khác nhau: "...Thông tư ... ngày 27/10/2025", dòng dưới "Đến ngày 30/06/2026"
        if re.fullmatch(_DEN, noi):
            if not re.search(r"den|toi", noi) and (bool(a["d"]) != bool(b["d"]) or a["d"] and _MOT_NGAY_RE.search(_ngay_truoc(text, a))):
                return None                     # "Tháng 5/2026 - 05/06/2026", "Đến ngày 31/05/2026 - 05/06/2026": gạch nối có thể chỉ ngăn kỳ với ngày in
            cuoi = _moc(b)
            dau = _moc(a, cuoi[1].year) if cuoi else None
            giua_chung = re.search(r"\b(?:cuoi|giua)\s*$", _ngay_truoc(text, a))
            khoang.add((dau[0], cuoi[1]) if dau and cuoi and dau[0] <= cuoi[1] and not giua_chung else None)
    if not khoang:
        thang = [m for m in moc if not m["d"]]
        nam = {int(n) for m in thang if (n := m["nam"] or m["nam2"])}
        do_dang = any((_NGAY_DO_DANG if m["d"] else _NUA_KHOANG_TRUOC).search(_ngay_truoc(text, m)) or _NUA_KHOANG_SAU.match(text, m.end()) for m in moc)
        if len(nam) != 1 or do_dang or re.search(r"\bluy ke\b|\bdau nam\b", text):
            return None
        khoang = {_moc(m, min(nam)) for m in thang}
    if len(khoang) != 1 or (ky := khoang.pop()) is None:
        return None
    return ky[0].isoformat(), ky[1].isoformat()


def parse_inventory_table(rows: list[list[Any]]) -> ParseResult:
    """
    Đọc bảng TỔNG HỢP TỒN KHO đã ở dạng ma trận ô.

    Không tự sửa gì. Mọi nghi ngờ đi vào `warnings` / `checks` để
    audit_inventory và người đọc quyết định.
    """
    res = ParseResult()
    rows = [r for r in rows if r is not None]

    # --- siêu dữ liệu: tên kho + khoảng thời gian --------------------------
    blob = "\n".join(" ".join("" if c is None else str(c) for c in r) for r in rows[:12])
    if (m := _WAREHOUSE_RE.search(blob)):
        res.warehouse = m.group(1).strip()
    hdr = _find_header(rows)
    # Chỉ đọc kỳ ở phần trên tiêu đề: tên hàng ghi "HSD 12/2026" không phải kỳ của bảng.
    dau_tep = rows[:min(12, hdr[0]) if hdr else 12]
    if (ky := _doc_ky(" ; ".join(_norm(" ".join("" if c is None else str(c) for c in r)) for r in dau_tep))):
        res.period_start, res.period_end = ky
    else:
        res.warnings.append(
            "Không đọc được khoảng thời gian của kỳ — các kiểm tra phụ thuộc số "
            "ngày (hàng chết, hàng bán chậm) sẽ bị bỏ qua."
        )

    if not hdr:
        co_ten = any(any(_is_name_label(_norm(c)) for c in r) and any(_doc_ten_cot(_ten_cot(c))[0] for c in r) for r in rows[:30])
        res.warnings.append("Bảng có tên hàng mà không có cột mã hàng: thêm một cột 'Mã', đánh số 1, 2, 3 cũng được, và dùng đúng mã đó trong phiếu đếm." if co_ten
                            else "Không tìm thấy dòng tiêu đề có cột 'Mã hàng'. Bảng sai định dạng?")
        res.checks = {"missing_columns": ["header"], "mismatches": []}
        return res

    bang_cot = _build_columns(rows, hdr)
    cols = bang_cot.cols
    if "code" not in cols:
        res.warnings.append("Không xác định được cột 'Mã hàng'.")
        res.checks = {"missing_columns": ["code"], "mismatches": []}
        return res

    missing = [k for k in ("opening_qty", "in_qty", "out_qty", "closing_qty")
               if k not in cols]
    if missing:
        res.warnings.append(
            f"Thiếu cột: {', '.join(_TEN_COT[k] for k in missing)}. Nhập hay xuất chia nhiều cột (nhập mua, nhập trả...) thì cộng lại thành một cột. Bản xuất có thể bị cắt cột "
            "(PDF nhiều trang thường tách Xuất kho / Cuối kỳ sang trang riêng)."
        )

    # --- dòng dữ liệu -------------------------------------------------------
    totals_row: Optional[list[Any]] = None
    unit_mismatches: list[dict[str, Any]] = []
    ten_kho: list[str] = []
    kho_nhom = ""                                           # kho của nhóm đang đọc ("Tên kho : Kho chính")
    cong_nhom: list[tuple[list[Any], int]] = []             # dòng "Cộng" và số dòng hàng đã đọc trước nó
    dong_nhom = 0

    dong_tho: list[list[Any]] = []                          # dòng gốc của từng dòng hàng, để so các cột chưa hiểu
    for row in rows[hdr[-1] + 1:]:
        code = _cell(row, cols.get("code"))
        code_text = "" if code is None else str(code).strip()
        first = _norm(row[0] if row else "")

        name = str(_cell(row, cols.get("name")) or "").strip()
        unit = str(_cell(row, cols.get("unit")) or "").strip()
        if first.startswith("tong cong") or _norm(code_text).startswith("tong cong") or (not code_text and _norm(name).startswith("tong cong")):
            totals_row = row
            continue
        if not name and not unit and any(_DONG_CONG_RE.fullmatch(x) for x in (first, _norm(code_text))):
            cong_nhom.append((row, len(res.lines)))
            continue
        # Bản xuất gộp nhóm ("Tên kho : Kho chính", "Nhóm VTHH: ...") để tên nhóm ở cột mã, có khi kèm số cộng của nhóm. Đọc nó thành mã hàng là
        # đếm hai lần cả nhóm; dòng tổng mà cũng vắng thì không lớp tự kiểm nào kêu.
        nhom = next((x for x in (code_text, str(row[0] or "").strip() if row else "") if ":" in x), "")
        if nhom and not name and not unit:
            dong_nhom += 1
            if _norm(nhom).startswith(("ten kho", "kho")):
                kho_nhom = re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", nhom.split(":", 1)[1]).strip()
                ten_kho.append(kho_nhom)
            continue
        if not code_text:
            continue

        kho = str(_cell(row, cols.get("warehouse")) or "").strip()
        line = InventoryLine(code=code_text, name=name, unit=unit, warehouse=kho or kho_nhom)
        if kho:
            ten_kho.append(kho)
        for stage in ("opening", "in", "out", "closing"):
            qty = parse_vn_number(_cell(row, cols.get(f"{stage}_qty")))
            val = parse_vn_number(_cell(row, cols.get(f"{stage}_value")))
            setattr(line, f"{stage}_qty", 0.0 if qty is None else qty)
            setattr(line, f"{stage}_value", val)

            # Lớp tự kiểm 1: đơn giá BQ trong file vs giá trị/số lượng ta tính.
            stated = parse_vn_number(_cell(row, cols.get(f"{stage}_unit")))
            if stated and val is not None and qty and abs(qty) > _QTY_TOL:
                computed = val / qty
                if abs(computed - stated) > max(_UNIT_TOL, abs(stated) * 0.001):
                    unit_mismatches.append({
                        "mã": line.code, "cột": stage,
                        "đơn_giá_trong_file": stated,
                        "đơn_giá_tính_lại": round(computed, 2),
                    })
        res.lines.append(line)
        dong_tho.append(row)

    if not res.lines:
        res.warnings.append("Không đọc được dòng hàng nào sau tiêu đề.")
        res.checks = {"missing_columns": [], "mismatches": []}
        return res

    ten_kho = [k for k in dict.fromkeys(ten_kho) if k]
    if ten_kho and (len(ten_kho) > 1 or not res.warehouse):
        res.warehouse = ", ".join(ten_kho)
    if dong_nhom:
        res.warnings.append(f"Bỏ qua {dong_nhom} dòng tên nhóm trong bảng (tên kho, nhóm hàng): không phải mã hàng.")
    lap = [ma for ma, n in Counter(d.code for d in res.lines).items() if n > 1]
    if lap:
        res.warnings.append(
            f"{len(lap)} mã nằm ở nhiều dòng (ví dụ {', '.join(lap[:3])}), có thể vì bảng gồm nhiều kho: mỗi dòng được soát riêng, và các mã này không được ghép cặp."
        )

    res.warnings += _noi_cot_tien_bo_qua(bang_cot, dong_tho)
    res.checks = _verify(res, totals_row, cong_nhom, cols, unit_mismatches)
    res.checks["missing_columns"] = missing
    nghi_cot = _kiem_cot(bang_cot, res.lines, dong_tho)
    res.checks["mismatches"] += nghi_cot
    if res.checks["mismatches"]:
        res.warnings.append(
            f"{len(res.checks['mismatches'])} điểm không khớp khi tự kiểm — nhiều "
            "khả năng bảng bị LỆCH CỘT lúc đọc. Đối chiếu lại trước khi dùng số."
        )
        res.warnings += [m["cách_sửa"] for m in nghi_cot]
        res.warnings += _noi_lech_tong(res)
        res.warnings += [f"{m['số_dòng']} trên {m['trên']} dòng có đầu kỳ cộng nhập trừ xuất khác cuối kỳ: xem cột nào bị lấy nhầm." for m in res.checks["mismatches"] if m["loại"] == "không_cân"]
    return res


_TEN_COT = {"opening_qty": "số lượng đầu kỳ", "opening_value": "giá trị đầu kỳ", "in_qty": "số lượng nhập", "in_value": "giá trị nhập",
            "out_qty": "số lượng xuất", "out_value": "giá trị xuất", "closing_qty": "số lượng cuối kỳ", "closing_value": "giá trị cuối kỳ"}


def _khong_can(d: InventoryLine, loai: str, dung_sai: float) -> bool:
    dau = {"opening": 1, "in": 1, "out": -1, "closing": -1}
    return abs(sum(s * (getattr(d, f"{gd}_{loai}") or 0.0) for gd, s in dau.items())) > dung_sai


def _kiem_cot(bang: _BangCot, lines: list[InventoryLine], dong_tho: list[list[Any]]) -> list[dict[str, Any]]:
    """
    Hai kiểu lấy nhầm cột mà tên cột không tự nói ra, phải so với số liệu:

    * hai cột cùng nhận một trường mà số khác nhau (hai kho đặt cạnh nhau, tiền và lượng cùng ghi "Nhập");
    * cột "Nhập trả hàng", "Xuất huỷ", "Chuyển kho" máy không hiểu, có số ở đúng những dòng không cân: cột nhập hay xuất đã lấy mới là một phần. Dòng có số ở cột đó mà vẫn
      cân thì cột đó là phần con đã gộp sẵn, không báo.
    """
    ra: list[dict[str, Any]] = []
    for truong, chon, khac in bang.trung:
        if any((parse_vn_number(_cell(r, chon.i)) or 0.0) != (parse_vn_number(_cell(r, khac.i)) or 0.0) for r in dong_tho):
            ra.append({"loại": "cột_trùng", "cột": truong, "tên_cột": [chon.ten, khac.ten],
                       "cách_sửa": f"Cột '{chon.ten}' và cột '{khac.ten}' đều có thể là {_TEN_COT.get(truong, truong)} mà số khác nhau: ghi rõ số lượng hay giá trị ở tên cột, "
                                   "mỗi kho để một bảng riêng, rồi gửi lại."})
    cols = bang.cols
    du = {loai: all(f"{gd}_{loai}" in cols for gd in _GIAI_DOAN_BANG) for loai in ("qty", "value")}
    trong = [i for k, i in cols.items() if k.startswith(("opening_", "closing_"))]
    for c in bang.la:
        m = _NHAP_XUAT_LA.match(c.chu)
        gd = {"nhap": "in", "xuat": "out"}[m[1]] if m else ""
        if not gd and not (trong and min(trong) < c.i < max(trong)):
            continue
        if {gd} <= bang.co_tong or bang.co_tong == {"in", "out"}:
            continue
        loai = "value" if _TEN_TIEN.match(c.chu) else "qty"
        co_so = [d for d, r in zip(lines, dong_tho) if parse_vn_number(_cell(r, c.i))]
        if du[loai]:
            lech = sum(_khong_can(d, loai, _QTY_TOL if loai == "qty" else 1000.0) for d in co_so)
            sai = lech > 0 and lech * 2 >= len(co_so)
        else:                                               # thiếu cột số lượng thì đã báo riêng; thiếu cột tiền thì không có gì để so
            lech, sai = len(co_so), loai == "value" and bool(co_so) and f"{gd}_value" in cols
        if sai:
            ra.append({"loại": "cột_chưa_hiểu", "cột": c.ten, "số_dòng": lech,
                       "cách_sửa": f"Cột '{c.ten}' có số mà máy chưa biết cộng vào đâu, và {lech} dòng có số ở cột này không cân khi bỏ nó ra: cộng nó vào cột nhập hoặc cột xuất rồi gửi lại."
                       if du[loai] else f"Cột '{c.ten}' có số mà máy chưa biết cộng vào đâu, và bảng không đủ cột tiền để kiểm: cộng nó vào cột giá trị nhập hoặc xuất rồi gửi lại."})
    return ra


def _noi_cot_tien_bo_qua(bang: _BangCot, dong_tho: list[list[Any]]) -> list[str]:
    """Bảng có cột tiền mà máy không hiểu tên ("Giá vốn xuất", "TT") thì phần tiền đó để trống, không sai, nhưng phải nói: người đọc tưởng đã soát cả tiền."""
    thieu = [k for gd in _GIAI_DOAN_BANG if f"{gd}_qty" in bang.cols and (k := f"{gd}_value") not in bang.cols]
    trai = min((i for k, i in bang.cols.items() if k.endswith("_qty")), default=0)          # "TT" ở đầu bảng là số thứ tự
    la = [c.ten for c in bang.la if c.i > trai and _TEN_TIEN_LA.match(c.chu) and any(parse_vn_number(_cell(r, c.i)) for r in dong_tho)]
    if not thieu or not la:
        return []
    return [f"Chưa đọc được {', '.join(_TEN_COT[k] for k in thieu)}, nên các phép soát cần số tiền đó bị bỏ. Cột máy chưa hiểu: {', '.join(repr(t) for t in dict.fromkeys(la))}. "
            "Đổi tên cột thành 'Giá trị nhập', 'Giá trị xuất'... rồi gửi lại nếu đó là số tiền này."]


def _noi_lech_tong(res: ParseResult) -> list[str]:
    """
    Dòng Tổng cộng không khớp thì nói cột nào, và mã nào đáng xem trước: mã nằm ở hai dòng mà thừa ra đúng bằng một dòng của nó, hay dòng tự nó
    không cân (đầu kỳ cộng nhập trừ xuất khác cuối kỳ). Nhiều dòng không cân thì là đọc lệch cột, không kể mã. Chỉ nói tên cột và mã; không sửa gì.
    """
    lech = {m["cột"]: m["tính_lại"] - m["trong_file"] for m in res.checks["mismatches"] if m["loại"] == "tổng_cộng"}
    if not lech:
        return []
    cau = f"Dòng tổng của bảng không bằng các dòng cộng lại ở cột {', '.join(_TEN_COT[c] for c in lech)}."

    def bang(x: Optional[float], cot: str) -> bool:
        return abs((x or 0.0) - lech[cot]) <= (_QTY_TOL if cot.endswith("qty") else _VALUE_TOL)

    dem = Counter(d.code for d in res.lines)
    lap = {d.code for d in res.lines if dem[d.code] > 1 and all(bang(getattr(d, c), c) for c in lech)}
    if lap:
        return [f"{cau} Phần thừa đúng bằng một dòng của mã {', '.join(sorted(lap)[:3])}, mã này nằm ở nhiều dòng: xem có bị chép lặp không."]
    nghi = [d.code for d in res.lines if any(_khong_can(d, loai, _QTY_TOL if loai == "qty" else _VALUE_TOL) for loai in {c.rsplit("_", 1)[1] for c in lech})]
    return [cau + (f" Dòng của mã {', '.join(nghi)} tự nó cũng không cân: xem trước." if 0 < len(nghi) <= 5 else "")]


def _kiem_cong_nhom(lines: list[InventoryLine], cong_nhom: list[tuple[list[Any], int]], cols: dict[str, int]) -> list[dict[str, Any]]:
    """
    Mỗi dòng "Cộng" phải bằng tổng các dòng hàng đứng ngay trên nó, bắt đầu từ một dòng "Cộng" trước đó hoặc từ đầu bảng (cộng nhóm nằm trong cộng kho).

    Mọi cột của một dòng "Cộng" phải khớp cùng MỘT đoạn. Không đoạn nào khớp thì báo theo đoạn gần nhất.
    """
    lech_het: list[dict[str, Any]] = []
    moc = [0]
    for row, den in cong_nhom:
        gan_nhat: Optional[list[dict[str, Any]]] = None
        for tu in sorted({m for m in moc if m < den}, reverse=True):
            lech: list[dict[str, Any]] = []
            for stage in ("opening", "in", "out", "closing"):
                for kind, tol in (("qty", _QTY_TOL), ("value", _VALUE_TOL)):
                    stated = parse_vn_number(_cell(row, cols.get(f"{stage}_{kind}")))
                    if stated is None:
                        continue
                    computed = sum(v for ln in lines[tu:den] if (v := getattr(ln, f"{stage}_{kind}")) is not None)
                    if abs(computed - stated) > max(tol, abs(stated) * 1e-6):
                        lech.append({"loại": "cộng_nhóm", "dòng_hàng": f"{tu + 1}-{den}", "cột": f"{stage}_{kind}", "trong_file": stated, "tính_lại": round(computed, 2)})
            gan_nhat = lech if gan_nhat is None else gan_nhat
            if not lech:
                gan_nhat = []
                break
        lech_het += gan_nhat or []
        moc.append(den)
    return lech_het


def _verify(
    res: ParseResult,
    totals_row: Optional[list[Any]],
    cong_nhom: list[tuple[list[Any], int]],
    cols: dict[str, int],
    unit_mismatches: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Lớp tự kiểm 1 (đơn giá) + lớp 2 (dòng Tổng cộng của chính file).

    Không có "Tổng cộng" thì đối chiếu bằng các dòng "Cộng": một dòng "Cộng" duy nhất, đứng cuối (hoặc đứng đầu) là tổng cả bảng; nhiều dòng thì mỗi dòng là tổng của
    kho hay nhóm đứng ngay trên nó.
    """
    mismatches: list[dict[str, Any]] = []
    mismatches += [{"loại": "đơn_giá", **m} for m in unit_mismatches]
    # Đủ bốn cột mà quá nửa số dòng không cân thì gần như chắc là lấy nhầm cột (nhập chia nhiều cột, cột bị xê). Vài dòng không cân là việc của audit_inventory.
    if all(f"{gd}_qty" in cols for gd in ("opening", "in", "out", "closing")):
        lech = sum(_khong_can(d, "qty", _QTY_TOL) for d in res.lines)
        if lech >= 3 and lech * 2 > len(res.lines):
            mismatches.append({"loại": "không_cân", "số_dòng": lech, "trên": len(res.lines)})

    totals_checked: dict[str, Any] = {}
    if totals_row is None and len(cong_nhom) == 1 and cong_nhom[0][1] in (0, len(res.lines)):
        totals_row, cong_nhom = cong_nhom[0][0], []
    if totals_row is not None:
        for stage in ("opening", "in", "out", "closing"):
            for kind, tol in (("qty", _QTY_TOL), ("value", _VALUE_TOL)):
                idx = cols.get(f"{stage}_{kind}")
                stated = parse_vn_number(_cell(totals_row, idx))
                if stated is None:
                    continue
                vals = [getattr(ln, f"{stage}_{kind}") for ln in res.lines]
                computed = sum(v for v in vals if v is not None)
                totals_checked[f"{stage}_{kind}"] = {
                    "trong_file": stated, "tính_lại": round(computed, 2),
                }
                if abs(computed - stated) > max(tol, abs(stated) * 1e-6):
                    mismatches.append({
                        "loại": "tổng_cộng", "cột": f"{stage}_{kind}",
                        "trong_file": stated, "tính_lại": round(computed, 2),
                    })
    elif cong_nhom:
        mismatches += _kiem_cong_nhom(res.lines, cong_nhom, cols)
        totals_checked["note"] = f"Bản xuất không có dòng 'Tổng cộng'; đã đối chiếu {len(cong_nhom)} dòng cộng theo kho hoặc nhóm."
    else:
        totals_checked["note"] = (
            "Bản xuất không có dòng 'Tổng cộng' — mất một lớp đối chiếu."
        )

    return {
        "rows_parsed": len(res.lines),
        "totals": totals_checked,
        "mismatches": mismatches,
    }


def _rows_from_workbook(source: Any, sheet: Optional[str]) -> list[list[Any]]:
    """openpyxl -> list[list], có trần `_MAX_ROWS`. Logic ở `doc_xlsx` (một chỗ, R4)."""
    return doc_dong_xlsx(source, sheet, max_rows=_MAX_ROWS)


def load_xlsx(path: str, sheet: Optional[str] = None) -> ParseResult:
    """Đọc thẳng file Excel do MISA/Fast/Bravo xuất ra."""
    return parse_inventory_table(_rows_from_workbook(path, sheet))


def load_xlsx_bytes(data: bytes, sheet: Optional[str] = None) -> ParseResult:
    """Như `load_xlsx` nhưng nhận nội dung file. Kiểm dạng tệp ở `doc_xlsx.doc_dong_xlsx_bytes` (một chỗ, R4)."""
    return parse_inventory_table(doc_dong_xlsx_bytes(data, sheet, max_rows=_MAX_ROWS))


__all__ = [
    "ParseResult",
    "parse_inventory_table",
    "parse_vn_number",
    "load_xlsx",
    "load_xlsx_bytes",
]
