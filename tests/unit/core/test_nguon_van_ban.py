"""
tests/unit/core/test_nguon_van_ban.py — đọc hai nguồn văn bản. Điều phải giữ: đọc không chắc thì KÊU, không trả "không có gì mới".
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.core import nguon_van_ban as nvb
from tests.support.nguon_van_ban import chi_tiet, hang, rss, trang_cong

HOM_NAY = dt.date(2026, 11, 30)


def test_doc_bang_cong_van_ban():
    ds, hong = nvb.doc_cong_van_ban(trang_cong())
    assert hong == 0, "hàng tiêu đề và hàng chuyển trang không phải dòng hỏng"
    assert [(v.so_hieu, v.ngay_ban_hanh.day, v.url) for v in ds] == [
        ("12/2099/TT-BTC", 29, "https://vanban.chinhphu.vn/?pageid=27160&docid=3"),
        ("07/2099/TT-BYT", 28, "https://vanban.chinhphu.vn/?pageid=27160&docid=2")]
    assert ds[0].trich_yeu == "Hướng dẫn về thuế thử nghiệm"


@pytest.mark.parametrize("so, ngay, trich", [("", "29/11/2026", "x"), ("1/2099/X", "31/02/2026", "x"), ("1/2099/X", "hôm qua", "x"), ("1/2099/X", "29/11/2026", " ")])
def test_hang_thieu_truong_bi_dem_la_hong_khong_bi_bo_lang(so, ngay, trich):
    ds, hong = nvb.doc_cong_van_ban(trang_cong(them=hang(so, ngay, trich, 9)))
    assert len(ds) == 2 and hong == 1
    assert any("1 dòng không đọc được" in x for x in nvb.kiem_nguon(nvb.CONG_VAN_BAN, ds, hong, [], HOM_NAY))


@pytest.mark.parametrize("trang", ["", "<html>bảo trì</html>", "<table class='khac'><tr><td>1</td></tr></table>"])
def test_trang_doi_cau_truc_thi_keu(trang):
    ds, hong = nvb.doc_cong_van_ban(trang)
    assert nvb.kiem_nguon(nvb.CONG_VAN_BAN, ds, hong, [], HOM_NAY)[0].startswith("Không đọc được văn bản nào")


def test_doc_rss_cong_bao_co_bom():
    ds, hong = nvb.doc_rss_cong_bao(rss())
    assert hong == 0
    assert [(v.so_hieu, v.ngay_ban_hanh.isoformat()) for v in ds] == [("12-2099-TT-BTC", "2026-11-29"), ("9-2099-ND-CP", "2026-11-19")]


def test_muc_rss_hong_bi_dem():
    xau = [("khong-co-so-hieu", "Sun, 29 Nov 2026 00:00:00 GMT", "x"), ("nghi-dinh-so-1-2099-nd-cp-1", "ngày lạ", "x"),
           ("nghi-dinh-so-2-2099-nd-cp-2", "Sun, 29 Nov 2026 00:00:00 GMT", "")]
    assert nvb.doc_rss_cong_bao(rss(xau)) == ([], 3)


@pytest.mark.parametrize("du", [b"<html>loi", b'<!DOCTYPE r [<!ENTITY a "b">]><rss/>'])
def test_rss_hong_hay_doc_hai_nem_value_error(du):
    with pytest.raises(ValueError):
        nvb.doc_rss_cong_bao(du)


def test_cung_van_ban_o_hai_nguon_co_cung_khoa():
    a = nvb.doc_cong_van_ban(trang_cong())[0][0]
    b = nvb.doc_rss_cong_bao(rss())[0][0]
    assert a.khoa == b.khoa == "12-2099-TT-BTC|2026-11-29"
    d = dt.date(2026, 11, 19)
    nghi_dinh = nvb.VanBan(nvb.CONG_VAN_BAN, "9/2099/NĐ-CP", d, "x", "u")
    assert nghi_dinh.khoa == nvb.doc_rss_cong_bao(rss())[0][1].khoa
    kirin = nvb.VanBan(nvb.CONG_VAN_BAN, "117/2099/VBHN-BNNMТ", d, "x", "u")      # chữ T Kirin, gặp thật
    assert kirin.khoa == nvb.VanBan(nvb.CONG_BAO, "117-2099-VBHN-BNNMT", d, "x", "u").khoa
    assert kirin.so_hieu == "117/2099/VBHN-BNNMT"      # chữ hiện cho người đọc cũng là Latinh


def test_so_hieu_giong_nhau_khac_ngay_la_hai_van_ban():
    a, b = (nvb.VanBan(nvb.CONG_BAO, "1-QD-TTG", dt.date(n, 1, 5), "x", "u") for n in (2025, 2026))
    assert a.khoa != b.khoa


@pytest.mark.parametrize("so, trich, mong", [
    ("1/2099/NĐ-CP", "Sửa đổi quy định về Thuế giá trị gia tăng", True), ("2/2099/TT-BCT", "Hoá đơn điện tử", True),
    ("3/2099/TT-BTC", "Việc khác", True), ("4/2099/TT-BYT", "Cho thuê phòng khám", False), ("5/2099/QĐ-TTg", "Chỉ số an ninh mạng", False),
    ("6/2099/NĐ-CP", "Sửa đổi quy định về thanh toán không dùng tiền mặt", True)])
def test_goi_y_lien_quan(so, trich, mong):
    assert nvb.VanBan(nvb.CONG_VAN_BAN, so, HOM_NAY, trich, "u").co_the_lien_quan is mong


@pytest.mark.parametrize("nguon, cach, keu", [(nvb.CONG_VAN_BAN, 4, False), (nvb.CONG_VAN_BAN, 5, True), (nvb.CONG_BAO, 14, False), (nvb.CONG_BAO, 15, True)])
def test_nguon_dung_thi_keu(nguon, cach, keu):
    ds = [nvb.VanBan(nguon, "1-X", HOM_NAY - dt.timedelta(days=cach), "x", "u")]
    assert bool(nvb.kiem_nguon(nguon, ds, 0, [], HOM_NAY)) is keu


def test_khong_trung_dong_nao_voi_lan_truoc_thi_bao_co_the_sot():
    ds = nvb.doc_cong_van_ban(trang_cong())[0]
    assert nvb.kiem_nguon(nvb.CONG_VAN_BAN, ds, 0, [ds[-1].khoa], HOM_NAY) == []
    assert "có thể đã sót" in nvb.kiem_nguon(nvb.CONG_VAN_BAN, ds, 0, ["cu|2026-11-01"], HOM_NAY)[0]


@pytest.mark.parametrize("trang, mong", [
    (chi_tiet(), dt.date(2027, 1, 15)), (chi_tiet("15/01/2027"), dt.date(2027, 1, 15)), (chi_tiet(""), None), (chi_tiet("31-02-2027"), None),
    (chi_tiet() + chi_tiet("01-03-2027"), None), ("<html>Ngày ban hành 29-11-2026</html>", None)])
def test_ngay_hieu_luc_chi_lay_khi_trang_ghi_ro(trang, mong):
    assert nvb.doc_ngay_hieu_luc(trang) == mong


def test_the_long_trong_trich_yeu_khong_cat_cut():
    ds, hong = nvb.doc_cong_van_ban(trang_cong([("1/2099/X", "29/11/2026", "Đầu <span>giữa</span> cuối", 1)]))
    assert hong == 0 and ds[0].trich_yeu == "Đầu giữa cuối"


def test_ngay_hieu_luc_tren_trang_cong_bao_dung_thuc_the_html():
    assert nvb.doc_ngay_hieu_luc("<td>Ng&#xE0;y hi&#x1EC7;u l&#x1EF1;c</td> <td>19/11/2026</td>") == dt.date(2026, 11, 19)
