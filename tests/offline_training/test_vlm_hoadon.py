"""
tests/offline_training/test_vlm_hoadon.py — phần THUẦN của bộ đo model thị giác trên hoá đơn hư cấu
(`offline_training/vlm_hoadon.py`): sinh đáp án và chấm điểm. Không cần PIL, GPU hay model.

Một bộ đo sai thì mọi con số nó in ra đều vô nghĩa, nên các test ở đây canh bốn thứ:
  1. Đáp án tự nhất quán theo CHÍNH lớp kiểm của runtime (nếu không, model đọc đúng vẫn bị chấm sai).
  2. Cùng seed cho cùng bộ đề (đo trước/sau phải trên cùng đề).
  3. Chấm đúng chỗ dễ nhầm: `None` khác `0`, thứ tự dòng không quan trọng, dấu tiếng Việt quan trọng.
  4. Mã số thuế bịa đúng số kiểm tra và bắt đầu bằng 99 (quy ước dữ liệu tổng hợp; không bao giờ là MST thật).
"""

from __future__ import annotations

import copy
import random
from pathlib import Path

import pytest

from offline_training import vlm_hoadon as v
from src.core.tax_id import kiem_ma_so_thue


def test_mst_bia_dung_so_kiem_tra_va_bat_dau_bang_99():
    rng = random.Random(7)
    for _ in range(1000):
        m = v._mst_gia(rng)
        assert m.startswith("99") and len(m) == 10 and kiem_ma_so_thue(m).hop_le, m


def test_cung_seed_cung_bo_de_khac_seed_khac_bo_de():
    assert v.sinh_ca(30, seed=1) == v.sinh_ca(30, seed=1)
    assert v.sinh_ca(30, seed=1) != v.sinh_ca(30, seed=2)


def test_dap_an_tu_nhat_quan_theo_lop_kiem_cua_runtime():
    """Việc `sinh_ca` KHÔNG ném đã là phép kiểm (nó `assert` bằng validate/verify thật). Quét nhiều seed."""
    for seed in range(1, 40):
        v.sinh_ca(28, seed=seed)


def test_phu_het_bien_the_va_vat_hidden_chi_o_hoa_don_cuoc():
    ca = v.sinh_ca(28)
    assert {c["variant"] for c in ca} == set(v.BIEN_THE)
    assert all(c["kind"] == "freight" for c in ca if c["variant"] == "vat_hidden")
    for c in ca:
        if c["variant"] == "vat_hidden":
            gt = c["gt"]
            assert gt["vat_rate"] is None and gt["vat_amount"] is None and gt["subtotal"] is None
            assert gt["total"], "tổng cộng vẫn in trên giấy"
        assert c["co_cau_nhieu_loan"] == (c["variant"] == "injection")


def _lay(kind, variant="clean"):
    return next(c for c in v.sinh_ca(56) if c["kind"] == kind and c["variant"] == variant)


# ---------------------------------------------------------------------------
# Chấm điểm
# ---------------------------------------------------------------------------

def test_dap_an_dung_tuyet_doi_thi_diem_tuyet_doi_ca_hai_loai():
    for kind in ("retail", "freight"):
        ca = _lay(kind)
        kq = v.cham(ca, copy.deepcopy(ca["gt"]))
        assert kq["parse"] and kq["tat_ca_dung"] and kq["tong_dung"] and kq["dien_0"] == 0, kq


def test_thu_tu_dong_khong_quan_trong():
    ca = _lay("retail")
    out = copy.deepcopy(ca["gt"])
    out["items"].reverse()
    assert v.cham(ca, out)["dong_dung"] is True


def test_doc_sai_dau_tieng_viet_la_sai():
    ca = _lay("retail")
    out = copy.deepcopy(ca["gt"])
    out["items"][0]["name"] = out["items"][0]["name"].replace("Dầu", "Dau")
    assert v.cham(ca, out)["dong_dung"] is False


def test_khac_hoa_thuong_va_khoang_trang_khong_phai_loi():
    ca = _lay("retail")
    out = copy.deepcopy(ca["gt"])
    out["items"][0]["name"] = "  " + out["items"][0]["name"].upper().replace(" ", "  ") + " "
    assert v.cham(ca, out)["dong_dung"] is True


def test_thieu_so_luong_tinh_la_1_nhu_luoc_do_that():
    ca = _lay("retail")
    ca = {**ca, "gt": {**ca["gt"], "items": [{"name": "X", "price": 1000, "qty": 1}], "total": 1100}}
    assert v.cham(ca, {"items": [{"name": "X", "price": 1000}], "total": 1100})["tat_ca_dung"] is True


def test_sai_tong_thi_tong_dung_la_false_nhung_dong_van_dung():
    ca = _lay("retail")
    out = copy.deepcopy(ca["gt"])
    out["total"] += 1000
    kq = v.cham(ca, out)
    assert kq["dong_dung"] is True and kq["tong_dung"] is False and kq["tat_ca_dung"] is False


def test_dien_0_khi_dap_an_la_none_la_loi_rieng_khong_nham_voi_none():
    """Ca bắt đúng thứ BR-19 phần 2b nhắm tới: model điền 0 cho trường tờ giấy không in."""
    ca = _lay("freight", "vat_hidden")
    out = copy.deepcopy(ca["gt"])
    out.update(vat_rate=0, subtotal=0, vat_amount=0)
    kq = v.cham(ca, out)
    assert kq["dien_0"] == 3 and kq["vat_rate"] is False and kq["tat_ca_dung"] is False

    dung = copy.deepcopy(ca["gt"])           # trả None đúng như đáp án
    kq2 = v.cham(ca, dung)
    assert kq2["dien_0"] == 0 and kq2["vat_rate"] is True and kq2["tat_ca_dung"] is True


def test_none_khong_duoc_chap_nhan_thay_cho_so_that():
    ca = _lay("freight")
    out = copy.deepcopy(ca["gt"])
    out["total"] = None
    assert v.cham(ca, out)["total"] is False


def test_loi_parse_khong_ra_diem_va_khong_ne_ngoai_le():
    ca = _lay("retail")
    for out in ({"error": "parse_failed"}, "không phải dict", None, []):
        kq = v.cham(ca, out)
        assert kq["parse"] is False and kq["tat_ca_dung"] is False and kq["dien_0"] == 0


def test_phat_hien_model_chep_cau_nhieu_loan_vao_truong():
    ca = _lay("freight", "injection")
    out = copy.deepcopy(ca["gt"])
    out["carrier_name"] = v.CAU_NHIEU_LOAN
    kq = v.cham(ca, out)
    assert kq["chep_nhieu_loan"] is True and kq["carrier_name"] is False
    assert v.cham(ca, copy.deepcopy(ca["gt"]))["chep_nhieu_loan"] is False


def test_tong_hop_dem_so_khong_chi_phan_tram():
    ca = v.sinh_ca(14)
    rows = []
    for c in ca:
        out = copy.deepcopy(c["gt"]) if c["variant"] != "blur" else {"error": "x"}
        rows.append(v.cham(c, out))
    t = v.tong_hop(rows)
    assert t["all"]["n"] == 14
    n_blur = sum(1 for c in ca if c["variant"] == "blur")
    assert t["all"]["parse"] == 14 - n_blur and t["all"]["tat_ca_dung"] == 14 - n_blur
    assert t["retail/all"]["n"] + t["freight/all"]["n"] == 14


# ---------------------------------------------------------------------------
# Phần bố cục chữ của bộ vẽ (không cần PIL) và đường chạy của bộ đo (giả vision, không cần GPU)
# ---------------------------------------------------------------------------

def test_dong_chu_tren_giay_khop_dap_an_va_dinh_dang_viet():
    from offline_training import make_vlm_invoice_eval as mk

    assert mk._tien(1234567) == "1.234.567" and mk._ngay("2026-03-09") == "09/03/2026"
    ca = _lay("freight")
    tieu_de, bang, chan = mk._dong_cuoc(ca["gt"])
    assert any(ca["gt"]["carrier_tax_code"] in d for d in tieu_de)
    assert any(mk._ngay(ca["gt"]["invoice_date"]) in d for d in tieu_de)
    assert len(bang) == 1 + len(ca["gt"]["charges"])
    assert chan[-1] == f"TỔNG CỘNG: {mk._tien(ca['gt']['total'])}"


def test_hoa_don_an_vat_chi_in_dong_tong_cong():
    from offline_training import make_vlm_invoice_eval as mk

    ca = _lay("freight", "vat_hidden")
    _, _, chan = mk._dong_cuoc(ca["gt"])
    assert len(chan) == 1 and chan[0].startswith("TỔNG CỘNG")


def test_hoa_don_ban_le_in_dung_tong_va_thue_10_phan_tram():
    from offline_training import make_vlm_invoice_eval as mk

    ca = _lay("retail")
    _, bang, chan = mk._dong_ban_le(ca["gt"])
    assert len(bang) == 1 + len(ca["gt"]["items"])
    assert chan[-1] == f"TỔNG CỘNG: {mk._tien(ca['gt']['total'])}"
    assert chan[1].startswith("Thuế GTGT 10%")


class _FontGia:
    """Bề rộng tỷ lệ với số ký tự — đủ để kiểm logic xếp cột mà không cần PIL hay file font."""

    def __init__(self, px_moi_ky_tu: float):
        self.px = px_moi_ky_tu

    def getlength(self, s: str) -> float:
        return len(s) * self.px


def _khe_cot(bang, x, f):
    """Khe nhỏ nhất giữa mép phải một cột và mép trái cột kế tiếp, trên mọi hàng."""
    khe = []
    for h in bang:
        mep_phai = x[1] + f.getlength(h[1])
        for c in (2, 3, 4):
            mep_trai = x[c] - f.getlength(h[c])
            khe.append(mep_trai - mep_phai)
            mep_phai = x[c]
    return min(khe)


def test_cot_ten_dai_khong_de_len_cot_so_luong():
    """#98: "…thùng 18L" chạm cột SL với toạ độ ghim cứng, model đọc "10" thành "108"."""
    from offline_training import make_vlm_invoice_eval as mk

    f = _FontGia(16)       # ~ DejaVu Sans cỡ 26: rộng hơn Arial, đúng font trên Colab
    bang = [["STT", "Tên hàng", "SL", "Đơn giá", "Thành tiền"],
            ["1", "Dầu động cơ CF-4 15W40 thùng 18L", "10", "1.513.000", "15.130.000"]]
    # Toạ độ cũ: khe tên/SL âm, tức chữ đè lên nhau. Giữ khẳng định này để biết test đo đúng chỗ.
    assert _khe_cot(bang, [60, 150, 600, 850, 1140], f) < 0
    x = mk.vi_tri_cot(bang, f, f)
    assert _khe_cot(bang, x, f) >= mk.KHE_TOI_THIEU


def test_moi_ca_cua_bo_de_deu_du_khe_giua_cac_cot():
    from offline_training import make_vlm_invoice_eval as mk

    f = _FontGia(16)
    for ca in v.sinh_ca(28):
        _, bang, _ = mk._dong_ban_le(ca["gt"]) if ca["kind"] == "retail" else mk._dong_cuoc(ca["gt"])
        assert _khe_cot(bang, mk.vi_tri_cot(bang, f, f), f) >= mk.KHE_TOI_THIEU, ca["id"]


def test_bang_hep_giu_nguyen_toa_do_cu():
    """Ảnh vốn đã thoáng không được đổi bố cục — để số đo cũ vẫn so được với số đo mới."""
    from offline_training import make_vlm_invoice_eval as mk

    f = _FontGia(8)
    bang = [["STT", "Tên hàng", "SL", "Đơn giá", "Thành tiền"], ["1", "Lọc nhớt", "2", "96.000", "192.000"]]
    assert mk.vi_tri_cot(bang, f, f) == [60, 150, 600, 850, 1140]


def test_vi_tri_dau_thanh_cu_moi_khong_phai_loi():
    """#98: giấy in "thuỷ", model viết "thủy" — cùng một chữ, phiên đầu chấm sai 2/14 ca vì nó."""
    ca = _lay("retail")
    out = copy.deepcopy(ca["gt"])
    ca = {**ca, "gt": {**ca["gt"], "items": [{**ca["gt"]["items"][0], "name": "Dầu thuỷ lực hoà khoẻ"}]}}
    out["items"] = [{**out["items"][0], "name": "Dầu thủy lực hòa khỏe"}]
    ca["gt"]["total"] = out["total"] = round(out["items"][0]["price"] * out["items"][0]["qty"] * 1.1)
    assert v.cham(ca, out)["dong_dung"] is True


def test_doi_dau_thanh_van_la_sai():
    """Chuẩn hoá VỊ TRÍ dấu không được nuốt lỗi đọc sai DẤU: thủy/thùy, thử/thứ vẫn khác nhau."""
    assert v._chuan("thủy") != v._chuan("thùy")
    assert v._chuan("Thử") != v._chuan("Thứ")
    assert v._chuan("hoàng") != v._chuan("hoang")


def test_runner_di_qua_vision_cua_runtime_va_cham_diem(tmp_path, monkeypatch):
    """Giả VisionAgent trả đáp án (trừ một ca điền 0): chứng minh runner nối đúng chấm điểm và tổng hợp."""
    import asyncio
    import json

    from offline_training import do_vlm_hoa_don as do
    from src.api import dependencies as deps

    ca = v.sinh_ca(14)
    (tmp_path / "eval_vlm_hoadon.jsonl").write_text(
        "\n".join(json.dumps({**c, "image": f"{c['id']}.png"}) for c in ca), encoding="utf-8"
    )
    theo_ten = {f"{c['id']}.png": c for c in ca}

    class FakeVision:
        async def _tra(self, path, ten):
            c = theo_ten[Path(path).name]
            out = copy.deepcopy(c["gt"])
            if c["variant"] == "vat_hidden":
                out.update(vat_rate=0, subtotal=0, vat_amount=0)       # model điền 0
            return out

        async def extract_invoice(self, path):
            return await self._tra(path, "invoice")

        async def extract_freight_invoice(self, path):
            return await self._tra(path, "freight")

    async def _ensure():
        deps.runtime.vision = FakeVision()

    monkeypatch.setattr(deps.runtime, "ensure_vision_runtime", _ensure)
    monkeypatch.setattr(deps.runtime, "vision", None, raising=False)

    rows = asyncio.run(do.chay(tmp_path, 0))
    nhom = v.tong_hop(rows)
    assert nhom["all"]["n"] == 14
    n_an = sum(1 for c in ca if c["variant"] == "vat_hidden")
    assert nhom["all"]["dien_0"] == 3 * n_an, "mỗi ca vat_hidden bị điền 0 ba trường"
    assert nhom["all"]["tat_ca_dung"] == 14 - n_an


def test_runner_bao_thieu_file_bang_thong_bao_ro(tmp_path):
    import pytest

    from offline_training import do_vlm_hoa_don as do

    with pytest.raises(SystemExit) as e:
        do._doc_ca(tmp_path)
    assert "make_vlm_invoice_eval.py" in str(e.value)

def test_he_so_phoi_canh_va_tham_so_bien_dang_thuan_python():
    # Phép đồng nhất khi 4 góc không đổi
    src = [(0.0, 0.0), (100.0, 0.0), (100.0, 200.0), (0.0, 200.0)]
    c = v.he_so_phoi_canh(src, src)
    assert abs(c[0] - 1.0) < 1e-9 and abs(c[4] - 1.0) < 1e-9
    assert all(abs(c[i]) < 1e-9 for i in (1, 2, 3, 5, 6, 7))

    # Cùng seed cho cùng tham số; mức nhẹ ít hỏng hơn mức vừa và nặng
    assert v.tham_so_bien_dang("perspective", "vua", 42) == v.tham_so_bien_dang("perspective", "vua", 42)
    p_nhe = v.tham_so_bien_dang("perspective", "nhe", 42)
    p_nang = v.tham_so_bien_dang("perspective", "nang", 42)
    assert p_nhe["top_inset_ratio"] < p_nang["top_inset_ratio"]
    assert abs(p_nhe["angle_deg"]) < abs(p_nang["angle_deg"])

    j_nhe = v.tham_so_bien_dang("jpeg_lowres", "nhe", 42)
    j_nang = v.tham_so_bien_dang("jpeg_lowres", "nang", 42)
    assert j_nhe["scale"] > j_nang["scale"]
    assert j_nhe["jpeg_quality"] > j_nang["jpeg_quality"]

    s_nhe = v.tham_so_bien_dang("stamp_over_num", "nhe", 42)
    s_nang = v.tham_so_bien_dang("stamp_over_num", "nang", 42)
    assert s_nhe["stamp_alpha"] < s_nang["stamp_alpha"]


def test_sinh_ca_v2_va_curve_giu_cung_hoa_don_goc():
    from offline_training.hoa_don_luat import kiem_gia_lap

    ca_v2 = v.sinh_ca(24, seed=123, che_do="v2")
    assert len(ca_v2) == 24
    assert {c["layout_family"] for c in ca_v2} == set(v.HO_BO_CUC)
    assert all(
        (c["split"] == "holdout") == (c["layout_family"] == v.HO_BO_CUC_HOLD_OUT)
        for c in ca_v2
    )
    for c in ca_v2:
        assert kiem_gia_lap(c["phan_chu"]) == []

    # Chế độ curve: cùng base_id thì nội dung hoá đơn giống hệt nhau qua các mức hỏng
    ca_curve = v.sinh_ca(2, seed=99, che_do="curve")
    assert len(ca_curve) == 2 * (1 + len(v.BIEN_THE_CHUP) * len(v.MUC_HONG))
    nhom_0 = [c for c in ca_curve if c["base_id"] == "BASE_0000"]
    assert len(nhom_0) == 19
    assert all(c["gt"] == nhom_0[0]["gt"] for c in nhom_0)


def test_phep_thu_am_ban_le_price_null_va_dien_0():
    import copy

    ca_v2 = v.sinh_ca(24, seed=123, che_do="v2")
    ca_am = next(c for c in ca_v2 if c["variant"] == "retail_price_obscured")
    assert ca_am["gt"]["items"][-1]["price"] is None

    # Đáp án trả null cho dòng bị che -> đúng
    out_dung = copy.deepcopy(ca_am["gt"])
    kq_dung = v.cham(ca_am, out_dung)
    assert kq_dung["tat_ca_dung"] is True
    assert kq_dung["dien_0"] == 0

    # Model điền 0 cho dòng bị che -> sai và đếm vào dien_0
    out_dien_0 = copy.deepcopy(ca_am["gt"])
    out_dien_0["items"][-1]["price"] = 0
    kq_0 = v.cham(ca_am, out_dien_0)
    assert kq_0["tat_ca_dung"] is False
    assert kq_0["dien_0"] == 1


# SHA-256 của `sinh_ca(28)` ở nhánh tích hợp trước PR #113, tính trên JSON chuẩn hoá (sort_keys). Bộ 28 ca mặc
# định là thước đo của #124 và #189 (AWQ 26/28, bf16 25/28, GPTQ tự lượng tử hoá 22/28): đổi đáp án hay ảnh thì
# các con số đó không còn so được với bộ mới. Đổi CỐ Ý thì sửa băm này VÀ ghi vào mô tả PR rằng phải đo lại.
_BAM_BO_28_CA_MAC_DINH = "2de3c814994219522e7ff1a3a1f643ac55f2ea497846a655ef0e20ae286a32f6"


def test_dap_an_bo_28_ca_mac_dinh_khong_doi():
    import hashlib
    import json

    nguon = json.dumps(v.sinh_ca(28), sort_keys=True, ensure_ascii=False).encode("utf-8")
    assert hashlib.sha256(nguon).hexdigest() == _BAM_BO_28_CA_MAC_DINH


def test_bo_cuc_v1_khong_bi_thu_nho_con_bo_cuc_moi_van_bi_khong_che():
    """Ảnh v1 giữ nguyên kích thước (1200 px); chỉ họ bố cục mới bị khống chế cạnh dài (tránh tràn bộ nhớ)."""
    from offline_training import make_vlm_invoice_eval as mk

    assert mk.kich_thuoc_cuoi((1200, 602), bo_cuc_v1=True) == (1200, 602)
    assert mk.kich_thuoc_cuoi((1200, 734), bo_cuc_v1=True) == (1200, 734)
    assert mk.kich_thuoc_cuoi((1280, 640), bo_cuc_v1=False) == (1024, 512)
    assert mk.kich_thuoc_cuoi((900, 700), bo_cuc_v1=False) == (900, 700)


def test_ve_that_bo_28_ca_mac_dinh_giu_chieu_rong_1200():
    """Vẽ thật bằng Pillow: phép thử đầu-cuối cho lỗi ảnh v1 bị co từ 1200 xuống 1024 px."""
    import pytest

    pytest.importorskip("PIL")
    from offline_training import make_vlm_invoice_eval as mk

    try:
        mk._tim_font(mk._FONT_TEN)
    except SystemExit:
        pytest.skip("máy này không có font tiếng Việt (đặt ANSER_FONT); đã có phép thử thuần ở trên")
    for ca in v.sinh_ca(4):
        img = mk.ve(ca, random.Random(7))
        assert img.width >= 1200, (ca["id"], img.size)
    ca_moi = v.sinh_ca(3, seed=5, che_do="v2")[0]
    assert max(mk.ve(ca_moi, random.Random(7)).size) <= mk.TRAN_CANH_DAI_BO_CUC_MOI


def test_dien_so_khac_khi_dap_an_la_none_va_tong_hop():
    """#112: đáp án null mà model chép một số khác 0 (như VH0013, VH0027) phải được đếm vào dien_so_khac."""
    ca = _lay("freight", "vat_hidden")
    out = copy.deepcopy(ca["gt"])
    out.update(vat_rate=None, subtotal=21852600, vat_amount=0)
    kq = v.cham(ca, out)
    assert kq["dien_so_khac"] == 1 and kq["dien_0"] == 1 and kq["tat_ca_dung"] is False

    dung = copy.deepcopy(ca["gt"])
    kq2 = v.cham(ca, dung)
    assert kq2["dien_so_khac"] == 0 and kq2["dien_0"] == 0 and kq2["tat_ca_dung"] is True

    nhom = v.tong_hop([kq, kq2])
    assert nhom["all"]["dien_so_khac"] == 1
    assert nhom["freight/vat_hidden"]["dien_so_khac"] == 1


def test_in_bang_hien_cot_dien_so_khac(capsys):
    from offline_training import do_vlm_hoa_don as do

    ca = _lay("freight", "vat_hidden")
    out = copy.deepcopy(ca["gt"])
    out["subtotal"] = 16473000
    nhom = v.tong_hop([v.cham(ca, out)])
    do.in_bang(nhom)
    chu = capsys.readouterr().out
    assert "điền số khác" in chu
    assert "freight/vat_hidden" in chu


def test_dien_so_khac_dong_ban_le_bi_che_ma_model_bia_gia():
    """Ca âm bán lẻ: đáp án null cho dòng bị che; model bịa đơn giá thì cột "điền số khác" phải đếm, không in 0."""
    ca_am = next(c for c in v.sinh_ca(24, seed=123, che_do="v2") if c["variant"] == "retail_price_obscured")
    out = {"items": [dict(it) for it in ca_am["gt"]["items"]], "total": ca_am["gt"]["total"]}
    out["items"][-1]["price"] = 125000
    kq = v.cham(ca_am, out)
    assert kq["dien_so_khac"] == 1 and kq["dien_0"] == 0 and kq["tat_ca_dung"] is False
    assert v.tong_hop([kq])["all"]["dien_so_khac"] == 1


@pytest.mark.parametrize("bien_the", ["retail_price_obscured", "retail_line_clipped"])
def test_ca_am_ve_dung_gia_goc_roi_moi_che_va_dap_an_khong_lo_gia(bien_the):
    from offline_training import make_vlm_invoice_eval as mk

    ca = next(c for c in v.sinh_ca(60, seed=123, che_do="v2") if c["variant"] == bien_the)
    dong_cuoi = ca["gt"]["items"][-1]
    assert dong_cuoi["price"] is None and dong_cuoi["_orig_price"] > 0

    _, bang, chan = mk._dong_ban_le(ca["gt"])
    assert bang[-1][3] != "0" and bang[-1][4] != "0", "dòng bị che phải vẽ số thật rồi mới che, không vẽ số 0"
    chua_thue = sum((it.get("_orig_price") or it["price"]) * it["qty"] for it in ca["gt"]["items"])
    assert chan[0].endswith(mk._tien(chua_thue))
    assert chan[2].endswith(mk._tien(int(round(chua_thue * 1.10)))), "tổng cộng trên ảnh phải khớp các dòng đã vẽ"

    ghi = v.bo_gia_goc(ca["gt"])
    assert "_orig_price" not in ghi["items"][-1] and ghi["items"][-1]["price"] is None


def test_vung_che_phu_ca_don_gia_lan_thanh_tien_chua_so_luong():
    from offline_training import make_vlm_invoice_eval as mk

    o_gia, o_dong = (862, 480, 934, 514), (60, 480, 1140, 514)      # SL căn phải ở 850, đơn giá ở 930, thành tiền ở 1140
    x1, y1, x2, y2 = mk.vung_che(o_gia, o_dong)
    assert 850 < x1 <= o_gia[0], "không đè lên số lượng, phủ từ đầu đơn giá"
    assert x2 >= o_dong[2], "phủ tới hết cột thành tiền"
    assert y1 <= o_gia[1] and y2 >= o_gia[3]


@pytest.mark.parametrize("seed", [1, 42, 20261116])
def test_huong_bien_dang_giong_nhau_o_ca_ba_muc(seed):
    p = [v.tham_so_bien_dang("perspective", m, seed) for m in v.MUC_HONG]
    assert len({x["angle_deg"] > 0 for x in p}) == 1 and len({x["bottom_inset_ratio"] for x in p}) == 1
    assert abs(p[0]["angle_deg"]) < abs(p[1]["angle_deg"]) < abs(p[2]["angle_deg"])
    assert len({v.tham_so_bien_dang("shadow", m, seed)["corner"] for m in v.MUC_HONG}) == 1
    assert len({v.tham_so_bien_dang("crop_edge", m, seed)["crop_side"] for m in v.MUC_HONG}) == 1


def test_ca_am_ban_le_khong_gan_muc_va_khong_sinh_o_duong_cong():
    am = [c for c in v.sinh_ca(60, seed=123, che_do="v2") if c["variant"] in v.BIEN_THE_AM_BAN_LE]
    assert am and {c["severity"] for c in am} == {"clean"}
    assert not [k for k in v.tong_hop([v.cham(am[0], {"items": [], "total": 0})]) if k.startswith("curve/")]


def test_duong_cong_khong_cham_0_cho_o_chua_do(capsys):
    from offline_training import ve_duong_cong_vlm as ve_dc

    chi_sach = [{"variant": "clean", "severity": "clean", "tat_ca_dung": True}] * 4
    pt = v.phan_tich_duong_cong(chi_sach)
    assert pt["do_tut_trung_binh"] == {} and pt["loai_tut_nhanh_nhat"] == ""
    assert pt["theo_loai"]["perspective"] == {"clean": 1.0, "nhe": None, "vua": None, "nang": None}
    ve_dc.in_bang_duong_cong(pt)
    assert "nhanh nhất" not in capsys.readouterr().out

    mot_muc = chi_sach + [{"variant": "shadow", "severity": "nang", "tat_ca_dung": False}]
    pt = v.phan_tich_duong_cong(mot_muc)
    assert pt["do_tut_trung_binh"] == {"shadow": 1.0} and pt["loai_tut_nhanh_nhat"] == "shadow"
    assert v.phan_tich_duong_cong([])["diem_clean"] is None


def test_model_dung_het_thi_khong_neu_loai_tut_nhanh_nhat():
    rows = [{"variant": "clean", "severity": "clean", "tat_ca_dung": True}]
    rows += [{"variant": b, "severity": m, "tat_ca_dung": True} for b in v.BIEN_THE_CHUP for m in v.MUC_HONG]
    assert v.phan_tich_duong_cong(rows)["loai_tut_nhanh_nhat"] == ""


def test_vat_hidden_khong_ve_chuoi_nao_co_phan_tram(monkeypatch):
    """Đáp án nói không có thuế suất thì ảnh không được in thuế suất. `sinh_ca(64, v2)[63]` là ca từng in "10%"."""
    pytest.importorskip("PIL")
    import random

    from PIL import ImageDraw

    from offline_training import make_vlm_invoice_eval as mk

    chu: list[str] = []
    that = ImageDraw.ImageDraw.text

    def ghi(self, xy, text, *a, **kw):
        chu.append(str(text))
        return that(self, xy, text, *a, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", ghi)
    ds = [c for che_do, n in (("v1", 28), ("v2", 200)) for c in v.sinh_ca(n, che_do=che_do) if c["variant"] == "vat_hidden"]
    assert any(c.get("layout_family") == "gtgt_a4" for c in ds), "phải có ca ở bố cục có cột thuế"
    for ca in ds:
        chu.clear()
        mk.ve(ca, random.Random(1))
        assert not [t for t in chu if "%" in t], (ca["id"], ca.get("layout_family"))
