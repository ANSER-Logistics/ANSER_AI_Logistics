"""
src/core/bao_cao_con.py — lập báo cáo khám sổ trong một TIẾN TRÌNH CON (`python -m src.core.bao_cao_con`), cho đường chạy nền (#407).

Kho 5.000 mã lệch nhiều thì phép ghép cặp chạy cả phút bằng Python thuần. Chạy trong thread thì không dừng được khi quá hạn, và giữ GIL làm mọi
request khác chậm theo. Tiến trình con thì dừng được, và chết vì hết RAM cũng không kéo Brain chết theo.

Tiến trình con tự đặt trần RAM (`TRAN_RAM`): một tệp nén 150 KB có thể bung ra hơn 1 GB. Windows không có `resource` nên ở đó không có trần này.

Giao thức, đầu vào và kết quả đi qua ống dẫn trong RAM (R2). Riêng openpyxl ghi tệp tạm khi dựng phiếu đếm; tiến trình cha đặt thư mục tạm riêng và xoá nó:
    vào: pickle của (tên việc, tham số). Chỉ tiến trình cha ghi vào đây, không phải dữ liệu từ mạng.
    ra:  một dòng JSON {"ma", "loi", "dem"}, rồi thân JSON của báo cáo khi "ma" là 200.
"""

from __future__ import annotations

import base64
import json
import pickle
import sys
from collections.abc import Callable
from typing import Any

from src.core.bao_cao_kham_so import lap_bao_cao
from src.core.kham_so_tu_tep import lap_bao_cao_tu_tep
from src.core.utils import loai_loi

TRAN_RAM = 1024 ** 3          # kho 5.000 mã lệch 500 mã dùng khoảng 0,26 GB

VIEC: dict[str, Callable[..., dict[str, Any]]] = {"du_lieu": lap_bao_cao, "tep": lap_bao_cao_tu_tep}


def tra_ve(kq: dict[str, Any]) -> dict[str, Any]:
    """Kết quả của `lap_bao_cao` ở dạng gửi được qua JSON. Đường trả ngay và đường chạy nền dùng chung, nên hai bên luôn ra cùng một thứ."""
    return {
        **{k: v for k, v in kq.items() if k not in ("noi_dung", "phieu_dem")},
        "docx_base64": base64.b64encode(kq["noi_dung"]).decode("ascii"),
        "phieu_dem_base64": base64.b64encode(kq["phieu_dem"]).decode("ascii") if kq["phieu_dem"] else None,
    }


def dem_cua(kq: dict[str, Any]) -> tuple[int, bool]:
    """(số phát hiện, có phần nào chưa kiểm được không) cho nhật ký dùng công cụ."""
    return sum(kq["tom_tat"]["so_phat_hien"].values()), bool(kq["chua_kiem"])


def loi_cua(exc: ValueError | OverflowError | RuntimeError) -> tuple[int, str]:
    """(mã HTTP, câu cho người dùng)."""
    if isinstance(exc, OverflowError):          # tổng hai số hữu hạn vẫn có thể thành vô cực
        return 422, "có số tiền quá lớn để cộng"
    return (422 if isinstance(exc, ValueError) else 503), str(exc)


def chay(vao: bytes) -> tuple[dict[str, Any], bytes]:
    try:
        ten, tham_so = pickle.loads(vao)
        try:
            kq = VIEC[ten](**tham_so)
        except (ValueError, OverflowError, RuntimeError) as exc:
            ma, loi = loi_cua(exc)
            return {"ma": ma, "loi": loi}, b""
        return {"ma": 200, "dem": dem_cua(kq)}, json.dumps(tra_ve(kq), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except MemoryError:
        return {"ma": 413, "loi": "Tệp quá lớn để lập báo cáo. Xoá các sheet, cột không cần hoặc tách bảng theo kho rồi lập lại."}, b""
    except Exception:
        # Thông báo lỗi có thể chứa dữ liệu của khách: chỉ gửi tên loại và vị trí về cho nhật ký.
        return {"ma": 500, "vi_tri": loai_loi()}, b""


def dat_tran_ram(tran: int = TRAN_RAM) -> None:
    try:
        import resource
    except ImportError:          # Windows
        return
    _, cung = resource.getrlimit(resource.RLIMIT_DATA)
    resource.setrlimit(resource.RLIMIT_DATA, (tran if cung == resource.RLIM_INFINITY else min(tran, cung), cung))


def main() -> int:
    dat_tran_ram()
    ong_ra, sys.stdout = sys.stdout.buffer, sys.stderr          # thư viện nào lỡ in ra màn hình cũng không làm hỏng giao thức
    dau, than = chay(sys.stdin.buffer.read())
    ong_ra.write(json.dumps(dau).encode("ascii") + b"\n" + than)
    ong_ra.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
