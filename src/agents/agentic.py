"""
src/agents/agentic.py — vòng lặp agentic: model chọn tool, code chạy tool.

VÌ SAO CẦN (ARCHITECTURE §9)
---------------------------
Trước bản này, router chọn cứng MỘT nhánh rồi gọi LLM đúng một lần. Model chưa
bao giờ được tự quyết định dùng công cụ nào. Câu như "tháng này lãi bao nhiêu,
mặt hàng nào lãi nhất, có nên nhập thêm không" cần ba bước nối tiếp — kiến trúc
một-lần-gọi không làm được.

RANH GIỚI (P1 — quan trọng nhất ở file này)
-------------------------------------------
Model chỉ được làm HAI việc:
  1. chọn tool + điền tham số   (ngôn ngữ tự nhiên -> struct)
  2. viết câu trả lời cuối       (struct -> ngôn ngữ tự nhiên)
MỌI phép tính nằm trong tool tất định. Vòng lặp này không cho model đường nào
để tự tính rồi tuyên bố kết quả: `answer` chỉ được viết sau khi đã có kết quả
tool, và benchmark kiểm tra mọi con số trong answer phải có trong kết quả tool.

CHỐNG CHẠY LOẠN
---------------
- `max_steps` (mặc định 4): trần cứng số lần gọi tool.
- Lặp lại đúng (tool, arguments) đã gọi -> chặn ngay, trả lỗi vào bước sau để
  model đổi hướng thay vì quay vòng tới hết trần.
- Guided decoding ép đúng cấu trúc quyết định -> không có "JSON hỏng nên bỏ lượt".
- Tool lỗi KHÔNG làm sập vòng: lỗi đi vào observation, model có cơ hội hỏi lại
  người dùng.

KẾ HOẠCH TOOL TẤT ĐỊNH (05/08/2026)
-----------------------------------
Bổ sung `planner`: một hàm luật quyết định trước sẽ chạy tool nào, theo thứ tự
nào (`core/tool_planner.py`). Có kế hoạch thì enum `tool` trong JSON Schema bị
thu về ĐÚNG MỘT tên cho mỗi bước — nên việc "chọn sai tool" không còn là thứ
model có thể làm, chứ không phải thứ ta dặn nó đừng làm. Đó là khác biệt giữa
ràng buộc ở tầng sampling và lời khuyên trong prompt.

Hết kế hoạch thì schema thu tiếp về CHỈ CÒN `answer`: model bắt buộc viết kết
luận từ những gì đã quan sát được, không đi lang thang thêm.

Không có `planner` (hoặc luật không khớp câu nào) thì mọi thứ chạy y như cũ:
model tự chọn trong toàn bộ danh mục.

`data_provider` giải quyết vế còn lại: `report` và `inventory_audit` cần dữ liệu
mà model không có. Thiếu nguồn thì vòng lặp DỪNG và nói thẳng là chưa có dữ
liệu — thà vậy còn hơn để model điền `arguments` bằng số nó tự nghĩ ra.
"""

from __future__ import annotations

import inspect
import json
import logging
from typing import Any, Callable, Optional

from src.core.prompts import Prompts
from src.core.sanitize import CHUOI_BI_AN, che_cho_model
from src.core.serving import DemSinh
from src.core.utils import extract_json_block, loai_loi

logger = logging.getLogger("projecta.agents.agentic")

DEFAULT_MAX_STEPS = 4

# Trần token cho MỘT quyết định agentic. Hằng số chứ không phải số viết tại chỗ:
# `offline_training/benchmark_v3.py` import chính biến này làm mặc định, nên hai
# bên không lệch được nữa (P4).
#
# Vì sao phải khoá lại (15/08/2026): benchmark đo ở 1024 trong khi production
# cấp 700. Số đo được vì thế LẠC QUAN HƠN thứ khách nhận — sai đúng chiều nguy
# hiểm, vì nó khiến ta ship một thứ đã đo "đạt" mà thực tế cắt cụt nhiều hơn.
MAX_DECISION_TOKENS = 1024
# Kết quả tool dài hơn mức này bị cắt trước khi đưa lại vào prompt: bảng xếp
# hạng 100 mặt hàng ăn hết ngân sách ngữ cảnh mà model chỉ cần vài dòng đầu.
MAX_OBSERVATION_CHARS = 3000


def arguments_schema(tool_def: dict, bo_truong: tuple[str, ...] = ()) -> dict[str, Any]:
    """
    Schema cho `arguments`, BỎ những trường hệ thống tự cấp.

    Vì sao phải bỏ chứ không chỉ ghi đè sau: để trống `arguments` thì model ngồi
    viết ra nguyên mảng `sales` cho `report` — thứ `data_provider` vứt đi ngay
    sau đó. Ở benchmark đó là lãng phí token; ở production nó là ngõ cụt, vì
    mảng dài làm JSON chạm trần token, cắt cụt, `_parse` trả None, vòng lặp gãy
    và người dùng nhận "tôi chưa hoàn thành được yêu cầu này".

    Tức là ta bắt model bịa dữ liệu, rồi vứt đi, rồi hỏng vì chính việc bịa đó.

    `additionalProperties: False` LÀ PHẦN LÀM CHO VIỆC BỎ CÓ HIỆU LỰC (15/08/2026).

    Bản đầu chỉ lọc `properties` rồi dừng — mà JSON Schema mặc định CHO PHÉP
    trường lạ. Grammar vì thế vẫn ký giấy phép cho đúng trường ta vừa bỏ, nên
    việc bỏ chỉ đổi phần tài liệu chứ không đổi phần ràng buộc. Nói cách khác:
    hàm này mô tả một lớp phòng thủ chưa từng tồn tại.

    Phiên đo 15/08 cho thấy tận mắt. `report` bỏ `sales`/`expenses`, model vẫn ra:

        {"tool": "report", "arguments": {"granularity": "half_year",
         "sales": [{"date": "2025-04-15", "revenue": 45000000, ...}],
         "margin": 10, "margin": 15, "margin": 20, "m

    `sales` nằm đó dù đã bị bỏ, và `margin` lặp ba lần — khoá trùng chỉ lọt được
    khi object không bị đóng. 7/12 câu nhóm này chạm trần token, 7/19 đầu ra
    không đọc được thành JSON. Đúng ngõ cụt đoạn trên mô tả, chỉ là nó xảy ra
    thật chứ không phải giả định.

    CHỈ đóng ở TẦNG NGOÀI. `$defs` (SurchargeIn, PricingRuleIn...) để mở: đó là
    những trường người dùng khai thật, siết thêm là chặn dữ liệu hợp lệ.

    `$defs` phải mang theo: schema pydantic dùng `$ref` trỏ vào đó, bỏ lại thì
    grammar gãy ngay lúc dựng.
    """
    goc = tool_def.get("input_schema") or {}
    props = {
        ten: mo_ta
        for ten, mo_ta in (goc.get("properties") or {}).items()
        if ten not in bo_truong
    }
    out: dict[str, Any] = {
        "type": "object",
        "properties": props,
        "additionalProperties": False,
    }
    buoc = [r for r in (goc.get("required") or []) if r not in bo_truong]
    if buoc:
        out["required"] = buoc
    if "$defs" in goc:
        out["$defs"] = goc["$defs"]
    return out


def build_decision_schema(
    tool_names: list[str],
    arg_schema: dict[str, Any] | None = None,
    bat_buoc_tool: bool = False,
) -> dict[str, Any]:
    """
    JSON Schema cho MỘT quyết định của agent — đưa vào guided_json.

    Hai nhánh `anyOf`, MỖI NHÁNH LÀ MỘT OBJECT ĐÓNG ĐỦ (`properties`, `required`,
    `additionalProperties: False`): gọi-tool / trả-lời (hoặc hỏi-lại). Grammar
    không cho model xuất nửa vời — vừa gọi tool vừa tuyên bố đáp án — vì không
    nhánh nào khai cả hai trường. Không cần `not`.

    VÌ SAO KHÔNG CÒN `oneOf` + `not` + `properties` Ở GỐC (26/10/2026). Bản trước
    đặt `properties`/`additionalProperties` ở gốc và `oneOf` với `not` đứng
    cạnh. JSON Schema hiểu đúng, `jsonschema` kiểm đúng, nhưng xgrammar — backend
    grammar mặc định của vLLM 0.11 — dựng grammar từ các nhánh `oneOf` và BỎ QUA
    các khoá đứng cạnh, nên mỗi nhánh thành "object bất kỳ có đủ khoá bắt buộc".
    Đo trên Colab bằng chính lược đồ này: grammar nhận `{"thought", "answer"}` và
    nhận cả "vừa gọi tool vừa hỏi lại". vLLM không cảnh báo gì vì nó coi lược đồ
    là xgrammar hỗ trợ được. Hậu quả đo được ở BR-04: câu soát hoá đơn có kế
    hoạch ["vat"], `tool_calls=0`, `asked_back=False` — model đi qua đúng cái
    nhánh `answer` mà grammar được cho là đã khoá, năm lần trên năm.
    `test_luoc_do_quyet_dinh_khong_dat_khoa_canh_anyOf` giữ hình dạng này.

    `arg_schema` (tuỳ chọn): ràng buộc `arguments` khi đã biết chắc tool nào sẽ
    chạy — xem `arguments_schema`.

    `bat_buoc_tool`: thay nhánh `answer` tự do bằng `hoi_lai` — model vẫn hỏi
    lại được khi THIẾU THAM SỐ, nhưng không còn cửa nào để trả về một con số
    nó tự tính.

    Cấm tiệt cả hai là sai, và có test giữ điều đó
    (`test_van_hoi_lai_duoc_khi_thieu_tham_so`): "tính thuế giúp tôi" không kèm
    số tiền mà bị ép gọi `vat` thì model phải BỊA `stated_total`. Như vậy chỉ là
    đổi một lỗi R1 (tự nhẩm kết quả) lấy một lỗi R1 khác (bịa đầu vào) — mà lỗi
    sau còn tệ hơn vì con số bịa đi qua tool nên trông như "có nguồn".

    Nên chia đôi: có đủ tham số -> gọi tool; thiếu -> `hoi_lai`. Cái không còn
    tồn tại là nhánh thứ ba: tự tính rồi tuyên bố đáp án.

    Vì sao cần: khi `plan_tools` đã chọn tool bằng luật tất định thì việc gọi
    tool KHÔNG còn là lựa chọn của model. Để ngỏ nhánh `answer` là để ngỏ đúng
    cái cửa mà nó đi qua. Phiên 23/08/2026, câu soát hoá đơn có kế hoạch
    ["vat"] nhưng `tool_calls=0`: model tự nhẩm 5.000.000+500.000=5.500.000 rồi
    so với 6.500.000 trong đầu. Lần đó ra số ĐÚNG — và đó mới là chỗ nguy, vì
    một con số model tự tính thì lần sau sai cũng không có gì báo. AGENTS.md R1
    nói số tài chính phải ra từ tool tất định, không phải từ phép nhẩm của model.

    Chốt chặn neo số liệu (`guard_answer`) KHÔNG bắt được ca này: nó chỉ chạy
    khi CÓ `grounding_ctx`, mà `grounding_ctx` lấy từ `observations` — không gọi
    tool thì không có quan sát nào, nên không có gì để đối chiếu và nó bỏ qua.
    Hai chốt chặn cùng hở một chỗ.
    """
    args = dict(arg_schema) if arg_schema else {"type": "object"}

    # `$defs` phải NÂNG LÊN GỐC. `$ref: "#/$defs/SaleLineIn"` là con trỏ tính từ
    # gốc TÀI LIỆU, không phải từ object chứa nó — để nguyên trong `arguments`
    # thì grammar đi tìm ở gốc, không thấy, và gãy lúc dựng chứ không phải lúc
    # sinh. Loại lỗi nổ ở phút 20 của phiên Colab.
    defs = args.pop("$defs", None)

    thought = {"type": "string", "maxLength": 400}
    goi_tool = {
        "type": "object",
        "properties": {
            "thought": thought,
            "tool": {"type": "string", "enum": tool_names},
            "arguments": args,
        },
        "required": ["thought", "tool", "arguments"],
        "additionalProperties": False,
    }
    if bat_buoc_tool:
        # `hoi_lai` NGẮN và tên trường nói đúng công dụng: chỗ này để hỏi, không
        # phải để trả lời. Nhánh đóng, nên grammar không sinh nổi một quyết định
        # mang theo kết quả tự tính.
        ket = {
            "hoi_lai": {
                "type": "string",
                "maxLength": 300,
                "description": "Chỉ dùng khi THIẾU tham số bắt buộc: hỏi người dùng "
                               "cung cấp thêm. Không đặt kết quả tính toán vào đây.",
            },
        }
    else:
        ket = {"answer": {"type": "string", "maxLength": 2000}}
    nhanh_ket = {
        "type": "object",
        "properties": {"thought": thought, **ket},
        "required": ["thought", *ket],
        "additionalProperties": False,
    }
    # Gốc CHỈ có `anyOf` (+ `$defs`). Đặt thêm khoá nào cạnh `anyOf` ở gốc là mở
    # lại đúng lỗ ở docstring: xgrammar bỏ qua chúng mà không báo.
    schema: dict[str, Any] = {"anyOf": [goi_tool, nhanh_ket]}
    if defs:
        schema["$defs"] = defs
    return schema


def cac_truong_quyet_dinh(schema: dict[str, Any]) -> dict[str, Any]:
    """Hợp `properties` của mọi nhánh — để đọc lược đồ mà không phải biết hình dạng."""
    gop: dict[str, Any] = {}
    for nhanh in schema.get("anyOf") or [schema]:
        gop.update(nhanh.get("properties") or {})
    return gop


def build_answer_schema() -> dict[str, Any]:
    """
    Schema chỉ-được-trả-lời — dùng khi kế hoạch tool đã chạy hết.

    Không phải để tiết kiệm bước. Đến đây mọi con số cần thiết đã nằm trong
    observation; cho model gọi thêm tool nữa chỉ mở đường cho nó đi tìm một con
    số vừa ý hơn.
    """
    return {
        "type": "object",
        "properties": {
            "thought": {"type": "string", "maxLength": 400},
            "answer": {"type": "string", "maxLength": 2000},
        },
        "required": ["thought", "answer"],
        "additionalProperties": False,
    }


def render_tools(tool_defs: list[dict]) -> str:
    """
    Danh mục tool cho prompt — dẫn xuất từ manifest, không viết tay (P4).

    GIẤU TRƯỜNG HỆ THỐNG CẤP, cùng danh sách mà `arguments_schema` dùng.

    Trước 15/08/2026 hàm này đọc `input_schema` ĐẦY ĐỦ, nên prompt quảng cáo
    đúng những trường bị gạch tên ở tầng lược đồ:

        - report: ...
            tham số: granularity, periods_back, top_n, sales, expenses
        - inventory_audit: ...
            tham số: lines*, warehouse, period_start, period_end

    `sales`, `expenses`, `lines` do `data_provider` bơm vào từ nguồn tất định.
    Ta vừa bảo model "phải điền `lines`" — dấu * còn nói là BẮT BUỘC — vừa định
    dùng grammar cấm nó điền. Hai hàm đọc cùng một nguồn mà trả lời trái nhau.

    Phiên đo 15/08 cho thấy vế nào thắng: model làm đúng lời prompt dặn, viết ra
    nguyên mảng `sales`, phình tới trần token, cắt cụt, `_parse` trả None, vòng
    lặp gãy — 7/12 câu nhóm `report`. Grammar đã không chặn được (backend giải
    mã bỏ qua `additionalProperties`), nên lời dặn là thứ duy nhất model nghe.

    Sửa ở đây KHÔNG phụ thuộc backend: không quảng cáo thì không bị xui viết.
    """
    from src.core.tool_planner import system_data_fields

    lines = []
    for tool in tool_defs:
        schema = tool.get("input_schema") or {}
        props = schema.get("properties") or {}
        bo = set(system_data_fields(tool["name"]))
        required = set(schema.get("required") or []) - bo
        hien = [n for n in list(props) if n not in bo][:12]
        fields = ", ".join(f"{name}{'*' if name in required else ''}" for name in hien)
        # Chú thích dấu * chỉ in khi CÓ dấu *. Dạy model một quy ước nó không
        # dùng tới, trên chỗ đắt nhất của prompt, là trả tiền để gây nhiễu.
        chu_thich = "   (* = bắt buộc)" if required & set(hien) else ""
        lines.append(
            f"- {tool['name']}: {tool.get('description', '').strip()}\n"
            f"    tham số: {fields or '(không có — hệ thống tự cấp dữ liệu)'}{chu_thich}"
        )
    return "\n".join(lines)


class AgenticLoop:
    """
    Vòng suy nghĩ - hành động - quan sát.

    `tool_runner(name, arguments) -> dict` do bên gọi cung cấp: ở Brain nó gọi
    thẳng hàm Python của /tools (không đi qua HTTP nội bộ — cùng process, gọi
    thẳng vừa nhanh vừa không cần token).
    """

    def __init__(
        self,
        manager,
        tool_defs: list[dict],
        tool_runner: Callable[[str, dict], Any],
        max_steps: int = DEFAULT_MAX_STEPS,
        planner: Optional[Callable[[str, list[str]], list[str]]] = None,
        data_provider: Optional[Callable[[str, dict], Any]] = None,
    ):
        self.manager = manager
        self.tool_defs = tool_defs
        self.tool_runner = tool_runner
        self.max_steps = max_steps
        # Chọn tool bằng luật. None = giữ hành vi cũ (model tự chọn).
        self.planner = planner
        # Bơm dữ liệu hệ thống vào `arguments`. Trả (arguments, thiếu_gì|None).
        self.data_provider = data_provider
        self._names = [t["name"] for t in tool_defs]

    def _system(self) -> str:
        return Prompts.AGENT_SYSTEM.format(tools=render_tools(self.tool_defs))

    @staticmethod
    def _parse(raw: str) -> Optional[dict]:
        """Bóc quyết định. Guided decoding lo cấu trúc; đây là lưới an toàn."""
        obj, _err = extract_json_block(raw or "")
        return obj if isinstance(obj, dict) else None

    def _arg_schema(self, ten_tool: str) -> Optional[dict[str, Any]]:
        """
        Ràng buộc `arguments` cho tool sắp chạy — bỏ trường hệ thống tự cấp.

        Trả None khi không tìm thấy định nghĩa tool: thà để `arguments` tự do
        còn hơn dựng một grammar sai rồi chặn mọi câu trả lời.
        """
        from src.core.tool_planner import system_data_fields

        for t in self.tool_defs:
            if t.get("name") == ten_tool:
                return arguments_schema(t, system_data_fields(ten_tool))
        return None

    @staticmethod
    async def _maybe_await(value: Any) -> Any:
        """
        Cho phép `tool_runner`/`data_provider` là hàm thường HOẶC async.

        `run_tool` bên `routes/tools.py` là async (nó await handler của endpoint),
        còn test dùng lambda đồng bộ. Bắt cả hai ở đây rẻ hơn nhiều so với ép mọi
        chỗ gọi phải giống nhau.
        """
        return await value if inspect.isawaitable(value) else value

    async def run(self, question: str, history: list[dict] | None = None) -> dict:
        """
        Chạy tới khi model đưa `answer` hoặc chạm trần bước.

        Trả {answer, steps[], tool_calls, hit_limit, dem_sinh} — `steps` là vết
        đầy đủ, dùng cho xAI ("vì sao ra kết quả này") và cho ai_metrics_log.
        `dem_sinh` cộng số token của MỌI lần gọi model trong vòng (#16) — một
        bộ đếm riêng cho mỗi lần `run`, nên hai request đồng thời không lẫn số.
        """
        dem = DemSinh()
        out = await self._run(question, history, dem)
        out["dem_sinh"] = dem
        return out

    async def _run(self, question: str, history: list[dict] | None, dem: DemSinh) -> dict:
        full_schema = build_decision_schema(self._names)
        answer_schema = build_answer_schema()
        system = self._system()
        steps: list[dict] = []
        called: set[str] = set()
        observations: list[dict] = []
        transcript = list(history or [])
        user_turn = question

        # Kế hoạch tất định. Rỗng -> model tự chọn như trước.
        plan = list(self.planner(question, self._names)) if self.planner else []
        co_ke_hoach = bool(plan)
        if co_ke_hoach:
            logger.info("Agentic: kế hoạch tool tất định %s", plan)

        for step_no in range(1, self.max_steps + 1):
            # Ràng buộc ở tầng SAMPLING, không phải trong prompt: còn kế hoạch
            # thì enum chỉ có một tên; hết kế hoạch thì chỉ còn `answer`.
            if plan:
                # `bat_buoc_tool=True` khớp với đúng câu ở trên: "còn kế hoạch
                # thì enum chỉ có một tên". Trước 23/08/2026 chỗ này vẫn để ngỏ
                # nhánh `answer`, nên câu chữ và grammar nói hai điều khác nhau
                # — và model đi theo grammar.
                schema = build_decision_schema(
                    [plan[0]], self._arg_schema(plan[0]), bat_buoc_tool=True
                )
            elif co_ke_hoach:
                schema = answer_schema
            else:
                schema = full_schema

            raw = dem.cong(await self.manager.generate_chat(
                system=system,
                user=user_turn,
                # Trần không phải cách sửa gốc: nguyên nhân là `arguments_schema`
                # thiếu `additionalProperties` nên model viết được mảng dài vô
                # hạn. Sửa xong chỗ đó thì 1024 là dư dả, không phải vừa đủ.
                max_new_tokens=MAX_DECISION_TOKENS,
                temperature=0.1,
                json_schema=schema,
                history=transcript,
            ))
            decision = self._parse(raw)

            if decision is None:
                logger.warning("Agentic: không đọc được quyết định ở bước %d", step_no)
                steps.append({"step": step_no, "error": "quyết định không đọc được"})
                break

            # --- model xin thêm tham số (chỉ có ở bước còn kế hoạch) ---
            if decision.get("hoi_lai"):
                steps.append({
                    "step": step_no,
                    "thought": decision.get("thought", ""),
                    "answer": decision["hoi_lai"],
                    "hoi_lai": True,
                })
                return {
                    "answer": decision["hoi_lai"],
                    "steps": steps,
                    "tool_calls": len([s for s in steps if "tool" in s]),
                    "hit_limit": False,
                    "plan": plan,
                    "observations": observations,
                    # `_run_agentic` đọc cờ này để đặt `metric.asked_back`.
                    "data_missing": True,
                }

            # --- backstop cho grammar: còn kế hoạch thì KHÔNG được kết luận ---
            # Ở tầng sampling `answer` đã bị bỏ khỏi lược đồ (xem trên), nên nhánh
            # này chỉ chạy khi backend KHÔNG thực thi grammar (thiếu guided
            # decoding, hoặc phiên bản vLLM đọc lược đồ khác bản đã đo). Khi đó
            # model tự kết luận mà chưa gọi tool nào: `observations` rỗng nên
            # `guard_answer` không có gì để đối chiếu và câu trả lời đi thẳng ra
            # khách. Không nhận; coi như một bước hỏng và nhắc lại kế hoạch.
            if plan and decision.get("answer") and not decision.get("hoi_lai"):
                logger.warning(
                    "Agentic: model kết luận khi còn kế hoạch %s — từ chối", plan
                )
                steps.append({
                    "step": step_no,
                    "error": f"kết luận khi còn tool chưa chạy: {plan[0]}",
                })
                # NỐI lời nhắc vào `user_turn`, KHÔNG gán đè. `user_turn` mới chỉ vào
                # `transcript` ở cuối một bước gọi tool; gán đè ở đây làm câu hỏi gốc
                # của khách (hoặc kết quả tool của bước trước) biến khỏi ngữ cảnh, và
                # model phải tự điền tham số tool mà không biết khách hỏi gì. Phát hiện
                # bởi review độc lập 12/11/2026 (PR #32 bản đầu gán đè).
                user_turn = (
                    f"{user_turn}\n\n"
                    f"[Nhắc] Chưa được trả lời. Phải gọi tool '{plan[0]}' trước, rồi "
                    f"mới kết luận từ KẾT QUẢ TOOL."
                )
                continue

            # --- model kết luận ---
            if decision.get("answer"):
                steps.append({
                    "step": step_no,
                    "thought": decision.get("thought", ""),
                    "answer": decision["answer"],
                })
                return {
                    "answer": decision["answer"],
                    "steps": steps,
                    "tool_calls": len([s for s in steps if "tool" in s]),
                    "hit_limit": False,
                    "plan": plan,
                    "observations": observations,
                }

            # --- model gọi tool ---
            name = decision.get("tool")
            args = decision.get("arguments") or {}

            # Bơm dữ liệu hệ thống TRƯỚC khi chạy. Thiếu nguồn thì dừng hẳn: để
            # model đi tiếp nghĩa là để nó tự nghĩ ra doanh thu rồi hệ thống tính
            # toán nghiêm túc trên số bịa (xem tool_planner.py).
            # `isinstance` ở đây không phải nghi ngờ `self._names` chứa gì — nó là
            # chỗ duy nhất thu hẹp `name` từ `Any | None` (model điền) về `str`,
            # để bộ kiểm kiểu bắt được nếu có ai truyền `name` xuống một hàm
            # khác mà không qua cổng này.
            if (isinstance(name, str) and name in self._names
                    and self.data_provider is not None):
                args, thieu = await self._maybe_await(self.data_provider(name, args))
                if thieu:
                    logger.info("Agentic: dừng vì thiếu dữ liệu cho %s", name)
                    steps.append({"step": step_no, "tool": name, "data_missing": thieu})
                    return {
                        "answer": thieu,
                        "steps": steps,
                        "tool_calls": len([s for s in steps if "observation" in s]),
                        "hit_limit": False,
                        "plan": plan,
                        "observations": observations,
                        "data_missing": True,
                    }

            if not isinstance(name, str) or name not in self._names:
                observation = {"error": f"không có tool tên '{name}'"}
            else:
                signature = f"{name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
                if signature in called:
                    observation = {
                        "error": "đã gọi tool này với đúng tham số này rồi. "
                                 "Đổi tham số, đổi tool, hoặc trả lời/hỏi lại người dùng."
                    }
                else:
                    called.add(signature)
                    try:
                        observation = await self._maybe_await(self.tool_runner(name, args))
                        observations.append({"tool": name, "result": observation})
                    except Exception as exc:      # tool lỗi -> vào observation
                        logger.warning("Agentic: tool %s lỗi: %s", name, loai_loi())
                        observation = {"error": f"tool lỗi: {exc}"}

            # Bước theo kế hoạch đã chạy xong -> gạch khỏi danh sách. Chỉ gạch khi
            # ĐÚNG tool đầu kế hoạch, để một lượt hỏng không làm trôi cả kế hoạch.
            if plan and name == plan[0]:
                plan.pop(0)

            # Tên hàng, tên đối tác, tên nhà xe trong kết quả là chuỗi người ngoài đặt (#185). `observations` và `steps` giữ bản gốc.
            obs_text = json.dumps(che_cho_model(observation), ensure_ascii=False, default=str)
            if CHUOI_BI_AN in obs_text:
                logger.warning("Agentic: kết quả tool %s có chuỗi giống chỉ dẫn, đã ẩn khỏi mô hình", name)
            if len(obs_text) > MAX_OBSERVATION_CHARS:
                obs_text = obs_text[:MAX_OBSERVATION_CHARS] + " …(đã cắt bớt)"

            steps.append({
                "step": step_no,
                "thought": decision.get("thought", ""),
                "tool": name,
                "arguments": args,
                "observation": observation,
            })

            # Lượt tiếp: đưa quyết định vừa rồi + kết quả vào đúng khe hội thoại
            transcript.append({"role": "user", "content": user_turn})
            transcript.append({
                "role": "assistant",
                "content": json.dumps(
                    {k: decision.get(k) for k in ("thought", "tool", "arguments")},
                    ensure_ascii=False,
                ),
            })
            user_turn = f"KẾT QUẢ TOOL {name}:\n{obs_text}"

        # --- chạm trần: KHÔNG bịa kết luận ---
        logger.info("Agentic: chạm trần %d bước", self.max_steps)
        return {
            "answer": (
                "Tôi chưa hoàn thành được yêu cầu này trong số bước cho phép. "
                "Bạn tách nhỏ câu hỏi giúp tôi, hoặc nói rõ cần con số nào trước."
            ),
            "steps": steps,
            "tool_calls": len([s for s in steps if "tool" in s]),
            "hit_limit": True,
            "plan": plan,
            "observations": observations,
        }


__all__ = [
    "AgenticLoop",
    "arguments_schema",
    "build_answer_schema",
    "build_decision_schema",
    "render_tools",
    "DEFAULT_MAX_STEPS",
]
