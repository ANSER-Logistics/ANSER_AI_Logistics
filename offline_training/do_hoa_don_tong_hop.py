"""
offline_training/do_hoa_don_tong_hop.py — đo bộ đọc và đối chiếu hoá đơn XML trên một bộ dữ liệu TỔNG HỢP có đáp án (#375).

Chạy ở `ENV=LOCAL`, không cần GPU, không gọi mạng, không gọi mô hình. Đo ba loại lỗi mà khách pilot nêu:

1. **Hoá đơn trùng**: cùng một tệp tải hai lần, hoặc cùng số hoá đơn mà khác tệp. Brain không lưu gì; nó trả `khoa`
   (số hoá đơn + mã số thuế bên bán + ký hiệu) và `ma_bam_tep`, Body dùng hai giá trị đó để chặn trùng. Script nhóm theo đúng
   hai giá trị đó: cùng `khoa` là một nhóm trùng.
2. **Lệch số học**: các phát hiện `*_mismatch` của `kiem_so_hoc` (thành tiền dòng, tổng trước thuế, tiền thuế, tổng thanh toán...).
3. **Sai mã hàng**: `khop_hang` trên danh mục tổng hợp, gồm cả ứng viên gần đúng (#376).

CHỈ chạy trên dữ liệu tổng hợp hoặc bản template (R2). Script in số đếm và TÊN TỆP, không in nội dung hoá đơn, nhưng tên tệp
cũng không được mang tên khách thật.

Bố cục thư mục:

    <thu_muc>/
      *.xml              hoá đơn tổng hợp
      san_pham.json      danh mục kho: [{"ref": "1", "code": "A-01", "name": "...", "unit": "can"}, ...]
      dap_an.json        đáp án, xem dưới

`dap_an.json`:

    {
      "ma_so_thue_cong_ty": "0100000000",          # MST bịa của công ty mẫu, để xác định chiều mua/bán
      "trung": [["a.xml", "a_lan2.xml"], ...],      # mỗi nhóm là các tệp CÙNG một hoá đơn
      "lech_so_hoc": ["c.xml", ...],                # tệp có cài lỗi số học
      "ma_hang": [{"tep": "d.xml", "stt": "2", "ref": "7"}, ...]   # dòng `stt` của tệp phải khớp sản phẩm `ref`
    }

Dùng: `python offline_training/do_hoa_don_tong_hop.py <thu_muc> [--json ket_qua.json]`
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.hoa_don_dien_tu import doc_va_kiem, khop_hang  # noqa: E402

LOAI_LECH = frozenset({
    "line_amount_mismatch", "total_before_tax_mismatch", "tax_amount_mismatch", "grand_total_mismatch",
    "rate_group_mismatch", "tax_table_amount_mismatch", "tax_table_tax_mismatch",
})


def _ty_le(tu: int, mau: int) -> float | None:
    """Chưa có mẫu thì nói chưa có (None), không trả 0 hay 1 (R1: thiếu dữ liệu thì nói thiếu)."""
    return None if mau == 0 else round(tu / mau, 3)


def _cham(du_doan: set, dung: set) -> dict[str, Any]:
    tp, fp, fn = len(du_doan & dung), len(du_doan - dung), len(dung - du_doan)
    return {"bat_duoc": tp, "bao_nham": fp, "bo_sot": fn, "precision": _ty_le(tp, tp + fp), "recall": _ty_le(tp, tp + fn),
            "tep_bao_nham": sorted(map(str, du_doan - dung)), "tep_bo_sot": sorted(map(str, dung - du_doan))}


def _cap(nhom: list[list[str]]) -> set[frozenset[str]]:
    """Nhóm trùng -> tập các cặp tệp, để so hai cách nhóm mà không phụ thuộc thứ tự."""
    ra = set()
    for g in nhom:
        g = sorted(set(g))
        ra |= {frozenset((a, b)) for i, a in enumerate(g) for b in g[i + 1:]}
    return ra


def do(thu_muc: Path) -> dict[str, Any]:
    dap_an = json.loads((thu_muc / "dap_an.json").read_text(encoding="utf-8"))
    san_pham = json.loads((thu_muc / "san_pham.json").read_text(encoding="utf-8"))
    mst = str(dap_an.get("ma_so_thue_cong_ty", ""))

    doc: dict[str, dict[str, Any]] = {}
    loi_doc: dict[str, str] = {}
    for tep in sorted(thu_muc.glob("*.xml")):
        try:
            doc[tep.name] = doc_va_kiem(tep.read_bytes(), mst)
        except ValueError as e:
            loi_doc[tep.name] = type(e).__name__     # không in thông điệp: có thể chứa nội dung tệp

    # 1. Trùng: cùng khoá nghiệp vụ là một nhóm. Thiếu khoá thì không nhóm được (đếm riêng, không đoán).
    theo_khoa: dict[str, list[str]] = defaultdict(list)
    khong_khoa: list[str] = []
    for ten, kq in doc.items():
        (theo_khoa[kq["khoa"]] if kq.get("khoa") else khong_khoa).append(ten)
    nhom_du_doan = [g for g in theo_khoa.values() if len(g) > 1]
    trung = _cham(_cap(nhom_du_doan), _cap(dap_an.get("trung", [])))
    trung["cung_tep_tai_lai"] = sum(1 for g in nhom_du_doan if len({doc[t]["ma_bam_tep"] for t in g}) == 1)
    trung["cung_so_khac_tep"] = len(nhom_du_doan) - trung["cung_tep_tai_lai"]
    trung["tep_khong_co_khoa"] = sorted(khong_khoa)
    for k in ("tep_bao_nham", "tep_bo_sot"):
        trung[k] = sorted(" + ".join(sorted(c)) for c in (_cap(nhom_du_doan) - _cap(dap_an.get("trung", [])) if k == "tep_bao_nham"
                                                         else _cap(dap_an.get("trung", [])) - _cap(nhom_du_doan)))

    # 2. Lệch số học, theo tệp.
    co_lech = {ten for ten, kq in doc.items() if any(f["kind"] in LOAI_LECH for f in kq["findings"])}
    lech = _cham(co_lech, set(dap_an.get("lech_so_hoc", [])) & set(doc))

    # 3. Mã hàng: khớp từng dòng có trong đáp án.
    can: dict[str, dict[str, str]] = defaultdict(dict)
    for m in dap_an.get("ma_hang", []):
        can[m["tep"]][str(m["stt"])] = str(m["ref"])
    dem: dict[str, Any] = {"dong_trong_dap_an": 0, "khop_dung": 0, "khop_sai": 0, "khong_khop": 0, "ung_vien_dung_top1": 0, "ung_vien_dung_top3": 0,
           "khong_tim_thay_dong": 0}
    sai: list[str] = []
    for ten_tep, theo_stt in can.items():
        kq_tep = doc.get(ten_tep)
        dong = {d["stt"]: d for d in (kq_tep["hoa_don"]["dong"] if kq_tep else [])}
        for stt, ref in theo_stt.items():
            dem["dong_trong_dap_an"] += 1
            d = dong.get(stt)
            if d is None:
                dem["khong_tim_thay_dong"] += 1
                continue
            m = khop_hang([{"index": 0, "code": d["ma"], "name": d["ten"], "unit": d["don_vi"]}], san_pham, kq_tep["chieu"] or "mua")[0]  # type: ignore[index]  # dong rỗng khi kq_tep None nên không tới đây
            if m["ref"] is not None:
                dem["khop_dung" if str(m["ref"]) == ref else "khop_sai"] += 1
                if str(m["ref"]) != ref:
                    sai.append(f"{ten_tep}#{stt}")
                continue
            dem["khong_khop"] += 1
            refs = [str(u["ref"]) for u in m.get("candidates", [])]
            dem["ung_vien_dung_top1"] += refs[:1] == [ref]
            dem["ung_vien_dung_top3"] += ref in refs
    dem["ty_le_top3_tren_dong_khong_khop"] = _ty_le(dem["ung_vien_dung_top3"], dem["khong_khop"])
    dem["dong_khop_sai"] = sorted(sai)

    return {"so_tep": len(doc), "tep_khong_doc_duoc": loi_doc, "trung": trung, "lech_so_hoc": lech, "ma_hang": dem}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("thu_muc", type=Path)
    ap.add_argument("--json", type=Path, help="ghi kết quả ra tệp JSON")
    a = ap.parse_args(argv)
    kq = do(a.thu_muc)
    ra = json.dumps(kq, ensure_ascii=False, indent=2)
    if a.json:
        a.json.write_text(ra, encoding="utf-8")
    sys.stdout.write(ra + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
