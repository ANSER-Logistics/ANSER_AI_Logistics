"""
offline_training/bang_diem.py — bảng điểm backtest của Brain bằng một lệnh, kèm lịch sử và xu hướng (Brain#117).

    python offline_training/bang_diem.py                      # đo, in bảng xu hướng, thêm một dòng lịch sử
    python offline_training/bang_diem.py --khong-pytest       # bỏ bộ test (nhẹ hơn nhiều), ô test ghi "chưa đo"
    python offline_training/bang_diem.py --colab kq.json      # đưa thêm số đo từ máy có GPU
    python offline_training/bang_diem.py --chi-xem            # chỉ in xu hướng từ lịch sử

Chỉ gom và ghi lại, không đổi cách chấm của thước đo nào. Không nạp mô hình; các bước chạy lần lượt.

Mỗi ô là số đếm k trên n, kèm "trong mẫu" (người sửa luật đã nhìn lỗi để sửa) hay "ngoài mẫu". Không đo được thì ghi "chưa đo", không ghi 0 (R1).
Hai lần đo chỉ so được khi cùng bộ đề: mỗi ô mang mã băm bộ đề, đổi băm thì bảng đánh dấu `|` trước ô đó.

Tệp `--colab`: {"đọc hoá đơn ảnh": {"k": 24, "n": 28, "mau": "trong mẫu", "bo_de": "<mã tự chọn, đổi khi đổi bộ đề>"}, ...}

Lịch sử mặc định nằm NGOÀI repo (`~/anser_bang_diem.jsonl`): repo mã công khai, lịch sử thuộc repo tài liệu.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

GOC = Path(__file__).resolve().parents[1]
LICH_SU = Path.home() / "anser_bang_diem.jsonl"
TRONG, NGOAI = "trong mẫu", "ngoài mẫu"

# Thứ tự dòng của bảng. Chỉ số nào lần đo không có vẫn giữ dòng và ghi "chưa đo".
CHI_SO = [
    "soát sổ: bắt được lỗi gieo",
    "soát sổ: ca không báo oan",
    "câu nghiệp vụ: chọn đúng công cụ (dev)",
    "câu nghiệp vụ: chọn đúng công cụ (holdout)",
    "bộ test: qua",
    "đọc hoá đơn ảnh",
    "mô hình chữ",
    "tra tài liệu",
]


def o(k: Optional[int], n: Optional[int], mau: str = "", bo_de: str = "") -> dict[str, Any]:
    return {"k": k, "n": n, "mau": mau, "bo_de": bo_de}


def bam(*manh: bytes) -> str:
    h = hashlib.sha256()
    for m in manh:
        h.update(m.replace(b"\r\n", b"\n"))      # cùng bộ đề trên Windows và Linux phải ra cùng băm
    return h.hexdigest()[:8]


def tu_ke_toan(kq: dict[str, Any], du_lieu: bytes) -> dict[str, dict[str, Any]]:
    t = kq["gieo_loi"]["tóm_tắt"]
    bo_de = bam(du_lieu, json.dumps([c["ma"] for c in kq["gieo_loi"]["ca"]]).encode())
    return {
        "soát sổ: bắt được lỗi gieo": o(t["bắt_được"], t["số_ca"], TRONG, bo_de),
        "soát sổ: ca không báo oan": o(t["ca_không_báo_oan"], t["số_ca"], TRONG, bo_de),
    }


def tu_nghiep_vu(kq: dict[str, Any], du_lieu: bytes) -> dict[str, dict[str, Any]]:
    out = {}
    for tap, mau in (("dev", TRONG), ("holdout", NGOAI)):
        g = kq["tong_hop"].get(f"{tap}/all")
        if g:
            out[f"câu nghiệp vụ: chọn đúng công cụ ({tap})"] = o(g["dung"], g["n"], mau, bam(du_lieu))
    return out


def tu_pytest(dau_ra: str) -> dict[str, dict[str, Any]]:
    """Đọc dòng tổng kết cuối. Không thấy dòng đó (pytest chết giữa chừng) thì không có số, không đoán."""
    for dong in reversed(dau_ra.splitlines()):
        dem = {ten: int(so) for so, ten in re.findall(r"(\d+) (passed|failed|error)", dong)}
        if dem and re.search(r" in [\d.]+s", dong):
            return {"bộ test: qua": o(dem.get("passed", 0), sum(dem.values()))}
    return {}


def o_chu(muc: Optional[dict[str, Any]]) -> str:
    return "chưa đo" if not muc or muc["k"] is None else f"{muc['k']}/{muc['n']}"


def bang_xu_huong(lich_su: list[dict[str, Any]], toi_da: int = 6) -> str:
    lan = lich_su[-toi_da:]
    dau = ["chỉ số", "mẫu"] + [f"{d['luc'][:10]} {d['commit']}" for d in lan]
    dong = ["| " + " | ".join(dau) + " |", "|" + "---|" * len(dau)]
    ten_them = sorted({t for d in lan for t in d["chi_so"]} - set(CHI_SO))
    co_gay = False
    for ten in CHI_SO + ten_them:
        o_dong, truoc, mau = [], "", ""
        for d in lan:
            muc = d["chi_so"].get(ten)
            chu = o_chu(muc)
            if muc and muc["k"] is not None:
                mau = muc["mau"] or mau
                if truoc and muc["bo_de"] != truoc:
                    chu, co_gay = "\\| " + chu, True
                truoc = muc["bo_de"]
            o_dong.append(chu)
        dong.append("| " + " | ".join([ten, mau or "—"] + o_dong) + " |")
    if co_gay:
        dong.append("\n`|` trước một ô: bộ đề đã đổi so với lần đo trước, không so hai số đó với nhau.")
    return "\n".join(dong)


def doc_lich_su(duong_dan: Path) -> list[dict[str, Any]]:
    if not duong_dan.exists():
        return []
    return [json.loads(d) for d in duong_dan.read_text(encoding="utf-8").splitlines() if d.strip()]


def _git(*lenh: str) -> str:
    p = subprocess.run(["git", *lenh], cwd=GOC, capture_output=True, text=True, encoding="utf-8")
    return p.stdout.strip() if p.returncode == 0 else "?"


def _chay(lenh: list[str], moi_truong: dict[str, str]) -> str:
    p = subprocess.run([sys.executable, *lenh], cwd=GOC, env=moi_truong, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout


def do(chay_pytest: bool) -> dict[str, dict[str, Any]]:
    moi_truong = {**os.environ, "ENV": "LOCAL", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "KB_EMBEDDER_ID": "tat-khi-test",
                  "KB_RERANKER_ID": "tat-khi-test", "PYTHONIOENCODING": "utf-8"}
    du_lieu_ke_toan = b"".join(p.read_bytes() for p in sorted((GOC / "tests" / "du_lieu_eval").glob("*.json")))
    cau = GOC / "offline_training" / "generated" / "eval_nghiep_vu.jsonl"
    chi_so: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory() as tam:
        for ten, lenh, doc, du_lieu in (
            ("soát sổ", ["-m", "offline_training.eval_ke_toan"], tu_ke_toan, du_lieu_ke_toan),
            ("câu nghiệp vụ", ["offline_training/do_nghiep_vu.py"], tu_nghiep_vu, cau.read_bytes() if cau.exists() else b""),
        ):
            ra = Path(tam) / f"{doc.__name__}.json"
            _chay(lenh + ["--json", str(ra)], moi_truong)
            if ra.exists():
                chi_so.update(doc(json.loads(ra.read_text(encoding="utf-8")), du_lieu))
            else:
                print(f"!! bước {ten} không ra kết quả: ô tương ứng ghi 'chưa đo'")
    if chay_pytest:
        chi_so.update(tu_pytest(_chay(["-m", "pytest", "tests", "-q", "-p", "no:randomly", "-p", "no:cacheprovider"], moi_truong)))
    return chi_so


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Bảng điểm backtest của Brain")
    ap.add_argument("--lich-su", type=Path, default=LICH_SU, help=f"tệp JSONL lịch sử (mặc định {LICH_SU})")
    ap.add_argument("--colab", type=Path, help="tệp JSON số đo từ máy có GPU")
    ap.add_argument("--khong-pytest", action="store_true")
    ap.add_argument("--chi-xem", action="store_true", help="không đo, chỉ in xu hướng")
    a = ap.parse_args(argv)

    if not a.chi_xem:
        chi_so = do(not a.khong_pytest)
        if a.colab:
            for ten, muc in json.loads(a.colab.read_text(encoding="utf-8")).items():
                chi_so[ten] = o(muc["k"], muc["n"], muc["mau"], muc["bo_de"])      # thiếu khoá thì hỏng ngay, không điền hộ
        dong = {"luc": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "commit": _git("rev-parse", "--short", "HEAD"),
                "nhanh": _git("rev-parse", "--abbrev-ref", "HEAD"), "chi_so": chi_so}
        a.lich_su.parent.mkdir(parents=True, exist_ok=True)
        with a.lich_su.open("a", encoding="utf-8") as f:
            f.write(json.dumps(dong, ensure_ascii=False) + "\n")

    print(bang_xu_huong(doc_lich_su(a.lich_su)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
