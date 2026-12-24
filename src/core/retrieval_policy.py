"""
src/core/retrieval_policy.py — được phép lấy câu trả lời từ đâu.

VÌ SAO CÓ FILE NÀY
------------------
Nhánh RETRIEVAL trước đây làm một việc rất đơn giản và rất sai: tra kho tài liệu
nội bộ, không thấy gì thì **tra web rồi trả lời như thường**. Với câu "nghị định
72 quy định thuế suất bao nhiêu" thì đúng. Với câu "chính sách công nợ bên mình
thế nào" thì đó là lấy một bài viết bất kỳ trên mạng và trình bày như thể đó là
quy định của công ty khách.

Loại sai này tệ hơn hẳn "không trả lời được": nó nghe rất hợp lý, không có dấu
hiệu gì để nghi ngờ, và người đọc là chủ doanh nghiệp đang cần ra quyết định.

Nên quyết định 05/08/2026: **tách câu hỏi kiến thức công khai khỏi câu hỏi tài
liệu nội bộ**, và chỉ cho tra web ở loại thứ nhất.

VÌ SAO LÀ HÀM THUẦN Ở `core/`
-----------------------------
Không phụ thuộc HTTP, không phụ thuộc model, không trạng thái — nên test được
từng luật một. Đây là chỗ quyết định "có được nói ra ngoài phạm vi tài liệu
khách hay không", loại luật cần đọc được bằng mắt và kiểm được bằng test.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

from src.core.tool_planner import _bo_dau, _la_khong_dau, _Mau

logger = logging.getLogger(__name__)

# Dấu hiệu người hỏi đang nói về CHÍNH DOANH NGHIỆP MÌNH. Có bất kỳ dấu hiệu nào
# thì web bị loại thẳng, kể cả khi câu có nhắc tới thuế hay nghị định — "bên mình
# đang áp thuế suất mấy phần trăm" là câu hỏi về hồ sơ của họ, không phải về luật.
#
# "nhà" KHÔNG nằm trong danh sách sở hữu, chỉ có "nhà mình": "luật thuế của nhà
# nước" khớp phải "của nhà" và bị đánh dấu là câu hỏi nội bộ — đúng câu mà tra
# web là việc nên làm.
_INTERNAL_MARKERS = re.compile(
    r"\b(của|bên|chỗ|phía)\s+(mình|em|tôi|anh|chị|công ty|cty|nhà mình|bọn mình|chúng tôi)"
    r"|công ty (tôi|mình|em|chúng tôi)"
    r"|nội bộ"
    # "bảng giá CƯỚC áp dụng cho khách sỉ" — có chữ chen giữa, nên cho khoảng hở.
    # Nhưng "quy định CỦA NHÀ NƯỚC" thì tuyệt đối không phải tài liệu nội bộ,
    # nên chặn bằng lookahead ngay sau giới từ sở hữu.
    r"|(hợp đồng|bảng giá|báo giá|chính sách|quy định|quy trình|biểu phí|phụ lục)"
    r".{0,20}\b(của|với|ký với|áp dụng cho)\s+"
    r"(?!nhà nước|pháp luật|chính phủ|bộ |cơ quan|nhà cung cấp nào)"
    r"|(khách|nhà xe|đối tác|nhà cung cấp)\s+(của|bên)\s*(mình|tôi|em|công ty)",
    re.IGNORECASE,
)

# Kiến thức CÔNG KHAI: luật, thuế, thủ tục hành chính. Tra web ở đây là đúng
# việc — văn bản pháp quy nằm ngoài công ty và thay đổi theo thời gian, model
# học tới đâu thì biết tới đó.
_PUBLIC_KNOWLEDGE = re.compile(
    r"nghị định|thông tư|quyết định số|luật\b|bộ luật"
    r"|thuế|vat|gtgt|tncn|tndn|hoá đơn đỏ|hóa đơn đỏ|hoá đơn điện tử|hóa đơn điện tử"
    r"|tổng cục thuế|bộ tài chính|cơ quan thuế"
    r"|thủ tục|đăng ký (kinh doanh|hộ kinh doanh|doanh nghiệp)"
    r"|bảo hiểm xã hội|bhxh|hải quan|giấy phép"
    r"|quy định (của )?(nhà nước|pháp luật)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WebDecision:
    """Có được tra web không, và VÌ SAO — lý do đi vào log để soi lại được."""

    allow: bool
    reason: str


def is_internal_question(query: str) -> bool:
    """Câu hỏi về hồ sơ/quy định của chính doanh nghiệp khách."""
    return bool(_INTERNAL_MARKERS.search(query or ""))


# ---------------------------------------------------------------------------
# Câu nào phải tìm trong kho trước, và khi kho không có thì câu nào được từ chối
# ---------------------------------------------------------------------------
# Hai quyết định tách rời, vì giá của chúng khác nhau. TÌM thừa một câu chỉ tốn một lượt tra kho, nên luật tìm viết rộng. TỪ CHỐI thừa
# một câu là bảo người dùng "tải tài liệu lên" giữa lúc họ đang trò chuyện, nên luật từ chối viết hẹp: phải nói rõ là cửa hàng của mình
# ("bên mình", "shop mình") VÀ hỏi một quy định hay một con số. Không tới mức đó thì trả lời như hội thoại thường.
#
# Không đụng tới quyết định tra web (`_INTERNAL_MARKERS`). Mẫu dùng `_Mau` nên nhận cả câu gõ hoàn toàn không dấu.
_NGUOI_NHA = r"(?:chúng |bọn |tụi )?(?:mình|em|tôi|ta)"
_NOI_KINH_DOANH = r"(?:công ty|cty|shop|cửa hàng|tiệm|quán|kho|xưởng|đại lý|chi nhánh|văn phòng|doanh nghiệp)"
_CUA_HANG_MINH = _Mau(
    rf"\b(?:bên|chỗ|phía)\s+(?:{_NGUOI_NHA}|anh|chị|công ty|cty|shop)\b"
    rf"|\b{_NOI_KINH_DOANH}\s+(?:của\s+)?{_NGUOI_NHA}\b"
    r"|\b(?:bọn|tụi)\s+(?:mình|em|tôi)\b"
    rf"|\b(?:khách|khách hàng|nhân viên|tài xế|nhà xe|đối tác|nhà cung cấp)\s+(?:của\s+)?{_NGUOI_NHA}\b"
    r"|\bnội bộ\b",
    re.IGNORECASE,
)
# Chính sách bán hàng: người ta hỏi thẳng "phí ship nội thành bao nhiêu", không kèm "bên mình". Đủ để TÌM trong kho, không đủ để từ chối:
# "iPhone bảo hành mấy năm" cũng có dạng đó.
_CHINH_SACH_BAN_HANG = _Mau(
    r"\bphí (?:ship|giao hàng|vận chuyển|cà thẻ|quẹt thẻ)\b|\b(?:miễn phí|free) ?(?:ship|giao hàng|vận chuyển)\b"
    r"|\b(?:đổi|trả|hoàn) (?:hàng|trả|tiền)\b|\bbảo hành\b|\btích (?:điểm|lũy|luỹ)\b|\b(?:khách|thành viên) hạng\b",
    re.IGNORECASE,
)
# Tên một loại giấy tờ, quy định: gọi tên là đủ để coi như đang hỏi ("chính sách công nợ bên mình").
_TEN_GIAY_TO = r"\b(?:chính sách|quy định|quy trình|quy chế|nội quy|điều khoản|hợp đồng|bảng giá|biểu phí|hạn mức|định mức|phụ cấp|mức phạt)\b"
# Thêm các khoản chỉ có câu trả lời đúng trong hồ sơ của doanh nghiệp, nhưng hay xuất hiện cả trong lời kể ("khách vừa trả hàng").
_TEN_QUY_DINH = (
    _TEN_GIAY_TO + r"|\b(?:ngưỡng|phụ thu|chiết khấu|hoa hồng|đặt cọc|tạm ứng|bảo hành|đổi hàng|trả hàng|đổi trả|hoàn tiền)\b"
)
_GOI_TEN_QUY_DINH = _Mau(_TEN_QUY_DINH, re.IGNORECASE)
_GOI_TEN_GIAY_TO = _Mau(_TEN_GIAY_TO, re.IGNORECASE)
# "ai" chỉ nhận chữ thường và "Ai" đầu câu: "cửa hàng của mình muốn dùng AI" không phải câu hỏi người nào.
_TU_HOI = (
    r"\?|\b(?:bao nhiêu|bao lâu|bao giờ|mấy|nào|gì|sao|đâu)\b|\b(?-i:[Aa]i)\b|\b(?:không|ko|chưa)\s*[.!]*\s*$"
    # "phí ship 30.000 hay 50.000", "mỗi đơn 30.000 à". `\u00e0` là chữ "à": viết mã để dạng bỏ dấu của mẫu không thành "a", vốn khớp cả "ạ".
    r"|\d[\w.,]*(?: \w+)? hay \d|\b(?:\u00e0|hả|nhỉ)\W*$"
)
_CO_TU_HOI = _Mau(_TU_HOI, re.IGNORECASE)
_HOI = _Mau(_TU_HOI + "|" + _TEN_GIAY_TO, re.IGNORECASE)
_HOI_QUY_DINH = _Mau(
    r"\b(?:bao nhiêu|bao lâu|bao giờ|mấy|khi nào|(?:ngày|giờ|bước|loại|đơn vị) nào)\b"
    r"|\b(?:có|được) (?:cho|được|phải|thu|tính|áp dụng)\b|\b(?:phí|mức|giảm|duyệt|trình|ký|phạt|thưởng|lương)\b|" + _TEN_QUY_DINH,
    re.IGNORECASE,
)
# Hỏi con số đang có trong sổ (đơn, doanh số, công nợ, tồn), không hỏi văn bản nào: mời "tải văn bản lên" ở đây là chỉ sai chỗ.
_KY = r"(?:(?:hôm|sáng|chiều|tối) (?:nay|qua)|(?:tuần|tháng|quý|năm) (?:này|trước|nay|qua|ngoái)|hiện (?:tại|giờ|nay)|bây giờ|lúc này)"
_KY_TRONG_CAU = _Mau(rf"\b{_KY}\b", re.IGNORECASE)
_DEM_DUOC = r"(?:bao nhiêu|mấy) (?:đơn|hoá đơn|hóa đơn|phiếu|khách|tiền|chuyến|sản phẩm|mặt hàng|thùng)"
_SO_TRONG_SO = _Mau(
    r"\bcòn (?:lại )?(?:bao nhiêu|mấy|hàng)\b|\b(?:đang|còn) nợ\b|\btồn (?:kho )?(?:hiện|hôm nay)"
    # "công nợ bên mình bao nhiêu" là số trong sổ, "công nợ bên mình bao nhiêu ngày" là quy định.
    r"|\b(?:doanh thu|doanh số|lợi nhuận|công nợ|tồn kho|số dư|dư nợ|giá vốn)\b.{0,40}\b(?:bao nhiêu|mấy|thế nào|ra sao)\b(?! (?:ngày|tuần|tháng)\b)"
    r"|\bnợ\b.{0,30}\bbao nhiêu\b(?! (?:ngày|tuần|tháng)\b)"
    rf"|\b(?:có|được) {_DEM_DUOC}\b|\b{_KY}\b.{{0,60}}\b{_DEM_DUOC}\b|\b{_DEM_DUOC}\b.{{0,60}}\b{_KY}\b",
    re.IGNORECASE,
)
# Có một trong các từ này thì con số trong câu là điều kiện hay mức của quy định: "còn nợ bao nhiêu thì bị dừng giao hàng".
_MUC_QUY_DINH = _Mau(r"\b(?:phí|mức|giảm|phạt|thưởng|lương|thì|tối đa|tối thiểu|(?:được|cho) (?:\w+ ){0,2}nợ)\b", re.IGNORECASE)
# Nhờ SOẠN hay XỬ LÝ một đoạn chữ, hỏi trợ lý làm được gì, hỏi nghĩa của từ. Nhờ soạn thì neo ở ĐẦU câu: "bên mình viết phiếu nhập theo quy trình
# nào" là câu hỏi quy trình.
_KHONG_HOI_TAI_LIEU = _Mau(
    r"^\s*(?:(?:hãy|giúp|nhờ|cho|em|bạn|anh|chị|mình|tôi|ơi|với|muốn|cần|vui lòng|làm ơn)[\s,]+)*"
    r"(?:viết|soạn|dịch|đặt tên|sáng tác|tóm tắt|rút gọn|sửa (?:giúp|hộ|lại|câu|lỗi chính tả)|tính (?:giúp|hộ))\b"
    r"|\bbạn\s+(?:có thể\s+)?(?:giúp|làm)\s+(?:được\s+)?(?:những\s+)?gì\b|\bbạn (?:là ai|tên)\b"
    r"|^\s*(?:\S+\s+){1,3}(?:nghĩa\s+)?là gì\W*$",      # hỏi nghĩa của từ: "bảo hành là gì"
    re.IGNORECASE,
)
_XIN_TU_VAN = _Mau(
    r"\bnên\b|\btư vấn (?:giúp|cho|thêm)\b|\b(?:gợi ý|ý tưởng|góp ý)\b|\bcó ý nghĩa gì\b"
    r"|\bmuốn (?:làm|mở|bắt đầu|triển khai|áp dụng|xây dựng|thử)\b"
    # Hỏi CÁCH làm tốt hơn. "làm sao để được đổi hàng" vẫn là hỏi điều kiện trong quy định.
    r"|\b(?:làm (?:sao|thế nào|cách nào)|có cách nào|cách)(?: để)? (?:giảm|tăng|bớt|hạn chế|tiết kiệm|cải thiện|tối ưu|tránh|giữ|thu hút)\b",
    re.IGNORECASE,
)
# Nghiệp vụ kế toán chung, trừ khi câu gọi tên giấy tờ của cửa hàng ("quy trình hạch toán bên mình").
_NGHIEP_VU_KE_TOAN = _Mau(r"\b(?:hạch toán|định khoản|bút toán)\b", re.IGNORECASE)
# Tin nhắn dài hơn mức này là văn bản dán vào để xử lý ("tóm tắt giúp tôi hợp đồng này: ..."), không phải câu hỏi tra cứu.
_CAU_HOI_DAI_NHAT = 400


def phai_tim_trong_kho(query: str) -> bool:
    """
    Câu hỏi về cửa hàng, công ty của người hỏi: tìm trong kho tài liệu trước khi trả lời.

    Router gọi hàm này cho câu mà nó định đưa vào hội thoại tự do. Hội thoại tự do không đọc tài liệu nào: đo 22/12/2026, 13 trong 15
    câu tự nhiên có đáp án trong kho bị đưa vào đó, và model tự trả lời về quy định của khách mà không có nguồn.

    CÒN SÓT: luật này là một danh sách từ. Câu hỏi quy định mà không nhắc tới cửa hàng và không có từ nào ở `_CHINH_SACH_BAN_HANG`
    ("tài xế chạy tuyến Long An được phụ cấp ăn bao nhiêu") vẫn vào hội thoại tự do.
    """
    q = (query or "").strip()
    return (
        len(q) <= _CAU_HOI_DAI_NHAT
        and bool(_CUA_HANG_MINH.search(q) or _CHINH_SACH_BAN_HANG.search(q) or is_internal_question(q))
        and bool(_HOI.search(q))
        and not _KHONG_HOI_TAI_LIEU.search(q)
    )


def hoi_so_trong_so(query: str) -> bool:
    """Câu hỏi con số đang chạy của cửa hàng (đơn hôm nay, công nợ, tồn kho). Con số đó ở sổ sách, không ở tài liệu nào."""
    q = query or ""
    la_quy_dinh = _GOI_TEN_QUY_DINH.search(q) or _CHINH_SACH_BAN_HANG.search(q) or _MUC_QUY_DINH.search(q)
    return bool(_SO_TRONG_SO.search(q)) and not la_quy_dinh


def _hoi_quy_dinh(q: str) -> bool:
    """Hỏi một quy định hay một mức cụ thể; không phải xin ý kiến, hỏi luật chung hay nghiệp vụ kế toán."""
    if _XIN_TU_VAN.search(q) or (is_public_knowledge_question(q) and not _GOI_TEN_QUY_DINH.search(q)):
        return False
    if _NGHIEP_VU_KE_TOAN.search(q) and not _GOI_TEN_GIAY_TO.search(q):
        return False
    return bool(_HOI_QUY_DINH.search(q) or _CHINH_SACH_BAN_HANG.search(q))


def phai_noi_khong_co_tai_lieu(query: str) -> bool:
    """
    Kho không có gì cho câu mà `phai_tim_trong_kho` đã nhận: nói thẳng là không có (True), hay trả lời như hội thoại thường (False)?

    True khi câu nói rõ là cửa hàng của người hỏi và hỏi một quy định hay một con số: model không thể biết, nên câu trả lời nào cũng là
    đoán. Câu nào được nói bằng lời nào thì xem `cau_khi_kho_khong_co`.
    """
    q = query or ""
    return bool(_CUA_HANG_MINH.search(q)) and (hoi_so_trong_so(q) or _hoi_quy_dinh(q))


# ---------------------------------------------------------------------------
# Điều người dùng đã nói ở các lượt trước
# ---------------------------------------------------------------------------
_CAT_CAU = re.compile(r"(?<=[.!?;])\s+|\n+")
_HOI_SO_LUONG = _Mau(r"\b(?:bao nhiêu|mấy)\b", re.IGNORECASE)
_CO_SO = re.compile(r"\d|\b(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|chục|trăm)\b", re.IGNORECASE)
_TU_DEM = frozenset(
    "a ah anh ban bao bay ben bi cac cai can chi cho chung co con cua da dang de den di do duoc em gi gio hien hom i khi khong la lai lam luc "
    "ma may minh mot muon nao nay nhe nhieu nhu nhung o phai qua ra roi sao tai the thi toi trong truoc tu va vay ve voi vua xin".split()
)
# "vừa nãy tôi nói bên mình có mấy kho": lời nhắc lại, không phải nội dung đang hỏi.
_NHAC_LAI = _Mau(r"\b(?:mình|tôi|em|anh|chị)\s+(?:vừa |đã |có )?(?:nói|kể|bảo|nhắc)\b", re.IGNORECASE)
_TOI_DA_CAU_DA_NOI = 5


def _tu_noi_dung(cau: str) -> list[str]:
    """Các tiếng mang nội dung của câu, theo thứ tự; bỏ cụm chỉ cửa hàng ("shop mình") và từ đệm."""
    return [t for t in re.findall(r"\w+", _CUA_HANG_MINH.sub(" ", _NHAC_LAI.sub(" ", cau)).lower()) if _bo_dau(t) not in _TU_DEM]


def _noi_cung_viec(query: str, cau: str) -> bool:
    """
    Câu kể có nói đúng việc đang hỏi không: chung ít nhất một nửa số tiếng nội dung và một cặp tiếng liền nhau.

    Cặp liền nhau để "tài xế" không khớp "xe tải" khi gõ không dấu. Chỉ bỏ dấu khi một trong hai câu gõ không dấu. Câu hỏi có kỳ ("hôm
    nay") thì câu kể phải có đúng kỳ đó.
    """
    chuan = _bo_dau if _la_khong_dau(query) or _la_khong_dau(cau) else str
    hoi, ke = ([chuan(t) for t in _tu_noi_dung(c)] for c in (query, cau))
    ky = _KY_TRONG_CAU.search(query)
    if not hoi or (ky and chuan(ky.group(0).lower()) not in chuan(cau.lower())):
        return False
    chung_cap = len(set(hoi)) == 1 or bool(set(zip(hoi, hoi[1:], strict=False)) & set(zip(ke, ke[1:], strict=False)))
    return chung_cap and 2 * len(set(hoi) & set(ke)) >= len(set(hoi))


def dieu_nguoi_dung_da_noi(query: str, history: list[dict] | None) -> list[str]:
    """
    Các câu kể của NGƯỜI DÙNG ở lượt trước có nói tới điều đang hỏi: "shop mình có 3 kho, 12 nhân viên" cho "bên mình có bao nhiêu
    nhân viên". Câu nào ở đây cũng do chính người dùng nói, nên dùng làm căn cứ trả lời được.

    Không lấy lời của trợ lý: lượt trước model đoán thì lượt này lời đoán đó thành căn cứ. Không lấy câu hỏi: hỏi lại lần hai không phải là
    đã có câu trả lời. Hỏi "bao nhiêu" thì câu kể phải có con số. So khớp bằng từ nên vẫn có thể nhận nhầm một câu gần giống; khi đó model
    chỉ được trả lời theo đúng câu đã trích (prompt tra tài liệu) và số tiền vẫn qua chốt neo số.
    """
    q = query or ""
    can_so = bool(_HOI_SO_LUONG.search(q))
    ra: list[str] = []
    for tin in history or []:
        if tin.get("role") != "user":
            continue
        for cau in _CAT_CAU.split(str(tin.get("content") or "")):
            cau = cau.strip()
            if not cau or len(cau) > _CAU_HOI_DAI_NHAT or _CO_TU_HOI.search(cau) or (can_so and not _CO_SO.search(cau)):
                continue
            if _noi_cung_viec(q, cau):
                ra.append(cau)
    return ra[-_TOI_DA_CAU_DA_NOI:]


def is_public_knowledge_question(query: str) -> bool:
    """Câu hỏi về luật, thuế, thủ tục — thứ nằm ngoài công ty."""
    return bool(_PUBLIC_KNOWLEDGE.search(query or ""))


# ---------------------------------------------------------------------------
# Lọc trước khi truy vấn RỜI KHỎI HỆ THỐNG (R2)
# ---------------------------------------------------------------------------
# `decide_web_fallback` quyết định CÓ TRA WEB KHÔNG. Nó không nói gì về thứ
# được gửi đi — và thứ được gửi đi là NGUYÊN TIN NHẮN người dùng.
#
# AGENTS.md R2 cho đúng một ngoại lệ: "nguồn công khai, CHỈ ĐỌC, KHÔNG KÈM
# THAM SỐ CHỨA DỮ LIỆU KHÁCH". Cổng chủ đề không đủ để thoả vế thứ hai.
#
# Đo 04/11/2026 — năm trên bảy câu thử mang dữ liệu khách lọt qua cổng:
#
#   "thuế suất VAT bao nhiêu nếu doanh thu 4,2 tỷ một năm"          -> cho qua
#   "thuế GTGT áp cho cước 18.500.000đ tuyến Hà Nội Hải Phòng"      -> cho qua
#   "thuế TNDN tính thế nào khi biên lợi nhuận 23%"                 -> cho qua
#   "thủ tục kiện đòi nợ khách đang nợ 340 triệu"                   -> cho qua
#
# Doanh thu, bảng giá cước, tỷ lệ biên lợi nhuận, công nợ — R2 liệt kê đích
# danh cả bốn. Chúng đang đi tới DuckDuckGo.
# Số hiệu văn bản pháp quy PHẢI GIỮ LẠI: "72/2024/NĐ-CP", "123/2020/TT-BTC".
# Đó là thứ công khai, và là thứ làm cho truy vấn tìm đúng văn bản. Bỏ nó đi là
# đổi một lỗi R2 lấy một câu trả lời sai.
_SO_VAN_BAN = re.compile(r"\b\d+\s*/\s*\d{4}\s*(?:/\s*[A-ZĐ][\w-]*)?", re.IGNORECASE)

# Thứ tự các nhánh có ý nghĩa: nhánh DÀI đặt trước. Để "4,2" ở nhánh số trần
# lên trước thì nó ăn mất phần số, bỏ lại chữ "tỷ" trơ ra — đã thấy khi đo.
#
# Và nhánh số trần KHÔNG kết thúc bằng `\b`: với "18.500.000đ", "0" và "đ" đều
# là ký tự chữ nên không có ranh giới, regex lùi dần và chỉ bắt được "18.500.",
# bỏ lại "000đ". Đúng cái bẫy đã sập một lần ở `src/core/grounding.py`.
_SO_TIEN = re.compile(
    # 1. Số kèm thang bậc: "4,2 tỷ", "340 triệu", "25 nghìn", "2tr", và cả khi
    #    gõ KHÔNG DẤU ("3 ty", "5 trieu", "2 nghin") hay nói tắt "12tr5".
    #    Bản trước chỉ có dạng có dấu, nên "cong no 5 trieu qua han" đi nguyên
    #    văn tới DuckDuckGo; gõ điện thoại không dấu là chuyện thường.
    r"\d[\d.,]*\s*(?:nghìn|ngàn|nghin|ngan|triệu|trieu|tỷ|tỉ|ty|ti|tr|k)\d*(?![^\W\d_])"
    # 2. Phần trăm: "23%", "23 phần trăm"
    r"|\d[\d.,]*\s*(?:%|phần trăm)"
    # 3. Số kèm đơn vị tiền: "18.500.000đ", "500000 VNĐ"
    r"|\d[\d.,]*\d\s*(?:đ|vnd|vnđ|đồng)(?![^\W\d_])"
    # 4. Số trần từ 4 chữ số trở lên (sau khi đã bỏ dấu phân tách)
    r"|\d[\d.,]*\d|\d{4,}",
    re.IGNORECASE,
)


# Dạng số tiền mà `doc_so_tien` chưa đọc, chỉ dùng làm chốt chặn fail-closed ở
# `loc_truy_van_web`:
#   - chữ số + "trăm" ("5 trăm nghìn" = 500.000; `_SO_TIEN` đòi đơn vị dính liền chữ số);
#   - từ chỉ số viết KHÔNG DẤU + đơn vị lớn ("hai ty ruoi", "ba ty", "mot trieu ruoi") —
#     bộ đọc chữ chỉ nhận "tỷ" có dấu dù "trieu"/"nghin" không dấu thì nhận;
#   - "củ" (tiếng lóng: 1 củ = 1 triệu), có dấu hoặc không: "nợ 3 củ", "nợ hai củ". Đo 19/11/2026: "mức phạt khi nợ 3 củ" đi
#     NGUYÊN VĂN tới bộ tìm kiếm ngoài, vì bước xoá số ở `loc_truy_van_web` chỉ bắt số từ hai chữ số trở lên ("\d[\d.,]*\d") nên chữ số
#     đơn "3" còn nguyên, và chốt chặn cuối không biết từ "củ". Số công nợ của khách ra ngoài là đúng thứ R2 cấm. CỐ Ý KHÔNG thêm "chai"
#     (chai dầu nhớt) hay "lít" (lít xăng, "28.500 đồng/lít"): câu hỏi giá công khai về hai thứ đó là chức năng thật, mà chốt chặn này
#     bỏ CẢ lần tra web khi khớp.
_NUM_WORD = (r"(?:một|mot|hai|ba|bốn|bon|tư|năm|nam|sáu|sau|bảy|bay|tám|tam|chín|chin|"
             r"mười|muoi|mươi|chục|chuc)")
_SO_CHU_CON_SOT = re.compile(
    r"\d[\d.,]*\s*(?:trăm|tram)(?![^\W\d_])"
    r"|\d[\d.,]*\s*(?:củ|cu)(?![^\W\d_])"
    rf"|(?<![^\W\d_]){_NUM_WORD}\s+(?:tỷ|tỉ|ty|ti|triệu|trieu|trăm|tram|nghìn|nghin|ngàn|ngan|củ|cu)(?![^\W\d_])",
    re.IGNORECASE,
)


# Từ đánh dấu một ĐỐI TÁC CỤ THỂ. Chuỗi từ viết hoa ngay sau chúng gần như
# chắc chắn là tên riêng — tên khách, tên nhà xe, tên người.
#
# Chỉ xoá SAU những từ này, không xoá mọi từ viết hoa trong câu. "Sở Kế hoạch
# Đầu tư", "Bộ Tài chính", "Tổng cục Thuế" là cơ quan nhà nước, công khai, và
# là thứ làm truy vấn tìm đúng văn bản — xoá chúng là đổi một lỗi R2 lấy một
# câu trả lời sai.
#
# Có cả dạng KHÔNG DẤU ("cong ty", "khach hang"): gõ điện thoại không dấu là chuyện thường,
# và bản trước chỉ nhận dạng có dấu nên "cong ty Minh Long" đi nguyên ra ngoài.
#
# "nhà cung cấp" dài BA từ. Bản trước chỉ thử khớp một và hai từ nên mẫu này không bao giờ
# khớp: "nhà cung cấp Minh Long" đi nguyên văn tới bộ tìm kiếm.
_DANH_DAU_DOI_TAC = re.compile(
    r"\A(công ty|cty|khách hàng|khách|nhà xe|đối tác|nhà cung cấp"
    r"|cong ty|khach hang|khach|nha xe|doi tac|nha cung cap)\Z",
    re.IGNORECASE,
)
_DO_DAI_DANH_DAU_TOI_DA = 3  # số từ của từ đánh dấu dài nhất ("nhà cung cấp")

# Hình thức pháp nhân: viết hoa nhưng KHÔNG phải tên riêng — nên vòng quét BỎ
# QUA chúng rồi đi tiếp, chứ không dừng lại ở chúng.
#
# CỐ Ý KHÔNG có "VIỆT"/"NAM" ở đây. Bản đầu có, và nó làm lọt một tên người:
# "khách Trần Văn Nam" -> "khách Nam", vì vòng lặp dừng ngay ở "Nam". Giữa
# nguy cơ bỏ sót một cái tên và nguy cơ xoá nhầm chữ "Việt Nam" trong một câu
# hỏi luật, chọn cái thứ hai — R2 là ràng buộc bất biến, một truy vấn kém hơn
# một chút thì không.
_HINH_THUC_PHAP_NHAN = {"TNHH", "CP", "CTCP", "MTV", "TM", "DV", "XNK", "SX"}

# ---------------------------------------------------------------------------
# Tên viết THƯỜNG sau từ đánh dấu (BR-26)
# ---------------------------------------------------------------------------
# "công ty minh long có bắt buộc không" — không có chữ hoa nào để bám vào, nên
# `_xoa_ten_rieng` bỏ qua và tên khách đi nguyên văn tới bộ tìm kiếm. Gõ điện thoại,
# gõ nhanh, không viết hoa là chuyện thường.
#
# Luật: sau từ đánh dấu, mỗi từ viết thường KHÔNG nằm trong `_TU_THONG_DUNG` là một ứng
# viên tên riêng và bị xoá, tối đa `_SO_TU_TEN_TOI_DA`. Gặp từ thông dụng thì dừng. Gặp
# từ lạ thứ tư liền nhau thì KHÔNG GỬI truy vấn đi (fail-closed): một chuỗi dài những từ
# lạ sau "khách" nhiều khả năng không còn là một cái tên mà là một đoạn mô tả khách, và
# một lần tra web hụt rẻ hơn một tên khách rò ra ngoài (R2).
#
# KHỚP THEO DẤU CHÍNH XÁC, không bỏ dấu rồi so. Bỏ dấu thì "mình" (đại từ) khớp "minh"
# (tên riêng) và "đang" khớp "Đặng": đúng hai từ mà luật này sinh ra để phân biệt. Hệ quả:
# câu gõ không dấu có từ đánh dấu thì hầu như luôn bị chặn — chấp nhận, vì không có cách
# nào tách "mình" khỏi "minh" khi đã mất dấu.
#
# KHÔNG đưa vào đây những từ có thể là tên: "minh", "long", "hà", "hải", "nam", "anh",
# "chị", "em" (đại từ nhưng cũng là tên), "thịnh", "hưng", "phát" (tên riêng thường gặp, nhưng cũng
# "phát hành": "công ty phát hành hoá đơn" thành "công ty hoá đơn", chấp nhận mất chữ đó).
# Thêm một từ vào đây là nới lỏng một lớp R2: phải kèm một câu trong
# `test_cau_cong_khai_that_co_tu_danh_dau_di_nguyen_van` cho thấy câu đó có thật và đang
# bị cắt nhầm.
#
# KHÔNG chữa được ở đây, và cố ý nói ra: tên không đứng sau từ đánh dấu ("minh long có phải nộp
# thuế không"), hoặc đứng sau một từ thông dụng không thuộc `_CUM_MO_TA` ("công ty cho thuê xe thanh
# vân": "xe" là từ dừng nên "thanh vân" sau nó lọt), vẫn lọt. Tên có âm tiết thông dụng đứng NGAY sau từ đánh dấu hay sau cụm mô tả ("công ty hoàng gia", "công ty thanh vân") thì đã chữa ở A9b (`_CUM_DUNG`). Tên sau một cụm mô tả đã nằm trong `_CUM_MO_TA` thì được xoá ("công ty vận tải minh long").
_SO_TU_TEN_TOI_DA = 3

_TU_THONG_DUNG = frozenset(
    """
    của là có không và với cho để thì mà hay hoặc nếu khi nào gì sao thế này kia đó ấy
    những các một mọi mỗi từng cả đã đang sẽ vừa mới còn cũng chỉ rất quá lắm hơn nhất
    được bị phải nên cần muốn định bắt buộc nữa lại luôn ngay thật khá hơi
    tôi mình ta chúng họ bên phía chỗ nhà ở tại trong ngoài trên dưới sau trước giữa
    theo về đến tới từ qua sang vào ra lên xuống do bởi vì như
    mua bán nhập xuất trả nợ đòi thu chi nộp kê khai ký gửi nhận đặt giao hủy huỷ hoàn
    đổi xin yêu cầu cung cấp dùng sử dụng làm tính lập ghi toán chuyển lưu
    xử thực hiện áp tìm hiểu quay đăng điền đưa thối trừ cộng
    hàng hoá hóa đơn tiền giá thuế doanh nghiệp vận tải cước phí xe kho cá
    tổ chức cổ phần trách nhiệm hạn mại dịch vụ sản khẩu nước nội địa
    lẻ sỉ mẹ con công ty cty phụ thuộc nghiệp vụ hộ kinh
    mới cũ thân thiết tiềm năng mục tiêu hài lòng khó tính vip
    tháng năm ngày tuần quý kỳ lần lúc hôm nay qua cuối đầu
    nợ công đã hết quá hạn còn thiếu dư số lượng tổng đủ
    gì nào sao đâu bao nhiêu mấy
    sạn vãng lai quen du lịch cọc chậm hiểm luật kiểm toán cửa người lớn nhỏ
    xác rồi lo ngại logistics online offline startup freight forwarder khác nhau giống
    kém quả phân phối cạnh tranh trẻ
    """.split()
)


# Cụm MÔ TẢ công khai đứng giữa từ đánh dấu và tên ("công ty vận tải minh long"): GIỮ lại, quét TIẾP, không đếm vào ba từ lạ (đặc tả chốt 12/11,
# kanzo #230 mục f; A9, brain#327). Trước đó chúng nằm trong `_TU_THONG_DUNG` nên DỪNG vòng quét, và tên đứng sau chúng lọt nguyên văn ra ngoài. Khớp theo
# DẤU CHÍNH XÁC, cụm nhiều từ khớp liền nhau; cụm dài thử trước ("mới thành lập" trước "mới"). Vòng quét thử cụm TRƯỚC khi coi một từ là tên, nên "xây dựng"
# không còn bị xoá thành hai từ tên (bản cũ: "xây", "dựng" không thuộc `_TU_THONG_DUNG` nên bị xoá và tính vào ba từ).
#
# KHÔNG đưa vào ở dạng ĐƠN: từ hay làm tên (phát, thành, tân, đại, đạt, an, bình, hưng, việt, nam, long, minh, hà, hải, thế, sao, huy, bảo, hoà, thanh, vân, gia, tài, chính, lý);
# chỉ đưa CẢ CỤM thông dụng chứa chúng ("tài chính", "bảo hiểm", "đại lý", "gia công", "hữu hạn"; A9b). Các danh xưng chưa đo (anh, chị, tập đoàn, cửa hàng): thêm từng cái ở PR sau, kèm số đo chặn oan.
_CUM_MO_TA = tuple(sorted(
    (
        ("vận", "tải"), ("xây", "dựng"), ("thương", "mại"), ("dịch", "vụ"), ("sản", "xuất"), ("cổ", "phần"),
        ("nhà", "nước"), ("nước", "ngoài"), ("cá", "nhân"), ("doanh", "nghiệp"), ("mới", "thành", "lập"), ("mới",),
        ("nhỏ", "và", "vừa"), ("cho", "thuê"), ("xăng", "dầu"), ("logistics",), ("tư", "nhân"), ("phân", "phối"),
        ("trách", "nhiệm", "hữu", "hạn"), ("hữu", "hạn"), ("tài", "chính"), ("bảo", "hiểm"), ("đại", "lý"), ("gia", "công"), ("xã", "hội"),
    ),
    key=len, reverse=True,
))


def _do_dai_mo_ta(tu: list[str], j: int, cum: tuple = _CUM_MO_TA) -> int:
    """Cụm mô tả bắt đầu ở `tu[j]` dài mấy từ (0 nếu không có): thử cụm dài trước, khớp theo dấu chính xác."""
    for c in cum:
        if j + len(c) <= len(tu) and [t.strip(".,;:!?") for t in tu[j : j + len(c)]] == list(c):
            return len(c)
    return 0


# Cụm DỪNG: từ ghép thông dụng mà MỘT âm tiết của nó cũng là âm tiết hay làm tên ("thanh" trong "thanh toán", "gia" trong "gia đình"). Trước A9b (23/11/2026)
# từng âm tiết nằm riêng trong `_TU_THONG_DUNG`, nên "công ty hoàng gia" dừng ở "gia" và "công ty thanh vân" dừng ngay ở "thanh": tên khách đi nguyên văn
# ra ngoài (lỗ R2 có từ BR-26). Giờ chỉ CẢ CỤM mới dừng vòng quét; âm tiết đứng riêng là ứng viên tên như mọi từ lạ khác (xoá, tính vào ba từ).
# Khớp theo DẤU CHÍNH XÁC, cụm dài thử trước. Thêm một cụm là nới một lớp R2: kèm một câu công khai thật bị cắt nhầm trong `tests/unit/core/test_a9b_cum_dung.py`.
_CUM_DUNG = tuple(sorted(
    (
        ("thanh", "toán"), ("gia", "đình"), ("trung", "thành"), ("thành", "lập"), ("xử", "lý"), ("liên", "quan"), ("hiệu", "quả"), ("thường", "xuyên"),
        ("đóng", "thuế"), ("đóng", "bảo", "hiểm"), ("đóng", "phí"), ("đóng", "lệ", "phí"), ("đóng", "tiền"), ("đóng", "mã"), ("đóng", "cửa"),
        ("đóng", "bhxh"), ("đóng", "bhyt"), ("đóng", "đủ"), ("đóng", "thiếu"), ("đóng", "chậm"), ("đóng", "trễ"), ("đóng", "muộn"),
        ("đóng", "thêm"), ("đóng", "các"), ("đóng", "những"), ("đóng", "gì"), ("đóng", "loại"), ("đóng", "mấy"), ("đóng", "bao", "nhiêu"),
    ),
    key=len, reverse=True,
))


def _do_dai_cum_dung(tu: list[str], j: int, cum: tuple = _CUM_DUNG) -> int:
    """Cụm dừng bắt đầu ở `tu[j]` dài mấy từ (0 nếu không có)."""
    for c in cum:
        if j + len(c) <= len(tu) and [t.strip(".,;:!?") for t in tu[j : j + len(c)]] == list(c):
            return len(c)
    return 0


class _KhongLocSach(Exception):
    """Tên viết thường dài quá ngưỡng: không xoá chắc được thì không gửi (R2)."""


def _do_dai_danh_dau(tu: list[str], i: int) -> int:
    """Từ đánh dấu bắt đầu ở `tu[i]` dài mấy từ (0 nếu không phải): thử dài trước."""
    for dai in range(min(_DO_DAI_DANH_DAU_TOI_DA, len(tu) - i), 0, -1):
        cum = " ".join(w.strip(".,;:!?") for w in tu[i : i + dai])
        if _DANH_DAU_DOI_TAC.match(cum):
            return dai
    return 0


def _tu_la_ten_thuong(w: str, tu_dung: frozenset = _TU_THONG_DUNG) -> bool:
    """Từ viết thường, toàn chữ, không thuộc `_TU_THONG_DUNG`: ứng viên tên riêng."""
    return bool(w) and w.isalpha() and w.islower() and w not in tu_dung


def _xoa_ten_rieng(query: str, cum_mo_ta: tuple = _CUM_MO_TA, cum_dung: tuple = _CUM_DUNG, tu_dung: frozenset = _TU_THONG_DUNG) -> str:
    """Bỏ tên riêng đứng ngay sau một từ đánh dấu đối tác: chuỗi từ viết hoa, rồi tới
    `_SO_TU_TEN_TOI_DA` từ thường lạ. Ném `_KhongLocSach` nếu còn từ lạ thứ tư."""
    tu = (query or "").split()
    ra: list[str] = []
    i = 0
    while i < len(tu):
        ra.append(tu[i])
        # Từ đánh dấu dài một tới ba từ: "khách", "khách hàng", "nhà cung cấp".
        dai = _do_dai_danh_dau(tu, i)
        if not dai:
            i += 1
            continue
        ra.extend(tu[i + 1 : i + dai])
        # Từ đánh dấu kết thúc bằng dấu hết câu/mệnh đề ("...cho khách. Dịch vụ gia công"):
        # chữ đứng sau là câu khác, không phải tên khách. (Dấu hai chấm thì không dừng:
        # "nhà cung cấp: Minh Long" là một danh sách tên.)
        if tu[i + dai - 1][-1] in ".!?;,":
            i += dai
            continue
        j = i + dai
        so_tu = 0
        het_menh_de = False
        while True:
            while j < len(tu):
                w = tu[j].strip(".,;:!?")
                if not w:
                    break
                # Hình thức pháp nhân: GIỮ LẠI rồi đi tiếp, không dừng và không xoá.
                #
                # Bản 517d232 để nó ở nhánh `break`, và đó là một lỗ R2 ở đúng cách
                # viết thường gặp nhất: "công ty TNHH Minh Long" dừng ngay ở "TNHH"
                # nên "Minh Long" — tên khách — đi nguyên ra bộ tìm kiếm. Tên riêng
                # đứng SAU hình thức pháp nhân, nên dừng ở đó là dừng trước đúng thứ
                # cần xoá.
                #
                # Giữ lại chứ không xoá: "công ty TNHH" là hình thức pháp nhân, một
                # câu hỏi thuế có thể cần biết nó. Nó công khai, không phải tên ai.
                if w.upper() in _HINH_THUC_PHAP_NHAN:
                    ra.append(tu[j])
                    j += 1
                    continue
                if not w[0].isupper():
                    break
                j += 1
            # Tên viết thường: xoá tới `_SO_TU_TEN_TOI_DA` từ lạ, dừng ở từ thông dụng, ở từ
            # có dấu câu theo sau (hết mệnh đề), và ở bất kỳ thứ gì không phải chữ thường.
            while j < len(tu):
                if _do_dai_mo_ta(tu, j, cum_mo_ta):
                    break      # nhường cho bước dưới: "xây dựng" là mô tả công khai, không phải hai từ tên
                if _do_dai_cum_dung(tu, j, cum_dung):
                    break      # "thanh toán", "gia đình"...: cụm thông dụng, không phải tên (âm tiết đứng riêng mới là ứng viên tên)
                w = tu[j].strip(".,;:!?")
                if not _tu_la_ten_thuong(w, tu_dung):
                    break
                so_tu += 1
                if so_tu > _SO_TU_TEN_TOI_DA:
                    raise _KhongLocSach(so_tu)
                ket_thuc = tu[j][-1] in ".,;:!?"
                j += 1
                if ket_thuc:
                    het_menh_de = True
                    break
            # Cụm mô tả công khai: giữ, quét tiếp (xem `_CUM_MO_TA`). Hết mệnh đề (dấu câu sau một từ lạ) thì không quét sang mệnh đề khác.
            dai_mo_ta = 0 if het_menh_de else _do_dai_mo_ta(tu, j, cum_mo_ta)
            if not dai_mo_ta:
                break
            ra.extend(tu[j : j + dai_mo_ta])
            het = tu[j + dai_mo_ta - 1][-1] in ".,;:!?"
            j += dai_mo_ta
            if het:
                break
        i = j
    return " ".join(ra)


# ---------------------------------------------------------------------------
# Lớp cuối: CHỈ GỬI từ và cụm từ công khai đã liệt kê (V5, 22/12/2026)
# ---------------------------------------------------------------------------
# Các lớp trên là danh sách CHẶN: chỉ xoá tên đứng sau vài từ đánh dấu. Đo 22/12/2026 trên 30 câu bịa đi qua cổng chủ đề: 22 câu
# còn nguyên tên người, tên cửa hàng hoặc email ("anh ... nộp thuế TNCN", "cửa hàng ... xuất hoá đơn", tên đứng đầu câu). Không
# đuổi theo được từng cách nhắc tên. Nên lớp này làm ngược lại: từ nào KHÔNG có trong danh sách dưới đây thì không rời hệ thống.
#
# HAI LUẬT khi thêm mục:
#   1. Âm tiết đứng riêng (`_TU_GUI_DUOC`) không được là TÊN NGƯỜI. Âm tiết vừa là tên vừa là từ thường ("minh", "thu", "công",
#      "thành", "lý", "gia"...) chỉ được vào trong cả cụm (`_CUM_GUI_DUOC`: "thu nhập", "công ty", "thành lập").
#   2. Cả hai khớp theo dấu chính xác (lý do ở `_TU_THONG_DUNG`).
# `tests/unit/core/test_loc_tra_web_danh_sach_cho.py` canh luật 1 bằng một danh sách tên.
#
# CÒN SÓT: tên ghép hoàn toàn từ từ và cụm công khai, viết thường ("cửa hàng hoa hồng", một người tên "Được").
# GIÁ PHẢI TRẢ: từ công khai chưa liệt kê (tên nước, từ chuyên ngành) bị bỏ, truy vấn cụt đi. Đo 22/12/2026 trên 108 câu công
# khai trong repo: 107 câu vẫn tra được. Danh sách dựng trước khi nhìn bộ câu bỏ 23% số từ; mở rộng từ một nửa bộ câu thì nửa
# còn lại bỏ 18%; mở rộng tiếp từ nửa đó thì còn 6 đến 9%. Số cuối không còn nửa nào để kiểm độc lập.
_TU_GUI_DUOC = frozenset(
    """
    có không phải được bị thì là và hay hoặc nếu khi nào gì sao đâu bao nhiêu mấy của cho với để ở tại trong ngoài trên dưới
    giữa sau trước từ đến theo về do vì nên cần muốn đã đang sẽ chưa rồi cũng chỉ rất quá lắm hơn này kia đó ấy những các một
    mọi mỗi từng cả mới cũ vậy khác nhau giống lại nữa luôn ngay đúng sai qua vào ra lên xuống hết còn thiếu đủ dư
    tôi mình chúng họ bạn người việc loại khoản mức suất số lượng tổng phần trăm
    thuế nộp kê khai phạt chậm hạn luật phí cước giấy phép đơn tiền nợ lãi vốn bán mua nhập xuất trả đòi chịu đóng trừ miễn
    giảm toán quy mẫu biểu sổ sách tính ghi gửi nhận đặt hủy huỷ đổi dùng làm tìm hiểu đưa cộng chia tách gộp riêng
    chung lúc ngày tuần tháng kỳ đầu cuối hôm nay
    hàng xe đường bộ biển cảng kho bãi giá điện tử online offline app solar logistics freight forwarder startup email
    dầu xăng lít chai gạo túi rượu bia mồi nhậu
    gồm những nghiệp vụ hộ kinh cổ khẩu sản mại dịch cửa nhà nước nội địa lẻ sỉ mẹ con phụ thuộc thân tiềm năng mục tiêu
    hài lòng khó vãng lai quen lịch cọc hiểm kiểm lớn nhỏ xác lo ngại kém quả phối cạnh tranh trẻ độc
    gọi hỏi chợ khoán thuê chạy chủ nghỉ lấy lâu xoá xóa căn mở ký xong vừa
    cách mô kèm so tích động hành ảnh phẩm mềm kiện sửa chữa nhượng bổ mặt ứng cầu sánh máy in nhãn cháy phòng bút phân bên tin
    biệt thay giờ thêm vùng đi phiếu tránh viết đầy sức mực yêu tả nối tạp ngưỡng hỗn lắp bảng điểm hình hưởng báo cáo sàn
    platform vs api workflow n8n panel trade promotion fob cif usd combo marketplace sme template format pos flow sms marketing
    franchise royalty goodwill automation vas pccc tv
    chuỗi thẻ tặng ngành tên chế cấm yếu mất mắt xích chuyển thuốc bệnh thô nhóm chở cấp tải nói
    vat gtgt tncn tndn tnhh cp ctcp mtv xnk sx tm dv bhxh bhyt bhtn mst hđđt tmđt ttđb tscđ evn nđ tt qđ nq ubnd tp hcm
    """.split()
)

# Tên loại văn bản, thủ tục và sắc thuế: hay được viết Hoa Từng Chữ, nên viết hoa vẫn được gửi (review #385). Chỉ liệt kê cả cụm khó làm tên
# người hay tên cửa hàng; "hoa hồng", "trung thành", "an toàn" cố ý không có ở đây.
_TEN_VAN_BAN_THUE = tuple(tuple(c.split()) for c in (
    "nghị định", "thông tư", "nghị quyết", "bộ luật", "tờ khai", "hoá đơn", "hóa đơn", "điện tử", "hoá đơn điện tử", "hóa đơn điện tử",
    "hoá đơn đỏ", "hóa đơn đỏ", "môn bài", "thu nhập", "thu nhập cá nhân", "thu nhập doanh nghiệp", "cá nhân", "doanh nghiệp",
    "giá trị gia tăng", "tiêu thụ đặc biệt", "trước bạ", "lệ phí trước bạ", "xuất khẩu", "nhập khẩu", "bảo hiểm xã hội", "bảo hiểm y tế",
    "bảo hiểm thất nghiệp", "bộ luật lao động", "lao động", "đất đai", "nhà ở", "kế toán", "dân sự", "quản lý thuế", "giao thông đường bộ",
))
# "Quyết Định", "Công Văn" có thể là tên người: chỉ giữ khi đứng trước số hiệu.
_VAN_BAN_CAN_SO = (("quyết", "định"), ("công", "văn"))

_CUM_GUI_DUOC = tuple(sorted(
    set(_TEN_VAN_BAN_THUE) | {tuple(c.split()) for c in """
    giá trị gia tăng; thu nhập; cá nhân; thu nhập cá nhân; doanh nghiệp; kinh doanh; doanh thu; doanh số; lợi nhuận; môn bài
    nhà thầu; tiêu thụ; tiêu thụ đặc biệt; đặc biệt; đầu vào; đầu ra; đầu tư; khấu trừ; khấu hao; quyết toán; tờ khai; mã số; chi phí
    hoa hồng; chiết khấu; khuyến mãi; tài trợ; tài sản; tài khoản; tài chính; tài liệu; kế toán; kiểm toán; kiểm tra; thanh tra
    cơ quan; cơ sở; tổng cục; cục thuế; chi cục; chi nhánh; trụ sở; bộ tài chính; kế hoạch; sở kế hoạch; chính phủ; quốc hội
    pháp luật; pháp lý; phương pháp; địa phương; bảo hiểm; xã hội; y tế; thất nghiệp; lao động; hợp đồng; tiền lương; tối thiểu; tối đa
    phụ thuộc; giảm trừ; gia cảnh; gia đình; gia công; gia hạn; tư nhân; cá thể; công ty; cong ty; cổ phần; trách nhiệm; hữu hạn
    thành viên; thành lập; giải thể; phá sản; tạm ngừng; tạm thời; vận tải; vận chuyển; giao hàng; giao dịch; bàn giao; dịch vụ
    sản xuất; sản phẩm; thương mại; điện tử; hoá đơn; hóa đơn; hàng hoá; hàng hóa; mặt hàng; nguyên liệu; vật liệu; bán hàng; mua hàng
    trả hàng; đổi hàng; giao nhận; khách hàng; khach hang; khách; nhà cung cấp; cung cấp; nhà xe; nha xe; đối tác; doi tac; đại lý; phân phối
    nhà phân phối; bán lẻ; bán buôn; bán sỉ; cửa hàng; khách sạn; nhà hàng; dầu nhớt; dầu nhờn; xăng dầu; hải quan; quốc tế; trong nước
    nước ngoài; thu hồi; thu chi; khoản thu; thu phí; thu tiền; công nợ; quá hạn; đến hạn; thời hạn; thời điểm; thời gian; hàng tháng
    hàng quý; theo quý; quý này; mỗi quý; hàng năm; mỗi năm; năm nay; năm trước; năm sau; bao nhiêu năm; kỳ khai; quy định; quy trình
    nghị định; nghị quyết; thông tư; thông báo; quyết định; công văn; văn bản; bộ luật; thủ tục; hồ sơ; chứng từ; chứng chỉ; công chứng
    giấy phép; đăng ký; đăng kiểm; giấy tờ; chứng nhận; thanh toán; chuyển khoản; tiền mặt; ngân hàng; tỷ lệ; tỷ giá; giá cả; giá trị
    thuế suất; lệ phí; đặt cọc; đột xuất; xử lý; sử dụng; áp dụng; thực hiện; liên quan; hiệu lực; hiệu quả; đại diện; uỷ quyền; ủy quyền
    quyền lợi; nghĩa vụ; ưu tiên; chuẩn bị; lưu trữ; lưu giữ; bao lâu; bao gồm; thế nào; như thế; như vậy; cũng như; thế thì; thay thế
    điều chỉnh; mới nhất; cao nhất; thấp nhất; ít nhất; nhiều nhất; cao hơn; đường bộ; đường biển; đường sắt; hàng không; tiếng anh
    bằng tiếng anh; bằng cách; bằng tiền; tăng giá; tăng thêm; gia tăng; xây dựng; cho thuê; thuê xe; thuê nhà; nhà đất; bất động sản
    gia công sản phẩm; chương trình; lắp đặt; hệ thống; phân loại; kèm theo; cần thiết; bắt buộc; được phép; không được; quán cà phê
    cà phê; tiệm vàng; khởi kiện; điện thoại; số điện thoại; hoạt động; tổng cục thuế; thu cước; phát sinh; cầu đường; quốc lộ; miền bắc; miền nam; miền trung; trung thành; hạch toán; sai sót; năm ngoái; liên kết; thường xuyên; hành vi; phạm vi; vi phạm; tác động; hợp tác; tổng hợp; trường hợp; phù hợp; tích hợp; hỗn hợp; tự động
    tự do; chính sách; ngoại lệ; nhân viên; quan trọng; thông tin; phân biệt; năm tài chính; một năm; nguyên lý; quản lý; thanh lý; xác định
    định nghĩa; chiến lược; ngoại hối; yêu cầu; chênh lệch; giải trình; tình huống; dữ liệu; cập nhật; hỗ trợ; tư vấn; chu kỳ; lũy tiến
    thuế; luật; hoá đơn đỏ; hóa đơn đỏ; hoàn thuế; hoàn trả; hoàn thành; lập hoá đơn; lập hóa đơn; lập hệ thống; độc quyền; thân thiết
    cần thiết; thiết bị; thiết kế; điền vào; giao nhiệm vụ; dân sự; sự cố; hoa kỳ; thái lan; thực phẩm; chức năng; thực tế; tổ chức; đảm bảo; bảo quản; sang tên; chuyển sang; mở rộng; mở rộng sang
    điều kiện; điều khoản; chế độ; giải thích; giải quyết; góp vốn; trả góp; toàn bộ; an toàn; vệ sinh; chi tiết; chi trả; cơ chế; phát hành
    ưu đãi; rủi ro; hiện hành; hiện tại; thị trường; tuân thủ; ví dụ; biến động; nguyên tắc; vô hiệu; cấp phép; nhất định; niêm yết; đồng thời
    kết hợp; vật tư; linh kiện; đào tạo; giáo dục; tự nguyện; thông thường; chính xác; kéo dài; hiệp định; xuất xứ; châu âu; truyền thống
    cụ thể; đối với; tranh chấp; sấy khô; căn cứ; trực tiếp; tỉ lệ; trung quốc; quản trị; đám mây; quà tặng; hai lần; nhiều lần; danh sách
    danh mục; chứng khoán; cổ phiếu; đánh thuế; khu vực; việt nam; hà nội; hải phòng; đà nẵng; cần thơ; hồ chí minh; tp hồ chí minh
    tài nguyên; môi trường; bảo vệ; bảo vệ môi trường; trước bạ; lệ phí trước bạ; giấy phép lái xe; lái xe; tài xế; bằng lái; xe tải; ô tô
    xe máy; hạng a; hạng b; hạng c; hạng d; hạng e; bao nhiêu tấn; mấy tấn; tải trọng; quá tải; phù hiệu; đất đai; nhà ở; sử dụng đất; giao thông
    cao tốc; tốc độ; nồng độ cồn; biển số; niên hạn; hành trình; giám sát; xử phạt; hành chính; vi phạm hành chính; khoáng sản; phòng cháy
    chữa cháy; người tiêu dùng; tiêu dùng; xuất khẩu; nhập khẩu; công nghiệp; nông nghiệp; khai thác; công đoàn; thai sản; hưu trí; trợ cấp
    thôi việc; sa thải; nghỉ phép; tăng ca; chậm nhất; thủ tướng; quý 1; quý 2; quý 3; quý 4; quý i; quý ii; quý iii; quý iv
    """.replace("\n", ";").split(";") if c.strip()},
    key=len, reverse=True,
))

# Từ đứng ngay trước một TÊN: chuỗi viết hoa sau chúng bị bỏ kể cả khi trùng cụm công khai ("cửa hàng Hoa Hồng", "chị Hải Dương").
_TRUOC_TEN = tuple(tuple(c.split()) for c in (
    "doanh nghiệp tư nhân", "hộ kinh doanh", "nhà phân phối", "nhà cung cấp", "hợp tác xã", "khách hàng", "cửa hàng", "đại lý",
    "tập đoàn", "công ty", "nhà xe", "đối tác", "khách", "tiệm", "quán", "gara", "garage", "xưởng", "dntn", "htx", "tên",
    "anh", "chị", "ông", "bà", "cô", "chú", "bác",
))

# Cụm công khai mà MỌI âm tiết đều viết hoa đầu chữ là tên riêng ("Trung Thành", "An Toàn", "Hoa Hồng"), trừ địa danh và cơ quan dưới đây.
_TEN_RIENG_CONG_KHAI = frozenset(tuple(c.split()) for c in (
    "việt nam", "hà nội", "hải phòng", "đà nẵng", "cần thơ", "hồ chí minh", "tp hồ chí minh", "miền bắc", "miền nam", "miền trung",
    "trung quốc", "hoa kỳ", "thái lan", "châu âu",
    "bộ tài chính", "tổng cục thuế", "thủ tướng", "tổng cục", "cục thuế", "chi cục", "chính phủ", "quốc hội", "hải quan", "sở kế hoạch",
))

# Viết hoa giữa câu vẫn giữ: tên văn bản hay được viết "Luật Đất đai", "Thuế GTGT". Sau từ báo trước một tên thì vẫn bị bỏ.
_TU_LUAT = frozenset({"thuế", "luật"})
_DANH_XUNG = frozenset({"anh", "chị", "ông", "bà", "cô", "chú", "bác"})
# Cụm công khai cũng ghép được thành tên người: đứng ngay sau danh xưng thì bỏ cả cụm.
_CUM_TRUNG_TEN = (("tài", "nguyên"), ("môi", "trường"), ("công", "đoàn"), ("giao", "thông"), ("bảo", "vệ"), ("hành", "trình"))
_DAU_CAU = ".,;:!?()[]{}\"'“”‘’…–—-"
# Số hiệu văn bản ("72/2024/NĐ-CP", "72/2024"), mã mẫu tờ khai ("01/GTGT") và đuôi số hiệu đứng riêng. Siết hình dạng: số hiệu tối
# đa bốn chữ số, năm 19xx hoặc 20xx, phần chữ theo tiền tố đã biết. Nới ra thì "091234/5678" hay "5/long" đi theo.
_MA_VAN_BAN = re.compile(
    r"\d{1,4}/(?:19|20)\d{2}/(?:NĐ|TT|QĐ|NQ|CT|CV|QH|UBTVQH)\d{0,2}(?:-[A-ZĐ]{1,8})*"
    r"|\d{1,2}/(?:GTGT|TNDN|TNCN|MBAI|CNKD|KK-TNCN)"
    r"|NĐ-CP|TT-BTC|QĐ-TTg|QĐ-BTC|NQ-CP",
    re.IGNORECASE,
)
# "72/2024" không có đuôi thì chỉ là số hiệu văn bản khi đứng sau tên loại văn bản: "hoá đơn 4512/2024" là số hoá đơn, không được gửi.
_SO_NAM = re.compile(r"\d{1,4}/(?:19|20)\d{2}")
_TRUOC_SO_NAM = re.compile(r"(?:^| )(?:nghị định|thông tư|quyết định|nghị quyết|công văn|luật|chỉ thị|văn bản|nđ|tt|qđ|nq)(?: số)?$")
_TRUOC_KY = re.compile(r"(?:^| )(?:tháng|quý|kỳ|năm|từ|đến)$")                      # "tháng 1/2026": kỳ, không phải số hiệu
_CO_LOAI_VAN_BAN = re.compile(r"(?:^| )(?:nghị định|thông tư|quyết định|nghị quyết|công văn|luật|chỉ thị|văn bản)(?: |$)")
_TRUOC_SO_CHUNG_TU = re.compile(r"(?<!về )(?:hoá đơn|hóa đơn|hđ|phiếu|phiếu thu|phiếu chi|chứng từ|hợp đồng|đơn hàng|biên lai|lệnh|mã|số)(?: số)?$")
_SO_CHU_SO_LE_TOI_DA = 2  # "quý 3", "tháng 5"; nhiều hơn thế là số bị gõ rời (điện thoại, mã số thuế)


def _cum_tai(loi: list[str], i: int, cum: tuple) -> int:
    for c in cum:
        if tuple(loi[i : i + len(c)]) == c:
            return len(c)
    return 0


def _chi_giu_tu_cong_khai(cau: str) -> str:
    """Giữ đúng những từ có trong danh sách công khai (và số hiệu văn bản); mọi từ khác bị bỏ."""
    tho = unicodedata.normalize("NFC", cau or "").split()
    goc = [t.strip(_DAU_CAU) for t in tho]
    loi = [t.lower() for t in goc]
    giu = [False] * len(tho)
    so_le = [i for i, t in enumerate(goc) if t.isdigit() and len(t) == 1]

    i = 0
    dau_cau_tai = 0                                     # vị trí bắt đầu câu đang quét
    while i < len(tho):
        dau_cau = i == 0 or tho[i - 1].rstrip("\"'”’)")[-1:] in (".", "!", "?")
        if dau_cau:
            dau_cau_tai = i
        dai = _cum_tai(loi, i, _CUM_GUI_DUOC)
        if dai:
            viet_hoa = all(t[:1].isupper() and not t.isupper() for t in goc[i : i + dai])
            if dai == 1 and (dau_cau or loi[i] in _TU_LUAT):        # một từ viết hoa đầu câu là chính tả, không phải tên
                viet_hoa = False
            cum = tuple(loi[i : i + dai])
            truoc_so = cum in _VAN_BAN_CAN_SO and i + dai < len(tho) and (loi[i + dai] == "số" or goc[i + dai][:1].isdigit())
            # Nối liền sau một từ viết hoa vừa bị bỏ thì là đuôi của một tên riêng ("Trần Nghị Quyết", "Hoa Hồng Điện Tử").
            noi_ten = i > 0 and not giu[i - 1] and goc[i - 1][:1].isupper() and tho[i - 1][-1] not in _DAU_CAU
            co_so = i + dai < len(tho) and goc[i + dai][:1].isdigit()
            van_ban = cum in _TEN_VAN_BAN_THUE and (not noi_ten or co_so)
            giu[i : i + dai] = [not viet_hoa or cum in _TEN_RIENG_CONG_KHAI or van_ban or truoc_so] * dai
            i += dai
            continue
        t = goc[i]
        if _MA_VAN_BAN.fullmatch(t):
            giu[i] = True
        elif _SO_NAM.fullmatch(t):
            noi_tiep = i >= 2 and loi[i - 1] == "và" and giu[i - 2] and _SO_NAM.match(goc[i - 2]) is not None
            truoc = " ".join(loi[max(0, i - 3) : i])
            so = int(t.split("/")[0])
            la_ky = so <= 12 and _TRUOC_KY.search(truoc) is not None
            # "luật quản lý thuế 38/2019": loại văn bản đứng xa hơn trong cùng câu, số không quá ba chữ số, ngay trước không phải chứng từ.
            la_van_ban = so <= 999 and _CO_LOAI_VAN_BAN.search(" ".join(loi[dau_cau_tai:i])) is not None and not _TRUOC_SO_CHUNG_TU.search(truoc)
            giu[i] = noi_tiep or _TRUOC_SO_NAM.search(truoc) is not None or la_ky or la_van_ban
        elif loi[i] == "quý" and i + 1 < len(tho) and re.fullmatch(r"[1-4]/(?:19|20)\d{2}", goc[i + 1]):
            giu[i] = True                                                   # "quý 3/2026"; "Quý" đứng nơi khác là tên người
        elif t.isdigit():
            giu[i] = len(t) == 1 and len(so_le) <= _SO_CHU_SO_LE_TOI_DA
        elif loi[i] in _TU_GUI_DUOC:
            # Viết hoa giữa câu mà không phải từ viết tắt: coi là tên riêng.
            giu[i] = dau_cau or not t[:1].isupper() or t.isupper()
        i += 1

    # Chuỗi viết hoa đứng sau từ báo trước một tên: bỏ, kể cả khi vừa khớp cụm công khai.
    i = 0
    while i < len(tho):
        dai = _cum_tai(loi, i, _TRUOC_TEN)
        # Từ báo trước đứng cuối câu hoặc mệnh đề ("...cho khách. Dịch vụ gia công"): chữ sau là câu khác, không phải tên.
        if not dai or tho[i + dai - 1][-1] in ".!?;,":
            i += dai or 1
            continue
        j = i + dai
        if loi[i] in _DANH_XUNG and (trung := _cum_tai(loi, j, _CUM_TRUNG_TEN)):
            giu[j : j + trung] = [False] * trung
            j += trung
        while j < len(tho) and goc[j][:1].isupper() and not goc[j].isupper():
            giu[j] = False
            j += 1
        i = j

    return " ".join(t for t, g in zip(tho, giu) if g)


def loc_truy_van_web(query: str) -> str:
    """
    Bỏ con số khỏi truy vấn trước khi gửi ra ngoài. Giữ nguyên phần chủ đề.

    "thuế GTGT áp cho cước 18.500.000đ tuyến Hà Nội Hải Phòng"
      -> "thuế GTGT áp cho cước tuyến Hà Nội Hải Phòng"

    Tra cứu luật thuế cần BIẾT HỎI VỀ GÌ, không cần biết khách thu bao nhiêu.
    Bỏ con số đi thì kết quả tìm kiếm không kém đi, mà dữ liệu thì ở lại.

    CÒN HỞ GÌ — đọc tiếp
    --------------------
    Hàm này bỏ con số, VÀ bỏ tên riêng viết hoa đứng sau một từ đánh dấu đối
    tác (`_xoa_ten_rieng`, thêm 03/11/2026):

        "hoá đơn điện tử cho công ty Minh Long có bắt buộc không"
          -> "hoá đơn điện tử cho công ty có bắt buộc không"

    Chỉ xoá SAU từ đánh dấu, nên `Bộ Tài chính` / `Tổng cục Thuế` ở lại — đó là
    cơ quan nhà nước, công khai, và là thứ làm truy vấn tìm đúng văn bản.

    TÊN VIẾT THƯỜNG (BR-26, thêm 15/11/2026): sau từ đánh dấu, từ viết thường không
    thuộc `_TU_THONG_DUNG` bị xoá, tối đa ba từ; từ lạ thứ tư thì trả chuỗi rỗng.

        "công ty minh long có bắt buộc không"   -> "công ty có bắt buộc không"
        "công ty của tôi", "công ty vận tải"    -> không đổi

    SAU CỤM MÔ TẢ (A9, 22/11/2026): "vận tải", "xây dựng", "cổ phần", "mới thành lập"... (`_CUM_MO_TA`)
    được GIỮ và vòng quét đi TIẾP, vì tên khách thường đứng sau chúng:

        "công ty vận tải minh long có phải nộp thuế không" -> "công ty vận tải có phải nộp thuế không"
        "công ty TNHH vận tải Minh Long xuất hoá đơn"       -> "công ty TNHH vận tải xuất hoá đơn"
        "công ty xây dựng cầu đường phải nộp thuế gì"       -> không đổi ("xây dựng" không còn bị coi là tên)

    LỚP CUỐI (V5, 22/12/2026): các bước trên chỉ bỏ tên đứng ngay sau từ đánh dấu, nên còn sót tên đứng đầu câu, sau
    "anh"/"chị", sau "cửa hàng", sau dấu phẩy, và địa chỉ email. `_chi_giu_tu_cong_khai` chặn các chỗ đó: chỉ từ và cụm
    đã liệt kê được đi tiếp. Nếu phần còn lại không còn là câu hỏi công khai, hoặc chỉ còn một từ, trả chuỗi rỗng.

    Giá phải trả: từ công khai chưa có trong danh sách cũng bị bỏ, nên truy vấn có thể cụt. Còn sót và cái giá đó được ghi
    ở đầu mục "CHỈ GỬI từ và cụm từ công khai".

    Câu gõ KHÔNG DẤU hầu như luôn trả chuỗi rỗng hoặc rất cụt: hai danh sách khớp theo dấu chính xác.
    """
    goc = query or ""

    # Giữ số hiệu văn bản pháp quy: thay bằng chỗ giữ chỗ trước khi lọc, trả
    # lại sau. Không làm thế thì nhánh "số trần" ăn mất "72/2024".
    giu: list[str] = []

    def _cat(m: "re.Match[str]") -> str:
        giu.append(m.group(0))
        return f"\x00{len(giu) - 1}\x00"

    sach = _SO_VAN_BAN.sub(_cat, goc)
    # Nhánh 3 của `_SO_TIEN` đã nuốt cả đơn vị tiền đi kèm số, nên KHÔNG cần
    # thêm một bước dọn đơn vị riêng.
    #
    # Bản trước có bước đó — `re.sub(r"\s+(đ|vnd|đồng)", …)` — và nó ăn nhầm từ
    # thường: "hợp đồng với đối tác" thành "hợp với đối tác". Chữ "đồng" trong
    # "hợp đồng" không phải đơn vị tiền. Xoá một bước lọc thừa an toàn hơn là
    # thêm ngoại lệ cho từng từ ghép.
    sach = _SO_TIEN.sub(" ", sach)
    sach = re.sub(r"\x00(\d+)\x00", lambda m: giu[int(m.group(1))], sach)
    try:
        ra = _xoa_ten_rieng(" ".join(sach.split()))
    except _KhongLocSach:
        # KHÔNG ghi truy vấn vào log: log là chỗ thứ hai tên khách rời hệ thống.
        logger.warning(
            "Truy vấn web có chuỗi từ thường lạ sau từ đánh dấu đối tác — không gửi (R2)",
            extra={"so_tu_toi_da": _SO_TU_TEN_TOI_DA},
        )
        return ""

    # Chốt chặn cuối, FAIL-CLOSED. Regex ở trên chỉ biết những HÌNH DẠNG ta đã
    # nghĩ ra; `doc_so_tien` là bộ đọc số tiền của cổng đầu vào và biết thêm
    # chữ ("ba tỷ rưỡi", "hai trăm nghìn"). Hai bộ đọc lệch nhau thì phần lệch là
    # chỗ dữ liệu khách đi qua. Còn đọc ra được số tiền SAU khi đã lọc nghĩa là
    # không lọc sạch được -> KHÔNG gửi gì. Một lần tra web hụt rẻ hơn một con
    # số công nợ nằm lại trong log của bên thứ ba (R2).
    from src.core.doc_dau_vao import doc_so_tien  # nạp muộn: tránh vòng import

    con_lai = doc_so_tien(ra)
    # `doc_so_tien` KHÔNG biết hai họ dạng sau, nên chốt chặn phải tự biết thêm (đo 12/11/2026:
    # cả hai đều đi nguyên văn tới DuckDuckGo). Gộp chúng vào bộ đọc chung là việc của #222 —
    # nó đổi cách cổng ĐẦU VÀO hỏi lại khách nên cần đo trên câu thật; ở đây chỉ làm bộ lọc
    # CHẶT hơn, mà chặt hơn nghĩa là bỏ một lần tra web, không bao giờ là sai số liệu.
    if con_lai or _SO_CHU_CON_SOT.search(ra):
        logger.warning(
            "Truy vấn web còn số tiền sau khi lọc — không gửi (R2)",
            extra={"so_khoan": len(con_lai)},
        )
        return ""

    # Lớp cuối (V5): chỉ từ và cụm công khai đã liệt kê được đi tiếp.
    sach = _chi_giu_tu_cong_khai(ra)
    so_bo = len(ra.split()) - len(sach.split())
    # Không chắc thì không gửi: bỏ bớt mà câu không còn nói về luật/thuế nữa, hoặc chỉ còn một từ.
    if len(sach.split()) < 2 or (is_public_knowledge_question(goc) and not is_public_knowledge_question(sach)):
        logger.warning("Truy vấn web không còn đủ từ công khai để tra — không gửi (R2)", extra={"so_tu_bo": so_bo})
        return ""
    return sach


# Nói cho người dùng khi câu được phép tra web nhưng sau khi lọc không còn gì đủ để gửi.
KHONG_GUI_TRA_CUU = ("Lưu ý: tôi không tra web câu này, vì sau khi bỏ tên riêng và số liệu thì phần còn lại không đủ để tra một "
                     "cách chắc chắn. Phần trả lời trên dựa vào kiến thức sẵn có của mô hình, có thể đã cũ; đừng dùng làm căn cứ. "
                     "Muốn tra web, hỏi lại bằng câu chỉ nêu loại thuế, thủ tục hay văn bản cần biết.")


def ghi_chu_truy_van(cau: str, truy_van: str) -> str:
    """Khi bộ lọc bỏ bớt từ của câu hỏi, nói rõ câu đã thực sự tra: người dùng phải biết kết quả là của câu nào. Không bỏ gì thì rỗng."""
    def tu(x: str) -> set[str]:
        return set(re.findall(r"\w+", unicodedata.normalize("NFC", x or "").lower()))

    if not truy_van or not tu(cau) - tu(truy_van):
        return ""
    return f"Câu đã thực sự tra trên web (đã bỏ bớt từ để giữ kín tên và số liệu): «{truy_van}»."


def decide_web_fallback(query: str) -> WebDecision:
    """
    Kho tài liệu không trả về gì — có được tra web thay thế không?

    Thứ tự có ý nghĩa: dấu hiệu nội bộ THẮNG dấu hiệu luật. "Bên mình đang áp
    thuế suất mấy phần trăm" khớp cả hai mẫu, và câu trả lời đúng là "chưa có
    trong tài liệu", chứ không phải một trang blog về thuế suất.
    """
    q = (query or "").strip()
    if not q:
        return WebDecision(False, "câu hỏi rỗng")
    if is_internal_question(q):
        return WebDecision(False, "hỏi về tài liệu nội bộ — không lấy nguồn ngoài")
    if is_public_knowledge_question(q):
        return WebDecision(True, "hỏi về luật/thuế — nguồn công khai")
    return WebDecision(False, "không phải câu kiến thức công khai")


# Câu trả lời khi kho trống VÀ không được tra web. Cố tình là hằng số tất định,
# không nhờ model diễn đạt: đây là lúc hệ thống thú nhận mình không biết, và câu
# thú nhận đó không được phép biến tướng thành một câu nghe như đang biết.
KHONG_CO_TAI_LIEU = (
    "Tôi chưa tìm thấy tài liệu nội bộ nào nói về việc này, nên tôi không trả lời "
    "để tránh nói sai. Bạn tải văn bản liên quan lên mục Tài liệu giúp tôi "
    "(hợp đồng, bảng giá, quy định nội bộ) rồi hỏi lại — khi đó tôi trả lời kèm "
    "trích dẫn đúng đoạn."
)
# Đo 22/12/2026 trên 15 câu tự nhiên có đáp án: gõ có dấu thì đoạn đúng lọt vào danh sách ứng viên 14 câu, bỏ hết dấu thì còn 5.
_NHAC_GO_CO_DAU = " Câu hỏi đang gõ không dấu nên dễ tìm sót: bạn thử gõ lại có dấu trước khi tải thêm."


# Kho hỏng khác kho không có: bảo người dùng tải thêm tài liệu lúc kho hỏng là chỉ sai việc, vì tài liệu có thể đã nằm sẵn trong đó.
KHO_KHONG_TRA_DUOC = (
    "Kho tài liệu đang không tra được nên tôi chưa trả lời câu này, để tránh nói sai. "
    "Bạn thử lại sau ít phút; nếu vẫn vậy thì báo người quản trị hệ thống giúp tôi."
)
SO_KHONG_NAM_TRONG_TAI_LIEU = (
    "Câu này hỏi số liệu đang có trong sổ của cửa hàng (đơn hàng, doanh số, công nợ, tồn kho), không phải nội dung của tài liệu nào. "
    "Tôi chưa lấy được con số đó và không tự đoán. Bạn xem trực tiếp trên màn hình báo cáo giúp tôi."
)


def cau_khong_co_tai_lieu(query: str) -> str:
    """Lời thú nhận ở trên; câu gõ hoàn toàn không dấu thì nhắc gõ lại có dấu, vì tài liệu có thể đã có sẵn."""
    return KHONG_CO_TAI_LIEU + (_NHAC_GO_CO_DAU if _la_khong_dau(query or "") else "")


def cau_khi_kho_khong_co(query: str, *, kho_tra_duoc: bool) -> str:
    """Lời thay cho câu trả lời khi không có tài liệu nào: nói đúng thứ đang thiếu, để người dùng làm đúng việc tiếp theo."""
    if hoi_so_trong_so(query):
        return SO_KHONG_NAM_TRONG_TAI_LIEU
    return cau_khong_co_tai_lieu(query) if kho_tra_duoc else KHO_KHONG_TRA_DUOC


def ghi_chu_kien_thuc_chung(query: str, *, kho_tra_duoc: bool) -> str:
    """
    Gắn sau câu trả lời hội thoại cho câu hỏi một mức của chính sách bán hàng mà không nói của ai ("phí ship nội thành là bao nhiêu").

    Có thể người hỏi hỏi chung, cũng có thể họ hỏi cửa hàng mình. Từ chối thì chặn oan trường hợp đầu; trả lời trơn thì trường hợp sau
    đọc con số chung của model như quy định của cửa hàng.
    """
    q = query or ""
    if not (_CHINH_SACH_BAN_HANG.search(q) and _hoi_quy_dinh(q)):
        return ""
    vi_sao = "chưa có văn bản nào nói về việc này" if kho_tra_duoc else "đang không tra được nên tôi chưa đối chiếu"
    return f"Lưu ý: phần trả lời trên là kiến thức chung, không phải quy định của cửa hàng bạn. Kho tài liệu {vi_sao}."


# ---------------------------------------------------------------------------
# Trích nguồn: người đọc phải mở được đúng chỗ để đối chiếu
# ---------------------------------------------------------------------------
# Trước 30/11/2026 kết quả web chỉ mang tiêu đề và đoạn trích, đường dẫn bị bỏ: câu trả lời về thuế, nghị định không kiểm lại được.
# Đường dẫn KHÔNG đưa vào ngữ cảnh của mô hình (chữ số trong đường dẫn sẽ thành "số có nguồn" cho `grounding`); mã tự ghi danh sách nguồn sau câu trả lời.
_DONG_NGUON = "Nguồn: "
_KY_TU_URL_TOI_DA = 300


def _ten_mien(url: str) -> str:
    try:
        phan = urlsplit(url)
        return (phan.hostname or "") if phan.scheme in ("http", "https") else ""
    except ValueError:
        return ""


# Cơ quan nhà nước: `.gov.vn`, Cổng Chính phủ (văn bản, công báo), Quốc hội, và cơ sở dữ liệu văn bản pháp luật của Bộ Tư pháp (vbpl.vn).
_MIEN_NHA_NUOC = ("gov.vn", "chinhphu.vn", "quochoi.vn", "vbpl.vn")


def la_nguon_nha_nuoc(url: str) -> bool:
    """Đúng tên miền hoặc miền con trong `_MIEN_NHA_NUOC`. Chỉ nói AI đăng trang đó, không nói văn bản trên trang còn hiệu lực."""
    ten = _ten_mien(url)
    return any(ten == m or ten.endswith("." + m) for m in _MIEN_NHA_NUOC)


def dinh_dang_ket_qua_web(ket_qua: list[dict], toi_da: int) -> str:
    """Trang cơ quan nhà nước lên trước (giữ thứ tự trong mỗi nhóm). Tiêu đề, đoạn trích ép về MỘT dòng để trang lạ không chèn được dòng nguồn giả."""
    ra = ""
    chon = sorted(ket_qua, key=lambda r: not la_nguon_nha_nuoc(str(r.get("href", ""))))[:toi_da]
    for i, r in enumerate(chon, 1):
        tieu_de = " ".join(str(r.get("title") or "No Title").split())
        trich = " ".join(str(r.get("body") or "No snippet").split())
        ra += f"[{i}] {tieu_de}\nSnippet: {trich}\n"
        url = str(r.get("href") or "")
        if _ten_mien(url) and len(url) <= _KY_TU_URL_TOI_DA and url.isprintable() and " " not in url:
            ra += f"{_DONG_NGUON}{url}\n"
        ra += "\n"
    return ra


def tach_nguon_web(ket_qua: str) -> tuple[str, list[str]]:
    """(phần cho mô hình đọc, danh sách đường dẫn không trùng)."""
    giu, nguon = [], []
    for dong in ket_qua.split("\n"):
        if dong.startswith(_DONG_NGUON):
            nguon.append(dong[len(_DONG_NGUON):])
        else:
            giu.append(dong)
    return "\n".join(giu), list(dict.fromkeys(nguon))


def ghi_chu_nguon(noi_bo: list[str], web: list[str], tra_web_khong_ra: bool) -> str:
    """Đoạn tất định gắn SAU câu trả lời của nhánh tra cứu; rỗng khi không có gì để nói."""
    if noi_bo:
        return "Nguồn trong tài liệu đã nạp:\n" + "\n".join(f"- {n}" for n in noi_bo)
    if web:
        dong = "\n".join(f"- {u}" + (" (trang cơ quan nhà nước)" if la_nguon_nha_nuoc(u) else "") for u in web)
        return "Nguồn tra trên web (chưa kiểm văn bản còn hiệu lực hay không; mở ra đối chiếu trước khi làm theo):\n" + dong
    return KHONG_TRA_DUOC_NGUON if tra_web_khong_ra else ""


NGUON_LOI_NGUOI_DUNG = "Nguồn: điều bạn đã nói trước đó trong cuộc trò chuyện này, không phải tài liệu trong kho."
KHONG_TRA_DUOC_NGUON = ("Lưu ý: không tra được nguồn nào cho câu này. Phần trả lời trên dựa vào kiến thức sẵn có của mô hình, có thể đã cũ; "
                        "đừng dùng làm căn cứ.")


__all__ = [
    "KHONG_GUI_TRA_CUU",
    "KHONG_TRA_DUOC_NGUON",
    "WebDecision",
    "dinh_dang_ket_qua_web",
    "ghi_chu_nguon",
    "ghi_chu_truy_van",
    "la_nguon_nha_nuoc",
    "tach_nguon_web",
    "decide_web_fallback",
    "loc_truy_van_web",
    "is_internal_question",
    "is_public_knowledge_question",
    "phai_noi_khong_co_tai_lieu",
    "phai_tim_trong_kho",
    "KHONG_CO_TAI_LIEU",
    "KHO_KHONG_TRA_DUOC",
    "NGUON_LOI_NGUOI_DUNG",
    "SO_KHONG_NAM_TRONG_TAI_LIEU",
    "cau_khi_kho_khong_co",
    "cau_khong_co_tai_lieu",
    "dieu_nguoi_dung_da_noi",
    "ghi_chu_kien_thuc_chung",
    "hoi_so_trong_so",
]
