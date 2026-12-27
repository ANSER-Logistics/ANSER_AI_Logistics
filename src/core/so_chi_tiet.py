"""
src/core/so_chi_tiet.py — đọc SỔ CHI TIẾT vật tư hàng hoá và chỉ ra phiếu nên mở trước. Code thuần, không mô hình (R1).

Bảng nhập xuất tồn chỉ nói mã nào lệch bao nhiêu. Người sửa sổ thì cần biết mở phiếu nào, ngày nào. Sổ chi tiết có từng phiếu, nên khi đã biết
"NX10 thừa 12, NX08 thiếu 12" thì phiếu xuất NX10 đúng 12 chai là chỗ đáng mở đầu tiên.

LUẬT: ĐÂY LÀ THỨ TỰ MỞ PHIẾU, KHÔNG PHẢI KẾT LUẬN PHIẾU SAI
    Số lượng trùng có thể là tình cờ. Có nhiều phiếu cùng số lượng thì nói đủ có mấy phiếu, không phiếu nào khớp thì nói không có.

Cột tối thiểu: mã hàng, số chứng từ, số lượng nhập, số lượng xuất. Tiêu đề một tầng ("Số lượng nhập") hoặc hai tầng ("Nhập" / "Số lượng").
Mã hàng nằm ở cột riêng, hoặc ở dòng nhóm "Mã hàng: NX08" phía trên các phiếu. R2: đọc trong bộ nhớ, không ghi đĩa, không gọi mạng.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Iterable, Optional

from src.core.dau_vet_phieu import DauVet
from src.core.doc_xlsx import doc_dong_xlsx_bytes
from src.core.inventory import InventoryLine
from src.core.inventory_import import _DONG_CONG_RE, parse_vn_number
from src.core.kiem_ke import _ma, khoa_ma
from src.core.utils import bo_dau
from src.core.viec_can_hoi import gia_phieu_la

_TOL = 0.01
_SO_DONG_TIM_TIEU_DE = 15
_TRAN_DONG = 60_000
_TOI_DA_PHIEU = 3
_LECH_GIA = 1.5          # đơn giá phiếu nhập lệch từ chừng này lần so với giá đầu kỳ thì mới coi là phiếu lạ
_NHOM_MA = re.compile(r"^\s*(?:mã hàng|mã vật tư|mã vthh|mã)\s*:\s*(\S+)", re.IGNORECASE)


@dataclass(frozen=True)
class Phieu:
    ma: str                      # khoá mã, đã bỏ khoảng trắng và viết hoa
    so: str
    ngay: Optional[dt.date]
    nhap: float
    xuat: float
    doi_tuong: str = ""
    tien_nhap: Optional[float] = None
    thu_tu: int = 0


@dataclass
class SoChiTiet:
    phieu: list[Phieu] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.phieu)


def _chu(row: list[Any], i: Optional[int]) -> str:
    return "" if i is None or i >= len(row) or row[i] is None else str(row[i]).strip()


def _ngay(o: Any) -> Optional[dt.date]:
    if isinstance(o, dt.datetime):
        return o.date()
    if isinstance(o, dt.date):
        return o
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", str(o or ""))
    try:
        return dt.date(int(m[3]), int(m[2]), int(m[1])) if m else None
    except ValueError:
        return None


def _cot(rows: list[list[Any]], i: int) -> dict[str, int]:
    """Tên cột của tiêu đề bắt đầu ở dòng i, đã ghép tầng dưới nếu có."""
    tren = [bo_dau(c).strip() for c in rows[i]]
    duoi = [bo_dau(c).strip() for c in rows[i + 1]] if i + 1 < len(rows) else []
    hai_tang = any(re.fullmatch(r"(so luong|sl)\b.*", c) for c in duoi) and not any("so luong" in c for c in tren)
    ra: dict[str, int] = {}
    nhom = ""
    for j in range(max(len(tren), len(duoi) if hai_tang else 0)):
        t = tren[j] if j < len(tren) else ""
        d = duoi[j] if hai_tang and j < len(duoi) else ""
        nhom = t or (nhom if d else "")
        ten = f"{nhom} {d}".strip() if hai_tang else t
        if not ten or "dvc" in ten or "dv chinh" in ten:
            continue
        la_sl, la_tien = bool(re.search(r"\b(so luong|sl)\b", ten)), bool(re.search(r"\b(gia tri|thanh tien|tien)\b", ten))
        khoa = (
            "nhap" if la_sl and re.search(r"\bnhap\b", ten) else "xuat" if la_sl and re.search(r"\bxuat\b", ten)
            else "tien_nhap" if la_tien and re.search(r"\bnhap\b", ten)
            else "so" if re.search(r"^(so chung tu|so ct|so phieu)\b", ten)
            else "ngay" if re.search(r"^ngay (hach toan|chung tu|ct)\b", ten) else "ma" if re.search(r"^(ma hang|ma vat tu|ma vthh|ma sp|ma san pham)\b", ten)
            else "doi_tuong" if re.search(r"^(ten doi tuong|khach hang|doi tuong)\b", ten) else "")
        if khoa:
            ra.setdefault(khoa, j)
    ra["_dau"] = i + (2 if hai_tang else 1)
    return ra


def parse_so_chi_tiet(rows: list[list[Any]]) -> SoChiTiet:
    kq = SoChiTiet()
    cot = next((c for i in range(min(len(rows), _SO_DONG_TIM_TIEU_DE)) if {"so", "nhap", "xuat"} <= set(c := _cot(rows, i))), None)
    if cot is None:
        kq.warnings.append("không thấy đủ cột số chứng từ, số lượng nhập, số lượng xuất.")
        return kq
    dang = ""
    for n, r in enumerate(rows[cot["_dau"]:]):
        dau = next((str(c) for c in r if c not in (None, "")), "")
        if m := _NHOM_MA.match(dau):
            dang = khoa_ma(m[1])
            continue
        so = _chu(r, cot["so"])
        if "ma" in cot and (o := _ma(r[cot["ma"]] if cot["ma"] < len(r) else None)) and not _DONG_CONG_RE.match(bo_dau(o)):
            dang = khoa_ma(o)
        nhap, xuat = (parse_vn_number(r[cot[k]]) if cot[k] < len(r) else None for k in ("nhap", "xuat"))
        if not so or not dang or not (nhap or xuat):          # dòng số dư đầu kỳ, dòng cộng, dòng trống: không phải phiếu
            continue
        i_tien = cot.get("tien_nhap")
        kq.phieu.append(Phieu(dang, so, _ngay(r[cot["ngay"]]) if "ngay" in cot and cot["ngay"] < len(r) else None, nhap or 0.0, xuat or 0.0, _chu(r, cot.get("doi_tuong")),
                              parse_vn_number(r[i_tien]) if i_tien is not None and i_tien < len(r) else None, n))
    if not kq.phieu:
        kq.warnings.append("có tiêu đề nhưng không đọc được phiếu nào.")
    return kq


def load_so_chi_tiet_xlsx_bytes(data: bytes, sheet: Optional[str] = None) -> SoChiTiet:
    rows = doc_dong_xlsx_bytes(data, sheet, max_rows=_TRAN_DONG)
    kq = parse_so_chi_tiet(rows)
    if len(rows) >= _TRAN_DONG:
        kq.warnings.append(f"tệp dài hơn {_TRAN_DONG} dòng, phần sau chưa đọc: xuất riêng các mã cần xem.")
    return kq


def khop_bang_tong(phieu: Iterable[Phieu], lines: Iterable[InventoryLine]) -> set[str]:
    """Mã nào cộng phiếu ra ĐÚNG số nhập và số xuất trên bảng tổng hợp. Mã không khớp thì sổ chi tiết thiếu phiếu hoặc khác kỳ, không được chỉ phiếu cho mã đó."""
    nhap: dict[str, float] = defaultdict(float)
    xuat: dict[str, float] = defaultdict(float)
    for p in phieu:
        nhap[p.ma] += p.nhap
        xuat[p.ma] += p.xuat
    tong: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for d in lines:
        tong[khoa_ma(d.code)][0] += d.in_qty
        tong[khoa_ma(d.code)][1] += d.out_qty
    return {m for m, (n, x) in tong.items() if abs(nhap[m] - n) <= _TOL and abs(xuat[m] - x) <= _TOL}


def phieu_nhap_theo_ma(so: SoChiTiet, lines: Iterable[InventoryLine]) -> dict[str, list[tuple[float, float]]]:
    """Mã trên bảng tổng hợp -> các phiếu nhập (số lượng, tiền). Chỉ lấy mã mà sổ chi tiết cộng lại đúng bằng bảng tổng hợp."""
    ds = list(lines)
    khop = khop_bang_tong(so.phieu, ds)
    ra: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for p in so.phieu:
        if p.ma in khop and p.nhap > _TOL and p.tien_nhap:
            ra[p.ma].append((p.nhap, p.tien_nhap))
    return {d.code: ra[khoa_ma(d.code)] for d in ds if khoa_ma(d.code) in ra}


def dau_vet_phieu(so: SoChiTiet, lines: Iterable[InventoryLine]) -> DauVet:
    ds = list(lines)
    return DauVet(so.phieu, ds, khop_bang_tong(so.phieu, ds))


def _so(x: float) -> str:
    return f"{abs(x):,.2f}".rstrip("0").rstrip(".").replace(",", "§").replace(".", ",").replace("§", ".")


def _ta(p: Phieu, dvt: str, viec: str) -> str:
    return f"{p.so}{f' ngày {p.ngay:%d/%m/%Y}' if p.ngay else ''} ({viec} {_so(p.nhap or p.xuat)} {dvt}".rstrip() + (f", {p.doi_tuong}" if p.doi_tuong else "") + ")"


def _phieu_cap(phieu: list[Phieu], a: str, b: str, sl: float, ten: dict[str, InventoryLine]) -> str:
    """
    Sổ ghi thừa `a`, ghi thiếu `b` đúng `sl`. Vậy hoặc giao a mà phiếu xuất ghi b, hoặc nhận b mà phiếu nhập ghi a: chỉ hai loại phiếu đó mới sinh ra đúng dấu lệch này.
    """
    ung = [p for p in phieu if (p.ma == b and p.xuat > _TOL) or (p.ma == a and p.nhap > _TOL)]
    # Khách trước giờ chỉ lấy a, bỗng một lần lấy b: đáng ngờ hơn khách vẫn hay lấy b.
    lay = Counter((p.doi_tuong, p.ma) for p in phieu if p.xuat > _TOL and p.doi_tuong)

    def la(p: Phieu) -> int:
        return lay[(p.doi_tuong, a)] - lay[(p.doi_tuong, b)] if p.ma == b and p.doi_tuong else 0

    dung = sorted((p for p in ung if abs((p.xuat if p.ma == b else p.nhap) - sl) <= _TOL), key=lambda p: (-la(p), p.ma != b, -p.thu_tu))

    def ta(p: Phieu) -> str:
        ma = b if p.ma == b else a
        return _ta(p, ten[ma].unit if ma in ten else "", f"{'xuất' if p.ma == b else 'nhập'} {ten[ma].code if ma in ten else ma}")

    if dung:
        dau = "Phiếu có số lượng đúng bằng số lệch, có thể chỉ là trùng số: " + "; ".join(ta(p) for p in dung[:_TOI_DA_PHIEU])
        return dau + (f"; còn {len(dung) - _TOI_DA_PHIEU} phiếu nữa cùng số lượng" if len(dung) > _TOI_DA_PHIEU else "") + "."
    cap = [(p, q) for p, q in combinations([p for p in ung if p.ma == b and p.xuat < sl], 2) if abs(p.xuat + q.xuat - sl) <= _TOL and p.doi_tuong and p.doi_tuong == q.doi_tuong]
    if cap:
        cap.sort(key=lambda x: -la(x[0]))
        return "Hai phiếu cùng khách cộng lại đúng bằng số lệch, có thể chỉ là trùng số: " + " và ".join(ta(p) for p in cap[0]) + (f"; còn {len(cap) - 1} cặp phiếu nữa cũng vậy." if len(cap) > 1 else ".")
    return f"Không phiếu nào có số lượng đúng bằng số lệch trong {len(ung)} phiếu xuất {ten[b].code if b in ten else b} và phiếu nhập {ten[a].code if a in ten else a}: có thể nhầm nhiều lần nhỏ, phải dò lần lượt." if ung else ""


def _phieu_gia(phieu: list[Phieu], d: InventoryLine) -> str:
    """Có giá đầu kỳ thì so với giá đó; mã mới thì so các phiếu nhập với nhau."""
    dau, nhap = d.opening_unit(), [p for p in phieu if p.ma == khoa_ma(d.code) and p.nhap > _TOL and p.tien_nhap]
    if dau:
        la, so_voi = [p for p in nhap if not 1 / _LECH_GIA < (p.tien_nhap or 0) / p.nhap / dau < _LECH_GIA], "giá đầu kỳ"
    else:
        la, so_voi = [nhap[i] for i, _ in gia_phieu_la([(p.nhap, p.tien_nhap or 0) for p in nhap], None)], "các phiếu khác"
    return f"Phiếu nhập có đơn giá khác hẳn {so_voi}: " + "; ".join(_ta(p, d.unit, "nhập") for p in la[:_TOI_DA_PHIEU]) + (f"; còn {len(la) - _TOI_DA_PHIEU} phiếu nữa" if len(la) > _TOI_DA_PHIEU else "") + "." if la else ""


def _phieu_gia_nhieu_ma(phieu: list[Phieu], ds: list[InventoryLine]) -> str:
    la = []
    for d in ds:
        nhap = [p for p in phieu if p.ma == khoa_ma(d.code) and p.nhap > _TOL and p.tien_nhap]
        la += [f"{d.code}: {_ta(nhap[i], d.unit, 'nhập')}" for i, _ in gia_phieu_la([(p.nhap, p.tien_nhap or 0) for p in nhap], d.opening_unit())]
    return "Phiếu nhập cần xem: " + "; ".join(la[:5]) + (f"; còn {len(la) - 5} phiếu nữa" if len(la) > 5 else "") + "." if la else ""


@dataclass(frozen=True)
class DotAm:
    """Một quãng sổ âm liền nhau của một mã."""

    dau: Phieu                       # phiếu làm sổ xuống dưới 0
    ngay_het: Optional[dt.date]      # ngày sổ hết âm; None là âm tới cuối kỳ
    sau_nhat: float
    ngay_sau_nhat: Optional[dt.date]


def dot_am(phieu: Iterable[Phieu], d: InventoryLine) -> list[DotAm]:
    """Cộng dồn sổ chi tiết theo ngày. Cùng ngày thì tính phiếu nhập trước, để không báo âm oan vì thứ tự ghi trong ngày."""
    ma = khoa_ma(d.code)
    cua = [p for p in phieu if p.ma == ma]
    if any(p.ngay is None for p in cua):
        return []
    ra: list[DotAm] = []
    ton, dau, sau, ngay_sau = d.opening_qty, None, 0.0, None
    for p in sorted(cua, key=lambda p: (p.ngay or dt.date.min, -p.nhap, p.thu_tu)):
        ton += p.nhap - p.xuat
        if ton < -_TOL:
            dau = dau or p
            if ton < sau - _TOL:
                sau, ngay_sau = ton, p.ngay
        elif dau is not None:
            ra.append(DotAm(dau, p.ngay, sau, ngay_sau))
            dau, sau, ngay_sau = None, 0.0, None
    if dau is not None:
        ra.append(DotAm(dau, None, sau, ngay_sau))
    return ra


def am_giua_ky(so: SoChiTiet, lines: Iterable[InventoryLine]) -> list[tuple[InventoryLine, list[DotAm]]]:
    """Mã có lúc âm trong kỳ dù cuối kỳ không âm. Bảng tổng hợp không thấy được chỗ này; thường là phiếu nhập ghi ngày muộn hơn phiếu xuất."""
    ds = list(lines)
    khop = khop_bang_tong(so.phieu, ds)
    theo_ma: dict[str, list[Phieu]] = defaultdict(list)          # tách một lần; mỗi mã mà duyệt cả sổ thì kho 5.000 mã mất vài phút
    for p in so.phieu:
        theo_ma[p.ma].append(p)
    ra = [(d, dot) for d in ds if d.closing_qty >= -_TOL and khoa_ma(d.code) in khop and (dot := dot_am(theo_ma.get(khoa_ma(d.code), []), d))]
    return sorted(ra, key=lambda x: (min(o.sau_nhat for o in x[1]), x[0].code))


def _phieu_am(phieu: list[Phieu], d: InventoryLine) -> str:
    """Đợt âm kéo tới cuối kỳ là đợt phải giải thích. Đợt âm trước đó đã hết thì kể riêng, vì thường chỉ là ghi phiếu nhập muộn ngày."""
    dot = dot_am(phieu, d)
    if not dot or dot[-1].ngay_het is not None:
        return ""
    cuoi, truoc = dot[-1], dot[:-1]
    cau = f"Lần âm kéo tới cuối kỳ bắt đầu từ phiếu {_ta(cuoi.dau, d.unit, 'xuất')}"
    if cuoi.ngay_sau_nhat and cuoi.ngay_sau_nhat != cuoi.dau.ngay:
        cau += f", âm nhiều nhất {_so(cuoi.sau_nhat)} {d.unit}".rstrip() + f" ngày {cuoi.ngay_sau_nhat:%d/%m/%Y}"
    cau += ". Phiếu nhập còn thiếu có thể ở bất cứ ngày nào trước đó."
    if truoc:
        cau += f" Trước đó sổ cũng âm từ {truoc[0].dau.ngay:%d/%m/%Y} rồi hết âm ngày {truoc[0].ngay_het:%d/%m/%Y}" + (f", và {len(truoc) - 1} lần nữa" if len(truoc) > 1 else "") + ": thường do phiếu nhập ghi muộn ngày."
    return cau


def _bo_ten(cau: str, ten: list[str]) -> str:
    """Bản để nhắn đi: số phiếu và ngày là đủ để kế toán mở, tên khách không cần đi qua tin nhắn."""
    for t in ten:
        cau = cau.replace(f", {t})", ")")
    return cau


def gan_phieu(viec: list[dict[str, Any]], so: SoChiTiet, lines: list[InventoryLine]) -> list[str]:
    """Ghi vào mỗi việc khoá `phieu`: phiếu nên mở trước. Trả các mã có trong sổ chi tiết mà cộng lại không khớp bảng tổng hợp."""
    dong = {khoa_ma(d.code): d for d in lines}
    khop = khop_bang_tong(so.phieu, lines)
    co = {p.ma for p in so.phieu}
    ten_dt = sorted({p.doi_tuong for p in so.phieu if p.doi_tuong}, key=len, reverse=True)
    for v in viec:
        ma = [khoa_ma(m) for m in v["ma"]]
        cau = ""
        cap = (v["cap_ma"] or [None])[0]
        if v.get("ca_nhom") and set(ma) & co:
            cau = "Nhiều mã lẫn nhau cùng lúc nên không chỉ được phiếu nào mở trước: xem phiếu xuất của các mã đang thừa."
        elif v["loai"] == "nham_ma" and cap and cap.get("so_luong"):
            a, b = khoa_ma(str(cap["so_ghi_thua"])), khoa_ma(str(cap["so_ghi_thieu"]))
            if {a, b} <= khop and co & {a, b}:
                cau = _phieu_cap(so.phieu, a, b, float(cap["so_luong"]), dong)
        elif v["loai"] in ("sai_don_vi", "don_gia_la") and len(ma) == 1 and ma[0] in khop & co:
            cau = _phieu_gia(so.phieu, dong[ma[0]])
        elif v["loai"] == "gia_phieu_la":
            cau = _phieu_gia_nhieu_ma(so.phieu, [dong[m] for m in ma if m in dong and m in khop])
        elif v["loai"] == "ton_am" and ma and ma[0] in khop & co:
            cau = _phieu_am(so.phieu, dong[ma[0]])
        v["phieu"] = cau
        v["phieu_nhan"] = _bo_ten(cau, ten_dt)
    return sorted(dong[m].code for m in co if m in dong and m not in khop)


__all__ = ["DotAm", "Phieu", "SoChiTiet", "am_giua_ky", "dau_vet_phieu", "dot_am", "gan_phieu", "khop_bang_tong", "load_so_chi_tiet_xlsx_bytes", "parse_so_chi_tiet", "phieu_nhap_theo_ma"]
