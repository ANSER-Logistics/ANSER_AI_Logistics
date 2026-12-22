"""
`requirements.lock` phải khớp `requirements.txt`, và lý do bỏ qua lỗ hổng trong `ci.yml` phải còn đúng (#197).

Ảnh Docker và CI cài với `-c requirements.lock`. Tệp khoá lệch khỏi `requirements.txt` thì pip báo xung đột lúc dựng ảnh,
hoặc tệ hơn: một gói mới thêm không được khoá và không được quét.
"""

from __future__ import annotations

import re
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

GOC = Path(__file__).resolve().parents[2]


def _yeu_cau(ten_tep: str) -> list[Requirement]:
    dong = (d.split(" #", 1)[0].strip() for d in (GOC / ten_tep).read_text(encoding="utf-8").splitlines())
    return [Requirement(d) for d in dong if d and not d.startswith(("#", "-"))]


def test_moi_goi_trong_requirements_deu_duoc_khoa_dung_khoang():
    khoa: dict[str, list[str]] = {}
    for yc in _yeu_cau("requirements.lock"):
        khoa.setdefault(canonicalize_name(yc.name), []).append(next(iter(yc.specifier)).version)
    loi = []
    for yc in _yeu_cau("requirements.txt"):
        ban = khoa.get(canonicalize_name(yc.name))
        if not ban:
            loi.append(f"{yc.name}: không có trong tệp khoá")
        elif not all(yc.specifier.contains(v, prereleases=True) for v in ban):
            loi.append(f"{yc.name}: khoá {ban} nằm ngoài khoảng `{yc.specifier}`")
    assert not loi, "Sinh lại requirements.lock (lệnh ở hai dòng đầu của tệp):\n" + "\n".join(loi)


def test_dong_nao_cua_tep_khoa_cung_ghim_cung():
    assert all(len(yc.specifier) == 1 and next(iter(yc.specifier)).operator == "==" for yc in _yeu_cau("requirements.lock"))


def test_khong_dung_may_chu_chroma():
    """CI bỏ qua bốn lỗ hổng chromadb vì cả bốn nằm ở HTTP API của máy chủ Chroma. Dựng máy chủ thì phải xét lại."""
    tep = [*GOC.glob("src/**/*.py"), *GOC.glob("deploy/**/*.yml"), *GOC.glob("deploy/**/*.sh")]
    dung = [str(p.relative_to(GOC)) for p in tep if re.search(r"HttpClient\(.*chroma|chromadb\.(Async)?HttpClient|chroma run|chromadb/chroma", p.read_text(encoding="utf-8"))]
    assert not dung, f"Có dùng máy chủ Chroma ở {dung}: bỏ `--ignore-vuln` của chromadb trong ci.yml và đánh giá lại."


def test_khong_import_orjson_truc_tiep():
    """CI bỏ qua các lỗ hổng `orjson` vì gói này chỉ tới Brain qua chromadb (máy khách HTTP và máy chủ của nó, đều không dùng). Tự gọi thì phải xét lại."""
    dung = [str(p.relative_to(GOC)) for p in [*GOC.glob("src/**/*.py"), *GOC.glob("offline_training/**/*.py")]
            if re.search(r"^\s*(?:import|from)\s+orjson\b|ORJSONResponse", p.read_text(encoding="utf-8"), re.MULTILINE)]
    assert not dung, f"{dung} dùng orjson: bỏ `--ignore-vuln` của orjson trong ci.yml và đánh giá lại."


def test_khong_goi_imagemath_cua_pillow():
    """CI bỏ qua CVE-2026-137940 (Pillow < 13.1.0: chia nguyên trong `ImageMath` làm sập tiến trình) vì Brain không gọi `ImageMath`."""
    dung = [str(p.relative_to(GOC)) for p in [*GOC.glob("src/**/*.py"), *GOC.glob("offline_training/**/*.py"), *GOC.glob("sample_data/**/*.py")]
            if re.search(r"\bImageMath\b", p.read_text(encoding="utf-8"))]
    assert not dung, f"{dung} dùng ImageMath: bỏ `--ignore-vuln CVE-2026-137940` trong ci.yml và nâng Pillow."


def test_khong_chay_transformers_serve():
    """CI bỏ qua CVE-2026-145808 (`transformers serve` không giữ model đã ghim). Brain phục vụ model bằng vLLM, không chạy lệnh này."""
    tep = [p for mau in ("src/**/*.py", "offline_training/**/*", "deploy/**/*", "*.py") for p in GOC.glob(mau)
           if p.is_file() and (p.suffix in (".py", ".sh", ".yml", ".yaml", ".toml") or p.name.startswith("Dockerfile"))]
    mau_lenh = r"""transformers(-cli)?["'\s,]+serve\b|transformers\.(cli|commands)\.serv"""
    dung = [str(p.relative_to(GOC)) for p in tep if re.search(mau_lenh, p.read_text(encoding="utf-8"))]
    assert not dung, f"{dung} chạy `transformers serve`: bỏ `--ignore-vuln CVE-2026-145808` trong ci.yml và nâng transformers."
