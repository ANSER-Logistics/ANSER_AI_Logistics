"""
tests/contracts/test_tham_chieu_phap_ly_cu.py — mã trong `src/` không được khẳng định NĐ 13/2023, NĐ 123/2020
hay TT 78/2021 là văn bản hiện hành (#187).

Báo cáo nghiên cứu pilot ghi các văn bản này đã bị thay (nguồn thứ cấp, chưa luật sư xác nhận). Tới khi có luật sư,
quy tắc là: không viết điều khoản mới, chỉ gỡ tham chiếu cũ hoặc gắn nhãn "chưa kiểm". Test này chặn việc thêm MỚI vào
`src/`; chỗ đã có và đã được xét nằm trong `_DUOC_PHEP` kèm lý do. Bảng đầy đủ ở `offline_training/README.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

GOC = Path(__file__).resolve().parents[2]
_CU = re.compile(r"13/2023|123/2020|78/2021")

# tệp -> (số chỗ được phép, lý do)
_DUOC_PHEP: dict[str, tuple[int, str]] = {
    # NĐ 78/2021/NĐ-CP là nghị định về Quỹ phòng, chống thiên tai, không phải TT 78/2021 về hoá đơn.
    "src/core/han_nghia_vu.py": (4, "NĐ 78/2021 = Quỹ phòng, chống thiên tai; đã ghi văn bản thay thế 53/2026"),
    # Chú thích minh hoạ định dạng số hiệu, không khẳng định hiện hành.
    "src/core/retrieval_policy.py": (1, "ví dụ định dạng số hiệu trong chú thích"),
}


def test_src_khong_them_tham_chieu_phap_ly_cu():
    vi_pham: list[str] = []
    for p in sorted((GOC / "src").rglob("*.py")):
        rel = p.relative_to(GOC).as_posix()
        if rel.startswith("src/data/"):
            continue
        dem = len(_CU.findall(p.read_text(encoding="utf-8", errors="replace")))
        cho_phep = _DUOC_PHEP.get(rel, (0, ""))[0]
        if dem != cho_phep:
            vi_pham.append(f"{rel}: {dem} chỗ, được phép {cho_phep}")
    assert not vi_pham, "Tham chiếu pháp lý cũ trong src/ (xem #187 và offline_training/README.md): " + "; ".join(vi_pham)


def test_danh_sach_duoc_phep_khong_chua_tep_da_het_co_tham_chieu():
    """Danh sách miễn trừ không được phình: mục nào hết cần thì phải xoá khỏi đây."""
    for rel, (so, _) in _DUOC_PHEP.items():
        dem = len(_CU.findall((GOC / rel).read_text(encoding="utf-8")))
        assert dem == so >= 1, f"{rel}: còn {dem}, khai {so}; sửa _DUOC_PHEP"
