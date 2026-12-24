"""
xem_danh_muc.py — nhìn danh mục hàng TRƯỚC khi ai phải đếm kho: máy đọc tên hàng được tới đâu, mã nào dễ lẫn với mã nào.

Kho có tên ghi lộn xộn thì việc ghép mã kém đi. Chủ kho cần biết điều đó trước khi bỏ công đếm, không phải sau. Chỉ cần mã, tên, đơn vị tính; không cần số lượng hay tiền.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from src.core.cap_ma_hang import DanhMuc, quy_cach
from src.core.inventory import InventoryLine
from src.core.utils import bo_dau

_RAT_GIONG = 0.6
_TOI_DA_KE = 10


def _phan_tram(x: int, n: int) -> str:
    return f"{x} trên {n} mã ({x / n:.0%})"


def _ten(d: InventoryLine) -> str:
    return f"{d.name or '(không có tên)'} ({d.code})"


def xem_danh_muc(lines: list[InventoryLine]) -> list[str]:
    """Các dòng chữ để in ra cho chủ kho. Không nói mã nào đang sai: chỉ nói chỗ nào máy đọc được, chỗ nào không."""
    co_ma = [d for d in lines if d.code]
    if not co_ma:
        return ["Không đọc được mã hàng nào."]
    lap = {m: k for m, k in Counter(d.code for d in co_ma).items() if k > 1}
    dm = DanhMuc.tu(co_ma)
    mot = list(dm.dong.values())
    n = len(dm.dong) + len(lap)
    ra = [f"Danh mục có {n} mã."]

    gan: dict[str, list[tuple[float, str]]] = defaultdict(list)
    ma = list(dm.dong)
    for i, a in enumerate(ma):
        for b in ma[i + 1:]:
            g = dm.giong(a, b)
            if g >= _RAT_GIONG:
                gan[a].append((-g, b))
                gan[b].append((-g, a))
    if ma:
        ra += ["", f"Dễ lẫn: {_phan_tram(len(gan), len(ma))} có ít nhất một mã khác tên rất giống."]
        dai_dien: list[str] = []            # mỗi nhóm kể một mã, không kể mười mã của cùng một nhóm
        da_ke: set[str] = set()
        for a in sorted(gan, key=lambda m: (-len(gan[m]), m)):
            if a not in da_ke and len(dai_dien) < _TOI_DA_KE:
                dai_dien.append(a)
                da_ke |= {a, *(b for _, b in gan[a])}
        for a in dai_dien:
            ra.append(f"- {_ten(dm.dong[a])}: {len(gan[a])} mã rất giống, giống nhất là {_ten(dm.dong[min(gan[a])[1]])}.")

    trung = defaultdict(list)
    for d in mot:
        if d.name:
            trung[" ".join(bo_dau(d.name).split())].append(d.code)
    trung_ten = sorted(v for v in trung.values() if len(v) > 1)
    if trung_ten:
        ra += ["", f"Trùng hệt tên mà khác mã: {len(trung_ten)} nhóm. Máy không phân biệt được các mã này bằng tên."]
        ra += [f"- {', '.join(v[:6])}: {dm.dong[v[0]].name}" for v in trung_ten[:_TOI_DA_KE]]

    # Cùng loại hàng mà phần lớn có ghi cỡ thì tên không ghi cỡ mới là chỗ thiếu; cờ lê, băng dính thì vốn không có lít hay ký.
    loai: dict[str, list[InventoryLine]] = defaultdict(list)
    for d in mot:
        loai[dm.loai_hang(d.code)].append(d)
    thieu_co = [d for ds in loai.values() if sum(quy_cach(d.name or "")[0] is not None for d in ds) * 2 > len(ds) > 2 for d in ds if quy_cach(d.name or "")[0] is None]
    if thieu_co:
        ra += ["", f"Tên không ghi rõ số lít, số ký trong khi hàng cùng loại có ghi: {len(thieu_co)} mã. Các mã này máy không tính được chuyện chiết phuy ra can."]
        ra += [f"- {_ten(d)}" for d in thieu_co[:_TOI_DA_KE]]

    trong = [d for d in mot if len((d.name or "").split()) < 2]
    if trong:
        ra += ["", f"Không có tên hoặc tên chỉ một chữ: {_phan_tram(len(trong), n)}. Máy chỉ còn mã hàng và số lượng để ghép."]
        ra += [f"- {_ten(d)}" for d in trong[:_TOI_DA_KE]]
    if lap:
        ra += ["", f"Mã nằm ở nhiều dòng: {len(lap)} mã, ví dụ {', '.join(sorted(lap)[:5])}. Máy không ghép các mã này, vì không biết lệch nằm ở dòng nào."]
    if not (trung_ten or thieu_co or trong or lap):
        ra += ["", "Không thấy tên nào máy không đọc được."]
    return ra


__all__ = ["xem_danh_muc"]
