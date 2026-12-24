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

import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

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

_DATE_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
# '25.000', '1.500.000' — mọi nhóm sau dấu chấm đều đúng 3 chữ số.
_THOUSAND_GROUPS_RE = re.compile(r"[+-]?\d{1,3}(?:\.\d{3})+")
# "Tổng hợp tồn kho: tháng 6" không phải tên kho.
_WAREHOUSE_RE = re.compile(r"(?<!tồn )\bkho\s*:\s*([^,;\n]+)", re.IGNORECASE)
# Dòng cộng: "Tổng cộng", "Tổng", "Cộng", "Tổng số", "Cộng nhóm hàng..."
_DONG_CONG_RE = re.compile(r"(tong|cong)(\s+(cong|so)\b.*|\s*:.*)?")
# Tên cột ngoài đời, tiêu đề một hay hai tầng: "Số lượng đầu kỳ", "SL tồn cuối kỳ", "Giá trị đầu kì", "Tồn đầu", "Dư cuối", "Tiền nhập", "Nhập trong kỳ", "Còn lại".
# Tên phải ghép TRỌN từ các mảnh dưới đây. "Ngày nhập gần nhất", "Nhập trả hàng", "Xuất huỷ" có chữ lạ thì không nhận: thà báo thiếu cột còn hơn lấy một phần
# số nhập làm cả số nhập.
_GIAI_DOAN = (("opening", r"(?:ton |so du |du )?(?:kho )?dau(?: ky| ki| thang| nam)?"), ("closing", r"(?:ton |so du |du )?(?:kho )?cuoi(?: ky| ki| thang| nam)?|con lai"),
              ("in", r"nhap(?: kho)?"), ("out", r"xuat(?: kho)?"))
_LOAI_SO = (("unit", r"don gia(?: bq| binh quan)?|gia (?:bq|binh quan)"), ("value", r"gia tri|gt|tri gia|thanh tien|tien"), ("qty", r"so luong|sl|tong(?: so)?"))
_TRONG_KY = r"(?: trong (?:ky|ki|thang|nam))?"
_THANG_RE = re.compile(r"(thang|quy)\s*(\d{1,2})\s*(?:/|-|nam)?\s*(20\d{2})")

# (nhóm cột, cột con) -> tên trường trong InventoryLine
_GROUPS = {"dau ky": "opening", "nhap": "in", "xuat": "out", "cuoi ky": "closing"}
_SUBS = {"so luong": "qty", "gia tri": "value", "don gia": "unit"}


def _norm(value: Any) -> str:
    """Bỏ dấu, gộp khoảng trắng, hạ chữ thường — để so khớp tên cột."""
    return bo_dau(value)


def _doc_ten_cot(text: str) -> tuple[str, str]:
    """Tên cột đã bỏ dấu → (giai đoạn, loại số); thiếu phần nào thì để trống phần đó. "ton dau ky" → ("opening", ""), "tien nhap" → ("in", "value"), "sl" → ("", "qty")."""
    for loai, mau in (*_LOAI_SO, ("", "")):
        truoc = rf"(?:{mau}) (?:ton )?" if mau else ""
        for giai_doan, mau_gd in _GIAI_DOAN:
            if re.fullmatch(rf"{truoc}(?:{mau_gd}){_TRONG_KY}", text) or (mau and re.fullmatch(rf"(?:{mau_gd}){_TRONG_KY} (?:{mau})", text)):
                # "Dư đầu", "Dư cuối" đứng cạnh "Tồn đầu", "Tồn cuối" là tiền; đứng một mình thì không biết là gì, _build_columns xử.
                return giai_doan, "du" if not loai and re.match(r"(so )?du ", text) else loai
        if mau and re.fullmatch(mau, text):
            return "", loai
    return "", ""


def _la_nhom(text: str) -> bool:
    return any(text.startswith(n) for n in _GROUPS) or bool(_doc_ten_cot(text)[0])


def _la_cot_con(text: str) -> bool:
    return any(text.startswith(n) for n in _SUBS) or (not _doc_ten_cot(text)[0] and bool(_doc_ten_cot(text)[1]))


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


def _is_code_label(text: str) -> bool:
    return text.startswith(("ma hang", "ma vat tu", "ma san pham", "ma vthh")) or text in {"ma", "ma vt", "ma sp", "ma hh", "ma sku", "sku", "ma noi bo"}


def _is_name_label(text: str) -> bool:
    return (text.startswith(("ten hang", "ten vat tu", "ten san pham", "ten phien ban", "ten vthh", "ten mat hang", "ten, qu", "ten quy cach"))
            or text in {"ten", "ten vt", "ten sp", "ten hh", "san pham", "mat hang", "hang hoa"})


@dataclass
class _Header:
    label_i: int      # dòng chứa "Mã hàng" / "Tên hàng" / "ĐVT"
    group_i: int      # dòng chứa "Đầu kỳ" / "Nhập kho" / "Xuất kho" / "Cuối kỳ"
    sub_i: int        # dòng chứa "Số lượng" / "Giá trị" / "Đơn giá BQ"

    @property
    def data_start(self) -> int:
        return max(self.label_i, self.group_i, self.sub_i) + 1


def _find_header(rows: list[list[Any]]) -> Optional[_Header]:
    """
    Định vị header, chấp nhận cả hai cách bố trí đã gặp ngoài đời.

    MISA xuất kiểu A — nhóm nằm CÙNG dòng với "Mã hàng", cột con ở dòng KẾ TIẾP:

        [7] Tên kho | Mã hàng | Tên hàng | ĐVT | Đầu kỳ  |         |
        [8]         |         |          |     | Số lượng| Giá trị | Đơn giá BQ

    Kiểu B — nhóm ở dòng TRÊN, cột con cùng dòng với "Mã hàng":

        [5]         |         |          |     | Đầu kỳ  |         |
        [6] Tên kho | Mã hàng | Tên hàng | ĐVT | Số lượng| Giá trị | Đơn giá BQ

    Đoán sai một dòng là mất sạch cột số mà vẫn đọc được mã hàng — tức là ra
    một bảng trông bình thường với mọi con số bằng 0.
    """
    def co(row: list[Any], la: Callable[[str], bool]) -> bool:
        return any(la(_norm(c)) for c in row)

    for i, row in enumerate(rows):
        if not any(_is_code_label(_norm(c)) for c in row):
            continue
        below = rows[i + 1] if i + 1 < len(rows) else []
        above = rows[i - 1] if i > 0 else []

        sub_i = i if co(row, _la_cot_con) else (i + 1 if co(below, _la_cot_con) else i)
        group_i = i if co(row, _la_nhom) else (i - 1 if co(above, _la_nhom) else i)
        return _Header(label_i=i, group_i=group_i, sub_i=sub_i)
    return None


def _build_columns(rows: list[list[Any]], hdr: _Header) -> dict[str, int]:
    """
    Ánh xạ tên trường -> chỉ số cột.

    Ô gộp (merge) để lại ô trống ở các cột sau, nên tên nhóm phải được kéo sang
    phải (forward-fill) cho tới khi gặp nhóm mới.
    """
    label_row = rows[hdr.label_i]
    group_row = rows[hdr.group_i]
    sub_row = rows[hdr.sub_i]
    width = max(len(label_row), len(group_row), len(sub_row))

    cols: dict[str, int] = {}
    mot_tang: list[tuple[str, str, int]] = []               # (giai đoạn, loại số, cột) của tên cột tự nó đã nói đủ
    con_ton = -1                                            # cột chỉ ghi "Tồn": là cuối kỳ khi ba cột kia đã có
    current = ""
    for idx in range(width):
        raw_group = _norm(group_row[idx]) if idx < len(group_row) else ""
        for key, short in _GROUPS.items():
            if raw_group.startswith(key):
                current = short
                break
        else:
            # Ô có chữ nhưng không phải tên nhóm. Nếu là tên cột con thì vẫn
            # thuộc nhóm đang mở (header một tầng); ngược lại đã ra khỏi vùng
            # nhóm nên đóng lại, đừng kéo nhầm sang cột kế bên.
            if (gd := _doc_ten_cot(raw_group)[0]):
                current = gd
            elif raw_group and not _la_cot_con(raw_group):
                current = ""

        # Nhãn cột lấy từ dòng nhãn; một số bản xuất để nhãn ở dòng cột con.
        for candidate in (label_row, sub_row):
            label = _norm(candidate[idx]) if idx < len(candidate) else ""
            if _is_code_label(label):
                cols.setdefault("code", idx)
            elif _is_name_label(label):
                cols.setdefault("name", idx)
            elif label in {"dvt", "don vi tinh", "don vi", "dv tinh", "dv"}:
                cols.setdefault("unit", idx)
            elif label.startswith("ten kho"):
                cols.setdefault("warehouse", idx)
            elif label in {"ton", "ton kho", "tong ton"}:
                con_ton = idx
            elif (doc := _doc_ten_cot(label))[0]:
                mot_tang.append((*doc, idx))

        sub = _norm(sub_row[idx]) if idx < len(sub_row) else ""
        if current:
            for key, short in _SUBS.items():
                if sub.startswith(key):
                    cols.setdefault(f"{current}_{short}", idx)
                    break
            else:
                gd, loai = _doc_ten_cot(sub)
                if loai and not gd:
                    cols.setdefault(f"{current}_{loai}", idx)

    # Tên nói rõ loại số thì nhận trước. Tên trần ("Nhập", "Tồn đầu") là số lượng, trừ khi cột số lượng của giai đoạn đó đã có. Ô gộp của tiêu đề hai tầng
    # ("Tồn đầu kỳ" trên "SL" và "Thành tiền") cũng là tên trần, nhưng cột số lượng đã nhận ở vòng trên nên không đè lên được.
    for gd, loai, idx in sorted(dict.fromkeys(mot_tang), key=lambda x: x[1] in ("", "du")):
        if loai == "du":
            co_ton = any(g == gd and lo == "" for g, lo, _ in mot_tang) or f"{gd}_qty" in cols
            cols.setdefault(f"{gd}_{'value' if co_ton else 'qty'}", idx)
        else:
            cols.setdefault(f"{gd}_{loai or 'qty'}", idx)
    if con_ton >= 0 and all(f"{gd}_qty" in cols for gd in ("opening", "in", "out")):
        cols.setdefault("closing_qty", con_ton)
    return cols


def _cell(row: list[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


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
    dates = _DATE_RE.findall(blob)
    if len(dates) >= 2:
        (d0, m0, y0), (d1, m1, y1) = dates[0], dates[1]
        res.period_start = f"{y0}-{int(m0):02d}-{int(d0):02d}"
        res.period_end = f"{y1}-{int(m1):02d}-{int(d1):02d}"
    elif (m := _THANG_RE.search(_norm(blob))) and 1 <= int(m[2]) <= (12 if m[1] == "thang" else 4):
        dau, cuoi = (int(m[2]), int(m[2])) if m[1] == "thang" else (int(m[2]) * 3 - 2, int(m[2]) * 3)
        res.period_start = f"{m[3]}-{dau:02d}-01"
        res.period_end = f"{m[3]}-{cuoi:02d}-{monthrange(int(m[3]), cuoi)[1]:02d}"
    else:
        res.warnings.append(
            "Không đọc được khoảng thời gian của kỳ — các kiểm tra phụ thuộc số "
            "ngày (hàng chết, hàng bán chậm) sẽ bị bỏ qua."
        )

    hdr = _find_header(rows)
    if hdr is None:
        co_ten = any(any(_is_name_label(_norm(c)) for c in r) and any(_la_nhom(_norm(c)) for c in r) for r in rows[:30])
        res.warnings.append("Bảng có tên hàng mà không có cột mã hàng: thêm một cột 'Mã', đánh số 1, 2, 3 cũng được, và dùng đúng mã đó trong phiếu đếm." if co_ten
                            else "Không tìm thấy dòng tiêu đề có cột 'Mã hàng'. Bảng sai định dạng?")
        res.checks = {"missing_columns": ["header"], "mismatches": []}
        return res

    cols = _build_columns(rows, hdr)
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

    for row in rows[hdr.data_start:]:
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

    res.checks = _verify(res, totals_row, cong_nhom, cols, unit_mismatches)
    res.checks["missing_columns"] = missing
    if res.checks["mismatches"]:
        res.warnings.append(
            f"{len(res.checks['mismatches'])} điểm không khớp khi tự kiểm — nhiều "
            "khả năng bảng bị LỆCH CỘT lúc đọc. Đối chiếu lại trước khi dùng số."
        )
        res.warnings += _noi_lech_tong(res)
        res.warnings += [f"{m['số_dòng']} trên {m['trên']} dòng có đầu kỳ cộng nhập trừ xuất khác cuối kỳ: xem cột nào bị lấy nhầm." for m in res.checks["mismatches"] if m["loại"] == "không_cân"]
    return res


_TEN_COT = {"opening_qty": "số lượng đầu kỳ", "opening_value": "giá trị đầu kỳ", "in_qty": "số lượng nhập", "in_value": "giá trị nhập",
            "out_qty": "số lượng xuất", "out_value": "giá trị xuất", "closing_qty": "số lượng cuối kỳ", "closing_value": "giá trị cuối kỳ"}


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
    dau = {"opening": 1, "in": 1, "out": -1, "closing": -1}

    def khong_can(d: InventoryLine, loai: str) -> bool:
        return abs(sum(s * (getattr(d, f"{t}_{loai}") or 0.0) for t, s in dau.items())) > (_QTY_TOL if loai == "qty" else _VALUE_TOL)

    nghi = [d.code for d in res.lines if any(khong_can(d, loai) for loai in {c.rsplit("_", 1)[1] for c in lech})]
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
        lech = sum(abs(d.opening_qty + d.in_qty - d.out_qty - d.closing_qty) > _QTY_TOL for d in res.lines)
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
