"""
`offline_training/tom_tat_cau_truc.py` chạy trên tệp THẬT của khách rồi bản in được đưa cho công cụ AI: nên phép kiểm quan trọng nhất là KHÔNG LỌT.
Mọi chuỗi "mồi" dưới đây đóng vai dữ liệu thật; không chuỗi nào được xuất hiện trong kết quả. Toàn bộ hư cấu.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import warnings
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from offline_training import tom_tat_cau_truc as tt

MOI = ("zyxqua", "linhmoc", "đạt phát", "987654", "0912345678", "ketoan", "mauthu", "hải phòng", "bắc ninh", "bi mat")


def _khong_lot(ra: str) -> None:
    thuong = ra.lower()
    lot = [m for m in MOI if m in thuong]
    assert not lot, f"lọt dữ liệu: {lot}\n{ra}"


def _chay(*tep: Path) -> str:
    return "\n".join(dong for i, t in enumerate(tep, 1) for dong in tt.tom_tat_tep(t, i))


def _bang_gia_ma_tran(thu_muc: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Nhà xe Zyxqua"
    ws.append(["CÔNG TY VẬN TẢI ĐẠT PHÁT"])
    ws.append(["Địa chỉ: 12 đường Linhmoc, ĐT 0912345678, ketoan@mauthu.vn"])
    ws.append([])
    ws.append(["STT", "Tuyến đường", "1.25 tấn", "5 tấn", "8T", "Cont 40", "Phí lưu ca", "Giá của Zyxqua 987654"])
    ws.append([1, "Hải Phòng - Bắc Ninh", 987654, 987654321, "987.654", None, "thoả thuận", "Linhmoc"])
    ws.append([2, "Bắc Ninh - Zyxqua", 987654, None, "987.654", 987654, 987654, date(2026, 12, 1)])
    ws.append(["", "Tổng cộng", 987654, 987654, "", "", "", ""])
    ws.merge_cells("A1:D1")
    an = wb.create_sheet("Linhmoc bi mat")
    an.sheet_state = "hidden"
    an.append(["Zyxqua", 987654])
    p = thu_muc / "bang gia Zyxqua 0912345678.xlsx"
    wb.save(p)
    return p


def test_bang_gia_ma_tran_khong_lot_gia_tri_ten_tep_ten_trang_hay_dong_tren_tieu_de(tmp_path: Path) -> None:
    ra = _chay(_bang_gia_ma_tran(tmp_path))
    _khong_lot(ra)
    for co in ("tuyến đường", "1.25 tấn", "5 tấn", "8t", "cont 40", "phí lưu ca", "giá của … #", "Dòng phía trên tiêu đề: 3", "Dữ liệu: 3 dòng", "1 dòng tổng",
               "ma trận", "A1:D1", "nhà xe …", "hidden", "2 trang"):
        assert co in ra, f"thiếu {co!r}:\n{ra}"
    assert "Không nhận ra dòng tiêu đề" in ra          # trang ẩn không có tiêu đề: không in ô nào của nó


def test_bang_ton_kho_hai_dong_tieu_de(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Tổng hợp tồn kho"
    ws.append(["TỔNG HỢP TỒN KHO"])
    ws.append(["Kho: Linhmoc; Từ ngày 01/10/2026 đến ngày 28/11/2026"])
    ws.append(["Mã hàng", "Tên hàng", "ĐVT", "Đầu kỳ", None, "Nhập kho", None, "Xuất kho", None, "Cuối kỳ", None])
    ws.append([None, None, None, *["Số lượng", "Giá trị"] * 4])
    for i in range(3):
        ws.append([f"ZYXQUA{i}", "Dầu mỏ Linhmoc 18L", "Can", 987654, 987654321, 1, 2, 3, 4, 5, 987654])
    ws.merge_cells("D3:E3")
    p = tmp_path / "ton.xlsx"
    wb.save(p)
    ra = _chay(p)
    _khong_lot(ra)
    assert "Tiêu đề, dòng 3" in ra and "Tiêu đề, dòng 4" in ra and "Tiêu đề, dòng 5" not in ra
    assert "đầu kỳ" in ra and "số lượng" in ra and "tổng hợp nhập, xuất, tồn" in ra and "Dữ liệu: 3 dòng" in ra and "D3:E3" in ra
    assert "cột E: số 3" in ra


def test_dong_phu_de_hai_o_khong_bi_nhan_la_dong_ten_cot(tmp_path: Path) -> None:
    p = tmp_path / "y.csv"
    p.write_text("Kho: Linhmoc;Từ ngày 01/10/2026\nMã hàng;Tên hàng;Đơn vị tính;Số lượng tồn\nZYXQUA1;Dầu mỏ;Thùng;987654\n", encoding="utf-8")
    ra = _chay(p)
    _khong_lot(ra)
    assert "Tiêu đề, dòng 2: [A] mã hàng | [B] tên hàng" in ra and "Dữ liệu: 1 dòng" in ra and "danh sách theo mã và tên" in ra


def test_dong_du_lieu_toan_chu_khong_bi_nhan_la_tieu_de_phu(tmp_path: Path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("Tuyến đường;Giá cước;Ghi chú\nZyxqua đi Linhmoc;thoả thuận;ketoan\nHải Phòng;987654;\n", encoding="utf-8")
    ra = _chay(p)
    _khong_lot(ra)
    assert "dấu ngăn ';'" in ra and "Dữ liệu: 2 dòng" in ra and "bảng dài" in ra and "thoả" not in ra


XML = """<?xml version="1.0" encoding="{ma}"?>
<!-- Zyxqua 987654 -->
<HDon xmlns:x="http://mauthu.vn/linhmoc">
  <DLHDon Id="zyxqua-987654"><TTChung><PBan>2.0.1</PBan><SHDon>987654</SHDon><NLap>2026-11-28</NLap></TTChung>
    <NDHDon><NBan><Ten>CÔNG TY ĐẠT PHÁT</Ten><MST>0912345678</MST></NBan>
      <DSHHDVu><HHDVu><THHDVu><![CDATA[Linhmoc bi mat]]></THHDVu><SLuong>987654</SLuong></HHDVu><HHDVu><THHDVu>ketoan</THHDVu><SLuong/></HHDVu></DSHHDVu>
    </NDHDon></DLHDon>
  <x:Hải_Phòng>mauthu</x:Hải_Phòng>
</HDon>
"""


@pytest.mark.parametrize("ma", ["utf-8", "utf-16"])
def test_xml_in_ten_the_va_phien_ban_khong_in_noi_dung_thuoc_tinh_chu_thich(tmp_path: Path, ma: str) -> None:
    p = tmp_path / "hoa don.xml"
    p.write_bytes(XML.format(ma=ma).encode(ma))
    ra = _chay(p)
    _khong_lot(ra)
    assert "phiên bản định dạng (thẻ PBan): 2.0.1" in ra
    assert "HDon/DLHDon/NDHDon/DSHHDVu/HHDVu ×2" in ra
    assert "HDon/DLHDon/NDHDon/DSHHDVu/HHDVu/SLuong ×2 → số dạng chữ 1, trống 1" in ra
    assert "[thuộc tính: Id]" in ra and "HDon/… ×1" in ra        # thẻ tự đặt không phải ASCII bị che


@pytest.mark.parametrize("ma", ["utf-8", "utf-16"])
def test_xml_co_khai_bao_thuc_the_thi_khong_doc(tmp_path: Path, ma: str) -> None:
    p = tmp_path / "tan_cong.xml"
    p.write_bytes(f'<?xml version="1.0" encoding="{ma}"?><!DOCTYPE a [<!ENTITY b "zyxqua">]><a>&b;</a>'.encode(ma))
    ra = _chay(p)
    _khong_lot(ra)
    assert "DOCTYPE" in ra and "đường thẻ" not in ra


@pytest.mark.parametrize("ten, noi_dung", [
    ("hong.xlsx", b"PK zyxqua 987654 khong phai excel"),
    ("hong.xml", b"<a><zyxqua987654></a>"),
])
def test_tep_hong_chi_in_loai_loi(tmp_path: Path, ten: str, noi_dung: bytes) -> None:
    p = tmp_path / f"zyxqua_{ten}"
    p.write_bytes(noi_dung)
    ra = _chay(p)
    _khong_lot(ra)
    assert "không đọc được (" in ra


def test_loai_tep_la_va_duoi_chua_ten_khong_bi_in(tmp_path: Path) -> None:
    a, b = tmp_path / "x.xls", tmp_path / "bao gia.Zyxqua"
    a.write_bytes(b"1")
    b.write_bytes(b"1")
    ra = _chay(a, b)
    _khong_lot(ra)
    assert "lưu thành .xlsx" in ra and "đuôi khác" in ra


@pytest.mark.parametrize("o, mong", [
    ("Mã hàng", "mã hàng"),
    ("Nhà xe Thành Đạt", "nhà xe …"),
    ("Thành tiền (VNĐ)", "thành tiền (vnđ)"),
    ("Giá 5T - tuyến Linhmoc 987654", "giá 5t - tuyến … #"),
    ("Giảm 2% thuế suất thuế GTGT", "giảm #% thuế suất thuế gtgt"),
    ("SĐT 0912345678", "… #"),
    ("12.987 tấn", "#. # tấn"),
])
def test_che_o_tieu_de(o: str, mong: str) -> None:
    assert tt.che(o) == mong


def test_chay_that_voi_o_ngay_ngoai_gioi_han_khong_lot_ra_man_hinh(tmp_path: Path) -> None:
    """
    openpyxl cảnh báo "serial value 987654321 is outside the limits for dates", tức chép GIÁ TRỊ Ô ra stderr; người chạy chép màn hình là chép số thật.
    Chạy tiến trình riêng, đúng như người dùng: trong pytest cảnh báo bị bộ gom cảnh báo giữ lại nên không thấy.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Zyxqua"
    ws.append(["STT", "Tuyến đường", "Giá cước"])
    ws.append([1, "Linhmoc", 987654321])
    ws["C2"].number_format = "dd/mm/yyyy"
    p = tmp_path / "zyxqua.xlsx"
    wb.save(p)
    goc = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, str(goc / "offline_training" / "tom_tat_cau_truc.py"), str(p)], capture_output=True, encoding="utf-8",
                       errors="replace", env={**os.environ, "PYTHONUTF8": "1", "PYTHONWARNINGS": "default"}, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    _khong_lot(r.stdout + r.stderr)
    assert not r.stderr.strip(), r.stderr[:500]
    assert "Dữ liệu: 1 dòng" in r.stdout


def test_moi_duong_in_cua_bo_doc_deu_bi_chan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    def doc_noi_nhieu(du: bytes) -> list[str]:
        warnings.warn("zyxqua 987654321", stacklevel=2)
        print("linhmoc")
        print("bi mat", file=sys.stderr)
        logging.getLogger("openpyxl").critical("ketoan")
        return ["đã đọc"]

    monkeypatch.setitem(tt.BO_DOC, ".csv", doc_noi_nhieu)
    p = tmp_path / "x.csv"
    p.write_text("a", encoding="utf-8")
    with warnings.catch_warnings(record=True) as thoat_ra:
        warnings.simplefilter("always")
        ra = _chay(p)
    man_hinh = capfd.readouterr()
    assert "đã đọc" in ra and not thoat_ra
    _khong_lot(ra + man_hinh.out + man_hinh.err)
    assert logging.root.manager.disable == 0          # trả lại mức log như cũ


def test_khong_ghi_duoc_tep_ra_thi_khong_in_duong_dan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = tmp_path / "a.csv"
    a.write_text("Mã;Tên\n1;2\n", encoding="utf-8")
    assert tt.main([str(a), "--ra", str(tmp_path / "khong_co" / "zyxqua.txt")]) == 1
    c = capsys.readouterr()
    _khong_lot(c.out + c.err)
    assert "Không ghi được" in c.out


def test_main_ghi_ra_tep_va_nhac_doc_lai(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = _bang_gia_ma_tran(tmp_path)
    ra = tmp_path / "tom_tat.txt"
    assert tt.main([str(p), "--ra", str(ra)]) == 0
    in_ra = capsys.readouterr().out + ra.read_text(encoding="utf-8")
    _khong_lot(in_ra)
    assert "Đọc lại trước khi gửi" in in_ra
