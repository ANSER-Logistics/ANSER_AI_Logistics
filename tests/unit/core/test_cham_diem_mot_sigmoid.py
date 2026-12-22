"""
tests/unit/core/test_cham_diem_mot_sigmoid.py — điểm liên quan chỉ đi qua ĐÚNG MỘT lần sigmoid.

Trước 22/12/2026 điểm đi qua hai lần: `CrossEncoder.predict` của sentence-transformers tự áp sigmoid cho model một nhãn, rồi `cham_diem`
áp thêm lần nữa. Đầu vào của lần hai là số trong 0..1, nên điểm cuối nằm gọn trong 0,50..0,73: ngưỡng 0,5 không loại được đoạn nào và
kho không bao giờ trả rỗng (#214 đo `refusal_recall` 0,0).

Reranker giả của các test khác trả logit thô, tức không giống thư viện thật ở đúng chỗ này, nên không test nào đỏ. Reranker giả ở đây
bắt chước thư viện: không truyền `activation_fn` thì tự áp sigmoid.
"""

from __future__ import annotations

import math

import pytest

from src.core import config
from src.core.knowledge import KnowledgeBase


class RerankerNhuThuVien:
    """`predict` như `CrossEncoder` 5.7: `activation_fn=None` thì dùng activation mặc định của model một nhãn, là sigmoid."""

    def __init__(self, logit: dict[str, float]):
        self.logit = logit

    def predict(self, pairs, activation_fn=None, **kwargs):
        ham = activation_fn or (lambda x: 1.0 / (1.0 + math.exp(-x)))
        return [ham(self.logit[doan]) for _, doan in pairs]


LOGIT = {"đúng ý": 4.0, "ở giữa": 0.0, "lạc đề": -4.0}


def _ung_vien():
    return [(doan, {"source": f"{i}.md", "chunk_index": i}) for i, doan in enumerate(LOGIT)]


def _kb(reranker) -> KnowledgeBase:
    return KnowledgeBase(embedder=object(), reranker=reranker, collection=object())


def test_diem_la_sigmoid_cua_logit_mot_lan():
    diem = {doan: s for s, doan, _ in _kb(RerankerNhuThuVien(LOGIT)).cham_diem("câu hỏi", _ung_vien())}
    assert diem["đúng ý"] == pytest.approx(0.982, abs=1e-3)
    assert diem["ở giữa"] == pytest.approx(0.5)
    assert diem["lạc đề"] == pytest.approx(0.018, abs=1e-3), "sigmoid hai lần cho 0,504: đoạn lạc đề vẫn qua ngưỡng 0,5"


def test_moi_doan_deu_lac_de_thi_search_tra_rong(monkeypatch):
    kb = _kb(RerankerNhuThuVien(dict.fromkeys(LOGIT, -4.0)))
    monkeypatch.setattr(kb, "lay_ung_vien", lambda *a, **k: _ung_vien())
    assert kb.search("shop_a", "câu không có trong kho", top_k=3) == []


@pytest.mark.parametrize("cau, doan_reranker_thay", [
    ("phi ship noi thanh bao nhieu", "Noi thanh 25.000 dong"),
    ("phí ship noi thanh bao nhieu", "Nội thành 25.000 đồng"),      # còn một chữ có dấu: giữ nguyên đoạn
])
def test_cau_khong_dau_cham_voi_ban_khong_dau_cua_doan(cau, doan_reranker_thay):
    """Đo 22/12/2026: cặp lệch dấu được ViRanker thật cho điểm sát 0 dù đúng đoạn. Đoạn trả về cho người dùng vẫn nguyên dấu."""
    thay: list[str] = []

    class _Ghi:
        def predict(self, pairs, activation_fn=None, **kwargs):
            thay.extend(doan for _, doan in pairs)
            return [4.0] * len(pairs)

    ra = _kb(_Ghi()).cham_diem(cau, [("Nội thành 25.000 đồng", {"source": "a.md", "chunk_index": 0})])
    assert thay == [doan_reranker_thay]
    assert ra[0][1] == "Nội thành 25.000 đồng"


def test_crossencoder_that_cung_chi_mot_sigmoid(tmp_path):
    """Thư viện thật, model tí hon dựng tại chỗ (không tải gì). CI không cài torch nên bỏ qua ở đó (SKIP_DA_KHAI)."""
    torch = pytest.importorskip("torch")
    st = pytest.importorskip("sentence_transformers")
    tf = pytest.importorskip("transformers")

    tu = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *(f"w{i}" for i in range(50))]
    (tmp_path / "vocab.txt").write_text("\n".join(tu), encoding="utf-8")
    tf.BertTokenizerFast(vocab_file=str(tmp_path / "vocab.txt")).save_pretrained(tmp_path)
    torch.manual_seed(0)
    model = tf.BertForSequenceClassification(tf.BertConfig(
        vocab_size=len(tu), hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
        intermediate_size=16, max_position_embeddings=64, num_labels=1,
    ))
    with torch.no_grad():
        model.classifier.bias.fill_(-6.0)      # mọi cặp đều ra logit rất âm: lạc đề
    model.save_pretrained(tmp_path)

    ce = st.CrossEncoder(str(tmp_path), device="cpu")
    ung_vien = [(f"w{i} w{i + 1}", {"source": "a.md", "chunk_index": i}) for i in range(5)]
    logit = ce.predict([["w1 w2", doan] for doan, _ in ung_vien], activation_fn=torch.nn.Identity())
    diem = [s for s, _, _ in _kb(ce).cham_diem("w1 w2", ung_vien)]
    assert diem == pytest.approx([1.0 / (1.0 + math.exp(-float(x))) for x in logit], abs=1e-5)
    assert max(diem) < 0.1


# ---------------------------------------------------------------------------
# KB_RELEVANCE_THRESHOLD: rỗng là mặc định, hỏng là lỗi to
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tho", ["", "  "])
def test_nguong_rong_la_mac_dinh(monkeypatch, tho):
    """Compose truyền chuỗi RỖNG khi .env không đặt; `float("")` sẽ làm Brain không khởi động."""
    monkeypatch.setenv("KB_RELEVANCE_THRESHOLD", tho)
    assert config.kb_relevance_threshold() == config.KB_RELEVANCE_THRESHOLD_MAC_DINH


def test_mac_dinh_nam_giua_hai_nhom_diem_da_do():
    """
    Đo 22/12/2026 (107 câu, ViRanker thật): câu ngoài kho cao thứ nhì được 0,056, câu có đáp án thấp nhất còn giữ được 0,247. Mặc định
    ra khỏi khoảng này thì hoặc trả đoạn lạc đề, hoặc từ chối câu có đáp án: đổi thì phải kèm số đo mới (#34).
    """
    assert 0.056 < config.KB_RELEVANCE_THRESHOLD_MAC_DINH < 0.247


def test_nguong_hop_le(monkeypatch):
    monkeypatch.setenv("KB_RELEVANCE_THRESHOLD", " 0.35 ")
    assert config.kb_relevance_threshold() == 0.35


@pytest.mark.parametrize("tho", ["abc", "0", "1", "-0.2", "60", "nan", "0,5"])
def test_nguong_hong_la_loi_to(monkeypatch, tho):
    monkeypatch.setenv("KB_RELEVANCE_THRESHOLD", tho)
    with pytest.raises(ValueError, match="KB_RELEVANCE_THRESHOLD"):
        config.kb_relevance_threshold()
