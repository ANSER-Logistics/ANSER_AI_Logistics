"""
offline_training/su_dung_hang_tuan.py — mỗi tuần có bao nhiêu lượt dùng công cụ soát sổ.

    python offline_training/su_dung_hang_tuan.py [su_dung_cong_cu.jsonl]

Mặc định đọc tệp cạnh `AI_METRICS_PATH`. Dùng cho tiêu chí "dùng đều" của đợt thử nghiệm: tuần tính theo giờ Việt Nam.
Tuần KHÔNG có dòng nào không hiện ra: không phân biệt được "không ai dùng" với "mất nhật ký", người đọc tự đối chiếu.
Lượt lập báo cáo bằng lệnh `lap_bao_cao_kham_so` ghi trên máy của người chạy, nên chạy script này ở cả máy đó lẫn máy chủ.
Số phát hiện cộng qua các lượt: soát lại cùng một tệp thì đếm lại.
Mã thoát 2 khi không có dữ liệu. Không đọc và không in nội dung nghiệp vụ nào.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

GOC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GOC))

from src.core.metrics import METRICS_PATH  # noqa: E402

GIO_VN = timezone(timedelta(hours=7))


def gom_tuan(dong: Iterable[str]) -> tuple[dict[str, dict], int]:
    """-> ({"2027-W02": {"dat": n, "loi": n, "phat_hien": n|None, "thieu": bool, "cong_cu": Counter}}, số dòng hỏng). Công cụ chỉ đếm lượt thành công."""
    tuan: dict[str, dict] = {}
    hong = 0
    for d in dong:
        if not d.strip():
            continue
        try:
            r = json.loads(d)
            luc = datetime.fromisoformat(r["ts"]).astimezone(GIO_VN)
            ma, ten = int(r["ma"]), str(r["duong_dan"]).removeprefix("/tools/")
            so = int(r["so_phat_hien"]) if r.get("so_phat_hien") is not None else None
        except (ValueError, KeyError, TypeError):
            hong += 1
            continue
        nam, tuan_so, _ = luc.isocalendar()
        muc = tuan.setdefault(f"{nam}-W{tuan_so:02d}", {"dat": 0, "loi": 0, "phat_hien": None, "thieu": False, "cong_cu": Counter()})
        if ma < 400 and r.get("soat_thieu"):
            muc["thieu"] = True
        if so is not None and ma < 400:
            muc["phat_hien"] = (muc["phat_hien"] or 0) + so
        if ma < 400:
            muc["dat"] += 1
            muc["cong_cu"][ten] += 1
        else:
            muc["loi"] += 1
    return dict(sorted(tuan.items())), hong


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    tep = Path(argv[0]) if argv else Path(METRICS_PATH or ".").with_name("su_dung_cong_cu.jsonl")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    tuan, hong = gom_tuan(tep.read_text(encoding="utf-8").splitlines()) if tep.is_file() else ({}, 0)
    if not tuan:
        print(f"CHƯA CÓ DỮ LIỆU ({hong} dòng hỏng). Đây không phải kết luận 'không ai dùng'.", file=sys.stderr)
        return 2
    for ten_tuan, m in tuan.items():
        chi_tiet = ", ".join(f"{k} {v}" for k, v in m["cong_cu"].most_common()) or "không có"
        chua_biet = m["phat_hien"] is None or (m["thieu"] and not m["phat_hien"])      # 0 từ lượt thiếu không phải là "sạch"
        phat_hien = "chưa biết" if chua_biet else f"{m['phat_hien']}{' (chưa đủ)' if m['thieu'] else ''}"
        print(f"{ten_tuan}: {m['dat']} lượt thành công, {m['loi']} lượt lỗi, phát hiện: {phat_hien}. Công cụ: {chi_tiet}")
    if hong:
        print(f"Bỏ qua {hong} dòng hỏng.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
