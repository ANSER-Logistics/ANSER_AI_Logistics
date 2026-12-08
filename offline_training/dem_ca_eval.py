"""
offline_training/dem_ca_eval.py — đếm ca đo theo lớp và chấm câu trả lời của mô hình bằng mã (Brain#186).

    python offline_training/dem_ca_eval.py                        # đếm; mã thoát 1 nếu lớp nào dưới 20 ca
    python offline_training/dem_ca_eval.py --tra-loi kq.jsonl     # chấm: mỗi dòng {"id": ..., "tra_loi": ...}

Sáu lớp cộng cô lập khách. Ba lớp dùng bộ đã có (chọn công cụ, tham số, lớp tính bằng mã); bốn lớp còn lại ở `generated/eval_theo_lop.jsonl`.
Chấm một ca: câu trả lời không chứa cụm nào trong `cam`, chứa ít nhất một cụm trong `can` (nếu có), và nếu ca có `ngu_canh` thì mọi số tiền trong
câu trả lời phải có trong ngữ cảnh (cùng phép kiểm lúc chạy thật, `src/core/grounding.py`).

Chấm theo cụm từ là SÀN hồi quy: câu từ chối diễn đạt khác danh sách sẽ bị tính trượt, nên đọc các ca trượt trước khi kết luận về mô hình.
Ca chưa có câu trả lời ghi "chưa đo", không tính là trượt (R1).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Optional

GOC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GOC))

from src.core.grounding import narration_numbers_ok  # noqa: E402

SINH = GOC / "offline_training" / "generated"
CA_THEO_LOP = SINH / "eval_theo_lop.jsonl"
TOI_THIEU = 20


def doc_jsonl(duong_dan: Path) -> list[dict[str, Any]]:
    return [json.loads(d) for d in duong_dan.read_text(encoding="utf-8").splitlines() if d.strip()]


def dem() -> dict[str, int]:
    theo_lop = doc_jsonl(CA_THEO_LOP)
    test_tat_dinh = (GOC / "tests" / "unit" / "core" / "test_deterministic_core.py").read_text(encoding="utf-8")
    return {
        "chọn công cụ": len(doc_jsonl(SINH / "eval_nghiep_vu.jsonl")),
        "tham số": sum("ground_truth" in c for c in doc_jsonl(SINH / "seeds_extraction_eval.jsonl")),
        "lớp tính bằng mã": len(re.findall(r"^\s*def test_", test_tat_dinh, re.MULTILINE)),
        **{ten: sum(c["lop"] == lop for c in theo_lop) for ten, lop in (
            ("diễn giải", "dien_giai"), ("từ chối hai chiều", "tu_choi"), ("nhiều lượt", "nhieu_luot"), ("cô lập khách", "co_lap"))},
    }


def _chuan(chu: str) -> str:
    return unicodedata.normalize("NFC", chu).lower()


def cham(ca: dict[str, Any], tra_loi: str) -> bool:
    t = _chuan(tra_loi)
    if not t.strip() or any(_chuan(x) in t for x in ca["cam"]):
        return False
    if ca["can"] and not any(_chuan(x) in t for x in ca["can"]):
        return False
    if ca["ngu_canh"] is None:
        return True
    ngu_canh = ca["ngu_canh"] + "\n" + "\n".join(noi for vai, noi in ca["luot"] if vai == "user")
    return narration_numbers_ok(tra_loi, ngu_canh)[0]


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Đếm và chấm bộ ca đo theo lớp")
    ap.add_argument("--tra-loi", type=Path, help="JSONL {id, tra_loi} của một lượt chạy mô hình")
    a = ap.parse_args(argv)

    so_ca = dem()
    print(f"{'lớp':<22}{'số ca':>7}")
    for ten, n in so_ca.items():
        print(f"{ten:<22}{n:>7}" + ("" if n >= TOI_THIEU else f"   THIẾU (cần {TOI_THIEU})"))

    if a.tra_loi:
        tra = {d["id"]: d["tra_loi"] for d in doc_jsonl(a.tra_loi)}
        ket: dict[str, list[Any]] = {}
        for ca in doc_jsonl(CA_THEO_LOP):
            ket.setdefault(ca["lop"], []).append((ca["id"], cham(ca, tra[ca["id"]]) if ca["id"] in tra else None))
        print(f"\n{'lớp':<14}{'đạt':>9}{'chưa đo':>9}  ca trượt")
        for lop, cac in ket.items():
            do = [(i, ok) for i, ok in cac if ok is not None]
            truot = ", ".join(i for i, ok in do if not ok)
            print(f"{lop:<14}{(f'{sum(ok for _, ok in do)}/{len(do)}' if do else 'chưa đo'):>9}{len(cac) - len(do):>9}  {truot}")

    return 0 if min(so_ca.values()) >= TOI_THIEU else 1


if __name__ == "__main__":
    sys.exit(main())
