"""
src/core/xml_an_toan.py — chỗ DUY NHẤT đọc XML đến từ bên ngoài (hoá đơn khách tải lên, nguồn cấp của trang công khai).

Từ chối mọi khai báo DOCTYPE hay ENTITY: tệp dữ liệu không cần chúng, và đó là đường tấn công mở rộng thực thể. Kiểm bằng `expat` nên áp được ở mọi
bảng mã mà bộ phân tích đọc được. Không thêm thư viện ngoài.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from xml.parsers import expat


class _KhaiBaoCam(ValueError):
    pass


def doc_xml(du: bytes) -> ET.Element:
    """Phần tử gốc, hoặc `ValueError` (lời tiếng Việt) khi tệp hỏng hay có khai báo bị cấm."""

    def cam(*_: object) -> None:
        raise _KhaiBaoCam("Tệp khai DOCTYPE hay ENTITY: không đọc. Tệp dữ liệu không cần hai khai báo này.")

    kiem = expat.ParserCreate()
    kiem.StartDoctypeDeclHandler = cam
    kiem.EntityDeclHandler = cam
    try:
        kiem.Parse(du, True)
        return ET.fromstring(du)  # noqa: S314 — đã từ chối DOCTYPE/ENTITY ở trên
    except _KhaiBaoCam:
        raise
    except (expat.ExpatError, ET.ParseError, LookupError, ValueError) as e:
        raise ValueError(f"Không đọc được XML ({type(e).__name__}).") from e
