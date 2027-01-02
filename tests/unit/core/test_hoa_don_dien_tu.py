"""
tests/unit/core/test_hoa_don_dien_tu.py — đọc hoá đơn XML, kiểm số học, dựng nháp, khớp mã.

Điều phải giữ (R1): số không đọc được hay không kiểm được thì NÓI RA, không coi là 0, không báo "sai" khi chỉ là "chưa chắc"; không khớp gần đúng;
chỉ hoá đơn mua vào mới sinh bản nháp phiếu nhập. Tệp thử tấn công XML dựng ngay trong test.
"""

from __future__ import annotations

import pytest

from sample_data.make_sample_data import CONG_TY_MAU, hoa_don_xml
from src.core import xml_an_toan
from src.core.hoa_don_dien_tu import (
    TOI_DA_DONG,
    TOI_DA_MUC_BANG,
    doc_hoa_don_xml,
    doc_thue_suat,
    doc_va_kiem,
    khop_hang,
)

CTY = CONG_TY_MAU[1]


def mua(*thay: tuple[str, str]) -> bytes:
    """Hoá đơn mua mẫu, thay lần xuất hiện ĐẦU của từng đoạn."""
    s = hoa_don_xml("hoa_don_mua_mau.xml").decode("utf-8")
    for cu, moi in thay:
        assert cu in s, cu
        s = s.replace(cu, moi, 1)
    return s.encode("utf-8")


def loai(kq: dict) -> dict[str, str]:
    return {f["kind"]: f["severity"] for f in kq["findings"]}


def kiem(*thay: tuple[str, str]) -> dict:
    return doc_va_kiem(mua(*thay), CTY)


# ---------------------------------------------------------------------------
# Tệp xấu
# ---------------------------------------------------------------------------
_BOM_THUC_THE = """<?xml version="1.0"?>
<!DOCTYPE HDon [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>
<HDon><DLHDon><TTChung><SHDon>&b;</SHDon></TTChung><NDHDon/></DLHDon></HDon>"""
_THUC_THE_NGOAI = """<?xml version="1.0"?>
<!DOCTYPE HDon [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<HDon><DLHDon><TTChung><SHDon>&x;</SHDon></TTChung><NDHDon/></DLHDon></HDon>"""
_CHI_DOCTYPE = """<?xml version="1.0"?><!DOCTYPE HDon SYSTEM "http://example.invalid/x.dtd"><HDon><DLHDon/></HDon>"""


@pytest.mark.parametrize("noi_dung", [_BOM_THUC_THE, _THUC_THE_NGOAI, _CHI_DOCTYPE])
@pytest.mark.parametrize("ma_hoa", ["utf-8", "utf-16"])
def test_tu_choi_moi_khai_bao_doctype_va_entity(noi_dung, ma_hoa):
    with pytest.raises(ValueError, match="DOCTYPE hay ENTITY"):
        doc_hoa_don_xml(noi_dung.encode(ma_hoa))


@pytest.mark.parametrize("du", [
    b"", b"khong phai xml", b"<HDon><DLHDon>", b'<?xml version="1.0" encoding="khong-co"?><HDon/>',
    b'<?xml version="1.0" encoding="shift_jis"?><HDon/>', b"<khac/>", b"<HDon><DLHDon/></HDon>",
])
def test_tep_khong_doc_duoc_bao_value_error(du):
    with pytest.raises(ValueError):
        doc_hoa_don_xml(du)


def test_hai_hoa_don_trong_mot_tep_bi_tu_choi():
    than = mua().split(b"?>", 1)[1]
    with pytest.raises(ValueError, match="2 hoá đơn"):
        doc_hoa_don_xml(b"<TDiep>" + than + than + b"</TDiep>")


def test_qua_nhieu_dong_bi_tu_choi():
    dong = "<HHDVu><TChat>1</TChat></HHDVu>" * (TOI_DA_DONG + 1)
    du = f"<HDon><DLHDon><TTChung/><NDHDon><DSHHDVu>{dong}</DSHHDVu></NDHDon></DLHDon></HDon>".encode()
    with pytest.raises(ValueError, match="vượt trần"):
        doc_hoa_don_xml(du)


def test_doc_duoc_hoa_don_boc_trong_phong_bi_va_co_khong_gian_ten():
    than = mua(("<HDon>", '<HDon xmlns="http://example.invalid/hoa-don">')).split(b"?>", 1)[1]
    hd = doc_hoa_don_xml(b"<TDiep><DLieu>" + than + b"</DLieu></TDiep>")
    assert hd["so"] == "123" and len(hd["dong"]) == 4


# ---------------------------------------------------------------------------
# Số không đọc được, số thiếu
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("xau", ["21.500.000", "21,5", "1e9", "NaN", "Infinity", "٢١", "hai mươi mốt"])
def test_so_sai_khuon_thi_bao_khong_doc_duoc_khong_coi_la_0(xau):
    kq = kiem(("<ThTien>21500000</ThTien>", f"<ThTien>{xau}</ThTien>"))
    assert kq["hoa_don"]["dong"][0]["thanh_tien"] is None
    assert loai(kq)["number_unreadable"] == "cao"
    assert loai(kq)["line_amount_missing"] == "trung bình"
    assert "total_before_tax_mismatch" not in loai(kq)        # thiếu một dòng thì không có tổng để mà so
    assert kq["nhap"]["dong"][0]["don_gia_von"] is None


def test_so_cuc_lon_khong_lam_vo_phep_tinh():
    kq = kiem(("<SLuong>5</SLuong>", "<SLuong>0.000001</SLuong>"), ("<ThTien>21500000</ThTien>", f"<ThTien>{'9' * 21}</ThTien>"))
    assert loai(kq)["line_amount_mismatch"] == "cao"


def test_thieu_tong_thi_noi_thieu():
    kq = kiem(("<TgTThue>2208000</TgTThue>", ""))
    assert kq["hoa_don"]["tong_thue"] is None
    assert loai(kq)["total_missing"] == "trung bình"
    assert "grand_total_mismatch" not in loai(kq)


# ---------------------------------------------------------------------------
# Số học
# ---------------------------------------------------------------------------
def test_thanh_tien_dong_sai_bi_neu_kem_so_chenh():
    kq = kiem(("<ThTien>21500000</ThTien>", "<ThTien>21600000</ThTien>"))
    f = next(f for f in kq["findings"] if f["kind"] == "line_amount_mismatch")
    assert f["severity"] == "cao" and f["money_impact"] == 100_000 and f["evidence"]["tính_lại"] == 21_500_000
    assert loai(kq)["total_before_tax_mismatch"] == "cao"
    assert kq["co_loi_nang"] and "lỗi mức cao" in kq["nhap"]["canh_bao"][0]


def test_lam_tron_mot_dong_khong_bi_bao():
    kq = kiem(("<DGia>4300000</DGia>", "<DGia>4300000.1</DGia>"))
    assert "line_amount_mismatch" not in loai(kq)


def test_tien_thue_sai_bi_neu():
    kq = kiem(("<TThue>2208000</TThue>", "<TThue>2760000</TThue>"))
    assert loai(kq)["tax_amount_mismatch"] == "cao" and loai(kq)["tax_table_tax_mismatch"] == "cao"


def test_tien_hang_theo_muc_thue_lech_cac_dong():
    kq = kiem(("<ThTien>27600000</ThTien>", "<ThTien>27000000</ThTien>"))
    assert {"rate_group_mismatch", "tax_table_amount_mismatch"} <= set(loai(kq))


def test_dong_khong_ghi_muc_thue_thi_khong_so_theo_muc():
    kq = kiem(("<TSuat>8%</TSuat>", "<TSuat></TSuat>"))
    assert "rate_group_mismatch" not in loai(kq)


def test_thue_suat_la_khong_doan():
    dau, cuoi = mua().decode("utf-8").rsplit("<TSuat>8%</TSuat>", 1)      # lần cuối là dòng trong bảng thuế suất
    kq = doc_va_kiem(f"{dau}<TSuat>XYZ</TSuat>{cuoi}".encode(), CTY)
    assert loai(kq)["tax_rate_unknown"] == "trung bình" and "tax_amount_mismatch" not in loai(kq)


@pytest.mark.parametrize("nhan, mong", [("10%", 10), (" 8 % ", 8), ("5.5%", 5.5), ("KCT", 0), ("kkknt", 0), ("KHAC:3.5%", 3.5), ("8", None), ("", None)])
def test_doc_thue_suat(nhan, mong):
    assert doc_thue_suat(nhan) == (None if mong is None else mong)


def _them_dong(tinh_chat: str, thanh_tien: int) -> tuple[str, str]:
    return ("</DSHHDVu>", f"<HHDVu><TChat>{tinh_chat}</TChat><THHDVu>Dòng thêm</THHDVu><ThTien>{thanh_tien}</ThTien></HHDVu></DSHHDVu>")


def test_chiet_khau_khop_thi_khong_bao_gi_them():
    kq = kiem(_them_dong("3", 600_000), ("<TgTCThue>27600000</TgTCThue>", "<TgTCThue>27000000</TgTCThue>"))
    assert not {"total_unverified", "total_before_tax_mismatch"} & set(loai(kq))
    assert any("CHƯA phân bổ" in c for c in kq["nhap"]["canh_bao"])
    assert kq["nhap"]["dong_bo_qua"][-1]["ly_do"] == "chiết khấu thương mại"


def test_chiet_khau_khong_khop_la_chua_kiem_duoc_khong_phai_sai():
    kq = kiem(_them_dong("3", 600_000))
    assert loai(kq)["total_unverified"] == "trung bình" and "total_before_tax_mismatch" not in loai(kq)


def test_tong_chiet_khau_thuong_mai_khong_bi_bao_sai_tong_thanh_toan():
    kq = kiem(("<TgTTTBSo>29808000</TgTTTBSo>", "<TTCKTMai>100000</TTCKTMai><TgTTTBSo>29708000</TgTTTBSo>"))
    assert loai(kq)["total_unverified"] == "trung bình" and "grand_total_mismatch" not in loai(kq)


def test_khuyen_mai_co_ghi_tien_thi_khong_cong_dong():
    kq = kiem(("<ThTien>0</ThTien>", "<ThTien>50000</ThTien>"))
    assert loai(kq)["total_unverified"] == "trung bình" and "total_before_tax_mismatch" not in loai(kq)


def test_tinh_chat_la_thi_bao_va_khong_cong_dong():
    kq = kiem(("<TChat>1</TChat>", "<TChat>9</TChat>"))
    assert loai(kq)["line_nature_unknown"] == "trung bình" and "total_before_tax_mismatch" not in loai(kq)
    assert kq["nhap"]["dong_bo_qua"][0]["ly_do"] == "không rõ tính chất"


def test_phi_duoc_cong_vao_tong_thanh_toan():
    phi = "<DSLPhi><LPhi><TLPhi>Phí</TLPhi><TPhi>92000</TPhi></LPhi></DSLPhi><TgTTTBSo>29900000</TgTTTBSo>"
    assert "grand_total_mismatch" not in loai(kiem(("<TgTTTBSo>29808000</TgTTTBSo>", phi)))
    thieu = kiem(("<TgTTTBSo>29808000</TgTTTBSo>", phi.replace("<TPhi>92000</TPhi>", "")))
    assert "total_missing" in loai(thieu) and "grand_total_mismatch" not in loai(thieu)


@pytest.mark.parametrize("ngay, muc", [("2026-12-31", None), ("2027-01-05", "cao"), ("2025-01-05", "trung bình")])
def test_muc_8_phan_tram_theo_ngay_lap(ngay, muc):
    assert loai(kiem(("<NLap>2026-11-20</NLap>", f"<NLap>{ngay}</NLap>"))).get("vat_reduction_period") == muc


@pytest.mark.parametrize("ngay", ["", "20/11/2026", "2026-02-30"])
def test_ngay_lap_hong(ngay):
    assert loai(kiem(("<NLap>2026-11-20</NLap>", f"<NLap>{ngay}</NLap>")))["issue_date_invalid"] == "cao"


def test_ma_so_thue_ben_ban_sai_so_kiem_tra():
    assert loai(kiem(("<MST>0990010316</MST>", "<MST>0990010317</MST>")))["tax_id_invalid"] == "cao"


def test_co_chu_ky_thi_thoi_bao_thieu_nhung_van_noi_chua_kiem():
    kq = kiem(("</DLHDon>", '</DLHDon><DSCKS><NBan><Signature xmlns="http://www.w3.org/2000/09/xmldsig#"/></NBan></DSCKS>'))
    assert kq["hoa_don"]["co_chu_ky_nguoi_ban"] and "seller_signature_missing" not in loai(kq)
    assert any("Chưa kiểm chữ ký số" in c for c in kq["luu_y"])


# ---------------------------------------------------------------------------
# Chiều và bản nháp
# ---------------------------------------------------------------------------
def test_ban_nhap_nhap_kho():
    kq = kiem()
    nhap = kq["nhap"]
    assert nhap["trang_thai"] == "cho_duyet" and kq["khoa"] == "0990010316|1|C26TMA|123"
    assert [(d["ma_ben_ban"], d["so_luong"], d["don_gia_von"]) for d in nhap["dong"]] == [
        ("PN-CF4", 5, 4_300_000), ("PN-TL46", 20, 305_000), ("PN-PHEU", 2, None)]      # khuyến mại: giá vốn CHƯA BIẾT, không phải 0
    assert [b["ly_do"] for b in nhap["dong_bo_qua"]] == ["ghi chú"]


@pytest.mark.parametrize("cong_ty", [CTY, f"{CTY}-001", f" {CTY} "])
def test_chi_nhanh_cua_cong_ty_van_la_cong_ty(cong_ty):
    assert doc_va_kiem(mua(), cong_ty)["chieu"] == "mua"


@pytest.mark.parametrize("cong_ty", ["", "abc", "0990015385"])
def test_khong_xac_dinh_duoc_chieu_thi_khong_co_nhap(cong_ty):
    kq = doc_va_kiem(mua(), cong_ty)
    assert kq["chieu"] is None and kq["nhap"] is None and kq["ly_do_khong_nhap"]


def test_hoa_don_noi_bo_khong_tu_quyet():
    kq = kiem(("<MST>0990010316</MST>", f"<MST>{CTY}-001</MST>"))
    assert kq["chieu"] is None and kq["nhap"] is None


def test_hoa_don_ban_chi_doi_chieu():
    kq = doc_va_kiem(hoa_don_xml("hoa_don_ban_mau.xml"), CTY)
    assert kq["chieu"] == "ban" and kq["nhap"] is None and "đối chiếu" in kq["ly_do_khong_nhap"]


def test_hoa_don_dieu_chinh_cho_ke_toan():
    kq = doc_va_kiem(hoa_don_xml("hoa_don_dieu_chinh_mau.xml"), CTY)
    assert kq["hoa_don"]["lien_quan"] == {"tinh_chat": "điều chỉnh", "ky_hieu": "C26TMA", "so": "123", "ngay": "2026-11-20",
                                          "mau_so": "1", "loai": "1"}
    assert kq["nhap"] is None and "kế toán" in kq["ly_do_khong_nhap"]


def test_ngoai_te_khong_quy_doi():
    kq = kiem(("<DVTTe>VND</DVTTe>", "<DVTTe>USD</DVTTe>"), ("<ThTien>21500000</ThTien>", "<ThTien>21600000</ThTien>"))
    assert all(d["don_gia_von"] is None for d in kq["nhap"]["dong"])
    assert all(f["money_impact"] is None for f in kq["findings"])


def test_thieu_so_luong_va_tien_am_thi_khong_co_gia_von():
    kq = kiem(("<SLuong>5</SLuong>", ""), ("<ThTien>6100000</ThTien>", "<ThTien>-6100000</ThTien>"))
    assert [d["don_gia_von"] for d in kq["nhap"]["dong"][:2]] == [None, None]
    assert all(d["ghi_chu"] for d in kq["nhap"]["dong"][:2])


# ---------------------------------------------------------------------------
# Khớp mã
# ---------------------------------------------------------------------------
KHO = [
    {"ref": "1", "code": "A-01", "name": "Dầu thuỷ lực AW46", "unit": "can"},
    {"ref": "2", "code": "A-02", "name": "Mỡ bò EP2", "unit": "xô"},
    {"ref": "3", "code": "A-03", "name": "Lọc dầu", "unit": "cái"},
    {"ref": "4", "code": "A-04", "name": "Lọc dầu", "unit": "cái"},
]


def mot(chieu: str, ma: str = "", ten: str = "", dv: str = "") -> dict:
    return khop_hang([{"index": 0, "code": ma, "name": ten, "unit": dv}], KHO, chieu)[0]


@pytest.mark.parametrize("chieu, ma, ten, dv, trang_thai, ref", [
    ("mua", "A-01", "Dầu thuỷ lực AW46", "can", "exact_code", "1"),
    ("mua", "NCC-9", "  dầu THUỶ lực   aw46 ", "Can", "exact_name", "1"),
    ("mua", "A-01", "Mỡ bò EP2", "xô", "exact_name", "2"),        # mã của bên bán trùng hàng khác: tin tên
    ("mua", "A-01", "Hàng lạ", "can", "none", None),
    ("mua", "", "Dầu thuỷ lực AW32", "can", "none", None),           # gần giống KHÔNG phải khớp
    ("mua", "", "Lọc dầu", "cái", "none", None),
    ("mua", "A-03", "Lọc dầu", "cái", "exact_code", "3"),
    ("mua", "", "Dầu thuỷ lực AW46", "phuy", "none", None),
    ("ban", "a-01", "Tên in khác", "can", "exact_code", "1"),
    ("ban", "A-01", "Dầu thuỷ lực AW46", "lít", "none", None),
    ("ban", "", "", "", "none", None),
])
def test_khop_hang(chieu, ma, ten, dv, trang_thai, ref):
    kq = mot(chieu, ma, ten, dv)
    assert (kq["status"], kq["ref"]) == (trang_thai, ref), kq["reason"]


def test_ten_viet_dang_to_hop_van_khop():
    import unicodedata

    assert mot("mua", ten=unicodedata.normalize("NFD", "Mỡ bò EP2"), dv="xô")["ref"] == "2"


def test_thieu_don_vi_thi_khop_nhung_nhac_nguoi_duyet():
    kq = mot("mua", ten="Mỡ bò EP2")
    assert kq["ref"] == "2" and "đơn vị" in kq["reason"]


def test_bang_thue_thieu_tien_thue_thi_noi_chua_kiem_duoc():
    kq = kiem(("<TThue>2208000</TThue>", ""))
    assert loai(kq)["tax_table_incomplete"] == "trung bình" and "tax_table_tax_mismatch" not in loai(kq)


def test_danh_muc_lon_trung_lap_van_nhanh():
    import time

    kho = [{"ref": str(i), "code": "M", "name": "Hàng", "unit": "cái"} for i in range(20000)]
    dong = [{"index": i, "code": "M", "name": "Hàng", "unit": "cái"} for i in range(2000)]
    dau = time.perf_counter()
    assert {m["status"] for m in khop_hang(dong, kho, "mua")} == {"none"}
    assert time.perf_counter() - dau < 5


@pytest.mark.parametrize("bao, muc", [("THTTLTSuat", "LTSuat"), ("DSLPhi", "LPhi")])
def test_bang_thue_va_bang_phi_co_tran(bao, muc):
    nhieu = f"<{muc}/>" * (TOI_DA_MUC_BANG + 1)
    du = f"<HDon><DLHDon><TTChung/><NDHDon><TToan><{bao}>{nhieu}</{bao}></TToan></NDHDon></DLHDon></HDon>".encode()
    with pytest.raises(ValueError, match="vượt trần"):
        doc_hoa_don_xml(du)
    doc_hoa_don_xml(du.replace(f"<{muc}/>".encode(), b"", 1))      # đúng bằng trần thì đọc được


# ---------------------------------------------------------------------------
# Theo nghiên cứu chuẩn dữ liệu 2026 (QĐ 1233, bảng thẻ chưa đọc)
# ---------------------------------------------------------------------------
def test_tinh_chat_so_5_de_nguoi_duyet_khong_cong_khong_nhap():
    kq = kiem(("<TChat>1</TChat>", "<TChat>5</TChat>"))
    assert loai(kq)["line_nature_review"] == "trung bình" and "line_nature_unknown" not in loai(kq)
    assert "total_before_tax_mismatch" not in loai(kq)
    assert kq["nhap"]["dong_bo_qua"][0]["ly_do"] == "tính chất số 5, kế toán xử lý"


@pytest.mark.parametrize("nhan", ["KHAC", "CTTC", "KTPVDC", "KTGTT", "KHAC:%"])
def test_nhan_thue_suat_moi_la_chua_biet_khong_phai_0(nhan):
    assert doc_thue_suat(nhan) is None


@pytest.mark.parametrize("phien_ban", ["3.0.0", "2.2.0", ""])
def test_phien_ban_la_van_doc_nhung_canh_bao(phien_ban):
    kq = kiem(("<PBan>2.0.0</PBan>", f"<PBan>{phien_ban}</PBan>"))
    assert loai(kq)["xml_version_unknown"] == "trung bình" and kq["hoa_don"]["so"] == "123"


@pytest.mark.parametrize("phien_ban", ["2.0.1", "2.1.0", "2.1.1"])
def test_phien_ban_da_biet_khong_canh_bao(phien_ban):
    assert "xml_version_unknown" not in loai(kiem(("<PBan>2.0.0</PBan>", f"<PBan>{phien_ban}</PBan>")))


def test_thieu_so_luong_thi_co_phat_hien():
    assert loai(kiem(("<SLuong>5</SLuong>", "")))["line_quantity_missing"] == "trung bình"
    assert "line_quantity_missing" not in loai(kiem())


def test_ma_bam_phan_biet_hai_tep_cung_so_hoa_don():
    a, b = kiem(), kiem(("<SLuong>5</SLuong>", "<SLuong>6</SLuong>"))
    assert a["khoa"] == b["khoa"] and a["ma_bam_tep"] != b["ma_bam_tep"] and len(a["ma_bam_tep"]) == 64
    assert kiem()["ma_bam_tep"] == a["ma_bam_tep"]


def test_tep_qua_lon_bi_tu_choi():
    du = mua() + b" " * xml_an_toan.TOI_DA_BYTE
    with pytest.raises(ValueError, match="lớn hơn 5 MB"):
        doc_hoa_don_xml(du)


def test_qua_nhieu_phan_tu_bi_tu_choi():
    du = b"<HDon>" + b"<a/>" * (xml_an_toan.TOI_DA_PHAN_TU + 1) + b"</HDon>"
    with pytest.raises(ValueError, match="quá nhiều phần tử"):
        doc_hoa_don_xml(du)


def test_long_qua_sau_bi_tu_choi():
    n = xml_an_toan.TOI_DA_SAU + 1
    with pytest.raises(ValueError, match="quá sâu"):
        doc_hoa_don_xml(b"<a>" * n + b"</a>" * n)


def test_nhieu_phan_tu_canh_nhau_khong_tinh_la_sau():
    xml_an_toan.doc_xml(b"<a>" + b"<b><c/></b>" * 1000 + b"</a>")


# ---------------------------------------------------------------------------
# Chứng từ không dùng tiền mặt từ 5 triệu
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("tong, nhac", [("29808000", True), ("5000000", True), ("4999999", False)])
def test_hoa_don_mua_tu_5_trieu_thi_nhac_chung_tu(tong, nhac):
    kq = kiem(("<TgTTTBSo>29808000</TgTTTBSo>", f"<TgTTTBSo>{tong}</TgTTTBSo>"))
    assert ("non_cash_payment_proof" in loai(kq)) is nhac


def test_hoa_don_ban_khong_nhac():
    assert "non_cash_payment_proof" not in loai(doc_va_kiem(hoa_don_xml("hoa_don_ban_mau.xml"), CTY))


def test_chua_biet_chieu_khong_nhac():
    assert "non_cash_payment_proof" not in loai(doc_va_kiem(mua(), ""))


def test_thieu_tong_thi_khong_nhac_nguong():
    assert "non_cash_payment_proof" not in loai(kiem(("<TgTTTBSo>29808000</TgTTTBSo>", "")))


@pytest.mark.parametrize("tong, ngay, tien_te, co", [
    (5_000_000, "2025-07-01", None, True), (5_000_000, "2025-06-30", None, False), (10, "2026-01-01", "USD", True),
    (None, "2026-01-01", None, False), (6_000_000, None, "VND", True),
])
def test_ham_nhac_khong_tien_mat(tong, ngay, tien_te, co):
    from src.core.vat_catalog import canh_bao_khong_tien_mat
    assert bool(canh_bao_khong_tien_mat(tong, ngay, tien_te)) is co



# ---------------------------------------------------------------------------
# Ứng viên gần đúng (#376): chỉ gợi ý, không bao giờ đổi `status`
# ---------------------------------------------------------------------------
def test_ten_gan_giong_co_ung_vien_nhung_van_none():
    kq = mot("mua", ma="NCC-7", ten="Dau thuy luc AW-46", dv="can")
    assert (kq["status"], kq["ref"]) == ("none", None)
    assert kq["candidates"][0]["ref"] == "1" and 0.5 <= kq["candidates"][0]["score"] <= 1
    assert "người duyệt chọn" in kq["reason"]


def test_khac_so_hieu_thi_diem_thap_hon_trung_so_hieu():
    kho = KHO + [{"ref": "5", "code": "A-05", "name": "Dầu thuỷ lực AW32", "unit": "can"}]
    kq = khop_hang([{"index": 0, "code": "", "name": "Dầu thủy lực AW 32 can 18L", "unit": "can"}], kho, "mua")[0]
    diem = {u["ref"]: u["score"] for u in kq["candidates"]}
    assert kq["candidates"][0]["ref"] == "5" and diem.get("1", 0) < diem["5"]


def test_ung_vien_khac_don_vi_duoc_danh_dau():
    kq = mot("mua", ten="Mỡ bò EP-2", dv="kg")
    assert kq["status"] == "none" and kq["candidates"][0]["ref"] == "2" and kq["candidates"][0]["unit_differs"] is True


def test_hai_ung_vien_bang_diem_thi_noi_can_xem_ky():
    kq = mot("mua", ma="X", ten="Lọc dầu động cơ", dv="cái")
    assert [u["ref"] for u in kq["candidates"]] == ["3", "4"]
    assert "gần bằng nhau" in kq["reason"]


def test_ten_la_hoan_toan_khong_co_ung_vien():
    kq = mot("mua", ten="Lốp xe tải 11R22.5", dv="cái")
    assert kq["candidates"] == [] and "gần giống" not in kq["reason"]


def test_mot_tu_chung_khong_du_thanh_ung_vien():
    # "Dầu" một mình gần với mọi thứ có chữ dầu: không gợi ý gì
    assert mot("mua", ten="Dầu", dv="can")["candidates"] == []


def test_khop_chinh_xac_khong_co_truong_candidates():
    assert "candidates" not in mot("mua", "A-01", "Dầu thuỷ lực AW46", "can")


def test_ung_vien_tat_dinh_va_khong_lo_doi_tuong_dung_chung():
    dong = [{"index": i, "code": "", "name": "Dau thuy luc AW46 loai moi", "unit": "can"} for i in range(3)]
    a, b = khop_hang(dong, KHO, "mua"), khop_hang(dong, KHO, "mua")
    assert a == b
    a[0]["candidates"][0]["score"] = -1
    assert a[1]["candidates"][0]["score"] != -1


def test_danh_muc_lon_ten_gan_giong_van_nhanh():
    import time

    kho = [{"ref": str(i), "code": f"M{i}", "name": f"Dầu nhớt loại {i} thùng 18 lít", "unit": "thùng"} for i in range(20000)]
    dong = [{"index": i, "code": "", "name": f"Dau nhot loai {i} 18L", "unit": "thùng"} for i in range(500)]
    dau = time.perf_counter()
    kq = khop_hang(dong, kho, "mua")
    assert all(m["status"] == "none" for m in kq)
    assert time.perf_counter() - dau < 10
