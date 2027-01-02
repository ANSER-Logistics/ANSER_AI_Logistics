"""
make_n8n_pairs.py — BƯỚC 4 pipeline v3: data sinh workflow n8n từ template THẬT.

NGUỒN: 32 workflow của Body (data/n8n_templates/) + 4 workflow logistics viết
tay (workflows/logistics/). Đáp án là workflow ĐANG CHẠY THẬT — không phải
teacher bịa (khác hẳn module_c cũ vốn để DeepSeek tự sáng tác n8n JSON).

Mỗi cặp: user = "YÊU CẦU: ...\nKẾ HOẠCH: ..." (đúng format coder.py dựng lúc
runtime — P4), assistant = workflow đã lọc qua validate_workflow(). Node bị
chặn (code/executeCommand/ssh) thay bằng noOp giữ nguyên luồng — model chỉ
được học node được phép sinh.

CHẠY (không cần GPU/API):
  python offline_training/make_n8n_pairs.py
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from offline_training.dgen_common import GENERATED_DIR, load_jsonl  # noqa: F401

TEMPLATE_DIRS = [ROOT / "data" / "n8n_templates", ROOT / "workflows" / "logistics"]
# Toàn bộ template vào TẬP TRAIN. Bộ eval n8n nay do `make_n8n_eval.py` sinh
# riêng, không cắt khỏi đây nữa.
#
# Vì sao đổi: cắt 5 trên 32 template làm eval khiến CẢ HAI đầu quá nhỏ. n=5 cho
# khoảng Wilson ~48%–100% — model hoàn hảo và model tung đồng xu ra hai con số
# không phân biệt được. Mà muốn n đủ để chặn (>=20) thì tập train còn 12 mẫu.
# Không có cách chia nào cứu được 32 template.
#
# Thoát ra được vì chỗ chấm điểm n8n KHÔNG dùng đáp án mẫu: nó chạy
# `validate_workflow()` trên đầu ra của model. Bộ eval chỉ cần ĐỀ BÀI, mà đề bài
# thì viết mới được. Nhờ vậy train tăng 25 -> 30 và eval tăng 5 -> 34.
N_EVAL = 0
MAX_NODES = 12       # khớp maxItems của build_workflow_schema()
MAX_ANSWER_CHARS = 7_000   # vượt là vượt ngân sách sequence khi train


def _stage_catalog_dir() -> Path:
    """
    Gộp mọi template vào MỘT thư mục rồi trỏ N8N_TEMPLATES_DIR vào đó.

    validate_workflow() đọc catalog qua env var (một nguồn duy nhất) — muốn
    validate được workflow logistics (có node gmail/respondToWebhook không nằm
    trong 32 template Body) thì catalog phải quét được cả hai thư mục.
    """
    staging = GENERATED_DIR / "_catalog"
    staging.mkdir(parents=True, exist_ok=True)
    for src_dir in TEMPLATE_DIRS:
        if not src_dir.is_dir():
            continue
        for f in src_dir.glob("*.json"):
            shutil.copy2(f, staging / f"{src_dir.name}__{f.name}")
    os.environ["N8N_TEMPLATES_DIR"] = str(staging)
    return staging


def wrap_as_answer(data: dict, fallback_name: str):
    """
    Workflow n8n dạng export gốc ({name, nodes, connections, ...}) -> envelope
    `create_workflow` mà model phải sinh, node bị chặn thay bằng noOp.

    Dùng chung với build_dataset_v3 (module_c của tập v2 cũng ở dạng export
    gốc này) — một chỗ sửa, hai nơi đổi theo (P4).

    Trả (answer | None, lý_do_bỏ_qua).
    """
    from src.core.workflow_schema import BLOCKED_NODE_TYPES, _sanitize_example_node, sua_lich_ngay

    nodes = data.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return None, "không có nodes"
    if len(nodes) > MAX_NODES:
        return None, f"{len(nodes)} node > {MAX_NODES} (maxItems của schema sinh)"

    cleaned = []
    for raw in nodes:
        if not isinstance(raw, dict):
            return None, "node không phải object"
        node = _sanitize_example_node(raw)
        if node["type"] in BLOCKED_NODE_TYPES:
            node["type"] = "n8n-nodes-base.noOp"
            node["typeVersion"] = 1
            node["parameters"] = {}
        cleaned.append(node)

    # Mẫu cũ viết "mỗi ngày 20h" bằng `hours`/24 kèm giờ: dạy nguyên văn là dạy lịch chạy sai (#415).
    return sua_lich_ngay({
        "action": "create_workflow",
        "name": data.get("name") or fallback_name,
        "payload": {"nodes": cleaned, "connections": data.get("connections", {})},
    })[0], None


def build_pair_from_template(path: Path, data: dict):
    """Trả (pair | None, lý_do_bỏ_qua). Import src SAU khi env đã set."""
    from src.core.workflow_schema import validate_workflow

    answer, reason = wrap_as_answer(data, path.stem)
    if answer is None:
        return None, reason
    cleaned = answer["payload"]["nodes"]

    ok, why = validate_workflow(answer)
    if not ok:
        return None, f"validate_workflow: {why}"

    answer_json = json.dumps(answer, ensure_ascii=False)
    if len(answer_json) > MAX_ANSWER_CHARS:
        return None, f"đáp án {len(answer_json)} ký tự > {MAX_ANSWER_CHARS}"

    # Task + plan tất định từ chính workflow — đúng phân phối planner -> coder
    node_names = [n["name"] for n in cleaned]
    task = f"Dựng workflow n8n \"{answer['name']}\" gồm các bước: {', '.join(node_names)}."
    plan = "[PLAN]\n" + "\n".join(f"{i + 1}. {name}" for i, name in enumerate(node_names))

    return {"_id": path.stem, "task": task, "plan": plan, "answer": answer}, None


def dong_train(system: str, p: dict) -> dict:
    """Một dòng `train_n8n.jsonl` từ một cặp `{_id, task, plan, answer}`. `_source` mặc định "n8n"."""
    return {
        "_id": p["_id"],
        "_source": p.get("_source", "n8n"),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": f"YÊU CẦU: {p['task']}\nKẾ HOẠCH: {p['plan']}"},
            {"role": "assistant", "content": json.dumps(p["answer"], ensure_ascii=False)},
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20260727)
    parser.add_argument("--bo-loc", type=int, default=0, metavar="N",
                        help="thêm N mẫu n8n 'bộ lọc nghiệp vụ' (IF là câu hỏi, nhánh không để trống hoặc có bước riêng; "
                             "make_n8n_bo_loc.py, #91 v5). Mặc định 0: không đổi dataset hiện có")
    parser.add_argument("--v6", type=int, default=0, metavar="N",
                        help="thêm N mẫu n8n cho anser-v6: họ 'lấy -> tính -> IF' và họ 'gửi từng X' "
                             "(make_n8n_v6.py, #91). Mặc định 0: không đổi dataset hiện có")
    args = parser.parse_args()

    _stage_catalog_dir()
    from src.core.workflow_schema import (
        reload_catalog,
        render_examples,
        render_node_catalog,
        validate_workflow,
    )
    reload_catalog()
    from src.core.prompts import Prompts

    # System prompt dựng đúng như coder.py lúc runtime (P4)
    system = Prompts.CODER_SYSTEM.format(
        tools=render_node_catalog(), example=render_examples()
    )

    pairs, skipped = [], []
    for src_dir in TEMPLATE_DIRS:
        if not src_dir.is_dir():
            continue
        for path in sorted(src_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:
                skipped.append((path.stem, f"JSON lỗi: {exc}"))
                continue
            pair, reason = build_pair_from_template(path, data)
            if pair is None:
                skipped.append((path.stem, reason))
            else:
                pairs.append(pair)

    if args.bo_loc:
        from offline_training.make_n8n_bo_loc import sinh
        from src.core.workflow_schema import get_node_catalog
        for m in sinh(get_node_catalog(), args.bo_loc):
            ok, why = validate_workflow(m["answer"])
            if ok:
                pairs.append(m)
            else:
                skipped.append((m["_id"], f"validate_workflow: {why}"))

    if args.v6:
        from offline_training.make_n8n_v6 import sinh as sinh_v6
        from src.core.workflow_schema import get_node_catalog as lay_catalog
        for m in sinh_v6(lay_catalog(), args.v6):
            ok, why = validate_workflow(m["answer"])
            if ok:
                pairs.append(m)
            else:
                skipped.append((m["_id"], f"validate_workflow: {why}"))

    rng = random.Random(args.seed)
    rng.shuffle(pairs)
    eval_pairs, train_pairs = pairs[:N_EVAL], pairs[N_EVAL:]

    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    train_path = GENERATED_DIR / "train_n8n.jsonl"
    with open(train_path, "w", encoding="utf-8") as f:
        for p in train_pairs:
            f.write(json.dumps(dong_train(system, p), ensure_ascii=False) + "\n")

    # KHÔNG ghi eval_n8n.jsonl ở đây nữa — `make_n8n_eval.py` sở hữu file đó.
    # Ghi đè nó là xoá 34 đề bằng 0 đề, và benchmark sẽ lặng lẽ bỏ qua cả nhánh.
    if eval_pairs:
        raise AssertionError(
            f"N_EVAL={N_EVAL} nhưng vẫn tách ra {len(eval_pairs)} dòng eval — "
            "kiểm lại, file eval_n8n.jsonl không được ghi từ đây."
        )

    n_v6 = sum(1 for p in train_pairs if p.get("_source") == "n8n_v6")
    if n_v6:
        print(f"  trong đó {n_v6} mẫu v6 (họ 'lấy -> tính -> IF' và 'gửi từng X', #91)")
    n_bl = sum(1 for p in train_pairs if p.get("_source") == "n8n_bo_loc")
    print(f"✓ {train_path} — {len(train_pairs)} cặp train" + (f", trong đó {n_bl} mẫu 'bộ lọc nghiệp vụ' (#91)" if n_bl else ""))
    print("  eval n8n do make_n8n_eval.py sinh riêng (không cắt khỏi tập train)")
    if skipped:
        print(f"\nBỏ qua {len(skipped)} template:")
        for stem, reason in skipped:
            print(f"  - {stem}: {reason}")


if __name__ == "__main__":
    main()
