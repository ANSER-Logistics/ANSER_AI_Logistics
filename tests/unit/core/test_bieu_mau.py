"""
tests/unit/core/test_bieu_mau.py — số tiền bằng chữ và biểu mẫu Word. Dữ liệu hư cấu.
"""

from __future__ import annotations

import datetime as dt
import random
from io import BytesIO

import pytest

docx = pytest.importorskip("docx")

from src.core import bieu_mau as bm  # noqa: E402
from src.core.so_bang_chu import so_bang_chu  # noqa: E402

NGAY = dt.date(2026, 12, 1)
BEN = {"ten": "Công ty A & B <Mẫu>", "dia_chi": "Số 1, đường Thử", "ma_so_thue": "0991234566", "tai_khoan": "0000", "ngan_hang": "Ngân hàng Mẫu"}
KHACH = {"ten": "Công ty Vận tải Mẫu Đại Phát", "dia_chi": "Địa chỉ hư cấu", "ma_so_thue": "0990002918"}
DONG = [{"ten": "Dầu thuỷ lực AW46 can 18L", "don_vi": "Can", "so_luong": 20, "don_gia": 305_000, "thanh_tien": 6_100_000},
        {"ten": "Mỡ bôi trơn", "don_vi": "kg", "so_luong": 12.5, "don_gia": 499_600, "thanh_tien": 6_245_000}]


@pytest.mark.parametrize("so, chu", [
    (0, "Không đồng"), (5, "Năm đồng"), (10, "Mười đồng"), (11, "Mười một đồng"), (15, "Mười lăm đồng"), (21, "Hai mươi mốt đồng"),
    (24, "Hai mươi bốn đồng"), (25, "Hai mươi lăm đồng"), (105, "Một trăm linh năm đồng"), (110, "Một trăm mười đồng"),
    (1_000, "Một nghìn đồng"), (1_005, "Một nghìn không trăm linh năm đồng"), (1_000_005, "Một triệu không trăm linh năm đồng"),
    (5_000_125, "Năm triệu một trăm hai mươi lăm đồng"), (1_000_500_000, "Một tỷ năm trăm nghìn đồng"),
    (12_345_000, "Mười hai triệu ba trăm bốn mươi lăm nghìn đồng"), (2_050_000, "Hai triệu không trăm năm mươi nghìn đồng"),
    (1_000_000_000, "Một tỷ đồng"), (1_000_000_005, "Một tỷ không trăm linh năm đồng"),
    (1_200_300_400_500, "Một nghìn hai trăm tỷ ba trăm triệu bốn trăm nghìn năm trăm đồng"),
    (2_000_000_000_500, "Hai nghìn tỷ năm trăm đồng"),
])
def test_tien_bang_chu(so, chu):
    assert bm.tien_bang_chu(so) == chu


@pytest.mark.parametrize("xau", [-1, 10**18, 1.5, True, "5"])
def test_so_la_bi_tu_choi(xau):
    with pytest.raises(ValueError):
        bm.tien_bang_chu(xau)


def test_doc_nguoc_bang_bo_doc_so_co_san():
    """Bộ đọc chữ → số (viết độc lập từ trước) đọc lại ra đúng số."""
    rnd = random.Random(2026)
    cac = [rnd.randrange(1_000, 10**9) for _ in range(300)] + [rnd.randrange(1, 10**6) * 1_000 for _ in range(100)]
    cac += [rnd.randrange(10**9, 10**12) for _ in range(1000)]
    # Hai chỗ bộ đọc có sẵn (viết cho lời người dùng nói) không đọc như văn bản kế toán, chỉ kiểm bằng bảng ở trên: từ 1.000 tỷ trở lên, và
    # hàng nghìn trống mà hàng đơn vị có số ("năm triệu một trăm" nói miệng nghĩa là 5.100.000).
    cac = [n for n in cac if not (n >= 10**6 and n // 1000 % 1000 == 0 and n % 1000)]
    sai = []
    for n in cac:
        doc_ra = so_bang_chu(bm.tien_bang_chu(n).casefold())
        if [gia_tri for _vi_tri, gia_tri in doc_ra] != [n]:
            sai.append((n, bm.tien_bang_chu(n), doc_ra))
    assert not sai, sai[:5]


def chu_trong(du: bytes) -> str:
    d = docx.Document(BytesIO(du))
    ra = [p.text for p in d.paragraphs]
    for t in d.tables:
        ra += [o.text for r in t.rows for o in r.cells]
    return "\n".join(ra)


def dung(mau="de_nghi_thanh_toan", **doi):
    du_lieu = {"ngay": NGAY, "so": "01/2026", "ben_lap": BEN, "doi_tac": KHACH, "dong": DONG, "da_thu": 2_000_000,
               "han_thanh_toan": dt.date(2026, 12, 15), "thue_ghi_chu": "Giá đã gồm thuế GTGT", "hieu_luc_den": dt.date(2026, 12, 31),
               "dia_diem": "Kho mẫu"}
    return bm.dung_bieu_mau(mau, {**du_lieu, **doi})


def test_de_nghi_thanh_toan_day_du():
    kq = dung()
    chu = chu_trong(kq["noi_dung"])
    assert kq["thieu"] == [] and kq["canh_bao"] == []
    assert (kq["tong"], kq["con_lai"]) == (12_345_000, 10_345_000)
    assert "Mười triệu ba trăm bốn mươi lăm nghìn đồng" in chu and "10.345.000" in chu and "12.345.000" in chu
    assert "Công ty A & B <Mẫu>" in chu and "15/12/2026" in chu and "12,5" in chu
    assert "CHƯA CÓ" not in chu and "{{" not in chu


@pytest.mark.parametrize("mau", sorted(bm.MAU))
def test_thieu_thi_to_vang_va_liet_ke(mau):
    kq = dung(mau, so=None, ben_lap={"ten": "A"}, doi_tac={}, thue_ghi_chu=None, hieu_luc_den=None, han_thanh_toan=None, dia_diem=None,
              hoa_don=[{"so": "1", "tong": 10, "da_thu": 0}])
    chu = chu_trong(kq["noi_dung"])
    assert "mã số thuế đối tác" in kq["thieu"] and "[CHƯA CÓ: mã số thuế đối tác]" in chu
    d = docx.Document(BytesIO(kq["noi_dung"]))
    to_vang = [r.text for p in d.paragraphs for r in p.runs if r.font.highlight_color is not None]
    assert to_vang and all(x.startswith("[CHƯA CÓ") for x in to_vang)


def test_bien_ban_giao_nhan_khong_co_gia():
    chu = chu_trong(dung("bien_ban_giao_nhan")["noi_dung"])
    assert "305.000" not in chu and "12,5" in chu and "Kho mẫu" in chu


def test_doi_chieu_cong_no_cong_dung():
    kq = dung("doi_chieu_cong_no", hoa_don=[{"so": "HD1", "ngay": dt.date(2026, 11, 1), "tong": 12_000_000, "da_thu": 5_000_000},
                                             {"so": "HD2", "tong": 3_000_000, "da_thu": 0}])
    chu = chu_trong(kq["noi_dung"])
    assert kq["con_lai"] == 10_000_000 and "Mười triệu đồng" in chu and "01/11/2026" in chu


@pytest.mark.parametrize("mau, doi", [
    ("de_nghi_thanh_toan", {"tong": 1}), ("de_nghi_thanh_toan", {"da_thu": 99_999_999}), ("bao_gia", {"dong": []}),
    ("doi_chieu_cong_no", {"hoa_don": []}), ("doi_chieu_cong_no", {"hoa_don": [{"tong": 1, "da_thu": 2}]}), ("hop_dong", {}),
    ("bao_gia", {"dong": DONG * 300}),
])
def test_du_lieu_sai_thi_khong_dung(mau, doi):
    with pytest.raises(ValueError):
        dung(mau, **doi)


def test_ky_tu_dieu_khien_bi_bo_va_canh_bao_lech_dong():
    kq = dung(doi_tac={**KHACH, "ten": "Khách\x00 Lạ\x0b"}, dong=[{**DONG[0], "ten": "Hàng\x1f", "thanh_tien": 6_000_000}], da_thu=0)
    chu = chu_trong(kq["noi_dung"])
    assert "Khách Lạ" in chu and "Hàng" in chu and kq["canh_bao"] and "Dòng 1" in kq["canh_bao"][0]


def test_chuoi_giong_lenh_chi_la_chu():
    chu = chu_trong(dung(doi_tac={**KHACH, "ten": "{{ ''.__class__.__mro__ }}"})["noi_dung"])
    assert "{{ ''.__class__.__mro__ }}" in chu


def test_ghi_chu_in_duoi_bang_va_tra_ve_cho_nguoi_dung():
    kq = dung("doi_chieu_cong_no", hoa_don=[{"so": "H1", "tong": 10, "da_thu": 0}],
              ghi_chu=["Chưa gồm nợ đầu kỳ 50.000.000 đồng.", "Chưa gồm 3 hoá đơn không đặt hạn."])
    chu = chu_trong(kq["noi_dung"])
    assert "Lưu ý: Chưa gồm nợ đầu kỳ 50.000.000 đồng." in chu and "Chưa gồm 3 hoá đơn không đặt hạn." in chu
    assert kq["canh_bao"] == ["Chưa gồm nợ đầu kỳ 50.000.000 đồng.", "Chưa gồm 3 hoá đơn không đặt hạn."]
    d = docx.Document(BytesIO(kq["noi_dung"]))
    vi_tri = [i for i, p in enumerate(d.paragraphs) if p.text.startswith("Lưu ý:")]
    assert vi_tri and vi_tri[0] > next(i for i, p in enumerate(d.paragraphs) if p.text.startswith("Bằng chữ"))


def test_tong_cong_no_khong_con_nhan_la_toan_bo_khoan_phai_tra():
    chu = chu_trong(dung("doi_chieu_cong_no", hoa_don=[{"so": "H1", "tong": 10, "da_thu": 0}])["noi_dung"])
    assert "Tổng còn lại của các hoá đơn trên" in chu and "Tổng còn phải thanh toán" not in chu


def test_ghi_chu_rong_hoac_ky_tu_cam_bi_bo():
    kq = dung(ghi_chu=["", "  ", "Có\x00 chữ"])
    assert kq["canh_bao"] == ["Có chữ"]


def test_qua_nhieu_ghi_chu_bi_tu_choi():
    with pytest.raises(ValueError, match="ghi chú"):
        dung(ghi_chu=["x"] * (bm.TOI_DA_GHI_CHU + 1))

