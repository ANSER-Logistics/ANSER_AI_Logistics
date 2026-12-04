"""
offline_training/chan_doan_kho_tri_thuc.py — máy này nạp được hai model kho tri thức không, hay nạp là chết (#289).

Chạy ở gốc repo:

    python offline_training/chan_doan_kho_tri_thuc.py

Thử nạp embedder và reranker đúng như Brain sẽ nạp (đọc `KB_EMBEDDER_ID`, `KB_RERANKER_ID`, `KB_DEVICE`), mỗi cái trong một
tiến trình con, rồi in kết quả. Mã thoát 1 nếu có model làm tiến trình con chết. Không đụng dữ liệu nào: câu thử là hằng số.
Dán nguyên phần in ra vào #289 khi so các máy (Windows/Linux, Python 3.11/3.12/3.14).
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.config import (  # noqa: E402
    kb_embedder_id,
    kb_embedder_revision,
    kb_reranker_id,
    kb_reranker_max_length,
    kb_reranker_revision,
)
from src.core.kiem_nap_model import KhoTriThucKhongChayDuoc, kiem_truoc  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.environ["KB_KIEM_TRUOC"] = "1"
    thiet_bi = os.getenv("KB_DEVICE", "cpu")
    import importlib.metadata as md
    ban: dict[str, str] = {}
    for g in ("torch", "sentence-transformers", "transformers"):
        try:
            ban[g] = md.version(g)
        except md.PackageNotFoundError:   # thiếu một gói thì vẫn in phiên bản các gói còn lại
            ban[g] = "chưa cài"
    print(f"Python {platform.python_version()} | {platform.system()} {platform.release()} | {ban}")

    hong = 0
    do_dai = kb_reranker_max_length()
    for loai, ten, rev, them in (
        ("embedder", kb_embedder_id(), kb_embedder_revision(), {}),
        ("reranker", kb_reranker_id(), kb_reranker_revision(), {"max_length": do_dai} if do_dai else {}),
    ):
        try:
            # Đúng tham số Brain sẽ nạp, gồm commit đã ghim (#306).
            tt = kiem_truoc(loai, ten, {"device": thiet_bi, **them, **({"revision": rev} if rev else {})})
            print(f"{loai:9} {ten}: " + {"ok": "nạp và chạy được",
                                        "thieu_thu_vien": "máy chưa cài sentence-transformers: chưa thử được",
                                        "loi_python": "lỗi Python thường (sai tên model, mạng...), không chết: xem log",
                                        "qua_han": "quá hạn, chưa kết luận"}.get(tt, tt))
        except KhoTriThucKhongChayDuoc as exc:
            hong += 1
            print(f"{loai:9} {ten}: CHẾT. {exc}")
    return 1 if hong else 0


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
