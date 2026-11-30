"""
offline_training/theo_doi_van_ban.py — hỏi hai nguồn công khai "có văn bản nào mới", và nói to khi không hỏi được.

    python offline_training/theo_doi_van_ban.py --trang-thai ~/theo_doi_van_ban.json

Mã thoát 0: cả hai nguồn đọc được và đáng tin. Mã thoát 2: ít nhất một nguồn KHÔNG đáng tin (bộ lập lịch phải báo người). Văn bản mới in ra trong cả hai
trường hợp. Tệp trạng thái giữ các văn bản đã thấy và lần đọc tốt gần nhất của từng nguồn; tệp hỏng thì dừng, không ghi đè.

R2: chỉ GET trang công khai, không gửi gì về khách hay người dùng. Chạy máy nào, bao lâu một lần là việc của bộ lập lịch (chưa chọn).
Giới hạn của hai nguồn: xem đầu `src/core/nguon_van_ban.py`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import nguon_van_ban as nvb  # noqa: E402

GIO_VN = dt.timezone(dt.timedelta(hours=7))
TOI_DA_BYTE = 5 * 1024 * 1024
TOI_DA_CHI_TIET = 20      # mỗi lượt chỉ mở ngần này trang chi tiết để hỏi ngày hiệu lực: không dồn tải lên trang công
MIEN = ".chinhphu.vn"
LOI_TAI = (OSError, ValueError, http.client.HTTPException)      # HTTPException: trang đứt giữa chừng (IncompleteRead) không thuộc OSError

Tai = Callable[[str], bytes]


def tai_trang(url: str) -> bytes:
    """GET một trang của chinhphu.vn qua HTTPS; bị chuyển hướng ra miền khác (cổng đăng nhập mạng, trang lạ) thì coi là lỗi."""
    yeu_cau = urllib.request.Request(url, headers={"User-Agent": "legal-watch/0.1"})
    with urllib.request.urlopen(yeu_cau, timeout=45) as r:  # noqa: S310 — địa chỉ cố định, kiểm miền sau chuyển hướng
        cuoi = urlsplit(r.geturl())
        if cuoi.scheme != "https" or not (cuoi.hostname or "").endswith(MIEN):
            raise ValueError(f"bị chuyển hướng tới {cuoi.hostname!r}")
        du = r.read(TOI_DA_BYTE + 1)
    if len(du) > TOI_DA_BYTE:
        raise ValueError("trang lớn bất thường")
    return du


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


def doc_nguon(nguon: str, tai: Tai) -> tuple[list[nvb.VanBan], int]:
    du = tai(nvb.GOC[nguon])
    if nguon == nvb.CONG_VAN_BAN:
        return nvb.doc_cong_van_ban(du.decode("utf-8-sig", "replace"))
    return nvb.doc_rss_cong_bao(du)


def chay(tep: Path, tai: Tai = tai_trang, bay_gio: Optional[dt.datetime] = None, nghi: float = 1.0) -> int:
    bay_gio = bay_gio or dt.datetime.now(GIO_VN)
    tt = doc_trang_thai(tep)
    lan_dau = not tt["da_thay"]
    da_biet = {k for ds in tt["da_thay"].values() for k in ds}
    moi: dict[str, nvb.VanBan] = {}
    loi: list[str] = []
    for nguon in (nvb.CONG_VAN_BAN, nvb.CONG_BAO):
        cu = tt["da_thay"].get(nguon, {})
        try:
            ds, so_hong = doc_nguon(nguon, tai)
            ly_do = nvb.kiem_nguon(nguon, ds, so_hong, cu, bay_gio.date())
        except LOI_TAI as e:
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
    xep = sorted(moi.values(), key=lambda v: (not v.co_the_lien_quan, -v.ngay_ban_hanh.toordinal(), v.so_hieu))
    if lan_dau:
        print(f"Lần đầu: ghi {len(xep)} văn bản làm mốc. Dưới đây chỉ in văn bản có thể liên quan.")
        xep = [v for v in xep if v.co_the_lien_quan]
    else:
        print(f"Văn bản mới: {len(xep)} (có thể liên quan: {sum(v.co_the_lien_quan for v in xep)})")
    da_hoi = 0
    for v in xep:
        hieu_luc = ""
        if v.co_the_lien_quan:
            ngay = None
            if da_hoi < TOI_DA_CHI_TIET:
                da_hoi += 1
                time.sleep(nghi)
                try:
                    ngay = nvb.doc_ngay_hieu_luc(tai(v.url).decode("utf-8-sig", "replace"))
                except LOI_TAI:
                    ngay = None
            hieu_luc = f" | hiệu lực {ngay.isoformat()}" if ngay else " | hiệu lực: CHƯA ĐỌC ĐƯỢC, mở văn bản"
        nhan = "*" if v.co_the_lien_quan else " "
        print(f"{nhan} {v.ngay_ban_hanh.isoformat()} {v.so_hieu}{hieu_luc}\n    {v.trich_yeu}\n    {v.url}")
    print("Dấu * là gợi ý theo từ khoá, không phải kết luận văn bản áp cho ai. Ngày hiệu lực là ngày chung trang nguồn ghi, từng điều khoản có thể khác.")
    print("Không thấy gì mới KHÔNG có nghĩa là không có quy định mới.")
    sys.stdout.flush()      # in xong mới ghi: hỏng giữa chừng thì lượt sau báo lại
    ghi_trang_thai(tep, tt)
    return 2 if loi else 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Báo văn bản mới trên cổng văn bản Chính phủ và Công báo điện tử.")
    p.add_argument("--trang-thai", required=True, type=Path, help="tệp JSON giữ trạng thái giữa các lượt (đặt ngoài repo)")
    a = p.parse_args(argv)
    for luong in (sys.stdout, sys.stderr):
        if hasattr(luong, "reconfigure"):
            luong.reconfigure(encoding="utf-8", errors="replace")
    try:
        return chay(a.trang_thai.expanduser())
    except (OSError, ValueError) as e:
        print(f"CẢNH BÁO Dừng, không ghi trạng thái: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
