"""여러 단계가 함께 쓰는 것: 자리(경로), 설정, 파일 읽고 쓰기, 등록부, 스키마 표.

스키마(하위 클래스 · 관계 · 칸)의 정본은 schema/schema.json이다(결정 51). 표는 pipeline/schema.py가 만든다.
"""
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
UPLOADS = ROOT / "올린입력"        # 웹으로 올린 입력 · 모범 예시(server/inputs.py)
BASELINE = INPUTS / "_기준"
CONFIG_FILE = ROOT / "config.toml"
REGISTRY_FILE = OUT / "registry.json"

KST = dt.timezone(dt.timedelta(hours=9))


def now() -> str:
    return dt.datetime.now(KST).isoformat(timespec="seconds")


def config() -> dict:
    with open(CONFIG_FILE, "rb") as f:
        return tomllib.load(f)


# ---------- 파일 ----------

def read_json(path: Path, default=None):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def append_jsonl(path: Path, row: dict) -> None:
    """기록 파일(JSON 한 줄씩)에 한 줄을 덧붙인다. 앞 쓰기가 줄 끝 없이 잘렸으면 줄을 바꾼 뒤 쓴다
    (새 줄이 깨진 줄에 붙어 함께 버려지지 않게). 잠금은 부르는 쪽이 쥔다."""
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
    """기록 파일(JSON 한 줄씩)을 읽는다. 깨진 줄(잘린 쓰기, 한글 글자 가운데서 잘린 바이트)은 건너뛰고 나머지를 읽는다
    (줄 하나 때문에 파일 전체를 못 읽지 않게. 쓰는 쪽의 지킴이는 append_jsonl)."""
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


NODE_COLS = ["id", "class", "subclass", "name", "hanja", "period", "timecode", "aks_url", "상태", "근거_상태",
             "다른_이름", "제안_까닭", "제안_범주", "찾은_낱말", "승인", "그림", "note"]
EDGE_COLS = ["source", "relation", "target", "근거", "근거_상태", "시기", "관찰", "확신도", "판정", "누락", "근거_이미지",
             "검증", "출처", "층", "선택", "색", "입은_사람", "속한_것", "그림_주제", "관계_설명", "신분", "역할"]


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
    """원본 입력 폴더의 meta.json(올린입력이 먼저, 없으면 표준입력, 그래도 없으면 data/의 사본).
    잇기 · 극 중 시기 · 신분과 역할처럼 3단계와 상관없는 사람 칸은 원본을 고치고 5단계가 여기서 읽는다(v0.5.0 4.2)."""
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
    """등록부(out/registry.json)를 고치는 동안 잠근다. 단계를 동시에 돌려도 id가 겹치지 않게."""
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


# 작품 성격 가운데 사람 칸 '저작이 기록한 행사'를 적는 것(D-0020 9): 오늘의 재현 행사 · 시연을 찍은 영상만.
# 다큐 · 사극이 다룬 옛일은 행사가 아니라 사건(장면의 사건 칸)이다
EVENT_NATURE = "재현 행사 · 시연"


def records_event(nature: str) -> bool:
    """작품 성격이 재현 행사 · 시연인가(덧붙임이 괄호로 붙은 것 포함: '재현 행사 · 시연(하이라이트 편집본)')."""
    n = (nature or "").strip()
    return n == EVENT_NATURE or n.startswith(EVENT_NATURE + "(")


def retired_ids() -> set[str]:
    """다시 쓰지 않을 노드 id(등록부의 retired_ids). v0.10.0에서 건축 요소를 L에서 A로 옮기며 비운 L 번호(D-0020)."""
    return set((read_json(REGISTRY_FILE) or {}).get("retired_ids") or [])


def new_node_id(cons: dict, prefix: str) -> str:
    """접두어의 다음 번호(가장 큰 번호 + 1). 다시 쓰지 않을 번호도 쓴 것으로 센다(결정 46: id는 다시 쓰지 않음)."""
    used = [c["id"] for c in cons.values()] + sorted(retired_ids())
    nums = [int(i[1:]) for i in used if i[:1] == prefix and i[1:].isdigit()]
    return f"{prefix}{(max(nums) + 1) if nums else 1:02d}"


# ---------- 스키마(schema/schema.json, 결정 51) ----------
# 표는 pipeline/schema.py가 스키마 정본에서 만든다. 여기에는 옛 이름으로 부르는 자리를 위해 같은 이름을 둔다.

from . import schema as SCHEMA  # noqa: E402

SUBCLASS = SCHEMA.subclass_table()          # 코드 -> (상위 클래스, id 접두어)
MEDIA = set(SCHEMA.media())                 # work · scene · frame
CONCEPT_SUBCLASSES = SCHEMA.concept_subclasses()
UPPER_CLASSES = list(SCHEMA.load()["fixed"]["upper_classes"])
DEPICTS_TARGETS = SCHEMA.depicts_targets()
UNCLASSIFIED = SCHEMA.load()["fixed"]["unclassified"]

# 임시 규칙 층은 없앴다(결정 51). 아직 옛 이름을 부르는 화면 코드를 위해 빈 표만 남긴다.
PROVISIONAL: dict[str, str] = {}
PROVISIONAL_DEPICTS: dict[str, str] = {}


def relation_allowed(rel: str, s_sub: str, t_sub: str) -> bool:
    return SCHEMA.relation_allowed(rel, s_sub, t_sub)


# ---------- 이름 ----------

def norm_name(name: str) -> str:
    """이름 맞추기용: 괄호 속(한자 · 설명)과 공백 · 가운뎃점을 지운다.
    맨 앞의 대괄호는 서명의 일부라 글자를 남긴다('[고종명성황후]가례도감의궤'와 '[헌종효정왕후]가례도감의궤'는 다른 이름, v0.10.2)."""
    s = unicodedata.normalize("NFC", name or "")
    m = re.match(r"^\s*[\[［](.*?)[\]］]", s)
    lead = m.group(1) if m else ""
    s = s[m.end():] if m else s
    s = lead + re.sub(r"[\(\[（【].*?[\)\]）】]", "", s)
    s = re.sub(r"[\s·・ㆍ,『』「」〈〉《》'\"]", "", s)
    return s.lower()


# ---------- 타임코드 ----------

def tc_norm(tc: str) -> str:
    """'3:16' -> '03:16', '1:02:52' -> '01:02:52'."""
    parts = [p for p in (tc or "").split(":") if p != ""]
    if not parts:
        return ""
    return ":".join(f"{int(p):02d}" for p in parts)


def short_video_name(meta: dict) -> str:
    v = meta.get("work") or meta.get("video") or {}
    t = v.get("title", "")
    return t


# 숫자를 읽은 소리의 끝 받침(0 영 · 1 일 · 3 삼 · 6 육 · 7 칠 · 8 팔). ㄹ 받침(1 · 7 · 8)은 '으로' 대신 '로'
_DIGIT_JONG = {"0": True, "1": True, "2": False, "3": True, "4": False, "5": False, "6": True, "7": True, "8": True, "9": False}


_CLOSE = "」』\"'”’》〉]"


def _sound_base(w: str) -> str:
    """조사를 고를 소리의 끝: 뒤에 붙은 괄호 덧말 · 낫표 · 따옴표를 건너뛴다(v0.8.2). '사정전(전각)' -> '사정전',
    '「개념(의례)」' -> '개념', '「조회」(개념(의례))' -> '조회'. 통째로 괄호면 그대로."""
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
    """word 뒤에 받침에 맞는 조사를 붙인다. pair는 '이/가' · '을/를' · '은/는' · '과/와' · '으로/로'(받침 있을 때/없을 때)."""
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
            has = z != 3  # 십 · 백 · 만 · 억은 받침, 천은 받침 없음
        else:
            has = _DIGIT_JONG.get(ch, True)
            rieul = ch in "178"
    elif ch.isascii() and ch.isalpha():  # 로마자 이름(Claude · admin · AKS): 읽는 소리로 받침을 어림한다
        word_ = base
        if word_.isupper():  # 머리글자는 글자 이름으로(엘 · 엠 · 엔 · 알은 받침)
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
