"""
src/core/dau_vet_phieu.py — dấu vết của một lần ghi nhầm mã TRONG SỔ CHI TIẾT. Code thuần, không mô hình (R1).

NGHIỆP VỤ
---------
Tên hàng giống nhau chỉ nói cặp nào DỄ nhầm. Kho một ngành có hàng chục mã giống nhau ngang nhau, nên phải nhìn thêm vào từng phiếu:

  - giao A mà phiếu ghi B: sổ có một phiếu xuất B đúng bằng số lệch, và khách của phiếu đó trước giờ hay lấy A, không lấy B;
  - nhận B mà phiếu ghi A: sổ có một phiếu nhập A đúng bằng số lệch, đơn giá giống giá của B hơn giá của A;
  - ngày tháng: từ ngày ghi nhầm trở đi, sổ của A lúc nào cũng phải còn dư ít nhất số lệch, còn sổ của B chỉ âm sau ngày đó.

Điểm ở đây là tỉ số khả dĩ: phiếu này hợp với "ghi nhầm" hơn "ghi đúng" bao nhiêu lần. Nó chỉ dùng để XẾP THỨ TỰ mã nào nên đếm, nên hỏi trước.

GIỚI HẠN
    Không phiếu nào khớp số không có nghĩa là không nhầm: có khi nhầm nhiều lần nhỏ. Khi đó điểm về mức nền và thứ tự quay lại theo tên hàng.
    Chỉ dùng phiếu của các mã mà sổ chi tiết cộng lại đúng bằng bảng tổng hợp.
"""

from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_right
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Iterable, Optional

from src.core.inventory import InventoryLine
from src.core.kiem_ke import khoa_ma

if TYPE_CHECKING:
    from src.core.so_chi_tiet import Phieu

_TOL = 0.01
_NEN = 0.02                 # nhầm nhiều lần nhỏ, hoặc sổ thiếu phiếu: không thấy phiếu khớp vẫn còn chừng này khả năng
_HAI_PHIEU = 0.15           # hai phiếu cùng khách cộng lại mới đúng số lệch: có thể, nhưng hiếm hơn một phiếu
_QUEN = 8.0                 # khách lạ thì coi như mua theo mặt bằng chung của cả kho; chừng này lần mua thì mới tin thói quen riêng
_TRAN_THOI_QUEN = 60.0       # khách quen tới mấy cũng có lúc mua thứ khác: một phiếu lạ không được đè hết phần tên hàng
_DO_TAN_GIA = 0.05
_TRAI_NGAY = 0.15           # sổ có lúc không đủ hàng cho giả thiết này: vẫn có thể, vì phiếu hay ghi muộn ngày, nhưng khó hơn nhiều
_TI_LE_NHAP = 0.5           # một phiếu nhập ghi nhầm so với một phiếu xuất ghi nhầm


class DauVet:
    """Chỉ mục phiếu của một kỳ. Dựng một lần, hỏi nhiều cặp."""

    def __init__(self, phieu: Iterable["Phieu"], lines: Iterable[InventoryLine], khop: set[str]) -> None:
        lines = list(lines)
        self._gia = {khoa_ma(d.code): d.opening_unit() or d.in_unit() for d in lines}
        self._khop = khop
        self._xuat: dict[str, list[Phieu]] = defaultdict(list)
        self._nhap: dict[str, list[Phieu]] = defaultdict(list)
        self._lay: Counter[tuple[str, str]] = Counter()
        self._khach: Counter[str] = Counter()
        self._ma: Counter[str] = Counter()
        for p in phieu:
            if p.xuat > _TOL:
                self._xuat[p.ma].append(p)
                self._ma[p.ma] += 1
                if p.doi_tuong:
                    self._lay[p.doi_tuong, p.ma] += 1
                    self._khach[p.doi_tuong] += 1
            elif p.nhap > _TOL:
                self._nhap[p.ma].append(p)
        self._duoi: dict[str, tuple[list[dt.date], list[float]]] = {}
        self._bat_dau_am: dict[str, dt.date] = {}
        for d in lines:
            if (ma := khoa_ma(d.code)) in khop:
                self._duoi[ma] = self._thap_nhat_ve_sau(ma, d.opening_qty)
        self._tong = max(sum(self._ma.values()), 1)
        self._so_ma = max(len(self._gia), 1)

    def _thap_nhat_ve_sau(self, ma: str, dau: float) -> tuple[list[dt.date], list[float]]:
        """Từng ngày có phiếu, và mức tồn sổ thấp nhất kể từ cuối ngày đó tới hết kỳ. Có phiếu thiếu ngày thì không nói gì về mã này."""
        ds = [*self._xuat.get(ma, []), *self._nhap.get(ma, [])]
        if any(p.ngay is None for p in ds):
            return [], []
        doi: dict[dt.date, float] = defaultdict(float)
        for p in ds:
            if p.ngay is not None:
                doi[p.ngay] += p.nhap - p.xuat
        ngay = sorted(doi)
        ton = [dau := dau + doi[n] for n in ngay]
        if (am := next((n for n, t in zip(ngay, ton) if t < -_TOL), None)) is not None:
            self._bat_dau_am[ma] = am
        for i in range(len(ton) - 2, -1, -1):
            ton[i] = min(ton[i], ton[i + 1])
        return ngay, ton

    def _thap_nhat_tu(self, ma: str, ngay: Optional[dt.date]) -> Optional[float]:
        cac_ngay, thap = self._duoi.get(ma, ([], []))
        if ngay is None or not cac_ngay:
            return None
        return thap[max(bisect_right(cac_ngay, ngay) - 1, 0)]

    def _hop_ngay(self, p: "Phieu", a: str, b: str) -> float:
        """Kho không bán được thứ mình không có: trừ lại số lệch từ ngày đó thì A không được âm, cộng lại cho B thì B không được còn âm."""
        sl, ta, tb = p.xuat or p.nhap, self._thap_nhat_tu(a, p.ngay), self._thap_nhat_tu(b, p.ngay)
        return (_TRAI_NGAY if ta is not None and ta < sl - _TOL else 1.0) * (
            _TRAI_NGAY if (tb is not None and tb + sl < -_TOL) or (p.ngay is not None and b in self._bat_dau_am and p.ngay > self._bat_dau_am[b]) else 1.0)

    def _hay_lay(self, khach: str, ma: str, bot: int) -> float:
        """Xác suất một dòng của khách này là mã này. `bot` = 1 khi bỏ chính phiếu đang xét ra."""
        nen = (self._ma[ma] - bot + 0.5) / (self._tong + 0.5 * self._so_ma)
        if not khach:
            return nen
        return (self._lay[khach, ma] - bot + _QUEN * nen) / (self._khach[khach] - bot + _QUEN)

    def _hop_so_luong(self, a: str, b: str, sl: float) -> float:
        """Số lượng này có quen với mã `a` hơn mã `b` không ("lần nào cũng lấy 12")."""
        def quen(ma: str, bot: int) -> float:
            ds = self._xuat.get(ma, [])
            return (sum(1 for p in ds if abs(p.xuat - sl) <= _TOL) - bot + 1.0) / (len(ds) - bot + 10.0)
        return quen(a, 0) / quen(b, 1)

    def _xuat_nham(self, p: "Phieu", a: str, b: str) -> float:
        return min(self._hay_lay(p.doi_tuong, a, 0) / self._hay_lay(p.doi_tuong, b, 1) * self._hop_so_luong(a, b, p.xuat), _TRAN_THOI_QUEN) * self._hop_ngay(p, a, b)

    def _nhap_nham(self, p: "Phieu", a: str, b: str) -> float:
        ga, gb = self._gia.get(a), self._gia.get(b)
        if not p.tien_nhap or not ga or not gb:
            return _TI_LE_NHAP * self._hop_ngay(p, a, b)
        g = p.tien_nhap / p.nhap
        xa = lambda goc: min(abs(math.log(g / goc)) / _DO_TAN_GIA, 3.0)      # noqa: E731
        return _TI_LE_NHAP * self._hop_ngay(p, a, b) * math.exp((xa(ga) ** 2 - xa(gb) ** 2) / 2)

    def ti_so(self, a: str, b: str, sl: float, *, it_nhat: bool = False) -> Optional[float]:
        """
        Sổ còn thừa `a`, còn thiếu `b`, lệch `sl` (hoặc ít nhất `sl` khi suy từ tồn âm). Trả tỉ số khả dĩ, None khi sổ chi tiết không đủ để nói.
        """
        a, b = khoa_ma(a), khoa_ma(b)
        if a not in self._khop or b not in self._khop:
            return None
        hop = (lambda q: q >= sl - _TOL) if it_nhat else (lambda q: abs(q - sl) <= _TOL)
        diem = _NEN
        diem += sum(self._xuat_nham(p, a, b) for p in self._xuat.get(b, []) if hop(p.xuat))
        diem += sum(self._nhap_nham(p, a, b) for p in self._nhap.get(a, []) if hop(p.nhap))
        if not it_nhat:
            theo: dict[str, list[Phieu]] = defaultdict(list)
            for p in self._xuat.get(b, []):
                if p.doi_tuong and p.xuat < sl:
                    theo[p.doi_tuong].append(p)
            for ds in theo.values():
                for i, p in enumerate(ds):
                    diem += _HAI_PHIEU * max(((self._xuat_nham(p, a, b) * self._xuat_nham(k, a, b)) ** 0.5 for k in ds[i + 1:] if abs(p.xuat + k.xuat - sl) <= _TOL), default=0.0)
        return diem


__all__ = ["DauVet"]
