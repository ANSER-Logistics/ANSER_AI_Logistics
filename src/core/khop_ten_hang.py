"""
src/core/khop_ten_hang.py — chấm độ giống nhau giữa từ khoá và tên hàng, thuần mã (R1), không chạm DB.

Tách khỏi `saas_api.py` (21/12/2026, #376) để hai nơi dùng CHUNG một định nghĩa (R4): tra hàng theo câu hỏi ở `/chat`
(`saas_api.lookup_product`) và gợi ý mã hàng gần đúng cho dòng hoá đơn (`hoa_don_dien_tu.khop_hang`). `saas_api` nhập lại các
tên dưới đây nên chỗ gọi cũ không đổi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.utils import bo_dau


@dataclass(frozen=True)
class TuKhoa:
    """Từ khoá tìm hàng của một câu: `co_so` là các từ (không dấu), `noi` là mã nối từ cặp chữ-ngắn + số liền kề ("aw 68" -> aw68 = (aw, 68))."""

    co_so: frozenset
    noi: dict

    def __bool__(self) -> bool:
        return bool(self.co_so)

    def hien_thi(self) -> frozenset:
        return self.co_so | frozenset(self.noi)


def _tach(chuoi, bo: frozenset = frozenset()):
    """(từ dài từ 2 ký tự, các mã nối) của `chuoi` không dấu. Chỉ nối hai từ liền kề, và không nối khi một trong hai là từ thừa ở `bo`."""
    tu = re.findall(r"[a-z0-9]+", bo_dau(chuoi))
    noi = {}
    for a, b in zip(tu, tu[1:]):
        if a in bo or b in bo:
            continue
        if (a.isalpha() and len(a) <= 3 and b.isdigit()) or (a.isdigit() and b.isalpha() and len(b) <= 3):
            noi[a + b] = (a, b)
    return {t for t in tu if len(t) >= 2}, noi


def _trong_so(t: str) -> float:
    """Mã hàng và số hiệu (15w40, aw68, cf4) nói nhiều hơn từ thường: khớp "cf4" đáng giá hơn khớp "dau"."""
    return 1.0 + (1.5 if any(c.isdigit() for c in t) else 0.0) + (0.5 if len(t) >= 5 else 0.0)


def diem_khop_hang(tu_khoa: TuKhoa, ten_hang: str) -> float:
    """
    Độ phủ của từ khoá lên tên hàng, trong [0, 1]: tổng trọng số từ khoá khớp / tổng trọng số mọi từ khoá.

    Một từ khoá khớp khi bằng một từ của tên, hoặc (từ dài từ 3 ký tự) là tiền tố của một từ trong tên. Mã nối khớp thì cả hai phần của nó
    được tính là khớp ("aw 68" khớp "AW68"), nhưng mã nối KHÔNG khớp thì không bị trừ điểm: nó chỉ để cứu, không để phạt.
    """
    if not tu_khoa:
        return 0.0
    return diem_khop_tap(tu_khoa, tap_ten(ten_hang))


def tap_ten(ten_hang: str) -> frozenset:
    """Các từ và mã nối của một tên hàng, để chấm nhiều lần mà không tách lại (danh mục lớn)."""
    tu_ten, noi_ten = _tach(ten_hang)
    return frozenset(tu_ten | set(noi_ten))


def diem_khop_tap(tu_khoa: TuKhoa, ten: frozenset) -> float:
    """`diem_khop_hang` trên tên đã tách sẵn bằng `tap_ten`. Cùng một quy tắc khớp, chỉ khác chỗ tách."""
    if not tu_khoa:
        return 0.0
    khop = {
        t for t in tu_khoa.co_so
        if t in ten or (len(t) >= 3 and any(n.startswith(t) for n in ten))
    }
    for ma, (a, b) in tu_khoa.noi.items():
        if ma in ten:
            khop |= {x for x in (a, b) if x in tu_khoa.co_so}
    return sum(_trong_so(t) for t in khop) / sum(_trong_so(t) for t in tu_khoa.co_so)
