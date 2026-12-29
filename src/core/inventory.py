"""
src/core/inventory.py — kiểm toán tồn kho + cầu nối giá vốn. CODE THUẦN, KHÔNG LLM (P1).

NGHIỆP VỤ
---------
Doanh nghiệp vừa phân phối dầu nhớt vừa làm vận tải. Phần mềm kế toán (MISA /
Fast / Bravo) xuất ra bảng "TỔNG HỢP TỒN KHO" theo cùng một hình dạng:

    Mã hàng | Tên hàng | ĐVT | Đầu kỳ (SL, GT, ĐGBQ) | Nhập kho (…) | Xuất kho (…) | Cuối kỳ (…)

Bảng đó *luôn* cân đối về cộng trừ — phần mềm tự tính. Nhưng cân đối KHÔNG có
nghĩa là đúng: tồn âm, số lượng và giá trị ngược dấu, hàng có số lượng mà không
có giá trị — tất cả đều nằm dưới lớp cân đối và không ai nhìn ra bằng mắt.

VÌ SAO LÀ CODE, KHÔNG PHẢI LLM
------------------------------
Cùng lý do đã chốt cho reporting.py (27/07/2026): con số tài chính sai mà *nghe
có vẻ đúng* là loại lỗi tệ nhất. Ở đây còn nặng hơn — output là lời buộc tội sổ
sách. Một phát hiện sai làm chủ DN mất niềm tin ngay lập tức, một phát hiện bỏ
sót thì vô hại. Nên mọi kiểm tra ở đây phải chứng minh được, kèm bằng chứng để
đối chiếu tay. LLM chỉ diễn giải (nhánh REPORT).

BÀI HỌC 30/07/2026 — GIỚI HẠN CỦA BẢNG TỔNG HỢP
------------------------------------------------
Bản đầu của module này có một kiểm tra sai: nó coi "đơn giá tồn cuối cao hơn
mọi giá đầu vào" là bằng chứng sổ ghi sai. Chạy trên sổ thật thì nó gắn cờ oan
hàng loạt mã, không mã nào sai.

`in_value / in_qty` là giá nhập *bình quân cả kỳ*, không phải giá từng lô. Với
FIFO và giá tăng dần, hàng bán ra là lô cũ rẻ, hàng nằm lại là lô mới đắt, nên
đơn giá tồn cuối vượt giá nhập bình quân là kết quả ĐÚNG, với chữ ký
xuất < bình quân < tồn cuối.

Nguyên tắc rút ra: bảng tổng hợp không cho thấy giá từng lô, nên mọi kết luận
về *cách tính* giá vốn đều nằm ngoài tầm chứng minh của nó. Một quy tắc bắn
trên hàng chục mã cùng lúc thì nghi quy tắc trước, đừng nghi sổ sách.

VÌ SAO ĐÂY LÀ MẢNH GHÉP CÒN THIẾU CỦA BÁO CÁO LÃI LỖ
----------------------------------------------------
reporting.build_report phải tự thú "chỉ 62% doanh thu có giá vốn" vì không ai
nhập giá vốn theo từng dòng bán. Cột "Xuất kho / Giá trị" trong bảng này CHÍNH
LÀ giá vốn, ở mức từng mã hàng. `unit_cost_table` + `fill_missing_cogs` bắc cầu
sang SaleLine để lãi gộp tính được trên gần 100% doanh thu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from src.core.findings import finding

# --- Dung sai -------------------------------------------------------------
# Phần mềm kế toán làm tròn đến đồng; đừng báo lỗi vì chênh 1 đồng.
_QTY_TOL = 0.01
_VALUE_TOL = 2.0            # đồng
_UNIT_TOL = 1.0             # đồng/ĐVT — dùng khi so đơn giá

# --- Ngưỡng nghiệp vụ (đổi được, có lý do) --------------------------------
_PRICE_JUMP_PCT = 10.0      # giá nhập lệch >=10% so với giá tồn đầu kỳ
_COST_DRIFT_PCT = 5.0       # giá vốn hàng tồn lệch >=5% so với hàng đã bán
_METHOD_MIN_SPREAD_PCT = 1.0  # biên giá tối thiểu để phân biệt FIFO / bình quân
_DEAD_MIN_DAYS = 90         # kỳ ngắn hơn 90 ngày thì "chưa xuất" là bình thường
_SLOW_DAYS_OF_SUPPLY = 365  # tồn đủ bán trên 1 năm = vốn chôn
# Đơn giá nhập gấp ba (hay còn một phần ba) giá tồn đầu kỳ: thị trường không nhảy như vậy trong một kỳ, còn gõ thừa số 0 hay ghi "thùng" thành "chai" thì có.
_LECH_GIA_GAP = 3.0
# Giá trị treo ở mã đã hết hàng mà nhỏ hơn mức này (đồng) thường chỉ là phần làm tròn đơn giá bình quân dồn lại.
_DU_LAM_TRON = 10_000.0
_BO_QUA_LAM_TRON = 1_000.0      # dưới mức này không báo: lẻ do nhân chia đơn giá, kế toán nào cũng gặp hằng ngày
# Chỉ nói "giá xuất kho của mã này lạc khỏi cách tính chung" khi cách tính chung đã rõ: ít nhất từng này mã đọc được, và tỷ lệ này khớp bình quân cả kỳ.
_CACH_TINH_TOI_THIEU_MA = 5
# Bốn ô của một dòng làm tròn tới số nguyên thì đẳng thức lệch nhiều nhất 2 đơn vị.
_LECH_NHO_SL = 2.0
_CACH_TINH_TY_LE = 0.7

_SEVERITY_ORDER = {"cao": 0, "trung bình": 1, "thấp": 2}


@dataclass
class InventoryLine:
    """
    Một dòng của bảng TỔNG HỢP TỒN KHO.

    `None` ở cột giá trị nghĩa là CHƯA BIẾT, không phải 0 — giữ đúng nguyên tắc
    của reporting.py. Kho khuyến mại thường có giá trị bằng 0 *thật* (hàng không
    được ghi nhận giá vốn), đó là một phát hiện riêng chứ không phải thiếu dữ liệu.
    """
    code: str
    name: str = ""
    unit: str = ""
    opening_qty: float = 0.0
    opening_value: Optional[float] = None
    in_qty: float = 0.0
    in_value: Optional[float] = None
    out_qty: float = 0.0
    out_value: Optional[float] = None
    closing_qty: float = 0.0
    closing_value: Optional[float] = None
    warehouse: str = ""     # tên kho của dòng khi bảng gồm nhiều kho; trống = bảng không ghi theo dòng

    # -- tiện ích nội bộ ---------------------------------------------------
    def label(self) -> str:
        return f"{self.code} {self.name}".strip()

    def _unit_cost(self, qty: float, value: Optional[float]) -> Optional[float]:
        if value is None or qty <= _QTY_TOL:
            return None
        return value / qty

    def opening_unit(self) -> Optional[float]:
        return self._unit_cost(self.opening_qty, self.opening_value)

    def in_unit(self) -> Optional[float]:
        return self._unit_cost(self.in_qty, self.in_value)

    def out_unit(self) -> Optional[float]:
        return self._unit_cost(self.out_qty, self.out_value)

    def closing_unit(self) -> Optional[float]:
        return self._unit_cost(self.closing_qty, self.closing_value)

    def input_units(self) -> list[float]:
        """Mọi đơn giá đã ĐI VÀO kho trong kỳ (tồn đầu + nhập)."""
        return [u for u in (self.opening_unit(), self.in_unit()) if u is not None]


def _dong_viet(x: float) -> str:
    return f"{round(x):,}".replace(",", ".")


def _thap_phan(x: float) -> str:
    return f"{x:.1f}".replace(".", ",").removesuffix(",0")


def _finding(
    kind: str,
    severity: str,
    line: Optional[InventoryLine],
    title: str,
    evidence: dict[str, Any],
    suggestion: str,
    money_impact: Optional[float] = None,
) -> dict[str, Any]:
    """Một phát hiện luôn kèm bằng chứng số để chủ DN đối chiếu tay được."""
    return finding(
        kind, severity, title, evidence, suggestion,
        code=line.code if line else None,
        product=line.label() if line else None,
        unit=line.unit if line else None,
        money_impact=money_impact,
    )


# ---------------------------------------------------------------------------
# Từng phép kiểm tra — mỗi hàm trả về list phát hiện cho MỘT dòng
# ---------------------------------------------------------------------------

def _check_balance(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Đầu kỳ + nhập − xuất = cuối kỳ, cả số lượng lẫn giá trị. Một dòng hỏng là MỘT phát hiện, dù lệch ở cột nào.

    Phần mềm kế toán tự cộng được, nên lệch ở đây gần như luôn là lỗi của TỆP (cắt cột, sửa tay) chứ chưa phải của sổ. Lệch đáng kể (mức cao) thì `audit_inventory` dừng các
    phép soát suy từ đơn giá và lượng xuất: chạy tiếp thì một ô sai đẻ ra bốn năm phát hiện vô nghĩa. Lệch cỡ làm tròn (mức trung bình) thì mọi phép soát vẫn chạy.
    """
    lech: list[str] = []
    bang_chung: dict[str, Any] = {}
    nho = True
    exp_qty = line.opening_qty + line.in_qty - line.out_qty
    if abs(exp_qty - line.closing_qty) > _QTY_TOL:
        lech.append("số lượng")
        nho = _lech_lam_tron(exp_qty - line.closing_qty, _LECH_NHO_SL, line.opening_qty, line.in_qty, line.out_qty, line.closing_qty)
        bang_chung |= {"đầu_kỳ": line.opening_qty, "nhập": line.in_qty, "xuất": line.out_qty, "cuối_kỳ_phải_là": round(exp_qty, 2), "cuối_kỳ_ghi": line.closing_qty}
    if line.opening_value is not None and line.in_value is not None and line.out_value is not None and line.closing_value is not None:
        exp_val = line.opening_value + line.in_value - line.out_value
        if abs(exp_val - line.closing_value) > _VALUE_TOL:
            gia_tri = {"đầu_kỳ": line.opening_value, "nhập": line.in_value, "xuất": line.out_value, "cuối_kỳ_phải_là": round(exp_val), "cuối_kỳ_ghi": line.closing_value}
            bang_chung |= {f"giá_trị_{k}": v for k, v in gia_tri.items()} if lech else gia_tri
            lech.append("giá trị")
            nho = nho and _lech_lam_tron(exp_val - line.closing_value, _BO_QUA_LAM_TRON, line.opening_value, line.in_value, line.out_value, line.closing_value)
    if not lech:
        return []
    chu = " và ".join(lech)
    return [_finding(
        "balance_mismatch", "trung bình" if nho else "cao", line, f"{chu[0].upper()}{chu[1:]} không cân đối", bang_chung,
        "Lệch rất nhỏ so với số phát sinh, thường do tệp làm tròn khi xuất. Muốn chắc thì xuất lại tệp với đủ phần thập phân." if nho else
        "Dòng này trong tệp không cộng đúng. Phần mềm kế toán thường tự cộng đúng, nên nghi tệp thiếu cột hoặc bị sửa tay: xuất lại tệp. "
        "Trừ tồn âm và giá trị ngược dấu, các nhận xét khác về mã này tạm dừng.",
    )]


def _lech_lam_tron(lech: float, tran: float, *cac_so: float) -> bool:
    """Lệch không quá `tran` và không quá 1% số lớn nhất của dòng: cỡ làm tròn, không phải tệp hỏng."""
    return abs(lech) <= min(tran, 0.01 * max(abs(x) for x in cac_so)) + 1e-9


def _don_gia_quy_doi(line: InventoryLine) -> tuple[Optional[float], str]:
    """
    Đơn giá đáng tin nhất để quy một số lượng ra tiền, kèm TÊN NGUỒN.

    Trả kèm nguồn để người đọc báo cáo tự kiểm lại được — một con số tiền không
    nói nó lấy đơn giá ở đâu thì không đối chiếu tay được.
    """
    for gia, nguon in (
        (line.in_unit(), "giá nhập bình quân trong kỳ"),
        (line.opening_unit(), "giá vốn tồn đầu kỳ"),
        (line.out_unit(), "giá vốn bình quân đã xuất"),
    ):
        if gia is not None and gia > 0:
            return gia, nguon
    return None, ""


def _check_qty_rounded_zero(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Số lượng 0 nhưng giá trị KHÁC 0 ở cùng một cột: dấu hiệu cột số lượng đã bị làm tròn về 0 (Brain#202).

    Hàng bán theo lít hay kg lẻ (0,4 lít) xuất ra Excel với định dạng số nguyên thì ô hiện 0 hoặc bị lưu 0, còn cột giá trị vẫn giữ số thật. Bộ đọc thấy
    "hết hàng" trong khi giá trị còn đó, và mọi phép tính đơn giá, tồn chậm, hàng chết sau đó lệch theo mà không báo. Chỉ CẢNH BÁO (mức trung bình), không
    sửa số: cũng có khi đó là bút toán điều chỉnh giá trị không kèm số lượng, kế toán biết. `None` ở cột giá trị là chưa biết, không xét (R1).
    Chỉ xét NHẬP và XUẤT: tồn đầu, tồn cuối đã có `_check_value_sign`, thêm phát hiện thứ hai cho cùng một ô là hai định nghĩa (R4).
    """
    cot = (("nhập trong kỳ", line.in_qty, line.in_value), ("xuất trong kỳ", line.out_qty, line.out_value))
    nghi = [(ten, qty, gia_tri) for ten, qty, gia_tri in cot if abs(qty) <= _QTY_TOL and gia_tri is not None and abs(gia_tri) > _VALUE_TOL]
    if not nghi:
        return []
    return [_finding(
        "quantity_rounded_to_zero", "trung bình", line,
        "Có giá trị mà số lượng bằng 0",
        {"các_cột": [{"cột": ten, "số_lượng": qty, "giá_trị": round(gia_tri)} for ten, qty, gia_tri in nghi]},
        "Có thể là phân bổ chi phí mua hàng hoặc bút toán điều chỉnh giá trị, khi đó bình thường. Hàng tính theo lít hoặc kg lẻ thì xem tệp có làm tròn số lượng về 0 không, "
        "nếu có thì xuất lại với phần thập phân.",
    )]


def _check_negative(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Tồn cuối âm = sổ ghi xuất nhiều hơn số có. Kho thật không âm được, nên có phiếu ghi sai hoặc ghi thiếu; phiếu nào thì bảng này không cho biết.

    `money_impact`: giá trị âm đang treo trên sổ nếu có; không thì quy số lượng âm ra tiền theo đơn giá gần nhất, kèm tên nguồn. Không quy được thì None (chưa biết).
    """
    if line.closing_qty >= -_QTY_TOL:
        return []

    thieu = abs(line.closing_qty)
    bang_chung: dict[str, Any] = {
        "đầu_kỳ": line.opening_qty, "nhập": line.in_qty, "xuất": line.out_qty,
        "cuối_kỳ": line.closing_qty, "thiếu": round(thieu, 2),
    }
    # Bảng tổng hợp không cho biết nguyên nhân nào đúng, nên kể đủ, không chọn hộ. Cặp mã nghi nhầm: `cap_ma_hang.cap_tu_ton_am`.
    goi_y = ("Các nguyên nhân hay gặp: phiếu xuất ghi nhầm mã của hàng gần giống; phiếu nhập chưa vào sổ, kể cả vì công ty gửi hoá đơn chậm; "
             "ghi sai đơn vị tính (thùng, can thành chai, lít) hoặc nhầm kho; hàng khách trả chưa nhập lại. Mở các phiếu của mã này trong kỳ để biết là cái nào.")
    tieu_de = "Tồn kho âm, sổ ghi xuất nhiều hơn số có"
    tien: Optional[float] = None

    if line.closing_value is not None and line.closing_value < -_VALUE_TOL:
        tien = abs(line.closing_value)
    else:
        don_gia, nguon = _don_gia_quy_doi(line)
        if don_gia is not None:
            tien = thieu * don_gia
            bang_chung["đơn_giá_quy_đổi"] = round(don_gia)
            bang_chung["nguồn_đơn_giá"] = nguon
            goi_y = f"Phần âm quy theo {nguon} khoảng {_dong_viet(tien)} đ. Đây là quy mô, chưa phải số lãi bị sai: lãi lệch bao nhiêu còn tuỳ nguyên nhân. " + goi_y

    return [_finding("negative_stock", "cao", line, tieu_de, bang_chung, goi_y,
                     money_impact=tien)]


def _check_value_sign(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Số lượng và giá trị phải cùng dấu. Đây là mâu thuẫn thật sự không thể có:
    còn hàng trong kho mà giá trị âm, hoặc hết hàng mà vẫn còn giá trị.
    """
    out: list[dict[str, Any]] = []
    for stage, label in (("closing", "cuối kỳ"), ("opening", "đầu kỳ")):
        qty = getattr(line, f"{stage}_qty")
        val = getattr(line, f"{stage}_value")
        if val is None:
            continue
        if qty > _QTY_TOL and val < -_VALUE_TOL:
            out.append(_finding(
                "value_sign_conflict", "cao", line,
                f"Tồn {label} có số lượng dương nhưng giá trị âm",
                {"số_lượng": qty, "giá_trị": val},
                "Hàng đang có thật thì không mang giá trị âm được. Hỏi kế toán đã tính lại giá xuất kho chưa; nếu đặt tính giá không theo kho thì xem trên bảng gộp mọi kho.",
                money_impact=abs(val),
            ))
        elif abs(qty) <= _QTY_TOL and abs(val) > _BO_QUA_LAM_TRON:
            out.append(_finding(
                "value_sign_conflict", "cao" if abs(val) > _DU_LAM_TRON else "thấp", line,
                f"Tồn {label} hết hàng nhưng vẫn còn giá trị",
                {"số_lượng": qty, "giá_trị": val},
                "Mã này hết hàng mà sổ còn giá trị. Hay gặp khi chưa tính lại giá xuất kho, trả hàng mua khác đơn giá nhập, chưa nhập giá trị kiểm kê, "
                "hoặc số lượng lẻ (lít, kg) bị làm tròn về 0 khi xuất tệp. Hỏi kế toán khoản này từ chứng từ nào.",
                money_impact=abs(val),
            ))
    return out


def _check_cost_drift(line: InventoryLine) -> list[dict[str, Any]]:
    """
    So giá vốn hàng CÒN TRONG KHO với giá vốn hàng ĐÃ BÁN trong kỳ.

    ĐÂY KHÔNG PHẢI KIỂM TRA LỖI — và một phiên bản trước của hàm này đã sai vì
    tưởng là (30/07/2026, phát hiện khi chạy trên sổ thật).

    Sai ở đâu: `in_value / in_qty` là giá nhập BÌNH QUÂN CẢ KỲ, không phải giá
    từng lô. Với FIFO và giá tăng dần, hàng bán ra là lô cũ rẻ còn hàng nằm lại
    là lô mới đắt — nên đơn giá tồn cuối VƯỢT giá nhập bình quân là chuyện hoàn
    toàn bình thường, không phải bằng chứng sổ sai. Bảng tổng hợp không cho thấy
    giá từng lô nên không thể kết luận ngược lại. Các mã bị gắn cờ oan đều có
    đúng chữ ký FIFO: xuất < bình quân < tồn cuối.

    Cái ĐÚNG mà con số này nói lên là chuyện của kỳ SAU: hàng còn trong kho đắt
    hơn hàng vừa bán, nên nếu giá bán không đổi thì biên lợi nhuận kỳ tới hẹp
    lại. Đó mới là thứ chủ DN cần biết.
    """
    out_u, ck_u = line.out_unit(), line.closing_unit()
    # Tồn cuối 0 đồng không phải "giá vốn giảm": đó là hàng không ghi giá trị, `_check_zero_value` lo.
    if out_u is None or ck_u is None or out_u <= 0 or ck_u <= 0 or line.closing_qty <= _QTY_TOL or _gia_nhap_phi_ly(line):
        return []

    drift = (ck_u - out_u) / out_u * 100
    if abs(drift) < _COST_DRIFT_PCT:
        return []

    extra = (ck_u - out_u) * line.closing_qty
    if drift > 0:
        return [_finding(
            "rising_cost_basis", "trung bình", line,
            f"Giá vốn hàng tồn cao hơn hàng đã bán {_thap_phan(drift)}%",
            {"đơn_giá_đã_bán": round(out_u, 2), "đơn_giá_còn_tồn": round(ck_u, 2),
             "số_lượng_tồn": line.closing_qty, "chênh_lệch_pct": round(drift, 1)},
            "Có thể đúng nếu lô nhập sau đắt hơn, khi đó giữ giá bán cũ thì lãi mỗi đơn vị mỏng đi. Cũng có thể giá xuất kho chưa tính lại. "
            "Hỏi kế toán trước khi đổi giá bán theo số này.",
            money_impact=extra,
        )]
    return [_finding(
        "falling_cost_basis", "thấp", line,
        f"Giá vốn hàng tồn thấp hơn hàng đã bán {_thap_phan(abs(drift))}%",
        {"đơn_giá_đã_bán": round(out_u, 2), "đơn_giá_còn_tồn": round(ck_u, 2),
         "số_lượng_tồn": line.closing_qty, "chênh_lệch_pct": round(drift, 1)},
        "Có thể lô nhập sau rẻ hơn, cũng có thể giá xuất kho chưa tính lại. Hỏi kế toán trước khi đổi giá bán theo số này.",
        money_impact=extra,
    )]


def _costing_method(line: InventoryLine) -> Optional[str]:
    """
    Đoán phương pháp tính giá vốn — CỰC KỲ dè dặt, thà không biết còn hơn đoán sai.

    Đã siết lại sau khi bản đầu nhận nhầm FIFO thành bình quân trên dữ liệu thật
    (30/07/2026): chỉ so đơn giá xuất với bình quân là không đủ, vì khi giá nhập
    ít biến động thì FIFO và bình quân cho gần như cùng một con số.

    Dấu hiệu phân biệt thật nằm ở chỗ khác:

      - BÌNH QUÂN (di động): hàng xuất và hàng còn lại mang CÙNG một đơn giá,
        và đơn giá đó xấp xỉ bình quân cả kỳ. Cả ba phải trùng nhau.
      - FIFO: xuất đúng bằng giá lô đầu kỳ, và không xuất quá số lượng lô đó.

    Không thoả cả hai -> None. Bảng tổng hợp không cho thấy giá từng lô, nên
    nhiều trường hợp vốn dĩ không thể kết luận, và nói "không biết" mới là câu
    trả lời đúng.
    """
    o_u, i_u, x_u = line.opening_unit(), line.in_unit(), line.out_unit()
    ck_u = line.closing_unit()
    if o_u is None or i_u is None or x_u is None:
        return None
    if line.opening_value is None or line.in_value is None:
        return None
    wavg = (line.opening_value + line.in_value) / (line.opening_qty + line.in_qty)
    # Biên giá đầu kỳ vs giá nhập phải đủ rộng thì hai phương pháp mới tách ra
    # được. Giá gần như nhau (lệch vài đồng tới vài trăm đồng) thì FIFO và bình quân cho cùng một con số — kết luận lúc đó là nhiễu.
    if wavg <= 0 or abs(o_u - i_u) / wavg * 100 < _METHOD_MIN_SPREAD_PCT:
        return None

    band = max(_UNIT_TOL, abs(o_u - i_u) * 0.05)

    if abs(x_u - o_u) <= _UNIT_TOL and line.out_qty <= line.opening_qty + _QTY_TOL:
        return "fifo"
    # Bình quân: đòi CẢ hàng xuất lẫn hàng tồn cùng mang đơn giá bình quân.
    if ck_u is not None and abs(x_u - wavg) <= band and abs(ck_u - wavg) <= band:
        return "bình quân"
    return None


def _check_dead_and_slow(line: InventoryLine, period_days: int) -> list[dict[str, Any]]:
    """Hàng chết (không xuất đơn vị nào) và hàng bán quá chậm so với tồn."""
    out: list[dict[str, Any]] = []
    if line.closing_qty <= _QTY_TOL:
        return out

    if line.out_qty <= _QTY_TOL and period_days >= _DEAD_MIN_DAYS:
        # Có giá trị xuất mà số lượng 0 thì chưa biết có xuất hay không: `quantity_rounded_to_zero` đã báo, đừng đồng thời gọi là hàng chết.
        if line.out_value is not None and abs(line.out_value) > _VALUE_TOL:
            return out
        out.append(_finding(
            "dead_stock", "trung bình", line,
            f"Không xuất đơn vị nào trong {period_days} ngày",
            {"tồn_cuối": line.closing_qty, "xuất_trong_kỳ": line.out_qty,
             "số_ngày": period_days},
            ("Hàng nhập trong kỳ mà chưa xuất: xem ngày nhập trước, có thể vừa về. " if line.in_qty > _QTY_TOL else "")
            + "Ra kho xem hàng còn không và còn bán được không. Còn mà giá bán đã thấp hơn giá vốn thì hỏi kế toán về dự phòng giảm giá hàng tồn kho.",
            money_impact=line.closing_value,
        ))
        return out

    if line.out_qty > _QTY_TOL and period_days > 0:
        daily = line.out_qty / period_days
        days_supply = line.closing_qty / daily
        if days_supply >= _SLOW_DAYS_OF_SUPPLY:
            out.append(_finding(
                "slow_moving", "trung bình", line,
                f"Tồn đủ bán ~{_thap_phan(days_supply / 365)} năm",
                {"tồn_cuối": line.closing_qty, "xuất_trong_kỳ": line.out_qty,
                 "số_ngày_kỳ": period_days, "số_ngày_đủ_bán": round(days_supply)},
                ("Trong kỳ vẫn nhập thêm: xem lại trước khi đặt lô tới. " if line.in_qty > _QTY_TOL else "")
                + "Ra kho đếm lại trước: tồn nhiều mà bán chậm cũng có khi do phiếu xuất ghi sang mã khác hoặc sai đơn vị tính.",
                money_impact=line.closing_value,
            ))
    return out


def _check_price_jump(line: InventoryLine) -> list[dict[str, Any]]:
    """Giá nhập lệch mạnh so với giá tồn đầu kỳ — cảnh báo biên lợi nhuận."""
    o_u, i_u = line.opening_unit(), line.in_unit()
    if o_u is None or i_u is None or o_u <= 0 or i_u <= 0:
        return []           # nhập 0 đồng không phải "giá giảm 100%": `_check_purchase_without_price` hỏi riêng
    change = (i_u - o_u) / o_u * 100
    if abs(change) < _PRICE_JUMP_PCT or _gia_nhap_phi_ly(line):
        return []
    up = change > 0
    return [_finding(
        "price_jump", "trung bình" if up else "thấp", line,
        f"Giá nhập {'tăng' if up else 'giảm'} {_thap_phan(abs(change))}%",
        {"giá_đầu_kỳ": round(o_u), "giá_nhập_mới": round(i_u),
         "thay_đổi_pct": round(change, 1)},
        # Bảng này không có giá bán, nên không được nói mã nào đang lỗ.
        "Xem giá bán của mã này đã tăng theo chưa: nếu chưa thì lãi mỗi đơn vị đang mỏng đi."
        if up else "Giá nhập giảm. Bảng này không có giá bán nên chưa nói được lãi thay đổi ra sao.",
    )]


_KIND_CHUA_RO_GIA = ("zero_valued_stock", "stock_cost_used_up", "purchase_zero_value")


def _check_purchase_without_price(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Mã đang có giá vốn mà kỳ này nhập thêm với giá trị 0 đồng: hàng tặng, hoặc phiếu nhập thiếu đơn giá. Thiếu đơn giá thì giá vốn bình quân bị kéo thấp hơn thật.

    Mã mà đầu kỳ cũng 0 đồng thì `_check_zero_value` đã hỏi. `None` là chưa biết giá trị, không phải 0.
    """
    o_u = line.opening_unit()
    if line.in_qty <= _QTY_TOL or line.in_value is None or abs(line.in_value) > _VALUE_TOL or o_u is None or o_u <= 0:
        return []
    return [_finding(
        "purchase_zero_value", "trung bình", line, "Có nhập hàng trong kỳ mà giá trị nhập bằng 0",
        {"nhập": line.in_qty, "giá_trị_nhập": 0, "giá_đầu_kỳ": round(o_u), "quy_theo_giá_đầu_kỳ": round(line.in_qty * o_u)},
        "Hỏi kế toán: đây là hàng tặng hay phiếu nhập thiếu đơn giá? Hàng tặng thì bình thường. Thiếu đơn giá thì giá vốn đang thấp hơn thật và lãi đang cao hơn thật: "
        "bổ sung đơn giá rồi tính lại giá xuất kho.",
    )]


def _gia_nhap_phi_ly(line: InventoryLine) -> bool:
    o_u, i_u = line.opening_unit(), line.in_unit()
    if not o_u or i_u is None or o_u <= 0 or i_u < 0:
        return False
    return i_u >= o_u * _LECH_GIA_GAP or 0 < i_u <= o_u / _LECH_GIA_GAP


def _check_unit_price_outlier(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Đơn giá nhập gấp nhiều lần (hoặc chỉ bằng một phần nhỏ) giá tồn đầu kỳ của CHÍNH mã đó: nghi gõ sai số hoặc sai đơn vị tính.

    Trước đây chuyện này bị xếp chung với "giá nhập tăng" ở mức trung bình, nằm lẫn dưới các mã tăng 12%: chỗ sai to nhất sổ lại khó thấy nhất.
    """
    if not _gia_nhap_phi_ly(line):
        return []
    o_u, i_u = line.opening_unit(), line.in_unit()
    assert o_u is not None and i_u is not None and line.in_value is not None
    cao = i_u > o_u
    lan = i_u / o_u if cao else o_u / i_u
    lan_chu = _thap_phan(lan)
    # Gấp 48 lần thì không phải gõ thừa số 0: chỉ hỏi chuyện đó khi tỉ lệ gần 10, 100, 1.000.
    thua_so_0 = "đơn giá có bị gõ thừa hay thiếu số 0 không, " if any(m / 1.3 <= lan <= m * 1.3 for m in (10, 100, 1000)) else ""
    return [_finding(
        "unit_price_outlier", "cao", line,
        f"Đơn giá nhập gấp {lan_chu} lần giá tồn đầu kỳ" if cao else f"Đơn giá nhập chỉ bằng một phần {lan_chu} giá tồn đầu kỳ",
        {"giá_đầu_kỳ": round(o_u), "giá_nhập_trong_kỳ": round(i_u), "số_lượng_nhập": line.in_qty, "giá_trị_nhập_ghi_sổ": round(line.in_value)},
        f"Mở hoá đơn mua của mã này: {thua_so_0}{'mua' if not thua_so_0 else 'hay mua'} theo đơn vị lớn mà nhập kho theo đơn vị lẻ (hoặc ngược lại) phải không?",
        money_impact=abs(line.in_value - line.in_qty * o_u),
    )]


def _check_issue_without_cost(line: InventoryLine) -> list[dict[str, Any]]:
    """Hàng có giá vốn mà phần xuất trong kỳ ghi giá trị 0: thường là chưa chạy tính giá xuất kho. Hàng tặng (đầu vào cũng 0 đồng) thì không tính."""
    if line.out_qty <= _QTY_TOL or line.out_value is None or abs(line.out_value) > _VALUE_TOL:
        return []
    gia, nguon = _don_gia_quy_doi(line)
    if gia is None:
        return []
    return [_finding(
        "issue_without_cost", "cao", line,
        "Đã xuất kho mà giá vốn ghi 0 đồng",
        {"xuất": line.out_qty, "giá_trị_xuất": 0, "đơn_giá_quy_đổi": round(gia), "nguồn_đơn_giá": nguon},
        "Hỏi kế toán đã chạy tính giá xuất kho cho kỳ này chưa. Chưa chạy thì lãi trên sổ đang cao hơn thực tế.",
        money_impact=line.out_qty * gia,
    )]


def _check_zero_value(line: InventoryLine) -> list[dict[str, Any]]:
    """
    Còn hàng mà giá trị ghi sổ bằng 0. Hai chuyện khác nhau:

    * đầu vào cũng 0 đồng: hàng nhà cung cấp cho, hoặc hàng mua mà chưa ghi giá;
    * đầu vào CÓ giá mà tồn cuối 0 đồng: giá vốn đã trừ hết vào phần đã xuất, lãi kỳ này thấp đi và kỳ sau cao lên.
    """
    if line.closing_qty <= _QTY_TOL or line.closing_value is None or abs(line.closing_value) > _VALUE_TOL:
        return []
    co_gia = any(v is not None and abs(v) > _VALUE_TOL for v in (line.opening_value, line.in_value))
    if not co_gia and line.in_qty <= _QTY_TOL and line.out_qty <= _QTY_TOL:
        return []
    bang_chung = {"tồn_cuối": line.closing_qty, "nhập": line.in_qty, "xuất": line.out_qty, "giá_trị_ghi_sổ": 0}
    if co_gia:
        return [_finding(
            "stock_cost_used_up", "trung bình", line, "Còn hàng mà giá vốn đã trừ hết vào phần đã xuất", bang_chung,
            "Hàng nhập vào có giá mà phần còn trong kho ghi 0 đồng. Lãi kỳ này có thể đang thấp đi và kỳ sau cao lên. Hỏi kế toán xem lại giá trên phiếu xuất rồi tính lại giá.")]
    return [_finding(
        "zero_valued_stock", "trung bình", line, "Hàng có số lượng nhưng không ghi nhận giá trị", bang_chung,
        "Hỏi nguồn hàng: nhà cung cấp cho thì thường bình thường, nhưng hết chương trình khuyến mại cần kế toán xem lại cách ghi; công ty tự mua thì xem giá trị hàng đã ghi vào đâu, "
        "hay phiếu nhập còn thiếu đơn giá.")]


# ---------------------------------------------------------------------------
# Kiểm toán toàn bảng
# ---------------------------------------------------------------------------

def _kho_von_khong_co_gia_tri(lines: list[InventoryLine]) -> bool:
    """
    Cả kho vốn dĩ không ghi nhận giá vốn, hay chỉ vài dòng bị sót giá?

    Đây là khác biệt giữa MỘT phát hiện và BA MƯƠI. Nếu phần lớn dòng có hàng
    đều không có giá trị thì đó là TÍNH CHẤT của kho — hàng nhà cung cấp tặng
    kèm, không mua nên không có giá vốn — chứ không phải ba mươi lỗi riêng lẻ.

    Vì sao suy từ DỮ LIỆU chứ không từ tên kho: tên kho mỗi doanh nghiệp đặt một
    kiểu ("KHO KHUYẾN MẠI", "Kho hàng tặng", "KHO KM"), còn hình dạng dữ liệu thì
    giống nhau ở mọi nơi.
    """
    co_hang = [dong for dong in lines if dong.closing_qty > _QTY_TOL]
    if len(co_hang) < 5:
        return False        # quá ít dòng để nói được gì về tính chất cả kho
    khong_gia = sum(1 for dong in co_hang
                    if dong.closing_value is not None
                    and abs(dong.closing_value) <= _VALUE_TOL)
    return khong_gia >= len(co_hang) * 0.5


def audit_inventory(
    lines: list[InventoryLine],
    warehouse: str = "",
    period_start: Optional[str] = None,
    period_end: Optional[str] = None,
    allow_zero_value: Optional[bool] = None,
) -> dict[str, Any]:
    """
    Chạy toàn bộ kiểm tra trên một bảng TỔNG HỢP TỒN KHO.

    Trả dict có cấu trúc để nhánh REPORT diễn giải — cùng hình dạng quy ước với
    reporting.build_report (`summary` / `explain` / `warnings`) nên model đã học
    nhánh đó đọc được ngay, không cần train thêm.

    `allow_zero_value` — KHO KHUYẾN MẠI và các kho tương tự
    -------------------------------------------------------
    Kho khuyến mại thường có gần như mọi mã giá trị 0: hàng nhà cung cấp tặng kèm, không mua nên không có giá vốn. Báo từng dòng là tiếng ồn, và một bộ soi kêu ca
    gần như mọi dòng thì người dùng tắt nó đi, cùng với những lỗi thật nằm cùng bảng.

    `None` (mặc định) = TỰ SUY TỪ DỮ LIỆU. Truyền True/False để quyết định thay.

    Mặc định trước đây là `False`, và **không chỗ nào trong src/ truyền tham số
    này** — nên bản sửa nói trên là code chết: đường thật vẫn báo oan từng dòng.
    Bộ eval kế toán bắt được ngay lần chạy đầu (13/08/2026). Một tuỳ chọn phải
    bật bằng tay thì trong thực tế là một tuỳ chọn không tồn tại.

    CHỈ tắt phép kiểm giá-trị-bằng-0. Tồn âm, lệch cân đối, hàng chết… vẫn chạy:
    kho khuyến mại được phép không có giá vốn, không được phép sai số học.
    """
    if allow_zero_value is None:
        allow_zero_value = _kho_von_khong_co_gia_tri(lines)
    period_days = _period_days(period_start, period_end)
    findings: list[dict[str, Any]] = []
    methods: dict[str, list[str]] = {}
    can_doi: list[InventoryLine] = []

    for line in lines:
        lech = _check_balance(line)
        # Tồn âm và giá trị ngược dấu đọc thẳng từ ô cuối kỳ, không suy từ phép cộng: dòng không cân vẫn phải báo.
        findings += lech + _check_negative(line) + _check_value_sign(line)
        if any(f["severity"] == "cao" for f in lech):
            continue
        can_doi.append(line)
        findings += _check_qty_rounded_zero(line)
        findings += _check_cost_drift(line)
        findings += _check_dead_and_slow(line, period_days)
        findings += _check_price_jump(line)
        findings += _check_purchase_without_price(line)
        findings += _check_unit_price_outlier(line)
        findings += _check_issue_without_cost(line)
        # `allow_zero_value` chỉ tắt chuyện hàng 0 đồng từ đầu vào; giá vốn bị trừ hết vào phần đã xuất thì kho nào cũng phải báo.
        findings += [f for f in _check_zero_value(line) if not (allow_zero_value and f["kind"] == "zero_valued_stock")]

        if (m := _costing_method(line)):
            methods.setdefault(m, []).append(line.code)

    if allow_zero_value:
        # Tắt phép kiểm từng dòng KHÔNG có nghĩa là im hẳn. Cả kho không ghi
        # nhận đồng giá vốn nào vẫn là chuyện chủ doanh nghiệp cần biết — chỉ
        # là nó đáng MỘT phát hiện ở mức kho, không phải ba mươi ở mức dòng.
        khong_gia = [dong for dong in lines
                     if dong.closing_qty > _QTY_TOL and dong.closing_value is not None
                     and abs(dong.closing_value) <= _VALUE_TOL]
        co_hang = sum(1 for dong in lines if dong.closing_qty > _QTY_TOL)
        if khong_gia:
            findings.append(_finding(
                "warehouse_zero_valued", "trung bình", None,
                f"{len(khong_gia)} trên {co_hang} mã đang có hàng mà giá trị ghi sổ là 0 đồng",
                {"số_mã": len(khong_gia), "số_mã_có_hàng": co_hang, "tổng_số_lượng": round(sum(d.closing_qty for d in khong_gia), 2), "kho": warehouse or None},
                "Hỏi một lần cho cả kho: đây là kho hàng nhà cung cấp cho, hàng gửi, hay phiếu nhập chưa có đơn giá? Hàng công ty tự mua thì chi phí có thể đang nằm ngoài sổ.",
            ))

    findings += _check_issue_cost_outlier(can_doi)

    findings.sort(key=lambda f: (_SEVERITY_ORDER.get(f["severity"], 9),
                                 -(f["money_impact"] or 0)))

    summary, warnings = _summarize(lines, period_days)
    if (period_start or period_end) and period_days == 0:
        # `_period_days` trả 0 cho MỌI trường hợp kỳ không dùng được, và 0 ngày làm im lặng
        # phép kiểm hàng chết/bán chậm. Người đọc thấy "không phát hiện hàng chết" mà không
        # biết vì sao. Nói đúng NGUYÊN NHÂN, vì cách sửa mỗi loại khác nhau.
        d0, d1 = _doc_duoc_ngay(period_start), _doc_duoc_ngay(period_end)
        if not (d0 and d1):
            ly_do = (f"Không đọc được ngày của kỳ (bắt đầu={period_start!r}, "
                     f"kết thúc={period_end!r}; cần cả hai, dạng YYYY-MM-DD)")
        elif str(period_end)[:10] < str(period_start)[:10]:
            ly_do = (f"Kỳ kiểm kê dùng không được: ngày kết thúc ({period_end}) đứng TRƯỚC ngày bắt đầu "
                     f"({period_start}) — có thể đã nhập ngược")
        else:
            ly_do = f"Kỳ kiểm kê dùng không được: kỳ dài 0 ngày (bắt đầu và kết thúc cùng là {period_start})"
        warnings.append(f"{ly_do} — bỏ qua phép kiểm hàng chết và bán chậm.")
    high = [f for f in findings if f["severity"] == "cao"]
    # Hàng 0 đồng có thể là hàng cho tặng nên không phải mức cao, nhưng chưa ai xác nhận thì giá trị kho và giá vốn vẫn chưa chắc.
    thieu_gia = any(f["kind"] in _KIND_CHUA_RO_GIA for f in findings)
    if high:
        warnings.append(
            f"{len(high)} phát hiện mức CAO: cần kế toán xem trên sổ chi tiết trước khi dùng báo cáo này để quyết định."
        )

    return {
        "warehouse": warehouse,
        "period": {"start": period_start, "end": period_end, "days": period_days},
        "summary": summary,
        "findings": findings,
        "explain": {
            "confidence": "cao" if not high and not thieu_gia else "trung bình",
            "checks_run": [
                "cân đối số lượng & giá trị", "tồn kho âm",
                "số lượng và giá trị ngược dấu", "trôi giá vốn tồn so với đã bán",
                "giá xuất kho lạc khỏi cách tính chung", "hàng chết & bán chậm",
                "biến động giá nhập", "đơn giá nhập nghi gõ sai", "xuất kho chưa có giá vốn",
                "hàng không ghi nhận giá trị",
            ],
            "costing_methods_detected": {k: sorted(v) for k, v in methods.items()},
            "note": (
                "Con số lấy từ chính bảng này. Nguyên nhân là phỏng đoán, cần kế toán xác nhận trên phiếu. "
                "money_impact là ước lượng quy mô tiền liên quan, không phải "
                "tiền mất."
            ),
            "limits": (
                "Bảng tổng hợp KHÔNG cho thấy giá từng lô nhập, nên không thể "
                "kết luận sổ ghi sai chỉ vì đơn giá tồn cuối cao hơn giá nhập "
                "bình quân — với FIFO và giá tăng trong kỳ, đó là kết quả đúng. "
                "Muốn kết luận về giá vốn phải đối chiếu sổ chi tiết theo lô."
            ),
        },
        "warnings": warnings,
    }


def _check_issue_cost_outlier(lines: list[InventoryLine]) -> list[dict[str, Any]]:
    """
    Vài mã có giá xuất kho lạc khỏi cách tính mà phần còn lại của sổ đang theo.

    Bản trước (tới 12/2026) báo mức CAO "hai phương pháp tính giá vốn chạy song song, VAS 02 buộc áp dụng nhất quán". Đó là buộc tội oan: sổ tính theo
    FIFO hoặc bình quân sau mỗi lần nhập thì vài mã TÌNH CỜ ra đúng số bình quân cả kỳ (cả kỳ nhập một lần chẳng hạn), và bảng tổng hợp không phân biệt
    được. Nay chỉ lên tiếng khi cách tính chung đã rõ ràng: hầu hết mã khớp ĐÚNG bình quân cả kỳ, một con số mà FIFO không tình cờ ra hàng loạt. Khi đó
    mã lạc ra nhiều khả năng là chưa chạy lại tính giá sau khi sửa phiếu. Vẫn là câu hỏi, không phải kết luận.
    """
    khop: list[tuple[InventoryLine, float]] = []
    lac: list[tuple[InventoryLine, float]] = []
    for ln in lines:
        o_u, i_u, x_u, ck_u = ln.opening_unit(), ln.in_unit(), ln.out_unit(), ln.closing_unit()
        if o_u is None or i_u is None or x_u is None or ck_u is None or x_u <= 0 or ln.opening_value is None or ln.in_value is None or _gia_nhap_phi_ly(ln):
            continue
        bq = (ln.opening_value + ln.in_value) / (ln.opening_qty + ln.in_qty)
        if bq <= 0 or abs(o_u - i_u) / bq * 100 < _METHOD_MIN_SPREAD_PCT:
            continue
        band = max(_UNIT_TOL, abs(o_u - i_u) * 0.05)
        (khop if abs(x_u - bq) <= band else lac).append((ln, bq))
    n = len(khop) + len(lac)
    if not lac or n < _CACH_TINH_TOI_THIEU_MA or len(khop) < _CACH_TINH_TY_LE * n:
        return []
    lac.sort(key=lambda x: -abs((x[0].out_value or 0) - x[1] * x[0].out_qty))
    return [_finding(
        "issue_cost_outlier", "trung bình", ln,
        "Giá xuất kho khác cách tính của các mã còn lại",
        {"giá_xuất_ghi_sổ": round(ln.out_value / ln.out_qty), "bình_quân_cả_kỳ": round(bq), "số_mã_khớp_bình_quân": len(khop), "số_mã_xét": n},
        "Phần lớn mã trong bảng có giá xuất đúng bằng bình quân cả kỳ, mã này thì không. Hỏi kế toán có cần chạy lại tính giá xuất kho cho mã này không.",
        money_impact=abs(ln.out_value - bq * ln.out_qty),
    ) for ln, bq in lac if ln.out_value is not None]


def _summarize(
    lines: list[InventoryLine], period_days: int
) -> tuple[dict[str, Any], list[str]]:
    """Số tổng của kỳ. Mã thiếu giá trị được ĐẾM RIÊNG, không cộng như 0."""
    warnings: list[str] = []

    def total(attr: str) -> tuple[float, int]:
        s, missing = 0.0, 0
        for ln in lines:
            v = getattr(ln, attr)
            if v is not None:
                s += v
            elif abs(getattr(ln, attr.replace("_value", "_qty"))) > _QTY_TOL:
                missing += 1            # không có số lượng thì ô giá trị trống là 0 thật, không phải thiếu
        return s, missing

    opening, m1 = total("opening_value")
    inbound, m2 = total("in_value")
    outbound, m3 = total("out_value")
    closing, m4 = total("closing_value")
    missing = max(m1, m2, m3, m4)
    if missing:
        warnings.append(
            f"{missing}/{len(lines)} mã thiếu cột giá trị — số tổng dưới đây chỉ "
            "tính trên phần có dữ liệu."
        )

    avg_stock = (opening + closing) / 2
    turnover = outbound / avg_stock if avg_stock > 0 else None
    days_on_hand = (
        avg_stock / (outbound / period_days)
        if outbound > 0 and period_days > 0 else None
    )

    cross_dock = [
        ln for ln in lines
        if ln.in_qty > _QTY_TOL
        and abs(ln.in_qty - ln.out_qty) <= _QTY_TOL
        and abs(ln.closing_qty) <= _QTY_TOL
    ]

    return {
        "sku_count": len(lines),
        "opening_value": round(opening),
        "in_value": round(inbound),
        "out_value": round(outbound),          # giá trị xuất kho: gồm cả chuyển kho, dùng nội bộ nếu bảng có
        "closing_value": round(closing),
        "turnover": round(turnover, 2) if turnover else None,
        "days_on_hand": round(days_on_hand) if days_on_hand else None,
        # Mã "mua đứt bán đoạn": nhập bao nhiêu xuất hết bấy nhiêu. Nhóm này đặt
        # hàng theo đơn nên KHÔNG cần dự báo tồn kho — chỉ cần chốt giá nhanh.
        "cross_dock_skus": len(cross_dock),
        "cross_dock_value": round(sum(ln.in_value or 0 for ln in cross_dock)),
    }, warnings


def _doc_duoc_ngay(s: Optional[str]) -> bool:
    if not s:
        return False
    try:
        date.fromisoformat(str(s)[:10])
    except ValueError:
        return False
    return True


def _period_days(start: Optional[str], end: Optional[str]) -> int:
    if not start or not end:
        return 0
    try:
        d0 = date.fromisoformat(str(start)[:10])
        d1 = date.fromisoformat(str(end)[:10])
    except ValueError:
        return 0
    return (d1 - d0).days + 1 if d1 > d0 else 0         # tính cả ngày đầu lẫn ngày cuối: quý I là 90 ngày, không phải 89


# ---------------------------------------------------------------------------
# Cầu nối sang reporting.py — lấp chỗ giá vốn còn thiếu
# ---------------------------------------------------------------------------

def unit_cost_of(line: InventoryLine) -> tuple[Optional[float], str]:
    """
    Đơn giá vốn của một dòng, KÈM chỗ nó được lấy ra.

    Ưu tiên đơn giá XUẤT (đúng nghĩa giá vốn hàng bán trong kỳ). Mã không phát
    sinh xuất thì lùi về đơn giá tồn cuối, rồi tồn đầu — vẫn là giá vốn hợp lệ
    để ước lượng, chỉ kém chính xác hơn.

    Trả cả nguồn vì ba mức này KHÔNG đáng tin như nhau: "xuất" là giá vốn thật
    đã phát sinh, còn "tồn đầu" chỉ là giá của hàng chưa bán được ngày nào. Ai
    nhìn con số cũng phải biết mình đang nhìn loại nào.
    """
    for value, source in (
        (line.out_unit(), "xuất"),
        (line.closing_unit(), "tồn cuối"),
        (line.opening_unit(), "tồn đầu"),
    ):
        if value is not None and value > 0:
            return value, source
    return None, ""


def unit_cost_table(lines: list[InventoryLine]) -> dict[str, float]:
    """Bảng tra đơn giá vốn theo mã hàng VÀ theo tên hàng."""
    table: dict[str, float] = {}
    for ln in lines:
        cost, _ = unit_cost_of(ln)
        if cost is None:
            continue
        for key in (ln.code, ln.name):
            k = (key or "").strip()
            if k:
                table[k] = cost
    return table


def fill_missing_cogs(sales: list[Any], table: dict[str, float]) -> dict[str, Any]:
    """
    Điền `cogs` cho các dòng bán đang thiếu, bằng đơn giá vốn × số lượng.

    SỬA TẠI CHỖ danh sách `sales` (list[reporting.SaleLine]) và trả về thống kê
    để báo cáo nói thật được nguồn gốc con số: giá vốn ước từ bảng tồn kho KHÔNG
    giống giá vốn ghi theo từng phiếu xuất, và người đọc phải biết điều đó.

    Dòng thiếu số lượng thì BỎ QUA — không có gì để nhân, và đoán bừa ở đây sẽ
    tạo ra đúng loại "con số nghe có vẻ đúng" mà cả module này sinh ra để tránh.
    """
    filled = skipped_no_match = skipped_no_qty = already = 0

    for s in sales:
        if getattr(s, "cogs", None) is not None:
            already += 1
            continue
        name = (getattr(s, "product", "") or "").strip()
        cost = table.get(name)
        if cost is None:
            skipped_no_match += 1
            continue
        qty = getattr(s, "quantity", 0) or 0
        if qty <= 0:
            skipped_no_qty += 1
            continue
        s.cogs = cost * qty
        filled += 1

    total = len(sales)
    notes = []
    if filled:
        notes.append(
            f"{filled} dòng bán được điền giá vốn ƯỚC TÍNH từ bảng tồn kho "
            "(đơn giá xuất bình quân, mã không xuất thì đơn giá tồn × số lượng), không phải giá vốn theo từng phiếu."
        )
    if skipped_no_match:
        notes.append(f"{skipped_no_match} dòng không khớp được mã/tên hàng nào trong bảng tồn kho.")
    if skipped_no_qty:
        notes.append(f"{skipped_no_qty} dòng thiếu số lượng nên không suy ra được giá vốn.")

    return {
        "filled": filled,
        "already_had_cogs": already,
        "skipped_no_match": skipped_no_match,
        "skipped_no_quantity": skipped_no_qty,
        "coverage_pct": round((filled + already) / total * 100, 1) if total else 0.0,
        "notes": notes,
    }


__all__ = [
    "InventoryLine",
    "audit_inventory",
    "unit_cost_table",
    "fill_missing_cogs",
]
