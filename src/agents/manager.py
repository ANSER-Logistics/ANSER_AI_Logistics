"""
src/agents/manager.py — SemanticRouter + ManagerAgent.

Bản Ngày 7. Thay đổi so với bản cũ:

1. `consult()` bị tách thành 3 method riêng theo nhánh router
   (`answer_general` / `answer_retrieval` / `answer_data`).
   Lý do: dùng chung CONSULT_SYSTEM khiến model đọc lại bảng "4 loại giao thức"
   dù router đã phân nhánh xong, dẫn tới tự phân loại lần nữa và lặp vô hạn.

2. `route()` trả về cả điểm số và biên (margin) giữa nhánh nhất và nhánh nhì.
   Bản cũ luôn lấy argmax kể cả khi hai nhánh chênh 0.01 — câu thuế GTGT
   (RETRIEVAL) và câu tồn kho (DATA_INTERNAL) rất dễ nhầm nhau.
   Biên quá hẹp -> hạ về GENERAL thay vì đoán bừa.

3. Thêm lớp override bằng từ khoá chạy TRƯỚC embedding. Một số ý định có dấu
   hiệu từ vựng chắc chắn hơn ngữ nghĩa (ví dụ "tạo quy trình", "workflow"),
   không nên phó mặc cho cosine similarity.

4. Bổ sung ví dụ mẫu cho từng nhánh, đặc biệt các câu tính toán thuế vốn hay
   bị route nhầm sang DATA_INTERNAL.

5. `max_new_tokens` giảm 1024 -> 384/512. Budget nhỏ hạn chế không gian lặp.

Yêu cầu: dùng kèm bản prompts.py Ngày 7 (có GENERAL_SYSTEM / RETRIEVAL_SYSTEM /
DATA_SYSTEM). Nếu prompts.py còn là bản cũ, các method mới sẽ fallback về
CONSULT_SYSTEM — xem `_get_prompt()`.
"""

import logging
import os
import re
from typing import Optional

import numpy as np

from src.agents.base import BaseAgent
from src.core.prompts import Prompts
from src.core.retrieval_policy import phai_tim_trong_kho
from src.core.utils import loai_loi

logger = logging.getLogger("projecta.agents.manager")

# Trần token nhánh BÁO CÁO (văn dài). Hằng số chứ không phải số viết tại chỗ:
# `offline_training/benchmark_v3.py` import chính biến này làm mặc định cho bộ
# đo narration, nên hai bên không lệch được nữa (P4).
#
# 1200 -> 2048 (15/08/2026): phiên đo cho bản tinh chỉnh cắt cụt 8/27 câu Ở TRẦN
# 2048. Production khi ấy cấp 1200, tức là tám câu đó ở máy khách còn đứt sớm
# hơn — mà báo cáo lại ghi tỷ lệ đo ở trần rộng hơn. Số đẹp hơn sự thật.
MAX_REPORT_TOKENS = 2048


# torch và sentence_transformers được import LƯỜI, ngay trước lúc thực sự cần.
#
# Bản cũ import cả hai ở đầu file. Hệ quả: ENV=LOCAL — chế độ được thiết kế để
# chạy và test toàn bộ tầng logic mà KHÔNG cần GPU — vẫn gãy ngay khi import nếu
# máy dev chưa cài torch (~2.5GB). Điều đó phá đúng mục đích tồn tại của LOCAL
# (AGENTS.md §3.1) và làm test tích hợp fail trên máy Windows dev.
#
# sklearn.metrics.pairwise.cosine_similarity cũng bị bỏ: nó kéo theo scipy chỉ để
# dùng một công thức 3 dòng. Hàm _cosine_sim bên dưới cho kết quả giống hệt.


def _cosine_sim(query_vec, matrix) -> np.ndarray:
    """
    Cosine similarity giữa 1 vector truy vấn và ma trận (n, d). Trả mảng (n,).

    Thay cho sklearn.metrics.pairwise.cosine_similarity(query, matrix)[0] —
    cùng công thức, không kéo thêm phụ thuộc.
    """
    q = np.asarray(query_vec, dtype=float).reshape(-1)
    m = np.asarray(matrix, dtype=float)
    if m.ndim == 1:
        m = m.reshape(1, -1)

    denom = np.linalg.norm(q) * np.linalg.norm(m, axis=1)
    denom = np.where(denom == 0, 1e-12, denom)   # vector rỗng -> tránh chia 0
    return (m @ q) / denom


# ---------------------------------------------------------------------------
# Từ khoá override — chạy trước embedding
# ---------------------------------------------------------------------------
# Chỉ đặt ở đây những cụm mang ý định RÕ RÀNG, không mơ hồ. Cụm nào có thể
# xuất hiện ở nhiều nhánh thì để embedding quyết định.

_KEYWORD_RULES = [
    # Giải thích kết quả vừa đưa ra (xAI). Đặt ĐẦU TIÊN: "vì sao chọn hãng này"
    # chứa "hãng"/"giá" nên sẽ bị LOGISTICS nuốt mất nếu xếp sau. Câu hỏi lý do
    # luôn là câu NỐI TIẾP một kết quả trước đó, không phải yêu cầu tính mới.
    ("EXPLAIN", re.compile(
        r"^\s*(vì sao|tại sao|vi sao|tai sao|sao lại|lý do|ly do)"
        r"|giải thích (giúp|cho|thêm|rõ)|giai thich"
        r"|dựa (vào|trên) (đâu|cơ sở nào)|căn cứ nào"
        r"|(sao|vì sao).{0,20}(chọn|cao|thấp|đắt|rẻ) (hơn|thế|vậy)",
        re.IGNORECASE)),

    # Báo cáo / phân tích văn dài theo kỳ. Trước DATA_INTERNAL vì "doanh thu
    # quý này" là báo cáo (nhiều kỳ, cần engine), không phải tra một con số.
    ("REPORT", re.compile(
        r"(báo cáo|bao cao|phân tích|phan tich|tổng kết|tong ket)"
        r".{0,30}(quý|quy \d|nửa năm|nua nam|cả năm|ca nam|năm nay|năm ngoái|kỳ)"
        # "BIÊN lợi nhuận" là tham số của phép tính giá bán (ý định 2 trong
        # tool_planner.py), không phải yêu cầu báo cáo. Bắt nó ở đây thì câu
        # "nhà xe chào 12,5 triệu, biên lợi nhuận 8%" bị trả về báo cáo lãi lỗ
        # (BR-05, 28/10/2026: 6/6 câu như vậy).
        # `lỗ\b`: thiếu ranh giới thì "lỗi" cũng khớp, và "sản phẩm bị lỗi được đổi mới không" thành báo cáo lãi lỗ (22/12/2026).
        r"|(lãi|lỗ\b|(?<!biên )lợi nhuận|(?<!bien )loi nhuan|lai lo)"
        r"|(doanh thu|chi phí|chi phi).{0,25}(quý|nửa năm|cả năm|theo (kỳ|quý|năm))"
        r"|mặt hàng nào (lãi|lời|có lãi|sinh lời)"
        r"|(so sánh|so sanh).{0,20}(quý|kỳ|năm)",
        re.IGNORECASE)),

    # Báo giá vận tải — nghiệp vụ logistics. Đặt TRƯỚC TECHNICAL vì "báo giá"
    # có thể dính regex "tự động ... gửi" của nhánh đó khi câu dài.
    ("LOGISTICS", re.compile(
        r"báo giá|bao gia|giá cước|cước phí|cước vận"
        r"|xe\s*\d+([.,]\d+)?\s*(tấn|t\b)|đầu kéo|dau keo|container|cont\b"
        r"|(chuyến|chuyen)\s+(xe|hàng)|thuê xe|gọi xe.*(tải|tấn)",
        re.IGNORECASE)),

    # Sinh workflow: động từ tạo lập + danh từ tự động hoá
    ("TECHNICAL", re.compile(
        r"(tạo|lập|thiết lập|setup|xây dựng|lên)\s+.{0,20}"
        r"(quy trình|workflow|tự động|automation|lịch chạy)"
        r"|workflow|n8n"
        r"|(tự động|định kỳ|mỗi (ngày|tuần|tháng|giờ|tiếng|sáng|tối))\s+.{0,30}"
        r"(gửi|báo|cảnh báo|thông báo|đồng bộ|xuất|kiểm tra)",
        re.IGNORECASE)),

    # Tra cứu luật / thuế / chính sách — gồm cả câu tính thuế
    ("RETRIEVAL", re.compile(
        r"thuế|vat|gtgt|hoá đơn đỏ|hóa đơn đỏ"
        r"|nghị định|thông tư|luật|quy định|điều khoản"
        r"|chính sách (đổi|trả|bảo hành|hoàn)"
        r"|hướng dẫn (sử dụng|tạo|cấu hình)",
        re.IGNORECASE)),

    # Hỏi MỘT con số bán hàng: phải có cả cụm doanh số lẫn một kỳ ĐÃ QUA ("chính sách bán hàng", "giao hàng mất 7 ngày" không đủ). Đặt CUỐI để báo cáo, workflow và tra
    # cứu thuế vẫn thắng. Server không nạp embedder nên thiếu luật này thì câu rơi vào GENERAL và model tự bịa lý do thiếu số (#261).
    ("DATA_INTERNAL", re.compile(
        r"^(?!.*(dự báo|dự đoán|(tuần|tháng) sau|(ngày|tuần|tháng) tới(?! (giờ|nay|bây|hôm))))"      # kỳ chưa tới thì chưa có số bán
        r"(?=.*(doanh số|doanh thu|bán được|tiền (hàng )?bán|tổng (tiền )?bán))"
        r"(?=.*(hôm (nay|qua)|(ngày|tuần|tháng) (này|trước|rồi|qua|vừa|nay|gần)|trong \d+\s*(ngày|tuần|tháng)|vừa (rồi|qua)))",
        re.IGNORECASE | re.DOTALL)),
]


class SemanticRouter:
    """
    Định tuyến câu hỏi vào 1 trong 7 nhánh: LOGISTICS / REPORT / EXPLAIN /
    TECHNICAL / DATA_INTERNAL / RETRIEVAL / GENERAL.

    Thứ tự quyết định:
      1. Luật từ khoá (chắc chắn nhất, rẻ nhất)
      2. Cosine similarity trên ví dụ mẫu tiếng Việt
      3. Kiểm tra biên giữa nhánh nhất và nhì; biên hẹp -> GENERAL
    """

    # Ngưỡng tương đồng tối thiểu để tin kết quả embedding
    DEFAULT_THRESHOLD = 0.40
    # Biên tối thiểu giữa nhánh nhất và nhánh nhì
    DEFAULT_MARGIN = 0.05

    @staticmethod
    def _try_load_embedder(model_name: str):
        """
        Nạp embedder; trả None nếu môi trường không có (thay vì làm sập cả router).

        VÌ SAO ĐƯỢC PHÉP TRẢ None: ENV=LOCAL tồn tại để chạy và test toàn bộ tầng
        logic mà không cần GPU (AGENTS.md §3.1). Bản cũ import torch ở đầu file nên
        chỉ riêng việc KHỞI TẠO router đã đòi ~2.5GB phụ thuộc — LOCAL gãy ngay từ
        import, đúng thứ nó sinh ra để tránh.

        Không có embedder thì router lùi về LỚP 1 (luật từ khoá) — vẫn tất định,
        vẫn test được, và tự nhận là mình đang chạy hạn chế qua `method`.
        """
        # ENV=LOCAL: KHÔNG nạp model thật, kể cả khi máy có cài thư viện.
        #
        # AGENTS.md §3.1 định nghĩa LOCAL là "mock response, không nạp model
        # thật". Nhưng nhánh dưới chỉ lùi về chế độ từ khoá khi `import` HỎNG,
        # nên trên máy dev CÓ cài `sentence_transformers` nó vẫn kéo MiniLM
        # xuống — đúng thứ LOCAL sinh ra để tránh.
        #
        # `tu_nap_embedder=False` đã có sẵn cho việc này, nhưng chỉ những test
        # tự truyền cờ mới được bảo vệ. Đường dây thật không truyền:
        # `RuntimeState.ensure_text_runtime()` -> `ManagerAgent` ->
        # `SemanticRouter(embedder=None)` -> tự nạp. Nên mọi test chạm tới
        # runtime vẫn nạp model, dù đang ở ENV=LOCAL.
        #
        # Hậu quả đo được 03/11/2026, trên chính ca mà docstring `__init__`
        # dưới đây đã nghi: chạy
        # `test_env_server_vision_tat_theo_thiet_ke_khong_lam_degraded` 30 lượt
        # thì tiến trình pytest chết bằng `Segmentation fault`, và trong lượt
        # chạy cả bộ thì chết bằng `OSError: The paging file is too small`
        # ngay tại `transformers/modeling_utils.py`. Không phải assert sai —
        # tiến trình bị kết liễu. Giải thích được vì sao nó đỏ cả khi nhanh lẫn
        # khi chậm: phụ thuộc bộ nhớ còn trống, không phụ thuộc thời gian.
        #
        # ENV=SERVER cũng chặn, vì lý do khác và nghiêm hơn.
        #
        # `engine.chon_backend` viết rõ: "SERVER nghĩa là Brain không nạp model
        # nào". Embedder là một model. Đo 03/11/2026 cho thấy ở ENV=SERVER,
        # `SemanticRouter()` gọi thẳng HuggingFace qua mạng để tải MiniLM —
        # tức chế độ được tuyên bố là "không nạp gì" lại có một lượt tải model
        # lúc khởi động, phụ thuộc huggingface.co còn sống và máy còn RAM.
        #
        # Không im lặng xuống hạng: router tự khai `method="chỉ từ khoá"`, nên
        # chỗ gọi đọc được là mình đang chạy hạn chế. Cùng khuôn với vision ở
        # ENV=SERVER — tắt CÓ TUYÊN BỐ, không phải tắt vì nạp hỏng.
        #
        # Muốn có đường ngữ nghĩa ở SERVER thì truyền embedder vào sẵn
        # (`SemanticRouter(embedder=...)`), như KnowledgeBase vẫn làm. Quyết
        # định nạp model ở đâu thuộc về chỗ dựng runtime, không thuộc về router.
        if (env := os.getenv("ENV", "LOCAL").upper()) in {"LOCAL", "SERVER"}:
            logger.info(
                "ENV=%s: SemanticRouter KHÔNG tự nạp embedder -> chế độ từ khoá. "
                "LOCAL: AGENTS §3.1 (không nạp model thật). "
                "SERVER: Brain không nạp model nào (chon_backend). "
                "Cần đường ngữ nghĩa thì truyền embedder sẵn vào router.",
                env,
            )
            return None

        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except ImportError:
            logger.warning(
                "Không nạp được embedder (%s) — SemanticRouter chạy CHẾ ĐỘ TỪ KHOÁ. "
                "Câu không khớp từ khoá nào sẽ về GENERAL. "
                "Chấp nhận được ở ENV=LOCAL; KHÔNG chấp nhận được ở production.",
                loai_loi(),
            )
            return None

        device = "cuda" if torch.cuda.is_available() else "cpu"
        # Ghim commit như embedder của kho (#306): bảng commit ở `core/config.py`, một nơi (R4).
        from src.core.config import hf_revision
        rev = hf_revision(model_name)
        logger.info("SemanticRouter tự nạp embedder %s@%s (device=%s)", model_name, rev or "-", device)
        return SentenceTransformer(model_name, device=device, **({"revision": rev} if rev else {}))

    def __init__(
        self,
        model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        embedder=None,
        tu_nap_embedder: bool = True,
    ):
        """
        `tu_nap_embedder=False` — chạy CHẾ ĐỘ TỪ KHOÁ, không nạp model.

        Dùng cho test. Trước đây không có cách nào tắt, nên hành vi của router
        trong test phụ thuộc vào việc máy đó có cài `sentence_transformers` hay
        không: máy CI không có thì test kiểm đường từ khoá, máy dev có thì test
        kiểm đường ngữ nghĩa. Cùng một dòng assert, hai thứ được kiểm — và không
        chỗ nào nói ra.

        Tệ hơn: nạp model thật lúc import làm cả phiên pytest thỉnh thoảng đổ
        bằng access violation trong torch (Windows, Python 3.14), giết luôn
        những test chưa kịp chạy mà không báo là chúng chưa chạy.
        """
        # Tái sử dụng embedder của KnowledgeBase để khỏi nạp trùng MiniLM lên VRAM.
        if embedder is not None:
            self.embedder = embedder
            logger.info("SemanticRouter dùng chung embedder có sẵn")
        elif not tu_nap_embedder:
            self.embedder = None
            logger.info("SemanticRouter: tắt tự nạp embedder -> chế độ từ khoá")
        else:
            self.embedder = self._try_load_embedder(model_name)

        self.routes = {
            # Báo giá / điều xe vận tải -> luồng logistics (n8n + /tools)
            "LOGISTICS": [
                "báo giá xe 5 tấn từ Hữu Nghị đi Hải Phòng",
                "cho tôi giá cước chuyến hàng lạnh đi Bắc Giang",
                "khách hỏi giá thuê xe 3 tấn đi Bắc Ninh ngày mai",
                "cần một đầu kéo đi Hải Phòng thứ 3 tuần sau",
                "giá cước tuyến Hà Nội Hải Phòng giờ bao nhiêu",
                "làm báo giá gửi anh Tuấn công ty Minh Long",
                "chuyến 1.5 tấn nội thành hôm nay giá thế nào",
                "gọi xe tải chở hàng đông lạnh đi Bắc Giang",
            ],
            # Sinh workflow tự động hoá -> CoderAgent
            "TECHNICAL": [
                "tạo quy trình tự động hóa gửi báo cáo doanh số mỗi tối",
                "tự động đọc file google sheet rồi gửi email",
                "khi tồn kho dưới ngưỡng thì cảnh báo qua Discord",
                "lên lịch tự động nhập hàng hàng tuần",
                "tạo workflow đồng bộ đơn hàng sang google sheet",
                "gửi thông báo Discord khi có đơn hàng mới",
                "thiết lập tự động hóa xuất báo cáo cuối ngày",
                "mỗi 4 tiếng kiểm tra kho rồi báo lên Discord",
                "cứ 8 giờ sáng gửi tôi tổng doanh thu hôm qua",
                "tạo quy trình nhắc nhở khi hàng sắp hết hạn",
            ],
            # Truy vấn dữ liệu nội bộ (DB cửa hàng) -> SaasAPI
            "DATA_INTERNAL": [
                "còn bao nhiêu hàng tồn kho sản phẩm sữa",
                "doanh thu hôm nay là bao nhiêu",
                "giá bán hiện tại của sản phẩm này là bao nhiêu",
                "tổng số đơn hàng trong tuần này",
                "sản phẩm nào bán chạy nhất tháng này",
                "kiểm tra tồn kho mặt hàng bỉm",
                "báo cáo doanh số tháng trước",
                "khách hàng nào mua nhiều nhất",
                "hôm nay bán được mấy đơn",
                "kho còn bao nhiêu thùng nước ngọt",
            ],
            # Tra cứu tài liệu / luật / hướng dẫn -> RAG (KnowledgeBase)
            "RETRIEVAL": [
                "quy định về thuế VAT theo nghị định 72 là gì",
                "cách tính thuế giá trị gia tăng cho hàng hóa",
                "chính sách đổi trả hàng của cửa hàng như thế nào",
                "hướng dẫn sử dụng tính năng ví điện tử",
                "điều kiện áp dụng thuế suất 8 phần trăm",
                "tài liệu hướng dẫn tạo phiếu nhập kho",
                # Câu tính thuế cụ thể — bản cũ hay route nhầm sang DATA_INTERNAL
                "đơn hàng 3 triệu 500 nghìn thuế GTGT 8 phần trăm nộp bao nhiêu",
                "bán 10 triệu thì tiền thuế phải nộp là bao nhiêu",
                "hộ kinh doanh doanh thu bao nhiêu thì phải đóng thuế",
                "thủ tục đăng ký hộ kinh doanh cá thể gồm những gì",
            ],
            # Báo cáo / phân tích nhiều kỳ -> engine reporting + văn dài
            "REPORT": [
                "báo cáo doanh thu chi phí lợi nhuận quý này",
                "quý vừa rồi lãi hay lỗ",
                "phân tích lợi nhuận nửa năm đầu",
                "mặt hàng nào lãi nhất năm nay",
                "so sánh doanh thu quý này với quý trước",
                "tổng kết kinh doanh cả năm giúp tôi",
                "chi phí vận hành chiếm bao nhiêu phần trăm doanh thu",
                "tuyến nào đang lỗ",
            ],
            # Hỏi lý do cho một kết quả đã đưa ra -> diễn giải khối explain
            "EXPLAIN": [
                "vì sao lại chọn hãng xe này",
                "tại sao giá lại cao hơn lần trước",
                "giải thích giúp tôi cách ra con số này",
                "dựa vào đâu mà đề xuất nhập thêm hàng",
                "lý do hãng kia bị loại là gì",
                "căn cứ nào để nói mặt hàng này nên bỏ",
            ],
            # Hội thoại tự do
            "GENERAL": [
                "xin chào",
                "bạn có khỏe không",
                "cảm ơn bạn nhiều",
                "hôm nay thời tiết thế nào",
                "bạn tên là gì",
                "giúp tôi một chút",
                "bạn làm được những gì",
                "tôi nên bắt đầu từ đâu",
            ],
        }

        # Precompute embeddings cho tất cả ví dụ (bỏ qua khi chạy chế độ từ khoá)
        self.route_embeddings = (
            {
                route: self.embedder.encode(examples)
                for route, examples in self.routes.items()
            }
            if self.embedder is not None
            else {}
        )
        logger.info(
            "SemanticRouter sẵn sàng: %d nhánh, %d ví dụ, chế độ=%s",
            len(self.routes),
            sum(len(v) for v in self.routes.values()),
            "đầy đủ" if self.embedder is not None else "chỉ từ khoá",
        )

    @property
    def is_degraded(self) -> bool:
        """True = đang chạy chế độ từ khoá, không có embedding. Cho /health biết."""
        return self.embedder is None

    # -- lớp 1: từ khoá ----------------------------------------------------

    @staticmethod
    def _keyword_route(query: str):
        for route, pattern in _KEYWORD_RULES:
            if pattern.search(query):
                return route
        return None

    # -- lớp 2 + 3: embedding + biên ---------------------------------------

    def route_with_score(
        self,
        query: str,
        threshold: Optional[float] = None,
        margin: Optional[float] = None,
    ) -> dict:
        """
        Trả về dict: {route, score, margin, method}
        `method` cho biết quyết định đến từ đâu — hữu ích khi debug log.

        GENERAL là hội thoại tự do, không đọc tài liệu nào. Câu hỏi về chính doanh nghiệp khách mà rơi vào đó thì chuyển sang
        RETRIEVAL (`method="noi_bo"`). Chỉ xét câu ĐỊNH đi GENERAL, nên nhánh nào đã nhận câu thì vẫn giữ.
        """
        kq = self._chon_nhanh(query, threshold, margin)
        if kq["route"] == "GENERAL" and phai_tim_trong_kho(query):
            logger.info("Router: RETRIEVAL (câu hỏi nội bộ, thay cho GENERAL/%s)", kq["method"])
            return {**kq, "route": "RETRIEVAL", "method": "noi_bo"}
        return kq

    def _chon_nhanh(self, query: str, threshold: Optional[float], margin: Optional[float]) -> dict:
        """Ba lớp từ khoá, embedding, biên. Chỗ gọi dùng `route_with_score`."""
        threshold = self.DEFAULT_THRESHOLD if threshold is None else threshold
        margin = self.DEFAULT_MARGIN if margin is None else margin

        q = (query or "").strip()
        if not q:
            return {"route": "GENERAL", "score": 0.0, "margin": 0.0, "method": "empty"}

        # Lớp 1 — từ khoá
        kw = self._keyword_route(q)
        if kw:
            logger.info("Router: %s (từ khoá)", kw)
            return {"route": kw, "score": 1.0, "margin": 1.0, "method": "keyword"}

        # Không có embedder -> dừng ở lớp 1. GENERAL an toàn hơn đoán bừa vì nó
        # chỉ trả văn xuôi, không sinh JSON hay truy vấn DB sai.
        if self.embedder is None:
            logger.info("Router: GENERAL (chế độ từ khoá, không khớp luật nào)")
            return {
                "route": "GENERAL", "score": 0.0,
                "margin": 0.0, "method": "keyword_only_degraded",
            }

        # Lớp 2 — cosine similarity
        query_vec = self.embedder.encode([q])
        scores = {}
        for route, embeddings in self.route_embeddings.items():
            sims = _cosine_sim(query_vec, embeddings)
            scores[route] = float(np.max(sims))

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best_route, best_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        gap = best_score - second_score

        # Lớp 3 — kiểm tra ngưỡng và biên
        if best_score < threshold:
            logger.info(
                "Router: GENERAL (điểm %.2f dưới ngưỡng %.2f, ứng viên %s)",
                best_score, threshold, best_route,
            )
            return {
                "route": "GENERAL", "score": best_score,
                "margin": gap, "method": "below_threshold",
            }

        if gap < margin:
            # Hai nhánh sát nhau -> không đủ tin cậy để đi nhánh chuyên biệt.
            # GENERAL an toàn hơn vì nó chỉ trả lời văn xuôi, không sinh JSON
            # hay truy vấn DB sai.
            logger.info(
                "Router: GENERAL (biên hẹp %.3f giữa %s và %s)",
                gap, best_route, ranked[1][0],
            )
            return {
                "route": "GENERAL", "score": best_score,
                "margin": gap, "method": "narrow_margin",
            }

        logger.info("Router: %s (điểm %.2f, biên %.3f)", best_route, best_score, gap)
        return {
            "route": best_route, "score": best_score,
            "margin": gap, "method": "embedding",
        }

    def route(self, query: str, threshold: Optional[float] = None) -> str:
        """Giữ chữ ký cũ để code hiện có không gãy."""
        return self.route_with_score(query, threshold=threshold)["route"]


class ManagerAgent(BaseAgent):
    def __init__(self, engine, memory, kb=None):
        super().__init__(engine, "manager")
        self.kb = kb
        # Dùng chung embedder của KB nếu có -> tránh nạp model 2 lần lên VRAM.
        #
        # `loaded_embedder()` chứ KHÔNG phải `.embedder`: từ 03/08/2026 KB nạp
        # embedder lười, nên đọc thẳng thuộc tính ở đây sẽ kéo 600MB model xuống
        # ngay lúc khởi động — đúng thứ việc nạp lười sinh ra để tránh. Chưa nạp
        # thì router tự lo (và tự lùi về chế độ từ khoá nếu không nạp được).
        shared_embedder = kb.loaded_embedder() if hasattr(kb, "loaded_embedder") else None
        self.router = SemanticRouter(embedder=shared_embedder)

    # -- định tuyến --------------------------------------------------------

    def phan_loai(self, clean_text: str) -> dict:
        """
        Trả về {category, score, margin, method}. ĐỒNG BỘ: lớp embedding gọi `encode` của model (chặn).
        Đừng gọi thẳng trong `async def` khi câu có thể cần embedding: xem `cach_chay`.
        """
        result = self.router.route_with_score((clean_text or "").strip())
        return {
            "category": result["route"],
            "score": result["score"],
            "margin": result["margin"],
            "method": result["method"],
        }

    def cach_chay(self, clean_text: str) -> str:
        """
        Câu này nên được phân loại ở đâu để KHÔNG chặn event loop (AGENTS §4.1 quy tắc 2):

          "ngay"       lớp từ khoá tự quyết được, hoặc router không có embedder: chỉ là regex, vài micro giây,
                       chạy thẳng trên loop.
          "kho"        cần `encode` bằng đúng embedder mà kho tri thức đang dùng chung: PHẢI chạy trên worker
                       duy nhất của kho, để hai luồng không gọi cùng một model một lúc (BR-27).
          "ngoai_loop" cần `encode` bằng embedder RIÊNG của router: ra thread pool mặc định, không có gì để
                       tranh với kho.

        Đo 16/11/2026 (Thành, #85): gọi `encode` ngay trên loop thì khi kho bận, trễ router p95 230 đến 277 ms
        và trong lúc đó `/health` và mọi request khác phải chờ. Chủ dự án chọn hướng "đẩy sang kho".
        """
        q = (clean_text or "").strip()
        if self.router.embedder is None or self.router._keyword_route(q):
            return "ngay"
        kb = self.kb
        chung = getattr(kb, "loaded_embedder", None)
        if chung is not None and chung() is self.router.embedder:
            return "kho"
        return "ngoai_loop"

    async def analyze_task(self, clean_text: str) -> dict:
        """Giữ chữ ký cũ. Chỗ gọi trong `chat.py` dùng `phan_loai` + `cach_chay` để không chặn loop."""
        return self.phan_loai(clean_text)

    # -- helper chọn prompt ------------------------------------------------

    @staticmethod
    def _get_prompt(name: str, fallback_context: str = ""):
        """
        Lấy prompt theo tên; nếu prompts.py còn là bản cũ (chưa có prompt tách
        nhánh) thì lùi về CONSULT_SYSTEM để không vỡ runtime.
        """
        prompt = getattr(Prompts, name, None)
        if prompt is not None:
            return prompt
        logger.warning("Prompts.%s không tồn tại — dùng CONSULT_SYSTEM thay thế", name)
        return Prompts.CONSULT_SYSTEM

    # -- nhánh LOGISTICS ---------------------------------------------------

    async def extract_quote_request(self, message: str,
                                    history: list[dict] | None = None):
        """
        Trích xuất yêu cầu báo giá vận tải thành JSON theo schema QuoteExtraction.
        Cấu trúc do guided_json ép; trường thiếu là null — KHÔNG đoán (P1:
        đây là 1 trong 2 việc duy nhất LLM làm trong luồng báo giá).

        `history` để câu nối tiếp giữ được ngữ cảnh: "thế xe 3 tấn thì sao?"
        phải kế thừa tuyến đường từ lượt trước. Không có lịch sử thì trường
        thiếu vẫn là null -> chat.py hỏi lại, không đoán.
        """
        from src.core.schemas import QuoteExtraction
        return await self.generate_chat(
            system=self._get_prompt("LOGISTICS_EXTRACT_SYSTEM"),
            # Bơm "Hôm nay là..." — thiếu dòng này model không thể đổi
            # "ngày mai"/"thứ 3 tuần sau" ra YYYY-MM-DD (chỉ có thể bịa)
            user=Prompts.format_extraction_user(message),
            max_new_tokens=256,
            temperature=0.0,   # trích xuất cần xác định tuyệt đối
            json_schema=QuoteExtraction.model_json_schema(),
            history=history,
        )

    # -- nhánh TECHNICAL ---------------------------------------------------

    async def plan_or_ask(self, full_context: str):
        """Prompt sạch (không ChatML) -> để apply_chat_template lo định dạng."""
        return await self.generate_chat(
            system=Prompts.PLANNER_SYSTEM,
            user=full_context,
            max_new_tokens=256,
            temperature=0.1,
        )

    # -- nhánh GENERAL -----------------------------------------------------

    async def answer_general(self, task: str, history: list[dict] | None = None):
        """Hội thoại tự do, giải thích ngắn. KHÔNG tính toán — xem `_KHONG_TU_TINH`."""
        system = self._get_prompt("GENERAL_SYSTEM")
        return await self.generate_chat(
            system=system,
            user=task,
            max_new_tokens=384,
            temperature=0.3,
            history=history,
        )

    # -- nhánh RETRIEVAL ---------------------------------------------------

    async def answer_retrieval(self, task: str, context: str = "",
                               history: list[dict] | None = None):
        """
        Trả lời CHỈ dựa trên tài liệu nội bộ hoặc kết quả tìm kiếm web trong `context`.

        `context` rỗng chỉ xảy ra với câu kiến thức công khai mà tra web không ra gì (`chat.py` gắn sẵn lưu ý "dựa vào kiến thức của
        mô hình"). Không có tài liệu thì không dùng prompt "chỉ theo tài liệu".
        """
        if not context:
            return await self.answer_general(task, history=history)
        system = self._get_prompt("RETRIEVAL_SYSTEM").format(context=context)
        return await self.generate_chat(
            system=system,
            user=task,
            max_new_tokens=512,
            temperature=0.2,
            history=history,
        )

    # -- nhánh DATA_INTERNAL -----------------------------------------------

    async def answer_data(self, task: str, context: str = "",
                          history: list[dict] | None = None):
        """Trả lời CHỈ dựa trên dữ liệu thật lấy từ DB cửa hàng."""
        system = self._get_prompt("DATA_SYSTEM")
        ctx = context or "(chưa có dữ liệu)"
        system = system.format(context=ctx)
        return await self.generate_chat(
            system=system,
            user=task,
            max_new_tokens=384,
            temperature=0.1,   # thấp nhất: dữ liệu thật, không được bịa
            history=history,
        )

    # -- nhánh REPORT (văn dài) --------------------------------------------

    async def answer_report(self, task: str, context: str = "",
                            history: list[dict] | None = None):
        """
        Báo cáo/phân tích văn dài từ output engine tất định.

        Tách khỏi answer_general vì GENERAL cap "tối đa 5 câu" — đúng cho chat
        lúc đang lái xe, sai cho "báo cáo lãi lỗ quý này".
        """
        system = self._get_prompt("REPORT_SYSTEM").format(
            context=context or "(chưa có số liệu)"
        )
        return await self.generate_chat(
            system=system,
            user=task,
            max_new_tokens=MAX_REPORT_TOKENS,   # văn dài: gấp ~5 lần nhánh chat
            temperature=0.2,
            history=history,
        )

    # -- nhánh EXPLAIN (xAI) -----------------------------------------------

    async def explain_result(self, question: str, context: str,
                             history: list[dict] | None = None):
        """
        Diễn giải khối `explain` mà engine tất định trả về.

        Đây là việc thứ hai (và cuối) mà LLM được làm trong luồng quyết định
        (P1): struct -> ngôn ngữ tự nhiên. Không đánh giá lại, không tự tính.
        """
        system = self._get_prompt("EXPLAIN_SYSTEM").format(context=context)
        return await self.generate_chat(
            system=system,
            user=question,
            max_new_tokens=420,
            temperature=0.2,
            history=history,
        )

    # -- tương thích ngược -------------------------------------------------

    async def consult(self, task: str, context: str = "", history: str = ""):
        """
        Giữ lại cho code cũ (và cho src/api/routes/chat.py nếu chưa kịp sửa).
        Mặc định đi nhánh RETRIEVAL vì đó là hành vi gần nhất với bản cũ.
        """
        user = task if not history else f"{history}\n\n{task}"
        return await self.answer_retrieval(user, context=context)
