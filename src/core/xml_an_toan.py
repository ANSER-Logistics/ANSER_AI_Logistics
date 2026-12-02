"""
src/core/xml_an_toan.py — chỗ DUY NHẤT đọc XML đến từ bên ngoài (hoá đơn khách tải lên, nguồn cấp của trang công khai).

Từ chối mọi khai báo DOCTYPE hay ENTITY: tệp dữ liệu không cần chúng, và đó là đường tấn công mở rộng thực thể. Kiểm bằng `expat` nên áp được ở mọi
bảng mã mà bộ phân tích đọc được. Có trần byte, số phần tử và độ sâu: tệp phình to hay lồng sâu bị từ chối TRƯỚC khi dựng cây trong bộ nhớ.
Không thêm thư viện ngoài.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from xml.parsers import expat

TOI_DA_BYTE = 5 * 1024 * 1024
TOI_DA_PHAN_TU = 100_000      # hoá đơn 2.000 dòng dùng khoảng 30.000 phần tử
TOI_DA_SAU = 64


class _KhaiBaoCam(ValueError):
    pass


def doc_xml(du: bytes) -> ET.Element:
    """Phần tử gốc, hoặc `ValueError` (lời tiếng Việt) khi tệp hỏng hay có khai báo bị cấm."""

    def cam(*_: object) -> None:
        raise _KhaiBaoCam("Tệp khai DOCTYPE hay ENTITY: không đọc. Tệp dữ liệu không cần hai khai báo này.")

    if len(du) > TOI_DA_BYTE:
        raise ValueError(f"Tệp XML lớn hơn {TOI_DA_BYTE // (1024 * 1024)} MB: không đọc.")
    dem = [0, 0]      # [số phần tử, độ sâu]

    def mo(*_: object) -> None:
        dem[0] += 1
        dem[1] += 1
        if dem[0] > TOI_DA_PHAN_TU or dem[1] > TOI_DA_SAU:
            raise _KhaiBaoCam("Tệp XML quá nhiều phần tử hoặc lồng quá sâu: không đọc.")

    def dong(*_: object) -> None:
        dem[1] -= 1

    kiem = expat.ParserCreate()
    kiem.StartDoctypeDeclHandler = cam
    kiem.EntityDeclHandler = cam
    kiem.StartElementHandler = mo
    kiem.EndElementHandler = dong
    try:
        kiem.Parse(du, True)
        return ET.fromstring(du)  # noqa: S314 — đã từ chối DOCTYPE/ENTITY ở trên
    except _KhaiBaoCam:
        raise
    except (expat.ExpatError, ET.ParseError, LookupError, ValueError) as e:
        raise ValueError(f"Không đọc được XML ({type(e).__name__}).") from e
