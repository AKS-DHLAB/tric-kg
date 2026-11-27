"""덤프 검색기: 한중연 공개 덤프 9종의 표제어와 기존 노드(등록부)를 sqlite 파일 하나에 색인하고 찾는다.

3단계에서 LLM이 노드를 지어내지 않고 "덤프 표제어 + 기존 노드" 가운데서만 고르게 할 때, 그 후보를 낸다.
같은 search()를 세 길로 연다.

  from pipeline.search import search, lookup      파이프라인이 직접 부름
  uv run python -m pipeline.search index           색인 짓기(index/search.sqlite)
  uv run python -m pipeline.search search 족두리 [--db 민백] [--limit 10] [--json]
  uv run python -m pipeline.search serve [--port 8762]
      GET /search?q=&db=&limit=  ·  GET /health     (127.0.0.1만, 로그인 없음, 읽기만)

순위: 이름 완전 일치 > 한자 완전 일치 > 다른 이름 일치 > 앞부분 일치 > 부분 일치 > 한 줄 뜻에만 있음.
같은 층 안에서는 등록부 > 민백 > 반차도 > 주제어 > 관직 > 향토 > 인명 > 문과, 그다음 이름이 짧은 것.
이름 맞추기는 common.norm_name을 그대로 쓴다. 완전 · 앞부분 일치는 b-tree 색인으로 찾는다.
부분 일치 · 뜻은 세 글자 이상이면 FTS5 trigram으로 찾고, trigram이 못 찾는 한두 글자는 색인 안 scan 표
(DB · 칸마다 값을 줄바꿈으로 이은 글)를 메모리에 올려 str.find로 훑는다(LIKE 훑기는 30~170ms라 바꿈).

등록부는 파이프라인이 도는 동안 늘어나므로 search()는 out/registry.json을 그때그때 읽어 쓴다
(색인 안에 넣은 등록부 사본은 그 파일이 없을 때만 쓴다).

덤프는 믿지 않는 자료로 다룬다: 목록.json의 파일 이름은 dumps/<id>/ 바로 안의 것만 받고, XML에 DOCTYPE ·
ENTITY가 있으면 거절하고, 주소는 열지 않는다(향토 · 장서각 주소에는 "열림 확인 안 함"을 단다).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from array import array
from bisect import bisect_right
from collections import defaultdict
from heapq import nsmallest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .common import OUT, REGISTRY_FILE, ROOT, norm_name, now, read_csv, read_json

DUMPS = ROOT / "dumps"
INDEX_FILE = ROOT / "index" / "search.sqlite"
NODES_FILE = OUT / "nodes.csv"
SCHEMA_VERSION = 1
MAX_FILE_BYTES = 500 * 1024 * 1024
MAX_Q = 100
MAX_LIMIT = 50
DEFAULT_PORT = 8762
PER_NAME = 3          # 같은 DB · 같은 정규화 이름은 결과에 이만큼만(향토는 같은 표제어가 고장마다 있다)
CANDIDATES = 400      # 앞부분 · 부분 · 뜻 층에서 SQL로 가져올 후보 수

# 출처 DB: 같은 층 안의 차례(prio가 클수록 앞), 짧은 이름(db= 인자에 쓸 수 있다)
DBS: dict[str, dict] = {
    "registry": {"short": "등록부", "prio": 9, "label": "등록부(기존 노드)"},
    "15148089": {"short": "민백", "prio": 8},
    "15049065": {"short": "반차도복식", "prio": 6},
    "15049064": {"short": "반차도연계", "prio": 6},
    "15049061": {"short": "반차도직책", "prio": 6},
    "15148641": {"short": "주제어", "prio": 5},
    "15052751": {"short": "관직", "prio": 4},
    "15052768": {"short": "향토", "prio": 3},
    "15052748": {"short": "인명", "prio": 2},
    "15052752": {"short": "문과", "prio": 1},
}
DB_NAMES: dict[str, list[str]] = {k: [k] for k in DBS}
DB_NAMES.update({v["short"]: [k] for k, v in DBS.items()})
DB_NAMES.update({
    "encykorea": ["15148089"], "grandculture": ["15052768"], "people": ["15052748"],
    "munkwa": ["15052752"], "office": ["15052751"], "subject": ["15148641"],
    "반차도": ["15049065", "15049064", "15049061"], "banchado": ["15049065", "15049064", "15049061"],
})
UNCHECKED = "열림 확인 안 함"

RULES = {  # 코드: (한국어, 바탕 점수). 층 사이 간격(10~20)이 층 안 보탬(최대 ±5)보다 커서 층이 섞이지 않는다
    "name_exact": ("이름 완전 일치", 100),
    "hanja_exact": ("한자 완전 일치", 90),
    "alias_exact": ("다른 이름 일치", 80),
    "prefix": ("앞부분 일치", 60),
    "substring": ("부분 일치", 40),
    "gloss": ("한 줄 뜻에만 있음", 20),
}

ITEM_COLS = ["db", "db_id", "name", "hanja", "aliases", "category", "gloss", "url", "url_note", "note", "flags"]


# ---------- 글자 다루기 ----------

_CJK = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003134f]")
_PAREN = re.compile(r"^(.*?)\s*[\(（]([^()（）]*)[\)）]\s*$")


def has_cjk(s: str) -> bool:
    return bool(_CJK.search(s or ""))


def hanja_key(s: str) -> str:
    """한자 맞추기용: norm_name 다음, 글자 아닌 것(-, ‘’, 『』 등)을 지운다. 깨진 자리 '?'는 남겨 잘못 맞지 않게."""
    return re.sub(r"[^\w?]|_", "", norm_name(s or ""))


def name_key(s: str) -> str:
    k = norm_name(s or "")
    return k or (s or "").strip().lower()


def split_paren(s: str) -> tuple[str, str]:
    """'이헌(李櫶)' -> ('이헌', '李櫶'). 끝 괄호가 없으면 (s, '')."""
    s = (s or "").strip()
    m = _PAREN.match(s)
    if not m or not m.group(1):
        return s, ""
    return m.group(1).strip(), m.group(2).strip()


def first_sentence(text: str, maxlen: int = 160) -> str:
    """요약 앞부분: 첫 마침표(숫자 뒤가 아닌 것)까지, 길면 maxlen에서 자른다."""
    t = re.sub(r"\s+", " ", text or "").strip()
    m = re.search(r"(?<![\d.])\.", t)
    if m and m.end() <= maxlen:
        return t[: m.end()]
    return t if len(t) <= maxlen else t[: maxlen - 1] + "…"


def clip(s: str, n: int = 160) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def kv(*pairs) -> str:
    """('유형', '물품'), ('분야', '') -> '유형: 물품' (빈 값은 뺌)."""
    return "; ".join(f"{k}: {v}" for k, v in pairs if (v or "").strip())


# ---------- 항목 ----------

def _item(db: str, db_id: str, name: str, hanja: str = "", aliases=(), category: str = "", gloss: str = "",
          url: str = "", url_note: str = "", note: str = "", flags=(), other_ids=()) -> dict:
    name = (name or "").strip()
    hanja = (hanja or "").strip()
    aliases = [a.strip() for a in aliases if a and a.strip() and a.strip() != name]
    aliases = list(dict.fromkeys(aliases))
    norm = name_key(name)
    akeys = set()
    for a in aliases:
        out, par = split_paren(a)
        for k in (name_key(a), name_key(out)):
            if k and k != norm:
                akeys.add(k)
        if par and has_cjk(par):
            akeys.add(hanja_key(par))
        elif has_cjk(a):
            akeys.add(hanja_key(a))
    akeys.discard("")
    return {
        "db": db, "db_id": str(db_id), "name": name, "hanja": hanja, "aliases": aliases,
        "category": category or "", "gloss": gloss or "", "url": url or "", "url_note": url_note or "",
        "note": note or "", "flags": list(flags), "other_ids": [str(x) for x in other_ids],
        "norm": norm, "hnorm": hanja_key(hanja) if has_cjk(hanja) else "",
        "akeys": sorted(akeys),
    }


# ---------- 덤프 읽기 ----------

def _catalog(dumps_dir: Path) -> dict:
    cat = read_json(dumps_dir / "목록.json") or {}
    return cat.get("datasets") or {}


def _dump_file(dumps_dir: Path, ds_id: str, info: dict) -> Path:
    """목록.json이 적은 파일 이름을 dumps/<id>/ 바로 안의 것으로만 받는다."""
    name = info.get("file") or ""
    if not name or "/" in name or "\\" in name or name.startswith(".") or "\x00" in name:
        raise ValueError(f"{ds_id}: 목록.json의 파일 이름이 올바르지 않습니다: {name!r}")
    folder = (dumps_dir / ds_id).resolve()
    p = (folder / name).resolve()
    if p.parent != folder or not p.is_file():
        raise FileNotFoundError(f"{ds_id}: 파일이 없습니다: {p}")
    if p.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{ds_id}: 파일이 너무 큽니다({p.stat().st_size} 바이트)")
    return p


def _encoding(info: dict) -> str:
    e = (info.get("encoding") or "").strip().lower()
    if e in ("cp949", "euc-kr", "euc_kr"):
        return "cp949"
    return "utf-8-sig"   # utf-8 · utf-8-sig · 선언 없음: BOM이 있어도 없어도 읽힌다


def _csv_rows(path: Path, enc: str, need: list[str]) -> list[dict]:
    with open(path, encoding=enc, newline="") as f:
        r = csv.DictReader(f)
        missing = [c for c in need if c not in (r.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name}: 열이 없습니다: {missing} (있는 열: {r.fieldnames})")
        return [{k: (v or "") for k, v in row.items() if k is not None} for row in r]


def _xml_records(path: Path, tag: str) -> list[dict]:
    raw = path.read_bytes()
    head = raw[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in raw.upper():
        raise ValueError(f"{path.name}: DOCTYPE, ENTITY가 포함된 XML은 읽지 않습니다")
    root = ET.fromstring(raw)
    out = []
    for el in root:
        if el.tag != tag:
            continue
        out.append({c.tag: (c.text or "").strip() for c in el})
    return out


def _sha_ok(path: Path, info: dict) -> bool | None:
    want = info.get("sha256")
    if not want:
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest() == want


def read_encykorea(path: Path, enc: str, db: str = "15148089") -> tuple[list[dict], dict]:
    """한국민족문화대백과사전(민백) 표제어 CSV."""
    rows = _csv_rows(path, enc, ["항목 아이디", "항목 고유 웹주소", "항목명", "원어", "항목 분야", "항목 유형",
                                 "시대", "항목 정의"])
    good = re.compile(r"E\d{7}")
    items, seen, broken, dups = [], {}, 0, 0
    last = None
    for r in rows:
        i = r["항목 아이디"].strip()
        if not good.fullmatch(i):
            # 앞 행의 칸 안 줄바꿈 · 따옴표가 깨져 잘려 나온 조각. 버리고, 앞 행에 표시한다
            broken += 1
            if last is not None and "앞뒤 행 깨짐" not in " ".join(last["flags"]):
                last["flags"].append("앞뒤 행 깨짐: 덤프에서 이 행 다음 줄이 조각나 있어 분류 · 뜻이 잘렸을 수 있음")
            continue
        if i in seen:
            dups += 1
            continue
        url = r["항목 고유 웹주소"].strip()
        if not re.fullmatch(r"https?://\S+", url):
            url = ""
        it = _item(db, i, r["항목명"], hanja=r["원어"],
                   category=kv(("유형", r["항목 유형"]), ("분야", r["항목 분야"])),
                   gloss=first_sentence(r["항목 정의"]), url=url, note=kv(("시대", r["시대"])))
        if not it["name"]:
            broken += 1
            continue
        seen[i] = it
        items.append(it)
        last = it
    return items, {"rows": len(rows), "broken_rows": broken, "dup_ids": dups}


def read_grandculture(path: Path, enc: str, db: str = "15052768") -> tuple[list[dict], dict]:
    """한국향토문화전자대전 텍스트 메타데이터 CSV. 같은 id가 http · https 두 행이면 뒤 행(고친 판)을 쓴다."""
    rows = _csv_rows(path, enc, ["아이디(ID)", "대표항목명", "한글항목명", "한자항목명", "이칭별칭", "키워드",
                                 "대표분야", "대표유형", "표준지역", "표준시대", "링크주소(URL)"])
    by: dict[str, list[dict]] = defaultdict(list)
    order = []
    for r in rows:
        i = r["아이디(ID)"].strip()
        if not i:
            continue
        if i not in by:
            order.append(i)
        by[i].append(r)
    items, dup_ids, changed = [], 0, 0
    for i in order:
        group = by[i]
        r = group[-1]
        flags, extra = [], []
        if len(group) > 1:
            dup_ids += 1
            urls = [g["링크주소(URL)"] for g in group]
            same = all({k: v for k, v in g.items() if k != "링크주소(URL)"} ==
                       {k: v for k, v in r.items() if k != "링크주소(URL)"} for g in group)
            changed += 0 if same else 1
            flags.append(f"같은 id {len(group)}행(" + " · ".join(u.split(':')[0] for u in urls) + ")"
                         + ("" if same else ", 내용이 달라 뒤 행을 씀"))
            extra = [g["대표항목명"] for g in group[:-1]] + [g["한글항목명"] for g in group[:-1]]
        aliases = [r["한글항목명"]] + re.split(r"\s*[|,]\s*", r["이칭별칭"]) + extra   # '·'는 이름 안에도 있어 가르지 않음
        url = r["링크주소(URL)"].strip()
        if not re.fullmatch(r"https?://\S+", url):
            url = ""
        it = _item(db, i, r["대표항목명"], hanja=r["한자항목명"], aliases=aliases,
                   category=kv(("유형", r["대표유형"]), ("분야", r["대표분야"])),
                   url=url, url_note=UNCHECKED if url else "",
                   note=clip(kv(("지역", r["표준지역"]), ("시대", r["표준시대"]),
                                ("키워드", r["키워드"].replace("|", ", ")))),
                   flags=flags)
        if it["name"]:
            items.append(it)
    return items, {"rows": len(rows), "dup_ids": dup_ids, "dup_changed": changed}


def read_people(path: Path, db: str = "15052748") -> tuple[list[dict], dict]:
    """한국역대인명정보 XML. 덤프에 id가 없어 파일 안 차례(#00001)를 id로 쓴다."""
    recs = _xml_records(path, "인물")
    items = []
    for n, r in enumerate(recs, 1):
        name, hanja = split_paren(r.get("TITLENAME", ""))
        alias_fields = [("자", r.get("JA", "")), ("호", r.get("HO", "")), ("초명", r.get("FIRST_NAME", "")),
                        ("개명", r.get("TRAN_NAME", ""))]
        life = "~".join(x for x in (r.get("LIVE_YEAR", ""), r.get("DIE_YEAR", "")))
        it = _item(db, f"#{n:05d}", name, hanja=hanja, aliases=[v for _, v in alias_fields],
                   note=kv(("생몰", life if life.strip("~") else ""), ("본관", r.get("ORIGINNAME", "")),
                           *alias_fields),
                   url_note="덤프에 주소 칸 없음",
                   flags=["id 없음: 덤프 안 차례 번호(#)를 id로 씀"])
        if it["name"]:
            items.append(it)
    return items, {"rows": len(recs)}


def read_munkwa(path: Path, db: str = "15052752") -> tuple[list[dict], dict]:
    """조선조문과급제자 XML."""
    recs = _xml_records(path, "급제자")
    items, seen, dups = [], set(), 0
    for r in recs:
        i = r.get("ID", "")
        if not i or i in seen:
            dups += 1
            continue
        seen.add(i)
        name, hanja = split_paren(r.get("급제자", ""))
        exam = " ".join(x for x in (r.get("시험년", ""), r.get("시험명", ""), r.get("등급", ""),
                                    (r.get("등위", "") + "위") if r.get("등위") else "") if x)
        it = _item(db, i, name, hanja=hanja, aliases=[r.get("자", ""), r.get("호", "")],
                   note=kv(("급제", exam), ("생몰", f"{r.get('생년', '')}~{r.get('졸년', '')}".strip("~")),
                           ("본관", r.get("본관", "")), ("거주지", r.get("거주지", "")), ("자", r.get("자", "")),
                           ("호", r.get("호", "")), ("시호", r.get("시호", ""))),
                   url_note="덤프에 주소 칸 없음")
        if it["name"]:
            items.append(it)
    return items, {"rows": len(recs), "dup_or_empty_ids": dups}


def read_office(path: Path, db: str = "15052751") -> tuple[list[dict], dict]:
    """조선조관직명정보 XML(공공누리 제1유형: 출처 표시)."""
    recs = _xml_records(path, "관직명")
    items, seen, dups = [], set(), 0
    for r in recs:
        i = r.get("ID", "")
        if not i or i in seen:
            dups += 1
            continue
        seen.add(i)
        name, hanja = split_paren(r.get("관직", ""))
        aliases = [a for a in re.split(r"\s*[,，]\s*", r.get("관직이칭", "")) if a]
        it = _item(db, i, name, hanja=hanja, aliases=aliases,
                   category=kv(("동서반", r.get("동서반", "")), ("문무구분", r.get("문무구분", ""))),
                   gloss=first_sentence(r.get("내용", "")), note=kv(("시대", r.get("시대", ""))),
                   url_note="덤프에 주소 칸 없음")
        if it["name"]:
            items.append(it)
    return items, {"rows": len(recs), "dup_or_empty_ids": dups}


def read_subject(path: Path, enc: str, db: str = "15148641") -> tuple[list[dict], dict]:
    """한국학 주제어 사전 CSV."""
    rows = _csv_rows(path, enc, ["주제어 아이디", "주표제어", "부표제어", "분야", "유형", "시대", "정의"])
    items, seen = [], set()
    for r in rows:
        i = r["주제어 아이디"].strip()
        if not i or i in seen:
            continue
        seen.add(i)
        sub = r["부표제어"].strip()
        it = _item(db, i, r["주표제어"], hanja=sub if has_cjk(sub) else "",
                   aliases=[] if has_cjk(sub) else [sub],
                   category=kv(("유형", r["유형"]), ("분야", r["분야"])),
                   gloss=first_sentence(r["정의"]), note=kv(("시대", r["시대"])), url_note="덤프에 주소 칸 없음")
        if it["name"]:
            items.append(it)
    return items, {"rows": len(rows)}


def _short_hanja(hangul: str, hanja: str) -> bool:
    return bool(hanja) and len(hanja_key(hanja)) < len(name_key(hangul))


def read_banchado(p65: Path, e65: str, p64: Path, e64: str, p61: Path, e61: str) -> dict[str, tuple[list, dict]]:
    """장서각 소장 의궤 반차도 복식 셋.

    15049065 복식 목록(cp949): 복식 하나가 한 항목. cp949에 없는 한자는 '?' 없이 빠져 있다(복두 '頭').
    15049064 사전 연계: 연계 이름 · 주소가 같은 행을 한 항목으로 묶는다(id는 가장 작은 연계번호, 나머지는 other_ids).
    15049061 직책별 착용: 직책 하나가 한 항목(id는 첫 복식착용 아이디). 깨진 한자 '?'는 그대로 두고 표시한다.
    """
    r65 = _csv_rows(p65, e65, ["복식ID", "복식명_한글", "북식명_한자"])
    r64 = _csv_rows(p64, e64, ["복식ID", "복식명_연계번호", "복식명_연계명칭_한글", "복식명_연계명칭_한자",
                               "복식명_연계URL", "연계사이트명"])
    r61 = _csv_rows(p61, e61, ["복식착용 아이디", "직책명", "복식착용번호", "복식 아이디", "복식명"])
    c65 = {r["복식ID"].strip(): r for r in r65}

    # 15049061: 직책 -> 착용 묶음, 복식 아이디 -> 그 복식명(한자 포함)
    jobs: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    worn_by: dict[str, list[str]] = defaultdict(list)
    name61: dict[str, str] = {}
    for r in r61:
        job = r["직책명"].strip()
        jobs[job][r["복식착용 아이디"].strip()].append(r["복식명"].strip())
        cid = r["복식 아이디"].strip()
        name61.setdefault(cid, r["복식명"].strip())
        if job not in worn_by[cid]:
            worn_by[cid].append(job)
    links: dict[str, list[str]] = defaultdict(list)
    for r in r64:
        links[r["복식ID"].strip()].append(r["복식명_연계명칭_한글"].strip())

    # 반차도 안에서 같은 표제어의 온전한 한자(15049065 · 15049061 복식명), 깨진 '?' 채움에 쓴다
    full_hanja: dict[str, str] = {}
    for cid, r in c65.items():
        h = r["북식명_한자"].strip()
        if h and not _short_hanja(r["복식명_한글"], h):
            full_hanja.setdefault(name_key(r["복식명_한글"]), h)
    for nm in name61.values():
        a, h = split_paren(nm)
        if h and "?" not in h and not _short_hanja(a, h):
            full_hanja.setdefault(name_key(a), h)

    def fill(hangul: str, hanja: str, flags: list[str]) -> str:
        if "?" not in hanja:
            return hanja
        cand = full_hanja.get(name_key(hangul), "")
        pat = "^" + re.escape(hanja).replace(r"\?", ".") + "$"
        if cand and len(cand) == len(hanja) and re.match(pat, cand):
            flags.append(f"한자 채움: 덤프 '{hanja}'의 ?를 반차도 안 같은 표제어의 '{cand}'로 채움")
            return cand
        flags.append(f"한자 깨짐: 덤프에 '{hanja}'(?는 변환에서 깨진 글자), 그대로 둠")
        return hanja

    out = {}
    # 15049065
    items, filled = [], 0
    for cid, r in c65.items():
        hangul, h = r["복식명_한글"].strip(), r["북식명_한자"].strip()
        flags = []
        n61 = name61.get(cid, "")
        _, h61 = split_paren(n61)
        if h61 and h61 != h and "?" not in h61 and not _short_hanja(hangul, h61) and _short_hanja(hangul, h):
            flags.append(f"한자 채움: 덤프 '{h}'가 짧아(cp949 변환) 15049061의 '{h61}'로 채움")
            h = h61
            filled += 1
        elif _short_hanja(hangul, h):
            flags.append(f"한자 빠짐 의심: 한글 {len(hangul)}자에 한자 {len(h)}자(cp949 변환에서 빠졌을 수 있음)"
                         + (f", 15049061에는 '{h61}'" if h61 and h61 != h else ""))
        worn = worn_by.get(cid, [])
        note = kv(("착용 직책", ", ".join(worn[:4]) + (f" 외 {len(worn) - 4}" if len(worn) > 4 else "")),
                  ("실록사전 연계", ", ".join(dict.fromkeys(links.get(cid, [])))))
        items.append(_item("15049065", cid, hangul, hanja=h, note=note, flags=flags,
                           url_note="덤프에 주소 칸 없음"))
    out["15049065"] = (items, {"rows": len(r65), "hanja_filled": filled})

    # 15049064: (이름, 한자, 주소)로 묶음
    groups: dict[tuple, list[dict]] = {}
    for r in r64:
        key = (r["복식명_연계명칭_한글"].strip(), r["복식명_연계명칭_한자"].strip(), r["복식명_연계URL"].strip())
        groups.setdefault(key, []).append(r)
    items = []
    for (hangul, h, url), rs in groups.items():
        rs = sorted(rs, key=lambda x: int(x["복식명_연계번호"]) if x["복식명_연계번호"].strip().isdigit() else 10**9)
        flags = []
        if not re.fullmatch(r"https?://\S+", url):
            url = ""
        elif re.search(r"/Index[a-z_]+=", url):
            flags.append("주소 꼴 이상: 'Index' 뒤에 '?'가 빠진 듯함(덤프 그대로 둠)")
        if _short_hanja(hangul, h):
            flags.append(f"한자 빠짐 의심: 한글 {len(hangul)}자에 한자 {len(h)}자")
        cids = list(dict.fromkeys(r["복식ID"].strip() for r in rs))
        names = [f"{c} {c65[c]['복식명_한글']}" if c in c65 else c for c in cids]
        items.append(_item("15049064", rs[0]["복식명_연계번호"].strip(), hangul, hanja=h, url=url,
                           url_note=UNCHECKED if url else "",
                           category=kv(("연계사이트", rs[0]["연계사이트명"])),
                           note=clip(kv(("연계 복식", ", ".join(names)))), flags=flags,
                           other_ids=[r["복식명_연계번호"].strip() for r in rs[1:]]))
    out["15049064"] = (items, {"rows": len(r64)})

    # 15049061: 직책마다
    items, broken = [], 0
    for job, sets in jobs.items():
        hangul, h = split_paren(job)
        flags = []
        h2 = fill(hangul, h, flags) if "?" in h else h
        broken += 1 if "?" in h else 0
        ids = list(sets)
        worn = " / ".join(f"{sid[-4:]} " + "·".join(v) for sid, v in sets.items())
        items.append(_item("15049061", ids[0], hangul, hanja=h2, note=clip(kv(("착용", worn))), flags=flags,
                           url_note="덤프에 주소 칸 없음", other_ids=ids[1:]))
    out["15049061"] = (items, {"rows": len(r61), "broken_hanja_jobs": broken})
    return out


def registry_items() -> list[dict]:
    """등록부(out/registry.json)의 개념 노드. 주소 · 시기 · 비고는 out/nodes.csv에서."""
    from .common import registry
    reg = registry()
    nodes = {r["id"]: r for r in read_csv(NODES_FILE)}
    items = []
    for cid, c in (reg.get("concepts") or {}).items():
        n = nodes.get(cid, {})
        items.append(_item("registry", c.get("id") or cid, c.get("name", ""), hanja=c.get("hanja", ""),
                           aliases=c.get("aliases") or [],
                           category=f"{c.get('class', '')}/{c.get('subclass', '')}",
                           url=n.get("aks_url", ""),
                           note=clip(kv(("시기", n.get("period", "")), ("처음 입력", c.get("first_input", "")),
                                        ("근거", c.get("basis", "")), ("비고", n.get("note", ""))))))
    return items


def read_all(dumps_dir: Path = DUMPS) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    """덤프 9종 + 등록부를 읽어 {db: [항목]}과 {db: 정보}를 낸다."""
    cat = _catalog(dumps_dir)
    files, info = {}, {}
    for ds in [k for k in DBS if k != "registry"]:
        if ds not in cat:
            raise FileNotFoundError(f"목록.json에 {ds}가 없습니다")
        files[ds] = _dump_file(dumps_dir, ds, cat[ds])
        info[ds] = {"label": cat[ds].get("label") or cat[ds].get("name") or ds, "file": files[ds].name,
                    "license": cat[ds].get("라이선스", ""), "encoding": _encoding(cat[ds]),
                    "sha256_ok": _sha_ok(files[ds], cat[ds])}
    enc = {k: v["encoding"] for k, v in info.items()}
    got: dict[str, tuple[list, dict]] = {}
    got["15148089"] = read_encykorea(files["15148089"], enc["15148089"])
    got["15052768"] = read_grandculture(files["15052768"], enc["15052768"])
    got["15052748"] = read_people(files["15052748"])
    got["15052752"] = read_munkwa(files["15052752"])
    got["15052751"] = read_office(files["15052751"])
    got["15148641"] = read_subject(files["15148641"], enc["15148641"])
    got.update(read_banchado(files["15049065"], enc["15049065"], files["15049064"], enc["15049064"],
                             files["15049061"], enc["15049061"]))
    got["registry"] = (registry_items(), {"rows": None})
    info["registry"] = {"label": DBS["registry"]["label"], "file": str(REGISTRY_FILE.relative_to(ROOT)),
                        "license": "", "encoding": "utf-8", "sha256_ok": None}
    items = {k: v[0] for k, v in got.items()}
    for k, (its, st) in got.items():
        info[k]["stats"] = st
        info[k]["items"] = len(its)
    return items, info


# ---------- 색인 짓기 ----------

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE dbs(db TEXT PRIMARY KEY, short TEXT, label TEXT, file TEXT, license TEXT, items INTEGER, info TEXT);
CREATE TABLE items(
  rid INTEGER PRIMARY KEY,
  db TEXT NOT NULL, db_id TEXT NOT NULL, name TEXT NOT NULL, hanja TEXT, aliases TEXT,
  category TEXT, gloss TEXT, url TEXT, url_note TEXT, note TEXT, flags TEXT,
  norm TEXT NOT NULL, hnorm TEXT, anorm TEXT, prio INTEGER NOT NULL
);
CREATE TABLE alias(key TEXT NOT NULL, rid INTEGER NOT NULL);
CREATE TABLE other_ids(db TEXT NOT NULL, db_id TEXT NOT NULL, rid INTEGER NOT NULL, PRIMARY KEY(db, db_id)) WITHOUT ROWID;
CREATE VIRTUAL TABLE fts USING fts5(norm, hnorm, anorm, gloss, content='', tokenize='trigram');
CREATE TABLE scan(db TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, starts BLOB NOT NULL, rids BLOB NOT NULL,
  PRIMARY KEY(db, kind));
"""
SCAN_KINDS = ("norm", "akey", "hnorm", "gloss")   # 짧은 질의(한두 글자) 부분 일치용으로 줄바꿈으로 이은 글
INDEXES = """
CREATE UNIQUE INDEX items_dbid ON items(db, db_id);
CREATE INDEX items_norm ON items(norm);
CREATE INDEX items_hnorm ON items(hnorm);
CREATE INDEX alias_key ON alias(key);
"""


def build(out_path: Path | str = INDEX_FILE, dumps_dir: Path | str = DUMPS) -> dict:
    """덤프 9종 + 등록부를 sqlite 파일 하나로 색인한다. 임시 파일에 짓고 다 되면 바꿔 넣는다."""
    t0 = time.time()
    out_path, dumps_dir = Path(out_path), Path(dumps_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    items, info = read_all(dumps_dir)
    t_read = time.time() - t0
    tmp = out_path.with_name(out_path.name + f".tmp{os.getpid()}")
    for p in (tmp, Path(str(tmp) + "-journal")):
        if p.exists():
            p.unlink()
    con = sqlite3.connect(tmp)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.executescript(SCHEMA)
        rid = 0
        rows, arows, orows, frows = [], [], [], []
        scans: dict[tuple, tuple[list, list]] = {}
        for db, its in items.items():
            prio = DBS[db]["prio"]
            seen = set()
            for k in SCAN_KINDS:
                scans[(db, k)] = ([], [])
            for it in its:
                if it["db_id"] in seen:
                    continue
                seen.add(it["db_id"])
                rid += 1
                for k, vals in (("norm", [it["norm"]]), ("akey", it["akeys"]), ("hnorm", [it["hnorm"]]),
                                ("gloss", [it["gloss"].lower()])):
                    for v in vals:
                        v = v.replace("\n", " ")
                        if v:
                            scans[(db, k)][0].append(v)
                            scans[(db, k)][1].append(rid)
                anorm = " ".join(it["akeys"])
                rows.append((rid, db, it["db_id"], it["name"], it["hanja"],
                             json.dumps(it["aliases"], ensure_ascii=False), it["category"], it["gloss"], it["url"],
                             it["url_note"], it["note"], json.dumps(it["flags"], ensure_ascii=False),
                             it["norm"], it["hnorm"], anorm, prio))
                arows.extend((k, rid) for k in it["akeys"])
                orows.extend((db, o, rid) for o in it["other_ids"] if o and o not in seen)
                frows.append((rid, it["norm"], it["hnorm"], anorm, it["gloss"]))
        con.executemany(f"INSERT INTO items VALUES({','.join('?' * 16)})", rows)
        con.executemany("INSERT INTO alias VALUES(?,?)", arows)
        con.executemany("INSERT OR IGNORE INTO other_ids VALUES(?,?,?)", orows)
        con.executemany("INSERT INTO fts(rowid, norm, hnorm, anorm, gloss) VALUES(?,?,?,?,?)", frows)
        for (db, k), (vals, rids) in scans.items():
            starts, p = array("i"), 0
            for v in vals:
                starts.append(p)
                p += len(v) + 1
            con.execute("INSERT INTO scan VALUES(?,?,?,?,?)",
                        (db, k, "\n".join(vals), starts.tobytes(), array("i", rids).tobytes()))
        con.executescript(INDEXES)
        con.execute("INSERT INTO fts(fts) VALUES('optimize')")
        for db, i in info.items():
            con.execute("INSERT INTO dbs VALUES(?,?,?,?,?,?,?)",
                        (db, DBS[db]["short"], i["label"], i["file"], i["license"], i["items"],
                         json.dumps({k: v for k, v in i.items() if k not in ("label", "file", "license", "items")},
                                    ensure_ascii=False)))
        reg_stat = REGISTRY_FILE.stat() if REGISTRY_FILE.exists() else None
        meta = {"schema": SCHEMA_VERSION, "built_at": now(), "dumps": str(dumps_dir), "byteorder": sys.byteorder,
                "registry_mtime": reg_stat.st_mtime if reg_stat else None,
                "sqlite": sqlite3.sqlite_version, "read_seconds": round(t_read, 2)}
        con.executemany("INSERT INTO meta VALUES(?,?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in meta.items()])
        con.commit()
        con.execute("ANALYZE")
        con.commit()
    finally:
        con.close()
    os.replace(tmp, out_path)
    secs = time.time() - t0
    return {"path": str(out_path), "seconds": round(secs, 1), "read_seconds": round(t_read, 1),
            "bytes": out_path.stat().st_size, "items": sum(v["items"] for v in info.values()), "dbs": info}


# ---------- 찾기 ----------

_local = threading.local()
_reg_cache: dict = {"key": None, "items": []}
_reg_lock = threading.Lock()


def _connect(path: Path) -> sqlite3.Connection:
    """스레드마다 읽기 전용 연결 하나. 색인이 새로 지어져(파일이 바뀌어) 있으면 다시 연다."""
    path = Path(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        raise FileNotFoundError(f"색인이 없습니다: {path} (먼저 `uv run python -m pipeline.search index`를 실행하세요)") from None
    key = (str(path), st.st_ino, st.st_mtime_ns)
    cons = getattr(_local, "cons", None)
    if cons is None:
        cons = _local.cons = {}
    old = cons.get(str(path))
    if old and old[0] == key:
        return old[1]
    if old:
        old[1].close()
    con = sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cons[str(path)] = (key, con)
    return con


def _live_registry() -> list[dict] | None:
    """out/registry.json이 있으면 그것(바뀌었을 때만 다시 읽음), 없으면 None(색인 안의 사본을 씀)."""
    try:
        st = REGISTRY_FILE.stat()
    except FileNotFoundError:
        return None
    try:
        nst = NODES_FILE.stat()
        nkey = (nst.st_mtime_ns, nst.st_size)
    except FileNotFoundError:
        nkey = None
    key = (st.st_mtime_ns, st.st_size, nkey)
    with _reg_lock:
        if _reg_cache["key"] != key:
            _reg_cache["items"] = registry_items()
            _reg_cache["key"] = key
        return _reg_cache["items"]


def resolve_db(db) -> list[str] | None:
    """'민백' · '15148089' · 'registry' · '반차도' · '민백,향토' · ['민백', ...] -> [덤프 id]. 없으면 None(전부)."""
    if db is None or db == "" or db == []:
        return None
    parts = db if isinstance(db, (list, tuple)) else str(db).split(",")
    out = []
    for p in parts:
        p = str(p).strip()
        if not p:
            continue
        ids = DB_NAMES.get(p) or DB_NAMES.get(p.lower())
        if not ids:
            raise ValueError(f"모르는 db입니다: {p!r} (쓸 수 있는 것: {', '.join(sorted(DB_NAMES))})")
        out.extend(i for i in ids if i not in out)
    return out or None


def _query_keys(q: str) -> tuple[str, str, str]:
    """질의 -> (정규화 이름, 한자 열쇠, 뜻풀이용 원문). '홀(笏)'이면 한자 열쇠는 괄호 속 '笏'."""
    raw = re.sub(r"\s+", " ", q or "").strip()
    base = raw if norm_name(raw) else re.sub(r"[()\[\]（）【】]", " ", raw).strip()   # '(笏)'처럼 괄호뿐이면 괄호를 벗김
    qn = norm_name(base)
    _, par = split_paren(base)
    qh = hanja_key(par) if par and has_cjk(par) else (hanja_key(base) if has_cjk(base) else "")
    return qn, qh, raw


def _judge(it: dict, qn: str, qh: str, raw: str) -> tuple[str, float, str] | None:
    """항목 하나가 어느 규칙으로 걸리나 -> (규칙, 점수, 걸린 글). 안 걸리면 None."""
    norm, hnorm, akeys = it["norm"], it["hnorm"], it["akeys"]
    prio = DBS.get(it["db"], {}).get("prio", 0) * 0.5
    rule = matched = None
    extra = 0.0
    if qn and norm == qn:
        rule, matched = "name_exact", it["name"]
    elif qh and hnorm == qh:
        rule, matched = "hanja_exact", it["hanja"]
    elif (qn and qn in akeys) or (qh and qh in akeys):
        rule = "alias_exact"
        k = qn if qn in akeys else qh
        matched = next((a for a in it["aliases"] if k in (name_key(a), name_key(split_paren(a)[0]),
                                                           hanja_key(split_paren(a)[1] or a))), k)
    elif qn and norm.startswith(qn):
        rule, matched, extra = "prefix", it["name"], -min(len(norm) - len(qn), 10) * 0.5
    elif qh and hnorm.startswith(qh):
        rule, matched, extra = "prefix", it["hanja"], -min(len(hnorm) - len(qh), 10) * 0.5
    else:
        sub_a = next((k for k in akeys if (qn and qn in k) or (qh and qh in k)), None)
        if (qn and qn in norm) or (qh and qh in hnorm) or sub_a:
            rule = "substring"
            if qn and qn in norm:
                matched, extra = it["name"], -min(len(norm) - len(qn), 10) * 0.5
            elif qh and qh in hnorm:
                matched, extra = it["hanja"], -min(len(hnorm) - len(qh), 10) * 0.5
            else:
                matched, extra = sub_a, -min(len(sub_a) - len(qn or qh), 10) * 0.5 - 0.5
        elif raw and raw.lower() in (it["gloss"] or "").lower():
            rule, matched = "gloss", it["gloss"]
            extra = -min((it["gloss"] or "").lower().find(raw.lower()) / 20, 5)
    if rule is None:
        return None
    return rule, round(RULES[rule][1] + prio + extra, 2), matched


def _row_item(r: sqlite3.Row) -> dict:
    it = {c: r[c] for c in ITEM_COLS}
    it["aliases"] = json.loads(r["aliases"] or "[]")
    it["flags"] = json.loads(r["flags"] or "[]")
    it["norm"], it["hnorm"] = r["norm"], r["hnorm"] or ""
    it["akeys"] = (r["anorm"] or "").split()
    return it


def _fts_phrase(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'


_scan_cache: dict = {}
_scan_lock = threading.Lock()


def _index_key(path: Path) -> tuple:
    st = Path(path).stat()
    return (str(path), st.st_ino, st.st_mtime_ns)


def _scanner(con: sqlite3.Connection, ikey: tuple, db: str, kind: str) -> tuple[str, array, array]:
    """scan 표의 한 줄(줄바꿈으로 이은 글 · 각 항목의 시작 자리 · rid)을 메모리에 올린다(색인 판마다 한 번)."""
    k = (ikey, db, kind)
    with _scan_lock:
        hit = _scan_cache.get(k)
    if hit is not None:
        return hit
    r = con.execute("SELECT text, starts, rids FROM scan WHERE db = ? AND kind = ?", (db, kind)).fetchone()
    if r is None:
        hit = ("", array("i"), array("i"))
    else:
        st, rs = array("i"), array("i")
        st.frombytes(r[1])
        rs.frombytes(r[2])
        bo = con.execute("SELECT value FROM meta WHERE key = 'byteorder'").fetchone()
        if bo and json.loads(bo[0]) != sys.byteorder:
            st.byteswap()
            rs.byteswap()
        hit = (r[0], st, rs)
    with _scan_lock:
        for old in [x for x in _scan_cache if x[0][0] == ikey[0] and x[0] != ikey]:
            del _scan_cache[old]   # 다시 지은 색인의 옛 판은 버린다
        _scan_cache[k] = hit
    return hit


def _scan(con: sqlite3.Connection, ikey: tuple, dbs: list[str], kind: str, q: str, cap: int) -> list[int]:
    """짧은 질의의 부분 일치: 이은 글에서 str.find로 찾는다(SQL instr 훑기보다 열 배쯤 빠름).
    이름 쪽은 짧은 것 먼저, 뜻 쪽은 DB 차례 · 앞에 나온 것 먼저."""
    found = []
    for db in dbs:
        text, starts, rids = _scanner(con, ikey, db, kind)
        n, prio = len(starts), DBS.get(db, {}).get("prio", 0)
        pos = text.find(q)
        while pos != -1:
            i = bisect_right(starts, pos) - 1
            end = starts[i + 1] - 1 if i + 1 < n else len(text)
            key = (-prio, pos - starts[i]) if kind == "gloss" else (end - starts[i], -prio)
            found.append((key, rids[i]))
            pos = text.find(q, end + 1)
    return [rid for _, rid in nsmallest(cap, found)]


def _sql_candidates(con: sqlite3.Connection, ikey: tuple, qn: str, qh: str, raw: str, dbs: list[str] | None,
                    need: int, judge) -> dict[int, tuple]:
    """층마다 후보를 모아 판정한다. 위 층에서 서로 다른 (db, 이름) need개가 차면 아래 층은 건너뛴다.
    완전 · 앞부분 일치는 b-tree, 부분 · 뜻은 세 글자 이상이면 FTS5 trigram, 미만이면 _scan."""
    where_db, args_db = "", []
    if dbs is not None:
        where_db = f" AND db IN ({','.join('?' * len(dbs))})"
        args_db = list(dbs)
    all_dbs = list(dbs) if dbs is not None else list(DBS)
    got: dict[int, tuple] = {}

    def take_rids(rids: list[int]) -> None:
        rids = [r for r in dict.fromkeys(rids) if r not in got]
        for i in range(0, len(rids), 500):
            chunk = rids[i:i + 500]
            q = f"SELECT * FROM items WHERE rid IN ({','.join('?' * len(chunk))}){where_db}"
            for r in con.execute(q, chunk + args_db):
                it = _row_item(r)
                j = judge(it)
                if j:
                    got[r["rid"]] = (it, j)

    def take(sql: str, args: list) -> None:
        take_rids([r[0] for r in con.execute(sql, args)])

    def enough() -> bool:
        return len({(v[0]["db"], v[0]["norm"]) for v in got.values()}) >= need

    # 1~3: 완전 일치(b-tree)
    if qn:
        take(f"SELECT rid FROM items WHERE norm = ?{where_db}", [qn] + args_db)
    if qh:
        take(f"SELECT rid FROM items WHERE hnorm = ?{where_db}", [qh] + args_db)
    keys = [k for k in dict.fromkeys((qn, qh)) if k]
    if keys:
        take(f"SELECT rid FROM alias WHERE key IN ({','.join('?' * len(keys))})", keys)
    if enough():
        return got
    # 4: 앞부분(b-tree 범위)
    for col, k in (("norm", qn), ("hnorm", qh)):
        if k:
            take(f"SELECT rid FROM items WHERE {col} >= ? AND {col} < ?{where_db} ORDER BY length({col}) LIMIT ?",
                 [k, k + "\U0010ffff"] + args_db + [CANDIDATES])
    if enough():
        return got
    # 5: 부분(이름 · 다른 이름 · 한자)
    fts_terms = []
    for kinds, cols, k in ((("norm", "akey"), "{norm anorm}", qn), (("hnorm", "akey"), "{hnorm anorm}", qh)):
        if not k:
            continue
        if len(k) >= 3:
            fts_terms.append(f"{cols} : {_fts_phrase(k)}")
        else:
            for kind in kinds:
                take_rids(_scan(con, ikey, all_dbs, kind, k, CANDIDATES))
    if fts_terms:
        take("SELECT items.rid FROM fts JOIN items ON items.rid = fts.rowid WHERE fts MATCH ?"
             f"{where_db} ORDER BY length(items.norm) LIMIT ?", [" OR ".join(fts_terms)] + args_db + [CANDIDATES])
    if enough():
        return got
    # 6: 한 줄 뜻
    if raw:
        if len(raw) >= 3:
            take("SELECT items.rid FROM fts JOIN items ON items.rid = fts.rowid WHERE fts MATCH ?"
                 f"{where_db} ORDER BY items.prio DESC LIMIT ?", [f"gloss : {_fts_phrase(raw)}"] + args_db + [CANDIDATES])
        else:
            take_rids(_scan(con, ikey, all_dbs, "gloss", raw.lower(), CANDIDATES))
    return got


def _public(it: dict, j: tuple, info: dict) -> dict:
    rule, score, matched = j
    d = {c: it[c] for c in ITEM_COLS}
    d["db_label"] = info.get(it["db"], {}).get("label", it["db"])
    d["license"] = info.get(it["db"], {}).get("license", "")
    d["norm"] = it["norm"]
    d["score"] = score
    d["rule"] = rule
    d["rule_ko"] = RULES[rule][0]
    d["matched"] = matched
    return d


def _db_info(con: sqlite3.Connection, ikey: tuple) -> dict:
    cache = getattr(_local, "dbinfo", None)
    if cache is None:
        cache = _local.dbinfo = {}
    k = ikey
    if k not in cache:
        cache[k] = {r["db"]: {"label": r["label"], "license": r["license"], "short": r["short"]}
                    for r in con.execute("SELECT db, label, license, short FROM dbs")}
    return cache[k]


def search(q: str, db=None, limit: int = 10, per_name: int = PER_NAME,
           index: Path | str = INDEX_FILE) -> list[dict]:
    """덤프 표제어 + 기존 노드에서 q를 찾는다. 결과마다 db · db_id · name · hanja · aliases · category · gloss ·
    url · url_note · note · flags · norm · score · rule(규칙 코드) · rule_ko · matched(걸린 글) · db_label · license.

    db: '민백' · '15148089' · 'registry' · '반차도' · '민백,향토' · 목록. per_name: 같은 DB의 같은 이름은 이만큼만(0은 제한 없음).
    """
    limit = max(1, min(int(limit), 1000))
    qn, qh, raw = _query_keys(q)
    if not qn and not qh:
        return []
    dbs = resolve_db(db)
    con = _connect(Path(index))
    ikey = _index_key(Path(index))
    info = dict(_db_info(con, ikey))
    info.setdefault("registry", {"label": DBS["registry"]["label"], "license": ""})
    live = _live_registry() if (dbs is None or "registry" in dbs) else None
    sql_dbs = dbs
    if live is not None:
        sql_dbs = [d for d in (dbs or list(DBS)) if d != "registry"]

    def judge(it):
        return _judge(it, qn, qh, raw)

    got = _sql_candidates(con, ikey, qn, qh, raw, sql_dbs, limit, judge) if sql_dbs != [] else {}
    cands = list(got.values())
    if live is not None:
        cands += [(it, j) for it in live if (j := judge(it))]
    cands.sort(key=lambda v: (-v[1][1], len(v[0]["name"]), v[0]["db"], v[0]["db_id"]))
    out, per, skipped = [], defaultdict(int), defaultdict(int)
    for it, j in cands:
        g = (it["db"], it["norm"])
        if per_name and per[g] >= per_name:
            skipped[g] += 1
            continue
        per[g] += 1
        out.append(_public(it, j, info))
    for d in out:   # 같은 이름이 더 있어 뺀 수(가져온 후보 안에서 센 것이라 적게 셀 수 있다)
        g = (d["db"], d["norm"])
        if skipped.get(g):
            d["same_name_skipped"] = skipped[g]
    return out[:limit]


def lookup(db: str, db_id: str, index: Path | str = INDEX_FILE) -> dict | None:
    """(db, db 안의 id) 하나. 묶인 다른 id(other_ids)로도 찾는다."""
    dbs = resolve_db(db)
    if not dbs or len(dbs) != 1:
        raise ValueError(f"db를 하나만 지정하세요: {db!r}")
    d, db_id = dbs[0], str(db_id).strip()
    if d == "registry":
        live = _live_registry()
        if live is not None:
            it = next((x for x in live if x["db_id"] == db_id), None)
            return _lookup_public(it, {"registry": {"label": DBS["registry"]["label"], "license": ""}}) if it else None
    con = _connect(Path(index))
    r = con.execute("SELECT * FROM items WHERE db = ? AND db_id = ?", (d, db_id)).fetchone()
    if r is None:
        o = con.execute("SELECT rid FROM other_ids WHERE db = ? AND db_id = ?", (d, db_id)).fetchone()
        if o:
            r = con.execute("SELECT * FROM items WHERE rid = ?", (o[0],)).fetchone()
    if r is None:
        return None
    out = _lookup_public(_row_item(r), _db_info(con, _index_key(Path(index))))
    out["other_ids"] = [x[0] for x in con.execute("SELECT db_id FROM other_ids WHERE rid = ?", (r["rid"],))]
    return out


def _lookup_public(it: dict, info: dict) -> dict:
    d = {c: it[c] for c in ITEM_COLS}
    d["db_label"] = info.get(it["db"], {}).get("label", it["db"])
    d["license"] = info.get(it["db"], {}).get("license", "")
    d["norm"] = it["norm"]
    d["other_ids"] = list(it.get("other_ids") or [])
    return d


def stats(index: Path | str = INDEX_FILE) -> dict:
    con = _connect(Path(index))
    meta = {r["key"]: json.loads(r["value"]) for r in con.execute("SELECT key, value FROM meta")}
    dbs = {r["db"]: {"short": r["short"], "label": r["label"], "items": r["items"]}
           for r in con.execute("SELECT db, short, label, items FROM dbs")}
    return {"index": str(index), "bytes": Path(index).stat().st_size, "built_at": meta.get("built_at"),
            "schema": meta.get("schema"), "items": sum(v["items"] for v in dbs.values()), "dbs": dbs,
            "registry_live": REGISTRY_FILE.exists()}


# ---------- HTTP ----------

def _is_loopback(host: str) -> bool:
    h = (host or "").strip().strip("[]")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _host_of(header: str) -> str:
    """Host 머리의 이름 부분: '127.0.0.1:8762' -> '127.0.0.1', '[::1]:8762' -> '::1'."""
    h = header.strip()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


class _Handler(BaseHTTPRequestHandler):
    server_version = "tric-search/1"
    index_path: Path = INDEX_FILE

    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
        self._code = code

    def do_GET(self) -> None:  # noqa: N802
        t0 = time.time()
        self._code, self._note = 0, ""
        try:
            host = _host_of(self.headers.get("Host") or "")
            if host and not _is_loopback(host):  # 브라우저를 거친 DNS 리바인딩 막기(Host 없는 HTTP/1.0은 둠)
                return self._send(403, {"error": "Host가 루프백이 아니다"})
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/health":
                return self._send(200, {"ok": True, **stats(self.index_path)})
            if u.path != "/search":
                return self._send(404, {"error": "없는 경로", "paths": ["/search?q=&db=&limit=", "/health"]})
            qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            q = (qs.get("q") or [""])[0]
            self._note = json.dumps(q, ensure_ascii=False)
            if not q.strip():
                return self._send(400, {"error": "q가 비었다"})
            if len(q) > MAX_Q:
                return self._send(400, {"error": f"q는 {MAX_Q}자까지"})
            try:
                limit = int((qs.get("limit") or ["10"])[0] or 10)
            except ValueError:
                return self._send(400, {"error": "limit은 정수"})
            limit = max(1, min(limit, MAX_LIMIT))
            db = (qs.get("db") or [""])[0] or None
            try:
                res = search(q, db=db, limit=limit, index=self.index_path)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            self._note += f" -> {len(res)}"
            return self._send(200, {"q": q, "db": db, "limit": limit, "count": len(res),
                                    "took_ms": round((time.time() - t0) * 1000, 1), "results": res})
        except FileNotFoundError as e:
            return self._send(503, {"error": str(e)})
        except Exception as e:  # noqa: BLE001 - 요청 하나가 서버를 죽이지 않게
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        finally:
            ms = (time.time() - t0) * 1000
            path = urllib.parse.urlsplit(self.path).path
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.client_address[0]} GET {path} {self._code} "
                             f"{ms:.0f}ms {self._note}\n".replace("\r", " "))

    def _refuse(self) -> None:
        self._send(405, {"error": "읽기만 한다(GET)"})
        path = urllib.parse.urlsplit(self.path).path
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.client_address[0]} {self.command} {path} 405\n")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse  # noqa: N815

    def log_request(self, code="-", size="-") -> None:  # 접근 기록은 do_GET · _refuse가 한 줄로 적는다
        pass

    def log_message(self, fmt, *args) -> None:  # 깨진 요청 같은 send_error만 여기로 온다
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.client_address[0]} " + (fmt % args).replace("\n", " ")
                         .replace("\r", " ") + "\n")


def make_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                index: Path | str = INDEX_FILE) -> ThreadingHTTPServer:
    """서버 객체만 짓는다(띄우지는 않음, 검사에서 port=0으로 쓴다). host가 루프백이 아니면 거절한다."""
    if not _is_loopback(host):
        raise SystemExit(f"루프백이 아닌 host에는 띄우지 않습니다: {host!r}")
    _connect(Path(index))  # 색인이 없으면 여기서 멈춘다
    handler = type("Handler", (_Handler,), {"index_path": Path(index)})
    cls = ThreadingHTTPServer
    if ":" in host.strip("[]"):
        cls = type("V6Server", (ThreadingHTTPServer,), {"address_family": socket.AF_INET6})
    httpd = cls((host.strip("[]"), port), handler)
    httpd.daemon_threads = True
    return httpd


def serve(host: str = "127.0.0.1", port: int = DEFAULT_PORT, index: Path | str = INDEX_FILE) -> None:
    """로컬 HTTP API(읽기만, 로그인 없음). host가 루프백이 아니면 띄우지 않는다. 요청마다 표준 오류에 한 줄."""
    httpd = make_server(host, port, index)
    print(f"덤프 검색 http://{host}:{httpd.server_address[1]}/search?q=  (색인 {index}) 끄기: Ctrl+C", file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


# ---------- 명령줄 ----------

def _print_results(res: list[dict]) -> None:
    if not res:
        print("(없음)")
        return
    for n, r in enumerate(res, 1):
        h = f"({r['hanja']})" if r["hanja"] else ""
        short = DBS.get(r["db"], {}).get("short", r["db"])
        print(f"{n:2}. {r['score']:6.1f} {r['rule_ko']:<10} {short}:{r['db_id']}  {r['name']}{h}"
              + (f"  [{r['category']}]" if r["category"] else ""))
        for k in ("gloss", "note"):
            if r[k]:
                print(f"      {r[k][:110]}")
        if r["url"]:
            print(f"      {r['url']}" + (f"  ({r['url_note']})" if r["url_note"] else ""))
        if r["flags"]:
            print("      ! " + " | ".join(r["flags"])[:200])


def cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.search", description="덤프 표제어 + 기존 노드 검색기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("index", help="색인 짓기")
    a.add_argument("--out", default=str(INDEX_FILE))
    a.add_argument("--dumps", default=str(DUMPS))
    a = sub.add_parser("search", help="찾기")
    a.add_argument("q")
    a.add_argument("--db")
    a.add_argument("--limit", type=int, default=10)
    a.add_argument("--json", action="store_true")
    a.add_argument("--index", default=str(INDEX_FILE))
    a = sub.add_parser("serve", help="로컬 HTTP API")
    a.add_argument("--port", type=int, default=DEFAULT_PORT)
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--index", default=str(INDEX_FILE))
    args = ap.parse_args(argv)

    if args.cmd == "index":
        r = build(args.out, args.dumps)
        print(f"색인: {r['path']}")
        print(f"걸린 시간 {r['seconds']}초(읽기 {r['read_seconds']}초) · 크기 {r['bytes'] / 1e6:.1f}MB · 항목 {r['items']:,}")
        for db, i in r["dbs"].items():
            st = i.get("stats") or {}
            extra = ", ".join(f"{k} {v}" for k, v in st.items() if k != "rows" and v)
            rows = f"원본 {st['rows']:,}행 -> " if st.get("rows") else ""
            sha = {True: "", False: " · sha256 다름!", None: ""}[i.get("sha256_ok")]
            print(f"  {db:9} {DBS[db]['short']:6} {rows}{i['items']:,}항목" + (f" ({extra})" if extra else "") + sha
                  + f"  {i['label']}")
        return 0
    if args.cmd == "search":
        t0 = time.time()
        try:
            res = search(args.q, db=args.db, limit=args.limit, index=args.index)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        ms = (time.time() - t0) * 1000
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_results(res)
            print(f"({len(res)}개 · {ms:.0f}ms)", file=sys.stderr)
        return 0
    if args.cmd == "serve":
        serve(args.host, args.port, args.index)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
