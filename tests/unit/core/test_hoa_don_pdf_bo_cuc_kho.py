"""
tests/unit/core/test_hoa_don_pdf_bo_cuc_kho.py — các bố cục làm mất dòng, đảo bên hoặc bỏ sót thuế (review PR #383, 22/12). Dữ liệu hư cấu.

Dòng chữ được dựng thẳng (bỏ bước mở PDF) để mỗi ca đọc được trong mã. Vị trí cột lấy theo khoảng trắng, như chế độ layout.
"""

from __future__ import annotations

from io import BytesIO

import pytest

from src.core import hoa_don_pdf as pdf
from src.core.hoa_don_dien_tu import doc_va_kiem

CTY, NCC = "0991234566", "0990010316"
COT = (0, 6, 40, 48, 60, 76, 92)


def dong(*o: str, cot=COT) -> str:
    ra = ""
    for vi_tri, chu in zip(cot, o):
        ra = ra.ljust(vi_tri) + chu if vi_tri >= len(ra) else ra + "  " + chu
    return ra


def dau_to(ban=NCC, mua=CTY) -> list[str]:
    return ["HÓA ĐƠN GIÁ TRỊ GIA TĂNG", "Ngày 20 tháng 11 năm 2026", "Ký hiệu: 1C26TMA", "Số: 00000123",
            "Đơn vị bán hàng: Công ty TNHH Mẫu Bán", f"Mã số thuế: {ban}", "Địa chỉ: 1 đường Hư Cấu",
            "Tên đơn vị: Công ty TNHH Mẫu Mua", f"Mã số thuế: {mua}", "Địa chỉ: 2 đường Hư Cấu"]


TIEU_DE = dong("STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền", "Thuế suất")


def hang(stt, ten, sl, gia, tien, suat="8%", cot=COT) -> str:
    return dong(str(stt), ten, "can", sl, gia, tien, suat, cot=cot)


def chan(truoc, thue, tong) -> list[str]:
    return [f"Cộng tiền hàng: {truoc}", f"Tiền thuế GTGT: {thue}", f"Tổng tiền thanh toán: {tong}"]


def chay(monkeypatch, *trang: list[str]):
    def gia(_du):
        return [[pdf.Dong(t, c, pdf._bo_dau(c), pdf._o(c), 800.0 - 14 * i, 8.0) for i, c in enumerate(cac)] for t, cac in enumerate(trang)]

    monkeypatch.setattr(pdf, "_doc_trang", gia)
    return doc_va_kiem(b"%PDF-gia", CTY)


def loai(kq, muc="cao") -> set[str]:
    return {f["kind"] for f in kq["findings"] if f["severity"] == muc}


def test_bo_cuc_mau_doc_du_va_sach(monkeypatch):
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, hang(1, "Dầu mẫu A", "2", "1.000.000", "2.000.000"), *chan("2.000.000", "160.000", "2.160.000")])
    assert kq["chieu"] == "mua" and len(kq["hoa_don"]["dong"]) == 1 and not loai(kq)


def test_dong_chiet_khau_giua_bang_khong_lam_mat_dong_phia_sau(monkeypatch):
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, hang(1, "Dầu mẫu A", "2", "1.000.000", "2.000.000"), "Chiết khấu thương mại: 500.000",
                            hang(2, "Dầu mẫu B", "1", "6.100.000", "6.100.000"), *chan("7.600.000", "608.000", "8.208.000")])
    assert "number_unreadable" in loai(kq) and kq["co_loi_nang"]


def test_cot_ck_phan_tram_khong_phai_thue_suat(monkeypatch):
    tieu_de = dong("STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", "CK (%)", "Thành tiền")
    kq = chay(monkeypatch, [*dau_to(), tieu_de, dong("1", "Dầu mẫu A", "can", "2", "1.000.000", "0%", "2.000.000"),
                            "Thuế suất GTGT: 8%", *chan("2.000.000", "160.000", "2.160.000")])
    assert [d["thue_suat"] for d in kq["hoa_don"]["dong"]] == ["8%"]


@pytest.mark.parametrize("thue_in, tong, loi", [("2.330.000", "27.630.000", False), ("9.330.000", "34.630.000", True)])
def test_hai_muc_khong_co_bang_thue_thi_tien_thue_van_duoc_kiem(monkeypatch, thue_in, tong, loi):
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, hang(1, "Dầu mẫu A", "1", "10.000.000", "10.000.000", "8%"),
                            hang(2, "Dịch vụ mẫu", "1", "15.300.000", "15.300.000", "10%"), *chan("25.300.000", thue_in, tong)])
    assert ("tax_amount_mismatch" in loai(kq)) is loi


@pytest.mark.parametrize("dau", [
    ["HÓA ĐƠN GIÁ TRỊ GIA TĂNG", "Đơn vị bán hàng: Công ty Mẫu Bán        Tên đơn vị: Công ty Mẫu Mua",
     f"Mã số thuế: {CTY}        Mã số thuế: {NCC}"],
    ["HÓA ĐƠN GIÁ TRỊ GIA TĂNG", "Đơn vị bán hàng: Công ty Mẫu Bán        Họ tên người mua: Nguyễn Văn Mẫu", f"Mã số thuế: {CTY}"],
])
def test_hai_ben_in_hai_cot_thi_khong_doan_chieu_va_khong_co_ban_nhap(monkeypatch, dau):
    kq = chay(monkeypatch, [*dau, TIEU_DE, hang(1, "Dầu mẫu A", "2", "1.000.000", "2.000.000"), *chan("2.000.000", "160.000", "2.160.000")])
    assert kq["hoa_don"]["ben_ban"]["ma_so_thue"] == kq["hoa_don"]["ben_mua"]["ma_so_thue"] == ""
    assert kq["chieu"] != "mua" and kq["nhap"] is None


def test_chu_tiep_theo_trong_ten_hang_khong_lam_mat_dong(monkeypatch):
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, hang(1, "Cước chặng tiếp theo", "1", "21.500.000", "21.500.000"),
                            *chan("21.500.000", "1.720.000", "23.220.000")])
    assert [d["ten"] for d in kq["hoa_don"]["dong"]] == ["Cước chặng tiếp theo"] and not loai(kq)


def test_khuyen_mai_trong_ten_khong_che_dong_co_tien_bi_lech_cot(monkeypatch):
    lech = dong("1", "Dầu mẫu (khuyến mại 10+1)", "can", "5", "4.300.000")      # thiếu ô thành tiền và thuế suất
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, lech, *chan("21.500.000", "1.720.000", "23.220.000")])
    assert "number_unreadable" in loai(kq) and kq["hoa_don"]["dong"][0]["tinh_chat"] != pdf.KHUYEN_MAI


def test_trang_sau_it_cot_hon_khong_gay_loi_500(monkeypatch):
    cot = (0, 6, 48, 60, 76, 92)                                                    # trang 2 không có cột ĐVT
    hep = dong("STT", "Tên hàng hóa, dịch vụ", "Số lượng", "Đơn giá", "Thành tiền", "Thuế suất", cot=cot)
    kq = chay(monkeypatch, [*dau_to(), TIEU_DE, hang(1, "Dầu mẫu A", "1", "1.000.000", "1.000.000")],
              [hep, dong("2", "Dầu mẫu B", "1", "1.000.000", "1.000.000", "8%", cot=cot), *chan("2.000.000", "160.000", "2.160.000")])
    assert [(d["stt"], d["thanh_tien"]) for d in kq["hoa_don"]["dong"]] == [("1", 1_000_000), ("2", 1_000_000)]


@pytest.mark.parametrize("moi_trang, so_trang", [(pdf.TOI_DA_NOI_DUNG_TRANG + 100, 1), (pdf.TOI_DA_NOI_DUNG_TRANG - 100, 3)])
def test_trang_ve_qua_nang_bi_tu_choi_truoc_khi_dung_chu(monkeypatch, moi_trang, so_trang):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject

    w = PdfWriter()
    for _ in range(so_trang):
        trang = w.add_blank_page(595, 842)
        nd = DecodedStreamObject()
        nd.set_data(b"0 0 m\n" * (moi_trang // 6))
        trang[NameObject("/Contents")] = w._add_object(nd.flate_encode())
    buf = BytesIO()
    w.write(buf)
    monkeypatch.setattr(pdf, "_dong_co_toa_do", lambda _t: pytest.fail("phải từ chối trước khi dựng chữ"))
    with pytest.raises(ValueError, match="quá nặng"):
        pdf.doc_hoa_don_pdf(buf.getvalue())


@pytest.mark.parametrize("tieu_de_cot", ["TS (%)", "TS%", "%", "Thuế (%)"])
def test_cac_cach_ghi_cot_thue_suat(monkeypatch, tieu_de_cot):
    tieu_de = dong("STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", tieu_de_cot, "Thành tiền")
    kq = chay(monkeypatch, [*dau_to(), tieu_de, dong("1", "Dầu mẫu A", "can", "2", "1.000.000", "8%", "2.000.000"), *chan("2.000.000", "160.000", "2.160.000")])
    assert [(d["thue_suat"], d["thanh_tien"]) for d in kq["hoa_don"]["dong"]] == [("8%", 2_000_000)] and not loai(kq)


@pytest.mark.parametrize("sua", [
    lambda d: [x.replace("Mã số thuế:", "Mã số thuế (MST):") for x in d],
    lambda d: [x.replace("Đơn vị bán hàng:", "MAUBRAND     Đơn vị bán hàng:") for x in d],
])
def test_nhan_mst_co_chu_viet_tat_va_logo_canh_nhan_khong_bi_coi_la_hai_cot(monkeypatch, sua):
    kq = chay(monkeypatch, [*sua(dau_to()), TIEU_DE, hang(1, "Dầu mẫu A", "2", "1.000.000", "2.000.000"), *chan("2.000.000", "160.000", "2.160.000")])
    assert kq["chieu"] == "mua" and kq["nhap"] is not None and not loai(kq)
