"""
src/api/bao_cao_nen.py — hàng đợi báo cáo khám sổ chạy nền (#407).

VÌ SAO KHÔNG DÙNG `TASK_REGISTRY` CỦA `/chat`
---------------------------------------------
Sổ đó giữ kết quả 24 giờ và có thể nằm ở Redis (có bản sao lưu). Báo cáo khám sổ là cả sổ kho của khách, nặng tới vài MB, và chỉ cần sống tới khi Body lấy
về. Ở đây: chỉ trong RAM, tự xoá sau `GIU_S` giây dù không ai hỏi, đầu vào thả ngay khi tính xong. Brain khởi động lại thì mất, người dùng bấm lập
lại; tệp gốc vẫn ở máy họ. Đúng với một tiến trình uvicorn (`--workers 1`), như mọi trạng thái trong RAM khác của Brain.

Mỗi báo cáo chạy trong một tiến trình con (`src/core/bao_cao_con.py`) nên dừng được khi quá hạn. Chỉ dùng thread và khoá, không dùng asyncio: hàng đợi không
gắn với event loop nào. Nhật ký chỉ có mã trạng thái và vị trí lỗi, không có nội dung (R2).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from pickle import dumps
from typing import Any, Optional

from src.core import metrics
from src.core.serving import Overloaded
from src.core.utils import loai_loi

logger = logging.getLogger("projecta.api.bao_cao_nen")

GOC_REPO = Path(__file__).resolve().parents[2]
LENH = (sys.executable, "-m", "src.core.bao_cao_con")
# Tiến trình con chỉ đọc Excel, không cần khoá API, `DATABASE_URL` hay khoá HMAC. Danh sách cho phép, không phải danh sách cấm: biến bí mật thêm sau này
# cũng không lọt sang.
BIEN_CHO_CON = ("PATH", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "LD_LIBRARY_PATH", "SYSTEMROOT", "LANG", "LC_ALL", "TZ")
DUONG_DAN = "/tools/health-report"        # tên ghi vào nhật ký dùng công cụ: trả ngay hay chạy nền đều là một lượt khám sổ

CHAY_CUNG_LUC = 2
CHO_TOI_DA = 4
MOI_CHU = 2              # một người bấm liên tục không chiếm hết hàng đợi của người khác
HAN_CHAY_S = 300.0
GIU_S = 900.0
GIU_TOI_DA = 50          # số kết quả đã xong giữ cùng lúc, chặn RAM phình

Chu = tuple[str, str, str]                # (khoá HMAC, người dùng, cửa hàng)


@dataclass
class BaoCao:
    chu: Chu
    dau_vao: Optional[tuple[str, dict[str, Any]]]
    dem_luot: bool
    trang_thai: str = "running"           # running | completed | failed, cùng bộ chữ với `/api/v1/task`
    than: bytes = b""                     # JSON của báo cáo
    ma_loi: int = 0
    loi: str = ""
    xong_luc: float = 0.0
    con: Optional["subprocess.Popen[bytes]"] = None
    hen_xoa: Optional[threading.Timer] = None
    bo: bool = False


class KhoBaoCao:
    def __init__(self, *, chay_cung_luc: int = CHAY_CUNG_LUC, cho_toi_da: int = CHO_TOI_DA, moi_chu: int = MOI_CHU, han_chay_s: float = HAN_CHAY_S,
                 giu_s: float = GIU_S, giu_toi_da: int = GIU_TOI_DA, lenh: tuple[str, ...] = LENH) -> None:
        self._tran, self._moi_chu, self._han, self.giu_s, self._giu_toi_da, self._lenh = chay_cung_luc + cho_toi_da, moi_chu, han_chay_s, giu_s, giu_toi_da, lenh
        self._viec: dict[str, BaoCao] = {}
        self._khoa = threading.Lock()
        self._tho = ThreadPoolExecutor(max_workers=chay_cung_luc, thread_name_prefix="bao-cao-nen")

    def nhan(self, chu: Chu, ten: str, tham_so: dict[str, Any], *, dem_luot: bool = True) -> str:
        """Nhận việc, trả mã để hỏi kết quả. `Overloaded` (503 kèm Retry-After) khi hàng đợi đầy."""
        with self._khoa:
            dang = [v.chu for v in self._viec.values() if v.trang_thai == "running"]
            if len(dang) >= self._tran:
                raise Overloaded("Đang có nhiều báo cáo chờ lập, thử lại sau ít phút.", retry_after_s=30)
            if dang.count(chu) >= self._moi_chu:
                raise Overloaded(f"Anh/chị đang có {self._moi_chu} báo cáo chưa xong, chờ xong rồi lập tiếp.", retry_after_s=30)
            ma = uuid.uuid4().hex
            self._viec[ma] = BaoCao(chu=chu, dau_vao=(ten, tham_so), dem_luot=dem_luot)
            self._tho.submit(self._chay, ma, self._viec[ma])
        return ma

    def xem(self, chu: Chu, ma: str) -> Optional[BaoCao]:
        """None khi không có mã đó, đã hết hạn, hoặc là của người khác: ba ca phải trông y hệt nhau, không thì thành máy dò mã."""
        with self._khoa:
            v = self._viec.get(ma)
            return v if v is not None and v.chu == chu and not (v.xong_luc and time.monotonic() - v.xong_luc > self.giu_s) else None

    def dung(self) -> None:
        """Brain tắt: dừng các tiến trình con và bỏ mọi dữ liệu đang giữ."""
        with self._khoa:
            for v in self._viec.values():
                v.bo, v.dau_vao = True, None
                if v.con is not None:
                    v.con.kill()
                if v.hen_xoa is not None:
                    v.hen_xoa.cancel()
            self._viec.clear()

    def _chay(self, ma: str, v: BaoCao) -> None:
        dau_vao, v.dau_vao = v.dau_vao, None
        if v.bo or dau_vao is None:
            return
        try:
            dau, than = self._goi_con(v, dumps(dau_vao))
        except subprocess.TimeoutExpired:
            dau, than = {"ma": 504, "loi": f"Báo cáo chạy quá {self._han / 60:g} phút nên máy đã dừng. Tách bảng theo kho hoặc theo nhóm hàng rồi lập lại."}, b""
        except Exception:                 # không khởi động được tiến trình con, hoặc nó chết giữa chừng
            if not v.bo:                  # tắt máy thì tiến trình con bị giết, không phải lỗi
                logger.error("Tiến trình con lập báo cáo chết: %s", loai_loi())
            dau, than = {"ma": 500}, b""
        if v.bo:
            return
        if vi_tri := dau.get("vi_tri"):
            logger.error("Báo cáo chạy nền hỏng: %s", vi_tri)
        if v.dem_luot:
            metrics.ghi_su_dung(DUONG_DAN, dau["ma"], metrics.muc_dem(*dau["dem"]) if dau["ma"] == 200 else None)
        self._xong(ma, v, dau, than)

    def _goi_con(self, v: BaoCao, vao: bytes) -> tuple[dict[str, Any], bytes]:
        # openpyxl ghi tệp tạm khi dựng phiếu đếm. Tiến trình con bị giết giữa chừng thì không tự dọn được, nên thư mục tạm do bên này xoá (R2).
        with tempfile.TemporaryDirectory(prefix="anser-bao-cao-", ignore_cleanup_errors=True) as tam:
            moi_truong = {k: os.environ[k] for k in BIEN_CHO_CON if k in os.environ} | dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tam)
            return self._chay_con(v, vao, moi_truong)

    def _chay_con(self, v: BaoCao, vao: bytes, moi_truong: dict[str, str]) -> tuple[dict[str, Any], bytes]:
        con = subprocess.Popen(self._lenh, cwd=GOC_REPO, env=moi_truong, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with con:
            with self._khoa:
                v.con = con
                if v.bo:                  # `dung()` chạy đúng lúc tiến trình con vừa sinh ra
                    con.kill()
            try:
                ra, _ = con.communicate(vao, timeout=self._han)
            except BaseException:
                con.kill()
                raise
        dau, _, than = ra.partition(b"\n")
        if con.returncode or not dau:
            raise ChildProcessError(con.returncode)
        return json.loads(dau), than

    def _xong(self, ma: str, v: BaoCao, dau: dict[str, Any], than: bytes) -> None:
        with self._khoa:
            if v.bo:
                return
            v.con, v.than, v.xong_luc = None, than, time.monotonic()
            v.ma_loi, v.loi = (0, "") if dau["ma"] == 200 else (dau["ma"], dau.get("loi") or "Không lập được báo cáo do lỗi trong phần mềm.")
            v.trang_thai = "failed" if v.ma_loi else "completed"
            v.hen_xoa = threading.Timer(self.giu_s, self._xoa, [ma])
            v.hen_xoa.daemon = True
            v.hen_xoa.start()
            xong = sorted((m for m, x in self._viec.items() if x.xong_luc), key=lambda m: self._viec[m].xong_luc)
        for m in xong[:-self._giu_toi_da]:
            self._xoa(m)

    def _xoa(self, ma: str) -> None:
        with self._khoa:
            v = self._viec.pop(ma, None)
        if v is not None and v.hen_xoa is not None:
            v.hen_xoa.cancel()


kho_bao_cao = KhoBaoCao()
