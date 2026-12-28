"""전체 백업, 전체 초기화, 되살리기."""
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
VAR_SKIP = {"auth", "uploads"}
OUT_SKIP = {"aks_cache.json"}
VIDEO_RE = re.compile(r"scout/[^/]+/video\.[^/]+")
VAR_CLEAR = ["reviews", "exemplars", "changes", "jobs", "scout", "inputs", "uploads"]
OUT_KEEP = {"llm_calls.jsonl", "aks_cache.json", ".registry.lock"}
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


def _lines(p: Path, ev: str | None = None) -> int:
    rows = read_jsonl(p)
    return sum(1 for r in rows if isinstance(r, dict) and (ev is None or r.get("ev") == ev))


def counts(root: Path | None = None, var: Path | None = None) -> dict:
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


def _members(root: Path, var: Path):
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
    d = backup_dir(root)
    rows = [r for r in read_jsonl(d / LIST_NAME) if isinstance(r, dict) and NAME_RE.fullmatch(str(r.get("file", "")))]
    for r in rows:
        r["missing"] = not (d / r["file"]).exists()
    return sorted(rows, key=lambda r: r.get("at", ""), reverse=True)


def last_reset_at(root: Path | None = None) -> str:
    return max((r.get("at", "") for r in read_jsonl(backup_dir(root) / LIST_NAME)
                if isinstance(r, dict) and r.get("kind") == "reset"), default="")


def find(name: str, root: Path | None = None) -> dict | None:
    if not NAME_RE.fullmatch(name or ""):
        return None
    return next((r for r in listing(root) if r["file"] == name and not r["missing"]), None)


def _rm(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink()


CLEAR_PARTS = ("표준입력", "올린입력", "data", "보관/지운-자료")


def _guard(root: Path) -> None:
    r = root.resolve()
    for part in CLEAR_PARTS + ("out",):
        p = root / part
        if p.is_symlink() or (p.exists() and not p.resolve().is_relative_to(r)):
            raise BackupError(f"‘{part}’ 폴더가 이 자리 밖을 가리키는 링크라 비우지 않았습니다(원본을 지우지 않게). "
                              "링크를 걷고 사본을 두세요.", 409)


def clear(root: Path | None = None, var: Path | None = None) -> None:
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
    write_json(out / "registry.json", {"videos": {}, "cuts": {}, "concepts": {}})
    for name in VAR_CLEAR:
        p = var / name
        if p.exists():
            _rm(p)


def reset(by: str, root: Path | None = None, var: Path | None = None, version: str = "", clock=time.time) -> dict:
    row = make(by, "전체 초기화 전", root, var, version, clock, kind="reset")
    clear(root, var)
    return row


def _member_part(m: tarfile.TarInfo) -> tuple[str, str] | None:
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
                return None
            return part, "/".join(rel)
    return None


def restore(name: str, by: str, root: Path | None = None, var: Path | None = None, version: str = "",
            clock=time.time, keep_before: bool = True) -> tuple[dict, dict | None]:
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
                if (dest / x.name).exists():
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
