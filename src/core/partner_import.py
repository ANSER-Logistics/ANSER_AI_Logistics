"""
src/core/partner_import.py — đọc DANH SÁCH KHÁCH HÀNG / NHÀ CUNG CẤP của MISA.

Hai bảng này cùng một khuôn, chỉ khác chữ trong tiêu đề cột mã:

    STT | Mã khách hàng    | Tên khách hàng    | Địa chỉ | Công nợ | Mã số thuế | Điện thoại
    STT | Mã nhà cung cấp  | Tên nhà cung cấp  | Địa chỉ | Công nợ | Mã số thuế | Điện thoại

CỘT 'CÔNG NỢ' LÀ SỐ DƯ, KHÔNG PHẢI TUỔI NỢ
------------------------------------------
Một con số duy nhất cho mỗi đối tác, không có ngày hoá đơn. Từ đây phân tích
được mức độ tập trung, số dư ngược dấu, đối tác trùng — nhưng KHÔNG phân tích
được nợ quá hạn bao lâu. Muốn có tuổi nợ phải xin thêm 'Sổ chi tiết công nợ
phải thu'. Module này không giả vờ biết thứ nó không biết.

BẢNG CÔNG NỢ CHI TIẾT (mỗi dòng một hoá đơn) đọc bằng `parse_invoice_table`, để tính tuổi nợ. Bố cục suy từ tên cột
thường gặp, CHƯA đối chiếu với bản xuất thật nào: bảng thiếu đối tác trên từng dòng (kiểu nhóm theo khách) bị từ chối.

TỰ KIỂM
-------
Cột STT của MISA chạy liên tục 1..N. Đọc ra N dòng mà STT lớn nhất khác N thì
đã bỏ sót hoặc nhân đôi dòng — bắt được lỗi đọc bảng mà không cần dòng tổng
(hai file thật đều có dòng 'Tổng' bỏ trống mọi cột số).
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Optional

from src.core.bang_gia_van_tai import doc_ngay
from src.core.doc_xlsx import TRAN_DONG_BANG_DANH_MUC, doc_dong_xlsx
from src.core.inventory_import import parse_vn_number
from src.core.tax_id import chuan_hoa
from src.core.utils import bo_dau

_MAX_ROWS = TRAN_DONG_BANG_DANH_MUC

KHACH_HANG = "khách hàng"
NHA_CUNG_CAP = "nhà cung cấp"

# Tên pháp nhân bắt buộc phải có mã số thuế; tên người thì không.
_PHAP_NHAN_RE = re.compile(
    r"^(công ty|cty|c\.ty|chi nhánh|doanh nghiệp|dn tư nhân|tổng công ty|"
    r"hợp tác xã|htx|trung tâm|nhà máy|xí nghiệp|tập đoàn|văn phòng|ngân hàng|"
    r"cửa hàng|trường|viện|bệnh viện)\b",
    re.IGNORECASE,
)


_norm = bo_dau


@dataclass
class Partner:
    """
    Một đối tác. `balance=None` nghĩa là CHƯA BIẾT số dư, không phải bằng 0 —
    cùng nguyên tắc với InventoryLine.
    """
    code: str
    name: str = ""
    address: str = ""
    balance: Optional[float] = None
    tax_id: str = ""
    phone: str = ""
    role: str = ""

    def label(self) -> str:
        return f"{self.code} {self.name}".strip()

    def la_phap_nhan(self) -> bool:
        """Có phải tổ chức không — quyết định việc thiếu mã số thuế có phải lỗi."""
        return bool(_PHAP_NHAN_RE.match((self.name or "").strip()))


@dataclass
class PartnerParseResult:
    partners: list[Partner] = field(default_factory=list)
    role: str = ""
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return (
            bool(self.partners)
            and not self.checks.get("missing_columns")
            and not self.checks.get("stt_mismatch")
        )


# --- tìm tiêu đề ----------------------------------------------------------
# (tên trường, các cách MISA đặt tên cột)
_COT = (
    ("code", ("ma khach hang", "ma nha cung cap", "ma doi tac", "ma ncc", "ma kh", "ma")),
    ("name", ("ten khach hang", "ten nha cung cap", "ten doi tac", "ten ncc", "ten kh", "ten")),
    ("address", ("dia chi",)),
    ("balance", ("cong no", "so du", "du no")),
    ("tax_id", ("ma so thue", "mst")),
    ("phone", ("dien thoai", "so dien thoai", "dt")),
)
_BAT_BUOC = ("code", "name")


def _tim_tieu_de(rows: list[list[Any]]) -> Optional[int]:
    """Dòng tiêu đề là dòng đầu tiên có cả cột mã lẫn cột tên."""
    for i, row in enumerate(rows[:30]):
        o = [_norm(c) for c in row]
        co_ma = any(t.startswith("ma ") or t == "ma" for t in o)
        co_ten = any(t.startswith("ten") for t in o)
        if co_ma and co_ten:
            return i
    return None


def _map_cot(row: list[Any], cot: tuple = _COT) -> dict[str, int]:
    """
    Gán cột theo tiêu đề. Duyệt các bí danh dài trước để 'mã số thuế' không bị
    cột 'mã' nuốt mất — thứ tự khớp ở đây quyết định đúng sai của cả bảng.
    """
    o = [_norm(c) for c in row]
    dung: set[int] = set()
    ra: dict[str, int] = {}
    cap = [(truong, bd) for truong, bds in cot for bd in bds]
    cap.sort(key=lambda x: -len(x[1]))
    for truong, bd in cap:
        if truong in ra:
            continue
        for i, text in enumerate(o):
            if i in dung or not text:
                continue
            if text == bd or text.startswith(bd + " "):
                ra[truong] = i
                dung.add(i)
                break
    return ra


def _doan_vai_tro(rows: list[list[Any]], hdr: dict[str, int], i_hdr: int) -> str:
    blob = _norm(" ".join(
        " ".join("" if c is None else str(c) for c in r) for r in rows[:i_hdr + 1]
    ))
    if "nha cung cap" in blob:
        return NHA_CUNG_CAP
    if "khach hang" in blob:
        return KHACH_HANG
    return ""


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_partner_table(rows: list[list[Any]], role: str = "") -> PartnerParseResult:
    """Đọc bảng đối tác từ `list[list]` — nguồn nào cũng nạp được."""
    res = PartnerParseResult(role=role)
    if len(rows) > _MAX_ROWS:
        res.warnings.append(f"Bảng có {len(rows)} dòng, vượt trần {_MAX_ROWS} — cắt bớt.")
        rows = rows[:_MAX_ROWS]

    i_hdr = _tim_tieu_de(rows)
    if i_hdr is None:
        res.warnings.append("Không tìm thấy dòng tiêu đề có cả cột mã lẫn cột tên.")
        res.checks["missing_columns"] = list(_BAT_BUOC)
        return res

    hdr = _map_cot(rows[i_hdr])
    thieu = [t for t in _BAT_BUOC if t not in hdr]
    if thieu:
        res.checks["missing_columns"] = thieu
        res.warnings.append(f"Thiếu cột bắt buộc: {', '.join(thieu)}.")
        return res
    res.checks["columns"] = dict(hdr)
    if "balance" not in hdr:
        res.warnings.append("Không có cột 'Công nợ' — chỉ đọc được danh mục đối tác.")

    if not res.role:
        res.role = _doan_vai_tro(rows, hdr, i_hdr)

    def o(row: list[Any], truong: str) -> Any:
        i = hdr.get(truong)
        return row[i] if i is not None and i < len(row) else None

    stt_max = 0
    i_stt = next((i for i, c in enumerate(rows[i_hdr]) if _norm(c) == "stt"), None)

    for row in rows[i_hdr + 1:]:
        ma = _text(o(row, "code"))
        if not ma or _norm(ma) in {"tong", "tong cong", "cong"}:
            continue
        if i_stt is not None and i_stt < len(row):
            n = parse_vn_number(row[i_stt])
            if n is not None:
                stt_max = max(stt_max, int(n))
        res.partners.append(Partner(
            code=ma,
            name=_text(o(row, "name")),
            address=_text(o(row, "address")),
            balance=parse_vn_number(o(row, "balance")) if "balance" in hdr else None,
            # Qua chuan_hoa chứ không qua _text: ô mã số thuế định dạng kiểu số
            # bị Excel cắt mất số 0 đứng đầu, chỉ chuan_hoa mới bù lại được.
            tax_id=chuan_hoa(o(row, "tax_id")),
            phone=_text(o(row, "phone")),
            role=res.role,
        ))

    if not res.partners:
        res.warnings.append("Không đọc được dòng đối tác nào.")

    # Tự kiểm: STT liên tục 1..N thì STT lớn nhất phải bằng số dòng đọc được.
    if stt_max and stt_max != len(res.partners):
        res.checks["stt_mismatch"] = {"stt_lớn_nhất": stt_max, "số_dòng_đọc": len(res.partners)}
        res.warnings.append(
            f"STT lớn nhất là {stt_max} nhưng chỉ đọc được {len(res.partners)} dòng — "
            "có dòng bị bỏ sót hoặc đọc trùng."
        )

    trung = [m for m, n in _dem(p.code for p in res.partners) if n > 1]
    if trung:
        res.checks["duplicate_codes"] = trung
        res.warnings.append(f"Mã đối tác lặp trong file: {', '.join(trung[:5])}.")
    return res


def _dem(it: Any) -> list[tuple[str, int]]:
    d: dict[str, int] = {}
    for x in it:
        d[x] = d.get(x, 0) + 1
    return sorted(d.items())


def _rows_from_workbook(source: Any, sheet: Optional[str]) -> list[list[Any]]:
    """Logic mở file ở `doc_xlsx` (một chỗ, R4). Vượt trần dòng thì DỪNG ĐỌC và báo lỗi (#210), như tồn kho: trước đây đọc hết rồi
    `parse_partner_table` mới cắt bớt, tốn CPU cho phần sắp bỏ và trả một danh sách thiếu mà trông như đủ."""
    return doc_dong_xlsx(source, sheet, max_rows=_MAX_ROWS)


def load_partners_xlsx(
    path: str, sheet: Optional[str] = None, role: str = ""
) -> PartnerParseResult:
    return parse_partner_table(_rows_from_workbook(path, sheet), role=role)


def load_partners_xlsx_bytes(
    data: bytes, sheet: Optional[str] = None, role: str = ""
) -> PartnerParseResult:
    return parse_partner_table(_rows_from_workbook(BytesIO(data), sheet), role=role)


# --- bảng công nợ chi tiết theo hoá đơn ------------------------------------

@dataclass
class KhoanNo:
    """Một hoá đơn còn theo dõi. Mọi số và ngày bỏ trống nghĩa là CHƯA BIẾT."""
    code: str
    name: str = ""
    invoice: str = ""
    invoice_date: Optional[dt.date] = None
    due_date: Optional[dt.date] = None
    term_days: Optional[int] = None
    amount: Optional[float] = None
    paid: Optional[float] = None
    remaining: Optional[float] = None


@dataclass
class InvoiceParseResult:
    invoices: list[KhoanNo] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.invoices) and not {"missing_columns", "thieu_doi_tac", "thieu_chung_tu"} & set(self.checks)


_COT_HOA_DON = (
    ("code", ("ma khach hang", "ma doi tuong", "ma doi tac", "ma kh")),
    ("name", ("ten khach hang", "ten doi tuong", "ten doi tac", "ten kh")),
    ("invoice", ("so hoa don", "so chung tu", "hoa don")),
    ("invoice_date", ("ngay hoa don", "ngay chung tu")),
    ("due_date", ("han thanh toan", "ngay den han", "den han")),
    ("term_days", ("so ngay duoc no", "so ngay no")),
    ("amount", ("gia tri hoa don", "gia tri", "tong tien thanh toan", "so tien")),
    ("paid", ("so tien da thanh toan", "so tien da thu", "da thanh toan", "so da thu", "da thu")),
    ("remaining", ("so tien con phai thu", "so tien con lai", "so tien con no", "gia tri con phai thu", "gia tri con lai",
                   "so con phai thu", "so con lai", "con phai thu", "con no", "con lai")),
)
# So chữ CÒN DẤU: bỏ dấu thì "Công", "Tống", "Cổng nhôm", "Tổng công ty" lẫn với nhãn dòng cộng. Nhãn phải đứng
# một mình (hoặc theo sau bởi ":" hay "(") và được kiểm trên MỌI dòng: dòng cộng có ngày mà lọt thì tổng nợ gấp đôi.
_DONG_CONG = re.compile(r"^(tổng cộng|tong cong|cộng nhóm|cộng khách hàng|tổng khách hàng|tổng|cộng)\s*($|[:(])")
# "Còn lại (ngày)" là cột đếm ngày, không phải cột tiền.
_COT_DEM_NGAY = re.compile(r"\b(con|qua)\b.*\(ngay\)")


def _la_nhan_cong(o: Any) -> bool:
    return bool(_DONG_CONG.search(unicodedata.normalize("NFC", _text(o)).strip().lower()))
# '500,000' là năm trăm nghìn kiểu Anh, nhưng đọc theo quy ước Việt là 500: không đoán.
_PHAY_BA_SO = re.compile(r",\d{3}(?!\d)")


def parse_invoice_table(rows: list[list[Any]]) -> InvoiceParseResult:
    """
    Đòi: cột đối tác; cột số hoá đơn hoặc ngày; và hoặc cột còn phải thu, hoặc cả cột giá trị lẫn cột đã thu.
    Dòng có tiền mà không có số hoá đơn lẫn ngày, và không phải dòng cộng, thì không đoán nó là gì: từ chối cả bảng.
    """
    res = InvoiceParseResult()
    if len(rows) > _MAX_ROWS:
        res.checks["missing_columns"] = ["bảng quá dài"]
        res.warnings.append(f"Bảng có {len(rows)} dòng, vượt trần {_MAX_ROWS}: không đọc một phần rồi tính tuổi nợ.")
        return res
    hdr: dict[str, int] = {}
    i_hdr = None
    for i, row in enumerate(rows[:30]):
        thu = _map_cot(["" if _COT_DEM_NGAY.search(_norm(c)) else c for c in row], _COT_HOA_DON)
        # Cột "giá trị" mà tên còn chữ "còn" hay "đã" là cột khác bị nhận nhầm: bỏ nó.
        if "amount" in thu and {"con", "da"} & set(_norm(row[thu["amount"]]).split()):
            del thu["amount"]
        if (({"code", "name"} & set(thu)) and ({"invoice", "invoice_date", "due_date"} & set(thu))
                and ("remaining" in thu or {"amount", "paid"} <= set(thu))):
            hdr, i_hdr = thu, i
            break
    if i_hdr is None:
        res.checks["missing_columns"] = ["khách hàng", "số hoá đơn hoặc ngày", "còn phải thu (hoặc giá trị và đã thu)"]
        res.warnings.append("Không tìm thấy dòng tiêu đề có cột khách hàng, cột số hoá đơn hoặc ngày, "
                            "và cột còn phải thu (hoặc giá trị kèm đã thu).")
        return res

    def o(row: list[Any], truong: str) -> Any:
        i = hdr.get(truong)
        return row[i] if i is not None and i < len(row) else None

    khong_doi_tac = khong_chung_tu = dong_cong = ngay_hong = so_hong = 0
    for row in rows[i_hdr + 1:]:
        ma, ten = _text(o(row, "code")), _text(o(row, "name"))
        so: dict[str, Optional[float]] = {}
        co_o_tien = False
        for k in ("amount", "paid", "remaining", "term_days"):
            tho = o(row, k)
            mo_ho = isinstance(tho, str) and bool(_PHAY_BA_SO.search(tho))
            so[k] = None if mo_ho else parse_vn_number(tho)
            if k != "term_days" and _text(tho):
                co_o_tien = True
                so_hong += so[k] is None
        co_chung_tu = any(_text(o(row, k)) for k in ("invoice", "invoice_date", "due_date"))
        nhan = [x for x in (ma, ten, o(row, "invoice")) if _text(x)]
        if not co_chung_tu and not (ma or ten):
            nhan.append(next((c for c in row if _text(c)), ""))       # nhãn cộng nằm ở một cột khác
        if any(_la_nhan_cong(x) for x in nhan):
            dong_cong += co_o_tien
            continue
        if not co_chung_tu:
            khong_chung_tu += co_o_tien
            continue
        if not (ma or ten):
            khong_doi_tac += co_o_tien
            continue
        ngay: dict[str, Optional[dt.date]] = {}
        for k in ("invoice_date", "due_date"):
            tho = o(row, k)
            iso = doc_ngay(tho)
            ngay_hong += bool(_text(tho)) and iso is None
            ngay[k] = dt.date.fromisoformat(iso) if iso else None
        han = so["term_days"]
        res.invoices.append(KhoanNo(
            code=ma or ten, name=ten, invoice=_text(o(row, "invoice")),
            term_days=int(han) if han is not None and 0 <= han <= 3650 else None,
            amount=so["amount"], paid=so["paid"], remaining=so["remaining"], **ngay,
        ))
    if khong_doi_tac:
        # Báo cáo nhóm theo khách để tên ở dòng nhóm: gán nhầm khoản nợ cho khách khác còn tệ hơn từ chối.
        res.checks["thieu_doi_tac"] = khong_doi_tac
        res.warnings.append(f"{khong_doi_tac} dòng có tiền mà không ghi khách hàng: không đọc được kiểu bảng này.")
    if khong_chung_tu:
        res.checks["thieu_chung_tu"] = khong_chung_tu
        res.warnings.append(f"{khong_chung_tu} dòng có tiền mà không có số hoá đơn lẫn ngày (dòng cộng theo khách, "
                            "số dư đầu kỳ?): không đọc được kiểu bảng này.")
    if dong_cong:
        res.warnings.append(f"Bỏ qua {dong_cong} dòng cộng.")
    if so_hong:
        res.warnings.append(f"{so_hong} ô tiền không đọc chắc được (ví dụ dấu phẩy ngăn nghìn), coi như chưa biết.")
    if ngay_hong:
        res.warnings.append(f"{ngay_hong} ô ngày không đọc được, coi như chưa biết.")
    if not res.invoices:
        res.warnings.append("Không đọc được hoá đơn nào.")
    return res


def load_invoices_xlsx_bytes(data: bytes, sheet: Optional[str] = None) -> InvoiceParseResult:
    return parse_invoice_table(_rows_from_workbook(BytesIO(data), sheet))
