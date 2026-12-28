"""여러 단계가 함께 쓰는 자리(경로), 설정, 파일 읽고 쓰기, 등록부."""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import fcntl
import json
import os
import re
import tomllib
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "out"
INPUTS = ROOT / "표준입력"
UPLOADS = ROOT / "올린입력"
BASELINE = INPUTS / "_기준"
CONFIG_FILE = ROOT / "config.toml"
REGISTRY_FILE = OUT / "registry.json"

KST = dt.timezone(dt.timedelta(hours=9))


def now() -> str:
    return dt.datetime.now(KST).isoformat(timespec="seconds")


def config() -> dict:
    with open(CONFIG_FILE, "rb") as f:
        return tomllib.load(f)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = b""
    try:
        if path.stat().st_size > 0:
            with open(path, "rb") as r:
                r.seek(-1, os.SEEK_END)
                lead = b"" if r.read(1) == b"\n" else b"\n"
    except FileNotFoundError:
        pass
    with open(path, "ab") as f:
        f.write(lead + (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))


def read_jsonl(path: Path) -> list:
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return []
    out = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


NODE_COLS = ["id", "class", "subclass", "name", "hanja", "period", "원문_날짜", "timecode", "aks_url", "상태", "근거_상태",
             "다른_이름", "제안_까닭", "제안_범주", "찾은_낱말", "승인", "묘사_출처", "묘사", "그림", "note"]
EDGE_COLS = ["source", "relation", "target", "근거", "참고", "근거_상태", "근거_등급", "시기", "원문_날짜", "관찰", "판정",
             "일부만", "반영_요소", "누락", "근거_이미지", "검증", "출처", "층", "선택", "색", "입은_사람", "속한_것",
             "그림_주제", "관계_설명", "신분", "역할"]


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: (r.get(c) if r.get(c) is not None else "") for c in cols})
    os.replace(tmp, path)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def cut_dir(input_id: str) -> Path:
    return DATA / input_id


def input_meta(input_id: str) -> dict:
    return read_json(cut_dir(input_id) / "input" / "meta.json")


def source_meta(input_id: str) -> dict | None:
    for root in (UPLOADS, INPUTS):
        m = read_json(root / input_id / "meta.json")
        if m:
            return m
    return input_meta(input_id)


def var_dir() -> Path:
    v = os.environ.get("TRIC_VAR")
    return Path(v) if v else ROOT / "var"


@contextlib.contextmanager
def registry_lock():
    OUT.mkdir(parents=True, exist_ok=True)
    lock = OUT / ".registry.lock"
    with open(lock, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            reg = read_json(REGISTRY_FILE) or {"videos": {}, "cuts": {}, "concepts": {}}
            yield reg
            write_json(REGISTRY_FILE, reg)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def registry() -> dict:
    return read_json(REGISTRY_FILE) or {"videos": {}, "cuts": {}, "concepts": {}}


EVENT_NATURE = "재현 행사 · 시연"


def records_event(nature: str) -> bool:
    n = (nature or "").strip()
    return n == EVENT_NATURE or n.startswith(EVENT_NATURE + "(")


def retired_ids() -> set[str]:
    return set((read_json(REGISTRY_FILE) or {}).get("retired_ids") or [])


def new_node_id(cons: dict, prefix: str) -> str:
    used = [c["id"] for c in cons.values()] + sorted(retired_ids())
    nums = [int(i[1:]) for i in used if i[:1] == prefix and i[1:].isdigit()]
    return f"{prefix}{(max(nums) + 1) if nums else 1:02d}"


from . import schema as SCHEMA

SUBCLASS = SCHEMA.subclass_table()
MEDIA = set(SCHEMA.media())
CONCEPT_SUBCLASSES = SCHEMA.concept_subclasses()
UPPER_CLASSES = list(SCHEMA.load()["fixed"]["upper_classes"])
DEPICTS_TARGETS = SCHEMA.depicts_targets()
UNCLASSIFIED = SCHEMA.load()["fixed"]["unclassified"]

PROVISIONAL: dict[str, str] = {}
PROVISIONAL_DEPICTS: dict[str, str] = {}


def relation_allowed(rel: str, s_sub: str, t_sub: str) -> bool:
    return SCHEMA.relation_allowed(rel, s_sub, t_sub)


def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFC", name or "")
    m = re.match(r"^\s*[\[［](.*?)[\]］]", s)
    lead = m.group(1) if m else ""
    s = s[m.end():] if m else s
    s = lead + re.sub(r"[\(\[（【].*?[\)\]）】]", "", s)
    s = re.sub(r"[\s·・ㆍ,『』「」〈〉《》'\"]", "", s)
    return s.lower()


def tc_norm(tc: str) -> str:
    parts = [p for p in (tc or "").split(":") if p != ""]
    if not parts:
        return ""
    return ":".join(f"{int(p):02d}" for p in parts)


def short_video_name(meta: dict) -> str:
    v = meta.get("work") or meta.get("video") or {}
    t = v.get("title", "")
    return t


_DIGIT_JONG = {"0": True, "1": True, "2": False, "3": True, "4": False, "5": False, "6": True, "7": True, "8": True, "9": False}


_CLOSE = "」』\"'”’》〉]"


def _sound_base(w: str) -> str:
    w = w.rstrip()
    for _ in range(6):
        if w.endswith(")"):
            depth, i = 0, len(w) - 1
            while i >= 0:
                if w[i] == ")":
                    depth += 1
                elif w[i] == "(":
                    depth -= 1
                    if depth == 0:
                        break
                i -= 1
            if i <= 0:
                return w
            w = w[:i].rstrip()
        elif w[-1:] and w[-1] in _CLOSE and len(w) > 1:
            w = w[:-1].rstrip()
        else:
            break
    return w


def josa(word, pair: str) -> str:
    w = str(word)
    a, b = pair.split("/")
    base = _sound_base(w)
    ch = base[-1:] if base.strip() else ""
    rieul = False
    if "가" <= ch <= "힣":
        jong = (ord(ch) - 0xAC00) % 28
        has, rieul = jong != 0, jong == 8
    elif ch.isdigit():
        digits = base.rsplit(" ", 1)[-1]
        z = len(digits) - len(digits.rstrip("0"))
        if z and digits.strip("0"):
            has = z != 3
        else:
            has = _DIGIT_JONG.get(ch, True)
            rieul = ch in "178"
    elif ch.isascii() and ch.isalpha():
        word_ = base
        if word_.isupper():
            has, rieul = ch in "LMNR", ch in "LR"
        else:
            low = word_.lower()
            has = low[-1] in "bklmnpt" or low.endswith("ng")
            rieul = low[-1] == "l"
    else:
        return f"{w}{a}({b})"
    if a == "으로":
        return w + (b if (not has or rieul) else a)
    return w + (a if has else b)
