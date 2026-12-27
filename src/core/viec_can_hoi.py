"""
src/core/viec_can_hoi.py — gom mọi phát hiện thành VÀI VIỆC ĐÁNG HỎI, việc nặng nhất đứng trước. Code thuần, không mô hình (R1).

VÌ SAO CÓ MODULE NÀY
--------------------
Các phép soát trả về từng PHÁT HIỆN: một mã ghi nhầm đẻ ra bốn năm dòng (tồn âm, giá trị âm, giá vốn lệch, bán chậm). Chủ doanh nghiệp không đọc 26 dòng;
họ cần biết hỏi ai, hỏi câu gì, vì sao. Một VIỆC là một nguyên nhân nghi ngờ, có câu hỏi chép sẵn, và không kể lại cùng một chuyện hai lần.

BA NHÓM
    `so_can_sua`      con số trong sổ mâu thuẫn với chính nó hoặc với số đếm: phải mở phiếu
    `can_hoi`         có nghi vấn, có thể hoàn toàn bình thường
    `tin_kinh_doanh`  không phải lỗi sổ (giá vốn tăng, hàng nằm lâu); không cần hỏi kế toán

HAI LUẬT CÂU CHỮ
    1. Bảng tổng hợp không cho biết phiếu nào sai, nên mỗi việc kể đủ các nguyên nhân có thể, kể cả nguyên nhân do chính công ty (gửi chứng từ chậm).
       Chỉ `chac_chan = "khớp số đếm"` mới được nói hai con số bằng nhau; vẫn không nói phiếu nào sai.
    2. Câu hỏi viết để chuyển tiếp nguyên văn cho kế toán: hỏi, không buộc tội.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field, replace
from statistics import median, median_high, median_low
from typing import Any, Callable, Iterable, Mapping, Optional

from src.core.bieu_mau import _luong, _tien
from src.core.cap_ma_hang import (
    HAO_HUT,
    LECH_RO,
    THUONG_TOI_THIEU,
    CapMa,
    DaDem,
    DanhMuc,
    anh_em,
    anh_em_theo_lech,
    cap_mot_ben,
    cap_mot_ben_thieu,
    cap_tu_so_dem,
    cap_tu_ton_am,
    cung_ho,
    lech_vat,
)
from src.core.dau_vet_phieu import DauVet
from src.core.findings import MUC_DO
from src.core.inventory import InventoryLine, _don_gia_quy_doi, _gia_nhap_phi_ly
from src.core.kiem_ke import KiemKe, LechKho, khoa_ma, so_voi_so_sach
from src.core.utils import bo_dau

SO_CAN_SUA, CAN_HOI, TIN = "so_can_sua", "can_hoi", "tin_kinh_doanh"
_NHOM = (SO_CAN_SUA, CAN_HOI, TIN)
KHOP, NGHI = "khớp số đếm", "nghi"
KE_TOAN, THU_KHO = "kế toán", "người giữ kho"
_VIEC_KHO = frozenset({"nham_ma", "ton_am", "lech_kho", "doi_bao_bi", "chuyen_kho"})
KHO_TRUOC = "người giữ kho trước, rồi kế toán"      # hàng giao nhầm thì phiếu đúng: hỏi kế toán trước là quy lỗi oan
TOI_DA_MA_DEM = 10
TOI_DA_THUA_CHUA_DOI = TOI_DA_GIA_LIT = 3
TOI_DA_MA_GHEP = 500          # kho lệch nhiều mã hơn thế thì đôi nào cũng có thể bù nhau; ghép hết còn mất nhiều phút
_QTY_TOL = 0.01
_LECH_GIA_CHO_PHEP = 1.2    # giá nhập trôi vài phần trăm nên hệ số suy từ giá không tròn; hệ số suy từ số đếm mới tròn
_GIA_LIT_GAP = 3.0          # cùng thứ hàng mà giá một lít giữa hai bao bì chênh từ ba lần: bao bì nhỏ đắt hơn thật, nhưng không tới mức đó
_GIA_LIT_XA = 8.0           # rẻ hay đắt hơn mức giữa của cả bảng tám lần
_GOI_NHO = 0.5                   # chai phụ gia 180 ml đắt gấp mười dầu phuy tính theo lít là chuyện thường
_GIA_LIT_TOI_THIEU_MA = 5
_LECH_KHO_LON = 0.02        # tiền lệch kho từ 2% giá trị tồn thì là việc nặng; giả định hao hụt nửa năm của cửa hàng bán lẻ có thể tới 1%, chưa đo trên sổ thật
_MOT_MA_LON = 0.05         # một mã đắt chỉ hụt một, hai cái thì dễ là đếm sót: phải từ 5% giá trị tồn mới gọi là việc nặng; giả định, chưa đo trên sổ thật
_BAO_BI_DE_NHAM = 0.5       # mời đếm một cặp mã khi hai bao bì cùng cỡ hoặc gần cỡ; can 18 lít với phuy 200 lít thì không ai bốc nhầm
_DEM_LECH_VAT = 2.0          # thừa tới hai đơn vị thì nhờ đếm lại trước, kể cả mã tồn ít
_TOI_DA_NHO_DEM = 15         # nhắn người kho: kể tên tới chừng này mã, phần còn lại nằm trong bảng đối chiếu
_GIA_PHIEU_LA = 2.0          # phiếu nhập đắt hoặc rẻ từ chừng này lần các phiếu khác của cùng mã thì hỏi
_LECH_DON_VI_TOI_THIEU = 5.0
_LECH_DON_VI_PHAN = 0.3         # kho lệch từ ba phần mười số nhập: giá trôi trong kỳ không giải thích được chừng đó
_CUNG_SO_LAN = 1.4               # vài phiếu cùng ghi nhầm một kiểu thì đơn giá gấp nhau cùng một số lần, chênh nhau chừng này là do giá trôi
_TOI_DA_KE_THEM = 10
_SAI_SO_THEO_TIEN = 0.15
_ANH_EM_TOI_DA = 19            # hỏi về một mã thì đếm nó và tới chừng này mã dễ nhầm với nó
_MA_DAI = 4                  # mã ngắn hơn ("A1", "12") nằm trong tên là tình cờ
_TEN_DAI = 26          # ký tự; dài hơn thì từ lần nhắc thứ hai gọi bằng mã
_GIAO_NHAM = "Khách trả thì giao bù đúng mã trên phiếu; khách giữ thì lập lại phiếu xuất, có văn bản thoả thuận rồi điều chỉnh hoặc thay hoá đơn"
_DVT_CAT_LE = {"met", "m", "kg", "lit", "l", "m2", "cuon", "tam", "cay"}


@dataclass
class KetQuaViec:
    viec: list[dict[str, Any]] = field(default_factory=list)
    can_dem: list[dict[str, str]] = field(default_factory=list)       # {ma, ten, dvt, vi_sao}
    ma_chon_la: list[str] = field(default_factory=list)               # mã khách bảo đếm mà bảng không có
    lech: Optional[LechKho] = None


@dataclass
class KhoKhac:
    """Kho thứ hai của cùng công ty, đã có số đếm: để tách "chuyển kho quên ghi phiếu" khỏi "lẫn mã"."""

    ten: str
    lech: dict[str, float]          # số đếm trừ sổ, theo mã


def _viec(loai: str, nhom: str, muc_do: str, tieu_de: str, *, so_lieu: list[str], hoi_ai: str, cau_hoi: str, nguyen_nhan: list[str], ma: Iterable[str] = (),
          hoi_kho: str = "", cap_ma: Optional[list[dict[str, object]]] = None, chac_chan: str = NGHI, tien: Optional[float] = None, tien_la: str = "") -> dict[str, Any]:
    return {
        "loai": loai, "nhom": nhom, "muc_do": muc_do, "tieu_de": tieu_de, "so_lieu": so_lieu, "ma": list(dict.fromkeys(ma)), "cap_ma": cap_ma,
        "chac_chan": chac_chan, "tien": None if tien is None else round(tien), "tien_la": tien_la, "hoi_ai": hoi_ai, "hoi_kho": hoi_kho, "cau_hoi": cau_hoi, "nguyen_nhan": nguyen_nhan,
    }


def _sl(x: float, dvt: str) -> str:
    return f"{_luong(abs(x))} {dvt}".strip()


def _ten(d: InventoryLine) -> str:
    if not d.name:
        return d.code
    return d.name if len(d.code) >= _MA_DAI and khoa_ma(d.code) in khoa_ma(d.name) else f"{d.name} ({d.code})"          # "Vòng bi 6205-ZZ (6205-ZZ)" thì đọc hai lần một thứ


def _goi(d: InventoryLine) -> str:
    """Cách gọi từ lần nhắc thứ hai: tên dài thì gọi bằng mã, vì hai mã dễ nhầm có tên gần như một, lặp cả tên thì người đọc trả lời ngược."""
    return d.code if len(d.name or "") > _TEN_DAI else d.name or d.code


def _dem_cu(d: InventoryLine, lech: float) -> str:
    """Tên kèm số đã đếm lần trước. Không đưa số trên sổ: thấy số sổ thì người đếm dễ chép lại."""
    return f"{_ten(d)} lần trước đếm {_sl(d.closing_qty + lech, d.unit)}"


def _ds(ten: list[str], toi_da: int = 3) -> str:
    return ", ".join(ten[:toi_da]) + (f" và {len(ten) - toi_da} mã khác" if len(ten) > toi_da else "")


def gia_von(d: InventoryLine) -> Optional[float]:
    """
    Giá vốn MỘT đơn vị trên sổ: lấy từ tồn cuối, rồi giá đã xuất, rồi mới tới giá nhập hay giá đầu kỳ. Giá nhập không phải giá vốn.

    Mã có đơn giá nhập lạ thì giá vốn trên sổ đã bị kéo theo, nên lấy giá đầu kỳ.
    """
    if _gia_nhap_phi_ly(d):
        return d.opening_unit()
    if d.closing_value is not None and abs(d.closing_qty) > _QTY_TOL and d.closing_value / d.closing_qty > 0:
        return d.closing_value / d.closing_qty
    xuat = d.out_unit()
    return xuat if xuat is not None and xuat > 0 else _don_gia_quy_doi(d)[0]


def _sai_dvt(d: InventoryLine) -> str:
    """Kiểu ghi sai đơn vị tính hợp với ĐVT của chính mã đó: mã tính theo phuy mà hỏi "thùng thành chai" thì kế toán biết ngay là câu mẫu."""
    if not d.unit:
        return "Ghi sai đơn vị tính"
    lon = bo_dau(d.unit).strip(" .") in {"phuy", "can", "xo", "thung", "cuon", "bao", "kien", "pallet"}
    return f"Ghi sai đơn vị tính ({'số lẻ' if lon else 'số thùng, số hộp'} ghi thành {d.unit}, hoặc ngược lại)"


def _tien_hang(ds: Iterable[tuple[InventoryLine, float]]) -> Optional[float]:
    """Cộng số lượng × giá vốn. Không mã nào biết giá thì trả None (chưa biết), không trả 0."""
    co = [abs(sl) * g for d, sl in ds if (g := gia_von(d)) is not None]
    return sum(co) if co else None


# ---------------------------------------------------------------------------
# Kho: cặp mã nhầm, tồn âm, lệch kho
# ---------------------------------------------------------------------------

def _viec_cap_khop(nhom: list[CapMa], dong: dict[str, InventoryLine], lech: dict[str, float], ho: tuple[str, ...] = ()) -> dict[str, Any]:
    """Các cặp có SỐ ĐẾM chống lưng. Một mã bù cho hai mã thì cả hai cặp nằm chung một việc. `ho`: mã cùng họ cũng lệch mà chưa vào cặp nào."""
    c = nhom[0]
    thua, thieu = dong[c.so_ghi_thua], dong[c.so_ghi_thieu]
    ma = [*(m for x in nhom for m in (x.so_ghi_thua, x.so_ghi_thieu)), *ho]

    def ta(m: str) -> str:
        d = dong[m]
        return f"{_goi(d)}: sổ ghi {_luong(d.closing_qty)}, đếm được {_luong(d.closing_qty + lech[m])}, {'thừa' if lech[m] > 0 else 'thiếu'} {_sl(lech[m], d.unit)}."

    so_lieu = [ta(m) for m in dict.fromkeys(ma)]
    tien = _tien_hang((dong[x.so_ghi_thua], x.so_luong) for x in nhom)
    tien_la = "giá vốn của số hàng lệch, không phải tiền mất"
    if c.doi_bao_bi:
        lon, nho = list(dict.fromkeys(x.so_ghi_thua for x in nhom)), list(dict.fromkeys(x.so_ghi_thieu for x in nhom))
        phieu = (f"Nếu đúng thì phiếu còn thiếu là: xuất {' và '.join(f'{_sl(lech[m], dong[m].unit)} {m}' for m in lon)}, "
                 f"nhập {' và '.join(f'{_sl(lech[m], dong[m].unit)} {m}' for m in nho)}.")
        # Một bao đếm sót giữa trăm bao, cạnh một lần nhầm mã khác, cũng ra y như đã chiết. Mới đếm một phần kho thì vài đơn vị đã là chưa rõ; đếm cả kho thì thiếu hai phuy trên bảy phuy không phải đếm sót.
        it = min(ma, key=lambda k: abs(lech[k]))
        chua_ro = lech_vat(dong[it], lech[it]) or (abs(lech[it]) <= _DEM_LECH_VAT + _QTY_TOL and any(m not in lech for m in dong))
        # Chỗ khác trong kho tự nhiên cũng lệch cỡ đó thì đây có thể chỉ là hao hụt. Hai mã đã bù nhau đúng bằng thì có lý do riêng, không tính.
        bu = {-round(x, 2) for x in lech.values() if abs(x) > LECH_RO / 2}
        chua_ro = chua_ro or any(m not in ma and m in dong and round(x, 2) not in bu and abs(x) >= max(abs(lech[k]) for k in ma) for m, x in lech.items())
        return _viec(
            "doi_bao_bi", SO_CAN_SUA, "trung bình", f"Nghi đã chiết {_ds([dong[m].name or m for m in lon])} sang {_ds([dong[m].name or m for m in nho])} mà chưa lập phiếu",
            so_lieu=[*so_lieu, c.ly_do[0].capitalize() + ".", phieu], ma=ma, cap_ma=[x.ra_dict() for x in nhom], tien=tien, tien_la=tien_la, hoi_ai=THU_KHO,
            chac_chan=NGHI if chua_ro else KHOP,
            cau_hoi=f"Trong kỳ kho có mở {_ds([_ten(dong[m]) for m in lon])} để chiết hoặc đóng lại thành {_ds([_ten(dong[m]) for m in nho])} không? Nếu có thì gửi kế toán số lượng để lập phiếu chuyển đổi.",
            nguyen_nhan=["Mở bao bì lớn chiết ra bao bì nhỏ (hoặc gộp lại) mà chưa lập phiếu xuất và phiếu nhập", "Phiếu ghi nhầm giữa hai loại bao bì"])
    khop, mot_cap = all(x.khop for x in nhom) and not ho, len(nhom) == 1 and not ho
    if not khop and not mot_cap:
        thieu_ca, thua_ca = -sum(lech[m] for m in set(ma) if lech[m] < 0), sum(lech[m] for m in set(ma) if lech[m] > 0)
        so_lieu.append(f"Cộng cả nhóm: thiếu {_luong(thieu_ca)}, thừa {_luong(thua_ca)}, còn lệch {_luong(abs(thua_ca - thieu_ca))}.")
    ten_thua, ten_thieu, goi_thua, goi_thieu = thua.name or thua.code, thieu.name or thieu.code, _goi(thua), _goi(thieu)
    if khop and mot_cap:
        lech_chu = f"{_ten(thua)} thiếu {_sl(c.so_luong, thua.unit)} còn {_ten(thieu)} thừa đúng {_sl(c.so_luong, thieu.unit)}"
        gia_a, gia_b = gia_von(thua), gia_von(thieu)
        if gia_a and gia_b:
            so_lieu.append(f"Nếu nhầm ở phiếu xuất thì sửa xong, tổng tiền hàng tồn chỉ đổi khoảng {_tien(round(c.so_luong * abs(gia_a - gia_b)))} đ, là chênh giá vốn giữa hai mã.")
    else:
        lech_chu = "; ".join(f"{_ten(dong[m])} {'thừa' if lech[m] > 0 else 'thiếu'} {_sl(lech[m], dong[m].unit)}" for m in dict.fromkeys(ma))
    if all(x.vat for x in nhom):
        ten = " và ".join(_dem_cu(dong[m], lech[m]) for m in dict.fromkeys(ma))
        return _viec("nham_ma", SO_CAN_SUA, "trung bình", f"Đếm lại {ten_thua} và {ten_thieu}: lệch ngược nhau {_sl(c.so_luong, thua.unit)}", ma=ma, cap_ma=[x.ra_dict() for x in nhom],
                     so_lieu=[*so_lieu, "Lệch một, hai đơn vị thì hay gặp nhất là đếm sót, nên đếm lại trước khi hỏi ai."], tien=tien, tien_la=tien_la, hoi_ai=THU_KHO,
                     cau_hoi=f"Đếm lại giúp {ten}. Nếu vẫn ra số cũ thì trong kỳ có lần nào giao lẫn hoặc xếp lẫn hai mã này không?",
                     nguyen_nhan=["Đếm sót hoặc đếm dư", "Giao lẫn, xếp lẫn hoặc ghi phiếu lẫn giữa hai mã này", "Hai chuyện riêng tình cờ lệch ngược nhau"])
    return _viec(
        "nham_ma", SO_CAN_SUA, "cao" if khop else "trung bình",
        f"Nghi lẫn giữa hai mã {ten_thua} và {ten_thieu}" if mot_cap else f"Nghi lẫn mã giữa {_ds([dong[m].name or m for m in dict.fromkeys(ma)])}",
        so_lieu=so_lieu if (khop and mot_cap) or (not khop and len(set(ma)) > 2) else [*so_lieu, c.ly_do[0].capitalize() + "."], ma=ma, cap_ma=[x.ra_dict() for x in nhom], chac_chan=KHOP if khop else NGHI, tien=tien, tien_la=tien_la, hoi_ai=KHO_TRUOC,
        hoi_kho=f"Kho đếm {lech_chu} so với sổ. Đếm lại giúp cho chắc; nếu vẫn vậy thì trong kỳ có lần nào " + (f"đơn ghi {goi_thieu} mà giao {goi_thua}, hoặc nhận hàng về mà xếp lẫn hai mã này không?" if mot_cap else "giao lẫn hoặc xếp lẫn giữa các mã này không?"),
        cau_hoi=f"Kho đếm thì {lech_chu} so với sổ. Nếu bên kho xem lại mà không phải giao nhầm hàng, anh/chị xem giúp trong kỳ có phiếu xuất hoặc phiếu nhập nào ghi lẫn giữa các mã này không?",
        nguyen_nhan=[f"Kho giao nhầm: đơn và phiếu ghi {goi_thieu}, kho lấy {goi_thua}. {_GIAO_NHAM}" if mot_cap
                     else f"Kho giao nhầm giữa các mã này trong khi đơn và phiếu ghi đúng. {_GIAO_NHAM}",
                     *([f"Phiếu xuất ghi nhầm: giao {goi_thua} mà phiếu ghi {goi_thieu}, xem luôn hoá đơn bán", f"Phiếu nhập ghi nhầm: nhận {goi_thieu} mà phiếu ghi {goi_thua}"] if mot_cap
                       else ["Phiếu xuất hoặc phiếu nhập ghi nhầm giữa các mã này"]),
                     "Hai chuyện riêng tình cờ lệch ngược nhau (đếm sót, phiếu chưa ghi)"])


def _viec_ton_am(b: InventoryLine, ung_vien: list[CapMa], dong: dict[str, InventoryLine], lech: Optional[float], tien: Optional[float]) -> dict[str, Any]:
    am = _sl(b.closing_qty, b.unit)
    so_lieu = [f"{_goi(b)}: đầu kỳ {_luong(b.opening_qty)}, nhập {_luong(b.in_qty)}, xuất {_luong(b.out_qty)}, cuối kỳ âm {am}."]
    tien_la, tim, da_giao, hoi_kho = "giá vốn phần âm", "", [], ""
    if (gia := gia_von(b)) is not None:
        tien = abs(b.closing_qty) * gia
    if lech is not None:
        con = b.closing_qty + lech
        so_lieu.append(f"Đếm thực tế còn {_sl(con, b.unit)}, vậy sổ đang thiếu {_sl(lech, b.unit)} so với kho.")
        am += f", trong khi kho đếm còn {_sl(con, b.unit)}"
        tien = None if gia is None else abs(lech) * gia
        tien_la, tim = f"giá vốn của {_sl(lech, b.unit)} sổ đang thiếu, không phải tiền mất", f" Tổng cộng chênh {_sl(lech, b.unit)}."
        if con > _QTY_TOL:
            da_giao = ["Đã xuất kho trên sổ mà khách chưa lấy hàng"]
            hoi_kho = (f"Sổ ghi {_ten(b)} đã hết và còn âm, mà kho đếm có {_sl(con, b.unit)}. Trong đó có hàng khách đã mua mà chưa lấy, hàng gửi hộ, "
                       "hay hàng về mà chưa đưa phiếu giao hàng cho kế toán không?")
    chung = ["Phiếu nhập chưa vào sổ, kể cả vì công ty gửi hoá đơn chậm", "Khách trả hàng mà chưa nhập lại", *da_giao, _sai_dvt(b)]
    if not ung_vien or ung_vien[0].yeu:
        # Mã giống nhất đã đếm và khớp sổ: hỏi thiếu phiếu nhập trước, mã kém giống hơn chỉ nhắc kèm.
        for c in ung_vien[:1]:
            so_lieu.append(f"Mã giống nó nhất đã đếm và khớp sổ. Còn {_ten(dong[c.so_ghi_thua])} hơi giống mà chưa đếm.")
            chung.append(f"Phiếu xuất ghi lẫn với {_ten(dong[c.so_ghi_thua])}, ít khả năng hơn")
        return _viec("ton_am", SO_CAN_SUA, "cao", f"Sổ ghi {b.name or b.code} âm {am}", so_lieu=so_lieu, ma=[b.code, *(c.so_ghi_thua for c in ung_vien[:1])],
                     cap_ma=[c.ra_dict() for c in ung_vien] or None, tien=tien, tien_la=tien_la, hoi_ai=KHO_TRUOC if hoi_kho else KE_TOAN, hoi_kho=hoi_kho,
                     cau_hoi=f"Sổ đang ghi {_ten(b)} âm {am}. Anh/chị xem giúp có phiếu nhập nào của mã này chưa vào sổ, phiếu xuất nào ghi nhầm mã hoặc sai đơn vị tính không?{tim} "
                             "Thiếu chứng từ nào thì báo công ty tìm.",
                     nguyen_nhan=[chung[0], *([] if ung_vien else ["Phiếu xuất ghi nhầm mã"]), *chung[1:]])
    a = dong[ung_vien[0].so_ghi_thua]
    so_lieu.append("Mã dễ nhầm với nó mà sổ còn đủ hàng: " + "; ".join(f"{_ten(dong[c.so_ghi_thua])} còn {_sl(dong[c.so_ghi_thua].closing_qty, dong[c.so_ghi_thua].unit)}" for c in ung_vien) + ".")
    ten_uv = " hay ".join(_ten(dong[c.so_ghi_thua]) for c in ung_vien)
    if ung_vien[0].doi_bao_bi:
        lon = [dong[c.so_ghi_thua] for c in ung_vien if c.doi_bao_bi]
        ten_lon = " hay ".join(_ten(d) for d in lon)
        khac = [dong[c.so_ghi_thua] for c in ung_vien if not c.doi_bao_bi]
        so_lieu[-1] = (f"Cùng thứ hàng, bao bì lớn hơn mà sổ còn: {'; '.join(f'{_ten(d)} còn {_sl(d.closing_qty, d.unit)}' for d in lon)}."
                       + (f" Mã dễ nhầm mà sổ còn đủ hàng: {'; '.join(f'{_ten(d)} còn {_sl(d.closing_qty, d.unit)}' for d in khac)}." if khac else ""))
        return _viec("doi_bao_bi", SO_CAN_SUA, "cao", f"Sổ ghi {b.name or b.code} âm {am}, có thể đã mở {a.name or a.code} ra bán lẻ mà chưa lập phiếu", so_lieu=so_lieu,
                     ma=[b.code, *(c.so_ghi_thua for c in ung_vien)], cap_ma=[c.ra_dict() for c in ung_vien], tien=tien, tien_la=tien_la, hoi_ai=KHO_TRUOC,
                     hoi_kho=f"Sổ ghi {_ten(b)} đã xuất quá số đang có. Trong kỳ kho có mở {ten_lon} để chiết, cắt hay bán lẻ thành mã này không? Nếu có thì mở mấy cái?",
                     cau_hoi=f"Sổ đang ghi {_ten(b)} âm {am}. Anh/chị xem giúp đã có phiếu xuất {ten_lon} và nhập {_ten(b)} cho những lần kho mở bao bì lớn bán lẻ chưa? "
                             f"Nếu không phải thì có phiếu nào ghi nhầm sang mã này, hay phiếu nhập nào chưa vào sổ?{tim} Thiếu chứng từ nào thì báo công ty tìm.",
                     nguyen_nhan=["Mở bao bì lớn chiết, cắt ra bán lẻ mà chưa lập phiếu xuất và phiếu nhập", f"Phiếu xuất ghi nhầm mã với {' hoặc '.join(_goi(dong[c.so_ghi_thua]) for c in ung_vien)}", *chung])
    hoi_kho = hoi_kho or f"Sổ ghi {_ten(b)} đã xuất quá số đang có. Trong kỳ có lần nào đơn ghi mã này mà giao {ten_uv} không, hay có hàng mã này về mà chưa đưa phiếu giao hàng cho kế toán không?"
    return _viec("nham_ma", SO_CAN_SUA, "cao", f"Sổ ghi {b.name or b.code} âm {am}, có thể lẫn mã với {a.name or a.code}", so_lieu=so_lieu,
                 ma=[b.code, *(c.so_ghi_thua for c in ung_vien)], cap_ma=[c.ra_dict() for c in ung_vien], tien=tien, tien_la=tien_la, hoi_ai=KHO_TRUOC, hoi_kho=hoi_kho,
                 cau_hoi=f"Sổ đang ghi {_ten(b)} âm {am}. Anh/chị xem giúp có phiếu xuất nào thật ra là {ten_uv} mà ghi nhầm sang mã này không? "
                         f"Nếu không phải thì có phiếu nhập nào của mã này chưa vào sổ?{tim} Thiếu chứng từ nào thì báo công ty tìm.",
                 nguyen_nhan=[f"Phiếu xuất ghi nhầm mã với {' hoặc '.join(_goi(dong[c.so_ghi_thua]) for c in ung_vien)}", *chung])


def _viec_sai_don_vi(d: InventoryLine, lech: float) -> Optional[dict[str, Any]]:
    """
    Đơn giá nhập gấp k lần giá cũ VÀ kho đếm lệch đúng bằng số nhập × (k − 1): mua theo thùng mà ghi số lượng theo chai (hoặc ngược lại).

    Hai dấu vết độc lập cùng chỉ một hệ số thì đây là MỘT việc, không phải "đơn giá lạ" cộng thêm "kho thừa, có thể lẫn mã".
    """
    if not _gia_nhap_phi_ly(d) or d.in_qty <= _QTY_TOL or d.in_qty + lech <= _QTY_TOL:
        return None
    dau, nhap, k = d.opening_unit(), d.in_unit(), (d.in_qty + lech) / d.in_qty
    to = max(k, 1 / k)
    if dau is None or nhap is None or to < 2 or abs(to - round(to)) > 0.02 * to or not 1 / _LECH_GIA_CHO_PHEP < (nhap / dau) / k < _LECH_GIA_CHO_PHEP:
        return None
    he_so, dvt, dung = round(to), d.unit or "đơn vị", d.in_qty + lech
    tien = None
    if d.opening_value is not None and d.in_value is not None and d.out_value is not None and d.opening_qty + dung > _QTY_TOL and d.out_qty > _QTY_TOL:
        tien = abs(d.out_value - d.out_qty * (d.opening_value + d.in_value) / (d.opening_qty + dung))
    lon = "cuộn" if bo_dau(dvt).strip(" .") in {"m", "met", "m2"} else "thùng"
    kieu = f"mỗi {lon} có {he_so} {dvt}, mà phiếu nhập ghi số {lon} thành số {dvt}" if k > 1 else f"cứ {he_so} đơn vị lẻ mới bằng 1 {dvt}, mà phiếu nhập ghi số lẻ thành số {dvt}"
    lech_chu = f"{'thừa' if lech > 0 else 'thiếu'} {_sl(lech, d.unit)}"
    phep = (f"{_luong(d.in_qty)} {lon} × {he_so} = {_luong(d.in_qty * he_so)} {dvt}" if k > 1 else f"{_luong(d.in_qty)} : {he_so} = {_luong(d.in_qty / he_so)} {dvt}") + f", sổ ghi {_luong(d.in_qty)}"
    return _viec("sai_don_vi", SO_CAN_SUA, "cao", f"{d.name or d.code}: xem lại đơn vị tính ở phiếu nhập, lệch đúng {he_so} lần", ma=[d.code], chac_chan=KHOP, tien=tien,
                 tien_la="" if tien is None else f"nếu đúng {_luong(d.in_qty)} là số {lon if k > 1 else 'lẻ'} thì giá vốn hàng đã xuất đang ghi {'cao' if k > 1 else 'thấp'} hơn chừng này, theo bình quân cả kỳ", hoi_ai=KE_TOAN,
                 so_lieu=[f"Kho đếm {lech_chu} so với sổ, khớp với việc {kieu}: {phep}.", "Tổng tiền nhập có thể vẫn đúng, sai ở số lượng và giá một đơn vị."],
                 cau_hoi=f"{_ten(d)} trong kỳ nhập {_luong(d.in_qty)} {dvt}, giá {_d(nhap)} một {dvt}, trong khi giá đầu kỳ {_d(dau)}, còn kho đếm {lech_chu}. "
                         f"Anh/chị xem giúp hoá đơn mua: có phải {_luong(d.in_qty)} là số {lon if k > 1 else 'lẻ'} chứ không phải số {dvt} không?",
                 nguyen_nhan=["Phiếu nhập ghi sai đơn vị tính", "Gõ sai đơn giá, và kho lệch vì một chuyện khác"])


def _viec_sai_don_vi_mot_phieu(d: InventoryLine, lech: float) -> Optional[dict[str, Any]]:
    """
    Nhập nhiều lần mà chỉ MỘT lần ghi số thùng thành số chai: giá nhập bình quân che mất hệ số. Nhưng TIỀN nhập vẫn ghi đúng, nên tiền nhập chia giá đầu kỳ
    phải ra đúng số hàng thật đã về = số nhập trên sổ + phần kho lệch. Phần lệch phải lớn so với số nhập, không thì giá trôi vài phần trăm cũng khớp được.
    """
    dau = d.opening_unit()
    if not dau or d.in_value is None or d.in_qty <= _QTY_TOL or abs(lech) < max(_LECH_DON_VI_TOI_THIEU, _LECH_DON_VI_PHAN * d.in_qty) or d.in_qty + lech <= _QTY_TOL:
        return None
    theo_tien = d.in_value / dau
    if abs(theo_tien - d.in_qty - lech) > _SAI_SO_THEO_TIEN * abs(lech):
        return None
    dvt = d.unit or "đơn vị"
    lech_chu = f"{'thừa' if lech > 0 else 'thiếu'} {_sl(lech, d.unit)}"
    return _viec("sai_don_vi", SO_CAN_SUA, "cao", f"{d.name or d.code}: xem lại đơn vị tính ở một phiếu nhập", ma=[d.code], chac_chan=NGHI, tien=_tien_hang([(d, lech)]),
                 tien_la="giá vốn của số hàng lệch, không phải tiền mất", hoi_ai=KE_TOAN,
                 so_lieu=[f"Trong kỳ sổ ghi nhập {_luong(d.in_qty)} {dvt}, nhưng tiền nhập chia theo giá đầu kỳ {_d(dau)} thì ra khoảng {_luong(round(theo_tien))} {dvt}. Kho đếm {lech_chu}, khớp với chênh lệch đó."],
                 cau_hoi=f"{_ten(d)}: tiền nhập trong kỳ đủ mua khoảng {_luong(round(theo_tien))} {dvt} mà sổ chỉ ghi nhập {_luong(d.in_qty)}, còn kho đếm {lech_chu}. Anh/chị xem giúp có phiếu nhập nào ghi số thùng thành số {dvt} không?"
                 if lech > 0 else f"{_ten(d)}: sổ ghi nhập {_luong(d.in_qty)} {dvt} mà tiền nhập chỉ đủ mua khoảng {_luong(round(theo_tien))}, còn kho đếm {lech_chu}. Anh/chị xem giúp có phiếu nhập nào ghi số lẻ thành số {dvt} không?",
                 nguyen_nhan=["Một phiếu nhập ghi sai đơn vị tính", "Giá nhập đổi nhiều trong kỳ, và kho lệch vì một chuyện khác"])


def _phieu_sai_don_vi(d: InventoryLine, lech: float, phieu: list[tuple[float, float]]) -> Optional[tuple[list[int], float]]:
    """
    Những phiếu nhập giải thích trọn phần lệch bằng một lần ghi nhầm đơn vị: (thứ tự phiếu, đơn giá đúng). Xét từng phiếu trước, rồi mới xét nhiều phiếu cùng sai một kiểu.
    Nhiều phiếu thì phải cùng gấp nhau một số lần, và tính HẾT các phiếu lạ giá: bỏ bớt cho khớp số là gò.
    """
    dau, gia, cho_phep = d.opening_unit(), [t / s for s, t in phieu], _SAI_SO_THEO_TIEN * abs(lech)
    for i, (sl, _) in enumerate(phieu):
        kia = [g for j, g in enumerate(gia) if j != i] + ([dau] if dau else [])
        if kia and (goc := median(kia)) and max(gia[i] / goc, goc / gia[i]) >= 2 and abs(sl * (gia[i] / goc - 1) - lech) <= cho_phep:
            return [i], goc
    for goc in [dau] if dau else sorted(set(gia)) if len(gia) > 2 else []:         # mã mới không có giá đầu kỳ: phiếu sai có khi đông hơn phiếu đúng, nên thử mọi giá
        k = {i: g / goc for i, g in enumerate(gia) if max(g / goc, goc / g) >= 2}
        if len(k) < 2 or max(k.values()) > _CUNG_SO_LAN * min(k.values()):
            continue
        binh_thuong = [g for i, g in enumerate(gia) if i not in k]
        goc = median(binh_thuong) if binh_thuong else goc
        if abs(sum(phieu[i][0] * (gia[i] / goc - 1) for i in k) - lech) <= cho_phep:
            return list(k), goc
    return None


def _viec_sai_don_vi_theo_phieu(d: InventoryLine, lech: float, phieu: list[tuple[float, float]]) -> Optional[dict[str, Any]]:
    """Có sổ chi tiết: một hay vài phiếu nhập có đơn giá gấp k lần các phiếu kia (hoặc giá đầu kỳ), và phần kho lệch đúng bằng số nhập của các phiếu đó × (k − 1). `phieu`: (số lượng, tiền)."""
    if abs(lech) < _LECH_DON_VI_TOI_THIEU or (sai := _phieu_sai_don_vi(d, lech, phieu)) is None:
        return None
    vi_tri, goc = sai
    dvt, sl, tien = d.unit or "đơn vị", sum(phieu[i][0] for i in vi_tri), sum(phieu[i][1] for i in vi_tri)
    n, lech_chu = len(vi_tri), f"{'thừa' if lech > 0 else 'thiếu'} {_sl(lech, d.unit)}"
    mot = n == 1
    ta = f"Một phiếu nhập {_luong(sl)} {dvt} có giá {_d(tien / sl)} một {dvt}" if mot else f"{n} phiếu nhập, cộng lại {_luong(sl)} {dvt}, có giá khoảng {_d(tien / sl)} một {dvt}"
    return _viec("sai_don_vi", SO_CAN_SUA, "cao", f"{d.name or d.code}: xem lại đơn vị tính ở {'một' if mot else n} phiếu nhập", ma=[d.code], chac_chan=KHOP, tien=_tien_hang([(d, lech)]),
                 tien_la="giá vốn của số hàng lệch, không phải tiền mất", hoi_ai=KE_TOAN,
                 so_lieu=[f"{ta}, các lần khác khoảng {_d(goc)}. Kho đếm {lech_chu}, khớp với việc {'phiếu đó' if mot else 'các phiếu đó'} thật ra là {_luong(sl + lech)} {dvt}."],
                 cau_hoi=f"{_ten(d)}: có {ta[0].lower() + ta[1:]}, trong khi các lần khác khoảng {_d(goc)}, còn kho đếm {lech_chu}. "
                         f"Anh/chị xem giúp hoá đơn mua: {'phiếu đó' if mot else 'các phiếu đó'} có phải ghi {'số thùng' if lech > 0 else 'số lẻ'} thành số {dvt} không?",
                 nguyen_nhan=[f"{'Phiếu nhập đó' if mot else 'Các phiếu nhập đó'} ghi sai đơn vị tính", "Gõ sai đơn giá, và kho lệch vì một chuyện khác"])


def gia_phieu_la(phieu: list[tuple[float, float]], dau: Optional[float]) -> list[tuple[int, float]]:
    """
    Phiếu nhập có đơn giá lệch từ hai lần so với giá giữa của mã đó (kể cả giá đầu kỳ): (thứ tự phiếu, giá giữa).
    Cần ít nhất ba giá, và phải lệch với cả hai giá đứng giữa: nửa rẻ nửa đắt thì không biết bên nào lạ nên không nói.
    """
    gia = [t / s for s, t in phieu]
    moi = gia + ([dau] if dau else [])
    if len(moi) < 3:
        return []
    thap, cao = median_low(moi), median_high(moi)
    return [(i, median(moi)) for i, g in enumerate(gia) if all(not 1 / _GIA_PHIEU_LA < g / x < _GIA_PHIEU_LA for x in (thap, cao))]


def _viec_gia_phieu(dong: dict[str, InventoryLine], phieu_nhap: Mapping[str, list[tuple[float, float]]], bo: set[str]) -> list[dict[str, Any]]:
    """Giá bình quân cả kỳ không lộ ra phiếu lạ, nhưng từng phiếu thì lộ: ghi lẫn cuộn với ký, thùng với hộp, gõ sai số tiền. Có số đếm khớp thì đã là việc `sai_don_vi`."""
    la = [(dong[m], ds[i], goc) for m, ds in phieu_nhap.items() if m in dong and m not in bo for i, goc in gia_phieu_la(ds, dong[m].opening_unit())]
    if not la:
        return []
    la.sort(key=lambda x: (-abs(x[1][1] - x[1][0] * x[2]), x[0].code))
    ma = list(dict.fromkeys(d.code for d, _, _ in la))
    ke = [f"{_ten(d)}: một phiếu nhập {_sl(p[0], d.unit)} giá {_d(p[1] / p[0])}, các lần khác khoảng {_d(goc)}." for d, p, goc in la[:5]] + ([f"Còn {len(la) - 5} phiếu nữa."] if len(la) > 5 else [])
    ten = _ds([_ten(dong[m]) for m in ma], 5)
    return [_viec("gia_phieu_la", CAN_HOI, "trung bình", f"{len(la)} phiếu nhập có đơn giá khác hẳn các phiếu khác của cùng mã" if len(la) > 1 else f"{la[0][0].name or ma[0]}: một phiếu nhập có đơn giá khác hẳn", ma=ma,
                  so_lieu=ke, tien=sum(abs(p[1] - p[0] * goc) for _, p, goc in la), tien_la="chênh giữa tiền trên phiếu và số lượng nhân giá thường", hoi_ai=KE_TOAN,
                  cau_hoi=f"{ten}: có phiếu nhập giá gấp hoặc kém từ hai lần các phiếu khác của cùng mã. Anh/chị xem giúp hoá đơn mua: phiếu đó có ghi lẫn đơn vị tính (cuộn với ký, thùng với hộp) hay gõ sai số tiền không?",
                  nguyen_nhan=["Ghi lẫn đơn vị tính", "Gõ sai số lượng hoặc số tiền", "Giá mua lần đó thật sự khác (hàng khuyến mại, hàng loại hai)"])]


def _viec_chuyen_kho(lech: dict[str, float], dong: dict[str, InventoryLine], kia: KhoKhac) -> tuple[Optional[dict[str, Any]], dict[str, float]]:
    """
    Cùng một mã, kho này thiếu bao nhiêu thì kho kia thừa đúng bấy nhiêu (hoặc ngược lại): nghi chuyển kho mà quên ghi phiếu.

    Trả kèm {mã: phần lệch đã giải thích}, để phép tìm cặp mã nhầm không dùng lại. Chỉ nhận khi hai số bù nhau đúng bằng.
    """
    bu = {m: d for m, d in lech.items() if abs(d) > _QTY_TOL and abs(d + kia.lech.get(m, 0.0)) <= _QTY_TOL}
    if not bu:
        return None, {}
    ten_kia = kia.ten or "kho kia"
    ds = sorted(bu, key=lambda m: (-abs(bu[m]) * (gia_von(dong[m]) or 0), m))
    ke = [f"{_ten(dong[m])}: kho này {'thừa' if bu[m] > 0 else 'thiếu'} {_sl(bu[m], dong[m].unit)}, {ten_kia} {'thiếu' if bu[m] > 0 else 'thừa'} đúng bằng vậy." for m in ds[:5]]
    if len(ds) > 5:
        ke.append(f"Còn {len(ds) - 5} mã nữa cùng kiểu.")
    ten = _ds([dong[m].name or m for m in ds])
    return _viec("chuyen_kho", SO_CAN_SUA, "cao", f"Nghi chuyển kho mà chưa ghi phiếu: {ten}", so_lieu=ke, ma=ds, chac_chan=KHOP, tien=_tien_hang((dong[m], bu[m]) for m in ds),
                 tien_la="giá vốn của số hàng nằm khác kho, không phải tiền mất", hoi_ai=THU_KHO,
                 cau_hoi=f"Trong kỳ có lần nào chuyển {ten} giữa hai kho mà chưa ghi phiếu không? Có thì gửi kế toán ngày và số lượng để lập phiếu chuyển kho.",
                 nguyen_nhan=["Chuyển hàng giữa hai kho mà chưa lập phiếu", "Phiếu chuyển ghi ngược chiều hoặc ghi sai kho", "Phiếu nhập hoặc phiếu xuất chọn nhầm kho"]), bu


def _viec_thua_chua_doi(b: InventoryLine, ung_vien: list[CapMa], dong: dict[str, InventoryLine], thua: float) -> dict[str, Any]:
    """Đếm thừa mà mã anh em CHƯA đếm: chưa kết luận được gì, việc rẻ nhất là đếm nốt mã kia."""
    dem_duoc = f"{_ten(b)}: sổ ghi {_luong(b.closing_qty)}, đếm được {_luong(b.closing_qty + thua)}, thừa {_sl(thua, b.unit)}."
    kia = [dong[c.so_ghi_thua] for c in ung_vien]
    ten_uv = " hay ".join(_ten(d) for d in kia)
    vat, yeu = lech_vat(b, thua), all(c.yeu for c in ung_vien)
    kho_doan = ", chưa rõ vì sao" if yeu else f", đếm thêm {kia[0].name or kia[0].code} mới biết có lẫn mã không"
    ro = f"Nếu mã nào thiếu khoảng {_sl(thua, b.unit)} so với sổ thì " + (
        f"mới nghi có phiếu ghi nhầm giữa mã đó và {_ten(b)}; khớp cả thì tìm xem có hàng về hay khách trả nào chưa lập phiếu không." if yeu else f"nhiều khả năng có phiếu ghi nhầm giữa mã đó và {_ten(b)}.")
    viec = _viec("nham_ma", SO_CAN_SUA, "trung bình", f"Đếm lại {b.name or b.code}: kho thừa {_sl(thua, b.unit)}" if vat else f"Kho thừa {_sl(thua, b.unit)} {b.name or b.code}{kho_doan}",
                 so_lieu=[dem_duoc, ("Mã giống nó nhất đã đếm, khớp sổ, nên dễ là hàng về hay khách trả mà chưa lập phiếu. Còn mã hơi giống chưa đếm: " if yeu else "Mã dễ nhầm với nó mà chưa đếm: ") + "; ".join(f"{_ten(d)}, sổ còn {_sl(d.closing_qty, d.unit)}" for d in kia) + "."],
                 ma=[b.code, *(d.code for d in kia)], cap_ma=[c.ra_dict() for c in ung_vien], tien=_tien_hang([(b, thua)]), tien_la="giá vốn của số hàng lệch, không phải tiền mất", hoi_ai=THU_KHO,
                 cau_hoi=(f"Đếm lại giúp {_dem_cu(b, thua)}. Nếu vẫn ra số cũ thì đếm thêm" if vat else "Đếm thêm giúp") + f" {ten_uv}. {ro}",
                 nguyen_nhan=[*(["Đếm dư một, hai đơn vị"] if vat else []), f"Phiếu ghi nhầm giữa {_goi(b)} và {' hoặc '.join(_goi(d) for d in kia)}",
                              "Hàng đã về mà phiếu nhập hoặc hoá đơn mua chưa vào sổ", "Khách trả lại hàng mà chưa lập phiếu", *([] if vat else ["Đếm nhầm hoặc đếm hai lần"])])
    viec["chua_ro"] = True          # mã kia chưa đếm: bảng chia khoản lệch không được xếp mã này vào "nghi lẫn mã"
    return viec


def _viec_thieu_chua_doi(a: InventoryLine, ung_vien: list[CapMa], dong: dict[str, InventoryLine], thieu: float) -> dict[str, Any]:
    """Đếm thiếu nhiều mà mã anh em CHƯA đếm: đếm nốt mã kia rồi mới nghĩ tới mất hàng."""
    kia = [dong[c.so_ghi_thieu] for c in ung_vien]
    ten_uv = " hay ".join(_ten(d) for d in kia)
    viec = _viec("nham_ma", SO_CAN_SUA, "trung bình", f"Kho thiếu {_sl(thieu, a.unit)} {a.name or a.code}, đếm thêm {kia[0].name or kia[0].code} mới biết lẫn mã hay thiếu thật",
                 so_lieu=[f"{_ten(a)}: sổ ghi {_luong(a.closing_qty)}, đếm được {_luong(a.closing_qty - thieu)}, thiếu {_sl(thieu, a.unit)}.",
                          "Mã dễ nhầm với nó mà chưa đếm: " + "; ".join(f"{_ten(d)}, sổ còn {_sl(d.closing_qty, d.unit)}" for d in kia) + "."],
                 ma=[a.code, *(d.code for d in kia)], cap_ma=[c.ra_dict() for c in ung_vien], tien=_tien_hang([(a, -thieu)]), tien_la="giá vốn của số hàng lệch, chưa chắc là tiền mất", hoi_ai=THU_KHO,
                 cau_hoi=f"Đếm thêm giúp {ten_uv}. Nếu mã nào thừa khoảng {_sl(thieu, a.unit)} so với sổ thì nhiều khả năng có phiếu ghi nhầm giữa mã đó và {_ten(a)}; khớp cả thì tìm tiếp theo hướng thiếu hàng.",
                 nguyen_nhan=[f"Phiếu ghi nhầm giữa {_goi(a)} và {' hoặc '.join(_goi(d) for d in kia)}", "Hàng đã giao mà chưa lập phiếu xuất", "Đếm sót, hàng để chỗ khác", "Mất hoặc hỏng hàng"])
    viec["chua_ro"] = True          # như trên: chưa thấy mã nào thừa thì chưa được tính tiền vào "nghi lẫn mã"
    return viec


def _lech_lon(nhom: list[tuple[InventoryLine, float]], gia_tri_ton: float) -> bool:
    """
    Lệch đáng xem ngay hay không: cộng tiền của các mã lệch quá mức hao hụt, hoặc một mã đắt tự nó đã lớn hẳn.

    Vài chục mã mỗi mã hụt một, hai cái thì cộng lại cũng ra tiền, nhưng đó là hao vặt của cả kho, không phải một chuyện phải dò gấp. Số tiền vẫn ghi trong việc.
    """
    tien = [(abs(x), t) for d, x in nhom if (t := _tien_hang([(d, x)])) is not None]
    return gia_tri_ton > 0 and (sum(t for x, t in tien if x > HAO_HUT + _QTY_TOL) >= _LECH_KHO_LON * gia_tri_ton or any(t >= _MOT_MA_LON * gia_tri_ton for _, t in tien))


def _viec_lech_kho(con: dict[str, float], lech: dict[str, float], lk: LechKho, dong: dict[str, InventoryLine], gia_tri_ton: float) -> list[dict[str, Any]]:
    """
    Phần lệch không ghép được với mã nào: hàng thiếu, hàng thừa, và hàng thừa một hai đơn vị (đếm lại đã, chưa hỏi kế toán). Không bỏ im phần nào.

    `con` là phần còn lại sau khi ghép cặp, `lech` là độ lệch thật của mã đó: câu chữ luôn nói số đếm thật, kể cả khi một phần đã giải thích được.
    """
    def ta(d: InventoryLine, x: float) -> str:
        them = "" if abs(x - lech[d.code]) <= _QTY_TOL else f", trong đó {_sl(x, d.unit)} chưa ghép được với mã nào"
        return f"{_ten(d)}: sổ ghi {_luong(d.closing_qty)}, đếm được {_luong(d.closing_qty + lech[d.code])}, {'thiếu' if lech[d.code] < 0 else 'thừa'} {_sl(lech[d.code], d.unit)}{them}."

    ds = sorted(((dong[m], d) for m, d in con.items()), key=lambda x: (lech_vat(*x), -(abs(x[1]) * (gia_von(x[0]) or 0)), x[0].code))
    ngoai = sorted(lk.ngoai_so.items())
    thieu, thua = [(d, x) for d, x in ds if x < 0], [(d, x) for d, x in ds if x > 0]
    thua_lon = [(d, x) for d, x in thua if x > _DEM_LECH_VAT + _QTY_TOL]
    thua_nho = [(d, x) for d, x in thua if x <= _DEM_LECH_VAT + _QTY_TOL]
    ra = []
    for loai, nhom in (("thieu", thieu), ("thua_lon", thua_lon), ("thua_nho", thua_nho)):
        ngoai_so = ngoai if loai == "thua_lon" else []
        if not nhom and not ngoai_so:
            continue
        ke = [ta(d, x) for d, x in nhom[:5]] + ([f"Còn {len(nhom) - 5} mã nữa, xem bảng đối chiếu."] if len(nhom) > 5 else [])
        ke += [f"{m}: đếm được {_luong(x)} mà sổ không có mã này." for m, x in ngoai_so[:5]]
        ten = [d.name or d.code for d, _ in nhom] + [m for m, _ in ngoai_so]
        dem = [_dem_cu(d, lech[d.code]) for d, _ in nhom]
        tien = _tien_hang(nhom)
        lon = _lech_lon(nhom, gia_tri_ton)
        chung: dict[str, Any] = {"so_lieu": ke, "ma": [d.code for d, _ in nhom] + [m for m, _ in ngoai_so], "tien": tien, "tien_la": "giá vốn của số hàng lệch", "chac_chan": NGHI}
        if loai == "thieu":
            cat_le = any(bo_dau(d.unit).strip(" .") in _DVT_CAT_LE for d, _ in nhom)
            duoi = "Mã nào vẫn ra số cũ thì trong kỳ mã đó có lần nào giao, đổi, cho mượn, gửi bán hay bỏ hàng hỏng mà chưa có phiếu không, hoặc đang để ở kho khác?"
            ra.append(_viec("lech_kho", SO_CAN_SUA, "cao" if lon else "trung bình", f"Kho thiếu so với sổ ở {len(nhom)} mã, đáng xem trước là {ten[0]}", hoi_ai=THU_KHO, **chung,
                            cau_hoi=f"Đếm lại giúp {_ds(dem)}. {duoi}", hoi_kho=f"Đếm lại giúp {_ds(dem, _TOI_DA_NHO_DEM)}. {duoi}",
                            nguyen_nhan=["Đã giao hoặc bán mà chưa lập phiếu xuất", *(["Cắt lẻ, đầu thừa, hao hụt khi chia nhỏ mà không ai ghi"] if cat_le else []),
                                         "Gửi đại lý bán hộ, để kho khác mà chưa ghi chuyển", "Hàng mua còn đi đường mà sổ đã ghi nhập", "Hư hỏng, cho mượn, hàng mẫu, mất", "Đếm sót"]))
        elif loai == "thua_nho":
            duoi = "Vẫn ra số cũ thì có hàng nào về hoặc khách trả lại mà chưa lập phiếu không?"
            ra.append(_viec("lech_kho", SO_CAN_SUA, "trung bình", f"Đếm lại {_ds(ten)}: kho thừa một, hai đơn vị", hoi_ai=THU_KHO, **chung,
                            cau_hoi=f"Đếm lại giúp {_ds(dem)}. {duoi}", hoi_kho=f"Đếm lại giúp {_ds(dem, _TOI_DA_NHO_DEM)}. {duoi}",
                            nguyen_nhan=["Đếm dư một, hai đơn vị", "Hàng đã về hoặc khách trả lại mà chưa lập phiếu"]))
        else:
            thua_ke = [f"{_ten(d)} thừa {_sl(x, d.unit)}" for d, x in nhom] + [f"{m} (sổ không có mã này) {_luong(x)}" for m, x in ngoai_so]
            kho = [*dem, *(f"{m} lần trước đếm {_luong(x)}" for m, x in ngoai_so)]
            ra.append(_viec("lech_kho", SO_CAN_SUA, "cao" if lon else "trung bình", f"Kho thừa so với sổ ở {len(nhom) + len(ngoai_so)} mã, đứng đầu là {ten[0]}", hoi_ai=KHO_TRUOC, **chung,
                            hoi_kho=f"Đếm lại giúp {_ds(kho, _TOI_DA_NHO_DEM)}. Vẫn ra số cũ thì có hàng nào về, hàng gửi hộ hay khách trả lại mà chưa lập phiếu không?",
                            cau_hoi=f"Kho đếm nhiều hơn sổ: {_ds(thua_ke, 5)}. Anh/chị xem giúp có hoá đơn mua hay hàng khách trả lại nào chưa vào sổ không? Thiếu chứng từ thì báo công ty gửi bổ sung.",
                            nguyen_nhan=["Hàng đã về mà phiếu nhập hoặc hoá đơn mua chưa vào sổ", "Khách trả lại hàng mà chưa lập phiếu", "Lẫn với mã nào đó mà máy chưa ghép ra", "Đếm nhầm hoặc đếm hai lần"]))
    return ra


def _viec_gia_lit(lines: list[InventoryLine], dm: DanhMuc, bo: set[str]) -> list[dict[str, Any]]:
    """
    Giá vốn quy ra MỘT LÍT (kg) lạ: thường là số lượng ghi theo thùng còn đơn vị tính ghi chai, hoặc ngược lại. Hai cách nhận ra:

    cùng một thứ hàng mà hai bao bì chênh nhau từ ba lần; hoặc một mã rẻ hẳn hay đắt hẳn so với mọi mã cùng đo bằng lít (kg) trong bảng.
    """
    co = [(d, g / v, dv) for d in lines if d.code in dm.dong and d.code not in bo and (g := gia_von(d)) and (v := dm.mot_don_vi(d.code)[0]) and (dv := dm.mot_don_vi(d.code)[1])]
    ra, da_neu = [], set()
    theo_hang: dict[tuple[str, tuple[str, ...]], list[tuple[int, InventoryLine, float]]] = defaultdict(list)          # chỉ so trong cùng một thứ hàng, không so mọi đôi của danh mục
    for i, (d, g, dv_ma) in enumerate(co):
        if goc := dm.khoa_goc(d.code):
            theo_hang[dv_ma, goc].append((i, d, g))
    for i, (x, gx, dvx) in enumerate(co):
        for j, y, gy in theo_hang.get((dvx, dm.khoa_goc(x.code)), []):
            if j <= i or max(gx, gy) < _GIA_LIT_GAP * min(gx, gy):
                continue
            dv = "lít" if dvx == "l" else "kg"
            da_neu |= {x.code, y.code}
            ra.append(_viec(
                "don_gia_la", CAN_HOI, "trung bình", f"Giá vốn một {dv} của {x.name or x.code} và {y.name or y.code} chênh nhau {_luong(round(max(gx, gy) / min(gx, gy), 1))} lần",
                so_lieu=[f"{_ten(x)}: khoảng {_tien(round(gx))} đ một {dv}.", f"{_ten(y)}: khoảng {_tien(round(gy))} đ một {dv}."], ma=[x.code, y.code], hoi_ai=KE_TOAN,
                cau_hoi=f"Giá vốn tính ra một {dv} của {_ten(x)} và {_ten(y)} chênh nhau nhiều lần. Anh/chị xem giúp hai mã này có ghi đúng đơn vị tính không (thùng với chai, phuy với lít)?",
                nguyen_nhan=["Số lượng ghi theo một đơn vị, đơn giá ghi theo đơn vị khác", "Hai loại hàng khác phẩm cấp thật, chỉ trùng tên"]))
    for don_vi, dv in (("l", "lít"), ("kg", "kg")):
        nhom: dict[str, list[tuple[InventoryLine, float]]] = defaultdict(list)          # muối với nước mắm đều tính theo kg, lít mà không so giá với nhau được
        for d, g, dv_ma in co:
            if dv_ma == don_vi and d.code not in da_neu:
                nhom[dm.loai_hang(d.code)].append((d, g))
        for d, g, giua, cung in ((d, g, median(h for _, h in ds), ds) for ds in nhom.values() if len(ds) >= _GIA_LIT_TOI_THIEU_MA for d, g in ds):
            if giua / _GIA_LIT_XA < g < giua * _GIA_LIT_XA or (g > giua and (dm.mot_don_vi(d.code)[0] or 0) < _GOI_NHO):
                continue
            ra.append(_viec(
                "don_gia_la", CAN_HOI, "trung bình", f"Giá vốn của {d.name or d.code} tính ra {_tien(round(g))} đ một {dv}, lạ so với các mã khác",
                so_lieu=[f"{_ten(d)}: khoảng {_tien(round(g * (dm.mot_don_vi(d.code)[0] or 0)))} đ một {d.unit or 'đơn vị'}, tức {_tien(round(g))} đ một {dv}.",
                         f"Mức giữa của {len(cung)} mã tính theo {dv} trong bảng: khoảng {_tien(round(giua))} đ một {dv}."], ma=[d.code], hoi_ai=THU_KHO,
                cau_hoi=f"{_ten(d)} đang ghi theo {d.unit or 'đơn vị nào'}? Ra kho đếm lại giúp và xem đơn vị trên phiếu nhập: có thể số trên sổ đang tính theo bao bì nhỏ hơn hoặc theo {dv}.",
                nguyen_nhan=["Số lượng ghi theo một đơn vị, đơn vị tính ghi đơn vị khác", f"Hàng này vốn rẻ (hoặc đắt) hơn hẳn các hàng tính theo {dv} khác: bình thường"]))
    return ra


# ---------------------------------------------------------------------------
# Phát hiện của các phép soát khác -> việc
# ---------------------------------------------------------------------------

_Dich = Callable[[list[dict[str, Any]]], dict[str, Any]]


def _nhan(f: dict[str, Any]) -> str:
    """"Tên (mã)", cùng kiểu với `_ten`; phát hiện ghi sẵn "mã tên"."""
    ma, hang = f.get("code") or "", (f.get("product") or "").strip()
    ten = hang[len(ma):].strip() if ma and hang.startswith(ma) else hang
    return f"{ten} ({ma})" if ten and ma else ten or ma


def _gop(loai: str, nhom: str, tieu_de: Callable[[int, list[dict[str, Any]]], str], hoi_ai: str, cau_hoi: Callable[[str], str], nguyen_nhan: list[str], *,
         ke: Callable[[dict[str, Any]], str], muc_do: Optional[str] = None, tien_la: str = "", cong_tien: bool = True, kem: Optional[Callable[[dict[str, Any]], str]] = None) -> _Dich:
    """Nhiều phát hiện CÙNG LOẠI thành một việc: mười mã chưa gắn giá là một câu hỏi, không phải mười."""
    def lam(fs: list[dict[str, Any]]) -> dict[str, Any]:
        fs = sorted(fs, key=lambda f: (MUC_DO.index(f["severity"]), -(f["money_impact"] or 0), f.get("code") or ""))
        ten = list(dict.fromkeys(n for f in fs if (n := _nhan(f))))
        tien = [abs(f["money_impact"]) for f in fs if f["money_impact"] is not None] if cong_tien else []
        ke_ra = [ke(f) for f in fs[:5]] + ([f"Còn {len(fs) - 5} mục nữa ở phần chi tiết."] if len(fs) > 5 else [])
        return _viec(loai, nhom, muc_do or fs[0]["severity"], tieu_de(len(ten) or len(fs), fs), so_lieu=ke_ra, ma=[f["code"] for f in fs if f.get("code")], hoi_ai=hoi_ai,
                     cau_hoi=cau_hoi(_ds([f"{n} {kem(f)}" for n, f in zip(ten, fs)] if kem and len(ten) == len(fs) else ten)),
                     nguyen_nhan=nguyen_nhan, tien=sum(tien) if tien else None, tien_la=tien_la if tien else "")
    return lam


def _d(x: Any) -> str:
    return "chưa biết" if x is None else f"{_tien(round(x))} đ"


def _thuong(tieu_de: str) -> str:
    """Viết thường chữ đầu của tiêu đề, giữ nguyên mã hàng nằm giữa câu."""
    return tieu_de[:1].lower() + tieu_de[1:]


def _co_tien(f: dict[str, Any]) -> str:
    return "" if f["money_impact"] is None else f", khoảng {_d(abs(f['money_impact']))}"


_DOI_MA = "line_disappeared:doi_ma"         # cùng kind với "mã biến mất" nhưng là câu hỏi khác hẳn: số không đổi, chỉ tên mã đổi


_LECH_NHO = "balance_mismatch:lam_tron"     # dòng chỉ lệch cỡ làm tròn: không phải tệp hỏng, và không che các phát hiện khác của mã


_BU_TRU = "partner_both_roles:bu_tru"        # hai bên đang nợ lẫn nhau thì mới hỏi chuyện bù trừ


def _hai_so_du(f: dict[str, Any]) -> str:
    thu, tra = (("chưa biết" if (v := f["evidence"][k]) is None else _d(v)) for k in ("số_dư_phải_thu", "số_dư_phải_trả"))
    return f"{_nhan(f)}: phải thu {thu}, phải trả {tra}."


def _doi_ma_mot(fs: list[dict[str, Any]]) -> str:
    return f"Mã {fs[0]['code']} có thể đã đổi thành mã {fs[0]['evidence']['có_thể_đổi_thành_mã']}"


_DICH: dict[str, _Dich] = {
    "balance_mismatch": _gop(
        "lech_can_doi", SO_CAN_SUA, lambda n, _: f"Bảng xuất ra không tự cân ở {n} mã", KE_TOAN,
        lambda t: f"Bảng nhập xuất tồn có {t} mà đầu kỳ cộng nhập trừ xuất không ra cuối kỳ. Anh/chị xuất lại giúp bảng này từ phần mềm, để nguyên không sửa tay.",
        ["Bảng xuất ra bị thiếu cột hoặc sửa tay: lỗi của tệp, chưa phải của sổ"], ke=lambda f: f"{_nhan(f)}: {_thuong(f['title'])}."),
    _LECH_NHO: _gop(
        "lech_lam_tron", CAN_HOI, lambda n, _: f"Bảng xuất ra lệch rất nhỏ ở {n} mã, có vẻ do làm tròn", KE_TOAN,
        lambda t: f"Đầu kỳ cộng nhập trừ xuất của {t} lệch cuối kỳ một chút. Anh/chị xuất lại giúp bảng có đủ số lẻ thập phân được không?",
        ["Bảng xuất ra bị làm tròn số: bình thường"], ke=lambda f: f"{_nhan(f)}: {_thuong(f['title'])}.", muc_do="thấp"),
    "purchase_zero_value": _gop(
        "nhap_gia_0", CAN_HOI, lambda n, _: f"{n} mã có nhập hàng trong kỳ mà giá trị nhập ghi 0 đồng", KE_TOAN,
        lambda t: f"{t} có nhập thêm trong kỳ mà giá trị nhập là 0. Đây là hàng tặng, hay phiếu nhập còn thiếu đơn giá?",
        ["Hàng nhà cung cấp tặng kèm: bình thường", "Phiếu nhập thiếu đơn giá, kể cả vì công ty gửi hoá đơn chậm: giá vốn đang thấp hơn thật"],
        ke=lambda f: f"{_nhan(f)}: nhập {_luong(f['evidence']['nhập'])}, giá trị nhập 0 đ, giá đầu kỳ {_d(f['evidence']['giá_đầu_kỳ'])}."),
    "unit_price_outlier": _gop(
        "don_gia_la", SO_CAN_SUA, lambda n, fs: f"{_nhan(fs[0])}: {_thuong(fs[0]['title'])}" + (f", và {n - 1} mã khác" if n > 1 else ""), KE_TOAN,
        lambda t: f"Đơn giá nhập lệch nhiều lần so với giá tồn đầu kỳ ở {t}. Anh/chị đối chiếu giúp với hoá đơn mua: có gõ thừa, thiếu số 0, hoặc ghi sai đơn vị tính không?",
        ["Gõ thừa hoặc thiếu một số 0 ở đơn giá hay số lượng", "Mua theo thùng, theo cuộn mà nhập kho theo đơn vị lẻ (hoặc ngược lại)", "Nhập nhầm hoá đơn của mặt hàng khác vào mã này"],
        ke=lambda f: f"{_nhan(f)}: giá đầu kỳ {_d(f['evidence']['giá_đầu_kỳ'])}, giá nhập trong kỳ {_d(f['evidence']['giá_nhập_trong_kỳ'])}.", tien_la="chênh so với tính theo giá đầu kỳ, không phải tiền mất",
        kem=lambda f: f"(đầu kỳ {_d(f['evidence']['giá_đầu_kỳ'])}, nhập trong kỳ {_d(f['evidence']['giá_nhập_trong_kỳ'])} một {f.get('unit') or 'đơn vị'})"),
    "issue_without_cost": _gop(
        "chua_co_gia_von", SO_CAN_SUA, lambda n, _: f"{n} mã đã xuất kho mà giá vốn ghi 0 đồng", KE_TOAN,
        lambda t: f"{t} đã xuất kho mà giá trị xuất đang là 0. Anh/chị đã chạy tính giá xuất kho cho kỳ này chưa?",
        ["Chưa chạy tính giá xuất kho của kỳ", "Phiếu xuất ghi tay giá 0"], ke=lambda f: f"{_nhan(f)}: xuất {_luong(f['evidence']['xuất'])}, giá trị xuất 0 đ.", tien_la="giá vốn chưa ghi, ước theo giá nhập"),
    "value_sign_conflict": _gop(
        "gia_tri_treo", SO_CAN_SUA, lambda n, _: f"{n} mã có số lượng và giá trị mâu thuẫn nhau", KE_TOAN,
        lambda t: f"{t} có số lượng và giá trị trên sổ mâu thuẫn nhau (hết hàng mà còn tiền, hoặc còn hàng mà giá trị âm). Anh/chị xem lại giúp giá xuất kho của các mã này.",
        ["Chưa chạy lại tính giá xuất kho sau khi sửa phiếu", "Trả hàng mua khác đơn giá nhập, hoặc chưa nhập giá trị kiểm kê", "Bút toán điều chỉnh chỉ có tiền, không có số lượng",
         "Số lượng lẻ (lít, kg) bị làm tròn về 0 khi xuất bảng"],
        ke=lambda f: f"{_nhan(f)}: {_thuong(f['title'])}, số lượng {_luong(f['evidence']['số_lượng'])}, giá trị {_d(f['evidence']['giá_trị'])}.", tien_la="giá trị đang treo"),
    "quantity_rounded_to_zero": _gop(
        "so_luong_lam_tron", CAN_HOI, lambda n, _: f"{n} mã có tiền mà số lượng hiện 0", KE_TOAN,
        lambda t: f"{t} có giá trị nhập hoặc xuất mà số lượng hiện 0. Anh/chị xuất lại giúp bảng có số lẻ thập phân; nếu là bút toán chỉ điều chỉnh tiền thì báo lại là được.",
        ["Phân bổ chi phí mua hàng hoặc điều chỉnh giá trị: bình thường", "Bảng xuất ra bị làm tròn số lượng"], ke=lambda f: f"{_nhan(f)}."),
    "zero_valued_stock": _gop(
        "hang_khong_gia", CAN_HOI, lambda n, _: f"{n} mã có hàng mà giá trị ghi 0 đồng", KE_TOAN,
        lambda t: f"{t} có số lượng mà giá trị 0. Đây là hàng nhà cung cấp tặng kèm, hay hàng mua mà hoá đơn chưa vào?",
        ["Hàng nhà cung cấp tặng kèm: bình thường", "Hàng mua mà giá chưa được ghi"], ke=lambda f: f"{_nhan(f)}: tồn {_luong(f['evidence']['tồn_cuối'])}, giá trị 0 đ."),
    "stock_cost_used_up": _gop(
        "hang_khong_gia", CAN_HOI, lambda n, _: f"{n} mã còn hàng mà giá vốn đã trừ hết vào phần đã xuất", KE_TOAN,
        lambda t: f"{t} còn hàng trong kho mà giá trị ghi sổ là 0, dù hàng nhập vào có giá. Anh/chị xem lại giúp giá trên phiếu xuất của các mã này.",
        ["Giá trên phiếu xuất cao hơn giá nhập nên đã trừ hết giá trị", "Có phiếu nhập trả hàng hoặc điều chỉnh giá trị"], ke=lambda f: f"{_nhan(f)}: tồn {_luong(f['evidence']['tồn_cuối'])}, giá trị 0 đ."),
    "warehouse_zero_valued": _gop(
        "hang_khong_gia", CAN_HOI, lambda n, fs: f"{fs[0]['evidence']['số_mã']} trên {fs[0]['evidence']['số_mã_có_hàng']} mã đang có hàng mà giá trị ghi 0 đồng", KE_TOAN,
        lambda _: "Phần lớn mã trong kho này có hàng mà giá trị 0. Đây là kho hàng nhà cung cấp cho, hàng gửi, hay phiếu nhập chưa có đơn giá?",
        ["Kho hàng nhà cung cấp tặng kèm hoặc hàng gửi: bình thường", "Hàng tự mua để khuyến mại mà chi phí nằm ngoài sổ", "Phiếu nhập chưa ghi đơn giá"],
        ke=lambda f: f"{f['evidence']['số_mã']} mã, tổng số lượng {_luong(f['evidence']['tổng_số_lượng'])}, giá trị 0 đ."),
    "issue_cost_outlier": _gop(
        "gia_xuat_lac", CAN_HOI, lambda n, _: f"{n} mã có giá xuất kho khác cách tính của các mã còn lại", KE_TOAN,
        lambda t: f"Giá xuất kho của {t} không khớp bình quân cả kỳ như các mã khác. Anh/chị có cần chạy lại tính giá xuất kho cho các mã này không?",
        ["Sửa phiếu nhập sau khi đã tính giá xuất kho", "Mã này được đặt cách tính giá riêng"],
        ke=lambda f: f"{_nhan(f)}: giá xuất {_d(f['evidence']['giá_xuất_ghi_sổ'])}, bình quân cả kỳ {_d(f['evidence']['bình_quân_cả_kỳ'])}.", tien_la="giá vốn chênh nếu tính theo bình quân"),
    # --- so hai bản xuất
    **{k: _gop(
        "so_bi_sua_lui", SO_CAN_SUA, lambda n, _: f"Số liệu kỳ cũ đã thay đổi so với bản xuất trước, {n} mã", KE_TOAN,
        lambda t: f"So với bản xuất trước, số liệu của {t} đã đổi. Trong thời gian đó anh/chị có sửa hay bổ sung chứng từ cũ không?",
        ["Bổ sung hoặc sửa chứng từ của kỳ trước, kể cả vì công ty gửi chậm: có thể đúng quy trình", "Đổi mã hàng", "Phân bổ chi phí mua, chiết khấu nhận sau (khi chỉ đổi giá trị)",
         "Hai bản xuất lọc khác nhau (khác kho, khác nhóm hàng)"],
        ke=lambda f: f"{_nhan(f)}: {_thuong(f['title'])}.", tien_la="giá trị thay đổi") for k in ("line_disappeared", "opening_appeared", "opening_changed", "history_decreased", "purchase_value_changed")},
    "warehouse_not_compared": _gop(
        "kho_khong_so", TIN, lambda n, fs: fs[0]["title"], "", lambda _: "", [], ke=lambda f: f["suggestion"], muc_do="thấp", cong_tien=False),
    _DOI_MA: _gop(
        "doi_ma_hang", CAN_HOI, lambda n, fs: _doi_ma_mot(fs) if n == 1 else f"{n} mã có thể đã đổi sang mã khác giữa hai bản xuất", KE_TOAN,
        lambda t: f"{t} không còn ở bản xuất mới, và có mã mới mang đúng số dư đầu kỳ đó. Có phải mã hàng đã được đổi không? Người giữ kho và người lập phiếu đã biết mã mới chưa?",
        ["Đổi mã hàng: bình thường, miễn là cả kho và người lập phiếu cùng biết", "Hai mã tình cờ có cùng số dư đầu kỳ"], ke=lambda f: _doi_ma_mot([f]) + ".", muc_do="trung bình", cong_tien=False),
    # --- công nợ
    "negative_payable": _gop(
        "phai_tra_am", CAN_HOI, lambda n, _: f"{n} nhà cung cấp có số dư phải trả âm", KE_TOAN,
        lambda t: f"Sổ đang ghi đã trả {t} nhiều hơn số nợ. Có hoá đơn mua nào chưa vào sổ không, hay đây là tiền ứng trước? Thiếu hoá đơn thì báo để công ty xin lại nhà cung cấp.",
        ["Đã trả tiền mà hoá đơn mua chưa vào sổ, kể cả vì công ty gửi chậm", "Ứng trước cho đơn hàng chưa về: bình thường", "Trả nhầm hoặc trả hai lần"], ke=lambda f: f"{_nhan(f)}: âm {_d(abs(f['evidence']['số_dư']))}.",
        tien_la="tổng số dư âm"),
    "negative_receivable": _gop(
        "phai_thu_am", CAN_HOI, lambda n, _: f"{n} khách hàng có số dư phải thu âm", KE_TOAN,
        lambda t: f"Sổ đang ghi {t} trả nhiều hơn số nợ. Có hoá đơn bán nào chưa xuất hoặc chưa vào sổ không, hay đây là tiền khách đặt trước?",
        ["Khách đặt tiền trước: bình thường", "Đã thu tiền mà hoá đơn bán chưa xuất hoặc chưa vào sổ", "Tiền của khách khác ghi nhầm"], ke=lambda f: f"{_nhan(f)}: âm {_d(abs(f['evidence']['số_dư']))}.",
        tien_la="tổng số dư âm"),
    _BU_TRU: _gop(
        "hai_vai", TIN, lambda n, _: f"{n} đối tác đang nợ công ty và công ty cũng đang nợ lại họ", KE_TOAN,
        lambda t: f"{t} vừa là khách vừa là nhà cung cấp, hai bên đang nợ lẫn nhau. Hợp đồng có điều khoản bù trừ công nợ không, và hai bên đã ký biên bản đối chiếu chưa?",
        ["Công nợ hai chiều với cùng một đơn vị"], ke=_hai_so_du, muc_do="thấp"),
    "partner_both_roles": _gop(
        "hai_vai", TIN, lambda n, _: f"{n} đối tác vừa mua vừa bán với công ty", KE_TOAN,
        lambda t: f"{t} vừa là khách vừa là nhà cung cấp. Số dư hai bên hiện là bao nhiêu, có đang nợ lẫn nhau không?",
        ["Chỉ một bên đang nợ: bình thường"], ke=_hai_so_du, muc_do="thấp"),
    "invalid_tax_id": _gop(
        "sai_ma_so_thue", SO_CAN_SUA, lambda n, _: f"{n} đối tác có mã số thuế sai số kiểm tra hoặc sai khuôn", KE_TOAN,
        lambda t: f"Mã số thuế của {t} trong danh mục không đúng. Anh/chị so lại với hoá đơn gần nhất và trang tra cứu của Cục Thuế rồi sửa giúp.",
        ["Gõ sai một chữ số khi tạo đối tác", "Mã công ty đưa cho kế toán đã sai sẵn", "Đối tác nước ngoài dùng mã của nước họ: bình thường"], ke=lambda f: f"{_nhan(f)}: {f['evidence']['mã_số_thuế']}.", muc_do="trung bình"),
    "missing_tax_id": _gop(
        "thieu_ma_so_thue", CAN_HOI, lambda n, _: f"{n} tổ chức chưa có mã số thuế trong danh mục", KE_TOAN,
        lambda t: f"{t} chưa có mã số thuế trong danh mục. Anh/chị cần công ty gửi mã của đơn vị nào để bổ sung?",
        ["Tạo đối tác nhanh mà chưa điền đủ", "Công ty chưa đưa mã cho kế toán", "Đối tác nước ngoài: bình thường"], ke=lambda f: f"{_nhan(f)}.", muc_do="thấp"),
    "duplicate_partner": _gop(
        "trung_doi_tac", CAN_HOI, lambda n, _: f"{n} mã số thuế đang dùng cho nhiều mã đối tác", KE_TOAN,
        lambda t: f"Có đối tác được tạo thành nhiều mã với cùng một mã số thuế ({t}). Đây là các chi nhánh theo dõi riêng, hay tạo trùng cần gộp?",
        ["Tạo trùng đối tác", "Các chi nhánh hoặc cửa hàng của cùng một công ty, cố ý theo dõi riêng: bình thường"],
        ke=lambda f: f"{f['evidence']['mã_số_thuế']}: " + ", ".join(f['evidence']['các_mã'][:4]) + ".", muc_do="trung bình", cong_tien=False),
    # --- thuế suất
    "vat_rate_review": _gop(
        "thue_suat", CAN_HOI, lambda n, _: f"{n} mã có dấu hiệu không thuộc diện giảm thuế còn 8%", KE_TOAN,
        lambda t: f"{t} có dấu hiệu thuộc nhóm vẫn chịu thuế 10%. Anh/chị xem giúp hoá đơn bán gần đây đang ghi mức nào?",
        ["Tên hàng trùng từ khoá của nhóm không được giảm, cần kế toán xác nhận"], ke=lambda f: f"{_nhan(f)}.", muc_do="trung bình"),
    "vat_flag_unset_all": _gop(
        "thue_suat", CAN_HOI, lambda n, fs: f"Cả danh mục ({fs[0]['evidence']['số_mã']} mã) chưa đặt mức thuế giảm", KE_TOAN,
        lambda _: "Danh mục hàng chưa đặt cột giảm thuế GTGT cho mã nào. Các hoá đơn bán gần đây đang ghi mức 8% hay 10%?",
        ["Mức thuế đang đặt ở cột khác hoặc chọn trên từng hoá đơn: bình thường", "Mã mới tạo mà công ty chưa báo kế toán loại hàng"], ke=lambda f: f"{f['evidence']['số_mã']} mã để 'Chưa xác định'.", muc_do="trung bình"),
    "vat_reduction_missed": _gop(
        "thue_suat", CAN_HOI, lambda n, fs: f"{fs[0]['evidence']['số_mã']} mã có thể thuộc diện giảm còn 8% mà chưa đặt", KE_TOAN,
        lambda _: "Một số mã có thể thuộc diện giảm thuế còn 8% đến hết 31/12/2026 mà danh mục chưa đặt. Hoá đơn bán gần đây đang ghi mức nào?",
        ["Danh mục chưa cập nhật theo quy định mới"], ke=lambda f: ", ".join(f['evidence']['ví_dụ'][:4]) + ".", muc_do="trung bình"),
    "vat_table_expired": _gop(
        "thue_suat", CAN_HOI, lambda n, _: "Mức giảm thuế còn 8% đã hết hạn ngày 31/12/2026", KE_TOAN,
        lambda _: "Từ 01/01/2027 mức thuế giảm 8% đã hết hạn theo văn bản hiện có. Đã có quy định gia hạn chưa, và phần mềm đã đổi về 10% chưa?",
        ["Văn bản giảm thuế hết hiệu lực"], ke=lambda f: "Máy chưa đối chiếu thuế suất cho mã nào vì bảng tra đã hết hạn.", muc_do="cao"),
    # --- tin kinh doanh
    "customer_concentration": _gop(
        "tap_trung_no", TIN, lambda n, fs: fs[-1]["title"] if n == 1 else fs[0]["title"], "", lambda _: "", [], ke=lambda f: f"{f['title']}.", muc_do="thấp", cong_tien=False),
    "receivable_days_high": _gop("no_lau", TIN, lambda n, fs: fs[0]["title"], "", lambda _: "", [], ke=lambda f: f"{f['title']}.", muc_do="thấp"),
    "rising_cost_basis": _gop(
        "gia_von_tang", TIN, lambda n, _: f"{n} mã: hàng còn trong kho có giá vốn cao hơn hàng vừa bán", "", lambda _: "", [],
        ke=lambda f: f"{_nhan(f)}: {_d(f['evidence']['đơn_giá_đã_bán'])} lên {_d(f['evidence']['đơn_giá_còn_tồn'])}.", muc_do="thấp", cong_tien=False),
    "falling_cost_basis": _gop(
        "gia_von_giam", TIN, lambda n, _: f"{n} mã: hàng còn trong kho có giá vốn thấp hơn hàng vừa bán", "", lambda _: "", [],
        ke=lambda f: f"{_nhan(f)}: {_d(f['evidence']['đơn_giá_đã_bán'])} xuống {_d(f['evidence']['đơn_giá_còn_tồn'])}.", muc_do="thấp", cong_tien=False),
    "price_jump": _gop(
        "gia_nhap_doi", TIN, lambda n, _: f"{n} mã có giá nhập đổi từ 10% trở lên", "", lambda _: "", [],
        ke=lambda f: f"{_nhan(f)}: {_thuong(f['title'])}, từ {_d(f['evidence']['giá_đầu_kỳ'])} thành {_d(f['evidence']['giá_nhập_mới'])}.", muc_do="thấp", cong_tien=False),
    "dead_stock": _gop(
        "hang_nam_im", TIN, lambda n, _: f"{n} mã không xuất đơn vị nào trong kỳ", "", lambda _: "", [],
        ke=lambda f: f"{_nhan(f)}: còn {_luong(f['evidence']['tồn_cuối'])}{_co_tien(f)}.", muc_do="thấp", tien_la="giá trị tồn ghi sổ"),
    "slow_moving": _gop(
        "hang_ban_cham", TIN, lambda n, _: f"{n} mã còn đủ bán trên một năm", "", lambda _: "", [],
        ke=lambda f: f"{_nhan(f)}: còn {_luong(f['evidence']['tồn_cuối'])}, trong kỳ xuất {_luong(f['evidence']['xuất_trong_kỳ'])}{_co_tien(f)}.", muc_do="thấp", tien_la="giá trị tồn ghi sổ"),
}

# Mã đã có một việc "gốc" thì các dấu hiệu dưới đây của CHÍNH mã đó chỉ là hệ quả: kể nữa là đếm một lỗi nhiều lần.
_HE_QUA = frozenset({"value_sign_conflict", "quantity_rounded_to_zero", "zero_valued_stock", "stock_cost_used_up", "issue_cost_outlier", "issue_without_cost",
                     "rising_cost_basis", "falling_cost_basis", "price_jump", "slow_moving", "dead_stock"})
_GOC = ("balance_mismatch", "unit_price_outlier")


def _tu_phat_hien(findings: list[dict[str, Any]], da_co_viec: set[str]) -> list[dict[str, Any]]:
    def khoa_dich(f: dict[str, Any]) -> str:
        if f["kind"] == "balance_mismatch" and f["severity"] != "cao":
            return _LECH_NHO
        return _DOI_MA if "có_thể_đổi_thành_mã" in f["evidence"] else _BU_TRU if "bù_trừ_được" in f["evidence"] else f["kind"]

    goc = da_co_viec | {f["code"] for f in findings if khoa_dich(f) in _GOC and f.get("code")}
    theo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        if f["kind"] in _HE_QUA and f.get("code") in goc:
            continue
        theo[khoa_dich(f)].append(f)
    # Cùng `loai` mà khác kind (ba kiểu "sổ cũ bị sửa") thì là một câu hỏi.
    gop: dict[str, list[dict[str, Any]]] = {}
    ten: dict[str, str] = {}
    for kind, fs in theo.items():
        if kind in _DICH:
            khoa = "so_bi_sua_lui" if kind in ("line_disappeared", "opening_appeared", "opening_changed", "history_decreased", "purchase_value_changed") else kind
            gop.setdefault(khoa, []).extend(fs)
            ten.setdefault(khoa, kind)
    return [_DICH[ten[k]](fs) for k, fs in gop.items()]


# ---------------------------------------------------------------------------
# Điểm vào
# ---------------------------------------------------------------------------

def _he_qua_don_gia(viec: list[dict[str, Any]], findings: list[dict[str, Any]], dong: dict[str, InventoryLine], lech: dict[str, float]) -> None:
    """Đơn giá nhập lạ kéo theo giá vốn đã xuất và tồn cuối: nói ra bằng tiền, vì đó mới là chỗ dính tới lãi và thuế. Một mã thì mới kể, nhiều mã thì phần chi tiết đã có."""
    co = [f for f in findings if f["kind"] == "unit_price_outlier" and f.get("code") in dong]
    for v in viec:
        if v["loai"] != "don_gia_la" or len(v["ma"]) != 1 or v["ma"][0] not in {f["code"] for f in co}:
            continue
        d = dong[v["ma"][0]]
        dau, xuat, gia_cuoi = d.opening_unit(), d.out_unit(), d.closing_unit()
        if not dau:
            continue
        ke = [f"giá vốn {_sl(d.out_qty, d.unit)} đã xuất {'cao' if xuat > dau else 'thấp'} hơn khoảng {_tien(round(d.out_qty * abs(xuat - dau)))} đ"] if xuat and d.out_qty > _QTY_TOL else []
        if d.closing_qty > _QTY_TOL and gia_cuoi:
            ke.append(f"tồn cuối kỳ {'cao' if gia_cuoi > dau else 'thấp'} hơn khoảng {_tien(round(d.closing_qty * abs(gia_cuoi - dau)))} đ")
        if abs(lech.get(d.code, 1.0)) <= _QTY_TOL:          # kho đếm đúng bằng sổ: sai số lượng hay đơn vị tính thì khó khớp như vậy
            v["nguyen_nhan"] = ["Gõ sai đơn giá (sửa xong tính lại giá xuất kho, soát công nợ và thuế đầu vào)",
                                "Nhập nhầm hoá đơn của mặt hàng khác", "Sai số lượng, đơn vị tính (ít khả năng hơn)"]
        if ke:
            v["so_lieu"].append(f"Nếu sai đơn giá thì sổ đang ghi {', '.join(ke)} (tính theo bình quân cả kỳ)." + (
                " Kho đếm đúng bằng sổ, vậy số lượng nhập có vẻ đúng, nghiêng về sai đơn giá." if abs(lech.get(d.code, 1.0)) <= _QTY_TOL
                else "" if d.code in lech else " Nếu sai số lượng hoặc đơn vị tính thì tổng tiền nhập có thể vẫn đúng: đếm lại mã này là biết."))


def _ngoai_tran(lech: Mapping[str, float], dong: Mapping[str, InventoryLine], chon: Iterable[str]) -> set[str]:
    """Các mã lệch bị để ra ngoài khi kho lệch quá `TOI_DA_MA_GHEP` mã: giữ mã khách hỏi, rồi tới mã lệch nhiều tiền, nhiều số lượng."""
    lech_that = [m for m, d in lech.items() if abs(d) > _QTY_TOL]
    if len(lech_that) <= TOI_DA_MA_GHEP:
        return set()
    hoi = set(chon)
    return set(sorted(lech_that, key=lambda m: (m not in hoi, -abs(lech[m]) * (gia_von(dong[m]) or 0.0), -abs(lech[m]), m))[TOI_DA_MA_GHEP:])


def lap_viec(lines: list[InventoryLine], findings: list[dict[str, Any]], kiem_ke: Optional[KiemKe] = None, cuoi_ky: Optional[dt.date] = None,
             ma_chon: Iterable[str] = (), kho_khac: Optional[KhoKhac] = None, so_ma_dem: int = TOI_DA_MA_DEM,
             dem_ky_truoc: Iterable[str] = (), phieu_nhap: Optional[Mapping[str, list[tuple[float, float]]]] = None,
             dau_vet: Optional[DauVet] = None) -> KetQuaViec:
    """
    `findings` là phát hiện của MỌI phép soát đã chạy; `lines` rỗng khi không có bảng kho. Phát hiện `negative_stock` được dựng lại ở đây cùng cặp mã nghi nhầm.
    """
    ra = KetQuaViec()
    dm = DanhMuc.tu(lines, dau_vet)
    dong = {d.code: d for d in lines}
    tien_am = {f["code"]: f["money_impact"] for f in findings if f["kind"] == "negative_stock"}
    da_co: set[str] = set()
    lech: dict[str, float] = {}

    chon, ra.ma_chon_la = _khop_ma_chon(ma_chon, dm)
    if kiem_ke is not None and lines:
        ra.lech = so_voi_so_sach(lines, kiem_ke, cuoi_ky)
        lech = {m: d for m, d in ra.lech.lech.items() if m in dm.dong}
        con = {m: d for m, d in ra.lech.lech.items() if abs(d) > _QTY_TOL}
        dm.ti_le_lech = (1 + sum(1 for m, d in lech.items() if _QTY_TOL < abs(d))) / (10 + len(lech))
        for d in lines:
            if d.code in lech and (v := _viec_sai_don_vi(d, lech[d.code]) or _viec_sai_don_vi_theo_phieu(d, lech[d.code], (phieu_nhap or {}).get(d.code, []))
                                      or _viec_sai_don_vi_mot_phieu(d, lech[d.code])) is not None:
                ra.viec.append(v)
                da_co.add(d.code)
                con.pop(d.code, None)
        findings = [f for f in findings if not (f["kind"] == "unit_price_outlier" and f.get("code") in da_co)]
        if kho_khac is not None:
            chuyen, bu = _viec_chuyen_kho({m: d for m, d in lech.items() if m not in da_co}, dong, kho_khac)
            if chuyen is not None:
                ra.viec.append(chuyen)
                da_co |= set(bu)
                con = {m: d for m, d in con.items() if m not in bu}
        de_ghep = {m: d for m, d in lech.items() if m not in da_co}
        bo_ghep = _ngoai_tran(de_ghep, dong, chon)
        cap = cap_tu_so_dem(lines, {m: d for m, d in de_ghep.items() if m not in bo_ghep}, dm, chon)
        if bo_ghep:         # mã bị để ra ngoài cũng có thể lệch đúng số đó, nên không cặp nào được nói chắc
            cap = [replace(c, khop=False) for c in cap]
            ra.lech.ghi_chu.append(f"Còn {_tien(len(bo_ghep) + TOI_DA_MA_GHEP)} mã lệch chưa rõ vì sao, quá nhiều để ghép hết: máy chỉ tìm cặp nhầm trong {TOI_DA_MA_GHEP} mã lệch nhiều tiền nhất, "
                                   f"{_tien(len(bo_ghep))} mã còn lại chỉ tính vào phần lệch chung. Nên xem lại ngày đếm và cách đếm trước khi đi tìm từng cặp.")
        trong_cap = {m for c in cap for m in (c.so_ghi_thua, c.so_ghi_thieu)}
        for nhom in _gom_ho(_gom_cap(cap), dm):
            trong = {m for c in nhom for m in (c.so_ghi_thua, c.so_ghi_thieu)}
            ho = () if nhom[0].doi_bao_bi or all(c.khop for c in nhom) else tuple(m for m in con if m in dong and m not in trong and m not in trong_cap and any(cung_ho(dm, m, k) for k in trong))
            ra.viec.append(_viec_cap_khop(nhom, dong, lech, ho))
            ra.viec[-1]["thuong"] = min(c.thuong for c in nhom)
            ra.viec[-1]["ca_nhom"] = len(trong | set(ho)) > 2 and ra.viec[-1]["chac_chan"] != KHOP and not nhom[0].doi_bao_bi
            da_co |= trong | set(ho)
            for c in nhom:
                for m, dau in ((c.so_ghi_thua, 1), (c.so_ghi_thieu, -1)):
                    if m in con:
                        con[m] = 0.0 if c.doi_bao_bi else con[m] + dau * c.so_luong
        con = {m: d for m, d in con.items() if abs(d) > _QTY_TOL}
        for v in ra.viec:           # hai mã cùng thiếu 12 mà một mã thừa 12: máy phải chọn một, nên nói luôn là mã kia cũng khớp như vậy
            if v["loai"] == "nham_ma" and len(set(v["ma"])) == 2:
                for m in v["ma"]:
                    if (cung := [k for k, x in con.items() if k in lech and k not in v["ma"] and abs(x - lech[m]) <= _QTY_TOL]):
                        v["so_lieu"].append(f"{_ds([_goi(dong[k]) for k in cung])} cũng {'thừa' if lech[m] > 0 else 'thiếu'} đúng {_sl(abs(lech[m]), dong[m].unit)} như {_goi(dong[m])}, nên có thể mới là mã lẫn.")
        for v in ra.viec:           # phần thừa còn dư của một mã ĐANG nghi lẫn: nói ngay ở việc đó, đừng hỏi kế toán như thiếu hoá đơn mua
            if v["loai"] == "nham_ma":
                for m in v["ma"]:
                    if len(set(v["ma"])) == 2 and con.get(m, 0.0) > _QTY_TOL:
                        v["so_lieu"].append(f"{_goi(dong[m])} còn {_sl(con.pop(m), dong[m].unit)} thừa chưa ghép được: có thể lẫn với mã thứ ba cùng loại, hoặc có hàng về chưa vào sổ.")
                    elif len(set(v["ma"])) > 2:            # cả họ đã kể đủ từng mã và số còn lệch chung
                        con.pop(m, None)
    else:
        con, bo_ghep = {}, set()

    chua_doi = {m for m in con if m in lech and m not in bo_ghep and (m in chon or not lech_vat(dong[m], lech[m]))}        # lệch thật mà chưa mã đã đếm nào giải thích được
    # Phần lệch đã có lời giải ở việc khác thì không đem giải thích thêm cho một mã âm: chỉ còn phần chưa ghép.
    ung_vien = cap_tu_ton_am(lines, {m: con.get(m, 0.0) if m in da_co else d for m, d in lech.items()}, dm)
    for d in lines:
        if d.closing_qty < -_QTY_TOL and d.code not in da_co:
            da_co.add(d.code)
            con.pop(d.code, None)
            ra.viec.append(_viec_ton_am(d, [] if dong[d.code] is not d else ung_vien.get(d.code, []), dong, lech.get(d.code), tien_am.get(d.code)))
            v, kia = ra.viec[-1], [m for m in dict.fromkeys(ra.viec[-1]["ma"][1:]) if m not in lech]
            if ra.lech is not None and kia and len(kia) == len(set(v["ma"][1:])):
                v["chua_ro"] = True          # chưa đếm mã nào có thể bù cho nó: chưa được tính tiền vào "nghi lẫn mã" hay "nghi chiết"
                if v["loai"] == "doi_bao_bi":
                    v["hoi_kho"] += f" Đếm giúp luôn {_ds([_ten(dong[m]) for m in kia])} còn mấy."
    if ra.lech is not None:
        # Lệch cỡ mà nhiều mã khác cũng lệch thì là hao hụt, đếm sót: để ở danh sách đếm lại, không kéo thêm một mã nữa vào câu hỏi. Mã khách tự chọn thì luôn hỏi.
        da_dem = DaDem(dm, lech)
        thuong = {m: da_dem.so_ma_lech_co_do(m, abs(d)) for m, d in con.items() if m in dm.dong and m not in bo_ghep}
        dang_hoi = {m: con[m] for m, t in thuong.items() if m not in da_co and (m in chon or t < THUONG_TOI_THIEU)}
        thua_ra = cap_mot_ben(dm, {m: d for m, d in dang_hoi.items() if d > _QTY_TOL}, lech)
        thieu_ra = cap_mot_ben_thieu(dm, {m: -d for m, d in dang_hoi.items() if d < -_QTY_TOL}, lech)
        mot_ben = {**thua_ra, **thieu_ra}
        # Lệch nhiều mà không mã nào khác lệch cỡ đó thì mã nào cũng hỏi; còn lệch vừa vừa thì chỉ hỏi MỘT, và chỉ khi chưa có đôi nào khác để hỏi.
        def co_phieu(m: str) -> bool:
            """Có sổ chi tiết thì phải có phiếu cỡ số đó hợp với việc ghi lẫn; không có sổ chi tiết thì không đòi."""
            c = mot_ben[m][0]
            return dm.dau_vet is None or dm.cong_phieu_lech(c.so_ghi_thua, c.so_ghi_thieu, -con[m] if con[m] < 0 else None, con[m] if con[m] > 0 else None)[0] > 0

        ro = {m for m in mot_ben if m in chon or (thuong[m] == 0 and abs(con[m]) >= LECH_RO and co_phieu(m))}
        thu_tu = sorted(mot_ben, key=lambda m: (m not in ro, thuong[m], mot_ben[m][0].yeu, -abs(con[m]) * (gia_von(dong[m]) or 0), m))
        for m in thu_tu[:2 * TOI_DA_THUA_CHUA_DOI]:
            if m in ro or not any(v["cap_ma"] for v in ra.viec):
                ra.viec.append(_viec_thua_chua_doi(dong[m], mot_ben[m], dong, con.pop(m)) if m in thua_ra else _viec_thieu_chua_doi(dong[m], mot_ben[m], dong, -con.pop(m)))
                ra.viec[-1]["thuong"] = thuong[m]
                da_co.add(m)
        ton = sum(d.closing_value for d in lines if d.closing_value is not None and d.closing_value > 0)
        ra.viec += _viec_lech_kho(con, lech, ra.lech, dong, ton)

    gia_lit = _viec_gia_lit(lines, dm, da_co | {f["code"] for f in findings if f["kind"] in _GOC and f.get("code")})[:TOI_DA_GIA_LIT]
    ra.viec += gia_lit
    ra.viec += _tu_phat_hien([f for f in findings if f["kind"] != "negative_stock"], da_co | {m for v in gia_lit for m in v["ma"]})
    if phieu_nhap:
        ra.viec += _viec_gia_phieu(dong, phieu_nhap, {m for v in ra.viec if v["loai"] in ("sai_don_vi", "don_gia_la") for m in v["ma"]})
    _he_qua_don_gia(ra.viec, findings, dong, lech)
    if ra.lech is not None:
        for v in ra.viec:
            if v["loai"] in _VIEC_KHO:
                v["so_lieu"] += [cau for m in dict.fromkeys(v["ma"]) if (cau := ra.lech.nhac.get(m))]
                if (lap := [m for m in dict.fromkeys(v["ma"]) if m in ra.lech.lap_dong]):          # đừng để kế toán đi tìm hoá đơn cho hàng đếm hai lần
                    them = f" Phiếu đếm ghi {_ds(lap)} thành nhiều dòng giống hệt nhau: xem có bị chép lặp không trước đã."
                    v["cau_hoi"] += them
                    v["hoi_kho"] = v["hoi_kho"] and v["hoi_kho"] + them
    if kiem_ke is not None and kiem_ke.ghi_chu:
        ghi_theo = {khoa_ma(m): ghi for m, ghi in kiem_ke.ghi_chu.items()}
        for v in ra.viec:
            if v["loai"] in _VIEC_KHO:
                ghi_o = [f"{m}: {ghi.rstrip('.')}" for m in v["ma"] if (ghi := ghi_theo.get(khoa_ma(m)))]
                v["so_lieu"] += [f"Người đếm ghi ở {x}." for x in ghi_o]
                if ghi_o:           # đừng hỏi lại như chưa ai nói
                    # Lời ghi chú hay có tên khách ("anh Tú chưa lấy 5"), mà hai tin nhắn đi qua điện thoại: chỉ nhắc là có ghi chú, nguyên lời nằm trong báo cáo.
                    them = f" Phiếu đếm đã có ghi chú ở {_ds([x.split(':')[0] for x in ghi_o], 5)}, xem lại ghi chú đó trước."
                    v["cau_hoi"] += them
                    v["hoi_kho"] = v["hoi_kho"] and v["hoi_kho"] + them
    ra.viec.sort(key=_thu_tu)
    ra.can_dem = _chon_ma_dem(lines, dm, ra.viec, set(kiem_ke.so_dem) if kiem_ke else set(), chon, so_ma_dem, {khoa_ma(m) for m in dem_ky_truoc},
                               {m: lech[m] for m in sorted(chua_doi, key=lambda m: (m not in chon, -abs(lech[m]) * (gia_von(dong[m]) or 0), m))})
    return ra


def _gom_cap(cap: list[CapMa]) -> list[list[CapMa]]:
    """Hai cặp chung một mã (một mã bù cho hai mã) là một việc."""
    nhom: list[list[CapMa]] = []
    for c in cap:
        for n in nhom:
            if any({c.so_ghi_thua, c.so_ghi_thieu} & {x.so_ghi_thua, x.so_ghi_thieu} for x in n):
                n.append(c)
                break
        else:
            nhom.append([c])
    return nhom


def _gom_ho(nhom: list[list[CapMa]], dm: DanhMuc) -> list[list[CapMa]]:
    """
    Ba bốn hãng của cùng một thứ lẫn nhau thì xé ra từng đôi là đoán mò, và một mã bị hỏi hai lần. Gộp cả họ thành một việc.
    Cặp đã bù nhau đúng bằng thì để riêng: đó là câu hỏi rõ nhất, gộp vào chỉ làm mờ đi.
    """
    ra: list[list[CapMa]] = []
    for n in nhom:
        ho = next((x for x in ra if not n[0].doi_bao_bi and not all(c.khop for c in n) and not x[0].doi_bao_bi and not all(c.khop for c in x)
                   and any(cung_ho(dm, a, b) for c in n for a in (c.so_ghi_thua, c.so_ghi_thieu) for d in x for b in (d.so_ghi_thua, d.so_ghi_thieu))), None)
        if ho is None:
            ra.append(list(n))
        else:
            ho.extend(n)
    return ra


def _thu_tu(v: dict[str, Any]) -> tuple[Any, ...]:
    return (_NHOM.index(v["nhom"]), MUC_DO.index(v["muc_do"]), v["chac_chan"] != KHOP, v["loai"] != "sai_don_vi", v.get("thuong", 0), -(v["tien"] or 0), v["loai"], v["ma"])


def _khop_ma_chon(ma_chon: Iterable[str], dm: DanhMuc) -> tuple[list[str], list[str]]:
    """Mã khách bảo đếm, gõ sao cũng được (hoa thường, khoảng trắng). Mã không có trong bảng thì trả lại để nói ra, không bỏ im."""
    theo_khoa = {khoa_ma(m): m for m in dm.dong}
    co: list[str] = []
    la: list[str] = []
    for m in ma_chon:
        if m.strip():
            (co if khoa_ma(m) in theo_khoa else la).append(theo_khoa.get(khoa_ma(m), m.strip()))
    return list(dict.fromkeys(co)), la


def _chon_ma_dem(lines: list[InventoryLine], dm: DanhMuc, viec: list[dict[str, Any]], da_dem: set[str], ma_chon: Iterable[str] = (), toi_da: int = TOI_DA_MA_DEM,
                ky_truoc: Iterable[str] = (), chua_doi: Optional[Mapping[str, float]] = None) -> list[dict[str, str]]:
    """
    Các mã đáng đi đếm nhất, mặc định mười: đếm cả kho thì chỉ cuối năm mới ai làm. Phiếu càng ngắn càng dễ sót: một cặp mã nhầm mà cả hai còn hàng thì
    bảng nhập xuất tồn không để lại dấu gì, máy chỉ đoán cặp nào dễ nhầm.

    Thứ tự: mã khách tự chọn cùng các mã dễ nhầm với nó; mã đang nghi nhầm; mã có đơn giá nhập lạ (đếm là biết sai giá hay sai số lượng);
    các cặp mã dễ nhầm có hàng ra vào nhiều; mã tồn nhiều tiền nhất. Mã vừa đếm rồi thì bỏ.
    Mã đã đếm ở kỳ trước (`ky_truoc`) mà không có gì đáng nghi thì nhường chỗ cho mã chưa đếm lần nào: kỳ nào cũng ra lại đúng mười mã cũ thì cả năm chỉ soi được mười mã.
    """
    chon: dict[str, str] = {}
    cu = frozenset(ky_truoc)
    con_dem = min(toi_da, sum(1 for m in dm.dong if m not in da_dem))
    if con_dem <= 0:         # đếm đủ cả kho rồi: đừng đi tìm mã bên kia cho từng mã lệch
        return []

    def them(ma: str, vi_sao: str) -> None:
        if ma in dm.dong and ma not in da_dem and ma not in chon and len(chon) < toi_da:
            chon[ma] = vi_sao

    ma_chon, chua_doi = [m for m in ma_chon if m not in (chua_doi or {})], chua_doi or {}
    # Chỉ chọn một hai mã thì dành gần hết phiếu cho các mã dễ nhầm với chúng: khách đang hỏi đúng chuyện đó, không hỏi cả kho.
    so_anh_em = max(2, min(_ANH_EM_TOI_DA, toi_da // max(len(ma_chon) + len(chua_doi), 1) - 1))
    for m, x in chua_doi.items():           # đã đếm, lệch bao nhiêu đã rõ, còn thiếu mã bên kia
        for k in anh_em_theo_lech(dm, m, x, so_anh_em + 1):
            them(k, f"có thể lẫn với {dm.dong[m].name or m}, mã đang {'thừa' if x > 0 else 'thiếu'} {_luong(abs(x))}")
        if len(chon) >= con_dem:
            break
    for m in ma_chon:
        them(m, "anh/chị chọn")
    for m in ma_chon:
        for k in anh_em(dm, m, so_anh_em):
            them(k, f"dễ nhầm với {dm.dong[m].name or m}")
    for v in viec:
        if v["loai"] in ("nham_ma", "ton_am") and v["chac_chan"] == NGHI:
            for m in v["ma"]:
                them(m, "đang nghi lẫn mã" if v["loai"] == "nham_ma" else "sổ đang âm")
    for v in viec:
        if v["loai"] == "don_gia_la":
            for m in v["ma"]:
                them(m, "đơn giá nhập lạ, đếm để biết sai giá hay sai số lượng")
    chay = sorted((d for d in lines if d.out_qty > _QTY_TOL and d.closing_qty > _QTY_TOL and khoa_ma(d.code) not in cu), key=lambda d: (-(d.out_qty * (gia_von(d) or 0)), d.code))
    for d in chay[:3 * toi_da]:
        if len(chon) >= toi_da - 2:
            break
        for k in anh_em(dm, d.code, 1):
            if dm.dong[k].closing_qty > _QTY_TOL and dm.bao_bi_gan(d.code, k) >= _BAO_BI_DE_NHAM:
                them(d.code, f"dễ nhầm với {dm.dong[k].name or k}, ra vào nhiều")
                them(k, f"dễ nhầm với {d.name or d.code}")
    for d in sorted(lines, key=lambda d: (khoa_ma(d.code) in cu, -(d.closing_value or 0), d.code)):
        if (d.closing_value or 0) > 0:
            them(d.code, "tồn nhiều tiền")
    for d in sorted(lines, key=lambda d: (khoa_ma(d.code) in cu, -d.closing_qty, d.code)):       # bảng không có cột tiền, hoặc đếm cả kho
        them(d.code, "chưa đếm")
    if toi_da > TOI_DA_MA_DEM and toi_da >= len(dm.dong):
        chon = {m: chon[m] for m in sorted(chon, key=lambda m: (bo_dau(dm.dong[m].name or m), m))}      # đếm cả kho thì xếp theo tên cho dễ dò
    return [{"ma": m, "ten": dm.dong[m].name, "dvt": dm.dong[m].unit, "vi_sao": v} for m, v in chon.items()]


def hoi_truoc(viec: list[dict[str, Any]], toi_da: int = 3) -> list[dict[str, Any]]:
    """Các việc lên màn đầu: phải là thứ cần hỏi người, không phải tin kinh doanh hay chuyện nhỏ."""
    return [v for v in viec if v["nhom"] != TIN and v["muc_do"] != "thấp"][:toi_da]


def tin_nhan_ke_toan(viec: list[dict[str, Any]], ky: str = "", toi_da: int = 5, cuoi_ky: Optional[dt.date] = None, chung_tu_den: Optional[dt.date] = None,
                     ngay_dem: Optional[dt.date] = None) -> str:
    """
    Một tin nhắn chép sẵn gửi kế toán. Rỗng khi không có gì cần hỏi kế toán.

    Câu đầu hỏi chứng từ đã vào sổ tới đâu: kế toán dịch vụ nhập theo đợt, sổ nhập dở thì mã nào cũng lệch mà không ai sai.
    """
    tat_ca = [v for v in hoi_truoc(viec, len(viec)) if v["hoi_ai"] in (KE_TOAN, KHO_TRUOC)]
    hoi, con = tat_ca[:toi_da], tat_ca[toi_da:]
    if not hoi:
        return ""
    dau = [f"Chào anh/chị, công ty vừa đặt bảng nhập xuất tồn{' ' + ky if ky else ''} cạnh {f'số kho đếm ngày {ngay_dem:%d/%m/%Y}' if ngay_dem else 'hàng trong kho'}. Có {len(hoi)} chỗ nhờ anh/chị xem giúp{' trước' if con else ''}. Đây là câu hỏi, chưa phải kết luận sổ sai."]
    if cuoi_ky and not (chung_tu_den and chung_tu_den >= cuoi_ky):
        dau.append(f"Cho hỏi trước: chứng từ đến hết ngày {cuoi_ky:%d/%m/%Y} đã vào sổ hết chưa? Chưa thì các chỗ dưới đây có thể chỉ là chưa nhập xong, anh/chị cứ để đó.")
    them = [f"Còn {len(con)} chỗ nữa để sau, chưa cần trả lời: " + "; ".join(v["tieu_de"] for v in con[:_TOI_DA_KE_THEM])
            + (f"; và {len(con) - _TOI_DA_KE_THEM} chỗ khác" if len(con) > _TOI_DA_KE_THEM else "") + "."] if con else []
    return "\n".join([*dau, *(f"{i}. {v['cau_hoi']}{' ' + v['phieu_nhan'] if v.get('phieu_nhan') else ''}" for i, v in enumerate(hoi, 1)), *them,
                      "Chỗ nào do công ty gửi chứng từ chậm hoặc thiếu thì anh/chị báo lại để bên này bổ sung. Cảm ơn anh/chị."])


def tin_nhan_kho(viec: list[dict[str, Any]], toi_da: int = 5) -> str:
    """Tin nhắn chép sẵn cho người giữ kho, gửi TRƯỚC tin cho kế toán. Rỗng khi không có gì cần hỏi kho."""
    hoi = [v["hoi_kho"] or v["cau_hoi"] for v in hoi_truoc(viec, len(viec)) if v["hoi_kho"] or v["hoi_ai"] == THU_KHO][:toi_da]
    if not hoi:
        return ""
    # Đếm lại sau vài ngày thì hàng đã chạy tiếp: không có số nhập, xuất từ lần đếm trước thì đếm đúng vẫn ra lệch.
    cuoi = ["Mã nào đếm lại thì ghi ngày đếm, kèm số đã nhập và đã xuất của mã đó từ lần đếm trước tới lúc đếm lại."] if any("Đếm lại giúp" in c for c in hoi) else []
    return "\n".join([f"Nhờ bên kho xem giúp {len(hoi)} chỗ sau, nhớ được gì thì báo, không nhớ cũng không sao:", *(f"{i}. {c}" for i, c in enumerate(hoi, 1)), *cuoi])


__all__ = ["CAN_HOI", "KHOP", "KetQuaViec", "KhoKhac", "NGHI", "SO_CAN_SUA", "TIN", "gia_von", "hoi_truoc", "lap_viec", "tin_nhan_ke_toan", "tin_nhan_kho"]
