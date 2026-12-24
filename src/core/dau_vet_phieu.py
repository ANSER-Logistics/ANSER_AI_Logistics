"""
src/core/dau_vet_phieu.py — dấu vết của một lần ghi nhầm mã TRONG SỔ CHI TIẾT. Code thuần, không mô hình (R1).

NGHIỆP VỤ
---------
Tên hàng giống nhau chỉ nói cặp nào DỄ nhầm. Kho một ngành có hàng chục mã giống nhau ngang nhau, nên phải nhìn thêm vào từng phiếu:

  - giao A mà phiếu ghi B: sổ có một phiếu xuất B đúng bằng số lệch, và khách của phiếu đó trước giờ hay lấy A, không lấy B;
  - đơn ghi B, phiếu ghi B, mà kho lấy nhầm A ra giao: phiếu hoàn toàn bình thường, khách đúng là hay lấy B. Lúc này thói quen khách KHÔNG được trừ điểm;
  - nhận B mà phiếu ghi A: sổ có một phiếu nhập A đúng bằng số lệch, đơn giá giống giá của B hơn giá của A;
  - ngày tháng: từ ngày ghi nhầm trở đi, sổ của A lúc nào cũng phải còn dư ít nhất số lệch, còn sổ của B chỉ âm sau ngày đó;
  - B bị ghi thêm một phiếu không phải của mình nên sổ của B hay có lúc âm, trong khi mã khác trong cùng sổ thì không.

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
_HAI_PHIEU = 0.5            # hai phiếu cùng khách cộng lại mới đúng số lệch: có thể, nhưng hiếm hơn một phiếu; khách mua nhiều lần thì đôi nào cũng dễ trùng số hơn
_MUC_TIN = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 256.0, 1e6)     # khách (hoặc mã) phải có chừng này phiếu thì mới tin thói quen riêng; mức nào do CHÍNH SỔ ĐÓ quyết
_TRAN_THOI_QUEN = 60.0       # khách quen tới mấy cũng có lúc mua thứ khác: một phiếu lạ không được đè hết phần tên hàng
_DO_TAN_GIA = 0.05          # giá nhập của một mã trôi chừng này giữa các lần; có đủ phiếu thì đo từ chính sổ đó
_DO_TAN_TOI_THIEU = 0.02
_DU_PHIEU_GIA = 20
_TRAI_NGAY = 0.15           # sổ có lúc không đủ hàng cho giả thiết này: vẫn có thể, vì phiếu hay ghi muộn ngày, nhưng khó hơn nhiều
_TRAI_NGAY_IT_NHAT = 0.02
_TI_LE_NHAP = 0.5           # một phiếu nhập ghi nhầm so với một phiếu xuất ghi nhầm
_KHO_LAY_NHAM = 0.5         # chừng này lần lệch là phiếu ghi ĐÚNG mà kho lấy nhầm hàng, giao thứ khác thay: khi đó thói quen của khách không nói gì
_KHO_NHAN_NHAM = 0.3        # như trên cho phiếu nhập: phiếu ghi đúng, giá đúng, mà nhà cung cấp giao lộn hoặc kho xếp lộn
_TIN_THOI_QUEN_AM = 0.3     # sổ âm mà chưa đếm: phiếu nào của mã âm cũng có thể là phiếu sai, nên thói quen khách chỉ được góp chừng này
_NHAM_THI_AM = 0.4          # bị ghi thêm một phiếu không phải của mình thì sổ của mã đó hay tụt xuống âm
_TRAN_TUNG_AM = 50.0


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
        self._ban: Counter[tuple[str, str]] = Counter()
        self._nha_cung_cap: Counter[str] = Counter()
        self._ma_nhap: Counter[str] = Counter()
        for p in phieu:
            if p.xuat > _TOL:
                self._xuat[p.ma].append(p)
                self._ma[p.ma] += 1
                if p.doi_tuong:
                    self._lay[p.doi_tuong, p.ma] += 1
                    self._khach[p.doi_tuong] += 1
            elif p.nhap > _TOL:
                self._nhap[p.ma].append(p)
                self._ma_nhap[p.ma] += 1
                if p.doi_tuong:
                    self._ban[p.doi_tuong, p.ma] += 1
                    self._nha_cung_cap[p.doi_tuong] += 1
        self._duoi: dict[str, tuple[list[dt.date], list[float]]] = {}
        self._bat_dau_am: dict[str, dt.date] = {}
        self._thap: dict[str, float] = {khoa_ma(d.code): min(d.closing_qty, 0.0) for d in lines}
        for d in lines:
            if (ma := khoa_ma(d.code)) in khop:
                self._duoi[ma] = self._thap_nhat_ve_sau(ma, d.opening_qty)
                self._thap[ma] = min([self._thap[ma], *self._duoi[ma][1]])
        # Sổ hầu như không mã nào từng âm thì phiếu vào sổ đúng ngày, nên trái ngày gần như loại hẳn; sổ hay nhập muộn thì chỉ trừ điểm.
        self._trai_ngay = min(_TRAI_NGAY, max(_TRAI_NGAY_IT_NHAT, 0.5 * sum(1 for x in self._thap.values() if x < -_TOL) / max(len(self._thap), 1)))
        self._nen_am = (sum(1 for x in self._thap.values() if x < -_TOL) + 1) / (len(self._thap) + 10)
        self._tong = max(sum(self._ma.values()), 1)
        self._tong_nha_cung_cap = max(sum(self._nha_cung_cap.values()), 1)
        self._cung_khach: dict[str, list[list[Phieu]]] = {}           # các phiếu xuất của một mã, gom theo khách, chỉ khách có từ hai phiếu
        for ma, cua in self._xuat.items():
            theo: dict[str, list[Phieu]] = defaultdict(list)
            for p in cua:
                if p.doi_tuong:
                    theo[p.doi_tuong].append(p)
            self._cung_khach[ma] = [ds for ds in theo.values() if len(ds) > 1]
        self._so_ma = max(len(self._gia), 1)
        xuat = [p for ds in self._xuat.values() for p in ds]
        self._sl = Counter(round(p.xuat, 2) for p in xuat)
        self._sl_ma = Counter((p.ma, round(p.xuat, 2)) for p in xuat)
        # Có kho khách nào cũng mua đủ thứ, có kho mỗi khách chỉ lấy vài mã. Thử từng mức tin, lấy mức đoán đúng nhất phiếu này từ các phiếu còn lại.
        self._quen_khach = _muc_tin([(self._lay[p.doi_tuong, p.ma] - 1, self._khach[p.doi_tuong] - 1, self._nen_ma(p.ma, 1)) for p in xuat if p.doi_tuong])
        self._quen_sl = _muc_tin([(self._sl_ma[p.ma, round(p.xuat, 2)] - 1, self._ma[p.ma] - 1, self._nen_sl(p.xuat, 1)) for p in xuat])
        nhap = [p for ds in self._nhap.values() for p in ds if p.doi_tuong]
        self._quen_ban = _muc_tin([(self._ban[p.doi_tuong, p.ma] - 1, self._ma_nhap[p.ma] - 1, self._nha_cung_cap[p.doi_tuong] / len(nhap)) for p in nhap])
        lech_gia = sorted(abs(math.log(p.tien_nhap / p.nhap / goc)) for ds in self._nhap.values() for p in ds if p.tien_nhap and p.tien_nhap > 0 and (goc := self._gia.get(p.ma)))
        self._tan_gia = max(_DO_TAN_TOI_THIEU, 1.5 * lech_gia[len(lech_gia) // 2]) if len(lech_gia) >= _DU_PHIEU_GIA else _DO_TAN_GIA

    def so_tung_am(self, ma: str, sl: float) -> float:
        """
        Sổ của `ma` có lúc âm trong kỳ: hoặc phiếu xuất ghi nhầm vào nó, hoặc phiếu nhập vào sổ muộn. Kho nào nhập sổ muộn thì nhiều mã cùng âm, nên so với
        tỉ lệ mã từng âm của CHÍNH SỔ NÀY. Âm sâu hơn số lệch thì ghi nhầm chừng đó chưa giải thích được. Trả tỉ số khả dĩ của việc `ma` là mã bị ghi thêm.
        """
        nen = self._nen_am
        x = self._thap.get(khoa_ma(ma), 0.0)
        return min(_NHAM_THI_AM / nen, _TRAN_TUNG_AM) if -sl - _TOL <= x < -_TOL else (1 - _NHAM_THI_AM) / (1 - nen)

    def _nen_ma(self, ma: str, bot: int) -> float:
        return (self._ma[ma] - bot + 0.5) / (self._tong + 0.5 * self._so_ma)

    def _nen_sl(self, sl: float, bot: int) -> float:
        return (self._sl[round(sl, 2)] - bot + 0.5) / (self._tong + 0.5 * (len(self._sl) + 1))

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
        return (self._trai_ngay if ta is not None and ta < sl - _TOL else 1.0) * (
            self._trai_ngay if (tb is not None and tb + sl < -_TOL) or (p.ngay is not None and b in self._bat_dau_am and p.ngay > self._bat_dau_am[b]) else 1.0)

    def _hay_lay(self, khach: str, ma: str, bot: int) -> float:
        """Xác suất một dòng của khách này là mã này. `bot` = 1 khi bỏ chính phiếu đang xét ra."""
        nen = self._nen_ma(ma, bot)
        if not khach:
            return nen
        return (self._lay[khach, ma] - bot + self._quen_khach * nen) / (self._khach[khach] - bot + self._quen_khach)

    def _hop_so_luong(self, a: str, b: str, sl: float) -> float:
        """Số lượng này có quen với mã `a` hơn mã `b` không ("lần nào cũng lấy 12")."""
        def quen(ma: str, bot: int) -> float:
            return (self._sl_ma[ma, round(sl, 2)] - bot + self._quen_sl * self._nen_sl(sl, 1)) / (self._ma[ma] - bot + self._quen_sl)
        return quen(a, 0) / quen(b, 1)

    def _xuat_nham(self, p: "Phieu", a: str, b: str, *, biet_so: bool = True, cung: int = 1) -> float:
        """`biet_so` = False: chỉ biết lệch ÍT NHẤT chừng này nên phiếu nào của `b` cũng có thể là phiếu sai. Thói quen khách khi đó là trung bình của nhiều phiếu không liên quan, nên chỉ góp một phần.
        `cung` = số phiếu của khách này đang bị nghi là sai, tính cả phiếu này: phiếu đang nghi không được làm chứng rằng khách quen lấy `b`."""
        if not biet_so:
            # So với mức bán chung của hai mã, để mã bán chạy không tự nhiên được điểm.
            r = self._hay_lay(p.doi_tuong, a, 0) / self._hay_lay(p.doi_tuong, b, 1) / (self._nen_ma(a, 0) / self._nen_ma(b, 1))
            return (1 - _TIN_THOI_QUEN_AM + _TIN_THOI_QUEN_AM * min(r, _TRAN_THOI_QUEN)) * self._hop_ngay(p, a, b)
        return (_KHO_LAY_NHAM + (1 - _KHO_LAY_NHAM) * min(self._hay_lay(p.doi_tuong, a, 0) / self._hay_lay(p.doi_tuong, b, cung) * self._hop_so_luong(a, b, p.xuat), _TRAN_THOI_QUEN)) * self._hop_ngay(p, a, b)

    def _hay_ban(self, p: "Phieu", ma: str, bot: int) -> float:
        """Nhà cung cấp của phiếu này trước giờ có bán mã `ma` không."""
        nen = self._nha_cung_cap[p.doi_tuong] / self._tong_nha_cung_cap
        return (self._ban[p.doi_tuong, ma] - bot + self._quen_ban * nen) / (self._ma_nhap[ma] - bot + self._quen_ban)

    def _nhap_nham(self, p: "Phieu", a: str, b: str) -> float:
        return _KHO_NHAN_NHAM * _TI_LE_NHAP * self._hop_ngay(p, a, b) + (1 - _KHO_NHAN_NHAM) * self._gia_nham(p, a, b) * (min(self._hay_ban(p, b, 0) / self._hay_ban(p, a, 1), _TRAN_THOI_QUEN) if p.doi_tuong else 1.0)

    def _gia_nham(self, p: "Phieu", a: str, b: str) -> float:
        ga, gb = self._gia.get(a), self._gia.get(b)
        if not p.tien_nhap or not ga or not gb:
            return _TI_LE_NHAP * self._hop_ngay(p, a, b)
        g = p.tien_nhap / p.nhap
        xa = lambda goc: min(abs(math.log(g / goc)) / self._tan_gia, 3.0)      # noqa: E731
        return _TI_LE_NHAP * self._hop_ngay(p, a, b) * math.exp((xa(ga) ** 2 - xa(gb) ** 2) / 2)

    def so_quen(self, a: str, b: str, sl: float) -> float:
        """
        Bao nhiêu phần phiếu xuất của `a` và của `b` ghi đúng số `sl`, lấy bên thấp hơn. Cả hai mã đều hay bán chẵn 10 gói thì quên một phiếu của mã này
        và ghi trùng một phiếu của mã kia cũng ra đúng 10 với 10, y như ghi nhầm.
        """
        phan = [sum(1 for p in ds if abs(p.xuat - sl) <= _TOL) / len(ds) if ds else 0.0 for ds in (self._xuat.get(khoa_ma(m), []) for m in (a, b))]
        return min(phan)

    def ti_so(self, a: str, b: str, sl: float, *, it_nhat: bool = False) -> Optional[float]:
        """
        Sổ còn thừa `a`, còn thiếu `b`, lệch `sl` (hoặc ít nhất `sl` khi suy từ tồn âm). Trả tỉ số khả dĩ, None khi sổ chi tiết không đủ để nói.
        """
        a, b = khoa_ma(a), khoa_ma(b)
        if a not in self._khop or b not in self._khop:
            return None
        if sl < 0 and not it_nhat:
            return _NEN                  # không phiếu nào có số âm: chỉ còn mức nền
        hop = (lambda q: q >= sl - _TOL) if it_nhat else (lambda q: abs(q - sl) <= _TOL)
        diem = _NEN
        diem += sum(self._xuat_nham(p, a, b, biet_so=not it_nhat) for p in self._xuat.get(b, []) if hop(p.xuat))
        diem += sum(self._nhap_nham(p, a, b) for p in self._nhap.get(a, []) if hop(p.nhap))
        if not it_nhat:
            for cua in self._cung_khach.get(b, []):
                ds = [p for p in cua if p.xuat < sl]
                if len(ds) < 2:
                    continue
                doi = [(p, k) for i, p in enumerate(ds) for k in ds[i + 1:] if abs(p.xuat + k.xuat - sl) <= _TOL]
                diem += _HAI_PHIEU / len(ds) * sum((self._xuat_nham(p, a, b, cung=2) * self._xuat_nham(k, a, b, cung=2)) ** 0.5 for p, k in doi)
        return diem


def _muc_tin(ds: list[tuple[int, int, float]]) -> float:
    """Mức tin làm cho các phiếu dễ xảy ra nhất. `ds`: (số lần trùng ở phiếu khác, số phiếu khác, xác suất nền)."""
    return max(_MUC_TIN, key=lambda k: sum(math.log((n + k * nen) / (tong + k)) for n, tong, nen in ds))


__all__ = ["DauVet"]
