"""
offline_training/chay_pod.py — chạy Brain, hai vLLM và Redis trong MỘT container trên pod RunPod (#325).

Pod RunPod không chạy `docker compose` và không chạy Docker bên trong pod GPU (#315, chốt 05/12/2026: hướng B).
Tệp này thay compose trên pod, nhưng KHÔNG chép số nào của compose: nó đọc thẳng `deploy/docker-compose.yml`
(lệnh, biến môi trường, volume, healthcheck, depends_on) và `deploy/Dockerfile` (CMD, WORKDIR, USER của Brain),
rồi chạy mỗi service thành một tiến trình. Số vLLM (`0.43`, `14336`, `0.44`, `8192`) và danh sách biến của Brain
vì vậy chỉ sống ở compose (R4): sửa compose là pod đổi theo, không có bản thứ hai để trôi.

    python offline_training/chay_pod.py ke-hoach --env-file .env --du-lieu /tmp/x --profile vision --bo tunnel
    python offline_training/chay_pod.py chay     --env-file .env --du-lieu /workspace/anser --profile vision \\
           --bo tunnel --brain-venv /opt/brain --bat-buoc-manifest vllm-vision
    python offline_training/chay_pod.py anh-vllm      # ảnh vLLM của compose, cho docker build --build-arg

`ke-hoach` chỉ in kế hoạch (lệnh, thư mục, TÊN biến, volume), không in giá trị biến: .env chứa token.

Dịch ngữ nghĩa compose sang một container:
- Biến: nội suy `${X}`, `${X:-mặc định}`, `${X:?lỗi}`, `${X:+khác}`, `$$` như compose; nguồn là tệp env rồi tới
  biến môi trường của tiến trình (cái sau thắng, như compose). Tên biến xuất hiện trong `${...}` của compose là
  không gian tên của `.env`: KHÔNG truyền thẳng cho tiến trình con, chỉ tới nơi compose khai, như container.
- Mạng: mọi service chung một mạng. `://<tên service>:` trong giá trị biến đổi thành `://127.0.0.1:`, nên
  `VLLM_BASE_URL` vẫn là host nội bộ và qua `serving.kiem_url_noi_bo` mà không nới phép kiểm đó.
- Volume: `nguồn:đích` thành liên kết tượng trưng `đích -> nguồn`. Volume có tên nằm ở `--du-lieu/<tên>`
  (ổ mạng của pod, còn sau khi tắt bật). `:ro` KHÔNG được ép (liên kết không có chế độ chỉ đọc).
- `restart` khác `no`: tiến trình chết thì bật lại, chờ giãn dần 1, 2, 4... tới 60 giây.
- `depends_on` với `service_healthy`: chờ healthcheck của service kia đạt rồi mới bật.
- Bỏ qua: `ports` (chung mạng), `shm_size`, `deploy.resources` (pod có sẵn GPU), `container_name`.

Trọng số không nằm trong ảnh (#325 mục 3): đọc từ ổ đĩa pod qua volume. `--bat-buoc-manifest <service>` bắt
thư mục trọng số cục bộ của service đó có `MANIFEST.sha256` và khớp từng tệp (#271), trước khi bật bất kỳ gì.

Chỉ thư viện chuẩn + PyYAML. Cách chạy, bật, tắt: deploy/README.md §9.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

import yaml

GOC = Path(__file__).resolve().parent.parent
if str(GOC) not in sys.path:
    sys.path.insert(0, str(GOC))

from offline_training.kiem_manifest import TEN_MANIFEST, kiem_manifest  # noqa: E402

COMPOSE = GOC / "deploy" / "docker-compose.yml"
DOCKERFILE_BRAIN = GOC / "deploy" / "Dockerfile"

# Hạn TỔNG để tắt mọi service, gửi SIGTERM cho tất cả CÙNG LÚC. Compose cho mỗi container 10 giây riêng; trên pod chỉ
# có một container, Docker chờ nó 10 giây (mặc định) rồi SIGKILL tất cả. Tắt lần lượt 10 giây mỗi service thì service
# cuối không bao giờ được tắt sạch (Redis mất lần lưu cuối). 8 giây chừa 2 giây cho tini và việc reap (review #337).
DUNG_TOI_DA_S = 8.0
CHO_KHOI_LAI_TOI_DA_S = 60.0
CHAY_ON_DINH_S = 60.0         # chạy lâu hơn ngần này thì coi như khoẻ, đặt lại thời gian chờ bật lại
BAO_CHUA_KHOE_MOI_S = 60.0

# Mỗi service chạy trong NHÓM TIẾN TRÌNH riêng (review #337 của Thành). vLLM 0.11 tách tiến trình EngineCore, và
# chính tiến trình đó giữ VRAM; `vllm-text` còn đi qua `/bin/sh -c 'exec …'`. Chỉ `terminate()` tiến trình con trực
# tiếp thì EngineCore có thể sống sót: vẫn giữ bộ nhớ GPU, lần bật lại thiếu bộ nhớ, chết tiếp, mãi mãi. Nên mọi lệnh
# tắt gửi cho CẢ nhóm, và service chết thì dọn phần còn lại của nhóm trước khi bật lại. Windows không có nhóm kiểu
# POSIX: rơi về `terminate()`/`kill()` tiến trình con (chỉ để test trên máy dev; pod là Linux).
_CO_NHOM = hasattr(os, "killpg")


def _gui_nhom(proc: Any, giet: bool) -> None:
    """SIGTERM (hoặc SIGKILL khi `giet`) cho cả nhóm tiến trình của service. Nhóm đã hết thì thôi."""
    if not _CO_NHOM:
        if proc.poll() is None:
            proc.kill() if giet else proc.terminate()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL if giet else signal.SIGTERM)  # type: ignore[attr-defined,unused-ignore]
    except ProcessLookupError:
        pass


def _nhom_con_song(proc: Any) -> bool:
    """Nhóm của service còn tiến trình nào không, kể cả khi trưởng nhóm đã chết (EngineCore mồ côi)."""
    if not _CO_NHOM:
        return proc.poll() is None
    try:
        os.killpg(proc.pid, 0)  # type: ignore[attr-defined,unused-ignore]
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class CauHinhPodSai(Exception):
    """Cấu hình không dựng được: báo to và dừng, không chạy một nửa."""


@dataclass(frozen=True)
class CachChay:
    """Thứ compose lấy từ ảnh mà compose không ghi: ENTRYPOINT và WORKDIR."""
    entrypoint: tuple[str, ...]
    cwd: str


# ENTRYPOINT và WORKDIR của từng ảnh, theo Dockerfile của chính ảnh đó. Ảnh không có ở đây thì không chạy được
# trên pod: báo lỗi, không đoán.
ANH_DA_BIET: dict[str, CachChay] = {
    # vllm-project/vllm docker/Dockerfile @ v0.11.2, stage vllm-openai: ENTRYPOINT ["vllm", "serve"],
    # WORKDIR /vllm-workspace (tra 07/12/2026).
    "vllm/vllm-openai": CachChay(("vllm", "serve"), "/vllm-workspace"),
    # Ảnh redis chính thức: WORKDIR /data. ENTRYPOINT docker-entrypoint.sh chỉ hạ quyền rồi exec lệnh.
    # Trên pod, redis-server lấy từ apt của Ubuntu (deploy/Dockerfile.pod), xem README §9 về bản 6 và 7.
    "redis": CachChay((), "/data"),
}


@dataclass(frozen=True)
class KiemKhoe:
    lenh: tuple[str, ...]
    moi_s: float
    het_gio_s: float
    so_lan: int
    cho_dau_s: float


@dataclass(frozen=True)
class Gan:
    nguon: Path          # trên pod
    dich: str            # đường dẫn trong container theo compose
    co_ten: bool         # volume có tên (tạo nếu thiếu) hay bind
    chi_doc: bool


@dataclass
class DichVu:
    ten: str
    argv: list[str]
    env: dict[str, str]
    cwd: str
    user: Optional[str]
    gan: list[Gan]
    kiem_khoe: Optional[KiemKhoe]
    phu_thuoc: dict[str, str]
    khoi_lai: bool
    anh: str = ""
    bien_khai: list[str] = field(default_factory=list)   # tên biến compose khai cho service này


# ---------------------------------------------------------------------------
# Biến: tệp env và nội suy kiểu compose
# ---------------------------------------------------------------------------

_MAU_NOI_SUY = re.compile(
    r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?+])([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)"
)


def doc_tep_env(p: Path) -> dict[str, str]:
    """Đọc tệp env kiểu compose: `KHOA=GIA_TRI`, bỏ dòng trống và chú thích, bỏ cặp nháy bao ngoài."""
    ra: dict[str, str] = {}
    for so, dong in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        s = dong.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[len("export "):].lstrip()
        if "=" not in s:
            raise CauHinhPodSai(f"{p.name} dòng {so}: thiếu dấu '=' ")
        k, v = s.split("=", 1)
        k, v = k.strip(), v.strip()
        if v[:1] in ("'", '"'):
            # Có nháy: giá trị là phần TRONG cặp nháy, phần sau nháy đóng (chú thích) bỏ đi, như dotenv của compose.
            # Bản trước so ký tự đầu với ký tự CUỐI dòng, nên `API_TOKEN='x' # ghi chú` giữ nguyên `'x'`: mọi yêu cầu 401
            # (review #337 của Minh).
            dong_nhay = v.find(v[0], 1)
            if dong_nhay < 0:
                raise CauHinhPodSai(f"{p.name} dòng {so}: thiếu nháy đóng cho {k}")
            sau = v[dong_nhay + 1:].strip()
            if sau and not sau.startswith("#"):
                raise CauHinhPodSai(f"{p.name} dòng {so}: có chữ sau nháy đóng của {k}")
            v = v[1:dong_nhay]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        ra[k] = v
    return ra


def noi_suy(s: str, nguon: Mapping[str, str]) -> str:
    def thay(m: re.Match[str]) -> str:
        if m.group(0) == "$$":
            return "$"
        ten = m.group(1) or m.group(4)
        toan_tu, khac = m.group(2), m.group(3) or ""
        v = nguon.get(ten)
        if toan_tu == ":-":
            return v if v else khac
        if toan_tu == "-":
            return v if v is not None else khac
        if toan_tu == ":?":
            if not v:
                raise CauHinhPodSai(f"thiếu {ten}: {khac}")
            return v
        if toan_tu == "?":
            if v is None:
                raise CauHinhPodSai(f"thiếu {ten}: {khac}")
            return v
        if toan_tu == ":+":
            return khac if v else ""
        if toan_tu == "+":
            return khac if v is not None else ""
        return v or ""

    return _MAU_NOI_SUY.sub(thay, s)


def _noi_suy_sau(x: Any, nguon: Mapping[str, str]) -> Any:
    if isinstance(x, str):
        return noi_suy(x, nguon)
    if isinstance(x, list):
        return [_noi_suy_sau(v, nguon) for v in x]
    if isinstance(x, dict):
        return {k: _noi_suy_sau(v, nguon) for k, v in x.items()}
    return x


def ten_bien_compose(van_ban: str) -> set[str]:
    """Tên biến compose thay thế vào: không gian tên của `.env`, không phải của tiến trình."""
    return set(re.findall(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)", van_ban))


# ---------------------------------------------------------------------------
# Dockerfile của Brain
# ---------------------------------------------------------------------------

def doc_dockerfile(p: Path) -> dict[str, Any]:
    """CMD, WORKDIR, USER cuối cùng của một Dockerfile một stage."""
    van_ban = re.sub(r"\\\n", " ", p.read_text(encoding="utf-8"))
    ra: dict[str, Any] = {"cmd": None, "workdir": "/", "user": None}
    for dong in van_ban.splitlines():
        s = dong.strip()
        if s.startswith("CMD "):
            ra["cmd"] = json.loads(s[4:])
        elif s.startswith("WORKDIR "):
            ra["workdir"] = s[8:].strip()
        elif s.startswith("USER "):
            ra["user"] = s[5:].strip()
    if not ra["cmd"]:
        raise CauHinhPodSai(f"{p} không có CMD dạng JSON")
    return ra


# ---------------------------------------------------------------------------
# Từ compose ra danh sách dịch vụ
# ---------------------------------------------------------------------------

def _giay(s: Any, mac_dinh: float) -> float:
    if s is None:
        return mac_dinh
    tong, con = 0.0, str(s).strip()
    for so, dv in re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", con):
        tong += float(so) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[dv]
    if not tong and con not in ("0", "0s"):
        raise CauHinhPodSai(f"không hiểu khoảng thời gian {s!r}")
    return tong


def _kiem_khoe(hc: Optional[Mapping[str, Any]]) -> Optional[KiemKhoe]:
    if not hc or hc.get("disable"):
        return None
    test = hc.get("test")
    if isinstance(test, str):
        lenh: tuple[str, ...] = ("/bin/sh", "-c", test)
    elif test and test[0] == "CMD-SHELL":
        lenh = ("/bin/sh", "-c", test[1])
    elif test and test[0] == "CMD":
        lenh = tuple(test[1:])
    else:
        return None
    return KiemKhoe(lenh, _giay(hc.get("interval"), 30), _giay(hc.get("timeout"), 30),
                    int(hc.get("retries", 3)), _giay(hc.get("start_period"), 0))


# `nguồn:đích[:chế độ]`; nguồn có thể mang ký tự ổ đĩa Windows (`C:\...`) khi chạy test trên máy dev.
_MAU_VOLUME = re.compile(r"^((?:[A-Za-z]:[\\/])?[^:]+):([^:]+)(?::([^:]+))?$")


def _gan(dv: Mapping[str, Any], thu_muc_compose: Path, du_lieu: Path) -> list[Gan]:
    ra = []
    for v in dv.get("volumes") or []:
        if not isinstance(v, str):
            raise CauHinhPodSai(f"volume dạng dài chưa hỗ trợ: {v!r}")
        m = _MAU_VOLUME.match(v)
        if not m:
            raise CauHinhPodSai(f"volume không hiểu: {v!r}")
        nguon, dich, che_do = m.group(1), m.group(2), m.group(3) or ""
        chi_doc = "ro" in che_do.split(",")
        co_ten = not (nguon.startswith((".", "/", "~")) or Path(nguon).is_absolute())
        if co_ten:
            p = du_lieu / nguon
        elif Path(nguon).is_absolute() or nguon.startswith("/"):
            p = Path(nguon)
        else:
            p = (thu_muc_compose / nguon).resolve()
        ra.append(Gan(p, dich, co_ten, chi_doc))
    return ra


# Biến môi trường của trình khởi động KHÔNG truyền sang service (review #337 của Minh). Container của compose không bao
# giờ thấy môi trường của máy chủ; trên pod thì RunPod tiêm vào `RUNPOD_API_KEY`, `RUNPOD_POD_ID`, `PUBLIC_KEY`,
# `JUPYTER_PASSWORD` và biến khai trong mẫu pod, và chúng sẽ tới cả `brain` (service nhận traffic từ ngoài).
#
# Không dùng danh sách TRẮNG: biến do ẢNH đặt (`ENV` của ảnh vLLM: đường dẫn CUDA, `LD_LIBRARY_PATH`, `VLLM_*`...) là thứ
# container của compose CÓ thấy, và vLLM cần chúng. Nên chặn theo danh sách đen: tiền tố của RunPod, và mọi tên trông như
# bí mật. Biến nào service cần thì compose khai cho service đó (`environment:`), chúng vẫn tới như thường.
_TIEN_TO_CHAN = ("RUNPOD_",)
_TEN_CHAN = frozenset({"PUBLIC_KEY", "JUPYTER_PASSWORD", "JUPYTER_TOKEN"})
_MAU_TEN_BI_MAT = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.I)


def _bien_nen(moi_truong: Mapping[str, str], khong_gian_env: set[str]) -> dict[str, str]:
    """Môi trường nền cho mọi service: bỏ không gian tên `.env` của compose, bỏ biến RunPod và mọi tên trông như bí mật."""
    return {
        k: v for k, v in moi_truong.items()
        if k not in khong_gian_env and k not in _TEN_CHAN and not k.startswith(_TIEN_TO_CHAN)
        and not _MAU_TEN_BI_MAT.search(k)
    }


def _doi_host_noi_bo(gia_tri: str, ten_dich_vu: Sequence[str]) -> str:
    for t in ten_dich_vu:
        # Kể cả URL có thông tin đăng nhập: `redis://:mk@redis:6379/0` (review #337 của Minh).
        gia_tri = re.sub(rf"(://(?:[^/@\s]*@)?){re.escape(t)}(?=[:/]|$)", r"\g<1>127.0.0.1", gia_tri)
    return gia_tri


def _env_dich_vu(dv: Mapping[str, Any], nguon: Mapping[str, str]) -> dict[str, str]:
    env = dv.get("environment") or {}
    if isinstance(env, list):
        d: dict[str, Optional[str]] = {}
        for muc in env:
            k, _, v = str(muc).partition("=")
            d[k] = v if "=" in str(muc) else None
        env = d
    return {k: (nguon.get(k, "") if v is None else str(v)) for k, v in env.items()}


def _thu_tu(chon: list[str], phu_thuoc: Mapping[str, Mapping[str, str]]) -> list[str]:
    da: set[str] = set()
    ra: list[str] = []
    while len(ra) < len(chon):
        tien = [t for t in chon if t not in da and all(p in da for p in phu_thuoc[t])]
        # Service không phải chờ ai khoẻ thì bật trước: Redis không đứng chờ vLLM nạp trọng số vài phút.
        tien.sort(key=lambda t: sum(c == "service_healthy" for c in phu_thuoc[t].values()))
        if not tien:
            raise CauHinhPodSai(f"depends_on vòng tròn giữa {sorted(set(chon) - da)}")
        ra.append(tien[0])
        da.add(tien[0])
    return ra


def ke_hoach(
    *,
    env_file: Optional[Path],
    du_lieu: Path,
    profiles: Sequence[str] = (),
    bo: Sequence[str] = (),
    brain_venv: Optional[Path] = None,
    compose: Path = COMPOSE,
    dockerfile_brain: Path = DOCKERFILE_BRAIN,
    moi_truong: Optional[Mapping[str, str]] = None,
) -> list[DichVu]:
    """Dựng danh sách dịch vụ theo thứ tự bật. Không chạy gì, không đụng đĩa."""
    moi_truong = dict(os.environ if moi_truong is None else moi_truong)
    van_ban = compose.read_text(encoding="utf-8")
    cau_hinh = yaml.safe_load(van_ban)
    dich_vu: dict[str, dict[str, Any]] = cau_hinh["services"]
    nguon = {**(doc_tep_env(env_file) if env_file else {}), **moi_truong}
    khong_gian_env = ten_bien_compose(van_ban)

    for t in [*bo]:
        if t not in dich_vu:
            raise CauHinhPodSai(f"--bo {t}: compose không có service này")
    co_profile = {p for dv in dich_vu.values() for p in dv.get("profiles") or []}
    for p in profiles:
        if p not in co_profile:
            raise CauHinhPodSai(f"--profile {p}: compose không có profile này")

    chon = [t for t, dv in dich_vu.items()
            if t not in bo and (not dv.get("profiles") or set(dv["profiles"]) & set(profiles))]

    phu_thuoc: dict[str, dict[str, str]] = {}
    for t in chon:
        dep = dich_vu[t].get("depends_on") or {}
        if isinstance(dep, list):
            dep = {d: {"condition": "service_started"} for d in dep}
        phu_thuoc[t] = {d: (c or {}).get("condition", "service_started") for d, c in dep.items()}
        for d in phu_thuoc[t]:
            if d not in chon:
                raise CauHinhPodSai(f"{t} cần {d}, nhưng {d} bị bỏ (--bo hoặc thiếu --profile)")

    dockerfile = doc_dockerfile(dockerfile_brain)
    nen = _bien_nen(moi_truong, khong_gian_env)
    ra = []
    for t in _thu_tu(chon, phu_thuoc):
        dv = _noi_suy_sau(dich_vu[t], nguon)
        env = {k: _doi_host_noi_bo(v, list(dich_vu)) for k, v in _env_dich_vu(dv, nguon).items()}
        lenh = dv.get("command")
        if isinstance(lenh, str):
            lenh = shlex.split(lenh)
        user = None
        if "build" in dv:
            if Path(dv["build"].get("dockerfile", "")).name != dockerfile_brain.name:
                raise CauHinhPodSai(f"{t}: build từ Dockerfile khác {dockerfile_brain.name}, chưa hỗ trợ")
            dau: list[str] = list(dv.get("entrypoint") or [])
            argv = dau + list(lenh or dockerfile["cmd"])
            cwd, user, anh = dockerfile["workdir"], dockerfile["user"], "build"
            duong = [str(brain_venv / "bin")] if brain_venv else []
            env_tt = {**nen, **env}
            env_tt["PATH"] = os.pathsep.join([*duong, nen.get("PATH", "")]).strip(os.pathsep)
        else:
            anh = dv["image"]
            ten_anh = anh.rsplit(":", 1)[0] if ":" in anh.split("/")[-1] else anh
            cach = ANH_DA_BIET.get(ten_anh)
            if cach is None:
                raise CauHinhPodSai(f"{t}: chưa biết cách chạy ảnh {anh} trên pod; bỏ bằng --bo {t} hoặc thêm vào ANH_DA_BIET")
            dau = list(dv.get("entrypoint") or cach.entrypoint)
            argv = dau + list(lenh or [])
            cwd = cach.cwd
            env_tt = {**nen, **env}
        gan = _gan(dv, compose.parent, du_lieu)
        # `vllm serve /models/${TEXT_MODEL_DIR}` với TEXT_MODEL_DIR là đường dẫn TUYỆT ĐỐI thành `/models//workspace/...`
        # và vLLM báo không thấy model, lúc đã trả tiền giờ GPU (review #337 của Thành). Biến đó là TÊN thư mục dưới
        # điểm gắn, nên bắt ở đây, trước khi bật gì.
        lenh_noi = " ".join(str(a) for a in argv)
        for g in gan:
            if g.dich.rstrip("/") + "//" in lenh_noi:
                raise CauHinhPodSai(
                    f"{t}: lệnh có đường dẫn '{g.dich.rstrip('/')}//...': biến thư mục (ví dụ TEXT_MODEL_DIR) đang là đường "
                    f"dẫn tuyệt đối, phải là TÊN thư mục nằm trong nơi gắn vào {g.dich} (MODELS_DIR)"
                )
        ra.append(DichVu(
            ten=t, argv=[str(a) for a in argv], env=env_tt, cwd=cwd, user=user,
            gan=gan, kiem_khoe=_kiem_khoe(dv.get("healthcheck")),
            phu_thuoc=phu_thuoc[t], khoi_lai=str(dv.get("restart", "no")) != "no", anh=anh,
            bien_khai=sorted(env),
        ))
    _kiem_gan_khong_xung_dot(ra)
    return ra


def _kiem_gan_khong_xung_dot(ds: Sequence[DichVu]) -> None:
    theo_dich: dict[str, Path] = {}
    for dv in ds:
        for g in dv.gan:
            cu = theo_dich.setdefault(g.dich, g.nguon)
            if cu != g.nguon:
                raise CauHinhPodSai(f"hai service gắn {g.dich} vào hai nơi khác nhau ({cu} và {g.nguon}); một container chỉ có một")


def anh_vllm(compose: Path = COMPOSE) -> str:
    anh = {dv["image"] for dv in yaml.safe_load(compose.read_text(encoding="utf-8"))["services"].values()
           if str(dv.get("image", "")).startswith("vllm/")}
    if len(anh) != 1:
        raise CauHinhPodSai(f"compose phải dùng đúng MỘT ảnh vLLM, đang có {sorted(anh)}")
    return anh.pop()


# ---------------------------------------------------------------------------
# Chuẩn bị đĩa: volume và manifest
# ---------------------------------------------------------------------------

def _thu_muc_trong_so(dv: DichVu) -> list[Path]:
    """Thư mục trọng số cục bộ trong lệnh vLLM: đối số nằm dưới một điểm gắn, đổi sang đường dẫn trên pod."""
    to = []
    for a in dv.argv:
        to += shlex.split(a) if " " in a else [a]
    ra = []
    for tk in to:
        gt = tk.split("=", 1)[1] if tk.startswith("--model=") else tk
        for g in dv.gan:
            goc = g.dich.rstrip("/") + "/"
            if gt.startswith(goc) and len(gt) > len(goc):
                ra.append(g.nguon / gt[len(goc):])
    return ra


def kiem_manifest_bat_buoc(ds: Sequence[DichVu], bat_buoc: Sequence[str]) -> None:
    theo_ten = {d.ten: d for d in ds}
    for t in bat_buoc:
        if t not in theo_ten:
            raise CauHinhPodSai(f"--bat-buoc-manifest {t}: service không chạy trong kế hoạch này")
        thu_muc = _thu_muc_trong_so(theo_ten[t])
        if not thu_muc:
            raise CauHinhPodSai(f"{t}: không thấy thư mục trọng số cục bộ trong lệnh (model tải từ Hub thì không có MANIFEST)")
        for p in thu_muc:
            if not (p / TEN_MANIFEST).is_file():
                raise CauHinhPodSai(f"{t}: {p} thiếu {TEN_MANIFEST} (#271)")
            loi = kiem_manifest(p, nghiem=True)
            if loi:
                raise CauHinhPodSai(f"{t}: trọng số lệch {TEN_MANIFEST}: {', '.join(loi)}")


def dung_gan(ds: Sequence[DichVu], goc_he_thong: Path = Path("/"), doi_chu: bool = True) -> list[str]:
    """Tạo `đích -> nguồn` cho mọi volume. Trả về nhật ký từng việc đã làm."""
    nhat_ky = []
    da: set[str] = set()
    for dv in ds:
        for g in dv.gan:
            if g.dich in da:
                continue
            da.add(g.dich)
            if not g.nguon.exists():
                g.nguon.mkdir(parents=True)
                nhat_ky.append(f"tạo {g.nguon}" + ("" if g.co_ten else " (bind chưa có, tạo rỗng như docker)"))
                if doi_chu and g.co_ten and dv.user and not g.chi_doc:
                    _doi_chu(g.nguon, dv.user)
            dich = goc_he_thong / g.dich.lstrip("/")
            if dich.is_symlink():
                if dich.resolve() == g.nguon.resolve():
                    continue
                dich.unlink()
            elif dich.exists():
                if dich.resolve() == g.nguon.resolve():
                    continue
                if dich.is_dir() and not any(dich.iterdir()):
                    dich.rmdir()
                else:
                    raise CauHinhPodSai(f"{dich} đã có dữ liệu, không thay bằng liên kết tới {g.nguon}")
            dich.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(g.nguon, dich, target_is_directory=True)
            nhat_ky.append(f"{g.dich} -> {g.nguon}" + (" (compose ghi :ro, pod không ép)" if g.chi_doc else ""))
    return nhat_ky


def _doi_chu(p: Path, user: str) -> None:
    """Giao volume mới cho người chạy service (Brain chạy bằng `anser`, như deploy/Dockerfile). Chỉ Linux, chỉ khi là root."""
    if sys.platform == "win32" or os.geteuid() != 0:
        return
    import pwd
    try:
        u = pwd.getpwnam(user)
    except KeyError:
        return
    os.chown(p, u.pw_uid, u.pw_gid)


# ---------------------------------------------------------------------------
# Giám sát tiến trình
# ---------------------------------------------------------------------------

def _ha_quyen(user: str, env: dict[str, str], khai: Sequence[str] = ()) -> dict[str, Any]:
    """Hạ quyền như `USER` của Docker: uid, gid chính, KHÔNG nhóm phụ, và `HOME` của người đó.

    `Popen(user=...)` chỉ đổi uid: gid và nhóm phụ vẫn là 0 (root), `HOME` vẫn `/root` (quyền 0700). Brain tải model của
    kho tri thức vào `~/.cache/huggingface`, nên chạy bằng `anser` mà `HOME=/root` là `PermissionError` và kho tri thức
    xuống cấp (review #337 của Minh, tái hiện trên Linux). Compose không gặp vì Docker đặt `HOME=/home/anser`.
    `HOME` mà compose khai cho service (`khai`) thì giữ, như Docker.
    """
    if sys.platform == "win32":
        raise CauHinhPodSai("hạ quyền người chạy chỉ có trên Linux")
    import pwd

    try:
        u = pwd.getpwnam(user)
    except KeyError:
        raise CauHinhPodSai(f"người chạy {user!r} (USER của Dockerfile) không có trong ảnh") from None
    if "HOME" not in khai:
        env["HOME"] = u.pw_dir
    env["USER"] = env["LOGNAME"] = user
    return {"user": u.pw_uid, "group": u.pw_gid, "extra_groups": []}


@dataclass
class _DangChay:
    dv: DichVu
    proc: Any
    bat_luc: float
    lan_hong: int = 0
    doc: Optional[threading.Thread] = field(default=None, repr=False)


class GiamSat:
    def __init__(
        self,
        ds: Sequence[DichVu],
        *,
        in_ra: Callable[[str], None] = print,
        dong_ho: Callable[[], float] = time.monotonic,
        ngu: Optional[Callable[[float], Any]] = None,
        chay_lenh: Callable[..., Any] = subprocess.run,
    ) -> None:
        self.ds = list(ds)
        self.in_ra = in_ra
        self.dong_ho = dong_ho
        self.dung = threading.Event()
        # Mặc định ngủ bằng `dung.wait`: SIGTERM đặt `dung` là thức dậy ngay. `time.sleep` thì không, nên trình khởi động
        # ngủ hết 20 giây (chờ khoẻ) hay 60 giây (chờ bật lại) rồi mới thấy tín hiệu, lúc Docker đã SIGKILL (review #337).
        self.ngu: Callable[[float], Any] = ngu or self.dung.wait
        self.chay_lenh = chay_lenh
        self.dang: dict[str, _DangChay] = {}
        self._khoa_in = threading.Lock()

    def _ghi(self, ten: str, s: str) -> None:
        with self._khoa_in:
            self.in_ra(f"[{ten}] {s}")

    def _bat(self, dv: DichVu, lan_hong: int = 0) -> None:
        kw: dict[str, Any] = {}
        env = dict(dv.env)
        if dv.user and hasattr(os, "geteuid") and os.geteuid() == 0:
            kw.update(_ha_quyen(dv.user, env, dv.bien_khai))
        if _CO_NHOM:
            kw["start_new_session"] = True      # nhóm riêng, pgid = pid: tắt cả nhóm bằng `_gui_nhom`
        cwd = dv.cwd if Path(dv.cwd).is_dir() else None
        proc = subprocess.Popen(
            dv.argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, **kw,
        )
        dc = _DangChay(dv, proc, self.dong_ho(), lan_hong)
        dc.doc = threading.Thread(target=self._doc_dau_ra, args=(dv.ten, proc), daemon=True)
        dc.doc.start()
        self.dang[dv.ten] = dc
        self._ghi("chay_pod", f"bật {dv.ten} (pid {proc.pid})")

    def _doc_dau_ra(self, ten: str, proc: Any) -> None:
        for dong in proc.stdout:
            self._ghi(ten, dong.rstrip("\n"))

    def _khoe(self, dv: DichVu) -> bool:
        kk = dv.kiem_khoe
        if kk is None:
            return True
        cwd = dv.cwd if Path(dv.cwd).is_dir() else None
        try:
            r = self.chay_lenh(list(kk.lenh), env=dv.env, cwd=cwd, timeout=kk.het_gio_s,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (subprocess.TimeoutExpired, OSError):
            return False
        return r.returncode == 0

    def cho_khoe(self, ten: str) -> bool:
        """True khi `ten` khoẻ. False khi bị dừng, HOẶC khi `ten` đã thoát mà không được bật lại (`restart: no`):
        chờ tiếp là chờ mãi một thứ không bao giờ khoẻ (review #337 của Thành)."""
        dc = self.dang.get(ten)
        if dc is None:
            self._ghi("chay_pod", f"LỖI: {ten} không còn chạy (đã thoát, restart: no), không chờ được nó khoẻ")
            return False
        dv = dc.dv
        t0 = self.dong_ho()
        bao_luc = t0 + BAO_CHUA_KHOE_MOI_S
        hong_lien = 0
        while not self.dung.is_set():
            if self._khoe(dv):
                self._ghi("chay_pod", f"{ten} khoẻ sau {self.dong_ho() - t0:.0f} giây")
                return True
            # Như compose: hỏng trong `start_period` không tính; sau đó hỏng `retries` lần liền là unhealthy, và service
            # chờ nó không được bật. Bản trước đọc hai số này mà không dùng, nên vLLM cứ chết thì pod chờ mãi trong khi GPU
            # vẫn tính tiền (review #337 của Minh).
            if dv.kiem_khoe and self.dong_ho() - t0 >= dv.kiem_khoe.cho_dau_s:
                hong_lien += 1
                if hong_lien >= dv.kiem_khoe.so_lan:
                    self._ghi("chay_pod", f"LỖI: {ten} không khoẻ sau {self.dong_ho() - t0:.0f} giây "
                                          f"({hong_lien} lần kiểm hỏng liền sau start_period); dừng")
                    return False
            self.kiem_tien_trinh()
            if ten not in self.dang:
                self._ghi("chay_pod", f"LỖI: {ten} thoát trước khi khoẻ và không được bật lại (restart: no); dừng")
                return False
            if self.dong_ho() >= bao_luc:
                self._ghi("chay_pod", f"{ten} chưa khoẻ sau {self.dong_ho() - t0:.0f} giây, vẫn chờ")
                bao_luc += BAO_CHUA_KHOE_MOI_S
            self.ngu(dv.kiem_khoe.moi_s if dv.kiem_khoe else 1.0)
        return False

    def _dung_nhom(self, ten: str, dc: _DangChay) -> None:
        """SIGTERM cả nhóm, chờ tới DUNG_TOI_DA_S cho trưởng nhóm LẪN tiến trình cháu thoát; quá hạn thì SIGKILL cả nhóm.

        Dùng cả khi trưởng nhóm đã chết: phần còn lại của nhóm (EngineCore giữ VRAM) vẫn phải dọn trước khi bật lại.
        """
        _gui_nhom(dc.proc, giet=False)
        han = time.monotonic() + DUNG_TOI_DA_S
        try:
            dc.proc.wait(timeout=DUNG_TOI_DA_S)
        except subprocess.TimeoutExpired:
            pass
        while _nhom_con_song(dc.proc) and time.monotonic() < han:
            time.sleep(0.1)
        if _nhom_con_song(dc.proc):
            self._ghi("chay_pod", f"{ten} không tắt hết sau {DUNG_TOI_DA_S:.0f} giây, giết cả nhóm")
            _gui_nhom(dc.proc, giet=True)
            dc.proc.wait()
            # Trưởng nhóm chết từ trước thì `wait()` trả về ngay; chờ cháu (EngineCore) thoát hẳn trước khi bật lại (Thành).
            han = time.monotonic() + 2.0
            while _nhom_con_song(dc.proc) and time.monotonic() < han:
                time.sleep(0.05)

    def kiem_tien_trinh(self) -> None:
        for ten, dc in list(self.dang.items()):
            ma = dc.proc.poll()
            if ma is None or self.dung.is_set():
                continue
            if _nhom_con_song(dc.proc):
                self._ghi("chay_pod", f"{ten} thoát mã {ma} nhưng còn tiến trình con trong nhóm, dọn trước")
                self._dung_nhom(ten, dc)
            if not dc.dv.khoi_lai:
                self._ghi("chay_pod", f"{ten} thoát mã {ma}, không bật lại (restart: no)")
                del self.dang[ten]
                continue
            lan = 0 if self.dong_ho() - dc.bat_luc >= CHAY_ON_DINH_S else dc.lan_hong + 1
            cho = min(CHO_KHOI_LAI_TOI_DA_S, 2.0 ** max(lan - 1, 0)) if lan else 1.0
            self._ghi("chay_pod", f"{ten} thoát mã {ma}, bật lại sau {cho:.0f} giây")
            self.ngu(cho)
            if not self.dung.is_set():
                self._bat(dc.dv, lan)

    def chay(self, vong_lap: Optional[int] = None) -> int:
        for dv in self.ds:
            for dep, dk in dv.phu_thuoc.items():
                if dk == "service_healthy" and not self.cho_khoe(dep):
                    bi_dung = self.dung.is_set()
                    self.tat_het()
                    return 0 if bi_dung else 1
            if self.dung.is_set():
                break
            self._bat(dv)
        n = 0
        while not self.dung.is_set() and (vong_lap is None or n < vong_lap):
            self.kiem_tien_trinh()
            self.ngu(1.0)
            n += 1
        self.tat_het()
        return 0

    def tat_het(self) -> None:
        """SIGTERM mọi nhóm CÙNG LÚC, chờ chung tới DUNG_TOI_DA_S, rồi SIGKILL nhóm nào còn sống."""
        self.dung.set()
        con: list[tuple[str, _DangChay]] = []
        for dv in reversed(self.ds):
            dc = self.dang.pop(dv.ten, None)
            if dc is not None and _nhom_con_song(dc.proc):
                self._ghi("chay_pod", f"tắt {dv.ten}")
                _gui_nhom(dc.proc, giet=False)
                con.append((dv.ten, dc))
        han = time.monotonic() + DUNG_TOI_DA_S
        while time.monotonic() < han:
            for _, dc in con:
                dc.proc.poll()          # reap trưởng nhóm đã thoát, để nhóm của nó hết hẳn
            if not any(_nhom_con_song(dc.proc) for _, dc in con):
                break
            time.sleep(0.1)
        for ten, dc in con:
            if _nhom_con_song(dc.proc):
                self._ghi("chay_pod", f"{ten} không tắt hết sau {DUNG_TOI_DA_S:.0f} giây, giết cả nhóm")
                _gui_nhom(dc.proc, giet=True)
            dc.proc.wait()


# ---------------------------------------------------------------------------
# Dòng lệnh
# ---------------------------------------------------------------------------

def in_ke_hoach(ds: Sequence[DichVu]) -> str:
    dong = []
    for dv in ds:
        dong.append(f"== {dv.ten}  ({dv.anh})")
        dong.append(f"   lệnh: {shlex.join(dv.argv)}")
        dong.append(f"   thư mục: {dv.cwd}" + (f"   người chạy: {dv.user}" if dv.user else ""))
        dong.append(f"   biến (chỉ tên): {', '.join(dv.bien_khai) or '(không)'}")
        for g in dv.gan:
            dong.append(f"   gắn: {g.dich} -> {g.nguon}" + (" (ro, không ép)" if g.chi_doc else ""))
        if dv.phu_thuoc:
            dong.append(f"   chờ: {', '.join(f'{k} ({v})' for k, v in dv.phu_thuoc.items())}")
        if dv.kiem_khoe:
            dong.append(f"   kiểm khoẻ: {shlex.join(dv.kiem_khoe.lenh)} mỗi {dv.kiem_khoe.moi_s:.0f}s")
    return "\n".join(dong)


def _tham_so(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    sub = ap.add_subparsers(dest="lenh", required=True)
    for ten in ("ke-hoach", "chay"):
        s = sub.add_parser(ten)
        s.add_argument("--env-file", type=Path)
        s.add_argument("--du-lieu", type=Path, required=True, help="nơi đặt volume có tên (ổ mạng của pod)")
        s.add_argument("--profile", action="append", default=[])
        s.add_argument("--bo", action="append", default=[], help="service không chạy trên pod")
        s.add_argument("--brain-venv", type=Path)
        s.add_argument("--bat-buoc-manifest", action="append", default=[])
    sub.add_parser("anh-vllm")
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    for luong in (sys.stdout, sys.stderr):
        # Console Windows cp1252 văng UnicodeEncodeError khi in tiếng Việt (review #337 của Minh).
        if hasattr(luong, "reconfigure"):
            luong.reconfigure(encoding="utf-8", errors="replace")
    a = _tham_so(argv)
    try:
        if a.lenh == "anh-vllm":
            print(anh_vllm())
            return 0
        ds = ke_hoach(env_file=a.env_file, du_lieu=a.du_lieu, profiles=a.profile, bo=a.bo, brain_venv=a.brain_venv)
        if a.lenh == "ke-hoach":
            print(in_ke_hoach(ds))
            return 0
        kiem_manifest_bat_buoc(ds, a.bat_buoc_manifest)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            for dv in ds:
                if dv.user:
                    _ha_quyen(dv.user, {}, dv.bien_khai)     # người chạy không có trong ảnh: LỖI CẤU HÌNH trước khi bật gì
        for d in dung_gan(ds):
            print(f"[chay_pod] {d}")
    except CauHinhPodSai as e:
        print(f"[chay_pod] LỖI CẤU HÌNH: {e}", file=sys.stderr)
        return 2

    gs = GiamSat(ds)

    def _nhan_tin_hieu(so: int, _khung: Any) -> None:
        print(f"[chay_pod] nhận tín hiệu {so}, tắt mọi service", flush=True)
        gs.dung.set()

    for tin_hieu in (signal.SIGTERM, signal.SIGINT):
        signal.signal(tin_hieu, _nhan_tin_hieu)
    return gs.chay()


if __name__ == "__main__":
    sys.exit(main())
