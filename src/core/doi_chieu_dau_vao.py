"""
src/core/doi_chieu_dau_vao.py — đối chiếu hoá đơn đầu vào với bảng mua hàng xuất từ MISA, để bắt hoá đơn bị sót (#389).

Vào: bảng mua hàng `.xlsx` (một dòng một mặt hàng) và danh sách hoá đơn đã đọc từ XML hoặc PDF. Ra: năm nhóm cần người xem.
Không ghi gì, không gọi mô hình, tiền tính bằng `Decimal`. Thiếu số thì để `None`, không coi là 0.

Khớp theo mã số thuế người bán, ký hiệu và số hoá đơn (bỏ số 0 ở đầu). Một bên thiếu ký hiệu thì đòi thêm ngày hoá đơn trùng.
Chỉ so phần ngày mà cả hai nguồn cùng có: hoá đơn nằm ngoài khoảng đó không bị gọi là sót.

Giới hạn: chỉ thấy được hoá đơn CÓ TỆP mà chưa vào sổ. Hoá đơn chưa từng nhận thì không có gì để so.

Bố cục tệp dựng theo tên cột trên trang trợ giúp của MISA ("Sổ chi tiết mua hàng" và "Bảng kê hoá đơn, chứng từ hàng hoá,
dịch vụ mua vào"), CHƯA đối chiếu với tệp xuất thật nào. Thiếu cột bắt buộc thì từ chối cả bảng, không đoán.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO
from typing import Any, Iterable, Optional

from src.core.bang_gia_van_tai import doc_ngay
from src.core.doc_xlsx import TRAN_DONG_BANG_DANH_MUC, doc_dong_xlsx
from src.core.inventory_import import parse_vn_number
from src.core.partner_import import _PHAY_BA_SO, _la_nhan_cong
from src.core.tax_id import chuan_hoa
from src.core.utils import bo_dau

GIOI_HAN = [
    "Chỉ tìm được hoá đơn có tệp đã đưa vào mà chưa có trong sổ. Hoá đơn chưa từng nhận thì không thấy được.",
    "Chỉ so phần ngày mà cả bảng mua hàng và các tệp hoá đơn cùng có.",
]

# (trường, các tên cột). Bí danh dài được thử trước để "ký hiệu mẫu HĐ" không bị "ký hiệu" nuốt mất.
_COT = (
    ("mst", ("ma so thue nguoi ban", "ma so thue cccd", "ma so thue", "mst nguoi ban", "mst")),
    ("ten", ("ten nguoi ban", "ten nha cung cap", "ten ncc")),
    ("mau_so", ("ky hieu mau hoa don", "ky hieu mau hd", "mau so hoa don", "mau so hd", "ky hieu mau", "mau so")),
    ("ky_hieu", ("ky hieu hoa don", "ky hieu hd", "ky hieu")),
    ("so", ("so hoa don", "so hd")),
    ("ngay", ("ngay hoa don", "ngay hd", "ngay lap hoa don", "ngay lap", "ngay thang nam lap hoa don", "ngay thang nam phat hanh",
              "ngay thang nam hoa don", "ngay thang nam lap", "ngay thang hoa don", "ngay phat hanh")),
    ("so_ct", ("so chung tu",)),
    ("gia_tri", ("gia tri hhdv mua vao chua co thue", "gia tri mua", "doanh so mua chua co thue", "doanh so mua chua thue", "doanh so mua")),
    ("chiet_khau", ("tien chiet khau", "chiet khau")),
    ("tra_lai", ("gia tri tra lai",)),
    ("giam_gia", ("gia tri giam gia",)),
    ("thue", ("tien thue gtgt", "thue gtgt")),
    ("tong", ("tong tien thanh toan", "tong thanh toan", "tong cong")),
)
# "Từ ngày … đến (hết) ngày …", ngày viết bằng số hoặc bằng chữ; ngày đầu có thể không ghi năm.
_KY_TU_DEN = re.compile(r"tu ngay (\d{1,2})(?:[/.-]| thang )(\d{1,2})(?:(?:[/.-]| nam )(\d{4}))?"
                        r" den (?:het )?ngay (\d{1,2})(?:[/.-]| thang )(\d{1,2})(?:[/.-]| nam )(\d{4})")
_KY_NHIEU_THANG = re.compile(r"tu thang (\d{1,2})(?:\s*(?:/|nam)\s*(\d{4}))? den thang (\d{1,2})\s*(?:/|nam)\s*(\d{4})")
_KY_THANG = re.compile(r"(?<!ngay \d )(?<!ngay \d\d )\bthang (\d{1,2}) nam (\d{4})\b")
_KY_QUY = re.compile(r"\bquy (1|2|3|4|i|ii|iii|iv) nam (\d{4})\b")
_QUY_LA_MA = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
# Nhãn dòng tổng ngoài các nhãn của `_la_nhan_cong`.
_TONG_THEM = re.compile(r"^(tổng số|tổng số dòng|số dòng|cộng phát sinh|tổng phát sinh)\s*($|[:(=])|^(tổng cộng|cộng) (cuối kỳ|phát sinh)\b")
_GACH = {"-", "–", "—"}
_TIEN_DONG = {"vnd", "dong", "d", "viet nam dong"}
SAT_CUOI_KY = 5        # ngày: hoá đơn lập sát cuối kỳ hay được hạch toán sang kỳ sau


# ---------------------------------------------------------------------------
# Chuẩn hoá
# ---------------------------------------------------------------------------
def _chu(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def chuan_mst(v: Any) -> str:
    """'0101243150-001', '0101243150001' và ô số mất số 0 đầu đều về một chuỗi."""
    return re.sub(r"[\s.\-]", "", chuan_hoa(v))


def chuan_so(v: Any) -> str:
    """Số hoá đơn: bỏ số 0 ở đầu ('0000123' và 123 là một)."""
    s = re.sub(r"\s+", "", _chu(v))
    if m := re.fullmatch(r"(\d+)(?:\.0+)?", s):
        return str(int(m.group(1)))
    return s.lstrip("0").upper()


def chuan_ky_hieu(v: Any) -> str:
    """Ký hiệu: bỏ khoảng trắng, viết hoa, bỏ chữ số mẫu số dính trước ('1C26TAA' là mẫu 1, ký hiệu C26TAA)."""
    s = re.sub(r"\s+", "", _chu(v)).upper()
    return re.sub(r"^[1-6](?=[CK]\d{2})", "", s)


def _tien(tho: Any) -> tuple[Optional[Decimal], bool]:
    """(số, ô có chữ mà không đọc chắc được). Ô trống là (None, False)."""
    if tho is None or (isinstance(tho, str) and (not tho.strip() or tho.strip() in _GACH)):
        return None, False
    if isinstance(tho, str) and _PHAY_BA_SO.search(tho):     # '500,000' kiểu Anh: không đoán
        return None, True
    so = parse_vn_number(tho)
    if so is None or not math.isfinite(so):
        return None, True
    return Decimal(str(so)), False


def _ra(v: Optional[Decimal]) -> Any:
    if v is None:
        return None
    return int(v) if v == v.to_integral_value() else float(v)


def _iso(v: Optional[dt.date]) -> Optional[str]:
    return v.isoformat() if v else None


def _ngay(tho: Any) -> Optional[dt.date]:
    if isinstance(tho, str):                                  # '05/12/2026 00:00:00', '05/12/26'
        tho = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?$", "", tho.strip())
        tho = re.sub(r"^(\d{1,2}[/.-]\d{1,2}[/.-])(\d{2})$", r"\g<1>20\2", tho)
    iso = doc_ngay(tho)
    return dt.date.fromisoformat(iso) if iso else None


def _tien_te(tho: Any) -> Optional[str]:
    chu = _chu(tho)
    if not chu:
        return None
    return "VND" if bo_dau(chu).strip(". ") in _TIEN_DONG else chu.upper()


# ---------------------------------------------------------------------------
# Đọc bảng mua hàng
# ---------------------------------------------------------------------------
@dataclass
class DongMua:
    dong: int                          # số dòng trong tệp, để người tra lại
    mst: str
    ten: str
    ky_hieu: str
    so: str
    ngay: Optional[dt.date]
    so_ct: str
    tong: Optional[Decimal] = None     # cột tổng, nếu bảng có
    chua_thue: Optional[Decimal] = None
    thue: Optional[Decimal] = None
    mo_coi: list["DongMua"] = field(default_factory=list)     # các dòng liền sau có tiền mà không ghi số hoá đơn lẫn mã số thuế (ô gộp?)


@dataclass
class BangMua:
    dong: list[DongMua] = field(default_factory=list)
    ky: Optional[tuple[dt.date, dt.date]] = None     # kỳ ghi ở tiêu đề tệp
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.dong) and not self.checks.get("missing_columns")


def _tieu_de(o: Any) -> str:
    ten = " ".join(re.sub(r"[()\[\]:*/.,]", " ", bo_dau(o)).split())
    return "" if ten.endswith(" nt") else ten          # cột ngoại tệ ("... NT") không phải tiền đồng


def _map_cot(row: list[Any]) -> dict[str, int]:
    o = [_tieu_de(c) for c in row]
    dung: set[int] = set()
    ra: dict[str, int] = {}
    for truong, bi_danh in sorted(((t, b) for t, ds in _COT for b in ds), key=lambda x: -len(x[1])):
        if truong in ra:
            continue
        for i, chu in enumerate(o):
            if i not in dung and (chu == bi_danh or chu.startswith(bi_danh + " ")):
                ra[truong] = i
                dung.add(i)
                break
    return ra


def _gop_tieu_de(tren: list[Any], duoi: list[Any]) -> Optional[list[Any]]:
    """Tiêu đề hai tầng ("Hoá đơn" ở trên, "Ký hiệu / Số / Ngày" ở dưới). `duoi` không giống tiêu đề phụ thì None."""
    phu = [c for c in duoi if _chu(c)]
    if not phu or not all(isinstance(c, str) and not re.search(r"\d", c) for c in phu):
        return None
    if not any(_tieu_de(c).startswith(("so", "ngay", "ky hieu", "mau so")) for c in phu):
        return None
    ra: list[Any] = []
    nhom = ""
    for i in range(max(len(tren), len(duoi))):
        a, b = (tren[i] if i < len(tren) else None), (duoi[i] if i < len(duoi) else None)
        nhom = _tieu_de(a) if _chu(a) else (nhom if _chu(b) else "")      # nhãn nhóm chỉ kéo sang ô có tiêu đề phụ
        if not _chu(b):
            ra.append(a)
        elif "hoa don" in nhom and "hoa don" not in _tieu_de(b) and _tieu_de(b) in ("so", "ngay", "ky hieu", "mau so", "ky hieu mau"):
            ra.append(f"{_tieu_de(b)} hoa don")
        else:
            ra.append(b)
    return ra


def _la_dong_danh_so(row: list[Any]) -> bool:
    """Dòng đánh số cột "(1) (2) (3)…" của bảng kê: không phải dòng mua hàng."""
    so = [re.fullmatch(r"[(\[]?(\d{1,2})[)\]]?", _chu(c)) for c in row if _chu(c)]
    gia_tri = [int(m.group(1)) for m in so if m]
    return len(so) >= 4 and len(gia_tri) == len(so) and gia_tri == list(range(gia_tri[0], gia_tri[0] + len(gia_tri)))


def _ky_tieu_de(rows: list[list[Any]]) -> Optional[tuple[dt.date, dt.date]]:
    blob = bo_dau(" ".join(_chu(c) for r in rows for c in r if c is not None))
    if m := _KY_TU_DEN.search(blob):
        d1, t1, n1, d2, t2, n2 = m.groups()
        a, b = _ngay(f"{d1}/{t1}/{n1 or n2}"), _ngay(f"{d2}/{t2}/{n2}")
        return (a, b) if a and b and a <= b else None
    if m := _KY_NHIEU_THANG.search(blob):
        dau, cuoi, nam = int(m.group(1)), int(m.group(3)), int(m.group(4))
        nam_dau = int(m.group(2) or nam)
        if 1 <= dau <= 12 and 1 <= cuoi <= 12 and (nam_dau, dau) <= (nam, cuoi):
            return dt.date(nam_dau, dau, 1), dt.date(nam, cuoi, calendar.monthrange(nam, cuoi)[1])
        return None
    if m := _KY_THANG.search(blob):
        thang, nam = int(m.group(1)), int(m.group(2))
        if 1 <= thang <= 12:
            return dt.date(nam, thang, 1), dt.date(nam, thang, calendar.monthrange(nam, thang)[1])
    if m := _KY_QUY.search(blob):
        quy, nam = _QUY_LA_MA.get(m.group(1)) or int(m.group(1)), int(m.group(2))
        cuoi = quy * 3
        return dt.date(nam, cuoi - 2, 1), dt.date(nam, cuoi, calendar.monthrange(nam, cuoi)[1])
    return None


def doc_bang_mua(rows: list[list[Any]]) -> BangMua:
    """Đòi cột số hoá đơn, mã số thuế, và cột tổng tiền hoặc cột giá trị mua. Thiếu thì từ chối cả bảng."""
    kq = BangMua()
    cot: dict[str, int] = {}
    i_td = None
    thieu: list[str] = ["số hoá đơn", "mã số thuế người bán", "giá trị mua hoặc tổng tiền"]
    dong_dau = 0
    for i, row in enumerate(rows[:30]):
        ung = [(row, i + 1)]
        if i + 1 < len(rows) and (gop := _gop_tieu_de(row, rows[i + 1])):
            ung.append((gop, i + 2))
        for tieu_de, bat_dau in ung:
            thu = _map_cot(tieu_de)
            if "so" not in thu or len(thu) < 3:
                continue
            thieu_thu = [ten for ten, co in (("mã số thuế người bán", "mst" in thu),
                                             ("giá trị mua hoặc tổng tiền", "tong" in thu or "gia_tri" in thu)) if not co]
            if thieu_thu:
                thieu = thieu_thu if i_td is None else thieu
            elif len(thu) > len(cot):
                cot, i_td, dong_dau = thu, i, bat_dau
        if i_td is not None:
            break
    if i_td is None:
        kq.checks["missing_columns"] = thieu
        kq.warnings.append("Không đọc được bảng mua hàng, thiếu cột: " + ", ".join(thieu) + ".")
        return kq
    kq.ky = _ky_tieu_de(rows[:dong_dau])       # cả dòng tiêu đề: dòng kỳ nằm sát có thể đã bị gộp làm tầng trên của tiêu đề
    if "ky_hieu" not in cot:
        kq.warnings.append("Bảng không có cột ký hiệu hoá đơn: chỉ khớp được khi ngày hoá đơn trùng.")
    if "thue" not in cot:
        kq.warnings.append("Bảng không có cột tiền thuế GTGT: không so được tiền thuế.")
    if "ngay" not in cot:
        kq.warnings.append("Bảng không có cột ngày hoá đơn: hoá đơn thiếu ký hiệu sẽ không khớp được, và không phát hiện được dòng sổ thiếu tệp.")

    def o(row: list[Any], truong: str) -> Any:
        i = cot.get(truong)
        return row[i] if i is not None and i < len(row) else None

    so_hong = ngay_hong = dong_cong = tra_lai = 0
    truoc: Optional[tuple[int, DongMua]] = None        # (số dòng cuối của chuỗi, dòng mua gần nhất có đủ danh tính)
    for n, row in enumerate(rows[dong_dau:], start=dong_dau + 1):
        if not any(_chu(c) for c in row) or _la_dong_danh_so(row):
            continue
        if any(isinstance(c, str) and (_la_nhan_cong(c) or _TONG_THEM.search(c.strip().lower())) for c in row):
            dong_cong += 1
            continue
        tien: dict[str, Optional[Decimal]] = {}
        for k in ("tong", "gia_tri", "chiet_khau", "thue", "tra_lai", "giam_gia"):
            tien[k], hong = _tien(o(row, k))
            so_hong += hong
            if hong and k == "chiet_khau":
                tien["gia_tri"] = None              # không biết chiết khấu thì không biết giá trị sau chiết khấu
        so, mst = chuan_so(o(row, "so")), chuan_mst(o(row, "mst"))
        if (tien["tra_lai"] or tien["giam_gia"]) and not (tien["tong"] or tien["gia_tri"]):
            tra_lai += 1                            # phiếu trả lại, giảm giá: chứng từ khác, không so với hoá đơn mua
            continue
        if not so and tien["tong"] is None and tien["gia_tri"] is None:
            continue                                # dòng nhóm, dòng chữ ký
        ngay = _ngay(o(row, "ngay"))
        ngay_hong += bool(_chu(o(row, "ngay"))) and ngay is None
        chua_thue = None if tien["gia_tri"] is None else tien["gia_tri"] - (tien["chiet_khau"] or Decimal(0))
        moi = DongMua(dong=n, mst=mst, ten=_chu(o(row, "ten")), ky_hieu=chuan_ky_hieu(o(row, "ky_hieu")), so=so, ngay=ngay,
                      so_ct=_chu(o(row, "so_ct")), tong=tien["tong"], chua_thue=chua_thue, thue=tien["thue"])
        kq.dong.append(moi)
        if so or mst:
            truoc = (n, moi)
        elif truoc and truoc[0] == n - 1:
            truoc[1].mo_coi.append(moi)
            truoc = (n, truoc[1])
    if dong_cong:
        kq.warnings.append(f"Bỏ qua {dong_cong} dòng cộng.")
    if tra_lai:
        kq.warnings.append(f"Bỏ qua {tra_lai} dòng trả lại hoặc giảm giá.")
    if so_hong:
        kq.warnings.append(f"{so_hong} ô tiền không đọc chắc được, coi như chưa biết.")
    if ngay_hong:
        kq.warnings.append(f"{ngay_hong} ô ngày hoá đơn không đọc được, coi như chưa biết.")
    if not kq.dong:
        kq.warnings.append("Không đọc được dòng mua hàng nào.")
    return kq


def doc_bang_mua_xlsx(du: bytes, sheet: Optional[str] = None) -> BangMua:
    return doc_bang_mua(doc_dong_xlsx(BytesIO(du), sheet, max_rows=TRAN_DONG_BANG_DANH_MUC))


# ---------------------------------------------------------------------------
# Đối chiếu
# ---------------------------------------------------------------------------
@dataclass
class HoaDonVao:
    ref: str = ""                      # tên tệp hoặc mã của bên gọi
    mst: str = ""
    ten: str = ""
    mau_so: str = ""
    ky_hieu: str = ""
    so: str = ""
    ngay: Optional[dt.date] = None
    tien_te: Optional[str] = None
    tong: Optional[Decimal] = None
    thue: Optional[Decimal] = None
    chua_thue: Optional[Decimal] = None
    chieu: Optional[str] = None
    lien_quan: Optional[tuple[str, str, str]] = None  # (ký hiệu, số, "thay thế"|"điều chỉnh") của hoá đơn bị thay hoặc điều chỉnh


def tu_dict(d: dict[str, Any]) -> HoaDonVao:
    """Một hoá đơn dạng JSON của route (tên trường như `hoa_don` của `/tools/einvoice-import`)."""
    def tien(k: str) -> Optional[Decimal]:
        v = d.get(k)
        return None if v is None else Decimal(str(v))

    lq = d.get("lien_quan")
    return HoaDonVao(
        ref=_chu(d.get("ref")), mst=chuan_mst(d.get("mst_ban")), ten=_chu(d.get("ten_ban")), mau_so=_chu(d.get("mau_so")),
        ky_hieu=chuan_ky_hieu(d.get("ky_hieu")), so=chuan_so(d.get("so")), ngay=_ngay(d.get("ngay_lap")),
        tien_te=_tien_te(d.get("tien_te")), tong=tien("tong_thanh_toan"), thue=tien("tong_thue"), chua_thue=tien("tong_chua_thue"),
        chieu=d.get("chieu"),
        lien_quan=None if lq is None else (chuan_ky_hieu(lq.get("ky_hieu")), chuan_so(lq.get("so")), _chu(lq.get("tinh_chat"))))


def _khoa(mst: str, ky_hieu: str, so: str, ngay: Optional[dt.date]) -> tuple[Any, ...]:
    return (mst, ky_hieu, so) if ky_hieu else (mst, "", so, ngay)


@dataclass
class _Nhom:
    """Các dòng sổ của một hoá đơn."""
    dong: list[DongMua] = field(default_factory=list)
    da_dung: bool = False

    @property
    def dau(self) -> DongMua:
        return self.dong[0]

    @property
    def ngay(self) -> Optional[dt.date]:
        return next((d.ngay for d in self.dong if d.ngay), None)

    def theo_chung_tu(self) -> list[list[DongMua]]:
        ct: dict[str, list[DongMua]] = {}
        for d in self.dong:
            ct.setdefault(d.so_ct, []).append(d)
        return list(ct.values())


def _tong_so(dong: list[DongMua], hd: Optional[HoaDonVao]) -> Optional[Decimal]:
    """Tổng tiền các dòng sổ, hoặc None nếu thiếu bất kỳ số nào. Ô thuế trống chỉ là 0 khi hoá đơn tự nói không có thuế."""
    khong_thue = hd is not None and (hd.thue == 0 or hd.mau_so == "2")     # mẫu số 2: hoá đơn bán hàng, không có thuế GTGT
    ra = Decimal(0)
    for d in dong:
        if d.tong is not None:
            ra += d.tong
            continue
        thue = d.thue if d.thue is not None else (Decimal(0) if khong_thue else None)
        if d.chua_thue is None or thue is None:
            return None
        ra += d.chua_thue + thue
    return ra


def _thue_so(dong: list[DongMua], hd: HoaDonVao) -> Optional[Decimal]:
    """Tổng tiền thuế các dòng sổ, hoặc None nếu có dòng để trống (ô trống chỉ là 0 khi hoá đơn tự nói không có thuế)."""
    khong_thue = hd.thue == 0 or hd.mau_so == "2"
    cac = [d.thue if d.thue is not None else (Decimal(0) if khong_thue else None) for d in dong]
    co = [t for t in cac if t is not None]
    return sum(co, Decimal(0)) if len(co) == len(cac) else None


def _dung_sai(dong: list[DongMua]) -> Decimal:
    return Decimal(max(1, len(dong)))       # làm tròn 1 đồng mỗi dòng, như phép kiểm hoá đơn điện tử


def _khop_ca_dong_mo_coi(hd: HoaDonVao, dong: list[DongMua]) -> bool:
    them = [m for d in dong for m in d.mo_coi]
    tong = _tong_so(dong + them, hd) if them else None
    return hd.tong is not None and tong is not None and abs(hd.tong - tong) <= _dung_sai(dong + them)


def _muc(hd: Optional[HoaDonVao], nhom: Optional[_Nhom], ly_do: str = "", tong_so: Optional[Decimal] = None) -> dict[str, Any]:
    dau = nhom.dau if nhom else None
    tong_hd = hd.tong if hd else None
    if tong_so is None and nhom is not None:
        tong_so = _tong_so(nhom.dong, hd)
    return {
        "mst_ban": (hd.mst if hd else "") or (dau.mst if dau else ""),
        "ten_ban": (hd.ten if hd else "") or (dau.ten if dau else ""),
        "ky_hieu": (hd.ky_hieu if hd else "") or (dau.ky_hieu if dau else ""),
        "so": (hd.so if hd else "") or (dau.so if dau else ""),
        "ngay": _iso((hd.ngay if hd else None) or (nhom.ngay if nhom else None)),
        "tong_hoa_don": _ra(tong_hd),
        "tong_so": _ra(tong_so),
        "chenh": _ra(tong_hd - tong_so) if tong_hd is not None and tong_so is not None else None,
        "ref": hd.ref if hd else None,
        "chung_tu": sorted({d.so_ct for d in nhom.dong if d.so_ct}) if nhom else [],
        "dong_so": [d.dong for d in nhom.dong][:50] if nhom else [],
        "ly_do": ly_do,
    }


def _mst_gan(a: str, b: str) -> bool:
    """Sổ để trống, thiếu đuôi chi nhánh, hoặc ô số làm mất số 0 đầu."""
    return not b or a.startswith(b) or b.startswith(a) or a.lstrip("0") == b.lstrip("0")


def _khoang(ngay: Iterable[Optional[dt.date]]) -> Optional[tuple[dt.date, dt.date]]:
    co = [n for n in ngay if n]
    return (min(co), max(co)) if co else None


def _trong(n: dt.date, khoang: Optional[tuple[dt.date, dt.date]]) -> bool:
    return khoang is not None and khoang[0] <= n <= khoang[1]


def doi_chieu(hoa_don: list[HoaDonVao], bang: BangMua, tu_ngay: Optional[dt.date] = None, den_ngay: Optional[dt.date] = None) -> dict[str, Any]:
    """Năm nhóm cần người xem, cộng phần ngoài khoảng ngày chung. `tu_ngay`/`den_ngay`: kỳ của bảng mua hàng nếu bên gọi biết."""
    thieu: list[dict[str, Any]] = []       # có hoá đơn, không có trong sổ
    khong_tep: list[dict[str, Any]] = []   # có trong sổ, không có tệp hoá đơn
    lech: list[dict[str, Any]] = []
    trung: list[dict[str, Any]] = []
    khong_du: list[dict[str, Any]] = []
    ngoai: list[dict[str, Any]] = []
    bo_qua: list[dict[str, Any]] = []
    warnings = list(bang.warnings)
    khop = 0

    khoang_dong = _khoang(d.ngay for d in bang.dong)
    if tu_ngay or den_ngay:
        goc = bang.ky or khoang_dong
        dau, cuoi = tu_ngay or (goc[0] if goc else den_ngay), den_ngay or (goc[1] if goc else tu_ngay)
        khoang_so, nguon = ((dau, cuoi) if dau and cuoi and dau <= cuoi else None), "bên gọi khai"
    elif bang.ky:
        khoang_so, nguon = bang.ky, "tiêu đề tệp"
    else:
        khoang_so, nguon = khoang_dong, "ngày trên các dòng"
        if khoang_so:
            warnings.append("Tệp không ghi kỳ: chỉ so trong khoảng ngày hoá đơn có trong bảng. Khai kỳ để không bỏ sót ở đầu và cuối.")

    nhom: dict[tuple[Any, ...], _Nhom] = {}
    dong_le: dict[int, dict[str, Any]] = {}                        # số dòng trong tệp -> mục báo của dòng không đủ danh tính
    for d in bang.dong:
        if not d.so or not (d.ky_hieu or d.ngay):
            dong_le[d.dong] = _muc(None, _Nhom([d]), "Dòng sổ thiếu số hoá đơn, hoặc cả ký hiệu lẫn ngày.")
            khong_du.append(dong_le[d.dong])
            continue
        # Dòng thiếu mã số thuế vẫn giữ làm ứng viên, tách theo tên người bán để không cộng nhầm hai người bán.
        khoa = _khoa(d.mst, d.ky_hieu, d.so, d.ngay) if d.mst else ("", d.ten, d.ky_hieu, d.so, d.ngay)
        nhom.setdefault(khoa, _Nhom()).dong.append(d)

    theo_so: dict[tuple[str, str], list[_Nhom]] = {}              # (mã số thuế, số): tra ứng viên mà không quét cả sổ
    theo_so_ngay: dict[tuple[str, dt.date], list[_Nhom]] = {}     # (số, ngày): khi mã số thuế bên sổ trống hoặc gõ sai
    for moi in nhom.values():
        theo_so.setdefault((moi.dau.mst, moi.dau.so), []).append(moi)
        if moi.ngay:
            theo_so_ngay.setdefault((moi.dau.so, moi.ngay), []).append(moi)

    mua: list[HoaDonVao] = []
    for h in hoa_don:
        if h.chieu == "ban":
            bo_qua.append(_muc(h, None, "Hoá đơn bán ra, không phải hoá đơn mua."))
        else:
            mua.append(h)
    khoang_hd = _khoang(h.ngay for h in mua)

    def tim(h: HoaDonVao) -> tuple[Optional[_Nhom], str]:
        """(nhóm sổ khớp, lý do không kết luận được)."""
        if h.ky_hieu:
            if g := nhom.get((h.mst, h.ky_hieu, h.so)):
                return g, ""
            if h.ngay and (g := nhom.get((h.mst, "", h.so, h.ngay))):
                return g, ""
        ung = [g for g in theo_so.get((h.mst, h.so), []) if h.ngay is not None and g.ngay == h.ngay]
        if not ung:
            return None, ""
        if h.ky_hieu:
            return None, f"Sổ có cùng mã số thuế, số và ngày nhưng ký hiệu khác ({ung[0].dau.ky_hieu}): kiểm tay."
        if len(ung) > 1:
            return None, "Hoá đơn không đọc được ký hiệu và sổ có nhiều ký hiệu cùng số, cùng ngày."
        return ung[0], ""

    def tim_gan(h: HoaDonVao) -> Optional[_Nhom]:
        """Dòng sổ cùng số, cùng ngày nhưng mã số thuế trống hoặc khác: không đủ để khớp, cũng không đủ để gọi là sót."""
        for g in theo_so_ngay.get((h.so, h.ngay), []) if h.ngay else []:
            if g.da_dung or g.dau.mst == h.mst or (h.ky_hieu and g.dau.ky_hieu and h.ky_hieu != g.dau.ky_hieu):
                continue
            tong_so = _tong_so(g.dong, h)
            if _mst_gan(h.mst, g.dau.mst) or (h.tong is not None and tong_so is not None and abs(h.tong - tong_so) <= _dung_sai(g.dong)):
                return g
        return None

    thieu_truong: dict[str, list[DongMua]] = {}                    # số -> dòng sổ thiếu mã số thuế, ký hiệu hoặc ngày
    khong_so: dict[str, dict[Optional[dt.date], list[DongMua]]] = {}   # dòng không số: mã số thuế -> ngày -> dòng
    for d in bang.dong:
        if not d.so:
            khong_so.setdefault(d.mst, {}).setdefault(d.ngay, []).append(d)
        elif not (d.mst and d.ky_hieu and d.ngay):
            thieu_truong.setdefault(d.so, []).append(d)

    nhom_cua = {d.dong: g for g in nhom.values() for d in g.dong}

    def don_vi(d: DongMua) -> tuple[Any, ...]:
        """Các dòng sổ của cùng một lần ghi: một nhóm khoá, hoặc cùng số, người bán và chứng từ."""
        g = nhom_cua.get(d.dong)
        return ("nhom", id(g)) if g else ("le", d.so, d.mst, d.ten, d.so_ct)

    def cung_tien(h: HoaDonVao, dong: list[DongMua]) -> bool:
        tong = _tong_so(dong, h)
        return h.tong is not None and tong is not None and abs(h.tong - tong) <= _dung_sai(dong)

    def tim_thieu_truong(h: HoaDonVao, da_nhan: set[int]) -> list[list[DongMua]]:
        """
        Các lần ghi trong sổ KHÔNG loại trừ được là hoá đơn này: trường nào hai bên cùng có thì phải trùng, trường sổ để trống thì
        không loại được. Lần ghi trùng tiền đứng trước. Dòng đã nhận cho hoá đơn khác thì không dùng lại.

        So tiền theo CẢ lần ghi (sổ MISA ghi mỗi mặt hàng một dòng); nếu cả lần ghi không trùng thì thử từng dòng, vì sổ không có
        cột chứng từ thì các dòng gom chung có thể là nhiều hoá đơn.
        """
        theo_ngay = khong_so.get(h.mst, {})
        ngay_nhan = theo_ngay if h.ngay is None else (h.ngay, None)
        ung_vien = thieu_truong.get(h.so, []) + [d for n in ngay_nhan for d in theo_ngay.get(n, [])]
        don: dict[tuple[Any, ...], list[DongMua]] = {}
        for d in ung_vien:
            if d.dong in da_nhan or (d.ky_hieu and h.ky_hieu and d.ky_hieu != h.ky_hieu) or (d.ngay and h.ngay and d.ngay != h.ngay):
                continue
            don.setdefault(don_vi(d), []).append(d)
        ra: list[list[DongMua]] = []
        for cac in don.values():
            if cung_tien(h, cac):
                ra.append(cac)
                continue
            if mot := [[d] for d in cac if cung_tien(h, [d])]:
                ra.extend(mot)
            elif gan_mst := [d for d in cac if d.so and _mst_gan(h.mst, d.mst)]:     # không có số thì đòi đúng tiền
                ra.append(gan_mst)
        return sorted(ra, key=lambda cac: tuple(not x for x in do_khop(h, cac)) + (cac[0].dong,))

    def do_khop(h: HoaDonVao, cac: list[DongMua]) -> tuple[bool, ...]:
        """Khớp rõ tới đâu, xét lần lượt: tiền, ngày, ký hiệu, mã số thuế, số, tên người bán."""
        return (cung_tien(h, cac), bool(h.ngay) and all(d.ngay == h.ngay for d in cac), bool(h.ky_hieu) and all(d.ky_hieu == h.ky_hieu for d in cac),
                all(d.mst == h.mst for d in cac), all(d.so == h.so for d in cac), bool(h.ten) and all(d.ten.lower() == h.ten.lower() for d in cac))

    def ghep(cac_hd: list[HoaDonVao], da_nhan: set[int]) -> dict[int, list[DongMua]]:
        """
        Ghép mỗi hoá đơn chưa thấy với TỐI ĐA một lần ghi thiếu thông tin, mỗi dòng sổ chỉ dùng một lần. Cặp khớp rõ nhất ghép trước;
        hoá đơn còn lại được đổi chỗ (đường tăng) nếu nhờ vậy giải thích được thêm một hoá đơn. Không phụ thuộc thứ tự tệp đưa vào.
        """
        ung = {i: tim_thieu_truong(h, da_nhan) for i, h in enumerate(cac_hd)}
        gan: dict[int, list[DongMua]] = {}
        chu: dict[int, int] = {}                        # số dòng sổ -> hoá đơn đang giữ
        for i in sorted((i for i in ung if ung[i]), key=lambda i: (tuple(not x for x in do_khop(cac_hd[i], ung[i][0])), i)):
            for cac in ung[i]:
                if not any(d.dong in chu for d in cac):
                    gan[i] = cac
                    chu.update((d.dong, i) for d in cac)
                    break
        da_tham: set[tuple[int, ...]] = set()           # giữ qua các lần tìm hỏng: cách ghép chưa đổi thì không cần đi lại
        for goc in [i for i in ung if ung[i] and i not in gan]:
            truoc: dict[int, tuple[int, list[DongMua]]] = {}
            hang, k, xong = [goc], 0, False
            while k < len(hang) and not xong:
                i, k = hang[k], k + 1
                for cac in ung[i]:
                    khoa = tuple(d.dong for d in cac)
                    if khoa in da_tham:
                        continue
                    da_tham.add(khoa)
                    giu = {chu[d.dong] for d in cac if d.dong in chu}
                    if not giu:
                        moi = cac
                        while True:
                            for d in gan.get(i, []):
                                chu.pop(d.dong, None)
                            gan[i] = moi
                            chu.update((d.dong, i) for d in moi)
                            if i == goc:
                                break
                            i, moi = truoc[i]
                        xong = True
                        break
                    if len(giu) == 1 and (j := giu.pop()) != goc and j not in truoc:
                        truoc[j] = (i, cac)
                        hang.append(j)
            if xong:
                da_tham.clear()
        return gan

    # Tệp trùng: cùng một hoá đơn đưa vào hai lần thì chỉ so một lần.
    theo_khoa: dict[tuple[Any, ...], list[HoaDonVao]] = {}
    for h in mua:
        if not h.mst or not h.so or not (h.ky_hieu or h.ngay):
            khong_du.append(_muc(h, None, "Hoá đơn thiếu mã số thuế người bán, số, hoặc cả ký hiệu lẫn ngày."))
            continue
        theo_khoa.setdefault(_khoa(h.mst, h.ky_hieu, h.so, h.ngay), []).append(h)
    co_ky_hieu: dict[tuple[str, str, Optional[dt.date]], set[tuple[Any, ...]]] = {}
    for khoa, cac in theo_khoa.items():
        for h in cac:
            if h.ky_hieu:
                co_ky_hieu.setdefault((h.mst, h.so, h.ngay), set()).add(khoa)
    for khoa in [k for k, c in theo_khoa.items() if not c[0].ky_hieu]:   # PDF không đọc được ký hiệu, cạnh XML của cùng hoá đơn
        dau_tien = theo_khoa[khoa][0]
        ung = co_ky_hieu.get((dau_tien.mst, dau_tien.so, dau_tien.ngay), set())
        if len(ung) == 1:
            theo_khoa[next(iter(ung))].extend(theo_khoa.pop(khoa))
    du_khoa: list[HoaDonVao] = []
    for cac in theo_khoa.values():
        du_khoa.append(max(cac, key=lambda c: (bool(c.ky_hieu), c.tong is not None)))
        if len(cac) > 1:
            khac = len({c.tong for c in cac if c.tong is not None}) > 1
            m = _muc(du_khoa[-1], None, f"Đưa vào {len(cac)} tệp cho cùng một hoá đơn" + (", số tiền KHÁC NHAU: kiểm tệp nào đúng." if khac else "."))
            m["ref"] = ", ".join(c.ref for c in cac if c.ref) or None
            trung.append(m)

    bi_thay = {(h.mst, h.lien_quan[0], h.lien_quan[1]): h.lien_quan[2] for h in du_khoa if h.lien_quan}
    chua_thay: list[tuple[HoaDonVao, str]] = []
    chung_dong: dict[int, int] = {}                     # sổ không ghi ký hiệu: mấy hoá đơn khác nhau cùng trỏ vào một nhóm dòng
    for h in du_khoa:
        g, _ = tim(h)
        if g is not None and not g.dau.ky_hieu:
            chung_dong[id(g)] = chung_dong.get(id(g), 0) + 1
    chua_so_thue = 0
    for h in du_khoa:                                   # lượt 1: khớp chắc
        g, ly_do = tim(h)
        if g is None:
            chua_thay.append((h, ly_do))
            continue
        if chung_dong.get(id(g), 0) > 1:                # gộp tiền của nhiều hoá đơn: không so được tiền từng cái
            g.da_dung = True
            m = _muc(h, g, "Sổ không ghi ký hiệu và có nhiều hoá đơn cùng mã số thuế, số, ngày: kiểm tay.")
            m["tong_so"] = m["chenh"] = None
            khong_du.append(m)
            continue
        if g.da_dung:
            khong_du.append(_muc(h, None, "Hai hoá đơn cùng khớp một dòng sổ: kiểm tay."))
            continue
        g.da_dung = True
        if h.lien_quan or (h.mst, h.ky_hieu, h.so) in bi_thay:
            khong_du.append(_muc(h, g, "Hoá đơn thay thế, điều chỉnh, hoặc đã bị thay: kế toán so tay."))
            continue
        if h.tien_te not in (None, "VND"):
            khong_du.append(_muc(h, g, f"Hoá đơn ngoại tệ ({h.tien_te}): không so được tiền."))
            continue
        tong_so = _tong_so(g.dong, h)
        if h.tong is None or tong_so is None:
            khong_du.append(_muc(h, g, "Có trong sổ nhưng thiếu số tiền ở " + ("hoá đơn." if h.tong is None else "bảng mua hàng.")))
            continue
        sai = _dung_sai(g.dong)
        chung_tu = g.theo_chung_tu()
        ngay_khac = next((d.ngay for d in g.dong if h.ngay and d.ngay and d.ngay != h.ngay), None)
        ghi_ngay = f" Ngày hoá đơn trong sổ là {ngay_khac:%d/%m/%Y}." if ngay_khac else ""
        if abs(h.tong - tong_so) <= sai:
            thue_so = _thue_so(g.dong, h)
            if h.thue is not None and thue_so is not None and abs(h.thue - thue_so) > sai:
                lech.append(_muc(h, g, f"Tổng tiền khớp nhưng tiền thuế GTGT khác: hoá đơn {_ra(h.thue)}, sổ {_ra(thue_so)}.{ghi_ngay}", tong_so))
            elif ngay_khac:
                khong_du.append(_muc(h, g, "Số và tiền khớp nhưng ngày khác: kiểm tay." + ghi_ngay, tong_so))
            else:
                khop += 1
                chua_so_thue += bool(h.thue) and thue_so is None
        elif len(chung_tu) > 1 and all((t := _tong_so(c, h)) is not None and abs(h.tong - t) <= _dung_sai(c) for c in chung_tu):
            trung.append(_muc(h, g, f"Sổ ghi hoá đơn này {len(chung_tu)} lần (các chứng từ khác nhau).", tong_so))
        elif _khop_ca_dong_mo_coi(h, g.dong):
            khong_du.append(_muc(h, g, "Tiền chỉ khớp khi cộng cả dòng liền sau không ghi số hoá đơn lẫn mã số thuế (có thể là ô gộp): kiểm tay.", tong_so))
        else:
            ly_do_lech = "Tiền trên hoá đơn và trong sổ khác nhau."
            if abs(tong_so - 2 * h.tong) <= sai:
                ly_do_lech = "Sổ ghi gấp đôi số trên hoá đơn: có thể ghi trùng."
            elif h.thue is not None and h.thue != 0 and abs((h.tong - tong_so) - h.thue) <= sai:
                ly_do_lech = "Chênh đúng bằng tiền thuế GTGT: có thể sổ chưa ghi thuế."
            lech.append(_muc(h, g, ly_do_lech + ghi_ngay, tong_so))

    da_nhan = {d.dong for g in nhom.values() if g.da_dung for d in g.dong}
    # Thứ tự cố định theo nội dung hoá đơn: đảo thứ tự tệp đưa vào không được đổi kết quả.
    chua_thay.sort(key=lambda x: (x[0].ngay or dt.date.max, x[0].mst, x[0].ky_hieu, x[0].so, x[0].tong if x[0].tong is not None else Decimal(0)))
    gan_dung: dict[int, _Nhom] = {}
    for i, (h, _) in enumerate(chua_thay):              # lượt 2: trước khi gọi là sót, tìm lý do để không kết luận
        if g := tim_gan(h):
            g.da_dung = True
            da_nhan.update(d.dong for d in g.dong)
            gan_dung[i] = g
    con_lai = [i for i in range(len(chua_thay)) if i not in gan_dung]
    ghep_duoc = {con_lai[k]: cac for k, cac in ghep([chua_thay[i][0] for i in con_lai], da_nhan).items()}   # một hoá đơn, một lần ghi
    da_nhan.update(d.dong for cac in ghep_duoc.values() for d in cac)
    for i, (h, ly_do) in enumerate(chua_thay):
        if g := gan_dung.get(i):
            khong_du.append(_muc(h, g, "Sổ có dòng cùng số và ngày hoá đơn nhưng mã số thuế người bán trống hoặc khác: kiểm tay."))
        elif dong_nghi := ghep_duoc.get(i):
            for d in dong_nghi:
                if d.dong in nhom_cua:
                    nhom_cua[d.dong].da_dung = True
                elif (muc := dong_le.pop(d.dong, None)) is not None:
                    khong_du.remove(muc)                        # dòng này nay nằm trong mục của hoá đơn
            khong_du.append(_muc(h, _Nhom(dong_nghi), "Sổ có dòng có thể là hoá đơn này nhưng thiếu số, ngày, ký hiệu hoặc mã số thuế: kiểm tay."))
        elif bi_thay.get((h.mst, h.ky_hieu, h.so), "điều chỉnh") != "điều chỉnh":      # bị điều chỉnh thì bản gốc vẫn phải ghi
            khong_du.append(_muc(h, None, "Hoá đơn đã bị hoá đơn khác thay, không thấy trong sổ: kiểm hoá đơn mới đã ghi chưa."))
        elif ly_do:
            khong_du.append(_muc(h, None, ly_do))
        elif h.ngay is None:
            khong_du.append(_muc(h, None, "Hoá đơn không đọc được ngày, không biết có thuộc kỳ của sổ không."))
        elif khoang_so is None:
            khong_du.append(_muc(h, None, "Bảng mua hàng không có ngày nào, không biết kỳ của sổ."))
        elif _trong(h.ngay, khoang_so):
            ghi = "Không thấy trong bảng mua hàng."
            if h.lien_quan:
                ghi += " Đây là hoá đơn thay thế hoặc điều chỉnh."
            if tim_thieu_truong(h, set()):
                ghi += " Có dòng sổ thiếu thông tin trông giống nhưng đã tính cho hoá đơn khác: xem cả hai."
            if (khoang_so[1] - h.ngay).days < SAT_CUOI_KY:
                ghi += " Lập sát cuối kỳ: có thể đã hạch toán sang kỳ sau, xem cả sổ kỳ sau."
            thieu.append(_muc(h, None, ghi))
        else:
            ngoai.append(_muc(h, None, "Ngày hoá đơn nằm ngoài kỳ của bảng mua hàng."))
    if chua_so_thue:
        warnings.append(f"{chua_so_thue} hoá đơn khớp tổng tiền nhưng sổ để trống tiền thuế: chưa so được thuế.")
    if ngoai:
        warnings.append(f"{len(ngoai)} hoá đơn nằm ngoài kỳ của bảng mua hàng, CHƯA được so.")

    da_khop: dict[tuple[str, str, Optional[dt.date]], list[_Nhom]] = {}
    for g in nhom.values():
        if g.da_dung:
            da_khop.setdefault((g.dau.mst, g.dau.so, g.ngay), []).append(g)
    for g in nhom.values():
        if g.da_dung:
            continue
        if not g.dau.mst:
            khong_du.append(_muc(None, g, "Dòng sổ thiếu mã số thuế người bán."))
            continue
        tong = _tong_so(g.dong, None)
        if tong is not None and any((not g.dau.ky_hieu or not k.dau.ky_hieu) and _tong_so(k.dong, None) == tong
                                    for k in da_khop.get((g.dau.mst, g.dau.so, g.ngay), [])):
            trung.append(_muc(None, g, "Sổ ghi hoá đơn này thêm một lần nữa (cùng số, ngày và tiền, một lần thiếu ký hiệu): có thể ghi trùng."))
            continue
        chung_tu = g.theo_chung_tu()
        tong_ct = [_tong_so(c, None) for c in chung_tu]
        if len(chung_tu) > 1 and tong_ct[0] is not None and len(set(tong_ct)) == 1:
            trung.append(_muc(None, g, f"Sổ ghi {len(chung_tu)} chứng từ giống hệt tiền cho cùng một hoá đơn."))
        if g.ngay is None:
            khong_du.append(_muc(None, g, "Dòng sổ không có ngày hoá đơn, không biết có thuộc khoảng các tệp đã đưa không."))
        elif _trong(g.ngay, khoang_hd):
            khong_tep.append(_muc(None, g, "Có trong sổ, chưa thấy tệp hoá đơn."))
        else:
            ngoai.append(_muc(None, g, "Ngày hoá đơn nằm ngoài khoảng các tệp đã đưa."))

    for ds in (thieu, khong_tep, lech, trung, khong_du, ngoai):
        ds.sort(key=lambda m: (-(abs(m["chenh"] or m["tong_hoa_don"] or m["tong_so"] or 0)), m["mst_ban"], m["so"]))

    chung = None
    if khoang_so and khoang_hd and max(khoang_so[0], khoang_hd[0]) <= min(khoang_so[1], khoang_hd[1]):
        chung = [_iso(max(khoang_so[0], khoang_hd[0])), _iso(min(khoang_so[1], khoang_hd[1]))]
    elif khoang_so and khoang_hd:
        warnings.append("Ngày của các tệp hoá đơn không giao với kỳ của bảng mua hàng: kiểm lại đã đưa đúng kỳ chưa.")
    return {
        "khoang": {"so_sach": [_iso(khoang_so[0]), _iso(khoang_so[1])] if khoang_so else None, "nguon_so_sach": nguon,
                   "hoa_don": [_iso(khoang_hd[0]), _iso(khoang_hd[1])] if khoang_hd else None, "chung": chung},
        "thieu_trong_so": thieu, "khong_co_tep": khong_tep, "lech_tien": lech, "trung": trung, "khong_du_thong_tin": khong_du,
        "ngoai_khoang": ngoai, "bo_qua": bo_qua,
        "tong_ket": {"hoa_don": len(hoa_don), "dong_so": len(bang.dong), "khop": khop, "thieu_trong_so": len(thieu),
                     "khong_co_tep": len(khong_tep), "lech_tien": len(lech), "trung": len(trung), "khong_du_thong_tin": len(khong_du),
                     "ngoai_khoang": len(ngoai)},
        "warnings": warnings, "gioi_han": list(GIOI_HAN),
    }
