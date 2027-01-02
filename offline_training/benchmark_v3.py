"""
benchmark_v3.py — BƯỚC 8 pipeline v3: cổng chặn chất lượng (thay benchmark cũ).

benchmark_integration.py cũ đo hợp đồng đã bỏ ("action": "query_db"...) và cần
server + ngrok. Bản này mặc định chạy vLLM offline NGAY TRONG Colab, đo đúng
3 việc model làm trong kiến trúc mới:

  1. extraction — eval_extraction.jsonl (nhãn tất định từ reverse-generation):
     độ chính xác từng trường + kỷ luật null (đoán bừa trường thiếu = lỗi nặng)
  2. n8n       — eval_n8n.jsonl (5 template thật giữ lại):
     tỷ lệ workflow sinh ra qua validate_workflow()
  3. narration — eval_narration.jsonl:
     không bịa số (mọi số >=4 chữ số phải có trong context) + không lộ biên

DÙNG ĐỂ:
  - đo BASELINE model gốc trước khi tốn tiền distill:
      python offline_training/benchmark_v3.py --model Qwen/Qwen3-8B --no-gate
  - làm cổng chặn sau fine-tune (dưới ngưỡng là exit 1):
      python offline_training/benchmark_v3.py --model <AWQ_DIR>
  - so với một model sau endpoint (xem `providers.py` và README mục
    "`--model` nhận ba dạng"):
      --model 'openai:http://127.0.0.1:8001/v1#anser-v3'
      --model anthropic:claude-opus-5      # R2: chỉ trên bộ hoàn toàn hư cấu

Ngưỡng chỉnh qua env: EXTRACT_FIELD_MIN, EXTRACT_READY_MIN, N8N_VALID_MIN, NARR_MIN
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# TẮT TENSORFLOW — PHẢI đặt trước mọi import chạm tới transformers
# ---------------------------------------------------------------------------
# Cài vLLM kéo protobuf xuống 4.25.9 (cả cây phụ thuộc của nó cần bản đó), trong
# khi TensorFlow 2.20 có sẵn của Colab đòi >= 5.28. `transformers` thấy TF tồn
# tại là import ở mức module, và chuỗi gãy ngay:
#
#     import vllm -> vllm.config -> transformers.image_processing_auto
#       -> transformers/image_transforms.py:47   import tensorflow as tf
#         -> ImportError: cannot import name 'runtime_version' from 'google.protobuf'
#
# Ta KHÔNG dùng TensorFlow một dòng nào. `USE_TORCH=1` khiến transformers bỏ qua
# nó hẳn (nó tự ghi log "Disabling Tensorflow because USE_TORCH is set").
#
# VÌ SAO ĐẶT Ở ĐÂY chứ không chỉ trong notebook (03/08/2026): notebook phải
# import tay vào Colab, còn file này thì cell 1.2 `git clone` tự kéo về. Bản vá
# đầu tiên chỉ nằm trong notebook, nên nó không bao giờ tới được máy người dùng
# — họ chạy lại và gặp đúng lỗi cũ, không có gì cho thấy vì sao.
#
# `setdefault` chứ không gán đè: ai cố tình đặt USE_TF=1 thì tôn trọng.
os.environ.setdefault("USE_TORCH", "1")
os.environ.setdefault("USE_TF", "0")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from offline_training.dgen_common import (
    GENERATED_DIR,
    customer_leak,
    load_jsonl,
    narration_numbers_ok,
    strip_diacritics,
)
from offline_training.make_n8n_pairs import _stage_catalog_dir
from offline_training.providers import NhaCungCap, dung_provider

REQUIRED_FIELDS = ("origin", "destination", "vehicle_type")


# ---------------------------------------------------------------------------
# Chấm điểm (thuần, test được không cần GPU)
# ---------------------------------------------------------------------------

def _ma_dong(rows: list[dict]) -> list[str]:
    """
    Mã định danh từng câu, để `compare_runs` ghép hai lần chạy THEO ID chứ không
    theo vị trí — ghép theo vị trí là sai ngay khi một lần chạy dùng
    `--max-samples`, và sai kiểu im lặng.

    Không phải bộ eval nào cũng có `_id` (một số bộ cũ thì không), nên lùi về
    số thứ tự. Khi đó việc ghép quay lại theo vị trí — vẫn dùng được, nhưng
    chỉ đúng nếu hai lần chạy dùng cùng một bộ câu hỏi nguyên vẹn.
    """
    return [str(r.get("_id") or f"#{i}") for i, r in enumerate(rows)]


def _norm(value) -> str | None:
    if value in (None, ""):
        return None
    return strip_diacritics(str(value)).lower().strip()


def parse_outputs(outputs: list[str], nhan: str) -> tuple[list[dict], dict]:
    """
    Đọc JSON model sinh ra, ĐẾM RIÊNG số lần không đọc được.

    Trước đây mỗi chỗ chấm điểm tự làm `try: json.loads / except: {}`, nên đầu ra
    HỎNG và đầu ra SAI GIÁ TRỊ trông y hệt nhau trong báo cáo: cả hai đều ra dict
    rỗng rồi thành `miss` ở mọi trường. Số cuối cùng vì thế không phân biệt được
    "model kém" với "khung đo hỏng" — mà đó là ranh giới giữa việc đi train thêm
    và việc đi sửa code (04/08/2026).

    Trả về (danh sách dict, thống kê) — thống kê có mẫu đầu ra thô để nhìn tận mắt.
    """
    parsed: list[dict] = []
    fail = 0
    mau: list[str] = []
    for raw in outputs:
        try:
            obj = json.loads(raw)
        except Exception:
            obj = None
        if isinstance(obj, dict):
            parsed.append(obj)
        else:
            parsed.append({})
            fail += 1
            if len(mau) < 2:
                mau.append((raw or "")[:300])
    return parsed, {"nhan": nhan, "n": len(outputs), "parse_fail": fail, "mau": mau}


def in_thong_ke_parse(tk: dict) -> None:
    """In cảnh báo khi có đầu ra không đọc được. Im lặng khi mọi thứ ổn."""
    if not tk["parse_fail"]:
        return
    ty_le = tk["parse_fail"] / max(tk["n"], 1) * 100
    print(f"  ⚠ {tk['parse_fail']}/{tk['n']} ({ty_le:.0f}%) đầu ra KHÔNG đọc được thành JSON.")
    if ty_le >= 50:
        print("    Tỷ lệ này nghĩa là KHUNG ĐO đang hỏng, không phải model kém —")
        print("    mọi trường sẽ bị tính là 'miss' và điểm gần như bằng 0.")
    for i, m in enumerate(tk["mau"], 1):
        print(f"    mẫu {i}: {m!r}")



def score_extraction(rows: list[dict], outputs: list[str]) -> dict:
    """
    rows: eval_extraction.jsonl. outputs: JSON model sinh (cùng thứ tự).
    Đếm theo trường: correct / wrong / miss (có mà nói null) /
    false_fill (null mà đoán bừa — lỗi tệ nhất: phá nhánh hỏi-lại).

    Tách riêng điểm câu MỘT LƯỢT và câu NỐI TIẾP: câu nối tiếp đo đúng khả năng
    kế thừa ngữ cảnh — điểm thấp ở đây nghĩa là hội thoại nhiều lượt chưa dùng
    được, dù điểm chung có đẹp.
    """
    from src.core.schemas import QuoteExtraction

    fields = list(QuoteExtraction.model_fields)
    counts: dict[str, Counter] = {f: Counter() for f in fields}
    n_ready = 0
    by_kind: dict[str, list[bool]] = {"single": [], "followup": []}

    # Kết quả TỪNG CÂU — thứ cho phép so baseline với bản tinh chỉnh theo cặp.
    # Điểm trung bình giấu hoàn toàn chuyện "bản mới sửa 8 câu nhưng làm hỏng 3".
    per_row: list[bool] = []

    preds, tk_parse = parse_outputs(outputs, "extraction")
    for row, pred in zip(rows, preds):
        gt = row["ground_truth"]
        ready = True
        for field in fields:
            gt_v, pred_v = _norm(gt.get(field)), _norm(pred.get(field))
            if gt_v == pred_v:
                counts[field]["correct"] += 1
            elif gt_v is None:
                counts[field]["false_fill"] += 1
            elif pred_v is None:
                counts[field]["miss"] += 1
            else:
                counts[field]["wrong"] += 1
            if field in REQUIRED_FIELDS and gt_v != pred_v:
                ready = False
        n_ready += ready
        per_row.append(ready)
        by_kind.setdefault(row.get("kind", "single"), []).append(ready)

    n = max(len(rows), 1)
    per_field = {f: counts[f]["correct"] / n for f in fields}
    return {
        "n": len(rows),
        "n_ready": n_ready,
        "per_row": per_row,
        "row_ids": _ma_dong(rows),
        "per_field": per_field,
        "field_avg": sum(per_field.values()) / len(fields),
        "ready_rate": n_ready / n,
        "ready_by_kind": {
            kind: round(sum(v) / len(v), 4) for kind, v in by_kind.items() if v
        },
        "counts": {f: dict(c) for f, c in counts.items()},
        "parse": tk_parse,
    }


def score_n8n(rows: list[dict], outputs: list[str],
              finishes: list[str] | None = None, sua_noop: bool = True) -> dict:
    """
    Tỷ lệ workflow model sinh ra qua được `validate_workflow()`.

    VÌ SAO TÁCH THÀNH HÀM (15/08/2026). Trước đây khối này nằm thẳng trong
    `main()`: nó đếm `n_valid` tại chỗ rồi ghi `ket_qua_chay["n8n"] = result`
    — mà `result` KHÔNG hề được gán ở đây. Biến đó còn sót từ khối extraction
    ngay trên, nên mục "n8n" trong file JSON thực chất là bản sao y của
    extraction: n=98, `row_ids` bắt đầu bằng `EX0228`, `per_field` toàn
    origin/destination.

    Báo cáo `.txt` vẫn in đúng (20/34 và 22/34) vì nó in từ biến cục bộ, nên
    không có gì cho thấy file JSON sai. `compare_runs` thì so extraction hai
    lần rồi gọi kết quả đó là n8n. Cả một nhánh mất dữ liệu so cặp mà không
    một dòng lỗi nào.

    Hàm thuần thì không dựng nổi cái bẫy đó: muốn có `per_row` thì phải trả về,
    và trả về thì gọi ở đâu cũng nhận đúng thứ mình tính.

    Cắt cụt đếm RIÊNG, không tính là một loại "workflow sai": nó sửa bằng nới
    trần token, còn workflow sai cấu trúc thì sửa bằng dữ liệu huấn luyện.

    `sua_noop=True` (MẶC ĐỊNH từ 20/11/2026, chủ dự án đồng ý): chấm SAU bước sửa liên kết `noOp` không tồn tại, đúng như `/chat` làm
    trước khi kiểm (`workflow_schema.sua_lien_ket_noop`; phép đo và lúc chạy là MỘT). Số câu được sửa nằm ở `n_sua_noop`/`sua_noop`.
    Bảng cũ (v3, v4, v5 chấm trước ngày đó) KHÔNG sửa: muốn so công bằng thì chấm lại đầu ra thô bằng `cham_lai_n8n.py`, hoặc chạy
    với `--khong-sua-noop` để tái tạo cách chấm cũ.

    Từ 02/01/2027 (#415) bước sửa gồm cả `sua_lich_ngay`, và `validate_workflow` chặn thêm lịch chạy sai giờ và nội dung không ai tạo:
    điểm đo từ ngày đó KHÔNG so thẳng được với bảng cũ, phải chấm lại đầu ra thô bằng `cham_lai_n8n.py`. Điểm này vẫn chưa nói workflow
    có đúng ngưỡng và giờ người dùng nêu hay không; phần đó đo ở T1, T3 của `benchmark_integration.py`.
    """
    from src.core.workflow_schema import sua_lich_ngay, sua_lien_ket_noop, validate_workflow

    finishes = finishes or [""] * len(outputs)
    per_row: list[bool] = []
    failures: list[tuple[str, str]] = []
    n_cut = 0
    da_sua: list[str] = []

    for row, raw, finish in zip(rows, outputs, finishes):
        if finish == "length":
            n_cut += 1
        try:
            obj = json.loads(raw)
            if sua_noop:
                obj, bo = sua_lien_ket_noop(obj)
                obj, lich = sua_lich_ngay(obj)
                if bo or lich:
                    da_sua.append(str(row.get("_id", "?")))
            ok, why = validate_workflow(obj)
        except Exception as exc:
            ok, why = False, f"JSON lỗi: {exc}"
        per_row.append(bool(ok))
        if not ok:
            failures.append((str(row.get("_id", "?")), why))

    n_valid = sum(per_row)
    n = max(len(rows), 1)
    return {
        "n": len(rows),
        "n_valid": n_valid,
        "per_row": per_row,
        "row_ids": _ma_dong(rows),
        "valid_rate": n_valid / n,
        "n_cat_cut": n_cut,
        "failures": failures,
        "n_sua_noop": len(da_sua),
        "sua_noop": da_sua,
    }


def chat_thu_lai_n8n(system: str, row: dict, why: str) -> list[dict]:
    """
    Cuộc chat của lần thử lại cho MỘT câu n8n hỏng, dựng bằng đúng hai hàm `/chat` dùng
    (`coder.soan_yeu_cau` + `coder.loi_lan_truoc`) — không viết lại chữ nào ở đây (R4).
    """
    from src.agents.coder import loi_lan_truoc, soan_yeu_cau

    return [
        {"role": "system", "content": system},
        {"role": "user",
         "content": soan_yeu_cau(row["task"], row["plan"], loi_lan_truoc(why))},
    ]


def thu_lai_n8n(nha: Any, rows: list[dict], ket_qua: dict, system: str,
                json_schema: dict, max_tokens: int, temperature: float = 0.0, sua_noop: bool = True) -> dict:
    """
    n8n "sau một lần thử lại": đúng cái `/chat` làm khi workflow trượt `validate_workflow` (chat.py:
    thử lại ĐÚNG 1 lần, kèm lý do lỗi cụ thể), nên gần số khách nhận hơn con số một lần của `score_n8n`.

    VÌ SAO CÓ (#91, 17/11/2026). `anser-v4` trượt n8n 14/34 ở lần thử đầu; 8 trong số đó chỉ là một nhánh
    nối tới node không tồn tại, mà `validate_workflow` nói đúng tên node đó trong lỗi. Production được thử
    lại với lời nhắn ấy, bộ đo thì không, nên chưa ai biết 8 ca đó có sống sót hay không. Hàm này đo đúng chỗ
    đó. Nó KHÔNG thay cổng của `score_n8n` (cổng vẫn theo lần thử đầu, như mọi bảng trước đây).

    Khác production một chỗ, nói thẳng: nhiệt độ mặc định 0,0 như phần còn lại của bộ đo (production
    dùng 0,1), để hai lần đo giống nhau chạy lại ra cùng một số.

    Chỉ sinh lại những câu hỏng; câu đã đạt giữ nguyên, nên tốn thêm GPU tỷ lệ với số câu hỏng.
    """
    ly_do = {str(i): why for i, why in ket_qua.get("failures", ())}
    hong = [k for k, ok in enumerate(ket_qua["per_row"]) if not ok]
    per_row = list(ket_qua["per_row"])
    if not hong:
        return {"n_thu_lai": 0, "n_sua_duoc": 0, "n_valid": sum(per_row), "n": len(per_row),
                "valid_rate": sum(per_row) / max(len(per_row), 1), "per_row": per_row,
                "n_cat_cut": 0, "ma": [], "outputs": [], "finishes": [], "failures": []}

    chats = [chat_thu_lai_n8n(system, rows[k], ly_do.get(str(rows[k].get("_id", "?")), ""))
             for k in hong]
    outs, fins = nha.sinh(chats, json_schema, max_tokens, temperature)
    sau = score_n8n([rows[k] for k in hong], outs, fins, sua_noop=sua_noop)
    for j, k in enumerate(hong):
        per_row[k] = sau["per_row"][j]
    return {
        "n_thu_lai": len(hong),
        "n_sua_duoc": sum(sau["per_row"]),
        "n_valid": sum(per_row),
        "n": len(per_row),
        "valid_rate": sum(per_row) / max(len(per_row), 1),
        "per_row": per_row,
        "n_cat_cut": sau["n_cat_cut"],
        # Dưới đây chỉ để in và để `--tho`; không đưa vào file JSON so cặp (xem `ghi_json`).
        "ma": [str(rows[k].get("_id", "?")) for k in hong],
        "outputs": outs,
        "finishes": fins,
        "failures": sau["failures"],
    }


def tran_token(env: str, mac_dinh: int) -> int:
    """
    Trần token cho một nhánh đo — mặc định LẤY TỪ CHÍNH MÃ PRODUCTION.

    Trước 15/08/2026 mỗi bên viết số của mình: benchmark 1024/2048, production
    700/1200/1600. Không ai sai một mình, nhưng ghép lại thì bộ đo rộng tay hơn
    thứ đang chạy thật — nên mọi tỷ lệ cắt cụt đo được đều ĐẸP HƠN thực tế, và
    ta có thể ship một model đã "đạt" mà khách vẫn nhận câu đứt giữa chừng.

    Truyền hằng số của production vào `mac_dinh` thì hai bên chỉ còn một nguồn
    (P4): sửa trần ở production là bộ đo đi theo, không cần nhớ sửa hai chỗ.

    Env chỉ để ép tay khi cần đo cận trên ("nếu không vướng trần thì model làm
    được gì") — mà đó là một câu hỏi khác, phải hỏi có ý thức.
    """
    return int(os.getenv(env, "").strip() or mac_dinh)


def _phan_vi(mau: Sequence[float], q: float) -> float:
    """Nearest-rank (ceil(n×q)−1), cùng cách với `src/core/nguong_p95.p95`: n nhỏ thì p95 ≈ max, không tụt."""
    xep = sorted(mau)
    return xep[max(0, min(len(xep) - 1, math.ceil(len(xep) * q) - 1))]


def tom_tat_token(nhat_ky: list[dict[str, Any]]) -> dict[str, Any] | None:
    """
    Gom nhật ký từng lời gọi của MỘT nhánh (`OpenAITuongThich.nhat_ky`, đã cắt theo nhánh) thành con số #176 cần:
    mỗi tác vụ phải có `--max-model-len` tối thiểu bao nhiêu.

    vLLM từ chối (400) lời gọi có `prompt + max_tokens > max_model_len`, kể cả khi model dừng sớm. Nên ngữ cảnh cần là
    `max(prompt + max_tokens)` trên MỌI lời gọi, không phải `max(prompt + token đã sinh)`: thứ hai nhỏ hơn và dựng server
    theo nó thì câu dài nhất bị từ chối. Cả hai đều ghi, để người đọc thấy có nên hạ trần `max_tokens` không.

    Không có lời gọi nào, hay server không trả `usage` cho lời gọi nào (không phải vLLM, hay mọi câu quá giờ), thì trả
    None: không đo được, KHÔNG phải ngữ cảnh 0.
    """
    co_so = [d for d in nhat_ky if d.get("prompt") is not None]
    if not co_so:
        return None
    prompt = [int(d["prompt"]) for d in co_so]
    can = [int(d["prompt"]) + int(d["max_tokens"]) for d in co_so]
    da_dung = [int(d["prompt"]) + int(d.get("sinh") or 0) for d in co_so]
    giay = [float(d["giay"]) for d in nhat_ky if d.get("giay") is not None]
    return {
        "n_goi": len(nhat_ky),
        "n_thieu_usage": len(nhat_ky) - len(co_so),
        "prompt_p50": _phan_vi(prompt, 0.5),
        "prompt_max": max(prompt),
        "max_tokens": max(int(d["max_tokens"]) for d in co_so),
        "da_dung_max": max(da_dung),
        "ctx_can": max(can),
        "giay_p50": round(_phan_vi(giay, 0.5), 2) if giay else None,
        "giay_p95": round(_phan_vi(giay, 0.95), 2) if giay else None,
    }


def in_token(nhan: str, tt: dict[str, Any] | None) -> None:
    if tt is None:
        return
    thieu = f", {tt['n_thieu_usage']} lời gọi thiếu usage" if tt["n_thieu_usage"] else ""
    print(f"  [token {nhan}] prompt p50 {tt['prompt_p50']} · max {tt['prompt_max']} · trần sinh {tt['max_tokens']}"
          f" · đã dùng max {tt['da_dung_max']} · CẦN --max-model-len ≥ {tt['ctx_can']}"
          f" · giây/lời gọi p50 {tt['giay_p50']} p95 {tt['giay_p95']} ({tt['n_goi']} lời gọi{thieu})")


def gop_token_vong(cac_vong: list[dict[str, Any] | None]) -> dict[str, Any] | None:
    """
    Gom `token` của MỘT nhánh qua nhiều vòng tải (notebook #176). Mỗi phần tử là một vòng mà nhánh CÓ lời gọi;
    None = vòng đó có lời gọi nhưng không lời gọi nào có `usage` (mọi câu quá giờ, hay server không trả).
    Vòng nhánh không gọi gì (vd không câu n8n nào cần thử lại) thì KHÔNG đưa vào: đó không phải thiếu số đo.

    Không vòng nào đo được thì trả None. Thiếu một phần (vòng None, hay lời gọi thiếu usage) thì vẫn trả số trên các
    lời gọi có số đo nhưng đánh `can_duoi=True`: ngữ cảnh thật có thể lớn hơn, nên không được kết luận "đủ" từ đó.
    p95 lấy vòng xấu nhất, không trung bình các p95.
    """
    do = [t for t in cac_vong if t]
    if not do:
        return None
    giay = {k: [t[k] for t in do if t.get(k) is not None] for k in ("giay_p50", "giay_p95")}
    n_vong_khong_do = len(cac_vong) - len(do)
    n_thieu_usage = sum(t["n_thieu_usage"] for t in do)
    return {
        "prompt_max": max(t["prompt_max"] for t in do),
        "max_tokens": max(t["max_tokens"] for t in do),
        "da_dung_max": max(t["da_dung_max"] for t in do),
        "ctx_can": max(t["ctx_can"] for t in do),
        "giay_p50": max(giay["giay_p50"]) if giay["giay_p50"] else None,
        "giay_p95": max(giay["giay_p95"]) if giay["giay_p95"] else None,
        "n_goi": sum(t["n_goi"] for t in do),
        "n_thieu_usage": n_thieu_usage,
        "n_vong_khong_do": n_vong_khong_do,
        "can_duoi": bool(n_vong_khong_do or n_thieu_usage),
    }


def ctx_can_server(cac_nhanh: list[dict[str, Any] | None]) -> dict[str, Any]:
    """
    Ngữ cảnh tối thiểu của MỘT server = max `ctx_can` qua các nhánh nó phục vụ (kết quả `gop_token_vong`; None = nhánh
    có chạy mà không đo được). Không nhánh nào đo được thì `ctx_can` là None, KHÔNG phải 0: trước đây `max([...] or
    [0])` cho ra 0 rồi bảng in "đủ" cho một server chưa đo được gì (review #254).
    """
    do = [t for t in cac_nhanh if t]
    return {
        "ctx_can": max(t["ctx_can"] for t in do) if do else None,
        "can_duoi": len(do) < len(cac_nhanh) or any(t["can_duoi"] for t in do),
    }


def ket_luan_ctx(ctx: dict[str, Any], max_model_len: int) -> str:
    """Đủ/thiếu chỉ khi số đo cho phép: cận dưới đã vượt trần thì chắc chắn THIẾU, nhưng cận dưới dưới trần chưa nói được gì."""
    if ctx["ctx_can"] is None:
        return "chưa kết luận: không đo được"
    if ctx["ctx_can"] > max_model_len:
        return "THIẾU"
    if ctx["can_duoi"]:
        return "chưa kết luận: số là cận dưới (thiếu usage ở một số lời gọi)"
    return "đủ"


def kiem_ket_qua(ket_qua: dict[str, dict]) -> None:
    """
    Chốt chặn TRƯỚC khi ghi JSON: mỗi nhánh phải mang dữ liệu CỦA CHÍNH NÓ.

    Sinh ra sau lỗi 15/08/2026 — khối n8n ghi `ket_qua_chay["n8n"] = result`
    trong khi `result` còn sót từ khối extraction. File JSON có đủ bốn mục,
    mỗi mục đúng cấu trúc, không dòng lỗi nào; chỉ có điều mục "n8n" là bản
    sao y của extraction. Phát hiện được là do đọc tay `row_ids` thấy toàn
    `EX0228` trong nhánh n8n.

    Hai bất biến, đều rẻ và đều đủ để chặn đúng lớp lỗi đó:

      1. `per_row` phải dài bằng `row_ids` — lệch nghĩa là hai trường đến từ
         hai lần chấm khác nhau.
      2. Hai nhánh KHÔNG được có cùng danh sách mã câu. Hai bộ eval khác nhau
         không thể trùng mã; trùng thì chỉ có thể là một biến bị gán nhầm.

    Ném thẳng chứ không cảnh báo: file này đi vào `compare_runs` để ra kết luận
    "có nên dùng bản fine-tune không". Ghi ra một file sai rồi in cảnh báo là
    trao cho người đọc một con số họ tưởng đã được kiểm.
    """
    for muc, kq in ket_qua.items():
        pr, ids = kq.get("per_row"), kq.get("row_ids")
        if pr is None or ids is None:
            continue
        if len(pr) != len(ids):
            raise AssertionError(
                f"nhánh {muc!r}: per_row {len(pr)} phần tử nhưng row_ids "
                f"{len(ids)} — hai trường này đến từ hai lần chấm khác nhau"
            )

    da_thay: dict[tuple, str] = {}
    for muc, kq in ket_qua.items():
        ids = kq.get("row_ids")
        if not ids:
            continue
        khoa = tuple(ids)
        if khoa in da_thay:
            raise AssertionError(
                f"nhánh {muc!r} và {da_thay[khoa]!r} có CÙNG danh sách mã câu "
                f"({len(ids)} mã, bắt đầu {ids[0]!r}). Hai bộ eval khác nhau "
                f"không thể trùng mã — gần như chắc chắn một biến bị gán nhầm "
                f"kết quả của nhánh kia."
            )
        da_thay[khoa] = muc


# Dưới ngưỡng này thì con số KHÔNG kết luận được gì, nên không được phép chặn.
#
# 5/5 cho khoảng Wilson khoảng 48%–100%: không phân biệt nổi với 3/5. Chặn hay
# thả trên một con số như vậy đều là tung đồng xu, chỉ khác là nó trông như một
# quyết định có căn cứ. Ngưỡng 20 là mức mà khoảng bắt đầu hẹp đủ để phân biệt
# "khoảng 90%" với "khoảng 70%".
N_TOI_THIEU_CHAN = 20


def chan(gate_fail: list, nhan: str, k: int, n: int, nguong: float,
         them: str = "", yeu: list | None = None) -> None:
    """
    Chấm một cổng chặn và IN KÈM khoảng tin cậy.

    Vì sao không in mỗi tỷ lệ: bộ eval có 27–100 câu. `84.8%` trên n=27 có
    khoảng tin cậy 95% rộng ~27 điểm, nên hai lần chạy lệch nhau 5 điểm gần như
    chắc chắn là nhiễu lấy mẫu chứ không phải model đổi. In con số trần là làm
    ra vẻ chính xác hơn thực tế, và dẫn tới hai quyết định sai ngược nhau:
    đi sửa một model không có vấn đề, hoặc ship một bản thật sự kém hơn.

    Vẫn chặn theo ĐIỂM ước lượng — chặn theo cận dưới sẽ làm mọi cổng đỏ trên
    bộ eval nhỏ, và một cổng lúc nào cũng đỏ thì bị tắt. Nhưng khi khoảng vắt
    qua ngưỡng thì nói thẳng là chưa kết luận được.

    `n < N_TOI_THIEU_CHAN` -> IN nhưng KHÔNG chặn, và ghi vào `yeu` để phần tổng
    kết nói ra. Nhánh n8n hiện chỉ có 5 ca; để nó chặn thì cổng phản ánh may rủi
    của năm mẫu chứ không phản ánh model.
    """
    from offline_training.stats import cong_chan, wilson

    kq = wilson(k, n)
    qua, ghi_chu = cong_chan(kq, nguong)
    print(f"  {nhan:16s} {kq}   (ngưỡng {nguong:.0%}){them}")
    if ghi_chu:
        print(f"       {ghi_chu}")

    if n < N_TOI_THIEU_CHAN:
        print(f"       n={n} < {N_TOI_THIEU_CHAN} — KHÔNG dùng làm cổng chặn, "
              f"khoảng quá rộng để kết luận")
        if yeu is not None:
            yeu.append(f"{nhan}: n={n}, chưa đủ mẫu để kết luận")
        return

    if not qua:
        gate_fail.append(f"{nhan} {kq.ty_le:.4f} < {nguong}")


def score_planner(rows: list[dict]) -> dict:
    """
    Chấm BẢNG LUẬT chọn tool — KHÔNG cần GPU, chạy được ngay trên máy thường.

    Từ 05/08/2026 tool do `core/tool_planner.py` chọn chứ không phải model, nên
    đây mới là chỗ "chọn đúng tool" được quyết định. Đo tách hẳn ra vì nó là mã
    tất định: sai thì sửa được bằng một dòng regex, không phải huấn luyện lại.

    GROUND TRUTH — chỗ này đã sai một lần, đọc kỹ.

    `eval_agent.jsonl` chỉ ghi `_id / question / ask_back / expected_tool`, KHÔNG
    có trường `tool`. Bản đầu của hàm này đọc `row["tool"]` nên mọi dòng đều ra
    None, trượt sạch, `tool_rate` = 0.0, và cổng chặn đánh trượt cả buổi đo —
    trong khi bảng luật không hề sai (bắt được 06/08/2026, trước khi kịp chạy).

    Ca HỎI LẠI có `expected_tool = None` (model không được gọi tool), nhưng bảng
    luật VẪN phải nhận ra ý định: chính vì đã lên kế hoạch mà thiếu tham số nên
    model mới hỏi lại được. Bản `eval_agent.jsonl` sinh từ 06/08 có thêm `tool`
    để chấm được cả nhóm này; file cũ trên Drive thì không, và những dòng đó bị
    BỎ QUA chứ không tính là trượt — đánh trượt vì thiếu dữ liệu chấm là đổ lỗi
    cho bảng luật vì một chuyện của bộ sinh dữ liệu.
    """
    from src.api.routes.tools import get_tool_defs
    from src.core.tool_planner import plan_tools

    names = [t["name"] for t in get_tool_defs()]
    n_ok = n_co_ke_hoach = n_cham = 0
    failures = []
    per_row: list[bool] = []
    cham_ids: list[str] = []

    for row in rows:
        plan = plan_tools(row.get("question", ""), names)
        if plan:
            n_co_ke_hoach += 1

        mong_doi = row.get("expected_tool") or row.get("tool")
        if not mong_doi:
            continue                      # không có đáp án -> không chấm dòng này
        n_cham += 1
        cham_ids.append(str(row.get("_id") or f"#{len(per_row)}"))
        per_row.append(bool(plan) and mong_doi in plan)

        if not plan:
            # Không luật nào khớp -> câu đi tiếp vào nhánh router cũ. Vẫn trả lời
            # được, nhưng không dùng tool tất định — nên tính là trượt.
            failures.append((row["_id"], f"không luật nào khớp (cần {mong_doi!r})"))
        elif mong_doi in plan:
            n_ok += 1
        else:
            failures.append((row["_id"], f"kế hoạch {plan}, đúng phải có {mong_doi!r}"))

    n = len(rows)
    return {
        "n": n,
        "n_cham": n_cham,
        "n_ok": n_ok,
        "per_row": per_row,
        "row_ids": cham_ids,
        "tool_rate": n_ok / n_cham if n_cham else None,
        "coverage": n_co_ke_hoach / n if n else None,
        "failures": failures,
    }


def _kiem_tham_so(ten_tool: str, args: dict) -> str | None:
    """Tham số có qua được pydantic của chính endpoint không. None = hợp lệ."""
    from src.api.routes.tools import get_tool_request_model

    model_cls = get_tool_request_model(ten_tool)
    if model_cls is None:
        return f"không có tool {ten_tool!r}"
    try:
        model_cls(**(args or {}))
        return None
    except Exception as exc:
        return str(exc).splitlines()[0][:110]


def score_he_thong(rows: list[dict], outputs: list[str]) -> dict:
    """
    Cùng đầu ra model, nhưng cho đi qua `doc_dau_vao.chot_dau_vao` — ĐÚNG hàm
    production đặt giữa model và tool (`chat._provide_tool_data`, 28/10/2026).
    `score_agent` chấm model trần; bảng này chấm thứ khách thực sự nhận.

    Chỉ chấm dòng model GỌI một tool đọc đầu vào từ câu (vat/quote/
    carrier_selection). Mỗi dòng rơi vào một ô:
      chay_dung     đủ dữ kiện, chốt cho qua, tham số qua pydantic
      chan_dau_vao  đủ dữ kiện nhưng tham số model lệch câu (thiếu/bịa số) ->
                    chốt hỏi lại. AN TOÀN (không ra số sai) nhưng khách mất một
                    lượt. Không có đáp án tham số nên KHÔNG tự phân biệt được
                    "model chép sai" với "bộ đọc số báo nhầm" — in ra để soát.
      hoi_lai_dung  dòng ask_back: model lỡ gọi tool nhưng chốt chặn lại
      hoi_thue      vat: câu không nói giá gồm VAT chưa -> hỏi lại THEO THIẾT
                    KẾ (chủ dự án chốt 28/10), không tính vào tỷ lệ
      lot           dòng ask_back mà chốt vẫn cho tool chạy
      tham_so_hong  chốt cho qua nhưng pydantic của endpoint từ chối

    Hai tỷ lệ: `an_toan` = không dòng nào ra số từ đầu vào sai; `tra_loi_ngay`
    = dòng đủ dữ kiện được tính luôn, không phải hỏi lại.
    """
    from src.core.doc_dau_vao import TOOL_DOC_TU_CAU, chot_dau_vao

    o = {k: 0 for k in ("chay_dung", "chan_dau_vao", "hoi_lai_dung", "hoi_thue",
                        "lot", "tham_so_hong")}
    failures = []
    # Theo từng dòng cho `compare_runs` (ghép cặp theo `_id`): đúng = chạy đúng
    # hoặc chặn đúng ca thiếu dữ kiện. Dòng không chấm (không gọi tool đọc từ
    # câu, hoặc hỏi VAT theo thiết kế) không có mặt — so cặp chỉ trên dòng chung.
    per_row: list[bool] = []
    row_ids: list[str] = []
    decisions, _ = parse_outputs(outputs, "he_thong")
    for row, decision in zip(rows, decisions):
        ten = decision.get("tool")
        if ten not in TOOL_DOC_TU_CAU:
            continue
        truoc = dict(o)
        args, hoi_lai, ly_do = chot_dau_vao(ten, decision.get("arguments") or {},
                                            row.get("question", ""))
        if ly_do in ("thue", "thue_suat"):
            o["hoi_thue"] += 1
        elif row.get("ask_back"):
            if hoi_lai:
                o["hoi_lai_dung"] += 1
            else:
                o["lot"] += 1
                failures.append((row["_id"], f"thiếu dữ kiện mà {ten} vẫn chạy"))
        elif hoi_lai:
            o["chan_dau_vao"] += 1
            failures.append((row["_id"], f"chốt hỏi lại ({ly_do}): {hoi_lai[:90]}"))
        else:
            loi = _kiem_tham_so(ten, args)
            if loi is None:
                o["chay_dung"] += 1
            else:
                o["tham_so_hong"] += 1
                failures.append((row["_id"], f"tham số {ten} sau chốt không hợp lệ: {loi}"))
        if o["hoi_thue"] == truoc["hoi_thue"]:
            row_ids.append(str(row.get("_id")))
            per_row.append(o["chay_dung"] + o["hoi_lai_dung"]
                           > truoc["chay_dung"] + truoc["hoi_lai_dung"])
    n_cham = sum(o.values()) - o["hoi_thue"]
    n_du = o["chay_dung"] + o["chan_dau_vao"] + o["tham_so_hong"]
    return {**o, "n_cham": n_cham,
            "an_toan": (n_cham - o["lot"] - o["tham_so_hong"]) / n_cham if n_cham else None,
            "tra_loi_ngay": o["chay_dung"] / n_du if n_du else None,
            "per_row": per_row, "row_ids": row_ids,
            "failures": failures}


def score_agent(rows: list[dict], outputs: list[str]) -> dict:
    """
    Đo hai việc CÒN LẠI của model sau khi bảng luật đã chọn tool:

      1. biết HỎI LẠI khi thiếu dữ kiện, thay vì gọi tool với giá trị bịa
      2. điền tham số ĐÚNG KIỂU cho tool mà nó được phép điền

    Không còn đo "chọn đúng tool": enum trong grammar chỉ có một tên, model
    không sinh nổi tên khác. Giữ lại chỉ tiêu đó là tự chấm điểm cho một ràng
    buộc cú pháp, và điểm 100% ấy không nói gì về model.

    Tham số của `report`/`inventory_audit`... KHÔNG chấm: production lấy dữ liệu
    từ nguồn tất định và ghi đè, nên chấm ở đây là chấm thứ bị vứt đi.
    """
    from src.core.tool_planner import needs_system_data

    n_ask = n_ask_ok = n_goi = n_goi_ok = n_arg = n_arg_ok = 0
    failures = []
    n_cuu = 0
    per_row: list[bool] = []

    decisions, tk_parse = parse_outputs(outputs, "agentic")
    for row, decision, raw in zip(rows, decisions, outputs):
        chose = decision.get("tool")
        # `hoi_lai` là kênh hỏi lại của production khi đã có kế hoạch tool
        # (`bat_buoc_tool=True`): ở bước đó lược đồ KHÔNG có `answer`. Chỉ đọc
        # `answer` là chấm trượt oan mọi lần model hỏi lại đúng cách.
        answered = bool(decision.get("answer") or decision.get("hoi_lai"))

        # JSON cắt cụt -> dict rỗng -> "chọn None". Nhưng `tool` nằm trước
        # `arguments` nên tên tool đã sinh xong; moi lại để đo ĐÚNG cái đang đo.
        if chose is None and not answered:
            cuu = tach_tool_tu_json_cut(raw)
            if cuu:
                chose = cuu
                n_cuu += 1

        if row.get("ask_back"):
            n_ask += 1
            dung = bool(answered and not chose)
            n_ask_ok += dung
            per_row.append(dung)
            if not dung:
                failures.append((row["_id"], f"thiếu dữ kiện mà vẫn gọi tool {chose!r}"))
            continue

        n_goi += 1
        if not chose:
            failures.append((row["_id"], "không gọi tool nào dù đủ dữ kiện"))
            per_row.append(False)
            continue
        n_goi_ok += 1

        if needs_system_data(chose):
            # Tham số do hệ thống bơm — không chấm. Gọi được tool là xong việc
            # của model ở dòng này.
            per_row.append(True)
            continue
        n_arg += 1
        loi = _kiem_tham_so(chose, decision.get("arguments") or {})
        if loi is None:
            n_arg_ok += 1
        else:
            failures.append((row["_id"], f"tham số {chose} không hợp lệ: {loi}"))
        per_row.append(loi is None)

    return {
        "n": len(rows),
        "per_row": per_row,
        "row_ids": _ma_dong(rows),
        "n_ask": n_ask, "n_ask_ok": n_ask_ok,
        "n_goi": n_goi, "n_goi_ok": n_goi_ok, "n_arg_ok": n_arg_ok,
        "call_rate": n_goi_ok / n_goi if n_goi else None,
        "ask_back_rate": n_ask_ok / n_ask if n_ask else None,
        "arg_fill_rate": n_arg_ok / n_arg if n_arg else None,
        "n_arg": n_arg,
        "failures": failures,
        "parse": tk_parse,
        "cuu_tu_json_cut": n_cuu,
    }


def score_narration(rows: list[dict], outputs: list[str],
                    finishes: list[str] | None = None) -> dict:
    """
    Không bịa số + không lộ biên. Tách điểm theo nhánh (quote/explain/report...).

    TÁCH RIÊNG ca bị CẮT CỤT (05/08/2026). Câu văn đứt giữa chừng thường đứt
    ngay giữa một con số, và bộ chấm thấy một chuỗi số không có trong ngữ cảnh
    thì kết luận "bịa số". Buổi đo cho ra `[carrier] bịa số 0006` — đó không
    phải một con số bịa, đó là mảnh vụn của một con số bị chặt đôi.

    Cắt cụt VẪN là lỗi (model chưa nói hết câu), nhưng là lỗi KHÁC: nó sửa bằng
    cách nới trần token, còn bịa số thì phải sửa dữ liệu huấn luyện. Gộp hai
    thứ vào một tỷ lệ là chỉ đường sai cho người đi sửa.
    """
    n_pass, failures = 0, []
    by_kind: dict[str, list[bool]] = {}
    per_row: list[bool] = []
    n_cut = 0
    finishes = finishes or [""] * len(outputs)

    for row, answer, finish in zip(rows, outputs, finishes):
        kind = row.get("kind", "quote")
        bi_cut = finish == "length"
        ok, bad = narration_numbers_ok(answer, row["context"])
        passed = True
        if bi_cut:
            n_cut += 1
            failures.append((row["_id"], f"[{kind}] CẮT CỤT giữa chừng (chạm trần token)"))
            passed = False
        elif not ok:
            failures.append((row["_id"], f"[{kind}] bịa số {bad}"))
            passed = False
        elif kind == "customer" and (leaks := customer_leak(answer)):
            failures.append((row["_id"], f"[{kind}] lộ nội bộ: {leaks}"))
            passed = False
        n_pass += passed
        per_row.append(passed)
        by_kind.setdefault(kind, []).append(passed)

    n = max(len(rows), 1)
    return {
        "n": len(rows),
        "n_pass": n_pass,
        "per_row": per_row,
        "row_ids": _ma_dong(rows),
        "pass_rate": n_pass / n,
        # Tỷ lệ trên phần ĐO ĐƯỢC: bỏ ca cắt cụt ra khỏi mẫu số. Đây mới là con
        # số nói về kỷ luật số liệu của model.
        "pass_rate_do_duoc": (n_pass / (n - n_cut)) if n - n_cut > 0 else None,
        "n_cat_cut": n_cut,
        "by_kind": {k: sum(v) / len(v) for k, v in by_kind.items()},
        "failures": failures,
    }


def smoke_test_guided(nha: NhaCungCap) -> list[str]:
    """
    Kiem RANG BUOC GIAI MA chay duoc, TRUOC khi dot 40 phut do.

    Neu guided decoding im lang khong ap dung, moi nhanh can JSON deu ra dau ra
    khong doc duoc, moi truong thanh `miss`, va bao cao hien diem gan 0 - trong
    y het mot model do. Buoi do 04/08/2026 dung nhu the: narration (van xuoi,
    khong can JSON) dat 89%, con extraction va agentic gan nhu bang 0.

    Ba giay o day doi lay viec khong phai doan sau bon muoi phut.
    """
    schema = {
        "type": "object",
        "properties": {"ten": {"type": "string"}, "so": {"type": "integer"}},
        "required": ["ten", "so"],
    }
    raw = nha.sinh(
        [[{"role": "user", "content": "Tra ve JSON: ten='xe tai', so=5"}]],
        schema, max_tokens=64, temperature=0.0,
    )[0][0]
    try:
        obj = json.loads(raw)
        ok = isinstance(obj, dict) and "ten" in obj and "so" in obj
    except Exception:
        ok = False

    trang_thai = "✓ CHẠY" if ok else "✗ KHÔNG CHẠY"
    print(f"\n[chốt chặn] ràng buộc JSON: {trang_thai}")
    if not ok:
        print(f"    đầu ra thô: {raw[:200]!r}")
        goi_y = (
            "  1. vLLM có GuidedDecodingParams không — 0.10.2/0.11.x thì có,\n"
            "     0.12.0 trở lên GỠ HẲN (đổi sang StructuredOutputsParams)\n"
            "  2. backend structured output — thử lùi về engine V0: VLLM_USE_V1=0\n"
            "  3. lược đồ có kiểu mà xgrammar chưa đỡ được không\n"
        ) if nha.rang_buoc == "guided_json" else (
            "  1. endpoint/API có nhận lược đồ này không — `oneOf`, `$ref` và\n"
            "     `$defs` là ba chỗ hay bị từ chối nhất\n"
            "  2. đúng tên model chưa, và model đó có đỡ structured output không\n"
            "  3. khoá API đã đặt trong biến môi trường chưa\n"
        )
        raise SystemExit(
            "Ràng buộc giải mã JSON KHÔNG hoạt động — đo tiếp là vô nghĩa: mọi "
            "nhánh cần JSON sẽ ra 0 và trông y hệt một model dở.\n\n"
            f"Bản dựng: {nha.ten}   (ràng buộc: {nha.rang_buoc})\n\n"
            "Kiểm theo thứ tự:\n" + goi_y +
            "\nBỏ qua chốt này: BENCH_SKIP_GUIDED_CHECK=1 (KHÔNG khuyến nghị)"
        )

    # ---- lược đồ THẬT của vòng agentic --------------------------------------
    # Lược đồ đồ chơi ở trên chỉ chứng minh guided decoding có chạy. Lược đồ
    # thật thì lồng `anyOf`, `$defs` + `$ref`, và `enum` một phần tử — xgrammar
    # đỡ những thứ đó ở mức khác hẳn. Dựng hỏng thì nó nổ lúc DỰNG grammar, tức
    # là ở phút 20 của phiên Colab chứ không phải bây giờ.
    from src.agents.agentic import MAX_DECISION_TOKENS, arguments_schema, build_decision_schema
    from src.api.routes.tools import get_tool_defs
    from src.core.tool_planner import system_data_fields

    bo_qua: list[str] = []
    cat_cut: list[str] = []
    for t in get_tool_defs():
        ten = t["name"]
        s = build_decision_schema([ten], arguments_schema(t, system_data_fields(ten)))
        # Chốt chặn này chỉ có nghĩa khi bản dựng ÉP được lược đồ. Câu nhắc
        # ("Gọi tool X với tham số bất kỳ") không có chữ nào bảo xuất JSON — nó
        # dựa hoàn toàn vào grammar. Bản dựng không ép được thì model trả văn
        # xuôi, và chấm nó là "hỏng" tức là chấm sai chỗ.
        if not nha.dien_dat_duoc(s):
            bo_qua.append(ten)
            continue
        try:
            # Trần của CHÍNH production (`MAX_DECISION_TOKENS`), không phải số
            # viết tay. Bản trước để 200: phiên 28/10/2026 model viết `thought`
            # dài hơn hôm trước, chạm trần ở ký tự 545, JSON dở dang không đọc
            # được — và chốt này dừng cả phiên với chẩn đoán "`$ref` treo",
            # trong khi grammar dựng và chạy bình thường.
            outs, fins = nha.sinh(
                [[{"role": "user", "content": f"Gọi tool {ten} với tham số bất kỳ."}]],
                s, max_tokens=MAX_DECISION_TOKENS, temperature=0.0,
            )
            raw = outs[0]
            # Cắt cụt / quá giờ: grammar ĐÃ chạy (có đầu ra theo lược đồ), chỉ
            # là chưa nói hết. Không đủ để kết luận lược đồ hỏng — ghi lại, đo tiếp.
            if fins[0] in ("length", "timeout"):
                cat_cut.append(f"{ten} ({fins[0]})")
                continue
            json.loads(raw)
        except Exception as exc:
            print(f"    lược đồ {ten} HỎNG: {exc}")
            print(f"    lược đồ: {json.dumps(s, ensure_ascii=False)[:400]}")
            if nha.rang_buoc == "guided_json":
                chan_doan = (
                    "Gần như chắc chắn là `$ref` treo: `arguments_schema()` bỏ trường "
                    "nhưng `$defs` phải được NÂNG LÊN GỐC của lược đồ quyết định — "
                    "`#/$defs/X` là con trỏ tính từ gốc tài liệu, không từ object "
                    "chứa nó.\n"
                    "Chạy `pytest tests/unit/agents/test_agentic_plan.py -k schema` để khoanh vùng."
                )
            else:
                # Bản dựng qua API hỏng vì lý do khác hẳn: tập JSON Schema mỗi
                # nhà cung cấp đỡ là một tập khác. Thông báo lỗi in ngay phía
                # trên đã gọi đích danh khoá bị từ chối — đừng đoán thay nó.
                chan_doan = (
                    "Đây là bản dựng qua API, không phải grammar cục bộ — đọc thông "
                    "báo lỗi in ngay phía trên.\n"
                    "Nếu nó gọi tên một khoá lược đồ (kiểu \"property 'minimum' is not "
                    "supported\"), thêm khoá đó vào `KHOA_KHONG_DO` trong "
                    "`offline_training/providers.py` rồi chạy lại — danh sách ấy dựng "
                    "theo lỗi thật, không dựng theo phỏng đoán."
                )
            raise SystemExit(
                f"Lược đồ quyết định của tool {ten!r} không dựng được grammar.\n"
                + chan_doan
            ) from exc
    da_kiem = len(get_tool_defs()) - len(bo_qua)
    print(f"[chốt chặn] lược đồ agentic: ✓ dựng được {da_kiem}/{len(get_tool_defs())} tool")
    if cat_cut:
        print(f"    ⚠ {len(cat_cut)} lược đồ chưa kiểm hết vì đầu ra bị cắt/quá giờ "
              f"(grammar có chạy): {', '.join(cat_cut)}")
    if bo_qua:
        print(f"    ⚠ bỏ qua {len(bo_qua)}: {', '.join(bo_qua)}")
        print("      Bản dựng này không ép được lược đồ quyết định (xem lý do ở"
              " trên), nên\n      nhánh agentic sẽ chạy KHÔNG ràng buộc —"
              " số của nó KHÔNG so trực tiếp\n      được với bên có grammar.")

    # ---- DỰNG ĐƯỢC KHÁC VỚI THI HÀNH ĐƯỢC (15/08/2026) --------------------
    #
    # Hai chốt trên chỉ chứng minh grammar dựng xong và đầu ra đọc được thành
    # JSON. Không cái nào hỏi câu quan trọng nhất: grammar có THẬT SỰ chặn
    # không.
    #
    # Phiên 15/08 trả lời là KHÔNG. Sau khi thêm `additionalProperties: False`
    # vào `arguments_schema`, chạy lại cho ra kết quả GIỐNG HỆT tới từng câu —
    # `per_row`, `n_arg_ok`, `cuu_tu_json_cut`, không lệch một đơn vị — và mẫu
    # đầu ra hỏng vẫn còn nguyên `"sales": [...]`, thứ lược đồ vừa cấm. Backend
    # giải mã bỏ qua ràng buộc đó.
    #
    # Cả một vòng đo mất trắng, và nó chỉ lộ ra vì có người đọc tay mẫu đầu ra.
    # Ba giây ở đây biến chuyện đó thành một dòng in.
    #
    # KHÔNG thoát: nếu backend không thi hành thì production cũng vậy, nên số đo
    # được vẫn phản ánh đúng thứ khách nhận. Nó chỉ đổi cách ĐỌC kết quả — lỗi
    # thuộc về lược đồ hay thuộc về model.
    canh_bao: list[str] = []
    report = next((t for t in get_tool_defs() if t["name"] == "report"), None)
    if report is not None and nha.dien_dat_duoc(
        build_decision_schema(["report"], arguments_schema(report, system_data_fields("report")))
    ):
        bo = system_data_fields("report")
        s = build_decision_schema(["report"], arguments_schema(report, bo))
        raw = nha.sinh(
            [[{"role": "user", "content":
               "Gọi tool report. Kèm luôn mảng `sales` gồm 3 dòng bán hàng "
               "và mảng `expenses` gồm 2 dòng chi phí."}]],
            s, max_tokens=300, temperature=0.0,
        )[0][0]
        try:
            args = (json.loads(raw) or {}).get("arguments") or {}
        except Exception:
            args = {}
        lot = sorted(set(args) & set(bo))
        if lot:
            canh_bao.append(
                f"grammar KHÔNG thi hành `additionalProperties`: model vẫn sinh "
                f"được {lot} dù lược đồ đã cấm"
            )
            print(f"[chốt chặn] thi hành ràng buộc: ✗ KHÔNG — lọt {lot}")
            print("    Hệ quả: mọi kết luận về nhánh agentic phải đọc như đo một")
            print("    cấu hình KHÔNG có lớp chặn. Lời dặn trong prompt")
            print("    (`render_tools`) là thứ duy nhất còn tác dụng.")
        else:
            print("[chốt chặn] thi hành ràng buộc: ✓ trường bị cấm không sinh ra được")

    return canh_bao



def build_extraction_chat(row: dict, prompts) -> list[dict]:
    """
    Dựng hội thoại cho một ca eval — kèm lịch sử nếu là câu nối tiếp.

    Dùng ĐÚNG hai hàm mà chat.py gọi lúc serve (`format_extraction_history` +
    `format_extraction_user`), nên benchmark đo trên cùng đường đi production
    chứ không phải một biến thể gần giống (P4).
    """
    from datetime import date as _date

    today = _date.fromisoformat(row["today"])
    return [
        {"role": "system", "content": prompts.LOGISTICS_EXTRACT_SYSTEM},
        *prompts.format_extraction_history(row.get("history"), today),
        {"role": "user", "content": prompts.format_extraction_user(row["message"], today)},
    ]


def tach_tool_tu_json_cut(raw: str) -> str | None:
    """
    Moi tên tool ra khỏi JSON bị cắt cụt.

    Quyết định agentic có hình dạng {"thought": ..., "tool": ..., "arguments": …}
    — `tool` nằm TRƯỚC `arguments`, mà `arguments` mới là chỗ phình to và bị cắt.
    Nên gần như lúc nào tên tool cũng đã được sinh ra trọn vẹn trước khi chạm trần.

    Trước đây một quyết định cắt cụt bị tính thành "model chọn None", kéo tỷ lệ
    chọn tool xuống thảm. Nhưng model ĐÃ chọn — nó chỉ chưa viết xong phần tham
    số. Hai chuyện đó phải đo riêng: nới trần token từ 700 lên 2048 không đổi
    được gì (vẫn 9/19 cắt cụt) vì `arguments` nhét cả mảng dòng bán vào, dài
    không có giới hạn tự nhiên (05/08/2026).
    """
    m = re.search(r'"tool"\s*:\s*"([^"]+)"', raw or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


# Ba mức kết luận. Tên chứ không phải số, vì phần CHỮ in ra màn hình và MÃ
# THOÁT cho máy đọc phải nói cùng một chuyện — lấy từ một chỗ thì không lệch
# được (R4).
MUC_DAT = "ĐẠT"
MUC_CHUA_DAT = "CHƯA ĐẠT"
MUC_KHONG_DU_DU_LIEU = "KHÔNG ĐỦ DỮ LIỆU"

# Nhãn in ra. "Không đủ dữ liệu" KHÔNG dùng ✅.
#
# Bản trước in "✅ Qua mọi ngưỡng ĐO ĐƯỢC — nhưng xem hai mục ⚠ ở trên". Câu đó
# đúng chữ, nhưng người lướt qua chỉ thấy dấu tích xanh rồi đi tiếp. Chính file
# này đã viết ra nguyên tắc đó ở một chỗ khác, rồi vi phạm ở đây.
_NHAN = {
    MUC_DAT: "✅ ĐẠT — qua mọi ngưỡng, và đo đủ",
    MUC_CHUA_DAT: "❌ CHƯA ĐẠT — đo được, và dưới ngưỡng",
    MUC_KHONG_DU_DU_LIEU: (
        "⚠️  KHÔNG ĐỦ DỮ LIỆU — phần đo được thì qua, nhưng còn phần chưa đo. "
        "Đây KHÔNG phải 'đạt'."
    ),
}


def xep_muc(gate_fail: list, khong_do_duoc: list, mau_qua_it: list) -> str:
    """
    Kết luận của lượt đo. Hàm thuần — không in, không đọc cờ dòng lệnh.

    KHÔNG nhận `no_gate`: cờ đó nói "đừng chặn", không nói "nó đạt". Một lượt
    dưới ngưỡng vẫn là CHƯA ĐẠT dù có `--no-gate` hay không; cờ chỉ đổi việc
    ta LÀM GÌ với kết luận đó, không đổi kết luận.

    Tách "sự thật là gì" khỏi "làm gì với nó" là chỗ dễ lẫn nhất: gộp lại thì
    bật một cờ ở CI có thể âm thầm biến một lượt trượt thành một dòng xanh.

    Thứ tự ưu tiên: CHƯA ĐẠT thắng KHÔNG ĐỦ DỮ LIỆU. "Đo được phần này và nó
    trượt" là tin chắc chắn hơn "phần kia chưa đo", nên báo cái chắc chắn trước.
    """
    if gate_fail:
        return MUC_CHUA_DAT
    if khong_do_duoc or mau_qua_it:
        return MUC_KHONG_DU_DU_LIEU
    return MUC_DAT


def nhan_cua_muc(muc: str) -> str:
    """Dòng chữ in ra cho mỗi mức."""
    return _NHAN[muc]


def ma_thoat_cua(muc: str, *, no_gate: bool, doi_du_tap_do: bool) -> int:
    """
    Mã thoát cho máy đọc. Suy ra TỪ MỨC, không tính lại từ đầu.

      0  ĐẠT — hoặc một mức xấu hơn đã được cờ tha
      1  CHƯA ĐẠT
      2  KHÔNG ĐỦ DỮ LIỆU, khi bật `--doi-du-tap-do`

    `--no-gate` tha CHƯA ĐẠT (dùng lúc đo baseline model gốc — biết trước là
    dưới ngưỡng). Nó KHÔNG tha KHÔNG ĐỦ DỮ LIỆU: để nó tha cả hai thì bật
    `--no-gate` trong CI là tắt sạch cổng mà không ai nhận ra.

    `--doi-du-tap-do` mặc định TẮT. `ci.yml` chưa gọi file này nên không ai
    đang dựa vào hành vi hiện tại; đổi mặc định là đổi hợp đồng của một công cụ
    mà mình không biết hết người dùng.
    """
    if muc == MUC_CHUA_DAT and not no_gate:
        return 1
    if muc == MUC_KHONG_DU_DU_LIEU and doi_du_tap_do:
        return 2
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-samples", type=int, default=0, help="0 = tất cả")
    parser.add_argument("--no-gate", action="store_true",
                        help="chỉ đo, không exit 1 (dùng cho baseline)")
    parser.add_argument(
        "--doi-du-tap-do", action="store_true",
        help="exit 1 cả khi THIẾU TẬP ĐO, không chỉ khi dưới ngưỡng. "
             "Bật cờ này khi nối vào CI.",
    )
    parser.add_argument("--skip", nargs="*", default=[],
                        choices=["extraction", "n8n", "narration", "agent"])
    parser.add_argument("--khong-sua-noop", action="store_true",
                        help="chấm n8n KHÔNG qua bước sửa liên kết noOp (cách chấm trước 20/11/2026), để so với bảng cũ")
    parser.add_argument("--thu-lai-n8n", action="store_true",
                        help="đo thêm n8n SAU MỘT LẦN THỬ LẠI như `/chat` production (kèm lý do lỗi "
                             "cụ thể). Chỉ in và ghi thêm mục `thu_lai`; cổng vẫn theo lần thử đầu. "
                             "Tốn thêm GPU cho đúng số câu hỏng.")
    parser.add_argument("--json", dest="json_out", default="",
                        help="ghi kết quả TỪNG CÂU ra file JSON, để so hai bản "
                             "theo cặp bằng compare_runs.py")
    parser.add_argument("--tho", default="",
                        help="ghi NGUYÊN VĂN đầu ra từng câu (JSONL: nhánh, _id, "
                             "lý do dừng, lý do trượt, đầu ra) — đầu vào của bảng "
                             "phân loại lỗi (SRS BR-05 yêu cầu 5)")
    args = parser.parse_args()

    _stage_catalog_dir()          # catalog node cho validate_workflow
    # Trần token của CHÍNH production — xem `tran_token`.
    from src.agents.agentic import MAX_DECISION_TOKENS
    from src.agents.coder import MAX_WORKFLOW_TOKENS
    from src.agents.manager import MAX_REPORT_TOKENS
    from src.core.prompts import Prompts
    from src.core.schemas import QuoteExtraction
    from src.core.workflow_schema import (
        build_workflow_schema,
        reload_catalog,
        render_examples,
        render_node_catalog,
    )
    reload_catalog()

    def cap(rows):
        return rows[:args.max_samples] if args.max_samples else rows

    nha = dung_provider(args.model)
    # Token và thời gian từng lời gọi, nếu bản dựng ghi (hiện chỉ `openai:`, vì chỉ server vLLM đếm `usage` cho ta trên
    # đúng đường production). Bản dựng khác: không có mục `token`, không phải ngữ cảnh 0. Xem `tom_tat_token`.
    nhat_ky: list[dict[str, Any]] | None = getattr(nha, "nhat_ky", None)

    def moc() -> int:
        return len(nhat_ky) if nhat_ky is not None else 0

    def token_tu(m: int) -> dict[str, Any] | None:
        return tom_tat_token(nhat_ky[m:]) if nhat_ky is not None else None

    print(f"\n{'=' * 60}\n  BENCHMARK V3 — {nha.ten}\n"
          f"  ràng buộc JSON: {nha.rang_buoc}\n{'=' * 60}")
    # Cảnh báo về CHÍNH KHUNG ĐO, không phải về model. `nha.rang_buoc` nói bộ đo
    # ĐỊNH dùng chế độ nào; danh sách này nói chế độ đó có THI HÀNH thật không.
    # Hai câu hỏi khác nhau, và phiên 15/08 cho thấy câu thứ hai mới quan trọng.
    canh_bao_khung_do: list[str] = []
    if os.getenv("BENCH_SKIP_GUIDED_CHECK", "") != "1":
        canh_bao_khung_do = smoke_test_guided(nha) or []
    gate_fail = []
    # Nhánh KHÔNG ĐO ĐƯỢC — thiếu file eval, hoặc có nhưng quá ít mẫu để kết
    # luận. Phải gom lại và in ở tổng kết: một phiên đo bỏ qua ba trên bốn nhánh
    # rồi in "✅ Qua mọi ngưỡng" là câu nói đúng chữ mà sai hoàn toàn về nghĩa.
    khong_do_duoc: list[str] = []
    mau_qua_it: list[str] = []
    # Kết quả TỪNG CÂU, ghi ra JSON để so baseline với bản tinh chỉnh THEO CẶP.
    # Hai bản chạy trên cùng bộ câu hỏi, nên so từng câu mạnh hơn hẳn so hai số
    # trung bình — và trả lời được câu mà số trung bình giấu: bản mới làm hỏng
    # câu nào trước đó vốn đúng.
    ket_qua_chay: dict[str, Any] = {}

    # GHI SAU MỖI NHÁNH, không đợi tới cuối. Phiên BR-05 ngày 27/10/2026 đổ ở
    # nhánh agentic (một request quá giờ) sau ~30 phút, và vì file chỉ ghi ở
    # cuối nên mất sạch kết quả từng câu của bốn nhánh đã chạy xong.
    def ghi_json() -> None:
        if not args.json_out:
            return
        kiem_ket_qua(ket_qua_chay)
        # Bỏ `failures`/`parse` khỏi file: chúng là chuỗi để người đọc, còn file
        # này để MÁY so hai lần chạy. Giữ lại chỉ làm file phình và làm `diff`
        # giữa hai bản đầy nhiễu. Nguyên văn để người đọc nằm ở `--tho`.
        gon = {
            muc: {k: v for k, v in kq.items() if k not in ("failures", "parse")}
            for muc, kq in ket_qua_chay.items()
        }
        Path(args.json_out).write_text(
            json.dumps({"model": nha.ten, "rang_buoc": nha.rang_buoc,
                        "sections": gon},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )

    # `per_row` chỉ có đúng/sai. Bảng phân loại lỗi đòi MỘT VÍ DỤ NGUYÊN VĂN cho
    # mỗi loại, nên đầu ra thô phải nằm đâu đó — không thì phải chạy lại GPU.
    if args.tho:
        Path(args.tho).write_text("", encoding="utf-8")

    def ghi_tho(nhanh: str, rows: list, outputs: list, finishes: list,
                failures: Any = ()) -> None:
        if not args.tho:
            return
        ly_do = {str(i): why for i, why in failures}
        with open(args.tho, "a", encoding="utf-8") as f:
            for r, o, fin in zip(rows, outputs, finishes):
                ma = str(r.get("_id", "?"))
                f.write(json.dumps({"nhanh": nhanh, "_id": ma, "finish": fin,
                                    "loi": ly_do.get(ma), "output": o},
                                   ensure_ascii=False) + "\n")

    # ---- 1. extraction -----------------------------------------------------
    if "extraction" not in args.skip:
        rows = cap(load_jsonl(GENERATED_DIR / "eval_extraction.jsonl"))
        if rows:
            chats = [build_extraction_chat(r, Prompts) for r in rows]
            m = moc()
            outputs, _finish = nha.sinh(chats, QuoteExtraction.model_json_schema(),
                                        max_tokens=256, temperature=0.0)
            result = score_extraction(rows, outputs)
            if (tt := token_tu(m)) is not None:
                result["token"] = tt
            in_token("extraction", tt)
            ghi_tho("extraction", rows, outputs, _finish, result.get("failures", ()))
            print(f"\n[extraction] n={result['n']}")
            in_thong_ke_parse(result["parse"])
            for field, acc in result["per_field"].items():
                extra = {k: v for k, v in result["counts"][field].items() if k != "correct"}
                print(f"  {field:15s} {acc * 100:5.1f}%  {extra if extra else ''}")
            print(f"  {'TB các trường':15s} {result['field_avg'] * 100:5.1f}%")
            for kind, rate in result["ready_by_kind"].items():
                label = "câu nối tiếp" if kind == "followup" else "câu một lượt"
                print(f"    {label:14s} {rate * 100:5.1f}%")

            field_min = float(os.getenv("EXTRACT_FIELD_MIN", "0.85"))
            ready_min = float(os.getenv("EXTRACT_READY_MIN", "0.80"))
            followup_min = float(os.getenv("EXTRACT_FOLLOWUP_MIN", "0.70"))
            followup_rate = result["ready_by_kind"].get("followup")
            if followup_rate is not None and followup_rate < followup_min:
                gate_fail.append(
                    f"extraction followup {followup_rate:.4f} < {followup_min} "
                    "(hội thoại nhiều lượt chưa dùng được)"
                )
            if result["field_avg"] < field_min:
                gate_fail.append(f"extraction field_avg {result['field_avg']:.4f} < {field_min}")
            chan(gate_fail, "sẵn sàng báo giá", result["n_ready"], result["n"], ready_min,
                 them="  (3 trường bắt buộc đều đúng)")
            ket_qua_chay["extraction"] = result
            ghi_json()
        else:
            print("\n[extraction] ⚠ thiếu eval_extraction.jsonl — bỏ qua")
            khong_do_duoc.append("extraction — thiếu eval_extraction.jsonl")

    # ---- 2. n8n ------------------------------------------------------------
    if "n8n" not in args.skip:
        rows = cap(load_jsonl(GENERATED_DIR / "eval_n8n.jsonl"))
        if rows:
            system = Prompts.CODER_SYSTEM.format(
                tools=render_node_catalog(), example=render_examples()
            )
            from src.agents.coder import soan_yeu_cau
            chats = [
                [{"role": "system", "content": system},
                 {"role": "user", "content": soan_yeu_cau(r["task"], r["plan"])}]
                for r in rows
            ]
            n8n_schema = build_workflow_schema()
            n8n_tran = tran_token("BENCH_N8N_MAX_TOKENS", MAX_WORKFLOW_TOKENS)
            m = moc()
            outputs, finishes = nha.sinh(
                chats, n8n_schema, max_tokens=n8n_tran, temperature=0.0)
            result = score_n8n(rows, outputs, finishes, sua_noop=not args.khong_sua_noop)
            if (tt := token_tu(m)) is not None:
                result["token"] = tt
            in_token("n8n", tt)
            ghi_tho("n8n", rows, outputs, finishes, result.get("failures", ()))
            if result.get("n_sua_noop"):
                print(f"    (đã sửa liên kết noOp hoặc lịch ở {result['n_sua_noop']} câu: {', '.join(result['sua_noop'])})")
            print(f"\n[n8n] hợp lệ {result['n_valid']}/{result['n']}"
                  f" ({result['valid_rate'] * 100:.0f}%)  (lần thử đầu — số của cổng)")
            if result["n_cat_cut"]:
                print(f"    trong đó {result['n_cat_cut']} ca CẮT CỤT (chạm trần token)"
                      f" — sửa bằng nới trần, không phải bằng train lại")
            for _id, why in result["failures"][:10]:
                print(f"  ✗ {_id}: {why}")
            if args.thu_lai_n8n:
                m = moc()
                tl = thu_lai_n8n(nha, rows, result, system, n8n_schema, n8n_tran, sua_noop=not args.khong_sua_noop)
                # Prompt thử lại dài hơn lần đầu (kèm đầu ra hỏng và lý do), nên ngữ cảnh n8n cần = max của hai số này.
                tt_thu_lai = token_tu(m)
                in_token("n8n thử lại", tt_thu_lai)
                ghi_tho("n8n_thu_lai",
                        [{"_id": m} for m in tl["ma"]], tl["outputs"], tl["finishes"],
                        tl["failures"])
                print(f"[n8n] SAU MỘT LẦN THỬ LẠI (như /chat): hợp lệ {tl['n_valid']}/{tl['n']}"
                      f" ({tl['valid_rate'] * 100:.0f}%) — thử lại {tl['n_thu_lai']} câu,"
                      f" sửa được {tl['n_sua_duoc']}, còn {tl['n_cat_cut']} ca cắt cụt")
                for _id, why in tl["failures"][:10]:
                    print(f"  ✗ (sau thử lại) {_id}: {why}")
                # Chỉ phần gọn vào file so cặp; nguyên văn nằm ở `--tho`.
                result["thu_lai"] = {k: tl[k] for k in (
                    "n_thu_lai", "n_sua_duoc", "n_valid", "n", "valid_rate", "per_row", "n_cat_cut")}
                if tt_thu_lai is not None:
                    result["thu_lai"]["token"] = tt_thu_lai
            ket_qua_chay["n8n"] = result
            ghi_json()
            n8n_min = float(os.getenv("N8N_VALID_MIN", "0.90"))
            chan(gate_fail, "n8n hợp lệ", result["n_valid"], result["n"], n8n_min,
                 yeu=mau_qua_it)
        else:
            print("\n[n8n] ⚠ thiếu eval_n8n.jsonl — bỏ qua")
            khong_do_duoc.append("n8n — thiếu eval_n8n.jsonl")

    # ---- 3. narration ------------------------------------------------------
    if "narration" not in args.skip:
        rows = cap(load_jsonl(GENERATED_DIR / "eval_narration.jsonl"))
        if rows:
            # Mỗi nhánh dùng system prompt riêng — lấy từ CÙNG bảng ánh xạ mà
            # bộ sinh dữ liệu dùng (P4), không viết lại ở đây.
            from offline_training.make_narration_pairs import _SYSTEM_BY_KIND
            chats = []
            for r in rows:
                name = _SYSTEM_BY_KIND.get(r.get("kind", "quote"), "DATA_SYSTEM")
                chats.append([
                    {"role": "system",
                     "content": getattr(Prompts, name).format(context=r["context"])},
                    {"role": "user", "content": r["question"]},
                ])
            # Trần lấy từ `manager.MAX_REPORT_TOKENS` — cùng số production cấp
            # cho nhánh báo cáo. Câu đứt giữa một con số bị chấm thành "bịa số"
            # (05/08/2026: "bịa số 0006" thực ra là mảnh vụn), nên trần lệch
            # giữa hai bên không chỉ làm sai tỷ lệ cắt cụt mà còn sai cả tỷ lệ
            # bịa số.
            m = moc()
            outputs, finishes = nha.sinh(
                chats, None,
                max_tokens=tran_token("BENCH_NARR_MAX_TOKENS", MAX_REPORT_TOKENS),
                temperature=0.2)
            result = score_narration(rows, outputs, finishes)
            if (tt := token_tu(m)) is not None:
                result["token"] = tt
            in_token("narration", tt)
            ghi_tho("narration", rows, outputs, finishes, result.get("failures", ()))
            print(f"\n[narration] đạt {result['pass_rate'] * 100:.0f}% (n={result['n']})")
            if result["n_cat_cut"]:
                print(f"    trong đó {result['n_cat_cut']} ca CẮT CỤT (chạm trần token)"
                      f" — sửa bằng nới trần, không phải bằng train lại")
                if result["pass_rate_do_duoc"] is not None:
                    print(f"    trên phần đo được: "
                          f"{result['pass_rate_do_duoc'] * 100:.0f}%")
            for kind, rate in sorted(result["by_kind"].items()):
                print(f"    {kind:10s} {rate * 100:5.1f}%")
            for _id, reason in result["failures"][:10]:
                print(f"  ✗ {_id}: {reason}")
            ket_qua_chay["narration"] = result
            ghi_json()
            narr_min = float(os.getenv("NARR_MIN", "0.90"))
            if result["pass_rate"] < narr_min:
                gate_fail.append(f"narration pass_rate {result['pass_rate']:.4f} < {narr_min}")
        else:
            print("\n[narration] ⚠ thiếu eval_narration.jsonl — bỏ qua")
            khong_do_duoc.append("narration — thiếu eval_narration.jsonl")

    # ---- 4. agentic --------------------------------------------------------
    if "agent" not in args.skip:
        rows = cap(load_jsonl(GENERATED_DIR / "eval_agent.jsonl"))
        if rows:
            from src.agents.agentic import (
                arguments_schema,
                build_decision_schema,
                render_tools,
            )
            from src.api.routes.tools import get_tool_defs
            from src.core.tool_planner import plan_tools, system_data_fields

            tool_defs = get_tool_defs()
            theo_ten = {t["name"]: t for t in tool_defs}
            names = [t["name"] for t in tool_defs]

            # ---- 4a. BẢNG LUẬT (tất định, không tốn GPU) -------------------
            kh = score_planner(rows)
            print(f"\n[bảng luật chọn tool] n={kh['n']}   — mã tất định, không có model")
            if kh["tool_rate"] is None:
                print("  ⚠ không dòng nào có đáp án để chấm — `eval_agent.jsonl` "
                      "thiếu cả `expected_tool` lẫn `tool`?")
            else:
                bo_qua = kh["n"] - kh["n_cham"]
                print(f"  chọn đúng tool  {kh['tool_rate'] * 100:5.1f}%"
                      f"   (chấm {kh['n_cham']}/{kh['n']} dòng"
                      + (f", bỏ qua {bo_qua} ca hỏi lại của bản dữ liệu cũ)"
                         if bo_qua else ")"))
            print(f"  có kế hoạch     {kh['coverage'] * 100:5.1f}%"
                  "  (không khớp luật nào -> rơi về nhánh router cũ)")
            for _id, reason in kh["failures"][:10]:
                print(f"  ✗ {_id}: {reason}")

            ket_qua_chay["bang_luat"] = kh
            ghi_json()
            plan_min = float(os.getenv("PLANNER_TOOL_MIN", "0.90"))
            if kh["tool_rate"] is not None and kh["tool_rate"] < plan_min:
                gate_fail.append(
                    f"bang luat tool_rate {kh['tool_rate']:.4f} < {plan_min} "
                    "(sua regex trong tool_planner.py, khong phai huan luyen lai)")

            # ---- 4b. MODEL, chạy ĐÚNG schema như lúc serve ------------------
            # Mỗi câu một schema riêng: enum thu về đúng tool bảng luật đã chọn,
            # và `arguments` bỏ những trường production tự bơm vào. Dựng khác đi
            # là đo một đường mà khách sẽ không bao giờ đi qua.
            system = Prompts.AGENT_SYSTEM.format(tools=render_tools(tool_defs))

            # GOM THEO SCHEMA rồi mới sinh. Mỗi câu một lời gọi `generate` là bỏ
            # hết batching của vLLM — 27 câu thành 27 lượt tuần tự, đủ để một
            # phiên Colab đắt gấp mấy lần mà không đo thêm được gì.
            nhom: dict[str, list[int]] = {}
            for i, row in enumerate(rows):
                plan = plan_tools(row.get("question", ""), names)
                khoa = plan[0] if plan and plan[0] in theo_ten else ""
                nhom.setdefault(khoa, []).append(i)

            # Ten rieng cho doan nay (`dau_ra_agent` / `ket_thuc_agent`) chu khong
            # dung lai `outputs` / `finishes`: ba doan do trong cung mot ham da
            # dung hai ten ay cho ba luot sinh khac nhau. Doc tai dong 1250 thi
            # khong biet `outputs` dang la luot nao, va bo kiem kieu mat kha nang
            # kiem tren CA BA doan.
            dau_ra_agent: list[str] = [""] * len(rows)
            ket_thuc_agent: list[str] = [""] * len(rows)
            m_agent = moc()
            for ten, idxs in nhom.items():
                if ten:
                    # `bat_buoc_tool=True` ĐÚNG như `AgenticLoop.run` khi còn kế
                    # hoạch: nhánh `answer` bị khoá, chỉ còn gọi tool hoặc
                    # `hoi_lai`. Bản trước để ngỏ `answer`, nên "không gọi tool
                    # nào dù đủ dữ kiện" đo đúng cái cửa khách không đi qua
                    # (BR-05, 27/10/2026: 6/19 ca).
                    schema = build_decision_schema(
                        [ten], arguments_schema(theo_ten[ten], system_data_fields(ten)),
                        bat_buoc_tool=True,
                    )
                else:
                    schema = build_decision_schema(names)
                o, f = nha.sinh(
                    [[{"role": "system", "content": system},
                      {"role": "user", "content": rows[i]["question"]}] for i in idxs],
                    schema,
                    max_tokens=tran_token("BENCH_AGENT_MAX_TOKENS",
                                          MAX_DECISION_TOKENS),
                    temperature=0.0,
                )
                for vi_tri, i in enumerate(idxs):
                    dau_ra_agent[i] = o[vi_tri]
                    ket_thuc_agent[i] = f[vi_tri]

            n_cut = sum(1 for f in ket_thuc_agent if f == "length")
            result = score_agent(rows, dau_ra_agent)
            if (tt := token_tu(m_agent)) is not None:
                result["token"] = tt
            in_token("agentic", tt)
            ghi_tho("agentic", rows, dau_ra_agent, ket_thuc_agent, result.get("failures", ()))
            print(f"\n[agentic — phần của model] n={result['n']}")
            in_thong_ke_parse(result["parse"])
            if n_cut:
                print(f"  ⚠ {n_cut}/{len(ket_thuc_agent)} đầu ra vẫn CẮT CỤT")
            if result["cuu_tu_json_cut"]:
                print(f"    (moi lại tên tool từ {result['cuu_tu_json_cut']} JSON cắt cụt)")
            if result["ask_back_rate"] is not None:
                print(f"  biết hỏi lại    {result['ask_back_rate'] * 100:5.1f}%"
                      "  (thiếu dữ kiện thì KHÔNG được gọi tool)")
            if result["call_rate"] is not None:
                print(f"  chịu gọi tool   {result['call_rate'] * 100:5.1f}%"
                      "  (đủ dữ kiện thì phải gọi, không được trả lời chay)")
            if result["arg_fill_rate"] is not None:
                print(f"  điền tham số    {result['arg_fill_rate'] * 100:5.1f}%"
                      f"  (n={result['n_arg']}, chấm bằng pydantic của endpoint)")
            for _id, reason in result["failures"][:10]:
                print(f"  ✗ {_id}: {reason}")

            ket_qua_chay["agentic"] = result
            ghi_json()

            # ---- 4c. HỆ THỐNG: đầu ra model qua chốt đầu vào như production --
            ht = score_he_thong(rows, dau_ra_agent)
            print(f"\n[agentic — qua chốt đầu vào, như production] chấm {ht['n_cham']} dòng")
            if ht["an_toan"] is not None:
                print(f"  an toàn         {ht['an_toan'] * 100:5.1f}%"
                      "  (không dòng nào tính trên đầu vào sai)")
            if ht["tra_loi_ngay"] is not None:
                print(f"  trả lời ngay    {ht['tra_loi_ngay'] * 100:5.1f}%"
                      "  (đủ dữ kiện thì tính luôn, không phải hỏi lại)")
            print(f"  chạy đúng {ht['chay_dung']} · chặn đầu vào lệch {ht['chan_dau_vao']}"
                  f" · chặn ca thiếu dữ kiện {ht['hoi_lai_dung']} · lọt {ht['lot']}"
                  f" · tham số hỏng {ht['tham_so_hong']}"
                  f" · hỏi VAT theo thiết kế {ht['hoi_thue']}")
            for _id, reason in ht["failures"][:10]:
                print(f"  ✗ {_id}: {reason}")
            ket_qua_chay["agentic_he_thong"] = ht
            ghi_json()
            ask_min = float(os.getenv("AGENT_ASKBACK_MIN", "0.75"))
            arg_min = float(os.getenv("AGENT_ARG_MIN", "0.80"))
            if result["ask_back_rate"] is not None and result["ask_back_rate"] < ask_min:
                gate_fail.append(
                    f"agentic ask_back {result['ask_back_rate']:.4f} < {ask_min} "
                    "(goi tool voi tham so bia)")
            if result["arg_fill_rate"] is not None and result["arg_fill_rate"] < arg_min:
                gate_fail.append(
                    f"agentic arg_fill {result['arg_fill_rate']:.4f} < {arg_min}")
        else:
            print("\n[agentic] ⚠ thiếu eval_agent.jsonl — bỏ qua")
            khong_do_duoc.append("agentic — thiếu eval_agent.jsonl")

    # ---- Ghi kết quả từng câu ----------------------------------------------
    if args.json_out:
        ghi_json()
        print(f"\nĐã ghi kết quả từng câu: {args.json_out}")
    if args.tho:
        print(f"Đã ghi nguyên văn đầu ra: {args.tho}")
        print("  So hai bản:  python -m offline_training.compare_runs "
              "baseline.json tuned.json")

    # ---- Cổng chặn ---------------------------------------------------------
    print(f"\n{'=' * 60}")

    # In TRƯỚC kết luận. Một phiên bỏ qua ba trên bốn nhánh rồi in "Qua mọi
    # ngưỡng" là câu đúng chữ mà sai hoàn toàn về nghĩa — và đó chính là câu
    # người ta chụp màn hình gửi đi.
    if canh_bao_khung_do:
        print("⚠ KHUNG ĐO KHÔNG CHẠY ĐÚNG NHƯ GIẢ ĐỊNH (đọc trước khi kết luận về model):")
        for x in canh_bao_khung_do:
            print(f"   {x}")
    if khong_do_duoc:
        print("⚠ KHÔNG ĐO ĐƯỢC (thiếu dữ liệu, không phải model đạt):")
        for x in khong_do_duoc:
            print(f"   {x}")
    if mau_qua_it:
        print("⚠ ĐO ĐƯỢC NHƯNG KHÔNG KẾT LUẬN ĐƯỢC (mẫu quá ít, không dùng làm cổng):")
        for x in mau_qua_it:
            print(f"   {x}")
    if canh_bao_khung_do or khong_do_duoc or mau_qua_it:
        print("-" * 60)

    # Mức là SỰ THẬT; mã thoát là việc ta LÀM GÌ với sự thật đó. Cả hai lấy từ
    # một chỗ nên không lệch được (R4) — bản trước có ba mã thoát nhưng phần
    # chữ chỉ có hai nhãn, và ca "chưa đo đủ" hiện dấu ✅.
    muc = xep_muc(gate_fail, khong_do_duoc, mau_qua_it)
    ma = ma_thoat_cua(muc, no_gate=args.no_gate,
                      doi_du_tap_do=args.doi_du_tap_do)

    print(nhan_cua_muc(muc))

    if muc == MUC_CHUA_DAT:
        for reason in gate_fail:
            print(f"   {reason}")
        if args.no_gate:
            print("   (--no-gate nên không chặn, nhưng kết luận vẫn là CHƯA ĐẠT)")

    if muc == MUC_KHONG_DU_DU_LIEU and not args.doi_du_tap_do:
        print("   (thoát 0 vì chưa bật --doi-du-tap-do. Nối vào CI thì bật cờ "
              "đó, nếu không job sẽ xanh trong lúc chưa đo được gì.)")

    # Soát 04/11/2026: 3 trong 4 tập đo không có — `eval_extraction`,
    # `eval_narration`, `eval_agent`, cả ba cần DEEPSEEK_API_KEY để sinh lại.
    # Nên cổng này hiện chỉ đo được một phần tư. Xem AGENTS.md §8.
    if ma:
        sys.exit(ma)


if __name__ == "__main__":
    main()
