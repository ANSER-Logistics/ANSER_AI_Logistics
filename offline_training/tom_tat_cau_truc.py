"""
offline_training/tom_tat_cau_truc.py — in BỐ CỤC của tệp khách gửi, không in giá trị nào.

    python offline_training/tom_tat_cau_truc.py <tệp> [<tệp> ...] [--ra tom_tat.txt]

Dùng khi: cần viết bộ đọc cho bảng tồn kho, bảng giá nhà xe hay XML hoá đơn mà số liệu thật không được vào công cụ AI nào (R2).
NGƯỜI có quyền xem dữ liệu chạy trên máy của mình, đọc lại bản tóm tắt, rồi mới đưa vào repo tài liệu riêng.

In ra: số trang, số dòng và cột, vị trí dòng tiêu đề, tên cột ĐÃ CHE, kiểu dữ liệu từng cột (đếm theo loại), ô gộp, kiểu bố cục đoán được;
với XML: tên thẻ, tên thuộc tính, số lần xuất hiện, loại giá trị, phiên bản định dạng.

Cách che: một ô tiêu đề chỉ giữ những CỤM TỪ có trong danh sách thuật ngữ kế toán, vận tải (`CUM_TU`) và loại xe/trọng tải; chữ khác thành "…", chữ số thành "#".
Không bao giờ in: tên tệp, nội dung ô dữ liệu, dòng phía trên tiêu đề, nội dung thẻ và giá trị thuộc tính XML, chú thích, thông điệp lỗi hay cảnh báo
của thư viện (lúc đọc tệp mọi đường in bị chặn).

Giới hạn: một tên riêng ghép HOÀN TOÀN từ thuật ngữ trong danh sách sẽ lọt, và tên thẻ XML tự đặt được in nguyên. Vì vậy người chạy phải đọc lại.
Chỉ đọc; không gọi mạng; không import mã khác của dự án.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import logging
import re
import sys
import unicodedata
import warnings
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Iterator, NoReturn, Sequence

TOI_DA_BYTE = 20 * 1024 * 1024
TOI_DA_DONG = 200_000
TIM_TIEU_DE_TRONG = 30
TOI_DA_THE_XML = 300

CUM_TU = """
stt|số tt|mã|mã số|mã số thuế|mst|mã hàng|mã vthh|mã khách hàng|mã nhà cung cấp|mã kho|tên|tên hàng|tên hàng hoá|tên hàng hóa|tên vật tư|tên khách hàng|
tên nhà cung cấp|tên nhà xe|tên kho|đơn vị|đơn vị tính|đơn vị tính chính|đvt|quy cách|quy cách đóng gói|đóng gói|nhóm|nhóm vthh|nhóm vật tư|nhóm hàng|loại|
loại xe|loại hàng|hàng hoá|hàng hóa|dịch vụ|vật tư|vthh|kho|tồn|tồn kho|tồn đầu|tồn cuối|đầu kỳ|cuối kỳ|trong kỳ|kỳ|nhập|xuất|nhập kho|xuất kho|
nhập trong kỳ|xuất trong kỳ|số|số lượng|sl|giá|giá trị|giá trị tồn|đơn giá|đơn giá bq|bình quân|đơn giá bình quân|giá vốn|giá bán|giá mua|giá cước|cước|
cước phí|cước vận chuyển|thành tiền|tiền|tổng|cộng|tổng cộng|tổng tiền|thuế|thuế suất|thuế gtgt|gtgt|vat|giảm|giảm thuế|giảm thuế suất|thuế suất thuế gtgt|
tiền thuế|chưa vat|đã gồm vat|bao gồm|chưa bao gồm|ghi chú|ngày|tháng|năm|quý|từ|đến|đi|từ ngày|đến ngày|hiệu lực|áp dụng|thời gian|địa chỉ|điện thoại|
số điện thoại|email|công nợ|dư nợ|số dư|khách hàng|nhà cung cấp|ncc|nhà xe|tuyến|tuyến đường|điểm đi|điểm đến|nơi đi|nơi đến|điểm đầu|điểm cuối|
khoảng cách|km|trọng tải|tải trọng|tấn|kg|lít|khối|m3|thùng|container|cont|feet|phí|phụ phí|phí lưu ca|lưu ca|phí chờ|phí bốc xếp|bốc xếp|vận chuyển|
vận tải|chuyến|đêm|bãi|đồng|vnd|vnđ|hạn|hạn thanh toán|thanh toán|đã thanh toán|còn lại|còn nợ|hợp đồng|chiết khấu|tỷ lệ|danh sách|bảng|bảng giá|báo giá|
báo cáo|tổng hợp|chi tiết|sổ|sổ chi tiết|bán hàng|mua hàng|chứng từ|số chứng từ|ngày chứng từ|hoá đơn|hóa đơn|số hoá đơn|số hóa đơn|ký hiệu|mẫu số|
diễn giải|doanh thu|đại diện|liên hệ|trạng thái|và|của|theo
"""
_CUM = {tuple(c.split()) for c in CUM_TU.replace("\n", "").split("|") if c.strip()}
_DAI_NHAT = max(len(c) for c in _CUM)

# Trọng tải và loại xe giữ nguyên cả con số: đó là cấu trúc bảng giá, không phải số liệu của khách.
_XE = r"(?:cont(?:ainer)?\s*(?:20|40|45)\b|\d{1,2}t\d{1,2}\b|\d{1,2}(?:[.,]\d{1,2})?\s*(?:tấn|feet|ft|t|m3|m³|['’])(?![^\W\d_]))"
_TACH = re.compile(rf"(?P<xe>(?<![\d.,]){_XE})|(?P<chu>[^\W\d_]+\d?)|(?P<so>\d+)|(?P<dau>[()/\-–+,.:;%*&])", re.I)


def che(o: Any) -> str:
    """Bản đã che của một ô tiêu đề hay tên trang: giữ thuật ngữ trong `CUM_TU` và loại xe, chữ khác thành "…", chữ số thành "#"."""
    van = unicodedata.normalize("NFC", str(o)).lower()
    manh = [(m.lastgroup, m.group(0)) for m in _TACH.finditer(van)]
    ra: list[str] = []
    i = 0
    while i < len(manh):
        loai, chu = manh[i]
        if loai == "chu":
            for dai in range(min(_DAI_NHAT, len(manh) - i), 0, -1):
                nhom = manh[i:i + dai]
                if all(k == "chu" for k, _ in nhom) and tuple(t for _, t in nhom) in _CUM:
                    ra.append(" ".join(t for _, t in nhom))
                    i += dai
                    break
            else:
                if not ra or ra[-1] != "…":
                    ra.append("…")
                i += 1
            continue
        ra.append(" ".join(chu.split()) if loai == "xe" else "#" if loai == "so" else chu)
        i += 1
    return re.sub(r"\s+([),.:;%])", r"\1", " ".join(ra)).replace("( ", "(")


def _trong(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def loai_gia_tri(v: Any) -> str:
    if _trong(v):
        return "trống"
    if isinstance(v, bool):
        return "đúng/sai"
    if isinstance(v, (int, float)):
        return "số"
    if isinstance(v, (datetime, date, time)):
        return "ngày"
    s = str(v).strip()
    if re.fullmatch(r"\d{1,4}[/-]\d{1,2}[/-]\d{1,4}", s):
        return "ngày dạng chữ"
    if re.fullmatch(r"[-(]?\d[\d., ]*\)?\s*(?:đ|vnd|vnđ|%)?", s, re.I):
        return "số dạng chữ"
    return "chữ"


def _cot(i: int) -> str:
    ten = ""
    i += 1
    while i:
        i, du = divmod(i - 1, 26)
        ten = chr(65 + du) + ten
    return ten


def _nhan_ra(dong: Sequence[Any]) -> tuple[int, bool]:
    """(số ô tiêu đề có ít nhất một thuật ngữ hay loại xe, mọi ô có chữ đều là chữ và được nhận ra trọn vẹn)."""
    co = [v for v in dong if not _trong(v)]
    che_o = [che(v) for v in co]
    so = sum(1 for c in che_o if re.search(r"[^\W\d_]", c))
    tron = bool(co) and all(isinstance(v, str) for v in co) and all("…" not in c and "#" not in c for c in che_o)
    return so, tron


def tim_tieu_de(dong: Sequence[Sequence[Any]]) -> tuple[int, int] | None:
    """
    (chỉ số dòng tiêu đề đầu, số dòng tiêu đề), hoặc None nếu 30 dòng đầu không có dòng nào chứa từ hai ô nhận ra được.
    Chọn dòng có NHIỀU ô nhận ra trọn vẹn nhất (bằng nhau thì dòng trên), để dòng phụ đề kiểu "Kho: … | Từ ngày …" không bị coi là tên cột.
    """
    ung_vien: list[tuple[int, int, int]] = []
    for i, d in enumerate(dong[:TIM_TIEU_DE_TRONG]):
        chu = [v for v in d if not _trong(v)]
        if len(chu) >= 2 and all(isinstance(v, str) for v in chu) and (so := _nhan_ra(d)[0]) >= 2:
            ung_vien.append((sum(1 for v in chu if _nhan_ra([v])[1]), so, -i))
    if not ung_vien:
        return None
    i = -max(ung_vien)[2]
    cac_dong = {-u[2] for u in ung_vien}
    # Dòng tiêu đề phụ ("Số lượng | Giá trị" lặp bốn lần) có thể nhiều ô hơn dòng chính: lùi lên khi dòng trên cũng nhận ra trọn vẹn.
    while i - 1 in cac_dong and _nhan_ra(dong[i - 1])[1]:
        i -= 1
    n = 1
    while n < 3 and i + n < len(dong) and _nhan_ra(dong[i + n])[1]:
        n += 1
    return i, n


def doan_bo_cuc(tieu_de: Sequence[str]) -> str:
    gop = " | ".join(tieu_de)
    if len([c for c in tieu_de if re.search(rf"(?<![\d.,]){_XE}", c, re.I)]) >= 3:
        return "ma trận: mỗi cột một trọng tải hay loại xe"
    if "đầu kỳ" in gop and "cuối kỳ" in gop:
        return "tổng hợp nhập, xuất, tồn"
    if ("tuyến" in gop or ("điểm đi" in gop and "điểm đến" in gop) or ("nơi đi" in gop and "nơi đến" in gop)) and ("giá" in gop or "cước" in gop):
        return "bảng dài: mỗi dòng một tuyến và giá"
    if "mã" in gop and "tên" in gop:
        return "danh sách theo mã và tên"
    return "chưa nhận ra"


def tom_tat_bang(dong: list[list[Any]], o_gop: Sequence[str] = ()) -> list[str]:
    so_cot = max((len(d) for d in dong), default=0)
    ra = [f"  {len(dong)} dòng × {so_cot} cột; {len(o_gop)} vùng ô gộp"]
    vt = tim_tieu_de(dong)
    if vt is None:
        ra.append("  Không nhận ra dòng tiêu đề trong 30 dòng đầu: người chạy ghi tay tên cột (không chép số liệu).")
        return ra
    dau, n = vt
    ra.append(f"  Dòng phía trên tiêu đề: {dau} (không in nội dung)")
    tat_ca: list[str] = []
    for j in range(dau, dau + n):
        o = [f"[{_cot(c)}] {che(v)}" for c, v in enumerate(dong[j]) if not _trong(v)]
        tat_ca += [che(v) for v in dong[j] if not _trong(v)]
        ra.append(f"  Tiêu đề, dòng {j + 1}: " + " | ".join(o))
    gop_tieu_de = [r for r in o_gop if (m := re.match(r"[A-Z]+(\d+)", r)) and int(m.group(1)) <= dau + n]
    if gop_tieu_de:
        ra.append("  Ô gộp ở vùng đầu trang: " + ", ".join(gop_tieu_de[:40]))
    du_lieu = [d for d in dong[dau + n:] if any(not _trong(v) for v in d)]
    trong_xen = len(dong) - dau - n - len(du_lieu)
    tong = sum(1 for d in du_lieu if any(isinstance(v, str) and re.match(r"\s*(tổng|cộng)\b", unicodedata.normalize("NFC", v), re.I) for v in d[:3]))
    ra.append(f"  Dữ liệu: {len(du_lieu)} dòng; {trong_xen} dòng trống; {tong} dòng tổng/cộng")
    for c in range(so_cot):
        dem = Counter(loai_gia_tri(d[c] if c < len(d) else None) for d in du_lieu)
        if du_lieu and dem["trống"] < len(du_lieu):
            ra.append(f"    cột {_cot(c)}: " + ", ".join(f"{k} {v}" for k, v in dem.most_common()))
    ra.append(f"  Bố cục đoán: {doan_bo_cuc(tat_ca)}")
    return ra


def tom_tat_xlsx(du: bytes) -> list[str]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(du), data_only=True)
    ra = [f"{len(wb.worksheets)} trang"]
    for i, ws in enumerate(wb.worksheets, 1):
        ra.append(f" Trang {i}, tên đã che: \"{che(ws.title)}\"; trạng thái: {ws.sheet_state}")
        if ws.max_row > TOI_DA_DONG:
            ra.append(f"  Quá {TOI_DA_DONG} dòng, không đọc.")
            continue
        dong = [list(d) for d in ws.iter_rows(values_only=True)]
        while dong and all(_trong(v) for v in dong[-1]):
            dong.pop()
        ra += tom_tat_bang(dong, sorted(str(r) for r in ws.merged_cells.ranges))
    return ra


def _giai_ma(du: bytes) -> tuple[str, str]:
    if du[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return du.decode("utf-16"), "utf-16"
    for ten in ("utf-8-sig", "cp1258"):
        try:
            return du.decode(ten), ten
        except UnicodeDecodeError:
            continue
    return du.decode("latin-1"), "không rõ"


def tom_tat_csv(du: bytes) -> list[str]:
    van, ma_hoa = _giai_ma(du)
    dau = van[:20_000]
    ngan = max(",;\t|", key=dau.count)
    dong: list[list[Any]] = [list(d) for d in csv.reader(io.StringIO(van), delimiter=ngan)]
    return [f"mã hoá {ma_hoa}; dấu ngăn {ngan!r}"] + tom_tat_bang(dong[:TOI_DA_DONG])


def _ten_the(t: str) -> str:
    t = t.rsplit("}", 1)[-1]
    return t if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\-]{0,30}", t) else "…"


def tom_tat_xml(du: bytes) -> list[str]:
    if du[:2] not in (b"\xff\xfe", b"\xfe\xff") and b"\x00" in du[:400]:
        return ["Mã hoá lạ (có byte 0 mà không có dấu BOM): không đọc."]
    van = _giai_ma(du)[0].lower()
    if "<!doctype" in van or "<!entity" in van:
        return ["Tệp khai DOCTYPE hay ENTITY: không đọc (hoá đơn điện tử không cần hai khai báo này)."]
    goc = ET.fromstring(du)  # noqa: S314 — đã từ chối DOCTYPE/ENTITY ở trên
    so: Counter[str] = Counter()
    thuoc_tinh: dict[str, set[str]] = {}
    kieu: dict[str, Counter[str]] = {}
    phien_ban: set[str] = set()
    hang = [(goc, _ten_the(goc.tag))]
    while hang:
        the, duong = hang.pop()
        so[duong] += 1
        thuoc_tinh.setdefault(duong, set()).update(_ten_the(k) for k in the.attrib)
        if len(the) == 0:
            kieu.setdefault(duong, Counter())[loai_gia_tri(the.text)] += 1
            if the.tag.rsplit("}", 1)[-1] == "PBan" and re.fullmatch(r"\s*\d{1,2}(\.\d{1,3}){0,3}\s*", the.text or ""):
                phien_ban.add((the.text or "").strip())
        hang.extend((con, f"{duong}/{_ten_the(con.tag)}") for con in reversed(list(the)))
    ra = [f"XML; phiên bản định dạng (thẻ PBan): {', '.join(sorted(phien_ban)) or 'không thấy'}", f"{len(so)} đường thẻ khác nhau"]
    for duong in list(so)[:TOI_DA_THE_XML]:
        dong = f"  {duong} ×{so[duong]}"
        if thuoc_tinh[duong]:
            dong += f" [thuộc tính: {', '.join(sorted(thuoc_tinh[duong]))}]"
        if duong in kieu:
            dong += " → " + ", ".join(f"{k} {v}" for k, v in kieu[duong].most_common())
        ra.append(dong)
    if len(so) > TOI_DA_THE_XML:
        ra.append(f"  … còn {len(so) - TOI_DA_THE_XML} đường thẻ")
    return ra


BO_DOC = {".xlsx": tom_tat_xlsx, ".xlsm": tom_tat_xlsx, ".csv": tom_tat_csv, ".xml": tom_tat_xml}
DUOI_BIET = {*BO_DOC, ".xls", ".pdf", ".docx", ".doc", ".jpg", ".jpeg", ".png", ".txt", ".zip"}


@contextlib.contextmanager
def _im_lang() -> Iterator[None]:
    """
    Chặn MỌI đường in trong lúc thư viện đọc tệp: cảnh báo của openpyxl chép giá trị ô ("serial value 987654321 is outside the limits for dates")
    và tên trang ra stderr. Gồm cảnh báo, stdout, stderr và log; trả lại như cũ khi xong.
    """
    muc_log = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            warnings.simplefilter("ignore")
            yield
    finally:
        logging.disable(muc_log)


def tom_tat_tep(duong: Path, thu_tu: int) -> list[str]:
    duoi = duong.suffix.lower()
    dau = f"TỆP {thu_tu} ({duoi if duoi in DUOI_BIET else 'đuôi khác'})"
    try:
        co = duong.stat().st_size
        if duoi not in BO_DOC:
            ghi = " Mở bằng Excel rồi lưu thành .xlsx." if duoi == ".xls" else ""
            return [f"{dau}: chưa đọc được loại này ({co // 1024} KB).{ghi}"]
        if co > TOI_DA_BYTE:
            return [f"{dau}: quá {TOI_DA_BYTE // (1024 * 1024)} MB, không đọc."]
        with _im_lang():
            noi_dung = BO_DOC[duoi](duong.read_bytes())
        return [f"{dau}: {co // 1024} KB"] + noi_dung
    except Exception as e:  # noqa: BLE001 — thông điệp lỗi của thư viện có thể chép nội dung ô hay tên tệp: chỉ in loại lỗi
        return [f"{dau}: không đọc được ({type(e).__name__})."]


class _ThamSo(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # lời lỗi mặc định chép lại đối số, tức tên tệp
        self.exit(2, "Sai tham số. Dùng: python offline_training/tom_tat_cau_truc.py <tệp> [<tệp> ...] [--ra tom_tat.txt]\n")


def main(argv: Sequence[str] | None = None) -> int:
    ap = _ThamSo(description="In bố cục tệp khách gửi, không in giá trị.")
    ap.add_argument("tep", nargs="+")
    ap.add_argument("--ra", help="ghi kết quả vào tệp này (UTF-8)")
    a = ap.parse_args(argv)
    ra = ["BẢN TÓM TẮT CẤU TRÚC. Đọc lại trước khi gửi: không được có tên người, tên công ty, tên nhà xe, tuyến đường hay số liệu.", ""]
    for i, t in enumerate(a.tep, 1):
        ra += tom_tat_tep(Path(t), i) + [""]
    van = "\n".join(ra)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.ra:
        try:
            Path(a.ra).write_text(van, encoding="utf-8")
        except OSError as e:
            print(f"Không ghi được tệp ra ({type(e).__name__}). Kiểm lại thư mục đích.")
            return 1
        print("Đã ghi bản tóm tắt. Mở ra đọc lại trước khi gửi.")
    else:
        print(van)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
