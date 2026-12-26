"""
src/api/routes/bao_cao_nen.py — khám sổ kho chạy nền: nhận bảng, trả mã, hỏi kết quả sau (#407).

    POST /api/v1/health-report/jobs          thân JSON y hệt `POST /tools/health-report`
    POST /api/v1/health-report/jobs/files    các tệp Excel gốc của khách (multipart)
    GET  /api/v1/health-report/jobs/{id}     {"status": "running" | "completed" | "failed", "result"?, "error"?, "error_status"?}

`POST /tools/health-report` giữ nguyên cho kho nhỏ và cho bên đang gọi. Đường chạy nền không có ngưỡng "kho nhỏ thì trả ngay": bên gọi chỉ phải viết một
cách chờ. Mã việc chỉ đọc được bằng đúng khoá, người dùng và cửa hàng đã gửi.

Vì sao không nằm dưới `/tools`: công cụ ở đó không được biết khách là ai (`test_cach_ly_khach.py`, #194), còn ở đây phải biết để trả kết quả cho đúng người.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile as TepGui

from src.api import hmac_auth
from src.api.bao_cao_nen import Chu, kho_bao_cao
from src.api.dependencies import kiem_quyen_tenant, require_api_token
from src.api.routes.tools import HealthReportRequest, _doc_file, tham_so_bao_cao
from src.core.utils import hom_nay_vn

router = APIRouter(prefix="/api/v1/health-report/jobs")

# Tên phần multipart -> khoá tệp của `kham_so_tu_tep`.
_TEP = {"inventory_file": "ton_kho", "previous_inventory_file": "ton_kho_truoc", "stock_count_file": "kiem_ke", "stock_ledger_file": "so_chi_tiet",
        "customers_file": "khach_hang", "suppliers_file": "nha_cung_cap", "products_file": "hang_hoa", "invoices_file": "hoa_don_no"}
_CHU = ("company_name", "report_date", "documents_until", "codes_to_count")
_TepExcel = Annotated[Optional[UploadFile], File()]


def _chu(x_user_id: Optional[str], x_store_id: Optional[str]) -> Chu:
    nguoi, cua_hang = (x_user_id or "").strip(), (x_store_id or "").strip()
    if not nguoi or not cua_hang:
        raise HTTPException(status_code=400, detail="Thiếu X-User-Id hoặc X-Store-Id: không biết báo cáo này của ai nên không giữ được kết quả.")
    kiem_quyen_tenant(cua_hang)
    return hmac_auth.key_id_xac_thuc.get(), nguoi, cua_hang


def _nhan(chu: Chu, ten: str, tham_so: dict[str, Any], request: Request) -> dict[str, Any]:
    ma = kho_bao_cao.nhan(chu, ten, tham_so, dem_luot="x-anser-kiem" not in request.headers)
    return {"task_id": ma, "status": "running", "poll_after_s": 3, "expires_after_s": int(kho_bao_cao.giu_s)}


@router.post("", status_code=202)
async def tool_health_report_job(req: HealthReportRequest, request: Request, x_api_token: Optional[str] = Header(None),
                                 x_user_id: Optional[str] = Header(None), x_store_id: Optional[str] = Header(None)):
    """Như `POST /tools/health-report` nhưng trả mã việc ngay."""
    require_api_token(x_api_token)
    return _nhan(_chu(x_user_id, x_store_id), "du_lieu", tham_so_bao_cao(req), request)


@router.post("/files", status_code=202)
async def tool_health_report_job_files(
    request: Request,
    inventory_file: _TepExcel = None,
    previous_inventory_file: _TepExcel = None,
    stock_count_file: _TepExcel = None,
    stock_ledger_file: _TepExcel = None,
    customers_file: _TepExcel = None,
    suppliers_file: _TepExcel = None,
    products_file: _TepExcel = None,
    invoices_file: _TepExcel = None,
    company_name: str = Form("", max_length=200),
    report_date: Optional[date] = Form(None),
    documents_until: Optional[date] = Form(None, description="Ngày cuối mà kế toán xác nhận đã nhập hết chứng từ"),
    codes_to_count: str = Form("", max_length=2000, description="Mã người dùng muốn đếm, cách nhau bằng dấu phẩy"),
    x_api_token: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None),
    x_store_id: Optional[str] = Header(None),
):
    """
    Lập báo cáo thẳng từ tệp Excel. Mọi tệp đều tuỳ chọn nhưng phải có ít nhất một; tổng các tệp chịu trần thân request chung.
    Tệp nào không dùng được thì nằm ở `tep_khong_dung` của kết quả, theo đúng tên phần đã gửi, và báo cáo vẫn ra từ các tệp còn lại.
    """
    require_api_token(x_api_token)
    gui = (await request.form()).multi_items()
    tep = {k: await _doc_file(request, v) for k, v in gui if isinstance(v, TepGui)}          # kiểm cỡ trước mọi phép kiểm khác
    chu = _chu(x_user_id, x_store_id)
    phan = [k for k, _ in gui]
    # Gõ sai tên phần mà bỏ im thì báo cáo ra thiếu và trông vẫn hợp lệ, cùng lý do với `_ToolIn`.
    if la := sorted({k for k in phan if k not in _TEP and k not in _CHU or phan.count(k) > 1}):
        raise HTTPException(status_code=422, detail=f"Phần gửi lên không hợp lệ hoặc bị lặp: {', '.join(la)[:200]}. Các tệp nhận được: {', '.join(_TEP)}.")
    if not tep:
        raise HTTPException(status_code=422, detail="Chưa có tệp nào.")
    return _nhan(chu, "tep", {"tep": {_TEP[k]: v for k, v in tep.items()}, "ngay": report_date or hom_nay_vn(), "ten_cong_ty": company_name, "chung_tu_den": documents_until,
                              "ma_chon": [m.strip() for m in codes_to_count.split(",") if m.strip()], "ten_phan": {v: k for k, v in _TEP.items()}}, request)


@router.get("/{task_id}")
async def get_health_report_job(task_id: str, x_api_token: Optional[str] = Header(None), x_user_id: Optional[str] = Header(None), x_store_id: Optional[str] = Header(None)):
    require_api_token(x_api_token)
    v = kho_bao_cao.xem(_chu(x_user_id, x_store_id), task_id)
    if v is None:
        raise HTTPException(status_code=404, detail="Task not found")
    dau = {"Cache-Control": "no-store"}
    if v.trang_thai == "completed":
        # Ghép byte thay vì đọc rồi dựng lại JSON vài MB ngay trên event loop.
        return Response(b'{"status":"completed","result":' + v.than + b"}", media_type="application/json", headers=dau)
    return JSONResponse({"status": v.trang_thai} | ({"error": v.loi, "error_status": v.ma_loi} if v.trang_thai == "failed" else {}), headers=dau)
