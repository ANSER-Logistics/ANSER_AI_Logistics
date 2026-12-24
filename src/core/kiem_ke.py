"""
src/core/kiem_ke.py — đọc BẢNG ĐẾM KHO và đặt nó cạnh sổ. Code thuần, không mô hình (R1).

Bảng nhập xuất tồn chỉ nói sổ có tự mâu thuẫn không. Hàng thật còn bao nhiêu thì chỉ có người đi đếm biết, và "sổ một đằng kho một nẻo" là lỗi
bảng tổng hợp không bao giờ tự lộ ra. Module này đọc ba kiểu bảng hay gặp:

    Mã hàng | Tên hàng | ĐVT | Số lượng thực tế            chủ tự làm, hoặc phiếu đếm do `phieu_dem_xlsx` in ra
    … | Số lượng theo sổ kế toán | Số lượng theo kiểm kê    bảng kiểm kê của phần mềm kế toán
    … | Theo sổ kế toán (SL, TT) | Theo kiểm kê (SL, TT)    biên bản kiểm kê, tiêu đề hai đến ba tầng

Ô đếm nhận cả phép cộng người đếm hay ghi: "2x24+5" là hai thùng hai mươi tư và năm chai lẻ, "3x100+45" là ba cuộn nguyên và một cuộn dở.

LUẬT: CHƯA ĐẾM KHÁC VỚI ĐẾM ĐƯỢC 0
    Mã không có trong bảng, hay có mà ô đếm trống, là CHƯA ĐẾM. Coi nó bằng 0 thì cả kho thành "mất hàng" (R1: thiếu dữ liệu thì nói thiếu).

R2: đọc và dựng trong bộ nhớ, không ghi đĩa, không gọi mạng.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from io import BytesIO
from typing import Any, Optional

from src.core.bieu_mau import _KY_TU_XML_CAM
from src.core.doc_xlsx import TRAN_DONG_BANG_DANH_MUC, doc_dong_xlsx_bytes
from src.core.inventory import InventoryLine
from src.core.inventory_import import _DONG_CONG_RE, parse_vn_number
from src.core.utils import bo_dau

_QTY_TOL = 0.01
_SO_DONG_TIM_TIEU_DE = 15
TEN_COT_DEM = "Số lượng thực tế"

_COT_MA = ("ma hang", "ma so", "ma vat tu", "ma vthh", "ma san pham", "ma sp", "ma vt", "ma hh", "sku")
_COT_TEN = ("ten hang", "ten vat tu", "ten san pham", "ten, nhan hieu", "ten nhan hieu", "ten sp", "dien giai", "mat hang")
_LA_DEM = re.compile(r"\b(thuc te|dem|kiem ke|thuc ton|kiem kho|kiem dem)\b")
_LA_SO = re.compile(r"\b(so sach|ke toan|theo so|ton so|phan mem|he thong|misa)\b")
_KHONG_PHAI_SL = re.compile(r"\b(chenh lech|thua|thieu|gia tri|thanh tien|don gia|tien|ngay|nguoi|ghi chu|pham chat|con tot|ly do|xu ly|vi tri|dvt|don vi)\b")
_NHOM = re.compile(r"\b(theo so|theo kiem ke|so sach|thuc te|kiem ke|chenh lech|pham chat|so ke toan)\b")
_CON = re.compile(r"\b(so luong|sl|thanh tien|gia tri|thua|thieu|con tot|kem pham chat|mat pham chat)\b")
_CONG_NHOM = re.compile(r"(tong|cong)\s+[^\d\s].*")        # "Cộng nhóm nhớt" nằm ở cột mã
_HANG_TU = r"\d[\d.,]*(?:\s*[x×*]\s*\d[\d.,]*)?"
_PHEP_DEM = re.compile(rf"\s*{_HANG_TU}(?:\s*\+\s*{_HANG_TU})*\s*", re.IGNORECASE)
_NGAY_SO = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")
_NGAY_CHU = re.compile(r"ngay\s+(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})")


_TOI_DA_GHI_CHU = 160


@dataclass
class KiemKe:
    """`so_dem` chỉ có mã đã thật sự ghi số đếm. Mã có tên trong bảng mà ô đếm trống nằm ở `chua_dem`."""

    so_dem: dict[str, float] = field(default_factory=dict)
    ten: dict[str, str] = field(default_factory=dict)
    dvt: dict[str, str] = field(default_factory=dict)
    chua_dem: list[str] = field(default_factory=list)
    ngay: Optional[dt.date] = None
    ghi_chu: dict[str, str] = field(default_factory=dict)         # người đếm viết gì cạnh mã đó: "khách chưa lấy 5", "gửi hộ"
    warnings: list[str] = field(default_factory=list)
    cac_lan: dict[str, list[float]] = field(default_factory=dict)         # mã có số đếm ở nhiều dòng: từng số một

    @property
    def ok(self) -> bool:
        return bool(self.so_dem)


def _chu(row: list[Any], i: Optional[int]) -> str:
    return "" if i is None or i >= len(row) or row[i] is None else str(row[i]).strip()


def _ma(value: Any) -> str:
    """Excel hay đổi mã toàn chữ số thành số thực: 1203.0 phải đọc lại là 1203."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value).strip()


@lru_cache(maxsize=65536)          # ghép cặp có sổ chi tiết hỏi khoá của cùng vài nghìn mã hàng triệu lần
def khoa_ma(ma: str) -> str:
    """Khoá so mã giữa hai tệp: không phân biệt hoa thường, khoảng trắng, hay chữ có dấu gõ kiểu dựng sẵn với kiểu tổ hợp."""
    return unicodedata.normalize("NFC", re.sub(r"\s+", "", ma).upper())


def _tinh_phep_dem(tho: Any) -> Optional[float]:
    """"2x24+5" -> 53. Chỉ nhận nhân và cộng của các số trần; có chữ xen vào ("3 thùng") thì không đoán."""
    chu = str(tho or "")
    if not re.search(r"[+x×*]", chu, re.IGNORECASE) or not _PHEP_DEM.fullmatch(chu):
        return None
    tong = 0.0
    for hang_tu in chu.split("+"):
        tich = 1.0
        for so in re.split(r"[x×*]", hang_tu, flags=re.IGNORECASE):
            if (gia_tri := parse_vn_number(so)) is None:
                return None
            tich *= gia_tri
        tong += tich
    return round(tong, 6)


def _cot_ma(row: list[Any]) -> Optional[int]:
    for i, c in enumerate(row):
        t = bo_dau(c)
        if t == "ma" or any(t.startswith(x) for x in _COT_MA):
            return i
    return None


def _tieu_de(rows: list[list[Any]], i: int) -> tuple[list[str], int]:
    """
    Gộp tiêu đề nhiều tầng thành một chuỗi cho mỗi cột, trả kèm chỉ số dòng dữ liệu đầu tiên.

    Ô gộp để trống các cột bên phải nên tên nhóm phải kéo sang phải, nhưng CHỈ khi tầng dưới của cột đó có chữ: nếu không, "Chênh lệch" sẽ lan sang "Ghi chú".
    """
    ma_i = _cot_ma(rows[i])
    tang = []
    if i > 0 and sum(1 for c in rows[i - 1] if _NHOM.search(bo_dau(c)) and len(str(c)) <= 40) >= 1 and sum(1 for c in rows[i - 1] if c not in (None, "")) >= 2:
        tang.append(rows[i - 1])
    tang.append(rows[i])
    cuoi = i + 1
    while cuoi < len(rows) and cuoi <= i + 2 and not _chu(rows[cuoi], ma_i) and any(_CON.search(bo_dau(c)) for c in rows[cuoi]):
        tang.append(rows[cuoi])
        cuoi += 1
    rong = max(len(r) for r in tang)
    chu = [[bo_dau(_chu(r, k)) for k in range(rong)] for r in tang]
    for t in range(len(chu) - 1):
        dang = ""
        for k in range(rong):
            if chu[t][k]:
                dang = chu[t][k]
            elif any(chu[d][k] for d in range(t + 1, len(chu))) and (t == 0 or not chu[t - 1][k] or chu[t - 1][k] == chu[t - 1][k - 1]):
                chu[t][k] = dang
            else:
                dang = ""
    return [" | ".join(x for x in (chu[t][k] for t in range(len(chu))) if x) for k in range(rong)], cuoi


def _chon_cot_dem(cot: list[str], du_lieu: list[list[Any]]) -> list[int]:
    """
    Cột số đếm: tên nói về đếm hay thực tế, không phải số sổ, không phải tiền, không phải chênh lệch. Có chữ "số lượng" thì ưu tiên.

    Trả nhiều hơn một cột khi các cột cùng hạng đều có số: có thể là hai kho phải cộng, có thể là đếm hai lần phải chọn, máy không biết là kiểu nào.
    """
    ung = [(0 if re.search(r"\b(so luong|sl)\b", t) else 1, k) for k, t in enumerate(cot) if _LA_DEM.search(t) and not _LA_SO.search(t) and not _KHONG_PHAI_SL.search(t)]
    cung_hang = [k for h, k in ung if h == min(ung)[0]]
    return [k for k in cung_hang if any(_chu(r, k) for r in du_lieu)] or cung_hang[:1]


def _la_dong_danh_so(row: list[Any]) -> bool:
    """Dòng "A | B | C | D | 1 | 2 | 3" nằm ngay dưới tiêu đề của biên bản in sẵn."""
    o = [_ma(c) for c in row if c not in (None, "")]
    chu, so = [x for x in o if x.isalpha()], [x for x in o if x.isdigit()]
    return len(o) >= 4 and len(chu) + len(so) == len(o) and len(chu) >= 2 and all(len(x) == 1 for x in chu) and so == [str(k + 1) for k in range(len(so))]


def _doc_ngay(rows: list[list[Any]]) -> Optional[dt.date]:
    """Ngày đếm ở phần đầu bảng. Thấy nhiều ngày khác nhau thì không đoán."""
    thay: set[dt.date] = set()
    for r in rows:
        for c in r:
            if isinstance(c, dt.datetime):
                thay.add(c.date())
            elif isinstance(c, dt.date):
                thay.add(c)
            elif c is not None:
                for d, m, y in (*_NGAY_SO.findall(str(c)), *_NGAY_CHU.findall(bo_dau(c))):
                    try:
                        thay.add(dt.date(int(y), int(m), int(d)))
                    except ValueError:
                        continue
    return thay.pop() if len(thay) == 1 else None


def parse_bang_dem(rows: list[list[Any]]) -> KiemKe:
    """`ValueError` khi không tìm ra dòng tiêu đề hay cột số đếm: đoán nhầm cột ở đây là báo cả kho mất hàng."""
    rows = [list(r) for r in rows if r is not None]
    for i in range(min(_SO_DONG_TIM_TIEU_DE, len(rows))):
        if _cot_ma(rows[i]) is not None:
            break
    else:
        raise ValueError("Bảng đếm kho không có cột mã hàng. Cần ít nhất hai cột: Mã hàng và " + TEN_COT_DEM + ".")

    cot, dau = _tieu_de(rows, i)
    ma_i = _cot_ma(rows[i])
    cot_dem = _chon_cot_dem(cot, [r for r in rows[dau:] if _chu(r, ma_i)])
    ten_i = next((k for k, t in enumerate(cot) if any(t.startswith(x) for x in _COT_TEN)), None)
    dvt_i = next((k for k, t in enumerate(cot) if t in {"dvt", "don vi tinh", "don vi"}), None)
    if len(cot_dem) > 1:
        ten_cot = ", ".join(f"cột {k + 1} ({next((x for x in (_chu(r, k) for r in reversed(rows[:dau])) if x), cot[k])!r})" for k in cot_dem)
        raise ValueError(f"Bảng đếm kho có {len(cot_dem)} cột số đếm đều đã ghi số: {ten_cot}. Nếu là hai kho thì tách mỗi kho một tệp, hoặc cộng lại; nếu là đếm hai lần thì "
                         f"giữ lần đúng. Rồi để lại một cột '{TEN_COT_DEM}'.")
    if not cot_dem:
        co = ", ".join(repr(_chu(rows[i], k)) for k in range(len(rows[i])) if _chu(rows[i], k))
        raise ValueError(f"Bảng đếm kho không có cột số đếm. Đặt tên cột là '{TEN_COT_DEM}'. Các cột đang có: {co}.")
    dem_i = cot_dem[0]

    ghi_i = next((k for k, t in enumerate(cot) if t.startswith("ghi chu")), None)
    dong: list[tuple[str, str, str, Any]] = []
    ghi_chu: dict[str, str] = {}
    for row in rows[dau:]:
        ma, ten, dvt = _ma(row[ma_i] if ma_i is not None and ma_i < len(row) else None), _chu(row, ten_i), _chu(row, dvt_i)
        if not ma or (row is rows[dau] and _la_dong_danh_so(row)):
            continue
        if _DONG_CONG_RE.fullmatch(bo_dau(ma)) or (":" in ma and not ten and not dvt):
            continue
        dong.append((ma, ten, dvt, row[dem_i] if dem_i < len(row) else None))
        if (ghi := _chu(row, ghi_i)):
            ghi_chu[ma] = "; ".join(x for x in (ghi_chu.get(ma, ""), ghi) if x)[:_TOI_DA_GHI_CHU]
    kk = tu_cac_dong(dong, _doc_ngay(rows[:i]))
    kk.ghi_chu = ghi_chu
    return kk


def _so_gon(x: float) -> str:
    return f"{x:g}".replace(".", ",") if x < 1e6 else f"{x:.0f}"


def tu_cac_dong(dong: list[tuple[str, str, str, Any]], ngay: Optional[dt.date] = None) -> KiemKe:
    """(mã, tên, đơn vị tính, ô đếm) -> KiemKe. Một chỗ quyết "chưa đếm", cho cả tệp Excel lẫn dữ liệu gửi qua API (R4)."""
    kk = KiemKe(ngay=ngay)
    khong_phai_so: list[str] = []
    am: list[str] = []
    phep: list[str] = []
    cac_lan: dict[str, list[float]] = defaultdict(list)
    goc: dict[str, str] = {}
    for ma, ten, dvt, tho in dong:
        ma = goc.setdefault(khoa_ma(ma), ma)
        kk.ten.setdefault(ma, ten)
        kk.dvt.setdefault(ma, dvt)
        if (sl := _tinh_phep_dem(tho)) is not None:
            phep.append(f"{ma} ({str(tho).strip()} = {_so_gon(sl)})")
        else:
            sl = parse_vn_number(tho)
        if sl is None:
            if str(tho or "").strip() not in {"", "-", "—"}:
                khong_phai_so.append(ma)
            continue
        if sl < 0:
            am.append(ma)
            continue
        cac_lan[ma].append(sl)
        kk.so_dem[ma] = kk.so_dem.get(ma, 0.0) + sl
    kk.chua_dem = [m for m in kk.ten if m not in kk.so_dem]

    def vi_du(ds: list[str]) -> str:
        return ", ".join(ds[:5]) + (f" và {len(ds) - 5} mã nữa" if len(ds) > 5 else "")

    if phep:
        kk.warnings.append(f"Ô đếm ghi phép cộng, máy đã tính: {vi_du(phep)}.")
    if khong_phai_so:
        kk.warnings.append(f"Ô đếm không phải một con số nên coi là chưa đếm: {vi_du(khong_phai_so)}.")
    if am:
        kk.warnings.append(f"Số đếm âm nên coi là chưa đếm: {vi_du(am)}.")
    kk.cac_lan = {m: ds for m, ds in cac_lan.items() if len(ds) > 1}
    if (nhieu := list(kk.cac_lan)):
        kk.warnings.append(f"Mã đếm ở nhiều dòng, đã cộng lại: {vi_du(nhieu)}.")
    if not kk.so_dem:
        kk.warnings.append("Bảng đếm kho chưa có ô nào ghi số đếm.")
    return kk


def load_kiem_ke_xlsx_bytes(data: bytes, sheet: Optional[str] = None) -> KiemKe:
    return parse_bang_dem(doc_dong_xlsx_bytes(data, sheet, max_rows=TRAN_DONG_BANG_DANH_MUC))


# ---------------------------------------------------------------------------
# Đặt cạnh sổ
# ---------------------------------------------------------------------------

@dataclass
class LechKho:
    """`lech` = số đếm trừ số sổ, chỉ gồm mã đã đếm và so được. 0 nghĩa là đã đếm và khớp."""

    lech: dict[str, float] = field(default_factory=dict)
    ngoai_so: dict[str, float] = field(default_factory=dict)      # đếm thấy hàng mà sổ không có mã đó
    khac_dvt: list[str] = field(default_factory=list)
    nhieu_dong: list[str] = field(default_factory=list)           # mã nằm ở nhiều dòng trên sổ mà tổng không khớp: đã đếm, chưa biết lệch ở dòng nào
    chua_dem: list[str] = field(default_factory=list)             # còn số trên sổ mà không có số đếm
    ghi_chu: list[str] = field(default_factory=list)
    nhac: dict[str, str] = field(default_factory=dict)            # mã -> điều phải nói cạnh số đếm của nó: cộng từ nhiều dòng, tên trên phiếu là tên mã khác

    lap_dong: set[str] = field(default_factory=set)               # mã có nhiều dòng đếm giống hệt nhau, nghi chép lặp

    @property
    def so_khop(self) -> int:
        return sum(1 for d in self.lech.values() if abs(d) <= _QTY_TOL)


def ke_ma(ds: list[str], toi_da: int = 40) -> str:
    """Kể tên mã, không cắt im lặng: người đọc phải biết đúng mã nào chưa được soát."""
    return ", ".join(ds[:toi_da]) + (f" và {len(ds) - toi_da} mã nữa" if len(ds) > toi_da else "")


def _ten_lech_ma(theo: dict[str, list[InventoryLine]], kk: KiemKe, dem: dict[str, list[str]], ra: LechKho) -> None:
    """Phiếu đếm ghi mã một đằng, tên một nẻo: tên đó trên sổ là của mã KHÁC. Máy so theo mã, nên phải nói ra: lệch của hai mã này có thể chỉ do phiếu đếm."""
    def gon(x: str) -> str:
        return " ".join(bo_dau(x).split())

    ten_so: dict[str, set[str]] = defaultdict(set)
    for k, ds in theo.items():
        ten_so[gon(ds[0].name or "")].add(k)
    cau: list[str] = []
    for k, cac_ma in dem.items():
        for m in cac_ma:
            ten = gon(kk.ten.get(m, ""))
            if ten and ten != gon(theo[k][0].name or "") and len(cua := ten_so.get(ten, set())) == 1 and k not in cua:
                ma_so, ma_kia = theo[k][0].code, theo[next(iter(cua))][0].code
                cau.append(f"{ma_so} ghi tên của {ma_kia}")
                loi = f"Phiếu đếm ghi mã {ma_so} nhưng tên lại là tên của {ma_kia}: xem phiếu đếm có ghi nhầm mã không trước khi mở sổ."
                ra.nhac[ma_so] = f"{ra.nhac[ma_so]} {loi}" if ma_so in ra.nhac else loi
    if cau:
        ra.ghi_chu.append(f"Phiếu đếm ghi mã và tên không cùng một mặt hàng, máy so theo mã: {ke_ma(cau, 10)}.")


def so_voi_so_sach(lines: list[InventoryLine], kk: KiemKe, cuoi_ky: Optional[dt.date] = None) -> LechKho:
    """
    Đếm trừ sổ, từng mã. Không so mã có đơn vị tính khác nhau: "3 thùng" với "72 chai" trừ nhau ra một con số vô nghĩa mà trông như mất hàng.

    Mã nằm ở nhiều dòng trên sổ (hai kho, hay cùng mã gõ khác hoa thường) thì so với TỔNG. Tổng khớp là khớp; tổng không khớp thì chỉ nói ra, không gán cho
    dòng nào: lấy số sổ của một kho mà trừ là ra một con số lệch sai.
    """
    ra = LechKho()
    theo: dict[str, list[InventoryLine]] = {}
    for d in lines:
        theo.setdefault(khoa_ma(d.code), []).append(d)
    khong_0 = {k.lstrip("0"): k for k in theo if k.lstrip("0")}          # Excel làm rơi số 0 đầu mã
    if len(khong_0) < len(theo):
        khong_0 = {}
    dem: dict[str, list[str]] = {}         # một mã trên sổ -> các mã trên bảng đếm trỏ về nó ("0012" và "12")
    dong_cong: list[str] = []
    bu_0: dict[str, str] = {}
    for ma, sl in kk.so_dem.items():
        k = khoa_ma(ma)
        if k not in theo and (dai := khong_0.get(k.lstrip("0"))) is not None:
            k = dai
            bu_0[k] = f"{ma} là {theo[k][0].code}"
        if k in theo:
            dem.setdefault(k, []).append(ma)
        elif _CONG_NHOM.fullmatch(bo_dau(ma)):
            dong_cong.append(ma)
        elif sl > _QTY_TOL:
            ra.ngoai_so[ma] = sl
    if doan := [cau for k, cau in bu_0.items() if len(dem[k]) == 1]:            # hai cách viết cùng có trong bảng đếm thì câu ở dưới đã nói
        ra.ghi_chu.append(f"Bảng đếm viết mã khác sổ ở số 0 đầu mã, máy coi {ke_ma(doan, 5)}. Nếu là mã khác nhau thì sửa lại mã ở bảng đếm.")
    chua_tach: list[str] = []
    dong_lap: list[str] = []
    for k, cac_ma in dem.items():
        ds, sl = theo[k], sum(kk.so_dem[m] for m in cac_ma)
        ma_so, tren_so = ds[0].code, round(sum(d.closing_qty for d in ds), 6)
        if len(cac_ma) > 1:
            ra.ghi_chu.append(f"Bảng đếm ghi {' và '.join(cac_ma)}, trên sổ là một mã {ma_so}: đã cộng thành {_so_gon(sl)}. Nếu là hai mã khác nhau thì sửa lại mã ở bảng đếm.")
        cac_dvt = {bo_dau(d.unit) for d in ds} - {""}
        if len(cac_dvt) > 1 or (cac_dvt and any(dv not in cac_dvt for m in cac_ma if (dv := bo_dau(kk.dvt.get(m, ""))))):
            ra.khac_dvt.append(ma_so)
        elif len(ds) > 1 and abs(sl - tren_so) > _QTY_TOL:
            ra.nhieu_dong.append(ma_so)
            cong = " + ".join(_so_gon(d.closing_qty) for d in ds)
            chua_tach.append(f"{ma_so} (sổ {cong} = {_so_gon(tren_so)}, đếm được {_so_gon(sl)})")
        elif (lan := [x for m in cac_ma for x in kk.cac_lan.get(m, [])]) and lan[0] > _QTY_TOL and all(abs(x - tren_so) <= _QTY_TOL for x in lan):
            # Hai dòng cùng ghi đúng số sổ: chép lặp dòng thì cộng lại thành thừa gấp đôi, rồi đi hỏi kế toán về hàng không có thật.
            dong_lap.append(f"{ma_so} ({len(lan)} dòng cùng ghi {_so_gon(lan[0])}, sổ cũng ghi {_so_gon(tren_so)})")
        else:
            ra.lech[ma_so] = round(sl - tren_so, 6)
            if lan and abs(ra.lech[ma_so]) > _QTY_TOL:
                if len(set(lan)) == 1:
                    ra.lap_dong.add(ma_so)
                ra.nhac[ma_so] = (f"Số đếm của {ma_so} cộng từ {len(lan)} dòng trên phiếu: {' + '.join(_so_gon(x) for x in lan)}."
                                  + (" Các dòng ghi giống hệt nhau, xem có bị chép lặp không." if len(set(lan)) == 1 else ""))
    ra.chua_dem = [ds[0].code for k, ds in theo.items() if k not in dem and abs(sum(d.closing_qty for d in ds)) > _QTY_TOL]
    if dong_cong:
        ra.ghi_chu.append(f"Bỏ qua dòng cộng ở cột mã hàng của bảng đếm: {ke_ma(dong_cong, 5)}.")
    if dong_lap:
        ra.ghi_chu.append(f"Nhiều khả năng phiếu đếm bị lặp dòng nên chưa so: {ke_ma(dong_lap, len(dong_lap))}. Đếm ở hai chỗ thật thì gộp thành một dòng rồi chạy lại.")
    _ten_lech_ma(theo, kk, dem, ra)
    if chua_tach:
        ra.ghi_chu.append(f"Mã nằm ở nhiều dòng trên sổ mà tổng khác số đếm, chưa biết lệch ở dòng nào: {ke_ma(chua_tach, len(chua_tach))}. "
                          "Gửi bảng và số đếm riêng từng kho thì mới so được.")
    if ra.khac_dvt:
        ra.ghi_chu.append(f"Đơn vị tính ở bảng đếm khác ở sổ nên chưa so: {ke_ma(ra.khac_dvt, len(ra.khac_dvt))}.")
    if ra.ngoai_so:         # kể đủ: ở phần việc cần hỏi chỉ kể vài mã đầu
        ra.ghi_chu.append(f"Mã đếm được mà sổ không có nên không so được: {ke_ma(sorted(ra.ngoai_so), len(ra.ngoai_so))}.")
    if kk.ngay and cuoi_ky and kk.ngay != cuoi_ky:
        ra.ghi_chu.append(
            f"Đếm kho ngày {kk.ngay:%d/%m/%Y} mà sổ xuất đến {cuoi_ky:%d/%m/%Y}: hàng nhập, xuất giữa hai ngày đó sẽ hiện thành lệch. Xuất lại bảng đến đúng ngày đếm thì mới chắc.")
    elif kk.ngay is None:
        ra.ghi_chu.append("Bảng đếm kho không ghi ngày đếm: chỉ đúng khi đếm cùng ngày với ngày cuối của bảng nhập xuất tồn.")
    return ra


_COT_PHIEU = (("Mã hàng", 15), ("Tên hàng", 40), ("ĐVT", 8), (TEN_COT_DEM, 16), ("Ghi chú", 18))
_DAN_PHIEU = (
    "Đếm hàng thật rồi ghi vào cột Số lượng thực tế, theo đúng ĐVT của dòng đó. Hết hàng thì ghi 0. Không đếm thì để trống.",
    "Đếm theo thùng, cuộn thì ghi phép cộng: 2x24+5 là hai thùng 24 và 5 lẻ. Bao bì đang dùng dở thì ghi phần lẻ, ví dụ 3,5.",
    "Hàng đã xuất hoá đơn mà khách chưa lấy, hàng gửi hộ, hàng hỏng: vẫn đếm, ghi rõ bao nhiêu ở cột Ghi chú.",
    "Phiếu này để tìm chỗ lệch, không thay biên bản kiểm kê cuối năm.",
)


def phieu_dem_xlsx(dong: list[tuple[str, str, str]], kho: str = "") -> bytes:
    """
    Phiếu đếm vừa một tờ A4 dọc, để in hoặc điền thẳng trên điện thoại: (mã, tên, đơn vị tính). KHÔNG in số sổ, để người đếm không chép lại số sổ.

    Điền xong gửi lại thì `load_kiem_ke_xlsx_bytes` đọc được.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, Side
    except ImportError as exc:  # pragma: no cover - phụ thuộc tuỳ chọn
        raise RuntimeError("Cần openpyxl để dựng phiếu đếm") from exc

    def sach(x: str) -> str:            # tên hàng chép từ phần mềm khác hay dính ký tự điều khiển, mà openpyxl gặp là dừng
        return _KY_TU_XML_CAM.sub("", x or "")

    kho, dong = sach(kho), [(sach(ma), sach(ten), sach(dvt)) for ma, ten, dvt in dong]
    wb = Workbook()
    ws = wb.active
    ws.title = "Phiếu đếm"
    ws.append(["PHIẾU ĐẾM KHO" + (f": {kho}" if kho else "")])
    ws.append(["Ngày, giờ đếm:", None, None, "Người đếm:"])
    ws.append(["Phiếu nhập, xuất cuối cùng trước khi đếm:", None, None, "Người giữ kho ký:"])
    for cau in _DAN_PHIEU:
        ws.append([cau])
        r = ws.max_row
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=len(_COT_PHIEU))
        ws[f"A{r}"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 30 if len(cau) > 95 else 16
    ws.append([])
    ws.append([ten for ten, _ in _COT_PHIEU])
    dau = ws.max_row
    vien = Border(*[Side(style="thin")] * 4)
    for ma, ten, dvt in dong:
        ws.append([ma, ten, dvt, None, None])
    for r in range(dau, ws.max_row + 1):
        for c in ws[r]:
            c.border, c.alignment = vien, Alignment(wrap_text=True, vertical="center")
            if c.data_type == "f":      # tên hàng bắt đầu bằng "=" là chữ của khách, không phải công thức
                c.data_type = "s"
        ws[f"A{r}"].number_format = "@"
        if r > dau:
            ws.row_dimensions[r].height = 30
            ws[f"D{r}"].number_format = "@"         # không để Excel đổi "2x24+5" hay "3,5" thành thứ khác
    for o in (*ws[1], *ws[dau]):
        o.font = Font(bold=True)
    for cot, (_, rong) in zip("ABCDE", _COT_PHIEU):
        ws.column_dimensions[cot].width = rong
    ws.page_setup.paperSize, ws.page_setup.orientation = ws.PAPERSIZE_A4, "portrait"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.print_title_rows = f"{dau}:{dau}"
    ra = BytesIO()
    wb.save(ra)
    return ra.getvalue()


__all__ = ["KiemKe", "LechKho", "TEN_COT_DEM", "ke_ma", "khoa_ma", "load_kiem_ke_xlsx_bytes", "parse_bang_dem", "phieu_dem_xlsx", "so_voi_so_sach", "tu_cac_dong"]
