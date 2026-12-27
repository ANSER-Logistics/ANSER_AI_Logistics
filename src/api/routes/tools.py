"""
src/api/routes/tools.py — tầng tool TẤT ĐỊNH của Brain, expose qua REST.

KIẾN TRÚC (chốt 27/07/2026, xem ARCHITECTURE.md §7)
---------------------------------------------------
"Lai: tính ở Brain, DB ở rag_service" — mọi endpoint ở đây là HÀM THUẦN qua HTTP:
dữ liệu vào trong request body, kết quả cấu trúc trong response. KHÔNG đọc DB,
KHÔNG giữ trạng thái, KHÔNG gọi LLM. Phần chở dữ liệu (đọc Google Sheet, ghi qua
rag_service) do n8n workflow hoặc vòng agentic đảm nhiệm — cùng một endpoint phục
vụ cả hai (mẫu y hệt rag_service:8001 mà đội đã dùng trong 32 workflow thật).

Stateless đem lại: test không cần DB, không rò dữ liệu khách qua Brain host (P2
khi thuê GPU), và n8n gọi bằng node httpRequest — node phổ biến nhất (84/262)
trong template thật.

GET /tools trả manifest (tên + mô tả + JSON Schema vào/ra) — vòng agentic dùng
làm danh mục tool-calling, và lớp MCP sau này bọc đúng manifest này ("MCP bọc
REST"). Định nghĩa MỘT lần ở đây, ba nơi dùng chung (P4).

MỘT NGOẠI LỆ: POST /tools/inventory-import nhận multipart file thay vì JSON, nên
CỐ Ý không nằm trong manifest — model không sinh ra được một file upload, và
`_TOOL_IMPL` gọi handler theo dạng `handler(model, token)` mà chữ ký của nó khác.
Đưa vào manifest là quảng cáo với MCP client một tool gọi kiểu gì cũng hỏng.
Đường đi của nó là Body -> Brain, không phải model -> Brain.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import asdict
from datetime import date, datetime, timezone
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from src.api import dependencies as _deps
from src.api.chay_ngoai_loop import chay_ngoai_loop
from src.api.dependencies import MAX_UPLOAD_BYTES, require_api_token
from src.core import bang_gia_van_tai as bgvt
from src.core import bao_cao_kham_so as bcks
from src.core import bieu_mau as bm
from src.core import carrier_selection as cs
from src.core import doi_chieu_dau_vao as dcdv
from src.core import forecasting as fc
from src.core import han_nghia_vu, metrics
from src.core import hoa_don_dien_tu as hddt
from src.core import inventory as inv
from src.core import inventory_import as inv_import
from src.core import kiem_ke as kk
from src.core import partner_import as pi
from src.core import period_diff as pdiff
from src.core import receivables as rcv
from src.core import reporting as rp
from src.core import theo_doi_van_ban as tdvb
from src.core import vat_catalog as vc
from src.core.mcp_server import MCPServer
from src.core.pricing import (
    PricingRule,
    Surcharge,
    compute_quote,
    doc_nguong_tuoi_gia_dau,
)
from src.core.sanitize import lam_sach_cay
from src.core.utils import hom_nay_vn, loai_loi

logger = logging.getLogger("projecta.api.tools")
router = APIRouter(prefix="/tools")


async def _doc_file(request: Request, file: UploadFile) -> bytes:
    """
    Đọc file tải lên vào bộ nhớ, chặn hai lần theo kích thước.

    Kiểm `content-length` trước để từ chối sớm, rồi kiểm lại độ dài thật vì
    header đó do client gửi và hoàn toàn có thể nói dối. File KHÔNG ghi ra đĩa:
    sổ sách của khách không nằm lại trên máy Brain (P2 — Brain có thể đang chạy
    trên GPU thuê). Lời hứa này đúng nhờ `giu_tep_trong_ram.giu_trong_ram()` lúc
    khởi động: thiếu nó thì Starlette ghi tệp > 1 MiB ra tệp tạm TRƯỚC khi hàm
    này chạy (#219).
    """
    if int(request.headers.get("content-length") or "0") > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File quá lớn")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File quá lớn")
    return data


# ===========================================================================
# Schemas vào/ra
# ===========================================================================


class _ToolIn(BaseModel):
    """
    Gốc chung cho mọi schema ĐẦU VÀO của /tools. Chỉ làm một việc: chặn trường lạ.

    VÌ SAO (R1, và BR-01 đã trả giá để học)
    ---------------------------------------
    Pydantic mặc định LẶNG LẼ BỎ trường nó không biết. Nên model điền sai tên
    một trường thì request vẫn 200, tool vẫn tính, và con số ra vẫn trông hợp
    lý — chỉ là thiếu mất phần bị bỏ.

    BR-01 đã gặp đúng chuyện này ở `/tools/vat`: gửi `unit_price` thay cho
    `price` thì `MCPServer` đọc `price` khuyết thành 0, tính `calculated_total=0`
    rồi kết luận hoá đơn "lệch 5.400.000đ" — một lời buộc tội sổ sách chính xác
    tới từng đồng, và sai.

    Soát 04/11/2026: bản vá đó CHỈ áp cho `VatItem`/`VatRequest`. Tám schema
    còn lại vẫn hở, trong đó có `/tools/quote` — nghiệp vụ ưu tiên 1. Tái hiện:

        QuoteRequest(carrier_cost=5_000_000,
                     pricing_rule={"base_margin_pct": 15},
                     extra_surcharges=[{"name": "Phí cầu đường",
                                        "amount_vnd": 300_000}])
        -> 200, và surcharge.amount == 0.0

    Phụ phí 300.000đ biến mất không một lời cảnh báo, báo giá vẫn gửi đi được.
    Đúng loại lỗi R1 gọi là tệ nhất: sai mà nghe có vẻ đúng.

    Đổi 422 lấy một báo giá sai là đổi có lời. Lỗi 422 có người sửa trong năm
    phút; một báo giá thiếu phụ phí thì tới lúc đối soát mới lộ.

    KHÔNG đặt `strict=True` ở đây. BR-01 bật nó cho `VatItem` vì có lý do riêng
    (`{"price": true}` thành 1 rồi đẻ ra "lệch 5.399.989đ"). Bật đại trà thì
    `"5000000"` dạng chuỗi — thứ JSON thật hay có — cũng bị từ chối, tức đổi
    một lỗi im lặng lấy một lỗi ồn ào ở chỗ KHÁC. Bật từng chỗ khi có bằng
    chứng, không bật theo cảm giác.

    `allow_inf_nan=False` Ở ĐÂY thì khác: áp cho MỌI trường số của MỌI schema (20/11/2026). Một con số vô cực hay NaN không bao giờ là
    đầu vào hợp lệ của một khoản tiền, và pydantic mặc định cho qua. `Infinity` làm `finding()` ném `OverflowError` (`round(inf)`), route chỉ
    bắt `ValueError`, nên `/tools/partner-audit` trả HTTP 500; `NaN` ra 422 với lời lẽ khó hiểu. Chỉ `VatItem` và vài trường khác từng có
    `allow_inf_nan=False` viết tay, còn lại (`PartnerIn.balance`, `opening_value`, `cogs`...) hở. Đổi sang 422 nói rõ "số hữu hạn".
    Body gửi từ TypeScript thì `JSON.stringify` đổi cả hai thành `null` (tức "chưa biết"), nên rủi ro thực thấp; vẫn đóng vì Brain
    không nên tin phía gọi.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SurchargeIn(_ToolIn):
    name: str
    amount: float = 0.0
    pct: float = Field(0.0, ge=0, le=100)


class PricingRuleIn(_ToolIn):
    base_margin_pct: float = Field(..., ge=0)
    fuel_sensitivity: float = Field(0.35, ge=0, le=1)
    fuel_baseline_price: Optional[float] = Field(None, gt=0)
    min_margin_amount: float = Field(0.0, ge=0)
    surcharges: list[SurchargeIn] = []


class QuoteRequest(_ToolIn):
    """POST /tools/quote — tính báo giá từ giá nhà xe + quy tắc + giá dầu."""
    carrier_cost: float = Field(..., gt=0, description="Giá nhà xe chào (VND)")
    pricing_rule: PricingRuleIn
    current_fuel_price: Optional[float] = Field(None, gt=0)
    extra_surcharges: list[SurchargeIn] = []
    fuel_price_as_of: Optional[str] = Field(
        None,
        description=(
            "Ngày của `current_fuel_price`, YYYY-MM-DD. Tuỳ chọn; có thì kết quả ghi "
            "lại ngày và tuổi của giá dầu để biết báo giá dựa trên giá ngày nào. Khi giá dầu "
            "được dùng để điều chỉnh: tuổi >= 2 ngày thì cảnh báo, >= 7 ngày thì 422 "
            "(đổi bằng FUEL_PRICE_WARN_DAYS / FUEL_PRICE_MAX_DAYS)."
        ),
    )


class CarrierIn(_ToolIn):
    id: str | int
    name: str
    vehicle_types: list[str] = []
    depot_lat: Optional[float] = None
    depot_lon: Optional[float] = None
    discount_pct: Optional[float] = None
    credit_days: Optional[int] = None
    years_partner: Optional[float] = None
    on_time_rate: Optional[float] = Field(None, ge=0, le=1)


class OfferIn(_ToolIn):
    carrier_id: str | int
    price: float = Field(..., gt=0)
    valid_to: Optional[str] = None


class RouteRequestIn(_ToolIn):
    origin: str
    destination: str
    vehicle_type: str
    origin_lat: Optional[float] = None
    origin_lon: Optional[float] = None
    cargo_type: Optional[str] = None
    pickup_date: Optional[str] = None


class CarrierSelectionRequest(_ToolIn):
    """POST /tools/carrier-selection — xếp hạng hãng xe cho một chuyến."""
    carriers: list[CarrierIn]
    offers: list[OfferIn]
    request: RouteRequestIn
    weights: Optional[dict[str, float]] = None


class ForecastItem(_ToolIn):
    sku: str
    series: list[float] = Field(..., description="Nhu cầu theo kỳ, cũ -> mới")
    current_stock: Optional[float] = None
    lead_time_periods: float = Field(..., ge=0)


class ForecastRequest(_ToolIn):
    """POST /tools/forecast-reorder — Croston/SBA + điểm đặt hàng lại theo lô."""
    items: list[ForecastItem]
    service_level: float = 0.95
    review_periods: float = Field(0.0, ge=0)


# Trần chống tràn số cho /tools/vat. Không phải giới hạn nghiệp vụ.
_TRAN_TIEN = 1e15
_TRAN_SO_LUONG = 1e9


class VatItem(BaseModel):
    """Một dòng hàng của /tools/vat.

    `extra="forbid"` là phần làm nên BR-01. Bản cũ khai `items: list[dict]`
    nên pydantic không kiểm gì bên trong: gửi `unit_price` thay cho `price`
    thì `MCPServer` đọc `price` khuyết thành 0, tính ra `calculated_total=0`
    rồi kết luận hoá đơn "lệch 5.400.000đ" — một lời buộc tội sổ sách chính
    xác tới từng đồng, và sai (đo 24/10/2026, SRS chu kỳ 01 §BR-01).

    `price` và `qty` bắt buộc: thiếu thì trả 422, không mặc định 0 (R1,
    NFR-07). `documents.py` gọi thẳng `MCPServer` với dòng do VLM đọc ra nên
    không đi qua model này — hành vi của đường đó giữ nguyên.

    Model này cũng đi vào `GET /tools` qua `$defs`, nên grammar của vòng
    agentic đóng luôn object dòng hàng: model không sinh nổi `unit_price`.
    """
    # `strict=True`: chế độ lỏng của pydantic nhận `true` làm số 1 và `"yes"`
    # làm True. `{"price": true}` từng ra 200 kèm "lệch 5.399.989đ" — đúng loại
    # lời buộc tội bịa mà BR-01 tồn tại để xoá (QA 26/10). Số nguyên vẫn nhận.
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = "Unknown"
    # `allow_inf_nan=False` + trần: NaN/Infinity hay 1e308 * qty tràn thành inf
    # từng làm MCPServer ném ValueError -> 500. Nay là 422. Trần 1e15 VND
    # (một triệu tỷ) rộng hơn mọi hoá đơn thật mà vẫn không tràn khi nhân qty.
    price: float = Field(
        ..., allow_inf_nan=False, ge=-_TRAN_TIEN, le=_TRAN_TIEN,
        description="Đơn giá TRƯỚC thuế (VND)",
    )
    qty: float = Field(
        ..., allow_inf_nan=False, ge=-_TRAN_SO_LUONG, le=_TRAN_SO_LUONG,
        description="Số lượng. Cho phép số lẻ (lít, kg)",
    )
    is_reduced_vat: Optional[bool] = Field(
        None, description="True = diện giảm 8%. Bỏ trống = dùng default_is_reduced"
    )


class VatRequest(BaseModel):
    """POST /tools/vat — tính lại tổng hoá đơn, bọc MCPServer sẵn có.

    `is_reduced_vat` là đầu vào của tool này. Muốn biết một mã hàng có thuộc
    diện giảm không thì hỏi `vat_catalog_audit` — nơi giữ bảng tra kèm căn cứ.

    Tầng ngoài CŨNG đóng (QA 26/10): `default_is_reduce` gõ thiếu một chữ từng
    bị bỏ qua im lặng, tool tính theo 10% rồi báo "lệch 100.000đ" — bịa. Body
    không gọi /tools/vat (brain.ts gọi 11 đường, không có đường này), nên đóng
    không làm vỡ caller REST nào đã biết.
    """
    model_config = ConfigDict(extra="forbid", strict=True)

    items: list[VatItem]
    stated_total: float = Field(..., allow_inf_nan=False, ge=-_TRAN_TIEN, le=_TRAN_TIEN)
    default_is_reduced: bool = False
    # Ngày lập hoá đơn (YYYY-MM-DD). Có thì Brain kiểm hiệu lực của mức 8% theo ngày (`vat_catalog.kiem_hieu_luc_giam_thue`); vắng thì
    # chạy như cũ kèm cảnh báo khi có dòng tính 8%. Chỉ THÊM, không đổi hợp đồng cũ.
    invoice_date: Optional[str] = None
    # Chốt 28/10/2026: người dùng phải nói rõ. Qua /chat, giá trị này do MÃ đọc
    # từ câu (`doc_dau_vao.co_so_thue`) và ghi đè thứ model điền; câu không nói
    # thì Brain hỏi lại thay vì đoán. Mặc định False giữ hành vi cũ cho caller
    # REST và cho `documents.py` (VLM đọc đơn giá trước thuế).
    prices_include_vat: bool = Field(
        False, description="True = price là giá ĐÃ GỒM VAT; False = giá trước thuế"
    )


class SaleLineIn(_ToolIn):
    date: str = Field(..., description="Ngày bán, YYYY-MM-DD")
    revenue: float = Field(..., description="Tiền thu về, đã trừ chiết khấu (VND)")
    product: str = ""
    quantity: float = 0.0
    cogs: Optional[float] = Field(
        None, description="Giá vốn hàng bán. Bỏ trống = CHƯA BIẾT, không phải 0"
    )


class ExpenseLineIn(_ToolIn):
    date: str = Field(..., description="Ngày phát sinh, YYYY-MM-DD")
    amount: float
    category: str = "khác"


class ReportRequestIn(_ToolIn):
    """POST /tools/report — DT/CP/LN theo kỳ + xếp hạng mặt hàng."""
    granularity: str = Field("quarter", description="month | quarter | half | year")
    periods_back: int = Field(4, ge=1, le=40)
    top_n: int = Field(10, ge=1, le=100)
    sales: list[SaleLineIn] = []
    expenses: list[ExpenseLineIn] = []


class InventoryLineIn(_ToolIn):
    """Một dòng bảng TỔNG HỢP TỒN KHO (bản xuất MISA/Fast/Bravo)."""
    code: str
    name: str = ""
    unit: str = ""
    opening_qty: float = 0.0
    opening_value: Optional[float] = Field(None, description="Bỏ trống = CHƯA BIẾT, không phải 0")
    in_qty: float = 0.0
    in_value: Optional[float] = None
    out_qty: float = 0.0
    out_value: Optional[float] = Field(None, description="Giá trị xuất kho = giá vốn hàng bán")
    closing_qty: float = 0.0
    closing_value: Optional[float] = None
    warehouse: str = Field("", description="Tên kho của dòng, khi bảng gồm nhiều kho")


class InventoryAuditRequest(_ToolIn):
    """POST /tools/inventory-audit — soi lỗi sổ sách trên bảng tổng hợp tồn kho."""
    lines: list[InventoryLineIn]
    warehouse: str = ""
    period_start: Optional[str] = Field(None, description="YYYY-MM-DD")
    period_end: Optional[str] = Field(None, description="YYYY-MM-DD")


class PartnerIn(_ToolIn):
    """Một dòng DANH SÁCH KHÁCH HÀNG hoặc NHÀ CUNG CẤP."""
    code: str
    name: str = ""
    address: str = ""
    balance: Optional[float] = Field(
        None, description="Số dư công nợ. Bỏ trống = CHƯA BIẾT, không phải 0"
    )
    tax_id: str = ""
    phone: str = ""
    # `role` Brain KHÔNG dùng: vai trò suy ra từ việc dòng này nằm ở `customers`
    # hay `suppliers`, đó mới là tín hiệu có thẩm quyền.
    #
    # Nhận vào vì HỢP ĐỒNG CỦA BODY cho phép gửi. `brain.ts::auditPartners` khai
    # `customers: Array<Partial<BrainPartner> & { code: string }>`, mà
    # `BrainPartner` có `role: string` — nên Body được phép kèm trường này.
    # Trước 04/11/2026 nó bị bỏ lặng lẽ nên không ai thấy; từ khi `_ToolIn` chặn
    # trường lạ thì nó sẽ thành 422. Bỏ sót chỗ này là làm hỏng một lời gọi
    # Body đang có quyền thực hiện.
    #
    # Phát hiện bằng cách đối chiếu từng trường `brain.ts` ↔ schema ở đây, sau
    # khi Body chuyển vào org (ANSER-Logistics/ANSER-logistics-body).
    role: str = ""


class PartnerAuditRequest(_ToolIn):
    """POST /tools/partner-audit — soi công nợ từ số dư đối tác."""
    customers: list[PartnerIn] = []
    suppliers: list[PartnerIn] = []
    cogs_per_day: Optional[float] = Field(
        None, gt=0,
        description="Giá vốn bán ra mỗi ngày. Chỉ ghi kèm: không dùng để quy phải thu ra số ngày, vì phải thu gồm thuế và lãi còn giá vốn thì không.",
    )
    revenue_per_day: Optional[float] = Field(
        None, gt=0,
        description="Doanh thu ĐÃ GỒM THUẾ mỗi ngày của kỳ, để quy phải thu ra số ngày. Bỏ trống thì bỏ qua phép kiểm đó chứ không đoán.",
    )


class ProductIn(_ToolIn):
    """Một dòng DANH SÁCH HÀNG HÓA, DỊCH VỤ."""
    code: str
    name: str = ""
    vat_flag: str = Field("", description="Cột 'Giảm 2% thuế suất thuế GTGT' của MISA")
    group: str = ""
    unit: str = ""
    qty: Optional[float] = None
    value: Optional[float] = None


class VatCatalogRequest(_ToolIn):
    """POST /tools/vat-catalog-audit — đối chiếu cờ thuế với Nghị định 174/2025."""
    products: list[ProductIn]


class PeriodSideIn(_ToolIn):
    """Một lần xuất báo cáo tồn kho, kèm kỳ và kho của chính nó."""
    lines: list[InventoryLineIn]
    warehouse: str = ""
    period_start: Optional[str] = Field(None, description="YYYY-MM-DD")
    period_end: Optional[str] = Field(None, description="YYYY-MM-DD")


class PeriodDiffRequest(_ToolIn):
    """POST /tools/period-diff — so hai lần xuất CÙNG một kỳ."""
    truoc: PeriodSideIn = Field(..., description="Bản xuất SỚM hơn")
    sau: PeriodSideIn = Field(..., description="Bản xuất MUỘN hơn")


# ===========================================================================
# Endpoints
# ===========================================================================

# Đọc MỘT lần lúc nạp module: biến hỏng thì dịch vụ không khởi động (RuntimeError nêu tên
# biến) thay vì lặng lẽ dùng mặc định rồi báo giá theo ngưỡng người vận hành không định đặt.
_NGUONG_GIA_DAU = doc_nguong_tuoi_gia_dau()


@router.post("/quote")
async def tool_quote(req: QuoteRequest, x_api_token: Optional[str] = Header(None)):
    require_api_token(x_api_token)
    try:
        rule = PricingRule(
            base_margin_pct=req.pricing_rule.base_margin_pct,
            fuel_sensitivity=req.pricing_rule.fuel_sensitivity,
            fuel_baseline_price=req.pricing_rule.fuel_baseline_price,
            min_margin_amount=req.pricing_rule.min_margin_amount,
            surcharges=[Surcharge(**s.model_dump()) for s in req.pricing_rule.surcharges],
        )
        out = compute_quote(
            carrier_cost=req.carrier_cost,
            rule=rule,
            current_fuel_price=req.current_fuel_price,
            extra_surcharges=[Surcharge(**s.model_dump()) for s in req.extra_surcharges],
            fuel_price_as_of=req.fuel_price_as_of,
            canh_bao_ngay=_NGUONG_GIA_DAU[0],
            tu_choi_ngay=_NGUONG_GIA_DAU[1],
        )
        # Thời điểm tính nằm ở ĐÂY chứ không trong `compute_quote`: hàm đó là phép
        # tính thuần, cùng đầu vào phải ra cùng kết quả. Chỉ vào `internal` — phần
        # `quote` đi ra khách cuối không cần biết.
        out["internal"]["computed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return out
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/carrier-selection")
async def tool_carrier_selection(
    req: CarrierSelectionRequest, x_api_token: Optional[str] = Header(None)
):
    require_api_token(x_api_token)
    carriers = [
        cs.Carrier(
            id=c.id, name=c.name, vehicle_types=set(c.vehicle_types),
            depot_lat=c.depot_lat, depot_lon=c.depot_lon,
            discount_pct=c.discount_pct, credit_days=c.credit_days,
            years_partner=c.years_partner, on_time_rate=c.on_time_rate,
        )
        for c in req.carriers
    ]
    offers = [
        cs.QuoteOffer(carrier_id=o.carrier_id, price=o.price, valid_to=o.valid_to)
        for o in req.offers
    ]
    route = cs.RouteRequest(**req.request.model_dump())
    return cs.select_carrier(carriers, offers, route, weights=req.weights)


@router.post("/forecast-reorder")
async def tool_forecast_reorder(
    req: ForecastRequest, x_api_token: Optional[str] = Header(None)
):
    """
    Bản nâng cấp của rag_service /forecast-reorder (trung bình trượt trần):
    Croston/SBA cho nhu cầu gián đoạn + tồn an toàn theo mức phục vụ + MASE +
    mức tin cậy. Workflow chỉ cần đổi env var từ RAG_BASE_URL sang
    BRAIN_BASE_URL để chuyển; rollback = đổi lại.
    """
    require_api_token(x_api_token)
    results, errors = [], []
    for item in req.items:
        try:
            out = fc.reorder_point(
                item.series,
                lead_time_periods=item.lead_time_periods,
                service_level=req.service_level,
                current_stock=item.current_stock,
                review_periods=req.review_periods,
            )
            out["sku"] = item.sku
            results.append(out)
        except ValueError as exc:
            errors.append({"sku": item.sku, "error": str(exc)})

    suggestions = [r for r in results if r.get("should_order")]
    return {
        "count": len(suggestions),
        "suggestions": suggestions,     # giữ tên trường giống rag_service để n8n if-node dùng lại
        "all_items": results,
        "errors": errors,
        "service_level": req.service_level,
    }


@router.post("/vat")
async def tool_vat(req: VatRequest, x_api_token: Optional[str] = Header(None)):
    require_api_token(x_api_token)
    dong = [it.model_dump() for it in req.items]
    co_8 = req.default_is_reduced or any(d.get("is_reduced_vat") for d in dong)
    loi, canh_bao = vc.kiem_hieu_luc_giam_thue(req.invoice_date, co_8)
    if loi:
        raise HTTPException(status_code=422, detail=loi)
    kq = MCPServer.validate_invoice_total(
        dong,
        req.stated_total,
        default_is_reduced=req.default_is_reduced,
        prices_include_vat=req.prices_include_vat,
    )
    # Mọi kết quả ghi ngày và căn cứ đã dùng (AGENTS §3.1c mục 3): khi luật đổi, biết kết quả cũ dựa trên gì.
    kq["effective_date"] = req.invoice_date
    kq["vat_basis"] = vc.CAN_CU_CHUNG
    if canh_bao:
        kq["warnings"] = canh_bao
    return kq


@router.post("/report")
async def tool_report(req: ReportRequestIn, x_api_token: Optional[str] = Header(None)):
    """
    Báo cáo doanh thu / giá vốn / lãi theo kỳ + xếp hạng mặt hàng.

    Thay cho đường "LLM viết SQL": số tài chính sai mà nghe có vẻ đúng là loại
    lỗi không ai phát hiện cho tới lúc quyết toán (quyết định 27/07/2026).
    """
    require_api_token(x_api_token)
    try:
        return rp.build_report(rp.ReportRequest(
            granularity=req.granularity,
            periods_back=req.periods_back,
            top_n=req.top_n,
            sales=[rp.SaleLine(**s.model_dump()) for s in req.sales],
            expenses=[rp.ExpenseLine(**e.model_dump()) for e in req.expenses],
        ))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _dem(kq: dict[str, Any], thieu: bool = False) -> dict[str, Any]:
    metrics.dem_phat_hien(len(kq["findings"]), thieu)
    return kq


def _dem_kho(kq: dict[str, Any]) -> dict[str, Any]:
    # Cảnh báo "mức CAO" là nhắc đọc kết quả; cảnh báo còn lại là phép kiểm bị bỏ.
    # Kỳ ngắn hơn ngưỡng hoặc không có kỳ: bộ soát bỏ phép kiểm hàng không xuất mà không cảnh báo.
    return _dem(kq, kq["period"]["days"] < inv._DEAD_MIN_DAYS or any("mức CAO" not in w for w in kq["warnings"]))


def _dem_doi_tac(kq: dict[str, Any]) -> dict[str, Any]:
    return _dem(kq, bool(kq["summary"]["khách_chưa_có_số_dư"] or kq["summary"]["nhà_cung_cấp_chưa_có_số_dư"]))


def _dem_thue(kq: dict[str, Any]) -> dict[str, Any]:
    # Bảng tra hết hiệu lực: phát hiện duy nhất là lời báo bảng cũ, không phải lỗi tìm được trong sổ, nên không đếm.
    # Không mã nào được đối chiếu thì 0 cũng không có nghĩa là danh mục sạch.
    het = any(f["kind"] == "vat_table_expired" for f in kq["findings"])
    s = kq["summary"]
    metrics.dem_phat_hien(0 if het else len(kq["findings"]), het or s["không_tra_được"] == s["số_mã"])
    return kq


@router.post("/inventory-audit")
async def tool_inventory_audit(
    req: InventoryAuditRequest, x_api_token: Optional[str] = Header(None)
):
    """
    Soi lỗi sổ sách trên bảng TỔNG HỢP TỒN KHO.

    Bảng kế toán xuất ra LUÔN cân đối về cộng trừ — phần mềm tự tính. Cân đối
    không có nghĩa là đúng: tồn âm, đơn giá nhập gõ thừa số 0, xuất kho chưa có
    giá vốn đều nằm dưới lớp cân đối đó. Mỗi phát hiện là một con số mâu thuẫn kèm
    bằng chứng; vì sao mâu thuẫn thì bảng tổng hợp không cho biết, phải hỏi.
    """
    require_api_token(x_api_token)
    try:
        return _dem_kho(inv.audit_inventory(
            [inv.InventoryLine(**ln.model_dump()) for ln in req.lines],
            warehouse=req.warehouse,
            period_start=req.period_start,
            period_end=req.period_end,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/inventory-import")
async def tool_inventory_import(
    request: Request,
    file: UploadFile = File(..., description="Bảng tổng hợp N-X-T do MISA/Fast/Bravo xuất (.xlsx)"),
    sheet: Optional[str] = Form(None),
    x_api_token: Optional[str] = Header(None),
):
    """
    Nạp bảng tổng hợp tồn kho từ .xlsx rồi kiểm luôn — một lần gửi file.

    Ngoại lệ có chủ ý so với phần còn lại của router: các endpoint khác nhận
    JSON thuần, endpoint này nhận file. Lý do là phần khó nhất của kiểm kho
    KHÔNG nằm ở phép kiểm mà ở chỗ đọc đúng bảng — bắt Body tự dựng lại ba lớp
    tự kiểm của `inventory_import` là chép logic sang ngôn ngữ thứ hai rồi để
    nó trôi khỏi bản gốc (P4).

    File KHÔNG được ghi ra đĩa: đọc thẳng từ bộ nhớ rồi thả (P2 — sổ kho của
    khách không nằm lại trên máy Brain, nhất là khi Brain chạy GPU thuê).

    Đọc hỏng thì KHÔNG kiểm. Một bảng bị lệch cột vẫn cho ra bản kiểm sạch bong
    trông rất thuyết phục — mọi con số đều sai nhưng không phép kiểm nào nhận ra,
    vì chúng vẫn cân đối với nhau ở cột bên cạnh.
    """
    require_api_token(x_api_token)
    data = await _doc_file(request, file)

    try:
        res = await chay_ngoai_loop(inv_import.load_xlsx_bytes, data, sheet=sheet)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:  # thiếu openpyxl — lỗi cài đặt, không phải lỗi file
        raise HTTPException(status_code=503, detail=str(exc))

    payload: dict[str, Any] = {
        "import": {
            "ok": res.ok,
            "file_name": file.filename,
            "warehouse": res.warehouse,
            "period_start": res.period_start,
            "period_end": res.period_end,
            "rows_parsed": len(res.lines),
            "warnings": res.warnings,
            "checks": res.checks,
            "lines": [asdict(ln) for ln in res.lines],
        },
        "unit_costs": [],
        "audit": None,
        "audit_skipped_reason": None,
    }

    if not res.ok:
        # `unit_costs` cũng để rỗng, cùng một lý do với `audit`: giá vốn suy ra
        # từ bảng đọc lệch cột là số sai, mà nó lại đi thẳng vào cột giá vốn của
        # từng mặt hàng rồi ở lại đó. Sai kiểu này còn khó lần ra hơn cả một bản
        # kiểm sai, vì bản kiểm thì người ta đọc rồi bỏ, còn giá vốn thì nằm lại
        # và âm thầm chảy vào mọi báo cáo lãi lỗ sau này.
        payload["audit_skipped_reason"] = (
            "Chưa đọc chắc chắn được bảng nên không kiểm và không lấy giá vốn — "
            "xem 'checks'. Kiểm trên dữ liệu đọc sai còn nguy hơn không kiểm: "
            "kết quả trông sạch sẽ và thuyết phục trong khi mọi con số đã lệch cột."
        )
        metrics.dem_phat_hien(0, True)
        return payload

    # Giá vốn suy ra được cho từng mã, KÈM chỗ lấy ra. Body dùng bảng này để
    # điền cột giá vốn đang rỗng. Đưa kèm ở đây thay vì để Body tự chia
    # giá_trị/số_lượng: thứ tự ưu tiên (xuất -> tồn cuối -> tồn đầu) là quy tắc
    # nghiệp vụ, chép sang TypeScript là tạo bản sao thứ hai rồi để nó trôi khỏi
    # bản gốc (P4).
    payload["unit_costs"] = [
        {"code": ln.code, "name": ln.name, "unit": ln.unit,
         "unit_cost": round(cost), "source": source}
        for ln, (cost, source) in ((ln, inv.unit_cost_of(ln)) for ln in res.lines)
        if cost is not None
    ]

    payload["audit"] = _dem_kho(inv.audit_inventory(
        res.lines,
        warehouse=res.warehouse,
        period_start=res.period_start,
        period_end=res.period_end,
    ))
    return payload


@router.post("/partner-audit")
async def tool_partner_audit(
    req: PartnerAuditRequest, x_api_token: Optional[str] = Header(None)
):
    """
    Soi công nợ từ số dư khách hàng và nhà cung cấp.

    Với doanh nghiệp phân phối, tiền nằm ở khách có khi nhiều hơn tiền nằm ở kho.
    Danh sách công nợ của phần mềm kế toán không nêu riêng số dư ngược dấu, mã số
    thuế sai số kiểm tra, hay một đối tác bị tạo thành hai mã.

    Không tính được tuổi nợ vì số dư không kèm ngày hoá đơn; giới hạn đó được
    ghi thẳng trong `summary.không_phân_tích_được`.
    """
    require_api_token(x_api_token)
    try:
        # `exclude={"role"}`: `PartnerIn` nhận `role` cho khớp hợp đồng Body,
        # nhưng vai trò ở đây do DANH SÁCH quyết định — nằm ở `customers` thì là
        # khách, nằm ở `suppliers` thì là nhà cung cấp. Đó mới là tín hiệu có
        # thẩm quyền; `role` Body gửi kèm chỉ là thông tin thừa.
        #
        # Không loại ra thì `model_dump()` và tham số `role=` va nhau:
        # "got multiple values for keyword argument 'role'" —
        # `tests/integration/api/test_body_contract.py` bắt được ngay khi thêm trường (04/11/2026).
        kq = rcv.audit_partners(
            [pi.Partner(**p.model_dump(exclude={"role"}), role=pi.KHACH_HANG)
             for p in req.customers],
            [pi.Partner(**p.model_dump(exclude={"role"}), role=pi.NHA_CUNG_CAP)
             for p in req.suppliers],
            gia_von_moi_ngay=req.cogs_per_day,
            doanh_thu_moi_ngay=req.revenue_per_day,
        )
        return _dem_doi_tac(kq)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/vat-catalog-audit")
async def tool_vat_catalog_audit(
    req: VatCatalogRequest, x_api_token: Optional[str] = Header(None)
):
    """
    Đối chiếu cờ 'Giảm 2% thuế suất thuế GTGT' trong danh mục với quy định hiện hành.

    Nghị định 174/2025/NĐ-CP đã bỏ 'sản phẩm dầu mỏ tinh chế' — trong đó có dầu
    mỡ bôi trơn — khỏi danh mục KHÔNG được giảm, hiệu lực 01/7/2025 đến hết
    31/12/2026. Nhiều năm trước nhóm này chịu 10%, nên thói quen cũ đang dẫn
    tới thuế suất sai.

    Tool ĐỀ XUẤT, không quyết định: mã nào bảng tra không chắc thì nói thẳng là
    cần kế toán xác nhận, và mọi kết luận đều kèm căn cứ để kiểm lại.
    """
    require_api_token(x_api_token)
    try:
        kq = vc.audit_vat_catalog([vc.SanPham(**p.model_dump()) for p in req.products], ngay=hom_nay_vn())
        return _dem_thue(kq)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/period-diff")
async def tool_period_diff(
    req: PeriodDiffRequest, x_api_token: Optional[str] = Header(None)
):
    """
    So HAI lần xuất cùng một kỳ để tìm chứng từ bị sửa sau khi đã báo cáo.

    CỐ Ý KHÔNG NẰM TRONG MANIFEST, cùng lý do với /tools/inventory-import: tool
    này cần hai bản báo cáo của hai thời điểm khác nhau. Model trong vòng
    agentic không có cách nào lấy được bản xuất tháng trước — đưa vào manifest
    là quảng cáo một tool mà mọi lần gọi đều thiếu dữ liệu.

    Đường đi của nó là Body -> Brain: người dùng chọn hai file đã tải lên.
    """
    require_api_token(x_api_token)

    def _dung(side: PeriodSideIn) -> inv_import.ParseResult:
        return inv_import.ParseResult(
            lines=[inv.InventoryLine(**ln.model_dump()) for ln in side.lines],
            warehouse=side.warehouse,
            period_start=side.period_start,
            period_end=side.period_end,
        )

    try:
        kq = pdiff.doi_chieu_hai_lan_xuat(_dung(req.truoc), _dung(req.sau))
        return _dem(kq, bool(kq["warnings"]))      # có cảnh báo = không so được
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/partner-import")
async def tool_partner_import(
    request: Request,
    file: UploadFile = File(..., description="Danh sách khách hàng / nhà cung cấp MISA (.xlsx)"),
    sheet: Optional[str] = Form(None),
    role: str = Form("", description="Bỏ trống thì tự đoán từ tiêu đề file"),
    x_api_token: Optional[str] = Header(None),
):
    """
    Nạp danh sách đối tác từ .xlsx rồi soi công nợ luôn — một lần gửi file.

    Cùng nguyên tắc với inventory-import: file KHÔNG ghi ra đĩa (P2), và đọc
    hỏng thì KHÔNG soi. Ở bảng này lớp tự kiểm là cột STT, vì dòng 'Tổng' của
    MISA bỏ trống mọi cột số nên không đối chiếu tổng được.
    """
    require_api_token(x_api_token)
    data = await _doc_file(request, file)
    try:
        res = await chay_ngoai_loop(pi.load_partners_xlsx_bytes, data, sheet=sheet, role=role.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    payload: dict[str, Any] = {
        "import": {
            "ok": res.ok, "file_name": file.filename, "role": res.role,
            "rows_parsed": len(res.partners), "warnings": res.warnings,
            "checks": res.checks,
            "partners": [asdict(p) for p in res.partners],
        },
        "audit": None,
        "audit_skipped_reason": None,
    }
    if not res.ok:
        payload["audit_skipped_reason"] = (
            "Chưa đọc chắc chắn được danh sách nên không soi công nợ — xem 'checks'. "
            "Soi trên dữ liệu thiếu dòng sẽ cho ra tỷ lệ tập trung sai mà vẫn trông hợp lý."
        )
        metrics.dem_phat_hien(0, True)
        return payload

    khach = res.partners if res.role != pi.NHA_CUNG_CAP else []
    ncc = res.partners if res.role == pi.NHA_CUNG_CAP else []
    payload["audit"] = _dem_doi_tac(rcv.audit_partners(khach, ncc))
    return payload


@router.post("/product-import")
async def tool_product_import(
    request: Request,
    file: UploadFile = File(..., description="Danh sách hàng hóa, dịch vụ MISA (.xlsx)"),
    sheet: Optional[str] = Form(None),
    x_api_token: Optional[str] = Header(None),
):
    """Nạp danh mục hàng hoá từ .xlsx rồi đối chiếu cờ thuế GTGT luôn."""
    require_api_token(x_api_token)
    data = await _doc_file(request, file)
    try:
        res = await chay_ngoai_loop(vc.load_products_xlsx_bytes, data, sheet=sheet)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    payload: dict[str, Any] = {
        "import": {
            "ok": res.ok, "file_name": file.filename,
            "rows_parsed": len(res.products), "warnings": res.warnings,
            "checks": res.checks,
            "products": [asdict(p) for p in res.products],
        },
        "audit": None,
        "audit_skipped_reason": None,
    }
    if not res.ok:
        payload["audit_skipped_reason"] = (
            "Chưa đọc chắc chắn được danh mục nên không đối chiếu thuế suất — xem 'checks'."
        )
        metrics.dem_phat_hien(0, True)
        return payload
    payload["audit"] = _dem_thue(vc.audit_vat_catalog(res.products, ngay=hom_nay_vn()))
    return payload


# ===========================================================================
# 12) Hoá đơn điện tử (XML hoặc PDF có chữ) → kiểm số học, bản nháp phiếu nhập kho. Không ghi gì.
# ===========================================================================
@router.post("/einvoice-import")
async def tool_einvoice_import(
    request: Request,
    file: UploadFile = File(..., description="Tệp XML gốc (ưu tiên) hoặc PDF có sẵn chữ của MỘT hoá đơn điện tử"),
    company_tax_id: str = Form("", max_length=20),
    x_api_token: Optional[str] = Header(None),
):
    """Đọc một hoá đơn XML hoặc PDF có chữ (nhận theo nội dung): tính lại tiền, xác định mua/bán, dựng bản nháp chờ người duyệt."""
    require_api_token(x_api_token)
    data = await _doc_file(request, file)
    try:
        ket_qua = await chay_ngoai_loop(hddt.doc_va_kiem, data, company_tax_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # Chữ trong tệp do người bán soạn (#185). Chỉ GẮN CỜ như `/ocr` (có cờ mới thêm khoá), không viết lại dữ liệu: bản nháp
    # luôn chờ duyệt, còn cắt chuỗi hay gộp khoảng trắng sẽ làm lệch thứ Body đối chiếu.
    _, co = lam_sach_cay(ket_qua)
    if co:
        ket_qua["content_flags"] = co
    # Không rõ mua hay bán thì phép nhắc chứng từ thanh toán (chỉ cho hoá đơn mua) không chạy.
    return _dem(ket_qua, ket_qua["chieu"] not in ("mua", "ban"))


class DongHoaDonIn(_ToolIn):
    index: int = Field(..., ge=0)
    code: str = Field("", max_length=100)
    name: str = Field("", max_length=500)
    unit: str = Field("", max_length=50)


class SanPhamKhopIn(_ToolIn):
    ref: str = Field(..., min_length=1, max_length=100)
    code: str = Field("", max_length=100)
    name: str = Field("", max_length=500)
    unit: str = Field("", max_length=50)


class EinvoiceMatchIn(_ToolIn):
    direction: Literal["mua", "ban"]
    lines: list[DongHoaDonIn] = Field(..., min_length=1, max_length=hddt.TOI_DA_DONG)
    products: list[SanPhamKhopIn] = Field(default_factory=list, max_length=20000)


@router.post("/einvoice-match")
async def tool_einvoice_match(body: EinvoiceMatchIn, x_api_token: Optional[str] = Header(None)):
    """Khớp dòng hoá đơn với mã hàng trong kho. Chỉ khớp chính xác; không chắc thì để người chọn."""
    require_api_token(x_api_token)
    matches = await chay_ngoai_loop(
        hddt.khop_hang, [d.model_dump() for d in body.lines], [p.model_dump() for p in body.products], body.direction)
    return {"ok": True, "matches": matches}


class HoaDonLienQuanIn(_ToolIn):
    """Hoá đơn gốc mà hoá đơn này thay thế hoặc điều chỉnh (như `lien_quan` của `/einvoice-import`)."""
    tinh_chat: str = Field("", max_length=20)
    ky_hieu: str = Field("", max_length=20)
    so: str = Field("", max_length=20)
    ngay: str = Field("", max_length=20)
    mau_so: str = Field("", max_length=10)
    loai: str = Field("", max_length=10)


class HoaDonVaoIn(_ToolIn):
    """Một hoá đơn mua đã đọc. Trường trống là CHƯA BIẾT, không phải 0."""
    ref: str = Field("", max_length=200, description="Tên tệp hoặc mã của bên gọi, trả lại nguyên trong kết quả")
    mst_ban: str = Field("", max_length=20)
    ten_ban: str = Field("", max_length=500)
    mau_so: str = Field("", max_length=10)
    ky_hieu: str = Field("", max_length=20)
    so: str = Field("", max_length=20)
    ngay_lap: str = Field("", max_length=20)
    tien_te: Optional[str] = Field(None, max_length=3)
    tong_thanh_toan: Optional[float] = Field(None, allow_inf_nan=False)
    tong_thue: Optional[float] = Field(None, allow_inf_nan=False)
    tong_chua_thue: Optional[float] = Field(None, allow_inf_nan=False)
    chieu: Optional[Literal["mua", "ban"]] = None
    lien_quan: Optional[HoaDonLienQuanIn] = None


TOI_DA_HOA_DON_DOI_CHIEU = 2000
_DS_HOA_DON = TypeAdapter(Annotated[list[HoaDonVaoIn], Field(min_length=1, max_length=TOI_DA_HOA_DON_DOI_CHIEU)])


def _doi_chieu_mua(data: bytes, sheet: Optional[str], hoa_don: list[HoaDonVaoIn], tu: Optional[date], den: Optional[date]) -> dict[str, Any]:
    bang = dcdv.doc_bang_mua_xlsx(data, sheet)
    if not bang.ok:
        return {"ok": False, "warnings": bang.warnings, "checks": bang.checks, "ket_qua": None}
    ket_qua = dcdv.doi_chieu([dcdv.tu_dict(h.model_dump()) for h in hoa_don], bang, tu, den)
    return {"ok": True, "warnings": ket_qua.pop("warnings"), "checks": bang.checks, "ket_qua": ket_qua}


@router.post("/purchase-reconcile")
async def tool_purchase_reconcile(
    request: Request,
    file: UploadFile = File(..., description="Bảng mua hàng xuất từ MISA (.xlsx)"),
    # Mặc định rỗng chứ không bắt buộc ở tầng form: để tệp quá trần vẫn ra 413 như mọi route nhận tệp. Rỗng thì 422 ở dưới.
    invoices: str = Form("", description="Bắt buộc. JSON: danh sách hoá đơn mua đã đọc (xem HoaDonVaoIn)"),
    sheet: Optional[str] = Form(None),
    period_start: Optional[date] = Form(None, description="Đầu kỳ của bảng mua hàng, nếu biết"),
    period_end: Optional[date] = Form(None, description="Cuối kỳ của bảng mua hàng, nếu biết"),
    x_api_token: Optional[str] = Header(None),
):
    """
    Đối chiếu hoá đơn đầu vào với sổ mua hàng: hoá đơn chưa vào sổ, sổ không có hoá đơn, lệch tiền, trùng, không so được.
    Không ghi gì. File không lưu. Chỉ tìm được hoá đơn CÓ TỆP mà chưa vào sổ.
    """
    require_api_token(x_api_token)
    data = await _doc_file(request, file)
    try:
        hoa_don = _DS_HOA_DON.validate_json(invoices)
    except ValidationError as exc:
        # Chỉ trả vị trí và loại lỗi: giá trị gửi lên có thể là dữ liệu của khách.
        loi = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors(include_input=False, include_url=False)[:20]]
        raise HTTPException(status_code=422, detail={"invoices": loi})
    if (period_start is None) != (period_end is None):
        raise HTTPException(status_code=422, detail="Khai cả period_start và period_end, hoặc bỏ cả hai.")
    if period_start and period_end and period_start > period_end:
        raise HTTPException(status_code=422, detail="period_start phải không sau period_end.")
    try:
        ra = await chay_ngoai_loop(_doi_chieu_mua, data, sheet, hoa_don, period_start, period_end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    kq = ra["ket_qua"]
    if kq is None:
        metrics.dem_phat_hien(0, True)
    else:
        can_xem = sum(len(kq[k]) for k in ("thieu_trong_so", "khong_co_tep", "lech_tien", "trung"))
        metrics.dem_phat_hien(can_xem, bool(kq["khong_du_thong_tin"]))
    return ra


# ===========================================================================
# 13) Văn bản pháp luật mới — khách bấm "Kiểm ngay". Chỉ đọc trang công khai.
# ===========================================================================
BO_KIEM_VAN_BAN = tdvb.BoKiemVanBan()


class LegalUpdatesIn(_ToolIn):
    lam_moi: bool = Field(False, description="Đọc lại nguồn ngay (không dày hơn một phút một lần) thay vì dùng kết quả đã nhớ")


@router.post("/legal-updates")
async def tool_legal_updates(body: LegalUpdatesIn, x_api_token: Optional[str] = Header(None)):
    """Văn bản mới trên Cổng văn bản Chính phủ và Công báo, kèm tình trạng từng nguồn và giờ kiểm."""
    require_api_token(x_api_token)
    try:
        return await chay_ngoai_loop(BO_KIEM_VAN_BAN.kiem, body.lam_moi)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ===========================================================================
# 14) Hạn nghĩa vụ sắp tới. Bảng quy tắc có nguồn, ngày tính bằng mã; không mô hình.
# ===========================================================================
class TaiSanIn(_ToolIn):
    nam: int = Field(..., ge=2000, le=2100, description="Năm của báo cáo tài chính (số tại ngày 31/12)")
    so_tien: int = Field(..., ge=0, le=10**16, description="Tổng tài sản, đồng")


# Chặn năm vô lý ngay ở cửa: trừ ngày trên năm 1 hay 9999 là tràn số (HTTP 500).
_NgayHopLy = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))]


class XeIn(_ToolIn):
    ten: str = Field(..., min_length=1, max_length=60, description="Tên gọi hoặc biển số, chỉ để hiện lại cho người dùng")
    phu_hieu_het_han: Optional[_NgayHopLy] = None
    kiem_dinh_het_han: Optional[_NgayHopLy] = None
    bao_hiem_het_han: Optional[_NgayHopLy] = None


class HoSoNghiaVuIn(_ToolIn):
    ky_khai_thue: Optional[Literal["thang", "quy"]] = None
    loai_hinh: Optional[Literal["dntn_hop_danh", "khac"]] = None
    tinh: Optional[str] = Field(None, max_length=60)
    co_lao_dong: Optional[bool] = None
    dong_bhxh_hang_thang: Optional[bool] = None
    cho_thue_lai_lao_dong: Optional[bool] = None
    pccc: Optional[Literal["phu_luc_2", "phu_luc_1", "khong"]] = None
    co_giay_phep_moi_truong: Optional[bool] = None
    nop_phi_duong_bo_theo_nam: Optional[bool] = None
    dung_hoa_don_dien_tu: Optional[bool] = None
    ngay_bat_dau_nghi_tet: Optional[_NgayHopLy] = None
    tong_tai_san: list[TaiSanIn] = Field(default_factory=list, max_length=20)
    phuong_tien: list[XeIn] = Field(default_factory=list, max_length=500)


class NghiaVuIn(_ToolIn):
    ho_so: HoSoNghiaVuIn = Field(default_factory=lambda: HoSoNghiaVuIn.model_validate({}))
    tu_ngay: Optional[date] = Field(None, ge=date(2020, 1, 1), le=date(2090, 12, 31), description="Mặc định là hôm nay, giờ Việt Nam")
    so_ngay: int = Field(60, ge=1, le=400)
    qua_ngay: int = Field(14, ge=0, le=90, description="Còn hiện hạn đã qua bao nhiêu ngày")


@router.post("/obligations-upcoming")
async def tool_obligations_upcoming(body: NghiaVuIn, x_api_token: Optional[str] = Header(None)):
    """Hạn thuế, bảo hiểm, báo cáo, giấy tờ xe sắp tới theo hồ sơ doanh nghiệp. Trường chưa biết thì dòng ghi "chưa biết"."""
    require_api_token(x_api_token)
    d = body.ho_so.model_dump()
    d["tong_tai_san"] = {x["nam"]: x["so_tien"] for x in d["tong_tai_san"]}
    d["phuong_tien"] = tuple(han_nghia_vu.PhuongTien(**x) for x in d["phuong_tien"])
    return await chay_ngoai_loop(
        han_nghia_vu.tinh_han_sap_toi, han_nghia_vu.HoSo(**d), body.tu_ngay or hom_nay_vn(), body.so_ngay, body.qua_ngay)


# ===========================================================================
# 15) Bảng giá cước nhà xe: đọc .xlsx, so theo tuyến. Không ghi gì, không đặt xe.
# ===========================================================================
@router.post("/freight-rates-import")
async def tool_freight_rates_import(
    request: Request,
    file: UploadFile = File(..., description="Bảng giá cước của nhà xe (.xlsx)"),
    carrier: str = Form("", max_length=100, description="Tên nhà xe cho các dòng không ghi"),
    sheet: Optional[str] = Form(None, max_length=100),
    don_vi: str = Form("", description="Người dùng khai: bảng ghi giá theo chuyen | tan | km; bỏ trống = không rõ"),
    thue: str = Form("", description="Người dùng khai: chua_gom | gom_8 | gom_10; bỏ trống = không rõ"),
    gio_ca: Optional[float] = Form(None, ge=0.5, le=48),
    gio_mien_phi: Optional[float] = Form(None, ge=0, le=240),
    x_api_token: Optional[str] = Header(None),
):
    """Đọc một bảng giá thành các dòng giá. Chỗ không đọc được thì nêu; không đoán giá, tải trọng hay thuế."""
    require_api_token(x_api_token)
    if don_vi and don_vi not in bgvt.DON_VI:
        raise HTTPException(status_code=422, detail="don_vi phải là chuyen, tan hoặc km")
    if thue and thue not in bgvt.THUE:
        raise HTTPException(status_code=422, detail="thue phải là chua_gom, gom_8 hoặc gom_10")
    data = await _doc_file(request, file)
    try:
        return await chay_ngoai_loop(
            bgvt.doc_bang_gia_xlsx, data, sheet or None, nha_xe=carrier, ten_tep=(file.filename or "")[:120],
            don_vi_mac_dinh=don_vi or None, thue_mac_dinh=thue or None, gio_ca_mac_dinh=gio_ca, gio_mien_phi_mac_dinh=gio_mien_phi)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


_NgayChu = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class DongGiaIn(_ToolIn):
    """Đúng các trường một dòng mà /freight-rates-import trả về."""

    nha_xe: str = Field(..., min_length=1, max_length=200)
    diem_di: str = Field(..., min_length=1, max_length=200)
    diem_den: str = Field(..., min_length=1, max_length=200)
    loai_thung: str = Field("", max_length=200)
    tai_tan: Optional[float] = Field(None, gt=0, le=100)
    container: Optional[Literal["20", "40", "45"]] = None
    gia: Optional[int] = Field(None, ge=0, le=10**12)
    don_vi: Optional[Literal["chuyen", "tan", "km"]] = None
    thue: Optional[Literal["chua_gom", "gom_8", "gom_10", "gom"]] = None
    phi_luu_ca: Optional[int] = Field(None, ge=0, le=10**12)
    gio_ca: Optional[float] = Field(None, ge=0, le=240)
    gio_mien_phi: Optional[float] = Field(None, ge=0, le=240)
    tu_ngay: Optional[_NgayChu] = None
    den_ngay: Optional[_NgayChu] = None
    ghi_chu: str = Field("", max_length=300)
    nguon: str = Field("", max_length=200)


class SoBangGiaIn(_ToolIn):
    dong: list[DongGiaIn] = Field(..., min_length=1, max_length=20000)
    diem_di: str = Field(..., min_length=1, max_length=200)
    diem_den: str = Field(..., min_length=1, max_length=200)
    tai_trong: str = Field(..., min_length=1, max_length=40, description='Ví dụ "5 tấn", "1T25", "cont 20"')
    loai_thung: str = Field("", max_length=200)
    don_vi: Literal["chuyen", "tan", "km"] = "chuyen"
    gio_cho: float = Field(0, ge=0, le=720, description="Số giờ chờ dự kiến, để tính phí lưu ca")
    ngay: Optional[date] = Field(None, description="Ngày áp dụng; mặc định hôm nay (giờ Việt Nam)")
    bi_danh: dict[str, str] = Field(default_factory=dict, max_length=200, description="Tên địa danh người dùng coi là một")


@router.post("/freight-rates-compare")
async def tool_freight_rates_compare(body: SoBangGiaIn, x_api_token: Optional[str] = Header(None)):
    """Xếp giá các nhà xe cho một tuyến. Dòng thiếu thông tin nằm ở "chưa so được", kèm lý do."""
    require_api_token(x_api_token)
    d = body.model_dump()
    d["ngay"] = body.ngay or hom_nay_vn()
    try:
        return await chay_ngoai_loop(bgvt.so_bang_gia, d.pop("dong"), **d)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# ===========================================================================
# 16) Biểu mẫu Word từ dữ liệu bán hàng. Mẫu nằm trong mã, số do mã tính; không lưu tệp.
# ===========================================================================
_Chu = Annotated[str, Field(max_length=500)]
_Dong15 = Annotated[int, Field(ge=-(10**15), le=10**15)]


class BenBieuMauIn(_ToolIn):
    ten: Optional[_Chu] = None
    dia_chi: Optional[_Chu] = None
    ma_so_thue: Optional[_Chu] = None
    dien_thoai: Optional[_Chu] = None
    tai_khoan: Optional[_Chu] = None
    ngan_hang: Optional[_Chu] = None


class DongBieuMauIn(_ToolIn):
    ten: str = Field(..., min_length=1, max_length=500)
    don_vi: str = Field("", max_length=50)
    so_luong: float = Field(..., ge=-1e9, le=1e9)
    don_gia: _Dong15
    thanh_tien: _Dong15


class HoaDonNoIn(_ToolIn):
    so: str = Field("", max_length=100)
    ngay: Optional[_NgayHopLy] = None
    tong: int = Field(..., ge=0, le=10**15)
    da_thu: int = Field(..., ge=0, le=10**15)


class BieuMauIn(_ToolIn):
    mau: Literal["bao_gia", "de_nghi_thanh_toan", "bien_ban_giao_nhan", "doi_chieu_cong_no"]
    ngay: Optional[_NgayHopLy] = Field(None, description="Ngày ghi trên văn bản; mặc định hôm nay (giờ Việt Nam)")
    so: Optional[_Chu] = None
    ben_lap: BenBieuMauIn = Field(default_factory=lambda: BenBieuMauIn.model_validate({}))
    doi_tac: BenBieuMauIn = Field(default_factory=lambda: BenBieuMauIn.model_validate({}))
    cong_trinh: Optional[_Chu] = None
    dia_diem: Optional[_Chu] = None
    thue_ghi_chu: Optional[_Chu] = None
    hieu_luc_den: Optional[_NgayHopLy] = None
    han_thanh_toan: Optional[_NgayHopLy] = None
    tong: Optional[int] = Field(None, ge=-(10**15), le=10**15, description="Tổng trên sổ; khác tổng các dòng thì từ chối")
    da_thu: int = Field(0, ge=0, le=10**15)
    dong: list[DongBieuMauIn] = Field(default_factory=list, max_length=bm.TOI_DA_DONG)
    hoa_don: list[HoaDonNoIn] = Field(default_factory=list, max_length=bm.TOI_DA_DONG)
    ghi_chu: list[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=bm.TOI_DA_GHI_CHU, description="In nguyên văn dưới bảng, trên chỗ ký; dùng để nói phạm vi số liệu")


@router.post("/document-render")
async def tool_document_render(body: BieuMauIn, x_api_token: Optional[str] = Header(None)):
    """Dựng một biểu mẫu .docx (trả dạng base64) kèm danh sách chỗ còn thiếu."""
    require_api_token(x_api_token)
    d = body.model_dump()
    d["ngay"] = body.ngay or hom_nay_vn()
    try:
        kq = await chay_ngoai_loop(bm.dung_bieu_mau, d.pop("mau"), d)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {**{k: v for k, v in kq.items() if k != "noi_dung"}, "noi_dung_base64": base64.b64encode(kq["noi_dung"]).decode("ascii")}


class OpenInvoiceIn(_ToolIn):
    """Một hoá đơn trong bảng công nợ chi tiết. Bỏ trống = CHƯA BIẾT, không phải 0."""
    code: str = Field(..., min_length=1, max_length=100)
    name: str = Field("", max_length=500)
    invoice: str = Field("", max_length=100)
    invoice_date: Optional[_NgayHopLy] = None
    due_date: Optional[_NgayHopLy] = None
    term_days: Optional[int] = Field(None, ge=0, le=3650)
    amount: Optional[float] = Field(None, ge=-1e15, le=1e15)
    paid: Optional[float] = Field(None, ge=-1e15, le=1e15)
    remaining: Optional[float] = Field(None, ge=-1e15, le=1e15)


class StockCountLineIn(_ToolIn):
    """Một dòng phiếu đếm kho. `quantity` bỏ trống = CHƯA ĐẾM, không phải đếm được 0."""
    code: str = Field(..., min_length=1, max_length=100)
    name: str = Field("", max_length=500)
    unit: str = Field("", max_length=50)
    quantity: Optional[float] = Field(None, ge=0, le=1e12)


class HealthReportRequest(_ToolIn):
    """POST /tools/health-report — mọi phần đều tuỳ chọn, nhưng phải có ít nhất một. Phần vắng được ghi "chưa kiểm"."""
    inventory: Optional[PeriodSideIn] = None
    previous_inventory: Optional[PeriodSideIn] = Field(None, description="Bản xuất SỚM hơn của cùng kỳ, để tìm chứng từ bị sửa")
    stock_count: list[StockCountLineIn] = Field(default_factory=list, max_length=20000, description="Số đếm kho thực tế, để so với `inventory`")
    stock_count_date: Optional[date] = None
    customers: list[PartnerIn] = Field(default_factory=list, max_length=20000)
    suppliers: list[PartnerIn] = Field(default_factory=list, max_length=20000)
    products: list[ProductIn] = Field(default_factory=list, max_length=20000)
    invoices: list[OpenInvoiceIn] = Field(default_factory=list, max_length=20000, description="Công nợ phải thu theo hoá đơn, để tính tuổi nợ")
    company_name: str = Field("", max_length=200)
    report_date: Optional[date] = None


@router.post("/health-report")
async def tool_health_report(req: HealthReportRequest, x_api_token: Optional[str] = Header(None)):
    """
    Gộp các phép soát (kho, hai bản xuất, công nợ, thuế suất) thành một báo cáo HTML và .docx (base64).

    Ngoài manifest: người dùng bấm lập báo cáo từ dữ liệu đã nạp, mô hình không có việc gì ở đây.
    """
    require_api_token(x_api_token)

    def _kho(side: Optional[PeriodSideIn]) -> Optional[inv_import.ParseResult]:
        if side is None:
            return None
        return inv_import.ParseResult(
            lines=[inv.InventoryLine(**ln.model_dump()) for ln in side.lines],
            warehouse=side.warehouse, period_start=side.period_start, period_end=side.period_end,
        )

    # Không ai gửi cờ thuế thì "chưa gắn cờ" cả danh mục là buộc tội oan: không đối chiếu và nói ra.
    thieu_co = bool(req.products) and all("vat_flag" not in p.model_fields_set for p in req.products)
    try:
        kq = await chay_ngoai_loop(
            bcks.lap_bao_cao,
            ngay=req.report_date or hom_nay_vn(),
            ten_cong_ty=req.company_name,
            ton_kho=_kho(req.inventory),
            ton_kho_truoc=_kho(req.previous_inventory),
            kiem_ke=kk.tu_cac_dong([(x.code, x.name, x.unit, x.quantity) for x in req.stock_count], req.stock_count_date) if req.stock_count else None,
            khach_hang=[pi.Partner(**p.model_dump(exclude={"role"}), role=pi.KHACH_HANG) for p in req.customers],
            nha_cung_cap=[pi.Partner(**p.model_dump(exclude={"role"}), role=pi.NHA_CUNG_CAP) for p in req.suppliers],
            hang_hoa=[] if thieu_co else [vc.SanPham(**p.model_dump()) for p in req.products],
            chua_kiem_them=["Thuế suất: danh mục gửi lên không có cờ giảm thuế GTGT nên không đối chiếu."] if thieu_co else None,
            hoa_don_no=[pi.KhoanNo(**x.model_dump()) for x in req.invoices],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except OverflowError:      # tổng hai số hữu hạn vẫn có thể thành vô cực
        raise HTTPException(status_code=422, detail="có số tiền quá lớn để cộng")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    metrics.dem_phat_hien(sum(kq["tom_tat"]["so_phat_hien"].values()), bool(kq["chua_kiem"]))
    return {
        **{k: v for k, v in kq.items() if k not in ("noi_dung", "phieu_dem")},
        "docx_base64": base64.b64encode(kq["noi_dung"]).decode("ascii"),
        "phieu_dem_base64": base64.b64encode(kq["phieu_dem"]).decode("ascii") if kq["phieu_dem"] else None,
    }


# ===========================================================================
# Manifest — nguồn cho agentic tool-calling và lớp MCP sau này
# ===========================================================================

_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "quote",
        "method": "POST",
        "path": "/tools/quote",
        "description": (
            "Tính báo giá vận tải: giá nhà xe + điều chỉnh nhiên liệu theo giá dầu "
            "+ phụ phí + biên. Trả 'quote' (đưa khách cuối) và 'internal' (nội bộ, có biên)."
        ),
        "input_schema": QuoteRequest.model_json_schema(),
    },
    {
        "name": "carrier_selection",
        "method": "POST",
        "path": "/tools/carrier-selection",
        "description": (
            "Xếp hạng hãng xe cho một chuyến theo 6 tiêu chí có trọng số "
            "(giá, gần bãi, công nợ, đúng hẹn, ưu đãi, năm hợp tác). "
            "Trả breakdown truy vết được từng tiêu chí."
        ),
        "input_schema": CarrierSelectionRequest.model_json_schema(),
    },
    {
        "name": "forecast_reorder",
        "method": "POST",
        "path": "/tools/forecast-reorder",
        "description": (
            "Dự báo nhu cầu (Croston/SBA cho nhu cầu gián đoạn) + điểm đặt hàng lại "
            "có tồn an toàn theo mức phục vụ. Kèm mức tin cậy và cảnh báo."
        ),
        "input_schema": ForecastRequest.model_json_schema(),
    },
    {
        "name": "vat",
        "method": "POST",
        "path": "/tools/vat",
        "description": (
            "Tính lại tổng hoá đơn + VAT bằng code thuần từ đơn giá, số lượng và "
            "diện thuế của từng dòng. Diện thuế là ĐẦU VÀO — dùng vat_catalog_audit "
            "để biết mã hàng nào thuộc diện 8%."
        ),
        "input_schema": VatRequest.model_json_schema(),
    },
    {
        "name": "report",
        "method": "POST",
        "path": "/tools/report",
        "description": (
            "Báo cáo doanh thu / giá vốn / lãi gộp / lãi ròng theo kỳ "
            "(tháng, quý, nửa năm, năm) kèm tăng trưởng so với kỳ trước và "
            "xếp hạng mặt hàng theo lãi. Báo rõ phần doanh thu chưa có giá vốn."
        ),
        "input_schema": ReportRequestIn.model_json_schema(),
    },
    {
        "name": "inventory_audit",
        "method": "POST",
        "path": "/tools/inventory-audit",
        "description": (
            "Soi lỗi sổ sách trên bảng tổng hợp tồn kho: tồn âm, đơn giá nhập nghi gõ "
            "sai, giá xuất kho lạc khỏi cách tính chung, xuất kho chưa có giá vốn, "
            "hàng chết, hàng bán chậm, giá nhập nhảy vọt, hàng không ghi nhận giá trị. "
            "Mỗi phát hiện kèm bằng chứng số và ước lượng tiền bị ghi sai chỗ."
        ),
        "input_schema": InventoryAuditRequest.model_json_schema(),
    },
    {
        "name": "partner_audit",
        "method": "POST",
        "path": "/tools/partner-audit",
        "description": (
            "Soi công nợ từ số dư khách hàng và nhà cung cấp: mức độ tập trung "
            "(một khách giữ bao nhiêu phần trăm tiền chưa về), số dư ngược dấu, "
            "đối tác vừa mua vừa bán có thể bù trừ, mã số thuế sai hoặc trùng, "
            "phải thu quy ra bao nhiêu ngày doanh thu đã gồm thuế (khi có "
            "revenue_per_day). KHÔNG tính được tuổi nợ vì "
            "số dư không kèm ngày hoá đơn."
        ),
        "input_schema": PartnerAuditRequest.model_json_schema(),
    },
    {
        "name": "vat_catalog_audit",
        "method": "POST",
        "path": "/tools/vat-catalog-audit",
        "description": (
            "Đối chiếu cờ 'Giảm 2% thuế suất thuế GTGT' của từng mã hàng với "
            "Nghị quyết 204/2025/QH15 và Nghị định 174/2025/NĐ-CP (hiệu lực "
            "01/7/2025 đến 31/12/2026). Chỉ ra mã nào thuộc diện 8%, mã nào giữ "
            "10%, mã nào cần kế toán xác nhận. Là ĐỀ XUẤT kèm căn cứ, không phải "
            "quyết định thay kế toán."
        ),
        "input_schema": VatCatalogRequest.model_json_schema(),
    },
]


@router.get("")
async def tool_manifest():
    """Danh mục tool. Vòng agentic và lớp MCP đọc từ đây — không định nghĩa lại."""
    return {"tools": _TOOL_DEFS, "count": len(_TOOL_DEFS)}


def get_tool_defs() -> list[dict[str, Any]]:
    """Manifest cho vòng agentic + lớp MCP. MỘT định nghĩa, ba nơi dùng (P4)."""
    return _TOOL_DEFS


# Ánh xạ tên tool -> (model request, hàm xử lý). Vòng agentic và MCP gọi THẲNG
# hàm Python ở đây thay vì tự HTTP về chính mình: cùng process nên đi vòng qua
# mạng chỉ thêm độ trễ, thêm một chỗ hỏng, và cần token cho chính mình.
_TOOL_IMPL: dict[str, tuple[type[BaseModel], Any]] = {
    "quote": (QuoteRequest, tool_quote),
    "carrier_selection": (CarrierSelectionRequest, tool_carrier_selection),
    "forecast_reorder": (ForecastRequest, tool_forecast_reorder),
    "vat": (VatRequest, tool_vat),
    "report": (ReportRequestIn, tool_report),
    "inventory_audit": (InventoryAuditRequest, tool_inventory_audit),
    "partner_audit": (PartnerAuditRequest, tool_partner_audit),
    "vat_catalog_audit": (VatCatalogRequest, tool_vat_catalog_audit),
}


def get_tool_request_model(name: str) -> type[BaseModel] | None:
    """
    Pydantic model của tham số một tool. None = không có tool đó.

    Có mặt để benchmark chấm được "model điền tham số đúng kiểu chưa" bằng ĐÚNG
    lớp validate mà endpoint dùng lúc chạy thật — chấm bằng một bản kiểm riêng
    thì điểm đẹp mà production vẫn 422 (P4).
    """
    entry = _TOOL_IMPL.get(name)
    return entry[0] if entry else None


async def run_tool(name: str, arguments: dict) -> Any:
    """
    Chạy một tool theo tên + tham số thô (từ model hoặc từ MCP client).

    Tham số được validate bằng ĐÚNG pydantic model của endpoint REST — model
    điền thiếu/sai kiểu thì báo lỗi có cấu trúc để vòng agentic sửa ở bước sau,
    thay vì ném ngoại lệ ra ngoài.
    """
    entry = _TOOL_IMPL.get(name)
    if entry is None:
        return {"error": f"không có tool tên '{name}'",
                "available": sorted(_TOOL_IMPL)}
    model_cls, handler = entry
    try:
        req = model_cls(**(arguments or {}))
    except Exception as exc:
        return {"error": "tham số không hợp lệ", "detail": str(exc)}
    try:
        # Gọi nội bộ: người gọi đã qua cổng token (`auth_guard` của router /chat,
        # hoặc `require_api_token` ngay trong `/mcp/tools/call`). Mỗi handler lại
        # gọi `require_api_token(x_api_token)` lần nữa, nên phải đưa đúng token
        # cấu hình vào đây. Bản cũ đưa `None`: khi `API_AUTH_TOKEN` được đặt thì
        # MỌI tool agentic và MỌI lời gọi /mcp trả `Unauthorized`, và model viết
        # câu trả lời từ một observation lỗi. Đọc `_deps.API_AUTH_TOKEN` lúc gọi,
        # không phải lúc import, vì giá trị này được vá/đặt sau khi module nạp.
        return await handler(req, _deps.API_AUTH_TOKEN or None)
    except HTTPException as exc:
        return {"error": exc.detail}
    except Exception as exc:
        logger.warning("Tool %s lỗi: %s", name, loai_loi())
        return {"error": str(exc)}


# ===========================================================================
# Lớp MCP — bọc đúng manifest trên ("MCP bọc REST", quyết định 27/07/2026)
# ===========================================================================
# Không định nghĩa lại tool. Chỉ dịch manifest sang hình dạng MCP để n8n
# (node MCP Client Tool) và mọi MCP host khác dùng được cùng bộ tool.

mcp_router = APIRouter(prefix="/mcp")


@mcp_router.get("/tools/list")
async def mcp_tools_list(x_api_token: Optional[str] = Header(None)):
    """tools/list của MCP — tên trường theo đúng đặc tả (inputSchema camelCase)."""
    require_api_token(x_api_token)
    return {
        "tools": [
            {
                "name": t["name"],
                "description": t["description"],
                "inputSchema": t["input_schema"],
            }
            for t in _TOOL_DEFS
        ]
    }


class MCPCallRequest(BaseModel):
    name: str
    arguments: dict = {}


@mcp_router.post("/tools/call")
async def mcp_tools_call(
    req: MCPCallRequest, x_api_token: Optional[str] = Header(None)
):
    """
    tools/call của MCP. Kết quả bọc trong `content` dạng text (JSON đã seri hoá)
    — đúng hình dạng MCP client mong đợi.

    `isError` bật khi tool trả về khối lỗi, để client phân biệt được "chạy xong
    nhưng thất bại" với "chạy thành công".
    """
    require_api_token(x_api_token)
    result = await run_tool(req.name, req.arguments)
    is_error = isinstance(result, dict) and "error" in result
    import json as _json
    return {
        "content": [{"type": "text",
                     "text": _json.dumps(result, ensure_ascii=False, default=str)}],
        "isError": is_error,
    }
