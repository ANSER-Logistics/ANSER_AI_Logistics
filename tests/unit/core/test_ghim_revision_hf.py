"""
tests/unit/core/test_ghim_revision_hf.py — model Brain tự nạp từ Hugging Face phải ghim commit (#306).

Lý do: GHSA-29pf-2h5f-8g72 (#287). `config.json` của repo chứa `_attn_implementation_internal` thì `from_pretrained()` tải
và chạy mã từ repo khác, vượt `trust_remote_code=False`; `transformers` 4.x không có bản vá. Nạp theo tên không ghim là tải
bản mới nhất mỗi lần khởi động. Không tải model nào: `sentence_transformers` được thay bằng mô-đun giả ghi lại tham số.
"""

from __future__ import annotations

import logging
import sys
import types

import pytest

from src.core import config, knowledge
from src.core.config import (
    KB_EMBEDDER_MAC_DINH,
    KB_RERANKER_MAC_DINH,
    REVISION_GHIM,
    hf_revision,
    kb_embedder_revision,
    kb_reranker_revision,
)

MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
BIEN = ("KB_EMBEDDER_ID", "KB_RERANKER_ID", "KB_EMBEDDER_REVISION", "KB_RERANKER_REVISION")


@pytest.fixture(autouse=True)
def _env_sach(monkeypatch):
    for b in BIEN:
        monkeypatch.delenv(b, raising=False)
    # Mô-đun giả chỉ có trong tiến trình này. Để bước thử nạp (#289) bật thì trên Windows tiến trình con nạp model THẬT.
    monkeypatch.setenv("KB_KIEM_TRUOC", "0")


@pytest.fixture
def st_gia(monkeypatch):
    """Thay `sentence_transformers` bằng mô-đun giả; trả dict {lớp: (tên, kwargs)} của lần dựng gần nhất."""
    da_goi: dict[str, tuple[str, dict]] = {}

    def lop(khoa):
        class _Gia:
            def __init__(self, ten, **kwargs):
                da_goi[khoa] = (ten, kwargs)
        return _Gia

    gia = types.ModuleType("sentence_transformers")
    gia.SentenceTransformer = lop("st")  # type: ignore[attr-defined]
    gia.CrossEncoder = lop("ce")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", gia)
    return da_goi


# --- bảng commit ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model_id", [KB_EMBEDDER_MAC_DINH, KB_RERANKER_MAC_DINH, MINILM])
def test_moi_model_mac_dinh_deu_co_commit_ghim_dung_dang_sha1(model_id):
    rev = REVISION_GHIM[model_id]
    assert len(rev) == 40 and all(c in "0123456789abcdef" for c in rev), rev


def test_mac_dinh_tra_commit_ghim():
    assert kb_embedder_revision() == REVISION_GHIM[KB_EMBEDDER_MAC_DINH]
    assert kb_reranker_revision() == REVISION_GHIM[KB_RERANKER_MAC_DINH]


def test_env_ghi_de_commit(monkeypatch):
    monkeypatch.setenv("KB_EMBEDDER_REVISION", "a" * 40)
    monkeypatch.setenv("KB_RERANKER_REVISION", " " + "b" * 40 + " ")
    assert kb_embedder_revision() == "a" * 40
    assert kb_reranker_revision() == "b" * 40


def test_env_rong_thi_van_dung_commit_ghim(monkeypatch):
    monkeypatch.setenv("KB_EMBEDDER_REVISION", "  ")
    assert kb_embedder_revision() == REVISION_GHIM[KB_EMBEDDER_MAC_DINH]


def test_thu_muc_cuc_bo_thi_khong_truyen_revision(monkeypatch, tmp_path):
    monkeypatch.setenv("KB_EMBEDDER_ID", str(tmp_path))
    monkeypatch.setenv("KB_EMBEDDER_REVISION", "a" * 40)      # có đặt cũng bỏ: thư mục không có commit Hugging Face
    assert kb_embedder_revision() is None


def test_model_la_chua_ghim_thi_none_va_canh_bao(monkeypatch, caplog):
    monkeypatch.setenv("KB_RERANKER_ID", "ai-do/model-la")
    with caplog.at_level(logging.WARNING, logger="projecta.config"):
        assert kb_reranker_revision() is None
    assert "KHÔNG ghim commit" in caplog.text and "KB_RERANKER_REVISION" in caplog.text


def test_doi_env_sau_import_van_co_hieu_luc(monkeypatch):
    """Hàm đọc env lúc gọi, không phải hằng số lúc import (cùng lý do với `kb_embedder_id`)."""
    monkeypatch.setenv("KB_EMBEDDER_REVISION", "c" * 40)
    assert config.kb_embedder_revision() == "c" * 40


# --- ba chỗ nạp model ----------------------------------------------------------------------------------------------

def test_kho_tri_thuc_truyen_revision_cho_embedder_va_reranker(st_gia):
    kb = knowledge.KnowledgeBase("./data/vector_db")
    _ = kb.embedder
    _ = kb.reranker
    assert st_gia["st"] == (KB_EMBEDDER_MAC_DINH, {"device": kb.device, "revision": REVISION_GHIM[KB_EMBEDDER_MAC_DINH]})
    ten, kw = st_gia["ce"]
    assert ten == KB_RERANKER_MAC_DINH and kw["revision"] == REVISION_GHIM[KB_RERANKER_MAC_DINH]


def test_kho_tri_thuc_model_chua_ghim_thi_khong_truyen_revision(st_gia, monkeypatch):
    """Không truyền `revision=None`: giữ đúng lời gọi cũ cho model người vận hành tự chọn."""
    monkeypatch.setenv("KB_EMBEDDER_ID", "ai-do/embedder-la")
    monkeypatch.setenv("KB_RERANKER_ID", "ai-do/reranker-la")
    kb = knowledge.KnowledgeBase("./data/vector_db")
    _ = kb.embedder
    _ = kb.reranker
    assert "revision" not in st_gia["st"][1] and "revision" not in st_gia["ce"][1]


def test_reranker_giu_max_length_khi_them_revision(st_gia, monkeypatch):
    monkeypatch.setenv("KB_RERANKER_MAX_LENGTH", "384")
    kb = knowledge.KnowledgeBase("./data/vector_db")
    _ = kb.reranker
    kw = st_gia["ce"][1]
    assert kw["max_length"] == 384 and kw["revision"] == REVISION_GHIM[KB_RERANKER_MAC_DINH]


def test_tien_trinh_thu_nhan_dung_tham_so_nap_that(st_gia, monkeypatch):
    """#289 + #306: tiến trình thử nạp phải nhận cùng `revision` (và `max_length`) với lần nạp thật."""
    da_thu: dict[str, tuple[str, dict]] = {}
    monkeypatch.setattr(
        knowledge.kiem_nap_model, "kiem_truoc",
        lambda loai, ten, tham_so: da_thu.__setitem__(loai, (ten, dict(tham_so))),
    )
    monkeypatch.setenv("KB_RERANKER_MAX_LENGTH", "384")
    kb = knowledge.KnowledgeBase("./data/vector_db")
    _ = kb.embedder
    _ = kb.reranker
    assert da_thu["embedder"] == st_gia["st"]
    ten, kw = st_gia["ce"]
    assert da_thu["reranker"] == (ten, kw)
    assert da_thu["embedder"][1]["revision"] == REVISION_GHIM[KB_EMBEDDER_MAC_DINH]
    assert da_thu["reranker"][1]["revision"] == REVISION_GHIM[KB_RERANKER_MAC_DINH]


def test_router_tu_nap_minilm_cung_ghim_commit(st_gia, monkeypatch):
    """`SemanticRouter` tự nạp embedder ở ENV=GPU/COLAB: cũng phải ghim, bảng commit lấy từ `config.py` (R4)."""
    from src.agents.manager import SemanticRouter

    torch_gia = types.ModuleType("torch")
    torch_gia.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch_gia)
    monkeypatch.setenv("ENV", "GPU")
    SemanticRouter._try_load_embedder(MINILM)
    assert st_gia["st"] == (MINILM, {"device": "cpu", "revision": REVISION_GHIM[MINILM]})


def test_hf_revision_khong_bien_env_van_dung_bang():
    assert hf_revision(MINILM) == REVISION_GHIM[MINILM]
