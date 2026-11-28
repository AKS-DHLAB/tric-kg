"""전체 백업 · 전체 초기화 · 되살리기(v0.7.0, D-0007).

백업: 웹의 자료를 파일 하나 `보관/백업/<yymmdd-HHMMSS>.tar.gz`로 묶는다. 목록은 `보관/백업/목록.jsonl`(덧붙이기만).
  담는 것(PARTS): 표준입력/ · 올린입력/ · data/ · out/ · var/ · 보관/지운-자료/. var/에서 접근 키(var/auth)와 올리는 중의 임시 자리
  (var/uploads)는 뺀다. 영상에서 씬 찾기가 받은 영상(var/scout/<번호>/video.*, 서버에만 두고 하루 뒤 지움 · 결정 37)과
  AKS 응답 캐시(out/aks_cache.json, 되살릴 때 지금 것을 둠)도 뺀다(v0.8.2). 묶음 맨 앞의 `백업.json`에 때 · 누가 · 까닭 · 판 · 수를 적는다.
초기화: 먼저 백업하고 웹의 자료를 비운다. 번호(자료 · 노드 · 작업)는 1부터 다시다(D-0007의 3).
  남기는 것(KEEP): 접근 키와 로그인(var/auth), 건의함(var/feedback, 쌓이기만 함), LLM 비용 장부(out/llm_calls.jsonl, 남은 돈의 셈),
  AKS 응답 캐시(out/aks_cache.json), 서버 기록(var/의 *.log 등 파일), 백업(보관/백업/). 덤프 · 색인 · 스키마 · 설정 · 코드는 처음부터
  PARTS 밖이다.
되살리기: 지금 것을 먼저 백업하고, 초기화와 같이 비운 뒤 백업을 푼다. KEEP은 지금 것을 그대로 둔다(옛 판으로 되돌리면 그 뒤에 쓴 돈 ·
  새 건의를 잃으므로). 서버가 들고 있는 작업 목록은 부르는 쪽(server/app.py)이 다시 읽는다.

서버 안에서 부를 때는 작업 일꾼과 올리기를 잠근 채 부른다(server/app.py의 AppState.reset · restore). 명령줄에서 부르면 서버를 다시 띄운다.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tarfile
import time
from pathlib import Path, PurePosixPath

from .common import ROOT, append_jsonl, read_json, read_jsonl, var_dir, write_json

PARTS = ["표준입력", "올린입력", "data", "out", "var", "보관/지운-자료"]
DIR_NAME = "보관/백업"
LIST_NAME = "목록.jsonl"
MANIFEST = "백업.json"
VAR_SKIP = {"auth", "uploads"}                       # 백업에 넣지 않는 var/ 아래(접근 키 · 올리는 중의 임시 자리)
OUT_SKIP = {"aks_cache.json"}                        # 백업에 넣지 않는 out/ 안(되살릴 때도 지금 것을 두므로 쓸모가 없다)
VIDEO_RE = re.compile(r"scout/[^/]+/video\.[^/]+")   # 영상에서 씬 찾기가 받은 영상(var/ 안의 상대 경로). 백업에 넣지도 풀지도 않는다
VAR_CLEAR = ["reviews", "exemplars", "changes", "jobs", "scout", "inputs", "uploads"]   # 초기화가 비우는 var/ 아래
OUT_KEEP = {"llm_calls.jsonl", "aks_cache.json", ".registry.lock"}                    # 초기화가 남기는 out/ 안
NAME_RE = re.compile(r"\d{6}-\d{6}(-\d{1,2})?\.tar\.gz")
KEEP_TEXT = ["접근 키와 로그인", "건의 목록(지우지 않음)", "LLM 비용 기록(남은 돈 계산용)", "AKS 응답 캐시", "AKS 덤프와 검색 색인",
             "스키마 · 설정", "서버 기록", "백업"]
CLEAR_TEXT = ["자료(분석 대상 · 근거 자료, 표준 입력 포함)와 그 분석 결과", "사료 기준과 그 기록", "노드 · 장소와 의례 나무 · 노드에 연결한 그림",
              "판정 · 맡기 · 맞는 노드로 바꾸기", "작업 기록", "바뀐 기록", "영상에서 씬 찾기의 결과", "보관으로 옮긴 지운 자료",
              "그래프 파일과 내려받기 꾸러미"]


class BackupError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def _stamp(t: float) -> str:
    return time.strftime("%y%m%d-%H%M%S", time.localtime(t))


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.localtime(t))


def _roots(root: Path | None, var: Path | None) -> tuple[Path, Path]:
    root = Path(root) if root else ROOT
    return root, (Path(var) if var else (var_dir() if root == ROOT else root / "var"))


def _part_dir(root: Path, var: Path, part: str) -> Path:
    return var if part == "var" else root / part


def backup_dir(root: Path | None = None) -> Path:
    return (Path(root) if root else ROOT) / DIR_NAME


# ---------- 수 ----------

def _lines(p: Path, ev: str | None = None) -> int:
    rows = read_jsonl(p)
    return sum(1 for r in rows if isinstance(r, dict) and (ev is None or r.get("ev") == ev))


def counts(root: Path | None = None, var: Path | None = None) -> dict:
    """지금 있는 것의 수(화면 · 백업 목록에 보임)."""
    root, var = _roots(root, var)
    inputs = exemplars = 0
    for base in (root / "표준입력", root / "올린입력"):
        for p in sorted(base.glob("*/meta.json")) if base.exists() else []:
            if p.parent.name.startswith(("_", ".")):
                continue
            if (read_json(p) or {}).get("kind") == "M1":
                exemplars += 1
            else:
                inputs += 1
    reg = read_json(root / "out" / "registry.json") or {}
    trash = root / "보관" / "지운-자료"
    return {"자료": inputs, "사료 기준": exemplars, "노드": len(reg.get("concepts") or {}),
            "판정": _lines(var / "reviews" / "events.jsonl"), "작업": _lines(var / "jobs" / "jobs.jsonl", "new"),
            "바뀐 기록": _lines(var / "changes" / "events.jsonl"), "건의": _lines(var / "feedback" / "events.jsonl", "create"),
            "지운 자료": sum(1 for x in trash.iterdir() if x.is_dir()) if trash.exists() else 0}


# ---------- 백업 ----------

def _members(root: Path, var: Path):
    """(묶음 안 이름, 실제 파일) 차례. 이름은 PARTS의 상대 경로(var는 'var/...'로)."""
    for part in PARTS:
        base = _part_dir(root, var, part)
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(base)
            if part == "var" and rel.parts and (rel.parts[0] in VAR_SKIP or VIDEO_RE.fullmatch(rel.as_posix())):
                continue
            if part == "out" and rel.as_posix() in OUT_SKIP:
                continue
            if "__pycache__" in rel.parts or p.is_symlink() or not p.is_file():
                continue
            yield f"{part}/{rel.as_posix()}", p


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make(by: str, why: str = "", root: Path | None = None, var: Path | None = None, version: str = "",
         clock=time.time, kind: str = "manual") -> dict:
    """백업 파일 하나를 짓고 목록에 한 줄을 남긴다. 돌려주는 것은 그 줄. kind: manual(지금 백업하기) · reset(초기화 전) ·
    restore(되살리기 전). 비용 화면이 마지막 초기화의 때를 kind로 찾는다(까닭 글로 찾지 않음)."""
    root, var = _roots(root, var)
    d = backup_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    t = clock()
    name, k = f"{_stamp(t)}.tar.gz", 1
    while (d / name).exists():
        k += 1
        name = f"{_stamp(t)}-{k}.tar.gz"
    cnt = counts(root, var)
    manifest = {"at": _iso(t), "by": by, "why": why[:300], "kind": kind, "version": version, "counts": cnt, "parts": PARTS}
    tmp = d / (name + ".tmp")
    n = 0
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=6) as tf:
            raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            ti = tarfile.TarInfo(MANIFEST)
            ti.size, ti.mtime = len(raw), int(t)
            tf.addfile(ti, io.BytesIO(raw))
            for arc, p in _members(root, var):
                tf.add(str(p), arcname=arc, recursive=False)
                n += 1
        # 다시 열어 수를 맞춘다(쓰다 만 묶음을 백업으로 믿지 않게)
        with tarfile.open(tmp, "r:gz") as tf:
            got = sum(1 for m in tf.getmembers() if m.isfile() and m.name != MANIFEST)
        if got != n:
            raise BackupError(f"백업을 다시 읽으니 파일 수가 다릅니다({n} → {got}). 백업하지 않았습니다.", 500)
        tmp.replace(d / name)
    finally:
        if tmp.exists():
            tmp.unlink()
    p = d / name
    row = {**manifest, "file": name, "files": n, "bytes": p.stat().st_size, "sha256": _sha256(p)}
    append_jsonl(d / LIST_NAME, row)
    return row


def listing(root: Path | None = None) -> list[dict]:
    """백업 목록(새것부터). 파일이 없어진 줄은 'missing'을 단다."""
    d = backup_dir(root)
    rows = [r for r in read_jsonl(d / LIST_NAME) if isinstance(r, dict) and NAME_RE.fullmatch(str(r.get("file", "")))]
    for r in rows:
        r["missing"] = not (d / r["file"]).exists()
    return sorted(rows, key=lambda r: r.get("at", ""), reverse=True)


def last_reset_at(root: Path | None = None) -> str:
    """마지막 전체 초기화의 때(그 백업을 지은 때). 없으면 빈 글. 비용 장부의 옛 줄을 가르는 데 쓴다."""
    return max((r.get("at", "") for r in read_jsonl(backup_dir(root) / LIST_NAME)
                if isinstance(r, dict) and r.get("kind") == "reset"), default="")


def find(name: str, root: Path | None = None) -> dict | None:
    if not NAME_RE.fullmatch(name or ""):
        return None
    return next((r for r in listing(root) if r["file"] == name and not r["missing"]), None)


# ---------- 비우기 ----------

def _rm(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink()


CLEAR_PARTS = ("표준입력", "올린입력", "data", "보관/지운-자료")


def _guard(root: Path) -> None:
    """비울 자리가 이 자리 밖을 가리키는 링크면 아무것도 지우지 않고 멈춘다(v0.11.0). 모래상자에서 표준입력을 원본 저장소로
    링크해 두었다가 전체 초기화가 원본을 비운 일이 있었다(11-28, 백업에서 되살림)."""
    r = root.resolve()
    for part in CLEAR_PARTS + ("out",):
        p = root / part
        if p.is_symlink() or (p.exists() and not p.resolve().is_relative_to(r)):
            raise BackupError(f"‘{part}’ 폴더가 이 자리 밖을 가리키는 링크라 비우지 않았습니다(원본을 지우지 않게). "
                              "링크를 걷고 사본을 두세요.", 409)


def clear(root: Path | None = None, var: Path | None = None) -> None:
    """웹의 자료를 비운다(KEEP은 남긴다). 부르는 쪽이 먼저 백업한다."""
    root, var = _roots(root, var)
    _guard(root)
    for part in CLEAR_PARTS:
        base = root / part
        for x in list(base.iterdir()) if base.exists() else []:
            _rm(x)
    out = root / "out"
    for x in list(out.iterdir()) if out.exists() else []:
        if x.name not in OUT_KEEP:
            _rm(x)
    # 빈 등록부를 둔다. 등록부 파일이 없으면 검색기는 색인 안에 넣어 둔 옛 등록부 사본을 쓰므로(pipeline/search.py),
    # 비운 뒤에도 옛 노드가 검색 · 선택지에 나오게 된다
    write_json(out / "registry.json", {"videos": {}, "cuts": {}, "concepts": {}})
    for name in VAR_CLEAR:
        p = var / name
        if p.exists():
            _rm(p)


def reset(by: str, root: Path | None = None, var: Path | None = None, version: str = "", clock=time.time) -> dict:
    """전체 초기화: 백업한 뒤 비운다. 돌려주는 것은 백업 목록의 줄."""
    row = make(by, "전체 초기화 전", root, var, version, clock, kind="reset")
    clear(root, var)
    return row


def _member_part(m: tarfile.TarInfo) -> tuple[str, str] | None:
    """풀어도 되는 멤버면 (PARTS의 자리, 그 안의 상대 경로), 아니면 None. 이름은 조각으로 나눠 본다('.' · '..' · 절대 경로 ·
    링크 · 장치는 받지 않음). var/에서는 초기화가 비우는 자리(VAR_CLEAR)만 푼다(서버 기록 · 접근 키 · 건의함은 지금 것)."""
    if m.name == MANIFEST or not (m.isfile() or m.isdir()):
        return None
    pp = PurePosixPath(m.name)
    parts = pp.parts
    if pp.is_absolute() or not parts or any(x in ("", ".", "..") for x in parts) or "\\" in m.name:
        return None
    for part in PARTS:
        n = len(PurePosixPath(part).parts)
        if tuple(parts[:n]) == PurePosixPath(part).parts and len(parts) > n:
            rel = parts[n:]
            if part == "out" and rel[0] in OUT_KEEP:
                return None
            if part == "var" and (rel[0] not in VAR_CLEAR or VIDEO_RE.fullmatch("/".join(rel))):
                return None   # v0.8.2 앞의 백업에 든 받은 영상도 되살리지 않는다
            return part, "/".join(rel)
    return None


def restore(name: str, by: str, root: Path | None = None, var: Path | None = None, version: str = "",
            clock=time.time, keep_before: bool = True) -> tuple[dict, dict | None]:
    """백업 하나로 되돌린다: 묶음을 맞춰 보고(sha256) 같은 디스크의 임시 자리에 다 푼다 → 지금 것을 백업 → 비우기 → 옮겨 넣기.
    돌려주는 것은 (되살린 백업의 줄, 되살리기 전 백업의 줄). 풀다 실패하면 지금 것은 그대로다.
    keep_before=False(v0.9.2, D-0018): 되살리기 전 백업을 뜨지 않는다(견본의 매일 되살리기만: 손님이 바꾼 것은 버림). 그때 둘째는 None."""
    root, var = _roots(root, var)
    src = find(name, root)
    if src is None:
        raise BackupError(f"없는 백업입니다: {name}", 404)
    p = backup_dir(root) / src["file"]
    if src.get("sha256") and _sha256(p) != src["sha256"]:
        raise BackupError(f"백업 파일이 목록에 적은 것과 다릅니다(sha256): {name}. 되살리지 않았습니다.", 409)
    stage = backup_dir(root) / f".되살리기-{_stamp(clock())}"
    if stage.exists():
        shutil.rmtree(stage)
    try:
        with tarfile.open(p, "r:gz") as tf:
            for m in tf.getmembers():
                got = _member_part(m)
                if not got:
                    continue
                part, rel = got
                dest = stage / part / rel
                if m.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(m) as f, open(dest, "wb") as w:
                    shutil.copyfileobj(f, w)
        before = make(by, f"되살리기({name}) 전", root, var, version, clock, kind="restore") if keep_before else None
        clear(root, var)
        for part in PARTS:
            got = stage / part
            if not got.exists():
                continue
            dest = _part_dir(root, var, part)
            dest.mkdir(parents=True, exist_ok=True)
            for x in list(got.iterdir()):
                if (dest / x.name).exists():   # 비운 뒤에 남은 것(빈 등록부 등)은 백업 것으로 바꾼다
                    _rm(dest / x.name)
                shutil.move(str(x), str(dest / x.name))
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
    return src, before


def human_size(n: int) -> str:
    for unit in ("바이트", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,} {unit}" if unit == "바이트" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


__all__ = ["BackupError", "PARTS", "KEEP_TEXT", "CLEAR_TEXT", "counts", "make", "listing", "find", "last_reset_at", "clear", "reset", "restore",
           "backup_dir", "human_size"]
