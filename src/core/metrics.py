"""
src/core/metrics.py — nhật ký ai_metrics_log: đo chất lượng từng lượt Brain.

VÌ SAO CẦN (bug #6 ARCHITECTURE §11.5: "không đo được cải tiến nào có tác dụng")
--------------------------------------------------------------------------------
Mọi thay đổi cho tới nay — đổi router, bật guided decoding, fine-tune v3 — đều
được đánh giá bằng cảm nhận. Không có số thì không biết bản mới tốt hơn hay chỉ
khác đi. File này ghi lại mỗi lượt: nhánh nào, mất bao lâu, có phải hỏi lại
không, có sinh được workflow hợp lệ không.

NGUỒN DATA FINE-TUNE VÒNG SAU
-----------------------------
Log này còn là nguồn dữ liệu thật quý nhất: câu hỏi CỦA KHÁCH THẬT kèm kết quả.
Vòng fine-tune sau lấy từ đây thay vì tiếp tục sinh giả lập.

BẢO MẬT (P2 + R2b)
------------------
- Nội dung tin nhắn chỉ ghi khi bật `AI_METRICS_LOG_CONTENT=1` (mặc định TẮT).
  Mặc định chỉ ghi metadata: độ dài, nhánh, thời gian, cờ thành công.
- Không bao giờ ghi khối `internal` của báo giá (biên lợi nhuận).
- Ghi lỗi KHÔNG BAO GIỜ làm hỏng request — mọi ngoại lệ bị nuốt có log.
"""

from __future__ import annotations

import json
import logging
import os
import re
import statistics
import threading
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from src.core import nguong_p95
from src.core.utils import loai_loi

logger = logging.getLogger("projecta.metrics")

# Bật ghi nội dung tin nhắn (mặc định TẮT — nội dung là dữ liệu khách, P2).
LOG_CONTENT = os.getenv("AI_METRICS_LOG_CONTENT", "0") == "1"
# Đường ghi mặc định: file JSONL cạnh dữ liệu. Đặt rỗng để tắt hẳn.
METRICS_PATH = os.getenv(
    "AI_METRICS_PATH",
    str(Path(__file__).resolve().parents[2] / "src" / "data" / "ai_metrics_log.jsonl"),
)

_write_lock = threading.Lock()

# Cửa sổ p95 cho /health (#9): (latency_ms, ms/token hoặc None) của các lượt gần
# nhất, TRONG BỘ NHỚ. Không đọc lại file JSONL: file đó tắt được
# (`AI_METRICS_PATH=`), không phải volume, và đọc file trên mỗi /health là I/O
# thừa. Hệ quả chấp nhận: khởi động lại thì cửa sổ rỗng -> "không đủ dữ liệu"
# tới khi đủ mẫu, không báo đạt khống. `P95_CUA_SO` hỏng thì lỗi ngay lúc import.
_chan_theo_ly_do: dict[str, int] = {}
_tong_luot = [0]
_cua_so_lock = threading.Lock()
_cua_so: deque[tuple[int, Optional[float]]] = deque(maxlen=nguong_p95.doc_cua_so()[0])

# Trường KHÔNG BAO GIỜ được ghi, kể cả khi LOG_CONTENT=1 (P2: bí mật kinh doanh)
_FORBIDDEN_KEYS = {"internal", "margin", "base_margin_pct", "carrier_cost",
                   "min_margin_amount", "pricing_rule"}

_SECRET_RE = re.compile(
    r"(postgres(?:ql)?://\S+|npg_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})"
)


def _redact(value: Any) -> Any:
    """Bỏ trường cấm và che secret trước khi ghi."""
    if isinstance(value, dict):
        return {
            k: ("[ĐÃ ẨN]" if k in _FORBIDDEN_KEYS else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, str):
        return _SECRET_RE.sub("[SECRET]", value)
    return value


# Tập nhãn HỢP LỆ của các trường nhãn trong nhật ký. `offline_training/bao_cao_metrics.py` chỉ in nhãn thuộc các tập này, còn lại gộp "(khác)": một nhãn ngắn trông vô hại như
# "SyntheticClient42" hay "synthetic buyer" vẫn có thể là tên khách (R2), nên khuôn chữ không đủ, phải đúng giá trị do MÃ đặt. Các tập này chép từ nơi SINH nhãn (router, tool,
# chốt chặn), và `tests/contracts/test_nhan_metrics_khop_noi_ghi.py` khoá chúng với đúng những nơi đó: thêm nhánh hay tool mới mà quên ở đây thì test đỏ, thay vì nhãn mới bị gộp im lặng.
NHANH_HOP_LE = frozenset({"DATA_INTERNAL", "EXPLAIN", "GENERAL", "LOGISTICS", "REPORT", "RETRIEVAL", "TECHNICAL"})
CACH_DINH_TUYEN_HOP_LE = frozenset({"below_threshold", "embedding", "empty", "keyword", "keyword_only_degraded", "noi_bo", "narrow_margin"})
TEN_TOOL_HOP_LE = frozenset({"carrier_selection", "forecast_reorder", "inventory_audit", "partner_audit", "quote", "report", "vat", "vat_catalog_audit"})
# Phần đứng trước dấu ":" của `blocked_reason` ("bịa số: ...", "suy biến: chữ Hán").
LY_DO_CHAN_HOP_LE = frozenset({"bịa số", "lộ nội bộ", "ngược dấu", "rỗng", "tự suy ra tỷ lệ", "suy biến"})


@dataclass
class TurnMetric:
    """Một lượt Brain xử lý. Đặt tên trường khớp cột bảng `ai_metrics_log`."""
    request_id: str
    route: str
    ok: bool
    latency_ms: int
    user_id: Optional[int] = None
    store_id: Optional[int] = None
    router_score: Optional[float] = None
    router_margin: Optional[float] = None
    router_method: Optional[str] = None
    # Thời gian PHÂN LOẠI câu hỏi (ms) và nó chạy ở đâu: "ngay" (từ khoá, ngay trên loop), "kho" (xếp hàng
    # sau việc của kho, vì dùng chung embedder), "ngoai_loop" (embedder riêng). Từ PR #116 câu cần embedding
    # phải chờ worker của kho; đo thật trên GPU (17/11, #85) thấy khi kho bận chờ 1 đến 4,6 giây. Chưa có lưu
    # lượng thật nên chưa biết điều đó có xảy ra ngoài đời không: hai trường này để có số đo mà quyết.
    router_ms: Optional[int] = None
    router_cach: Optional[str] = None
    message_chars: int = 0
    answer_chars: int = 0
    history_turns: int = 0
    # Cờ theo nhánh — cái nào không áp dụng thì để None
    asked_back: Optional[bool] = None        # có phải hỏi lại người dùng không
    workflow_valid: Optional[bool] = None    # TECHNICAL: sinh được JSON hợp lệ
    workflow_retried: Optional[bool] = None  # TECHNICAL: có phải retry không
    tool_calls: Optional[int] = None         # vòng agentic: số tool đã gọi
    tool_plan: Optional[str] = None          # vòng agentic: kế hoạch tool tất định
    # RETRIEVAL: kho tài liệu không có gì -> có được tra web thay không. Đếm được
    # cái này mới biết bao nhiêu câu hỏi nội bộ đang bị bỏ trống vì thiếu tài liệu.
    web_fallback: Optional[bool] = None
    # Chốt chặn neo số liệu đã chặn câu trả lời vì lý do gì ("bịa số" /
    # "lộ nội bộ"). Đếm được cái này mới biết model bịa bao nhiêu LÚC CHẠY THẬT
    # — trước đây chỉ biết con số lúc benchmark, trên tập eval 27 câu.
    blocked_reason: Optional[str] = None
    # Số token model sinh ra trong CẢ lượt, lấy từ `usage.completion_tokens` của
    # vLLM (#16) — đầu vào của ngưỡng `P95_MS_MOI_TOKEN` (#9). None = KHÔNG BIẾT
    # (mock, server không trả `usage`); không bao giờ 0, không bao giờ đoán từ
    # `answer_chars` (tỷ lệ ký tự/token của tiếng Việt không cố định).
    completion_tokens: Optional[int] = None
    # Thời gian của riêng các lời gọi model trong lượt. ms/token phải chia trên
    # số này: `latency_ms` gồm cả tool, RAG, n8n — chia trên nó là sai.
    model_ms: Optional[int] = None
    model_calls: Optional[int] = None        # số lần gọi model trong lượt
    error: Optional[str] = None
    extra: dict = field(default_factory=dict)
    ts: str = ""

    def __post_init__(self):
        if not self.ts:
            self.ts = datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(metric: TurnMetric) -> None:
    """
    Ghi một lượt. KHÔNG BAO GIỜ raise — đo đạc hỏng không được làm hỏng
    nghiệp vụ.
    """
    # Cửa sổ p95 cập nhật TRƯỚC khi xét METRICS_PATH: tắt ghi file không được
    # làm /health mất số đo.
    try:
        _ghi_cua_so(metric)
    except Exception:
        logger.warning("Không cập nhật được cửa sổ p95: %s", loai_loi())
    if not METRICS_PATH:
        return
    try:
        row = asdict(metric)
        row["extra"] = _redact(row.get("extra") or {})
        if not LOG_CONTENT:
            row.pop("message", None)
        path = Path(METRICS_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, default=str)
        with _write_lock:            # nhiều worker cùng ghi một file
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        logger.warning("Không ghi được ai_metrics_log: %s", loai_loi())


# Route chạy ở task khác với middleware nên ContextVar.set() trong route không về tới middleware;
# middleware đặt sẵn một dict, route chỉ ghi vào chính dict đó.
_o_dem: ContextVar[Optional[dict[str, int]]] = ContextVar("o_dem", default=None)


def mo_o_dem() -> dict[str, int]:
    o: dict[str, int] = {}
    _o_dem.set(o)
    return o


def muc_dem(so: int, thieu: bool = False) -> dict[str, int]:
    """
    Các trường đếm của một lượt soát. `thieu` = có phép kiểm không chạy được: khi đó 0 là "chưa biết" nên bỏ số đi,
    còn số dương chỉ là cận dưới và đi kèm cờ.
    """
    muc = {"soat_thieu": 1} if thieu else {}
    if so or not thieu:
        muc["so_phat_hien"] = so
    return muc


def dem_phat_hien(so: int, thieu: bool = False) -> None:
    """Công cụ soát báo kết quả đếm của lượt này."""
    o = _o_dem.get()
    if o is not None:
        o.update(muc_dem(so, thieu))


def ghi_su_dung(duong_dan: str, ma_trang_thai: int, dem: Optional[dict[str, int]] = None) -> None:
    """
    Một lượt gọi công cụ `/tools/*`: chỉ giờ, đường dẫn của route, mã trạng thái và số phát hiện (nếu là công cụ soát).
    Tệp RIÊNG: trộn vào nhật ký lượt chat thì p95 của /health bị kéo xuống bởi những lượt không gọi mô hình. Không bao giờ raise.
    """
    if not METRICS_PATH:
        return
    try:
        tep = Path(METRICS_PATH).with_name("su_dung_cong_cu.jsonl")
        tep.parent.mkdir(parents=True, exist_ok=True)
        dong = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "duong_dan": duong_dan, "ma": ma_trang_thai, **(dem or {})})
        with _write_lock, open(tep, "a", encoding="utf-8") as f:
            f.write(dong + "\n")
    except Exception:
        logger.warning("Không ghi được nhật ký dùng công cụ: %s", loai_loi())


def _ms_moi_token(metric: TurnMetric) -> Optional[float]:
    """model_ms / completion_tokens — chỉ khi BIẾT cả hai. Không biết số token
    (mock, server không trả `usage`) thì None: bỏ khỏi mẫu, không đoán, không
    chia trên `latency_ms` (gồm cả tool, RAG, n8n)."""
    tok, ms = metric.completion_tokens, metric.model_ms
    if tok is None or ms is None or tok <= 0 or ms < 0:
        return None
    return ms / tok


def _ghi_cua_so(metric: TurnMetric) -> None:
    with _cua_so_lock:
        _cua_so.append((int(metric.latency_ms), _ms_moi_token(metric)))
        _tong_luot[0] += 1
        if metric.blocked_reason:
            # Lý do ngắn (trước dấu ":"): giữ số nhóm nhỏ, không chứa nội dung câu trả lời.
            nhom = metric.blocked_reason.split(":")[0].strip()[:60] or "khong_ro"
            _chan_theo_ly_do[nhom] = _chan_theo_ly_do.get(nhom, 0) + 1


def thong_ke_chan() -> dict[str, Any]:
    """Bộ đếm chốt chặn câu trả lời từ lúc tiến trình khởi động (A13, #198): bao nhiêu lượt, bao nhiêu bị chặn, theo lý do. Cho /health."""
    with _cua_so_lock:
        chan = dict(_chan_theo_ly_do)
        tong = _tong_luot[0]
    return {"turns": tong, "blocked": sum(chan.values()), "by_reason": chan}


def p95_gan_day() -> dict[str, Any]:
    """Kết luận p95 trên cửa sổ hiện tại cho /health — xem `nguong_p95.ket_luan`."""
    with _cua_so_lock:
        mau = list(_cua_so)
    return nguong_p95.ket_luan(
        ms_moi_token=[t for _, t in mau if t is not None],
        tong_ms=[float(lat) for lat, _ in mau],
        so_luot=len(mau),
    )


def dat_lai_cua_so_p95() -> None:
    """Xoá cửa sổ (và bộ đếm chốt chặn) rồi đọc lại `P95_CUA_SO` từ env. Cho test và cho lúc đổi cấu hình."""
    global _cua_so
    with _cua_so_lock:
        _cua_so = deque(maxlen=nguong_p95.doc_cua_so()[0])
        _chan_theo_ly_do.clear()
        _tong_luot[0] = 0


class Timer:
    """
    Đo độ trễ một lượt:

        with Timer() as t:
            ...
        record(TurnMetric(..., latency_ms=t.ms))
    """

    def __enter__(self):
        self._t0 = time.perf_counter()
        self.ms = 0
        return self

    def __exit__(self, *exc_info):
        self.ms = int((time.perf_counter() - self._t0) * 1000)
        return False


def _tom_tat_router_ms(rows: list[dict]) -> Optional[dict[str, dict[str, Any]]]:
    """
    p50/p95/max của thời gian phân loại, gom theo nơi chạy (`router_cach`). Dòng nào thiếu `router_ms` thì
    BỎ, không coi là 0: lượt cũ trước khi có trường này không được kéo số xuống. Không dòng nào có thì None.
    """
    nhom: dict[str, list[float]] = {}
    for r in rows:
        ms = r.get("router_ms")
        if isinstance(ms, (int, float)) and ms >= 0:
            nhom.setdefault(str(r.get("router_cach") or "?"), []).append(float(ms))
    if not nhom:
        return None
    return {
        cach: {"n": len(v), "p50": statistics.median(v), "p95": nguong_p95.p95(v), "max": max(v)}
        for cach, v in sorted(nhom.items())
    }


def summarize(path: str | None = None, limit: int = 5000) -> dict[str, Any]:
    """
    Thống kê nhanh để so sánh trước/sau một thay đổi.

    Dùng cho câu hỏi "bản mới có tốt hơn không" — thay vì cảm nhận.
    """
    from collections import Counter

    target = Path(path or METRICS_PATH)
    if not target.exists():
        return {"count": 0, "note": "chưa có dữ liệu đo"}

    rows = []
    dong_hong = 0
    for line in target.read_text(encoding="utf-8").splitlines()[-limit:]:
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                dong_hong += 1
    if dong_hong:
        # Bỏ qua dòng hỏng rồi tính p50/p95 trên phần còn lại mà không nói gì là
        # đưa ra một thống kê trông đầy đủ trên dữ liệu thiếu — và dòng hỏng hay là
        # dấu hiệu hai tiến trình ghi đè lên nhau.
        logger.warning(
            "%d dòng không đọc được trong %s — bỏ qua khi thống kê", dong_hong, target
        )
    if not rows:
        return {"count": 0, "note": "chưa có dữ liệu đo", "dong_hong": dong_hong}

    lat = sorted(r.get("latency_ms", 0) for r in rows)
    by_route = Counter(r.get("route", "?") for r in rows)
    n_ok = sum(1 for r in rows if r.get("ok"))
    asked = [r for r in rows if r.get("asked_back") is not None]
    wf = [r for r in rows if r.get("workflow_valid") is not None]

    return {
        "count": len(rows),
        "dong_hong": dong_hong,          # dòng không đọc được, đã bỏ qua (0 = đủ)
        "ok_rate": round(n_ok / len(rows), 4),
        "latency_ms": {
            "p50": lat[len(lat) // 2],
            "p95": lat[int(len(lat) * 0.95)],
            "max": lat[-1],
        },
        "by_route": dict(by_route),
        # Thời gian phân loại theo nơi chạy. None = chưa lượt nào có số đo (không phải 0).
        "router_ms": _tom_tat_router_ms(rows),
        "ask_back_rate": (
            round(sum(1 for r in asked if r["asked_back"]) / len(asked), 4)
            if asked else None
        ),
        "workflow_valid_rate": (
            round(sum(1 for r in wf if r["workflow_valid"]) / len(wf), 4)
            if wf else None
        ),
    }


__all__ = ["TurnMetric", "Timer", "record", "summarize", "p95_gan_day", "dat_lai_cua_so_p95",
           "LOG_CONTENT", "METRICS_PATH"]
