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


def kiem_manifest(thu_muc: Path, nghiem: bool = False) -> list[str]:
    """Đối chiếu `MANIFEST.sha256` (định dạng sha256sum). Không có tệp đó thì không kết luận gì (danh sách rỗng).

    Nơi nào BẮT BUỘC có manifest (pod pilot, #325) thì tự kiểm sự có mặt của tệp trước khi gọi hàm này, và gọi với
    `nghiem=True`: khi đó manifest rỗng, hay tệp ở gốc thư mục mà manifest không liệt kê, cũng là lỗi. Không thế thì
    `MANIFEST.sha256` rỗng "qua" mà không kiểm gì, và một `config.json` bị thay mà không có trong manifest lọt qua
    (review #337 của Minh). RUNBOOK §8.6 lập manifest cho MỌI tệp ở gốc, nên điều kiện này khớp cách lập.

    Dòng hỏng (thiếu tên tệp) là một lỗi trong danh sách, không phải ngoại lệ.
    """
    m = thu_muc / TEN_MANIFEST
    if not m.is_file():
        return []
    loi = []
    da_liet_ke: set[str] = set()
    for so, dong in enumerate(m.read_text(encoding="utf-8").splitlines(), 1):
        if not dong.strip():
            continue
        phan = dong.split(maxsplit=1)
        if len(phan) != 2:
            loi.append(f"dòng {so} của {TEN_MANIFEST} hỏng (cần 'mã băm  tên tệp')")
            continue
        ma, ten = phan
        ten = ten.strip().lstrip("*")
        da_liet_ke.add(ten)
        f = thu_muc / ten
        if not f.is_file():
            loi.append(f"thiếu {f.name}")
        elif sha256(f) != ma.lower():
            loi.append(f"sai mã băm {f.name}")
    if nghiem:
        if not da_liet_ke:
            loi.append(f"{TEN_MANIFEST} không liệt kê tệp nào")
        thua = sorted(p.name for p in thu_muc.iterdir() if p.is_file() and p.name != TEN_MANIFEST and p.name not in da_liet_ke)
        loi += [f"{t} không có trong {TEN_MANIFEST}" for t in thua]
    return loi
