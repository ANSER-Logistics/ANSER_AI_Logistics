"""
src/core/hoa_don_pdf.py — đọc hoá đơn điện tử từ tệp PDF CÓ SẴN CHỮ, trả cùng bộ khoá như `doc_hoa_don_xml`. Không mô hình nào đọc hay tính (R1).

Nguyên tắc: mỗi trường hoặc đúng, hoặc để trống. Số mơ hồ, dòng lệch cột, hai mã số thuế trong một bên: để None hoặc "" và ghi vào
`so_khong_doc_duoc` (thành phát hiện mức cao) hay bỏ trống. Không đoán cột, không điền 0.

CHƯA đối chiếu với bố cục PDF của khách pilot: mọi bố cục đã thử đều là hư cấu (`tests/fixtures/hoa_don_pdf/`).

Dùng phần dựng layout NỘI BỘ của pypdf (`_layout_mode`), vì API công khai không cho toạ độ dọc; thiếu nó thì tên hàng xuống dòng có thể
bị ghép sang dòng bên cạnh. Nâng pypdf mà hỏng thì test đỏ.

PDF không phải tệp gốc của hoá đơn: không kiểm được chữ ký số, nên `co_chu_ky_nguoi_ban` luôn là False và
`kiem_so_hoc(nguon="pdf")` nói rõ "không kiểm được chữ ký từ PDF". PDF scan, PDF có mật khẩu, nhiều hoá đơn trong một tệp và quá số trang bị từ chối.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata
from decimal import Decimal
from io import BytesIO
from typing import Any, NamedTuple, Optional

from src.core.hoa_don_dien_tu import HANG_HOA, KHUYEN_MAI, TOI_DA_DONG

logger = logging.getLogger("projecta.hoa_don_pdf")

TOI_DA_TRANG = 20
TOI_DA_CHU_MOI_TRANG = 100_000      # trang có toạ độ chữ bất thường làm chế độ layout sinh chuỗi khổng lồ: từ chối thay vì đọc
TOI_DA_CHU_MOI_DONG = 1_000           # nhiều mẫu regex chạy theo dòng chậm theo bình phương độ dài, mà `re` giữ GIL: chặn trước
TOI_DA_CHU = 300_000                  # cả tệp
TOI_DA_CHU_O_TIEU_DE = 100            # ô tiêu đề bảng thật vài chục ký tự; dài hơn thì không nhận diện cột
TOI_DA_NOI_DUNG_TRANG = 1_000_000  # byte lệnh vẽ sau giải nén; dựng chữ tốn CPU và RAM theo số này, nên chặn TRƯỚC khi dựng
TOI_DA_NOI_DUNG = 2_000_000        # cả tệp (tệp hư cấu lớn nhất trong bộ test: 15 KB một trang)
_CHU_TOI_THIEU = 50                 # trung bình ký tự mỗi trang, dưới mức này là PDF scan
_XIN_XML = "Hãy tải tệp XML gốc của hoá đơn (từ phần mềm hoá đơn hoặc cổng thuế)."


class OChu(NamedTuple):
    """Một ô chữ trên một dòng: vị trí ký tự đầu, vị trí sau ký tự cuối, nội dung, nội dung bỏ dấu viết thường."""
    dau: int
    cuoi: int
    chu: str
    bd: str

    @property
    def giua(self) -> float:
        return (self.dau + self.cuoi) / 2


class Dong(NamedTuple):
    trang: int
    chu: str
    bd: str
    o: list[OChu]
    y: float        # toạ độ dọc trên trang, để biết dòng tên xuống hàng thuộc về dòng hàng nào
    cao: float      # chiều cao chữ


def _bo_dau(s: str) -> str:
    """Bỏ dấu, viết thường, GIỮ NGUYÊN độ dài (mỗi ký tự ra đúng một ký tự) để vị trí khớp với chuỗi gốc."""
    ra = []
    for c in s:
        goc = unicodedata.normalize("NFD", c)[0]
        ra.append("d" if goc in "đĐ" else goc.lower()[:1] or goc)
    return "".join(ra)


def _o(chu: str) -> list[OChu]:
    """Cắt một dòng layout thành các ô, ngăn nhau bởi từ hai dấu cách."""
    return [OChu(m.start(), m.end(), m.group(0), _bo_dau(m.group(0))) for m in re.finditer(r"\S+(?: \S+)*", chu)]


# ---------------------------------------------------------------------------
# Mở tệp
# ---------------------------------------------------------------------------
def _dong_co_toa_do(trang: Any) -> list[tuple[str, float, float]]:
    """(dòng chữ kiểu layout, toạ độ dọc, chiều cao chữ) từ trên xuống. Cùng phép dựng với `extract_text(extraction_mode="layout")`."""
    from pypdf._page import _create_fonts, _get_font_resources, _get_page_resources
    from pypdf._text_extraction import _layout_mode
    from pypdf.generic import ArrayObject, ContentStream, StreamObject

    noi_dung = trang.get("/Contents")
    noi_dung = None if noi_dung is None else noi_dung.get_object()
    if not isinstance(noi_dung, (ArrayObject, StreamObject)):
        return []
    phong = _create_fonts(_get_font_resources(_get_page_resources(trang)))
    nhom_chu = _layout_mode.text_show_operations(iter(ContentStream(noi_dung, trang.pdf, "bytes").operations), phong, True, None)
    if not nhom_chu:
        return []
    rong = _layout_mode.fixed_char_width(nhom_chu, 1.25)
    ra = []
    for y, nhom in _layout_mode.y_coordinate_groups(nhom_chu, None).items():
        chu = _layout_mode.fixed_width_page({y: nhom}, rong, False, 1.0)
        if chu.strip():
            ra.append((chu, float(y), float(nhom[0]["font_height"])))
    return ra


def _co_noi_dung(trang: Any, tran: int) -> int:
    """Số byte lệnh vẽ của một trang sau giải nén. Vượt `tran` thì dừng ngay, không giải nén các luồng còn lại (tệp vài KB nở ra hàng GB)."""
    from pypdf.generic import ArrayObject

    noi_dung = trang.get("/Contents")
    if noi_dung is None:
        return 0
    noi_dung = noi_dung.get_object()
    cac = noi_dung if isinstance(noi_dung, ArrayObject) else [noi_dung]
    tong = 0
    for c in cac:
        tong += len(c.get_object().get_data())
        if tong > tran:
            break
    return tong


def _doc_trang(du: bytes) -> list[list[Dong]]:
    """Mỗi trang là danh sách dòng. Ném `ValueError` (kèm việc cần làm) với tệp không đọc được."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(BytesIO(du))
        if reader.is_encrypted:
            try:
                mo = bool(reader.decrypt(""))
            except Exception as exc:        # noqa: BLE001 — AES cần gói mã hoá có thể không cài; coi như không mở được
                logger.warning("Không giải mã được PDF", extra={"loi": type(exc).__name__})
                mo = False
            if not mo:
                raise ValueError(f"PDF có mật khẩu hoặc mã hoá không mở được. Xuất lại bản không mật khẩu. {_XIN_XML}")
        so_trang = len(reader.pages)
        if so_trang == 0:
            raise ValueError("PDF không có trang nào.")
        if so_trang > TOI_DA_TRANG:
            raise ValueError(f"PDF có {so_trang} trang, vượt trần {TOI_DA_TRANG}. Tải từng hoá đơn một. {_XIN_XML}")
        ve = 0
        for p in reader.pages:
            tran = min(TOI_DA_NOI_DUNG_TRANG, TOI_DA_NOI_DUNG - ve)
            co = _co_noi_dung(p, tran)
            if co > tran:
                raise ValueError(f"PDF có trang vẽ quá nặng, không đọc. {_XIN_XML}")
            ve += co
        trang: list[list[Dong]] = []
        tong = ky_tu = 0
        for so, p in enumerate(reader.pages):
            cac_dong = [(unicodedata.normalize("NFC", c).rstrip(), y, cao) for c, y, cao in _dong_co_toa_do(p)]
            dai = [len(c) for c, _, _ in cac_dong]
            ky_tu += sum(dai)
            if sum(dai) > TOI_DA_CHU_MOI_TRANG or max(dai, default=0) > TOI_DA_CHU_MOI_DONG or ky_tu > TOI_DA_CHU:
                raise ValueError(f"PDF có trang chứa quá nhiều ký tự, không đọc. {_XIN_XML}")
            co_chu = sum(len("".join(c.split())) for c, _, _ in cac_dong)
            if co_chu < 20 and len(p.images) > 0:
                raise ValueError(f"Trang {so + 1} chỉ có ảnh, không có lớp chữ (PDF scan). {_XIN_XML}")
            tong += co_chu
            trang.append([Dong(so, c, _bo_dau(c), _o(c), y, cao) for c, y, cao in cac_dong])
    except ValueError:
        raise
    except Exception as exc:        # noqa: BLE001 — pypdf ném nhiều loại lỗi với tệp hỏng; người dùng chỉ cần biết việc cần làm
        logger.warning("Không đọc được PDF", extra={"loi": type(exc).__name__})
        raise ValueError(f"Không mở được PDF ({type(exc).__name__}): tệp có thể hỏng. {_XIN_XML}") from exc
    if tong < _CHU_TOI_THIEU * len(trang):
        raise ValueError(f"PDF gần như không có chữ ({tong} ký tự trên {len(trang)} trang): có thể là PDF scan. {_XIN_XML}")
    return trang


# ---------------------------------------------------------------------------
# Số
# ---------------------------------------------------------------------------
_SO_VN = re.compile(r"-?(\d{1,3}(\.\d{3})+|\d+)(,\d{1,6})?", re.ASCII)
_MY = re.compile(r"(?<![\d.,])(\d{1,3}(,\d{3}){2,}|\d{1,3}(,\d{3})+\.\d+)(?![\d.,])", re.ASCII)
_VN_CHAC = re.compile(r"(?<![\d.,])(\d{1,3}(\.\d{3}){2,}|\d{1,3}(\.\d{3})+,\d+)(?![\d.,])", re.ASCII)


class _DocSoPdf:
    """Số kiểu Việt (chấm ngăn nghìn, phẩy thập phân). Mơ hồ thì None: tệp có dấu hiệu kiểu Mỹ thì không tin mọi số có dấu."""

    def __init__(self, toan_van: str) -> None:
        self.kieu_my = bool(_MY.search(toan_van))
        self.co_vn = bool(_VN_CHAC.search(toan_van))

    def __call__(self, chu: str) -> Optional[Decimal]:
        s = re.sub(r"\s*(đ|vnd|vnđ)\s*$", "", chu.strip(), flags=re.IGNORECASE).replace(" ", "")
        if not _SO_VN.fullmatch(s):
            return None
        if self.kieu_my and ("." in s or "," in s):
            return None
        if "," in s and "." not in s and len(s.split(",")[1]) == 3 and not self.co_vn:
            return None     # "305,000": nghìn kiểu Mỹ hay ba số lẻ kiểu Việt — không biết
        return Decimal(s.replace(".", "").replace(",", "."))


_GIA_TRI = re.compile(r"-?\d[\d.,]*( ?%)?( ?(d|vnd))?|-|kct|kkknt|khong chiu thue|khong ke khai", re.ASCII)


def _la_gia_tri(o: OChu) -> bool:
    return bool(_GIA_TRI.fullmatch(o.bd))


def _nhan_suat(chu: str) -> str:
    """Nhãn thuế suất theo cách XML ghi: "8%", "KCT", "KKKNT"."""
    bd = _bo_dau(chu).replace(" ", "")
    if bd in ("kct", "khongchiuthue"):
        return "KCT"
    if bd in ("kkknt", "khongkekhai", "khongkekhainopthue"):
        return "KKKNT"
    m = re.fullmatch(r"(\d{1,2}(?:[.,]\d{1,2})?)%", bd)
    return m.group(1).replace(",", ".") + "%" if m else ""


# ---------------------------------------------------------------------------
# Bảng hàng
# ---------------------------------------------------------------------------
_COT = (
    ("stt", r"^(stt|so tt|tt)\b"),
    ("ma", r"^ma\b"),
    ("don_gia", r"don gia|unit price"),
    ("so_luong", r"so luong|quantity|^sl\b"),
    ("ck_ty_le", r"(ty le|%).*(chiet khau|\bck\b)|(chiet khau|\bck\b).*%"),
    ("chiet_khau", r"chiet khau|discount|\bck\b"),
    ("sau_thue", r"sau thue|(?<!chua )co thue|(?<!chua )(?<!khong )gom thue"),
    ("tien_thue", r"tien thue|vat amount"),
    ("thue_suat", r"thue suat|vat rate|(thue|gtgt|vat)\b.*%|%.*\b(thue|gtgt|vat)|\bts\b|^\(?\s*%\s*\)?$"),
    ("thanh_tien", r"thanh tien|amount"),
    ("don_vi", r"don vi|dvt|^unit\b"),
    ("ten", r"\bten\b|hang hoa|description|dien giai"),
)
_COT_SO = ("so_luong", "don_gia", "ck_ty_le", "chiet_khau", "thanh_tien", "thue_suat", "tien_thue", "sau_thue")
_HET_BANG = re.compile(
    r"^(cong tien|cong:|cong thanh tien|tong cong|tong tien|tong so tien|tong thanh toan|thue suat|tien thue|chiet khau thuong mai|"
    r"so tien viet|nguoi mua hang|ky boi|bang tong hop|loai thue)")
_BO_QUA = re.compile(r"trang \d+\s*/\s*\d+|cong chuyen trang|mang sang|tiep theo trang|trang tiep theo|\(tiep theo\)|chuyen trang sau")
_KHUYEN_MAI = re.compile(r"khuyen mai|hang tang|khong thu tien")
_CO_NHOM_NGHIN = re.compile(r"\d{1,3}(\.\d{3})+")
# Nhãn của các dòng tổng, thuế, phí đứng dưới bảng. Dòng có tiền dưới cột của bảng mà KHÔNG mang nhãn nào ở đây thì coi là dòng hàng chưa đọc.
# Cố ý đòi cả cụm ("tien thue", không phải "thue"): bỏ dấu thì "Thuê kho" thành "thue kho".
_DONG_TONG = re.compile(
    r"\s*(cong( tien| thanh| khong| chiu|\s*[:(]|\s*$)|tong\b|tien thue|thue suat|thue gtgt|thue vat|chiet khau|tien chiet khau|so tien|ty gia|"
    r"da thanh toan|con (lai|phai)|lam tron|loai thue|bang tong hop|tien hang|gia tri|hang hoa[^:]*chiu thue|tien (le )?phi|(le )?phi\b[^:]*:|"
    r"total|vat(?![a-z])(?! (tu|lieu|dung|pham)\b)|grand total|sub ?total|discount|amount|\d{1,2}([.,]\d+)? ?%|kct|kkknt|khong chiu thue|khong ke khai)")


def _cot_cua(chu_bd: str) -> str:
    if len(chu_bd) > TOI_DA_CHU_O_TIEU_DE:
        return "?"
    for ten, mau in _COT:
        if re.search(mau, chu_bd):
            return ten
    return "?"


def _chong(a: OChu, b: OChu) -> int:
    return min(a.cuoi, b.cuoi) - max(a.dau, b.dau)


def _la_dau_bang(dong: list[Dong], i: int) -> bool:
    o = dong[i].o
    if not o or not re.match(r"(stt|so tt|tt)\b", o[0].bd):
        return False
    ke = " ".join(d.bd for d in dong[i:i + 3])
    return bool(re.search(r"so luong|thanh tien|don gia|ten hang|hang hoa|quantity|amount", ke))


_MANH_TIEU_DE = re.compile(r"\(|(tinh|luong|tien|vu|dich vu|hoa|hang|gia|suat|thue|gtgt|toan|%)(?![a-z])")


def _la_dong_tieu_de(d: Dong) -> bool:
    """Dòng tiếp của tiêu đề bảng ("Đơn vị / tính", "(Quantity)"), không phải dòng tên hàng nằm trên dòng số."""
    return all(len(c.chu) <= 25 and _MANH_TIEU_DE.match(c.bd) for c in d.o)


def _doc_dau_bang(dong: list[Dong], i: int) -> tuple[list[tuple[str, OChu]], int]:
    """Cột (tên khoá, ô tiêu đề đã gộp các dòng) và chỉ số dòng đầu tiên sau tiêu đề."""
    cot = list(dong[i].o)
    k = i + 1
    while k < len(dong) and k < i + 4 and not re.match(r"\s*\d{1,4}(\s|$)", dong[k].chu) and _la_dong_tieu_de(dong[k]):
        if _la_dong_danh_so(dong[k].o):     # "(1) (2) …" không phải tiêu đề: gộp vào thì sinh cột lạ, bóp vùng cột số, mất dòng hàng
            break
        for c in dong[k].o:
            j = max(range(len(cot)), key=lambda n: _chong(cot[n], c))
            if _chong(cot[j], c) > 0:
                x = cot[j]
                cot[j] = OChu(min(x.dau, c.dau), max(x.cuoi, c.cuoi), f"{x.chu} {c.chu}", f"{x.bd} {c.bd}")
            else:
                cot.append(c)
                cot.sort()
        k += 1
    return [(_cot_cua(c.bd), c) for c in cot], k


class _Bang:
    """Đọc bảng hàng của cả tệp: các dòng hàng và chỗ kết thúc bảng."""

    def __init__(self, cot: list[tuple[str, OChu]], doc_so: _DocSoPdf, hong: list[dict[str, str]]) -> None:
        self.so = doc_so
        self.hong = hong
        self.dong: list[dict[str, Any]] = []
        self.stt: list[int] = []
        self.dat_cot(cot)

    def dat_cot(self, cot: list[tuple[str, OChu]]) -> None:
        """Tiêu đề bảng của trang đang đọc (trang sau có thể ít cột hơn trang trước): mọi thứ suy từ cột phải đổi theo."""
        self.cot = cot
        self.ten = [t for t, _ in cot]
        self.cot_so = [j for j, t in enumerate(self.ten) if t in _COT_SO]
        if not {"so_luong", "don_gia", "thanh_tien"} <= set(self.ten):
            raise ValueError(f"Không nhận ra đủ các cột số lượng, đơn giá, thành tiền trong bảng hàng của PDF. {_XIN_XML}")

    def _giua(self, j: int) -> float:
        return self.cot[j][1].giua

    def _tach_duoi(self, o: list[OChu]) -> tuple[list[OChu], list[OChu]]:
        """(phần chữ, phần ô giá trị ở cuối dòng). Ô nằm ở cột chữ bên phải cột số cuối (ghi chú) bị bỏ."""
        cuoi_so = self.cot_so[-1]
        if cuoi_so + 1 < len(self.cot):
            ranh = (self._giua(cuoi_so) + self._giua(cuoi_so + 1)) / 2
            o = [c for c in o if c.giua <= ranh]
        n = len(o)
        while n > 0 and _la_gia_tri(o[n - 1]):
            n -= 1
        return o[:n], o[n:]

    def _khop_cot(self, duoi: list[OChu]) -> bool:
        """Đủ số ô và mỗi ô nằm đúng vùng cột của nó. Sai một ô là không tin cả dòng: thiếu một ô mà đếm vẫn đủ sẽ lệch cột."""
        if len(duoi) != len(self.cot_so):
            return False
        dau_so = self.cot_so[0]
        if dau_so and duoi[0].giua <= (self._giua(dau_so - 1) + self._giua(dau_so)) / 2:
            return False
        for c, j in zip(duoi, self.cot_so):
            truoc = self._giua(j - 1) if j else -1.0
            sau = self._giua(j + 1) if j + 1 < len(self.cot) else 1e9
            if not truoc < c.giua < sau:
                return False
        return True

    def them(self, stt: str, o: list[OChu]) -> None:
        if len(self.dong) >= TOI_DA_DONG:
            raise ValueError(f"Hoá đơn vượt trần {TOI_DA_DONG} dòng.")
        cho = f"dòng {stt}"
        dau, duoi = self._tach_duoi(o)
        gia: dict[str, str] = {}
        if self._khop_cot(duoi):
            gia = {self.ten[j]: c.chu for c, j in zip(duoi, self.cot_so)}

        ma, don_vi = "", ""
        if "don_vi" in self.ten and len(dau) >= 2:
            j = self.ten.index("don_vi")
            if j and dau[-1].giua > (self._giua(j - 1) + self._giua(j)) / 2:
                don_vi = dau[-1].chu
                dau = dau[:-1]
        if "ma" in self.ten:
            j = self.ten.index("ma")
            ke = self._giua(j + 1) if j + 1 < len(self.cot) else 1e9
            if len(dau) >= 2 and dau[0].giua < (self._giua(j) + ke) / 2:
                ma = dau[0].chu
                dau = dau[1:]
        ten = " ".join(c.chu for c in dau)
        dau_so = self.cot_so[0]
        if not gia and duoi and dau_so and duoi[0].giua <= (self._giua(dau_so - 1) + self._giua(dau_so)) / 2:
            ten = ""        # có ô giống số nằm trong vùng tên: không biết tên dừng ở đâu

        def doc(khoa: str) -> Optional[Decimal]:
            tho = gia.get(khoa, "")
            if not tho or tho == "-":
                return None
            v = self.so(tho)
            if v is None:
                self.hong.append({"chỗ": cho, "thẻ": f"PDF: {khoa}", "giá_trị": tho[:40]})
            return v

        so_luong, don_gia, thanh_tien = doc("so_luong"), doc("don_gia"), doc("thanh_tien")
        chiet_khau = doc("chiet_khau")
        con_tien = not gia and any(_CO_NHOM_NGHIN.search(c.chu) for c in duoi)     # ô có tiền mà lệch cột: không phải dòng tặng
        khuyen_mai = bool(_KHUYEN_MAI.search(_bo_dau(ten))) and not thanh_tien and not con_tien
        if not gia and not khuyen_mai:
            self.hong.append({"chỗ": cho, "thẻ": "PDF: dòng hàng", "giá_trị": " | ".join(c.chu for c in o)[:40]})
        du = so_luong is not None and don_gia is not None and thanh_tien is not None
        tinh_chat = KHUYEN_MAI if khuyen_mai else HANG_HOA if du else None
        self.stt.append(int(stt))
        self.dong.append({
            "stt": stt, "tinh_chat": tinh_chat, "ma": ma, "ten": ten, "don_vi": don_vi,
            "so_luong": so_luong, "don_gia": don_gia, "chiet_khau": chiet_khau,
            "thanh_tien": thanh_tien, "thue_suat": _nhan_suat(gia.get("thue_suat", "")),
        })

    def la_dong_hang_sot(self, d: Dong) -> bool:
        """Một dòng nằm SAU chỗ hết bảng mà trông vẫn là dòng hàng: có ô số nằm giữa hai cột kế của một cột số và không phải dòng tổng.

        Không đòi ô chạm chữ tiêu đề: tiêu đề canh giữa còn số canh phải thì hai bên lệch hẳn nhau.
        """
        if _DONG_TONG.match(d.bd):
            return False
        so_o = 0
        for c in d.o:
            if not _la_gia_tri(c):
                continue
            vung = {self.ten[j] for j in self.cot_so
                    if (self._giua(j - 1) if j else -1.0) < c.giua < (self._giua(j + 1) if j + 1 < len(self.cot) else 1e9)}
            if not vung:
                continue
            so_o += 1
            if vung & {"don_gia", "thanh_tien"} and _CO_NHOM_NGHIN.search(c.chu):
                return True
        # hàng tặng 0 đồng: không có tiền, nhưng có số thứ tự và ít nhất hai ô số
        return bool(re.match(r"\s*\d{1,4}\s", d.chu)) and so_o >= 2

    def la_dong_ten(self, o: list[OChu]) -> bool:
        """Dòng chỉ có chữ, nằm trọn trong vùng cột tên: phần tên hàng xuống dòng."""
        if "ten" not in self.ten or len(o) != 1 or _la_gia_tri(o[0]):
            return False
        j = self.ten.index("ten")
        trai = self.cot[j - 1][1].cuoi - 2 if j else 0
        phai = self.cot[j + 1][1].dau if j + 1 < len(self.cot) else 1e9
        # Tên dài có thể lấn quá tiêu đề cột kế (tiêu đề canh giữa), nhưng không bao giờ tới giữa cột số đầu tiên.
        return trai < o[0].dau < phai and o[0].cuoi < self._giua(self.cot_so[0])

    def dung(self, muc: list[tuple[Optional[int], Dong]]) -> list[dict[str, Any]]:
        """`muc`: theo thứ tự trên giấy, (chỉ số dòng hàng, dòng chữ) hoặc (None, dòng chữ) với dòng tên xuống hàng."""
        _ghep_ten(self.dong, muc)
        if not self.dong:
            self.hong.append({"chỗ": "bảng hàng", "thẻ": "PDF: dòng hàng", "giá_trị": "không đọc được dòng hàng nào"})
        lech_cot = {h["chỗ"] for h in self.hong if h["thẻ"] == "PDF: dòng hàng"}
        for d in self.dong:     # chữ "khuyến mại" có thể nằm ở dòng tên thứ hai
            if _KHUYEN_MAI.search(_bo_dau(d["ten"])) and not d["thanh_tien"] and f"dòng {d['stt']}" not in lech_cot:
                d["tinh_chat"] = KHUYEN_MAI
        if self.stt != list(range(1, len(self.stt) + 1)):
            self.hong.append({"chỗ": "bảng hàng", "thẻ": "PDF: STT", "giá_trị": "số thứ tự không liên tục: có thể mất dòng"})
        return self.dong


def _ghep_ten(hang: list[dict[str, Any]], muc: list[tuple[Optional[int], Dong]]) -> None:
    """
    Chia mỗi khối dòng tên xuống hàng cho dòng hàng phía trên hoặc phía dưới, theo khoảng trống dọc lớn nhất trong khối: chữ trong một ô
    sát nhau hơn chữ của hai ô. Không chắc thì để trống tên của cả hai, không ghép bừa.
    """
    nhip = [abs(a[1].y - b[1].y) for a, b in zip(muc, muc[1:]) if a[0] is not None and b[0] is not None and a[1].trang == b[1].trang]
    them_tren: dict[int, list[str]] = {}
    them_duoi: dict[int, list[str]] = {}
    mo_ho: set[int] = set()
    truoc: Optional[int] = None         # dòng hàng gần nhất đã qua
    n = 0
    while n < len(muc):
        i_dong = muc[n][0]
        if i_dong is not None:
            truoc = i_dong
            n += 1
            continue
        trang = muc[n][1].trang
        m = n
        while m < len(muc) and muc[m][0] is None and muc[m][1].trang == trang:
            m += 1
        khoi = [d for _, d in muc[n:m]]
        chu = [d.o[0].chu for d in khoi]
        tren = muc[n - 1][1] if n and muc[n - 1][1].trang == trang else None
        duoi = muc[m][1] if m < len(muc) and muc[m][1].trang == trang else None
        sau = muc[m][0] if duoi is not None else None
        n = m
        if tren is None:
            if sau is None:
                continue
            if truoc is None:
                them_tren[sau] = chu
            else:       # đầu trang mới: có thể là đuôi tên của dòng cuối trang trước
                mo_ho.update((truoc, sau))
        elif truoc is None:     # phía trên chỉ có chữ của cùng khối: không xảy ra vì khối gom hết các dòng chữ liền nhau
            continue
        elif duoi is None or sau is None:
            # Sau dòng hàng cuối: chỉ nhận những dòng sát nhau như trong một ô; dòng ghi chú cách xa thì bỏ.
            gioi_han = max(min(nhip) * 0.95 if nhip else 2.2 * khoi[0].cao, 1.3 * khoi[0].cao)
            cuoi = tren
            for d, c in zip(khoi, chu):
                if abs(cuoi.y - d.y) >= gioi_han:
                    break
                them_duoi.setdefault(truoc, []).append(c)
                cuoi = d
        else:
            diem = [tren, *khoi, duoi]
            khe = [abs(a.y - b.y) for a, b in zip(diem, diem[1:])]
            lon = max(khe)
            gan_bang = [k for k, g in enumerate(khe) if g >= lon * 0.9]
            if len(gan_bang) == 1:
                cat = gan_bang[0]       # số dòng thuộc về phía trên
                if cat:
                    them_duoi.setdefault(truoc, []).extend(chu[:cat])
                if cat < len(chu):
                    them_tren.setdefault(sau, []).extend(chu[cat:])
            elif hang[sau]["ten"]:      # các dòng cách đều: bảng canh trên
                them_duoi.setdefault(truoc, []).extend(chu)
            else:
                mo_ho.update((truoc, sau))
    for i, hh in enumerate(hang):
        hh["ten"] = "" if i in mo_ho else " ".join([*them_tren.get(i, []), hh["ten"], *them_duoi.get(i, [])]).strip()


_NGOAC = re.compile(r"\(\s*(\d{1,2}|[a-h])\s*\)")
_CONG_THUC = re.compile(r"=\s*\(?\d{1,2}\)?(?:\s?[x×*+\-]\s?\(?\d{1,2}\)?)*")
_SO_COT = re.compile(r"\(\d{1,2}\)|\([a-h]\)|\d{1,2}|[a-h]")


def _la_dong_danh_so(o: list[OChu]) -> bool:
    """Dòng đánh số cột: "1 2 3 4 5 6=4x5", "(1) (2) … (6)=(4)x(5)", "A B C 1 2 3=1x2"."""
    if all(re.fullmatch(r"\d{1,2}|\d{1,2}\s*=\s*[\dx×*+.() ]+", c.chu) for c in o):
        return True
    chu = _CONG_THUC.sub(" ", " ".join(c.bd for c in o))
    muc = _NGOAC.sub(r" (\1) ", chu).split()
    return len(muc) >= 3 and all(_SO_COT.fullmatch(m) for m in muc)


def _doc_bang(trang: list[list[Dong]], doc_so: _DocSoPdf, hong: list[dict[str, str]]) -> tuple[list[Dong], list[dict[str, Any]], list[Dong]]:
    """(phần đầu trước bảng, các dòng hàng, phần sau bảng)."""
    dau: list[Dong] = []
    sau: list[Dong] = []
    muc: list[tuple[Optional[int], Dong]] = []
    bang: Optional[_Bang] = None
    het = False
    for so_trang, dong in enumerate(trang):
        i = 0
        if bang is not None and not het and so_trang:
            # Trang tiếp theo lặp lại phần đầu hoá đơn rồi mới đến tiêu đề bảng: bỏ phần đầu đó.
            lap = next((n for n in range(len(dong)) if _la_dau_bang(dong, n)), None)
            if lap is not None:
                i = lap
        while i < len(dong):
            d = dong[i]
            if het:
                sau.append(d)
                i += 1
            elif _la_dau_bang(dong, i):
                cot, i = _doc_dau_bang(dong, i)
                if bang is None:
                    bang = _Bang(cot, doc_so, hong)
                else:
                    bang.dat_cot(cot)
            elif bang is None:
                dau.append(d)
                i += 1
            else:
                i += 1
                m = re.match(r"\s*(\d{1,4})(?=\s|$)", d.chu)
                if _la_dong_danh_so(d.o) or (not m and _BO_QUA.search(d.bd)):    # dòng có STT thì không bao giờ bỏ qua vì chữ trong tên
                    continue
                if m:
                    o = list(d.o)
                    if o[0].chu == m.group(1):
                        o = o[1:]
                    else:       # "1 Dầu ..." dính một dấu cách
                        x = o[0]
                        bo = len(m.group(1)) + 1
                        o = [OChu(x.dau + bo, x.cuoi, x.chu[bo:], x.bd[bo:])] + o[1:]
                    bang.them(m.group(1), o)
                    muc.append((len(bang.dong) - 1, d))
                elif _HET_BANG.match(d.bd.strip()) or (len(d.o) > 1 and re.fullmatch(r"(cong|tong)\s*(\([^)]*\))?\s*:?", d.o[0].bd)):
                    het = True
                    sau.append(d)
                elif bang.la_dong_ten(d.o):
                    muc.append((None, d))
                elif any(_la_gia_tri(c) and re.search(r"\d", c.chu) for c in d.o):
                    hong.append({"chỗ": "bảng hàng", "thẻ": "PDF: dòng không có số thứ tự", "giá_trị": d.chu.strip()[:40]})
    if bang is None:
        raise ValueError(f"Không nhận ra bảng hàng hoá trong PDF. {_XIN_XML}")
    # Đã gặp dấu hết bảng (vd. "Chiết khấu thương mại") mà phía sau còn dòng trông như dòng hàng: các dòng đó chưa được đọc.
    for d in sau:
        if bang.la_dong_hang_sot(d):
            hong.append({"chỗ": "bảng hàng", "thẻ": "PDF: dòng nằm sau phần tổng", "giá_trị": d.chu.strip()[:40]})
            break
    return dau, bang.dung(muc), sau


# ---------------------------------------------------------------------------
# Thông tin chung, hai bên
# ---------------------------------------------------------------------------
def _gia_tri_sau(d: Dong, mau: str) -> Optional[str]:
    """Phần chữ gốc đứng sau nhãn khớp `mau` (nhãn viết bỏ dấu), bỏ chú thích tiếng Anh trong ngoặc và dấu hai chấm; None nếu không có nhãn."""
    m = re.search(rf"(?:{mau})\s*(\([^)]*\))?\s*[:.]?", d.bd)
    return None if m is None else d.chu[m.end():].strip()


def _o_dau(chu: str) -> str:
    o = _o(chu)
    return o[0].chu.strip(" :.-") if o else ""


def _ky_hieu_so(dau: list[Dong], tat_ca: list[Dong]) -> tuple[str, str, str]:
    """(mẫu số, ký hiệu, số). Hai số hoá đơn khác nhau trong một tệp thì từ chối."""
    mau_so = ky_hieu = ""
    for d in dau:
        v = _gia_tri_sau(d, r"\bky hieu(?!\s+mau)")
        if v:
            tu = v.split()[0].upper()
            m = re.fullmatch(r"([1-9])([CK]\d{2}[A-Z]{3})", tu)
            if m:
                mau_so, ky_hieu = m.group(1), m.group(2)
                break
            if re.fullmatch(r"[CK]\d{2}[A-Z]{3}", tu):
                ky_hieu = tu
                break
    if ky_hieu and not mau_so:
        for d in dau:
            m2 = re.match(r"([1-9])\b", _gia_tri_sau(d, r"\bmau so") or "")
            if m2:
                mau_so = m2.group(1)
                break
    # Nhãn số hoá đơn phải đứng đầu một ô ("Mẫu số: 1", "Đơn hàng số: 5" không tính); dòng nói về hoá đơn bị thay thế cũng không.
    cac = [m.group(1) for d in tat_ca if not re.search(r"thay the|dieu chinh", d.bd) for c in d.o
           if (m := re.match(r"so(?: hoa don)?\s*(?:\((?:invoice )?no\.?\))?\s*:\s*(\d{1,8})(?![\d.,/-])", c.bd))]
    khac = {c.lstrip("0") for c in cac}
    if len(khac) > 1:
        raise ValueError(f"PDF có nhiều số hoá đơn khác nhau ({len(khac)}): tải từng hoá đơn một. {_XIN_XML}")
    return mau_so, ky_hieu, cac[0] if cac else ""


def _ngay_lap(dau: list[Dong]) -> str:
    for d in dau:
        m = re.search(r"ngay\s*(?:\([^)]*\))?\s*[:.]?\s*(\d{1,2})\s*thang\s*(?:\([^)]*\))?\s*(\d{1,2})\s*nam\s*(?:\([^)]*\))?\s*(\d{4})", d.bd) \
            or re.search(r"ngay (?:lap|hoa don)[^\d]{0,20}(\d{1,2})/(\d{1,2})/(\d{4})", d.bd)
        if m:
            try:
                return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
            except ValueError:
                return ""
    return ""


_NHAN_MUA = re.compile(r"(ho (va )?ten( nguoi)? mua|nguoi mua( hang)?|ten don vi(?! ban)|ten nguoi mua|don vi mua( hang)?|ten khach hang|khach hang)\b.*:")
_NHAN = re.compile(r"^\s*(ma so thue|mst|dia chi|ho (va )?ten|ten |don vi|nguoi |dien thoai|so tai khoan|hinh thuc|email|website|stt|ma |ky hieu|so|"
                   r"ngay|mau so|hoa don|\(|stk|tai khoan|fax)")


def _dong_tiep(vung: list[Dong], n: int) -> bool:
    """Giá trị ở dòng n còn chạy xuống dòng sau (dòng sau không mang nhãn nào)."""
    return n + 1 < len(vung) and ":" not in vung[n + 1].chu and not _NHAN.match(vung[n + 1].bd)


def _truong(vung: list[Dong], mau: str) -> str:
    """Giá trị của nhãn đầu tiên khớp `mau` trong vùng; "" khi không có hoặc bị xuống dòng (lấy nửa chừng là sai)."""
    for n, d in enumerate(vung):
        v = _gia_tri_sau(d, mau)
        if v is not None:
            gia = v.strip(" :.-")
            if gia and not _dong_tiep(vung, n):
                return gia
            return ""
    return ""


def _ma_so_thue(vung: list[Dong]) -> str:
    cac = set()
    for d in vung:
        v = _gia_tri_sau(d, r"ma so thue|\bmst\b")
        if v is None:
            continue
        m = re.match(r"((?:\d *){10}(?:- *(?:\d *){3})?)(?! *\d)", v)
        if m:
            cac.add(m.group(1).replace(" ", ""))
    return cac.pop() if len(cac) == 1 else ""


_NHAN_LAP = (r"(?:ma so thue|\bmst\b)[^:]{0,20}:", r"dia chi\s*(?:\([^)]*\))?\s*:", r"ten don vi\s*(?:\([^)]*\))?\s*:")
_NHAN_BEN_BAN = re.compile(r"(don vi|nguoi) ban( hang)?\b.*:")


def _in_hai_cot(dau: list[Dong]) -> bool:
    """Bên bán và bên mua in cạnh nhau: tách theo hàng ngang sẽ gán mã số thuế của bên này cho bên kia."""
    for d in dau:
        if any(len(re.findall(mau, d.bd)) > 1 for mau in _NHAN_LAP):
            return True
        # Ô đầu phải là một nhãn có dấu hai chấm: chữ logo đứng cạnh "Đơn vị bán hàng:" không tính.
        dau_o = d.o[0].bd if d.o else ""
        if (":" in dau_o and (_NHAN_MUA.match(dau_o) or _NHAN_BEN_BAN.match(dau_o) or _NHAN.match(dau_o))
                and any(_NHAN_MUA.match(c.bd) or _NHAN_BEN_BAN.match(c.bd) for c in d.o[1:])):
            return True
    return False


def _hai_ben(dau: list[Dong]) -> tuple[dict[str, str], dict[str, str]]:
    moc = next((n for n, d in enumerate(dau) if any(_NHAN_MUA.match(c.bd) for c in d.o)), None)
    trong = {"ten": "", "ma_so_thue": "", "dia_chi": ""}
    if moc is None or _in_hai_cot(dau):
        return dict(trong), dict(trong)
    ban, mua = dau[:moc], dau[moc:]
    ten_ban = _truong(ban, r"don vi ban( hang)?|ten (don vi |nguoi )ban( hang)?|nguoi ban( hang)?")
    if not ten_ban:
        cong_ty = [n for n, d in enumerate(ban) if re.match(r"\s*(cong ty|doanh nghiep|ho kinh doanh|hop tac xa|chi nhanh)", d.bd)]
        if len(cong_ty) == 1 and not _dong_tiep(ban, cong_ty[0]):
            ten_ban = ban[cong_ty[0]].o[0].chu
    ten_mua = _truong(mua, r"ten don vi|don vi mua( hang)?|ten khach hang|\bdon vi\b")
    return ({"ten": ten_ban, "ma_so_thue": _ma_so_thue(ban), "dia_chi": _truong(ban, r"dia chi")},
            {"ten": ten_mua, "ma_so_thue": _ma_so_thue(mua), "dia_chi": _truong(mua, r"dia chi")})


def _tien_te(toan: str, hong: list[dict[str, str]]) -> Optional[str]:
    """Đơn vị tiền. Có dấu hiệu ngoại tệ mà không chắc: "?" (không bao giờ coi là VND)."""
    ro = re.search(r"(?:dong tien(?: thanh toan)?|loai tien)[ \t]*(?:\([^)\n]{0,60}\))?\s*[:.]\s*([a-z]{3})\b", toan)
    if ro:
        return ro.group(1).upper()
    chu_so = re.search(r"viet bang chu[^\n]*?\b(dong|do la|euro|yen|nhan dan te)\b\.?\s*(chan\.?)?\s*$", toan, re.MULTILINE)
    if chu_so and chu_so.group(1) == "dong":
        return "VND"
    ma = re.findall(r"\b(usd|eur|jpy|cny|gbp|aud|sgd|krw|thb)\b", toan)
    if ma and len(set(ma)) == 1 and (chu_so or "ty gia" in toan):
        return str(ma[0]).upper()
    if ma or chu_so or "ty gia" in toan or "ngoai te" in toan:
        hong.append({"chỗ": "thông tin chung", "thẻ": "PDF: loại tiền", "giá_trị": "có dấu hiệu ngoại tệ, không xác định được"})
        return "?"
    return None


# ---------------------------------------------------------------------------
# Phần tổng
# ---------------------------------------------------------------------------
def _mot_so(dong: list[Dong], mau: str, so: _DocSoPdf, hong: list[dict[str, str]], ten: str) -> Optional[Decimal]:
    """Số đứng ngay sau nhãn. Nhiều số khác nhau cho một nhãn, hay một dòng có nhiều cột số (không biết cột nào), thì None."""
    thay: set[Decimal] = set()
    for d in dong:
        v = _gia_tri_sau(d, mau)
        if v is None:
            continue
        o = _o(v)
        tu = o[0].chu.split()[0] if o else ""
        if not tu:
            continue
        if sum(1 for c in o if _la_gia_tri(c)) > 1:
            hong.append({"chỗ": "tổng", "thẻ": f"PDF: {ten}", "giá_trị": "nhiều cột số trên một dòng"})
            return None
        x = so(tu.strip(":"))
        if x is None:
            if re.search(r"\d", tu):
                hong.append({"chỗ": "tổng", "thẻ": f"PDF: {ten}", "giá_trị": tu[:40]})
        else:
            thay.add(x)
    if len(thay) > 1:
        hong.append({"chỗ": "tổng", "thẻ": f"PDF: {ten}", "giá_trị": "nhiều giá trị khác nhau"})
        return None
    return thay.pop() if thay else None


def _cot_bang_thue(chu_bd: str) -> str:
    if "tien thue" in chu_bd:
        return "thue"
    if re.search(r"tong|thanh toan|sau thue|co thue", chu_bd):
        return "tong"
    return "hang" if re.search(r"tien hang|chua thue|truoc thue|thanh tien", chu_bd) else "?"


def _bang_thue(sau: list[Dong], so: _DocSoPdf) -> list[dict[str, Any]]:
    """
    Bảng tổng hợp theo thuế suất. Thứ tự cột lấy từ chính dòng tiêu đề (cột đầu là thuế suất), không đoán; không có tiêu đề rõ thì không đọc.
    """
    for n, d in enumerate(sau):
        if len(d.o) < 3 or not re.search(r"thue suat|loai thue", d.o[0].bd):
            continue
        cot = [_cot_bang_thue(c.bd) for c in d.o[1:]]
        if cot.count("thue") != 1 or cot.count("hang") != 1:
            continue
        ra = []
        for h in sau[n + 1:]:
            if len(h.o) != len(d.o):
                continue
            nhan = _nhan_suat(re.sub(r"^(?:thue suat|loai)\s*", "", h.o[0].bd).strip(" :"))
            if nhan:
                gia = dict(zip(cot, (so(c.chu) for c in h.o[1:])))
                ra.append({"thue_suat": nhan, "thanh_tien": gia["hang"], "tien_thue": gia["thue"]})
        return ra
    return []


def _lien_quan(toan: str) -> Optional[dict[str, str]]:
    phang = " ".join(toan.split())
    m = re.search(r"(thay the|dieu chinh)[^.]{0,60}?hoa don|hoa don[^.]{0,30}?(thay the|dieu chinh)", phang)
    if not m:
        return None
    sau = phang[m.start(): m.start() + 200]
    so = re.search(r"\bso\s*[:.]?\s*(\d{1,8})", sau)
    ky = re.search(r"\b[1-9]?([ck]\d{2}[a-z]{3})\b", sau)
    return {"tinh_chat": "thay thế" if "thay the" in m.group(0) else "điều chỉnh", "ky_hieu": ky.group(1).upper() if ky else "",
            "so": so.group(1) if so else "", "ngay": "", "mau_so": "", "loai": ""}


# ---------------------------------------------------------------------------
# Một lượt
# ---------------------------------------------------------------------------
def doc_hoa_don_pdf(du: bytes) -> dict[str, Any]:
    """Tệp PDF có chữ -> dict hoá đơn cùng bộ khoá như `doc_hoa_don_xml`. Ném `ValueError` khi không đọc được một hoá đơn."""
    trang = _doc_trang(du)
    toan_van = "\n".join(d.chu for t in trang for d in t)
    toan = "\n".join(d.bd for t in trang for d in t)
    so = _DocSoPdf(toan_van)
    hong: list[dict[str, str]] = []

    if not re.search(r"hoa don|invoice", toan):
        raise ValueError(f"PDF không giống một hoá đơn (không thấy chữ \"HÓA ĐƠN\"). {_XIN_XML}")
    dau, dong, sau = _doc_bang(trang, so, hong)

    mau_so, ky_hieu, so_hd = _ky_hieu_so(dau, [d for t in trang for d in t])
    ben_ban, ben_mua = _hai_ben(dau)
    chua_thue = _mot_so(sau, r"cong tien hang|tong tien (chua|truoc) thue|tong tien hang|tong cong tien hang", so, hong, "tổng trước thuế")
    thue = _mot_so(sau, r"(?:tong |cong )?tien thue(?: gtgt)?", so, hong, "tổng thuế")
    thanh_toan = _mot_so(sau, r"tong (cong )?(so )?tien thanh toan|tong thanh toan|tong cong thanh toan", so, hong, "tổng thanh toán")
    chiet_khau = _mot_so(sau, r"chiet khau thuong mai|tong (tien )?chiet khau", so, hong, "chiết khấu thương mại")
    if chiet_khau is None and any("chiet khau" in d.bd and re.search(r"\d", d.chu) for d in sau):
        hong.append({"chỗ": "tổng", "thẻ": "PDF: chiết khấu", "giá_trị": "có chiết khấu nhưng không đọc được số"})

    muc_thue = _bang_thue(sau, so)
    if not muc_thue:
        nhan: set[str] = set()
        for d in sau:
            v = _gia_tri_sau(d, r"thue suat( thue)?( gtgt)?")
            if v:
                nhan.add(_nhan_suat(v.split()[0].rstrip(";,")))
        nhan.discard("")
        if len(nhan) == 1 and {d_hang["thue_suat"] for d_hang in dong} <= {"", *nhan}:
            (rate,) = nhan
            muc_thue = [{"thue_suat": rate, "thanh_tien": chua_thue, "tien_thue": thue}]
            for d_hang in dong:
                if not d_hang["thue_suat"]:
                    d_hang["thue_suat"] = rate

    phi: list[dict[str, Any]] = []
    for d in sau:
        m = re.match(r"\s*((tien )?(le )?phi\b[^:]*):", d.bd)
        if m:
            tien = so((_o(d.chu[m.end():]) or [OChu(0, 0, "", "")])[0].chu)
            phi.append({"ten": d.chu[m.start(1):m.end(1)].strip(), "tien": tien})

    ty_gia = _mot_so(dau + sau, r"ty gia", so, hong, "tỷ giá")
    ma_cqt = any(re.search(r"[0-9A-Fa-f]{8,}", _gia_tri_sau(d, r"ma (cua )?(co quan thue|cqt)") or "") for t in trang for d in t)
    return {
        "phien_ban": "", "mau_so": mau_so, "ky_hieu": ky_hieu, "so": so_hd, "ngay_lap": _ngay_lap(dau),
        "tien_te": _tien_te(toan, hong), "ty_gia": ty_gia,
        "ben_ban": ben_ban, "ben_mua": ben_mua, "dong": dong, "theo_thue_suat": muc_thue, "phi": phi,
        "tong_chua_thue": chua_thue, "tong_thue": thue,
        "chiet_khau_thuong_mai": chiet_khau, "tong_thanh_toan": thanh_toan,
        "lien_quan": _lien_quan(toan),
        "co_chu_ky_nguoi_ban": False,       # không kiểm được từ PDF
        "co_ma_co_quan_thue": ma_cqt,
        "so_khong_doc_duoc": hong,
    }


__all__ = ["TOI_DA_TRANG", "doc_hoa_don_pdf"]
