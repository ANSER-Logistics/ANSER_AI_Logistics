"""
src/core/vat_catalog.py — danh mục hàng hoá và THUẾ SUẤT GTGT 8% hay 10%.

CĂN CỨ
------
Nghị quyết 204/2025/QH15 (17/6/2025) và Nghị định 174/2025/NĐ-CP: giảm 2% thuế
GTGT cho nhóm đang chịu 10%, áp dụng **01/7/2025 → 31/12/2026**.

Danh mục KHÔNG được giảm, giữ nguyên 10%:

    viễn thông · tài chính, ngân hàng, chứng khoán, bảo hiểm · kinh doanh bất
    động sản · sản phẩm kim loại · sản phẩm khai khoáng (trừ than) · hàng hoá
    dịch vụ chịu thuế tiêu thụ đặc biệt (TRỪ XĂNG)

So với Nghị định 180/2024/NĐ-CP trước đó, bản mới đã **bỏ khỏi danh mục loại
trừ**: than, sản phẩm dầu mỏ tinh chế (xăng, nhiên liệu dầu, **dầu mỡ bôi
trơn**, khí dầu mỏ), sản phẩm hoá chất, kim loại đúc sẵn, hàng hoá dịch vụ
công nghệ thông tin.

Nghĩa là dầu nhớt **được giảm còn 8%** kể từ 01/7/2025, trong khi trước đó chịu
10%. Đây là thay đổi dễ bỏ sót nhất vì nó đi ngược thói quen nhiều năm.

BA MỨC KẾT LUẬN, KHÔNG PHẢI HAI
-------------------------------
`CHUA_XAC_DINH` là kết luận hợp lệ và là mặc định. Một bảng tra đoán bừa còn
tệ hơn không có bảng tra: đoán 8% cho mặt hàng thực ra 10% thì doanh nghiệp bị
truy thu và phạt. Vì vậy quy tắc loại trừ luôn được xét TRƯỚC quy tắc giảm, và
tên nào có từ khoá dễ dẫn sang nhầm nhóm thì trả `CHUA_XAC_DINH` kèm lý do.

Module này không quyết định thay kế toán. Mỗi kết luận đều kèm `can_cu` để
người có thẩm quyền kiểm lại, và mọi phát hiện đều nhắc phải xác nhận.
"""

from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Optional

from src.core.doc_xlsx import TRAN_DONG_BANG_DANH_MUC, doc_dong_xlsx
from src.core.findings import finding, sap_xep
from src.core.inventory_import import parse_vn_number
from src.core.utils import bo_dau

HIEU_LUC_TU = "2025-07-01"
HIEU_LUC_DEN = "2026-12-31"
CAN_CU_CHUNG = "Nghị quyết 204/2025/QH15 và Nghị định 174/2025/NĐ-CP"

# Chứng từ thanh toán không dùng tiền mặt: theo Nghị định 181/2025/NĐ-CP (điều 26) và các bài tóm tắt, hàng hoá dịch vụ mua vào từ 5.000.000 đồng
# (đã gồm thuế GTGT) cần chứng từ này mới được khấu trừ thuế đầu vào và tính chi phí được trừ; mua nhiều lần của một người bán trong ngày thì cộng dồn.
# Áp dụng từ 01/7/2025. Chưa đọc nguyên văn: phần mềm chỉ CẢNH BÁO, kế toán kết luận.
NGUONG_KHONG_TIEN_MAT = 5_000_000
KHONG_TIEN_MAT_TU = "2025-07-01"


def canh_bao_khong_tien_mat(tong_gom_thue: Optional[float], ngay: Optional[str], tien_te: Optional[str] = None) -> Optional[str]:
    """Lời nhắc cho một hoá đơn MUA, hoặc None khi dưới ngưỡng, trước ngày áp dụng hay thiếu tổng tiền. Một định nghĩa cho mọi nơi cần (R4)."""
    if tong_gom_thue is None or (ngay is not None and ngay < KHONG_TIEN_MAT_TU):
        return None
    if tien_te not in (None, "VND"):
        return "Hoá đơn ghi ngoại tệ: kế toán quy đổi để xét ngưỡng 5.000.000 đồng cần chứng từ thanh toán không dùng tiền mặt."
    if tong_gom_thue < NGUONG_KHONG_TIEN_MAT:
        return None
    return ("Hoá đơn mua từ 5.000.000 đồng (đã gồm thuế): cần chứng từ thanh toán không dùng tiền mặt để khấu trừ thuế GTGT và tính chi phí "
            "được trừ; nhiều lần mua của cùng người bán trong một ngày được cộng dồn.")


def bang_tra_con_hieu_luc(ngay: _dt.date) -> bool:
    """MỘT nơi quyết bảng tra thuế suất (mức 8%) còn dùng được cho `ngay` hay không (R4). Hạn tính hết ngày `HIEU_LUC_DEN`."""
    return ngay <= _dt.date.fromisoformat(HIEU_LUC_DEN)


def _ngay_vn(ngay: str | _dt.date) -> str:
    return (_dt.date.fromisoformat(ngay) if isinstance(ngay, str) else ngay).strftime("%d/%m/%Y")


def loi_nhac_sap_het_han(ngay: _dt.date) -> str:
    """Câu phải đi kèm mọi báo cáo nhắc 8% lập trong THÁNG CUỐI của mức giảm. Rỗng khi `ngay` ngoài tháng đó."""
    het = _dt.date.fromisoformat(HIEU_LUC_DEN)
    if not het.replace(day=1) <= ngay <= het:
        return ""
    return (f"Mức 8% chỉ áp đến hết {_ngay_vn(het)}; tới ngày lập báo cáo ({_ngay_vn(ngay)}) chưa thấy văn bản gia hạn trong bảng tra của máy. "
            f"Hai việc nên bàn với kế toán: hàng giao trong tháng {het.month} thì lập hoá đơn đúng ngày giao; "
            f"và lập danh sách mã đang để 8% để sáng {_ngay_vn(het + _dt.timedelta(days=1))} xem lại thuế suất trước hoá đơn đầu tiên.")


def kiem_hieu_luc_giam_thue(ngay_hoa_don: Optional[str], co_dong_giam: bool) -> tuple[Optional[str], list[str]]:
    """
    Mức 8% chỉ áp cho hoá đơn LẬP trong [HIEU_LUC_TU, HIEU_LUC_DEN]. Trả `(lỗi, cảnh báo)`.

    - Có dòng tính 8% mà ngày lập SAU `HIEU_LUC_DEN`: vẫn là LỖI, vì `/tools/vat` dựa vào đó để từ chối tính (422) thay vì trả một con số trông
      hợp lệ (R1). Nhưng câu chữ không kết luận hoá đơn sai: hàm chỉ thấy ngày lập, không thấy đây là bán hàng mới hay hoá đơn điều chỉnh, thay thế,
      trả lại hàng bán trước hạn. Đợt giảm thuế trước từng có hướng dẫn giữ 8% cho một số ca như vậy; đợt này chưa thấy hướng dẫn riêng.
    - TRƯỚC `HIEU_LUC_TU`: chỉ cảnh báo, vì các nghị quyết trước cũng từng cho 8%.
    - Có dòng 8% mà KHÔNG có ngày: cảnh báo (không kiểm được hiệu lực), không đoán.
    - Ngày sai khuôn (chỉ nhận `YYYY-MM-DD`, như ngày trong Google Sheet, quyết định 12/11/2026): lỗi.
    Không dòng nào tính 8% thì không có gì để kiểm về hiệu lực của mức giảm.

    Căn cứ chưa kiểm bản chính thức (chờ kế toán, `HIEU_LUC_*` là cách đọc của nhóm nghiên cứu); đổi hạn thì đổi hai hằng trên, một chỗ (R4).
    """
    if ngay_hoa_don is None:
        return None, (["Chưa có ngày lập hoá đơn: không kiểm được hiệu lực của mức thuế 8%."] if co_dong_giam else [])
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ngay_hoa_don):
        return "invoice_date phải dạng YYYY-MM-DD", []
    try:
        ngay = _dt.date.fromisoformat(ngay_hoa_don)
    except ValueError:
        return f"invoice_date không phải ngày hợp lệ: {ngay_hoa_don}", []
    if co_dong_giam and not bang_tra_con_hieu_luc(ngay):
        return (f"Hoá đơn lập ngày {_ngay_vn(ngay)} mà ghi 8%: cần kế toán xem. Theo {CAN_CU_CHUNG}, mức 8% áp đến hết {_ngay_vn(HIEU_LUC_DEN)}, "
                "và bảng tra của máy chưa có văn bản gia hạn. Nếu là bán hàng mới thì tính mức 10%. Nếu là hoá đơn điều chỉnh, thay thế "
                "hoặc trả lại hàng bán trong thời gian được giảm thì có trường hợp vẫn giữ 8%."), []
    if co_dong_giam and ngay_hoa_don < HIEU_LUC_TU:
        # CHỈ CẢNH BÁO, không từ chối: căn cứ của công cụ này (NQ 204/2025) chỉ bắt đầu từ HIEU_LUC_TU, nhưng các nghị quyết trước đó cũng từng cho 8%
        # (theo hiểu biết của agent, chưa kiểm bản chính: kỳ 01 đến 06/2025 theo NQ 174/2024). Từ chối ở đây sẽ chặn oan hoá đơn kỳ cũ hợp lệ.
        return None, [f"Hoá đơn lập ngày {_ngay_vn(ngay)}, trước {_ngay_vn(HIEU_LUC_TU)}: "
                      "mức 8% có thể thuộc nghị quyết trước đó (chưa kiểm); cần kế toán xác nhận."]
    return None, []


DUOC_GIAM = "được giảm 8%"
KHONG_GIAM = "không được giảm, giữ 10%"
CHUA_XAC_DINH = "chưa xác định"

# Giá trị MISA ghi ở cột 'Giảm 2% thuế suất thuế GTGT' khi chưa ai gắn cờ.
_CHUA_GAN_CO = {"chua xac dinh", "", "khong xac dinh"}
# Cờ đọc chắc được là "đang để diện giảm". Chưa có đủ danh sách giá trị của MISA, nên giá trị lạ thì không đoán theo chiều nào.
_CO_DUOC_GIAM = {"duoc giam", "co giam", "duoc giam 2%", "duoc giam thue"}


@dataclass
class SanPham:
    """Một dòng của DANH SÁCH HÀNG HOÁ, DỊCH VỤ."""
    code: str
    name: str = ""
    vat_flag: str = ""          # cột 'Giảm 2% thuế suất thuế GTGT' của MISA
    group: str = ""             # 'HH' / 'DV' / rỗng
    unit: str = ""
    qty: Optional[float] = None
    value: Optional[float] = None

    def label(self) -> str:
        return f"{self.code} {self.name}".strip()

    def chua_gan_co(self) -> bool:
        return bo_dau(self.vat_flag) in _CHUA_GAN_CO

    def dang_de_duoc_giam(self) -> bool:
        return bo_dau(self.vat_flag) in _CO_DUOC_GIAM


@dataclass
class KetLuanThue:
    ket_luan: str = CHUA_XAC_DINH
    can_cu: str = ""
    tu_khoa: str = ""

    @property
    def chac_chan(self) -> bool:
        return self.ket_luan != CHUA_XAC_DINH


# ---------------------------------------------------------------------------
# Bảng tra. Thứ tự GIỮA các danh sách quan trọng: `_CAN_XAC_NHAN` trước, rồi
# loại trừ, phụ tùng, cuối cùng mới tới được giảm.
# ---------------------------------------------------------------------------

# 'Cố vấn tài chính', 'tư vấn tài liệu' bỏ dấu cũng có 'van tai': chữ đứng SAU mới phân biệt được, vì 'đầu tư vận tải' là vận tải thật.
_CHU_VAN_TAI = r"van tai(?! (?:lieu|chinh(?! (?:ngach|tuyen)))\b)"
_VAN_TAI = rf"\b(van chuyen|{_CHU_VAN_TAI}|logistics|duong (bien|bo|sat|hang khong)|cuoc (tau|bien|xe|hang khong|may bay))\b"

# Tên MỞ ĐẦU bằng dịch vụ vận tải, bốc xếp, lưu kho: thuế suất theo dịch vụ, không theo loại hàng được chở. Bảo hiểm và cước viễn thông đứng ngoài.
_DICH_VU_VAN_TAI = re.compile(
    r"^(?!.*(?<!\bmu )(?<!\bnon )\bbao hiem\b)(?:"
    r"(?:(?:dich vu|cuoc|phi|chi phi|phu phi|tien|thue xe) )*(?:van chuyen|van tai|boc xep|boc do|luu kho|nang ha|logistics)\b|"
    r"(?:(?:dich vu|phi) )?cuoc (?!.*\b(?:vien thong|dien thoai|internet|thue bao|[345]g)\b)"
    r"(?:tau|xe|cho|bien(?! so\b)|hang khong|may bay|duong (?:bien|bo|sat|thuy|hang khong))\b)")
# Tên gộp vận chuyển với một món khác ('Phí vận chuyển và tiền thép tấm'): phần kia có thể giữ 10%, nên không kết luận thay cho cả dòng.
_GOP_MON_KHAC = re.compile(r"[+,;/&]|\b(?:va|kem|cung cap|ban|lap dat|gia cong|thi cong|cho thue|tien)\b")
_CAN_CU_GOP_MON = ("Tên hàng gộp vận chuyển với món có thể phải giữ mức 10%: nên tách thành từng dòng, "
                   "kế toán xác nhận thuế suất của phần còn lại")
_CAN_CU_VAN_TAI = "Dịch vụ vận tải, bốc xếp — thuộc nhóm đang chịu 10%, được giảm"
_CAN_CU_QUOC_TE = "Vận tải quốc tế phải xét riêng, có trường hợp áp mức 0%: kế toán xác nhận theo hợp đồng và chứng từ của từng chuyến"

# 'Quốc tế' trong tên công ty hay địa danh không nói gì về chuyến hàng, nên bỏ trước khi dò.
_TEN_RIENG_QUOC_TE = re.compile(
    r"\b(?:(?:cong ty|cty)(?: (?:tnhh|mtv|cp|co phan|tm|dv|thuong mai|dich vu|van tai|giao nhan|logistics|dau tu|va|&))*"
    r" (?:quoc te|xuat (?:nhap )?khau|nhap khau)|"
    r"(?:cang|san bay|nha ga|ga|cua khau)(?: (?:hang khong|container|bien))? quoc te)\b")
_CHUYEN_QUOC_TE = re.compile(r"\b(?:van chuyen|van tai|cuoc|logistics|duong bien|tau bien) quoc te\b")
# Tên nước trùng tên người, địa danh trong nước khi bỏ dấu ('Mỹ Tho', 'Đức Hoà', 'Nga Sơn') thì chỉ nhận khi đứng cuối tên hoặc trước dấu câu.
# Chỉ 'hàng nhập khẩu', 'hàng xuất khẩu' thì chưa phải chuyến quốc tế: chở hàng nhập khẩu từ cảng về kho là chuyến trong nước.
_NUOC = (r"(?:nuoc ngoai|han quoc|nhat ban|trung quoc|dai loan|hong kong|thai lan|campuchia|cam pu chia|lao(?! (?:cai|bao|dong))|"
         r"myanmar|singapore|malaysia|indonesia|philippines?|hoa ky|chau (?:au|my|phi))\b")
_DI_NUOC_NGOAI = re.compile(
    rf"(?:\b(?:di|sang|den|toi|tu|ve)|-) (?:nuoc )?(?:{_NUOC}|"
    r"(?:my|duc|nga|phap|anh|uc|nhat|han)(?= *(?:$|[^\w\s]|bang\b|qua\b|duong\b)))"
    rf"|\b(?:tau bien|duong bien|hang khong|may bay) {_NUOC}")

# Mỗi mục của ba danh sách dưới: (regex trên tên đã bỏ dấu, căn cứ).

# Tên chứa từ khoá của một nhóm nhưng món hàng thuộc nhóm khác, hoặc nhóm đó phải xét riêng. Chưa đối chiếu được mã ngành trong phụ lục
# nghị định, nên chỉ nói vì sao từ khoá đánh lừa và để kế toán kết luận.
_CAN_CU_DUNG_CHO_KIM_LOAI = (
    "Tên hàng có chữ chỉ kim loại nhưng có vẻ là hàng dùng cho kim loại (như dầu mỡ, hoá chất, sơn), không phải sản phẩm kim loại. "
    "Kế toán xác nhận theo mã ngành sản phẩm trước khi chọn thuế suất")
_CAN_XAC_NHAN: tuple[tuple[str, str], ...] = (
    (r"(^(dau(?! (noi|bit|cos|cot)\b)|mo|nhot|dung dich|hoa chat|phu gia|dung moi|nuoc (lam mat|rua|tay)|(binh|chai|lon) xit|xit|"
     r"chat (tay|rua|danh bong|chong)|son(?! (la|ha|tay)\b))|"
     r"\bdau (cat|chong (gi|ri|set)|can|dap|mai|gia cong|toi|rua|tay))\b.*"
     r"\b(kim loai|sat thep|thep|inox|nhom thoi|ton (lanh|mau)|gang duc)\b",
     _CAN_CU_DUNG_CHO_KIM_LOAI),
    # 'Kim loại' đứng SAU từ chỉ công dụng ('can hoá chất tẩy rửa kim loại'). Phụ tùng ('ống dẫn dầu kim loại') hoặc tên có chữ thép, inox đứng
    # trước thì món hàng vẫn có thể làm bằng kim loại, để nhóm loại trừ xét.
    (r"^(?!(?:bo |cai |chiec |loi )*(?:ong|loc|nap|khay|pheu|voi|phot|dau noi|bon|thung|hop|tu|ke|khung|cua|gia|gian|bu long|oc|vit|ban|ghe|vo|be)\b)(?:(?!\b(?:thep|inox|sat|kim loai|ton)\b).)*"
     r"\b(dau|nhot|xit|son|chat tay|tay (rua|gi|ri|set)|nuoc rua|chong (gi|ri|set)|danh bong)\b.*\bkim loai\b",
     _CAN_CU_DUNG_CHO_KIM_LOAI),
    (r"\b(cho vay|tin dung|lai (tien )?vay)\b",
     "Cho vay, cấp tín dụng là nhóm không chịu thuế GTGT, khác với nhóm giữ mức 10%. Phí đi kèm có thể khác: kế toán xác nhận"),
    (r"^mo bo\b.*\b(chiu nhiet|chiu nuoc|boi tron|cong nghiep|da dung|lith?ium|nlgi|ep ?\d*|so \d)\b",
     "Tên có dấu hiệu là mỡ bôi trơn (trong nghề quen gọi là 'mỡ bò'), không phải mỡ động vật. Nếu đúng thì cùng nhóm dầu mỡ bôi trơn, "
     "có thể thuộc diện được giảm: kế toán xác nhận"),
    (r"^mo bo\b",
     "'Mỡ bò' có thể là mỡ bôi trơn (tên quen gọi trong nghề) hoặc mỡ động vật: xem mặt hàng thật rồi kế toán xác nhận"),
)

_LOAI_TRU: tuple[tuple[str, str], ...] = (
    (r"\b(sat thep|thep|inox|nhom thoi|kim loai|ton (lanh|mau)|phoi thep|gang duc)\b",
     "Sản phẩm kim loại — không thuộc diện giảm"),
    (r"\b(quang(?! cao\b)|da xay dung|cat xay dung|soi xay dung|khai khoang)\b",
     "Sản phẩm khai khoáng (trừ than) — không thuộc diện giảm"),
    (r"\b(ruou|bia|thuoc la|xi ga|bai la|vang ma|hang ma)\b",
     "Hàng chịu thuế tiêu thụ đặc biệt — không thuộc diện giảm"),
    (r"\b(vien thong|cuoc dien thoai|internet|3g|4g|5g)\b",
     "Dịch vụ viễn thông — không thuộc diện giảm"),
    # 'Mũ bảo hiểm', 'nón bảo hiểm' là hàng hoá, không phải dịch vụ bảo hiểm.
    (r"\b((?<!\bmu )(?<!\bnon )bao hiem|chung khoan|ngan hang)\b",
     "Tài chính, ngân hàng, chứng khoán, bảo hiểm — không thuộc diện giảm"),
    (r"\b(bat dong san|cho thue van_? phong|chuyen nhuong quyen su dung dat)\b",
     "Kinh doanh bất động sản — không thuộc diện giảm"),
)

_DUOC_GIAM: tuple[tuple[str, str], ...] = (
    (r"\bdau (phanh|thang)\b",
     "Dầu phanh — có thể xếp vào sản phẩm hoá chất chứ không phải dầu mỡ bôi trơn, cả hai nhóm đều đã ra khỏi danh mục "
     "loại trừ. Kế toán xác nhận mã ngành sản phẩm"),
    (r"\b(dau (nhot|nhon|boi tron|dong co|truyen dong|thuy luc|cau|hop so|"
     r"banh rang|cong nghiep|cat got|tro luc|chong gi|chong ri|ranh truot|may nen|"
     r"tuan hoan|bien the|lam mat|nhiet|gia nhiet|may khau|xich)|mo boi tron|"
     r"dau mo boi tron|nhot)\b",
     "Dầu mỡ bôi trơn — Nghị định 174/2025 đã bỏ 'sản phẩm dầu mỏ tinh chế' khỏi "
     "danh mục loại trừ"),
    # Tên chỉ có 'Dầu <hãng/mã>' — Dầu Caltex Rando HD 46, Dầu TL AW68, Dầu
    # Mobilgear 600 XP. Loại trừ tường minh dầu thực phẩm và dầu mỹ phẩm để quy
    # tắc này không đi lạc sang danh mục của ngành khác.
    # `\b` sau nhóm loại trừ là bắt buộc: thiếu nó thì 'ca' khớp vào 'Caltex' và
    # toàn bộ dòng hàng Caltex bị đẩy sang diện phải hỏi người.
    (r"^dau\b(?!\s+(?:an|ca|dua|oliu|me|lac|hao|giam|goi|tam|xa|thuc vat|com|phong)\b)",
     "Sản phẩm dầu mỏ tinh chế — thuộc diện được giảm từ 01/7/2025 "
     "(Nghị định 174/2025 bỏ khỏi danh mục loại trừ)"),
    (r"^mo\b(?!\s+(?:heo|lon|ga|ca|dong vat|thuc pham)\b)",
     "Mỡ bôi trơn — thuộc nhóm dầu mỡ bôi trơn được giảm từ 01/7/2025"),
    # 'mỏ' gõ có dấu được `_bo_dau_giu_dau_mo` đánh dấu thành 'mo_'.
    (r"\b(xang|nhien lieu dau|dau diesel|dau do|khi dau mo_?|gas cong nghiep)\b",
     "Xăng và sản phẩm dầu mỏ tinh chế — thuộc diện được giảm từ 01/7/2025"),
    (r"\b(than (cam|da|to ong|cui)|than$)\b",
     "Than — thuộc diện được giảm"),
    (rf"\b(cuoc van chuyen|van chuyen|{_CHU_VAN_TAI}|boc xep|luu kho|logistics)\b", _CAN_CU_VAN_TAI),
    (r"\b(dung dich (lam mat|lam sach|ve sinh|tay rua)|nuoc lam mat|dung moi|"
     r"hoa chat|phu gia|nuoc rua)\b",
     "Sản phẩm hoá chất — Nghị định 174/2025 đã bỏ khỏi danh mục loại trừ"),
    (r"\b(quat dien|quat|ao (mua|khoac|phong|thun)|(mu|non) (vai|luoi|bao hiem)|gang tay|"
     r"tui (deo|xach|vai)|binh giu nhiet|ban ghe|bao tay|gie lau|thung nhua|"
     r"can nhua|xo (nhua|da)|phuy|luoi chong chuot)\b",
     "Hàng hoá thông thường đang chịu thuế suất 10% — thuộc diện được giảm"),
)

# Không phải hàng hoá dịch vụ bán ra — không có thuế suất để bàn.
_KHONG_PHAI_HANG_HOA = re.compile(r"^(chi phi|cp )|^(chiet khau|giam gia)\b")

# Phụ tùng, dụng cụ đi kèm dầu mỡ: tên có chữ "nhớt", "dầu" hay "xăng" nhưng KHÔNG phải dầu mỡ bôi trơn ("lọc nhớt", "phễu rót dầu nhớt", "ống dẫn dầu").
# Khớp theo danh từ ĐẦU tên (sau "bộ", "cái", "lõi"…). "đầu nối" bỏ dấu thành "dau noi", trùng chữ "dầu", nên phải nêu riêng.
# Thuế suất của chúng tuỳ vật liệu và mã ngành, bảng tra không kết luận.
_PHU_KIEN = re.compile(
    r"^(?:(?:bo|cai|chiec|cap|loi)\s+)*(?:loc|pheu|bom|may bom|sung bom|binh bom|ong|voi|khay|dong ho|cam bien|gioang|ron|phot|nap|"
    r"que tham|que do|dung cu|thiet bi|khan|ca dong|dau noi)\b")
_CAN_CU_PHU_KIEN = "Phụ tùng hoặc dụng cụ, không phải dầu mỡ: thuế suất tuỳ vật liệu và mã ngành sản phẩm, kế toán xác nhận"

# Điều hoà theo công suất: từ 01/01/2026 chỉ loại TRÊN 24.000 đến 90.000 BTU còn chịu thuế tiêu thụ đặc biệt; trước đó là mọi loại từ 90.000 BTU
# trở xuống. Khoảng này chịu thuế ở cả hai thời kỳ nên kết luận được mà không cần ngày lập hoá đơn.
_DIEU_HOA = re.compile(r"^(?:(?:bo|he thong|thiet bi|cuc|dan|may) )*(?:dieu hoa|may lanh)\b")
_BTU = re.compile(r"(?<![\d.,])(\d{1,3}(?:[., ]\d{3})+|\d{4,6})\s*btu")
_BTU_CHIU_TTDB = (24_000, 90_000)

_CAN_XAC_NHAN_C = tuple((re.compile(p), c) for p, c in _CAN_XAC_NHAN)
_LOAI_TRU_C = tuple((re.compile(p), c) for p, c in _LOAI_TRU)
_DUOC_GIAM_C = tuple((re.compile(p), c) for p, c in _DUOC_GIAM)


# Chữ chỉ được nhận khi gõ đúng dấu này, hoặc gõ không dấu.
_CHU_DAU_MO = {"dau": "dầu", "mo": "mỡ", "bia": "bia", "quang": "quặng", "van": "vận", "than": "than", "ma": "mã"}


def _bo_dau_giu_dau_mo(chuoi: str) -> str:
    """
    Bỏ dấu, nhưng chữ gõ CÓ dấu mà không phải 'dầu', 'mỡ' thì đánh dấu lại để luật dầu mỡ không nhận: 'Đầu kéo', 'Đậu nành', 'Mô-tơ', 'Mỏ lết'
    bỏ dấu đều trùng 'dau', 'mo'. 'Bìa', 'Quảng cáo', 'Cố vấn', 'Toàn thân', 'Mạ kẽm'
    cũng vậy với 'bia', 'quặng', 'vận', 'than', 'mã'. Tên gõ không dấu thì không phân biệt được, giữ nguyên.
    """
    def _mot_tu(m: re.Match[str]) -> str:
        tu, tron = m.group(0), bo_dau(m.group(0))
        return f"{tron}_" if tron in _CHU_DAU_MO and tu not in (tron, _CHU_DAU_MO[tron]) else tu

    return bo_dau(re.sub(r"\w+", _mot_tu, unicodedata.normalize("NFC", chuoi).lower()))


# Vỏ bao bì bằng kim loại ('phuy thép 200L') không nói gì về hàng bên trong. 'can' phải đi với tên kim loại gõ có dấu: gõ không dấu thì
# 'dau can thep' cũng có thể là dầu cán thép.
_DAU_MO_HOA_CHAT_DUNG_DAU = re.compile(r"^(?:dau|mo|nhot|dung dich|hoa chat|phu gia|dung moi|nuoc|son)\b")
_VO_KIM_LOAI = re.compile(
    r"\b(?:(?:phuy|thùng|thung|xô|xo|lon)\s+(?:bằng\s+|bang\s+)?(?:thép|thep|sắt|sat|inox|tôn|ton|nhôm|nhom|kim loại|kim loai)|"
    r"can\s+(?:bằng\s+)?(?:thép|sắt|tôn|nhôm|kim loại))\b")


def _bo_vo_bao_bi(ten: str) -> str:
    """Chỉ bỏ khi tên mở đầu bằng dầu mỡ, hoá chất: 'Thùng thép 200L', 'Nắp thùng inox' vẫn là sản phẩm kim loại."""
    if not _DAU_MO_HOA_CHAT_DUNG_DAU.search(_bo_dau_giu_dau_mo(ten)):
        return ten
    return _VO_KIM_LOAI.sub(" ", unicodedata.normalize("NFC", ten).lower())


def _la_van_tai_quoc_te(text: str, la_dich_vu: bool) -> bool:
    """Chỉ dùng để HỎI LẠI. 'Xuất khẩu' hay tên nước chỉ tính khi tên mở đầu bằng dịch vụ: 'thùng đóng hàng xuất khẩu' là hàng hoá."""
    # Bảo hiểm cho chuyến hàng quốc tế vẫn là bảo hiểm, để nhóm loại trừ xét.
    if re.search(r"\bbao hiem\b", text) or not re.search(_VAN_TAI, text) and not (la_dich_vu and "cuoc " in text):
        return False
    text = _TEN_RIENG_QUOC_TE.sub(" ", text)
    if _CHUYEN_QUOC_TE.search(text):
        return True
    if re.search(r"\bnoi dia\b", text):
        return False
    return "quoc te" in text or (la_dich_vu and _DI_NUOC_NGOAI.search(text) is not None)


def _xet_dieu_hoa(text: str) -> Optional[KetLuanThue]:
    if not (m := _DIEU_HOA.search(text)):
        return None
    if not (cs := _BTU.search(text)):
        return KetLuanThue(CHUA_XAC_DINH, "Điều hoà phải xét theo công suất, mà tên hàng không ghi số BTU: kế toán xác nhận", m.group(0))
    duoi, tren = _BTU_CHIU_TTDB
    btu = int(re.sub(r"\D", "", cs.group(1)))
    khoang = "trên 24.000 đến 90.000 BTU"
    if duoi < btu <= tren:
        return KetLuanThue(KHONG_GIAM, f"Điều hoà {khoang} chịu thuế tiêu thụ đặc biệt — không thuộc diện giảm ({CAN_CU_CHUNG})", cs.group(0))
    return KetLuanThue(CHUA_XAC_DINH, f"Từ 01/01/2026 chỉ điều hoà {khoang} chịu thuế tiêu thụ đặc biệt, máy này nằm ngoài khoảng đó nên có thể "
                       "thuộc diện được giảm. Hoá đơn lập trước ngày đó theo ngưỡng cũ: kế toán xác nhận", cs.group(0))


def phan_loai_thue_suat(ten: str, nhom: str = "") -> KetLuanThue:
    """
    Tra một tên hàng ra kết luận thuế suất.

    Xét loại trừ trước: nhầm sang 10% thì phải điều chỉnh hoá đơn; nhầm sang 8%
    thì bị truy thu cộng tiền chậm nộp. Hai sai lầm không cùng giá.
    """
    ten = _bo_vo_bao_bi(ten)
    text = bo_dau(f"{ten} {nhom}")
    if not text.strip():
        return KetLuanThue()
    dich_vu = _DICH_VU_VAN_TAI.search(text)
    if _la_van_tai_quoc_te(bo_dau(ten), dich_vu is not None):
        return KetLuanThue(CHUA_XAC_DINH, _CAN_CU_QUOC_TE, "quốc tế")
    if dich_vu:
        if _GOP_MON_KHAC.search(text, dich_vu.end()):
            for rx, _ in _LOAI_TRU_C:
                if (m := rx.search(text, dich_vu.end())):
                    return KetLuanThue(CHUA_XAC_DINH, _CAN_CU_GOP_MON, m.group(0))
        return KetLuanThue(DUOC_GIAM, f"{_CAN_CU_VAN_TAI} ({CAN_CU_CHUNG})", dich_vu.group(0))
    ro_dau_mo = _bo_dau_giu_dau_mo(f"{ten} {nhom}")

    for rx, can_cu in _CAN_XAC_NHAN_C:
        if (m := rx.search(ro_dau_mo)):
            return KetLuanThue(CHUA_XAC_DINH, can_cu, m.group(0))
    if (kl := _xet_dieu_hoa(text)) is not None:
        return kl
    for rx, can_cu in _LOAI_TRU_C:
        if (m := rx.search(ro_dau_mo)):
            return KetLuanThue(KHONG_GIAM, f"{can_cu} ({CAN_CU_CHUNG})", m.group(0))
    if (m := _PHU_KIEN.search(text)):
        return KetLuanThue(CHUA_XAC_DINH, _CAN_CU_PHU_KIEN, m.group(0))
    # Danh từ chính đứng trước: 'Cước vận chuyển dầu nhớt' là dịch vụ vận tải, 'Phụ gia súc rửa nhớt' là hoá chất. Lấy luật khớp SỚM NHẤT trong tên.
    khop = [(m, can_cu) for rx, can_cu in _DUOC_GIAM_C if (m := rx.search(ro_dau_mo))]
    if khop:
        m, can_cu = min(khop, key=lambda x: x[0].start())
        return KetLuanThue(DUOC_GIAM, f"{can_cu} ({CAN_CU_CHUNG})", m.group(0))
    return KetLuanThue()


# ---------------------------------------------------------------------------
# Soi cả danh mục
# ---------------------------------------------------------------------------

_CHI_DOC_COT_CO = "Máy chỉ đọc cột cờ, chưa đọc cột thuế suất của danh mục, nên chưa biết hoá đơn đang lấy mức nào."


_TOI_DA_MA_MOI_CAN_CU = 20


def _can_cu_tung_ma(ds: list[tuple[SanPham, str]]) -> list[str]:
    """
    Mỗi mã đứng cạnh căn cứ của CHÍNH nó, các mã chung một căn cứ thì viết chung một dòng: 'A, B: <căn cứ>'.

    Trả chuỗi chứ không trả dict lồng: `evidence` được in thẳng cho người đọc, ở báo cáo và ở màn hình Body.
    """
    nhom: dict[str, list[str]] = {}
    for p, can_cu in ds:
        nhom.setdefault(can_cu.removesuffix(f" ({CAN_CU_CHUNG})"), []).append(p.code)
    ra = []
    for can_cu, ma in nhom.items():
        du = len(ma) - _TOI_DA_MA_MOI_CAN_CU
        ra.append(", ".join(ma[:_TOI_DA_MA_MOI_CAN_CU]) + (f" và {du} mã khác" if du > 0 else "") + f": {can_cu}")
    return ra


def audit_vat_catalog(san_pham: list[SanPham], ngay: _dt.date) -> dict[str, Any]:
    """
    Đối chiếu cờ thuế trong MISA với bảng tra.

    Ba loại phát hiện, không loại nào tự kết luận thay kế toán. Bộ soát chỉ đọc tên hàng và cột cờ, KHÔNG đọc cột thuế suất và không thấy hoá đơn nào,
    nên cả ba là câu hỏi, không cái nào ở mức cao:

    * cả danh mục chưa ai gắn cờ  — một phát hiện chung, vì báo riêng từng mã
      trên một danh mục dài thì không ai đọc
    * mã chưa gắn cờ mà tra được  — kèm đề xuất và căn cứ
    * mã tra không ra             — nói thẳng là cần người xác nhận

    Mã đã gắn cờ thì chỉ hỏi ở một chiều: cờ đọc chắc là "được giảm" mà tên có dấu hiệu thuộc nhóm giữ 10%.

    `ngay` = ngày soát, BẮT BUỘC: quên truyền thì không có cách nào biết bảng tra còn đúng không. Sau `HIEU_LUC_DEN` bảng tra
    không còn đúng với bất kỳ mã nào, nên không đề xuất 8% hay 10%. Trong tháng cuối, câu nhắc hết hạn đi kèm MỘT phát hiện (không lặp) và `lưu_ý`.
    """
    fs: list[dict[str, Any]] = []
    bo_qua = [p for p in san_pham if _KHONG_PHAI_HANG_HOA.match(bo_dau(p.name))]
    san_pham = [p for p in san_pham if p not in bo_qua]
    chua_co = [p for p in san_pham if p.chua_gan_co()]
    if not bang_tra_con_hieu_luc(ngay):
        return _het_hieu_luc(len(san_pham), len(chua_co), ngay)
    dem = {DUOC_GIAM: 0, KHONG_GIAM: 0, CHUA_XAC_DINH: 0}
    can_nguoi: list[tuple[SanPham, str]] = []
    de_xuat_8: list[tuple[SanPham, str]] = []
    nhac = loi_nhac_sap_het_han(ngay)

    for p in san_pham:
        kl = phan_loai_thue_suat(p.name, p.group)
        dem[kl.ket_luan] += 1
        if not p.chua_gan_co():
            if kl.ket_luan == KHONG_GIAM and p.dang_de_duoc_giam():
                fs.append(finding(
                    "vat_rate_review", "trung bình",
                    "Mã đang để diện giảm mà tên có dấu hiệu không thuộc diện giảm",
                    {"tên_hàng": p.name, "cờ_trong_misa": p.vat_flag, "từ_khoá_khớp": kl.tu_khoa, "căn_cứ": kl.can_cu},
                    "Cờ trong danh mục và tên hàng đang nói hai điều khác nhau; máy chưa xem hoá đơn nào. Có thể từ khoá trong tên đánh lừa máy, "
                    "có thể cờ được đặt chung cho cả nhóm hàng, cũng có thể công ty chưa báo rõ loại hàng cho kế toán. Hỏi kế toán: mã này được "
                    "xếp diện giảm theo mã ngành nào, và hoá đơn bán ra đang ghi mấy phần trăm?",
                    code=p.code, product=p.label(),
                ))
            continue
        if kl.ket_luan == DUOC_GIAM:
            de_xuat_8.append((p, kl.can_cu))
        elif kl.ket_luan == CHUA_XAC_DINH:
            can_nguoi.append((p, kl.can_cu))
        else:
            fs.append(finding(
                "vat_rate_review", "trung bình",
                "Mã chưa gắn cờ thuế và có dấu hiệu KHÔNG được giảm",
                {"tên_hàng": p.name, "cờ_trong_misa": p.vat_flag or None,
                 "từ_khoá_khớp": kl.tu_khoa, "căn_cứ": kl.can_cu},
                "Tên hàng có từ khoá của nhóm không được giảm; máy chưa xem hoá đơn nào. Hỏi kế toán: hoá đơn bán ra của mã này đang ghi "
                "mấy phần trăm? Nếu mã đúng là thuộc nhóm này mà hoá đơn đang ghi mức đã giảm thì có rủi ro bị truy thu.",
                code=p.code, product=p.label(),
            ))

    if chua_co and len(chua_co) == len(san_pham) and san_pham:
        fs.append(finding(
            "vat_flag_unset_all", "trung bình",
            f"Cả {len(san_pham)} mã đều chưa gắn cờ giảm thuế ('Chưa xác định' hoặc để trống)",
            {"số_mã": len(san_pham),
             "hiệu_lực_giảm_thuế": f"{_ngay_vn(HIEU_LUC_TU)} → {_ngay_vn(HIEU_LUC_DEN)}",
             "căn_cứ": CAN_CU_CHUNG,
             "tra_được_là_8%": len(de_xuat_8),
             "tra_được_là_10%": dem[KHONG_GIAM],
             "cần_người_xác_nhận": len(can_nguoi)},
            " ".join(x for x in (
                _CHI_DOC_COT_CO,
                "Có thể danh mục lập từ trước khi có mức giảm, có thể thuế suất đang đặt ở cột khác hoặc chọn trên từng hoá đơn, "
                "cũng có thể công ty tạo mã mới mà chưa báo kế toán. Hỏi kế toán: thuế suất trên hoá đơn lấy từ danh mục hay chọn tay?",
                "" if de_xuat_8 else nhac) if x),
        ))
    elif chua_co:
        fs.append(finding(
            "vat_flag_unset", "trung bình",
            f"{len(chua_co)}/{len(san_pham)} mã chưa gắn cờ thuế suất",
            {"các_mã": [p.code for p in chua_co[:20]], "tổng": len(chua_co)},
            " ".join(x for x in (
                _CHI_DOC_COT_CO,
                "Hỏi kế toán: các mã này là mã mới tạo mà công ty chưa báo, là mã sót lại, hay thuế suất đang đặt ở chỗ khác?",
                "" if de_xuat_8 else nhac) if x),
        ))

    if de_xuat_8:
        fs.append(finding(
            "vat_reduction_missed", "trung bình",
            f"{len(de_xuat_8)} mã có thể thuộc diện giảm còn 8% mà chưa gắn cờ",
            {"số_mã": len(de_xuat_8),
             "ví_dụ": [p.label()[:60] for p, _ in de_xuat_8[:8]],
             "hiệu_lực": f"{_ngay_vn(HIEU_LUC_TU)} → {_ngay_vn(HIEU_LUC_DEN)}",
             "căn_cứ": CAN_CU_CHUNG,
             "căn_cứ_từng_mã": _can_cu_tung_ma(de_xuat_8)},
            " ".join(x for x in (
                f"Mức này áp cho hoá đơn lập từ {_ngay_vn(HIEU_LUC_TU)} đến hết {_ngay_vn(HIEU_LUC_DEN)}. Căn cứ của từng mã ghi riêng ở phần số liệu. "
                "Máy chỉ đọc tên hàng và cờ trong danh mục, chưa xem hoá đơn nào. Hỏi kế toán: hoá đơn bán ra của các mã này đang ghi mấy phần trăm? "
                "Nếu đã ghi 10% thì hai bên xử lý theo quy định về hoá đơn.",
                nhac) if x),
        ))

    if can_nguoi:
        co_ly_do = [x for x in can_nguoi if x[1]]
        fs.append(finding(
            "vat_needs_human", "trung bình",
            f"{len(can_nguoi)} mã bảng tra không kết luận được",
            {"số_mã": len(can_nguoi), "các_mã": [p.code for p, _ in can_nguoi[:20]],
             "ví_dụ_tên": [p.name[:50] for p, _ in can_nguoi[:8]],
             **({"lý_do_từng_mã": _can_cu_tung_ma(co_ly_do)} if co_ly_do else {})},
            ("Mã nào máy nhận ra dấu hiệu thì lý do ghi riêng ở phần số liệu. " if co_ly_do else "")
            + ("Các mã còn lại có tên không khớp quy tắc nào. " if len(co_ly_do) < len(can_nguoi) else "")
            + "Nhờ kế toán tra theo mã ngành sản phẩm rồi gắn cờ, đừng suy từ mã hàng gần giống.",
        ))

    return {
        "findings": sap_xep(fs),
        "summary": {
            "số_mã": len(san_pham),
            "chưa_gắn_cờ": len(chua_co),
            "tra_ra_8%": dem[DUOC_GIAM],
            "tra_ra_10%": dem[KHONG_GIAM],
            "không_tra_được": dem[CHUA_XAC_DINH],
            "hiệu_lực_từ": HIEU_LUC_TU,
            "hiệu_lực_đến": HIEU_LUC_DEN,
            "căn_cứ": CAN_CU_CHUNG,
            "lưu_ý": "Kết luận của bảng tra là ĐỀ XUẤT. Người chịu trách nhiệm "
                     "về thuế suất trên hoá đơn vẫn là kế toán của doanh nghiệp."
                     + (f" {nhac}" if nhac else ""),
        },
    }


def _het_hieu_luc(so_ma: int, chua_gan_co: int, ngay: _dt.date) -> dict[str, Any]:
    """Cùng hình dạng với kết quả soát (Body đòi đủ khoá); mọi mã nằm ở "không tra được" vì không còn bảng nào để tra."""
    return {
        "findings": [finding(
            "vat_table_expired", "cao",
            "Bảng tra thuế suất đã hết hiệu lực, chưa đối chiếu được mã nào",
            {"bảng_tra_đến": _ngay_vn(HIEU_LUC_DEN), "ngày_soát": _ngay_vn(ngay), "số_mã": so_ma, "căn_cứ": CAN_CU_CHUNG},
            f"Mức giảm theo {CAN_CU_CHUNG} áp đến hết {_ngay_vn(HIEU_LUC_DEN)}, và bảng tra của máy chưa có văn bản gia hạn. Hỏi kế toán: đã có văn bản "
            "mới chưa, và các mã đang để 8% đã xem lại thuế suất chưa? Hoá đơn điều chỉnh, thay thế hoặc trả lại hàng bán trong thời gian được giảm "
            "có trường hợp vẫn giữ 8%. Bảng tra phải cập nhật rồi mới soát lại được.",
        )],
        "summary": {
            "số_mã": so_ma,
            "chưa_gắn_cờ": chua_gan_co,
            "tra_ra_8%": 0,
            "tra_ra_10%": 0,
            "không_tra_được": so_ma,
            "hiệu_lực_từ": HIEU_LUC_TU,
            "hiệu_lực_đến": HIEU_LUC_DEN,
            "căn_cứ": CAN_CU_CHUNG,
            "lưu_ý": "Bảng tra đã hết hiệu lực: không dùng kết quả này để chọn thuế suất.",
        },
    }


# ---------------------------------------------------------------------------
# Nhập từ file MISA
# ---------------------------------------------------------------------------

_COT = (
    ("code", ("ma",)),
    ("name", ("ten",)),
    ("vat_flag", ("giam 2% thue suat thue gtgt", "giam 2% thue gtgt", "giam thue gtgt")),
    ("group", ("nhom vthh", "nhom vat tu hang hoa", "nhom")),
    ("unit", ("don vi tinh chinh", "don vi tinh", "dvt")),
    ("qty", ("so luong ton", "so luong")),
    ("value", ("gia tri ton", "gia tri")),
)


@dataclass
class ProductParseResult:
    products: list[SanPham] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.products) and not self.checks.get("missing_columns")


def parse_product_table(rows: list[list[Any]]) -> ProductParseResult:
    res = ProductParseResult()
    i_hdr = next(
        (i for i, r in enumerate(rows[:30])
         if any(bo_dau(c) == "ma" for c in r) and any(bo_dau(c) == "ten" for c in r)),
        None,
    )
    if i_hdr is None:
        res.checks["missing_columns"] = ["code", "name"]
        res.warnings.append("Không tìm thấy dòng tiêu đề có cột 'Mã' và 'Tên'.")
        return res

    o = [bo_dau(c) for c in rows[i_hdr]]
    hdr: dict[str, int] = {}
    dung: set[int] = set()
    cap = [(t, bd) for t, bds in _COT for bd in bds]
    cap.sort(key=lambda x: -len(x[1]))          # bí danh dài trước, để 'mã' không nuốt 'mã số...'
    for truong, bd in cap:
        if truong in hdr:
            continue
        for i, text in enumerate(o):
            if i in dung or not text:
                continue
            if text == bd or text.startswith(bd + " "):
                hdr[truong] = i
                dung.add(i)
                break

    thieu = [t for t in ("code", "name") if t not in hdr]
    if thieu:
        res.checks["missing_columns"] = thieu
        res.warnings.append(f"Thiếu cột bắt buộc: {', '.join(thieu)}.")
        return res
    res.checks["columns"] = dict(hdr)
    if "vat_flag" not in hdr:
        res.warnings.append(
            "Không có cột 'Giảm 2% thuế suất thuế GTGT' — không đối chiếu được cờ thuế."
        )

    def o_(row: list[Any], truong: str) -> Any:
        i = hdr.get(truong)
        return row[i] if i is not None and i < len(row) else None

    for row in rows[i_hdr + 1:]:
        ma = o_(row, "code")
        ma = "" if ma is None else str(ma).strip()
        if not ma or bo_dau(ma) in {"tong", "tong cong"}:
            continue
        ten = o_(row, "name")
        if bo_dau(ten) in {"tong", "tong cong"}:
            continue
        res.products.append(SanPham(
            code=ma,
            name="" if ten is None else str(ten).strip(),
            vat_flag=str(o_(row, "vat_flag") or "").strip(),
            group=str(o_(row, "group") or "").strip(),
            unit=str(o_(row, "unit") or "").strip(),
            qty=parse_vn_number(o_(row, "qty")),
            value=parse_vn_number(o_(row, "value")),
        ))
    if not res.products:
        res.warnings.append("Không đọc được dòng hàng hoá nào.")
    return res


def _rows(source: Any, sheet: Optional[str]) -> list[list[Any]]:
    """Logic mở file ở `doc_xlsx` (một chỗ, R4)."""
    # Trần dòng (#210): trước đây không có, tệp 200.000 dòng được đọc và phân tích hết (khoảng 10 giây CPU mỗi lượt).
    return doc_dong_xlsx(source, sheet, max_rows=TRAN_DONG_BANG_DANH_MUC)


def load_products_xlsx(path: str, sheet: Optional[str] = None) -> ProductParseResult:
    return parse_product_table(_rows(path, sheet))


def load_products_xlsx_bytes(data: bytes, sheet: Optional[str] = None) -> ProductParseResult:
    return parse_product_table(_rows(BytesIO(data), sheet))
