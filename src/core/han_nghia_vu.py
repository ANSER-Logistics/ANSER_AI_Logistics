"""
src/core/han_nghia_vu.py — hạn nghĩa vụ định kỳ của doanh nghiệp nhỏ: bảng quy tắc CÓ NGUỒN và phép tính ngày bằng mã. Không mô hình nào tham gia (R1).

ĐỌC TRƯỚC KHI SỬA
-----------------
- Mỗi quy tắc mang số hiệu căn cứ, đường dẫn và NHÃN BẰNG CHỨNG (đã đọc tới đâu). Chưa quy tắc nào được kế toán duyệt, nên mọi dòng ra
  với `duyet="can_xac_nhan"`. Duyệt thì ghi vào `DA_DUYET` kèm tên và ngày, không sửa nhãn bằng chứng cho đẹp.
- Điều kiện áp dụng có BA giá trị: có / không / chưa biết. Chưa biết thì vẫn hiện, kèm câu hỏi cần trả lời. Không bao giờ ẩn vì thiếu hồ sơ.
- Văn bản mới KHÔNG tự sinh hạn mới. `can_cu_lien_quan` chỉ gắn cờ "rà lại" khi tiêu đề văn bản mới nhắc tới số hiệu căn cứ.
- Lịch nghỉ chỉ biết trong khoảng `LICH_BIET_TU`..`LICH_BIET_DEN`; ngoài khoảng đó vẫn dời qua cuối tuần nhưng dòng mang `lich_nghi_da_biet=False`.

Nghiên cứu 01/12/2026; nguyên văn chín nguồn được đọc lại cùng ngày qua công cụ đọc trang (xem nhãn từng dòng). Đây không phải ý kiến pháp lý.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from src.core.utils import bo_dau

NGAY = dt.timedelta(days=1)

NHAN_BANG_CHUNG = {
    "G": "đã mở trang của chính cơ quan nhà nước",
    "VB": "đã mở bản chép văn bản trên trang khác",
    "T": "đã mở bài của nhà xuất bản pháp lý, báo hoặc hãng phần mềm",
    "TK": "mới thấy qua tóm tắt, chưa đọc nguyên văn",
}

# Tên người duyệt và ngày duyệt theo mã quy tắc. Rỗng = chưa ai duyệt.
DA_DUYET: dict[str, str] = {}

LUU_Y = (
    "Chưa dòng nào được kế toán duyệt: hỏi kế toán trước khi dựa vào.",
    "Danh sách không đầy đủ: thiếu nghĩa vụ ở đây không có nghĩa là doanh nghiệp không có nghĩa vụ đó.",
    "Địa phương có thể đặt mốc riêng sớm hơn; thông báo của cơ quan quản lý tại chỗ thắng bảng này.",
    "Coi thứ Bảy là ngày nghỉ khi dời hạn là suy luận, chưa có nguồn.",
    "Không hiện mức phạt: nhiều mức còn mâu thuẫn giữa các nguồn.",
)


def _khoang(a: dt.date, b: dt.date) -> list[dt.date]:
    return [a + i * NGAY for i in range((b - a).days + 1)]


# Lịch nghỉ lễ, Tết. 2027: trang Xây dựng chính sách của Chính phủ (đọc 01/12/2026). 27/07 và 24/11/2026: Tuổi Trẻ 21/11/2026.
NGAY_NGHI: frozenset[dt.date] = frozenset(
    [dt.date(2026, 11, 24)]
    + _khoang(dt.date(2027, 1, 1), dt.date(2027, 1, 3))
    + _khoang(dt.date(2027, 2, 4), dt.date(2027, 2, 10))
    + _khoang(dt.date(2027, 4, 16), dt.date(2027, 4, 18))
    + _khoang(dt.date(2027, 4, 30), dt.date(2027, 5, 3))
    + [dt.date(2027, 7, 27)]
    + _khoang(dt.date(2027, 9, 2), dt.date(2027, 9, 5))
    + [dt.date(2027, 11, 24)]
)
LICH_BIET_TU, LICH_BIET_DEN = dt.date(2026, 11, 1), dt.date(2027, 12, 31)
NGUON_LICH_NGHI = (
    "https://xaydungchinhsach.chinhphu.vn/lich-nghi-tet-nghi-le-2027-119261115134738791.htm",
    "https://tuoitre.vn/viet-nam-chinh-thuc-co-them-2-ngay-nghi-le-hang-nam-huong-nguyen-luong-100261121082729357.htm",
)


def la_ngay_lam_viec(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in NGAY_NGHI


def ngay_lam_viec_tu(d: dt.date) -> dt.date:
    """Ngày làm việc đầu tiên TỪ d trở đi (hạn "chậm nhất ngày X" rơi ngày nghỉ thì dời tới)."""
    while not la_ngay_lam_viec(d):
        d += NGAY
    return d


def ngay_lam_viec_den(d: dt.date) -> dt.date:
    """Ngày làm việc cuối cùng không sau d."""
    while not la_ngay_lam_viec(d):
        d -= NGAY
    return d


# Cách tính ngày phải xong từ ngày ghi trong văn bản.
DUNG_NGAY = "chậm nhất ngày"      # rơi ngày nghỉ thì dời tới
TRUOC_NGAY = "trước ngày"         # lấy ngày làm việc cuối cùng đứng trước (không suy ra là được dời tới)
HET_NGAY = "đến hết ngày"         # mốc cắt, không dời


def tinh_han(goc: dt.date, cach: str) -> dt.date:
    if cach == DUNG_NGAY:
        return ngay_lam_viec_tu(goc)
    if cach == TRUOC_NGAY:
        return ngay_lam_viec_den(goc - NGAY)
    if cach == HET_NGAY:
        return goc
    raise ValueError(f"cách tính hạn lạ: {cach}")


@dataclass(frozen=True)
class PhuongTien:
    ten: str
    phu_hieu_het_han: Optional[dt.date] = None
    kiem_dinh_het_han: Optional[dt.date] = None
    bao_hiem_het_han: Optional[dt.date] = None


@dataclass(frozen=True)
class HoSo:
    """Hồ sơ doanh nghiệp. `None` ở đâu cũng nghĩa là CHƯA BIẾT."""

    ky_khai_thue: Optional[str] = None                 # "thang" | "quy"
    loai_hinh: Optional[str] = None                    # "dntn_hop_danh" | "khac"
    tinh: Optional[str] = None
    co_lao_dong: Optional[bool] = None
    dong_bhxh_hang_thang: Optional[bool] = None
    cho_thue_lai_lao_dong: Optional[bool] = None
    pccc: Optional[str] = None                         # "phu_luc_2" | "phu_luc_1" | "khong"
    co_giay_phep_moi_truong: Optional[bool] = None
    nop_phi_duong_bo_theo_nam: Optional[bool] = None
    dung_hoa_don_dien_tu: Optional[bool] = None
    ngay_bat_dau_nghi_tet: Optional[dt.date] = None
    tong_tai_san: dict[int, int] = field(default_factory=dict)      # năm của báo cáo tài chính -> tổng tài sản ngày 31/12
    phuong_tien: tuple[PhuongTien, ...] = ()


CAU_HOI = {
    "ky_khai_thue": "Doanh nghiệp khai thuế GTGT, TNCN theo tháng hay theo quý?",
    "loai_hinh": "Doanh nghiệp có phải doanh nghiệp tư nhân hoặc công ty hợp danh không?",
    "tinh": "Trụ sở chính ở tỉnh, thành nào?",
    "co_lao_dong": "Doanh nghiệp có thuê người lao động không?",
    "dong_bhxh_hang_thang": "Doanh nghiệp đóng bảo hiểm xã hội theo tháng không?",
    "cho_thue_lai_lao_dong": "Doanh nghiệp có hoạt động cho thuê lại lao động không?",
    "pccc": "Kho, cơ sở thuộc Phụ lục I hay Phụ lục II Nghị định 105/2025/NĐ-CP, hay không thuộc?",
    "co_giay_phep_moi_truong": "Doanh nghiệp có giấy phép hoặc đăng ký môi trường không?",
    "nop_phi_duong_bo_theo_nam": "Xe của doanh nghiệp nộp phí sử dụng đường bộ theo năm dương lịch không?",
    "dung_hoa_don_dien_tu": "Doanh nghiệp có phát hành hoá đơn điện tử không?",
    "ngay_bat_dau_nghi_tet": "Doanh nghiệp cho nghỉ Tết từ ngày nào?",
    "tong_tai_san": "Tổng tài sản trên báo cáo tài chính ngày 31/12 năm trước là bao nhiêu đồng?",
}

# (áp dụng hay chưa biết, trường hồ sơ còn thiếu)
ApDung = tuple[Optional[bool], Optional[str]]


def _theo_co(truong: str) -> Callable[[HoSo], ApDung]:
    def f(h: HoSo) -> ApDung:
        v = getattr(h, truong)
        return v, None if v is not None else truong
    return f


def _luon(_: HoSo) -> ApDung:
    return True, None


def _khai_thang(h: HoSo) -> ApDung:
    return (None, "ky_khai_thue") if h.ky_khai_thue is None else (h.ky_khai_thue == "thang", None)


def _khai_quy(h: HoSo) -> ApDung:
    return (None, "ky_khai_thue") if h.ky_khai_thue is None else (h.ky_khai_thue == "quy", None)


def _loai(gia_tri: str) -> Callable[[HoSo], ApDung]:
    def f(h: HoSo) -> ApDung:
        return (None, "loai_hinh") if h.loai_hinh is None else (h.loai_hinh == gia_tri, None)
    return f


def _can_lao_dong(truong: str) -> Callable[[HoSo], ApDung]:
    """Nghĩa vụ riêng trong phạm vi người có thuê lao động: không thuê ai thì khỏi hỏi tiếp."""
    def f(h: HoSo) -> ApDung:
        return (False, None) if h.co_lao_dong is False else _theo_co(truong)(h)
    return f


def _pccc(h: HoSo) -> ApDung:
    if h.pccc is None:
        return None, "pccc"
    if h.pccc == "phu_luc_2":
        return True, None
    return (None, None) if h.pccc == "phu_luc_1" else (False, None)


def _tinh_chuan(tinh: str) -> str:
    chu = bo_dau(tinh).casefold()
    chu = re.sub(r"\b(thanh pho|tinh|tp)\b\.?", " ", chu)
    return " ".join(chu.replace(".", " ").split())


def _o_tinh(ten: str) -> Callable[[HoSo], ApDung]:
    def f(h: HoSo) -> ApDung:
        if h.co_lao_dong is False:
            return False, None
        if not h.tinh:
            return None, "tinh"
        return _tinh_chuan(h.tinh) == ten, None
    return f


# Một mốc gốc trong một năm: (nhãn kỳ, ngày ghi trong văn bản)
Moc = Callable[[int], Iterator[tuple[str, dt.date]]]


def _cuoi_thang(nam: int, thang: int) -> dt.date:
    return dt.date(nam, thang, calendar.monthrange(nam, thang)[1])


def _thang_sau(nam: int, thang: int) -> tuple[int, int]:
    return (nam + 1, 1) if thang == 12 else (nam, thang + 1)


def _hang_thang(ngay: Optional[int]) -> Moc:
    """Kỳ tháng m/nam, hạn ở tháng sau: ngày `ngay`, hoặc ngày cuối tháng khi `ngay` là None."""
    def f(nam: int) -> Iterator[tuple[str, dt.date]]:
        for m in range(1, 13):
            y2, m2 = _thang_sau(nam, m)
            yield f"tháng {m}/{nam}", _cuoi_thang(y2, m2) if ngay is None else dt.date(y2, m2, ngay)
    return f


def _hang_quy(nam: int) -> Iterator[tuple[str, dt.date]]:
    """Hạn là ngày cuối của tháng đầu quý tiếp theo."""
    for q, (y2, m2) in enumerate(((nam, 4), (nam, 7), (nam, 10), (nam + 1, 1)), 1):
        yield f"quý {q}/{nam}", _cuoi_thang(y2, m2)


def _hang_nam(*moc: tuple[str, int, int, int]) -> Moc:
    """Mỗi mốc: (nhãn có {nam} là năm của KỲ, số năm cộng vào, tháng, ngày)."""
    def f(nam: int) -> Iterator[tuple[str, dt.date]]:
        for nhan, cong, thang, ngay in moc:
            yield nhan.format(nam=nam), dt.date(nam + cong, thang, ngay)
    return f


def _mot_lan(nhan: str, ngay: dt.date) -> Moc:
    def f(nam: int) -> Iterator[tuple[str, dt.date]]:
        if nam == ngay.year:
            yield nhan, ngay
    return f


@dataclass(frozen=True)
class QuyTac:
    ma: str
    ten: str
    cach: str
    moc: Moc
    ap_dung: Callable[[HoSo], ApDung]
    can_cu: str
    nguon: str
    bang_chung: str
    so_hieu: tuple[str, ...] = ()
    ghi_chu: tuple[str, ...] = ()


_LV = "https://luatvietnam.vn/"
_ND252 = "https://lawplayer.com/vn/act/vn-congbao-469958"
_BAO_CAO_LD = _LV + "lao-dong-tien-luong/tong-hop-bao-cao-lao-dong-cuoi-nam-doanh-nghiep-can-thuc-hien-562-115815-article.html"
_ATVSLD_TINH = _LV + "lao-dong-tien-luong/danh-sach-van-ban-huong-dan-bao-cao-an-toan-ve-sinh-lao-dong-2026-cua-34-tinh-thanh-562-116104-article.html"
_QUY_THIEN_TAI = _LV + "doanh-nghiep/doanh-nghiep-phai-dong-quy-phong-chong-thien-tai-bao-nhieu-tien-moi-nam-561-116119-article.html"
_BCTC = "https://amis.misa.vn/33314/phat-cham-nop-bao-cao-tai-chinh/"
_GHI_CHU_QUY = ("Mức cả năm 0,02% tổng tài sản trên báo cáo tài chính cuối năm trước, tối thiểu 500.000 đồng, tối đa 100 triệu đồng.",
                "Cấp có thẩm quyền ở tỉnh có thể miễn, giảm hoặc đặt hướng dẫn riêng.")

QUY_TAC: tuple[QuyTac, ...] = (
    QuyTac("thue_thang", "Nộp hồ sơ khai thuế theo tháng (GTGT, TNCN) và tiền thuế", DUNG_NGAY, _hang_thang(20), _khai_thang,
           "Nghị định 252/2026/NĐ-CP, Điều 10 khoản 2; dời ngày nghỉ theo Điều 3 khoản 7", _ND252, "VB", ("252/2026/NĐ-CP",)),
    QuyTac("thue_quy", "Nộp hồ sơ khai thuế theo quý và tiền thuế", DUNG_NGAY, _hang_quy, _khai_quy,
           "Nghị định 252/2026/NĐ-CP, Điều 10 khoản 3", _ND252, "VB", ("252/2026/NĐ-CP",)),
    QuyTac("tndn_tam_nop", "Tạm nộp thuế thu nhập doanh nghiệp theo quý (nộp tiền)", DUNG_NGAY, _hang_quy, _luon,
           "Nghị định 252/2026/NĐ-CP, Điều 24 khoản 2", _ND252, "TK", ("252/2026/NĐ-CP",)),
    QuyTac("quyet_toan_nam", "Hồ sơ quyết toán thuế năm (TNDN; TNCN khấu trừ của doanh nghiệp)", DUNG_NGAY,
           _hang_nam(("năm {nam}", 1, 3, 31)), _luon, "Nghị định 252/2026/NĐ-CP, Điều 10 khoản 5", _ND252, "VB", ("252/2026/NĐ-CP",),
           ("Tính cho kỳ kế toán trùng năm dương lịch.",)),
    QuyTac("bctc_30_ngay", "Nộp báo cáo tài chính năm (hạn 30 ngày)", DUNG_NGAY, _hang_nam(("năm {nam}", 1, 1, 30)),
           _loai("dntn_hop_danh"), "Quy định thời hạn báo cáo tài chính theo loại hình", _BCTC, "T"),
    QuyTac("bctc_90_ngay", "Nộp báo cáo tài chính năm (hạn 90 ngày)", DUNG_NGAY, _hang_nam(("năm {nam}", 1, 3, 31)),
           _loai("khac"), "Quy định thời hạn báo cáo tài chính theo loại hình", _BCTC, "T"),
    QuyTac("bhxh_thang", "Đóng bảo hiểm xã hội bắt buộc theo tháng", DUNG_NGAY, _hang_thang(None), _can_lao_dong("dong_bhxh_hang_thang"),
           "Luật Bảo hiểm xã hội 41/2024/QH15, Điều 34 khoản 4",
           "https://xaydungchinhsach.chinhphu.vn/toan-van-luat-so-41-2024-qh15-bao-hiem-xa-hoi-119240723163650489.htm", "G", ("41/2024/QH15",),
           ("Dời qua ngày nghỉ là suy luận: cơ quan bảo hiểm địa phương yêu cầu khác thì theo họ.",
            "Bảo hiểm y tế, bảo hiểm thất nghiệp, kinh phí công đoàn thường nộp cùng đợt (mới thấy qua tóm tắt).")),
    QuyTac("quy_thien_tai_dot_1", "Quỹ phòng, chống thiên tai: đợt 1, tối thiểu 50% số cả năm", TRUOC_NGAY,
           _hang_nam(("năm {nam}", 0, 7, 31)), _luon, "Nghị định 78/2021/NĐ-CP, Điều 12 khoản 1 và Điều 15 khoản 5", _QUY_THIEN_TAI, "T",
           ("78/2021/NĐ-CP", "53/2026/NĐ-CP"), _GHI_CHU_QUY),
    QuyTac("quy_thien_tai_dot_2", "Quỹ phòng, chống thiên tai: nộp phần còn lại", TRUOC_NGAY,
           _hang_nam(("năm {nam}", 0, 11, 30)), _luon, "Nghị định 78/2021/NĐ-CP, Điều 12 khoản 1 và Điều 15 khoản 5", _QUY_THIEN_TAI, "T",
           ("78/2021/NĐ-CP", "53/2026/NĐ-CP"), _GHI_CHU_QUY),
    QuyTac("bc_lao_dong_giua_nam", "Báo cáo tình hình sử dụng lao động 6 tháng đầu năm", TRUOC_NGAY,
           _hang_nam(("6 tháng đầu năm {nam}", 0, 6, 5)), _theo_co("co_lao_dong"),
           "Nghị định 145/2020/NĐ-CP (sửa đổi)", _BAO_CAO_LD, "TK", ("145/2020/NĐ-CP", "129/2025/NĐ-CP")),
    QuyTac("bc_lao_dong_cuoi_nam", "Báo cáo tình hình sử dụng lao động cuối năm", TRUOC_NGAY,
           _hang_nam(("năm {nam}", 0, 12, 5)), _theo_co("co_lao_dong"),
           "Nghị định 129/2025/NĐ-CP, Điều 71; Nghị định 145/2020/NĐ-CP", _BAO_CAO_LD, "T", ("145/2020/NĐ-CP", "129/2025/NĐ-CP")),
    QuyTac("bc_atvsld_nam", "Báo cáo công tác an toàn, vệ sinh lao động năm", TRUOC_NGAY,
           _hang_nam(("năm {nam}", 1, 1, 10)), _theo_co("co_lao_dong"),
           "Thông tư 07/2016/TT-BLĐTBXH, Điều 10", _BAO_CAO_LD, "T", ("07/2016/TT-BLĐTBXH",),
           ("Một số tỉnh đặt mốc sớm hơn.",)),
    QuyTac("bc_tai_nan_ld_nam", "Báo cáo tai nạn lao động năm", TRUOC_NGAY, _hang_nam(("năm {nam}", 1, 1, 10)),
           _theo_co("co_lao_dong"), "Nghị định 39/2016/NĐ-CP, Điều 24 khoản 1", _BAO_CAO_LD, "T", ("39/2016/NĐ-CP",)),
    QuyTac("bc_y_te_ld_giua_nam", "Báo cáo y tế lao động 6 tháng đầu năm", TRUOC_NGAY,
           _hang_nam(("6 tháng đầu năm {nam}", 0, 7, 5)), _theo_co("co_lao_dong"),
           "Thông tư 19/2016/TT-BYT", _BAO_CAO_LD, "TK", ("19/2016/TT-BYT",)),
    QuyTac("bc_y_te_ld_cuoi_nam", "Báo cáo y tế lao động 6 tháng cuối năm", TRUOC_NGAY,
           _hang_nam(("6 tháng cuối năm {nam}", 1, 1, 10)), _theo_co("co_lao_dong"),
           "Thông tư 19/2016/TT-BYT, Điều 10", _BAO_CAO_LD, "T", ("19/2016/TT-BYT",)),
    QuyTac("bc_bhtn_nam", "Báo cáo tình hình tham gia bảo hiểm thất nghiệp năm", TRUOC_NGAY, _hang_nam(("năm {nam}", 1, 1, 15)),
           _theo_co("co_lao_dong"), "Nghị định 374/2025/NĐ-CP, Điều 32 khoản 7", _BAO_CAO_LD, "T", ("374/2025/NĐ-CP",)),
    QuyTac("bc_cho_thue_lai", "Báo cáo hoạt động cho thuê lại lao động năm", TRUOC_NGAY, _hang_nam(("năm {nam}", 0, 12, 20)),
           _can_lao_dong("cho_thue_lai_lao_dong"), "Nghị định 145/2020/NĐ-CP, Điều 31 khoản 2", _BAO_CAO_LD, "T", ("145/2020/NĐ-CP",)),
    QuyTac("atvsld_ha_noi_2026", "Hà Nội: báo cáo định kỳ an toàn, vệ sinh lao động 2026 (mốc riêng)", TRUOC_NGAY,
           _mot_lan("năm 2026", dt.date(2026, 12, 5)), _o_tinh("ha noi"), "Công văn 8933/SNV-VLATLĐ của Sở Nội vụ Hà Nội",
           _ATVSLD_TINH, "T", ("8933/SNV-VLATLĐ",)),
    QuyTac("atvsld_dong_nai_2026", "Đồng Nai: báo cáo thực hiện pháp luật lao động và an toàn, vệ sinh lao động 2026 (mốc riêng)",
           TRUOC_NGAY, _mot_lan("năm 2026", dt.date(2026, 12, 25)), _o_tinh("dong nai"), "Công văn 9881/SNV-LĐ của Sở Nội vụ Đồng Nai",
           _ATVSLD_TINH, "T", ("9881/SNV-LĐ",)),
    QuyTac("pccc_giua_nam", "Báo cáo công tác phòng cháy, chữa cháy 6 tháng đầu năm", TRUOC_NGAY,
           _hang_nam(("6 tháng đầu năm {nam}", 0, 6, 15)), _pccc, "Nghị định 105/2025/NĐ-CP, Điều 14 khoản 2",
           _LV + "tin-van-ban-moi/co-so-nao-phai-bao-cao-pccc-6-thang-cuoi-nam-186-116228-article.html", "T", ("105/2025/NĐ-CP",),
           ("Cơ sở chỉ thuộc Phụ lục I (ngoài Phụ lục II) kiểm tra mỗi năm một lần: hỏi kế toán hoặc cơ quan quản lý mốc báo cáo.",)),
    QuyTac("pccc_cuoi_nam", "Báo cáo công tác phòng cháy, chữa cháy 6 tháng cuối năm", TRUOC_NGAY,
           _hang_nam(("6 tháng cuối năm {nam}", 0, 12, 15)), _pccc, "Nghị định 105/2025/NĐ-CP, Điều 14 khoản 2",
           _LV + "tin-van-ban-moi/co-so-nao-phai-bao-cao-pccc-6-thang-cuoi-nam-186-116228-article.html", "T", ("105/2025/NĐ-CP",),
           ("Cơ sở chỉ thuộc Phụ lục I (ngoài Phụ lục II) kiểm tra mỗi năm một lần: hỏi kế toán hoặc cơ quan quản lý mốc báo cáo.",)),
    QuyTac("bc_moi_truong_nam", "Báo cáo công tác bảo vệ môi trường năm", TRUOC_NGAY, _hang_nam(("năm {nam}", 1, 1, 15)),
           _theo_co("co_giay_phep_moi_truong"), "Quy định báo cáo công tác bảo vệ môi trường",
           "https://vinaenvi.vn/blogs/tu-van-moi-truong/bao-cao-cong-tac-bao-ve-moi-truong-nam-2026", "TK"),
    QuyTac("phi_duong_bo_nam", "Nộp phí sử dụng đường bộ cho cả năm tới", TRUOC_NGAY, _hang_nam(("năm {nam}", 0, 1, 1)),
           _theo_co("nop_phi_duong_bo_theo_nam"), "Nghị định 364/2025/NĐ-CP",
           _LV + "thue/nghi-dinh-364-2025-nd-cp-quy-dinh-muc-thu-che-do-thu-nop-mien-quan-ly-va-su-dung-phi-su-dung-duong-bo-thu-qua-dau-phuong-tien-doi-voi-xe-o-to-423244-d1.html",
           "TK", ("364/2025/NĐ-CP",)),
    QuyTac("hoa_don_210", "Hỏi nhà cung cấp hoá đơn điện tử đã dùng thông điệp 2.1.1 chưa (bản 2.1.0 chỉ được nhận đến mốc này)", HET_NGAY,
           _mot_lan("chuyển chuẩn dữ liệu", dt.date(2026, 12, 31)), _theo_co("dung_hoa_don_dien_tu"), "Quyết định 1233/QĐ-CT, Điều 2",
           _LV + "thue/quyet-dinh-1233-qd-ct-2026-quy-dinh-thanh-phan-du-lieu-hoa-don-chung-tu-dien-tu-446016-d1.html", "T", ("1233/QĐ-CT",)),
    QuyTac("giam_thue_gtgt_het", "Hết thời hạn giảm thuế GTGT còn 8% (kiểm xem có được gia hạn)", HET_NGAY,
           _mot_lan("giảm thuế 2025-2026", dt.date(2026, 12, 31)), _luon, "Nghị quyết 204/2025/QH15 và Nghị định 174/2025/NĐ-CP",
           "https://hcc.nghean.gov.vn/tin-tong-hop/toan-van-nghi-quyet-so-204-2025-qh15-ve-giam-thue-gia-tri-gia-tang-2308.html", "VB",
           ("204/2025/QH15", "174/2025/NĐ-CP"),
           ("Hoá đơn lập sau mốc này mà vẫn tính 8% là sai, trừ khi có văn bản gia hạn.",)),
)

# Giấy tờ theo xe: (trường, mã, tên, nhắc trước bao nhiêu ngày, căn cứ, nguồn, nhãn, số hiệu, ghi chú)
_GIAY_XE = (
    ("phu_hieu_het_han", "xe_phu_hieu", "Phù hiệu xe hết hạn", 15, "Nghị định 218/2026/NĐ-CP", "https://lawplayer.com/vn/act/vn-congbao-469823",
     "VB", ("218/2026/NĐ-CP",), "Được đề nghị cấp lại trong 15 ngày tính đến ngày hết hạn."),
    ("kiem_dinh_het_han", "xe_kiem_dinh", "Giấy chứng nhận kiểm định xe hết hạn", 30, "Quy định chu kỳ kiểm định xe cơ giới",
     "https://baochinhphu.vn/chu-ky-kiem-dinh-xe-co-gioi-ap-dung-tu-1-1-2025-102241218171445732.htm", "TK", (),
     "Nhắc trước 30 ngày là lựa chọn của phần mềm; ngày hết hạn lấy trên giấy."),
    ("bao_hiem_het_han", "xe_bao_hiem", "Bảo hiểm trách nhiệm dân sự xe hết hạn", 30, "Nghị định 67/2023/NĐ-CP",
     "https://vcci.com.vn/legal-document/nghi-dinh-672023nd-cp-quy-dinh-ve-bao-hiem-bat-buoc-trach-nhiem-dan-su-cua-chu-xe-co-gioi-bao-hiem-chay-no-bat-buoc-bao-hiem-bat-buoc-trong-hoat-dong-dau-tu-xay-dung",
     "TK", ("67/2023/NĐ-CP",), "Nhắc trước 30 ngày là lựa chọn của phần mềm; ngày hết hạn lấy trên giấy."),
)


def tien_quy_thien_tai(tong_tai_san: int) -> int:
    """0,02% tổng tài sản (làm tròn tới đồng), kẹp trong 500.000 và 100.000.000 đồng."""
    if tong_tai_san < 0:
        raise ValueError("tổng tài sản không được âm")
    return min(max((tong_tai_san * 2 + 5_000) // 10_000, 500_000), 100_000_000)


def _tinh_trang(han: dt.date, hom_nay: dt.date) -> str:
    cach = (han - hom_nay).days
    if cach < 0:
        return "da_qua"
    if cach == 0:
        return "hom_nay"
    return "trong_7_ngay" if cach <= 7 else "sap_toi"


def _dong(ma: str, ten: str, ky: str, goc: dt.date, cach: str, han: dt.date, hom_nay: dt.date, ap: Optional[bool], thieu: Optional[str],
          can_cu: str, nguon: str, bang_chung: str, ghi_chu: tuple[str, ...]) -> dict[str, Any]:
    return {
        "ma": ma, "ten": ten, "ky": ky, "ngay_van_ban": goc.isoformat(), "cach_tinh": cach, "han": han.isoformat(),
        "con_ngay": (han - hom_nay).days, "tinh_trang": _tinh_trang(han, hom_nay),
        "ap_dung": "co" if ap is True else "chua_biet", "cau_hoi": CAU_HOI[thieu] if thieu else None,
        "duyet": "da_duyet" if ma in DA_DUYET else "can_xac_nhan", "nguoi_duyet": DA_DUYET.get(ma),
        "can_cu": can_cu, "nguon": nguon, "bang_chung": bang_chung, "bang_chung_nghia": NHAN_BANG_CHUNG[bang_chung],
        "lich_nghi_da_biet": cach == HET_NGAY or (LICH_BIET_TU <= min(goc, han) and max(goc, han) <= LICH_BIET_DEN),
        "ghi_chu": list(ghi_chu),
    }


def tinh_han_sap_toi(ho_so: HoSo, hom_nay: dt.date, so_ngay: int = 60, qua_ngay: int = 14) -> dict[str, Any]:
    """
    Các hạn có ngày phải xong trong khoảng [hom_nay - qua_ngay, hom_nay + so_ngay], xếp theo ngày.

    Hạn vừa qua vẫn trả về (`tinh_trang="da_qua"`) để người dùng kiểm đã làm chưa; phần mềm không biết họ đã nộp hay chưa.
    """
    tu, den = hom_nay - qua_ngay * NGAY, hom_nay + so_ngay * NGAY
    muc: list[dict[str, Any]] = []
    thieu_truong: dict[str, str] = {}

    for q in QUY_TAC:
        ap, thieu = q.ap_dung(ho_so)
        if ap is False:
            continue
        for nam in range(tu.year - 1, den.year + 2):
            for ky, goc in q.moc(nam):
                han = tinh_han(goc, q.cach)
                if not tu <= han <= den:
                    continue
                d = _dong(q.ma, q.ten, ky, goc, q.cach, han, hom_nay, ap, thieu, q.can_cu, q.nguon, q.bang_chung, q.ghi_chu)
                if q.ma.startswith("quy_thien_tai"):
                    _gan_tien_quy(d, ho_so, goc.year, dot_1=q.ma.endswith("dot_1"), thieu_truong=thieu_truong)
                muc.append(d)
                if thieu:
                    thieu_truong[thieu] = CAU_HOI[thieu]

    muc += _han_nghi_tet(ho_so, hom_nay, tu, den, thieu_truong)
    muc += _han_giay_xe(ho_so, hom_nay, tu, den)
    muc.sort(key=lambda d: (d["han"], d["ap_dung"] != "co", d["ma"]))
    return {
        "ok": True, "tinh_den": hom_nay.isoformat(), "tu_ngay": tu.isoformat(), "den_ngay": den.isoformat(), "muc": muc,
        "can_bo_sung": [{"truong": k, "cau_hoi": v} for k, v in sorted(thieu_truong.items())],
        "lich_nghi": {"biet_tu": LICH_BIET_TU.isoformat(), "biet_den": LICH_BIET_DEN.isoformat(), "nguon": list(NGUON_LICH_NGHI)},
        "luu_y": list(LUU_Y),
    }


def _gan_tien_quy(d: dict[str, Any], ho_so: HoSo, nam: int, dot_1: bool, thieu_truong: dict[str, str]) -> None:
    tai_san = ho_so.tong_tai_san.get(nam - 1)
    if tai_san is None:
        d["so_tien_ca_nam"] = d["so_tien_toi_thieu_dot_nay"] = None
        d["ghi_chu"].append(f"Chưa biết số tiền: thiếu tổng tài sản ngày 31/12/{nam - 1}.")
        thieu_truong["tong_tai_san"] = CAU_HOI["tong_tai_san"]
        return
    ca_nam = tien_quy_thien_tai(tai_san)
    d["so_tien_ca_nam"] = ca_nam
    # Đợt 2 là "phần còn lại": phụ thuộc đã nộp bao nhiêu ở đợt 1, phần mềm không biết.
    d["so_tien_toi_thieu_dot_nay"] = (ca_nam + 1) // 2 if dot_1 else None


def _han_nghi_tet(ho_so: HoSo, hom_nay: dt.date, tu: dt.date, den: dt.date, thieu_truong: dict[str, str]) -> list[dict[str, Any]]:
    if ho_so.co_lao_dong is False:
        return []
    bat_dau = ho_so.ngay_bat_dau_nghi_tet
    if bat_dau is None:
        if tu <= dt.date(2027, 2, 4) and hom_nay <= dt.date(2027, 2, 4):
            thieu_truong["ngay_bat_dau_nghi_tet"] = CAU_HOI["ngay_bat_dau_nghi_tet"]
        return []
    goc = bat_dau - 30 * NGAY
    han = ngay_lam_viec_den(goc)
    if not tu <= han <= den:
        return []
    ap = True if ho_so.co_lao_dong else None
    thieu = None if ho_so.co_lao_dong else "co_lao_dong"
    return [_dong("thong_bao_nghi_tet", "Thông báo phương án nghỉ Tết cho người lao động (trước ít nhất 30 ngày)",
                  f"nghỉ từ {bat_dau.isoformat()}", goc, HET_NGAY, han, hom_nay, ap, thieu, "Quy định thông báo lịch nghỉ Tết",
                  "https://tuoitre.vn/bo-noi-vu-thong-bao-chi-tiet-lich-nghi-tet-am-lich-quoc-khanh-2027-100261010082304185.htm", "TK", ())]


def _han_giay_xe(ho_so: HoSo, hom_nay: dt.date, tu: dt.date, den: dt.date) -> list[dict[str, Any]]:
    ra: list[dict[str, Any]] = []
    for xe in ho_so.phuong_tien:
        for truong, ma, ten, truoc, can_cu, nguon, nhan, _, ghi_chu in _GIAY_XE:
            het: Optional[dt.date] = getattr(xe, truong)
            if het is None:
                continue
            nhac_tu = het - truoc * NGAY
            # Hiện khi ngày hết hạn trong khoảng đang xem, đã tới ngày nhắc, hoặc đã hết hạn (dù lâu: giấy hết hạn vẫn là hết hạn).
            if not (tu <= het <= den or het < hom_nay or nhac_tu <= hom_nay <= het):
                continue
            d = _dong(ma, f"{ten}: {xe.ten}", f"hết hạn {het.isoformat()}", het, HET_NGAY, het, hom_nay, True, None, can_cu, nguon, nhan,
                      (ghi_chu,))
            d["nhac_tu"] = nhac_tu.isoformat()
            ra.append(d)
    return ra


def _mau_so_hieu(so_hieu: str) -> str:
    """Số hiệu thành mẫu tìm: cho phép khoảng trắng quanh "/" và "-", không khớp nửa số hay nửa ký hiệu."""
    phan = re.split(r"([/-])", bo_dau(so_hieu).casefold())
    return r"(?<![0-9])" + r"\s*".join(re.escape(p) for p in phan) + r"(?![a-z0-9])"


def can_cu_lien_quan(trich_yeu: str) -> list[str]:
    """Tên các hạn có số hiệu căn cứ được nhắc trong tiêu đề một văn bản: dấu hiệu phải RÀ LẠI, không phải kết luận hạn đã đổi."""
    chu = bo_dau(trich_yeu).casefold()
    ten: list[str] = []
    cac = [(q.ten, q.so_hieu) for q in QUY_TAC] + [(g[2], g[7]) for g in _GIAY_XE]
    for t, so_hieu in cac:
        if any(re.search(_mau_so_hieu(s), chu) for s in so_hieu) and t not in ten:
            ten.append(t)
    return ten
