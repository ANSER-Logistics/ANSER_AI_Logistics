"""
src/core/grounding.py — chốt chặn NEO SỐ LIỆU. Code thuần, không LLM (P1).

VÌ SAO CÓ FILE NÀY
------------------
Phép kiểm "mọi con số trong câu trả lời phải có trong dữ liệu" đã tồn tại từ lâu
ở `offline_training/dgen_common.py`, và nó chạy ở HAI chỗ:

  - lọc dữ liệu huấn luyện (`make_narration_pairs.verify_answer`)
  - chấm điểm benchmark (`benchmark_v3.score_narration`)

Nhưng KHÔNG chạy ở chỗ thứ ba, chỗ quan trọng nhất: **lúc phục vụ người dùng**.
Nghĩa là ta biết rõ model bịa số bao nhiêu phần trăm, và vẫn để nguyên con số bịa
đó đi thẳng ra màn hình chủ doanh nghiệp (05/08/2026).

Buổi đo cho thấy bản fine-tune bịa số ở 8-10 ca trên 27. Nhưng model không cần
giỏi hơn để dùng được: **hệ thống chỉ cần an toàn khi model sai.** Câu trả lời
chứa con số không có trong dữ liệu thì bị TỪ CHỐI, không phải sửa.

Đặt ở `src/core/` vì đây là tầng nghiệp vụ thuần — `offline_training/` giờ import
ngược vào đây, để phép kiểm lúc đo và phép kiểm lúc chạy là MỘT (P4). Hai bản
chép tay sẽ trôi khỏi nhau, và khi đó điểm benchmark không còn nói gì về thực tế.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from decimal import Decimal

from src.core.so_bang_chu import so_bang_chu

logger = logging.getLogger("projecta.grounding")


# Từ CẤM trong nội dung soạn cho KHÁCH CUỐI (P2: biên là bí mật kinh doanh).
# So word-boundary CÓ DẤU — bỏ dấu sẽ khiến "lãi" khớp nhầm "lại".
_CUSTOMER_FORBIDDEN_RE = re.compile(
    r"\b(biên|margin|lãi|giá gốc|giá nhà xe|carrier_cost|internal)\b",
    re.IGNORECASE,
)

# Số ngắn (<4 chữ số) bỏ qua: phần trăm, số chuyến, ngày trong tháng, số tấn.
# Loại chúng đi sẽ chặn oan gần hết câu trả lời bình thường.
MIN_DIGITS = 4

# Hậu tố thang bậc tiếng Việt.
#
# VÌ SAO CÓ KHỐI NÀY
# ------------------
# Bản trước bỏ dấu phân tách rồi so CHUỖI. Nên context ghi `10250000`, model
# viết "10,25 triệu đồng" — cùng một con số — mà phép kiểm thấy "1025" ≠
# "10250000" và CHẶN OAN câu trả lời đúng, thay bằng câu từ chối. Đây là lỗi
# gây hại trực tiếp: khách hỏi, hệ thống có số đúng, rồi tự bịt miệng mình.
# (BAO_CAO_BR05 §3.3 xếp nó là "mã khung đo"; docstring đầu file này nói ngược
#  lại — offline_training import ngược vào đây nên lỗi sống trong production.)
_THANG = {
    "nghìn": 1_000,
    "ngàn": 1_000,
    "k": 1_000,
    "triệu": 1_000_000,
    "tr": 1_000_000,
    "tỷ": 1_000_000_000,
    "tỉ": 1_000_000_000,
}
# Bắt mọi con số, kèm hậu tố thang bậc nếu có. Hậu tố đứng SAU số, cách bằng
# khoảng trắng hoặc dính liền ("2tr", "2 triệu").
#
# `(?![^\W\d_])` = hậu tố không được dính thêm chữ cái. Nếu không có nó thì
# "tr" trong "trieu" (viết không dấu) cũng khớp. KHÔNG dùng `\b` ở cuối toàn
# biểu thức: với "3.450.000đ", "0" và "đ" đều là ký tự chữ nên không có ranh
# giới, regex lùi dần và chỉ bắt được "3.450" -> "3450". Đã làm hỏng
# `test_bo_dau_phan_tach_nghin` đúng một lần.
_SO_KEM_THANG = re.compile(
    r"(\d[\d.,]*\d|\d)(?:\s*(nghìn|ngàn|triệu|tỷ|tỉ|tr|k)(?![^\W\d_]))?",
    re.IGNORECASE,
)


# Số thực NGUYÊN GIÁ TRỊ: "12500000.0", "1000.00", "12.500.000,00".
#
# JSON của tool in số tiền kiểu float, nên `12500000.0` là hình dạng thường gặp
# trong context — và bộ đọc cũ bỏ dấu chấm rồi dính phần "0" vào: 12500000.0 ->
# "125000000", GẤP MƯỜI. Lỗi đó đi hai chiều:
#
#   - câu đúng "12.500.000" bị chặn oan (context chỉ còn "125000000");
#   - câu SAI "125.000.000" qua được, vì nó khớp đúng cái số đã bị nhân mười.
#
# Phần thập phân CHỈ là 1–2 chữ số 0. Ba chữ số 0 là dấu phân tách nghìn của tiếng
# Việt ("1.000" = một nghìn), nên tuyệt đối không được ăn chúng.
_SO_THUC_NGUYEN = re.compile(r"(\d[\d.,]*?)[.,]0{1,2}")


def _bo_khong_thap_phan(tho: str) -> str:
    """'12500000.0' -> '12500000'; '1.000' giữ nguyên (đó là một nghìn)."""
    m = _SO_THUC_NGUYEN.fullmatch(tho)
    return m.group(1) if m else tho


def _hai_cach_doc(tho: str) -> set[float]:
    """
    '10.25' đọc được HAI cách và tiếng Việt dùng lẫn lộn cả hai.

    - dấu phân tách nghìn  -> 1025
    - dấu thập phân        -> 10.25

    Trả cả hai. Phép kiểm chỉ cần MỘT cách khớp context là cho qua — nới lỏng
    có chủ ý, vì chặn oan tốn hơn lọt một con số trùng hình dạng.
    """
    ra: set[float] = set()
    chi_so = tho.replace(".", "").replace(",", "")
    if chi_so.isdigit():
        ra.add(float(chi_so))
    if tho.count(".") + tho.count(",") == 1:
        try:
            ra.add(float(tho.replace(",", ".")))
        except ValueError:
            # Im lặng ở đây là ĐÚNG, không phải nuốt lỗi: cả hàm này là phép
            # "thử đọc theo cách thứ hai". Chuỗi không đọc được thành số thì
            # cách đọc đó không tồn tại, và đó là kết quả bình thường — log ở
            # đây sẽ nổ trên mọi đầu vào thường gặp rồi che mất log thật.
            pass
    return ra


def _nhan_thang(tho: str, hau_to: str | None) -> set[str]:
    """{'10.25', 'triệu'} -> {'10250000', '1025000000'}. Không hậu tố -> rỗng."""
    if not hau_to:
        return set()
    nhan = _THANG[hau_to.lower()]
    ra: set[str] = set()
    for gia_tri in _hai_cach_doc(tho):
        tong = gia_tri * nhan
        if tong == int(tong):
            ra.add(str(int(tong)))
    return ra


def numbers_in(text: str) -> set[str]:
    """
    Tập con số đã chuẩn hoá: '3.450.000đ' -> '3450000'.

    Kèm cả giá trị đã nhân thang bậc, nên '10,25 triệu' sinh thêm '10250000'.
    Context và answer cùng đi qua hàm này ⇒ khớp được theo cả hai chiều.
    """
    ra: set[str] = set()
    for m in _SO_KEM_THANG.finditer(text or ""):
        tho, hau_to = _bo_khong_thap_phan(m.group(1)), m.group(2)
        ra.add(tho.replace(".", "").replace(",", ""))
        ra |= _nhan_thang(tho, hau_to)
    return ra


# ---------------------------------------------------------------------------
# HÌNH DẠNG TIỀN (04/11/2026, brain#42) — CHƯA BẬT MẶC ĐỊNH
# ---------------------------------------------------------------------------
# `narration_numbers_ok` phân loại con số bằng ĐỘ DÀI (>= 4 chữ số). Ngưỡng đó
# gộp ba thứ khác hẳn nhau vào một rổ:
#
#   "11.500.000 đồng"      — tiền. Phải có trong dữ liệu.
#   "năm 2026"             — năm. Không phải đại lượng đo được.
#   "Nghị định 72/2024"    — số hiệu văn bản. Càng không phải.
#
# Và nó BỎ SÓT theo chiều ngược lại: "45 triệu" chuẩn hoá ra "45" — hai chữ số,
# dưới ngưỡng — nên bốn mươi lăm triệu đồng đi lọt chỉ vì nó được VIẾT ngắn. Đó
# là chỗ hở thâm nhất, và `derived_ratios_ok` không bắt được vì câu không có từ
# so sánh nào.
#
# Phép phân biệt dưới đây sắc hơn ngưỡng độ dài ở CẢ HAI chiều. Nó KHÔNG tái sử
# dụng `retrieval_policy._SO_TIEN` dù hàm đó trông như làm đúng việc này: hàm
# đó viết cho R2 — xoá bớt đi cho an toàn — nên nhánh cuối của nó bắt "mọi số
# từ 4 chữ số", kể cả năm. Lệch pha không nằm ở biểu thức mà ở HƯỚNG THIÊN
# LỆCH: R2 thà bắt quá, còn chốt neo số liệu thì bắt quá = chặn oan câu trả lời
# đúng ngay trước mặt khách.
#
# Một số được coi là MANG HÌNH DẠNG TIỀN khi có ít nhất một trong bốn dấu hiệu:
#
#   1. Có hậu tố thang bậc       "45 triệu", "2tr", "4,2 tỷ"
#   2. Có đơn vị tiền ngay sau   "18.500.000đ", "500000 VNĐ"
#   3. Nhóm nghìn bằng dấu chấm  "3.450.000", "5.000"
#   4. Số trần từ 5 chữ số       "50000000"   (năm chỉ có 4)
#
# Số trần đúng 4 chữ số thì KHÔNG: đó là vùng của năm, số hiệu văn bản, mã sản
# phẩm. Một khoản tiền thật gần như luôn kèm đơn vị hoặc dấu nhóm nghìn — "3450000"
# viết trần không dấu là cách không ai viết.
#
# CÒN SÓT, đã đo: `32k` bị đánh dấu là tiền vì `k` là hậu tố thang bậc, trong khi
# trong tài liệu của dự án nó luôn là độ dài ngữ cảnh ("ctx 32k"). Giữ `k` lại vì
# "25k" = 25.000đ là cách viết rất thường gặp của người Việt; 29 lượt trong tài
# liệu kỹ thuật không đại diện cho câu trả lời gửi khách.
_DON_VI_TIEN = re.compile(r"\s*(?:đ|vnd|vnđ|đồng)(?![^\W\d_])", re.IGNORECASE)

# Dấu hiệu 3 phải là NHÓM NGHÌN thật: một đến ba chữ số, rồi một hoặc nhiều nhóm
# đúng ba chữ số sau dấu chấm. "3.450.000" và "5.000" khớp; "5.1.", "2.5", "1.0",
# "15,8" KHÔNG khớp.
#
# Bản đầu tôi viết dấu hiệu này là "có dấu chấm hoặc dấu phẩy". Đo trên 27 file
# .md tiếng Việt của dự án cho thấy nó đánh dấu thêm 747 con số mà luật cũ tha —
# phần lớn KHÔNG phải tiền: số mục (`5.1.`), số phiên bản (`2.5`, `1.0`), phần
# trăm (`15,8%`), dung lượng (`12,4 GB`). Tiếng Việt dùng dấu chấm làm dấu nghìn
# VÀ dấu phẩy làm dấu thập phân, nên "có dấu" không phân biệt được gì. Bảng 14 ca
# tôi tự soạn KHÔNG bắt được lỗi này — chỉ văn bản thật bắt được.
_NHOM_NGHIN = re.compile(r"^\d{1,3}(?:\.\d{3})+$")


def la_hinh_dang_tien(tho: str, hau_to: str | None, sau: str = "") -> bool:
    """
    Con số này có mang hình dạng MỘT KHOẢN TIỀN không?

    `tho` = chuỗi số như đã viết, `hau_to` = thang bậc nếu có, `sau` = văn bản
    ngay sau con số (để thấy đơn vị tiền). Xem khối chú thích bên trên.
    """
    if hau_to:
        return True
    if _DON_VI_TIEN.match(sau or ""):
        return True
    if _NHOM_NGHIN.match(tho):
        return True
    # Đếm CHỮ SỐ, không đếm ký tự: `len("3.3.1")` là 5 nhưng đó là ba chữ số
    # (một số phiên bản), không phải một khoản tiền năm chữ số.
    return len(re.sub(r"\D", "", tho)) >= 5

def _khop_lam_tron(tho: str, hau_to: str, ctx_so: set[int]) -> bool:
    """
    "4,5 triệu" có phải là một số trong context, LÀM TRÒN đúng độ chính xác đã viết không?

    Model viết số tiền ngắn gọn có hậu tố ("khoảng 4,5 triệu" cho 4.496.000) là diễn đạt, không
    phải tính toán: cùng thông tin, hiển thị gọn hơn. Chặn nó thì phép kiểm chặt (bật ở
    `chi_kiem_so_tien`) sinh một loạt từ chối oan. Nhưng chỉ nhận khi làm tròn context tới ĐÚNG
    số chữ số thập phân đã viết thì ra đúng số đó: "3,96 tỷ" khớp 3.961.234.567, còn "45 triệu"
    không khớp 12.300.000. Số bịa không trùng một số thật làm tròn, trừ khi nằm trong nửa đơn vị
    của nó, và khi đó nó không đổi nghĩa. Biên đóng: đúng điểm giữa thì cả hai cách làm tròn đều nhận.

    Chỉ dùng cho số CÓ hậu tố thang bậc. Số đầy đủ ("12.345.678") phải khớp chính xác.
    """
    nhan = Decimal(_THANG[hau_to.lower()])
    cach_doc: list[tuple[Decimal, int]] = []
    chi_so = tho.replace(".", "").replace(",", "")
    if chi_so.isdigit():
        cach_doc.append((Decimal(chi_so), 0))
    if tho.count(".") + tho.count(",") == 1 and chi_so.isdigit():
        phan_le = tho.replace(",", ".").split(".")[1]
        cach_doc.append((Decimal(tho.replace(",", ".")), len(phan_le)))
    for gia_tri, so_le in cach_doc:
        # Nửa đơn vị của chữ số cuối đã viết, ĐÓNG ở cả hai đầu: ở đúng điểm giữa ("5,25 triệu" cho
        # 5.250.000 viết thành 5,2 hay 5,3) cả hai cách làm tròn đều là làm tròn, không bên nào là bịa.
        nua_don_vi = Decimal(5).scaleb(-(so_le + 1))
        for x in ctx_so:
            if x * 2 >= nhan and abs(Decimal(x) / nhan - gia_tri) <= nua_don_vi:
                return True
    return False


# Thang bậc từ lớn đến nhỏ, để chọn đơn vị lớn nhất không vượt giá trị khi đọc độ chính xác của số viết bằng chữ.
_THANG_CHU = (1_000_000_000, 1_000_000, 1_000)


def _khop_lam_tron_chu(gia_tri: int, ctx_so: set[int]) -> bool:
    """
    Số tiền VIẾT BẰNG CHỮ có phải là một số trong context, làm tròn đúng độ chính xác đã nói không?

    Cùng luật với `_khop_lam_tron` cho "4,5 triệu", chỉ khác cách đọc độ chính xác: số chữ không có
    dấu thập phân để đếm, nên quy về dạng số của chính nó. "hai triệu rưỡi" = 2,5 triệu (một chữ số
    lẻ, nửa đơn vị là 50.000); "ba trăm triệu" = 300 triệu (không chữ số lẻ, nửa đơn vị là 500.000).
    Biên đóng như `_khop_lam_tron`. Dưới một nghìn không có thang bậc để làm tròn: phải khớp chính xác.
    """
    don_vi = next((u for u in _THANG_CHU if u <= gia_tri), None)
    if don_vi is None:
        return False
    thuong = (Decimal(gia_tri) / Decimal(don_vi)).normalize()
    so_le = max(0, -int(thuong.as_tuple().exponent))  # type: ignore[arg-type]
    nua_don_vi = Decimal(don_vi) * Decimal(5).scaleb(-(so_le + 1))
    return any(x * 2 >= don_vi and abs(Decimal(x) - gia_tri) <= nua_don_vi for x in ctx_so)


def narration_numbers_ok(
    answer: str,
    context: str,
    min_digits: int = MIN_DIGITS,
    *,
    chi_kiem_so_tien: bool = True,
):
    """
    Mọi con số >= `min_digits` chữ số trong `answer` PHẢI có trong `context`.

    Một con số được cho qua nếu BẤT KỲ cách đọc nào của nó có trong context —
    dạng thô, hoặc dạng đã nhân thang bậc. Tập cách đọc luôn chứa dạng thô, nên
    phép kiểm này chỉ NỚI so với bản trước, không bao giờ siết thêm: không có
    câu nào đang qua mà sau thay đổi lại bị chặn.

    `chi_kiem_so_tien=True` (MẶC ĐỊNH từ 15/11/2026, BR-23) thay ngưỡng độ dài bằng phép
    phân biệt hình dạng tiền (`la_hinh_dang_tien`): sắc hơn ở cả hai chiều, xem khối chú thích
    của hàm đó. Số có hậu tố ("45 triệu") được kiểm, và được nhận nếu khớp context sau khi LÀM
    TRÒN đúng độ chính xác đã viết (`_khop_lam_tron`). `False` là luật độ dài cũ, giữ cho test
    và phép so sánh trước/sau; không có đường chạy nào dùng nó.

    Số tiền VIẾT BẰNG CHỮ ("ba trăm triệu", "hai triệu rưỡi") cũng được kiểm (20/11/2026, R1): bộ đọc
    ở trên chỉ thấy chữ số, nên một con số model tự tính rồi viết thành chữ lọt qua nguyên vẹn. Cùng
    luật: khớp chính xác một số trong context, hoặc khớp sau khi làm tròn đúng độ chính xác đã nói.
    Chữ số không có đơn vị nghìn/triệu/tỷ ("năm trăm") không phải tiền và không bị kiểm.

    Trả `(ok, con_số_vi_phạm | None)`.
    """
    ctx_numbers = numbers_in(context)
    ctx_so = {int(x) for x in ctx_numbers if x.isdigit()} if chi_kiem_so_tien else set()
    for m in _SO_KEM_THANG.finditer(answer or ""):
        tho, hau_to = _bo_khong_thap_phan(m.group(1)), m.group(2)
        chinh = tho.replace(".", "").replace(",", "")
        if chi_kiem_so_tien:
            if not la_hinh_dang_tien(tho, hau_to, (answer or "")[m.end():]):
                continue
        elif len(chinh) < min_digits:
            continue
        if not ({chinh} | _nhan_thang(tho, hau_to)) & ctx_numbers:
            if chi_kiem_so_tien and hau_to and _khop_lam_tron(tho, hau_to, ctx_so):
                continue
            return False, chinh
    if chi_kiem_so_tien:
        for _, gia_tri in so_bang_chu(answer or ""):
            if str(gia_tri) in ctx_numbers or _khop_lam_tron_chu(gia_tri, ctx_so):
                continue
            return False, str(gia_tri)
    return True, None


# ---------------------------------------------------------------------------
# Chốt DẤU lãi/lỗ (15/11/2026, BR-23)
# ---------------------------------------------------------------------------
# `numbers_in` bỏ dấu trừ để so cả hai chiều, nên "Lãi ròng 5.000.000" khớp
# `{"net_profit": -5000000}`: lỗ bị nói thành lãi. Đó là loại sai tệ nhất của một báo
# cáo tài chính vì con số có thật, chỉ ngược dấu, nên không ai nghi.
#
# Luật hẹp có chủ ý: chặn khi (1) số trong câu trả lời khớp CHỈ với số ÂM trong context,
# (2) câu không tự mang dấu âm, và (3) mệnh đề chứa từ chỉ chiều DƯƠNG (lãi, lời, tăng,
# dương) mà không có từ chỉ chiều ÂM (lỗ, âm, giảm, thua, hụt, sụt). Câu trung tính
# ("khách trả dư 1.296.000" cho số dư -1.296.000) KHÔNG bị chặn: không từ nào nói ngược dấu.
# "lợi nhuận" CŨNG là từ chỉ chiều dương (thêm 19/11/2026): "lợi nhuận ròng 3.200.000 đồng" cho một khoản LỖ 3,2 triệu nghe là lãi, và bản
# trước để nó lọt vì chỉ biết lãi/lời/tăng/dương. Vẫn nằm trong luật hẹp: mệnh đề có từ chỉ chiều ÂM ("lợi nhuận ròng lỗ/âm/giảm ..."), tự mang
# dấu trừ, hoặc con số cũng có dạng dương trong context thì KHÔNG bị chặn. Chiều ngược (số dương nói thành lỗ) cố ý chưa xử lý: tool hay trả độ
# lớn dương cho khoản "giảm", nên chặn chiều đó sẽ chặn oan nhiều.
_TU_CHIEU_DUONG = re.compile(r"\b(lãi|lời|lợi nhuận|tăng|dương)\b", re.IGNORECASE)
_TU_CHIEU_AM = re.compile(r"\b(lỗ|âm|giảm|thua|hụt|sụt)\b", re.IGNORECASE)
_HET_CAU = re.compile(r"[.;!?\n]")
_CUA_SO_CHU = 60

LOI_TU_CHOI_DAU = (
    "Tôi chưa trả lời được câu này một cách chắc chắn.\n\n"
    "Bản nháp vừa tạo nêu con số {so} theo chiều lãi/tăng, trong khi dữ liệu ghi số đó là "
    "SỐ ÂM (lỗ/giảm). Tôi chặn lại thay vì nói ngược lỗ thành lãi. "
    "Bạn xem số liệu gốc bên dưới, hoặc hỏi lại cụ thể hơn."
)


def _co_dau_am_truoc(text: str, vi_tri: int) -> bool:
    """Ngay trước `vi_tri` có dấu trừ gắn với con số (không phải gạch nối "2026-11", "A-5")?"""
    truoc = text[:vi_tri].rstrip(" ")
    if not truoc or truoc[-1] not in "-−–":
        return False
    return len(truoc) == 1 or not truoc[-2].isalnum()


def _so_theo_dau(context: str) -> tuple[set[str], set[str]]:
    """(dạng chuẩn hoá của các số DƯƠNG, của các số ÂM) trong context, gồm cả dạng nhân thang bậc."""
    duong: set[str] = set()
    am: set[str] = set()
    for m in _SO_KEM_THANG.finditer(context or ""):
        tho, hau_to = _bo_khong_thap_phan(m.group(1)), m.group(2)
        dang = {tho.replace(".", "").replace(",", "")} | _nhan_thang(tho, hau_to)
        (am if _co_dau_am_truoc(context, m.start()) else duong).update(dang)
    return duong, am


def dau_lai_lo_ok(answer: str, context: str):
    """
    Con số tiền trong `answer` mà context ghi là SỐ ÂM thì không được nói theo chiều lãi/tăng.

    Trả `(ok, con_số_vi_phạm | None)`. Xem khối chú thích phía trên về độ hẹp của luật.
    """
    duong, am = _so_theo_dau(context)
    if not am:
        return True, None
    ans = answer or ""
    for m in _SO_KEM_THANG.finditer(ans):
        tho, hau_to = _bo_khong_thap_phan(m.group(1)), m.group(2)
        if not la_hinh_dang_tien(tho, hau_to, ans[m.end():]):
            continue
        dang = {tho.replace(".", "").replace(",", "")} | _nhan_thang(tho, hau_to)
        if not (dang & am) or (dang & duong) or _co_dau_am_truoc(ans, m.start()):
            continue
        truoc = ans[max(0, m.start() - _CUA_SO_CHU): m.start()]
        cat = [x.end() for x in _HET_CAU.finditer(truoc)]
        truoc = truoc[cat[-1]:] if cat else truoc
        sau = ans[m.end(): m.end() + _CUA_SO_CHU]
        het = _HET_CAU.search(sau)
        menh_de = truoc + " " + (sau[: het.start()] if het else sau)
        if _TU_CHIEU_DUONG.search(menh_de) and not _TU_CHIEU_AM.search(menh_de):
            return False, tho.replace(".", "").replace(",", "")
    return True, None


# ---------------------------------------------------------------------------
# Chốt SỐ TỰ SUY RA (03/11/2026, R1)
# ---------------------------------------------------------------------------
# `narration_numbers_ok` bỏ qua số dưới 4 chữ số, vì chặn hết thì "có 3 chuyến"
# hay "ngày 15" cũng bị chặn oan. Cái giá của ngưỡng đó: **"gấp khoảng 1,2 lần"
# đi lọt** — model tự chia hai con số rồi tuyên bố kết quả. Đúng thứ R1 cấm:
# LLM không bao giờ tính toán.
#
# Ngưỡng độ dài là công cụ cùn vì nó gộp hai thứ khác hẳn nhau:
#
#   "có 3 chuyến"        — đếm, trích thẳng từ dữ liệu. Hợp lệ.
#   "gấp 1,2 lần"        — tỷ lệ, suy ra bằng phép chia. Phải do tool tính.
#
# Mẫu so sánh phân biệt được hai thứ đó, nên nó SẮC HƠN ngưỡng, không phải
# nghiêm hơn. Để khớp, câu phải có ĐỒNG THỜI một từ so sánh VÀ một đơn vị tỷ lệ
# (`%` hoặc `lần`). "tăng 3 chuyến" không khớp; "ngày 15" không khớp.
#
# Và nó chỉ chặn khi con số KHÔNG có trong context. Nếu tool đã tính ra 12% và
# đặt vào dữ liệu thì model được phép nhắc lại — đó là diễn giải, không phải
# tính toán.
_SO_SUY_RA = re.compile(
    r"(gấp|bằng|cao hơn|thấp hơn|nhiều hơn|ít hơn|tăng|giảm|chiếm|tương đương)"
    r"\s*(?:khoảng|gần|hơn|chừng|tầm|độ)?\s*"
    r"(\d[\d.,]*\d|\d)\s*(%|phần trăm|lần)",
    re.IGNORECASE,
)

LOI_TU_CHOI_SUY_RA = (
    "Tôi chưa trả lời được câu này một cách chắc chắn.\n\n"
    "Bản nháp vừa tạo có cụm \"{cum}\" — một tỷ lệ không có trong dữ liệu, nghĩa "
    "là nó do model tự tính chứ không phải do hệ thống tính ra. Tôi chặn lại "
    "thay vì đưa ra một tỷ lệ nghe hợp lý mà có thể sai. "
    "Bạn xem số liệu gốc bên dưới, hoặc hỏi lại cụ thể hơn."
)


def derived_ratios_ok(answer: str, context: str):
    """
    Mọi tỷ lệ so sánh trong `answer` PHẢI có sẵn trong `context`.

    Bắt loại câu mà model tự làm phép chia rồi tuyên bố kết quả — thứ
    `narration_numbers_ok` bỏ sót vì tỷ lệ thường ngắn hơn 4 chữ số.

    Trả `(ok, cụm_vi_phạm | None)`.
    """
    ctx_numbers = numbers_in(context)
    for m in _SO_SUY_RA.finditer(answer or ""):
        tho = m.group(2)
        if not ({tho.replace(".", "").replace(",", "")} | _nhan_thang(tho, None)) & ctx_numbers:
            return False, " ".join(m.group(0).split())
    return True, None


def customer_leak(answer: str) -> list[str]:
    """Các từ lộ thông tin nội bộ tìm thấy trong nội dung gửi khách cuối."""
    return _CUSTOMER_FORBIDDEN_RE.findall(answer or "")


@dataclass
class GuardVerdict:
    """
    Kết quả soát một câu trả lời trước khi cho ra ngoài.

    `safe_answer` LUÔN dùng được: bằng chính câu model viết khi sạch, hoặc bằng
    lời từ chối khi bẩn. Chỗ gọi không phải nhớ kiểm `ok` mới biết dùng gì —
    quên kiểm là đúng cái lỗi lớp này sinh ra để chặn.
    """
    ok: bool
    safe_answer: str
    reason: str = ""
    offending: str = ""

    @property
    def blocked(self) -> bool:
        return not self.ok


_LOI_TU_CHOI_SO = (
    "Tôi chưa trả lời được câu này một cách chắc chắn.\n\n"
    "Bản nháp vừa tạo có con số {so} không tìm thấy trong dữ liệu, nên tôi đã "
    "chặn lại thay vì đưa ra một câu trả lời nghe hợp lý mà sai. "
    "Bạn xem số liệu gốc bên dưới, hoặc hỏi lại cụ thể hơn."
)

_LOI_TU_CHOI_LO = (
    "Nội dung này gửi cho khách hàng nên tôi đã chặn lại: bản nháp có nhắc tới "
    "{tu} — đó là thông tin nội bộ."
)


# ---------------------------------------------------------------------------
# Chốt SUY BIẾN (29/10/2026, BR-05 yêu cầu 9)
# ---------------------------------------------------------------------------
# Bản fine-tune ở 6–13/27 câu diễn giải hết ý thì không dừng: trôi sang tiếng
# Trung/Anh, kê từ không dứt, rồi lặp một cụm tới trần 2048 token ("无所不能
# 无所不能…", "pull drag haul yank…"). Hạ repetition_penalty không chữa được
# (đo 1.25/1.1/1.0) — gốc ở dữ liệu huấn luyện. Chốt số liệu không bắt được loại
# này vì rác không chứa số; khách sẽ nhận nguyên đoạn rác.
#
# Hai dấu hiệu tất định, cố ý hẹp để không chặn oan câu tiếng Việt bình thường:
#   - có chữ Hán: Brain trả lời tiếng Việt, không có lý do nào để có chữ Hán
#   - đuôi lặp: 100 ký tự cuối đã xuất hiện nguyên văn ở phía trước — văn bình
#     thường không bao giờ lặp nguyên một đoạn dài như vậy
_CHU_HAN = re.compile(r"[㐀-䶿一-鿿]")
_DO_DAI_DUOI = 100

LOI_SUY_BIEN = (
    "Tôi chưa soạn được câu trả lời trọn vẹn cho câu này — bản nháp bị hỏng giữa "
    "chừng nên tôi đã chặn lại. Bạn hỏi lại giúp tôi, hoặc hỏi ngắn và cụ thể hơn."
)


def kiem_suy_bien(answer: str) -> str | None:
    """Lý do suy biến ("chữ Hán" / "lặp đuôi"), hoặc None khi câu trả lời sạch."""
    q = answer or ""
    if _CHU_HAN.search(q):
        return "chữ Hán"
    duoi = q.rstrip()[-_DO_DAI_DUOI:]
    if len(duoi) == _DO_DAI_DUOI and q.count(duoi) >= 2:
        return "lặp đuôi"
    return None


# Con số là giá trị của chính đơn hàng đang hỏi: "đơn 2.500.000", "mua hết 2,5 triệu". "đơn từ 500.000" là một mức của quy định nên không khớp.
_GIA_TRI_DON = re.compile(
    r"\b(?:(?:hoá |hóa |hoa )?(?:đơn|don)|mua|đặt|dat|trị giá|tri gia)"
    r"(?: (?:hàng|hang|này|nay|hết|het|khoảng|khoang|tầm|tam|tổng|tong|trị giá|tri gia|giá trị|gia tri))*\s*$",
    re.IGNORECASE,
)
# "phí ship mỗi đơn 30.000", "phí ship một đơn 30.000": con số là mức phí, không phải giá trị đơn. "phí ship cho đơn 2.500.000" thì vẫn là giá trị đơn.
_TINH_THEO_DON = re.compile(r"\b(?:mỗi|moi|từng|tung)\s*$", re.IGNORECASE)
_KHOAN_THU_CHI = re.compile(
    r"\b(?:(?<!miễn )(?<!mien )ph[íi]|(?<!phí )(?<!phi )(?<!free )ship|cước|cuoc|giá(?! trị)|gia(?! tri)|mức|muc|phụ thu|phu thu|phạt|phat|thưởng|thuong|"
    r"chiết khấu|chiet khau|hoa hồng|hoa hong)\b",
    re.IGNORECASE,
)
_NOI_VAO_DON = re.compile(r"\b(?:cho|của|cua|với|voi)\s*$", re.IGNORECASE)
_HET_VE = re.compile(r"[.,;!?]\s|\n")


def _la_gia_tri_don(truoc: str) -> bool:
    """`truoc` là phần câu hỏi đứng trước con số. Con số có phải giá trị của đơn hàng đang hỏi không?"""
    truoc = _HET_VE.split(truoc)[-1]
    don = _GIA_TRI_DON.search(truoc)
    if not don:
        return False
    dau = truoc[: don.start()]
    return not _TINH_THEO_DON.search(dau) and (not _KHOAN_THU_CHI.search(dau) or bool(_NOI_VAO_DON.search(dau)))


def _gia_tri_don_trong_cau_hoi(cau_hoi: str) -> str:
    """
    Giá trị đơn hàng người dùng nêu trong câu hỏi, mỗi số một dòng: những số tiền ngoài tài liệu mà câu trả lời được nhắc lại.

    "đơn 2.500.000 đồng có được miễn phí ship không", tài liệu ghi "miễn phí ship cho đơn từ 500.000": câu trả lời đúng nhắc lại 2.500.000.
    Mọi con số khác trong câu hỏi đều KHÔNG được: "phí ship là 30.000 hay 50.000", "sao phí ship lại là 30.000" mà nhận thì model gật theo mức
    phí sai của người hỏi (Thành, PR #393). Giá phải trả: câu đính chính "không phải 30.000 mà là 35.000" cũng bị chặn.
    """
    q = cau_hoi or ""
    so = [
        m.group(0)
        for m in _SO_KEM_THANG.finditer(q)
        if la_hinh_dang_tien(_bo_khong_thap_phan(m.group(1)), m.group(2), q[m.end():]) and _la_gia_tri_don(q[: m.start()])
    ]
    so += [str(gia_tri) for vi_tri, gia_tri in so_bang_chu(q) if _la_gia_tri_don(q[:vi_tri])]
    return "\n".join(so)


def guard_answer(answer: str, context: str, *, for_customer: bool = False, cau_hoi: str = "") -> GuardVerdict:
    """
    Soát câu trả lời do model viết TRƯỚC KHI cho ra ngoài.

    Hai phép kiểm, cùng một nguyên tắc: thà không trả lời còn hơn trả lời sai mà
    nghe xuôi tai. Con số bịa trong một báo cáo tài chính không lộ ra cho tới
    lúc quyết toán.

    `for_customer=True` bật thêm lớp chặn lộ biên lợi nhuận — dùng cho nội dung
    soạn để gửi thẳng khách hàng cuối.

    `cau_hoi` (nhánh tra tài liệu): câu trả lời được nhắc lại giá trị đơn hàng người dùng nêu, xem `_gia_tri_don_trong_cau_hoi`. Chỉ nới phép
    kiểm số bịa; chốt dấu lãi/lỗ và chốt tỷ lệ vẫn chỉ so với `context`.
    """
    if not (answer or "").strip():
        return GuardVerdict(False, "Tôi chưa tạo được câu trả lời cho câu này.",
                            reason="rỗng")

    ok, bad = narration_numbers_ok(answer, f"{context}\n{_gia_tri_don_trong_cau_hoi(cau_hoi)}" if cau_hoi else context)
    if not ok:
        logger.warning("Chặn câu trả lời: bịa số %s", bad)
        return GuardVerdict(False, _LOI_TU_CHOI_SO.format(so=bad),
                            reason="bịa số", offending=str(bad))

    ok, bad = dau_lai_lo_ok(answer, context)
    if not ok:
        logger.warning("Chặn câu trả lời: số âm bị nói theo chiều lãi/tăng %s", bad)
        return GuardVerdict(False, LOI_TU_CHOI_DAU.format(so=bad),
                            reason="ngược dấu", offending=str(bad))

    ok, cum = derived_ratios_ok(answer, context)
    if not ok:
        logger.warning("Chặn câu trả lời: tỷ lệ model tự suy ra %r", cum)
        return GuardVerdict(False, LOI_TU_CHOI_SUY_RA.format(cum=cum),
                            reason="tự suy ra tỷ lệ", offending=str(cum))

    if for_customer and (leaks := customer_leak(answer)):
        logger.warning("Chặn câu trả lời gửi khách: lộ %s", leaks)
        return GuardVerdict(False, _LOI_TU_CHOI_LO.format(tu=", ".join(sorted(set(leaks)))),
                            reason="lộ nội bộ", offending=", ".join(sorted(set(leaks))))

    return GuardVerdict(True, answer)


__all__ = [
    "LOI_SUY_BIEN",
    "LOI_TU_CHOI_SUY_RA",
    "GuardVerdict",
    "LOI_TU_CHOI_DAU",
    "customer_leak",
    "dau_lai_lo_ok",
    "la_hinh_dang_tien",
    "derived_ratios_ok",
    "guard_answer",
    "kiem_suy_bien",
    "narration_numbers_ok",
    "numbers_in",
]
