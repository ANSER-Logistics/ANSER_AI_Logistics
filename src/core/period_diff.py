"""
src/core/period_diff.py — đối chiếu HAI LẦN XUẤT cùng một kỳ, tìm số cũ đã đổi.

VÌ SAO CẦN
----------
Mọi phép kiểm trong `inventory.py` chỉ nhìn được MỘT bản báo cáo. Chúng bắt
được sổ tự mâu thuẫn với chính nó, nhưng mù hoàn toàn trước một loại chuyện khác:
sổ hôm nay hợp lệ, sổ tháng trước cũng hợp lệ, mà hai bản kể hai câu chuyện
khác nhau về CÙNG một quãng thời gian.

Đã gặp trên sổ thật: số xuất luỹ kế của một mã giảm đi, và đúng lượng ấy mọc lên
ở một mã khác, làm mã nhận bị âm kho. Một phiếu xuất đã đổi mã hàng. Không bản
báo cáo đơn lẻ nào nhìn ra được chuyện đó.

SỐ ĐỔI KHÔNG CÓ NGHĨA LÀ SỬA BẬY
--------------------------------
Bảng tổng hợp không cho thấy phiếu nào, nên máy chỉ được nói: số cũ, số mới,
chênh bao nhiêu, rồi HỎI. Đổi mã một phiếu có khi là kế toán sửa cho ĐÚNG. Luỹ kế
giảm cũng có thể do phiếu điều chỉnh giảm ghi số âm. Giá trị nhập đổi mà số lượng
giữ nguyên có thể do phân bổ chi phí mua hàng, chiết khấu nhận sau, hoá đơn về
sau giá tạm tính. Máy cũng không biết kỳ trước đã khoá sổ hay nộp báo cáo chưa.

ĐIỀU DỄ BÁO NHẦM NHẤT
---------------------
Với giá vốn BÌNH QUÂN CUỐI KỲ, `out_value` đổi trong khi `out_qty` giữ nguyên
là chuyện BÌNH THƯỜNG: kỳ dài hơn thì bình quân được tính lại trên nhiều lần
nhập hơn. Bắt chỗ này sẽ tạo ra một trận báo động giả trên gần như mọi mã.
`in_value` đổi mà `in_qty` giữ nguyên thì hiếm hơn hẳn, đủ để hỏi một câu.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Optional

from src.core.bieu_mau import _luong, _tien
from src.core.findings import finding as _tao_finding
from src.core.findings import sap_xep
from src.core.inventory import InventoryLine
from src.core.inventory_import import ParseResult
from src.core.utils import bo_dau

# Cùng dung sai với inventory.py — kế toán làm tròn đến đồng.
_QTY_TOL = 0.01
_VALUE_TOL = 2.0

# Các cột luỹ kế: cùng ngày bắt đầu thì bản xuất sau thường chỉ bằng hoặc cao hơn bản trước.
_LUY_KE = (
    ("in_qty", "in_value", "nhập"),
    ("out_qty", "out_value", "xuất"),
)


@dataclass
class ChenhLech:
    """Một con số đã đổi giữa hai lần xuất."""
    code: str
    truong: str          # "nhập" / "xuất" / "tồn đầu kỳ"
    truoc: float
    sau: float

    @property
    def chenh(self) -> float:
        return self.sau - self.truoc


def _finding(
    kind: str,
    severity: str,
    code: Optional[str],
    product: Optional[str],
    title: str,
    evidence: dict[str, Any],
    suggestion: str,
    money_impact: Optional[float] = None,
) -> dict[str, Any]:
    """Thứ tự tham số riêng của module này; hình dạng thì dùng chung findings.py."""
    return _tao_finding(kind, severity, title, evidence, suggestion,
                        code=code, product=product, money_impact=money_impact)


_COT_SO = ("opening_qty", "opening_value", "in_qty", "in_value", "out_qty", "out_value", "closing_qty", "closing_value")


def _lap_chi_muc(lines: list[InventoryLine]) -> dict[str, InventoryLine]:
    """Mã -> dòng. Một mã ở nhiều dòng (bảng nhiều kho mà dòng không ghi kho) thì cộng lại: lấy một dòng bất kỳ là so kho này với kho kia khi thứ tự kho đổi."""
    ra: dict[str, InventoryLine] = {}
    for d in lines:
        ma = str(d.code or "").strip()
        if not ma:
            continue
        cu = ra.get(ma)
        if cu is None:
            ra[ma] = d
            continue
        cong: dict[str, Any] = {}
        for cot in _COT_SO:
            x, y = getattr(cu, cot), getattr(d, cot)
            cong[cot] = None if x is None or y is None else x + y       # một dòng chưa biết giá trị thì tổng cũng chưa biết
        ra[ma] = replace(cu, **cong)
    return ra


def _ten_kho(ban: ParseResult) -> dict[str, str]:
    """Tên kho viết thường -> tên như trong tệp. Lấy từ từng dòng khi dòng nào cũng ghi kho, không thì từ tiêu đề."""
    ten = [d.warehouse for d in ban.lines] if _dong_nao_cung_ghi_kho(ban) else ban.warehouse.split(",")
    return {k.strip().lower(): k.strip() for k in ten if k.strip()}


def _dong_nao_cung_ghi_kho(ban: ParseResult) -> bool:
    return bool(ban.lines) and all(d.warehouse.strip() for d in ban.lines)


def _so_sanh_duoc(truoc: ParseResult, sau: ParseResult) -> list[str]:
    """
    Hai bản có so được không. Trả danh sách lý do KHÔNG so được — rỗng là so được.

    Thà từ chối so còn hơn so bừa rồi báo một loạt 'sửa hồi tố' chỉ vì người
    dùng chọn nhầm kho hoặc nhầm ngày bắt đầu.
    """
    ly_do: list[str] = []

    kho_t, kho_s = _ten_kho(truoc), _ten_kho(sau)
    if kho_t and kho_s and set(kho_t) != set(kho_s):
        hai_ten = f"'{', '.join(kho_t.values())}' và '{', '.join(kho_s.values())}'"
        if not set(kho_t) & set(kho_s):
            ly_do.append(f"Hai bản khác kho: {hai_ten}.")
        elif not (_dong_nao_cung_ghi_kho(truoc) and _dong_nao_cung_ghi_kho(sau)):
            ly_do.append(f"Hai bản không cùng số kho: {hai_ten}, mà bảng không ghi dòng nào thuộc kho nào nên không tách được phần chung. Xuất lại hai bản cho cùng các kho.")

    if not truoc.period_start or not sau.period_start:
        ly_do.append("Thiếu ngày bắt đầu kỳ ở ít nhất một bản.")
    elif truoc.period_start != sau.period_start:
        ly_do.append(
            f"Hai bản khác ngày bắt đầu: {truoc.period_start} và {sau.period_start}. "
            "Số luỹ kế của hai kỳ khác gốc thì không so trực tiếp được."
        )

    if truoc.period_end and sau.period_end and sau.period_end < truoc.period_end:
        ly_do.append(
            f"Bản đưa vào làm 'sau' ({sau.period_end}) lại kết thúc TRƯỚC bản 'trước' "
            f"({truoc.period_end}) — nhiều khả năng truyền nhầm thứ tự hai tham số."
        )

    return ly_do


def _tim_ma_nhan(
    giam: ChenhLech,
    chi_muc_truoc: dict[str, InventoryLine],
    chi_muc_sau: dict[str, InventoryLine],
    truong_qty: str,
) -> list[str]:
    """
    Mã nào TĂNG đúng bằng lượng mã kia GIẢM — ứng viên của một phiếu đã đổi mã hàng.

    Khớp đúng bằng chứ không xấp xỉ. Đây là gợi ý điều tra, không phải kết luận:
    hai con số bằng nhau vẫn có thể là trùng hợp, nên trả về TẤT CẢ ứng viên
    thay vì chọn hộ một cái. Mã chưa có ở bản trước thì tính là tăng từ 0.
    """
    can = abs(giam.chenh)
    if can <= _QTY_TOL:
        return []
    ra: list[str] = []
    for ma, dong_sau in chi_muc_sau.items():
        if ma == giam.code:
            continue
        dong_truoc = chi_muc_truoc.get(ma)
        qty_truoc = getattr(dong_truoc, truong_qty) if dong_truoc is not None else 0.0
        tang = getattr(dong_sau, truong_qty) - qty_truoc
        if abs(tang - can) <= _QTY_TOL:
            ra.append(ma)
    return sorted(ra)


def _tra_theo_so(
    ds: Iterable[tuple[str, float, Optional[float]]]
) -> Callable[[float, Optional[float]], list[str]]:
    """
    Hàm tra: (số lượng, giá trị) -> các mã trong `ds` có đúng cả hai số đó.

    Giá trị chưa biết không phải là bằng nhau. Số lượng 0 thì mã nào cũng giống mã nào: không tra.
    Xếp theo giá trị rồi dò nhị phân: hai bảng vài nghìn mã khác hẳn nhau mà so từng cặp thì
    thành hàng chục triệu phép so.
    """
    theo_gia = sorted((v, m, q) for m, q, v in ds if v is not None)
    gia = [v for v, _, _ in theo_gia]

    def tra(qty: float, value: Optional[float]) -> list[str]:
        if value is None or abs(qty) <= _QTY_TOL:
            return []
        tu, den = bisect_left(gia, value - _VALUE_TOL), bisect_right(gia, value + _VALUE_TOL)
        return [m for _, m, q in theo_gia[tu:den] if abs(q - qty) <= _QTY_TOL]

    return tra


_CUNG_DON_VI = {"kilogam": "kg", "kilogram": "kg", "ky": "kg", "ki": "kg", "l": "lit", "litre": "lit", "liter": "lit", "chiec": "cai", "pcs": "cai"}


def _don_vi(d: InventoryLine) -> str:
    tron = bo_dau(d.unit).strip(" .")
    return _CUNG_DON_VI.get(tron, tron)


def _khac_don_vi(a: InventoryLine, b: InventoryLine) -> bool:
    """Hai đơn vị tính ĐÃ BIẾT mà khác nhau. Một bên bỏ trống thì chưa nói được là khác."""
    x, y = _don_vi(a), _don_vi(b)
    return bool(x and y and x != y)


def _ten_khac_han(a: InventoryLine, b: InventoryLine) -> bool:
    """Hai tên ĐÃ BIẾT mà chung chưa tới một nửa số chữ của tên ngắn hơn."""
    x, y = (set(re.findall(r"\w+", bo_dau(d.name))) for d in (a, b))
    return bool(x and y) and len(x & y) * 2 < min(len(x), len(y))


def _cap_doi_ma(mat: dict[str, InventoryLine], moi: dict[str, InventoryLine]) -> dict[str, str]:
    """
    Mã biến mất -> mã mới xuất hiện có tồn đầu kỳ bằng nhau cả số lượng lẫn giá trị: nghi là một
    mã được đổi tên. Khác đơn vị tính thì hai số lượng không so được với nhau, không ghép.

    Chỉ ghép khi mỗi bên có đúng MỘT ứng viên: hai mã cùng số dư thì không đoán hộ.
    """
    tra = _tra_theo_so((m, b.opening_qty, b.opening_value) for m, b in moi.items())
    ung_vien = {cu: [m for m in tra(a.opening_qty, a.opening_value) if not _khac_don_vi(a, moi[m])]
                for cu, a in mat.items()}
    dem = Counter(m for ds in ung_vien.values() for m in ds)
    return {cu: ds[0] for cu, ds in ung_vien.items() if len(ds) == 1 and dem[ds[0]] == 1}


def _tra_ma_nhan_so(
    ct: dict[str, InventoryLine], cs: dict[str, InventoryLine], bo_qua: set[str]
) -> Callable[[InventoryLine], list[str]]:
    """
    Hàm tra cho một mã biến mất chưa ghép được: các mã có tồn đầu kỳ hoặc số nhập TĂNG đúng bằng
    số của mã đó, cả số lượng lẫn giá trị. Trả hết ứng viên, vì có thể chỉ là trùng số.
    """
    def tang(qty: str, val: str) -> Iterable[tuple[str, float, Optional[float]]]:
        for ma, b in cs.items():
            if ma in bo_qua:
                continue
            a, vb = ct.get(ma), getattr(b, val)
            va = getattr(a, val) if a is not None else 0.0      # mã chưa có thì tăng từ 0
            yield (ma, getattr(b, qty) - (getattr(a, qty) if a is not None else 0.0),
                   None if va is None or vb is None else vb - va)

    dau_ky = _tra_theo_so(tang("opening_qty", "opening_value"))
    nhap = _tra_theo_so(tang("in_qty", "in_value"))

    def tra(d: InventoryLine) -> list[str]:
        ung_vien = {*dau_ky(d.opening_qty, d.opening_value), *nhap(d.in_qty, d.in_value)}
        return sorted(m for m in ung_vien if not _khac_don_vi(d, cs[m]))

    return tra


def _ke_ma(ds: list[str]) -> str:
    """Tối đa ba mã trong câu; danh sách đủ nằm ở bằng chứng."""
    return ", ".join(ds[:3]) + (f" và {len(ds) - 3} mã khác" if len(ds) > 3 else "")


def _tang_giam(chenh: float) -> str:
    return "tăng" if chenh > 0 else "giảm"


def _so_luong(x: float, d: InventoryLine) -> str:
    return f"{_luong(x)} {d.unit or ''}".strip()


def doi_chieu_hai_lan_xuat(truoc: ParseResult, sau: ParseResult) -> dict[str, Any]:
    """
    So hai lần xuất cùng một kỳ. `truoc` là bản xuất SỚM hơn.

    Bảng nhiều kho mà dòng nào cũng ghi kho thì so TỪNG kho có ở cả hai bản, không phụ thuộc thứ tự kho. Kho chỉ có ở một bản thì báo một phát hiện và không so.

    Trả về {"findings": [...], "warnings": [...], "summary": {...}} — findings
    cùng hình dạng với `audit_inventory` để dùng lại chỗ hiển thị.
    """
    canh_bao = _so_sanh_duoc(truoc, sau)
    tom_tat: dict[str, Any] = {
        "kho": sau.warehouse or truoc.warehouse,
        "kỳ_bắt_đầu": truoc.period_start,
        "bản_trước_đến": truoc.period_end,
        "bản_sau_đến": sau.period_end,
        "số_mã_bản_trước": len(truoc.lines),
        "số_mã_bản_sau": len(sau.lines),
        "so_sánh_được": not canh_bao,
    }
    if canh_bao:
        return {"findings": [], "warnings": canh_bao, "summary": tom_tat}

    kho_t, kho_s = _ten_kho(truoc), _ten_kho(sau)
    if _dong_nao_cung_ghi_kho(truoc) and _dong_nao_cung_ghi_kho(sau) and (len(kho_t) > 1 or len(kho_s) > 1):
        return _so_tung_kho(truoc, sau, kho_t, kho_s, tom_tat)

    ct, cs = _lap_chi_muc(truoc.lines), _lap_chi_muc(sau.lines)
    fs: list[dict[str, Any]] = []
    chung = sorted(set(ct) & set(cs))

    mat = {ma: ct[ma] for ma in sorted(set(ct) - set(cs))}
    # Mã mới không có tồn đầu kỳ là hàng nhập lần đầu trong kỳ, hoàn toàn bình thường.
    moi = {ma: cs[ma] for ma in sorted(set(cs) - set(ct)) if abs(cs[ma].opening_qty) > _QTY_TOL}
    doi_ma = _cap_doi_ma(mat, moi)
    doi_ma_khac_ten = {cu for cu, m in doi_ma.items() if _ten_khac_han(mat[cu], moi[m])}
    tra_ma_nhan = _tra_ma_nhan_so(ct, cs, set(doi_ma.values()))

    # --- 1. Mã biến mất khỏi bản sau -------------------------------------
    for ma, d in mat.items():
        bang_chung: dict[str, Any] = {
            "tồn_cuối_bản_trước": d.closing_qty, "giá_trị_cuối_bản_trước": d.closing_value,
        }
        if ma in doi_ma:
            m = doi_ma[ma]
            b = cs[m]
            # Một chuyện thì một phát hiện: không báo thêm "mã mới xuất hiện" cho mã nhận.
            fs.append(_finding(
                "line_disappeared", "trung bình", ma, d.label(),
                f"Có thể mã {ma} đã đổi thành mã {m}",
                bang_chung | {
                    "có_thể_đổi_thành_mã": m,
                    "tên_mã_cũ": d.name or None, "tên_mã_mới": b.name or None,
                    "tồn_đầu_kỳ": b.opening_qty, "giá_trị_đầu_kỳ": b.opening_value,
                },
                f"Mã {ma} không còn ở bản này, mã {m} mới xuất hiện với tồn đầu kỳ bằng đúng số "
                f"của mã cũ ({_so_luong(b.opening_qty, b)}). "
                + (f"Nhưng hai tên khác hẳn nhau: '{d.name}' (đơn vị: {d.unit or 'chưa biết'}) và "
                   f"'{b.name}' (đơn vị: {b.unit or 'chưa biết'}), nên cũng có thể chỉ là trùng số. "
                   if ma in doi_ma_khac_ten else "Đổi mã hàng là chuyện bình thường. ")
                + "Hỏi kế toán: có phải đổi mã không, và người giữ kho với người lập phiếu đã biết "
                "mã mới chưa?",
                # Chỉ tên mã đổi, chưa thấy đồng nào đổi: tồn của mã nằm ở bằng chứng, không phải
                # tiền ảnh hưởng. Số nhập, xuất có đổi thì mục 4 và 5 báo riêng, kèm tiền.
                money_impact=None,
            ))
            continue
        nhan = tra_ma_nhan(d)
        if nhan:
            bang_chung["mã_có_số_tăng_đúng_bằng"] = nhan
        fs.append(_finding(
            "line_disappeared", "cao", ma, d.label(),
            "Mã hàng có ở lần xuất trước, không còn ở lần xuất sau",
            bang_chung,
            "Có thể mã đã được đổi hoặc gộp sang mã khác, chứng từ của mã đã bỏ ghi sổ, hoặc bản "
            "sau lọc bớt hàng khi xuất bảng. "
            + (f"Tồn đầu kỳ hoặc số nhập của mã {_ke_ma(nhan)} tăng đúng bằng số của mã này, cũng "
               f"có thể chỉ là trùng số. Hỏi kế toán: mã {ma} có phải đã đổi hoặc gộp sang mã "
               f"{'đó' if len(nhan) == 1 else 'nào trong số đó'} không?"
               if nhan else "Hỏi kế toán: mã này giờ nằm ở đâu?"),
            money_impact=abs(d.closing_value) if d.closing_value is not None else None,
        ))

    # --- 2. Mã mới mà đã có tồn đầu kỳ -----------------------------------
    for ma in sorted(set(moi) - set(doi_ma.values())):
        d = moi[ma]
        fs.append(_finding(
            "opening_appeared", "cao", ma, d.label(),
            "Mã mới xuất hiện nhưng đã có tồn đầu kỳ",
            {"tồn_đầu_kỳ": d.opening_qty, "giá_trị_đầu_kỳ": d.opening_value},
            "Cùng ngày bắt đầu kỳ mà lần xuất trước không có mã này. Có thể kế toán nhập bổ sung "
            "số dư đầu kỳ (kể cả vì công ty gửi số liệu chậm), đổi hoặc tách mã, hoặc bản trước "
            "lọc bớt hàng. Hỏi kế toán: số dư đầu kỳ này lấy từ đâu?",
            money_impact=abs(d.opening_value) if d.opening_value is not None else None,
        ))

    # --- 3. Tồn đầu kỳ đổi -----------------------------------------------
    # Cùng một ngày bắt đầu thì số dư đầu kỳ lẽ ra không đổi. Máy không biết kỳ trước đã khoá sổ
    # hay nộp báo cáo chưa, nên hỏi số nào khớp báo cáo đã nộp chứ không nói báo cáo đó sai.
    hoi_dau_ky = (
        "Có thể kế toán nhập bổ sung số dư đầu kỳ (kể cả vì công ty gửi chứng từ kỳ trước chậm), "
        "chuyển số dư giữa hai mã, hoặc sửa chứng từ kỳ trước. Hỏi kế toán: số nào khớp báo cáo "
        "tài chính kỳ trước? Nếu kỳ trước đã nộp báo cáo thì xem có phải điều chỉnh không."
    )
    for ma in chung:
        a, b = ct[ma], cs[ma]
        chenh = b.opening_qty - a.opening_qty
        # Chưa biết giá trị ở một bản thì không nói được giá trị có đổi hay không.
        chenh_gt = (None if a.opening_value is None or b.opening_value is None
                    else b.opening_value - a.opening_value)
        tien = abs(chenh_gt) if chenh_gt is not None and abs(chenh_gt) > _VALUE_TOL else None
        bang_chung, doi = {}, []
        if abs(chenh) > _QTY_TOL:
            bang_chung = {"đầu_kỳ_bản_trước": a.opening_qty, "đầu_kỳ_bản_sau": b.opening_qty,
                          "chênh": round(chenh, 4)}
            doi.append(f"Tồn đầu kỳ {_tang_giam(chenh)} {_so_luong(abs(chenh), b)}")
        if chenh_gt is not None and tien is not None:
            bang_chung |= {"giá_trị_bản_trước": a.opening_value, "giá_trị_bản_sau": b.opening_value,
                           "chênh_giá_trị" if doi else "chênh": round(chenh_gt)}
            doi.append(f"{'giá trị' if doi else 'Giá trị tồn đầu kỳ'} {_tang_giam(chenh_gt)} "
                       f"{_tien(round(abs(chenh_gt)))} đồng")
        if not doi:
            continue
        # Số lượng và giá trị của một mã cùng đổi là MỘT chuyện: một phát hiện.
        fs.append(_finding(
            "opening_changed", "cao", ma, b.label(),
            ("Tồn đầu kỳ" if abs(chenh) > _QTY_TOL else "Giá trị tồn đầu kỳ")
            + " đổi giữa hai lần xuất",
            bang_chung,
            f"{', '.join(doi)} so với bản xuất trước, dù cùng ngày bắt đầu. " + hoi_dau_ky,
            money_impact=tien,
        ))

    # Từ đây mã nghi được đổi tên so với chính dòng của mã cũ: nếu là một mã hàng thì số luỹ kế
    # phải nối tiếp nhau.
    ma_cu = {m: cu for cu, m in doi_ma.items()}
    ct_noi = ct | {m: ct[cu] for m, cu in ma_cu.items()}
    so_tiep = chung + sorted(ma_cu)

    def o_ma_cu(ma: str) -> str:
        return f" (ở mã {ma_cu[ma]})" if ma in ma_cu else ""

    # --- 4. Luỹ kế nhập/xuất GIẢM ----------------------------------------
    for ma in so_tiep:
        a, b = ct_noi[ma], cs[ma]
        for truong_qty, truong_val, ten in _LUY_KE:
            qa, qb = getattr(a, truong_qty), getattr(b, truong_qty)
            if qb - qa >= -_QTY_TOL:
                continue

            giam = ChenhLech(ma, ten, qa, qb)
            nhan = _tim_ma_nhan(giam, ct_noi, cs, truong_qty)
            va, vb = getattr(a, truong_val), getattr(b, truong_val)
            tien = abs(vb - va) if (va is not None and vb is not None) else None
            luong = _luong(abs(giam.chenh))

            bang_chung = {
                f"{ten}_bản_trước": qa, f"{ten}_bản_sau": qb,
                "chênh": round(qb - qa, 4),
                f"giá_trị_{ten}_bản_trước": va, f"giá_trị_{ten}_bản_sau": vb,
            }
            goi_y = (
                f"Bản trước ghi {ten} {_luong(qa)}{o_ma_cu(ma)}, bản này còn {_luong(qb)}, "
                f"giảm {luong}. "
            )
            if nhan:
                bang_chung["mã_tăng_đúng_bằng_lượng_này"] = nhan
                goi_y += (
                    f"Cùng lúc mã {nhan[0]} tăng đúng {luong}. " if len(nhan) == 1
                    else f"Cùng lúc các mã {', '.join(nhan)} mỗi mã tăng đúng {luong}. "
                ) + (
                    "Có thể một phiếu đã đổi từ mã này sang mã kia, và có khi là kế toán sửa cho "
                    "đúng. Cũng có thể chỉ là trùng số. Hỏi kế toán: có đổi phiếu nào không, vì "
                    "sao, và đã đếm lại kho các mã này chưa?"
                )
            else:
                goi_y += (
                    "Có thể một chứng từ đã sửa, xoá hoặc bỏ ghi sổ (kể cả sửa cho đúng), có phiếu "
                    "điều chỉnh giảm hay hàng trả lại ghi số âm, công ty gửi chứng từ đính chính "
                    "sau, hoặc hai bản xuất lọc khác nhau. Hỏi kế toán: số này đổi vì chứng từ nào?"
                )

            fs.append(_finding(
                "history_decreased", "cao", ma, b.label(),
                f"Số {ten} luỹ kế giảm so với bản xuất trước",
                bang_chung, goi_y, money_impact=tien,
            ))

    # --- 5. Giá trị nhập đổi mà số lượng giữ nguyên ----------------------
    # Chỉ xét cột NHẬP. Cột XUẤT đổi giá trị khi số lượng không đổi là hệ quả
    # bình thường của giá vốn bình quân cuối kỳ (xem docstring đầu file).
    for ma in so_tiep:
        a, b = ct_noi[ma], cs[ma]
        if abs(a.in_qty - b.in_qty) > _QTY_TOL:
            continue
        if a.in_value is None or b.in_value is None:
            continue
        chenh = b.in_value - a.in_value
        if abs(chenh) <= _VALUE_TOL:
            continue
        fs.append(_finding(
            "purchase_value_changed", "trung bình", ma, b.label(),
            "Giá trị nhập đổi trong khi số lượng nhập không đổi",
            {"số_lượng_nhập": b.in_qty,
             "giá_trị_bản_trước": a.in_value, "giá_trị_bản_sau": b.in_value,
             "chênh": round(chenh)},
            f"Số lượng nhập không đổi nhưng giá trị nhập {_tang_giam(chenh)} "
            f"{_tien(round(abs(chenh)))} đồng so với bản trước{o_ma_cu(ma)}. Có thể là phân bổ chi "
            "phí vận chuyển mua hàng, chiết khấu hoặc giảm giá nhận sau, hoá đơn về sau giá tạm "
            "tính (kể cả vì công ty gửi hoá đơn chậm), hàng trả lại hay chuyển kho được tính lại "
            "giá, hoặc sửa đơn giá. Hỏi kế toán: khoản này là chứng từ nào?",
            money_impact=abs(chenh),
        ))

    return _tong_ket(fs, len(chung), tom_tat, any(
        # Nghi đổi mã thì số cũ vẫn nguyên, chỉ tên mã khác: chưa phải là số cũ đã đổi. Hai tên
        # khác hẳn thì chưa chắc là một mã, nên vẫn tính.
        f["kind"] in ("history_decreased", "opening_changed", "line_disappeared")
        and ("có_thể_đổi_thành_mã" not in f["evidence"] or f["code"] in doi_ma_khac_ten)
        for f in fs
    ))


def _so_tung_kho(truoc: ParseResult, sau: ParseResult, kho_t: dict[str, str], kho_s: dict[str, str], tom_tat: dict[str, Any]) -> dict[str, Any]:
    """So riêng từng kho chung rồi gộp phát hiện, mỗi phát hiện kèm tên kho."""
    fs: list[dict[str, Any]] = []
    so_ma, sua_hoi_to = 0, False
    for khoa in (k for k in kho_t if k in kho_s):
        kq = doi_chieu_hai_lan_xuat(*(
            replace(ban, warehouse=kho_s[khoa], lines=[replace(d, warehouse="") for d in ban.lines if d.warehouse.strip().lower() == khoa])
            for ban in (truoc, sau)))
        so_ma += kq["summary"]["số_mã_so_được"]
        sua_hoi_to = sua_hoi_to or kq["summary"]["có_sửa_hồi_tố"]
        fs += [f | {"evidence": {"kho": kho_s[khoa], **f["evidence"]}} for f in kq["findings"]]
    le = {"chỉ_có_ở_bản_trước": [t for k, t in kho_t.items() if k not in kho_s], "chỉ_có_ở_bản_sau": [t for k, t in kho_s.items() if k not in kho_t]}
    if any(le.values()):
        tom_tat["kho_không_so"] = le["chỉ_có_ở_bản_trước"] + le["chỉ_có_ở_bản_sau"]
        fs.append(_finding(
            "warehouse_not_compared", "trung bình", None, None, "Có kho chỉ nằm ở một trong hai bản",
            {k: v for k, v in le.items() if v},
            f"Chỉ so các kho có ở cả hai bản. Chưa so: {', '.join(tom_tat['kho_không_so'])}. Muốn soát kho này thì xuất lại hai bản cho cùng các kho.",
        ))
    return _tong_ket(fs, so_ma, tom_tat, sua_hoi_to)


def _tong_ket(fs: list[dict[str, Any]], so_ma: int, tom_tat: dict[str, Any], sua_hoi_to: bool) -> dict[str, Any]:
    fs = sap_xep(fs)
    tom_tat.update({
        "số_mã_so_được": so_ma,
        "số_phát_hiện": len(fs),
        "có_sửa_hồi_tố": sua_hoi_to,
        # `money_impact=None` nghĩa là CHƯA QUY RA TIỀN ĐƯỢC (xem `findings.py`), khác 0.
        # Cộng chúng như 0 thì "tổng tiền ảnh hưởng" — con số đầu bảng chủ doanh nghiệp
        # đọc — thấp hơn thực tế mà không nói. Chỉ cộng phần ĐÃ quy ra tiền, và đếm
        # riêng phần chưa. KHÔNG dùng `warnings` để báo: với Body, `warnings` không rỗng
        # nghĩa là Brain TỪ CHỐI so hai bản (xem `BrainPeriodDiff.warnings` trong brain.ts).
        "tổng_tiền_ảnh_hưởng": round(
            sum(f["money_impact"] for f in fs if f["money_impact"] is not None)
        ),
        "số_phát_hiện_chưa_quy_ra_tiền": sum(1 for f in fs if f["money_impact"] is None),
    })
    return {"findings": fs, "warnings": [], "summary": tom_tat}
