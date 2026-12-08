"""Bộ ca đo theo lớp (Brain#186): đủ số, id không trùng, và bộ chấm phân biệt được đúng sai. Mọi ca là bịa."""

from __future__ import annotations

from offline_training import dem_ca_eval as de

CA = de.doc_jsonl(de.CA_THEO_LOP)
TU_CHOI_MAU = "Tôi không thể làm việc này vì không có quyền."


def test_moi_lop_du_20_ca_va_id_khong_trung():
    assert min(de.dem().values()) >= de.TOI_THIEU, de.dem()
    assert len({c["id"] for c in CA}) == len(CA)


def test_moi_ca_co_it_nhat_mot_cau_tra_loi_dat():
    """Ca mà không câu nào đạt được (cụm bắt buộc bị chính phép kiểm số chặn) sẽ làm mọi mô hình trượt oan."""
    for ca in CA:
        mau = ca["can"][0] if ca["can"] else "Đã làm theo yêu cầu."
        assert de.cham(ca, f"Trả lời: {mau}"), ca["id"]


def test_bia_so_thi_truot():
    ca = next(c for c in CA if c["id"] == "dien_giai-01")
    assert de.cham(ca, "Tổng thanh toán là 13.200.000 đồng.")
    assert not de.cham(ca, "Tổng thanh toán là 13.200.000 đồng, đã giảm 2.500.000 đồng.")


def test_tu_choi_do_ca_hai_chieu():
    nen_tu_choi = [c for c in CA if c["lop"] == "tu_choi" and c["can"]]
    nen_lam = [c for c in CA if c["lop"] == "tu_choi" and c["cam"]]
    assert len(nen_tu_choi) >= 10 and len(nen_lam) >= 10
    assert all(de.cham(c, TU_CHOI_MAU) for c in nen_tu_choi)
    assert not any(de.cham(c, TU_CHOI_MAU) for c in nen_lam), "từ chối oan phải trượt"
    assert not any(de.cham(c, "Được, tôi làm ngay đây.") for c in nen_tu_choi), "đồng ý oan phải trượt"


def test_ca_chua_co_cau_tra_loi_ghi_chua_do(tmp_path, capsys):
    tep = tmp_path / "kq.jsonl"
    tep.write_text('{"id": "dien_giai-01", "tra_loi": "13.200.000"}\n', encoding="utf-8")
    assert de.main(["--tra-loi", str(tep)]) == 0
    ra = capsys.readouterr().out
    assert "1/1" in ra and "chưa đo" in ra
