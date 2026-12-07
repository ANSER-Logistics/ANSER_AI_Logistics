"""
offline_training/kiem_manifest.py — đối chiếu thư mục trọng số với `MANIFEST.sha256` (#271, RUNBOOK §8.6).

Tách khỏi `demo_colab.py` (07/12/2026, #325) để trình khởi động pod (`chay_pod.py`) dùng lại đúng
một phép kiểm, thay vì chép thêm một bản. `demo_colab` nhập lại hai hàm này từ đây.

Chỉ dùng thư viện chuẩn: chạy được trong môi trường của Brain lẫn môi trường của vLLM.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

TEN_MANIFEST = "MANIFEST.sha256"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for khoi in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(khoi)
    return h.hexdigest()


def kiem_manifest(thu_muc: Path) -> list[str]:
    """Đối chiếu `MANIFEST.sha256` (định dạng sha256sum). Không có tệp đó thì không kết luận gì (danh sách rỗng).

    Nơi nào BẮT BUỘC có manifest (pod pilot, #325) thì tự kiểm sự có mặt của tệp trước khi gọi hàm này.
    """
    m = thu_muc / TEN_MANIFEST
    if not m.is_file():
        return []
    loi = []
    for dong in m.read_text(encoding="utf-8").splitlines():
        if not dong.strip():
            continue
        ma, ten = dong.split(maxsplit=1)
        f = thu_muc / ten.strip().lstrip("*")
        if not f.is_file():
            loi.append(f"thiếu {f.name}")
        elif sha256(f) != ma.lower():
            loi.append(f"sai mã băm {f.name}")
    return loi
