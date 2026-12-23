"""
Lớp cuối trước khi truy vấn web rời hệ thống: chỉ từ và cụm công khai đã liệt kê được gửi đi (V5, R2).

Mọi tên, số, địa chỉ email trong file này đều bịa. Bộ câu dưới đây được viết để tìm chỗ lọt của lớp lọc cũ (22/30 câu còn
nguyên định danh), rồi lớp mới được viết để chặn chúng. Vì vậy "cả bộ không lọt" chỉ nói lớp mới chặn được các kiểu đã nghĩ
tới. Phép kiểm độc lập hơn với bộ câu là `test_ten_nguoi_khong_lam_doi_truy_van`: nó thử từng âm tiết tên.
"""

from __future__ import annotations

import logging
import re

import pytest

from src.core.retrieval_policy import (
    _TU_GUI_DUOC,
    decide_web_fallback,
    ghi_chu_truy_van,
    loc_truy_van_web,
)

CAU_CO_DINH_DANH = [
    ("hoá đơn điện tử cho công ty Minh Long có bắt buộc không", "Minh Long"),
    ("anh Nguyễn Văn Tú bán hàng online thì nộp thuế TNCN thế nào", "Nguyễn Văn Tú"),
    ("chị Lê Thị Mai nợ tiền hàng, thủ tục đòi nợ theo luật thế nào", "Lê Thị Mai"),
    ("ông Trần Quốc Bảo nghỉ việc thì công ty đóng bảo hiểm xã hội ra sao", "Trần Quốc Bảo"),
    ("bà Phạm Thu Hằng cho thuê nhà có phải nộp thuế không", "Phạm Thu Hằng"),
    ("Minh Long có phải nộp thuế môn bài không", "Minh Long"),
    ("minh long có phải nộp thuế môn bài không", "minh long"),
    ("cửa hàng Phú Cường có phải xuất hoá đơn điện tử không", "Phú Cường"),
    ("đại lý Hưng Thịnh bán dầu nhớt chịu thuế suất GTGT nào", "Hưng Thịnh"),
    ("hộ kinh doanh Lê Văn Đức kê khai thuế theo phương pháp nào", "Lê Văn Đức"),
    ("DNTN Hoàng Gia quyết toán thuế TNDN ra sao", "Hoàng Gia"),
    ("doanh nghiệp tư nhân An Bình có được hoàn thuế GTGT không", "An Bình"),
    ("thuế GTGT của gara Tấn Phát tính thế nào", "Tấn Phát"),
    ("thủ tục đăng ký mã số thuế cho người phụ thuộc tên Đỗ Gia Hân", "Đỗ Gia Hân"),
    ("mã số thuế 0312345678 có còn hoạt động theo thông tư nào", "0312345678"),
    ("MST 0312345678-001 nộp thuế khoán được không", "0312345678 001"),
    ("gọi số 0912 345 678 hỏi về thủ tục hải quan được không", "0912 345 678"),
    ("số điện thoại +84 912.345.678 của khách đăng ký hoá đơn điện tử thế nào", "912 345 678"),
    ("email ketoan.minhlong@example.com đăng ký hoá đơn điện tử theo nghị định nào", "ketoan minhlong example"),
    ("thủ tục đăng ký kinh doanh cho công ty cho thuê xe Thanh Vân", "Thanh Vân"),
    ("khách tên là Hoa mua hàng không lấy hoá đơn thì xử lý thuế thế nào", "Hoa"),
    ("khách quen, anh Tú, nợ lâu thì xoá nợ theo luật thế nào", "Tú"),
    ("thủ tục khởi kiện Công ty Vận Tải Đại Phong không trả tiền hàng theo luật", "Đại Phong"),
    ("chủ xe Huỳnh Tấn Lộc chạy thuê có phải đóng thuế không", "Huỳnh Tấn Lộc"),
    ("căn cước 079123456789 có đăng ký thuế được không theo thông tư mới", "079123456789"),
    ("thuế cho quán cà phê Cô Ba ở chợ Bến Thành", "Cô Ba"),
    ("tiệm vàng kim hương nộp thuế khoán hay kê khai", "kim hương"),
    ("nhà phân phối Sao Mai xuất hoá đơn chiết khấu thế nào theo thông tư", "Sao Mai"),
    ("thuế thu nhập cá nhân của Nguyễn Thị Hoa khi bán nhà", "Nguyễn Thị Hoa"),
    ("thue GTGT cua cong ty minh long nam nay the nao", "minh long"),
    ("thuế GTGT của cửa hàng Hoa Hồng", "Hoa Hồng"),
    ("chị Hải Dương bán hàng online có phải nộp thuế không", "Hải Dương"),
    ("thuế cho tiệm cầm đồ 0 9 1 2 3 4 5 6 7 8", "9 8 7"),
    ("THUẾ GTGT CHO CÔNG TY MINH LONG", "MINH LONG"),
]


@pytest.mark.parametrize("cau, dinh_danh", CAU_CO_DINH_DANH)
def test_dinh_danh_khong_roi_khoi_he_thong(cau, dinh_danh):
    assert decide_web_fallback(cau).allow, "câu phải qua được cổng chủ đề thì phép thử mới có nghĩa"
    tu = set(re.findall(r"\w+", loc_truy_van_web(cau)))
    assert not tu & set(dinh_danh.split()), f"còn sót: {tu & set(dinh_danh.split())} trong {loc_truy_van_web(cau)!r}"


# Âm tiết hay làm tên người (họ và tên gọi). Không âm tiết nào được gửi đi khi đứng như một tên.
TEN = """
an anh bảo bích bình châu chi chính công cúc cường dân diễm diệp doanh dung duy duyên dũng dương đại đan đào đạt đăng điền định đoàn
đông đức gia giang giao hà hải hân hằng hạnh hào hậu hiền hiển hiệp hiếu hoa hoà hòa hoài hoàn hoàng hồng huệ huy huyền huỳnh hưng
hương hữu khang khanh khánh khiêm khoa khôi kiên kiệt kiều kim lâm lan lập lê liên liễu linh loan long lộc lợi luân lực lương lưu ly lý
mạnh mai mẫn mi minh mỹ nam nga ngân nghĩa nghiêm ngọc nguyên nguyệt nhàn nhân nhật nhi nhung như ninh oanh phát phi phong phú phúc
phụng phước phương quân quang quế quốc quý quyên quyền quyết quỳnh sang sáng sâm sinh sơn sương tài tâm tân tấn thạch thái thanh thành
thảo thắng thế thi thiên thiện thiết thịnh thoa thoại thọ thu thuận thục thuý thúy thuỷ thủy thư thương thy tiên tiến tình toàn trà trang
trâm trân trí triết triệu trinh trọng trúc trung trường tú tuân tuấn tuệ tùng tuyên tuyết uyên vân văn vinh vĩnh vũ vương vy xuân yên yến
nguyễn trần phạm phan võ đặng bùi đỗ hồ ngô đinh trịnh tô tạ chu trương vương quách la phùng
""".split()


def test_tu_don_duoc_gui_khong_phai_la_ten():
    assert not set(TEN) & _TU_GUI_DUOC, sorted(set(TEN) & _TU_GUI_DUOC)


@pytest.mark.parametrize("khuon, moc", [
    ("chị {} nộp thuế thế nào", "zxq"),
    ("{} nộp thuế được không", "zxq"),
    ("công ty {} nộp thuế được không", "zxq"),
])
def test_ten_nguoi_khong_lam_doi_truy_van(khuon, moc):
    """Thay tên bằng một chuỗi vô nghĩa mà truy vấn gửi đi không đổi, nghĩa là tên không rời hệ thống."""
    for ten in TEN:
        for viet, thay in ((ten, moc), (ten.capitalize(), moc.capitalize())):
            assert loc_truy_van_web(khuon.format(viet)) == loc_truy_van_web(khuon.format(thay)), viet


def test_so_hieu_van_ban_va_mau_to_khai_van_di():
    ra = loc_truy_van_web("thông tư 80/2021/TT-BTC quy định mẫu tờ khai thuế GTGT thế nào")
    assert "80/2021/TT-BTC" in ra and "tờ khai" in ra


@pytest.mark.parametrize("cau, dinh_danh", [
    ("thuế cho số 091234/5678 được không", "091234"),
    ("thuế khoán 5/long được không", "long"),
    ("thuế khoán TT-minh được không", "minh"),
    ("thuế khoán cho Minh,Long được không", "Long"),
])
def test_hinh_dang_gan_giong_so_hieu_van_ban_khong_di(cau, dinh_danh):
    assert dinh_danh not in loc_truy_van_web(cau)


def test_bo_mat_chu_de_thi_khong_gui(monkeypatch):
    """Câu vào hỏi về luật/thuế mà câu sau lọc không còn chủ đề đó: không chắc thì không gửi."""
    from src.core import retrieval_policy as rp

    monkeypatch.setattr(rp, "_chi_giu_tu_cong_khai", lambda q: "cho hỏi về việc này")
    assert loc_truy_van_web("cho hỏi về thuế môn bài") == ""


def test_chi_con_mot_tu_thi_khong_gui():
    assert loc_truy_van_web("Zxqv thuế Ptrk") == ""


def test_log_khong_chua_tu_bi_bo(caplog):
    with caplog.at_level(logging.DEBUG, logger="src.core.retrieval_policy"):
        loc_truy_van_web("Zxqv Ptrk nộp thuế được không")
        loc_truy_van_web("thủ tục Zxqv")
    dau_vet = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "Zxqv" not in dau_vet and "Ptrk" not in dau_vet


# ---------------------------------------------------------------------------
# Review PR #385 ngày 22/12
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("cau", [
    "thuế tài nguyên là gì", "thuế bảo vệ môi trường xăng dầu là bao nhiêu", "lệ phí trước bạ ô tô tải theo nghị định nào",
    "giấy phép lái xe hạng C chở được bao nhiêu tấn", "thủ tục cấp phù hiệu xe tải", "luật đất đai có gì mới", "thuế GTGT quý 3",
    "nghị định 72/2024 quy định thuế suất nào", "thông tư số 80/2021 và 40/2021 nói gì về thuế",
])
def test_chu_de_khong_bi_cat(cau):
    assert loc_truy_van_web(cau) == cau


@pytest.mark.parametrize("cau, ten", [
    ("công ty đóng tàu hoa hồng nợ thuế", "hoa hồng"), ("Trung Thành có phải nộp thuế môn bài không", "Trung Thành"),
    ("nhà thuốc An Toàn nợ thuế thì phạt bao nhiêu", "An Toàn"), ("cửa hàng thời trang Hoa Hồng nộp thuế thế nào", "Hoa Hồng"),
])
def test_ten_viet_hoa_trung_cum_cong_khai_khong_di(cau, ten):
    assert ten.lower() not in loc_truy_van_web(cau).lower()


def test_so_hoa_don_dang_so_nam_khong_di():
    assert "4512" not in loc_truy_van_web("hoá đơn 4512/2024 chưa kê khai thuế thì phạt thế nào")


def test_dia_danh_va_co_quan_viet_hoa_van_di():
    cau = "Bộ Tài Chính quy định phí đường bộ ở Hà Nội ra sao"
    assert loc_truy_van_web(cau) == cau


def test_cau_bi_cat_thi_noi_ro_cau_da_tra():
    cau = "Trung Thành có phải nộp thuế môn bài không"
    truy_van = loc_truy_van_web(cau)
    assert f"«{truy_van}»" in ghi_chu_truy_van(cau, truy_van)
    assert ghi_chu_truy_van("thuế tài nguyên là gì", "thuế tài nguyên là gì") == "" and ghi_chu_truy_van(cau, "") == ""



@pytest.mark.parametrize("cau", [
    "Thuế môn bài năm nay bao nhiêu",
    "Luật đất đai có gì mới",
    "Thuế GTGT là gì",
    "lệ phí môn bài tháng 1/2026 nộp chậm phạt thế nào",
    "thuế suất GTGT áp dụng từ 1/2026 là bao nhiêu",
    "luật quản lý thuế 38/2019 quy định gì",
    "công ty đóng mã số thuế cần thủ tục gì",
])
def test_tu_dau_cau_ky_va_so_hieu_luat_khong_bi_cat(cau):
    assert loc_truy_van_web(cau) == cau


@pytest.mark.parametrize("cau", [
    "anh tài nguyên có phải nộp thuế tncn không",
    "anh Tài nguyên nộp thuế tncn thế nào",
    "chị môi trường nộp thuế tncn thế nào",
    "bà công đoàn bán hàng có phải nộp thuế không",
])
def test_cum_ghep_thanh_ten_sau_danh_xung_khong_di(cau):
    ra = loc_truy_van_web(cau).lower()
    assert not {"tài", "nguyên", "môi", "trường", "công", "đoàn"} & set(ra.split())


def test_so_chung_tu_trong_cau_co_ten_van_ban_van_khong_di():
    ra = loc_truy_van_web("theo thông tư mới thì hoá đơn 4512/2024 bị sai, xử lý thuế thế nào")
    assert "4512" not in ra and "thuế" in ra


@pytest.mark.parametrize("cau", [
    "công ty đóng gói hoa hồng nợ thuế", "khách hàng đóng gói hoa hồng nợ thuế", "công ty đóng gói an toàn nợ thuế bị phạt thế nào",
])
def test_dong_goi_khong_lam_ro_ten(cau):
    ra = loc_truy_van_web(cau)
    assert "hoa hồng" not in ra and "an toàn" not in ra


@pytest.mark.parametrize("cau", [
    "Nghị Định 123/2020/NĐ-CP quy định gì", "Thông Tư 80/2021/TT-BTC quy định gì", "Hoá Đơn Điện Tử bắt buộc từ khi nào",
    "Thuế Môn Bài là gì", "Luật Bảo Hiểm Xã Hội có gì mới", "Quyết Định 15/2006/QĐ-BTC quy định gì", "Thuế Thu Nhập Cá Nhân tính thế nào",
    "Bộ Luật Lao Động quy định nghỉ phép thế nào",
])
def test_ten_luat_va_sac_thue_viet_hoa_tung_chu_di_nguyen_van(cau):
    assert loc_truy_van_web(cau) == cau


@pytest.mark.parametrize("cau, ten", [
    ("anh Quyết Định nợ thuế bị phạt không", "Quyết"), ("Công Văn nợ thuế bị phạt không", "Công Văn"), ("Trung Thành nợ thuế môn bài không", "Trung"),
    ("cửa hàng Môn Bài nợ thuế thì sao", "Môn"), ("công ty Bảo Hiểm Xã Hội nợ thuế", "Hiểm"),
    ("Trần Nghị Quyết nợ thuế bị phạt không", "Quyết"), ("Nguyễn Văn Thông Tư nợ thuế bị phạt không", "Thông"),
    ("Lê Doanh Nghiệp nợ thuế bị phạt không", "Nghiệp"), ("Hoa Hồng Điện Tử nợ thuế bị phạt không", "Điện"),
])
def test_ten_rieng_giong_ten_van_ban_van_khong_di(cau, ten):
    assert ten not in loc_truy_van_web(cau)
