"""
tests/offline_training/test_chay_pod.py — trình khởi động một container cho pod RunPod (#325).

Điều khoá ở đây là R4: pod KHÔNG có bản số liệu thứ hai. Số vLLM, lệnh, biến của Brain đều đến từ
`deploy/docker-compose.yml`; sửa compose là kế hoạch pod đổi theo (test chép compose ra tệp tạm, sửa, dựng lại).
Phần giám sát tiến trình chạy bằng tiến trình Python giả, không cần GPU, Docker hay Linux.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest
import yaml

from offline_training import chay_pod as cp
from offline_training.kiem_manifest import sha256

GOC = Path(__file__).resolve().parents[2]
COMPOSE = GOC / "deploy" / "docker-compose.yml"
DOCKERFILE_POD = GOC / "deploy" / "Dockerfile.pod"

ENV_TOI_THIEU = {"API_TOKEN": "token-gia", "TEXT_MODEL_DIR": "anser-v5", "PATH": os.environ.get("PATH", "")}


def _ke_hoach(tmp_path: Path, env: dict[str, str] | None = None, **kw):
    kw.setdefault("bo", ["tunnel"])
    return {dv.ten: dv for dv in cp.ke_hoach(env_file=None, du_lieu=tmp_path / "du_lieu",
                                             moi_truong={**ENV_TOI_THIEU, **(env or {})}, **kw)}


def _compose():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


# ---------------------------------------------------------------------------
# Một nguồn (R4)
# ---------------------------------------------------------------------------

def test_so_vllm_den_tu_compose(tmp_path):
    kh = _ke_hoach(tmp_path, profiles=["vision"])
    van_ban = COMPOSE.read_text(encoding="utf-8")
    for bien in ("TEXT_MAX_MODEL_LEN", "TEXT_GPU_FRACTION"):
        mac_dinh = re.search(rf"\${{{bien}:-([^}}]+)}}", van_ban).group(1)
        assert mac_dinh in kh["vllm-text"].argv[-1], bien
    for bien in ("VISION_MAX_MODEL_LEN", "VISION_GPU_FRACTION"):
        mac_dinh = re.search(rf"\${{{bien}:-([^}}]+)}}", van_ban).group(1)
        assert any(a.endswith("=" + mac_dinh) for a in kh["vllm-vision"].argv), bien
    assert '--limit-mm-per-prompt={"image":2}' in kh["vllm-vision"].argv


def test_sua_compose_thi_ke_hoach_doi_theo(tmp_path):
    """Không có bản sao: đổi số trong compose (tệp tạm) là lệnh pod đổi."""
    cop = tmp_path / "deploy" / "docker-compose.yml"
    cop.parent.mkdir()
    cop.write_text(COMPOSE.read_text(encoding="utf-8").replace("TEXT_GPU_FRACTION:-0.43", "TEXT_GPU_FRACTION:-0.31"),
                   encoding="utf-8")
    kh = _ke_hoach(tmp_path, compose=cop)
    assert "--gpu-memory-utilization=0.31" in kh["vllm-text"].argv[-1]


def test_brain_nhan_dung_bo_bien_compose_khai(tmp_path):
    """Thành nhắc ở #322: biến thêm vào compose phải tới được pod. Ở đây tự động, vì cùng một nguồn:
    `KB_MAX_CHUNKS_PER_DOC` và `KB_RERANKER_MAX_LENGTH` (#322) vào tập này ngay khi chúng có trong compose."""
    kh = _ke_hoach(tmp_path, env={"FUEL_PRICE_MAX_DAYS": "5", "KB_WORKSPACE_ID": "kho-thu"})
    assert set(kh["brain"].bien_khai) == set(_compose()["brain"]["environment"])
    assert kh["brain"].env["FUEL_PRICE_MAX_DAYS"] == "5"
    assert kh["brain"].env["KB_WORKSPACE_ID"] == "kho-thu"
    assert kh["brain"].env["ENV"] == "SERVER"


def test_brain_chay_dung_cmd_workdir_user_cua_dockerfile(tmp_path):
    df = cp.doc_dockerfile(GOC / "deploy" / "Dockerfile")
    kh = _ke_hoach(tmp_path, brain_venv=Path("/opt/brain"))
    assert kh["brain"].argv == df["cmd"]
    assert (kh["brain"].cwd, kh["brain"].user) == (df["workdir"], df["user"])
    assert kh["brain"].env["PATH"].split(os.pathsep)[0] == str(Path("/opt/brain") / "bin")


def test_vllm_vision_bat_sau_khi_text_khoe(tmp_path):
    """Thứ tự của phiên đo (demo_colab bật lần lượt). Khai ở compose, pod theo."""
    assert _compose()["vllm-vision"]["depends_on"]["vllm-text"]["condition"] == "service_healthy"
    thu_tu = list(_ke_hoach(tmp_path, profiles=["vision"]))
    assert thu_tu.index("vllm-text") < thu_tu.index("vllm-vision")
    # Redis không phải chờ ai: bật trước mọi service phải chờ vLLM nạp trọng số.
    assert thu_tu.index("redis") < thu_tu.index("vllm-vision")


# ---------------------------------------------------------------------------
# Mạng và biến
# ---------------------------------------------------------------------------

def test_url_service_thanh_127_va_qua_kiem_url_noi_bo(tmp_path):
    from src.core.serving import kiem_url_noi_bo

    kh = _ke_hoach(tmp_path, env={"VLLM_VISION_BASE_URL": "http://vllm-vision:8002"}, profiles=["vision"])
    env = kh["brain"].env
    assert env["VLLM_BASE_URL"] == "http://127.0.0.1:8001"
    assert env["VLLM_VISION_BASE_URL"] == "http://127.0.0.1:8002"
    assert env["REDIS_URL"] == "redis://127.0.0.1:6379/0"
    assert kh["sao-luu-redis"].env["REDIS_URL"] == "redis://127.0.0.1:6379/0"
    kiem_url_noi_bo(env["VLLM_BASE_URL"])
    kiem_url_noi_bo(env["VLLM_VISION_BASE_URL"], "VLLM_VISION_BASE_URL")


def test_bien_cua_env_khong_lot_sang_tien_trinh_khac(tmp_path):
    """Như container: API_TOKEN của .env chỉ tới Brain dưới tên compose khai (API_AUTH_TOKEN)."""
    kh = _ke_hoach(tmp_path, env={"API_TOKEN": "bi-mat", "BIEN_CUA_ANH": "1"})
    assert "API_TOKEN" not in kh["vllm-text"].env and "API_TOKEN" not in kh["brain"].env
    assert kh["brain"].env["API_AUTH_TOKEN"] == "bi-mat"
    assert kh["vllm-text"].env["BIEN_CUA_ANH"] == "1"


def test_dau_dola_kep_de_shell_trong_container_mo_rong(tmp_path):
    kh = _ke_hoach(tmp_path, env={"TEXT_QUANTIZATION": "awq"})
    assert "${TEXT_QUANTIZATION:+--quantization=$TEXT_QUANTIZATION}" in kh["vllm-text"].argv[-1]
    assert kh["vllm-text"].argv[:2] == ["/bin/sh", "-c"]
    assert kh["vllm-text"].env["TEXT_QUANTIZATION"] == "awq"


@pytest.mark.parametrize("mau,nguon,ky_vong", [
    ("${A}", {"A": "x"}, "x"),
    ("${A}", {}, ""),
    ("${A:-d}", {"A": ""}, "d"),
    ("${A-d}", {"A": ""}, ""),
    ("${A:+c}", {"A": "1"}, "c"),
    ("${A:+c}", {"A": ""}, ""),
    ("$$A $${A}", {"A": "x"}, "$A ${A}"),
    ("$A/b", {"A": "x"}, "x/b"),
])
def test_noi_suy_nhu_compose(mau, nguon, ky_vong):
    assert cp.noi_suy(mau, nguon) == ky_vong


def test_thieu_bien_bat_buoc_bao_ten_bien(tmp_path):
    with pytest.raises(cp.CauHinhPodSai, match="API_TOKEN"):
        cp.ke_hoach(env_file=None, du_lieu=tmp_path, bo=["tunnel"], moi_truong={"TEXT_MODEL_DIR": "x"})


def test_service_bo_qua_thi_khong_doi_bien_cua_no(tmp_path):
    _ke_hoach(tmp_path)          # không có CLOUDFLARE_TUNNEL_TOKEN mà vẫn dựng được
    with pytest.raises(cp.CauHinhPodSai, match="CLOUDFLARE_TUNNEL_TOKEN"):
        _ke_hoach(tmp_path, bo=[])
    with pytest.raises(cp.CauHinhPodSai, match="chưa biết cách chạy ảnh"):
        _ke_hoach(tmp_path, bo=[], env={"CLOUDFLARE_TUNNEL_TOKEN": "x"})


def test_bo_service_ma_service_khac_can_thi_loi(tmp_path):
    with pytest.raises(cp.CauHinhPodSai, match="brain cần redis"):
        _ke_hoach(tmp_path, bo=["tunnel", "redis"])


def test_ten_sai_bao_loi(tmp_path):
    with pytest.raises(cp.CauHinhPodSai, match="--bo khong-co"):
        _ke_hoach(tmp_path, bo=["khong-co"])
    with pytest.raises(cp.CauHinhPodSai, match="--profile gpu"):
        _ke_hoach(tmp_path, profiles=["gpu"])


def test_doc_tep_env(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# chú thích\n\nA=1\nexport B='hai ba'\nC=\"x\"\nD=gia # chú thích\nE=\n", encoding="utf-8")
    assert cp.doc_tep_env(p) == {"A": "1", "B": "hai ba", "C": "x", "D": "gia", "E": ""}


def test_moi_truong_tien_trinh_thang_tep_env(tmp_path):
    p = tmp_path / ".env"
    p.write_text("KB_MAX_CHUNKS_PER_DOC=120\nAPI_TOKEN=a\nTEXT_MODEL_DIR=m\n", encoding="utf-8")
    ds = cp.ke_hoach(env_file=p, du_lieu=tmp_path, bo=["tunnel"], moi_truong={"KB_MAX_CHUNKS_PER_DOC": "77"})
    assert {d.ten: d for d in ds}["brain"].env["KB_MAX_CHUNKS_PER_DOC"] == "77"


# ---------------------------------------------------------------------------
# Ảnh Docker của pod
# ---------------------------------------------------------------------------

def _tham_so_mac_dinh_cua_anh() -> list[str]:
    van_ban = re.sub(r"\\\n", " ", DOCKERFILE_POD.read_text(encoding="utf-8"))
    entry = json.loads(re.search(r"^ENTRYPOINT (\[.*\])$", van_ban, re.M).group(1))
    cmd = json.loads(re.search(r"^CMD (\[.*\])$", van_ban, re.M).group(1))
    assert entry[:2] == ["/usr/bin/tini", "--"], "tini là PID 1: dọn tiến trình mồ côi của vLLM (review #337)"
    assert entry[3] == "offline_training/chay_pod.py"
    return entry[4:] + cmd


def test_dockerfile_pod_lay_ban_vllm_tu_compose():
    van_ban = DOCKERFILE_POD.read_text(encoding="utf-8")
    assert re.search(r"^ARG VLLM_IMAGE$", van_ban, re.M), "không mặc định: thiếu --build-arg thì build dừng"
    assert re.search(r"^FROM \$\{VLLM_IMAGE\}$", van_ban, re.M)
    assert cp.anh_vllm() == _compose()["vllm-text"]["image"] == _compose()["vllm-vision"]["image"]


def test_dockerfile_pod_chep_dung_hai_tep_chay_pod_doc_va_khong_chep_ca_deploy():
    van_ban = DOCKERFILE_POD.read_text(encoding="utf-8")
    assert "COPY deploy/docker-compose.yml deploy/Dockerfile ./deploy/" in van_ban
    assert not re.search(r"^COPY deploy/? ", van_ban, re.M), "chép cả deploy/ là chép luôn deploy/.env (R2b)"
    assert not re.search(r"^COPY \. ", van_ban, re.M)


def test_dockerfile_pod_cai_theo_tep_khoa_nhu_dockerfile_brain():
    """Ảnh pod và ảnh Brain cài cùng một bộ gói: bộ CI đã quét lỗ hổng (#197, review #337)."""
    van_ban = re.sub(r"\\\n", " ", DOCKERFILE_POD.read_text(encoding="utf-8"))
    assert re.search(r"^COPY requirements\.txt requirements\.lock \./$", van_ban, re.M)
    assert "grep -oE '^torch==[0-9.]+' requirements.lock" in van_ban, "torch phải ghim theo tệp khoá, từ kho CPU"
    assert "-r requirements.txt -c requirements.lock" in van_ban
    assert not re.search(r"whl/cpu torch(\s|$)", van_ban), "torch không ghim thì ảnh pod lệch bộ gói CI"


def test_workflow_anh_pod_lay_ban_vllm_tu_compose_va_the_co_dinh():
    """Workflow dựng ảnh không ghi tay bản vLLM (R4), không đẩy `latest`, không dùng secret ngoài GITHUB_TOKEN (#374)."""
    van_ban = (GOC / ".github" / "workflows" / "anh-pod.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(van_ban)
    assert "offline_training/chay_pod.py anh-vllm" in van_ban
    assert "vllm/vllm-openai:" not in van_ban, "bản vLLM chỉ sống ở compose"
    assert ":latest" not in van_ban and "${GITHUB_SHA::7}" in van_ban
    assert set(re.findall(r"secrets\.(\w+)", van_ban)) == {"GITHUB_TOKEN"}
    assert wf["permissions"] == {"contents": "read"}, "quyền ghi package chỉ cấp cho job build"
    buoc = [b.get("name", "") for b in wf["jobs"]["build"]["steps"]]
    assert buoc.index("Kiểm ảnh trước khi đẩy") < buoc.index("Đẩy lên GHCR")


def test_tham_so_mac_dinh_cua_anh_dung_duoc_voi_compose_hien_tai(tmp_path):
    """Service trong --bo, --profile, --bat-buoc-manifest của ảnh phải có thật trong compose."""
    a = cp._tham_so(_tham_so_mac_dinh_cua_anh())
    assert a.lenh == "chay"
    ds = _ke_hoach(tmp_path, profiles=a.profile, bo=a.bo, brain_venv=a.brain_venv)
    assert set(a.bat_buoc_manifest) <= set(ds)
    assert "brain" in ds and "redis" in ds and "vllm-vision" in ds


# ---------------------------------------------------------------------------
# Manifest trọng số (#271)
# ---------------------------------------------------------------------------

def _thu_muc_model(tmp_path: Path, ghi_manifest: bool = True, sai: bool = False) -> Path:
    models = tmp_path / "models"
    vis = models / "vis"
    vis.mkdir(parents=True)
    (vis / "model.safetensors").write_bytes(b"trong so")
    if ghi_manifest:
        ma = "0" * 64 if sai else sha256(vis / "model.safetensors")
        (vis / "MANIFEST.sha256").write_text(f"{ma}  model.safetensors\n", encoding="utf-8")
    return models


@pytest.mark.parametrize("ghi,sai,loi", [(True, False, None), (False, False, "thiếu MANIFEST"), (True, True, "sai mã băm")])
def test_manifest_bat_buoc(tmp_path, ghi, sai, loi):
    models = _thu_muc_model(tmp_path, ghi, sai)
    ds = cp.ke_hoach(env_file=None, du_lieu=tmp_path, bo=["tunnel"], profiles=["vision"],
                     moi_truong={**ENV_TOI_THIEU, "MODELS_DIR": str(models), "VISION_MODEL_ID": "/models/vis"})
    if loi is None:
        cp.kiem_manifest_bat_buoc(ds, ["vllm-vision"])
    else:
        with pytest.raises(cp.CauHinhPodSai, match=loi):
            cp.kiem_manifest_bat_buoc(ds, ["vllm-vision"])


def test_manifest_bat_buoc_ma_model_tai_tu_hub_thi_loi(tmp_path):
    ds = cp.ke_hoach(env_file=None, du_lieu=tmp_path, bo=["tunnel"], profiles=["vision"], moi_truong=ENV_TOI_THIEU)
    with pytest.raises(cp.CauHinhPodSai, match="không thấy thư mục trọng số cục bộ"):
        cp.kiem_manifest_bat_buoc(ds, ["vllm-vision"])


def test_tim_thu_muc_trong_so_trong_lenh_shell_cua_vllm_text(tmp_path):
    ds = {d.ten: d for d in cp.ke_hoach(env_file=None, du_lieu=tmp_path, bo=["tunnel"],
                                        moi_truong={**ENV_TOI_THIEU, "MODELS_DIR": "/w/models"})}
    assert cp._thu_muc_trong_so(ds["vllm-text"]) == [Path("/w/models") / "anser-v5"]


# ---------------------------------------------------------------------------
# Volume thành liên kết
# ---------------------------------------------------------------------------

def _co_symlink(tmp_path: Path) -> bool:
    try:
        (tmp_path / "_l").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        return False
    (tmp_path / "_l").unlink()
    return True


def test_dung_gan_tao_lien_ket_va_chay_lai_khong_doi_gi(tmp_path):
    if not _co_symlink(tmp_path):
        pytest.skip("máy này không cho tạo liên kết tượng trưng (Windows không bật Developer Mode)")
    du_lieu, goc = tmp_path / "du_lieu", tmp_path / "goc"
    ds = cp.ke_hoach(env_file=None, du_lieu=du_lieu, bo=["tunnel"],
                     moi_truong={**ENV_TOI_THIEU, "MODELS_DIR": str(tmp_path / "models")})
    nhat_ky = cp.dung_gan(ds, goc_he_thong=goc, doi_chu=False)
    assert (goc / "data").resolve() == (du_lieu / "redis-data").resolve()
    assert (goc / "redis-data").resolve() == (du_lieu / "redis-data").resolve()
    assert (goc / "app" / "data" / "vector_db").resolve() == (du_lieu / "vector-db").resolve()
    assert (goc / "models").resolve() == (tmp_path / "models").resolve()
    assert any("không ép" in d for d in nhat_ky)
    assert cp.dung_gan(ds, goc_he_thong=goc, doi_chu=False) == []


def test_dung_gan_khong_de_thu_muc_dang_co_du_lieu(tmp_path):
    if not _co_symlink(tmp_path):
        pytest.skip("máy này không cho tạo liên kết tượng trưng")
    goc = tmp_path / "goc"
    (goc / "data").mkdir(parents=True)
    (goc / "data" / "dump.rdb").write_bytes(b"x")
    ds = cp.ke_hoach(env_file=None, du_lieu=tmp_path / "du_lieu", bo=["tunnel"], moi_truong=ENV_TOI_THIEU)
    with pytest.raises(cp.CauHinhPodSai, match="đã có dữ liệu"):
        cp.dung_gan(ds, goc_he_thong=goc, doi_chu=False)


def test_hai_service_gan_cung_dich_vao_hai_noi_thi_loi(tmp_path):
    a = cp.DichVu("a", [], {}, "/", None, [cp.Gan(Path("/x"), "/models", False, True)], None, {}, False)
    b = cp.DichVu("b", [], {}, "/", None, [cp.Gan(Path("/y"), "/models", False, True)], None, {}, False)
    with pytest.raises(cp.CauHinhPodSai, match="/models"):
        cp._kiem_gan_khong_xung_dot([a, b])


# ---------------------------------------------------------------------------
# Giám sát: tiến trình Python giả
# ---------------------------------------------------------------------------

def _dv(ten, ma, *, khoe=None, phu_thuoc=None, khoi_lai=True, so_lan=1000, cho_dau=0.0):
    # Chờ khoẻ có hạn (`so_lan` lần hỏng liền sau `cho_dau` giây): mặc định rộng để test cũ không đổi nghĩa.
    kk = cp.KiemKhoe((sys.executable, "-c", khoe), 0.05, 5, so_lan, cho_dau) if khoe else None
    return cp.DichVu(ten, [sys.executable, "-c", ma], dict(os.environ), str(Path.cwd()), None, [], kk,
                     phu_thuoc or {}, khoi_lai)


def test_cho_khoe_roi_moi_bat_service_phu_thuoc(tmp_path):
    co = tmp_path / "khoe"
    a = _dv("a", f"import time,pathlib; time.sleep(0.3); pathlib.Path(r'{co}').touch(); time.sleep(30)",
            khoe=f"import pathlib,sys; sys.exit(0 if pathlib.Path(r'{co}').exists() else 1)")
    b = _dv("b", f"import pathlib,sys; sys.exit(0 if pathlib.Path(r'{co}').exists() else 3)",
            phu_thuoc={"a": "service_healthy"}, khoi_lai=False)
    nhat_ky: list[str] = []
    gs = cp.GiamSat([a, b], in_ra=nhat_ky.append)
    gs.chay(vong_lap=2)
    assert any("a khoẻ sau" in d for d in nhat_ky)
    assert any("b thoát mã 0" in d for d in nhat_ky), nhat_ky
    assert any("tắt a" in d for d in nhat_ky)


def test_tien_trinh_chet_thi_bat_lai(tmp_path):
    dem = tmp_path / "dem"
    c = _dv("c", f"import pathlib; p=pathlib.Path(r'{dem}'); p.write_text(str(int(p.read_text() or 0)+1) if p.exists() else '1')")
    nhat_ky: list[str] = []
    gs = cp.GiamSat([c], in_ra=nhat_ky.append, ngu=lambda s: time.sleep(min(s, 0.2)))
    gs.chay(vong_lap=8)
    assert int(dem.read_text()) >= 2
    assert any("bật lại sau" in d for d in nhat_ky)


def test_dau_ra_cua_service_co_tien_to_ten():
    d = _dv("brain", "print('xin chao')", khoi_lai=False)
    nhat_ky: list[str] = []
    gs = cp.GiamSat([d], in_ra=nhat_ky.append)
    gs.chay(vong_lap=2)
    gs.dang.clear()
    time.sleep(0.2)
    assert "[brain] xin chao" in nhat_ky


def test_ke_hoach_khong_in_gia_tri_bien(tmp_path, capsys):
    p = tmp_path / ".env"
    p.write_text("API_TOKEN=gia-tri-bi-mat-123\nTEXT_MODEL_DIR=m\n", encoding="utf-8")
    assert cp.main(["ke-hoach", "--env-file", str(p), "--du-lieu", str(tmp_path), "--bo", "tunnel"]) == 0
    ra = capsys.readouterr().out
    assert "API_AUTH_TOKEN" in ra and "gia-tri-bi-mat-123" not in ra


def test_loi_cau_hinh_thoat_ma_2(tmp_path, capsys):
    assert cp.main(["ke-hoach", "--du-lieu", str(tmp_path), "--bo", "khong-co"]) == 2
    assert "LỖI CẤU HÌNH" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Review #337 của Thành: nhóm tiến trình, chờ service restart: no, TEXT_MODEL_DIR tuyệt đối
# ---------------------------------------------------------------------------

def test_text_model_dir_tuyet_doi_bi_chan_truoc_khi_bat(tmp_path):
    """`/models/${TEXT_MODEL_DIR}` với đường dẫn tuyệt đối thành `/models//...`: vLLM không thấy model, lúc đã trả tiền GPU."""
    with pytest.raises(cp.CauHinhPodSai, match="TEXT_MODEL_DIR"):
        _ke_hoach(tmp_path, env={"TEXT_MODEL_DIR": "/workspace/anser/models/anser-v5"})
    assert "/models/anser-v5" in " ".join(_ke_hoach(tmp_path)["vllm-text"].argv)


def test_service_restart_no_chet_khi_dang_duoc_cho_thi_dung_khong_cho_mai(tmp_path):
    a = _dv("a", "import sys; sys.exit(3)", khoe="import sys; sys.exit(1)", khoi_lai=False)
    b = _dv("b", "print('khong duoc bat')", phu_thuoc={"a": "service_healthy"}, khoi_lai=False)
    nhat_ky: list[str] = []
    gs = cp.GiamSat([a, b], in_ra=nhat_ky.append, ngu=lambda s: time.sleep(min(s, 0.05)))
    t0 = time.monotonic()
    assert gs.chay(vong_lap=2) == 1
    assert time.monotonic() - t0 < 20
    assert any("thoát trước khi khoẻ" in d or "không còn chạy" in d for d in nhat_ky), nhat_ky
    assert not any("không khoẻ sau" in d for d in nhat_ky), "phải dừng vì a thoát, không phải vì hết hạn chờ"
    assert not any("bật b" in d for d in nhat_ky)


class _ProcKhongChiuTat:
    pid = 424242

    def poll(self):
        return None

    def wait(self, timeout=None):
        if timeout is not None:
            raise cp.subprocess.TimeoutExpired("x", timeout)
        return -9


def test_nhom_khong_tat_trong_han_thi_giet_ca_nhom(monkeypatch):
    """Chạy trên mọi hệ: SIGTERM cho cả nhóm trước, quá hạn thì SIGKILL cho cả nhóm (không chỉ tiến trình con trực tiếp)."""
    goi: list[bool] = []
    monkeypatch.setattr(cp, "_gui_nhom", lambda proc, giet: goi.append(giet))
    monkeypatch.setattr(cp, "_nhom_con_song", lambda proc: True)
    monkeypatch.setattr(cp, "DUNG_TOI_DA_S", 0.2)
    dv = _dv("vllm-text", "pass")
    nhat_ky: list[str] = []
    gs = cp.GiamSat([dv], in_ra=nhat_ky.append)
    gs.dang["vllm-text"] = cp._DangChay(dv, _ProcKhongChiuTat(), 0.0)
    gs.tat_het()
    assert goi == [False, True]
    assert any("giết cả nhóm" in d for d in nhat_ky)


def _con_song(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _cho_chet(pids: list[int], giay: float = 5.0) -> list[int]:
    han = time.monotonic() + giay
    while time.monotonic() < han and any(_con_song(p) for p in pids):
        time.sleep(0.05)
    return [p for p in pids if _con_song(p)]


def _tach_chau(tep: Path, duoi: str) -> str:
    """Tiến trình con tự tách một tiến trình cháu (như vLLM tách EngineCore), ghi pid cháu ra tệp."""
    return ("import subprocess,sys,time; "
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
            f"open(r'{tep}','a').write(str(p.pid)+' '); time.sleep(0.2); {duoi}")


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="nhóm tiến trình POSIX; pod là Linux, CI chạy Linux")
def test_tat_het_giet_ca_tien_trinh_chau(tmp_path):
    tep = tmp_path / "chau"
    gs = cp.GiamSat([_dv("vllm-text", _tach_chau(tep, "time.sleep(60)"))], in_ra=lambda s: None)
    gs._bat(gs.ds[0])
    han = time.monotonic() + 5
    while not tep.exists() and time.monotonic() < han:
        time.sleep(0.05)
    chau = [int(x) for x in tep.read_text().split()]
    assert chau and all(_con_song(p) for p in chau)
    gs.tat_het()
    assert _cho_chet(chau) == [], "tiến trình cháu (EngineCore) còn sống sau khi tắt: vẫn giữ VRAM"


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="nhóm tiến trình POSIX; pod là Linux, CI chạy Linux")
def test_service_chet_thi_don_chau_truoc_khi_bat_lai(tmp_path):
    tep = tmp_path / "chau"
    nhat_ky: list[str] = []
    gs = cp.GiamSat([_dv("vllm-text", _tach_chau(tep, "sys.exit(1)"))], in_ra=nhat_ky.append,
                    ngu=lambda s: time.sleep(min(s, 0.3)))
    gs.chay(vong_lap=6)
    chau = [int(x) for x in tep.read_text().split()]
    assert len(chau) >= 2, "phải chết rồi được bật lại ít nhất một lần"
    assert any("còn tiến trình con trong nhóm" in d for d in nhat_ky), nhat_ky
    assert _cho_chet(chau) == []


# ---------------------------------------------------------------------------
# Review #337 của Minh (14/12)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("dong, ky_vong", [
    ("API_TOKEN='s3cr3t' # token cho Brain", "s3cr3t"),
    ('API_TOKEN="s3cr3t"   # token', "s3cr3t"),
    ("API_TOKEN='a # khong phai chu thich'", "a # khong phai chu thich"),
    ("API_TOKEN=s3cr3t # chu thich", "s3cr3t"),
    ("API_TOKEN=a#b", "a#b"),
    ("export API_TOKEN='s3cr3t'", "s3cr3t"),
])
def test_doc_tep_env_nhay_kem_chu_thich_nhu_compose(tmp_path, dong, ky_vong):
    """Bản trước: `API_TOKEN='s3cr3t' # ...` ra `'s3cr3t'` còn nguyên nháy (compose ra `s3cr3t`), mọi yêu cầu 401."""
    p = tmp_path / ".env"
    p.write_text(dong + "\n", encoding="utf-8")
    assert cp.doc_tep_env(p) == {"API_TOKEN": ky_vong}


@pytest.mark.parametrize("dong", ["API_TOKEN='s3cr3t", "API_TOKEN='a' b"])
def test_doc_tep_env_nhay_hong_la_loi_cau_hinh(tmp_path, dong):
    p = tmp_path / ".env"
    p.write_text(dong + "\n", encoding="utf-8")
    with pytest.raises(cp.CauHinhPodSai, match="API_TOKEN"):
        cp.doc_tep_env(p)


def test_doi_host_ca_url_co_thong_tin_dang_nhap():
    assert cp._doi_host_noi_bo("redis://:mk@redis:6379/0", ["redis"]) == "redis://:mk@127.0.0.1:6379/0"
    assert cp._doi_host_noi_bo("redis://u:mk@redis/0", ["redis"]) == "redis://u:mk@127.0.0.1/0"
    assert cp._doi_host_noi_bo("http://vllm-text:8001/v1", ["vllm-text"]) == "http://127.0.0.1:8001/v1"
    assert cp._doi_host_noi_bo("http://redisx:1/", ["redis"]) == "http://redisx:1/", "không đổi tên host chỉ trùng tiền tố"


def test_bien_runpod_va_bi_mat_khong_lot_sang_service(tmp_path):
    """Container của compose không thấy môi trường máy chủ; trên pod RunPod tiêm `RUNPOD_API_KEY`... vào trình khởi động."""
    them = {"RUNPOD_API_KEY": "rp-bi-mat", "RUNPOD_POD_ID": "x", "PUBLIC_KEY": "ssh-rsa", "JUPYTER_PASSWORD": "p",
            "MOT_SECRET_KHAC": "s", "LD_LIBRARY_PATH": "/usr/local/cuda/lib64", "VLLM_USAGE_SOURCE": "docker"}
    ds = _ke_hoach(tmp_path, env=them, profiles=["vision"])
    for ten in ("brain", "vllm-text", "redis"):
        env = ds[ten].env
        for k in ("RUNPOD_API_KEY", "RUNPOD_POD_ID", "PUBLIC_KEY", "JUPYTER_PASSWORD", "MOT_SECRET_KHAC"):
            assert k not in env, (ten, k)
        assert env["LD_LIBRARY_PATH"] == "/usr/local/cuda/lib64", "biến của ẢNH (CUDA) vLLM cần, container compose có thấy"
        assert "rp-bi-mat" not in env.values()
    assert ds["brain"].env["API_AUTH_TOKEN"] == "token-gia", "biến compose khai cho service vẫn tới, dù tên có TOKEN"


def test_ngu_mac_dinh_thuc_day_ngay_khi_co_tin_hieu():
    """Bản trước ngủ bằng `time.sleep`: SIGTERM đến lúc đang chờ bật lại 60 giây thì 60 giây sau mới thấy, Docker đã SIGKILL."""
    import threading
    gs = cp.GiamSat([], in_ra=lambda s: None)
    threading.Timer(0.2, gs.dung.set).start()
    t0 = time.monotonic()
    gs.ngu(30)
    assert time.monotonic() - t0 < 5


def test_cho_khoe_co_han_nhu_compose(tmp_path):
    """Hỏng trong `start_period` không tính; sau đó hỏng `retries` lần liền là unhealthy: dừng, thoát 1, không chờ mãi."""
    a = _dv("a", "import time; time.sleep(30)", khoe="import sys; sys.exit(1)", so_lan=3, cho_dau=0.5)
    b = _dv("b", "print('khong duoc bat')", phu_thuoc={"a": "service_healthy"}, khoi_lai=False)
    nhat_ky: list[str] = []
    gs = cp.GiamSat([a, b], in_ra=nhat_ky.append, ngu=lambda s: time.sleep(min(s, 0.05)))
    t0 = time.monotonic()
    assert gs.chay(vong_lap=2) == 1
    assert 0.5 <= time.monotonic() - t0 < 20, "phải chờ hết start_period rồi mới tính lần hỏng"
    assert any("không khoẻ sau" in d for d in nhat_ky), nhat_ky
    assert not any("bật b" in d for d in nhat_ky)


class _ProcBuong:
    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return None

    def wait(self, timeout=None):
        return -9


def test_tat_het_gui_sigterm_moi_service_cung_luc_va_chung_mot_han(monkeypatch):
    """Tắt lần lượt 10 giây mỗi service thì service cuối không bao giờ được tắt sạch trước SIGKILL của Docker."""
    goi: list[tuple[int, bool]] = []
    monkeypatch.setattr(cp, "_gui_nhom", lambda proc, giet: goi.append((proc.pid, giet)))
    monkeypatch.setattr(cp, "_nhom_con_song", lambda proc: True)
    monkeypatch.setattr(cp, "DUNG_TOI_DA_S", 0.3)
    a, b = _dv("a", "pass"), _dv("b", "pass")
    gs = cp.GiamSat([a, b], in_ra=lambda s: None)
    gs.dang["a"] = cp._DangChay(a, _ProcBuong(1), 0.0)
    gs.dang["b"] = cp._DangChay(b, _ProcBuong(2), 0.0)
    t0 = time.monotonic()
    gs.tat_het()
    assert time.monotonic() - t0 < 0.55, "hạn chung, không phải 0,3 giây mỗi service"
    assert goi[:2] == [(2, False), (1, False)], "SIGTERM cho mọi service trước (ngược thứ tự bật)"
    assert sorted(goi[2:]) == [(1, True), (2, True)]


@pytest.mark.skipif(sys.platform == "win32", reason="hạ quyền người chạy (pwd) chỉ có trên Linux")
def test_ha_quyen_dat_home_gid_va_bo_nhom_phu_nhu_docker_user():
    """`Popen(user=)` chỉ đổi uid: HOME vẫn /root, gid 0, nên Brain không ghi được ~/.cache/huggingface (Minh, Linux thật)."""
    import pwd
    u = pwd.getpwuid(os.getuid())
    env = {"HOME": "/root"}
    kw = cp._ha_quyen(u.pw_name, env)
    assert kw == {"user": u.pw_uid, "group": u.pw_gid, "extra_groups": []}
    assert env["HOME"] == u.pw_dir and env["USER"] == u.pw_name
    env2 = {"HOME": "/khai/trong/compose"}
    cp._ha_quyen(u.pw_name, env2, ["HOME"])
    assert env2["HOME"] == "/khai/trong/compose", "HOME compose khai cho service thì giữ, như Docker"
    with pytest.raises(cp.CauHinhPodSai, match="khong-co-nguoi-nay"):
        cp._ha_quyen("khong-co-nguoi-nay", {})


def _manifest(tmp_path: Path, dong: str, them_tep: str | None = None) -> Path:
    d = tmp_path / "vis"
    d.mkdir(parents=True)
    (d / "model.safetensors").write_bytes(b"trong so")
    if them_tep:
        (d / them_tep).write_text("{}", encoding="utf-8")
    (d / "MANIFEST.sha256").write_text(dong.replace("{ma}", sha256(d / "model.safetensors")), encoding="utf-8")
    return d


def test_manifest_nghiem_rong_thua_tep_dong_hong(tmp_path):
    from offline_training.kiem_manifest import kiem_manifest
    rong = _manifest(tmp_path / "1", "")
    assert kiem_manifest(rong) == [], "không nghiêm (demo_colab): hành vi cũ, không kết luận"
    assert "MANIFEST.sha256 không liệt kê tệp nào" in kiem_manifest(rong, nghiem=True)
    thua = _manifest(tmp_path / "2", "{ma}  model.safetensors\n", them_tep="config.json")
    assert kiem_manifest(thua) == []
    assert kiem_manifest(thua, nghiem=True) == ["config.json không có trong MANIFEST.sha256"]
    hong = _manifest(tmp_path / "3", "chimotchu\n{ma}  model.safetensors\n")
    assert kiem_manifest(hong, nghiem=True) == ["dòng 1 của MANIFEST.sha256 hỏng (cần 'mã băm  tên tệp')"]
    du = _manifest(tmp_path / "4", "{ma}  model.safetensors\n")
    assert kiem_manifest(du, nghiem=True) == []
