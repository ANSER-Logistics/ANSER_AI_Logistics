"""
offline_training/sao_luu_redis.py — sao lưu Redis theo giờ và theo ngày, và diễn tập khôi phục (#204, A22).

VÌ SAO
------
Redis giữ trạng thái tác vụ nền (`TASK_REGISTRY`, BR-08; `engine.RedisTaskRegistry`). Compose chỉ bật RDB (`--save 60 1`) trên volume
`redis-data`: mất volume hay hỏng máy thuê là mất sạch, và chưa ai từng khôi phục thử. Một bản sao lưu chưa khôi phục thử thì chưa biết
có dùng được không.

BA LỆNH
-------
    python offline_training/sao_luu_redis.py chup     # chụp một bản ngay, xoay vòng, rồi thoát
    python offline_training/sao_luu_redis.py chay     # chụp đầu mỗi giờ, chạy mãi (service `sao-luu-redis` trong compose)
    python offline_training/sao_luu_redis.py dien-tap # diễn tập trên dữ liệu HƯ CẤU, cần Docker; mã thoát 0 = khớp 100% trong 30 phút
    python offline_training/sao_luu_redis.py kiem-ban --ban <tệp .rdb>   # nạp một bản thật vào Redis tạm (Docker), đếm khoá
    python offline_training/sao_luu_redis.py tuoi     # mã thoát 1 nếu bản giờ mới nhất cũ hơn 2 giờ (healthcheck của compose)

CÁCH CHỤP
---------
1. Đọc `rdb_saves` (Redis ≥ 7) rồi gọi `BGSAVE`. Chờ tới khi `rdb_saves` tăng và không còn lượt lưu nào đang chạy. Có lượt lưu đang
   chạy sẵn (do `--save 60 1`) thì chờ nó xong rồi mới gọi, để bản chép chắc chắn mới hơn lúc gọi lệnh.
2. Chép `dump.rdb` từ volume (gắn chỉ đọc) sang tệp tạm, kiểm đầu tệp là `REDIS`, rồi đổi tên thành `gio/redis-<UTC>.rdb`. Redis ghi
   RDB ra tệp tạm rồi mới đổi tên, nên tệp đang mở luôn là một bản trọn vẹn.
3. Ghi kèm `<tên>.json`: số khoá ngay trước BGSAVE, sha256, cỡ tệp, thời điểm.
4. Bản đầu tiên của mỗi ngày (UTC) được chép thêm vào `ngay/`. Giữ `SAO_LUU_GIU_GIO` bản giờ (24) và `SAO_LUU_GIU_NGAY` bản ngày (7).
   Chỉ xoá tệp đúng mẫu tên do script này tạo; tệp lạ trong thư mục không bao giờ bị đụng.

CHƯA LÀM, CHỜ CHỦ DỰ ÁN QUYẾT (R2b, R3)
---------------------------------------
Issue đòi "một bản mã hoá ngoài máy mỗi ngày". Việc đó cần một khoá mã hoá mới và một nơi lưu ngoài máy. AGENTS.md R2b bắt hỏi chủ dự
án trước khi đưa giá trị bảo mật nào vào env, và nơi lưu ngoài có thể tốn tiền. Bản này chỉ làm phần trên máy; thư mục `ngay/` là thứ
sẽ được mã hoá rồi đẩy đi khi có quyết định.

DỮ LIỆU
-------
`dien-tap` chỉ dùng khoá hư cấu, trên hai Redis tạm do chính nó dựng rồi xoá. `kiem-ban` nạp bản thật vào một Redis tạm chỉ nghe ở
127.0.0.1 trên chính máy đó, chỉ in số khoá, không in nội dung khoá nào.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

logger = logging.getLogger("anser.sao_luu_redis")

DAU_TEP_RDB = b"REDIS"
MAU_TEN_GIO = re.compile(r"^redis-(\d{8}T\d{6}Z)\.rdb$")
MAU_TEN_NGAY = re.compile(r"^redis-(\d{8})\.rdb$")
GIU_GIO_MAC_DINH = 24
GIU_NGAY_MAC_DINH = 7
CHO_BGSAVE_TOI_DA_S = 600
TRAN_DIEN_TAP_S = 30 * 60
IMAGE_REDIS = "redis:7-alpine"


# Client Redis đồng bộ (`redis.Redis`) hoặc lớp giả trong test. Kiểu của redis-py gộp cả nhánh async (`Awaitable | Any`), nên khai
# `Any` thay vì một Protocol mà `redis.Redis` không khớp được.
RedisClient = Any


# ---------------------------------------------------------------------------------------------------------------------------
# Tên tệp và xoay vòng (hàm thuần)
# ---------------------------------------------------------------------------------------------------------------------------


def ten_ban_gio(luc: datetime) -> str:
    return f"redis-{luc.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}.rdb"


def ten_ban_ngay(luc: datetime) -> str:
    return f"redis-{luc.astimezone(timezone.utc):%Y%m%d}.rdb"


def tep_can_xoa(ten_tep: Iterable[str], mau: re.Pattern[str], giu: int) -> list[str]:
    """Các tệp đúng `mau` nằm ngoài `giu` bản mới nhất. Tên mang dấu thời gian UTC nên xếp theo tên là xếp theo thời gian."""
    if giu < 1:
        raise ValueError(f"giu phải >= 1, nhận {giu}: giữ 0 bản là xoá sạch sao lưu")
    dung_mau = sorted(t for t in ten_tep if mau.match(t))
    return dung_mau[:-giu] if len(dung_mau) > giu else []


def doc_so_nguyen_duong(ten_bien: str, mac_dinh: int) -> int:
    """Đọc biến môi trường số nguyên ≥ 1. Rỗng = mặc định; hỏng thì dừng ngay, không lặng lẽ dùng mặc định."""
    tho = os.getenv(ten_bien, "").strip()
    if not tho:
        return mac_dinh
    try:
        gia_tri = int(tho)
    except ValueError:
        raise SystemExit(f"{ten_bien}={tho!r} không phải số nguyên") from None
    if gia_tri < 1:
        raise SystemExit(f"{ten_bien} phải >= 1, nhận {gia_tri}")
    return gia_tri


# ---------------------------------------------------------------------------------------------------------------------------
# Chụp một bản
# ---------------------------------------------------------------------------------------------------------------------------


@dataclass
class KetQuaChup:
    tep: Path
    so_khoa: int
    sha256: str
    so_byte: int
    tep_ngay: Path | None


def _sha256(tep: Path) -> str:
    h = hashlib.sha256()
    with tep.open("rb") as f:
        for khoi in iter(lambda: f.read(1 << 20), b""):
            h.update(khoi)
    return h.hexdigest()


def _cho_het_bgsave(r: RedisClient, han: float) -> dict[str, Any]:
    while True:
        info = r.info("persistence")
        if not int(info.get("rdb_bgsave_in_progress", 0)):
            return info
        if time.monotonic() > han:
            raise TimeoutError("Redis vẫn đang BGSAVE sau thời gian chờ tối đa")
        time.sleep(0.2)


def _la_loi_dang_luu(loi: Exception) -> bool:
    # Redis trả "ERR Background save already in progress". So theo chuỗi để không phải import redis ở đầu module (lớp giả trong test
    # ném Exception thường).
    return "already in progress" in str(loi).lower()


def bgsave_va_cho(r: RedisClient, cho_toi_da_s: float = CHO_BGSAVE_TOI_DA_S) -> int:
    """Gọi BGSAVE và chờ nó xong. Trả số khoá đọc ngay trước khi gọi. Lưu hỏng thì ném RuntimeError.

    Giữa lúc chờ xong lượt lưu cũ và lúc gọi BGSAVE, lịch `--save 60 1` của chính Redis có thể vừa mở một lượt mới; BGSAVE khi đó
    trả "already in progress". Gặp vậy thì chờ lượt đó xong rồi gọi lại MỘT lần, đọc lại `rdb_saves` để vẫn đếm đúng lượt của mình.
    """
    han = time.monotonic() + cho_toi_da_s
    for lan in range(2):
        info = _cho_het_bgsave(r, han)
        if "rdb_saves" not in info:
            raise RuntimeError("INFO persistence không có rdb_saves (cần Redis >= 7.0): không biết lượt lưu nào là của mình")
        truoc = int(info["rdb_saves"])
        so_khoa = int(r.dbsize())
        try:
            r.bgsave()
            break
        except Exception as loi:
            if lan == 1 or not _la_loi_dang_luu(loi):
                raise
            logger.info("Redis vừa tự mở một lượt lưu, chờ nó xong rồi gọi BGSAVE lại")
    while True:
        info = r.info("persistence")
        if int(info["rdb_saves"]) > truoc and not int(info.get("rdb_bgsave_in_progress", 0)):
            break
        if time.monotonic() > han:
            raise TimeoutError(f"BGSAVE chưa xong sau {cho_toi_da_s} giây")
        time.sleep(0.2)
    if info.get("rdb_last_bgsave_status") != "ok":
        raise RuntimeError(f"Redis báo BGSAVE hỏng: rdb_last_bgsave_status={info.get('rdb_last_bgsave_status')!r}")
    return so_khoa


def _tep_tam_canh(dich: Path) -> Path:
    fd, tam = tempfile.mkstemp(dir=dich.parent, prefix=".dang-chep-", suffix=dich.suffix)
    os.close(fd)
    return Path(tam)


def _chep_nguyen_tu(nguon: Path, dich: Path, kiem_dau_rdb: bool = False) -> None:
    """Chép `nguon` sang tệp tạm cùng thư mục rồi `os.replace` thành `dich`: `dich` hoặc chưa có, hoặc trọn vẹn."""
    tep_tam = _tep_tam_canh(dich)
    try:
        shutil.copyfile(nguon, tep_tam)
        if kiem_dau_rdb:
            with tep_tam.open("rb") as f:
                if f.read(len(DAU_TEP_RDB)) != DAU_TEP_RDB:
                    raise RuntimeError(f"{nguon} không bắt đầu bằng {DAU_TEP_RDB!r}: không phải tệp RDB")
        os.replace(tep_tam, dich)
    finally:
        tep_tam.unlink(missing_ok=True)


def _ghi_nguyen_tu(dich: Path, noi_dung: bytes) -> None:
    tep_tam = _tep_tam_canh(dich)
    try:
        tep_tam.write_bytes(noi_dung)
        os.replace(tep_tam, dich)
    finally:
        tep_tam.unlink(missing_ok=True)


def chup(
    r: RedisClient,
    tep_rdb: Path,
    thu_muc: Path,
    luc: datetime | None = None,
    giu_gio: int = GIU_GIO_MAC_DINH,
    giu_ngay: int = GIU_NGAY_MAC_DINH,
) -> KetQuaChup:
    """BGSAVE, chép `tep_rdb` thành một bản giờ (kèm bản ngày nếu là bản đầu của ngày), rồi xoay vòng."""
    luc = luc or datetime.now(timezone.utc)
    so_khoa = bgsave_va_cho(r)

    gio, ngay = thu_muc / "gio", thu_muc / "ngay"
    gio.mkdir(parents=True, exist_ok=True)
    ngay.mkdir(parents=True, exist_ok=True)
    dich = gio / ten_ban_gio(luc)

    _chep_nguyen_tu(tep_rdb, dich, kiem_dau_rdb=True)

    sha = _sha256(dich)
    so_byte = dich.stat().st_size
    meta = {"so_khoa_truoc_bgsave": so_khoa, "sha256": sha, "so_byte": so_byte, "luc": luc.astimezone(timezone.utc).isoformat()}
    meta_json = json.dumps(meta, ensure_ascii=False, indent=2)
    _ghi_nguyen_tu(dich.with_suffix(".json"), meta_json.encode("utf-8"))

    # Bản ngày: "đã có tệp .rdb" nghĩa là "hôm nay xong rồi", nên tệp đó chỉ được xuất hiện khi đã trọn vẹn. Ghi .json trước, .rdb
    # sau, cả hai qua tệp tạm + os.replace: bị dừng giữa chừng thì không có .rdb nào, và lượt giờ sau làm lại bản ngày.
    tep_ngay: Path | None = ngay / ten_ban_ngay(luc)
    if tep_ngay is not None and tep_ngay.exists():
        tep_ngay = None
    elif tep_ngay is not None:
        _ghi_nguyen_tu(tep_ngay.with_suffix(".json"), meta_json.encode("utf-8"))
        _chep_nguyen_tu(dich, tep_ngay)

    for thu, mau, giu in ((gio, MAU_TEN_GIO, giu_gio), (ngay, MAU_TEN_NGAY, giu_ngay)):
        for ten in tep_can_xoa((p.name for p in thu.iterdir()), mau, giu):
            (thu / ten).unlink()
            (thu / ten).with_suffix(".json").unlink(missing_ok=True)

    logger.info("đã chụp Redis", extra={"tep": dich.name, "so_khoa": so_khoa, "so_byte": so_byte})
    return KetQuaChup(dich, so_khoa, sha, so_byte, tep_ngay)


def _cho_toi_dau_gio_ke(bay_gio: datetime) -> float:
    ke = (bay_gio + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    return (ke - bay_gio).total_seconds()


def tuoi_ban_moi_nhat(thu_muc: Path, bay_gio: datetime | None = None) -> float | None:
    """Số giây kể từ bản giờ mới nhất, đọc từ tên tệp. Chưa có bản nào thì None."""
    gio = thu_muc / "gio"
    ten = sorted(p.name for p in gio.iterdir() if MAU_TEN_GIO.match(p.name)) if gio.is_dir() else []
    if not ten:
        return None
    m = MAU_TEN_GIO.match(ten[-1])
    assert m is not None
    luc = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return ((bay_gio or datetime.now(timezone.utc)) - luc).total_seconds()


THU_LAI_DAU_S = 30
THU_LAI_TOI_DA_LAN = 5  # 30 + 60 + 120 + 240 + 480 giây ≈ 15 phút, rồi chờ đầu giờ sau


def cho_sau_luot(so_lan_hong_lien_tiep: int, bay_gio: datetime) -> float:
    """Số giây ngủ trước lượt kế. Xong thì tới đầu giờ sau. Hỏng thì thử lại sớm, giãn dần 30, 60, 120… giây, không quá đầu giờ sau;
    hỏng quá `THU_LAI_TOI_DA_LAN` lần liền thì chờ đầu giờ sau (Redis hỏng thật thì đừng gọi BGSAVE mỗi phút)."""
    toi_dau_gio = _cho_toi_dau_gio_ke(bay_gio)
    if so_lan_hong_lien_tiep == 0 or so_lan_hong_lien_tiep > THU_LAI_TOI_DA_LAN:
        return toi_dau_gio
    return min(THU_LAI_DAU_S * 2 ** (so_lan_hong_lien_tiep - 1), toi_dau_gio)


def chay_mai(
    r: RedisClient,
    tep_rdb: Path,
    thu_muc: Path,
    giu_gio: int,
    giu_ngay: int,
    ngu: Callable[[float], None] = time.sleep,
    so_vong: int | None = None,
) -> None:
    """Chụp ngay một bản, rồi chụp đầu mỗi giờ. Lượt hỏng thì ghi lỗi và thử lại sớm (`cho_sau_luot`), không chết lặng lẽ.

    Thử lại sớm là để lúc khởi động: Redis chưa nghe hay còn đang nạp `dump.rdb` (LOADING) thì lượt đầu hỏng, và nếu ngủ tới đầu giờ
    sau thì healthcheck `tuoi` đỏ gần một giờ sau mỗi lần dựng máy. `so_vong` chỉ dùng trong test.
    """
    hong = 0
    vong = 0
    while so_vong is None or vong < so_vong:
        vong += 1
        try:
            chup(r, tep_rdb, thu_muc, giu_gio=giu_gio, giu_ngay=giu_ngay)
            hong = 0
        except Exception:
            hong += 1
            logger.exception("sao lưu Redis hỏng", extra={"so_lan_hong_lien_tiep": hong})
        ngu(cho_sau_luot(hong, datetime.now(timezone.utc)))


# ---------------------------------------------------------------------------------------------------------------------------
# So sánh hai Redis (dùng cho diễn tập)
# ---------------------------------------------------------------------------------------------------------------------------


def so_sanh(nguon: RedisClient, dich: RedisClient) -> dict[str, Any]:
    """
    Khớp từng khoá: cùng tập khoá, cùng nội dung (so bản `DUMP`, gồm kiểu và giá trị), cùng có hay không có hạn sống.

    Hạn sống chỉ so CÓ/KHÔNG: số mili giây còn lại trôi theo đồng hồ giữa hai lần đọc, so đúng số là đo nhầm thời gian.
    """
    khoa_nguon = set(nguon.scan_iter(count=1000))
    khoa_dich = set(dich.scan_iter(count=1000))
    thieu = khoa_nguon - khoa_dich
    thua = khoa_dich - khoa_nguon
    lech = [k for k in khoa_nguon & khoa_dich if nguon.dump(k) != dich.dump(k) or (nguon.pttl(k) >= 0) != (dich.pttl(k) >= 0)]
    khop = len(khoa_nguon) - len(thieu) - len(lech)
    return {
        "so_khoa_nguon": len(khoa_nguon),
        "so_khoa_khoi_phuc": len(khoa_dich),
        "thieu": len(thieu),
        "thua": len(thua),
        "lech_noi_dung": len(lech),
        "khop_pct": 100.0 if not khoa_nguon and not thua else round(100.0 * khop / max(len(khoa_nguon), 1), 3),
    }


# ---------------------------------------------------------------------------------------------------------------------------
# Redis tạm bằng Docker (diễn tập, kiểm bản)
# ---------------------------------------------------------------------------------------------------------------------------


def docker_san_sang() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _docker(*doi_so: str) -> str:
    kq = subprocess.run(["docker", *doi_so], capture_output=True, text=True, timeout=300)
    if kq.returncode != 0:
        raise RuntimeError(f"docker {doi_so[0]} lỗi: {kq.stderr.strip()[:500]}")
    return kq.stdout.strip()


@dataclass
class RedisTam:
    container: str
    url: str


def dung_redis_tam(thu_muc_du_lieu: Path, image: str = IMAGE_REDIS) -> RedisTam:
    """Redis tạm nạp `thu_muc_du_lieu/dump.rdb` nếu có, chỉ nghe ở 127.0.0.1, tự lưu tắt. Người gọi phải `xoa_redis_tam`."""
    import redis

    # Trên Linux chạy Redis bằng đúng uid của người gọi: tệp nó ghi thuộc về người gọi, xoá được thư mục tạm mà không cần root.
    # (Chạy bằng root thì entrypoint của image chown thư mục sang uid 999.) Docker Desktop trên Windows không có getuid.
    lay_uid, lay_gid = getattr(os, "getuid", None), getattr(os, "getgid", None)
    nguoi_dung = ["-u", f"{lay_uid()}:{lay_gid()}"] if lay_uid and lay_gid else []
    cid = _docker(
        "run", "-d", "--rm", *nguoi_dung, "-p", "127.0.0.1::6379", "-v", f"{thu_muc_du_lieu.resolve()}:/data",
        image, "redis-server", "--save", "", "--appendonly", "no",
    )
    try:
        cong = _docker("port", cid, "6379/tcp").splitlines()[0].rsplit(":", 1)[1]
        url = f"redis://127.0.0.1:{cong}/0"
        han = time.monotonic() + 60
        while True:
            try:
                r = redis.Redis.from_url(url)
                # Redis trả LOADING trong lúc nạp RDB; ping chỉ qua khi đã nạp xong.
                if r.ping():
                    break
            except redis.exceptions.RedisError:
                pass
            if time.monotonic() > han:
                raise TimeoutError("Redis tạm không lên sau 60 giây")
            time.sleep(0.3)
    except BaseException:
        xoa_redis_tam(RedisTam(cid, ""))
        raise
    return RedisTam(cid, url)


def xoa_redis_tam(tam: RedisTam) -> None:
    try:
        _docker("rm", "-f", tam.container)
    except RuntimeError:
        logger.warning("không xoá được container Redis tạm", extra={"container": tam.container})


def gieo_du_lieu_hu_cau(r: Any, so_tac_vu: int = 2000) -> None:
    """Khoá giống TASK_REGISTRY (chuỗi JSON, hạn 24 giờ) cộng vài kiểu khác không hạn. Hoàn toàn hư cấu."""
    with r.pipeline(transaction=False) as p:
        for i in range(so_tac_vu):
            p.set(
                f"anser:task:{uuid.uuid4()}",
                json.dumps({"status": "completed", "result": {"answer": f"tra loi hu cau {i}"}, "_owner": f"khach-hu-cau-{i % 7}"}),
                ex=86400,
            )
        for i in range(50):
            p.set(f"hu-cau:khong-han:{i}", f"gia-tri-{i}")
        p.hset("hu-cau:bang", mapping={f"truong-{i}": i for i in range(100)})
        p.rpush("hu-cau:danh-sach", *[f"muc-{i}" for i in range(100)])
        p.execute()


def dien_tap(thu_muc_lam_viec: Path, so_tac_vu: int = 2000) -> dict[str, Any]:
    """Diễn tập đầu cuối trên dữ liệu hư cấu: dựng nguồn, gieo, chụp bằng `chup()`, khôi phục vào Redis mới, so từng khoá."""
    import redis

    bat_dau = time.monotonic()
    tm_nguon, tm_dich, tm_sao_luu = (thu_muc_lam_viec / t for t in ("nguon", "dich", "sao-luu"))
    for t in (tm_nguon, tm_dich, tm_sao_luu):
        t.mkdir(parents=True, exist_ok=True)

    nguon = dung_redis_tam(tm_nguon)
    dich: RedisTam | None = None
    try:
        r_nguon = redis.Redis.from_url(nguon.url)
        gieo_du_lieu_hu_cau(r_nguon, so_tac_vu)
        ban = chup(r_nguon, tm_nguon / "dump.rdb", tm_sao_luu)

        # Khôi phục đúng như vận hành sẽ làm: đặt bản sao lưu thành dump.rdb của một Redis mới rồi khởi động nó.
        shutil.copyfile(ban.tep, tm_dich / "dump.rdb")
        dich = dung_redis_tam(tm_dich)
        kq = so_sanh(r_nguon, redis.Redis.from_url(dich.url))
    finally:
        xoa_redis_tam(nguon)
        if dich is not None:
            xoa_redis_tam(dich)

    kq["giay"] = round(time.monotonic() - bat_dau, 1)
    kq["so_khoa_ghi_trong_ban"] = ban.so_khoa
    kq["dat"] = kq["khop_pct"] == 100.0 and kq["thua"] == 0 and kq["giay"] <= TRAN_DIEN_TAP_S
    return kq


def kiem_ban(tep_ban: Path, thu_muc_lam_viec: Path) -> dict[str, Any]:
    """Nạp một bản sao lưu thật vào Redis tạm, đếm khoá, so với số khoá ghi lúc chụp. Không đọc nội dung khoá nào."""
    import redis

    bat_dau = time.monotonic()
    with tep_ban.open("rb") as f:
        if f.read(len(DAU_TEP_RDB)) != DAU_TEP_RDB:
            raise SystemExit(f"{tep_ban} không phải tệp RDB")
    thu_muc_lam_viec.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tep_ban, thu_muc_lam_viec / "dump.rdb")
    meta_tep = tep_ban.with_suffix(".json")
    meta = json.loads(meta_tep.read_text(encoding="utf-8")) if meta_tep.exists() else {}
    if meta.get("sha256") and meta["sha256"] != _sha256(tep_ban):
        raise SystemExit(f"{tep_ban}: sha256 không khớp với {meta_tep.name}, tệp đã hỏng hoặc bị sửa")
    tam = dung_redis_tam(thu_muc_lam_viec)
    try:
        r_tam: RedisClient = redis.Redis.from_url(tam.url)
        so_khoa = int(r_tam.dbsize())
    finally:
        xoa_redis_tam(tam)
    return {
        "tep": tep_ban.name,
        "so_khoa_khoi_phuc": so_khoa,
        "so_khoa_truoc_bgsave": meta.get("so_khoa_truoc_bgsave"),
        "giay": round(time.monotonic() - bat_dau, 1),
    }


# ---------------------------------------------------------------------------------------------------------------------------
# Dòng lệnh
# ---------------------------------------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    sub = ap.add_subparsers(dest="lenh", required=True)
    for ten in ("chup", "chay"):
        p = sub.add_parser(ten)
        p.add_argument("--redis-url", default=os.getenv("REDIS_URL", ""))
        p.add_argument("--tep-rdb", type=Path, default=Path(os.getenv("SAO_LUU_TEP_RDB", "/redis-data/dump.rdb")))
        p.add_argument("--thu-muc", type=Path, default=Path(os.getenv("SAO_LUU_THU_MUC", "/sao-luu")))
    p = sub.add_parser("tuoi")
    p.add_argument("--thu-muc", type=Path, default=Path(os.getenv("SAO_LUU_THU_MUC", "/sao-luu")))
    p.add_argument("--toi-da-giay", type=float, default=2 * 3600)
    p = sub.add_parser("dien-tap")
    p.add_argument("--so-tac-vu", type=int, default=2000)
    p = sub.add_parser("kiem-ban")
    p.add_argument("--ban", type=Path, required=True)
    a = ap.parse_args(argv)

    if a.lenh == "tuoi":
        tuoi = tuoi_ban_moi_nhat(a.thu_muc)
        print(json.dumps({"tuoi_giay": tuoi, "toi_da_giay": a.toi_da_giay}))
        return 0 if tuoi is not None and tuoi <= a.toi_da_giay else 1

    if a.lenh in ("chup", "chay"):
        import redis

        if not a.redis_url:
            raise SystemExit("thiếu REDIS_URL (hoặc --redis-url)")
        giu_gio = doc_so_nguyen_duong("SAO_LUU_GIU_GIO", GIU_GIO_MAC_DINH)
        giu_ngay = doc_so_nguyen_duong("SAO_LUU_GIU_NGAY", GIU_NGAY_MAC_DINH)
        r = redis.Redis.from_url(a.redis_url)
        if a.lenh == "chay":
            chay_mai(r, a.tep_rdb, a.thu_muc, giu_gio, giu_ngay)
            return 0
        ban = chup(r, a.tep_rdb, a.thu_muc, giu_gio=giu_gio, giu_ngay=giu_ngay)
        print(json.dumps({"tep": str(ban.tep), "so_khoa": ban.so_khoa, "sha256": ban.sha256, "so_byte": ban.so_byte}, ensure_ascii=False))
        return 0

    if not docker_san_sang():
        raise SystemExit("cần Docker đang chạy để dựng Redis tạm")
    with tempfile.TemporaryDirectory(prefix="anser-redis-") as tm:
        if a.lenh == "dien-tap":
            kq = dien_tap(Path(tm), a.so_tac_vu)
            print(json.dumps(kq, ensure_ascii=False, indent=2))
            return 0 if kq["dat"] else 1
        print(json.dumps(kiem_ban(a.ban, Path(tm)), ensure_ascii=False, indent=2))
        return 0


if __name__ == "__main__":
    sys.exit(main())
