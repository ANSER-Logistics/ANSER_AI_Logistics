"""
tests/offline_training/test_sao_luu_redis.py — sao lưu Redis và diễn tập khôi phục (#204, A22).

Ba tầng:
1. Không cần Redis: chụp, xoay vòng, so sánh, đọc biến môi trường, dùng Redis giả ghi tệp RDB giả.
2. `REDIS_TEST_URL` (CI có dịch vụ redis:7): `bgsave_va_cho` trên Redis thật.
3. Docker: diễn tập đầu cuối, đúng tiêu chí của issue (số khoá khớp 100% trong 30 phút). Không có Docker thì BỎ QUA kèm lý do.

Mọi dữ liệu là hư cấu.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from offline_training import sao_luu_redis as sl

UTC = timezone.utc


class RedisGia:
    """Giống Redis 7 ở phần script dùng: BGSAVE ghi `tep_rdb` mới và tăng `rdb_saves`."""

    def __init__(self, tep_rdb: Path, so_khoa: int = 3, dang_luu_san: int = 0, trang_thai: str = "ok"):
        self.tep_rdb = tep_rdb
        self.so_khoa = so_khoa
        self.rdb_saves = 5
        self.dang_luu_con = dang_luu_san  # số lần INFO còn báo "đang lưu" trước khi lượt lưu có sẵn xong
        self.trang_thai = trang_thai
        self.bgsave_goi = 0

    def info(self, section: str) -> dict:
        assert section == "persistence"
        dang = 1 if self.dang_luu_con > 0 else 0
        if self.dang_luu_con > 0:
            self.dang_luu_con -= 1
        return {"rdb_saves": self.rdb_saves, "rdb_bgsave_in_progress": dang, "rdb_last_bgsave_status": self.trang_thai}

    def dbsize(self) -> int:
        return self.so_khoa

    def bgsave(self) -> bool:
        assert self.dang_luu_con == 0, "không được gọi BGSAVE khi lượt lưu khác còn chạy"
        self.bgsave_goi += 1
        self.tep_rdb.write_bytes(b"REDIS0011" + f"lan-{self.bgsave_goi}".encode())
        self.rdb_saves += 1
        return True


@pytest.fixture
def moi_truong(tmp_path):
    tep = tmp_path / "redis-data" / "dump.rdb"
    tep.parent.mkdir()
    tep.write_bytes(b"REDIS0011cu")
    return RedisGia(tep), tep, tmp_path / "sao-luu"


LUC = datetime(2026, 12, 3, 14, 0, 5, tzinfo=UTC)


# --- chụp ------------------------------------------------------------------------------------------------------------------


def test_chup_chep_ban_moi_sau_bgsave_kem_meta(moi_truong):
    r, tep, tm = moi_truong
    kq = sl.chup(r, tep, tm, luc=LUC)
    assert kq.tep == tm / "gio" / "redis-20261203T140005Z.rdb"
    assert kq.tep.read_bytes() == b"REDIS0011lan-1", "phải là bản do BGSAVE của lượt này ghi, không phải bản cũ"
    meta = json.loads(kq.tep.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["so_khoa_truoc_bgsave"] == 3 and meta["sha256"] == kq.sha256 and meta["so_byte"] == kq.so_byte
    assert kq.tep_ngay == tm / "ngay" / "redis-20261203.rdb"
    assert kq.tep_ngay.read_bytes() == kq.tep.read_bytes()


def test_chi_ban_dau_tien_cua_ngay_vao_thu_muc_ngay(moi_truong):
    r, tep, tm = moi_truong
    sl.chup(r, tep, tm, luc=LUC)
    kq2 = sl.chup(r, tep, tm, luc=LUC + timedelta(hours=1))
    assert kq2.tep_ngay is None
    assert (tm / "ngay" / "redis-20261203.rdb").read_bytes() == b"REDIS0011lan-1"


def test_co_luot_luu_dang_chay_thi_cho_no_xong_roi_moi_bgsave(tmp_path):
    tep = tmp_path / "dump.rdb"
    r = RedisGia(tep, dang_luu_san=3)
    sl.chup(r, tep, tmp_path / "sao-luu", luc=LUC)
    assert r.bgsave_goi == 1


def test_bgsave_hong_thi_khong_tao_ban_nao(moi_truong):
    r, tep, tm = moi_truong
    r.trang_thai = "err"
    with pytest.raises(RuntimeError, match="BGSAVE hỏng"):
        sl.chup(r, tep, tm, luc=LUC)
    assert not list((tm / "gio").glob("*.rdb")) if (tm / "gio").exists() else True


def test_redis_cu_khong_co_rdb_saves_thi_dung(moi_truong):
    r, tep, tm = moi_truong
    r.info = lambda section: {"rdb_bgsave_in_progress": 0}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="rdb_saves"):
        sl.chup(r, tep, tm, luc=LUC)


def test_tep_khong_phai_rdb_thi_dung_va_khong_de_lai_tep_tam(moi_truong):
    r, tep, tm = moi_truong
    r.bgsave = lambda: (tep.write_bytes(b"khong-phai-rdb"), setattr(r, "rdb_saves", r.rdb_saves + 1))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="không phải tệp RDB"):
        sl.chup(r, tep, tm, luc=LUC)
    assert list((tm / "gio").iterdir()) == []


def test_bgsave_khong_bao_gio_xong_thi_het_gio(moi_truong, monkeypatch):
    r, tep, tm = moi_truong
    r.bgsave = lambda: True  # type: ignore[method-assign]  # không tăng rdb_saves
    monkeypatch.setattr(sl.time, "sleep", lambda s: None)
    with pytest.raises(TimeoutError):
        sl.bgsave_va_cho(r, cho_toi_da_s=0.05)


# --- xoay vòng ------------------------------------------------------------------------------------------------------------


def test_xoay_vong_giu_dung_so_ban_va_khong_dung_tep_la(moi_truong):
    r, tep, tm = moi_truong
    (tm / "gio").mkdir(parents=True)
    tep_la = tm / "gio" / "ghi-chu-cua-nguoi-van-hanh.txt"
    tep_la.write_text("đừng xoá", encoding="utf-8")
    for i in range(30):
        sl.chup(r, tep, tm, luc=LUC + timedelta(hours=i), giu_gio=24, giu_ngay=7)
    ban_gio = sorted(p.name for p in (tm / "gio").glob("redis-*.rdb"))
    assert len(ban_gio) == 24
    assert ban_gio[0] == sl.ten_ban_gio(LUC + timedelta(hours=6)), "giữ 24 bản MỚI nhất"
    assert len(list((tm / "gio").glob("redis-*.json"))) == 24, "meta bị xoá cùng bản"
    assert tep_la.exists()
    assert sorted(p.name for p in (tm / "ngay").glob("*.rdb")) == ["redis-20261203.rdb", "redis-20261204.rdb"]


def test_xoay_vong_ban_ngay(moi_truong):
    r, tep, tm = moi_truong
    for i in range(10):
        sl.chup(r, tep, tm, luc=LUC + timedelta(days=i), giu_ngay=7)
    assert len(list((tm / "ngay").glob("*.rdb"))) == 7


def test_tep_can_xoa_ham_thuan():
    ten = [f"redis-202612{d:02d}T000000Z.rdb" for d in range(1, 6)] + ["redis-la.rdb", ".dang-chep-x.rdb"]
    assert sl.tep_can_xoa(ten, sl.MAU_TEN_GIO, 3) == ["redis-20261201T000000Z.rdb", "redis-20261202T000000Z.rdb"]
    assert sl.tep_can_xoa(ten, sl.MAU_TEN_GIO, 10) == []
    with pytest.raises(ValueError):
        sl.tep_can_xoa(ten, sl.MAU_TEN_GIO, 0)


def test_ten_ban_theo_utc_ke_ca_khi_dau_vao_co_mui_gio_khac():
    luc_vn = datetime(2026, 12, 4, 1, 30, tzinfo=timezone(timedelta(hours=7)))
    assert sl.ten_ban_gio(luc_vn) == "redis-20261203T183000Z.rdb"
    assert sl.ten_ban_ngay(luc_vn) == "redis-20261203.rdb"
    assert sl.MAU_TEN_GIO.match(sl.ten_ban_gio(luc_vn)) and sl.MAU_TEN_NGAY.match(sl.ten_ban_ngay(luc_vn))


@pytest.mark.parametrize(
    "gia_tri,ket_qua", [("", 24), ("  ", 24), ("48", 48)],
)
def test_doc_bien_giu(monkeypatch, gia_tri, ket_qua):
    monkeypatch.setenv("SAO_LUU_GIU_GIO", gia_tri)
    assert sl.doc_so_nguyen_duong("SAO_LUU_GIU_GIO", 24) == ket_qua


@pytest.mark.parametrize("gia_tri", ["0", "-1", "abc", "1.5"])
def test_bien_giu_hong_thi_dung_khong_dung_mac_dinh(monkeypatch, gia_tri):
    monkeypatch.setenv("SAO_LUU_GIU_GIO", gia_tri)
    with pytest.raises(SystemExit):
        sl.doc_so_nguyen_duong("SAO_LUU_GIU_GIO", 24)


def test_tuoi_ban_moi_nhat(moi_truong):
    r, tep, tm = moi_truong
    assert sl.tuoi_ban_moi_nhat(tm) is None, "chưa có bản nào thì healthcheck phải đỏ, không xanh giả"
    sl.chup(r, tep, tm, luc=LUC)
    sl.chup(r, tep, tm, luc=LUC + timedelta(hours=1))
    assert sl.tuoi_ban_moi_nhat(tm, LUC + timedelta(hours=1, minutes=30)) == 1800


def test_lenh_tuoi_ma_thoat(moi_truong, capsys):
    r, tep, tm = moi_truong
    assert sl.main(["tuoi", "--thu-muc", str(tm)]) == 1
    sl.chup(r, tep, tm)
    assert sl.main(["tuoi", "--thu-muc", str(tm)]) == 0
    assert sl.main(["tuoi", "--thu-muc", str(tm), "--toi-da-giay", "-1"]) == 1


def test_cho_toi_dau_gio_ke():
    assert sl._cho_toi_dau_gio_ke(datetime(2026, 12, 3, 14, 59, 30, tzinfo=UTC)) == 30
    assert sl._cho_toi_dau_gio_ke(datetime(2026, 12, 3, 14, 0, 0, tzinfo=UTC)) == 3600


# --- review #317: thử lại sớm, bản ngày nguyên tử, BGSAVE đụng lượt lưu tự động ------------------------------------------


def test_cho_sau_luot_thu_lai_som_gian_dan_roi_cho_dau_gio():
    dau_gio = datetime(2026, 12, 3, 14, 0, 0, tzinfo=UTC)  # còn 3600 giây tới đầu giờ sau
    assert sl.cho_sau_luot(0, dau_gio) == 3600, "xong thì chờ đầu giờ sau"
    assert [sl.cho_sau_luot(n, dau_gio) for n in range(1, 6)] == [30, 60, 120, 240, 480]
    assert sl.cho_sau_luot(6, dau_gio) == 3600, "hỏng quá 5 lần liền thì thôi gọi BGSAVE dồn dập"
    sat_gio = datetime(2026, 12, 3, 14, 59, 50, tzinfo=UTC)
    assert sl.cho_sau_luot(3, sat_gio) == 10, "không bao giờ ngủ quá đầu giờ sau"


def test_chay_mai_luot_dau_hong_thi_thu_lai_sau_30_giay_khong_ngu_toi_dau_gio(moi_truong, monkeypatch):
    """Review #317 mục 1: Redis chưa sẵn sàng lúc dựng máy thì lượt đầu hỏng; trước đây ngủ tới đầu giờ sau (healthcheck đỏ ~1 giờ)."""
    r, tep, tm = moi_truong
    bgsave_that = r.bgsave
    lan = {"n": 0}

    def bgsave_luc_dau_hong():
        lan["n"] += 1
        if lan["n"] == 1:
            raise ConnectionError("Error 111 connecting to redis:6379. Connection refused.")
        return bgsave_that()

    r.bgsave = bgsave_luc_dau_hong  # type: ignore[method-assign]
    # Đứng ở đầu giờ: chạy đúng 30 giây cuối giờ thì lượt chờ bị cắt ngắn và test đỏ oan.
    cho_that = sl.cho_sau_luot
    monkeypatch.setattr(sl, "cho_sau_luot", lambda n, _: cho_that(n, datetime(2026, 12, 3, 14, 0, tzinfo=UTC)))
    da_ngu: list[float] = []
    sl.chay_mai(r, tep, tm, 24, 7, ngu=da_ngu.append, so_vong=2)
    assert da_ngu[0] == 30
    assert da_ngu[1] > 30, "lượt hai xong thì quay về nhịp đầu giờ"
    assert sl.tuoi_ban_moi_nhat(tm) is not None, "có bản ngay sau lượt thử lại, healthcheck xanh"


def test_ban_ngay_bi_ngat_giua_chung_thi_khong_de_lai_tep_hong_va_luot_sau_lam_lai(moi_truong, monkeypatch):
    """Review #317 mục 2: chép vào ngay/ ghi thẳng tên đích; ngắt giữa chừng để lại .rdb cụt và cả ngày bị bỏ qua."""
    r, tep, tm = moi_truong
    chep_that = sl.shutil.copyfile

    def chep_cut_khi_vao_ngay(nguon, dich):
        if Path(dich).parent.name == "ngay":
            Path(dich).write_bytes(b"REDIS00")  # ghi dở rồi chết
            raise OSError("container bị dừng giữa lúc chép")
        return chep_that(nguon, dich)

    monkeypatch.setattr(sl.shutil, "copyfile", chep_cut_khi_vao_ngay)
    with pytest.raises(OSError):
        sl.chup(r, tep, tm, luc=LUC)
    assert list((tm / "ngay").glob("*.rdb")) == [], "không được có .rdb ngày nào, kể cả tệp tạm"
    assert [p for p in (tm / "ngay").iterdir() if p.name.startswith(".dang-chep-")] == []

    monkeypatch.setattr(sl.shutil, "copyfile", chep_that)
    kq = sl.chup(r, tep, tm, luc=LUC + timedelta(hours=1))
    assert kq.tep_ngay == tm / "ngay" / "redis-20261203.rdb", "lượt giờ sau phải làm lại bản ngày"
    assert kq.tep_ngay.read_bytes() == kq.tep.read_bytes()
    meta = json.loads(kq.tep_ngay.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["sha256"] == kq.sha256


def test_bgsave_dung_luot_luu_tu_dong_thi_cho_roi_goi_lai_mot_lan(moi_truong):
    """Góp ý review #317: `--save 60 1` mở lượt lưu ngay trước BGSAVE của mình -> "already in progress"."""
    r, tep, tm = moi_truong
    bgsave_that = r.bgsave
    lan = {"n": 0}

    def bgsave_dung_lich(*_a):
        lan["n"] += 1
        if lan["n"] == 1:
            r.rdb_saves += 1  # lượt tự động của Redis
            r.dang_luu_con = 2
            raise Exception("ERR Background save already in progress")
        return bgsave_that()

    r.bgsave = bgsave_dung_lich  # type: ignore[method-assign]
    kq = sl.chup(r, tep, tm, luc=LUC)
    assert lan["n"] == 2
    assert kq.tep.read_bytes() == b"REDIS0011lan-1", "bản chép là của BGSAVE do mình gọi"


def test_bgsave_dung_lich_hai_lan_lien_hay_loi_khac_thi_nem(moi_truong):
    r, tep, tm = moi_truong
    r.bgsave = lambda: (_ for _ in ()).throw(Exception("ERR Background save already in progress"))  # type: ignore[method-assign]
    with pytest.raises(Exception, match="already in progress"):
        sl.chup(r, tep, tm, luc=LUC)
    r.bgsave = lambda: (_ for _ in ()).throw(Exception("MISCONF Errors writing to disk"))  # type: ignore[method-assign]
    with pytest.raises(Exception, match="MISCONF"):
        sl.chup(r, tep, tm, luc=LUC)


def _khoi_service(ten: str) -> str:
    text = (Path(__file__).resolve().parents[2] / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    m = re.search(rf"^  {re.escape(ten)}:\n(.*?)(?=^  [a-z][\w-]*:\n|^\S)", text, re.M | re.S)
    assert m, f"không thấy service {ten} trong compose"
    return m.group(1)


def test_compose_sao_luu_cho_redis_khoe_roi_moi_chay():
    """Review #317 mục 1, phía compose: `service_started` không đợi Redis nghe được; phải là `service_healthy` và Redis có healthcheck."""
    redis = _khoi_service("redis")
    assert "healthcheck:" in redis and "PONG" in redis, "Redis cần healthcheck so đúng PONG (LOADING không tính là khoẻ)"
    sao_luu = _khoi_service("sao-luu-redis")
    assert re.search(r"redis:\n\s+condition: service_healthy", sao_luu)


# --- so sánh ------------------------------------------------------------------------------------------------------------


class KhoGia:
    def __init__(self, du_lieu: dict[bytes, tuple[bytes, int]]):
        self.du_lieu = du_lieu  # khoá -> (bản DUMP, pttl)

    def scan_iter(self, count: int = 10):
        return iter(list(self.du_lieu))

    def dump(self, k):
        return self.du_lieu[k][0]

    def pttl(self, k):
        return self.du_lieu[k][1]


def test_so_sanh_khop_het_du_ttl_troi():
    nguon = KhoGia({b"a": (b"1", 86_400_000), b"b": (b"2", -1)})
    dich = KhoGia({b"a": (b"1", 86_399_120), b"b": (b"2", -1)})
    kq = sl.so_sanh(nguon, dich)
    assert kq["khop_pct"] == 100.0 and kq["thieu"] == kq["thua"] == kq["lech_noi_dung"] == 0


def test_so_sanh_bat_thieu_thua_lech_va_mat_han_song():
    nguon = KhoGia({b"a": (b"1", -1), b"b": (b"2", -1), b"c": (b"3", 5000), b"d": (b"4", -1)})
    dich = KhoGia({b"a": (b"1", -1), b"b": (b"KHAC", -1), b"c": (b"3", -1), b"x": (b"9", -1)})
    kq = sl.so_sanh(nguon, dich)
    assert (kq["thieu"], kq["thua"], kq["lech_noi_dung"]) == (1, 1, 2)
    assert kq["khop_pct"] == 25.0


def test_so_sanh_hai_kho_rong():
    assert sl.so_sanh(KhoGia({}), KhoGia({}))["khop_pct"] == 100.0


def test_so_sanh_nguon_rong_dich_co_khoa_la_khong_khop():
    kq = sl.so_sanh(KhoGia({}), KhoGia({b"x": (b"1", -1)}))
    assert kq["thua"] == 1 and kq["khop_pct"] != 100.0


# --- Redis thật (CI) ----------------------------------------------------------------------------------------------------

URL = os.getenv("REDIS_TEST_URL", "").strip()


@pytest.mark.skipif(not URL, reason="cần Redis thật: đặt REDIS_TEST_URL (CI có sẵn dịch vụ redis:7)")
def test_bgsave_va_cho_tren_redis_that():
    redis = pytest.importorskip("redis")
    r = redis.Redis.from_url(URL)
    truoc = int(r.info("persistence")["rdb_saves"])
    so_khoa = sl.bgsave_va_cho(r, cho_toi_da_s=60)
    assert so_khoa >= 0
    assert int(r.info("persistence")["rdb_saves"]) > truoc


# --- Docker: diễn tập đầu cuối ------------------------------------------------------------------------------------------


@pytest.mark.skipif(not sl.docker_san_sang(), reason="cần Docker đang chạy (CI ubuntu có sẵn) để dựng Redis tạm")
def test_dien_tap_khoi_phuc_khop_100_phan_tram_trong_30_phut(tmp_path):
    kq = sl.dien_tap(tmp_path, so_tac_vu=500)
    assert kq["so_khoa_nguon"] == 500 + 50 + 2
    assert kq["so_khoa_khoi_phuc"] == kq["so_khoa_nguon"]
    assert kq["khop_pct"] == 100.0 and kq["thua"] == 0 and kq["lech_noi_dung"] == 0
    assert kq["giay"] <= sl.TRAN_DIEN_TAP_S
    assert kq["dat"] is True


@pytest.mark.skipif(not sl.docker_san_sang(), reason="cần Docker đang chạy để dựng Redis tạm")
def test_kiem_ban_dem_khoa_va_bat_tep_bi_sua(tmp_path):
    kq = sl.dien_tap(tmp_path / "dt", so_tac_vu=100)
    ban = next((tmp_path / "dt" / "sao-luu" / "gio").glob("redis-*.rdb"))
    ket = sl.kiem_ban(ban, tmp_path / "kiem")
    assert ket["so_khoa_khoi_phuc"] == kq["so_khoa_nguon"] == ket["so_khoa_truoc_bgsave"]
    du_lieu = bytearray(ban.read_bytes())
    du_lieu[-1] ^= 0xFF
    ban.write_bytes(bytes(du_lieu))
    with pytest.raises(SystemExit, match="sha256"):
        sl.kiem_ban(ban, tmp_path / "kiem2")


def test_ten_tep_sinh_ra_khop_mau_xoay_vong():
    """Nếu tên sinh ra và mẫu xoá lệch nhau thì xoay vòng không bao giờ xoá gì: thư mục đầy dần."""
    assert re.fullmatch(sl.MAU_TEN_GIO, sl.ten_ban_gio(LUC))
    assert re.fullmatch(sl.MAU_TEN_NGAY, sl.ten_ban_ngay(LUC))
