from __future__ import annotations

import json
from pathlib import Path

from offline_training import do_rag as dr
from src.core.knowledge import KnowledgeBase


def _kho_nho(tmp_path: Path, so_van_ban: int = 30) -> tuple[KnowledgeBase, list[str]]:
    """Kho giả lập có đủ đoạn (hơn 20) để top-20 không bao trọn kho, mỗi đoạn một bộ từ riêng."""
    cau = [
        f"Khoản k{i}a mục m{i}b quy định hạng h{i}c mức u{i}d áp dụng cho nhóm n{i}e từ ngày d{i}f."
        for i in range(so_van_ban)
    ]
    tai_lieu = [
        {"noi_dung": c, "source": f"van_ban_{i:02d}.txt", "loai_du_lieu": "cong_khai"}
        for i, c in enumerate(cau)
    ]
    kb = KnowledgeBase(
        persist_dir=str(tmp_path / "vec"),
        embedder=dr._MockEmbedder(),
        reranker=dr._MockReranker(),
        collection=dr._MockCollection(),
    )
    dr.nap_kho_mac_dinh(kb, "ws_test", tai_lieu)
    return kb, cau


def _cau_co_goi_y(i: int, cau: str) -> dict:
    cum_goi = " ".join(cau.split()[:10])
    return {
        "id": f"T_CGY_{i}",
        "doc_id": f"van_ban_{i:02d}.txt",
        "loai_du_lieu": "cong_khai",
        "nhom": dr.NHOM_CO_GOI_Y,
        "co_tai_lieu": True,
        "cau_hoi": f"Trong tài liệu số {i}, nội dung liên quan đến '{cum_goi}...' là gì?",
        "doan_chuan": cau,
        "cau_tra_loi_mau": "",
    }


def _cau_tu_nhien(i: int, cau: str, tra_loi_mau: str) -> dict:
    return {
        "id": f"T_TN_{i}",
        "doc_id": f"van_ban_{i:02d}.txt",
        "loai_du_lieu": "noi_bo_go_tay",
        "nhom": dr.NHOM_TU_NHIEN,
        "co_tai_lieu": True,
        "cau_hoi": cau,
        "doan_chuan": cau,
        "cau_tra_loi_mau": tra_loi_mau,
    }


def _cau_ngoai_kho(i: int) -> dict:
    return {
        "id": f"T_TC_{i}",
        "doc_id": f"ngoai_kho_{i:02d}",
        "loai_du_lieu": "noi_bo_go_tay",
        "nhom": dr.NHOM_TU_NHIEN,
        "co_tai_lieu": False,
        "cau_hoi": f"Chính sách thưởng doanh số quý {i} cho nhân viên kinh doanh quy định thế nào?",
        "doan_chuan": "",
        "cau_tra_loi_mau": "",
    }


def test_khop_nhan_bang_chuoi_nguyen_van_khong_phu_thuoc_khoang_trang():
    doan = "Nghị định 174/2025/NĐ-CP\n  áp dụng   thuế suất   8% cho dầu mỡ bôi trơn."
    assert dr.doan_khop_nhan(doan, "áp dụng thuế suất 8% cho dầu mỡ bôi trơn") is True
    assert dr.doan_khop_nhan(doan, "áp dụng thuế suất 10%") is False
    assert dr.doan_khop_nhan(doan, "") is False


def test_xac_suat_may_rui_ngau_nhien():
    assert abs(dr.xac_suat_may_rui(100, 1, 20) - 0.20) < 1e-9
    assert dr.xac_suat_may_rui(10, 1, 15) == 1.0
    assert dr.xac_suat_may_rui(0, 1, 15) == 0.0


def test_cluster_bootstrap_ci_bao_quanh_gia_tri_trung_binh():
    cum = {
        "doc_1": [{"r20": 1.0}, {"r20": 1.0}],
        "doc_2": [{"r20": 0.5}],
        "doc_3": [{"r20": 0.0}],
    }
    ci = dr.cluster_bootstrap_ci(cum, "r20", so_vong=300, seed=42)
    assert ci is not None
    lo, hi = ci
    assert 0.0 <= lo <= hi <= 1.0


def test_khoang_tin_cay_khong_uoc_luong_duoc_thi_la_none_khong_phai_khoang_rong():
    # Một cụm: (tb, tb) đọc như "chắc chắn đúng tb". Bộ đề rỗng: (0, 0) đọc như "chắc chắn bằng 0".
    assert dr.cluster_bootstrap_ci({}, "r20") is None
    assert dr.cluster_bootstrap_ci({"doc_1": [{"r20": 1.0}, {"r20": 0.0}]}, "r20") is None


def test_danh_gia_tren_thu_muc_mau_nho_va_grounding(tmp_path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "chinh_sach_cua_hang.txt").write_text(
        (dr.DOCS_DIR / "chinh_sach_cua_hang.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (docs_dir / "nghi_dinh_mau.md").write_text(
        "# Nghị định 174/2025/NĐ-CP\n\n"
        "Điều 1. Sản phẩm dầu mỏ tinh chế bao gồm dầu mỡ bôi trơn được áp dụng mức thuế suất GTGT 8% "
        "từ ngày 01/07/2025 đến hết ngày 31/12/2026 theo quy định hiện hành.\n",
        encoding="utf-8",
    )

    de_path = tmp_path / "eval.jsonl"
    cau_hoi = dr.tao_bo_de_tu_corpus(de_path, docs_dir)
    assert any(c["loai_du_lieu"] == "noi_bo_go_tay" and c["co_tai_lieu"] for c in cau_hoi)
    assert any(not c["co_tai_lieu"] for c in cau_hoi)
    assert all(c["nhom"] in (dr.NHOM_TU_NHIEN, dr.NHOM_CO_GOI_Y) for c in cau_hoi)

    tai_lieu = dr.doc_corpus_tu_thu_muc(docs_dir)
    kb = KnowledgeBase(
        persist_dir=str(tmp_path / "vec"),
        embedder=dr._MockEmbedder(),
        reranker=dr._MockReranker(),
        collection=dr._MockCollection(),
    )
    dr.nap_kho_mac_dinh(kb, "ws_test", tai_lieu)
    kq = dr.danh_gia_cau_hinh(kb, "ws_test", cau_hoi, ten="test_mock")

    assert kq.nhom_ten == dr.NHOM_CHINH
    assert kq.n_cau_co_tai_lieu >= 15
    assert kq.n_cau_tu_choi == sum(1 for c in cau_hoi if not c["co_tai_lieu"]) >= 28
    assert kq.recall_15 is not None and kq.recall_20 is not None and kq.mrr is not None
    assert 0.0 <= kq.recall_15 <= kq.recall_20 <= 1.0
    assert 0.0 <= kq.mrr <= 1.0
    assert [d["nguong"] for d in kq.duong_cong_nguong] == sorted({0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, dr.RELEVANCE_THRESHOLD})


def test_nhom_co_goi_y_khong_lot_vao_so_chinh(tmp_path):
    """
    Câu hỏi máy trích đã chèn sẵn 10 chữ đầu của đáp án nên truy hồi gần như luôn trúng. Nếu gộp
    chung thì Recall chung trông cao dù chưa có câu hỏi người gõ nào được đo.
    """
    kb, cau = _kho_nho(tmp_path)
    bo = [_cau_co_goi_y(i, cau[i]) for i in range(5)]

    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo)

    assert kq.nhom_ten == dr.NHOM_TU_NHIEN
    assert kq.n_cau_co_tai_lieu == 0
    assert kq.recall_15 is None and kq.recall_20 is None and kq.mrr is None
    assert kq.recall_20_ci is None and kq.may_rui_20 is None

    goi_y = kq.nhom_khac[dr.NHOM_CO_GOI_Y]
    assert goi_y.nhom_ten == dr.NHOM_CO_GOI_Y
    assert goi_y.n_cau_co_tai_lieu == 5
    assert goi_y.recall_20 == 1.0


def test_hai_nhom_duoc_do_rieng_va_nhom_chinh_khong_chua_cau_goi_y(tmp_path):
    kb, cau = _kho_nho(tmp_path)
    bo = [_cau_tu_nhien(0, cau[0], cau[0])] + [_cau_co_goi_y(i, cau[i]) for i in range(1, 5)]

    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo)

    assert kq.n_cau_co_tai_lieu == 1
    assert dr.NHOM_TU_NHIEN not in kq.nhom_khac
    assert kq.nhom_khac[dr.NHOM_CO_GOI_Y].n_cau_co_tai_lieu == 4


def test_chi_co_cau_ngoai_kho_thi_ti_le_chua_do_la_none(tmp_path):
    """Không câu nào có tài liệu thì Recall, MRR, trung thực số liệu, từ chối nhầm đều CHƯA ĐO."""
    kb, _ = _kho_nho(tmp_path)
    bo = [_cau_ngoai_kho(i) for i in range(1, 4)]

    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo)

    assert kq.n_cau_co_tai_lieu == 0 and kq.n_cau_tu_choi == 3
    assert kq.recall_15 is None and kq.recall_20 is None and kq.mrr is None
    assert kq.false_refusal_rate is None
    assert kq.grounding_ok_rate is None
    assert kq.grounding_checked == 0 and kq.grounding_doi_tuong == 0
    assert kq.refusal_recall is not None  # có câu ngoài kho nên đo được
    assert all(d["recall_top3"] is None for d in kq.duong_cong_nguong)
    assert all(d["false_refusal_rate"] is None for d in kq.duong_cong_nguong)


def test_grounding_khong_co_mau_so_thi_none_va_so_dem_tach_ro(tmp_path):
    """
    Hệ thống trả lời 2 câu nhưng chỉ 1 câu có đáp án mẫu để kiểm: tỷ lệ tính trên 1 câu đó, và
    báo cáo nói rõ 1/1 trên 2 câu trả lời. Không câu nào có đáp án mẫu thì không có tỷ lệ.
    """
    kb, cau = _kho_nho(tmp_path)

    mot_phan = dr.danh_gia_cau_hinh(
        kb, "ws_test", [_cau_tu_nhien(0, cau[0], cau[0]), _cau_tu_nhien(1, cau[1], "")]
    )
    assert mot_phan.grounding_doi_tuong == 2
    assert mot_phan.grounding_checked == 1
    assert mot_phan.grounding_ok == 1
    assert mot_phan.grounding_ok_rate == 1.0

    khong_mau = dr.danh_gia_cau_hinh(kb, "ws_test", [_cau_tu_nhien(1, cau[1], "")])
    assert khong_mau.grounding_doi_tuong == 1
    assert khong_mau.grounding_checked == 0
    assert khong_mau.grounding_ok_rate is None


def test_json_ghi_so_mau_so_va_null_cho_cai_chua_do(tmp_path):
    kb, cau = _kho_nho(tmp_path)
    bo = [_cau_ngoai_kho(1), _cau_co_goi_y(2, cau[2])]

    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo, ten="cau_hinh_thu")
    (phan_tu,) = dr.ket_qua_ra_json([kq])
    doc_lai = json.loads(json.dumps(phan_tu, ensure_ascii=False))

    assert doc_lai["ten"] == "cau_hinh_thu"
    assert doc_lai["nhom"] == dr.NHOM_TU_NHIEN
    for khoa in ("grounding_doi_tuong", "grounding_checked", "grounding_ok", "grounding_ok_rate"):
        assert khoa in doc_lai
    assert doc_lai["grounding_ok_rate"] is None
    assert doc_lai["grounding_cham"] == dr.GROUNDING_CHAM
    assert doc_lai["recall_20"] is None
    assert doc_lai["recall_20_ci"] is None
    assert doc_lai["nhom_khac"][dr.NHOM_CO_GOI_Y]["recall_20"] == 1.0


def test_bao_cao_in_chua_do_thay_vi_con_so_va_khong_tuyen_dat(tmp_path, capsys):
    kb, _ = _kho_nho(tmp_path)
    bo = [_cau_ngoai_kho(1), _cau_ngoai_kho(2)]
    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo)

    dr.in_bao_cao([kq], bo, Path("eval.jsonl"))
    out = capsys.readouterr().out

    assert dr.CHUA_DO in out
    assert "CHƯA ĐO" in out
    assert "(ĐẠT)" not in out
    # ghi rõ thứ được chấm: đáp án mẫu của bộ đề, không phải câu Brain sinh ra
    assert "ĐÁP ÁN MẪU" in out and "không phải câu Brain sinh" in out


def test_nhom_cua_cau_hoi_doc_khoa_ro_va_suy_ra_cho_bo_de_cu():
    assert dr.nhom_cua_cau_hoi({"nhom": "tu_nhien", "loai_du_lieu": "cong_khai"}) == "tu_nhien"
    assert dr.nhom_cua_cau_hoi({"loai_du_lieu": "cong_khai"}) == dr.NHOM_CO_GOI_Y
    assert dr.nhom_cua_cau_hoi({"loai_du_lieu": "noi_bo_go_tay"}) == dr.NHOM_TU_NHIEN


def test_bo_de_da_commit_gan_nhom_dung_va_cau_co_goi_y_that_su_lo_dap_an():
    rows = [
        json.loads(line)
        for line in dr.DEFAULT_DATASET_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert rows
    for r in rows:
        assert r["nhom"] == (dr.NHOM_CO_GOI_Y if r["loai_du_lieu"] == "cong_khai" else dr.NHOM_TU_NHIEN), r["id"]
        if r["nhom"] == dr.NHOM_CO_GOI_Y:
            cum = " ".join(r["doan_chuan"].split()[:10])
            assert cum in r["cau_hoi"], r["id"]  # lý do phải tách nhóm
        else:
            assert r["da_ra_soat_nguoi"] is True, r["id"]


def test_cau_ngoai_kho_cua_minh_nam_trong_nhom_tu_nhien_va_khop_bo_de_da_commit():
    """Tám câu nhãn B ở #126 là câu người thật viết trước khi đọc kho; bộ đề đã commit phải khớp mã sinh ra."""
    sinh = dr._cau_hoi_minh_nhan_b()
    assert [c["id"] for c in sinh] == [f"RAG_MB_{i:03d}" for i in range(1, 9)]
    for c in sinh:
        assert c["nhom"] == dr.NHOM_TU_NHIEN
        assert c["co_tai_lieu"] is False and c["doan_chuan"] == ""
        assert c["da_ra_soat_nguoi"] is True
    # giữ nguyên chữ của người viết, kể cả lỗi gõ
    assert "quy đinh bên mình có cho tài xế đổ dầu ngoài trạm ko" in [c["cau_hoi"] for c in sinh]

    trong_file = [
        json.loads(line)
        for line in dr.DEFAULT_DATASET_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r for r in trong_file if r["id"].startswith("RAG_MB_")] == sinh


def test_cli_do_rag_mock_va_ablation_xuat_json(tmp_path, capsys):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "chinh_sach_cua_hang.txt").write_text(
        (dr.DOCS_DIR / "chinh_sach_cua_hang.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    de_path = tmp_path / "eval.jsonl"
    json_out = tmp_path / "ket_qua.json"
    rc = dr.main([
        "--de", str(de_path),
        "--docs-dir", str(docs_dir),
        "--mock",
        "--ablation",
        "--json", str(json_out),
    ])
    assert rc == 0

    out_txt = capsys.readouterr().out
    assert "Recall@15" in out_txt
    assert "Recall@20" in out_txt
    assert "MRR" in out_txt
    assert "Đường cong ngưỡng ViRanker" in out_txt
    assert "Trung thực số liệu" in out_txt

    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert len(data) == 4
    assert [d["ten"] for d in data] == [
        "1_mac_dinh_hybrid+rerank",
        "2_chia_doan_128tok",
        "3_tat_viranker",
        "4_chi_vector_khong_bm25",
    ]
    for d in data:
        assert d["nhom"] == dr.NHOM_TU_NHIEN
        assert d["grounding_checked"] <= d["grounding_doi_tuong"]
        assert "grounding_ok" in d and "nhom_khac" in d


def test_duong_mac_dinh_cua_bo_do_khop_kb_search(tmp_path):
    """Đường mặc định của bộ đo phải cho đúng đoạn và điểm mà `KnowledgeBase.search` trả (R4)."""
    kb, cau = _kho_nho(tmp_path)
    cau_hoi = [cau[i] for i in range(0, 30, 3)] + ["Chính sách thưởng doanh số quý 4 quy định thế nào?"]
    for q in cau_hoi:
        that = kb.search("ws_test", q, top_k=3)
        cua_do = [p for p in dr.truy_hoi_ung_vien(kb, "ws_test", q, n_dense=10, n_bm25=5, tong_doan_kha_dung=30)
                  if p.score >= dr.RELEVANCE_THRESHOLD][:3]
        assert [(p.text, p.score) for p in cua_do] == [(p.text, p.score) for p in that], q


def test_bo_do_va_search_lay_ung_vien_bang_cung_mot_ham_va_cung_do_sau(tmp_path, monkeypatch):
    kb, cau = _kho_nho(tmp_path)
    goi: list[tuple] = []
    that = kb.lay_ung_vien
    monkeypatch.setattr(kb, "lay_ung_vien", lambda *a: goi.append(a[3:]) or that(*a))
    kb.search("ws_test", cau[0])
    dr.truy_hoi_ung_vien(kb, "ws_test", cau[0])
    assert len(goi) == 2 and goi[0] == goi[1]


def test_dap_an_khong_nam_tron_trong_doan_nao_van_tinh_la_truot_va_dem(tmp_path, capsys):
    kb, cau = _kho_nho(tmp_path)
    cat_doi = _cau_tu_nhien(0, cau[0], "")
    cat_doi["doan_chuan"] = cau[0] + " " + cau[1]      # trải qua hai văn bản: không đoạn nào chứa trọn
    bo = [cat_doi, _cau_tu_nhien(2, cau[2], "")]
    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo)
    assert kq.n_cau_khong_the_trung == 1 and kq.n_cau_co_tai_lieu == 2
    assert kq.recall_20 == 0.5, "bỏ câu đó khỏi mẫu số thì Recall thành 1.0"
    dr.in_bao_cao([kq], bo, tmp_path)
    assert "CHƯA ĐO: cách chấm chỉ cho tối đa 0.500" in capsys.readouterr().out


def test_tat_reranker_thi_chi_so_tu_choi_va_duong_cong_la_null(tmp_path):
    kb, cau = _kho_nho(tmp_path)
    bo = [_cau_tu_nhien(0, cau[0], cau[0]), _cau_ngoai_kho(1)]
    kq = dr.danh_gia_cau_hinh(kb, "ws_test", bo, dung_reranker=False)
    assert kq.refusal_precision is None and kq.refusal_recall is None and kq.false_refusal_rate is None
    assert kq.duong_cong_nguong == []
    assert dr.ket_qua_ra_json([kq])[0]["refusal_recall"] is None
    dr.in_bao_cao([kq], bo, tmp_path)       # đường in không được vỡ vì None / đường cong rỗng


def test_tat_bm25_van_lay_du_15_va_20_ung_vien(tmp_path, monkeypatch):
    kb, cau = _kho_nho(tmp_path)
    sau: list[int] = []
    that = dr.truy_hoi_ung_vien

    def ghi(*a, **kw):
        sau.append(kw["n_dense"] + (kw["n_bm25"] if kw["dung_bm25"] else 0))
        return that(*a, **kw)

    monkeypatch.setattr(dr, "truy_hoi_ung_vien", ghi)
    dr.danh_gia_cau_hinh(kb, "ws_test", [_cau_tu_nhien(0, cau[0], "")], dung_bm25=False)
    assert sau == [15, 20]


def test_embedder_gia_tat_dinh_giua_cac_tien_trinh():
    import subprocess
    import sys

    ma = "from offline_training.do_rag import _MockEmbedder as E; print(E()._vec('dau nhot 15W40 thung'))"
    ra = {subprocess.run([sys.executable, "-c", ma], capture_output=True, text=True, env={**__import__("os").environ, "PYTHONHASHSEED": h}, check=True).stdout
          for h in ("1", "2")}
    assert len(ra) == 1


def test_chuyen_sang_web_la_o_rieng_khong_phai_tra_loi(tmp_path, monkeypatch):
    kb, cau = _kho_nho(tmp_path)

    class ChoWeb:
        allow = True

    monkeypatch.setattr(dr, "decide_web_fallback", lambda q: ChoWeb())
    cau_la = _cau_tu_nhien(0, cau[0], "có đáp án mẫu 123")
    cau_la["cau_hoi"] = "zzz qqq www"                       # không đoạn nào vượt ngưỡng
    kq = dr.danh_gia_cau_hinh(kb, "ws_test", [cau_la])
    assert kq.n_chuyen_web == 1 and kq.grounding_doi_tuong == 0 and kq.grounding_ok_rate is None
    assert kq.false_refusal_rate == 0.0
