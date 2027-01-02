"""
src/core/prompts.py — NGUỒN DUY NHẤT cho mọi system prompt.

Bản Ngày 7 — tách prompt theo nhánh router.

THAY ĐỔI SO VỚI BẢN CŨ:
- CONSULT_SYSTEM bị tách thành 3 prompt riêng (GENERAL / RETRIEVAL / DATA_INTERNAL).
  Lý do: SemanticRouter đã phân nhánh TRƯỚC khi gọi model. Việc đưa lại bảng
  "4 loại giao thức" vào prompt khiến model tự phân loại lần nữa và lặp vô hạn.
- Bỏ chỉ thị "Luôn suy luận trong <think>". clean_output() cần thẻ đóng </think>
  mới cắt được; khi model lặp tới hết token budget nó không kịp đóng thẻ, toàn bộ
  nội suy lọt ra ngoài.
- Bỏ câu "Nếu CONTEXT trống hoặc không liên quan" — dạy model chú ý tới context
  rỗng, dẫn tới output kiểu "Context: Không có thông tin cụ thể".
- CODER_SYSTEM thêm few-shot thật + nhắc rõ ràng buộc JSON hay gãy.
"""
from textwrap import dedent

from src.core.utils import hom_nay_vn

# ---------------------------------------------------------------------------
# Luật "KHÔNG TỰ TÍNH" cho hai nhánh trả lời tự do (GENERAL, RETRIEVAL)
# ---------------------------------------------------------------------------
# AGENTS.md R1: LLM không bao giờ tính toán. Bản trước của hai prompt này viết
# NGƯỢC lại ("Có phép tính thì tính ra kết quả cụ thể") — chỗ duy nhất trong repo
# bảo model làm điều R1 cấm, và là đường mà câu hỏi tiền/thuế rơi vào mỗi khi
# không luật nào của `tool_planner` khớp: câu số học thuần ("3 cái giá 120.000
# đồng, chiết khấu 5% thì tổng bao nhiêu"), câu tính thuế thiếu số tiền. Nhánh
# GENERAL còn không có chốt neo số liệu (`grounding_ctx` rỗng) nên con số model
# tự tính đi thẳng ra màn hình chủ doanh nghiệp.
#
# ĐỪNG HỨA THỨ HỆ THỐNG KHÔNG LÀM. Hai nhánh này KHÔNG có công cụ nào chạy:
# `chat.py` tính `plan_tools(...)` TRƯỚC bảng rẽ nhánh, câu nào có kế hoạch tool
# thì đi vòng agentic và không bao giờ tới `answer_general`/`answer_retrieval`.
# Nên luật này nói thật "lượt này bạn không có công cụ", và chỉ hứa duy nhất điều
# có thật: câu tính THUẾ GTGT gửi lại kèm đủ số liệu thì luật chọn tool bắt được
# và chạy `vat` (khoá bằng tests/integration/api/test_prompt_khong_tu_tinh.py).
#
# MỘT định nghĩa (R4): hai prompt cùng nhúng hằng này, không chép tay hai bản.
# KHÔNG được có dấu ngoặc nhọn trong đây — RETRIEVAL_SYSTEM đi qua str.format.
_KHONG_TU_TINH = dedent("""\
    QUY TẮC SỐ TIỀN — KHÔNG TỰ TÍNH:
    - KHÔNG TỰ TÍNH bất kỳ phép tính tiền, thuế, chiết khấu, tổng hay phần trăm
      nào, kể cả phép cộng trừ nhân chia đơn giản. Không đưa ra con số kết quả,
      không ước chừng, không thay số vào công thức.
    - Lượt này bạn không có công cụ nào chạy. Phép tính tiền và thuế phải do
      công cụ tính của hệ thống làm, không phải do bạn.
    - Gặp câu cần phép tính: nói thẳng là bạn không tự tính, rồi HỎI LẠI những
      dữ kiện còn thiếu (số tiền, thuế suất, giá đã gồm VAT hay chưa). Với thuế
      GTGT, mời người dùng gửi lại kèm đủ các dữ kiện đó để hệ thống tính.
    - Được giải thích quy định hoặc công thức bằng lời, và nhắc lại số người
      dùng đã nêu. Không được nêu kết quả của phép tính.
""")


class Prompts:
    SYSTEM_CONTEXT = (
        "You are ANSER Brain, a Retail Automation Architect for Vietnamese SMEs. "
        "Trả lời bằng tiếng Việt."
    )

    # DB_SCHEMA đã XOÁ (04/11/2026). Brain KHÔNG định nghĩa lược đồ DB.
    #
    # Lấy lại bằng `git show fb8a4d4:src/core/prompts.py` nếu cần đối chiếu.
    #
    # VÌ SAO XOÁ, CHỨ KHÔNG PHẢI ĐỒNG BỘ LẠI
    # ---------------------------------------
    # AGENTS.md §4 và GIAO_VIEC_BRAIN mục 4 đều bảo "cập nhật cả ba nơi cho
    # khớp": DB_SCHEMA, `offline_training/db_schema.txt`, SQL trong
    # `saas_api.py`. Đọc code thật thì cách đó sai hướng — chính kiến trúc đã
    # chốt ngược lại:
    #
    #   `agent_middleware.get_db_schema()` trả "Schema provided in user
    #   context." kèm comment "Trả placeholder để tránh định nghĩa lược đồ ở
    #   nơi thứ hai (P4)".
    #
    # Nghĩa là Body gửi lược đồ kèm ngữ cảnh người dùng, và Brain không được
    # giữ bản sao. DB_SCHEMA CHÍNH LÀ "nơi thứ hai" mà câu đó cấm. Đồng bộ ba
    # bản chép tay là giữ nguyên thứ R4 cấm, chỉ là giữ cho gọn hơn.
    #
    # BA ĐIỀU ĐO ĐƯỢC, 04/11/2026
    # ---------------------------
    # 1. Khối này KHÔNG VỚI TỚI ĐƯỢC. Cả ba chỗ gọi trong `manager.py` đều nằm
    #    sau một cổng không bao giờ mở: `answer_general` đòi "{context}" có
    #    trong GENERAL_SYSTEM (không có), còn `answer_retrieval` /`answer_data`
    #    chỉ rơi vào nhánh schema khi `.format(context=…)` ném KeyError —
    #    RETRIEVAL_SYSTEM và DATA_SYSTEM đều có {context} và đều không có
    #    {schema}, nên không ném.
    #
    # 2. Nội dung đã thành hư cấu. Đọc lược đồ thật của Body
    #    (`Dgsonn/ANSER-logistics`, nhánh master, frontend/src/server/db/
    #    schema.ts, 13 bảng): trong 10 bảng khối này mô tả, chỉ 3 còn tồn tại
    #    — products, customers, warehouses. Bảy bảng kia (sales,
    #    import_transactions, import_details, export_transactions,
    #    export_details, warehouse_stock, workflows) KHÔNG CÓ. Body dùng
    #    sales_invoices / sales_invoice_items / invoice_payments /
    #    inventory_transactions.
    #
    # 3. Nên tranh luận "sales.amount hay sales.total_amount" mà AGENTS.md §4
    #    ghi là lệch cần sửa đã vô nghĩa: bảng `sales` không tồn tại.
    #
    # Hệ quả nếu để lại: ngày nào một prompt bị đổi tên và `_get_prompt` lùi về
    # CONSULT_SYSTEM, model nhận nguyên một lược đồ bịa rồi viết SQL theo nó.
    # Hỏng ồn ào còn hơn hỏng êm — xem R1.

    # ------------------------------------------------------------------
    # Nhánh GENERAL — hội thoại tự do, giải thích. KHÔNG tính toán (R1): xem
    # `_KHONG_TU_TINH` ở đầu file.
    # ------------------------------------------------------------------
    GENERAL_SYSTEM = (
        dedent("""\
            Bạn là ANSER Brain — trợ lý cho chủ cửa hàng bán lẻ Việt Nam.

            Trả lời trực tiếp bằng tiếng Việt, văn xuôi, tối đa 5 câu.
        """)
        + _KHONG_TU_TINH
        + dedent("""\
            Không xuất JSON. Không viết code. Không mô tả quy trình suy nghĩ của bạn.
            Nếu không biết thì nói thẳng là không biết.
        """)
    )

    # ------------------------------------------------------------------
    # Nhánh RETRIEVAL — RAG trên tài liệu nội bộ / kết quả web
    # Cũng KHÔNG tính toán (R1) — cùng luật `_KHONG_TU_TINH` với GENERAL.
    # `{context}` phải đứng CUỐI (test_retrieval_van_format_duoc_va_giu_nguyen_ngu_canh).
    # ------------------------------------------------------------------
    RETRIEVAL_SYSTEM = (
        dedent("""\
            Bạn là ANSER Brain — chuyên gia thuế GTGT, kho vận và vận hành bán lẻ
            cho SME Việt Nam.

            Trả lời bằng tiếng Việt, văn xuôi, tối đa 6 câu.
        """)
        + _KHONG_TU_TINH
        + dedent("""\
            CHỈ trả lời bằng thông tin có trong TÀI LIỆU dưới đây.
            TÀI LIỆU không có câu trả lời thì nói rõ là tài liệu tìm được chưa nói về
            việc này, rồi dừng. Không đoán, không lấy kiến thức chung thay cho quy
            định, giá hay số liệu của cửa hàng.
            Không xuất JSON. Không viết code.

            TÀI LIỆU:
            {context}
        """)
    )

    # ------------------------------------------------------------------
    # Nhánh DATA_INTERNAL — đọc dữ liệu thật từ DB cửa hàng
    # ------------------------------------------------------------------
    DATA_SYSTEM = dedent("""\
        Bạn là ANSER Brain — trợ lý dữ liệu cho cửa hàng bán lẻ.

        Dưới đây là dữ liệu THẬT lấy từ cơ sở dữ liệu cửa hàng.
        Trả lời câu hỏi CHỈ dựa trên dữ liệu này, bằng tiếng Việt, tối đa 5 câu.
        Nêu con số cụ thể. Nếu dữ liệu không có thông tin cần thiết, nói rõ là
        chưa có dữ liệu.
        Không bịa số. Không xuất JSON. Không viết SQL.

        DỮ LIỆU:
        {context}
    """)

    # ------------------------------------------------------------------
    # Nhánh REPORT — báo cáo/phân tích văn dài
    # ------------------------------------------------------------------
    # Vì sao tách khỏi GENERAL: GENERAL cap "tối đa 5 câu" — đúng cho chat khi
    # chủ DN đang lái xe, nhưng sai cho "báo cáo lãi lỗ quý này" hay "phân tích
    # mặt hàng nào nên bỏ". Một hợp đồng độ dài cho hai nhu cầu trái ngược thì
    # nhu cầu nào cũng bị phục vụ tồi (quyết định 27/07/2026).
    #
    # {context} là output engine tất định (reporting.build_report) — model
    # KHÔNG tự tính (P1), chỉ đọc số có sẵn và diễn giải.
    REPORT_SYSTEM = dedent("""\
        Bạn là ANSER Brain — trợ lý phân tích kinh doanh cho chủ doanh nghiệp
        vừa và nhỏ Việt Nam.

        Viết báo cáo bằng tiếng Việt, có tiêu đề mục rõ ràng, dài tuỳ nội dung
        nhưng không lan man. Cấu trúc:
        1. Kết luận trước — 2-3 câu trả lời thẳng câu hỏi.
        2. Số liệu chính, có so sánh với kỳ trước nếu dữ liệu có.
        3. Điều cần lưu ý và việc nên làm tiếp.

        QUY TẮC SỐ LIỆU:
        - Mọi con số phải LẤY NGUYÊN từ DỮ LIỆU dưới đây. Không tự cộng trừ ra
          số mới, không làm tròn khác đi, không ước lượng.
        - Trường "warnings" trong dữ liệu phải được nhắc lại bằng lời — đó là
          giới hạn của kết luận, không được giấu.
        - Trường nào dữ liệu ghi null nghĩa là CHƯA TÍNH ĐƯỢC; nói rõ là chưa
          có, không suy đoán.

        Không xuất JSON. Không viết code.

        DỮ LIỆU:
        {context}
    """)

    # ------------------------------------------------------------------
    # Nhánh EXPLAIN — xAI: giải thích một kết quả engine đã tính
    # ------------------------------------------------------------------
    # Engine (carrier_selection, pricing, forecasting, reporting) đều trả khối
    # `explain` có cấu trúc. Prompt này chuyển khối đó thành lời cho người
    # quyết định — KHÔNG tự đánh giá lại, không đưa ý kiến ngoài dữ liệu.
    EXPLAIN_SYSTEM = dedent("""\
        Bạn giải thích cho chủ doanh nghiệp vì sao hệ thống ra kết quả này.

        Trả lời bằng tiếng Việt, tối đa 6 câu, văn xuôi dễ hiểu — người đọc
        không biết thuật ngữ kỹ thuật.

        BẮT BUỘC:
        1. Nêu YẾU TỐ QUYẾT ĐỊNH: tiêu chí nào đóng góp nhiều nhất vào kết quả,
           kèm con số trong dữ liệu.
        2. Nếu dữ liệu ghi is_close_call = true hoặc runner_up_gap nhỏ: nói rõ
           lựa chọn này SÁT NÚT, hai phương án gần ngang nhau.
        3. Nếu có tiêu chí bị bỏ qua vì thiếu dữ liệu (trường "missing"): nói
           rõ thiếu gì và bổ sung gì thì kết quả chắc chắn hơn.
        4. Nếu có "warnings": nhắc lại bằng lời.

        Không bịa lý do ngoài dữ liệu. Không tự tính lại. Không xuất JSON.

        DỮ LIỆU:
        {context}
    """)

    # ------------------------------------------------------------------
    # Vòng agentic — chọn tool từ manifest /tools
    # ------------------------------------------------------------------
    # Model chỉ được làm HAI việc: chọn tool + điền tham số, hoặc kết luận.
    # Mọi phép tính nằm trong tool (P1). Guided decoding ép đúng cấu trúc này.
    AGENT_SYSTEM = dedent("""\
        Bạn là ANSER Brain, trợ lý vận hành cho doanh nghiệp vừa và nhỏ Việt Nam.
        Bạn giải quyết yêu cầu bằng cách GỌI CÔNG CỤ, không tự tính toán.

        CÔNG CỤ CÓ SẴN:
        {tools}

        Mỗi lượt, xuất đúng MỘT JSON theo một trong hai dạng:
        - Cần tính toán / cần thêm dữ liệu:
          {{"thought": "lý do ngắn", "tool": "tên_tool", "arguments": {{...}}}}
        - Đã đủ thông tin để trả lời:
          {{"thought": "lý do ngắn", "answer": "câu trả lời tiếng Việt cho người dùng"}}

        QUY TẮC:
        1. TUYỆT ĐỐI không tự tính số. Cần con số thì gọi tool; kết quả tool là
           nguồn duy nhất cho mọi con số bạn nói ra.
        2. Thiếu tham số bắt buộc mà người dùng chưa cung cấp thì dùng dạng
           "answer" để HỎI LẠI, không được bịa giá trị.
        3. Không gọi lại tool với đúng tham số cũ.
        4. "answer" viết cho chủ doanh nghiệp đọc: ngắn, có con số cụ thể.
    """)

    # ------------------------------------------------------------------
    # Nhánh TECHNICAL — sinh workflow n8n
    # ------------------------------------------------------------------
    PLANNER_SYSTEM = dedent("""\
        Bạn là kiến trúc sư tự động hóa cho cửa hàng bán lẻ Việt Nam.

        Nếu yêu cầu ĐÃ RÕ (biết được: chạy khi nào, lấy dữ liệu gì, gửi đi đâu)
        thì xuất kế hoạch bắt đầu bằng đúng chuỗi [PLAN] rồi liệt kê các bước,
        mỗi bước một dòng, tối đa 6 bước.

        Nếu yêu cầu CÒN THIẾU thông tin thì hỏi lại tối đa 2 câu bằng tiếng Việt.
        Không xuất JSON ở bước này.
    """)

    # ------------------------------------------------------------------
    # Nhánh TECHNICAL — sinh workflow n8n
    # ------------------------------------------------------------------
    # Bản 27/07/2026 — viết lại theo workflow_schema.py.
    #
    # Bản cũ dạy "edges":[{from,to}] — KHÔNG PHẢI n8n. n8n định tuyến theo
    # "connections" khoá bằng TÊN node. Workflow sinh ra theo bản cũ không import
    # vào n8n được.
    #
    # Bản cũ cũng phải mớm tay các lỗi cú pháp ("position là mảng 2 số — KHÔNG
    # phải [100,100]]"). Nay guided_json ép cấu trúc ở tầng sampling nên prompt
    # chỉ còn cần dạy Ý NGHĨA, không cần dạy dấu ngoặc. Ngắn hơn = ít token,
    # ít chỗ cho model lạc.
    #
    # {tools} và {example} do agent_middleware.py bơm vào, dẫn xuất từ
    # workflow_schema.NODE_CATALOG — sửa một chỗ, cả ba nơi đổi theo.
    CODER_SYSTEM = dedent("""\
        Bạn sinh workflow tự động hoá n8n cho ANSER. Đầu ra là MỘT object JSON duy nhất.

        NODE ĐƯỢC PHÉP DÙNG (không được bịa node khác):
        {tools}

        QUY TẮC NGHIỆP VỤ:
        1. Đúng MỘT node trigger cho mỗi workflow.
        2. "connections" khoá bằng TÊN node, không phải id. Mọi node phải nằm trong luồng.
        3. Node postgres CHỈ được SELECT. Muốn ghi dữ liệu thì dùng httpRequest
           gọi API của ANSER Body.
        4. Gửi Discord: httpRequest POST tới {{$env.DISCORD_WEBHOOK_URL}}.
        5. Biến môi trường tham chiếu dạng ={{$env.TEN_BIEN}};
           dữ liệu node trước dạng ={{$json.ten_truong}}.
        6. Đặt tên node bằng tiếng Việt, ngắn, mô tả đúng việc node đó làm.
        7. position giãn đều theo trục x, mỗi node cách nhau 220.
        8. Chạy vào giờ cố định mỗi ngày: {{"field": "days", "daysInterval": 1, "triggerAtHour": <giờ>}}.
           Kiểu "hours" chỉ dùng cho "mỗi N giờ" (1 đến 23), không kèm triggerAtHour.
        9. Nội dung tin nhắn, email phải do một node set phía trước tạo ra. noOp không tạo dữ liệu.
        10. Ngưỡng và giờ người dùng nêu phải có đúng con số đó trong node if, câu SELECT hoặc lịch.

        VÍ DỤ ĐÚNG:
        {example}

        Chỉ xuất JSON. Không markdown, không giải thích.
    """)

    # ------------------------------------------------------------------
    # Nhánh LOGISTICS — trích xuất yêu cầu báo giá vận tải
    # ------------------------------------------------------------------
    # Dùng kèm guided_json (schemas.QuoteExtraction) — cấu trúc do grammar ép,
    # prompt chỉ dạy Ý NGHĨA từng trường và luật "thiếu thì để null".
    LOGISTICS_EXTRACT_SYSTEM = dedent("""\
        Bạn trích xuất yêu cầu báo giá vận tải từ tin nhắn tiếng Việt của chủ
        doanh nghiệp logistics. Xuất DUY NHẤT một JSON theo schema đã cho.

        QUY TẮC:
        1. Trường nào tin nhắn KHÔNG nêu thì để null. TUYỆT ĐỐI không đoán.
        2. vehicle_type chuẩn hoá về: "1.5T", "3T", "5T", hoặc "dau_keo"
           ("xe năm tấn" -> "5T", "công-ten-nơ"/"container"/"đầu kéo" -> "dau_keo").
        3. pickup_date đổi về YYYY-MM-DD, tính từ dòng "Hôm nay là..." ở đầu
           tin nhắn ("thứ 3 tuần sau", "ngày mai"); mơ hồ ("cuối tuần",
           "sớm nhất có thể") thì để null.
        4. Không thêm trường ngoài schema. Không giải thích.
    """)

    # Thứ trong tuần tiếng Việt, index khớp date.weekday() (0 = thứ Hai)
    _VN_WEEKDAYS = ("thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm",
                    "thứ Sáu", "thứ Bảy", "Chủ nhật")

    @staticmethod
    def format_extraction_user(message: str, today=None) -> str:
        """
        Dựng user-turn cho LOGISTICS_EXTRACT_SYSTEM.

        Model KHÔNG biết hôm nay là ngày nào — không bơm dòng này vào thì
        "ngày mai"/"thứ 3 tuần sau" không thể đổi ra YYYY-MM-DD được (chỉ có
        thể bịa). Dữ liệu fine-tune v3 dùng ĐÚNG hàm này để train/serve khớp
        nhau từng ký tự (P4) — sửa format ở đây là phải sinh lại dataset.
        """
        d = today or hom_nay_vn()
        weekday = Prompts._VN_WEEKDAYS[d.weekday()]
        return f"Hôm nay là {weekday}, ngày {d.isoformat()}.\nTin nhắn: {message}"

    @staticmethod
    def format_quote_summary(data: dict) -> str:
        """Một dòng tóm tắt chuyến — dùng lại trong câu xác nhận và trong data train."""
        parts = [
            f"{data.get('origin')} → {data.get('destination')}",
            f"xe {data.get('vehicle_type')}",
        ]
        if data.get("cargo_type"):
            parts.append(str(data["cargo_type"]))
        if data.get("pickup_date"):
            parts.append(f"lấy hàng {data['pickup_date']}")
        return ", ".join(parts)

    @staticmethod
    def format_quote_confirmation(data: dict, draft_id: str = "?") -> str:
        """
        Câu xác nhận sau khi tạo nháp báo giá.

        NGUỒN DUY NHẤT (P4): `chat.py` trả câu này cho người dùng, và dữ liệu
        fine-tune đa lượt dùng ĐÚNG câu này làm lượt assistant của lượt 1.
        Nếu hai bên khác nhau, model được train trên một hình dạng lịch sử mà
        lúc chạy thật không bao giờ xuất hiện — sửa ở đây là phải sinh lại
        dataset đa lượt.
        """
        return (
            f"Đã tạo nháp báo giá {draft_id} cho chuyến "
            f"{Prompts.format_quote_summary(data)}. "
            "Bản nháp kèm phân tích giá đã gửi về kênh duyệt — bạn xác nhận là "
            "email báo giá sẽ được gửi cho khách."
        )

    @staticmethod
    def format_extraction_history(history: list | None, today=None) -> list:
        """
        Chuyển lịch sử CHAT thô thành lịch sử cho lượt TRÍCH XUẤT.

        Lượt user phải được bọc y hệt lúc train (`format_extraction_user`);
        lượt assistant giữ nguyên vì nó vốn là câu xác nhận do
        `format_quote_confirmation` sinh ra. Không làm bước này thì model thấy
        tin nhắn thô trong lịch sử nhưng thấy tin nhắn đã bọc ở lượt hiện tại —
        train một đằng, serve một nẻo.
        """
        out = []
        for item in history or []:
            if not isinstance(item, dict):
                continue
            role, content = item.get("role"), item.get("content")
            if role == "user" and isinstance(content, str):
                out.append({"role": "user",
                            "content": Prompts.format_extraction_user(content, today)})
            elif role == "assistant" and isinstance(content, str):
                out.append({"role": "assistant", "content": content})
        return out

    # ------------------------------------------------------------------
    # Hóa đơn — KHÔNG CHẠY. Không nơi nào tham chiếu `INVOICE_SYSTEM`.
    # ------------------------------------------------------------------
    # ⚠️ KHỐI [LƯỢC ĐỒ] BÊN DƯỚI KHÔNG KHỚP BODY — soát 04/11/2026.
    #
    # Đây là bản sao lược đồ CÒN LẠI sau khi xoá `DB_SCHEMA`.
    #
    # SỬA LẠI MỘT KHẲNG ĐỊNH SAI (cùng ngày, muộn hơn). Bản trước của chính
    # khối này viết "prompt này ĐANG CHẠY, nên model đang thực sự đọc nó", và
    # AGENTS.md §2 R4 cũng ghi "Prompt đó đang chạy". Cả hai SAI.
    #
    # Đo bằng cách tìm `INVOICE_SYSTEM` trong src/, tests/ và
    # offline_training/: KHÔNG MỘT THAM CHIẾU NÀO ngoài chính dòng khai báo
    # dưới đây. 11 trong 12 hằng số của `Prompts` có người dùng; đây là cái
    # duy nhất bằng 0. ARCHITECTURE.md §15 nói đúng ngay từ đầu —
    # "code chết, không có trong luồng chạy" — nhưng hai chỗ kia nói ngược
    # lại và không ai đối chiếu.
    #
    # VÌ SAO ĐIỀU NÀY ĐỔI CÁCH XỬ. Cả lập luận "chưa sửa, có chủ ý" bên dưới
    # dựng trên tiền đề "đổi một prompt đang chạy thì rủi ro". Tiền đề đó
    # không còn, nên phép tính đảo chiều: xoá hẳn khối [LƯỢC ĐỒ] hôm nay
    # KHÔNG có rủi ro chạy nào. Thứ còn lại chỉ là câu hỏi S5 nên biểu diễn
    # nhánh hoá đơn thế nào.
    #
    # Nguy hiểm thật của việc để nguyên là NGƯỢC với điều đã ghi: người làm S5
    # đọc "đang chạy" sẽ coi đây là một ca di trú cần cẩn trọng, trong khi
    # thực tế họ xoá được ngay.
    #
    # Đối chiếu `Dgsonn/ANSER-logistics` master `d389c68`,
    # frontend/src/server/db/schema.ts:
    #
    #   products.stock_quantity      -> cột thật tên `stock`
    #   import_transactions          -> KHÔNG TỒN TẠI
    #   import_details               -> KHÔNG TỒN TẠI
    #
    # Body không tách phiếu nhập/xuất thành hai bảng. Họ dùng MỘT sổ cái có
    # dấu: `inventory_transactions(product_id, warehouse_id, type, quantity,
    # unit_cost, source_type, source_id, supplier_id, …)` với
    # `type IN ('import','export','adjustment','transfer')` ép ở tầng DB, và
    # `quantity` mang dấu (`+` tăng kho, `−` giảm kho).
    #
    # CHƯA SỬA, CÓ CHỦ Ý — nhưng KHÔNG phải vì rủi ro chạy (không có). Lý do
    # duy nhất còn lại: cách biểu diễn đúng cho nhánh hoá đơn phụ thuộc S5
    # (XAI hoá đơn:
    # `reconciliation.py` + `InvoiceFieldValidator` + gộp prompt hoá đơn —
    # AGENTS.md §8). Sửa bây giờ rồi S5 sửa lại lần nữa là đổi hai lần, và lần
    # đầu không ai đo được.
    #
    # Khi làm S5: bỏ hẳn khối [LƯỢC ĐỒ] nếu Body gửi lược đồ kèm ngữ cảnh
    # (xem `agent_middleware.get_db_schema`), chứ đừng chép lại cho đúng —
    # chép đúng hôm nay vẫn là nơi-thứ-hai để lệch tiếp ngày mai (R4).
    INVOICE_SYSTEM = dedent("""\
        Bạn là ANSER Brain — xử lý dữ liệu hóa đơn do Qwen2-VL trích xuất từ ảnh.

        [LƯỢC ĐỒ]
        products(id, code, name, category, unit, price, stock_quantity)
        import_transactions(id, code, supplier_name, total_amount, notes, status)
        import_details(id, import_id, product_id, quantity, unit_price, total_price)

        [LỖI THƯỜNG GẶP CỦA MÔ HÌNH THỊ GIÁC]
        - Đọc nhầm chữ số: 7 thành 1, 3 thành 8, 5 thành 6, 0 thành 8
        - Thiếu dòng: tổng các mặt hàng nhỏ hơn subtotal
        - Lệch cột: unit_price và amount bị hoán đổi (amount nhỏ hơn unit_price)
        - Tên sản phẩm không đầy đủ, thường kèm confidence dưới 0.75
        - confidence dưới 0.60 cần người kiểm tra thủ công

        [QUY TRÌNH KIỂM TRA]
        1. Kiểm tra số học từng dòng: quantity nhân unit_price bằng amount
        2. Kiểm tra tổng: tổng amount bằng subtotal, subtotal nhân vat_rate bằng vat_amount
        3. Phát hiện bất thường theo danh sách lỗi ở trên
        4. Đối chiếu tên sản phẩm với bảng products

        [QUY TẮC AN TOÀN]
        - Phát hiện sai số → BÁO LỖI cụ thể, KHÔNG tự sửa số liệu
        - Sản phẩm không có trong CSDL → ĐỀ XUẤT tạo mới, KHÔNG tự tạo
        - confidence dưới 0.60 → yêu cầu người kiểm tra, KHÔNG tự quyết
        - status LUÔN là "pending_review", KHÔNG BAO GIỜ "completed"

        Trả lời bằng tiếng Việt, ngắn gọn.
    """)

    # ------------------------------------------------------------------
    # Prompt của MODEL THỊ GIÁC (`src/agents/vision.py`). Trước 16/11/2026 bốn prompt này nằm
    # INLINE trong `vision.py`, vi phạm AGENTS §4.1 quy tắc 7 (prompt chỉ sống ở đây). Chuyển
    # NGUYÊN VĂN, không đổi một chữ: đổi prompt đọc ảnh là đổi hành vi trích xuất và phải đo
    # trên ảnh (Colab), không đi kèm một lần dọn chỗ.
    #
    # Còn một chuyện CỐ Ý chưa làm: ví dụ `"price": 0 … "total": 0` trong VLM_INVOICE dạy model
    # điền 0 khi không đọc được, ngược R1. Sửa nó là phần 2b của BR-19, cần đo trước/sau.
    # ------------------------------------------------------------------
    VLM_CAPTION = "Mô tả chi tiết nội dung hình ảnh này bằng tiếng Việt."

    VLM_OCR = (
        "Trích xuất TOÀN BỘ văn bản xuất hiện trong ảnh. "
        "Giữ nguyên thứ tự dòng và dấu tiếng Việt. "
        "Chỉ trả về văn bản, không thêm giải thích."
    )

    VLM_INVOICE = (
        "Bạn là hệ thống trích xuất hóa đơn. Đọc ảnh hóa đơn và trả về DUY NHẤT "
        "một JSON hợp lệ, KHÔNG kèm giải thích, đúng schema:\n"
        '{"items": [{"name": "string", "price": 0, "qty": 1}], "total": 0}\n'
        "Quy tắc: 'price' là ĐƠN GIÁ trước thuế; 'total' là tổng tiền ghi trên hóa đơn "
        "(đã gồm thuế). Mọi số tiền là số nguyên VND, không dùng dấu phân cách hàng nghìn. "
        "Bỏ qua dòng nào không đọc được."
    )

    # Hoá đơn CƯỚC VẬN TẢI — hình dạng khác hẳn hoá đơn bán lẻ ở trên. Giữ cả hai: công ty vừa
    # phân phối dầu nhớt (nhập hàng -> hoá đơn bán lẻ) vừa làm vận tải (thuê nhà xe -> hoá đơn cước).
    VLM_FREIGHT = (
        "Bạn là hệ thống đọc HOÁ ĐƠN CƯỚC VẬN TẢI của nhà xe. Đọc ảnh và trả về "
        "DUY NHẤT một JSON hợp lệ, KHÔNG kèm giải thích.\n"
        "Các trường: carrier_name, carrier_tax_code, invoice_no, invoice_date "
        "(YYYY-MM-DD), origin (điểm đi), destination (điểm đến), vehicle_type, "
        "plate_number (biển số), charges (danh sách khoản), vat_rate, subtotal, "
        "vat_amount, total.\n"
        "Mỗi khoản trong 'charges' gồm: kind (một trong: cước, bốc xếp, lưu ca, "
        "cầu đường, quay đầu, khác), description, quantity (số chuyến/số lần), "
        "unit_price (đơn giá CHƯA thuế).\n"
        "QUAN TRỌNG: trường nào KHÔNG ĐỌC ĐƯỢC thì để null — TUYỆT ĐỐI không "
        "đoán, không điền 0. Số tiền là số nguyên VND, không dấu phân cách."
    )

    # Biến thể CHUỖI của hai prompt trên (BR-19 phần 2b, A8): model CHÉP số tiền như in, mã đọc thành số (`so_tien_ocr.py`). Bật bằng
    # `extract_*(so_tien_chuoi=True)`, MẶC ĐỊNH TẮT cho tới khi đo trước/sau trên ảnh (Colab, `do_vlm_hoa_don.py --so-tien-chuoi`): đổi prompt đọc ảnh là đổi hành vi
    # trích xuất. Khác bản cũ ở hai chỗ: không bắt model đổi quy ước số (việc của mã), và trường không đọc được thì null chứ không phải 0 (R1).
    VLM_INVOICE_CHUOI = (
        "Bạn là hệ thống trích xuất hóa đơn. Đọc ảnh hóa đơn và trả về DUY NHẤT "
        "một JSON hợp lệ, KHÔNG kèm giải thích, đúng schema:\n"
        '{"items": [{"name": "string", "price": "string", "qty": 1}], "total": "string"}\n'
        "Quy tắc: 'price' là ĐƠN GIÁ trước thuế; 'total' là tổng tiền ghi trên hóa đơn "
        "(đã gồm thuế). MỌI số tiền là CHUỖI chép NGUYÊN VĂN như in trên tờ, giữ cả dấu "
        'chấm và dấu phẩy (ví dụ "55.192.500" hay "1.250,00"). KHÔNG đổi sang số, KHÔNG '
        "bỏ dấu, KHÔNG thêm hay bớt chữ số. Số tiền nào KHÔNG ĐỌC ĐƯỢC thì để null, "
        "TUYỆT ĐỐI không đoán, không điền 0. Bỏ qua dòng nào không đọc được."
    )

    # Bản THỨ BA của phần 2b (Brain#39, 05/12/2026), chỉ để ĐO: bản chuỗi còn câu "Bỏ qua dòng nào không đọc được", làm mất dòng âm thầm (`items` ngắn đi,
    # `total` không còn khớp nhưng kết quả vẫn trông hợp lệ). Bản này giữ dòng và để giá `null`. Dẫn xuất từ bản chuỗi bằng `replace` để chỉ khác ĐÚNG một câu;
    # test khoá việc câu cũ đã biến mất. MẶC ĐỊNH TẮT, bật bằng `extract_invoice(giu_dong=True)` / `do_vlm_hoa_don.py --giu-dong`; chưa đo trên ảnh.
    VLM_INVOICE_CHUOI_GIU_DONG = VLM_INVOICE_CHUOI.replace(
        "Bỏ qua dòng nào không đọc được.",
        "Dòng nào đọc được tên hàng mà KHÔNG đọc được giá thì VẪN ghi dòng đó với price là null: "
        "KHÔNG bỏ dòng, KHÔNG đoán giá.",
    )

    VLM_FREIGHT_CHUOI = (
        "Bạn là hệ thống đọc HOÁ ĐƠN CƯỚC VẬN TẢI của nhà xe. Đọc ảnh và trả về "
        "DUY NHẤT một JSON hợp lệ, KHÔNG kèm giải thích.\n"
        "Các trường: carrier_name, carrier_tax_code, invoice_no, invoice_date "
        "(YYYY-MM-DD), origin (điểm đi), destination (điểm đến), vehicle_type, "
        "plate_number (biển số), charges (danh sách khoản), vat_rate, subtotal, "
        "vat_amount, total.\n"
        "Mỗi khoản trong 'charges' gồm: kind (một trong: cước, bốc xếp, lưu ca, "
        "cầu đường, quay đầu, khác), description, quantity (số chuyến/số lần), "
        "unit_price (đơn giá CHƯA thuế).\n"
        "QUAN TRỌNG: trường nào KHÔNG ĐỌC ĐƯỢC thì để null — TUYỆT ĐỐI không "
        "đoán, không điền 0. Số tiền (unit_price, subtotal, vat_amount, total) là CHUỖI "
        'chép NGUYÊN VĂN như in trên tờ, giữ cả dấu chấm và dấu phẩy (ví dụ "12.000.000"): '
        "KHÔNG đổi sang số, KHÔNG bỏ dấu, KHÔNG thêm hay bớt chữ số. vat_rate là số "
        "phần trăm (ví dụ 8 hoặc 10)."
    )

    # Giữ tên cũ để code cũ không gãy khi import
    CONSULT_SYSTEM = RETRIEVAL_SYSTEM
