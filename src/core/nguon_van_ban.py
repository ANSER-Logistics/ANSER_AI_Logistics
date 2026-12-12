"""
src/core/nguon_van_ban.py — đọc danh sách văn bản mới từ hai nguồn công khai và TỰ BÁO khi không còn tin được.

Hàm thuần, không gọi mạng (tải trang ở `theo_doi_van_ban`). Không kết luận nghĩa vụ, không tóm tắt: chỉ chép số hiệu, ngày, trích yếu và
đường dẫn như nguồn ghi. Người đọc văn bản gốc.

HAI NGUỒN (đo 30/11/2026)
    - `cong_van_ban` (vanban.chinhphu.vn): nhanh (đã có văn bản ký hôm trước). Là bảng HTML, đổi giao diện là hỏng: phải kêu, không được trả danh sách rỗng
      như thể "không có gì mới". Trang đầu có 50 dòng xếp theo NGÀY KÝ, nên văn bản đăng muộn mang ngày ký cũ rơi xuống trang sau: đọc nhiều trang
      (đo 07/12/2026: một lượt chỉ đọc trang đầu bỏ sót 6 văn bản mới).
    - `cong_bao` (congbao.chinhphu.vn, RSS "văn bản được ban hành mới nhất"): bản đăng chính thức nhưng CHẬM — trên 47 văn bản đăng Công báo trong
      tháng 11/2026, ngày ký đến ngày lên Công báo: ít nhất 4, trung vị 11, nhiều nhất 23 ngày; có nghị định hiệu lực ngay ngày ký. Dùng làm lưới thứ hai.

GIỚI HẠN: chỉ văn bản hai trang này đăng. Công văn hướng dẫn, quyết định của địa phương và hạn nộp do cơ quan cấp tỉnh đặt có thể không xuất hiện.
Im lặng ở đây KHÔNG có nghĩa là "không có quy định mới".
"""

from __future__ import annotations

import datetime as dt
import html
import re
import unicodedata
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Iterable, Optional
from urllib.parse import urlencode, urljoin

from src.core.xml_an_toan import doc_xml

CONG_VAN_BAN, CONG_BAO = "cong_van_ban", "cong_bao"
GOC = {CONG_VAN_BAN: "https://vanban.chinhphu.vn/", CONG_BAO: "https://congbao.chinhphu.vn/cac-van-ban-moi-ban-hanh.rss"}
# Văn bản mới nhất của nguồn ký cách quá ngần này ngày thì nghi nguồn đứng. Cổng văn bản: cuối tuần; nghỉ Tết sẽ kêu, chấp nhận.
# Công báo: trễ đăng trung vị 11 ngày nên ngưỡng rộng hơn.
CU_QUA_NGAY = {CONG_VAN_BAN: 4, CONG_BAO: 14}

# CHỈ là gợi ý sắp lên đầu cho doanh nghiệp thương mại và vận tải nhỏ. Không bao giờ dùng để bỏ văn bản. So có dấu: bỏ dấu thì "thuê" thành "thuế".
_TU_KHOA = ("thuế", "hoá đơn", "hóa đơn", "kế toán", "kiểm toán", "lệ phí", "bảo hiểm xã hội", "bảo hiểm y tế", "bảo hiểm thất nghiệp", "lao động",
            "tiền lương", "xử phạt", "doanh nghiệp", "hộ kinh doanh", "vận tải", "đường bộ", "hải quan", "xuất khẩu", "nhập khẩu", "thiên tai",
            "khám sức khỏe", "khám sức khoẻ", "vệ sinh lao động", "phòng cháy", "xăng dầu", "dầu nhờn",
            "không dùng tiền mặt")      # điều kiện khấu trừ thuế; lượt đo 09/12/2026 bỏ sót nghị định về việc này
_CO_QUAN_LIEN_QUAN = ("-BTC",)      # văn bản của Bộ Tài chính (thuế, kế toán, phí)
# Chữ Kirin trông y hệt chữ Latinh, gặp thật trong số hiệu trên cổng văn bản ngày 30/11/2026 ("BNNMТ"): không đổi thì hai nguồn thành hai văn bản.
_CHU_GIONG = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")


@dataclass(frozen=True)
class VanBan:
    nguon: str
    so_hieu: str
    ngay_ban_hanh: dt.date
    trich_yeu: str
    url: str

    def __post_init__(self) -> None:
        # Người đọc chép số hiệu đi tra: còn chữ Kirin thì tra không ra.
        object.__setattr__(self, "so_hieu", self.so_hieu.translate(_CHU_GIONG))

    @property
    def khoa(self) -> str:
        """Nhận ra cùng một văn bản ở hai nguồn: số hiệu (bỏ dấu Đ, đổi `/` thành `-`) và ngày ký."""
        so = unicodedata.normalize("NFC", self.so_hieu).upper().replace("Đ", "D").translate(_CHU_GIONG)
        return f"{re.sub(r'[^A-Z0-9]+', '-', so).strip('-')}|{self.ngay_ban_hanh.isoformat()}"

    @property
    def co_the_lien_quan(self) -> bool:
        chu = unicodedata.normalize("NFC", self.trich_yeu).casefold()
        return any(t in chu for t in _TU_KHOA) or any(c in self.so_hieu.upper() for c in _CO_QUAN_LIEN_QUAN)


def _gon(s: str) -> str:
    return " ".join(unicodedata.normalize("NFC", s).split())


def _ngay_vn(s: str) -> Optional[dt.date]:
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s.strip())
    try:
        return None if m is None else dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Cổng văn bản Chính phủ (HTML)
# ---------------------------------------------------------------------------
class _BangVanBan(HTMLParser):
    """Đọc bảng `class="... search-result"`: mỗi hàng lấy `span.code`, `span.issued-date`, `span.substract` và liên kết có `docid`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sau = 0                                    # độ sâu bảng, 0 = ngoài bảng kết quả
        self.hang: Optional[dict[str, str]] = None
        self.o: Optional[str] = None
        self.long = 0                                   # số <span> lồng trong ô đang đọc
        self.cac_hang: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        a = {k: v or "" for k, v in attrs}
        lop = a.get("class", "").split()
        if tag == "table" and (self.sau or "search-result" in lop):
            self.sau += 1
        if not self.sau:
            return
        if tag == "tr" and self.sau == 1:
            self.hang = None if "grid-pager" in lop else {}      # hàng chuyển trang không phải văn bản
        elif self.hang is not None:
            if tag == "td":
                self.hang["co_o"] = "1"
            elif tag == "a" and "docid=" in a.get("href", ""):
                self.hang.setdefault("url", a["href"])
            elif tag == "span" and self.o:
                self.long += 1
            elif tag == "span":
                for ten in ("code", "issued-date", "substract"):
                    if ten in lop and ten not in self.hang:
                        self.o, self.long = ten, 0
                        self.hang[ten] = ""

    def handle_endtag(self, tag: str) -> None:
        if not self.sau:
            return
        if tag == "span":
            if self.long:
                self.long -= 1
            else:
                self.o = None
        elif tag == "tr" and self.sau == 1 and self.hang is not None:
            if "co_o" in self.hang:                     # hàng tiêu đề chỉ có <th>
                self.cac_hang.append(self.hang)
            self.hang = None
        elif tag == "table":
            self.sau -= 1

    def handle_data(self, data: str) -> None:
        if self.hang is not None and self.o:
            self.hang[self.o] += data


def doc_cong_van_ban(trang: str) -> tuple[list[VanBan], int]:
    """(văn bản đọc được, số hàng KHÔNG đọc được). Hàng thiếu số hiệu, ngày, trích yếu hay liên kết không được lặng lẽ bỏ qua."""
    p = _BangVanBan()
    p.feed(trang)
    p.close()
    ra, hong = [], 0
    for h in p.cac_hang:
        so, ngay, trich = _gon(h.get("code", "")), _ngay_vn(h.get("issued-date", "")), _gon(h.get("substract", ""))
        url = urljoin(GOC[CONG_VAN_BAN], h.get("url", ""))
        if so and ngay and trich and h.get("url") and url.startswith(GOC[CONG_VAN_BAN]):
            ra.append(VanBan(CONG_VAN_BAN, so, ngay, trich, url))
        else:
            hong += 1
    return ra, hong


_NUT_TRANG = re.compile(r"__doPostBack\('([^']*grvDocument)','Page\$\d+'\)")
_TRUONG_AN = re.compile(r'<input type="hidden" name="([^"]+)"(?: id="[^"]*")? value="([^"]*)"')


def du_lieu_trang(trang_1: str, so: int) -> Optional[bytes]:
    """Thân POST xin trang `so` (phân trang ASP.NET): gửi lại đúng các trường ẩn của trang đầu. None khi trang không có nút phân trang."""
    m = _NUT_TRANG.search(html.unescape(trang_1))
    if m is None:
        return None
    truong = {k: html.unescape(v) for k, v in _TRUONG_AN.findall(trang_1)}
    truong["__EVENTTARGET"], truong["__EVENTARGUMENT"] = m.group(1), f"Page${so}"
    return urlencode(truong).encode("utf-8")


def doc_ngay_hieu_luc(trang_chi_tiet: str) -> Optional[dt.date]:
    """
    Ngày hiệu lực CHUNG ghi trên trang một văn bản (cổng văn bản: "Ngày có hiệu lực"; Công báo: "Ngày hiệu lực").

    None khi trang không ghi, ghi sai khuôn, hay ghi nhiều ngày khác nhau (KHÔNG suy ra từ ngày ký). Từng điều khoản có thể có ngày riêng.
    """
    chu = html.unescape(re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", trang_chi_tiet, flags=re.S))
    chu = " ".join(unicodedata.normalize("NFC", chu).split())
    cac = {_ngay_vn(x) for x in re.findall(r"Ngày (?:có )?hiệu lực\s*:?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", chu)}
    return cac.pop() if len(cac) == 1 else None


# ---------------------------------------------------------------------------
# Công báo (RSS)
# ---------------------------------------------------------------------------
_SLUG = re.compile(r"-so-([a-z0-9-]+)-\d+\.htm$")


def doc_rss_cong_bao(du: bytes) -> tuple[list[VanBan], int]:
    """
    (văn bản đọc được, số mục KHÔNG đọc được).

    Nguồn cấp để trống tiêu đề; số hiệu chỉ có trong đường dẫn, không dấu ("416-2026-ND-CP"). Giữ nguyên dạng đó, không đoán lại dấu.
    """
    ra, hong = [], 0
    for muc in doc_xml(du.lstrip(b"\xef\xbb\xbf \r\n\t")).iter("item"):
        con = {c.tag: _gon(c.text or "") for c in muc}
        url, trich = con.get("link", ""), con.get("description", "")
        m = _SLUG.search(url)
        try:
            ngay: Optional[dt.date] = parsedate_to_datetime(con.get("pubDate", "")).date()
        except (TypeError, ValueError):
            ngay = None
        if m and ngay and trich and url.startswith("https://congbao.chinhphu.vn/"):
            ra.append(VanBan(CONG_BAO, m.group(1).upper(), ngay, trich, url))
        else:
            hong += 1
    return ra, hong


# ---------------------------------------------------------------------------
# Còn tin được không, và cái gì mới
# ---------------------------------------------------------------------------
def kiem_nguon(nguon: str, ds: list[VanBan], so_hong: int, da_thay: Iterable[str], hom_nay: dt.date) -> list[str]:
    """Danh sách lý do KHÔNG tin được lượt đọc này; rỗng là ổn."""
    ly_do = []
    if not ds:
        return [f"Không đọc được văn bản nào ({so_hong} dòng hỏng): trang có thể đã đổi cấu trúc."]
    if so_hong:
        ly_do.append(f"{so_hong} dòng không đọc được: có thể sót văn bản.")
    moi_nhat = max(v.ngay_ban_hanh for v in ds)
    if (hom_nay - moi_nhat).days > CU_QUA_NGAY[nguon]:
        ly_do.append(f"Văn bản mới nhất ký ngày {moi_nhat.isoformat()}, cũ quá {CU_QUA_NGAY[nguon]} ngày: nguồn có thể đứng.")
    cu = set(da_thay)
    if cu and not any(v.khoa in cu for v in ds):
        ly_do.append("Không dòng nào trùng lần đọc trước: có thể đã sót văn bản giữa hai lần. Mở trang nguồn xem các trang sau.")
    return ly_do
