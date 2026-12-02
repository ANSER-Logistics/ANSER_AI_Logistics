"""
src/core/bang_gia_van_tai.py — đọc bảng giá cước của nhà xe (.xlsx) và so theo tuyến. Toàn bộ bằng mã (R1).

NGUYÊN TẮC
    - Thiếu thì "chưa biết", không phải 0: phí lưu ca để trống hay "thoả thuận" mà có giờ chờ thì KHÔNG xếp hạng; không rõ giá đã gồm thuế hay chưa
      thì KHÔNG xếp hạng.
    - Không đoán: không khớp mờ tên địa danh, không gộp tỉnh cũ với tỉnh mới, không đổi container ra tấn, không tự nhân giá ghi theo nghìn đồng.
    - Chỉ so cùng tuyến (có chiều), cùng tải trọng hoặc cỡ container, cùng loại thùng, cùng đơn vị giá, còn hiệu lực vào ngày so.
    - Cùng nhà xe, cùng khoá so mà khác nội dung thì loại hết và nêu đủ các giá (luật dòng trùng của issue #37, dùng chung `gom_trung`).

KHÔNG gọi mạng, không lưu tệp. Kết quả là để người chọn; phần mềm không đặt xe.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import asdict, dataclass
from io import BytesIO
from typing import Any, Iterable, Optional

from src.core.carrier_selection import gom_trung
from src.core.doc_xlsx import doc_dong_xlsx
from src.core.findings import finding, sap_xep
from src.core.inventory_import import parse_vn_number
from src.core.utils import bo_dau

TOI_DA_DONG = 5000
GIA_NHO_BAT_THUONG = 50_000      # cước một chuyến dưới mức này gần như chắc là ghi theo nghìn đồng: không tự nhân, không xếp hạng
DON_VI = ("chuyen", "tan", "km")
THUE = ("chua_gom", "gom_8", "gom_10")

# Bí danh địa danh TƯỜNG MINH, chỉ những chữ viết tắt không thể hiểu khác. Người dùng thêm bí danh riêng khi so.
BI_DANH = {"hn": "ha noi", "hcm": "ho chi minh", "tphcm": "ho chi minh", "sai gon": "ho chi minh", "sg": "ho chi minh", "hp": "hai phong"}

_COT = (
    ("nha_xe", ("ten nha xe", "nha xe", "nha van chuyen", "don vi van chuyen", "carrier")),
    ("tuyen", ("tuyen duong", "tuyen van chuyen", "tuyen")),
    ("diem_di", ("diem di", "noi di", "diem nhan hang", "diem nhan", "diem boc hang", "diem boc")),
    ("diem_den", ("diem den", "noi den", "diem giao hang", "diem giao", "diem tra hang", "diem tra")),
    ("loai_xe", ("loai thung", "loai xe", "chung loai xe")),
    ("tai_trong", ("tai trong xe", "tai trong", "trong tai", "trong luong")),
    ("gia", ("gia cuoc van chuyen", "gia cuoc", "cuoc van chuyen", "gia van chuyen", "cuoc phi", "don gia", "cuoc", "gia")),
    ("don_vi", ("don vi tinh gia", "don vi tinh", "don vi gia", "dvt")),
    ("thue", ("thue vat", "vat", "thue gtgt", "thue")),
    ("phi_luu_ca", ("phi luu ca", "phi luu xe", "phi cho xe", "phi cho", "luu ca")),
    ("gio_ca", ("so gio mot ca", "so gio 1 ca", "so gio ca", "thoi gian mot ca", "gio mot ca")),
    ("gio_mien_phi", ("so gio mien phi", "gio mien phi", "thoi gian mien phi", "mien phi cho")),
    ("tu_ngay", ("hieu luc tu", "ap dung tu ngay", "ap dung tu", "tu ngay")),
    ("den_ngay", ("hieu luc den", "het hieu luc", "ap dung den", "den ngay")),
    ("ghi_chu", ("ghi chu",)),
)


@dataclass(frozen=True)
class DongGia:
    nha_xe: str
    diem_di: str
    diem_den: str
    loai_thung: str                 # chữ gốc; rỗng = không ghi
    tai_tan: Optional[float]
    container: Optional[str]        # "20" | "40" | "45"
    gia: Optional[int]              # đồng, đúng như bảng ghi
    don_vi: Optional[str]           # "chuyen" | "tan" | "km" | None = không rõ
    thue: Optional[str]             # "chua_gom" | "gom_8" | "gom_10" | "gom" (đã gồm, không rõ mức) | None
    phi_luu_ca: Optional[int]
    gio_ca: Optional[float]
    gio_mien_phi: Optional[float]
    tu_ngay: Optional[str]
    den_ngay: Optional[str]
    ghi_chu: str = ""
    nguon: str = ""                 # tên tệp và số dòng, để người dùng mở lại


# ---------------------------------------------------------------------------
# Đọc từng loại ô
# ---------------------------------------------------------------------------
def _chu(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).split())


def doc_tai_trong(tho: Any) -> tuple[Optional[float], Optional[str]]:
    """("5T", "5 tấn", "xe 8 tấn", "1T25", "1.250 kg") -> (số tấn, None); container -> (None, "20"); không chắc -> (None, None)."""
    if isinstance(tho, bool) or tho is None:
        return None, None
    if isinstance(tho, (int, float)):
        return (float(tho), None) if 0 < tho <= 100 else (None, None)
    s = bo_dau(tho).replace("tan", "t ").strip()
    m = re.search(r"\b(?:cont|container|c)\s*\.?\s*(20|40|45)\s*(?:'|ft|feet|hc)?\b", s) or re.fullmatch(r"(20|40|45)\s*(?:'|ft|feet|hc)(?:\s*cont\w*)?", s)
    if m:
        return None, m.group(1)
    if "cont" in s:
        return None, None
    if re.search(r"\d\s*(?:t\s*)?(?:-|–|den|~)\s*\d", s):        # khoảng "8 - 10 tấn": không chọn đầu nào
        return None, None
    m = re.search(r"(\d{1,3}(?:[.,]\d{3})*|\d+)\s*kg\b", s)
    if m:
        kg = int(re.sub(r"[.,]", "", m.group(1)))
        return (kg / 1000, None) if 0 < kg <= 100_000 else (None, None)
    m = re.search(r"\b(\d{1,2})\s*t\s*(\d{1,2})\b(?!\s*t)", s)      # "1t25", "3t5"
    if m:
        return float(f"{m.group(1)}.{m.group(2)}"), None
    so = re.findall(r"(\d+(?:[.,]\d+)?)\s*t\b", s) or re.findall(r"^\s*(\d+(?:[.,]\d+)?)\s*$", s)
    if len(so) != 1:
        return None, None
    tan = float(so[0].replace(",", "."))
    return (tan, None) if 0 < tan <= 100 else (None, None)


def doc_tien(tho: Any) -> Optional[int]:
    """Số tiền đồng. Có chữ ("tr", "thoả thuận", "liên hệ") hay số lẻ thì None."""
    if isinstance(tho, str):
        s = bo_dau(tho)
        s = re.sub(r"\s*(vnd|dong|d)$", "", s).strip()
        if not re.fullmatch(r"[\d., ]+", s):
            return None
        tho = s
    v = parse_vn_number(tho)
    if v is None or v < 0 or not math.isfinite(v) or v != int(v) or v > 10**12:
        return None
    return int(v)


def doc_phi_cho(tho: Any) -> Optional[int]:
    """Phí lưu ca: "miễn phí" hoặc 0 là 0; trống, "thoả thuận", "liên hệ" là None (chưa biết)."""
    if isinstance(tho, str) and bo_dau(tho) in ("mien phi", "free", "khong tinh", "khong thu"):
        return 0
    return doc_tien(tho)


def doc_gio(tho: Any) -> Optional[float]:
    if isinstance(tho, str):
        m = re.fullmatch(r"\s*(\d{1,3}(?:[.,]\d+)?)\s*(?:gio|h|tieng)?\s*(?:/\s*ca)?\s*", bo_dau(tho))
        if not m:
            return None
        tho = float(m.group(1).replace(",", "."))
    if isinstance(tho, bool) or not isinstance(tho, (int, float)) or not 0 <= tho <= 240:
        return None
    return float(tho)


def doc_thue(tho: Any) -> Optional[str]:
    """Chỉ nhận câu nói RÕ đã gồm hay chưa gồm. Chỉ ghi "8%" thì không biết đã gồm hay chưa."""
    s = bo_dau(tho) if isinstance(tho, str) else ""
    if not s:
        return None
    if re.search(r"(chua|khong)\s*(bao\s*)?(gom|bao)|chua\s*vat|chua\s*thue|\+\s*(thue\s*)?vat|cong\s*(them\s*)?vat", s):
        return "chua_gom"
    if re.search(r"(da\s*)?(bao\s*gom|gom)|da\s*co\s*vat|da\s*vat", s):
        if re.search(r"(?<!\d)8\s*%", s):
            return "gom_8"
        if re.search(r"(?<!\d)10\s*%", s):
            return "gom_10"
        return "gom"
    return None


def doc_don_vi(tho: Any) -> Optional[str]:
    s = bo_dau(tho) if isinstance(tho, str) else ""
    s = re.sub(r"^(vnd|dong|d)\s*/\s*", "", s)
    if s in ("chuyen", "chuyen xe", "xe", "cont", "container"):
        return "chuyen"
    if s in ("tan", "t"):
        return "tan"
    return "km" if s == "km" else None


def doc_ngay(tho: Any) -> Optional[str]:
    if isinstance(tho, dt.datetime):
        return tho.date().isoformat()
    if isinstance(tho, dt.date):
        return tho.isoformat()
    s = _chu(tho)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        nam, thang, ngay = (int(x) for x in m.groups())
    elif m := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s):      # ngày/tháng/năm theo cách viết Việt Nam
        ngay, thang, nam = (int(x) for x in m.groups())
    else:
        return None
    try:
        return dt.date(nam, thang, ngay).isoformat()
    except ValueError:
        return None


def tach_tuyen(tho: Any) -> tuple[str, str]:
    """"Hải Phòng - Hà Nội" -> hai đầu. Không đúng hai phần thì trả rỗng, không đoán."""
    phan = [p.strip() for p in re.split(r"\s+[-–—]\s+|\s*(?:→|->|=>)\s*|\s+đi\s+", _chu(tho)) if p.strip()]
    return (phan[0], phan[1]) if len(phan) == 2 else ("", "")


# ---------------------------------------------------------------------------
# Đọc bảng
# ---------------------------------------------------------------------------
def _map_cot(row: list[Any]) -> dict[str, int]:
    o = [re.sub(r"[()\[\]:*/]", " ", bo_dau(c)) for c in row]
    o = [" ".join(t.split()) for t in o]
    dung: set[int] = set()
    ra: dict[str, int] = {}
    cap = sorted(((truong, bd) for truong, bds in _COT for bd in bds), key=lambda x: -len(x[1]))
    for truong, bd in cap:
        if truong in ra:
            continue
        for i, chu in enumerate(o):
            if i not in dung and chu and (chu == bd or chu.startswith(bd + " ")):
                ra[truong] = i
                dung.add(i)
                break
    return ra


def _co_tuyen(cot: dict[str, int]) -> bool:
    return "tuyen" in cot or ("diem_di" in cot and "diem_den" in cot)


def _tim_bo_cuc(rows: list[list[Any]]) -> tuple[Optional[str], int, dict[str, int], dict[int, tuple[Optional[float], Optional[str]]]]:
    """("bang_dai" | "ma_tran" | None, dòng tiêu đề, cột đã nhận, cột tải trọng của ma trận)."""
    for i, row in enumerate(rows[:30]):
        cot = _map_cot(row)
        if not _co_tuyen(cot):
            continue
        if "gia" in cot and ("tai_trong" in cot or "loai_xe" in cot):
            return "bang_dai", i, cot, {}
        tai = {j: doc_tai_trong(c) for j, c in enumerate(row) if j not in cot.values() and isinstance(c, str)}
        tai = {j: t for j, t in tai.items() if t != (None, None)}
        if "gia" not in cot and len(tai) >= 2:
            return "ma_tran", i, cot, tai
    return None, -1, {}, {}


def doc_bang_gia(rows: list[list[Any]], *, nha_xe: str = "", ten_tep: str = "", don_vi_mac_dinh: Optional[str] = None,
                 thue_mac_dinh: Optional[str] = None, gio_ca_mac_dinh: Optional[float] = None,
                 gio_mien_phi_mac_dinh: Optional[float] = None) -> dict[str, Any]:
    """
    Bảng (list các dòng) -> dòng giá. `ok=False` khi không nhận ra bố cục hoặc không có dòng nào: lúc đó đừng so.

    Giá trị mặc định là điều NGƯỜI DÙNG khai cho cả tệp; ô trong bảng ghi khác thì ô thắng.
    """
    bo_cuc, i_hdr, cot, cot_tai = _tim_bo_cuc(rows)
    if bo_cuc is None:
        return {"ok": False, "bo_cuc": None, "dong": [], "cot_nhan_duoc": [], "findings": [],
                "ly_do": "Không nhận ra bảng: cần cột tuyến (hoặc điểm đi và điểm đến), cột tải trọng hoặc loại xe và cột giá; "
                         "hoặc bảng ma trận có cột tuyến và các cột tải trọng."}
    if len(rows) - i_hdr - 1 > TOI_DA_DONG:
        raise ValueError(f"Bảng giá quá {TOI_DA_DONG} dòng.")

    dong: list[DongGia] = []
    loi: list[dict[str, Any]] = []

    def o(row: list[Any], truong: str) -> Any:
        j = cot.get(truong)
        return row[j] if j is not None and j < len(row) else None

    def bao(kind: str, tieu_de: str, so_dong: int, bang_chung: dict[str, Any], goi_y: str) -> None:
        loi.append(finding(kind, "trung bình", f"Dòng {so_dong}: {tieu_de}", {"tệp": ten_tep, "dòng": so_dong, **bang_chung}, goi_y))

    ten_chung = " ".join(nha_xe.split())
    for stt, row in enumerate(rows[i_hdr + 1:], i_hdr + 2):
        if not any(_chu(c) for c in row):
            continue
        if "tuyen" in cot:
            di, den = tach_tuyen(o(row, "tuyen"))
        else:
            di, den = _chu(o(row, "diem_di")), _chu(o(row, "diem_den"))
        co_gia = any(_chu(row[j]) for j in cot_tai if j < len(row)) if bo_cuc == "ma_tran" else bool(_chu(o(row, "gia")))
        if not (di and den):
            if co_gia:
                bao("freight_route_unread", "không đọc được tuyến, bỏ dòng", stt, {"ô_tuyến": _chu(o(row, "tuyen"))[:80]},
                    "Ghi tuyến dạng \"Điểm đi - Điểm đến\" hoặc tách hai cột.")
            continue
        xe = _chu(o(row, "nha_xe")) or ten_chung
        if not xe:
            bao("freight_carrier_missing", "không biết nhà xe, bỏ dòng", stt, {}, "Điền tên nhà xe khi tải tệp.")
            continue
        phi_tho = o(row, "phi_luu_ca")
        chung: dict[str, Any] = {
            "nha_xe": xe, "diem_di": di, "diem_den": den,
            "don_vi": doc_don_vi(o(row, "don_vi")) if _chu(o(row, "don_vi")) else don_vi_mac_dinh,
            "thue": doc_thue(o(row, "thue")) if _chu(o(row, "thue")) else thue_mac_dinh,
            "phi_luu_ca": doc_phi_cho(phi_tho),
            "gio_ca": doc_gio(o(row, "gio_ca")) if _chu(o(row, "gio_ca")) else gio_ca_mac_dinh,
            "gio_mien_phi": doc_gio(o(row, "gio_mien_phi")) if _chu(o(row, "gio_mien_phi")) else gio_mien_phi_mac_dinh,
            "tu_ngay": doc_ngay(o(row, "tu_ngay")), "den_ngay": doc_ngay(o(row, "den_ngay")),
            "ghi_chu": _chu(o(row, "ghi_chu"))[:300], "nguon": f"{ten_tep}, dòng {stt}" if ten_tep else f"dòng {stt}",
        }
        for truong in ("tu_ngay", "den_ngay"):
            if _chu(o(row, truong)) and chung[truong] is None:
                bao("freight_date_unread", "không đọc được ngày hiệu lực", stt, {"ô": _chu(o(row, truong))[:40]}, "Ghi ngày dạng ngày/tháng/năm.")
        loai = _chu(o(row, "loai_xe"))
        if bo_cuc == "bang_dai":
            tho = o(row, "tai_trong") if "tai_trong" in cot else loai
            tan, cont = doc_tai_trong(tho)
            if (tan, cont) == (None, None) and "tai_trong" in cot:
                tan, cont = doc_tai_trong(loai)
                if _chu(tho):
                    tan, cont = None, None        # có ghi tải trọng mà không đọc được: không lấy số ở cột khác thế vào
            muc = [(o(row, "gia"), tan, cont, _chu(tho))]
        else:
            muc = [(row[j] if j < len(row) else None, t[0], t[1], _chu(rows[i_hdr][j])) for j, t in cot_tai.items()]
        for gia_tho, tan, cont, chu_tai in muc:
            if bo_cuc == "ma_tran" and not _chu(gia_tho):
                continue
            gia = doc_tien(gia_tho)
            if gia is None:
                bao("freight_price_unread", "không đọc được giá", stt, {"ô_giá": _chu(gia_tho)[:40], "tải": chu_tai[:40]},
                    "Ghi giá bằng số đồng; \"liên hệ\" nghĩa là chưa có giá.")
            if tan is None and cont is None:
                bao("freight_load_unread", "không đọc được tải trọng, dòng này không so được", stt, {"ô_tải": chu_tai[:40]},
                    "Ghi dạng \"5 tấn\", \"1T25\" hoặc \"cont 20\".")
            dong.append(DongGia(loai_thung=_loai_thung(loai), tai_tan=tan, container=cont, gia=gia, **chung))
    return {"ok": bool(dong), "bo_cuc": bo_cuc, "dong": [asdict(d) for d in dong], "cot_nhan_duoc": sorted(cot), "findings": sap_xep(loi),
            "ly_do": None if dong else "Nhận ra tiêu đề nhưng không có dòng giá nào."}


def _loai_thung(chu: str) -> str:
    """Giữ chữ gốc, bỏ phần tải trọng và chữ "xe" để "Xe 5T thùng kín" và "thùng kín" là một loại."""
    s = re.sub(r"(?i)\b(xe|tải)\b", " ", chu)
    s = re.sub(r"(?i)\d+(?:[.,]\d+)?\s*(?:tấn|tan|t|kg)(?![^\W\d])\s*\d*", " ", s)
    return " ".join(s.strip(" -,()").split())


def doc_bang_gia_xlsx(du: bytes, sheet: Optional[str] = None, **tuy_chon: Any) -> dict[str, Any]:
    return doc_bang_gia(doc_dong_xlsx(BytesIO(du), sheet, max_rows=TOI_DA_DONG + 40), **tuy_chon)


# ---------------------------------------------------------------------------
# So theo tuyến
# ---------------------------------------------------------------------------
def khoa_dia_danh(ten: str, bi_danh: Optional[dict[str, str]] = None) -> str:
    """Khoá so: bỏ dấu, bỏ tiền tố tỉnh hay thành phố, rồi bí danh tường minh. "KCN", "cảng", "cửa khẩu" GIỮ NGUYÊN vì là nơi khác."""
    s = re.sub(r"[.,]", " ", bo_dau(ten))
    s = " ".join(s.split())
    s = re.sub(r"^(thanh pho|tinh|tp)\s+", "", s)
    them = {" ".join(bo_dau(k).split()): " ".join(bo_dau(v).split()) for k, v in (bi_danh or {}).items()}
    return them.get(s, BI_DANH.get(s, s))


def _khoa_so(d: DongGia, bi_danh: Optional[dict[str, str]]) -> tuple[Any, ...]:
    return (" ".join(bo_dau(d.nha_xe).split()), khoa_dia_danh(d.diem_di, bi_danh), khoa_dia_danh(d.diem_den, bi_danh), d.tai_tan, d.container,
            bo_dau(d.loai_thung), d.don_vi)


def _noi_dung(d: DongGia) -> tuple[Any, ...]:
    return (d.gia, d.thue, d.phi_luu_ca, d.gio_ca, d.gio_mien_phi, d.tu_ngay, d.den_ngay)


def tien_cho(d: DongGia, gio_cho: float) -> tuple[Optional[int], str]:
    """Tiền lưu ca cho `gio_cho` giờ chờ: (đồng, cách tính) hoặc (None, thiếu gì)."""
    if gio_cho <= 0:
        return 0, "không có giờ chờ"
    if d.phi_luu_ca == 0:
        return 0, "bảng ghi không thu phí chờ"
    if d.gio_mien_phi is None:
        return None, "không ghi số giờ miễn phí"
    qua = gio_cho - d.gio_mien_phi
    if qua <= 0:
        return 0, f"trong {d.gio_mien_phi:g} giờ miễn phí"
    if d.phi_luu_ca is None:
        return None, "không ghi phí lưu ca"
    if not d.gio_ca:
        return None, "không ghi một ca dài bao nhiêu giờ"
    so_ca = math.ceil(qua / d.gio_ca - 1e-9)
    return so_ca * d.phi_luu_ca, f"{so_ca} ca × {d.phi_luu_ca:,} đồng".replace(",", ".")


def truoc_thue(so_tien: int, thue: Optional[str]) -> Optional[int]:
    if thue == "chua_gom":
        return so_tien
    if thue in ("gom_8", "gom_10"):
        suat = int(thue.split("_")[1])
        return (so_tien * 200 + (100 + suat)) // (2 * (100 + suat))        # làm tròn nửa lên, toàn số nguyên
    return None


def so_bang_gia(dong: Iterable[dict[str, Any]], *, diem_di: str, diem_den: str, tai_trong: str, loai_thung: str = "", don_vi: str = "chuyen",
                gio_cho: float = 0, ngay: dt.date, bi_danh: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Xếp giá các nhà xe cho một tuyến. Kết quả không phụ thuộc thứ tự dòng vào."""
    if don_vi not in DON_VI:
        raise ValueError(f"đơn vị giá lạ: {don_vi}")
    tan, cont = doc_tai_trong(tai_trong)
    if tan is None and cont is None:
        raise ValueError("Không hiểu tải trọng cần so (ví dụ \"5 tấn\", \"1T25\", \"cont 20\").")
    if not khoa_dia_danh(diem_di, bi_danh) or not khoa_dia_danh(diem_den, bi_danh):
        raise ValueError("Thiếu điểm đi hoặc điểm đến.")
    tat_ca = [DongGia(**d) for d in dong]
    tuyen = (khoa_dia_danh(diem_di, bi_danh), khoa_dia_danh(diem_den, bi_danh))
    cung_tuyen = [d for d in tat_ca if (khoa_dia_danh(d.diem_di, bi_danh), khoa_dia_danh(d.diem_den, bi_danh)) == tuyen
                  and (d.tai_tan, d.container) == (tan, cont)]
    loai_hoi = bo_dau(loai_thung)

    bi_loai: list[dict[str, Any]] = []

    def loai(d: DongGia, ly_do: str) -> None:
        bi_loai.append({**asdict(d), "ly_do": ly_do})

    con: list[DongGia] = []
    for d in cung_tuyen:
        if loai_hoi and d.loai_thung and bo_dau(d.loai_thung) != loai_hoi:
            loai(d, f"loại thùng khác ({d.loai_thung})")
        elif d.den_ngay and d.den_ngay < ngay.isoformat():
            loai(d, f"hết hiệu lực từ sau ngày {d.den_ngay}")
        elif d.tu_ngay and d.tu_ngay > ngay.isoformat():
            loai(d, f"chưa tới ngày hiệu lực {d.tu_ngay}")
        else:
            con.append(d)

    khac_nhau: list[dict[str, Any]] = []
    # Trùng hẳn (kể cả khác tệp nguồn) thì gộp; cùng khoá mà nội dung khác thì loại hết.
    duy_nhat: dict[tuple[Any, ...], DongGia] = {}
    for d in sorted(con, key=lambda x: x.nguon):
        duy_nhat.setdefault((_khoa_so(d, bi_danh), _noi_dung(d)), d)
    mot, nhieu = gom_trung(duy_nhat.values(), lambda x: _khoa_so(x, bi_danh))
    for ds in nhieu.values():
        gia = ", ".join(sorted({"chưa có giá" if x.gia is None else f"{x.gia:,}".replace(",", ".") for x in ds}))
        khac_nhau.append(finding("freight_conflicting_rows", "cao", f"{ds[0].nha_xe}: nhiều dòng khác nhau cho cùng tuyến và tải trọng",
                                 {"giá": gia, "nguồn": [x.nguon for x in ds]}, "Hỏi nhà xe dòng nào đang áp dụng rồi sửa bảng.",
                                 product=ds[0].nha_xe))
        for x in ds:
            loai(x, "nhiều dòng khác nhau cho cùng tuyến, chưa biết dòng nào đúng")

    nhom: dict[str, dict[str, Any]] = {}
    for d in mot.values():
        khoa_thung = bo_dau(d.loai_thung)
        n = nhom.setdefault(khoa_thung, {"loai_thung": d.loai_thung or "không ghi", "xep_hang": [], "chua_so_duoc": []})
        cho, cach = tien_cho(d, gio_cho)
        ly_do: list[str] = []
        if loai_hoi and not d.loai_thung:
            ly_do.append("không ghi loại thùng")
        if d.don_vi is None:
            ly_do.append("không rõ giá tính theo chuyến, tấn hay km")
        elif d.don_vi != don_vi:
            ly_do.append(f"giá tính theo {d.don_vi}, đang so theo {don_vi}")
        if d.gia is None:
            ly_do.append("chưa có giá")
        elif d.don_vi == "chuyen" and d.gia < GIA_NHO_BAT_THUONG:
            ly_do.append("giá nhỏ bất thường, có thể bảng ghi theo nghìn đồng")
        if d.thue not in THUE:
            ly_do.append("không rõ giá đã gồm thuế hay chưa" if d.thue is None else "giá đã gồm thuế nhưng không ghi mức")
        if cho is None:
            ly_do.append(cach)
        muc: dict[str, Any] = {**asdict(d), "tien_cho": cho, "cach_tinh_cho": cach, "tong_truoc_thue": None, "cuoc_truoc_thue": None}
        if not ly_do and d.gia is not None and cho is not None:
            cuoc, phi = truoc_thue(d.gia, d.thue), truoc_thue(cho, d.thue)
            assert cuoc is not None and phi is not None      # đã kiểm d.thue ở trên
            muc.update(cuoc_truoc_thue=cuoc, tong_truoc_thue=cuoc + phi)
            muc["ghi_chu_tinh"] = [x for x, co in (("Phí lưu ca hiểu cùng chế độ thuế với giá cước.", phi > 0 and d.thue != "chua_gom"),
                                                   ("Bảng không ghi ngày hiệu lực.", not (d.tu_ngay or d.den_ngay))) if co]
            n["xep_hang"].append(muc)
        else:
            muc["ly_do"] = ly_do
            n["chua_so_duoc"].append(muc)

    for n in nhom.values():
        n["xep_hang"].sort(key=lambda m: (m["tong_truoc_thue"], bo_dau(m["nha_xe"])))
        hang, truoc = 0, None
        for i, m in enumerate(n["xep_hang"], 1):
            if m["tong_truoc_thue"] != truoc:
                hang, truoc = i, m["tong_truoc_thue"]
            m["hang"] = hang
        n["chua_so_duoc"].sort(key=lambda m: (bo_dau(m["nha_xe"]), m["nguon"]))

    co_tuyen = sorted({f"{d.diem_di} → {d.diem_den}" for d in tat_ca})
    return {
        "ok": True, "ngay_so": ngay.isoformat(), "gio_cho": gio_cho, "don_vi": don_vi, "tai_tan": tan, "container": cont,
        "nhom": [nhom[k] for k in sorted(nhom)], "bi_loai": sorted(bi_loai, key=lambda m: (bo_dau(m["nha_xe"]), m["nguon"])),
        "findings": sap_xep(khac_nhau), "so_dong_cung_tuyen": len(cung_tuyen), "cac_tuyen_co_trong_bang": co_tuyen[:300],
        "luu_y": [
            "So trên giá trước thuế cộng phí lưu ca theo số giờ chờ đã nhập; chưa gồm phụ phí khác (cầu đường, bốc xếp, nhiên liệu) nếu bảng tách riêng.",
            "Địa danh khớp đúng chữ (không phân biệt dấu): tên cũ và tên mới sau sáp nhập là hai tuyến cho tới khi người dùng khai bí danh.",
            "Giá rẻ nhất chưa phải nhà xe nên chọn: xem thêm công nợ, đúng hẹn, loại xe thực tế.",
        ],
    }
