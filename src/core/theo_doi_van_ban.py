"""
src/core/theo_doi_van_ban.py — tải hai nguồn văn bản và trả lời yêu cầu "kiểm ngay" của khách.

Phần đọc trang ở `nguon_van_ban` (hàm thuần). Ở đây: tải qua mạng, bộ nhớ đệm, và nói rõ khi dữ liệu đang xem là dữ liệu cũ.

R2: chỉ GET hai trang công khai và trang từng văn bản của chúng. Không tham số nào lấy từ người dùng đi ra ngoài.
Chốt 30/11/2026: chạy theo lịch (lệnh ở `offline_training/theo_doi_van_ban.py`) và theo yêu cầu của khách (`POST /tools/legal-updates`); khách đọc thẳng.
"""

from __future__ import annotations

import datetime as dt
import http.client
import logging
import threading
import time
import urllib.request
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from src.core import han_nghia_vu
from src.core import nguon_van_ban as nvb

logger = logging.getLogger("projecta.core.van_ban")

GIO_VN = dt.timezone(dt.timedelta(hours=7))
TOI_DA_BYTE = 5 * 1024 * 1024
LOI_TAI = (OSError, ValueError, http.client.HTTPException)      # HTTPException: trang đứt giữa chừng (IncompleteRead) không thuộc OSError
CAC_NGUON = (nvb.CONG_VAN_BAN, nvb.CONG_BAO)      # cổng văn bản đọc trước: số hiệu có dấu
TEN_NGUON = {nvb.CONG_VAN_BAN: "Cổng văn bản Chính phủ", nvb.CONG_BAO: "Công báo điện tử"}

DEM_GIAY = 900          # lượt đọc tốt được dùng lại 15 phút
SAN_GIAY = 60           # "kiểm ngay" không hỏi trang nhà nước dày hơn một phút một lần; lượt đọc lỗi cũng chỉ giữ ngần này
TOI_DA_CHI_TIET = 20    # mỗi lượt mở tối đa ngần này trang văn bản để hỏi ngày hiệu lực
NGAN_SACH_CHI_TIET_GIAY = 15.0
HAN_TAI_GIAY = 20

LUU_Y = (
    "Chỉ theo dõi Cổng văn bản Chính phủ và Công báo điện tử. Công văn hướng dẫn, quyết định và hạn nộp của địa phương có thể không có ở đây.",
    "Không thấy văn bản mới KHÔNG có nghĩa là không có quy định mới.",
    "Ngày hiệu lực là ngày chung trang nguồn ghi; từng điều khoản có thể khác. Mở văn bản gốc trước khi làm theo.",
    "Nhãn \"có thể liên quan\" chỉ dựa theo từ khoá, không phải kết luận văn bản áp cho doanh nghiệp nào.",
)

Tai = Callable[[str], bytes]


def _trang_chinh_phu(url: str) -> bool:
    phan = urlsplit(url)
    ten = phan.hostname or ""
    return phan.scheme == "https" and (ten == "chinhphu.vn" or ten.endswith(".chinhphu.vn"))


def tai_trang(url: str, han: float = HAN_TAI_GIAY) -> bytes:
    """GET một trang của chinhphu.vn qua HTTPS; địa chỉ ngoài miền, hay bị chuyển hướng ra ngoài (cổng đăng nhập mạng), là lỗi."""
    if not _trang_chinh_phu(url):
        raise ValueError(f"không phải trang của chinhphu.vn: {urlsplit(url).hostname!r}")
    yeu_cau = urllib.request.Request(url, headers={"User-Agent": "legal-watch/0.1"})
    with urllib.request.urlopen(yeu_cau, timeout=han) as r:  # noqa: S310 — đã kiểm miền
        if not _trang_chinh_phu(r.geturl()):
            raise ValueError(f"bị chuyển hướng tới {urlsplit(r.geturl()).hostname!r}")
        du = r.read(TOI_DA_BYTE + 1)
    if len(du) > TOI_DA_BYTE:
        raise ValueError("trang lớn bất thường")
    return du


def doc_nguon(nguon: str, tai: Tai) -> tuple[list[nvb.VanBan], int]:
    du = tai(nvb.GOC[nguon])
    if nguon == nvb.CONG_VAN_BAN:
        return nvb.doc_cong_van_ban(du.decode("utf-8-sig", "replace"))
    return nvb.doc_rss_cong_bao(du)


def hoi_ngay_hieu_luc(url: str, tai: Tai) -> Optional[dt.date]:
    try:
        return nvb.doc_ngay_hieu_luc(tai(url).decode("utf-8-sig", "replace"))
    except LOI_TAI as e:
        logger.warning("Không đọc được trang văn bản để lấy ngày hiệu lực: %s", type(e).__name__)
        return None


class BoKiemVanBan:
    """
    Trả lời "có gì mới" theo yêu cầu. An toàn khi gọi từ nhiều luồng; một lượt đọc mạng tại một thời điểm.

    Trạng thái chỉ nằm trong bộ nhớ: khởi động lại là mất mốc "đọc tốt gần nhất", và trang hiển thị tự nhớ văn bản người dùng đã xem.
    """

    def __init__(self, tai: Tai = tai_trang, dong_ho: Callable[[], float] = time.monotonic,
                 bay_gio: Callable[[], dt.datetime] = lambda: dt.datetime.now(GIO_VN)) -> None:
        self._tai, self._dong_ho, self._bay_gio = tai, dong_ho, bay_gio
        self._khoa = threading.Lock()
        self._ket_qua: Optional[tuple[float, dict[str, Any]]] = None
        self._lan_truoc: dict[str, list[nvb.VanBan]] = {}
        self._doc_tot: dict[str, str] = {}
        self._hieu_luc: dict[str, dt.date] = {}      # chỉ nhớ ngày ĐỌC ĐƯỢC; chưa đọc được thì lượt sau hỏi lại

    def _con_dung_duoc(self, lam_moi: bool) -> Optional[dict[str, Any]]:
        if self._ket_qua is None:
            return None
        luc, kq = self._ket_qua
        han = SAN_GIAY if lam_moi or not kq["ok"] else DEM_GIAY
        return {**kq, "tu_bo_nho_dem": True} if self._dong_ho() - luc < han else None

    def kiem(self, lam_moi: bool = False) -> dict[str, Any]:
        """`RuntimeError` khi đang có lượt đọc đầu tiên chạy dở (chưa có gì để trả)."""
        if (cu := self._con_dung_duoc(lam_moi)) is not None:
            return cu
        if not self._khoa.acquire(blocking=False):
            if self._ket_qua is not None:
                return {**self._ket_qua[1], "tu_bo_nho_dem": True}
            raise RuntimeError("Đang đọc các nguồn văn bản, thử lại sau ít giây.")
        try:
            if (cu := self._con_dung_duoc(lam_moi)) is not None:
                return cu
            kq = self._doc_moi()
            self._ket_qua = (self._dong_ho(), kq)
            return kq
        finally:
            self._khoa.release()

    def _doc_moi(self) -> dict[str, Any]:
        luc = self._bay_gio()
        cac_nguon: list[dict[str, Any]] = []
        gop: dict[str, tuple[nvb.VanBan, list[str]]] = {}
        for nguon in CAC_NGUON:
            truoc = self._lan_truoc.get(nguon, [])
            try:
                ds, so_hong = doc_nguon(nguon, self._tai)
                loi = nvb.kiem_nguon(nguon, ds, so_hong, [v.khoa for v in truoc], luc.date())
            except LOI_TAI as e:
                logger.warning("Nguồn văn bản %s không đọc được: %s", nguon, type(e).__name__)
                ds, loi = [], [f"Không tải hay đọc được trang nguồn ({type(e).__name__})."]
            du_lieu_cu = not ds and bool(truoc)
            if ds:
                self._lan_truoc[nguon] = ds
            if not loi:
                self._doc_tot[nguon] = luc.isoformat(timespec="minutes")
            hien = ds or truoc
            cac_nguon.append({"ma": nguon, "ten": TEN_NGUON[nguon], "url": nvb.GOC[nguon], "ok": not loi, "loi": loi,
                              "doc_tot_luc": self._doc_tot.get(nguon), "du_lieu_cu": du_lieu_cu,
                              "moi_nhat": max(v.ngay_ban_hanh for v in hien).isoformat() if hien else None})
            for v in hien:
                gop.setdefault(v.khoa, (v, []))[1].append(nguon)

        van_ban = []
        da_hoi, han = 0, self._dong_ho() + NGAN_SACH_CHI_TIET_GIAY
        for v, nguon_co in sorted(gop.values(), key=lambda x: (-x[0].ngay_ban_hanh.toordinal(), not x[0].co_the_lien_quan, x[0].so_hieu)):
            ngay = self._hieu_luc.get(v.url)
            trang_thai = "khong_hoi"
            if v.co_the_lien_quan:
                if ngay is None and da_hoi < TOI_DA_CHI_TIET and self._dong_ho() < han:
                    da_hoi += 1
                    ngay = hoi_ngay_hieu_luc(v.url, self._tai)
                    if ngay is not None:
                        self._hieu_luc[v.url] = ngay
                trang_thai = "da_doc" if ngay else "chua_doc"
            van_ban.append({"khoa": v.khoa, "so_hieu": v.so_hieu, "ngay_ban_hanh": v.ngay_ban_hanh.isoformat(),
                            "ngay_hieu_luc": ngay.isoformat() if ngay else None, "trang_thai_hieu_luc": "da_doc" if ngay else trang_thai,
                            "trich_yeu": v.trich_yeu, "url": v.url, "nguon": nguon_co, "co_the_lien_quan": v.co_the_lien_quan,
                            "han_can_ra_lai": han_nghia_vu.can_cu_lien_quan(v.trich_yeu)})
        return {"ok": all(n["ok"] for n in cac_nguon), "kiem_luc": luc.isoformat(timespec="minutes"), "tu_bo_nho_dem": False,
                "nguon": cac_nguon, "van_ban": van_ban, "luu_y": list(LUU_Y)}
