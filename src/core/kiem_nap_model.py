"""
src/core/kiem_nap_model.py — thử nạp model kho tri thức trong TIẾN TRÌNH CON trước khi nạp thật (#289).

VÌ SAO
------
Đo 28/11/2026 trên một máy Windows (Python 3.14, torch CPU): nạp một tài liệu vào kho tri thức (`POST /knowledge/documents`)
làm CẢ TIẾN TRÌNH Brain chết. `bge-m3` nạp xong, bắt đầu nhúng thì `python.exe` thoát với `0xC0000005` (access violation)
trong `VCRUNTIME140.dll`, không có traceback Python. Lỗi ở mã native (torch), nên `try/except` không bắt được: mọi chức năng
AI mất tới khi có người bật lại, và `pytest` trên máy đó chết giữa chừng.

CÁCH LÀM
--------
Trước lần nạp đầu tiên của mỗi model, chạy MỘT tiến trình con cùng trình thông dịch, cùng biến môi trường: nạp đúng model đó
với đúng tham số rồi nhúng (hoặc xếp hạng) một câu thử cố định. Câu thử là hằng số, không phải dữ liệu khách.

- Con thoát 0: nạp thật trong tiến trình chính như cũ.
- Con thoát bằng mã của chính nó (thiếu thư viện, lỗi Python như sai tên model): KHÔNG chặn. Tiến trình chính nạp như cũ và
  gặp đúng lỗi đó dưới dạng exception thường, không chết. Nhờ vậy hành vi với lỗi thường không đổi.
- Con CHẾT (mã thoát khác: tín hiệu trên Linux, `0xC0000005` trên Windows...): ném `KhoTriThucKhongChayDuoc`. Route trả 503
  kèm lời giải thích; Brain sống, các chức năng không cần kho tri thức vẫn chạy. Kết quả này nhớ tới khi khởi động lại.
  Hệ quả khi bật `KB_KIEM_TRUOC=1` trên Linux: con bị hệ điều hành giết vì hết RAM (OOM) cũng tính là chết, kho tắt tới khi
  khởi động lại. Chấp nhận: máy thiếu RAM để nạp model thì tiến trình chính nạp cũng dễ chết theo.

Bật bằng `KB_KIEM_TRUOC`: `auto` (mặc định, chỉ trên Windows, nơi đã thấy lỗi), `1` (luôn), `0` (tắt). Giá trị khác là lỗi
cấu hình. Chi phí: lần nạp đầu của mỗi model chậm thêm đúng một lần nạp model (con tải vào bộ nhớ đệm Hugging Face, cha dùng lại,
không tải hai lần).

Chạy tay để chẩn đoán một máy (#289 mục 1): `python offline_training/chan_doan_kho_tri_thuc.py` (thử cả embedder lẫn reranker, in mã thoát).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from typing import Any, Optional

logger = logging.getLogger("projecta.kiem_nap_model")

HAN_GIAY = 900               # lần đầu phải tải bge-m3 (~2,3 GB); quá hạn thì không kết luận, lần sau thử lại
MA_THIEU_THU_VIEN = 113        # con không import được sentence_transformers: để tiến trình chính tự báo như cũ
MA_LOI_PYTHON = 114            # con gặp exception Python: lỗi thường, tiến trình chính gặp lại dưới dạng exception, không chết

# Mã chạy trong tiến trình con. Không import gì của `src` để con chỉ làm đúng một việc: nạp model và chạy một lần.
_MA_CON = r"""
import json, sys
loai, ten, kw = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
try:
    import sentence_transformers as st
except ImportError:
    sys.exit(%d)
except BaseException as exc:   # import hỏng mà không phải ImportError (vd OSError khi nạp DLL): lỗi thường, không phải chết
    print(type(exc).__name__, str(exc)[:300], file=sys.stderr)
    sys.exit(%d)
try:
    if loai == "embedder":
        st.SentenceTransformer(ten, **kw).encode(["kiểm tra nạp model"])
    else:
        st.CrossEncoder(ten, **kw).predict([("kiểm tra", "kiểm tra nạp model")])
except BaseException as exc:
    print(type(exc).__name__, str(exc)[:300], file=sys.stderr)
    sys.exit(%d)
""" % (MA_THIEU_THU_VIEN, MA_LOI_PYTHON, MA_LOI_PYTHON)


class KhoTriThucKhongChayDuoc(RuntimeError):
    """Model kho tri thức làm tiến trình con chết khi nạp: không nạp trong tiến trình chính, route trả 503."""


# (loại, tên, tham số) -> None nếu nạp được, chuỗi lỗi nếu tiến trình con chết. Nhớ tới khi khởi động lại.
_KET_QUA: dict[tuple[str, str, str], Optional[str]] = {}


def bat_kiem() -> bool:
    gia_tri = os.getenv("KB_KIEM_TRUOC", "auto").strip().lower() or "auto"
    if gia_tri == "auto":
        return sys.platform == "win32"
    if gia_tri in {"1", "0"}:
        return gia_tri == "1"
    raise ValueError(f"KB_KIEM_TRUOC={gia_tri!r} không hợp lệ; chỉ nhận auto, 1, 0.")


def mo_ta_ma_thoat(ma: int) -> str:
    """Mã thoát đọc được: tín hiệu POSIX hoặc mã NTSTATUS của Windows (in dạng hex, vd 0xC0000005)."""
    if ma < 0:
        return f"bị tín hiệu {-ma} giết"
    if ma >= 0xC0000000:
        ten = {0xC0000005: "access violation", 0xC00000FD: "stack overflow", 0xC0000409: "stack buffer overrun"}.get(ma, "")
        return f"mã thoát 0x{ma:08X}" + (f" ({ten})" if ten else "")
    return f"mã thoát {ma}"


def kiem_truoc(loai: str, ten: str, tham_so: dict[str, Any], han_giay: float = HAN_GIAY) -> str:
    """
    Thử nạp `ten` (loại `embedder` hoặc `reranker`) với `tham_so` trong tiến trình con. Ném `KhoTriThucKhongChayDuoc` nếu
    con chết; không làm gì nếu tắt kiểm, đã kiểm rồi, hay con báo lỗi thường. `tham_so` phải dựng được bằng JSON.

    Trả trạng thái để người chẩn đoán đọc: `tat`, `da_kiem`, `ok`, `thieu_thu_vien`, `loi_python`, `qua_han`.
    """
    if not bat_kiem():
        return "tat"
    khoa = (loai, ten, json.dumps(tham_so, sort_keys=True))
    if khoa in _KET_QUA:
        loi = _KET_QUA[khoa]
        if loi:
            raise KhoTriThucKhongChayDuoc(loi)
        return "da_kiem"

    logger.info("Thử nạp %s %s trong tiến trình con trước (#289)", loai, ten)
    try:
        kq = subprocess.run(
            [sys.executable, "-c", _MA_CON, loai, ten, khoa[2]],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=han_giay, env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        # Không kết luận, không nhớ: có thể chỉ là mạng chậm khi tải lần đầu. Tiến trình chính nạp như cũ.
        logger.warning("Thử nạp %s %s quá %.0f giây; bỏ qua bước kiểm lần này", loai, ten, han_giay)
        return "qua_han"

    if kq.returncode in (0, MA_THIEU_THU_VIEN, MA_LOI_PYTHON):
        if kq.returncode == MA_LOI_PYTHON:
            logger.warning("Thử nạp %s %s: lỗi Python ở tiến trình con (%s); tiến trình chính sẽ báo lỗi như thường",
                           loai, ten, kq.stderr.strip()[-300:])
        # Chỉ NHỚ là an toàn khi con đã chạy qua `.encode()`/`.predict()` (mã 0). Lỗi Python hay thiếu thư viện thì con chưa
        # tới đoạn native: có thể chỉ là mạng rớt lúc tải lần đầu. Nhớ chúng là "an toàn" thì lần sau bỏ qua bước thử, và máy
        # có lỗi native vẫn chết như trước #289 (wikiepeidia tái hiện, review #308). Như nhánh quá hạn: không kết luận.
        if kq.returncode == 0:
            _KET_QUA[khoa] = None
        return {0: "ok", MA_THIEU_THU_VIEN: "thieu_thu_vien"}.get(kq.returncode, "loi_python")

    loi = (f"Nạp {loai} {ten} làm tiến trình con chết ({mo_ta_ma_thoat(kq.returncode)}). Brain không nạp model này để khỏi "
           f"chết theo; kho tri thức tạm tắt, các chức năng khác vẫn chạy. Thường do phiên bản Python/torch trên máy này "
           f"(#289: thấy trên Windows, Python 3.14). Chẩn đoán: python offline_training/chan_doan_kho_tri_thuc.py. Sửa môi trường rồi khởi động lại Brain.")
    logger.error("%s Đuôi stderr: %s", loi, kq.stderr.strip()[-500:])
    _KET_QUA[khoa] = loi
    raise KhoTriThucKhongChayDuoc(loi)

