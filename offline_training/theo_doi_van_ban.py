"""
offline_training/theo_doi_van_ban.py — hỏi hai nguồn công khai "có văn bản nào mới", và nói to khi không hỏi được.

    python offline_training/theo_doi_van_ban.py --trang-thai ~/theo_doi_van_ban.json [--bao-cao bao_cao.md]

Mã thoát 0: cả hai nguồn đọc được và đáng tin. Mã thoát 2: ít nhất một nguồn KHÔNG đáng tin (bộ lập lịch phải báo người). Văn bản mới in ra trong cả hai
trường hợp. Tệp trạng thái giữ các văn bản đã thấy và lần đọc tốt gần nhất của từng nguồn; tệp hỏng thì dừng, không ghi đè.

R2: chỉ đọc trang công khai (POST duy nhất là bấm phân trang), không gửi gì về khách hay người dùng. Lịch chạy (chốt 30/11/2026): GitHub Actions ở repo tài liệu; chỉ cần thư viện chuẩn.
Giới hạn của hai nguồn: xem đầu `src/core/nguon_van_ban.py`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import han_nghia_vu  # noqa: E402
from src.core import nguon_van_ban as nvb  # noqa: E402
from src.core import theo_doi_van_ban as tdvb  # noqa: E402

GIO_VN = tdvb.GIO_VN
TOI_DA_KY_TU_BAO_CAO = 60_000      # bình luận GitHub trần 65.536 ký tự


def doc_trang_thai(tep: Path) -> dict:
    if not tep.exists():
        return {"da_thay": {}, "doc_tot_gan_nhat": {}}
    tt = json.loads(tep.read_text(encoding="utf-8"))
    if not isinstance(tt, dict) or not isinstance(tt.get("da_thay"), dict) or not isinstance(tt.get("doc_tot_gan_nhat"), dict):
        raise ValueError("tệp trạng thái sai hình dạng")
    return tt


def ghi_trang_thai(tep: Path, tt: dict) -> None:
    tep.parent.mkdir(parents=True, exist_ok=True)
    tam = tep.with_name(tep.name + ".tam")
    tam.write_text(json.dumps(tt, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tam, tep)


def _sach(chu: str) -> str:
    """Trích yếu và số hiệu là chữ lấy từ trang ngoài: không cho thành lời nhắc tên (@), thẻ HTML hay cú pháp Markdown trong issue."""
    for cu, moi in (("@", "(a)"), ("<", "("), (">", ")"), ("`", "'"), ("[", "("), ("]", ")"), ("#", "số ")):
        chu = chu.replace(cu, moi)
    return " ".join(chu.split())


def bao_cao_markdown(dau_de: str, loi: list[str], muc: list[tuple[nvb.VanBan, str]]) -> str:
    """Bản để dán vào issue. Quá dài thì cắt ở cuối (văn bản có thể liên quan đứng đầu) và NÓI RA còn bao nhiêu văn bản chưa chép."""
    ra = [f"## {dau_de}", ""]
    if loi:
        ra += ["### CẢNH BÁO: nguồn không tin được", *[f"- {_sach(x)}" for x in loi], ""]
    cuoi = ["", *[f"> {x}" for x in tdvb.LUU_Y]]
    con_lai = TOI_DA_KY_TU_BAO_CAO - len("\n".join(ra + cuoi))
    for i, (v, hieu_luc) in enumerate(muc):
        dong = (f"- {'**Có thể liên quan** · ' if v.co_the_lien_quan else ''}{v.ngay_ban_hanh.isoformat()} · {_sach(v.so_hieu)}{hieu_luc}\n"
                f"  {_sach(v.trich_yeu)}\n  {v.url}")
        if ra_lai := han_nghia_vu.can_cu_lien_quan(v.trich_yeu):
            dong += f"\n  RÀ LẠI BẢNG HẠN (tiêu đề nhắc tới căn cứ của): {'; '.join(ra_lai)}"
        con_lai -= len(dong) + 1
        if con_lai < 200:
            ra.append(f"- … còn {len(muc) - i} văn bản không chép vào đây (quá dài): xem nhật ký lượt chạy hoặc mở trang nguồn.")
            break
        ra.append(dong)
    return "\n".join(ra + cuoi) + "\n"


def chay(tep: Path, tai: tdvb.Tai = tdvb.tai_trang, bay_gio: Optional[dt.datetime] = None, nghi: float = 1.0, bao_cao: Optional[Path] = None) -> int:
    if bao_cao is not None:
        bao_cao.unlink(missing_ok=True)      # tệp báo cáo chỉ có mặt khi lượt NÀY có điều cần báo
    bay_gio = bay_gio or dt.datetime.now(GIO_VN)
    tt = doc_trang_thai(tep)
    lan_dau = not tt["da_thay"]
    da_biet = {k for ds in tt["da_thay"].values() for k in ds}
    moi: dict[str, nvb.VanBan] = {}
    loi: list[str] = []
    for nguon in (nvb.CONG_VAN_BAN, nvb.CONG_BAO):
        cu = tt["da_thay"].get(nguon, {})
        try:
            ds, so_hong, thieu = tdvb.doc_nguon(nguon, tai, da_biet=da_biet, nghi=nghi,
                                                toi_thieu=tdvb.TRANG_TOI_THIEU if cu else tdvb.TRANG_TOI_DA)
            ly_do = nvb.kiem_nguon(nguon, ds, so_hong, cu, bay_gio.date()) + thieu
        except tdvb.LOI_TAI as e:
            ds, ly_do = [], [f"Không tải hay đọc được: {type(e).__name__}: {e}"]
        if ly_do:
            truoc = tt["doc_tot_gan_nhat"].get(nguon, "chưa lần nào")
            loi += [f"[{nguon}] {x}" for x in ly_do] + [f"[{nguon}] Lần đọc tốt gần nhất: {truoc}. Nguồn: {nvb.GOC[nguon]}"]
        else:
            tt["doc_tot_gan_nhat"][nguon] = bay_gio.isoformat(timespec="minutes")
        for v in ds:      # đọc được phần nào thì vẫn báo phần đó
            if v.khoa not in da_biet:
                moi.setdefault(v.khoa, v)      # cổng văn bản đọc trước nên giữ số hiệu có dấu
        if ds:
            tt["da_thay"][nguon] = {**cu, **{v.khoa: cu.get(v.khoa, bay_gio.isoformat(timespec="minutes")) for v in ds}}

    print(f"Kiểm lúc {bay_gio.isoformat(timespec='minutes')}")
    for dong in loi:
        print("CẢNH BÁO", dong)
    # Văn bản nhắc tới căn cứ của một hạn đứng đầu, kể cả khi không dính từ khoá: bản báo cáo dài bị cắt ở cuối.
    xep = sorted(moi.values(), key=lambda v: (not han_nghia_vu.can_cu_lien_quan(v.trich_yeu), not v.co_the_lien_quan,
                                              -v.ngay_ban_hanh.toordinal(), v.so_hieu))
    if lan_dau:
        print(f"Lần đầu: ghi {len(xep)} văn bản làm mốc. Dưới đây chỉ in văn bản có thể liên quan.")
        xep = [v for v in xep if v.co_the_lien_quan or han_nghia_vu.can_cu_lien_quan(v.trich_yeu)]
    else:
        print(f"Văn bản mới: {len(xep)} (có thể liên quan: {sum(v.co_the_lien_quan for v in xep)})")
    da_hoi = 0
    muc: list[tuple[nvb.VanBan, str]] = []
    for v in xep:
        hieu_luc = ""
        if v.co_the_lien_quan:
            ngay = None
            if da_hoi < tdvb.TOI_DA_CHI_TIET:
                da_hoi += 1
                time.sleep(nghi)
                ngay = tdvb.hoi_ngay_hieu_luc(v.url, tai)
            hieu_luc = f" | hiệu lực {ngay.isoformat()}" if ngay else " | hiệu lực: CHƯA ĐỌC ĐƯỢC, mở văn bản"
        muc.append((v, hieu_luc))
        nhan = "*" if v.co_the_lien_quan else " "
        print(f"{nhan} {v.ngay_ban_hanh.isoformat()} {v.so_hieu}{hieu_luc}\n    {v.trich_yeu}\n    {v.url}")
        if ra_lai := han_nghia_vu.can_cu_lien_quan(v.trich_yeu):
            print(f"    RÀ LẠI BẢNG HẠN (tiêu đề nhắc tới căn cứ của): {'; '.join(ra_lai)}")
    print("Dấu * là gợi ý theo từ khoá, không phải kết luận văn bản áp cho ai. Ngày hiệu lực là ngày chung trang nguồn ghi, từng điều khoản có thể khác.")
    print("Không thấy gì mới KHÔNG có nghĩa là không có quy định mới.")
    sys.stdout.flush()      # in xong mới ghi: hỏng giữa chừng thì lượt sau báo lại
    if bao_cao is not None and (lan_dau or muc or loi):
        dau_de = (f"Lập mốc lần đầu (hoặc mất trạng thái cũ), {bay_gio.isoformat(timespec='minutes')}" if lan_dau
                  else f"{len(muc)} văn bản mới, kiểm lúc {bay_gio.isoformat(timespec='minutes')}")
        bao_cao.parent.mkdir(parents=True, exist_ok=True)
        bao_cao.write_text(bao_cao_markdown(dau_de, loi, muc), encoding="utf-8")
    ghi_trang_thai(tep, tt)
    return 2 if loi else 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Báo văn bản mới trên cổng văn bản Chính phủ và Công báo điện tử.")
    p.add_argument("--trang-thai", required=True, type=Path, help="tệp JSON giữ trạng thái giữa các lượt (đặt ngoài repo)")
    p.add_argument("--bao-cao", type=Path, help="ghi bản Markdown vào tệp này khi có văn bản mới, nguồn lỗi, hoặc lượt lập mốc")
    a = p.parse_args(argv)
    for luong in (sys.stdout, sys.stderr):
        if hasattr(luong, "reconfigure"):
            luong.reconfigure(encoding="utf-8", errors="replace")
    try:
        return chay(a.trang_thai.expanduser(), bao_cao=a.bao_cao)
    except (OSError, ValueError) as e:
        print(f"CẢNH BÁO Dừng, không ghi trạng thái: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
