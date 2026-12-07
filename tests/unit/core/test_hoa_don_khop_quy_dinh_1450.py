"""
tests/unit/core/test_hoa_don_khop_quy_dinh_1450.py — bộ đọc XML hoá đơn dùng ĐÚNG tên thẻ và giá trị của Quyết định 1450/QĐ-TCT (Brain #300).

Đối chiếu ngày 05/12/2026 với bản chính thức tải từ cổng gdt.gov.vn (bản quét có số, ngày, chữ ký, và bản `.doc` kỹ thuật): XML phiên bản 2.0.0, Phụ lục IV (`TChat`),
Phụ lục V (nhãn `TSuat`), Phụ lục VI (`LHDCLQuan`). XML dưới đây dựng TỪ BẢNG CỦA VĂN BẢN, không phải từ `sample_data` (mẫu đó viết theo một trang chép lại),
nên nếu hai bên cùng sai một chỗ thì test này vẫn bắt được.

CHƯA đối chiếu, và test này cố ý không khoá: phiên bản 2.0.1, 2.1.0, 2.1.1 (chưa đọc Quyết định 1510/QĐ-TCT), `TChat` = 5 và nhãn thuế của chuẩn 2026 (chưa xác nhận được
văn bản nào), và các công thức số học (văn bản không viết chúng).
"""

from __future__ import annotations

import pytest

from src.core.hoa_don_dien_tu import (
    CHIET_KHAU,
    GHI_CHU,
    HANG_HOA,
    KHUYEN_MAI,
    PHIEN_BAN_DA_BIET,
    doc_hoa_don_xml,
    doc_thue_suat,
    kiem_so_hoc,
)

# Mọi tên thẻ và thứ bậc dưới đây lấy từ bảng "Định dạng dữ liệu hóa đơn điện tử, Hóa đơn giá trị gia tăng" của văn bản. Tên, mã số thuế và số tiền là bịa.
XML_THEO_VAN_BAN = """<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <PBan>2.0.0</PBan>
      <THDon>Hóa đơn giá trị gia tăng</THDon>
      <KHMSHDon>1</KHMSHDon>
      <KHHDon>C26TAA</KHHDon>
      <SHDon>123</SHDon>
      <NLap>2026-11-02</NLap>
      <DVTTe>VND</DVTTe>
      <TGia>1</TGia>
      <HTTToan>TM/CK</HTTToan>
      <TTHDLQuan>
        <TCHDon>2</TCHDon>
        <LHDCLQuan>1</LHDCLQuan>
        <KHMSHDCLQuan>1</KHMSHDCLQuan>
        <KHHDCLQuan>C26TAA</KHHDCLQuan>
        <SHDCLQuan>100</SHDCLQuan>
        <NLHDCLQuan>2026-10-30</NLHDCLQuan>
      </TTHDLQuan>
    </TTChung>
    <NDHDon>
      <NBan><Ten>Công ty Mẫu A</Ten><MST>0990002918</MST><DChi>Số 1 đường Mẫu</DChi></NBan>
      <NMua><Ten>Công ty Mẫu B</Ten><MST>0990002926</MST><DChi>Số 2 đường Mẫu</DChi></NMua>
      <DSHHDVu>
        <HHDVu><TChat>1</TChat><STT>1</STT><MHHDVu>SP-001</MHHDVu><THHDVu>Dầu mẫu</THHDVu><DVTinh>Thùng</DVTinh><SLuong>2</SLuong><DGia>100000</DGia><TLCKhau>0</TLCKhau><STCKhau>0</STCKhau><ThTien>200000</ThTien><TSuat>10%</TSuat></HHDVu>
        <HHDVu><TChat>2</TChat><STT>2</STT><THHDVu>Quà tặng kèm</THHDVu><DVTinh>Cái</DVTinh><SLuong>1</SLuong></HHDVu>
        <HHDVu><TChat>4</TChat><STT>3</STT><THHDVu>Ghi chú giao hàng</THHDVu></HHDVu>
      </DSHHDVu>
      <TToan>
        <THTTLTSuat><LTSuat><TSuat>10%</TSuat><ThTien>200000</ThTien><TThue>20000</TThue></LTSuat></THTTLTSuat>
        <TgTCThue>200000</TgTCThue>
        <TgTThue>20000</TgTThue>
        <DSLPhi><LPhi><TLPhi>Phí vận chuyển</TLPhi><TPhi>5000</TPhi></LPhi></DSLPhi>
        <TTCKTMai>0</TTCKTMai>
        <TgTTTBSo>225000</TgTTTBSo>
        <TgTTTBChu>Hai trăm hai mươi lăm nghìn đồng</TgTTTBChu>
      </TToan>
    </NDHDon>
  </DLHDon>
  <MCCQT>00ABCDEF0123456789ABCDEF0123456789</MCCQT>
  <DSCKS><NBan><Signature xmlns="http://www.w3.org/2000/09/xmldsig#"><SignatureValue>x</SignatureValue></Signature></NBan></DSCKS>
</HDon>
"""


def doc(chuoi: str = XML_THEO_VAN_BAN) -> dict:
    return doc_hoa_don_xml(chuoi.encode("utf-8"))


def test_doc_du_cac_truong_theo_ten_the_cua_van_ban():
    hd = doc()
    assert (hd["phien_ban"], hd["mau_so"], hd["ky_hieu"], hd["so"], hd["ngay_lap"]) == ("2.0.0", "1", "C26TAA", "123", "2026-11-02")
    assert (hd["tien_te"], int(hd["ty_gia"])) == ("VND", 1)
    assert (hd["ben_ban"]["ten"], hd["ben_ban"]["ma_so_thue"], hd["ben_ban"]["dia_chi"]) == ("Công ty Mẫu A", "0990002918", "Số 1 đường Mẫu")
    assert (hd["ben_mua"]["ten"], hd["ben_mua"]["ma_so_thue"]) == ("Công ty Mẫu B", "0990002926")

    d1 = hd["dong"][0]
    assert (d1["tinh_chat"], d1["stt"], d1["ma"], d1["ten"], d1["don_vi"]) == (1, "1", "SP-001", "Dầu mẫu", "Thùng")
    assert (int(d1["so_luong"]), int(d1["don_gia"]), int(d1["chiet_khau"]), int(d1["thanh_tien"]), d1["thue_suat"]) == (2, 100000, 0, 200000, "10%")

    assert [(m["thue_suat"], int(m["thanh_tien"]), int(m["tien_thue"])) for m in hd["theo_thue_suat"]] == [("10%", 200000, 20000)]
    assert (int(hd["tong_chua_thue"]), int(hd["tong_thue"]), int(hd["chiet_khau_thuong_mai"]), int(hd["tong_thanh_toan"])) == (200000, 20000, 0, 225000)
    assert [(p["ten"], int(p["tien"])) for p in hd["phi"]] == [("Phí vận chuyển", 5000)]
    assert hd["co_chu_ky_nguoi_ban"] is True and hd["co_ma_co_quan_thue"] is True
    assert hd["so_khong_doc_duoc"] == []


def test_hoa_don_lien_quan_tinh_chat_1_thay_the_2_dieu_chinh():
    lq = doc()["lien_quan"]
    assert lq["tinh_chat"] == "điều chỉnh"
    assert (lq["mau_so"], lq["ky_hieu"], lq["so"], lq["ngay"], lq["loai"]) == ("1", "C26TAA", "100", "2026-10-30", "1")
    thay_the = doc(XML_THEO_VAN_BAN.replace("<TCHDon>2</TCHDon>", "<TCHDon>1</TCHDon>"))["lien_quan"]
    assert thay_the["tinh_chat"] == "thay thế"


def test_tinh_chat_phu_luc_iv_la_1_hang_2_khuyen_mai_3_chiet_khau_4_ghi_chu():
    assert (HANG_HOA, KHUYEN_MAI, CHIET_KHAU, GHI_CHU) == (1, 2, 3, 4)
    hd = doc()
    assert [d["tinh_chat"] for d in hd["dong"]] == [1, 2, 4]
    loai = {f["kind"] for f in kiem_so_hoc(hd)}
    assert "line_nature_unknown" not in loai and "line_nature_review" not in loai, "1-4 là giá trị của văn bản: không được coi là lạ"


@pytest.mark.parametrize("so,ky_vong", [("5", "line_nature_review"), ("9", "line_nature_unknown")])
def test_tinh_chat_ngoai_phu_luc_iv_thi_noi_ra_khong_doan(so, ky_vong):
    """Văn bản 1450 chỉ có 1-4. Số khác không được lặng lẽ coi là hàng hoá: 5 (chuẩn 2026, chưa xác nhận) cho người duyệt, còn lại là lạ."""
    xml = XML_THEO_VAN_BAN.replace("<TChat>4</TChat>", f"<TChat>{so}</TChat>")
    assert ky_vong in {f["kind"] for f in kiem_so_hoc(doc(xml))}


@pytest.mark.parametrize("nhan,phan_tram", [
    ("0%", 0), ("5%", 5), ("10%", 10),          # Phụ lục V
    ("KCT", 0),                                   # không chịu thuế GTGT: không có tiền thuế
    ("KKKNT", 0),                                 # không kê khai, tính nộp thuế GTGT
    ("KHAC:12.50%", 12.5), ("KHAC:08.00%", 8),    # dạng KHAC:AB.CD%
    ("8%", 8),                                    # KHÔNG có trong danh mục 2021, mã vẫn đọc (xem docstring `hoa_don_dien_tu`)
])
def test_nhan_thue_suat_phu_luc_v(nhan, phan_tram):
    assert doc_thue_suat(nhan) == phan_tram


@pytest.mark.parametrize("nhan", ["KHAC:AB.CD%", "", "mười phần trăm", "KCT2", "10"])
def test_nhan_thue_suat_la_thi_chua_biet_khong_phai_0(nhan):
    assert doc_thue_suat(nhan) is None


def test_phien_ban_2_0_0_la_phien_ban_cua_van_ban_va_khong_bi_canh_bao():
    assert "2.0.0" in PHIEN_BAN_DA_BIET
    assert "xml_version_unknown" not in {f["kind"] for f in kiem_so_hoc(doc())}
    lang = XML_THEO_VAN_BAN.replace("<PBan>2.0.0</PBan>", "<PBan>9.9.9</PBan>")
    assert "xml_version_unknown" in {f["kind"] for f in kiem_so_hoc(doc(lang))}


def test_xml_theo_van_ban_khong_bi_bao_sai_so_hoc():
    """Hoá đơn dựng theo bảng của văn bản có số liệu tự nhất quán: không báo lệch (nếu báo thì mã đang hiểu sai một thẻ)."""
    loi_so_hoc = {"line_amount_mismatch", "total_before_tax_mismatch", "tax_table_amount_mismatch", "tax_table_tax_mismatch",
                  "tax_amount_mismatch", "grand_total_mismatch", "number_unreadable", "total_missing", "tax_table_incomplete"}
    assert not loi_so_hoc & {f["kind"] for f in kiem_so_hoc(doc())}
