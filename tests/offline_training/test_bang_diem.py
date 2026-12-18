"""Phần thuần của bảng điểm backtest (Brain#117): đọc kết quả, không điền 0 khi thiếu, đánh dấu chỗ đổi bộ đề. Số liệu bịa."""

from __future__ import annotations

import json

from offline_training import bang_diem as bd


def _dong(commit: str, **chi_so) -> dict:
    return {"luc": "2026-12-09T00:00:00+00:00", "commit": commit, "nhanh": "x", "chi_so": chi_so}


def test_doc_ket_qua_hai_bo_do_giu_so_dem_va_noi_trong_hay_ngoai_mau():
    ke_toan = {"gieo_loi": {"tóm_tắt": {"bắt_được": 7, "số_ca": 9, "ca_không_báo_oan": 8}, "ca": [{"ma": "a"}]}}
    kq = bd.tu_ke_toan(ke_toan, b"so")
    assert bd.o_chu(kq["soát sổ: bắt được lỗi gieo"]) == "7/9" and kq["soát sổ: ca không báo oan"]["mau"] == bd.TRONG

    nghiep_vu = {"tong_hop": {"dev/all": {"n": 10, "dung": 9}}}
    kq = bd.tu_nghiep_vu(nghiep_vu, b"de")
    assert list(kq) == ["câu nghiệp vụ: chọn đúng công cụ (dev)"], "không có tập holdout thì không bịa ô holdout"


def test_pytest_dem_ca_loi_va_chet_giua_chung_thi_khong_co_so():
    kq = bd.tu_pytest("....\n2 failed, 40 passed, 3 skipped, 1 error in 12.30s (0:00:12)\n")
    assert bd.o_chu(kq["bộ test: qua"]) == "40/43"
    assert bd.tu_pytest("....\nFatal Python error: out of memory\n") == {}


def test_bam_bo_de_khong_phu_thuoc_kieu_xuong_dong():
    assert bd.bam(b"a\r\nb") == bd.bam(b"a\nb") != bd.bam(b"a\nc")


def test_bang_giu_dong_chua_do_va_danh_dau_dung_cho_doi_bo_de():
    ten = "soát sổ: bắt được lỗi gieo"
    bang = bd.bang_xu_huong([
        _dong("aaa", **{ten: bd.o(5, 9, bd.TRONG, "de1")}),
        _dong("bbb"),                                              # lần này không đo
        _dong("ccc", **{ten: bd.o(6, 9, bd.TRONG, "de1")}),
        _dong("ddd", **{ten: bd.o(8, 12, bd.TRONG, "de2")}),
    ])
    dong = next(d for d in bang.splitlines() if d.startswith(f"| {ten}"))
    assert dong == f"| {ten} | trong mẫu | 5/9 | chưa đo | 6/9 | \\| 8/12 |"
    assert "| tra tài liệu | — | chưa đo | chưa đo | chưa đo | chưa đo |" in bang
    assert "bộ đề đã đổi" in bang


def test_moi_lan_chay_them_mot_dong_lich_su(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bd, "do", lambda chay_pytest: {"bộ test: qua": bd.o(1, 1)})
    colab = tmp_path / "colab.json"
    colab.write_text(json.dumps({"đọc hoá đơn ảnh": {"k": 24, "n": 28, "mau": bd.TRONG, "bo_de": "v1"}}), encoding="utf-8")
    ls = tmp_path / "sau" / "lich_su.jsonl"
    bd.main(["--lich-su", str(ls), "--colab", str(colab)])
    bd.main(["--lich-su", str(ls)])
    hai = bd.doc_lich_su(ls)
    assert len(hai) == 2 and hai[0]["chi_so"]["đọc hoá đơn ảnh"]["k"] == 24 and "đọc hoá đơn ảnh" not in hai[1]["chi_so"]
    assert "24/28" in capsys.readouterr().out
