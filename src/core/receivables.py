"""
src/core/receivables.py — soi công nợ phải thu / phải trả từ số dư đối tác.

CÁI NÀY LÀM ĐƯỢC, CÁI KIA KHÔNG
-------------------------------
Đầu vào là số dư từng đối tác, không có ngày hoá đơn. Nên:

  làm được   mức độ tập trung · số dư ngược dấu · đối tác trùng · vừa mua vừa
             bán · mã số thuế sai · phải thu bằng bao nhiêu ngày doanh thu
             (chỉ khi được đưa doanh thu cùng kỳ)
  KHÔNG làm  tuổi nợ (30/60/90 ngày) · nợ quá hạn · dự báo thu tiền

Tuổi nợ cần đầu vào khác, mỗi dòng một hoá đơn: `tuoi_no()` ở cuối tệp.

Ranh giới này được viết thẳng vào kết quả trả về (`không_phân_tích_được`) để
không ai đọc báo cáo rồi tưởng đã có phân tích tuổi nợ.

BẢNG SỐ DƯ CHỈ ĐỦ ĐỂ HỎI
------------------------
Mỗi đối tác một con số, không thấy phiếu nào. Nên trừ mã số thuế sai số kiểm tra,
mọi phát hiện ở đây là câu hỏi cho kế toán: kể đủ các nguyên nhân có thể, kể cả
chuyện bình thường (tiền ứng trước) và chuyện do chính công ty gửi chứng từ chậm.

Khách nợ tập trung hay phải thu nhiều ngày KHÔNG phải lỗi sổ, chỉ là tin kinh
doanh: luôn ở mức thấp. Đã gặp trên sổ thật: tiền nằm ở khách nhiều hơn nằm ở kho,
mà danh sách công nợ của phần mềm kế toán không làm ai để ý.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable, Optional

from src.core.bieu_mau import _tien
from src.core.findings import finding, sap_xep
from src.core.partner_import import KHACH_HANG, NHA_CUNG_CAP, KhoanNo, Partner
from src.core.tax_id import chuan_hoa, kiem_ma_so_thue
from src.core.utils import bo_dau

# --- Ngưỡng nghiệp vụ (đổi được, có lý do) --------------------------------
_MOT_KHACH_PCT = 20.0     # một khách từ 1/5 phải thu
_BA_KHACH_PCT = 50.0      # ba khách từ một nửa phải thu
# Từ sáu khách còn nợ trở xuống thì ba khách đầu LUÔN chiếm ít nhất một nửa, dù ai cũng nợ bằng
# nhau: hai ngưỡng trên vô nghĩa, chỉ nêu khi một khách vượt hẳn mức dưới.
_IT_KHACH = 6
_MOT_KHACH_PCT_KHI_IT = 40.0
# Khoản nợ lặt vặt không được làm danh sách trông như nhiều khách: chỉ đếm số khách nợ lớn nhất
# cần để gom đủ phần còn lại sau khi bỏ 1% nhỏ nhất.
_PHAN_LAT_VAT_PCT = 1.0
_NGAY_PHAI_THU_CAO = 90   # phải thu từ 90 ngày doanh thu
_TIEN_TOL = 1.0           # đồng

# Tên đối tác (đã bỏ dấu) có dấu hiệu là chi nhánh hay cửa hàng của một công ty khác.
# Chữ CN giữa tên thường là công nghiệp, công nghệ ("Công ty TNHH SX CN ..."), nên chỉ nhận khi có
# số đi kèm, đứng đầu hay cuối tên, sau dấu gạch, hoặc trong ngoặc.
_TEN_CHI_NHANH_RE = re.compile(
    r"\b(?:chi nhanh|cua hang|ch\d*|showroom|dia diem kinh doanh|van phong dai dien|vpdd|co so \d+)\b"
    r"|\b(?<!khu )(?<!cp )(?<!tnhh )cn ?(?:so )?\d+\b|(?:^|[-–—(,/] ?)cn\b(?! viet\b)|\b(?<!khu )(?<!thiet bi )cn$"
)

# Với khách thì mình XUẤT hoá đơn, với nhà cung cấp thì mình NHẬN hoá đơn: việc cần làm khác nhau.
_SUA_MST = {
    KHACH_HANG: "Hỏi lại khách, tra trên trang của Cục Thuế rồi sửa danh mục trước khi xuất "
                "hoá đơn tiếp theo.",
    NHA_CUNG_CAP: "So với hoá đơn họ đã xuất và trang tra cứu của Cục Thuế rồi sửa danh mục. "
                  "Nếu chính hoá đơn mua ghi sai thì hỏi kế toán trước khi khấu trừ thuế.",
}
_BO_SUNG_MST = {
    KHACH_HANG: "Hỏi khách rồi bổ sung trước lần xuất hoá đơn tiếp theo.",
    NHA_CUNG_CAP: "Lấy mã trên hoá đơn họ đã xuất để bổ sung vào danh mục.",
}


def _so_du(p: Partner) -> float:
    """Số dư để CỘNG. Chưa biết (None) thì không góp gì vào tổng — nhưng người gọi
    phải đếm riêng những dòng đó qua `_chua_biet`, không được coi chúng là 0.

    API khai rõ ở `tools.PartnerIn.balance`: "Bỏ trống = CHƯA BIẾT, không phải 0".
    Bản trước đổi thẳng None thành 0 rồi cộng, nên mẫu số của "một khách chiếm X%"
    co lại và X bị thổi lên, mà kết quả không hề nói có dòng nào bị bỏ.
    """
    return p.balance or 0.0


def _chua_biet(ds: Iterable[Partner]) -> list[Partner]:
    return [p for p in ds if p.balance is None]


def _tong(ds: Iterable[Partner]) -> float:
    return sum(_so_du(p) for p in ds)


def _khoa(p: Partner) -> str:
    """
    Khoá gộp đối tác giữa hai danh sách: ưu tiên mã số thuế, không có thì mã KÈM tên. Hai danh sách hay cùng đánh số từ 001, nên chỉ trùng mã
    chưa nói được là cùng một người.
    """
    mst = chuan_hoa(p.tax_id)
    return f"mst:{mst}" if mst else f"ma:{p.code.strip().upper()}|{' '.join(bo_dau(p.name).split())}"


def _gom(ds: Iterable[Partner]) -> dict[str, list[Partner]]:
    """
    Đối tác theo khoá gộp. Một pháp nhân có thể có nhiều mã (tách theo nơi giao hàng), nên phải giữ
    đủ, xếp theo mã để kết quả không phụ thuộc thứ tự dòng trong tệp.
    """
    ra: dict[str, list[Partner]] = {}
    for p in sorted(ds, key=lambda p: p.code):
        ra.setdefault(_khoa(p), []).append(p)
    return ra


def _tong_da_biet(ds: list[Partner]) -> Optional[float]:
    """Tổng các số dư ĐÃ BIẾT; không mã nào biết thì None, không phải 0."""
    biet = [p.balance for p in ds if p.balance is not None]
    return sum(biet) if biet else None


def _cac_ma(ds: list[Partner]) -> str:
    return ", ".join(p.code for p in ds)


def _dem_chua_biet(*nhom: list[Partner]) -> dict[str, Any]:
    """Phần bằng chứng nói tổng còn thiếu mấy mã; đủ hết, hoặc cả vai đều chưa biết, thì rỗng."""
    n = sum(len(_chua_biet(ds)) for ds in nhom if _tong_da_biet(ds) is not None)
    return {"số_mã_chưa_có_số_dư": n} if n else {}


# ---------------------------------------------------------------------------
# Từng phép kiểm
# ---------------------------------------------------------------------------

def _kiem_so_du_nguoc_dau(
    ds: list[Partner], la_khach: bool, ben_kia: Iterable[Partner] = ()
) -> list[dict[str, Any]]:
    """
    Phải thu âm = khách đã trả nhiều hơn số nợ ghi sổ. Phải trả âm = mình đã trả nhiều hơn số nợ.

    Thường là tiền ứng trước, hoặc chứng từ của bên kia chưa vào sổ. Số âm không hiện lên trong
    báo cáo tổng nào vì bị số dương của người khác che mất, nên phải nêu riêng từng đối tác.

    `ben_kia` là danh sách của vai còn lại: khách âm mà cũng là nhà cung cấp (hoặc ngược lại) thì
    nói luôn ở đây, không ra phát hiện thứ hai cho cùng đối tác.
    """
    theo_ben_kia = _gom(ben_kia)
    ra: list[dict[str, Any]] = []
    for p in ds:
        v = _so_du(p)
        if v >= -_TIEN_TOL:
            continue
        bang_chung: dict[str, Any] = {"số_dư": v, "mã_số_thuế": p.tax_id or None}
        so_tien = _tien(round(abs(v)))
        kia = theo_ben_kia.get(_khoa(p))
        if la_khach:
            tieu_de = "Khách hàng có số dư phải thu âm"
            goi_y = (
                f"Khách này đang dư {so_tien} đồng, tức sổ ghi khách đã trả nhiều hơn số nợ. "
                "Hỏi kế toán: đây là tiền khách ứng trước (bình thường), hàng đã giao mà chưa ghi "
                "doanh thu (kể cả vì công ty gửi chứng từ giao hàng chậm), hay tiền của khách khác "
                "ghi nhầm sang? Nếu đã giao hàng thì phải có hoá đơn từ ngày giao. Nếu chưa giao "
                "thì để nguyên là khách trả trước. Dịch vụ thu tiền trước thì khác: hỏi kế toán "
                "khi nào phải lập hoá đơn."
            )
            if kia:
                tieu_de += ", cũng là nhà cung cấp"
                bang_chung |= {"mã_nhà_cung_cấp": _cac_ma(kia),
                               "số_dư_phải_trả": _tong_da_biet(kia)} | _dem_chua_biet(kia)
                goi_y += (
                    " Đối tác này cũng là nhà cung cấp, nên xem thêm có khoản mua hàng nào của họ "
                    "đang ghi bên phải thu không."
                )
        else:
            tieu_de = "Nhà cung cấp có số dư phải trả âm"
            goi_y = (
                f"Sổ ghi đã trả nhà cung cấp này nhiều hơn số nợ {so_tien} đồng. Hỏi kế toán, theo "
                "thứ tự: (1) hoá đơn mua đã có mà chưa vào sổ, kể cả vì công ty gửi hoá đơn chậm; "
                "(2) tiền ứng trước cho đơn chưa giao (bình thường); (3) trả nhầm hoặc trả hai "
                "lần. Chưa loại trừ hai khả năng đầu thì chưa nên coi đây là tiền trả thừa."
            )
            if kia:
                tieu_de += ", cũng là khách hàng"
                bang_chung |= {"mã_khách_hàng": _cac_ma(kia),
                               "số_dư_phải_thu": _tong_da_biet(kia)} | _dem_chua_biet(kia)
                goi_y += (
                    " Đối tác này cũng là khách hàng, nên xem thêm có khoản bán hàng nào cho họ "
                    "đang ghi bên phải trả không."
                )
        ra.append(finding(
            "negative_receivable" if la_khach else "negative_payable",
            "trung bình", tieu_de, bang_chung,
            goi_y, code=p.code, product=p.label(), money_impact=abs(v),
        ))
    return ra


def _kiem_tap_trung(khach: list[Partner]) -> list[dict[str, Any]]:
    """
    Bao nhiêu phần trăm phải thu nằm ở một khách, và ở ba khách lớn nhất. Một phát hiện, mức thấp.

    Hai tỷ lệ nằm chung một phát hiện vì khách đầu cũng nằm trong ba khách đầu: tách ra là đếm
    một khoản nợ hai lần.
    """
    duong = [p for p in khach if _so_du(p) > _TIEN_TOL]
    tong = _tong(duong)
    if tong <= _TIEN_TOL or not duong:
        return []

    xep = sorted(duong, key=lambda p: -_so_du(p))
    dau, ba = xep[0], xep[:3]
    pct = _so_du(dau) / tong * 100
    pct3 = _tong(ba) / tong * 100
    # Số khách nợ lớn nhất cần để gom đủ 99% phải thu.
    con_lai, dang_ke = tong, 0
    while con_lai * 100 > tong * _PHAN_LAT_VAT_PCT:
        con_lai -= _so_du(xep[dang_ke])
        dang_ke += 1
    # Cả sổ chỉ vài khách mà hai người giữ gần hết thì khách đầu luôn chiếm từ một nửa trở lên, không nói lên điều gì. Sổ đông khách
    # mà vẫn vậy thì đó là ca tập trung nặng nhất, phải nói.
    if len(duong) <= 2 or dang_ke <= 2 and len(duong) - dang_ke <= _IT_KHACH:
        return []
    if dang_ke <= _IT_KHACH:
        if pct <= _MOT_KHACH_PCT_KHI_IT:
            return []
    elif pct < _MOT_KHACH_PCT and pct3 < _BA_KHACH_PCT:
        return []

    tieu_de = f"Khách nợ nhiều nhất chiếm {pct:.0f}% tiền phải thu"
    bang_chung: dict[str, Any] = {
        "khách": dau.label(), "số_dư": _so_du(dau),
        "tổng_phải_thu": round(tong), "tỷ_lệ_%": round(pct, 1),
    }
    # Chỉ có ba khách nợ đáng kể thì "ba khách đầu chiếm 100%" không nói thêm gì.
    if dang_ke > len(ba):
        tieu_de += f", ba khách đầu chiếm {pct3:.0f}%"
        bang_chung |= {
            "ba_khách_đầu": [p.label() for p in ba],
            "số_dư_ba_khách_đầu": [_so_du(p) for p in ba],
            "tỷ_lệ_ba_khách_đầu_%": round(pct3, 1),
        }
    # Tỷ lệ chỉ tính trên khách ĐÃ CÓ số dư. Có khách chưa biết số dư thì mẫu số
    # thật còn lớn hơn và tỷ lệ thật thấp hơn: nói ra trong bằng chứng, để người
    # đọc không tưởng tỷ lệ này là con số đầy đủ.
    if thieu := len(_chua_biet(khach)):
        bang_chung["khách_chưa_có_số_dư"] = thieu
    return [finding(
        "customer_concentration", "thấp", tieu_de, bang_chung,
        "Đây không phải lỗi sổ. Bảng này chỉ có khách đang nợ, khách trả ngay không nằm ở đây, nên "
        "chưa nói được công ty có phụ thuộc vài khách hay không: muốn biết phải xem doanh thu. Có "
        "thể xem các khách này có khoản nào quá hạn không (cần sổ chi tiết công nợ).",
        code=dau.code, product=dau.label(), money_impact=_so_du(dau),
    )]


def _kiem_vua_mua_vua_ban(
    khach: list[Partner], ncc: list[Partner]
) -> list[dict[str, Any]]:
    """
    Cùng một pháp nhân nằm ở cả hai danh sách.

    Hai số dư của cùng một đối tác nên được nhìn cùng lúc: nếu cùng dương thì có
    thể bù trừ, đỡ phải chuyển tiền hai chiều. Số dư ÂM ở vai nào thì
    `_kiem_so_du_nguoc_dau` đã nêu kèm vai kia, ở đây không nêu lại.

    Một pháp nhân có nhiều mã thì cộng các mã lại và ra MỘT phát hiện: xét từng mã thì cùng một
    khoản phải trả bị đem bù trừ nhiều lần.
    """
    theo_ncc = _gom(ncc)
    ra: list[dict[str, Any]] = []
    for khoa, k in _gom(khach).items():
        n = theo_ncc.get(khoa)
        if n is None:
            continue
        no_thu, no_tra = _tong_da_biet(k), _tong_da_biet(n)
        thu, tra = no_thu or 0.0, no_tra or 0.0
        thieu = _chua_biet(k + n)
        bang_chung = {
            "mã_khách_hàng": _cac_ma(k), "số_dư_phải_thu": no_thu,
            "mã_nhà_cung_cấp": _cac_ma(n), "số_dư_phải_trả": no_tra,
            "mã_số_thuế": next((p.tax_id for p in k + n if p.tax_id), None),
        } | _dem_chua_biet(k, n)
        if thu > _TIEN_TOL and tra > _TIEN_TOL:
            tien = min(thu, tra)
            ra.append(finding(
                "partner_both_roles", "trung bình",
                "Vừa là khách vừa là nhà cung cấp, công nợ hai chiều có thể bù trừ",
                bang_chung | {"bù_trừ_được": round(tien)},
                "Hai bên đang nợ lẫn nhau. Nếu muốn bù trừ thay vì chuyển tiền hai chiều: hợp đồng "
                "phải có điều khoản bù trừ, và hai bên ký biên bản đối chiếu. Hỏi kế toán hợp đồng "
                "hiện có đủ hai điều này chưa."
                + (f" Mã {_cac_ma(thieu)} chưa có số dư, nên số bù trừ được có thể khác."
                   if thieu else ""),
                code=k[0].code, product=k[0].label(), money_impact=tien,
            ))
            continue
        if any(_so_du(p) < -_TIEN_TOL for p in k + n) or (thu <= _TIEN_TOL and tra <= _TIEN_TOL):
            continue
        ra.append(finding(
            "partner_both_roles", "thấp",
            "Đối tác vừa là khách vừa là nhà cung cấp",
            bang_chung,
            f"Mã {_cac_ma(thieu)} chưa biết số dư nên chưa nói được hai bên có đang nợ lẫn nhau hay "
            "không. Hỏi kế toán số dư của mã này, rồi mới xét chuyện bù trừ."
            if thieu else
            "Không phải lỗi, chỉ để biết. Khi hai bên cùng nợ nhau thì có thể bù trừ, nếu hợp "
            "đồng có điều khoản bù trừ và hai bên ký biên bản đối chiếu.",
            code=k[0].code, product=k[0].label(),
        ))
    return ra


def _kiem_ma_so_thue(ds: list[Partner], nhan: str) -> list[dict[str, Any]]:
    """Mã số thuế sai số kiểm tra, trùng nhau, hoặc thiếu ở một pháp nhân."""
    ra: list[dict[str, Any]] = []
    theo_mst: dict[str, list[Partner]] = {}

    for p in ds:
        kq = kiem_ma_so_thue(p.tax_id)
        if kq.hop_le is False:
            ra.append(finding(
                "invalid_tax_id", "cao",
                f"Mã số thuế {nhan} không hợp lệ",
                {"mã_số_thuế": p.tax_id, "lý_do": kq.ly_do, "số_dư": p.balance},
                "Có thể gõ nhầm chữ số khi tạo đối tác, hoặc mã công ty đưa cho kế toán đã sai "
                "sẵn. " + _SUA_MST[nhan],
                code=p.code, product=p.label(),
            ))
        elif kq.la_dinh_danh_ca_nhan:
            # Số định danh 12 số dùng thay mã số thuế của cá nhân: không phải lỗi, chỉ là
            # không có số kiểm tra để đối chiếu. Báo ở đây là buộc tội nhầm.
            pass
        elif kq.hop_le is None and p.tax_id.strip():
            ra.append(finding(
                "invalid_tax_id", "trung bình",
                f"Mã số thuế {nhan} không đúng khuôn",
                {"mã_số_thuế": p.tax_id, "lý_do": kq.ly_do},
                "Mã số thuế trong nước có 10 chữ số, 13 chữ số cho đơn vị phụ thuộc, hoặc 12 chữ "
                "số nếu là số định danh cá nhân. Đối tác nước ngoài có thể dùng mã của nước họ, "
                "khi đó không phải lỗi. " + _SUA_MST[nhan],
                code=p.code, product=p.label(),
            ))
        elif kq.hop_le is None and p.la_phap_nhan():
            ra.append(finding(
                "missing_tax_id", "trung bình",
                f"Tổ chức nhưng chưa có mã số thuế trong danh mục {nhan}",
                {"tên": p.name, "số_dư": p.balance},
                "Tên có dạng tổ chức. Tổ chức trong nước thường có mã số thuế, tổ chức nước ngoài "
                "thì có thể không. Có thể công ty chưa đưa mã cho kế toán. " + _BO_SUNG_MST[nhan],
                code=p.code, product=p.label(),
            ))

        if kq.chuan_hoa:
            theo_mst.setdefault(kq.chuan_hoa, []).append(p)

    for mst, nhom in sorted(theo_mst.items()):
        if len(nhom) < 2:
            continue
        tong = _tong_da_biet(nhom)
        bang_chung: dict[str, Any] = {
            "mã_số_thuế": mst,
            "các_mã": [p.code for p in nhom],
            "tên": [p.name for p in nhom],
            "số_dư_từng_mã": [p.balance for p in nhom],
            "tổng_số_dư": None if tong is None else round(tong),
        } | _dem_chua_biet(nhom)
        # Chỉ mã 10 số mới có thể thiếu 3 số cuối của chi nhánh. Mọi mã cùng một tên thì tên không
        # cho biết mã nào là chi nhánh.
        khac_ten = len({bo_dau(p.name) for p in nhom}) > 1
        nhanh = [p.code for p in nhom
                 if len(mst) == 10 and khac_ten and _TEN_CHI_NHANH_RE.search(bo_dau(p.name))]
        if nhanh:
            bang_chung["mã_có_tên_giống_chi_nhánh"] = nhanh
            goi_y = (
                f"Tên của {', '.join(nhanh)} giống chi nhánh hoặc cửa hàng. Nếu là chi nhánh có mã "
                "số thuế 13 số thì ghi đúng mã 13 số cho mã đó, không gộp. Nếu cố ý tách mã theo "
                "nơi giao hàng thì giữ, chỉ cộng nợ khi đối chiếu. Cũng có thể là tạo trùng. Hỏi "
                "kế toán trước khi đổi gì."
            )
        else:
            goi_y = (
                "Có thể công ty cố ý tách mã (theo nơi giao hàng, theo hợp đồng), cũng có thể là "
                "tạo trùng. Tạo trùng thì công nợ đang bị chia nhỏ, nhìn từng mã sẽ tưởng nợ ít "
                "hơn thật. Hỏi kế toán các mã này tách có chủ ý không; nếu giữ thì cộng nợ lại khi "
                "đối chiếu."
            )
        ra.append(finding(
            "duplicate_partner", "trung bình",
            f"Một mã số thuế dùng cho {len(nhom)} mã {nhan} khác nhau",
            bang_chung, goi_y, code=nhom[0].code,
            money_impact=None if tong is None else sum(abs(_so_du(p)) for p in nhom),
        ))
    return ra


def _kiem_von_bi_chiem_dung(
    khach: list[Partner], doanh_thu_ngay: Optional[float], gia_von_ngay: Optional[float]
) -> list[dict[str, Any]]:
    """
    Phải thu bằng bao nhiêu ngày doanh thu (đã gồm thuế). Không có doanh thu thì không tính.

    KHÔNG chia cho giá vốn: phải thu gồm thuế GTGT và phần lãi, giá vốn thì không, nên số ngày ra
    cao hơn thật.
    """
    if not doanh_thu_ngay or doanh_thu_ngay <= 0:
        return []
    tong = sum(_so_du(p) for p in khach if _so_du(p) > 0)
    ngay = tong / doanh_thu_ngay
    if ngay < _NGAY_PHAI_THU_CAO:
        return []
    return [finding(
        "receivable_days_high", "thấp",
        f"Phải thu bằng khoảng {ngay:.0f} ngày doanh thu (đã gồm thuế)",
        {"tổng_phải_thu": round(tong), "doanh_thu_mỗi_ngày": round(doanh_thu_ngay),
         "giá_vốn_mỗi_ngày": round(gia_von_ngay) if gia_von_ngay and gia_von_ngay > 0 else None,
         "số_ngày": round(ngay, 1), "ngưỡng": _NGAY_PHAI_THU_CAO},
        "Đây không phải lỗi sổ. Số ngày này là trung bình cả kỳ, không phải hạn nợ của khách nào. "
        "Có thể do cho nợ dài, do bán nhiều vào cuối kỳ, hoặc do tiền đã về mà chưa ghi sổ. Muốn "
        "biết khoản nào quá hạn thì cần sổ chi tiết công nợ.",
        money_impact=tong,
    )]


# ---------------------------------------------------------------------------
# Điểm vào
# ---------------------------------------------------------------------------

_THIEU_DOANH_THU = (
    "Phải thu bằng bao nhiêu ngày bán hàng: chưa tính được, cần doanh thu cùng kỳ (đã gồm thuế). "
    "Chia cho giá vốn thì ra số ngày cao hơn thật, vì phải thu gồm cả thuế và phần lãi."
)
_THIEU_GIA_VON = (
    "Tồn kho và phải trả bằng bao nhiêu ngày, và chu kỳ tiền mặt: chưa tính được, cần giá vốn cùng kỳ."
)


def audit_partners(
    khach_hang: list[Partner],
    nha_cung_cap: Optional[list[Partner]] = None,
    *,
    gia_von_moi_ngay: Optional[float] = None,
    doanh_thu_moi_ngay: Optional[float] = None,
) -> dict[str, Any]:
    """
    Soi toàn bộ công nợ. `doanh_thu_moi_ngay` là doanh thu ĐÃ GỒM THUẾ của kỳ chia số ngày của
    kỳ; không có thì bỏ qua phép kiểm số ngày, không đoán bừa. `gia_von_moi_ngay` chỉ để ghi kèm:
    có giá vốn mà không có doanh thu thì kết quả nói rõ là chưa tính được số ngày.
    """
    ncc = list(nha_cung_cap or [])
    fs: list[dict[str, Any]] = []
    fs += _kiem_so_du_nguoc_dau(khach_hang, la_khach=True, ben_kia=ncc)
    fs += _kiem_so_du_nguoc_dau(ncc, la_khach=False, ben_kia=khach_hang)
    fs += _kiem_tap_trung(khach_hang)
    fs += _kiem_vua_mua_vua_ban(khach_hang, ncc)
    fs += _kiem_ma_so_thue(khach_hang, KHACH_HANG)
    fs += _kiem_ma_so_thue(ncc, NHA_CUNG_CAP)
    fs += _kiem_von_bi_chiem_dung(khach_hang, doanh_thu_moi_ngay, gia_von_moi_ngay)

    phai_thu = sum(_so_du(p) for p in khach_hang if _so_du(p) > 0)
    phai_tra = sum(_so_du(p) for p in ncc if _so_du(p) > 0)
    tom_tat: dict[str, Any] = {
        "số_khách_hàng": len(khach_hang),
        "số_nhà_cung_cấp": len(ncc),
        "tổng_phải_thu": round(phai_thu),
        "tổng_phải_trả": round(phai_tra),
        "khách_có_số_dư": sum(1 for p in khach_hang if abs(_so_du(p)) > _TIEN_TOL),
        # CHƯA BIẾT khác với bằng 0. Hai khoá này luôn có mặt (kể cả 0) để người
        # đọc phân biệt được "không có ai thiếu" với "không ai nói".
        "khách_chưa_có_số_dư": len(_chua_biet(khach_hang)),
        "nhà_cung_cấp_chưa_có_số_dư": len(_chua_biet(ncc)),
        "số_phát_hiện": len(fs),
        "không_phân_tích_được": [
            "Tuổi nợ (30/60/90 ngày) và nợ quá hạn — số dư không kèm ngày hoá đơn. "
            "Cần thêm 'Sổ chi tiết công nợ phải thu' mới tính được.",
        ],
    }
    thieu_khach, thieu_ncc = len(_chua_biet(khach_hang)), len(_chua_biet(ncc))
    if thieu_khach or thieu_ncc:
        tom_tat["không_phân_tích_được"].append(
            f"{thieu_khach} khách hàng và {thieu_ncc} nhà cung cấp CHƯA CÓ số dư "
            "(chưa biết, không phải bằng 0) — tổng phải thu, phải trả và các tỷ lệ "
            "tập trung chỉ tính trên những dòng còn lại."
        )
    if doanh_thu_moi_ngay and doanh_thu_moi_ngay > 0:
        tom_tat["phải_thu_quy_ra_ngày"] = round(phai_thu / doanh_thu_moi_ngay, 1)
    elif gia_von_moi_ngay and gia_von_moi_ngay > 0:
        tom_tat["không_phân_tích_được"].append(_THIEU_DOANH_THU)
    return {"findings": sap_xep(fs), "summary": tom_tat}


def suc_khoe_von_luu_dong(
    *,
    phai_thu: float,
    phai_tra: float,
    ton_kho: float,
    gia_von_moi_ngay: Optional[float] = None,
    doanh_thu_moi_ngay: Optional[float] = None,
) -> dict[str, Any]:
    """
    Ba con số kế toán quy về một câu hỏi: bao nhiêu tiền của mình đang không nằm
    trong tài khoản, và nó tương đương bao nhiêu ngày bán hàng.

    Phải thu và tồn kho là tiền mình đã bỏ ra chưa thu về; phải trả là tiền
    người khác cho mình dùng tạm. Hiệu số là vốn thực sự bị kẹt.

    Phải thu quy ra ngày theo DOANH THU ĐÃ GỒM THUẾ, tồn kho và phải trả theo GIÁ VỐN. Thiếu doanh
    thu hoặc giá vốn thì không có số ngày tương ứng và chu kỳ tiền mặt, và nói ra là thiếu gì. Phải trả cũng gồm
    thuế mà giá vốn thì không, nên số ngày phải trả vẫn hơi cao hơn thật: muốn đúng thì cần giá trị
    mua vào đã gồm thuế.
    """
    ket = phai_thu + ton_kho - phai_tra
    ra: dict[str, Any] = {
        "phải_thu": round(phai_thu),
        "tồn_kho": round(ton_kho),
        "phải_trả": round(phai_tra),
        "vốn_lưu_động_kẹt": round(ket),
    }
    ngay_thu = phai_thu / doanh_thu_moi_ngay if doanh_thu_moi_ngay and doanh_thu_moi_ngay > 0 else None
    if ngay_thu is not None:
        ra["phải_thu_ngày"] = round(ngay_thu, 1)
    if gia_von_moi_ngay and gia_von_moi_ngay > 0:
        ngay_ton, ngay_tra = ton_kho / gia_von_moi_ngay, phai_tra / gia_von_moi_ngay
        ra["tồn_kho_ngày"] = round(ngay_ton, 1)
        ra["phải_trả_ngày"] = round(ngay_tra, 1)
        if ngay_thu is None:
            ra["chưa_tính_được"] = [_THIEU_DOANH_THU]
        else:
            # Vòng quay tiền mặt: mua hàng → bán → thu tiền, trừ đi phần được nợ lại.
            ra["chu_kỳ_tiền_mặt_ngày"] = round(ngay_ton + ngay_thu - ngay_tra, 1)
    elif ngay_thu is not None:
        ra["chưa_tính_được"] = [_THIEU_GIA_VON]
    return ra


# ---------------------------------------------------------------------------
# Tuổi nợ theo hoá đơn
# ---------------------------------------------------------------------------

CHUA_DEN_HAN, HOM_NAY, CHUA_RO_HAN = "chưa đến hạn", "đến hạn hôm nay", "chưa xác định hạn"
NHOM_TUOI = (CHUA_DEN_HAN, HOM_NAY, "quá 1–30 ngày", "quá 31–60 ngày", "quá 61–90 ngày", "quá trên 90 ngày", CHUA_RO_HAN)


def _nhom(so_ngay_tre: int) -> str:
    if so_ngay_tre < 0:
        return CHUA_DEN_HAN
    if so_ngay_tre == 0:
        return HOM_NAY
    return NHOM_TUOI[2 if so_ngay_tre <= 30 else 3 if so_ngay_tre <= 60 else 4 if so_ngay_tre <= 90 else 5]


def tuoi_no(khoan: list[KhoanNo], ngay: dt.date) -> dict[str, Any]:
    """
    Còn nợ = cột còn phải thu; không có thì giá trị trừ đã thu. Thiếu một vế là CHƯA RÕ, không cộng 0.
    Hạn = hạn thanh toán; không có thì ngày hoá đơn cộng số ngày được nợ; thiếu thì "chưa xác định hạn".
    Trả thừa nằm riêng, không đem trừ nợ của hoá đơn khác (việc cấn trừ là của người).
    """
    nhom = {n: {"so_khoan": 0, "tien": 0} for n in NHOM_TUOI}
    chua_ro = du = lech = 0
    qua_han: list[dict[str, Any]] = []
    da_gap: set[tuple[str, str]] = set()
    lap = 0
    for k in khoan:
        if k.invoice.strip():
            khoa = (k.code.strip().upper(), k.invoice.strip().upper())
            lap += khoa in da_gap
            da_gap.add(khoa)
        tinh = None if k.amount is None or k.paid is None else k.amount - k.paid
        con = k.remaining if k.remaining is not None else tinh
        if con is None:
            chua_ro += 1
            continue
        lech += k.remaining is not None and tinh is not None and abs(k.remaining - tinh) > _TIEN_TOL
        if con < -_TIEN_TOL:
            du += round(-con)
            continue
        if con <= _TIEN_TOL:
            continue
        han = k.due_date
        if han is None and k.invoice_date is not None and k.term_days is not None:
            han = k.invoice_date + dt.timedelta(days=k.term_days)
        tre = None if han is None else (ngay - han).days
        ten_nhom = CHUA_RO_HAN if tre is None else _nhom(tre)
        nhom[ten_nhom]["so_khoan"] += 1
        nhom[ten_nhom]["tien"] += round(con)
        if tre is not None and tre > 0:
            qua_han.append({"code": k.code, "name": k.name, "invoice": k.invoice, "han": han, "tre": tre, "con": round(con)})
    con_no = sum(n["tien"] for n in nhom.values())
    co_han = sum(n["so_khoan"] for ten, n in nhom.items() if ten != CHUA_RO_HAN)
    biet_het = not (chua_ro or nhom[CHUA_RO_HAN]["so_khoan"])
    tong_qua_han = sum(q["con"] for q in qua_han)
    return {
        "nhom": nhom,
        "con_no": con_no if len(khoan) > chua_ro else None,
        # Không khoản nào biết hạn mà ghi "quá hạn 0 đ" là nói dối; chỉ ghi 0 khi mọi khoản đều tính được.
        "qua_han": tong_qua_han if co_han and (tong_qua_han or biet_het) else (0 if biet_het and khoan else None),
        "day_du": biet_het and not lap and not lech,
        "chua_ro_so_tien": chua_ro,
        "du_chua_can_tru": du,
        "hoa_don_lap": lap,
        "lech_so_con_lai": lech,
        "chi_tiet_qua_han": sorted(qua_han, key=lambda q: (-q["tre"], -q["con"])),
    }
