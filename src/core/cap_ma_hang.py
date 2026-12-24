"""
src/core/cap_ma_hang.py — chỉ ra CẶP MÃ HÀNG nghi bị ghi nhầm cho nhau. Code thuần, không mô hình (R1).

NGHIỆP VỤ
---------
Người bán nhắn "xuất 12 chai 4T", kho đưa chai 0,8L, sổ lại trừ chai 1L. Sổ vẫn cân đối về cộng trừ, không phép kiểm số học nào kêu. Dấu vết chỉ có ở hai chỗ:

  - một mã bị ÂM trong khi mã anh em còn dư: đọc được từ chính bảng nhập xuất tồn;
  - có bảng đếm kho: mã này thiếu đúng bằng mã kia thừa.

GỌI TÊN
    `so_ghi_thua`   sổ còn NHIỀU hơn thực tế (hàng đã đi mà sổ không trừ)
    `so_ghi_thieu`  sổ còn ÍT hơn thực tế, kể cả âm
Hai tên này không nói lỗi nằm ở phiếu nhập hay phiếu xuất, vì bảng tổng hợp không cho biết điều đó.

GIỚI HẠN
    Đây là CÂU HỎI để người mở phiếu xem, không phải kết luận. Hai số bằng nhau vẫn có thể là trùng hợp. Nơi gọi phải nói rõ như vậy.
"""

from __future__ import annotations

import math
import re
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from itertools import zip_longest
from statistics import median
from typing import Iterable, Mapping, Optional, Sequence

from src.core.dau_vet_phieu import DauVet
from src.core.inventory import InventoryLine
from src.core.utils import bo_dau

_QTY_TOL = 0.01
# Dưới mức này hai tên hàng coi như không liên quan. Chọn trên danh mục hư cấu nhiều ngành (tests/unit/core/test_cap_ma_hang.py).
NGUONG_GIONG = 0.45
# Hai mã lệch bù nhau ĐÚNG BẰNG NHAU mà số lượng không tầm thường thì đòi ít hơn về tên: kho lấy nhầm hộp kế bên thì tên có thể rất khác.
_NGUONG_GIONG_KHI_KHOP = 0.2
_SL_KHONG_TAM_THUONG = 3
_TOI_DA_DO_HAO = 10            # số ghi nhầm nằm giữa hai số lệch: dò tới chừng này mức
_PHIEU_RO = 1.0                # phiếu hợp với ghi nhầm hơn ghi đúng thì mới lấy số trên phiếu làm số ghi nhầm
_PHIEU_DU = 0.3                # hai mã đều đã đếm, lệch ngược nhau: phiếu chỉ còn phải cho biết SỐ LƯỢNG, nên không cần rõ tới mức trên
_PHIEU_CHAC = 20.0            # để nói chắc thì phiếu phải hợp hơn hẳn: số 5, số 10 ở phiếu nào cũng gặp
_PHIEU_CHAC_NHO = 50.0       # số nhỏ dễ trùng tình cờ hơn, nên đòi phiếu hợp hơn nữa
_CON_LAI_CHAC = 0.25         # để nói chắc thì các mã chưa đếm chỉ được chiếm dưới chừng này khả năng
_LECH_KHAC_TEN = 5
LECH_RO = 10                    # lệch bằng nhau mà dưới chừng này đơn vị thì còn phải xem trong kho có mã khác cũng lệch cỡ đó không
_GAP_HAO_HUT = 2                # số nhỏ thì phải gấp hai lần mức lệch lẻ loi lớn nhất trong kho mới nói chắc
_GAN_HAO_HUT = 0.7              # số lớn thì chỉ cần lớn hơn hẳn mức lệch lẻ loi đó
_HANG_CHI_CO_SO = 6             # hạng của cặp chỉ có con số gần bằng nhau, tên không dính gì nhau
_CON_LAI = 0.5              # mã chưa đếm còn chiếm từ nửa khả năng trở lên thì mới đoán
_DEM_QUANH_DU = 10              # đã đếm chừng này mã giống nó mà không mã nào bù được thì thôi đoán
# Mã âm mà không có anh em nào qua ngưỡng: hạ xuống mức này để vẫn có mã mà đối chiếu ("Lọc nhớt Mazda 3" với "Lọc nhiên liệu Mazda 3").
_NGUONG_GIONG_YEU = 0.3
_NANG_BAO_BI = 0.5              # chai với chai dễ nhầm hơn chai với phuy; chỉ để phân hạng, không dùng để loại
_NANG_BAO_BI_DEM = 0.1         # như trên, khi đã biết mã kia lệch bao nhiêu
_BAO_BI_XA = 0.3                # hai cỡ chênh nhau quá năm lần
_GIA_KHAC_HAN = 4.0             # giá một đơn vị chênh quá bốn lần mà không phải cùng thứ hàng: cuộn dây hàn với cái béc hàn, không ai ghi nhầm cho nhau
_DEM_SOT = 2                    # đếm sót hay đếm dư một, hai cái giữa mấy chục cái là chuyện ngày nào cũng có
_DEM_SOT_TOI_DA = 0.1           # nhưng năm phuy mà đếm ra bốn thì không phải đếm sót
HAO_HUT = 3                     # vài đơn vị mất, vỡ, đếm sót chồng lên một lần nhầm mã là chuyện thường; chỉ làm mã đang thiếu thiếu thêm
_SAI_SO_DOI_BAO_BI = 0.05       # mở phuy chiết can luôn hao một ít
_TOI_DA_UNG_VIEN = 3
_TOI_DA_NHO_TEN = 200_000       # số đôi tên nhớ lại một lúc, để danh mục lớn không ăn hết bộ nhớ
_TOI_DA_CUNG_SO = 4             # phiếu đếm quanh một mã: chừng này chỗ cho mã cùng số hiệu, còn lại cho mã giống tên nhất
_TEN_SO_VOI_PHIEU = 9.0         # tên giống thêm 0,1 đáng giá bằng phiếu hợp hơn chừng 2,5 lần (chọn trên bộ tập, không phải bộ đề kín)
THUONG_TOI_THIEU = 2          # từ chừng này mã khác trong kho lệch cũng cỡ đó thì đó là mức hao hụt của kho này, không phải chuyện của riêng hai mã
_TEN_SO_VOI_PHIEU_AM = 7.0      # như trên, khi mã kia âm mà chưa đếm: ít dấu hiệu khác hơn nên tin phiếu hơn một chút
_CACH_DONG = {1: 1.0, 2: 0.5, 3: 0.25}
_CANH_NHAU = 0.1            # hai mã kề nhau trong danh sách: cộng vào điểm xếp hạng
_CANH_NHAU_DEM = 0.2        # như trên, khi cả hai đã đếm và lệch ngược nhau
_PHIEU_THAY_TEN = 0.4       # tên chẳng giống nhau mà phiếu hợp tới mức này (thường là giá nhập đúng bằng giá mã kia) thì vẫn xét
_KHONG_PHIEU = 0.05         # sổ chi tiết đủ phiếu mà tỉ số còn dưới mức này: không phiếu nào ghi cỡ số đó
_TROI_HAN = 0.25           # mã chưa đếm hợp nhất chiếm từ chừng này khả năng của mọi mã chưa đếm thì đáng hỏi thẳng
_CHIET, _CHIET_KHONG_NHAP = 0.25, 0.3          # mở bao bì lớn bán lẻ mà quên phiếu; mã nhỏ không nhập về bao giờ thì càng dễ là vậy
_TINH_CO = 1                  # tính ra dưới chừng này cặp trùng số do tình cờ thì vẫn nêu cặp nhỏ
_HIEM = 0.3                 # như trên, cho hai mã bù nhau ĐÚNG BẰNG: dưới chừng này thì hai mã đi với nhau, dù chỗ khác trong kho đang có chuyện riêng
_HIEM_THEM = 0.1            # đã nêu một đôi rồi thì đôi yếu thứ hai phải hiếm hơn hẳn: kho hao nhiều mà không nhầm mã nào thì vẫn hay có hai, ba đôi bù nhau
_SAN_PHIEU = 0.3            # không thấy phiếu đúng số thì chỉ trừ tới đây: nhầm có khi rải ra nhiều phiếu nhỏ
_SO_QUEN = 0.15             # từ chừng này số phiếu của cả hai mã ghi đúng số lệch thì số đó là số quen, trùng nhau chưa nói lên gì
_BU_TOI_THIEU = 0.2             # thiếu 100 mà mã kia thừa 3 thì không giải thích được gì cho nhau

_BAO_BI = frozenset(
    "chai can phuy xo thung lon hop goi tui binh bich bao cuon tuyp vi ket loc hu bo cai chiec thanh cay cap doi met kg lit ml gam gr g l bo hang".split())
_QUY_CACH_RE = re.compile(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*(lit|l|ml|kg|gam|gr|g)(?![a-z0-9])")
_HANG_LE_RE = re.compile(r"(?<![a-z0-9.,/x*])(\d+)\s*(met|m|con|cai|chiec|cuon|vien|goi|chai|lon|hop|bo|cay|que|tam|to)(?![a-z0-9])")      # "cuộn 100m", "hộp 100 con", "thùng 72 cuộn"
_CHU_BAN_LE = frozenset("cat le ban".split())
_NHIEU_TRONG_MOT_RE = re.compile(r"\d\s*(?:lit|l|ml|kg|gam|gr|g)\s*[/x*]\s*\d|\d\s*[x*]\s*\d+(?:[.,]\d+)?\s*(?:lit|l|ml|kg|gam|gr|g)(?![a-z0-9])")   # "1L/24", "4x5L"
_SO_HIEU_RE = re.compile(r"\d{3,}")
_DEM_CHIEC = frozenset("cai chiec bo cay cap doi".split())         # "Vòi rót can 18L" tính theo cái: 18 lít là cỡ can nó lắp vào, không phải lượng hàng
_HE_SO = {"lit": (1.0, "l"), "l": (1.0, "l"), "ml": (0.001, "l"), "kg": (1.0, "kg"), "gam": (0.001, "kg"), "gr": (0.001, "kg"), "g": (0.001, "kg")}


@dataclass(frozen=True)
class CapMa:
    so_ghi_thua: str
    so_ghi_thieu: str
    so_luong: float
    diem: float                     # độ giống nhau của hai mã hàng, 0..1
    khop: bool = False              # có số đếm và hai mã lệch bù nhau đúng bằng nhau
    vat: bool = False               # lệch một, hai cái giữa mấy chục cái: đếm lại đã, chưa hỏi ai
    doi_bao_bi: bool = False        # cùng một thứ hàng, khác bao bì, tổng lít (kg) khớp: nghi mở bao bì lớn chiết ra mà không lập phiếu
    toi_thieu: bool = False         # chỉ biết "ít nhất bằng này" (suy từ tồn âm)
    thuong: int = 0                 # bao nhiêu mã khác đã đếm cũng lệch cỡ này: càng nhiều thì hai mã bù nhau càng dễ là tình cờ
    yeu: bool = False               # có mã giống hơn đã đếm và khớp sổ: thiếu phiếu nhập dễ xảy ra hơn là lẫn với mã này
    ly_do: tuple[str, ...] = ()

    def ra_dict(self) -> dict[str, object]:
        return {"so_ghi_thua": self.so_ghi_thua, "so_ghi_thieu": self.so_ghi_thieu, "so_luong": round(self.so_luong, 4)}


@dataclass
class _TenHang:
    goc: tuple[str, ...]            # các từ của tên sau khi bỏ bao bì và dung tích
    ma: tuple[str, ...]             # các phần của mã hàng
    dung_tich: Optional[float]      # quy ra lít hoặc kg
    don_vi: str = ""


def quy_cach(ten: str) -> tuple[Optional[float], str]:
    """Dung tích hay khối lượng MỘT bao bì, đọc từ tên ("can 18L" -> 18 lít). Nhiều số khác nhau trong tên thì không đoán."""
    thay = {(round(float(so.replace(",", ".")) * _HE_SO[dv][0], 6), _HE_SO[dv][1]) for so, dv in _QUY_CACH_RE.findall(bo_dau(ten))}
    if len(thay) != 1:
        return None, ""
    so_luong, don_vi = thay.pop()
    return (so_luong, don_vi) if so_luong > 0 else (None, "")


def _tach(line: InventoryLine) -> _TenHang:
    ten = bo_dau(line.name or line.code)
    dt, dv = quy_cach(ten)
    ten = _QUY_CACH_RE.sub(" ", ten)
    ten = re.sub(r"(?<=\d)w-(?=\d)", "w", ten)          # 15W-40 và 15W40 là một
    tu = tuple(t for t in re.findall(r"[a-z0-9]+(?:[.,/x*-]\d+)*", ten) if t not in _BAO_BI)
    ma = tuple(re.findall(r"[a-z]+|\d+", bo_dau(line.code)))
    return _TenHang(goc=tu, ma=ma, dung_tich=dt, don_vi=dv)


@dataclass
class DanhMuc:
    """Danh mục đã tách sẵn. Trọng số một từ là độ hiếm của nó TRONG CHÍNH DANH MỤC NÀY: "dầu" có ở mọi mã thì không nói lên gì, "15w40" thì có."""

    dong: dict[str, InventoryLine]
    _ten: dict[str, _TenHang] = field(default_factory=dict)
    _idf_ten: dict[str, float] = field(default_factory=dict)
    _idf_ma: dict[str, float] = field(default_factory=dict)
    _vi_tri: list[dict[str, int]] = field(default_factory=list)
    _troi_gia: tuple[float, float] = (0.0, 0.03)        # (mức trôi giá nhập giữa bảng, độ tản) của cả danh mục
    ti_le_lech: float = 0.1                             # phần mã đã đếm lệch vài đơn vị: kho này hao hụt, đếm sót nhiều hay ít
    dau_vet: Optional[DauVet] = None                    # có sổ chi tiết thì xếp thứ tự bằng cả phiếu, không chỉ bằng tên
    # Đọc cỡ bao bì từ tên một lần cho mỗi mã: kho 5.000 mã mà đọc lại ở từng cặp thì mất cả chục giây.
    _nho_hang: dict[str, dict[str, float]] = field(default_factory=dict)
    _nho_goc: dict[str, tuple[str, ...]] = field(default_factory=dict)
    _nho_so_hieu: dict[str, frozenset[str]] = field(default_factory=dict)
    _nho_ten: dict[tuple[tuple[str, ...], tuple[str, ...]], float] = field(default_factory=dict)          # một thứ hàng có nhiều cỡ: so tên một lần cho cả nhóm
    _nho_le: dict[str, tuple[list[str], Optional[float], str]] = field(default_factory=dict)
    _nho_don_vi: dict[str, tuple[Optional[float], str]] = field(default_factory=dict)

    @classmethod
    def tu(cls, lines: Iterable[InventoryLine], dau_vet: Optional[DauVet] = None) -> "DanhMuc":
        # Mã lặp (cùng mã ở hai kho) thì không ghép: không biết lệch nằm ở kho nào.
        dem = Counter(d.code for d in lines)
        dm = cls(dong={d.code: d for d in lines if d.code and dem[d.code] == 1}, dau_vet=dau_vet)
        dm._ten = {ma: _tach(d) for ma, d in dm.dong.items()}
        dm._nho_goc = {ma: tuple(sorted(t.goc)) for ma, t in dm._ten.items()}
        n = max(len(dm.dong), 1)
        for lay, dich in ((lambda t: t.goc, dm._idf_ten), (lambda t: t.ma, dm._idf_ma)):
            df = Counter(x for t in dm._ten.values() for x in set(lay(t)))
            dich.update({x: math.log(1 + n / c) for x, c in df.items()})
        dm._vi_tri = [{m: i for i, m in enumerate(sorted(dm.dong, key=k))} for k in (lambda m: (bo_dau(m), m), lambda m: (bo_dau(dm.dong[m].name or m), m))]
        troi = [t for d in dm.dong.values() if (t := _troi(d)) is not None]
        if len(troi) >= 5:
            giua = median(troi)
            dm._troi_gia = giua, max(0.01, median(abs(t - giua) for t in troi))
        return dm

    def gia_nhap_la(self, ma: str) -> bool:
        """Giá nhập kỳ này trôi khác hẳn phần còn lại của danh mục (quá ba lần độ tản). Trôi như mọi mã khác thì không phải dấu hiệu gì."""
        t = _troi(self.dong[ma])
        return t is not None and abs(t - self._troi_gia[0]) > 3 * self._troi_gia[1]

    def giong(self, a: str, b: str, it_nhat: float = 0.0) -> float:
        """
        Độ giống nhau 0..1. Tên là chính; mã hàng chỉ góp phần nhỏ vì mã đánh số thứ tự (VT00016, VT00017) không nói gì về hàng.
        `it_nhat`: người gọi bỏ mọi đôi dưới mức này, nên tên đã quá khác thì trả 0 luôn, khỏi so mã (danh mục 5.000 mã có vài trăm nghìn đôi phải xét).
        """
        if (hang := self._nho_hang.get(a)) is not None:
            return hang[b]
        ta, tb = self._ten[a], self._ten[b]
        if (ten := self._nho_ten.get((ta.goc, tb.goc))) is None:
            if len(self._nho_ten) >= _TOI_DA_NHO_TEN:
                self._nho_ten.clear()
            ten = self._nho_ten[ta.goc, tb.goc] = 0.8 * _jaccard_mem(ta.goc, tb.goc, self._idf_ten)
        return 0.0 if ten + 0.2 < it_nhat - 1e-9 else ten + 0.2 * _jaccard_mem(ta.ma, tb.ma, self._idf_ma)

    def hang_giong(self, ma: str) -> dict[str, float]:
        """`giong(ma, k)` với mọi `k` của danh mục, nhớ lại: một mã lệch bị hỏi câu này hàng nghìn lần."""
        if (hang := self._nho_hang.get(ma)) is None:
            hang = self._nho_hang[ma] = {k: self.giong(ma, k) for k in self.dong}
        return hang

    def canh_nhau(self, a: str, b: str) -> float:
        """
        Người gõ phiếu chọn mã trong danh sách xổ xuống, bấm lệch một, hai dòng là ghi sang mã khác, có khi khác hẳn tên. Danh sách xếp theo mã hoặc theo tên.
        Kề nhau là 1, cách hai dòng 0,5, cách ba dòng 0,25, xa hơn là 0.
        """
        return _CACH_DONG.get(min((abs(v[a] - v[b]) for v in self._vi_tri), default=99), 0.0)

    def cong_phieu(self, a: str, b: str, sl: float, *, it_nhat: bool = False) -> float:
        """Điểm cộng (trừ) vào độ giống tên khi phiếu trong sổ chi tiết hợp (không hợp) với việc `a` bị ghi thành `b`. 0 khi không có sổ chi tiết."""
        t = self.dau_vet.ti_so(a, b, sl, it_nhat=it_nhat) if self.dau_vet is not None else None
        return 0.0 if t is None else max(-0.5, min(0.7, math.log(t) / (_TEN_SO_VOI_PHIEU_AM if it_nhat else _TEN_SO_VOI_PHIEU)))

    def cong_phieu_lech(self, a: str, b: str, thieu: Optional[float], thua: Optional[float]) -> tuple[float, Optional[float]]:
        """
        Như `cong_phieu` khi đã đếm: `a` thiếu `thieu`, `b` thừa `thua` (None = chưa đếm). Hao hụt làm mã thiếu thiếu thêm và mã thừa bớt thừa,
        nên số ghi nhầm thật nằm giữa hai số đó. Trả (điểm, số lượng mà phiếu trong sổ hợp nhất; None khi không phiếu nào nói lên gì).
        """
        if self.dau_vet is None:
            return 0.0, None
        x, nen = self.ti_le_lech / 3, self.dau_vet.ti_so(a, b, -1.0)          # -1: không phiếu nào khớp, chỉ còn mức nền
        if nen is None:
            return 0.0, None

        def nang(hao: float) -> float:
            return 1.0 if hao <= _QTY_TOL else x if hao <= HAO_HUT + _QTY_TOL else x / 10

        if thieu is None or thua is None or thua > thieu + _QTY_TOL:
            goc = min(v for v in (thieu, thua) if v is not None)
            cac = [(goc + (k if thieu is None else -k if thua is None else 0), nang(k)) for k in range(HAO_HUT + 1)][:None if thieu is None or thua is None else 1]
        else:
            cac = [(thua + k, nang(k) * nang(thieu - thua - k)) for k in range(min(int(thieu - thua + _QTY_TOL), _TOI_DA_DO_HAO) + 1)]
        phan = [(w * (self.dau_vet.ti_so(a, b, q) or 0.0) - w * nen, q) for q, w in cac if q > _QTY_TOL]
        tot = max(phan, default=(0.0, 0.0))
        if thieu is not None and thua is not None and tot[0] > 0 and (self.dau_vet.ti_so(a, b, tot[1]) or 0.0) >= _PHIEU_DU:
            tot = _PHIEU_RO, tot[1]             # mã kia hụt thêm vài cái thì số thừa nhỏ hơn số ghi nhầm: lấy số trên phiếu
        return max(-0.5, min(0.7, math.log(nen + sum(t for t, _ in phan)) / _TEN_SO_VOI_PHIEU)), tot[1] if tot[0] >= _PHIEU_RO else None

    def cung_goc(self, a: str, b: str) -> bool:
        """Cùng một thứ hàng, chỉ khác bao bì."""
        return bool(ga := self._nho_goc[a]) and ga == self._nho_goc[b]

    def khoa_goc(self, ma: str) -> tuple[str, ...]:
        """Hai mã `cung_goc` khi và chỉ khi khoá này bằng nhau và không rỗng."""
        return self._nho_goc[ma]

    def so_hieu(self, ma: str) -> frozenset[str]:
        """Các số từ ba chữ số trở lên trong tên."""
        if ma not in self._nho_so_hieu:
            self._nho_so_hieu[ma] = frozenset(_SO_HIEU_RE.findall(" ".join(self._ten[ma].goc)))
        return self._nho_so_hieu[ma]

    def chiet_duoc(self, lon: str, nho: str) -> float:
        """
        Mở MỘT đơn vị của `lon` ra được mấy đơn vị của `nho`: phuy 200 lít ra can 18 lít, cuộn 100 mét cắt bán lẻ từng mét, thùng 72 cuộn. 0 khi không phải
        cùng một thứ hàng, không đọc được cỡ, hay `lon` không lớn hơn.
        """
        (gl, vl, dl), (gn, vn, dn) = self._quy_ra_le(lon), self._quy_ra_le(nho)
        return vl / vn if gl and gl == gn and vl and vn and dl == dn and vl > vn * 1.5 else 0.0

    def _quy_ra_le(self, ma: str) -> tuple[list[str], Optional[float], str]:
        """(các từ của tên bỏ bao bì, một đơn vị tính trên sổ là bao nhiêu, đơn vị gốc)."""
        if ma not in self._nho_le:
            self._nho_le[ma] = self._tinh_ra_le(ma)
        return self._nho_le[ma]

    def _tinh_ra_le(self, ma: str) -> tuple[list[str], Optional[float], str]:
        d, (v, dv) = self.dong[ma], self.mot_don_vi(ma)
        if v:
            return sorted(self._ten[ma].goc), v, dv
        ten, dvt = bo_dau(d.name or ""), bo_dau(d.unit or "").strip(" .")
        dvt = "m" if dvt == "met" else dvt
        trong = {(int(n), "m" if x == "met" else x) for n, x in _HANG_LE_RE.findall(ten)}
        goc = sorted(t for t in _tach(replace(d, name=_HANG_LE_RE.sub(" ", ten))).goc if t not in _CHU_BAN_LE)
        if len(trong) > 1:
            return goc, None, ""
        n, x = next(iter(trong), (1, dvt))
        return (goc, 1.0, dvt) if x == dvt or not trong else (goc, float(n), x)

    def loai_hang(self, ma: str) -> str:
        """Từ đầu tiên của tên ("dầu", "nước", "que"): đủ để không đem giá một ký muối so với giá một ký que hàn."""
        goc = self._ten[ma].goc
        return goc[0] if goc else ""

    def bao_bi_gan(self, a: str, b: str) -> float:
        """Hai bao bì dễ cầm nhầm tới đâu, 0..1: cùng cỡ là 1, chai 0,8 lít với chai 1 lít gần 1, chai 1 lít với phuy 200 lít là 0. Không đọc được cỡ thì 0,5."""
        (va, dva), (vb, dvb) = self.dung_tich(a), self.dung_tich(b)
        if not va or not vb or dva != dvb:
            return 1.0 if not va and not vb else 0.5
        return max(0.0, 1 - abs(math.log10(va / vb)))

    def dung_tich(self, ma: str) -> tuple[Optional[float], str]:
        """Cỡ bao bì đọc từ tên hàng."""
        return self._ten[ma].dung_tich, self._ten[ma].don_vi

    def mot_don_vi(self, ma: str) -> tuple[Optional[float], str]:
        """
        MỘT đơn vị tính trên sổ là bao nhiêu lít (kg). Khác `dung_tich`: "Dầu 20W-50 (200L)" ghi ĐVT "Lít" thì số lượng đã là lít, chia tiếp cho 200 là ra giá sai 200 lần.
        Tên ghi nhiều chai trong một thùng ("1L/24") mà ĐVT là thùng thì không đoán.
        """
        if ma not in self._nho_don_vi:
            self._nho_don_vi[ma] = self._doc_don_vi(ma)
        return self._nho_don_vi[ma]

    def _doc_don_vi(self, ma: str) -> tuple[Optional[float], str]:
        d = self.dong[ma]
        dv = bo_dau(d.unit or "").strip(" .")
        if dv in _HE_SO:
            return _HE_SO[dv]
        if dv in _DEM_CHIEC:
            return None, ""
        if _NHIEU_TRONG_MOT_RE.search(bo_dau(d.name or "")) and dv not in ("chai", "lon", "goi", "tuyp", "hop"):
            return None, ""
        return self.dung_tich(ma)


@lru_cache(maxsize=65536)
def _khuon(x: str) -> str:
    """"m8x30" -> "m9x9"."""
    return re.sub(r"\d+", "9", x)


@lru_cache(maxsize=65536)
def _co_so(x: str) -> bool:
    return any(c.isdigit() for c in x)


def _so_chu_khop(x: str, y: str) -> int:
    """
    Số ký tự khớp theo đúng cách của `difflib.SequenceMatcher` (đoạn chung dài nhất, rồi lặp lại ở hai bên), viết riêng vì từ ở đây chỉ vài ký tự mà phải
    so hàng trăm nghìn đôi. `test_cap_ma_hang.py` giữ cho hai cách ra cùng một số.
    """
    for k in range(min(len(x), len(y)), 0, -1):
        for i in range(len(x) - k + 1):
            if (j := y.find(x[i:i + k])) >= 0:
                return k + _so_chu_khop(x[:i], y[:j]) + _so_chu_khop(x[i + k:], y[j + k:])
    return 0


@lru_cache(maxsize=65536)
def _gan(x: str, y: str) -> float:
    """Hai từ chứa số gần nhau tới đâu. Cùng KHUÔN ("21" và "34", "m8x30" và "m12x50") thì ít nhất 0,6: hai cỡ của một thứ hàng, chữ số khác nhau không nói lên gì."""
    cung_khuon = _khuon(x) == _khuon(y)
    return max(0.6 if cung_khuon else 0.0, 2.0 * _so_chu_khop(x, y) / (len(x) + len(y)))


def _jaccard_mem(a: tuple[str, ...], b: tuple[str, ...], idf: dict[str, float]) -> float:
    """
    Jaccard có trọng số, có chấm nửa điểm cho hai từ CHỨA SỐ mà gần giống ("m8x30" với "m8x40"): đó là kiểu nhầm hay gặp nhất, không phải hai thứ khác hẳn.
    """
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    chung = sum(idf[x] for x in sa & sb)
    so_b = [y for y in sb - sa if _co_so(y)]
    if not chung and not so_b:
        return 0.0
    con_b = set(sb - sa)
    mem = le = 0.0
    for x in sorted(sa - sb, key=lambda x: (-idf[x], x)):
        tot = max(so_b, key=lambda y: (_gan(x, y), y), default=None) if so_b and _co_so(x) else None
        if tot is not None and _gan(x, tot) >= 0.5:
            nang, ti_le = (idf[x] + idf[tot]) / 2, _gan(x, tot) * 0.6
            mem += nang * ti_le
            le += nang * (1 - ti_le)
            so_b.remove(tot)
            con_b.discard(tot)
        else:
            le += idf[x]
    le += sum(idf[y] for y in con_b)
    tong = chung + mem + le
    return (chung + mem) / tong if tong else 0.0


def _troi(d: InventoryLine) -> Optional[float]:
    dau, nhap = d.opening_unit(), d.in_unit()
    return (nhap - dau) / dau if dau and nhap is not None else None


def _gia_nhap_khop_hon(a: InventoryLine, b: InventoryLine, sl: float) -> float:
    """
    Giả sử `sl` đơn vị hàng `b` đã bị nhập vào mã `a`: bỏ phần đó ra thì giá nhập của `a` có trở về gần giá đầu kỳ của chính nó không?

    Trả phần lệch được giải thích (0..1, so với giá đầu kỳ). 0 = giả thiết không giúp gì, hoặc không đủ số để tính.
    """
    dau, gia_b = a.opening_unit(), b.in_unit() or b.opening_unit()
    if not dau or not gia_b or a.in_value is None or a.in_qty - sl <= _QTY_TOL:
        return 0.0
    truoc = abs(a.in_value / a.in_qty - dau) / dau
    sau = abs((a.in_value - sl * gia_b) / (a.in_qty - sl) - dau) / dau
    return truoc - sau if truoc >= 0.03 and sau <= 0.6 * truoc else 0.0


def _diem_ton_am(dm: DanhMuc, a: InventoryLine, b: InventoryLine, giong: float, thieu: float, da_dem: Optional[float]) -> tuple[float, tuple[str, ...]]:
    diem, ly_do = giong, ["cùng loại hàng, khác bao bì" if dm.cung_goc(a.code, b.code) else "tên hàng gần giống nhau" if giong >= _NGUONG_GIONG_YEU
                         else "hai mã đứng cạnh nhau trong danh sách hàng, dễ chọn nhầm dòng" if dm.canh_nhau(a.code, b.code) else "số trên phiếu khớp nhau, dù tên không giống"]
    if a.unit and b.unit and (a.unit == b.unit or bo_dau(a.unit) == bo_dau(b.unit)):
        diem += 0.03
    diem += _NANG_BAO_BI * dm.bao_bi_gan(a.code, b.code)
    if dm.gia_nhap_la(a.code) and (giai_thich := _gia_nhap_khop_hon(a, b, thieu)) > 0:
        diem += min(0.3, 0.1 + 2 * giai_thich)
        ly_do.append("giá nhập kỳ này của mã còn dư bị kéo về phía giá của mã âm")
    vao = a.opening_qty + a.in_qty
    if vao > _QTY_TOL:
        diem += 0.1 * max(0.0, 1 - a.out_qty / vao)       # còn nằm lại nhiều thì dễ là mã bị quên trừ; chỉ đủ để phân hạng khi tên ngang nhau
    if da_dem is not None:
        diem += 1.0
        ly_do.append("đếm kho thấy mã này thiếu so với sổ")
    return diem, tuple(ly_do)


def cap_tu_ton_am(lines: list[InventoryLine], lech: Optional[dict[str, float]] = None, dm: Optional[DanhMuc] = None) -> dict[str, list[CapMa]]:
    """
    Mã ÂM -> các mã anh em còn đủ hàng để là "mã đã đi mà sổ không trừ", hợp lý nhất đứng trước, tối đa ba.

    `lech` = số đếm trừ sổ của các mã ĐÃ đếm (nếu có): mã đã đếm mà không thiếu thì loại, thiếu thì lên đầu.
    Danh sách rỗng nghĩa là không thấy anh em nào hợp lý; khi đó nguyên nhân dễ gặp hơn là thiếu phiếu nhập hoặc sai đơn vị tính.
    """
    dm = dm or DanhMuc.tu(lines)
    lech = lech or {}
    thieu = {b.code: max(-b.closing_qty, lech.get(b.code, 0.0)) for b in dm.dong.values() if b.closing_qty < -_QTY_TOL}
    ra = {ma: _ung_vien(dm, dm.dong[ma], sl, lech, toi_thieu=ma not in lech) for ma, sl in thieu.items()}
    return {ma: ds[:_TOI_DA_UNG_VIEN] for ma, ds in _chia_ung_vien(dm, ra).items()}


def cap_mot_ben(dm: DanhMuc, thua: dict[str, float], lech: dict[str, float]) -> dict[str, list[CapMa]]:
    """
    Mã đếm được THỪA mà không mã đã đếm nào bù lại -> các mã anh em CHƯA đếm còn đủ hàng. Hao hụt không bao giờ làm hàng thừa ra, nên số thừa đáng hỏi;
    còn hỏi đúng hay không thì phải đếm nốt mã kia.
    """
    ra = {ma: [c for c in _ung_vien(dm, dm.dong[ma], sl, lech, toi_thieu=False) if c.so_ghi_thua not in lech] for ma, sl in thua.items() if ma in dm.dong and not _da_dem_quanh(dm, ma, sl, lech)}
    chia = {ma: ds[:_TOI_DA_UNG_VIEN] for ma, ds in _chia_ung_vien(dm, ra).items() if ds}
    return chia | {ma: ds for ma, sl in thua.items() if ma in dm.dong and ma not in chia and (ds := _ma_con_lai(dm, ma, sl, lech))}


def _de_nham(dm: DanhMuc, ma: str, sl: float, k: str) -> float:
    """Khả năng (chưa chuẩn hoá) `k` là mã lẫn với `ma`, khi `ma` thừa `sl` > 0 hoặc thiếu `sl` < 0."""
    return math.exp(_TEN_SO_VOI_PHIEU * (dm.giong(ma, k) + _NANG_BAO_BI_DEM * dm.bao_bi_gan(ma, k) + (dm.cong_phieu_lech(k, ma, None, sl) if sl > 0 else dm.cong_phieu_lech(ma, k, -sl, None))[0]))


def _ma_con_lai(dm: DanhMuc, ma: str, sl: float, lech: dict[str, float]) -> list[CapMa]:
    """
    Các mã dễ nhầm nhất đều đã đếm và khớp, mà `ma` vẫn lệch nhiều: chọn nhầm dòng thì hai mã có thể khác giá, khác cỡ hẳn. Chỉ hỏi khi một mã chưa đếm trội hẳn,
    và luôn là câu hỏi yếu.
    """
    con = {k: _de_nham(dm, ma, sl, k) for k in dm.dong if k != ma and k not in lech and (sl < 0 or dm.dong[k].closing_qty >= sl - _QTY_TOL)}
    if abs(sl) < LECH_RO or not con or len(lech) <= _DEM_QUANH_DU:
        return []
    k = max(con, key=lambda k: (con[k], k))
    if con[k] < _TROI_HAN * sum(con.values()):
        return []
    a, b = (k, ma) if sl > 0 else (ma, k)
    return [CapMa(a, b, abs(sl), dm.giong(ma, k), yeu=True, ly_do=("các mã giống hơn đều đã đếm và không bù được, đây là mã chưa đếm hợp nhất",))]


def _da_dem_quanh(dm: DanhMuc, ma: str, sl: float, lech: dict[str, float], so_toi_thieu: int = _DEM_QUANH_DU, con_lai: float = _CON_LAI) -> bool:
    """
    Các mã đã đếm (mà không mã nào bù được) đã chiếm gần hết khả năng là mã kia chưa: tới mức đó thì đoán tiếp một mã chưa đếm phần lớn là đoán sai, để phiếu đếm sau lo.
    Đo bằng độ dễ nhầm chứ không bằng số mã: đếm mười mã ngẫu nhiên khác hẳn đếm đúng mười mã dễ nhầm nhất. `sl` > 0 khi `ma` thừa, < 0 khi thiếu.
    """
    nang = partial(_de_nham, dm, ma, sl)

    if so_toi_thieu and sum(1 for m in lech if m != ma and m in dm.dong and dm.giong(ma, m) >= NGUONG_GIONG) < so_toi_thieu:
        return False
    if all(k in lech for k in dm.dong if k != ma):          # đếm đủ cả danh mục thì không còn mã nào để nghi
        return any(m != ma and m in dm.dong for m in lech)
    da = sum(nang(m) for m in lech if m != ma and m in dm.dong)
    cac = [nang(k) for k in dm.dong if k != ma and k not in lech]
    con = sum(cac)
    if so_toi_thieu and abs(sl) >= LECH_RO and cac and max(cac) >= _TROI_HAN * con:
        return False
    return con < con_lai * (da + con)


def cap_mot_ben_thieu(dm: DanhMuc, thieu: dict[str, float], lech: dict[str, float]) -> dict[str, list[CapMa]]:
    """
    Chiều ngược lại: mã đếm được THIẾU mà chưa mã nào thừa bù lại -> các mã anh em CHƯA đếm. Hàng thiếu còn vì mất, vỡ, đếm sót, nên chỉ hỏi khi thiếu nhiều hơn mức hao hụt thường ngày.
    """
    ra: dict[str, list[CapMa]] = {}
    for ma, sl in thieu.items():
        if ma not in dm.dong or _da_dem_quanh(dm, ma, -sl, lech) or sl <= HAO_HUT + _QTY_TOL:
            continue
        a, ds = dm.dong[ma], list[tuple[float, CapMa]]()
        khop_so = max((dm.giong(m, ma) for m, d in lech.items() if m != ma and m in dm.dong and abs(d) <= _QTY_TOL), default=0.0)
        for b in dm.dong.values():
            if b.code == ma or b.code in lech or (giong := dm.giong(ma, b.code)) < _NGUONG_GIONG_YEU or dm.bao_bi_gan(ma, b.code) < _BAO_BI_XA:
                continue
            if _gia_khac_han(a, b) and not dm.cung_goc(ma, b.code):
                continue
            cong = dm.cong_phieu_lech(ma, b.code, sl, None)[0]
            diem, ly_do = _diem_ton_am(dm, a, b, giong, sl, None)
            ds.append((max(giong, giong + cong), CapMa(ma, b.code, sl, diem + cong, yeu=giong + cong < khop_so, ly_do=(*ly_do, *(["trong sổ chi tiết có phiếu hợp với việc ghi lẫn hai mã này"] if cong > 0 else [])))))
        if ds:
            ra[ma] = sorted([c for g, c in ds if g >= NGUONG_GIONG] or [c for _, c in ds], key=lambda c: (-c.diem, c.so_ghi_thieu))[:_TOI_DA_UNG_VIEN]
        elif (con_lai := _ma_con_lai(dm, ma, -sl, lech)):
            ra[ma] = con_lai
    return ra


def _gia_khac_han(a: InventoryLine, b: InventoryLine) -> bool:
    ga, gb = a.opening_unit() or a.in_unit(), b.opening_unit() or b.in_unit()
    return bool(ga and gb and max(ga, gb) > _GIA_KHAC_HAN * min(ga, gb))


def _chung_so_hieu(dm: DanhMuc, a: str, b: str) -> bool:
    """Hai tên cùng mang một số hiệu ("6205-2RS" với "6205-ZZ"): cặp dễ nhầm điển hình dù phần còn lại của tên khác nhau."""
    return not dm.so_hieu(a).isdisjoint(dm.so_hieu(b))


def cung_ho(dm: DanhMuc, a: str, b: str) -> bool:
    """Cùng một thứ hàng khác hãng: cùng số hiệu và tên chỉ khác nhau đúng một từ, hoặc chỉ khác tên hãng ở cuối ("6205-2RS SKF", "6205-2RS NTN"): kho hay lấy thay nhau, nên lệch phải xem cả họ một lượt."""
    ga, gb = dm._ten[a].goc, dm._ten[b].goc
    ta, tb = set(ga), set(gb)
    if a == b:
        return False
    return (_chung_so_hieu(dm, a, b) and len(ta & tb) >= 2 and len(ta - tb) <= 1 and len(tb - ta) <= 1) or _khac_ten_hang(ga, gb)


def _khac_ten_hang(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Giống hệt nhau tới hết phần có số, chỉ khác một hai chữ cuối: "Que hàn E6013 3,2 Việt Đức" với "... Kim Tín", "Ống nhựa D21 Bình Minh" với "... Tiền Phong"."""
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    duoi = (a[n:], b[n:])
    return n >= 2 and any(c.isdigit() for t in a[:n] for c in t) and all(1 <= len(d) <= 2 and not any(c.isdigit() for t in d for c in t) for d in duoi)


def _ung_vien(dm: DanhMuc, b: InventoryLine, thieu: float, lech: dict[str, float], *, toi_thieu: bool) -> list[CapMa]:
    """Mọi mã có thể là phía "sổ còn thừa" của `b`, xếp theo điểm. Chỉ khi không mã nào qua ngưỡng chính mới xét tới ngưỡng yếu."""
    ra = []
    khop_so = max((dm.giong(m, b.code) for m, d in lech.items() if m != b.code and m in dm.dong and abs(d) <= _QTY_TOL), default=0.0)
    for a in dm.dong.values():
        if a.code == b.code:
            continue
        la = lech.get(a.code)
        if la is None and (ra_may := dm.chiet_duoc(a.code, b.code)) and a.closing_qty * ra_may >= thieu - _QTY_TOL and (a.closing_qty < thieu or dm.bao_bi_gan(a.code, b.code) < _BAO_BI_XA):
            # Bán lẻ từ bao bì lớn mà quên phiếu chuyển thì sổ của bao bì nhỏ âm. Mã nhỏ không nhập về bao giờ thì gần như chắc nó được chiết, cắt từ mã lớn ra.
            diem = 1 + _CHIET + (_CHIET_KHONG_NHAP if b.in_qty <= _QTY_TOL else 0.0) + 0.02 * math.log10(ra_may)
            ra.append((1.0, CapMa(a.code, b.code, thieu, diem, doi_bao_bi=True, toi_thieu=toi_thieu, ly_do=("cùng một thứ hàng, bao bì này mở ra được mã kia",))))
            continue
        if a.closing_qty < thieu - _QTY_TOL:
            continue
        if la is not None and la > -thieu + _QTY_TOL:
            continue            # đã đếm, và số thiếu không đủ bù
        giong = dm.giong(a.code, b.code, _NGUONG_GIONG_YEU if dm.dau_vet is None else 0.0)
        if not toi_thieu and la is None and (dm.bao_bi_gan(a.code, b.code) < _BAO_BI_XA or (_gia_khac_han(a, b) and not dm.cung_goc(a.code, b.code))):
            continue            # mã này ĐÃ đếm, còn lại chỉ có mã khác hẳn bao bì hay khác hẳn giá chưa đếm: dễ là thiếu phiếu nhập hơn là nhầm mã
        ke = dm.canh_nhau(a.code, b.code)
        cong = dm.cong_phieu(a.code, b.code, thieu, it_nhat=True) if toi_thieu and la is None else dm.cong_phieu_lech(a.code, b.code, None if la is None else -la, thieu)[0]
        if giong < _NGUONG_GIONG_YEU and (dm.dau_vet is None or not (ke or (toi_thieu and la is None and cong >= _PHIEU_THAY_TEN))):
            continue            # tên không giống thì phải có sổ chi tiết và một dấu hiệu khác
        diem, ly_do = _diem_ton_am(dm, a, b, giong, thieu, la)
        diem, giong = diem + cong + _CANH_NHAU * ke, max(giong, giong + cong + _CANH_NHAU * ke)
        if cong > 0:
            ly_do = (*ly_do, "trong sổ chi tiết có phiếu hợp với việc ghi lẫn hai mã này")
        ra.append((giong, CapMa(a.code, b.code, thieu, diem, toi_thieu=toi_thieu, yeu=la is None and giong < khop_so, ly_do=ly_do)))
    ro = [c for g, c in ra if g >= NGUONG_GIONG]
    return sorted(ro or [c for _, c in ra], key=lambda c: (-c.diem, c.so_ghi_thua))


def _chia_ung_vien(dm: DanhMuc, ung_vien: dict[str, list[CapMa]]) -> dict[str, list[CapMa]]:
    """
    Nhiều mã cùng nghi MỘT mã thì hàng của mã đó phải đủ cho tất cả. Xếp lần lượt từ cặp chắc nhất; mã nào hết hàng để chia thì lùi xuống cuối danh sách của mã đến sau.
    """
    con = {ma: d.closing_qty for ma, d in dm.dong.items()}
    cho, ra = dict(ung_vien), {}
    while cho:
        ma = max(cho, key=lambda m: (_cach_biet(cho[m]), m))
        ds = cho.pop(ma)
        def can(c: CapMa) -> float:
            return c.so_luong / (dm.chiet_duoc(c.so_ghi_thua, c.so_ghi_thieu) or 1.0) if c.doi_bao_bi else c.so_luong

        # Tách một lượt: `c not in du` so từng cặp dataclass, danh mục 5.000 mã trùng tên thì mất cả phút.
        con_du = [con[c.so_ghi_thua] >= can(c) - _QTY_TOL for c in ds]
        du = [c for c, x in zip(ds, con_du) if x]
        ra[ma] = du + [c for c, x in zip(ds, con_du) if not x]
        if du:
            con[du[0].so_ghi_thua] -= can(du[0])
    return {ma: ra[ma] for ma in ung_vien}


def _cach_biet(ds: list[CapMa]) -> float:
    """Ứng viên đầu hơn ứng viên thứ hai bao nhiêu: hơn nhiều thì xếp trước."""
    return 0.0 if not ds else ds[0].diem - (ds[1].diem if len(ds) > 1 else 0.0)


def lech_vat(d: InventoryLine, lech: float) -> bool:
    """Lệch một, hai cái trên một mã có từ hai mươi cái trở lên: sai số của người đếm, không đủ để nói mã này lẫn với mã kia."""
    return abs(lech) <= min(_DEM_SOT, _DEM_SOT_TOI_DA * max(d.closing_qty, d.closing_qty + lech)) + _QTY_TOL


class DaDem:
    """
    Các phép đếm trên cùng một bảng lệch, xếp sẵn một lần. Kho 5.000 mã lệch một phần mười thì có vài chục nghìn đôi phải xét, đôi nào cũng đi hết danh mục là mất cả chục phút.
    """

    def __init__(self, dm: DanhMuc, lech: Mapping[str, float]) -> None:
        self.dm, self.lech = dm, {m: d for m, d in lech.items() if m in dm.dong}
        self.do_lon = sorted(abs(d) for d in self.lech.values())
        self.thieu, self.thua = sorted(-d for d in self.lech.values() if d < 0), sorted(d for d in self.lech.values() if d > 0)
        self._giong: dict[tuple[str, bool], array[float]] = {}
        self._co_do: dict[tuple[float, float], int] = {}

    def so_ma_giong(self, m: str, muc: float, ca_danh_muc: bool) -> int:
        """Bao nhiêu mã khác (của cả danh mục, hay chỉ các mã đã đếm) giống `m` từ `muc` trở lên."""
        if (day := self._giong.get((m, ca_danh_muc))) is None:
            hang = self.dm.hang_giong(m)
            day = self._giong[m, ca_danh_muc] = array("d", sorted(hang[k] for k in (self.dm.dong if ca_danh_muc else self.lech) if k != m))
        return len(day) - bisect_left(day, muc)

    def so_ma_lech_co_do(self, ma: str, sl: float, bo: str = "") -> int:
        """
        Bao nhiêu mã khác đã đếm cũng lệch từ `sl` trở lên, cả về số lẫn về phần trên lượng hàng. Kho nào cũng có mức hao hụt, đếm sót riêng của nó:
        lệch 3 ở kho mà chục mã cùng lệch 2, 3 thì không nói lên gì, lệch 3 ở kho mà mọi mã khác khớp sổ thì đáng hỏi.
        """
        phan = 0.0 if sl <= HAO_HUT + _QTY_TOL else sl / self._co(ma)         # vài đơn vị thì mã tồn ít hay nhiều cũng lệch được như nhau
        if (tat_ca := self._co_do.get((sl, phan))) is None:
            tat_ca = self._co_do[sl, phan] = sum(1 for m in self.lech if self._cung_co(m, sl, phan))
        return tat_ca - sum(1 for m in {ma, bo} if m in self.lech and self._cung_co(m, sl, phan))

    def _co(self, m: str) -> float:
        return max(self.dm.dong[m].closing_qty, self.dm.dong[m].closing_qty + self.lech.get(m, 0.0), 1.0)

    def _cung_co(self, m: str, sl: float, phan: float) -> bool:
        d = abs(self.lech[m])
        return d >= sl - _QTY_TOL and d / self._co(m) >= phan - 1e-9


def _tu(day: Sequence[float], muc: float) -> int:
    """Số phần tử từ `muc` trở lên của một dãy đã xếp."""
    return len(day) - bisect_left(day, muc)


def _so_cap_tinh_co(dm: DanhMuc, a: str, b: str, dem: DaDem) -> float:
    """
    Nếu mọi mã lệch chỉ vì hao hụt thì trong kho trung bình có mấy đôi vừa lệch ngược chiều vừa giống nhau cỡ hai mã này. Kho ba chục mã khác nhau thì gần 0,
    nên một đôi như vậy đáng hỏi; kho vài trăm mã na ná nhau thì có cả chục đôi, và đôi nào cũng chỉ là tình cờ.
    """
    giong, n = dm.giong(a, b), max(len(dm.dong) - 1, 1)
    phan = max(dem.so_ma_giong(m, giong - 1e-9, True) for m in (a, b)) / n
    return phan * (len(dem.thieu) - bisect_right(dem.thieu, _QTY_TOL)) * (len(dem.thua) - bisect_right(dem.thua, _QTY_TOL))


def _tinh_co(dm: DanhMuc, a: str, da: float, b: str, db: float, dem: DaDem) -> float:
    """
    `a` thiếu, `b` thừa, bù nhau đúng bằng hoặc suýt soát: nếu chỉ do tình cờ thì trong các mã ĐÃ ĐẾM trung bình có mấy đôi như vậy. Ba điều làm nó hiếm: ít mã giống nhau tới mức này,
    ít mã khác lệch cỡ đó, và trong sổ chi tiết có phiếu hợp với việc ghi lẫn. Sổ có nhiều chuyện cùng lúc thì từng đôi vẫn được xét riêng như vậy.
    """
    sl, ho, giong = min(-da, db), abs(da + db), dm.giong(a, b)
    phan = max(dem.so_ma_giong(m, giong - 1e-9, False) for m in (a, b)) / max(len(dem.lech) - 1, 1)
    # Mã chỉ lệch vặt (dưới nửa số này) thì không thể tình cờ lệch cỡ này. Bớt hai mã đang xét ra khỏi các phép đếm.
    khac = _tu(dem.do_lon, sl / 2) - 2
    cung_co = _tu(dem.do_lon, max(sl / 2, sl - ho - _QTY_TOL)) - (len(dem.do_lon) - bisect_right(dem.do_lon, sl + ho + _QTY_TOL)) - sum(1 for x in (-da, db) if abs(x - sl) <= ho + _QTY_TOL)
    cung_so = (1 + ho) * (cung_co + 0.5 * min(1.0, LECH_RO / sl)) / (khac + 1)
    ti = None if dm.dau_vet is None else dm.dau_vet.ti_so(a, b, dm.cong_phieu_lech(a, b, -da, db)[1] or sl)
    thieu, thua = _tu(dem.thieu, sl / 2), _tu(dem.thua, sl / 2)
    return phan * thieu * thua * cung_so / math.sqrt(1.0 if ti is None else max(_SAN_PHIEU, min(ti, _PHIEU_CHAC_NHO)))


def _bu_nhau(dm: DanhMuc, a: str, da: float, b: str, db: float, duy_nhat: bool) -> Optional[tuple[int, CapMa]]:
    """Một mã thiếu (`da` < 0) và một mã thừa (`db` > 0) có giải thích được cho nhau không. Trả (hạng, cặp); hạng nhỏ là bằng chứng mạnh."""
    giong, sl, du = max(dm.giong(a, b), NGUONG_GIONG if cung_ho(dm, a, b) else 0.0), min(-da, db), -da - db      # du > 0: thiếu nhiều hơn thừa, hợp với một lần nhầm cộng hao hụt
    if sl >= _LECH_KHAC_TEN:            # dưới mức này thì hai mã kề nhau lệch ngược nhau vì hao hụt cũng thường
        giong = max(giong, dm.giong(a, b) + _CANH_NHAU_DEM * dm.canh_nhau(a, b))
    if giong < _NGUONG_GIONG_KHI_KHOP:
        # Gõ nhầm mã hay chọn nhầm dòng thì tên chẳng cần giống. Chỉ còn con số chống lưng, nên số phải đủ lớn, và chỉ hỏi chứ không nói chắc.
        if duy_nhat and abs(du) <= _QTY_TOL and sl >= _LECH_KHAC_TEN:
            return 4, CapMa(a, b, sl, giong, ly_do=("mã này thiếu đúng bằng số mã kia thừa, dù hai tên khác hẳn nhau",))
        return (6, CapMa(a, b, sl, giong, ly_do=("hai mã lệch ngược chiều, gần bù nhau, dù hai tên khác hẳn nhau",))) if sl >= LECH_RO and -1.0 <= du <= max(HAO_HUT, 0.1 * sl) else None
    vat = lech_vat(dm.dong[a], da) or lech_vat(dm.dong[b], db)
    la_ten = "" if giong >= NGUONG_GIONG or _chung_so_hieu(dm, a, b) else ", dù tên không giống nhau lắm"
    if abs(du) <= _QTY_TOL:
        # Lệch 1, 2 đơn vị thì bằng nhau là chuyện tình cờ: ghép để hỏi, không coi là số đếm đã khớp.
        chac = sl >= _SL_KHONG_TAM_THUONG
        if giong >= NGUONG_GIONG:
            return 0 if chac else 2, CapMa(a, b, sl, giong, khop=chac, vat=vat, ly_do=("mã này thiếu đúng bằng số mã kia thừa",))
        return (3, CapMa(a, b, sl, giong, khop=True, ly_do=("mã này thiếu đúng bằng số mã kia thừa" + la_ten,))) if chac else None
    if giong < NGUONG_GIONG:
        gan = sl >= 2 * HAO_HUT and -1.0 <= du <= max(HAO_HUT, 0.1 * sl)
        return (4, CapMa(a, b, sl, giong, ly_do=("hai mã lệch ngược chiều, gần bù nhau" + la_ten,))) if gan else None
    (va, dva), (vb, dvb) = dm.mot_don_vi(a), dm.mot_don_vi(b)
    if dm.cung_goc(a, b) and va and vb and dva == dvb and abs(va - vb) > 1e-6:
        la, lb = -da * va, db * vb
        if abs(la - lb) <= _SAI_SO_DOI_BAO_BI * max(la, lb):
            don_vi = "lít" if dva == "l" else "kg"
            return 1, CapMa(a, b, -da, giong, doi_bao_bi=True, ly_do=(f"cùng thứ hàng, thiếu {la:g} {don_vi} bao bì này và thừa {lb:g} {don_vi} bao bì kia",))
    if -max(1.0, 0.1 * db) <= du <= max(HAO_HUT, 0.15 * -da) and (sl >= 2 or duy_nhat):
        return 2, CapMa(a, b, sl, giong, vat=vat, ly_do=("hai mã lệch ngược chiều, gần bù nhau",))
    # Một can hụt đứng cạnh hai phuy dư không giải thích được gì cho nhau: hao hụt một, hai đơn vị ở đâu cũng có.
    return (5, CapMa(a, b, sl, giong, ly_do=("hai mã lệch ngược chiều, bù nhau một phần",))) if sl >= max(_SL_KHONG_TAM_THUONG, _BU_TOI_THIEU * max(-da, db)) else None


def _cap_cho_ma_hoi(dm: DanhMuc, m: str, lech: dict[str, float]) -> Optional[CapMa]:
    """
    Khách đã chỉ đích danh mã `m` lệch: mã đã đếm nào lệch ngược chiều mà hợp nhất với nó. Lệch 2 đơn vị thì cả kho nhìn vào là tình cờ, nhưng người hỏi về đúng mã
    này cần một câu trả lời, nên nêu một mã, dưới dạng câu hỏi. Không mã nào giống tên và cũng không phiếu nào làm chứng thì thôi.
    """
    sl = lech[m]

    def hop(k: str) -> float:
        thieu, thua = (-sl, lech[k]) if sl < 0 else (-lech[k], sl)
        hao = thieu - thua              # hao hụt chỉ làm mã thiếu thiếu thêm, hoặc mã thừa bớt thừa
        return _de_nham(dm, m, sl, k) * (1.0 if abs(hao) <= _QTY_TOL else dm.ti_le_lech / (1 if hao > 0 else 3) if abs(hao) <= HAO_HUT + _QTY_TOL and min(thieu, thua) >= abs(hao) else 0.0)

    ung = {k: x for k, d in lech.items() if k in dm.dong and d * sl < 0 and abs(d) > _QTY_TOL and (x := hop(k)) > 0
           and (dm.giong(m, k) >= _NGUONG_GIONG_YEU or (dm.cong_phieu_lech(*((m, k, -sl, lech[k]) if sl < 0 else (k, m, -lech[k], sl)))[0] > 0))}
    if not ung:
        return None
    k = max(ung, key=lambda k: (ung[k], k))
    a, b = (m, k) if sl < 0 else (k, m)
    return CapMa(a, b, min(abs(sl), abs(lech[k])), dm.giong(m, k), ly_do=("trong các mã đã đếm, mã này lệch ngược chiều và hợp nhất với mã anh/chị hỏi",))


def cap_tu_so_dem(lines: list[InventoryLine], lech: dict[str, float], dm: Optional[DanhMuc] = None, ma_hoi: Iterable[str] = ()) -> list[CapMa]:
    """
    Từ độ lệch (số đếm trừ sổ) của từng mã ĐÃ đếm: các cặp mã giải thích được cho nhau. Mỗi mã nằm trong nhiều nhất một nhóm.

    Thứ tự nhận: bù nhau đúng bằng; đổi bao bì (cả một phuy ra nhiều cỡ can); một mã bù cho đúng hai mã; gần bù nhau; bù một phần. Phần lệch còn lại không có trong kết quả:
    nơi gọi phải báo riêng (thiếu hàng, thiếu phiếu), không được bỏ im.
    """
    dm = dm or DanhMuc.tu(lines)
    thieu = {m: d for m, d in lech.items() if d < -_QTY_TOL and m in dm.dong}
    thua = {m: d for m, d in lech.items() if d > _QTY_TOL and m in dm.dong}
    thieu_dau, thua_dau = dict(thieu), dict(thua)
    ra: list[CapMa] = []
    dem = DaDem(dm, lech)
    lap = Counter(round(abs(d), 2) for d in (*thieu.values(), *thua.values()))      # đúng một mã thiếu và một mã thừa cùng mức này -> 2

    cap = [(hang, -c.diem - cong, a, b, c if c.khop or c.doi_bao_bi or so is None else replace(c, so_luong=so)) for a, da in thieu.items() for b, db in thua.items()
           for kq in (_bu_nhau(dm, a, da, b, db, lap[round(db, 2)] == 2),) if kq for hang, c in (kq,) for cong, so in (dm.cong_phieu_lech(a, b, -da, db),)]
    # Bù nhau đúng bằng (số lớn thì cho lệch vài đơn vị hao hụt) mà khó là tình cờ: nhận trước, kể cả khi tên khác hẳn nhau.
    def dang_xet(a: str, da: float, b: str, db: float) -> bool:
        du = -da - db
        if abs(du) > _QTY_TOL:
            return min(-da, db) >= LECH_RO and -1.0 - _QTY_TOL <= du <= HAO_HUT + _QTY_TOL
        return db >= _SL_KHONG_TAM_THUONG or dm.giong(a, b) >= NGUONG_GIONG      # lệch một, hai cái thì mã nào cũng trùng số với nhau được

    hiem = {(a, b): h for a, da in thieu.items() for b, db in thua.items() if dang_xet(a, da, b, db) for h in (_tinh_co(dm, a, da, b, db, dem),) if h < _HIEM}
    da_co = {(a, b) for _, _, a, b, _ in cap}
    cap += [(4, h, a, b, CapMa(a, b, dm.cong_phieu_lech(a, b, -thieu[a], thua[b])[1] or min(-thieu[a], thua[b]), dm.giong(a, b), ly_do=(
        "mã này thiếu đúng bằng số mã kia thừa, dù hai tên khác hẳn nhau" if abs(thieu[a] + thua[b]) <= _QTY_TOL else "hai mã lệch ngược chiều, gần bù nhau, dù hai tên khác hẳn nhau",)))
        for (a, b), h in hiem.items() if (a, b) not in da_co]
    # Hai mã cùng thiếu 4 mà chỉ một mã thừa 4: số nào cũng "khớp", nên không được nói chắc là cặp nào.
    khop_voi = Counter(m for _, _, a, b, c in cap if c.khop for m in (a, b))
    # Số nhỏ mà chỗ khác trong kho cũng đang lệch cỡ đó thì trùng nhau là chuyện tình cờ.
    le_loi = max((abs(d) for m, d in lech.items() if m in dm.dong and khop_voi[m] != 1), default=0.0)

    # Mã đang âm trên sổ thì thiếu phiếu nhập, không phải hao hụt.
    tu_nhien = sorted(abs(d) for m, d in lech.items() if m in dm.dong and khop_voi[m] != 1 and dm.dong[m].closing_qty >= 0)

    def chua_chac(a: str, b: str, sl: float) -> bool:
        if max(khop_voi[a], khop_voi[b]) > 1 or (sl < LECH_RO and _GAP_HAO_HUT * le_loi > sl):
            return True
        phieu = dm.dau_vet.ti_so(a, b, sl) if dm.dau_vet is not None else None
        if phieu is not None and phieu < _KHONG_PHIEU:
            return True         # sổ chi tiết đủ phiếu mà không phiếu nào ghi số đó
        if dm.dau_vet is not None and dm.dau_vet.so_quen(a, b, sl) >= _SO_QUEN:
            return True         # hai mã đều hay bán đúng số này: hai lỗi riêng cũng dễ trùng số
        if _tu(tu_nhien, _GAN_HAO_HUT * sl) >= THUONG_TOI_THIEU and (phieu is None or phieu < _PHIEU_CHAC):
            return True         # chỗ khác trong kho tự nhiên cũng lệch cỡ này; một mã lệch lớn thì có chuyện riêng của nó, chưa phải mức hao hụt của kho
        # Mới đếm một phần thì có thể còn mã khác cũng lệch đúng chừng đó. Phải có phiếu đúng số đó trong sổ chi tiết, hoặc đã đếm phần lớn các mã dễ nhầm với cả hai.
        return dem_chua_du(a, b, sl)

    def dem_chua_du(a: str, b: str, sl: float) -> bool:
        phieu = dm.dau_vet.ti_so(a, b, sl) if dm.dau_vet is not None else None
        can = _PHIEU_CHAC if sl >= LECH_RO else _PHIEU_CHAC_NHO
        return (phieu is None or phieu < can) and not (_da_dem_quanh(dm, a, -sl, lech, 0, _CON_LAI_CHAC) and _da_dem_quanh(dm, b, sl, lech, 0, _CON_LAI_CHAC))

    cap = [(hang, d, a, b, replace(c, khop=False) if c.khop and chua_chac(a, b, c.so_luong) else c) for hang, d, a, b, c in cap]
    # Mã đã nằm trong một cặp khớp đúng bằng, lệch hơn vài đơn vị, thì không tính vào mức hao hụt của kho: ba cặp nhầm cùng lúc không làm nhau thành "chuyện thường".
    nen = DaDem(dm, {m: d for m, d in lech.items() if khop_voi[m] != 1 or abs(d) <= HAO_HUT + _QTY_TOL})
    cap = [(hang, d, a, b, replace(c, thuong=max(nen.so_ma_lech_co_do(a, -lech[a], b), nen.so_ma_lech_co_do(b, lech[b], a)))) for hang, d, a, b, c in cap]
    def khong_co_phieu(c: CapMa) -> bool:
        """Sổ chi tiết đủ phiếu mà không phiếu nào ghi cỡ số đó hợp với việc nhầm hai mã này."""
        ti = dm.dau_vet.ti_so(c.so_ghi_thua, c.so_ghi_thieu, c.so_luong) if dm.dau_vet is not None else None
        return ti is not None and ti < _KHONG_PHIEU and c.so_luong < LECH_RO

    # Hai tên khác hẳn nhau, số cũng không bằng nhau: phải có phiếu làm chứng mới đáng hỏi, không thì mã nào lệch nhiều cũng ghép được với nhau.
    cap = [x for x in cap if x[0] < _HANG_CHI_CO_SO or (x[2], x[3]) in hiem or (dm.dau_vet is not None and (dm.dau_vet.ti_so(x[2], x[3], x[4].so_luong) or 0.0) >= _PHIEU_RO)]
    ro = [x for x in cap if x[4].khop or x[4].doi_bao_bi or (x[2], x[3]) in hiem or (not khong_co_phieu(x[4]) and x[4].thuong < THUONG_TOI_THIEU or _so_cap_tinh_co(dm, x[2], x[3], dem) < _TINH_CO)]
    # Lệch cỡ hao hụt thì đôi nào cũng ghép được. Không có cặp nào rõ hơn thì hỏi đúng MỘT đôi hợp lý nhất, phần còn lại để ở danh sách đếm lại.
    cap = sorted(ro, key=lambda x: x[:4]) or sorted(cap, key=lambda x: (x[4].thuong, *x[:4]))[:1]

    def lay(toi_hang: int) -> None:
        for hang, _, a, b, c in cap:
            if hang <= toi_hang and a in thieu and b in thua:
                ra.append(c)
                del thieu[a], thua[b]

    # Mã khách hỏi mà chưa có cặp rõ thì được chọn trước mã khác: không để mã nó cần bị ghép mất vào một đôi của hai mã chẳng ai hỏi.
    ro_roi = {m for _, _, a, b, c in cap if c.khop or c.doi_bao_bi for m in (a, b)}
    rieng: list[CapMa] = []
    for m in ma_hoi:
        con = {k: d for k, d in (*thieu.items(), *thua.items()) if k == m or k not in ro_roi}
        if m not in con or m in ro_roi:
            continue
        cua_no = [x for x in cap if (x[2], x[3]) in hiem and m in (x[2], x[3]) and x[2] in con and x[3] in con]
        x = min(cua_no, key=lambda x: (hiem[x[2], x[3]], *x[:4]))[4] if cua_no else _cap_cho_ma_hoi(dm, m, con)
        if x is not None:
            rieng.append(x)
            del thieu[x.so_ghi_thua], thua[x.so_ghi_thieu]
    for hang, _, a, b, c in sorted(cap, key=lambda x: (hiem.get((x[2], x[3]), 0.0), *x[:4])):
        if (a, b) in hiem and a in thieu and b in thua:
            ra.append(c)
            del thieu[a], thua[b]
    lay(0)
    for mot, nhieu, mot_la_thieu in ((thieu, thua, True), (thua, thieu, False)):
        for m in sorted(mot, key=lambda x: -abs(mot[x])):
            mot_cap = min((abs(1 - _luong_quy_ra(dm, b, thua_dau[b]) / _luong_quy_ra(dm, a, thieu_dau[a]))
                           for hang, _, a, b, c in cap if hang == 1 and m in (a, b) and a in thieu and b in thua), default=1.0)
            ds, sai = _nhieu_co_bao_bi(dm, m, mot[m], nhieu)
            if ds and sai < mot_cap:
                ra += _cap_nhieu_co(dm, m, mot[m], {k: nhieu[k] for k in ds}, mot_la_thieu)
                for k in ds:
                    del nhieu[k]
                del mot[m]
    lay(1)
    for mot, nhieu, mot_la_thieu in ((thieu, thua, True), (thua, thieu, False)):
        for m in sorted(mot, key=lambda x: -abs(mot[x])):
            hai = _hai_ma_bu_mot(dm, m, mot[m], nhieu) if abs(mot[m]) > _SL_KHONG_TAM_THUONG else None      # 1 + 1 = 2 thì ở kho nào cũng gặp
            if hai is None or min(abs(nhieu[k]) for k in hai) < _SL_KHONG_TAM_THUONG:      # 2 + 2 = 4 cũng vậy
                continue
            nho = min(abs(nhieu[k]) for k in hai)
            chac = nho > HAO_HUT and not any(abs(d) >= nho - _QTY_TOL for x, d in (*thieu.items(), *thua.items()) if x not in (m, *hai))
            chac = chac and not any(dem_chua_du(*((m, k) if mot_la_thieu else (k, m)), abs(nhieu[k])) for k in hai)
            for k in hai:
                a, b = (m, k) if mot_la_thieu else (k, m)
                ra.append(CapMa(a, b, abs(nhieu[k]), dm.giong(m, k), khop=chac, ly_do=("một mã bù đúng bằng tổng của hai mã kia",)))
                del nhieu[k]
            del mot[m]
    lay(6)
    # Kho nào cũng có vài mã mất một, dư hai. Nêu một đôi nhỏ là đáng hỏi, nêu ba đôi nhỏ là bắt thủ kho đi tìm chuyện không có; phần kia nằm ở danh sách đếm lại.
    # Kho đang có chuyện lớn hơn thì đôi nào khó là tình cờ vẫn được nêu; kho chỉ toàn lệch vặt thì không.
    co_chuyen = any(abs(d) > HAO_HUT + _QTY_TOL for m, d in lech.items() if m in dm.dong)
    def doi_yeu(c: CapMa) -> bool:
        """Đôi mà kho hao hụt tự nhiên cũng ra được: hai số nhỏ, hoặc hai tên khác hẳn nhau, hoặc chỉ bù một phần, mà không phiếu nào làm chứng."""
        if c.doi_bao_bi:        # một bao to hụt, hai bao nhỏ dư: chiết thật ra vậy, đếm lệch một, hai cái cũng ra vậy
            return max(abs(lech[c.so_ghi_thua]), abs(lech[c.so_ghi_thieu])) <= HAO_HUT + _QTY_TOL
        if co_chuyen and hiem.get((c.so_ghi_thua, c.so_ghi_thieu), 1.0) < _HIEM_THEM:
            return False
        du = abs(abs(lech[c.so_ghi_thua]) - abs(lech[c.so_ghi_thieu]))
        it_dau_hieu = dm.giong(c.so_ghi_thua, c.so_ghi_thieu) < NGUONG_GIONG or du > HAO_HUT + _QTY_TOL
        return c.so_luong <= HAO_HUT + _QTY_TOL or (it_dau_hieu and ((dm.dau_vet.ti_so(c.so_ghi_thua, c.so_ghi_thieu, c.so_luong) or 0.0) if dm.dau_vet is not None else 0.0) < _PHIEU_RO)

    yeu = [*rieng, *(c for c in ra if not c.khop and doi_yeu(c))]
    # Một thùng chiết ra hai cỡ chai là một chuyện, giữ cả hai dòng.
    bo = [c for c in yeu[1:] if not (c.doi_bao_bi and {c.so_ghi_thua, c.so_ghi_thieu} & {yeu[0].so_ghi_thua, yeu[0].so_ghi_thieu})]
    return [*rieng, *(c for c in ra if c not in bo)]


def _luong_quy_ra(dm: DanhMuc, ma: str, sl: float) -> float:
    """Số bao bì -> số lít hoặc kg. Chỉ gọi với mã đã đọc được dung tích."""
    return abs(sl) * (dm.mot_don_vi(ma)[0] or 0.0)


def _nhieu_co_bao_bi(dm: DanhMuc, ma: str, lech: float, kia: dict[str, float]) -> tuple[list[str], float]:
    """
    Một phuy chiết ra cả can 20 lít lẫn can 5 lít: MỌI cỡ của cùng thứ hàng đang lệch ngược chiều, cộng lít lại thì bằng phuy.

    Lấy hết các cỡ chứ không chọn vài cỡ cho vừa số: chọn được thì kiểu gì cũng có một nhóm vừa. Trả (các mã kia, sai số tương đối).
    """
    v, dv = dm.mot_don_vi(ma)
    if not v:
        return [], 1.0
    ds = [k for k in kia if dm.cung_goc(ma, k) and dm.mot_don_vi(k)[1] == dv and dm.mot_don_vi(k)[0]]
    co = [dm.mot_don_vi(k)[0] or 0.0 for k in ds]
    if len(ds) < 2 or not (max(co) < v or min(co) > v):
        return [], 1.0
    a, b = _luong_quy_ra(dm, ma, lech), sum(_luong_quy_ra(dm, k, kia[k]) for k in ds)
    sai = abs(a - b) / max(a, b)
    return (sorted(ds, key=lambda k: (-(dm.mot_don_vi(k)[0] or 0.0), k)), sai) if sai <= _SAI_SO_DOI_BAO_BI else ([], 1.0)


def _cap_nhieu_co(dm: DanhMuc, ma: str, lech: float, kia: dict[str, float], mot_la_thieu: bool) -> list[CapMa]:
    v, dv = dm.mot_don_vi(ma)
    chu = "lít" if dv == "l" else "kg"
    kem = ", ".join(f"{_luong_quy_ra(dm, k, x):g}" for k, x in kia.items())
    tong = f"{sum(_luong_quy_ra(dm, k, x) for k, x in kia.items()):g}"
    ly_do = f"cùng thứ hàng, {'thiếu' if mot_la_thieu else 'thừa'} {_luong_quy_ra(dm, ma, lech):g} {chu} bao bì {v:g} {chu}, {'thừa' if mot_la_thieu else 'thiếu'} {tong} {chu} ở {len(kia)} bao bì kia ({kem})"
    return [CapMa(ma, k, _luong_quy_ra(dm, k, x) / (v or 1.0), dm.giong(ma, k), doi_bao_bi=True, ly_do=(ly_do,)) if mot_la_thieu
            else CapMa(k, ma, abs(x), dm.giong(ma, k), doi_bao_bi=True, ly_do=(ly_do,)) for k, x in kia.items()]


def _hai_ma_bu_mot(dm: DanhMuc, ma: str, lech: float, kia: dict[str, float]) -> Optional[tuple[str, str]]:
    gan = [k for k in kia if dm.giong(ma, k) >= NGUONG_GIONG]
    tot: Optional[tuple[float, str, str]] = None
    for i, x in enumerate(gan):
        for y in gan[i + 1:]:
            if abs(kia[x] + kia[y] + lech) <= _QTY_TOL:
                diem = dm.giong(ma, x) + dm.giong(ma, y)
                if tot is None or diem > tot[0]:
                    lon, nho = sorted((x, y), key=lambda k: -abs(kia[k]))
                    tot = (diem, lon, nho)
    return None if tot is None else (tot[1], tot[2])


def anh_em_theo_lech(dm: DanhMuc, ma: str, lech: float, toi_da: int = 2) -> list[str]:
    """
    Đã biết `ma` lệch bao nhiêu (đếm trừ sổ) mà chưa biết lẫn với mã nào: mã nào nên đếm tiếp. Có sổ chi tiết thì xếp bằng tên cộng dấu vết phiếu,
    không có thì xếp như `anh_em`. Mã kia phải lệch ngược chiều, nên `ma` thừa thì mã kia phải còn đủ hàng trên sổ để mà thiếu.
    """
    if ma not in dm.dong or abs(lech) <= _QTY_TOL:
        return []
    con = [k for k in dm.dong if k != ma and (lech < 0 or dm.dong[k].closing_qty >= lech - _QTY_TOL)]
    if dm.dau_vet is None or dm.dau_vet.ti_so(ma, ma, abs(lech)) is None:
        duoc = set(con)
        return [k for k in anh_em(dm, ma, len(dm.dong)) if k in duoc][:toi_da]
    diem = {k: dm.giong(ma, k) + _CANH_NHAU * dm.canh_nhau(ma, k) + _NANG_BAO_BI_DEM * dm.bao_bi_gan(ma, k) + (dm.cong_phieu_lech(ma, k, -lech, None) if lech < 0 else dm.cong_phieu_lech(k, ma, None, lech))[0] for k in con}
    if lech < 0:
        diem = {k: v + math.log(dm.dau_vet.so_tung_am(k, -lech)) / _TEN_SO_VOI_PHIEU for k, v in diem.items()}
    return sorted(con, key=lambda k: (-diem[k], k))[:toi_da]


def anh_em(dm: DanhMuc, ma: str, toi_da: int = 2) -> list[str]:
    """
    Các mã dễ nhầm với `ma` nhất, để đếm cùng lúc. Hai cách nhìn xen kẽ nhau: cùng số hiệu, kể cả khi tên giống dưới ngưỡng ("6205-2RS" với "6205-ZZ" chỉ giống 0,44),
    và tên giống nhất. Không để số hiệu chiếm hết chỗ: "100 yard", "3x120", "DN100" cũng là số chung mà cả kho cùng mang.
    """
    if ma not in dm.dong:
        return []
    muc = dm.hang_giong(ma)
    theo_ten = sorted((k for k in dm.dong if k != ma), key=lambda k: (-muc[k], k))
    cung_so = [k for k in theo_ten if _chung_so_hieu(dm, ma, k) or cung_ho(dm, ma, k)]
    giong = [k for k in theo_ten if dm.giong(ma, k) >= NGUONG_GIONG]
    xen_ke = [k for cap in zip_longest(cung_so[:_TOI_DA_CUNG_SO], giong) for k in cap if k is not None]
    return list(dict.fromkeys([*xen_ke, *cung_so]))[:toi_da]


__all__ = ["CapMa", "DaDem", "DanhMuc", "LECH_RO", "NGUONG_GIONG", "THUONG_TOI_THIEU", "anh_em", "anh_em_theo_lech", "cap_mot_ben", "cap_mot_ben_thieu", "cap_tu_so_dem", "cap_tu_ton_am", "cung_ho", "lech_vat", "quy_cach"]
