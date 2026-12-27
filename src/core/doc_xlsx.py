"""
src/core/doc_xlsx.py — MỘT chỗ mở file .xlsx và đọc dòng (R4).

Trước đây có ba bản: `inventory_import._rows_from_workbook` (gom lỗi openpyxl về `ValueError`),
còn `partner_import._rows_from_workbook` và `vat_catalog._rows` gọi thẳng `openpyxl.load_workbook`.
File hỏng, file rỗng hay tên sheet không tồn tại làm hai endpoint sau trả **500** thay vì 422
(issue #36): `BadZipFile`, `KeyError`... rơi ra ngoài vì tầng HTTP chỉ bắt `ValueError` và
`RuntimeError`. Ba bản chép tay là đúng thứ R4 cấm; bản đúng duy nhất là bản của inventory.
"""

from __future__ import annotations

import logging
import re
from io import BytesIO
from typing import Any, Optional
from zipfile import BadZipFile, ZipFile

from src.core.utils import loai_loi

logger = logging.getLogger("projecta.core.doc_xlsx")

# Trần dòng của MỘT bảng danh mục/tổng hợp (tồn kho, đối tác, hàng hoá). Một định nghĩa cho cả ba importer (R4). Đo 04/12/2026 (#210): tệp
# 5,15 MB chứa 200.000 dòng; đọc hết rồi mới cắt mất khoảng 10 giây CPU mỗi lượt, còn dừng ở dòng 50.001 thì khoảng 4 giây.
TRAN_DONG_BANG_DANH_MUC = 50_000


def doc_dong_xlsx(
    source: Any, sheet: Optional[str], *, max_rows: Optional[int] = None
) -> list[list[Any]]:
    """
    openpyxl -> list[list]. Nhận cả đường dẫn lẫn đối tượng file (BytesIO).

    Mọi lỗi do FILE (hỏng, cụt, thiếu sheet, quá dài) là `ValueError` — tầng HTTP trả 422 kèm
    lời khuyên dùng được. Thiếu thư viện là `RuntimeError` (lỗi cài đặt, không phải lỗi file).

    `max_rows` đặt thì vượt trần là LỖI chứ không cắt bớt: một bảng bị cắt cụt vẫn đọc trót
    lọt và vẫn ra kết quả kiểm, nhưng thiếu dòng, nên "không phát hiện lỗi" lại có nghĩa là
    "chưa nhìn hết". `None` = không giới hạn ở tầng đọc (người gọi tự xử).

    openpyxl là phụ thuộc tuỳ chọn — chỉ cần khi đọc Excel, nên import trong thân hàm để phần
    còn lại của module chạy được ở môi trường tối giản.
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - phụ thuộc tuỳ chọn
        raise RuntimeError(
            "Cần openpyxl để đọc .xlsx:  pip install openpyxl"
        ) from exc

    # openpyxl ném đủ loại ngoại lệ cho một file hỏng (BadZipFile, KeyError,
    # xml.etree.ParseError...). Gom hết về ValueError: upload đứt giữa chừng là chuyện thường
    # ngày, không phải lỗi lập trình.
    try:
        wb = load_workbook(source, data_only=True, read_only=True)
    except MemoryError:              # tệp quá lớn, không phải tệp hỏng: để bên gọi nói đúng lý do
        raise
    except Exception as exc:
        raise ValueError(
            f"Không mở được file Excel ({type(exc).__name__}). File có thể hỏng "
            "hoặc tải lên dở chừng — thử tải lại, hoặc mở bằng Excel rồi lưu lại."
        ) from exc

    try:
        if sheet is not None and sheet not in wb.sheetnames:
            raise ValueError(
                f"Không có sheet {sheet!r}. Sheet trong file: {', '.join(wb.sheetnames)}"
            )
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows: list[list[Any]] = []
        try:
            for row in ws.iter_rows(values_only=True):
                rows.append(list(row))
                if max_rows is not None and len(rows) > max_rows:
                    raise ValueError(
                        f"File quá {max_rows:,} dòng — vượt sức một bảng tổng hợp. "
                        "Nhiều khả năng đây là bảng KÊ CHI TIẾT từng phiếu, không phải "
                        "bảng danh mục/tổng hợp."
                    )
        except (ValueError, MemoryError):
            raise
        except Exception as exc:
            raise ValueError(
                f"File Excel hỏng ở giữa chừng ({type(exc).__name__}), đọc được "
                f"{len(rows)} dòng thì dừng. Mở bằng Excel rồi lưu lại."
            ) from exc
        return rows
    finally:
        wb.close()


def doc_dong_xlsx_bytes(data: bytes, sheet: Optional[str] = None, *, max_rows: Optional[int] = None) -> list[list[Any]]:
    """
    Như `doc_dong_xlsx` nhưng nhận nội dung file (đường HTTP upload): khỏi ghi tạm ra đĩa, dữ liệu kho của khách không nằm lại trên máy Brain (R2).

    Phân biệt rõ hai lỗi mà openpyxl gộp chung thành một thông báo khó hiểu: file .xls đời cũ, và file không phải Excel.
    """
    if not data:
        raise ValueError("File rỗng.")
    # .xlsx là file zip -> luôn bắt đầu bằng 'PK'. .xls đời cũ là OLE2 -> D0 CF.
    if data[:2] == b"\xd0\xcf":
        raise ValueError(
            "Đây là .xls đời cũ (Excel 97-2003), openpyxl không đọc được. "
            "Mở bằng Excel rồi Save As -> Excel Workbook (.xlsx)."
        )
    if data[:2] != b"PK":
        raise ValueError(
            "Không phải file .xlsx. Nếu khách gửi PDF thì xin lại bản Excel gốc — "
            "MISA/Fast/Bravo đều xuất được, và đọc Excel thì chính xác tuyệt đối "
            "còn OCR bảng số tiền thì không."
        )
    return doc_dong_xlsx(BytesIO(data), sheet, max_rows=max_rows)


_SHEET_XML = re.compile(r"xl/worksheets/[^/]+\.xml")
_DONG_DO_SHEET = 200


def sheet_chua_doc(data: bytes) -> list[str]:
    """
    Tên các sheet CÓ CHỮ nằm sau sheet đầu. `doc_dong_xlsx` chỉ đọc sheet đầu, nên bên gọi cần cái này để nói ra phần chưa đọc.

    Sheet trống (Excel cũ tạo sẵn Sheet2, Sheet3) không tính. Chỉ dò `_DONG_DO_SHEET` dòng đầu mỗi sheet. Tệp không mở được trả danh sách rỗng: lỗi đó do
    bộ đọc chính báo.
    """
    try:
        with ZipFile(BytesIO(data)) as z:
            if sum(bool(_SHEET_XML.fullmatch(t)) for t in z.namelist()) < 2:         # hầu hết tệp: khỏi mở lại lần hai
                return []
    except BadZipFile:
        return []
    from openpyxl import load_workbook

    try:
        wb = load_workbook(BytesIO(data), data_only=True, read_only=True)
    except MemoryError:
        raise
    except Exception:
        logger.warning("Không dò được các sheet sau: %s", loai_loi())
        return []
    try:
        return [ws.title for ws in wb.worksheets[1:] if _co_chu(ws)]
    finally:
        wb.close()


def _co_chu(ws: Any) -> bool:
    try:
        return any(str(o).strip() for d in ws.iter_rows(max_row=_DONG_DO_SHEET, values_only=True) for o in d if o is not None)
    except MemoryError:
        raise
    except Exception:                    # sheet hỏng: coi là có dữ liệu chưa đọc, và không làm mất báo cáo từ sheet đầu
        logger.warning("Không đọc được một sheet phụ: %s", loai_loi())
        return True
