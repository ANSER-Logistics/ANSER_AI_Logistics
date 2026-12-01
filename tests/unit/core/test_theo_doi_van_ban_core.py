"""
tests/unit/core/test_theo_doi_van_ban_core.py — tải trang và bộ trả lời "kiểm ngay". Không gọi mạng.
"""

from __future__ import annotations

import datetime as dt
import threading

import pytest

from src.core import nguon_van_ban as nvb
from src.core import theo_doi_van_ban as tdvb
from tests.support.nguon_van_ban import MAC_DINH, chi_tiet, hang, rss, trang_cong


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
                                     ("https://vanban.chinhphu.vn/", b"x" * (tdvb.TOI_DA_BYTE + 1))],
                         ids=["mien-la", "khong-https", "mien-gia", "qua-lon"])
def test_tai_trang_tu_choi_chuyen_huong_la_va_trang_qua_lon(monkeypatch, url, du):
    monkeypatch.setattr(tdvb.urllib.request, "urlopen", lambda *a, **k: _PhanHoi(url, du))
    with pytest.raises(ValueError):
        tdvb.tai_trang(nvb.GOC[nvb.CONG_VAN_BAN])


@pytest.mark.parametrize("url", ["https://xau.example/?docid=1", "http://vanban.chinhphu.vn/", "file:///etc/passwd"])
def test_dia_chi_ngoai_mien_khong_duoc_goi_ra_ngoai(monkeypatch, url):
    monkeypatch.setattr(tdvb.urllib.request, "urlopen", lambda *a, **k: pytest.fail("không được gửi yêu cầu"))
    with pytest.raises(ValueError):
        tdvb.tai_trang(url)


def test_lien_ket_ngoai_cong_trong_bang_bi_dem_la_dong_hong():
    xau = hang("1/2099/X", "29/11/2026", "x", 9).replace("href='/?pageid", "href='https://xau.example/?pageid")
    ds, hong = nvb.doc_cong_van_ban(trang_cong(them=xau))
    assert len(ds) == 2 and hong == 1


class Gia:
    def __init__(self):
        self.cong, self.bao, self.chi = trang_cong(), rss(), chi_tiet()
        self.goi: list[str] = []
        self.giay = 1000.0

    def tai(self, url: str) -> bytes:
        self.goi.append(url)
        v = self.bao if url == nvb.GOC[nvb.CONG_BAO] else self.cong if url == nvb.GOC[nvb.CONG_VAN_BAN] else self.chi
        if isinstance(v, Exception):
            raise v
        return v.encode("utf-8") if isinstance(v, str) else v

    def bo(self) -> tdvb.BoKiemVanBan:
        return tdvb.BoKiemVanBan(self.tai, dong_ho=lambda: self.giay,
                                 bay_gio=lambda: dt.datetime(2026, 11, 30, 9, 0, tzinfo=tdvb.GIO_VN) + dt.timedelta(seconds=self.giay - 1000))

    def so_lan_doc_danh_sach(self) -> int:
        return self.goi.count(nvb.GOC[nvb.CONG_VAN_BAN])


def test_tra_ve_gop_hai_nguon_kem_tinh_trang():
    g = Gia()
    kq = g.bo().kiem()
    assert kq["ok"] and not kq["tu_bo_nho_dem"] and kq["kiem_luc"] == "2026-11-30T09:00+07:00" and kq["luu_y"]
    theo_so = {v["so_hieu"]: v for v in kq["van_ban"]}
    assert len(kq["van_ban"]) == 3 and theo_so["12/2099/TT-BTC"]["nguon"] == [nvb.CONG_VAN_BAN, nvb.CONG_BAO]
    assert theo_so["12/2099/TT-BTC"]["ngay_hieu_luc"] == "2027-01-15" and theo_so["12/2099/TT-BTC"]["trang_thai_hieu_luc"] == "da_doc"
    assert theo_so["07/2099/TT-BYT"]["trang_thai_hieu_luc"] == "khong_hoi" and theo_so["07/2099/TT-BYT"]["ngay_hieu_luc"] is None
    assert [v["ngay_ban_hanh"] for v in kq["van_ban"]] == sorted((v["ngay_ban_hanh"] for v in kq["van_ban"]), reverse=True)


def test_dung_lai_ket_qua_va_kiem_ngay_khong_don_dap_trang_nguon():
    g = Gia()
    bo = g.bo()
    bo.kiem()
    g.giay += 30
    assert bo.kiem(lam_moi=True)["tu_bo_nho_dem"] and g.so_lan_doc_danh_sach() == 1, "dưới một phút thì không đọc lại"
    g.giay += 40
    assert bo.kiem()["tu_bo_nho_dem"] and g.so_lan_doc_danh_sach() == 1
    assert not bo.kiem(lam_moi=True)["tu_bo_nho_dem"] and g.so_lan_doc_danh_sach() == 2
    g.giay += tdvb.DEM_GIAY + 1
    assert not bo.kiem()["tu_bo_nho_dem"] and g.so_lan_doc_danh_sach() == 3
    assert g.goi.count("https://vanban.chinhphu.vn/?pageid=27160&docid=3") == 1, "ngày hiệu lực đã đọc được thì không hỏi lại"


def test_nguon_loi_thi_giu_danh_sach_cu_va_noi_la_cu():
    g = Gia()
    bo = g.bo()
    bo.kiem()
    g.giay += tdvb.DEM_GIAY + 1
    g.cong = OSError("hỏng")
    kq = bo.kiem()
    cong = next(n for n in kq["nguon"] if n["ma"] == nvb.CONG_VAN_BAN)
    assert not kq["ok"] and not cong["ok"] and cong["du_lieu_cu"] and cong["doc_tot_luc"] == "2026-11-30T09:00+07:00" and cong["loi"]
    assert len(kq["van_ban"]) == 3
    g.giay += tdvb.SAN_GIAY + 1
    g.cong = trang_cong()
    assert bo.kiem()["ok"], "lượt lỗi chỉ được nhớ một phút"


def test_loi_ngay_tu_dau_thi_danh_sach_thieu_va_noi_ro():
    g = Gia()
    g.cong, g.bao = OSError("a"), "<rss"
    kq = g.bo().kiem()
    assert not kq["ok"] and kq["van_ban"] == [] and all(n["loi"] and n["doc_tot_luc"] is None and not n["du_lieu_cu"] for n in kq["nguon"])


def test_khong_doc_duoc_ngay_hieu_luc_thi_chua_doc_va_hoi_lai_lan_sau():
    g = Gia()
    g.chi = OSError("a")
    bo = g.bo()
    assert next(v for v in bo.kiem()["van_ban"] if v["co_the_lien_quan"])["trang_thai_hieu_luc"] == "chua_doc"
    g.chi, g.giay = chi_tiet(), g.giay + tdvb.DEM_GIAY + 1
    assert all(v["ngay_hieu_luc"] for v in bo.kiem()["van_ban"] if v["co_the_lien_quan"])


def test_tran_so_trang_van_ban_moi_luot():
    g = Gia()
    g.cong = trang_cong([(f"{i}/2099/TT-BTC", "30/11/2026", "Thuế", 100 + i) for i in range(tdvb.TOI_DA_CHI_TIET + 5)])
    g.bao = rss([])
    kq = g.bo().kiem()
    assert sum(v["trang_thai_hieu_luc"] == "chua_doc" for v in kq["van_ban"]) == 5


def test_dong_thoi_khi_chua_co_gi_thi_bao_dang_doc_khong_doc_hai_lan():
    g = Gia()
    vao, tha = threading.Event(), threading.Event()
    goc = g.tai

    def cham(url):
        vao.set()
        assert tha.wait(5)
        return goc(url)

    bo = tdvb.BoKiemVanBan(cham, bay_gio=lambda: dt.datetime(2026, 11, 30, 9, tzinfo=tdvb.GIO_VN))
    luong = threading.Thread(target=bo.kiem)
    luong.start()
    assert vao.wait(5)
    with pytest.raises(RuntimeError, match="Đang đọc"):
        bo.kiem()
    tha.set()
    luong.join(5)
    assert bo.kiem()["tu_bo_nho_dem"] and g.so_lan_doc_danh_sach() == 1


def test_trang_moi_khong_trung_lan_truoc_thi_bao_co_the_sot():
    g = Gia()
    bo = g.bo()
    bo.kiem()
    g.cong, g.giay = trang_cong([("99/2099/TT-BTC", "30/11/2026", "Thuế", 99)]), g.giay + tdvb.DEM_GIAY + 1
    assert any("có thể đã sót" in x for n in bo.kiem()["nguon"] for x in n["loi"]), MAC_DINH


def test_ket_qua_kiem_ngay_gan_co_han_can_ra_lai():
    trang = trang_cong([("14/2099/NĐ-CP", "30/11/2026", "Sửa đổi Luật Bảo hiểm xã hội số 41/2024/QH15", 6), *MAC_DINH])
    def tai(url):
        du = trang if url == nvb.GOC[nvb.CONG_VAN_BAN] else rss() if url == nvb.GOC[nvb.CONG_BAO] else chi_tiet()
        return du.encode("utf-8") if isinstance(du, str) else du

    kq = tdvb.BoKiemVanBan(tai=tai, bay_gio=lambda: dt.datetime(2026, 11, 30, 9, 0, tzinfo=tdvb.GIO_VN)).kiem()
    theo = {v["so_hieu"]: v["han_can_ra_lai"] for v in kq["van_ban"]}
    assert theo["14/2099/NĐ-CP"] == ["Đóng bảo hiểm xã hội bắt buộc theo tháng"]
    assert all(v == [] for k, v in theo.items() if k != "14/2099/NĐ-CP")
