"""
tests/offline_training/test_theo_doi_van_ban.py — lệnh theo dõi văn bản, với trang giả (không gọi mạng).
"""

from __future__ import annotations

import datetime as dt
import http.client
import json

import pytest

from offline_training import theo_doi_van_ban as td
from src.core import nguon_van_ban as nvb
from tests.support.nguon_van_ban import MAC_DINH, chi_tiet, rss, trang_cong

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
    monkeypatch.setattr(td, "tai_trang", lambda url: pytest.fail("không được tải khi trạng thái hỏng"))
    assert td.main(["--trang-thai", str(tep)]) == 2
    assert tep.read_text(encoding="utf-8") == noi_dung and "không ghi trạng thái" in capsys.readouterr().err


class _PhanHoi:
    def __init__(self, url: str, du: bytes):
        self.url, self.du = url, du

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def geturl(self):
        return self.url

    def read(self, n):
        return self.du[:n]


@pytest.mark.parametrize("url, du", [("https://dang-nhap.example/", b"x"), ("http://vanban.chinhphu.vn/", b"x"), ("https://evilchinhphu.vn/", b"x"),
                                     ("https://vanban.chinhphu.vn/", b"x" * (td.TOI_DA_BYTE + 1))],
                         ids=["mien-la", "khong-https", "mien-gia", "qua-lon"])
def test_tai_trang_tu_choi_chuyen_huong_la_va_trang_qua_lon(monkeypatch, url, du):
    monkeypatch.setattr(td.urllib.request, "urlopen", lambda *a, **k: _PhanHoi(url, du))
    with pytest.raises(ValueError):
        td.tai_trang(nvb.GOC[nvb.CONG_VAN_BAN])


def test_qua_so_trang_chi_tiet_thi_noi_chua_doc_chu_khong_im(tmp_path, capsys):
    nhieu = [(f"{i}/2099/TT-BTC", "30/11/2026", "Thuế", 100 + i) for i in range(td.TOI_DA_CHI_TIET + 2)]
    chay(tmp_path / "tt.json", cong=trang_cong(nhieu), bao=rss([]))
    ra = capsys.readouterr().out
    assert ra.count("| hiệu lực 2027-01-15") == td.TOI_DA_CHI_TIET and ra.count("CHƯA ĐỌC ĐƯỢC") == 2
