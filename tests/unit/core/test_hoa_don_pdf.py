"""
tests/unit/core/test_hoa_don_pdf.py — đọc hoá đơn PDF có chữ (#380).

Điều phải giữ: mỗi trường ĐÚNG hoặc TRỐNG, không trường nào sai; mọi ca lệch số học bị bắt; PDF scan, có mật khẩu, nhiều hoá đơn, quá số
trang bị từ chối. Bộ PDF và đáp án ở `tests/fixtures/hoa_don_pdf/` là hư cấu, sinh bằng `tao_pdf.py`; CHƯA có mẫu PDF của khách pilot.
"""

from __future__ import annotations

import json
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest

from sample_data.make_sample_data import hoa_don_xml
from src.core.hoa_don_dien_tu import doc_hoa_don_xml, doc_va_kiem
from src.core.hoa_don_pdf import TOI_DA_TRANG, _DocSoPdf, doc_hoa_don_pdf

THU = Path(__file__).resolve().parents[2] / "fixtures" / "hoa_don_pdf"
DAP_AN: dict[str, dict] = json.loads((THU / "dap_an.json").read_text(encoding="utf-8"))
CTY = "0991234566"
_LECH = {"line_amount_mismatch", "total_before_tax_mismatch", "grand_total_mismatch", "tax_amount_mismatch",
         "tax_table_amount_mismatch", "tax_table_tax_mismatch", "rate_group_mismatch"}


def tep(ten: str) -> bytes:
    return (THU / f"{ten}.pdf").read_bytes()


def bang(gia_tri: Decimal | None, dap: float | int | None) -> bool:
    return gia_tri is None if dap is None else gia_tri == Decimal(str(dap))


def test_du_hai_muoi_tep():
    assert len(DAP_AN) == 20 and {p.stem for p in THU.glob("*.pdf")} == set(DAP_AN) | {"scan", "mat_khau"}


@pytest.mark.parametrize("ten", sorted(DAP_AN))
def test_moi_truong_dung_hoac_trong(ten: str):
    hd, da = doc_hoa_don_pdf(tep(ten)), DAP_AN[ten]["hd"]
    for khoa in ("mau_so", "ky_hieu", "so", "ngay_lap"):
        assert hd[khoa] in ("", da[khoa]), khoa
    # None nghĩa là "coi như VND" ở phần sau, nên ngoại tệ không được ra None; "?" là "không biết".
    assert hd["tien_te"] in ({da["tien_te"], "?"} | ({None} if da["tien_te"] == "VND" else set())), hd["tien_te"]
    for ben in ("ben_ban", "ben_mua"):
        for khoa, gia_tri in hd[ben].items():
            assert gia_tri in ("", da[ben][khoa]), (ben, khoa, gia_tri)
    assert [d["stt"] for d in hd["dong"]] == [d["stt"] for d in da["dong"]]
    for d, dung in zip(hd["dong"], da["dong"]):
        for khoa in ("ten", "ma", "don_vi"):
            assert d[khoa] in ("", dung[khoa]), (d["stt"], khoa, d[khoa])
        for khoa in ("so_luong", "don_gia", "thanh_tien"):
            assert d[khoa] is None or bang(d[khoa], dung[khoa]), (d["stt"], khoa, d[khoa])
        assert d["thue_suat"] in ("", dung["thue_suat"]), (d["stt"], d["thue_suat"])
        if d["tinh_chat"] == 1:
            assert None not in (d["so_luong"], d["don_gia"], d["thanh_tien"])
    for khoa in ("tong_chua_thue", "tong_thue", "tong_thanh_toan"):
        assert hd[khoa] is None or bang(hd[khoa], da[khoa]), (khoa, hd[khoa])
    assert (hd["lien_quan"] is None) == (da["lien_quan"] is None)
    if da["lien_quan"]:
        assert hd["lien_quan"]["tinh_chat"] == da["lien_quan"]
    assert hd["co_chu_ky_nguoi_ban"] is False and hd["co_ma_co_quan_thue"] is True


@pytest.mark.parametrize("ten", sorted(t for t in DAP_AN if DAP_AN[t]["doc_du"]))
def test_bo_cuc_sach_doc_du(ten: str):
    """Không phải "trống cũng được": tệp sạch phải đọc ra đủ các trường cần cho bản nháp và chống nạp trùng."""
    hd, da = doc_hoa_don_pdf(tep(ten)), DAP_AN[ten]["hd"]
    assert (hd["mau_so"], hd["ky_hieu"], hd["so"], hd["ngay_lap"]) == (da["mau_so"], da["ky_hieu"], da["so"], da["ngay_lap"])
    assert hd["tien_te"] in ({"VND", None} if da["tien_te"] == "VND" else {da["tien_te"]})
    for ben in ("ben_ban", "ben_mua"):
        assert (hd[ben]["ma_so_thue"], hd[ben]["ten"]) == (da[ben]["ma_so_thue"], da[ben]["ten"])
    for d, dung in zip(hd["dong"], da["dong"]):
        assert d["ten"] == dung["ten"] and d["don_vi"] == dung["don_vi"], (d["stt"], d["ten"], d["don_vi"])
        for khoa in ("so_luong", "don_gia", "thanh_tien"):
            assert bang(d[khoa], dung[khoa]), (d["stt"], khoa, d[khoa])
        assert d["thue_suat"] == dung["thue_suat"], (d["stt"], d["thue_suat"])
    assert all(bang(hd[k], da[k]) for k in ("tong_chua_thue", "tong_thue", "tong_thanh_toan"))


@pytest.mark.parametrize("ten", sorted(DAP_AN))
def test_bat_moi_ca_lech_va_khong_bao_lech_o_ca_dung(ten: str):
    kq = doc_va_kiem(tep(ten), CTY)
    co = {f["kind"] for f in kq["findings"]}
    can = set(DAP_AN[ten]["phat_hien"])
    assert can <= co, (ten, can, co)
    if not can & _LECH:
        assert not co & _LECH, (ten, co)
    if not can:
        assert not [f for f in kq["findings"] if f["severity"] == "cao"], (ten, kq["findings"])


def test_tra_dung_bo_khoa_nhu_duong_xml():
    xml, pdf = doc_hoa_don_xml(hoa_don_xml("hoa_don_mua_mau.xml")), doc_hoa_don_pdf(tep("01_co_ban"))
    assert set(pdf) == set(xml)
    for khoa in ("ben_ban", "ben_mua"):
        assert set(pdf[khoa]) == set(xml[khoa])
    assert set(pdf["dong"][0]) == set(xml["dong"][0])
    assert set(pdf["theo_thue_suat"][0]) == set(xml["theo_thue_suat"][0])


def test_ban_nhap_tu_pdf_noi_ro_nguon():
    kq = doc_va_kiem(tep("01_co_ban"), CTY)
    assert kq["chieu"] == "mua" and kq["khoa"] == "0990010316|1|C26TMA|123"
    assert kq["nhap"]["dong"][0]["don_gia_von"] == 4_300_000
    assert any("PDF" in c for c in kq["nhap"]["canh_bao"]) and any("XML" in c for c in kq["luu_y"])
    chu_ky = next(f for f in kq["findings"] if f["kind"] == "seller_signature_missing")
    assert "PDF" in chu_ky["title"]
    assert "xml_version_unknown" not in {f["kind"] for f in kq["findings"]}


def test_ban_ra_va_thay_the_khong_lap_nhap():
    assert doc_va_kiem(tep("12_ban_ra"), CTY)["nhap"] is None
    for ten in ("13_dieu_chinh", "18_thay_the"):
        kq = doc_va_kiem(tep(ten), CTY)
        assert kq["nhap"] is None and "cho hoá đơn khác" in kq["ly_do_khong_nhap"]


def test_ngoai_te_khong_de_xuat_gia_von():
    kq = doc_va_kiem(tep("19_ngoai_te"), CTY)
    assert kq["nhap"]["dong"][0]["don_gia_von"] is None


@pytest.mark.parametrize("ten, loi", [("scan", "scan"), ("mat_khau", "mật khẩu")])
def test_scan_va_mat_khau_bi_tu_choi_kem_viec_can_lam(ten: str, loi: str):
    with pytest.raises(ValueError, match=loi) as ex:
        doc_hoa_don_pdf(tep(ten))
    assert "XML" in str(ex.value)


def _ghep(*tens: str, **ma_hoa: str) -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for ten in tens:
        w.append(PdfReader(BytesIO(tep(ten))))
    if ma_hoa:
        w.encrypt(algorithm="RC4-128", **ma_hoa)
    dem = BytesIO()
    w.write(dem)
    return dem.getvalue()


def test_nhieu_hoa_don_trong_mot_tep():
    with pytest.raises(ValueError, match="nhiều số hoá đơn"):
        doc_hoa_don_pdf(_ghep("01_co_ban", "12_ban_ra"))


def test_qua_so_trang():
    with pytest.raises(ValueError, match="vượt trần"):
        doc_hoa_don_pdf(_ghep(*["01_co_ban"] * (TOI_DA_TRANG + 1)))


def test_ma_hoa_chi_de_chan_sua_thi_van_doc_duoc():
    du = _ghep("01_co_ban", user_password="", owner_password="chu")
    assert doc_hoa_don_pdf(du)["so"] == "00000123"


def _pdf(*o: tuple[int, int, str]) -> bytes:
    """PDF một trang, mỗi phần tử là (x, y, chữ ASCII), chữ Helvetica không nhúng font."""
    noi = b"BT /F1 9 Tf " + b"".join(b"1 0 0 1 %d %d Tm (%s) Tj " % (x, y, c.encode("ascii")) for x, y, c in o) + b"ET"
    cac = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
           b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
           b"<< /Length %d >>\nstream\n%s\nendstream" % (len(noi), noi), b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    ra, vi_tri = bytearray(b"%PDF-1.4\n"), []
    for i, obj in enumerate(cac, 1):
        vi_tri.append(len(ra))
        ra += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(ra)
    ra += b"xref\n0 %d\n0000000000 65535 f \n" % (len(cac) + 1) + b"".join(b"%010d 00000 n \n" % v for v in vi_tri)
    ra += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(cac) + 1, xref)
    return bytes(ra)


def _pdf_toi_gian(*dong: str) -> bytes:
    return _pdf(*((40, 760 - 14 * i, d) for i, d in enumerate(dong)))


def _pdf_bang(*hang: tuple[str, ...]) -> bytes:
    """Bảng sáu cột (STT, Ten, DVT, So luong, Don gia, Thanh tien); mỗi hàng có thêm một ô "số trong tên" ngay sau cột tên."""
    x = (40, 80, 200, 300, 360, 430, 500)
    o = [(40, 760, "HOA DON GIA TRI GIA TANG"), (40, 740, "Ky hieu: 1C26TMA"), (400, 740, "So: 00000123")]
    for cot, chu in zip((0, 1, 3, 4, 5, 6), ("STT", "Ten hang hoa", "DVT", "So luong", "Don gia", "Thanh tien")):
        o.append((x[cot], 700, chu))
    for i, h in enumerate(hang):
        o += [(x[k], 680 - 20 * i, chu) for k, chu in enumerate(h) if chu]
    o.append((40, 680 - 20 * len(hang), "Tong tien thanh toan: 1"))
    return _pdf(*o)


@pytest.mark.parametrize("du, loi", [
    (_pdf_toi_gian("Bang gia thang 12 cho dai ly, gui kem danh muc hang hoa va dieu khoan thanh toan"), "không giống một hoá đơn"),
    (_pdf_toi_gian("HOA DON GIA TRI GIA TANG - ban nay khong co bang hang, chi co loi gioi thieu va dieu khoan"), "Không nhận ra bảng hàng"),
    (b"%PDF-1.7\nrac", "Không mở được PDF"),
])
def test_tep_khong_phai_hoa_don(du: bytes, loi: str):
    with pytest.raises(ValueError, match=loi):
        doc_hoa_don_pdf(du)


@pytest.mark.parametrize("van_ban, chu, ra", [
    ("", "4.300.000", "4300000"), ("", "1.234.567,89", "1234567.89"), ("", "1,5", "1.5"), ("", "305.000", "305000"),
    ("", "12.50", None), ("", "305,000", None), ("1.234.567", "305,000", "305"), ("", "4.300.000 đ", "4300000"),
    ("4,300,000", "4,300,000", None), ("1,250.50", "305.000", None), ("", "abc", None), ("", "", None),
])
def test_doc_so_kieu_viet_mo_ho_thi_none(van_ban: str, chu: str, ra: str | None):
    assert _DocSoPdf(van_ban)(chu) == (None if ra is None else Decimal(ra))


def test_khong_lay_so_trong_ten_lam_so_luong():
    """Ô số lượng để trống, còn tên hàng có một số đứng rời ("Nhớt thùng  40"): đếm đủ ba số mà lệch cột thì sai. Phải bỏ cả dòng."""
    hd = doc_hoa_don_pdf(_pdf_bang(("1", "Nhot thung", "40", "", "", "100.000", "4.000.000")))
    d = hd["dong"][0]
    assert (d["so_luong"], d["don_gia"], d["thanh_tien"], d["tinh_chat"], d["ten"]) == (None, None, None, None, "")
    assert hd["so_khong_doc_duoc"]


def test_so_kieu_my_khong_duoc_doc_bua():
    hd = doc_hoa_don_pdf(_pdf_bang(("1", "Nhot can", "", "can", "2", "305,000", "610,000"), ("2", "Nhot phuy", "", "phuy", "1", "4,300,000", "4,300,000")))
    assert [(d["don_gia"], d["thanh_tien"]) for d in hd["dong"]] == [(None, None)] * 2
    assert hd["so_khong_doc_duoc"]
