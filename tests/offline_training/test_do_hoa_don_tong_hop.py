"""
tests/offline_training/test_do_hoa_don_tong_hop.py — script đo #375 chấm đúng trên một bộ tổng hợp nhỏ dựng từ hoá đơn mẫu hư cấu.

Bộ dựng ngay trong test: 4 tệp (một tệp tải hai lần, một tệp khác số hoá đơn, một tệp cài lệch tổng), danh mục 3 sản phẩm.
"""

from __future__ import annotations

import json
from pathlib import Path

from offline_training.do_hoa_don_tong_hop import do, main
from sample_data.make_sample_data import CONG_TY_MAU, hoa_don_xml


def _mua(*thay: tuple[str, str]) -> bytes:
    s = hoa_don_xml("hoa_don_mua_mau.xml").decode("utf-8")
    for cu, moi in thay:
        assert cu in s, cu
        s = s.replace(cu, moi, 1)
    return s.encode("utf-8")


def _bo(tmp: Path, dap_an: dict) -> Path:
    (tmp / "a.xml").write_bytes(_mua())
    (tmp / "a_lan2.xml").write_bytes(_mua())                                           # tải lại đúng tệp đó
    (tmp / "b.xml").write_bytes(_mua(("<SHDon>123</SHDon>", "<SHDon>124</SHDon>")))
    (tmp / "c.xml").write_bytes(_mua(("<SHDon>123</SHDon>", "<SHDon>125</SHDon>"),
                                     ("<TgTCThue>27600000</TgTCThue>", "<TgTCThue>27000000</TgTCThue>")))
    (tmp / "san_pham.json").write_text(json.dumps([
        {"ref": "1", "code": "K-CF4", "name": "Dầu động cơ Diesel CF-4 15W40 phuy 200L", "unit": "phuy"},
        {"ref": "2", "code": "K-TL46", "name": "Dầu thủy lực AW-46 can 18 lít", "unit": "can"},   # viết khác: chỉ là ứng viên
        {"ref": "3", "code": "K-TL32", "name": "Dầu thuỷ lực AW32 can 18L", "unit": "can"},
    ], ensure_ascii=False), encoding="utf-8")
    (tmp / "dap_an.json").write_text(json.dumps({"ma_so_thue_cong_ty": CONG_TY_MAU[1], **dap_an}, ensure_ascii=False), encoding="utf-8")
    return tmp


def test_cham_ba_loai_loi(tmp_path: Path):
    kq = do(_bo(tmp_path, {
        "trung": [["a.xml", "a_lan2.xml"]],
        "lech_so_hoc": ["c.xml"],
        "ma_hang": [{"tep": "a.xml", "stt": "1", "ref": "1"}, {"tep": "a.xml", "stt": "2", "ref": "2"}],
    }))
    assert kq["so_tep"] == 4 and kq["tep_khong_doc_duoc"] == {}
    t = kq["trung"]
    assert (t["bat_duoc"], t["bao_nham"], t["bo_sot"], t["cung_tep_tai_lai"]) == (1, 0, 0, 1)
    assert kq["lech_so_hoc"]["recall"] == 1.0 and "c.xml" not in kq["lech_so_hoc"]["tep_bo_sot"]
    m = kq["ma_hang"]
    assert (m["khop_dung"], m["khop_sai"], m["khong_khop"], m["ung_vien_dung_top1"]) == (1, 0, 1, 1)
    assert m["ty_le_top3_tren_dong_khong_khop"] == 1.0


def test_dap_an_sai_thi_bao_bo_sot_va_bao_nham(tmp_path: Path):
    kq = do(_bo(tmp_path, {"trung": [["a.xml", "b.xml"]], "lech_so_hoc": [], "ma_hang": []}))
    assert kq["trung"]["tep_bo_sot"] == ["a.xml + b.xml"] and kq["trung"]["tep_bao_nham"] == ["a.xml + a_lan2.xml"]
    assert kq["lech_so_hoc"]["tep_bao_nham"] == ["c.xml"] and kq["lech_so_hoc"]["recall"] is None   # không có mẫu: không bịa 0 hay 1
    assert kq["ma_hang"]["ty_le_top3_tren_dong_khong_khop"] is None


def test_tep_hong_duoc_dem_khong_lam_chet_script(tmp_path: Path):
    _bo(tmp_path, {})
    (tmp_path / "hong.xml").write_bytes(b"<HDon><chua dong")
    kq = do(tmp_path)
    assert list(kq["tep_khong_doc_duoc"]) == ["hong.xml"] and kq["so_tep"] == 4


def test_ghi_json(tmp_path: Path, capsys):
    _bo(tmp_path, {})
    ra = tmp_path / "kq.json"
    assert main([str(tmp_path), "--json", str(ra)]) == 0
    assert json.loads(ra.read_text(encoding="utf-8"))["so_tep"] == 4
    assert "Dầu" not in capsys.readouterr().out          # không in nội dung hoá đơn
