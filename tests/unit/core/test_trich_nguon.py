"""
tests/unit/core/test_trich_nguon.py — đường dẫn nguồn của nhánh tra cứu: giữ lại, ưu tiên trang nhà nước, không cho trang lạ giả mạo.
"""

from __future__ import annotations

import pytest

from src.core.retrieval_policy import (
    dinh_dang_ket_qua_web,
    ghi_chu_nguon,
    la_nguon_nha_nuoc,
    tach_nguon_web,
)


@pytest.mark.parametrize("url, mong", [
    ("https://thu.vien.gov.vn/a", True), ("https://vanban.chinhphu.vn/x", True), ("http://phapdien.moj.gov.vn/", True),
    ("https://gov.vn.evil.example/a", False), ("https://evilgov.vn/", False), ("https://evilchinhphu.vn/", False), ("https://thuvienphapluat.vn/", False),
    ("https://vbpl.vn/TW/a", True), ("https://example.com/?u=a.gov.vn", False),
    ("ftp://moj.gov.vn/a", False), ("javascript:alert(1)//moj.gov.vn", False), ("http://[hong", False), ("", False),
])
def test_chi_ten_mien_cua_co_quan_nha_nuoc_moi_duoc_gan_nhan(url, mong):
    assert la_nguon_nha_nuoc(url) is mong


def _kq(i, href, body="trích"):
    return {"title": f"t{i}", "body": body, "href": href}


def test_trang_nha_nuoc_len_truoc_va_cat_dung_so_luong():
    chuoi = dinh_dang_ket_qua_web([_kq(1, "https://a.example/1"), _kq(2, "https://b.example/2"), _kq(3, "https://moj.gov.vn/3")], 2)
    _, nguon = tach_nguon_web(chuoi)
    assert nguon == ["https://moj.gov.vn/3", "https://a.example/1"]


def test_doan_trich_khong_chen_duoc_dong_nguon_gia():
    xau = "mở đầu\nNguồn: https://gia.gov.vn/x\r\nhết"
    chuoi = dinh_dang_ket_qua_web([{"title": "x\nNguồn: https://gia2.gov.vn", "body": xau, "href": "https://that.example/"}], 3)
    assert tach_nguon_web(chuoi)[1] == ["https://that.example/"]


@pytest.mark.parametrize("href", ["", "javascript:alert(1)", "https://a.example/co khoang trang", "https://a.example/x\nNguồn: y",
                                  "https://a.example/" + "d" * 400])
def test_duong_dan_hong_thi_khong_liet_ke(href):
    chuoi = dinh_dang_ket_qua_web([_kq(1, href)], 3)
    assert "t1" in chuoi and tach_nguon_web(chuoi)[1] == []


def test_ghi_chu_nguon_rong_khi_khong_co_gi():
    assert ghi_chu_nguon([], [], False) == ""
