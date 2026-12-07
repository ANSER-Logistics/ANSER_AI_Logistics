"""
.claude/hooks/cong_cung.py — cổng cứng cho Claude Code (hook PreToolUse): chạy dù model quyết gì.

Chặn (mã thoát 2, Claude Code huỷ lời gọi và đưa lý do cho model):
  1. Write/Edit/NotebookEdit vào `src/data/` (R2: nơi có thể chứa dữ liệu khách) hay vào tệp `.env` (R2b: đổi bí mật phải hỏi chủ dự án).
  2. `git commit`: tệp đang đổi có chuỗi giống bí mật (R2b), hoặc `ruff check` đỏ trên tệp .py đang đổi.
  3. `git push`: commit chưa có trên remote nào thêm dòng chứa chuỗi giống bí mật.

Mẫu bí mật KHÔNG viết lại ở đây (R4): dùng `quet` và `scan_secrets` của `offline_training/quet_secret_pre_commit.py`. Không bao giờ in giá trị tìm thấy,
chỉ tên tệp và số chỗ khớp (đầu ra hook đi vào nhật ký trò chuyện).

Cổng hỏng thì CHẶN, không im lặng cho qua: không import được bộ quét, git lỗi, không đọc được đầu vào JSON, lỗi bất ngờ trong chính hook. Thiếu `ruff` thì chỉ cảnh báo.
Đầu ra của hook đi vào nhật ký trò chuyện, nên lỗi `ruff` chỉ nêu tên tệp, vị trí và mã lỗi, KHÔNG chép dòng mã (dòng mã có thể chứa bí mật vừa gõ).

GIỚI HẠN (đọc trước khi tin rằng hook "che hết"):
  - Chỉ là lớp cho CÔNG CỤ GHI TỆP của Claude Code (Write/Edit/NotebookEdit). Ghi bằng shell (`echo ... > src/data/x`, `cp`, `Set-Content` vào `.env`) vẫn đi qua: chặn mọi cách ghi
    của shell bằng regex lệnh là không làm đúng được. Lớp thật cho việc đọc là `permissions.deny` trong `.claude/settings.json`; lớp thật cho việc commit là pre-commit và CI.
  - `git commit` quét cả bản trên đĩa lẫn bản đã stage (index). `git push` quét commit chưa có trên remote của đúng ref lệnh sẽ đẩy (kể cả tag và lời nhắn của tag),
    đọc từ chữ của lệnh: ref ghép bằng biến shell thì quét mọi ref; `remote.<tên>.push` trong cấu hình git không được đọc. Commit gộp không được quét diff lúc push.
  - Không thay pre-commit và CI, và chỉ áp cho Claude Code, không áp cho người gõ lệnh hay công cụ khác.
  - Claude Code chỉ chặn khi hook thoát mã 2; mã khác (kể cả traceback, mã 1) là lỗi KHÔNG chặn. Nên lệnh đăng ký trong settings.json tự đổi thành 2 khi không có Python hoặc hook thoát mã lạ.
    Ngoại lệ có chủ ý: THIẾU HẲN tệp hook thì cho qua (nhánh cũ chưa có hook không bị khoá mọi lệnh; tệp bị xoá hiện ngay trong diff và `test_settings_...`). Hook hỏng liên tục thì
    cũng khoá cả Write/Edit: lối thoát là sửa tay ngoài Claude Code.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

GOC = Path(__file__).resolve().parents[2]
TOI_DA_BYTE = 2_000_000

# `git commit` / `git push`, kể cả `git -C <dir> commit` và nằm sau `&&`, `;`, `|`.
_LENH_GIT = re.compile(r"(?:^|[;&|\n(]\s*)git(?:\s+(?:-C|-c)\s+(?:\"[^\"]*\"|'[^']*'|\S+))*\s+(commit|push)\b")
_CD = re.compile(r"(?:^|[;&|\n]\s*)(?:cd|Set-Location)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)")
_GIT_C = re.compile(r"\bgit\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+)")


class Chan(Exception):
    """Lời gọi bị chặn, kèm lý do cho model."""


def _duong_tuong_doi(duong: str, cwd: Path) -> str | None:
    """Đường dẫn tương đối so với gốc repo (kiểu posix, chữ thường), None nếu nằm ngoài repo."""
    p = Path(duong)
    if not p.is_absolute():
        p = cwd / p
    try:
        return Path(os.path.normpath(p)).relative_to(GOC).as_posix().lower()
    except ValueError:
        return None


def _kiem_tuong_doi(rel: str) -> None:
    """Luật `src/data/` và `.env` trên đường dẫn đã tính so với gốc một worktree (kiểu posix, chữ thường)."""
    if rel == "src/data" or rel.startswith("src/data/"):
        raise Chan("R2: không ghi vào src/data/ (nơi có thể chứa dữ liệu khách). Cần thật thì nhờ chủ dự án sửa tay.")
    ten = rel.rsplit("/", 1)[-1]
    if ten == ".env" or (ten.startswith(".env.") and ten != ".env.example"):
        raise Chan("R2b: không ghi tệp .env. Đổi cách giữ bí mật phải hỏi chủ dự án trước.")


def _chuan(p: Path | str) -> str:
    return os.path.normcase(os.path.realpath(p))


def _git_chung(thu_muc: Path) -> Path | None:
    """
    Thư mục git CHUNG (`--git-common-dir`) của repo chứa `thu_muc`; mọi worktree của một kho trỏ về cùng một nơi. None nếu `thu_muc` không nằm trong repo git.
    Mọi lỗi khác thì ném: cổng hỏng thì CHẶN, không đoán "chắc là repo khác" (Brain#303).
    """
    r = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=thu_muc, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    if r.returncode != 0:
        if "not a git repository" in r.stderr.lower():
            return None
        raise RuntimeError(f"git rev-parse trả mã {r.returncode}")
    chung = Path(r.stdout.strip())
    return Path(_chuan(chung if chung.is_absolute() else thu_muc / chung))


def _cung_kho(thu_muc: Path) -> bool:
    """`thu_muc` thuộc CÙNG kho git với hook này (một worktree khác, hoặc chính nó)."""
    kia = _git_chung(thu_muc)
    return kia is not None and kia == _git_chung(GOC)


def _goc_nhanh(p: Path) -> Path | None:
    """Gốc worktree gần nhất phía trên `p` (thư mục có `.git`, là tệp ở worktree phụ), không cần git. None nếu không nằm trong repo nào."""
    for d in (p.parent, *p.parents):
        if (d / ".git").exists():
            return d
    return None


def kiem_ghi_tep(duong: str, cwd: Path) -> None:
    """
    Luật `src/data/` và `.env` áp theo gốc của CHÍNH worktree chứa tệp đích, không chỉ gốc nơi hook nằm (Brain#303): ghi `src/data/x` vào một worktree khác của
    cùng kho từng lọt vì đường dẫn "nằm ngoài" repo của hook. Worktree lồng bên trong repo của hook cũng được xét theo gốc riêng của nó.
    Tệp ở repo git KHÁC, hay ngoài mọi repo, không phải việc của cổng này.
    """
    p = Path(duong)
    p = Path(os.path.normpath(p if p.is_absolute() else cwd / p))
    rel = _duong_tuong_doi(duong, cwd)
    if rel is not None:
        _kiem_tuong_doi(rel)
    goc_dich = _goc_nhanh(p)
    if goc_dich is None or _chuan(goc_dich) == _chuan(GOC):
        return
    if rel is None and not _cung_kho(goc_dich):
        return
    try:
        rel_dich = p.relative_to(goc_dich).as_posix().lower()
    except ValueError:
        return
    _kiem_tuong_doi(rel_dich)


def _thu_muc_repo(lenh: str, cwd: Path) -> Path:
    """Repo mà lệnh git sẽ chạy trong đó: `git -C`, rồi `cd` cuối cùng trước lệnh git, rồi cwd."""
    m_git = _LENH_GIT.search(lenh)
    truoc = lenh[: m_git.end()] if m_git else lenh
    dich = [m.group(1) for m in _GIT_C.finditer(truoc)] or [m.group(1) for m in _CD.finditer(truoc)]
    if not dich:
        return cwd
    d = dich[-1].strip("\"'")
    if os.name == "nt" and re.match(r"^/[a-zA-Z]/", d):      # đường kiểu Git Bash: /d/AI_ANSER
        d = f"{d[1]}:{d[2:]}"
    p = Path(os.path.expandvars(os.path.expanduser(d)))
    p = p if p.is_absolute() else cwd / p
    return p if p.is_dir() else cwd


_CHUYEN_HUONG = re.compile(r"\d?>{1,2}\s*&\d|\d?>{1,2}\s*(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+)|<\s*[^\s;&|]+")
_CO_CO_GIA_TRI = ("-o", "--push-option", "--receive-pack", "--exec", "--repo")   # cờ mà đối số kế tiếp là giá trị, không phải remote hay ref


def _ref_se_day(lenh: str, repo: Path) -> list[str]:
    """
    Đối số `git log` phủ đúng những gì các lệnh `git push` trong `lenh` sẽ đẩy: ref nêu rõ, `--tags`, `--all`, `--mirror`; không nêu gì thì `HEAD`.
    Lệnh chỉ xoá ref thì rỗng. Ref không giải ra được (biến shell, gõ sai) thì quét mọi ref: thà quét thừa.
    """
    ra: set[str] = set()
    for m in _LENH_GIT.finditer(lenh):
        if m.group(1) != "push":
            continue
        phan = re.split(r"[;&|\n]", _CHUYEN_HUONG.sub(" ", lenh[m.end():]), maxsplit=1)[0]
        mon = [t.strip("\"'") for t in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", phan)]
        co: set[str] = set()
        vi_tri: list[str] = []
        i = 0
        while i < len(mon):
            t = mon[i]
            if t.startswith("-"):
                co.add(t.split("=", 1)[0])
                if t in _CO_CO_GIA_TRI:
                    i += 1
            else:
                vi_tri.append(t)
            i += 1
        if "--mirror" in co:
            ra.add("--all")
            continue
        if co & {"--delete", "-d"}:
            continue
        if co & {"--all", "--branches"}:
            ra.add("--branches")
        if "--tags" in co:
            ra.add("--tags")
        refspec = [r for r in vi_tri[1:] if r != "tag"]          # vị trí đầu là remote; `tag v1` nghĩa là ref `v1`
        for r in refspec:
            nguon = r.lstrip("+").split(":", 1)[0]
            if not nguon:                                          # `:nhanh` là xoá ref trên remote
                continue
            try:
                _git(repo, "rev-parse", "--verify", "--quiet", f"{nguon}^{{commit}}")
                ra.add(nguon)
            except RuntimeError:
                ra.add("--all")
        if not refspec:
            ra.add("HEAD")
            try:
                if _git(repo, "config", "--get", "push.default").strip() == "matching":
                    ra.add("--branches")
            except RuntimeError:
                pass                                              # chưa đặt push.default
    return sorted(ra)


def _tom_tat_ruff(dau_ra: str, goc: Path) -> str:
    """Từ `ruff check --output-format=json`: chỉ tệp, dòng:cột và mã lỗi, không bao giờ chép thông điệp hay dòng mã."""
    try:
        loi = json.loads(dau_ra)
    except ValueError:
        return "không đọc được kết quả của ruff"
    ra = []
    for d in loi if isinstance(loi, list) else []:
        if not isinstance(d, dict):
            continue
        ten = str(d.get("filename") or "?")
        try:
            ten = Path(ten).resolve().relative_to(goc).as_posix()
        except (ValueError, OSError):
            ten = Path(ten).name
        vt = d.get("location") or {}
        ra.append(f"{ten}:{vt.get('row', '?')}:{vt.get('column', '?')} {d.get('code') or 'lỗi cú pháp'}")
    if not ra:
        return "ruff báo lỗi nhưng không có chi tiết"
    return "; ".join(ra[:15]) + (f" (+{len(ra) - 15} chỗ nữa)" if len(ra) > 15 else "")


def _git(repo: Path, *tham_so: str) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *tham_so], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=90)
    if r.returncode != 0:
        raise RuntimeError(f"git {tham_so[0]} trả mã {r.returncode}")
    return r.stdout


def _bo_quet():
    if str(GOC) not in sys.path:
        sys.path.insert(0, str(GOC))
    from offline_training import quet_secret_pre_commit as q

    return q


def tep_dang_doi(repo: Path) -> list[str]:
    """Mọi tệp sửa, thêm hay chưa theo dõi (rộng hơn "đã staged": `git add -A && git commit` chưa staged gì lúc hook chạy)."""
    ra: list[str] = []
    muc = _git(repo, "status", "--porcelain", "-z", "--untracked-files=all").split("\0")
    i = 0
    while i < len(muc):
        m = muc[i]
        i += 1
        if len(m) < 4:
            continue
        trang_thai, ten = m[:2], m[3:]
        if "R" in trang_thai or "C" in trang_thai:
            i += 1                                           # đường dẫn cũ đứng ngay sau
        if "D" in trang_thai:
            continue
        ra.append(ten)
    return ra


def quet_ban_da_stage(goc_git: Path, tep: list[str], q) -> list[tuple[str, int]]:
    """Quét đúng nội dung trong INDEX (thứ `git commit` ghi lại): bản trên đĩa có thể đã khác, hoặc đã bị xoá sau khi stage."""
    ra = []
    for ten in tep:
        if ten in q.BO_QUA or Path(ten).suffix.lower() in q.DUOI_BO_QUA:
            continue
        if int(_git(goc_git, "cat-file", "-s", f":{ten}").strip()) > TOI_DA_BYTE:
            continue
        r = subprocess.run(["git", "cat-file", "blob", f":{ten}"], cwd=goc_git, capture_output=True, timeout=90)
        if r.returncode != 0:
            raise RuntimeError(f"git cat-file trả mã {r.returncode}")
        try:
            noi_dung = r.stdout.decode("utf-8")
        except UnicodeDecodeError:
            continue                                         # như `quet`: không đọc được dạng chữ thì bỏ qua
        if hits := q.scan_secrets(noi_dung):
            ra.append((ten, len(hits)))
    return ra


def kiem_commit(repo: Path) -> None:
    goc_git = Path(_git(repo, "rev-parse", "--show-toplevel").strip())
    tep = [t for t in tep_dang_doi(goc_git) if (goc_git / t).is_file() and (goc_git / t).stat().st_size <= TOI_DA_BYTE]
    da_stage = [t for t in _git(goc_git, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").split("\0") if t]
    if (goc_git / _git(goc_git, "rev-parse", "--git-path", "MERGE_HEAD").strip()).is_file():
        # Đang gộp: tệp nguyên văn từ nhánh được kéo vào đã nằm trên remote (kiem_push cũng không quét commit đã có trên remote), nên chỉ quét tệp
        # KHÁC cả hai phía (xung đột đã giải tay) và tệp chưa theo dõi. Quét hết thì mọi lần kéo nhánh tính năng vào đều báo oan fixture của người khác.
        khac = set(_git(goc_git, "diff", "--name-only", "MERGE_HEAD").splitlines())
        chua_theo_doi = set(_git(goc_git, "ls-files", "--others", "--exclude-standard").splitlines())
        tep = [t for t in tep if t in khac or t in chua_theo_doi]
        khac_trong_index = set(_git(goc_git, "diff", "--cached", "--name-only", "MERGE_HEAD").splitlines())
        da_stage = [t for t in da_stage if t in khac_trong_index]
    if not tep and not da_stage:
        return
    q = _bo_quet()
    cu = os.getcwd()
    os.chdir(goc_git)                                        # `quet` so danh sách bỏ qua theo đường tương đối
    try:
        dinh = {ten: len(h) for ten, h in q.quet(tep)}
    finally:
        os.chdir(cu)
    for ten, so in quet_ban_da_stage(goc_git, da_stage, q):
        dinh[ten] = max(dinh.get(ten, 0), so)
    if dinh:
        ds = "; ".join(f"{ten} ({so} chỗ)" for ten, so in sorted(dinh.items()))
        raise Chan(f"R2b: thấy chuỗi giống bí mật trong tệp đang đổi, chưa theo dõi hoặc đã stage: {ds}. Giá trị thật thì XOAY nó trước rồi mới dọn; "
                   "fixture của test thì thêm vào BO_QUA của offline_training/quet_secret_pre_commit.py. Không in giá trị ra.")
    py = [t for t in tep if t.endswith(".py")]
    if py and (goc_git == GOC or _cung_kho(goc_git)):                      # cả worktree khác của cùng kho (Brain#303)
        r = subprocess.run([sys.executable, "-m", "ruff", "check", "--output-format=json", "--no-cache", *py], cwd=goc_git, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=90)
        if r.returncode == 1 and "No module named" not in r.stderr:
            raise Chan("ruff check đỏ trên tệp đang đổi (chỉ nêu vị trí và mã lỗi, không chép dòng mã; chạy `python -m ruff check <tệp>` để xem): "
                       + _tom_tat_ruff(r.stdout, goc_git))
        if r.returncode != 0:
            print("cổng cứng: không chạy được ruff, bỏ qua bước này (CI vẫn kiểm).", file=sys.stderr)


def kiem_push(repo: Path, lenh: str) -> None:
    goc_git = Path(_git(repo, "rev-parse", "--show-toplevel").strip())
    ref = _ref_se_day(lenh, goc_git)
    if not ref:
        return
    q = _bo_quet()
    # Lời nhắn của tag có chú thích cũng được đẩy lên, không nằm trong commit nào.
    mau_tag = [f"refs/tags/{r.removeprefix('refs/tags/')}" for r in ref if not r.startswith("--")]
    if {"--tags", "--all"} & set(ref) or "--follow-tags" in lenh:
        mau_tag = ["refs/tags"]
    if mau_tag:
        muc = _git(goc_git, "for-each-ref", "--format=%(objecttype) %(refname:short)", *mau_tag).splitlines()
        for loai, ten in (d.split(" ", 1) for d in muc):
            if loai == "tag" and q.scan_secrets(_git(goc_git, "cat-file", "tag", f"refs/tags/{ten.removeprefix('tags/')}")):
                raise Chan(f"R2b: lời nhắn của tag {ten} có chuỗi giống bí mật. KHÔNG đẩy. Giá trị thật thì xoay trước, báo chủ dự án.")
    log = _git(goc_git, "log", *ref, "--not", "--remotes", "-p", "--no-color", "--format=@@COMMIT %h", "--")
    if not log.strip():
        return
    commit, tep, dinh = "?", "", {}
    for dong in log.splitlines():
        if dong.startswith("@@COMMIT "):
            commit = dong[9:].strip()
        elif dong.startswith("+++ "):
            tep = dong[6:] if dong.startswith("+++ b/") else ""
        elif dong.startswith("+") and tep not in q.BO_QUA and Path(tep).suffix.lower() not in q.DUOI_BO_QUA and q.scan_secrets(dong):
            dinh[(commit, tep)] = dinh.get((commit, tep), 0) + 1
    if dinh:
        ds = "; ".join(f"{c} {t} ({n} dòng)" for (c, t), n in dinh.items())
        raise Chan(f"R2b: commit sắp đẩy thêm dòng giống bí mật: {ds}. KHÔNG đẩy. Giá trị thật thì xoay trước, báo chủ dự án.")


def kiem(du_lieu: dict) -> None:
    cong_cu = du_lieu.get("tool_name", "")
    vao = du_lieu.get("tool_input") or {}
    cwd = Path(du_lieu.get("cwd") or GOC)
    if cong_cu in ("Write", "Edit", "NotebookEdit"):
        duong = vao.get("file_path") or vao.get("notebook_path")
        if duong:
            kiem_ghi_tep(str(duong), cwd)
        return
    if cong_cu not in ("Bash", "PowerShell"):
        return
    lenh = str(vao.get("command") or "")
    viec = {m.group(1) for m in _LENH_GIT.finditer(lenh)}
    if not viec:
        return
    try:
        repo = _thu_muc_repo(lenh, cwd)
        if "commit" in viec:
            kiem_commit(repo)
        if "push" in viec:
            kiem_push(repo, lenh)
    except Chan:
        raise
    except Exception as e:  # cổng an toàn hỏng thì chặn, nói rõ loại lỗi (không in nội dung)
        raise Chan(f"cổng cứng không chạy được ({type(e).__name__}); chặn để không bỏ sót bí mật. Chạy tay: "
                   "python offline_training/quet_secret_pre_commit.py <tệp>, hoặc báo chủ dự án.") from e


def main() -> int:
    for luong in (sys.stdin, sys.stderr, sys.stdout):
        try:
            luong.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    try:
        du_lieu = json.load(sys.stdin)
    except ValueError:
        # Cổng hỏng thì CHẶN (như docstring): không đọc được đầu vào nghĩa là không biết lời gọi là gì, nên không thể nói là an toàn.
        print("CHẶN (cổng cứng): không đọc được đầu vào của hook (không phải JSON), chặn để không bỏ sót.", file=sys.stderr)
        return 2
    try:
        kiem(du_lieu if isinstance(du_lieu, dict) else {})
    except Chan as e:
        print(f"CHẶN (cổng cứng): {e}", file=sys.stderr)
        return 2
    except Exception as e:  # lỗi bất ngờ trong chính hook: Claude Code coi mã thoát 1 là KHÔNG chặn, nên tự đổi thành 2
        print(f"CHẶN (cổng cứng): lỗi bất ngờ trong hook ({type(e).__name__}); chặn để không bỏ sót.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
