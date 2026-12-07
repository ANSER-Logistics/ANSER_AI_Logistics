"""
tests/offline_training/test_theo_doi_van_ban.py — lệnh theo dõi văn bản, với trang giả (không gọi mạng).
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from offline_training import theo_doi_van_ban as td
from src.core import nguon_van_ban as nvb
from tests.support.nguon_van_ban import (
    MAC_DINH,
    chi_tiet,
    rss,
    trang_co_nut,
    trang_cong,
    van_ban_trang,
)

BAY_GIO = dt.datetime(2026, 11, 30, 9, 0, tzinfo=td.GIO_VN)


def gia(cong=None, bao=None, chi=None):
    def tai(url: str) -> bytes:
        if url == nvb.GOC[nvb.CONG_BAO]:
            gia_tri = rss() if bao is None else bao
        elif url == nvb.GOC[nvb.CONG_VAN_BAN]:
            gia_tri = trang_cong() if cong is None else cong
        else:
            gia_tri = chi_tiet() if chi is None else chi
        if isinstance(gia_tri, Exception):
            raise gia_tri
        return gia_tri.encode("utf-8") if isinstance(gia_tri, str) else gia_tri

    return tai


def chay(tep, **kw):
    gio = kw.pop("gio", BAY_GIO)
    return td.chay(tep, tai=gia(**kw), bay_gio=gio, nghi=0)


MOI = ("13/2099/NĐ-CP", "30/11/2026", "Quy định về hoá đơn thử nghiệm", 4)


def test_lan_dau_lam_moc_roi_chi_bao_cai_moi(tmp_path, capsys):
    tep = tmp_path / "tt.json"
    assert chay(tep) == 0
    assert "Lần đầu: ghi 3 văn bản" in capsys.readouterr().out          # 4 dòng hai nguồn, một văn bản trùng
    assert chay(tep) == 0
    assert "Văn bản mới: 0" in capsys.readouterr().out
    assert chay(tep, cong=trang_cong([MOI, *MAC_DINH])) == 0
    ra = capsys.readouterr().out
    assert "Văn bản mới: 1 (có thể liên quan: 1)" in ra and "13/2099/NĐ-CP | hiệu lực 2027-01-15" in ra and "docid=4" in ra


def test_van_ban_khong_lien_quan_van_duoc_in(tmp_path, capsys):
    tep = tmp_path / "tt.json"
    chay(tep)
    chay(tep, cong=trang_cong([("8/2099/TT-BYT", "30/11/2026", "Chuyên môn y tế", 5), *MAC_DINH]))
    ra = capsys.readouterr().out
    assert "  2026-11-30 8/2099/TT-BYT" in ra and "có thể liên quan: 0" in ra


@pytest.mark.parametrize("hong", [OSError("mất mạng"), http.client.IncompleteRead(b""), "<html>bảo trì</html>"], ids=["mat-mang", "dut-giua-chung", "bao-tri"])
def test_mot_nguon_hong_thi_ma_thoat_2_va_giu_moc_doc_tot(tmp_path, capsys, hong):
    tep = tmp_path / "tt.json"
    chay(tep)
    truoc = json.loads(tep.read_text(encoding="utf-8"))
    capsys.readouterr()
    sau_do = BAY_GIO + dt.timedelta(hours=3)
    assert chay(tep, cong=hong, gio=sau_do) == 2
    ra = capsys.readouterr().out
    assert "CẢNH BÁO [cong_van_ban]" in ra and "Lần đọc tốt gần nhất: 2026-11-30T09:00+07:00" in ra
    sau = json.loads(tep.read_text(encoding="utf-8"))
    assert sau["doc_tot_gan_nhat"][nvb.CONG_VAN_BAN] == truoc["doc_tot_gan_nhat"][nvb.CONG_VAN_BAN]
    assert sau["doc_tot_gan_nhat"][nvb.CONG_BAO] == sau_do.isoformat(timespec="minutes")
    assert sau["da_thay"][nvb.CONG_VAN_BAN] == truoc["da_thay"][nvb.CONG_VAN_BAN], "nguồn hỏng không được xoá mốc đã thấy"


def test_xml_cong_bao_hong_thi_van_bao_nguon_kia(tmp_path, capsys):
    assert chay(tmp_path / "tt.json", bao=b"<rss") == 2
    ra = capsys.readouterr().out
    assert "CẢNH BÁO [cong_bao]" in ra and "12/2099/TT-BTC" in ra


@pytest.mark.parametrize("chi", [OSError("hỏng"), "<html>không có ngày</html>"])
def test_khong_doc_duoc_ngay_hieu_luc_thi_noi_chua_doc_duoc(tmp_path, capsys, chi):
    chay(tmp_path / "tt.json", chi=chi)
    assert "CHƯA ĐỌC ĐƯỢC" in capsys.readouterr().out


@pytest.mark.parametrize("noi_dung", ["không phải json", "[]", '{"da_thay": []}'])
def test_tep_trang_thai_hong_thi_dung_va_khong_ghi_de(tmp_path, monkeypatch, capsys, noi_dung):
    tep = tmp_path / "tt.json"
    tep.write_text(noi_dung, encoding="utf-8")
    monkeypatch.setattr(td.tdvb.urllib.request, "urlopen", lambda *a, **k: pytest.fail("không được tải khi trạng thái hỏng"))
    assert td.main(["--trang-thai", str(tep)]) == 2
    assert tep.read_text(encoding="utf-8") == noi_dung and "không ghi trạng thái" in capsys.readouterr().err


def test_qua_so_trang_chi_tiet_thi_noi_chua_doc_chu_khong_im(tmp_path, capsys):
    nhieu = [(f"{i}/2099/TT-BTC", "30/11/2026", "Thuế", 100 + i) for i in range(td.tdvb.TOI_DA_CHI_TIET + 2)]
    chay(tmp_path / "tt.json", cong=trang_cong(nhieu), bao=rss([]))
    ra = capsys.readouterr().out
    assert ra.count("| hiệu lực 2027-01-15") == td.tdvb.TOI_DA_CHI_TIET and ra.count("CHƯA ĐỌC ĐƯỢC") == 2


def test_bao_cao_chi_ghi_khi_co_dieu_can_bao(tmp_path):
    tep, bc = tmp_path / "tt.json", tmp_path / "bc.md"
    td.chay(tep, tai=gia(), bay_gio=BAY_GIO, nghi=0, bao_cao=bc)
    assert "Lập mốc lần đầu" in bc.read_text(encoding="utf-8")
    td.chay(tep, tai=gia(), bay_gio=BAY_GIO, nghi=0, bao_cao=bc)
    assert not bc.exists(), "không có gì mới thì không để lại báo cáo của lượt trước"
    td.chay(tep, tai=gia(cong=trang_cong([MOI, *MAC_DINH])), bay_gio=BAY_GIO, nghi=0, bao_cao=bc)
    noi_dung = bc.read_text(encoding="utf-8")
    assert "1 văn bản mới" in noi_dung and "13/2099/NĐ-CP" in noi_dung and "docid=4" in noi_dung and "KHÔNG có nghĩa" in noi_dung
    assert td.chay(tep, tai=gia(cong=OSError("hỏng")), bay_gio=BAY_GIO, nghi=0, bao_cao=bc) == 2
    assert "CẢNH BÁO" in bc.read_text(encoding="utf-8")


def test_chu_tu_trang_ngoai_khong_nhac_ten_hay_chen_the(tmp_path):
    tep, bc = tmp_path / "tt.json", tmp_path / "bc.md"
    xau = ("14/2099/TT-BTC", "30/11/2026", "Thuế @PCBoiz &lt;img src=x&gt; [bấm](http://xau.example) `ma` #1", 6)
    td.chay(tep, tai=gia(), bay_gio=BAY_GIO, nghi=0, bao_cao=bc)
    td.chay(tep, tai=gia(cong=trang_cong([xau, *MAC_DINH])), bay_gio=BAY_GIO, nghi=0, bao_cao=bc)
    noi_dung = bc.read_text(encoding="utf-8")
    assert "@" not in noi_dung and "<img" not in noi_dung and "](" not in noi_dung and "`" not in noi_dung and "#1" not in noi_dung


def test_bao_cao_qua_dai_thi_cat_va_noi_ra():
    v = nvb.VanBan(nvb.CONG_VAN_BAN, "1/2099/X", dt.date(2026, 11, 30), "x" * 2000, "https://vanban.chinhphu.vn/?docid=1")
    ra = td.bao_cao_markdown("đầu", [], [(v, "")] * 100)
    assert len(ra) <= td.TOI_DA_KY_TU_BAO_CAO and "văn bản không chép vào đây" in ra



NHAC_CAN_CU = ("14/2099/NĐ-CP", "30/11/2026", "Sửa đổi một số điều của Nghị định 105/2025/NĐ-CP", 6)


def test_van_ban_nhac_can_cu_cua_han_thi_bao_ra_lai_va_dung_dau(tmp_path, capsys):
    tep, bao_cao = tmp_path / "tt.json", tmp_path / "bc.md"
    chay(tep)
    capsys.readouterr()
    td.chay(tep, tai=gia(cong=trang_cong([MOI, NHAC_CAN_CU, *MAC_DINH])), bay_gio=BAY_GIO, nghi=0, bao_cao=bao_cao)
    ra = capsys.readouterr().out
    assert "RÀ LẠI BẢNG HẠN" in ra and "phòng cháy" in ra
    assert ra.index("14/2099/NĐ-CP") < ra.index("13/2099/NĐ-CP")      # đứng trước cả văn bản dính từ khoá
    md = bao_cao.read_text(encoding="utf-8")
    assert md.count("RÀ LẠI BẢNG HẠN") == 1 and "6 tháng đầu năm" in md and "6 tháng cuối năm" in md      # một dòng, hai hạn phòng cháy


def test_lenh_chay_duoc_chi_voi_thu_vien_chuan():
    """Lịch ở repo tài liệu chạy lệnh này mà không cài gói nào; `-S` tắt site-packages."""
    goc = str(Path(__file__).resolve().parents[2])
    ma = f"import sys; sys.path.insert(0, {goc!r}); import offline_training.theo_doi_van_ban"
    kq = subprocess.run([sys.executable, "-I", "-S", "-c", ma], capture_output=True, text=True, timeout=60)
    assert kq.returncode == 0, kq.stderr[-2000:]


def nhieu_trang(trang: dict[int, object], da_xin: list[int]):
    """Cổng giả có phân trang: `trang[n]` là danh sách văn bản của trang n, hoặc một lỗi để ném."""
    mot = gia()

    def tai(url: str, du: bytes | None = None) -> bytes:
        if url != nvb.GOC[nvb.CONG_VAN_BAN]:
            return mot(url)
        so = 1 if du is None else int(parse_qs(du.decode())["__EVENTARGUMENT"][0].removeprefix("Page$"))
        da_xin.append(so)
        cac = trang.get(so, [van_ban_trang(so)])
        if isinstance(cac, Exception):
            raise cac
        return (trang_co_nut(cac) if so == 1 else trang_cong(cac)).encode("utf-8")

    return tai


def chay_nhieu_trang(tep, trang, da_xin=None):
    return td.chay(tep, tai=nhieu_trang(trang, [] if da_xin is None else da_xin), bay_gio=BAY_GIO, nghi=0)


def test_than_post_gui_lai_truong_an_va_so_trang():
    than = parse_qs(nvb.du_lieu_trang(trang_co_nut(MAC_DINH), 3).decode())
    assert than == {"__VIEWSTATE": ["a+b&c"], "__EVENTTARGET": ["ctrl$grvDocument"], "__EVENTARGUMENT": ["Page$3"]}
    assert nvb.du_lieu_trang(trang_cong(), 2) is None


def test_van_ban_dang_muon_o_trang_3_van_duoc_bao_du_trang_1_khong_co_gi_moi(tmp_path, capsys):
    tep, da_xin = tmp_path / "tt.json", []
    assert chay_nhieu_trang(tep, {1: MAC_DINH}, da_xin) == 0
    assert da_xin == [1, 2, 3, 4, 5], "lập mốc ghi đủ tới trần"
    capsys.readouterr()
    da_xin.clear()
    muon = ("99/2099/NĐ-CP", "27/11/2026", "Đăng muộn", 999)
    assert chay_nhieu_trang(tep, {1: MAC_DINH, 3: [van_ban_trang(3), muon]}, da_xin) == 0
    ra = capsys.readouterr().out
    assert "99/2099/NĐ-CP" in ra and "Văn bản mới: 1 " in ra, "không kéo theo văn bản cũ ở trang sau"
    assert da_xin == [1, 2, 3, 4], "trang 3 còn văn bản chưa biết thì đọc tiếp tới trang toàn văn bản đã biết"


def test_khong_co_gi_moi_thi_chi_doc_phan_toi_thieu(tmp_path):
    tep, da_xin = tmp_path / "tt.json", []
    chay_nhieu_trang(tep, {1: MAC_DINH})
    assert chay_nhieu_trang(tep, {1: MAC_DINH}, da_xin) == 0
    assert da_xin == [1, 2, 3]


def test_cham_tran_trang_thi_noi_ra_va_ma_thoat_2(tmp_path, capsys):
    tep = tmp_path / "tt.json"
    chay_nhieu_trang(tep, {1: MAC_DINH})
    moi = {n: [(f"{n}/2100/ND-CP", "27/11/2026", "Mới", 500 + n)] for n in range(2, 6)}
    assert chay_nhieu_trang(tep, {1: MAC_DINH, **moi}) == 2
    ra = capsys.readouterr().out
    assert "đủ 5 trang (trần)" in ra and "5/2100/ND-CP" in ra


@pytest.mark.parametrize("hong, mong", [(OSError("đứt"), "Không tải hay đọc được trang 2"), (MAC_DINH, "phân trang có thể đã hỏng")],
                         ids=["loi-mang", "tra-lai-trang-1"])
def test_trang_sau_hong_thi_van_bao_trang_1_va_canh_bao(tmp_path, capsys, hong, mong):
    assert chay_nhieu_trang(tmp_path / "tt.json", {1: MAC_DINH, 2: hong}) == 2
    ra = capsys.readouterr().out
    assert mong in ra and "12/2099/TT-BTC" in ra


def test_trang_day_ma_khong_co_nut_phan_trang_thi_canh_bao(tmp_path, capsys):
    day = [(f"{n}/2099/TT-BTC", "29/11/2026", "Đầy trang", n) for n in range(1, 51)]
    assert chay(tmp_path / "tt.json", cong=trang_cong(day)) == 2
    assert "Không thấy nút phân trang" in capsys.readouterr().out
